"""Apps rebuild: an app's full state (why it stopped, a finished one-off job, its health check's
answers), a warning dismissed per app, restart policy "no" kept, anonymous volumes kept on every
delete, skipped folders said after a backup, and the small CPU/RAM history per app."""

import pytest

from backend import config
from backend.hardware import docker_condition as dc
from backend.hardware import docker_stats as ds
from backend.services import compose_synthesizer as cs


def _inspect(**state):
    base = {
        "Name": "/job",
        "Id": "a" * 64,
        "Config": {"Image": "busybox:1@sha256:" + "1" * 64, "Labels": {}},
        "HostConfig": {"RestartPolicy": {"Name": ""}},
        "RestartCount": 0,
        "State": {"Status": "exited", "ExitCode": 0, "StartedAt": "2026-12-01T10:00:00.123456789Z"},
    }
    base["State"].update(state.pop("state", {}))
    base.update(state)
    return base


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(dc, "_stopped", None)
    from backend import fsutil

    fsutil.clear_json_cache()
    yield tmp_path
    monkeypatch.setattr(dc, "_stopped", None)


def test_a_short_job_that_ended_well_is_finished_not_a_warning(data):
    info = _inspect(state={"FinishedAt": "2026-12-01T10:02:00Z"})
    got = dc.describe("exited", "Exited (0) 1 hour ago", False, info)
    assert got["condition"]["kind"] == "finished" and got["condition"]["one_shot"] is True
    assert got["needs_look"] is False and got["condition"]["text_key"] == "apc.cond.finished"
    # a long run that ended with 0 and no restart policy was stopped from outside
    long = _inspect(state={"FinishedAt": "2026-12-01T12:00:00Z"})
    assert dc.condition_of("exited", "Exited (0) 1 hour ago", False, long)["kind"] == "stopped_outside"
    # a Compose service with `restart: "no"` that ended well did its job, however long it ran
    compose = _inspect(
        state={"FinishedAt": "2026-12-01T12:00:00Z"},
        Config={"Image": "x", "Labels": {"com.docker.compose.project": "p"}},
    )
    assert dc.condition_of("exited", "Exited (0)", False, compose)["kind"] == "finished"
    # with a restart policy it is not a one-off job
    policy = _inspect(state={"FinishedAt": "2026-12-01T10:02:00Z"}, HostConfig={"RestartPolicy": {"Name": "always"}})
    assert dc.condition_of("exited", "Exited (0)", False, policy)["kind"] == "stopped_outside"


@pytest.mark.parametrize(
    "state, status, by_kiboto, extra, kind, look",
    [
        ("exited", "Exited (1) 1 hour ago", False, {}, "crashed", True),
        ("exited", "Exited (137) 1 hour ago", False, {"state": {"OOMKilled": True}}, "oom", True),
        ("exited", "Exited (137) 1 hour ago", True, {}, "stopped_by_you", False),
        ("exited", "Exited (143) 1 hour ago", False, {}, "stopped_outside", False),
        ("created", "Created", False, {}, "never_started", False),
        ("restarting", "Restarting (1)", False, {"RestartCount": 9}, "restarting", True),
        ("running", "Up 2 days (unhealthy)", False, {}, "unhealthy", True),
        ("running", "Up 2 days", False, {}, "running", False),
        ("paused", "Up 2 days (Paused)", False, {}, "paused", False),
        ("dead", "Dead", False, {}, "crashed", True),
    ],
)
def test_every_kind(data, state, status, by_kiboto, extra, kind, look):
    got = dc.describe(state, status, by_kiboto, _inspect(**extra))
    assert (got["condition"]["kind"], got["needs_look"]) == (kind, look)


