"""Exercise the common updater with synthetic apps, never a real Docker socket."""

import io
import threading
from unittest.mock import Mock

import pytest

from backend.services import (
    app_update_journal,
    app_way_back,
    compose_synthesizer,
    container_mutator,
    docker_updates,
    safe_update,
    update_progress,
    whole_app,
)
from backend.services.jobs import job_manager


def test_counts_only_downloaded_layer_bytes_once(monkeypatch):
    sizes = []
    events = io.BytesIO(
        b"\n".join(
            [
                b'{"status":"Downloading","id":"a","progressDetail":{"current":100}}',
                b'{"status":"Extracting","id":"a","progressDetail":{"current":500}}',
                b'{"status":"Downloading","id":"a","progressDetail":{"current":80}}',
                b'{"status":"Downloading","id":"b","progressDetail":{"current":40}}',
                b'{"status":"Downloading","id":"a","progressDetail":{"current":150}}',
                b'{"status":"Status: Downloaded newer image for app:1"}',
            ]
        )
    )
    monkeypatch.setattr(container_mutator, "time", Mock(monotonic=iter([1, 1.1, 2]).__next__))
    container_mutator._read_pull(events, sizes.append)
    assert sizes == [100, 190]


@pytest.mark.parametrize(
    "stream", [b"", b'{"error":"no space"}', b'{"status":"Pulling"}\n{"errorDetail":{"message":"private"}}']
)
def test_http_200_is_not_success_after_a_stream_error(stream, monkeypatch):
    conn = Mock()
    conn.getresponse.return_value = Mock(status=200, readline=io.BytesIO(stream).readline)
    monkeypatch.setattr(container_mutator, "UnixHTTPConnection", lambda *a, **kw: conn)
    monkeypatch.setattr(container_mutator, "docker_sock", lambda: __file__)
    with pytest.raises(RuntimeError, match="Failed to pull") as err:
        container_mutator.pull_container_image("demo:1")
    assert "private" not in str(err.value)
    conn.close.assert_called_once()


def info(name, img):
    return {"Id": "id-" + name, "Name": "/" + name, "Config": {"Image": img}, "State": {"Running": True}}


@pytest.fixture
def sample(monkeypatch):
    containers = {name: info(name, img) for name, img in [("api", "app:1"), ("worker", "app:1"), ("cache", "store:1")]}
    seen, actions = [], []

    def inspect(name):
        if name.startswith("new-"):
            actions.append("check:" + name)
            return {"State": {"Running": True, "Health": {"Status": "healthy"}}}
        return containers[name]

    def recreate(name, **kw):
        assert kw["keep_backup"] and not kw["pull_image"] and kw["grace_period_seconds"] == 15
        actions.append(name)
        target = containers[name]["Name"].lstrip("/")
        return {"target_name": target, "new_id": "new-" + target}

    def healthy(name, **kw):
        actions.append("check:" + name)
        return True, ""

    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", inspect)
    monkeypatch.setattr(docker_updates, "recreate_container", recreate)
    monkeypatch.setattr(docker_updates, "_docker_request", lambda method, url, **kw: (200, {"Id": "verified-" + url}))
    monkeypatch.setattr(docker_updates, "updated_now", lambda *a: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: actions.append("backup") or {"kind": "backup"})
    monkeypatch.setattr(safe_update, "wait_healthy", healthy)
    monkeypatch.setattr(safe_update, "settle", lambda *a: actions.append("settled") or "")
    monkeypatch.setattr(app_way_back, "remember_way_back", lambda *a, **kw: actions.append("kept"))
    monkeypatch.setattr(app_update_journal, "note", lambda *a, **kw: None)
    monkeypatch.setattr(app_update_journal, "end", lambda *a: None)
    monkeypatch.setattr(job_manager, "update", lambda job, **fields: seen.append(fields))
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: None)
    bar = update_progress.Bar("job", slow=lambda: "")
    bar.current_app = "shop"
    return containers, seen, actions, bar.part(0)


