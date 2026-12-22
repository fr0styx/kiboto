"""Apps rebuild: checking for updates only checks; every update keeps the app's folders first
(a snapshot on btrfs/ZFS, else an app backup), watches its health after and goes back by itself
when it does not hold up; Update all and the daily automatic updates run as jobs, app after app;
the update dialog's facts (versions, major jump, release notes, pinned tag)."""

import threading
from types import SimpleNamespace

import pytest

from backend.services import (
    app_data_guard,
    app_way_back,
    docker_updates,
    safe_update,
    update_info,
    update_runs,
    whole_app,
)

# --- the update dialog's facts ------------------------------------------------------------------


@pytest.mark.parametrize(
    "tag, parts, ls",
    [
        ("1.2.3", (1, 2, 3), None),
        ("v2.0", (2, 0), None),
        ("4.0.8.1874-ls250", (4, 0, 8, 1874), 250),
        ("version-4.0.8.1874", (4, 0, 8, 1874), None),
        ("amd64-1.2.3-ls12", (1, 2, 3), 12),
        ("16-alpine", (16,), None),
    ],
)
def test_versions_are_read_from_tags(tag, parts, ls):
    v = update_info.parse_version(tag)
    assert v["parts"] == parts and v["ls"] == ls


def test_tags_without_a_version_and_the_rules():
    assert update_info.parse_version("latest") is None and update_info.parse_version("alpine") is None
    assert update_info.major_jump("15", "16-alpine") is True
    assert update_info.major_jump("4.0.8.1874-ls250", "4.1.0.1-ls251") is False
    assert update_info.major_jump("latest", "2.0") is False  # one side names no version
    assert update_info.pinned_tag("1.2.3") and update_info.pinned_tag("4.0.8.1874-ls250")
    assert not update_info.pinned_tag("16") and not update_info.pinned_tag("latest")
    labels = {"org.opencontainers.image.source": "https://github.com/linuxserver/docker-sonarr"}
    assert update_info.changelog_url(labels) == "https://github.com/linuxserver/docker-sonarr/releases"
    assert update_info.changelog_url({"org.opencontainers.image.url": "https://example.org/x"}) is None


def test_the_update_record():
    entry = {
        "image": "postgres:15@sha256:" + "a" * 64,
        "tested_image": "postgres:16@sha256:" + "b" * 64,
        "local_digest": "sha256:" + "a" * 64,
        "remote_digest": "sha256:" + "b" * 64,
        "status": "update_available",
    }
    rec = update_info.build(entry, {"org.opencontainers.image.source": "https://github.com/docker-library/postgres"})
    assert rec["from_tag"] == "15" and rec["to_tag"] == "16" and rec["major_jump"] is True
    assert rec["from_digest"] == "sha256:" + "a" * 64 and rec["to_digest"] == "sha256:" + "b" * 64
    assert rec["changelog_url"] == "https://github.com/docker-library/postgres/releases" and rec["pinned"] is False
    same = update_info.build(
        {"image": "sonarr:latest", "local_digest": "sonarr@sha256:1", "status": "update_available"}
    )
    assert same["from_tag"] == same["to_tag"] == "latest" and same["major_jump"] is False
    assert same["from_digest"] == "sha256:1" and same["changelog_url"] is None
    assert update_info.build({"image": "app@sha256:1", "status": "pinned"})["pinned"] is True


def test_the_check_carries_the_update_record(monkeypatch):
    answers = [
        (200, {"Descriptor": {"digest": "sha256:9999"}}),
        (
            200,
            {"RepoDigests": ["x/app@sha256:1111"], "Config": {"Labels": {"org.opencontainers.image.version": "2.1.0"}}},
        ),
    ]
    monkeypatch.setattr(docker_updates, "_docker_request", lambda *a, **k: answers.pop(0))
    res = docker_updates._check_container_image_update({"Id": "c1", "Names": ["/app"], "Image": "x/app:latest"})
    assert res["has_update"] and res["update"]["from_version"] == "2.1.0" and "_labels" not in res