def test_the_numbers_and_the_health_checks_answers(data):
    info = _inspect(
        RestartCount=2,
        HostConfig={"RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 5}},
        state={
            "Status": "exited",
            "ExitCode": 3,
            "FinishedAt": "2026-12-01T11:00:00Z",
            "Health": {
                "Status": "unhealthy",
                "Log": [
                    {"Start": "s", "End": "2026-12-01T10:59:00Z", "ExitCode": 1, "Output": "  no answer on :8080\n"}
                ],
            },
        },
    )
    c = dc.condition_of("exited", "Exited (3) 1 minute ago", False, info)
    assert c["exit_code"] == 3 and c["restart_count"] == 2 and c["restart_policy"] == "on-failure"
    assert c["will_restart"] is True  # 2 of 5 retries used
    assert c["finished_at"] == "2026-12-01T11:00:00Z" and c["oom"] is False
    assert c["health"] == {
        "status": "unhealthy",
        "log": [{"at": "2026-12-01T10:59:00Z", "exit_code": 1, "output": "no answer on :8080"}],
    }
    assert c["params"] == {"code": 3, "count": 2}
    never = dc.condition_of("created", "Created", False, _inspect(state={"FinishedAt": "0001-01-01T00:00:00Z"}))
    assert never["finished_at"] is None and never["exit_code"] is None and never["restart_policy"] == "no"
    up = dc.condition_of("running", "Up", False, _inspect(HostConfig={"RestartPolicy": {"Name": "unless-stopped"}}))
    assert up["will_restart"] is True and up["health"] is None


def test_a_dismissed_stop_is_quiet_until_the_app_stops_again(data):
    crashed = _inspect(state={"ExitCode": 1, "FinishedAt": "2026-12-01T11:00:00Z"})
    assert dc.describe("exited", "Exited (1)", False, crashed)["needs_look"] is True
    dc.dismiss("job", "busybox:1@sha256:" + "1" * 64, "2026-12-01T11:00:00Z")
    got = dc.describe("exited", "Exited (1)", False, crashed)
    assert got["needs_look"] is False and got["condition"]["dismissed"] is True
    # an update or a recreate changes the digest: the dismissal is by name and image without it
    recreated = _inspect(
        Config={"Image": "busybox:1@sha256:" + "2" * 64}, state={"ExitCode": 1, "FinishedAt": "2026-12-01T11:00:00Z"}
    )
    assert dc.describe("exited", "Exited (1)", False, recreated)["condition"]["dismissed"] is True
    # it crashes again later: the warning is back and the dismissal is gone
    again = _inspect(state={"ExitCode": 1, "FinishedAt": "2026-12-02T08:00:00Z"})
    assert dc.describe("exited", "Exited (1)", False, again)["needs_look"] is True
    assert dc.describe("exited", "Exited (1)", False, crashed)["needs_look"] is True
    dc.dismiss("job", "busybox:1", "2026-12-02T08:00:00Z")
    assert dc.undismiss("job", "busybox:1") is True and dc.undismiss("job", "busybox:1") is False


def test_the_dismiss_routes(client, auth_headers, data, monkeypatch):
    crashed = _inspect(state={"ExitCode": 1, "FinishedAt": "2026-12-01T11:00:00Z"})
    monkeypatch.setattr(cs, "fetch_container_raw_inspect", lambda cid: crashed if cid == "job" else {})
    r = client.post("/api/docker/containers/job/condition/dismiss", headers=auth_headers)
    assert r.status_code == 200 and r.json()["condition"]["dismissed"] is True
    r = client.post("/api/docker/containers/job/condition/undismiss", headers=auth_headers)
    assert r.status_code == 200 and r.json()["condition"]["dismissed"] is False
    assert client.post("/api/docker/containers/nope/condition/dismiss", headers=auth_headers).status_code == 404
    assert client.post("/api/docker/containers/bad name/condition/dismiss", headers=auth_headers).status_code in (
        400,
        404,
    )


def test_the_details_carry_the_condition_and_the_health_log(monkeypatch):
    info = _inspect(
        state={
            "Status": "running",
            "Running": True,
            "Health": {"Status": "healthy", "Log": [{"End": "t", "ExitCode": 0, "Output": "ok"}] * 12},
        }
    )
    monkeypatch.setattr(cs, "fetch_container_raw_inspect", lambda cid: info)
    details = cs.get_container_full_details("job")
    assert details["condition"]["kind"] == "running"
    assert len(details["condition"]["health"]["log"]) == 10  # the details show more answers than the list
    assert details["overview"]["restart_policy"] == "no"  # Docker's "" is "no", not unless-stopped


def test_restart_policy_no_stays_no():
    assert cs.compose_restart({"Name": ""}) == "no"
    assert cs.compose_restart({"Name": "no"}) == "no"
    assert cs.compose_restart({"Name": "on-failure", "MaximumRetryCount": 3}) == "on-failure:3"
    assert cs.compose_restart({"Name": "unless-stopped"}) == "unless-stopped"
    _, spec = cs.synthesize_compose_spec(_inspect())
    assert spec["restart"] == "no"
    text = cs.format_compose_yaml("job", spec)
    assert '    restart: "no"' in text  # unquoted, YAML reads it as false
    import yaml

    assert yaml.safe_load(text)["services"]["job"]["restart"] == "no"


def test_every_delete_keeps_anonymous_volumes_unless_asked(monkeypatch):
    from backend.services import docker_cleanup

    calls = []
    info = {
        "Name": "/web",
        "Id": "b" * 64,
        "Config": {"Image": "nginx"},
        "State": {},
        "Mounts": [
            {"Type": "volume", "Name": "c" * 64},
            {"Type": "volume", "Name": "named"},
            {"Type": "bind", "Source": "/x"},
        ],
    }

    def docker(method, path, **kw):
        calls.append((method, path))
        return (200, info) if method == "GET" else (204, {})

    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda *a: False)
    res = docker_cleanup.destroy_container("web", archive_data=False)
    assert ("DELETE", "/containers/web?v=false&force=false") in calls
    assert res["anonymous_volumes"] == {"names": ["c" * 64], "removed": False}
    res = docker_cleanup.destroy_container("web", archive_data=False, remove_volumes=True)
    assert res["anonymous_volumes"]["removed"] is True