def test_downloads_overlap_after_backup_and_finish_before_restarts(sample, monkeypatch):
    containers, seen, actions, bar = sample
    together = threading.Barrier(2, timeout=5)

    def pull(image, timeout, progress):
        assert actions[0] == "backup"
        progress(120 if image == "app:1" else 310)
        together.wait()  # sequential downloads cannot pass
        actions.append(image)

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert out["outcome"] == "updated"
    assert sorted(actions[1:3]) == ["app:1", "store:1"]
    assert actions[3:] == ["api", "worker", "cache", "check:new-api", "check:new-worker", "check:new-cache", "kept"]
    assert all(row["detail_params"]["update_app"] == "shop" for row in seen)
    states = [row["detail_params"]["update_parts"] for row in seen if "update_parts" in row["detail_params"]]
    assert any(
        s["api"] == s["worker"] == {"state": "pulling", "bytes": 120} and s["cache"].get("bytes") == 310 for s in states
    )
    assert any(s["api"]["state"] == "restarting" and s["cache"]["state"] == "ready" for s in states)
    assert all(part["state"] == "checking" for part in states[-1].values())
    percents = [r["percent"] for r in seen if "percent" in r]
    assert percents == sorted(percents)


def test_pull_failure_settles_copy_without_restarting_anything(sample, monkeypatch):
    containers, _, actions, bar = sample

    def pull(image, **kw):
        if image == "store:1":
            raise RuntimeError("download failed")

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert out["outcome"] == "failed" and "download failed" in out["error"]
    assert actions == ["backup", "settled"]


def test_replaced_container_never_reuses_a_download(sample, monkeypatch):
    containers, _, actions, bar = sample

    def pull(image, **kw):
        containers["api"]["Id"] = "different"

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert out["outcome"] == "failed" and "changed during" in out["error"]
    assert actions == ["backup", "settled"]


def test_checks_every_target_before_any_download(sample, monkeypatch):
    containers, _, actions, bar = sample

    def refuse(name, *args):
        if name == "cache":
            raise ValueError("needs confirmation")

    monkeypatch.setattr(docker_updates, "_refuse_database_jump", refuse)
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: pytest.fail("must not pull"))
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert "needs confirmation" in out["error"] and actions == ["backup", "settled"]


def test_standalone_download_has_real_progress_too(sample, monkeypatch):
    containers, seen, actions, bar = sample
    containers["id-api"] = containers["api"]

    def pull(image, timeout, progress):
        progress(2400)
        actions.append(image)

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    safe_update.update_container_safely("id-api", bar=bar)
    assert actions == ["backup", "app:1", "id-api", "check:new-api", "kept"]
    assert any(r["detail_params"].get("update_parts", {}).get("api", {}).get("bytes") == 2400 for r in seen)
    assert seen[-1]["detail_params"]["update_parts"]["api"]["state"] == "checking"


def test_backup_failure_prevents_all_pulls(sample, monkeypatch):
    containers, _, actions, bar = sample
    monkeypatch.setattr(safe_update, "guard_data", Mock(side_effect=RuntimeError("no space")))
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: pytest.fail("must not pull"))
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert out["outcome"] == "failed" and "no space" in out["error"]
    assert actions == ["settled"]


def test_restarted_parts_still_go_back_on_a_failed_check(sample, monkeypatch):
    containers, seen, actions, bar = sample
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: True)
    containers["cache"]["State"] = {"Running": True}
    original = safe_update.inspect
    monkeypatch.setattr(
        safe_update,
        "inspect",
        lambda n: {"State": {"Running": True, "Health": {"Status": "unhealthy"}}} if n == "new-cache" else original(n),
    )
    monkeypatch.setattr(safe_update, "log_tail", lambda *a: "")
    monkeypatch.setattr(safe_update, "restore_data", lambda *a: actions.append("restore") or True)
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a: None)
    monkeypatch.setattr(
        whole_app, "put_back", lambda done: actions.extend("undo:" + p["target_name"] for p in done) or []
    )
    out = whole_app.run_app_update("job", "shop", list(containers), bar=bar)
    assert out["outcome"] == "rolled_back"
    assert actions[-5:] == ["undo:api", "undo:worker", "undo:cache", "restore", "settled"]
    assert seen[-1]["detail_params"] == {"update_app": "shop"}
    assert seen[-1]["detail_id"] == "jobs.d.app_going_back"