def test_checking_only_checks_auto_apps_are_never_updated_inline(monkeypatch):
    listed = [{"Id": "1", "Names": ["/kuma"]}]
    monkeypatch.setattr(docker_updates, "_docker_request", lambda *a, **k: (200, listed))
    monkeypatch.setattr(
        docker_updates,
        "_check_container_image_update",
        lambda c: {
            "id": "1",
            "name": "kuma",
            "has_update": True,
            "update_policy": "auto",
            "status": "update_available",
        },
    )
    tried = []
    monkeypatch.setattr(docker_updates, "update_single_container", lambda *a, **k: tried.append(a))
    res = docker_updates.check_all_container_updates(force=True)
    assert tried == [] and res["containers"]["kuma"]["has_update"] is True and res["updates_available_count"] == 1


# --- holding up -----------------------------------------------------------------------------------


def _clock(step=10.0):
    now = [0.0]

    def tick():
        now[0] += step
        return now[0]

    return tick


def test_healthy_unhealthy_restarting_and_gone(monkeypatch):
    states = {
        "ok": {"State": {"Running": True, "Health": {"Status": "healthy"}}},
        "sick": {"State": {"Running": True, "Health": {"Status": "unhealthy"}}},
        "dead": {"State": {"Running": False, "ExitCode": 2}},
        "oom": {"State": {"Running": False, "OOMKilled": True}},
        "plain": {"State": {"Running": True}, "RestartCount": 0},
        "slow": {"State": {"Running": True, "Health": {"Status": "starting"}}},
    }
    monkeypatch.setattr(safe_update, "inspect", lambda cid: states.get(cid, {}))
    nap = lambda s: None  # noqa: E731
    assert safe_update.wait_healthy("ok", nap, _clock()) == (True, "")
    assert safe_update.wait_healthy("sick", nap, _clock()) == (False, "its own health check fails")
    assert safe_update.wait_healthy("dead", nap, _clock()) == (False, "it stopped (exit code 2)")
    assert safe_update.wait_healthy("oom", nap, _clock()) == (False, "it ran out of memory")
    assert safe_update.wait_healthy("gone", nap, _clock()) == (False, "it is gone")
    assert safe_update.wait_healthy("plain", nap, _clock()) == (True, "")  # a minute without a restart
    assert safe_update.wait_healthy("slow", nap, _clock(100.0))[1] == "its own health check did not pass in time"
    # a restart while it is watched: a loop
    seq = [{"State": {"Running": True}, "RestartCount": 1}, {"State": {"Running": True}, "RestartCount": 2}]
    monkeypatch.setattr(safe_update, "inspect", lambda cid: seq.pop(0) if len(seq) > 1 else seq[0])
    assert safe_update.wait_healthy("loop", nap, _clock(1.0))[1].startswith("it keeps restarting")


# --- the folders first ---------------------------------------------------------------------------


class Pal:
    def __init__(self, root, fs="btrfs"):
        self.root, self.fs, self.made, self.deleted = root, fs, [], []

    def get_capabilities(self):
        return SimpleNamespace(can_snapshot=True)

    def list_shares(self):
        return [SimpleNamespace(name="appdata", mountpoint=str(self.root / "appdata"))]

    def list_pools(self):
        return [SimpleNamespace(id="tank", fs_type=self.fs)]

    def snapshot_pool_of(self, share):
        return "tank"

    def create_snapshot(self, pool_id, share, name, readonly=True):
        self.made.append((pool_id, share, name))
        return {"status": "created"}

    def delete_snapshot(self, pool_id, name):
        self.deleted.append(name)
        return {"status": "deleted"}


def test_a_snapshot_on_btrfs_and_none_elsewhere(tmp_path):
    (tmp_path / "appdata" / "sonarr").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    pal = Pal(tmp_path)
    guard = safe_update.snapshot_folders("sonarr", [str(tmp_path / "appdata" / "sonarr")], pal)
    assert guard["kind"] == "snapshot" and guard["snapshots"][0]["rels"] == ["sonarr"]
    assert pal.made[0][:2] == ("tank", "appdata") and pal.made[0][2].startswith("appdata@kb-update-sonarr-")
    safe_update.drop_guard(guard, pal)
    assert pal.deleted == [pal.made[0][2]]
    assert safe_update.snapshot_folders("sonarr", [str(tmp_path / "appdata" / "sonarr")], Pal(tmp_path, "ext4")) is None
    assert safe_update.snapshot_folders("x", [str(tmp_path / "other")], Pal(tmp_path)) is None  # outside every share
    assert safe_update.snapshot_folders("x", [str(tmp_path / "appdata")], Pal(tmp_path)) is None  # a whole share