def test_the_delete_route_keeps_volumes_by_default(client, auth_headers, monkeypatch):
    from backend.services import docker_cleanup

    seen = {}
    answer = {
        "success": True,
        "archived": False,
        "container_id": "web",
        "image_ref": "nginx",
        "image_removed": False,
        "message": "ok",
        "name": "web",
        "removed": True,
        "volumes_removed": False,
    }
    monkeypatch.setattr(docker_cleanup, "destroy_container", lambda cid, **kw: seen.update(kw) or answer)
    assert client.delete("/api/docker/containers/web", headers=auth_headers).status_code == 200
    assert seen["remove_volumes"] is False


def test_backups_say_which_folders_were_left_out(client, auth_headers, monkeypatch):
    from backend.services import app_backup

    skipped = [{"source": "/mnt/user/media", "destination": "/media", "reason": "bulk_media_excluded"}]
    record = {"id": "abk_1", "skipped_mounts": skipped, "skipped": skipped}
    monkeypatch.setattr(app_backup, "create_stack_backup", lambda name: record)
    monkeypatch.setattr(app_backup, "create_app_backup", lambda cid, reason="", custom_name=None: record)
    assert client.post("/api/docker/stacks/shop/backup", headers=auth_headers).json()["skipped"] == skipped
    assert client.post("/api/docker/containers/web/backup", headers=auth_headers).json()["skipped"] == skipped


def test_the_backup_record_names_skipped_folders(tmp_path, monkeypatch):
    from backend.services import app_backup

    media = tmp_path / "media"
    media.mkdir()
    monkeypatch.setattr(app_backup, "BULK_STORAGE_PREFIXES", (str(media),))
    kept = tmp_path / "appdata"
    kept.mkdir()
    inspects = [
        {
            "Mounts": [
                {"Type": "bind", "Source": str(kept), "Destination": "/config"},
                {"Type": "bind", "Source": str(media), "Destination": "/m"},
            ]
        }
    ]
    assert app_backup.app_folders(inspects) == [str(kept)]


def test_the_list_keeps_a_small_history_per_app(monkeypatch):
    monkeypatch.setattr(ds, "_HISTORY", {})
    monkeypatch.setattr(ds, "HISTORY_SAMPLES", 3)
    for i in range(5):
        ds.note_sample("abc", {"cpu_pct": i * 1.04, "mem_pct": 10 + i})
    assert ds.history_of("abc") == {"cpu_history": [2.1, 3.1, 4.2], "mem_history": [12.0, 13.0, 14.0]}
    assert ds.history_of("none") == {"cpu_history": [], "mem_history": []}
    ds.forget_history({"other"})
    assert ds.history_of("abc")["cpu_history"] == []


def test_the_list_row_carries_the_history(monkeypatch, data):
    from unittest.mock import patch

    from tests.test_set14_app_condition import _docker

    monkeypatch.setattr(ds, "_HISTORY", {})
    monkeypatch.setattr(ds, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(ds, "_LAST_DOCKER_POLL", 0.0)
    monkeypatch.setattr(ds, "_CONTAINER_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "start_docker_telemetry_collector", lambda: None)
    monkeypatch.setattr(ds, "docker_sock", lambda: "/var/run/docker.sock")
    ds.note_sample("a" * 12, {"cpu_pct": 5.0, "mem_pct": 20.0})
    listing = [{"Id": "a" * 64, "Names": ["/plex"], "Image": "plex", "State": "running", "Status": "Up"}]
    with (
        patch.object(ds.os.path, "exists", return_value=True),
        patch.object(ds, "UnixHTTPConnection", _docker(listing, {})),
    ):
        row = ds.read_docker_containers(force=True)[0]
    assert row["cpu_history"] == [5.0] and row["mem_history"] == [20.0]
    assert row["condition"]["kind"] == "running" and row["condition_word"] == "running"


def test_app_watch_reads_the_word_beside_the_full_picture(monkeypatch):
    from backend.services import app_watch

    monkeypatch.setattr(app_watch, "_TOLD", {})
    monkeypatch.setattr(app_watch, "_DOCKER", {"misses": 0, "told": False})
    sent = []
    rows = [{"name": "radarr", "condition": {"kind": "crashed"}, "condition_word": "crashed", "needs_look": True}]
    assert app_watch.look(rows, {"available": True, "answering": True}, lambda t, m, **k: sent.append(k)) == ["radarr"]
    assert sent[0]["dedup_key"] == "app_radarr_crashed"
    # a dismissed stop has needs_look false: nothing is told
    assert (
        app_watch.look(
            [{**rows[0], "name": "sonarr", "needs_look": False}],
            {"available": True, "answering": True},
            lambda *a, **k: sent.append(k),
        )
        == []
    )