def test_update_all_keeps_each_apps_progress_in_its_own_slice(sample, monkeypatch):
    from backend.services import update_runs

    _, seen, actions, _ = sample
    bar = update_progress.Bar("job", [1, 1], slow=lambda: "")
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["api", "worker"])
    monkeypatch.setattr(update_runs, "_project_of", lambda name: "")

    def pull(image, timeout, progress):
        progress(370)
        actions.append(image)

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    for index, app in enumerate(["shop", "cache"]):
        bar.current_app = app
        result = update_runs._run_app("job", app, {"stack": "shop" if not index else "", "parts": []}, bar.part(index))
        assert result["status"] == "updated"
    assert actions.count("app:1") == 1 and actions.count("store:1") == 1
    assert actions.count("backup") == 2
    detail = [row["detail_params"] for row in seen if row["detail_id"] == "jobs.d.apply_getting"]
    assert {d["update_app"] for d in detail} == {"shop", "cache"}
    for d in detail:
        assert set(d["update_parts"]) == ({"api", "worker"} if d["update_app"] == "shop" else {"cache"})


@pytest.mark.parametrize(
    "stream",
    [
        b'{"status":"Pulling fs layer","id":"one"}\n',
        b'{"status":"Downloading","id":"one","progressDetail":{"current":128,"total":512}}\n',
        b'{"status":"Pull complete","id":"one"}\n',
        b'{"status":"Status: Image is up to date for app:1"}\n{"error":"disk full"}\n',
    ],
)
def test_partial_pull_cannot_start_an_update(stream, sample, monkeypatch):
    _, _, actions, bar = sample

    def connection(*args, **kw):
        conn = Mock()
        conn.getresponse.return_value = Mock(status=200, readline=io.BytesIO(stream).readline)
        return conn

    monkeypatch.setattr(container_mutator, "UnixHTTPConnection", connection)
    monkeypatch.setattr(container_mutator, "docker_sock", lambda: __file__)
    out = whole_app.run_app_update("job", "shop", ["api", "cache"], bar=bar)
    assert out["outcome"] == "failed"
    assert actions == ["backup", "settled"]


def test_already_cached_image_is_a_success():
    container_mutator._read_pull(io.BytesIO(b'{"status":"Status: Image is up to date for app:1"}\n'), None)


def test_missing_inspect_cannot_skip_backup_or_mix_pulls_and_restarts(sample, monkeypatch):
    containers, _, actions, bar = sample
    containers["cache"] = {}
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **kw: pytest.fail("unexpected pull"))
    out = whole_app.run_app_update("job", "shop", ["api", "cache"], bar=bar)
    assert out["outcome"] == "failed" and "inspect cache" in out["error"]
    with pytest.raises(ValueError, match="inspect"):
        safe_update.update_container_safely("cache", bar=bar)
    assert actions == ["settled"]


@pytest.mark.parametrize("missing", [False, True])
def test_unavailable_image_or_moved_tag_aborts_before_use(sample, monkeypatch, missing):
    _, _, actions, bar = sample
    calls = iter(["original", "changed"])
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: True)
    monkeypatch.setattr(
        docker_updates, "_docker_request", lambda *a, **k: (404, {}) if missing else (200, {"Id": next(calls)})
    )
    out = whole_app.run_app_update("job", "shop", ["api", "worker"], bar=bar)
    assert out["outcome"] == "failed"
    assert actions == ["backup", "settled"]