def test_without_a_snapshot_the_app_backup_is_made(monkeypatch):
    from backend.services import app_backup

    monkeypatch.setattr(app_backup, "guard_folders", lambda inspects: (["/srv/appdata/kuma"], []))
    monkeypatch.setattr(app_data_guard, "snapshot_folders", lambda app, folders: None)
    monkeypatch.setattr(app_data_guard, "_project_parts", lambda project: [])
    made = []
    monkeypatch.setattr(
        app_backup,
        "create_app_backup",
        lambda name, reason="", data_only=False, **_kw: (
            made.append(data_only) or {"id": "abk_kuma", "skipped_mounts": [1]}
        ),
    )
    monkeypatch.setattr(
        app_backup,
        "create_stack_backup",
        lambda name, reason="", data_only=False, **_kw: made.append(data_only) or {"id": "abk_shop"},
    )
    assert safe_update.guard_data("kuma", [{"Id": "k"}]) == {"kind": "backup", "backup_id": "abk_kuma", "skipped": [1]}
    assert safe_update.guard_data("shop", [{"Id": "s"}], stack="shop")["backup_id"] == "abk_shop"
    assert made == [True, True]  # the copy before an update leaves shared folders out
    monkeypatch.setattr(app_backup, "guard_folders", lambda inspects: ([], []))
    assert safe_update.guard_data("plain", [{"Id": "p"}]) == {"kind": "none"}


def test_the_folders_go_back_from_a_snapshot_or_a_backup(monkeypatch):
    from backend.services import app_backup, snapshot_service

    restored, docker = [], []
    monkeypatch.setattr(
        snapshot_service,
        "restore",
        lambda name, rel, overwrite=False, pool_id=None: restored.append((name, rel, overwrite)),
    )
    monkeypatch.setattr(app_data_guard, "inspect", lambda n: {"State": {"Running": True}})
    monkeypatch.setattr(app_data_guard, "_docker", lambda m, p: docker.append((m, p)) or (204, {}))
    guard = {"kind": "snapshot", "snapshots": [{"name": "appdata@kb-update-x", "pool_id": "tank", "rels": ["x"]}]}
    assert safe_update.restore_data(guard, ["x"]) is True
    assert restored == [("appdata@kb-update-x", "x", True)]
    assert docker == [("POST", "/containers/x/stop?t=10"), ("POST", "/containers/x/start")]
    back = []
    monkeypatch.setattr(
        app_backup, "restore_app_backup", lambda bid, recreate_container=True: back.append((bid, recreate_container))
    )
    assert safe_update.restore_data({"kind": "backup", "backup_id": "abk_1"}, ["x"]) is True and back == [
        ("abk_1", False)
    ]
    assert safe_update.restore_data({"kind": "none"}, ["x"]) is False


# --- one container ------------------------------------------------------------------------------


@pytest.fixture
def one(monkeypatch, tmp_path):
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    info = {"Id": "old", "Name": "/kuma", "Config": {"Image": "louislam/uptime-kuma:1"}, "State": {"StartedAt": "t0"}}
    monkeypatch.setattr(safe_update, "inspect", lambda n: info)
    monkeypatch.setattr(
        safe_update, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "backup", "backup_id": "abk_k"}
    )
    told, back, data = [], [], []
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda app, why, log: told.append((app, why, log)))
    monkeypatch.setattr(app_way_back, "put_back", lambda done: back.extend(d["target_name"] for d in done) or [])
    monkeypatch.setattr(
        safe_update, "restore_data", lambda guard, names: data.append((guard["backup_id"], names)) or True
    )
    monkeypatch.setattr(safe_update, "log_tail", lambda cid: "panic: bad config")
    return SimpleNamespace(info=info, told=told, back=back, data=data)