def test_new_container_cannot_have_restarted_before_the_first_check(monkeypatch):
    live = {"RestartCount": 1, "State": {"Running": True, "Health": {"Status": "healthy"}}}
    monkeypatch.setattr(container_mutator, "_docker_request", lambda *a, **kw: (200, live))
    monkeypatch.setattr(container_mutator, "time", Mock(time=lambda: 0, sleep=lambda seconds: None))
    with pytest.raises(RuntimeError, match="restarted"):
        container_mutator._verify_live("new", "shop", 15, 10, True, True)
    monkeypatch.setattr(safe_update, "inspect", lambda cid: live)
    assert not safe_update.wait_healthy("new", new_container=True)[0]
    assert safe_update.wait_healthy("existing") == (True, "")


def test_three_parts_without_probes_share_one_full_minute(monkeypatch):
    now = [0.0]
    reports = []
    calls = []

    def inspect(cid):
        calls.append((cid, now[0]))
        return {"State": {"Running": True}}

    def sleep(n):
        now[0] += n

    monkeypatch.setattr(safe_update, "inspect", inspect)
    result = safe_update.wait_for_parts(
        {"api": "1", "worker": "2", "cache": "3"}, reports.append, sleep, lambda: now[0]
    )
    assert result is None and now[0] == 60
    assert calls[-3:] == [("1", 60), ("2", 60), ("3", 60)]
    assert len(calls) == 63
    assert all(p == {"state": "checking", "elapsed": 57, "duration": 60} for p in reports[-1].values())


@pytest.mark.parametrize("failure", ["stopped", "restart", "missing", "error", "none", "timeout"])
def test_slow_health_probe_never_masks_a_late_failure(failure, monkeypatch):
    now = [0.0]
    reports = []

    def sleep(n):
        now[0] += n

    def inspect(cid):
        if cid == "slow":
            health = "starting" if now[0] < 63 or failure == "timeout" else "healthy"
            return {"State": {"Running": True, "Health": {"Status": health}}}
        if now[0] >= 63:
            if failure == "error":
                raise RuntimeError("socket")
            if failure == "missing":
                return {}
            if failure == "stopped":
                return {"State": {"Running": False}}
            if failure == "restart":
                return {"State": {"Running": True}, "RestartCount": 1}
        return {"State": {"Running": True}}

    monkeypatch.setattr(safe_update, "inspect", inspect)
    result = safe_update.wait_for_parts({"db": "first", "api": "slow"}, reports.append, sleep, lambda: now[0])
    assert reports[0]["db"]["duration"] == 60 and "duration" not in reports[0]["api"]
    assert reports[20]["db"]["state"] == "checked"
    assert now[0] == (600 if failure == "timeout" else 63)
    if failure == "none":
        assert result is None
    elif failure == "timeout":
        assert result == ("api", "its own health check did not pass in time")
    else:
        assert result and result[0] == "db"


@pytest.mark.parametrize("stack", [False, True])
def test_first_restart_failure_shows_restore_before_writing_data(stack, sample, monkeypatch):
    _, seen, actions, bar = sample
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: True)
    monkeypatch.setattr(docker_updates, "recreate_container", Mock(side_effect=RuntimeError("failed to start")))
    monkeypatch.setattr(safe_update, "touched", lambda *a: True)
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a: None)

    def restore(*args):
        assert seen[-1]["detail_params"] == {"update_app": "shop"}
        assert seen[-1]["detail_id"] in ("jobs.d.app_going_back", "jobs.d.app_restoring")
        actions.append("restore")
        return True

    monkeypatch.setattr(safe_update, "restore_data", restore)
    if stack:
        out = whole_app.run_app_update("job", "shop", ["api", "worker"], bar=bar)
        assert out["outcome"] == "rolled_back"
    else:
        with pytest.raises(RuntimeError, match="failed to start"):
            safe_update.update_container_safely("api", bar=bar)
    assert actions == ["backup", "restore", "settled"]