DONE = {"target_name": "kuma", "old_id": "old", "new_id": "new", "backup_name": "kuma-old", "was_running": True}


def test_a_good_update_keeps_its_way_back_and_its_copy(one, monkeypatch):
    monkeypatch.setattr(docker_updates, "update_single_container", lambda name, keep, reauth, *c: dict(DONE))
    monkeypatch.setattr(safe_update, "wait_healthy", lambda cid, **kw: (True, ""))
    res = safe_update.update_container_safely("kuma")
    assert res["outcome"] == "updated" and res["data_kept"] == "backup"
    assert app_way_back.way_back()["kuma"] == {
        "until": pytest.approx(app_way_back.way_back()["kuma"]["until"]),
        "backup_id": "abk_k",
        "parts": ["kuma"],
        "kept": ["kuma-old"],
        "kept_ids": ["old"],
        "data": "backup",
    }
    assert one.told == [] and one.back == []


def test_an_update_that_does_not_hold_up_goes_back_with_its_folders_and_tells(one, monkeypatch):
    monkeypatch.setattr(docker_updates, "update_single_container", lambda name, keep, reauth, *c: dict(DONE))
    monkeypatch.setattr(safe_update, "wait_healthy", lambda cid, **kw: (False, "its own health check fails"))
    with pytest.raises(safe_update.RolledBack) as e:
        safe_update.update_container_safely("kuma")
    assert e.value.outcome["outcome"] == "rolled_back" and e.value.outcome["log_tail"] == "panic: bad config"
    assert one.back == ["kuma"] and one.data == [("abk_k", ["kuma"])]
    assert one.told == [("kuma", "its own health check fails", "panic: bad config")]
    assert app_way_back.way_back() == {}


def test_a_failed_update_puts_the_folders_back_only_when_it_had_run(one, monkeypatch):
    def fails(*a):
        raise RuntimeError("Container mutation aborted. Automatic rollback restored original state.")

    monkeypatch.setattr(docker_updates, "update_single_container", fails)
    # Docker's own roll-back started the old container again: StartedAt changed
    marks = iter([("old", "t1")])
    monkeypatch.setattr(safe_update, "started_mark", lambda name: next(marks))
    with pytest.raises(RuntimeError):
        safe_update.update_container_safely("kuma")
    assert one.data == [("abk_k", ["kuma"])] and one.told[0][1] == "it did not start"
    # a pull that failed changed nothing: the folders stay as they are
    one.data.clear()
    monkeypatch.setattr(safe_update, "started_mark", lambda name: ("old", "t0"))
    with pytest.raises(RuntimeError):
        safe_update.update_container_safely("kuma")
    assert one.data == []


def test_a_database_jump_is_refused_before_any_copy(one, monkeypatch):
    copied = []
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **k: copied.append(a) or {"kind": "none"})
    one.info["Config"]["Image"] = "postgres:15"

    def jump(info, ok=False):
        raise docker_updates.DatabaseUpgradeWaiting("db", "postgres:15", "postgres:16")

    monkeypatch.setattr(docker_updates, "check_database_jump", jump)
    with pytest.raises(docker_updates.DatabaseUpgradeWaiting):
        safe_update.update_container_safely("db")
    assert copied == []


def test_check_database_jump_follows_the_update_target(monkeypatch):
    from backend.services import update_holds

    monkeypatch.setattr(update_holds, "database_jump", lambda old, new: old != new)
    info = {"Name": "/db", "Config": {"Image": "postgres:16", "Labels": {}}}
    docker_updates.check_database_jump(info)  # the same tag: no jump
    docker_updates.check_database_jump({"Name": "/x", "Config": {}})
    monkeypatch.setattr(docker_updates, "_update_target", lambda img: "postgres:17")
    from backend import legacy_names

    monkeypatch.setattr(legacy_names, "follows_tag", lambda labels: True)
    with pytest.raises(docker_updates.DatabaseUpgradeWaiting):
        docker_updates.check_database_jump({"Name": "/db", "Config": {"Image": "postgres:16@sha256:" + "a" * 64}})
    docker_updates.check_database_jump({"Name": "/db", "Config": {"Image": "postgres:16@sha256:" + "a" * 64}}, True)


# --- a whole app ---------------------------------------------------------------------------------


def test_a_whole_app_that_does_not_hold_up_goes_back_with_its_folders(monkeypatch, tmp_path):
    from backend.services.jobs import job_manager

    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-db", "shop-web"])
    monkeypatch.setattr(
        safe_update, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "backup", "backup_id": "abk_s"}
    )
    monkeypatch.setattr(
        safe_update,
        "inspect",
        lambda n: {
            "Id": n,
            "Name": "/" + n,
            "Config": {"Image": "demo:1"},
            "RestartCount": int(n == "n-shop-web"),
            "State": {"Running": True, "ExitCode": 1, "Health": {"Status": "healthy"}},
        },
    )
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **kw: True)
    monkeypatch.setattr(docker_updates, "_pulled_id", lambda img: "downloaded")
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda n, keep_backup=False, **kw: {
            "target_name": n,
            "old_id": f"o-{n}",
            "new_id": f"n-{n}",
            "was_running": True,
        },
    )
    monkeypatch.setattr(safe_update, "log_tail", lambda cid: "error: port taken")
    back, data, told = [], [], []
    monkeypatch.setattr(whole_app, "put_back", lambda done: back.extend(d["target_name"] for d in done) or [])
    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: data.append(names) or True)
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda app, why, log: told.append((app, why, log)))
    finished, seen = threading.Event(), {}
    real = job_manager.finish

    def finish(jid, status="done", error=None, **kw):
        seen.update(status=status, error=error, **kw)
        real(jid, status, error, **kw)
        finished.set()

    monkeypatch.setattr(job_manager, "finish", finish)
    assert whole_app.start_app_update("shop")["status"] == "started"
    assert finished.wait(5) and seen["status"] == "error"
    assert back == ["shop-db", "shop-web"] and data == [["shop-db", "shop-web"]]
    assert told == [("shop", "it keeps restarting (exit code 1)", "error: port taken")]
    assert "Its folders were put back as they were before the update." in seen["error"]
    assert app_way_back.way_back() == {}


# --- jobs ----------------------------------------------------------------------------------------


@pytest.fixture
def batch(monkeypatch):
    status = {
        "checked_at": 1,
        "containers": {
            "kuma": {"name": "kuma", "has_update": True},
            "vault": {"name": "vault", "has_update": True, "needs_password": True},
            "shop-web": {"name": "shop-web", "has_update": True},
            "bad": {"name": "bad", "has_update": True},
            "quiet": {"name": "quiet", "has_update": False},
        },
    }
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: status)
    monkeypatch.setattr(
        update_runs,
        "apps_of",
        lambda entries: {
            (e["name"] if e["name"] != "shop-web" else "shop"): {
                "stack": "shop" if e["name"] == "shop-web" else "",
                "parts": [e],
            }
            for e in entries
        },
    )
    ran = []

    def container(name, database_ok=False, reauth=None, **_kw):
        ran.append(name)
        if name == "bad":
            raise safe_update.RolledBack({"app": "bad", "reason": "it stopped (exit code 1)", "log_tail": "boom"})
        return {"outcome": "updated"}

    monkeypatch.setattr(safe_update, "update_container_safely", container)
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web"])
    monkeypatch.setattr(
        whole_app,
        "run_app_update",
        lambda jid, stack, parts, ok=False, **_kw: ran.append(stack) or {"outcome": "updated"},
    )
    return ran


def _wait_finished(job_id):
    for _ in range(200):
        rep = update_runs.report(job_id)
        if rep and rep["finished"]:
            return rep
        threading.Event().wait(0.02)
    raise AssertionError("the job did not finish")


def test_update_all_runs_app_after_app_as_one_job(batch):
    res = update_runs.start_update_all("admin")
    assert res["status"] == "started" and res["apps"] == ["bad", "kuma", "shop", "vault"]
    rep = _wait_finished(res["job_id"])
    lines = {ln["app"]: ln for ln in rep["apps"]}
    assert lines["kuma"]["status"] == "updated" and lines["shop"]["status"] == "updated"
    assert lines["bad"]["status"] == "rolled_back" and lines["bad"]["log_tail"] == "boom"
    assert lines["vault"]["status"] == "skipped" and lines["vault"]["text_key"] == "apc.upd.skipped_password"
    assert batch == ["bad", "kuma", "shop"]  # vault waits for an administrator
    assert update_runs.start_update_all(only=["nothing"]) == {"status": "up_to_date", "job_id": None, "apps": []}


def test_the_routes_start_jobs(client, auth_headers, batch):
    r = client.post("/api/docker/updates/apply-all", headers=auth_headers)
    assert r.status_code == 200 and r.json()["job_id"].startswith("job:")
    rep = _wait_finished(r.json()["job_id"])
    r = client.get(f"/api/docker/updates/jobs/{rep['job_id']}", headers=auth_headers)
    assert r.status_code == 200 and len(r.json()["apps"]) == 4
    assert client.get("/api/docker/updates/jobs/job:none", headers=auth_headers).status_code == 404
    r = client.post("/api/docker/containers/kuma/update-image", json={"as_job": True}, headers=auth_headers)
    rep = _wait_finished(r.json()["job_id"])
    assert rep["kind"] == "single" and rep["apps"][0]["status"] == "updated"


def test_the_update_button_says_when_it_went_back(client, auth_headers, monkeypatch):
    def rolled(name, ok=False, reauth=None, **_kw):
        raise safe_update.RolledBack(
            {"app": name, "outcome": "rolled_back", "reason": "it stopped (exit code 1)", "log_tail": "x"}
        )

    monkeypatch.setattr(safe_update, "update_container_safely", rolled)
    r = client.post("/api/docker/containers/kuma/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "update_rolled_back" and r.json()["log_tail"] == "x"
    assert r.json()["text"]["msg_key"] == "srv.update_rolled_back"


def test_the_daily_look_starts_a_job_for_a_container_on_its_own(monkeypatch):
    from backend.services import app_updates

    started = []
    monkeypatch.setattr(update_runs, "start_container_job", lambda name, owner=None: started.append(name))
    app_updates._install("kuma", "", [])
    assert started == ["kuma"]


def test_going_back_can_bring_the_folders_back_too(monkeypatch, tmp_path):
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(app_way_back, "put_back", lambda parts: [])
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda n, p: None)
    restored, dropped = [], []
    monkeypatch.setattr(
        app_data_guard, "restore_data", lambda guard, names: restored.append((guard["kind"], names)) or True
    )
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard, pal=None: dropped.append(guard))
    snap = {"kind": "snapshot", "snapshots": [{"name": "appdata@kb-update-kuma", "pool_id": "tank", "rels": ["kuma"]}]}
    app_way_back.remember_way_back("kuma", [DONE], "", now=1000.0, guard=snap)
    assert app_way_back.way_back(now=1001.0)["kuma"]["data"] == "snapshot"
    res = app_way_back.go_back("kuma", now=1001.0, with_data=True)
    assert res["data_back"] is True and restored == [("snapshot", ["kuma"])] and dropped == [snap]
    # when the days are over, the snapshot goes with the old containers
    monkeypatch.setattr(app_way_back, "drop_old", lambda parts: None)
    app_way_back.remember_way_back("kuma", [DONE], "", now=1000.0, guard=snap)
    assert app_way_back.expire(now=1000.0 + 8 * 86400) == ["kuma"] and dropped[-1] == snap


def test_the_household_is_told_in_its_language(monkeypatch):
    from backend.services import notifications

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda **k: sent.append(k))
    safe_update.tell_rolled_back("kuma", "it stopped (exit code 1)", "boom")
    safe_update.tell_rolled_back("kuma", "it did not start", "")
    assert sent[0]["text"]["title_key"] == "alert.app_update_rolled_back_log.title" and "boom" in sent[0]["message"]
    assert sent[1]["text"]["msg_key"] == "alert.app_update_rolled_back.msg" and "log" not in sent[1]["message"]
    from backend import i18n

    de = i18n.text(sent[0]["text"]["msg_key"], sent[0]["message"], sent[0]["text"]["params"], "de")
    assert "boom" in de and "kuma" in de
