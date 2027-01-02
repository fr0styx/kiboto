"""a11rel-b: apps (audit 11, A11-REL-4 and A11-REL-9).

The first look at the apps after an upgrade records them only when Docker answered, and an app made
before that look stays known even when an update recreates its container (REL-4). An app update cut
off by a restart is noted before its old container is stopped and settled at the next start: the
old container gets its name back, or is recorded as the way back; Docker cleanup never deletes an
update's kept old container (REL-9). Docker is a stand-in that holds containers in a dict."""

import pytest

from backend.hardware import docker_stats
from backend.services import app_access_new as new
from backend.services import app_access_store as store
from backend.services import app_update_journal as journal
from backend.services import app_update_settle as settle
from backend.services import app_way_back, container_mutator, docker_cleanup
from tests.test_appcv_c_access import T0, _install, box  # noqa: F401 - the fixture

# ---- A11-REL-4 ----


def test_no_answer_from_docker_at_the_first_look_records_nothing(monkeypatch):
    state = {"available": True, "answering": False, "as_of": T0 - 60, "error": "timed out"}
    monkeypatch.setattr(docker_stats, "_DOCKER_STATE", state)
    assert new.apply([], T0) == []
    assert store.existing() == (set(), 0.0)  # the next look records them
    state.update(answering=True, as_of=T0, error="")
    assert new.apply([], T0) == []
    assert store.existing() == (set(), T0)  # Docker said: no apps at all


def test_an_app_the_first_look_missed_is_never_new_after_an_update(box):  # noqa: F811
    _install(box, "jellyfin-2", 8097, at=T0 - 900)  # here long before; the first look did not see it
    assert new.apply(box["rows"], T0 + 100) == []
    assert "jellyfin-2" in store.existing()[0]
    box["rows"][-1]["created"] = T0 + 200  # that night's update recreates its container
    assert new.apply(box["rows"], T0 + 300) == [] and store.records() == {}


def test_remembering_more_apps_needs_a_first_look(monkeypatch):
    store.add_existing(["jellyfin"])
    assert store.existing() == (set(), 0.0)


# ---- A11-REL-9 ----


class Docker:
    """Containers by id: {"Id", "Name", "State": {"Running"}}."""

    def __init__(self, *containers, answer=200):
        self.c = {c["Id"]: c for c in containers}
        self.answer, self.calls = answer, []

    def _find(self, ref):
        for c in self.c.values():
            if ref in (c["Id"], c["Name"].lstrip("/")):
                return c
        return None

    def __call__(self, method, path, body=None, timeout=15.0, headers=None):
        self.calls.append((method, path))
        if self.answer != 200:
            return self.answer, {"message": "Docker is restarting"}
        ref = path.split("/")[2].split("?")[0]
        c = self._find(ref)
        if method == "GET":
            return (200, c) if c else (404, {"message": "No such container"})
        if c is None:
            return 404, {}
        if method == "DELETE":
            del self.c[ref]
            return 204, {}
        if path.endswith("/start"):
            c["State"]["Running"] = True
            return 204, {}
        if "/rename?name=" in path:
            c["Name"] = "/" + path.split("name=")[1]
            return 204, {}
        return 500, {}


def _old(name="jellyfin", running=False, renamed=True):
    return {
        "Id": "old123456789abc",
        "Name": f"/{name}.backup.1800000000" if renamed else f"/{name}",
        "State": {"Running": running},
    }


def _other_run(monkeypatch):
    monkeypatch.setattr(journal, "RUN", "next-run")


@pytest.fixture
def no_drops(monkeypatch):
    dropped = []
    monkeypatch.setattr("backend.services.app_data_guard.drop_guard", lambda g, pal=None: dropped.append(g))
    return dropped


def test_cut_between_rename_and_create_the_app_gets_its_container_back(monkeypatch, no_drops):
    docker = Docker(_old())
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    guard = {"kind": "snapshot", "snapshots": [{"name": "s"}]}
    journal.note("jellyfin", guard=guard, app="jellyfin")
    journal.note("jellyfin", backup_id="old123456789abc", backup_name="jellyfin.backup.1800000000",
                 target_name="jellyfin", was_running=True)  # fmt: skip
    assert settle.settle() == {}  # this run's own update: still going
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "renamed_back"}
    c = docker.c["old123456789abc"]
    assert c["Name"] == "/jellyfin" and c["State"]["Running"] is True
    assert no_drops == [guard] and journal.left() == {}  # the new version never ran on its folders


def test_cut_during_the_health_wait_the_old_container_is_the_way_back(monkeypatch, no_drops):
    new_c = {"Id": "new987654321fed", "Name": "/jellyfin", "State": {"Running": True}}
    docker = Docker(_old(), new_c)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    guard = {"kind": "snapshot", "snapshots": [{"name": "s"}], "backup_id": "b1"}
    journal.note("jellyfin", guard=guard, app="jellyfin", backup_id="old123456789abc",
                 target_name="jellyfin", was_running=True, new_id="new987654321fed")  # fmt: skip
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    assert "old123456789abc" in app_way_back.kept_old_ids()
    rec = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)["jellyfin"]
    assert rec["data_guard"] == guard and rec["backup_id"] == "b1" and no_drops == []
    assert journal.left() == {}
    assert settle.settle() == {}  # once


@pytest.mark.parametrize("was_running", [True, False])
def test_cut_between_making_and_starting_the_new_one_it_starts(monkeypatch, no_drops, was_running):
    # a new container made and never started (Docker: "created") was left "Not started yet", and the
    # next update kept that never-run container as the app's way back
    new_c = {"Id": "new987654321fed", "Name": "/jellyfin", "State": {"Running": False, "Status": "created"}}
    docker = Docker(_old(), new_c)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", app="jellyfin", backup_id="old123456789abc", target_name="jellyfin",
                 was_running=was_running, new_id="new987654321fed")  # fmt: skip
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    assert new_c["State"]["Running"] is was_running  # a stopped app stays stopped
    assert (("POST", "/containers/new987654321fed/start") in docker.calls) is was_running
    assert "old123456789abc" in app_way_back.kept_old_ids() and journal.left() == {}


def test_a_new_one_that_will_not_start_still_leaves_the_way_back(monkeypatch, no_drops, caplog):
    new_c = {"Id": "new987654321fed", "Name": "/jellyfin", "State": {"Running": False, "Status": "created"}}
    docker = Docker(_old(), new_c)

    def refuse(method, path, body=None, timeout=15.0, headers=None):
        if path.endswith("/start"):
            docker.calls.append((method, path))
            return 500, {"message": "port is already allocated"}
        return docker(method, path, body, timeout, headers)

    monkeypatch.setattr(container_mutator, "docker_request", refuse)
    journal.note("jellyfin", app="jellyfin", backup_id="old123456789abc", target_name="jellyfin",
                 was_running=True, new_id="new987654321fed")  # fmt: skip
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    assert ("POST", "/containers/new987654321fed/start") in docker.calls
    assert "did not start after a restart" in caplog.text
    assert "old123456789abc" in app_way_back.kept_old_ids()


def test_a_whole_app_cut_off_keeps_one_way_back_for_its_parts(monkeypatch, no_drops):
    docker = Docker(
        {"Id": "olddb0000000001", "Name": "/paper-db.backup.1800000000", "State": {"Running": False}},
        {"Id": "newdb0000000001", "Name": "/paper-db", "State": {"Running": True}},
        {"Id": "oldweb000000001", "Name": "/paper-web.backup.1800000001", "State": {"Running": False}},
        {"Id": "newweb000000001", "Name": "/paper-web", "State": {"Running": True}},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    for part, old in (("paper-db", "olddb0000000001"), ("paper-web", "oldweb000000001")):
        journal.note(
            part,
            app="paperless",
            update_id="one",
            backup_id=old,
            new_id=old.replace("old", "new"),
            target_name=part,
            was_running=True,
        )
    _other_run(monkeypatch)
    assert settle.settle() == {"paper-db": "way_back", "paper-web": "way_back"}
    parts = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)["paperless"]["parts"]
    assert {p["old_id"] for p in parts} == {"olddb0000000001", "oldweb000000001"}


def test_cut_before_the_rename_the_app_starts_again(monkeypatch, no_drops):
    docker = Docker(_old(renamed=False))
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin", was_running=True)
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "started"} and docker.c["old123456789abc"]["State"]["Running"]


def test_a_stopped_app_stays_stopped_and_a_gone_one_is_forgotten(monkeypatch, no_drops):
    docker = Docker(_old(running=False))
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin", was_running=False)
    journal.note("immich", backup_id="gone00000000000", target_name="immich", was_running=True)
    journal.note("mealie", guard={"kind": "none"})  # cut off before anything was stopped
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "renamed_back", "immich": "gone", "mealie": "gone"}
    assert not any(p.endswith("/start") for _, p in docker.calls)


def test_without_an_answer_from_docker_the_note_stays(monkeypatch, no_drops):
    monkeypatch.setattr(container_mutator, "docker_request", Docker(_old(), answer=500))
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin", was_running=True)
    _other_run(monkeypatch)
    assert settle.settle() == {} and "jellyfin" in journal.left()

    def refused(*a, **k):
        raise OSError(111, "Connection refused")

    monkeypatch.setattr(container_mutator, "docker_request", refused)
    assert settle.settle() == {} and "jellyfin" in journal.left()


def test_an_old_container_recorded_already_is_left_as_it_is(monkeypatch, no_drops):
    docker = Docker(_old(), {"Id": "new987654321fed", "Name": "/jellyfin", "State": {"Running": True}})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(app_way_back, "kept_old_ids", lambda: {"old123456789"})
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin", new_id="new987654321fed")
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    assert app_way_back.saved_records(app_way_back.WAY_BACK_FILE) == {}


def test_a_rename_docker_refuses_is_tried_again(monkeypatch, no_drops):
    docker = Docker(_old())
    real = docker.__call__

    def no_rename(method, path, **kw):
        return (409, {}) if "/rename" in path else real(method, path, **kw)

    monkeypatch.setattr(container_mutator, "docker_request", no_rename)
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin")
    _other_run(monkeypatch)
    assert settle.settle() == {} and "jellyfin" in journal.left()


def test_the_update_notes_itself_before_the_stop_and_ends_the_note(monkeypatch):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    seen = []
    answers = iter([(204, {}), (204, {}), (201, {"Id": "newid999fullid"}), (204, {}), (204, {})])

    def docker(method, path, **kw):
        seen.append((path, dict(journal._notes().get("jellyfin") or {})))
        return next(answers)

    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **k: True)
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    container_mutator.recreate_container_ports(
        "abc123fullid000111222333444", new_port_bindings=[{"container_port": 8096, "host_port": 8097}]
    )
    stop_note = seen[0][1]
    assert "/stop" in seen[0][0] and stop_note["backup_id"] == "abc123fullid000111222333444"
    assert stop_note["backup_name"].startswith("jellyfin.backup.") and stop_note["target_name"] == "jellyfin"
    assert seen[3][1]["new_id"] == "newid999fullid"  # noted before its start
    assert journal._notes() == {}  # the old container deleted: over


def test_a_kept_old_container_is_ended_with_its_way_back(monkeypatch):
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin")
    part = {"target_name": "jellyfin", "old_id": "old123456789abc", "new_id": "n", "backup_name": "b"}
    app_way_back.remember_way_back("jellyfin", [part])
    assert journal._notes() == {}
    journal.note("immich", backup_id="o")
    monkeypatch.setattr(container_mutator, "docker_request", lambda method, path: (200 if method == "GET" else 204, {}))
    monkeypatch.setattr("backend.services.docker_updates.mark_update_pending", lambda name: None, raising=False)
    part = {"target_name": "immich", "old_id": "o", "new_id": "n", "backup_name": "immich.backup.1"}
    assert app_way_back.put_back([part]) == []
    assert journal._notes() == {}


@pytest.mark.parametrize("failed", ["GET", "DELETE", "POST"])
def test_a_failed_put_back_keeps_its_recovery_note(monkeypatch, failed):
    journal.note("immich", backup_id="old", new_id="new")
    part = {"target_name": "immich", "old_id": "old", "new_id": "new"}

    def request(method, path):
        if method == failed:
            return 503, {}
        return (200 if method == "GET" else 204), {}

    monkeypatch.setattr(container_mutator, "docker_request", request)
    assert app_way_back.put_back([part]) == ["immich"]
    assert journal.pending()["immich"]["backup_id"] == "old"


def test_a_failed_safe_update_ends_its_note(monkeypatch):
    from backend.services import safe_update

    monkeypatch.setattr(safe_update, "inspect", lambda name: {"Id": "abc", "Name": "/jellyfin", "State": {}})
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **k: {"kind": "none"})
    monkeypatch.setattr(safe_update, "failed_after", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.docker_updates.check_database_jump", lambda *a, **k: None)

    def boom(*a, **k):
        assert journal._notes()["jellyfin"]["guard"] == {"kind": "none"}
        raise RuntimeError("pull failed")

    monkeypatch.setattr("backend.services.docker_updates.update_single_container", boom)
    with pytest.raises(RuntimeError):
        safe_update.update_container_safely("abc")
    assert journal._notes() == {}


def test_cleanup_never_deletes_an_update_s_kept_old_container(monkeypatch):
    listed = [
        {"Id": "a" * 64, "Names": ["/jellyfin.backup.1800000000"], "State": "exited", "SizeRw": 5},
        {"Id": "b" * 64, "Names": ["/old-test"], "State": "exited", "SizeRw": 7},
    ]
    deleted = []

    def docker(method, path, **kw):
        if method == "GET":
            return 200, listed
        deleted.append(path)
        return 204, {}

    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    monkeypatch.setattr(app_way_back, "kept_old_ids", lambda: set())
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda cid, name: False)
    assert docker_cleanup.prune_stopped_containers() == (["b" * 64], 7)
    assert deleted == [f"/containers/{'b' * 64}?v=false"]


def test_a_missing_journal_directory_is_created(monkeypatch, tmp_path):
    monkeypatch.setattr(journal, "_file", lambda: str(tmp_path / "no-such-folder" / "notes.json"))
    journal.note("jellyfin", backup_id="x")
    assert journal._notes()["jellyfin"]["backup_id"] == "x"
    journal.end("jellyfin")
    assert journal.left() == {}


def test_the_protection_tick_settles_cut_off_updates(monkeypatch):
    import threading

    from backend.services import app_access, backup_watch, protection_jobs

    class Once(threading.Event):
        def wait(self, timeout=None):
            return True

    calls = []
    monkeypatch.setattr(backup_watch, "check_and_alert", lambda now: None)
    monkeypatch.setattr(protection_jobs, "check_and_alert", lambda now: None)
    monkeypatch.setattr(protection_jobs, "alert_stalled", lambda now: None)

    def broken():
        calls.append("settle")
        raise RuntimeError("Docker is restarting")

    monkeypatch.setattr(settle, "settle", broken)
    monkeypatch.setattr(app_access, "reconcile", lambda now: calls.append("access"))
    protection_jobs.watch_daemon(stop=Once(), tick=0)
    assert calls == ["settle", "access"]  # the access check runs on all the same


@pytest.mark.parametrize("renamed", [False, True])
def test_restored_sibling_cannot_discard_the_shared_snapshot(monkeypatch, no_drops, renamed):
    from backend.services import app_data_guard, docker_updates

    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    docker = Docker(
        {"Id": "old-db", "Name": "/db.backup.1800000000", "State": {"Running": False}},
        {"Id": "new-db", "Name": "/db", "State": {"Running": True}},
        {"Id": "old-web", "Name": "/web.backup.1800000000" if renamed else "/web", "State": {"Running": False}},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("db", app="shop", guard=guard, backup_id="old-db", new_id="new-db", was_running=True)
    journal.note("web", app="shop", guard=guard, backup_id="old-web", was_running=True)
    _other_run(monkeypatch)
    assert settle.settle() == {"db": "way_back", "web": "renamed_back" if renamed else "started"}
    assert no_drops == [] and docker.c["old-web"]["State"]["Running"] and not journal.left()
    restored = []
    monkeypatch.setattr(app_data_guard, "restore_data", lambda copy, parts: restored.append((copy, parts)) or True)
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda *a: None)
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *a: None)
    assert app_way_back.go_back("shop", with_data=True)["data_back"]
    assert restored == [(guard, ["db"])] and no_drops == [guard]
    assert "new-db" not in docker.c and docker.c["old-db"]["Name"] == "/db" and docker.c["old-db"]["State"]["Running"]


def test_one_unreachable_part_delays_the_whole_way_back(monkeypatch, no_drops):
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    docker = Docker()
    for name in ("web", "db"):
        docker.c["old-" + name] = {"Id": "old-" + name, "Name": f"/{name}.backup.1800000000"}
        docker.c["new-" + name] = {"Id": "new-" + name, "Name": "/" + name}
        journal.note(name, app="shop", guard=guard, backup_id="old-" + name, new_id="new-" + name)
    _other_run(monkeypatch)

    def restarting(method, path):
        return (500, {}) if "old-db" in path else docker(method, path)

    monkeypatch.setattr(container_mutator, "docker_request", restarting)
    assert settle.settle() == {} and set(journal.left()) == {"web", "db"}
    assert not app_way_back.kept_old_ids()
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    assert settle.settle() == {"web": "way_back", "db": "way_back"}
    assert app_way_back.kept_old_ids() == {"old-web", "old-db"} and no_drops == []


def test_sibling_left_after_recording_the_way_back_keeps_its_snapshot(monkeypatch, no_drops):
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    app_way_back.remember_way_back("shop", [{"target_name": "db", "old_id": "o", "new_id": "n"}], guard=guard)
    journal.note("web", app="shop", guard=guard, backup_id="old-web")
    monkeypatch.setattr(container_mutator, "docker_request", Docker({"Id": "old-web", "Name": "/web"}))
    _other_run(monkeypatch)
    assert settle.settle() == {"web": "started"} and no_drops == []


def _disk_full(*args, **kwargs):
    raise OSError("no space")


def test_journal_write_failure_prevents_the_stop(monkeypatch):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    calls = []
    monkeypatch.setattr(journal, "atomic_write_json", _disk_full)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(
        container_mutator, "_docker_request", lambda method, path, **kw: calls.append(path) or (204, {})
    )
    with pytest.raises(RuntimeError, match="record"):
        container_mutator.recreate_container("jellyfin")
    assert not calls


def test_single_update_without_a_journal_releases_the_copy_and_progress(monkeypatch, no_drops):
    from backend.services import docker_updates, safe_update

    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    monkeypatch.setattr(safe_update, "inspect", lambda name: {"Id": "old", "Name": "/web"})
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **k: guard)
    monkeypatch.setattr(safe_update, "drop_guard", no_drops.append)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(docker_updates, "update_single_container", lambda *a: pytest.fail("update attempted"))
    monkeypatch.setattr(journal, "atomic_write_json", _disk_full)
    before = docker_updates.STEP.get()
    with pytest.raises(RuntimeError, match="record"):
        safe_update.update_container_safely("web")
    assert no_drops == [guard] and docker_updates.STEP.get() is before


def test_cannot_note_second_part_rolls_back_the_first(monkeypatch):
    from backend.services import docker_updates, safe_update, whole_app

    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    monkeypatch.setattr(safe_update, "inspect", lambda name: {"Id": "old-" + name, "Name": "/" + name})
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **k: guard)
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a: None)
    monkeypatch.setattr(safe_update, "settle", lambda *a: "")
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a: {})
    monkeypatch.setattr("backend.state.add_event", lambda *a: None)
    actions = []

    def update(name, **kw):
        actions.append(name)
        monkeypatch.setattr(journal, "atomic_write_json", _disk_full)
        return {"target_name": name, "old_id": "old-db", "new_id": "new-db"}

    monkeypatch.setattr(docker_updates, "update_single_container", update)
    monkeypatch.setattr(whole_app, "put_back", lambda done: actions.append(done[0]["old_id"]) or [])
    monkeypatch.setattr(safe_update, "restore_data", lambda copy, names: actions.append((copy, names)) or True)
    out = whole_app.run_app_update("job", "shop", ["db", "web"])
    assert out["outcome"] == "rolled_back" and actions == ["db", "old-db", (guard, ["db"])]


def test_recovery_adds_a_late_part_to_an_existing_shared_way_back(monkeypatch, no_drops):
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    first = {"target_name": "db", "old_id": "old-db", "new_id": "new-db"}
    app_way_back.remember_way_back("shop", [first], guard=guard)
    journal.note("web", app="shop", guard=guard, backup_id="old-web", new_id="new-web")
    docker = Docker(
        {"Id": "old-web", "Name": "/web.backup.1800000000"},
        {"Id": "new-web", "Name": "/web"},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {"web": "way_back"}
    assert app_way_back.kept_old_ids() == {"old-web", "old-db"} and no_drops == []
    assert not any(method == "DELETE" for method, _ in docker.calls)


def test_failed_way_back_write_retains_both_notes_and_the_shared_copy(monkeypatch, no_drops):
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    docker = Docker(
        {"Id": "old-web", "Name": "/web"},
        {"Id": "old-db", "Name": "/db.backup.1800000000"},
        {"Id": "new-db", "Name": "/db"},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("web", app="shop", guard=guard, backup_id="old-web")
    journal.note("db", app="shop", guard=guard, backup_id="old-db", new_id="new-db")
    _other_run(monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(app_way_back, "atomic_write_json", _disk_full)
        assert settle.settle() == {} and set(journal.left()) == {"web", "db"} and no_drops == []
    assert settle.settle() == {"web": "started", "db": "way_back"}
    assert no_drops == [] and not journal.left()


@pytest.mark.parametrize(
    "first_id, second_id, first_guard, second_guard",
    [
        ("one", "two", {"kind": "none"}, {"kind": "none"}),
        ("one", "one", {"kind": "backup", "backup_id": "x"}, {"kind": "backup", "backup_id": "y"}),
        ("", "", {"kind": "backup", "backup_id": "x"}, {"kind": "backup", "backup_id": "y"}),
        (
            "",
            "",
            {"kind": "snapshot", "snapshots": [{"name": "x"}]},
            {"kind": "snapshot", "snapshots": [{"name": "y"}]},
        ),
        ("", "", {"kind": "none"}, {"kind": "none"}),
        ("", "", None, None),
        ("one", "", {"kind": "backup", "backup_id": "x"}, {"kind": "backup", "backup_id": "x"}),
    ],
)
def test_conflicting_updates_are_preserved_before_any_recovery(
    monkeypatch, no_drops, first_id, second_id, first_guard, second_guard
):
    docker = Docker()
    for name, uid, guard in (("db", first_id, first_guard), ("web", second_id, second_guard)):
        docker.c["old-" + name] = {"Id": "old-" + name, "Name": f"/{name}.backup.1800000000"}
        docker.c["new-" + name] = {"Id": "new-" + name, "Name": "/" + name, "State": {"Status": "created"}}
        fields = {"update_id": uid} if uid else {}
        journal.note(
            name, app="shop", guard=guard, backup_id="old-" + name, new_id="new-" + name, was_running=True, **fields
        )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    before = journal.left()
    assert settle.settle() == {}
    assert journal.left() == before and not app_way_back.kept_old_ids() and no_drops == []
    assert not docker.calls


@pytest.mark.parametrize("recorded", [None, "b" * 64, "a" * 11, "a" * 12 + "b" * 52])
def test_a_reused_container_name_is_never_adopted_or_started(monkeypatch, no_drops, recorded):
    docker = Docker(_old(), {"Name": "/jellyfin", "Id": "a" * 64, "State": {"Status": "created"}})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", backup_id="old123456789abc", new_id=recorded, was_running=True)
    _other_run(monkeypatch)
    assert settle.settle() == {}
    assert "jellyfin" in journal.left() and not app_way_back.kept_old_ids()
    assert all(method == "GET" for method, _ in docker.calls)
    with pytest.raises(ValueError, match="no version"):
        app_way_back.go_back("jellyfin")


@pytest.mark.parametrize("recorded, inspected", [(12, 64), (64, 12), (64, 64)])
def test_recovery_keeps_the_full_confirmed_replacement_id(monkeypatch, recorded, inspected):
    docker = Docker(_old(), {"Name": "/jellyfin", "Id": "a" * inspected, "State": {"Running": True}})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", backup_id="old123456789abc", new_id="a" * recorded, update_id="update-1")
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    saved = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)["jellyfin"]
    assert saved["parts"][0]["new_id"] == "a" * 64 and saved["update_id"] == "update-1"


def test_unresolved_note_survives_a_new_attempt_and_its_cleanup(monkeypatch):
    journal.note("web", app="shop", update_id="first", backup_id="old-web")
    _other_run(monkeypatch)
    before = journal.left()
    with pytest.raises(RuntimeError):
        journal.note("web", app="shop", update_id="second", guard={"kind": "none"})
    journal.end("web")
    assert journal.left() == before


@pytest.mark.parametrize("same_update, same_copy", [(True, False), (False, True), (False, False)])
def test_stale_or_conflicting_recovery_cannot_retire_a_saved_way_back(monkeypatch, no_drops, same_update, same_copy):
    guard = {"kind": "snapshot", "snapshots": [{"name": "saved"}]}
    other = {"kind": "snapshot", "snapshots": [{"name": "other"}]}
    journal.note(
        "web",
        app="shop",
        update_id="saved" if same_update else "older",
        guard=guard if same_copy else other,
        backup_id="old-web",
        new_id="new-web",
        was_running=True,
    )
    app_way_back.remember_way_back(
        "shop", [{"target_name": "db", "old_id": "old-db", "new_id": "new-db"}], guard=guard, update_id="saved"
    )
    docker = Docker(
        {"Id": "old-web", "Name": "/web.backup.1800000000"},
        {"Id": "new-web", "Name": "/web", "State": {"Status": "created"}},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and "web" in journal.left()
    assert app_way_back.kept_old_ids() == {"old-db"} and no_drops == []
    assert all(method == "GET" for method, _ in docker.calls)


def test_new_update_cannot_bypass_an_unresolved_sibling(monkeypatch):
    first = journal.new_update_id("shop", ["db"])
    journal.note("db", app="shop", update_id=first)
    _other_run(monkeypatch)
    with pytest.raises(RuntimeError, match="recovery"):
        journal.new_update_id("shop", ["web"])
    assert journal.new_update_id("other", ["unrelated"]) != first


@pytest.mark.parametrize("guard", [{"kind": "snapshot", "snapshots": [{}]}, {"kind": "backup", "backup_id": ""}])
def test_legacy_copy_without_an_identity_cannot_be_merged(monkeypatch, no_drops, guard):
    journal.note("web", app="shop", guard=guard, backup_id="old-web", new_id="new-web")
    docker = Docker({"Id": "old-web", "Name": "/web.backup.1800000000"}, {"Id": "new-web", "Name": "/web"})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and "web" in journal.left() and not docker.calls and no_drops == []


def test_legacy_backup_identity_confirms_sibling_updates(monkeypatch, no_drops):
    docker = Docker()
    for name in ("db", "web"):
        docker.c["old-" + name] = {"Id": "old-" + name, "Name": f"/{name}.backup.1800000000"}
        docker.c["new-" + name] = {"Id": "new-" + name, "Name": "/" + name}
        journal.note(
            name,
            app="shop",
            guard={"kind": "backup", "backup_id": "shared"},
            backup_id="old-" + name,
            new_id="new-" + name,
        )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {"db": "way_back", "web": "way_back"}
    record = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)["shop"]
    assert record["backup_id"] == "shared" and {p["target_name"] for p in record["parts"]} == {"db", "web"}


@pytest.mark.parametrize("renamed", [True, False])
def test_a_newer_saved_update_prevents_stale_rename_restart_and_snapshot_cleanup(monkeypatch, no_drops, renamed):
    guard = {"kind": "snapshot", "snapshots": [{"name": "earlier"}]}
    journal.note("web", app="shop", guard=guard, update_id="earlier", backup_id="old-web", was_running=True)
    app_way_back.remember_way_back(
        "shop", [{"target_name": "db", "old_id": "old-db", "new_id": "new-db"}], update_id="later"
    )
    docker = Docker(
        {"Id": "old-web", "Name": "/web.backup.1800000000" if renamed else "/web", "State": {"Running": False}}
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and set(journal.left()) == {"web"}
    assert no_drops == [] and all(method == "GET" for method, _ in docker.calls)


def test_a_late_identity_conflict_prevents_earlier_sibling_start(monkeypatch, no_drops):
    docker = Docker()
    for name in ("db", "web"):
        journal.note(name, app="shop", update_id="one", backup_id="old-" + name, new_id="new-" + name, was_running=True)
        docker.c["old-" + name] = {"Id": "old-" + name, "Name": f"/{name}.backup.1800000000"}
        docker.c["new-" + name] = {
            "Id": "new-db" if name == "db" else "unrelated",
            "Name": "/" + name,
            "State": {"Status": "created"},
        }
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and set(journal.left()) == {"db", "web"}
    assert no_drops == [] and all(method == "GET" for method, _ in docker.calls)


def test_same_saved_transaction_with_a_different_replacement_blocks_all_actions(monkeypatch, no_drops):
    app_way_back.remember_way_back(
        "shop", [{"target_name": "web", "old_id": "old-web", "new_id": "different"}], update_id="shared"
    )
    journal.note("web", app="shop", update_id="shared", backup_id="old-web", new_id="new-web", was_running=True)
    docker = Docker(
        {"Id": "old-web", "Name": "/web.backup.1800000000"},
        {"Id": "new-web", "Name": "/web", "State": {"Status": "created"}},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and "web" in journal.left()
    assert not docker.calls and no_drops == []


@pytest.mark.parametrize("renamed", [True, False])
@pytest.mark.parametrize("replacement", ["running", "stopped", "unreachable", "gone"])
def test_restoration_requires_the_recorded_replacement_to_be_gone(monkeypatch, no_drops, renamed, replacement):
    docker = Docker(_old(renamed=renamed))
    if replacement != "gone":
        docker.c["new-id"] = {"Id": "new-id", "Name": "/moved", "State": {"Running": replacement == "running"}}

    def request(method, path):
        if path == "/containers/new-id/json" and replacement == "unreachable":
            docker.calls.append((method, path))
            return 500, {}
        return docker(method, path)

    monkeypatch.setattr(container_mutator, "docker_request", request)
    journal.note("jellyfin", backup_id="old123456789abc", new_id="new-id", was_running=True)
    _other_run(monkeypatch)
    result = settle.settle()
    assert ("GET", "/containers/new-id/json") in docker.calls
    if replacement == "gone":
        assert result == {"jellyfin": "renamed_back" if renamed else "started"}
        assert docker.c["old123456789abc"]["State"]["Running"] and not journal.left()
    else:
        assert not result and "jellyfin" in journal.left()
        assert all(m == "GET" for m, _ in docker.calls) and not no_drops


@pytest.mark.parametrize("kind", ["snapshot", "overlap", "backup", "legacy-backup"])
def test_newer_journal_cannot_claim_an_owned_copy_with_different_metadata(monkeypatch, no_drops, kind):
    if "backup" in kind:
        saved = {"kind": "backup", "backup_id": "archive", "skipped": ["first"]}
        incoming = {**saved, "skipped": ["second"]}
    else:
        saved = {"kind": "snapshot", "snapshots": [{"name": "same", "pool_id": "tank"}], "names": ["db"]}
        incoming = {**saved, "names": ["web"], "skipped": ["other"]}
        if kind == "overlap":
            incoming["snapshots"] = [*saved["snapshots"], {"name": "second"}]
    first = {"target_name": "db", "old_id": "old-db", "new_id": "new-db"}
    app_way_back.remember_way_back(
        "shop",
        [first],
        saved.get("backup_id", ""),
        now=1,
        guard=None if kind == "legacy-backup" else saved,
        update_id="first",
    )
    journal.note(
        "web", app="shop", guard=incoming, update_id="second", backup_id="old-web", new_id="new-web", was_running=True
    )
    docker = Docker(
        {"Id": "old-web", "Name": "/web.backup.1800000000"},
        {"Id": "new-web", "Name": "/web", "State": {"Status": "created"}},
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and "web" in journal.left()
    assert not docker.calls and no_drops == [] and app_way_back.kept_old_ids() == {"old-db"}


def test_matching_copy_ignores_descriptive_metadata_and_snapshot_order(monkeypatch, no_drops):
    saved = {"kind": "snapshot", "snapshots": [{"name": "x"}, {"name": "y", "pool_id": "tank"}], "names": ["db"]}
    first = {"target_name": "db", "old_id": "old-db", "new_id": "new-db"}
    app_way_back.remember_way_back("shop", [first], guard=saved, update_id="shared")
    incoming = {**saved, "snapshots": list(reversed(saved["snapshots"])), "skipped": ["other"]}
    journal.note("web", app="shop", update_id="shared", guard=incoming, backup_id="old-web", new_id="new-web")
    docker = Docker({"Id": "old-web", "Name": "/web.backup.1800000000"}, {"Id": "new-web", "Name": "/web"})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {"web": "way_back"}
    assert app_way_back.kept_old_ids() == {"old-web", "old-db"} and no_drops == []


def test_pending_apps_cannot_release_each_others_snapshot(monkeypatch, no_drops):
    guard = {"kind": "snapshot", "snapshots": [{"name": "shared"}]}
    journal.note("db", app="first", guard=guard, update_id="one", backup_id="old-db", was_running=True)
    journal.note(
        "web", app="second", guard={**guard, "names": ["web"]}, update_id="two", backup_id="old-web", new_id="new-web"
    )
    docker = Docker(
        {"Id": "old-db", "Name": "/db"}, {"Id": "old-web", "Name": "/web.backup"}, {"Id": "new-web", "Name": "/web"}
    )
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    _other_run(monkeypatch)
    assert settle.settle() == {} and set(journal.left()) == {"db", "web"}
    assert not docker.calls and not no_drops


def test_same_run_cannot_overwrite_or_end_another_update():
    journal.note("web", app="shop", update_id="first", backup_id="old-web")
    with pytest.raises(RuntimeError):
        journal.new_update_id("shop", ["db"])
    with pytest.raises(RuntimeError):
        journal.note("web", app="shop", update_id="second", guard={"kind": "none"})
    journal.end("web")
    assert journal._notes()["web"]["backup_id"] == "old-web"


def test_same_run_conflict_before_copy_is_rejected(monkeypatch):
    from backend.services import docker_updates, safe_update

    monkeypatch.setattr(safe_update, "inspect", lambda name: _old(renamed=False))
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *args: None)
    copies = []

    def copy(*args, **kwargs):
        copies.append(1)
        if len(copies) == 1:
            with pytest.raises(RuntimeError, match="recovery"):
                safe_update.update_container_safely("jellyfin")
        return {"kind": "none"}

    monkeypatch.setattr(safe_update, "guard_data", copy)
    monkeypatch.setattr(docker_updates, "update_single_container", lambda *args: {})
    safe_update.update_container_safely("old123456789abc")
    assert copies == [1] and not journal._notes()
    journal.new_update_id("jellyfin", ["jellyfin"])


@pytest.mark.parametrize("sibling", [True, False])
def test_restored_original_cannot_expire_after_publication(monkeypatch, no_drops, sibling):
    old = _old()
    docker = Docker(old)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    parts = [{"target_name": "jellyfin", "old_id": old["Id"], "new_id": "missing"}]
    if sibling:
        parts.append({"target_name": "db", "old_id": "old-db", "new_id": "new-db"})
    guard = {"kind": "backup", "backup_id": "archive"}
    app_way_back.remember_way_back("stack", parts, guard=guard, update_id="one")
    journal.note(
        "jellyfin", app="stack", update_id="one", guard=guard, backup_id=old["Id"], new_id="missing", was_running=True
    )
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "renamed_back"}
    assert not journal.left() and old["State"]["Running"] and not no_drops
    assert app_way_back.kept_old_ids() == ({"old-db"} if sibling else set())
    app_way_back.expire(now=2_000_000_000)
    assert old["Id"] in docker.c


@pytest.mark.parametrize("published", [True, False])
def test_pending_original_survives_scheduled_cleanup(monkeypatch, no_drops, published):
    old = _old()
    docker = Docker(old, {"Id": "other", "Name": "/jellyfin"})

    def request(method, path):
        if path == f"/containers/{old['Id'][:12]}/json":
            return docker(method, f"/containers/{old['Id']}/json")
        if path == "/containers/json?all=1":
            return 200, [{"Id": c["Id"], "Names": [c["Name"]], "State": "exited"} for c in docker.c.values()]
        return docker(method, path)

    monkeypatch.setattr(container_mutator, "docker_request", request)
    if published:
        app_way_back.remember_way_back(
            "stack", [{"target_name": "jellyfin", "old_id": old["Id"], "new_id": "missing"}], update_id="one"
        )
    journal.note("jellyfin", app="stack", update_id="one", backup_id=old["Id"][:12], new_id="missing")
    _other_run(monkeypatch)
    assert settle.settle() == {}
    assert app_way_back.expire(now=2_000_000_000) == []
    assert old["Id"] in docker.c and not no_drops
    assert settle.settle() == {} and "jellyfin" in journal.left()


def test_id_update_publishes_under_the_replay_name(monkeypatch, no_drops):
    from backend.services import docker_updates, safe_update

    old = _old()
    docker = Docker(old, {"Id": "new-id", "Name": "/jellyfin"})
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(safe_update, "inspect", lambda name: _old(renamed=False))
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *args: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: {"kind": "backup", "backup_id": "archive"})

    def apply(*args):
        journal.note("jellyfin", backup_id=old["Id"], new_id="new-id")
        return {"target_name": "jellyfin", "old_id": old["Id"], "new_id": "new-id"}

    monkeypatch.setattr(docker_updates, "update_single_container", apply)
    with monkeypatch.context() as patch:
        patch.setattr(journal, "end", lambda *a: None)
        safe_update.update_container_safely(old["Id"])
    _other_run(monkeypatch)
    assert settle.settle() == {"jellyfin": "way_back"}
    assert not journal.left() and not no_drops
    assert set(app_way_back.saved_records(app_way_back.WAY_BACK_FILE)) == {"jellyfin"}


@pytest.mark.parametrize(
    "uid,guard", [("", None), ("one", {"kind": "none"}), ("one", {"kind": "backup", "backup_id": "archive"})]
)
def test_replay_detaches_legacy_id_keyed_record(monkeypatch, no_drops, uid, guard):
    old = _old()
    docker = Docker(old)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    part = {"target_name": "jellyfin", "old_id": old["Id"][:12], "new_id": "missing"}
    journal.note(
        "jellyfin", app="jellyfin", update_id=uid, guard=guard, backup_id=old["Id"], new_id="missing", was_running=True
    )
    _other_run(monkeypatch)
    app_way_back.remember_way_back(old["Id"], [part], guard=guard, update_id=uid)
    assert settle.settle() == {"jellyfin": "renamed_back"}
    assert not journal.left() and not app_way_back.kept_old_ids() and not no_drops
    assert app_way_back.expire(now=2_000_000_000) == []


def test_prune_protects_stopped_original_before_rename(monkeypatch):
    listed = [{"Id": "a" * 64, "Names": ["/jellyfin"], "State": "exited"}]
    journal.note("jellyfin", backup_id="a" * 12)
    _other_run(monkeypatch)

    def docker(method, path, **kw):
        assert method == "GET"
        return 200, listed

    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda cid, name: False)
    assert docker_cleanup.prune_stopped_containers() == ([], 0)


def test_go_back_and_initial_copy_are_mutually_exclusive(monkeypatch):
    part = {"target_name": "jellyfin", "old_id": "a" * 12, "new_id": "b" * 12}
    app_way_back.remember_way_back("stack", [part])

    def go(parts):
        with pytest.raises(RuntimeError, match="recovery"):
            journal.new_update_id("jellyfin", ["jellyfin"])
        return ["jellyfin"]

    monkeypatch.setattr(app_way_back, "put_back", go)
    with journal.transaction("jellyfin", ["jellyfin"]):
        with pytest.raises(ValueError, match="recovery"):
            app_way_back.go_back("stack")
    assert app_way_back.go_back("stack")["stuck"] == ["jellyfin"]


def test_standalone_edit_with_kept_backup_has_a_private_owner_and_finishes(monkeypatch):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    seen = []
    answers = iter([(204, {}), (204, {}), (201, {"Id": "newid999fullid"}), (204, {})])

    def docker(method, path, **kw):
        seen.append(journal._notes()["jellyfin"]["update_id"])
        with pytest.raises(RuntimeError, match="recovery"):
            journal.new_update_id("jellyfin", ["jellyfin"])
        return next(answers)

    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **k: True)
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    result = container_mutator.recreate_container("jellyfin", keep_backup=True)
    assert result["retained_backup"] and seen[0] and len(set(seen)) == 1
    assert not journal.pending()
    journal.new_update_id("jellyfin", ["jellyfin"])


def test_legacy_retry_after_unreachable_docker(monkeypatch, no_drops):
    old = _old()
    docker = Docker(old, answer=503)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note("jellyfin", backup_id=old["Id"], new_id="missing", was_running=True)
    _other_run(monkeypatch)
    part = {"target_name": "jellyfin", "old_id": old["Id"][:12], "new_id": "missing"}
    app_way_back.remember_way_back(old["Id"], [part])
    assert settle.settle() == {} and journal.left()
    docker.answer = 200
    assert settle.settle() == {"jellyfin": "renamed_back"}
    assert not journal.left() and not app_way_back.kept_old_ids()


def test_cleanup_compares_the_inspected_record_before_forgetting(monkeypatch, no_drops):
    part = {"target_name": "jellyfin", "old_id": "a" * 12, "new_id": "b" * 12}
    app_way_back.remember_way_back("jellyfin", [part])

    def changed():
        app_way_back.remember_way_back("jellyfin", [{**part, "old_id": "b" * 12, "new_id": "c" * 12}])
        return set()

    monkeypatch.setattr(app_way_back, "_containers_here", changed)
    monkeypatch.setattr(container_mutator, "docker_request", Docker())
    app_way_back.way_back()
    assert app_way_back.kept_old_ids() == {"b" * 12}


def test_prune_rechecks_after_publication(monkeypatch):
    def docker(method, path, **kw):
        assert method == "GET"
        return 200, [{"Id": "a" * 64, "Names": ["/jellyfin"], "State": "exited"}]

    def publish(cid, name):
        app_way_back.remember_way_back(
            "jellyfin", [{"target_name": "jellyfin", "old_id": "a" * 12, "new_id": "b" * 12}]
        )
        return False

    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    monkeypatch.setattr(docker_cleanup, "is_self_container", publish)
    assert docker_cleanup.prune_stopped_containers() == ([], 0)


@pytest.mark.parametrize("name", ["jellyfin.backup.1800000000", "moved"])
def test_renamed_original_cannot_be_recreated_by_id_or_backup_name(monkeypatch, name):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    info = {**MOCK_INSPECT_DATA, "Name": "/" + name}
    journal.note("jellyfin", backup_name="jellyfin.backup.1800000000", backup_id=info["Id"][:12])
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: info)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **k: True)
    monkeypatch.setattr(container_mutator, "_docker_request", lambda *a, **k: pytest.fail("touched original"))
    with pytest.raises(RuntimeError, match="recovery"):
        container_mutator.recreate_container(info["Id"])


def test_update_by_id_cannot_take_a_pending_renamed_original(monkeypatch):
    from backend.services import docker_updates, safe_update

    old = _old("moved", renamed=False)
    journal.note("jellyfin", backup_id=old["Id"][:12])
    monkeypatch.setattr(safe_update, "inspect", lambda name: old)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *args: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: pytest.fail("started another copy"))
    with pytest.raises(RuntimeError, match="recovery"):
        safe_update.update_container_safely(old["Id"])


@pytest.mark.parametrize("change", ["published", "name", "id"])
def test_edit_rechecks_after_preparation(monkeypatch, change):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    first = dict(MOCK_INSPECT_DATA)
    latest = dict(first)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: dict(latest))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **k: True)
    monkeypatch.setattr(container_mutator, "_docker_request", lambda *a, **k: pytest.fail("touched stale container"))

    def prepare(bodies):
        if change == "published":
            app_way_back.remember_way_back(
                "app", [{"target_name": "app", "old_id": first["Id"][:12], "new_id": "other"}]
            )
        elif change == "name":
            latest["Name"] = "/moved"
        else:
            latest["Id"] = "b" * 64

    with pytest.raises(RuntimeError):
        container_mutator.recreate_container(first["Id"], mounts_check=prepare)
    assert not journal.pending()


@pytest.mark.parametrize("stack", [False, True])
def test_changed_id_does_not_restore_data_over_another_container(monkeypatch, stack):
    from backend.services import docker_updates, safe_update, whole_app

    info = _old(renamed=False)

    def changed(*a, **kw):
        info["Id"] = "different"
        raise RuntimeError("changed during preparation")

    def forbidden(*a, **kw):
        pytest.fail("changed another container")

    monkeypatch.setattr(safe_update, "inspect", lambda name: dict(info))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: {"kind": "none"})
    monkeypatch.setattr(safe_update, "restore_data", forbidden)
    monkeypatch.setattr(container_mutator, "_docker_request", forbidden)
    monkeypatch.setattr(container_mutator, "docker_request", forbidden)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a: {})
    monkeypatch.setattr(docker_updates, "update_single_container", changed)
    if stack:
        result = whole_app.run_app_update("job", "stack", ["jellyfin"])
        assert result["outcome"] == "failed" and "changed during preparation" in result["error"]
    else:
        with pytest.raises(RuntimeError, match="changed during preparation"):
            safe_update.update_container_safely("jellyfin")


@pytest.mark.parametrize("operation", ["edit", "prune"])
@pytest.mark.parametrize("content", [b"not json", b'{"app":{"parts":[{}]}}'])
def test_invalid_saved_record_prevents_deletion(monkeypatch, operation, content):
    from pathlib import Path

    from tests.test_container_mutator import MOCK_INSPECT_DATA

    path = Path(app_way_back.WAY_BACK_FILE)
    path.write_bytes(content)

    def docker(method, path, **kw):
        assert method == "GET"
        return 200, [{"Id": MOCK_INSPECT_DATA["Id"], "Names": ["/jellyfin"], "State": "exited"}]

    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda *a: False)
    with pytest.raises(RuntimeError, match="saved"):
        if operation == "edit":
            container_mutator.recreate_container("jellyfin")
        else:
            docker_cleanup.prune_stopped_containers()
    assert path.read_bytes() == content


@pytest.mark.parametrize("failure", ["remove", "rename", "restart"])
def test_unconfirmed_automatic_rollback_keeps_note_and_snapshot(monkeypatch, no_drops, failure):
    from backend.services import docker_updates, safe_update
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    responses = iter(
        [
            (204, {}),
            (204, {}),
            (201, {"Id": "new-id"}),
            (204, {}),
            (409 if failure == "remove" else 204, {}),
            (409 if failure == "rename" else 204, {}),
            (200, {"Name": "/jellyfin.backup.1"}) if failure == "rename" else (500, {}),
        ]
    )
    calls = []

    def request(method, path, **kw):
        calls.append(path)
        return next(responses)

    monkeypatch.setattr(container_mutator, "_docker_request", request)
    monkeypatch.setattr(
        container_mutator, "_verify_live", lambda *a: (_ for _ in ()).throw(RuntimeError("health check failed"))
    )
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda name: MOCK_INSPECT_DATA)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "restore_data", lambda *a: pytest.fail("restored live data"))
    monkeypatch.setattr(safe_update, "drop_guard", lambda *a: pytest.fail("lost recovery copy"))
    monkeypatch.setattr(
        safe_update, "settle", lambda app, g, back: pytest.fail("lost recovery copy") if back else "before"
    )
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, *a: container_mutator.recreate_container(name, keep_backup=True, grace_period_seconds=1),
    )
    with pytest.raises(RuntimeError, match="recovery"):
        safe_update.update_container_safely("jellyfin")
    assert len(calls) == {"remove": 5, "rename": 7, "restart": 7}[failure]
    if failure != "restart":
        assert not any(path.endswith("/start") for path in calls[4:])
    assert journal.pending()["jellyfin"]["guard"] == guard and not no_drops


@pytest.mark.parametrize("admin", [False, True])
def test_later_part_changes_identity_keeps_shared_copy(monkeypatch, admin):
    from backend.services import docker_updates, safe_update, whole_app

    live = {"db": "original-db", "web": "original-web"}
    retained = []

    def update(name, **kw):
        if name == "db":
            return {"target_name": name, "old_id": "original-db", "new_id": "new-db"}
        live[name] = "unrelated"
        if admin:
            raise container_mutator.ElevationNeeded(["mount"])
        raise RuntimeError("identity changed")

    monkeypatch.setattr(safe_update, "inspect", lambda name: {"Id": live[name], "Name": "/" + name})
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a: {})
    monkeypatch.setattr(docker_updates, "update_single_container", update)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: {"kind": "backup", "backup_id": "shared"})
    monkeypatch.setattr(safe_update, "settle", lambda app, g, back: retained.append(not back) or "shared")
    monkeypatch.setattr(safe_update, "restore_data", lambda *a: pytest.fail("overwrote the unrelated app"))
    monkeypatch.setattr(whole_app, "put_back", lambda done: [])
    out = whole_app.run_app_update("job", "stack", ["db", "web"])
    assert retained == [True]
    assert ("administrator" if admin else "identity changed") in out["error"]


@pytest.mark.parametrize("refused", ["delete", "rename", "start"])
def test_failed_stack_health_rollback_keeps_failing_part(monkeypatch, refused):
    from backend.services import docker_updates, safe_update, whole_app

    guard = {"kind": "backup", "backup_id": "archive"}
    retained = []

    def update(name, **kw):
        journal.note(name, backup_id="original-db", new_id="new-db", was_running=True)
        return {"target_name": name, "old_id": "original-db", "new_id": "new-db", "was_running": True}

    def docker(method, path):
        if method == "GET":
            return 200, {"Id": "original-db"}
        operation = "delete" if method == "DELETE" else "start" if path.endswith("/start") else "rename"
        return (409 if operation == refused else 204), {}

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(safe_update, "inspect", lambda name: {"Id": "original-db", "Name": "/db"})
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "settle", lambda app, g, back: retained.append(not back) or "archive")
    monkeypatch.setattr(safe_update, "restore_data", lambda *a: pytest.fail("unsafe data restore"))
    monkeypatch.setattr(safe_update, "wait_for_parts", lambda *a: ("db", "unhealthy"))
    monkeypatch.setattr(safe_update, "log_tail", lambda *a: "")
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a: {})
    monkeypatch.setattr(docker_updates, "update_single_container", update)
    out = whole_app.run_app_update("job", "stack", ["db"])
    assert out["error_id"] == "jobs.e.app_update_stuck"
    assert journal.pending()["db"]["guard"] == guard and retained == [True]


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_interruption_after_rename_preserves_note_and_snapshot(monkeypatch, interrupt):
    from backend.services import docker_updates, safe_update
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    dropped = []
    renamed = False

    def request(method, path, **kw):
        nonlocal renamed
        if "/rename?" in path:
            renamed = True
        if "/create?" in path:
            assert renamed
            raise interrupt()
        return 204, {}

    monkeypatch.setattr(container_mutator, "_docker_request", request)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid: MOCK_INSPECT_DATA)
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda name: {} if renamed else MOCK_INSPECT_DATA)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "drop_guard", dropped.append)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, *a: container_mutator.recreate_container(name, keep_backup=True),
    )
    with pytest.raises(interrupt):
        safe_update.update_container_safely("jellyfin")
    _other_run(monkeypatch)
    assert renamed and not dropped
    assert journal.left()["jellyfin"]["guard"] == guard
    assert journal.left()["jellyfin"]["backup_id"] == MOCK_INSPECT_DATA["Id"]


@pytest.mark.parametrize("short", [False, True])
def test_renamed_replacement_survives_cleanup(monkeypatch, short):
    cid = "b" * 64
    listed = [{"Id": cid, "Names": ["/moved"], "State": "exited"}]
    journal.note("jellyfin", backup_id="a" * 64, new_id=cid[:12] if short else cid)
    _other_run(monkeypatch)
    monkeypatch.setattr(
        docker_cleanup, "_docker_request", lambda method, path, **kw: (200, listed) if method == "GET" else (204, {})
    )
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda cid, name: False)
    assert docker_cleanup.prune_stopped_containers() == ([], 0)
    with pytest.raises(RuntimeError):
        journal.new_update_id("moved", [cid])


@pytest.mark.parametrize("uid", ["", "saved"])
def test_interrupted_go_back_survives_expiry_and_replay(monkeypatch, uid):
    from backend.services import docker_updates

    old = _old()
    replacement = {"Id": "b" * 64, "Name": "/jellyfin", "State": {"Running": True}}
    docker = Docker(old, replacement)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *_: None)
    monkeypatch.setattr(docker_updates, "set_container_update_policy", _disk_full)
    part = {"target_name": "jellyfin", "old_id": old["Id"], "new_id": replacement["Id"]}
    app_way_back.remember_way_back("stack", [part], now=100, update_id=uid)
    with pytest.raises(OSError):
        app_way_back.go_back("stack", now=101)
    assert old["State"]["Running"]
    _other_run(monkeypatch)
    assert not app_way_back.expire(now=2_000_000_000)
    assert old["Id"] in docker.c
    assert settle.settle() == {"jellyfin": "started"}
    assert not journal.left() and not app_way_back.kept_old_ids()
    assert old["Id"] in docker.c


def test_superseding_a_saved_copy_cannot_drop_a_pending_siblings_guard(monkeypatch, no_drops):
    original = {"kind": "snapshot", "snapshots": [{"name": "shared"}, {"name": "mine"}]}
    part = {"target_name": "web", "old_id": "a" * 64, "new_id": "b" * 64}
    monkeypatch.setattr(app_way_back, "drop_old", lambda *_: None)
    app_way_back.remember_way_back("first", [part], guard=original, update_id="one")
    journal.note("db", app="second", guard={"kind": "snapshot", "snapshots": [{"name": "shared"}]}, update_id="two")
    newer = dict(part, old_id="b" * 64, new_id="c" * 64)
    with pytest.raises(RuntimeError):
        app_way_back.remember_way_back(
            "first", [newer], guard={"kind": "snapshot", "snapshots": [{"name": "next"}]}, update_id="three"
        )
    assert no_drops == [] and app_way_back.kept_old_ids() == {part["old_id"]}
    assert "db" in journal.pending()


def test_go_back_requires_durable_intent_before_docker(monkeypatch):
    part = {"target_name": "web", "old_id": "a" * 64, "new_id": "b" * 64}
    app_way_back.remember_way_back("stack", [part], update_id="saved")
    monkeypatch.setattr(journal, "atomic_write_json", _disk_full)
    monkeypatch.setattr(app_way_back, "put_back", lambda *_: pytest.fail("must record the intent first"))
    with pytest.raises(OSError):
        app_way_back.go_back("stack")
    assert not journal.pending()
    assert app_way_back.kept_old_ids() == {part["old_id"]}


def test_partial_go_back_preserves_shared_data_and_intent(monkeypatch, no_drops):
    from backend.services import app_data_guard, docker_updates

    web = {"target_name": "web", "old_id": "a" * 64, "new_id": "b" * 64}
    db = {"target_name": "db", "old_id": "c" * 64, "new_id": "d" * 64}
    guard = {"kind": "snapshot", "snapshots": [{"name": "both"}]}
    app_way_back.remember_way_back("stack", [web, db], update_id="saved", guard=guard, now=100)
    monkeypatch.setattr(app_way_back, "put_back", lambda *_: ["web"])
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda *_: None)
    monkeypatch.setattr(app_data_guard, "restore_data", lambda *_: pytest.fail("web could still be using this data"))
    result = app_way_back.go_back("stack", with_data=True, now=101)
    assert result["stuck"] == ["web"] and result["data_back"] is False
    assert set(journal.pending()) == {"web", "db"}
    assert not app_way_back.expire(now=2_000_000_000)
    assert no_drops == []


@pytest.mark.parametrize("short", [False, True])
def test_stack_rollback_cannot_remove_another_saved_original(monkeypatch, short):
    a, b, c = "a" * 64, "b" * 64, "c" * 64
    stack = {"target_name": "web", "old_id": a, "new_id": b[:12] if short else b}
    individual = {"target_name": "web", "old_id": b, "new_id": c}
    app_way_back.remember_way_back("stack", [stack], update_id="one")
    app_way_back.remember_way_back("web", [individual], update_id="two")
    monkeypatch.setattr(app_way_back, "put_back", lambda *_: pytest.fail("would delete the individual recovery"))
    with pytest.raises(ValueError, match="saved"):
        app_way_back.go_back("stack")
    assert app_way_back.kept_old_ids() == {a, b}
    assert not journal.pending()


def test_go_back_interrupted_with_data_identifies_the_copy_on_replay(monkeypatch, no_drops):
    from backend.services import app_data_guard, docker_updates

    old = _old()
    new = {"Id": "b" * 64, "Name": "/jellyfin", "State": {"Running": True}}
    docker = Docker(old, new)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    part = {"target_name": "jellyfin", "old_id": old["Id"], "new_id": new["Id"]}
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *_: None)
    monkeypatch.setattr(docker_updates, "set_container_update_policy", _disk_full)
    app_way_back.remember_way_back("stack", [part], guard=guard)
    with pytest.raises(OSError):
        app_way_back.go_back("stack", with_data=True)
    _other_run(monkeypatch)
    assert journal.left()["jellyfin"]["with_data"]
    monkeypatch.setattr(app_data_guard, "restore_data", lambda *_: pytest.fail("never overwrite newer data on replay"))
    monkeypatch.setattr(app_data_guard, "_tell_kept", _disk_full)
    assert settle.settle() == {} and journal.left()
    notices = []
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))
    assert settle.settle() == {"jellyfin": "started"}
    assert notices == [("stack", guard, "before")]
    assert not journal.left() and not app_way_back.kept_old_ids()
    assert old["Id"] in docker.c and not no_drops


def test_chain_is_blocked_before_copying_or_changing_docker(monkeypatch):
    from backend.services import docker_updates, safe_update

    a, b, c = "a" * 64, "b" * 64, "c" * 64
    app_way_back.remember_way_back("stack", [{"target_name": "web", "old_id": a, "new_id": b}], update_id="one")
    app_way_back.remember_way_back("web", [{"target_name": "web", "old_id": b, "new_id": c}], update_id="two")
    monkeypatch.setattr(safe_update, "inspect", lambda *_: {"Name": "/web", "Id": c})
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *_: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: pytest.fail("began a conflicting update"))
    with pytest.raises(RuntimeError, match="saved"):
        safe_update.update_container_safely(c)
    assert not journal.pending()


@pytest.mark.parametrize("gone", [False, True])
def test_data_instructions_survive_unavailable_original(monkeypatch, no_drops, gone):
    from backend.services import app_data_guard

    old = _old(renamed=False)
    docker = Docker(*([] if gone else [old]))
    guard = {"kind": "snapshot", "snapshots": [{"name": "before"}]}
    part = {"target_name": "jellyfin", "old_id": old["Id"], "new_id": "b" * 64}
    app_way_back.remember_way_back("stack", [part], guard=guard, update_id="saved", now=100)
    journal.note(
        "jellyfin",
        backup_id=old["Id"],
        new_id=part["new_id"],
        app="stack",
        guard=guard,
        update_id="saved",
        restoring=True,
        with_data=True,
        was_running=True,
    )
    _other_run(monkeypatch)
    notices = []
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))
    monkeypatch.setattr(
        container_mutator,
        "docker_request",
        lambda method, path: (500, {}) if method == "POST" else docker(method, path),
    )
    assert settle.settle() == ({"jellyfin": "gone"} if gone else {})
    assert notices == [("stack", guard, "before")]
    assert bool(journal.left()) is not gone
    app_way_back.expire(now=2_000_000_000)
    assert not no_drops


def test_failed_restore_start_reports_copy_and_retries_without_restart(monkeypatch, no_drops):
    from backend.services import app_data_guard

    old = _old()
    new = {"Id": "b" * 64, "Name": "/jellyfin", "State": {"Running": True}}
    docker = Docker(old, new)
    guard = {"kind": "snapshot", "snapshots": [{"name": "saved-data"}]}
    part = {"target_name": "jellyfin", "old_id": old["Id"], "new_id": new["Id"]}
    app_way_back.remember_way_back("stack", [part], guard=guard, update_id="saved")
    notices = []
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))

    def fail_start(method, path):
        assert not journal.left()  # never replay active work
        return (500, {}) if path.endswith("/start") else docker(method, path)

    monkeypatch.setattr(container_mutator, "docker_request", fail_start)
    assert app_way_back.go_back("stack", with_data=True)["stuck"] == ["jellyfin"]
    assert notices == [("stack", guard, "saved-data")]
    assert "jellyfin" in journal.left()
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    assert settle.settle() == {"jellyfin": "started"}
    assert old["State"]["Running"] and not journal.pending() and not no_drops


def _stateful_docker(*containers):
    """Real-Docker-like mock supporting 12-char ID prefixes, 409 same-name rename, and create/stop."""
    state = {c["Id"]: c for c in containers}
    calls = []

    def find(ref):
        for c in state.values():
            cid = c["Id"]
            if ref in (cid, c["Name"].lstrip("/")) or (len(ref) >= 12 and cid.startswith(ref)):
                return c
        return None

    def handler(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path))
        if path.startswith("/containers/create"):
            target = path.split("name=")[1]
            if find(target):
                return 409, {"message": "Conflict"}
            nid = f"new{len(state):061d}"
            state[nid] = {
                "Id": nid,
                "Name": "/" + target,
                "State": {"Running": False, "Status": "created"},
                "Config": dict(body or {}),
                "HostConfig": dict((body or {}).get("HostConfig") or {}),
                "NetworkSettings": {"Networks": {}},
            }
            return 201, {"Id": nid}
        ref = path.split("/")[2].split("?")[0]
        c = find(ref)
        if method == "GET":
            return (200, dict(c)) if c else (404, {"message": "No such container"})
        if c is None:
            return 404, {}
        if method == "DELETE":
            del state[c["Id"]]
            return 204, {}
        if "/stop" in path:
            was = c["State"].get("Running")
            c["State"]["Running"] = False
            return (204 if was else 304), {}
        if path.endswith("/start"):
            was = c["State"].get("Running")
            c["State"]["Running"] = True
            c["State"]["Status"] = "running"
            return (304 if was else 204), {}
        if "/rename?name=" in path:
            target = path.split("name=")[1]
            if c["Name"].lstrip("/") == target:
                return 409, {"message": "Renaming a container with the same name as its current name"}
            if find(target):
                return 409, {"message": "Conflict"}
            c["Name"] = "/" + target
            return 204, {}
        return 500, {}

    return state, calls, find, handler


@pytest.mark.parametrize("restart", [False, True])
def test_multipart_stack_recovery_pending_before_new_id_keeps_snapshot(monkeypatch, no_drops, restart):
    from backend.services import app_data_guard, docker_updates, safe_update, whole_app

    old_db = {
        "Id": "d" * 64,
        "Name": "/db",
        "State": {"Running": True, "StartedAt": "t0"},
        "Config": {"Image": "postgres:16", "Env": []},
        "HostConfig": {},
        "NetworkSettings": {"Networks": {}},
    }
    old_web = {
        "Id": "w" * 64,
        "Name": "/web",
        "State": {"Running": True, "StartedAt": "t0"},
        "Config": {"Image": "nginx:1.27", "Env": []},
        "HostConfig": {},
        "NetworkSettings": {"Networks": {}},
    }
    state, calls, find, base_docker = _stateful_docker(old_db, old_web)
    guard = {"kind": "snapshot", "snapshots": [{"name": "stack-before"}]}
    failing = {"web": True}
    notices = []

    def docker(method, path, **kw):
        if failing["web"] and path.startswith("/containers/create?name=web"):
            return 500, {"message": "create failed"}
        if failing["web"] and path == f"/containers/{old_web['Id']}/rename?name=web":
            return 500, {"message": "daemon offline during rollback"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: find(ref) or {})
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(
        safe_update, "restore_data", lambda *a, **kw: pytest.fail("must not restore while web is pending")
    )
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a, **kw: {})
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *a, **kw: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep_backup=True, **kw: {
            **container_mutator.recreate_container(name, keep_backup=keep_backup),
            "was_running": True,
        },
    )

    out = whole_app.run_app_update("job", "shop", ["db", "web"])
    assert out["outcome"] == "rolled_back"
    assert notices == [("shop", guard, "stack-before")]
    assert old_db["Name"] == "/db" and old_db["State"]["Running"]
    pending = journal.pending()
    assert list(pending) == ["web"]
    assert not pending["web"].get("new_id")
    assert pending["web"].get("keep_data") is True

    if restart:
        _other_run(monkeypatch)
    failing["web"] = False
    assert settle.settle() == {"web": "renamed_back"}
    assert old_web["Name"] == "/web" and old_web["State"]["Running"]
    assert no_drops == []
    assert journal.pending() == {}


@pytest.mark.parametrize("flag", ["keep_data", "restoring"])
def test_settle_refuses_drop_guard_when_keep_data_or_restoring_set(monkeypatch, no_drops, flag):
    old = _old(name="web", running=False, renamed=True)
    docker = Docker(old)
    guard = {"kind": "snapshot", "snapshots": [{"name": "keep-me"}]}
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    journal.note(
        "web",
        app="shop",
        backup_id=old["Id"],
        backup_name=old["Name"].lstrip("/"),
        target_name="web",
        was_running=True,
        guard=guard,
        update_id="u1",
        **{flag: True},
    )
    _other_run(monkeypatch)
    assert settle.settle() == {"web": "renamed_back"}
    assert old["Name"] == "/web" and old["State"]["Running"]
    assert no_drops == []
    assert journal.pending() == {}


def test_recreate_rollback_on_stop_failure_skips_rename_and_restarts(monkeypatch):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True}}
    _, calls, find, base_docker = _stateful_docker(orig)

    def docker(method, path, **kw):
        if "/stop" in path:
            orig["State"]["Running"] = False
            calls.append((method, path))
            raise RuntimeError("stop timed out")
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    with pytest.raises(RuntimeError, match="Automatic rollback restored original state") as exc_info:
        container_mutator.recreate_container("jellyfin")
    assert not isinstance(exc_info.value, journal.RecoveryPending)
    assert not any("/rename" in path for _, path in calls)
    assert any(path.endswith("/start") for _, path in calls)
    assert orig["Name"] == "/jellyfin" and orig["State"]["Running"]
    assert journal.pending() == {}


@pytest.mark.parametrize("step7_mode", ["status_500", "status_409", "timeout_not_renamed", "timeout_already_renamed"])
def test_recreate_rollback_on_step7_rename_failure_handles_409_and_restarts(monkeypatch, step7_mode):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True}}
    _, calls, find, base_docker = _stateful_docker(orig)

    def docker(method, path, **kw):
        if "/rename?name=jellyfin.backup." in path:
            calls.append((method, path))
            if step7_mode == "status_500":
                return 500, {"message": "daemon busy"}
            if step7_mode == "status_409":
                return 409, {"message": "backup name exists"}
            if step7_mode == "timeout_already_renamed":
                orig["Name"] = "/" + path.split("name=")[1]
            raise TimeoutError("rename timed out")
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    with pytest.raises(RuntimeError, match="Automatic rollback restored original state") as exc_info:
        container_mutator.recreate_container("jellyfin")
    assert not isinstance(exc_info.value, journal.RecoveryPending)
    assert orig["Name"] == "/jellyfin" and orig["State"]["Running"]
    assert journal.pending() == {}


def test_recovery_pending_retries_in_same_run_without_restart(monkeypatch, no_drops):
    from backend.services import app_data_guard, docker_updates, safe_update
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True, "StartedAt": "t0"}}
    _, _, find, base_docker = _stateful_docker(orig)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-single"}]}
    failing = [True]
    notices = []

    def docker(method, path, **kw):
        if failing[0] and path.startswith("/containers/create"):
            return 500, {"message": "create failed"}
        if failing[0] and path == f"/containers/{orig['Id']}/rename?name=jellyfin":
            return 500, {"message": "rename failed"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, *a: container_mutator.recreate_container(name, keep_backup=True),
    )

    with pytest.raises(journal.RecoveryPending):
        safe_update.update_container_safely("jellyfin")
    assert notices == [("jellyfin", guard, "before-single")]
    pending = journal.pending()
    assert pending["jellyfin"].get("needs_recovery") is True
    assert not pending["jellyfin"].get("restoring")
    assert "jellyfin" in journal.left()

    failing[0] = False
    assert settle.settle() == {"jellyfin": "renamed_back"}
    assert orig["Name"] == "/jellyfin" and orig["State"]["Running"]
    assert no_drops == []
    assert journal.pending() == {} and journal.left() == {}
    assert journal.new_update_id("jellyfin", [orig["Id"]])


@pytest.mark.parametrize("flow", ["safe_update", "whole_app"])
@pytest.mark.parametrize("fail_step", ["delete", "rename"])
def test_stuck_put_back_retries_in_same_run_without_restart(monkeypatch, no_drops, flow, fail_step):
    from backend.services import app_data_guard, docker_updates, safe_update, whole_app
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True, "StartedAt": "t0"}}
    _, _, find, base_docker = _stateful_docker(orig)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-stuck"}]}
    failing = [True]
    checked_left = []

    def docker(method, path, **kw):
        if failing[0] and fail_step == "delete" and method == "DELETE":
            checked_left.append(journal.left())
            return 500, {"message": "delete failed"}
        if failing[0] and fail_step == "rename" and path.endswith("/rename?name=jellyfin"):
            checked_left.append(journal.left())
            return 500, {"message": "rename failed"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "restore_data", lambda *a, **kw: pytest.fail("must not restore while stuck"))
    monkeypatch.setattr(safe_update, "wait_healthy", lambda *a, **kw: (False, "unhealthy"))
    monkeypatch.setattr(safe_update, "wait_for_parts", lambda *a, **kw: ("jellyfin", "unhealthy"))
    monkeypatch.setattr(safe_update, "log_tail", lambda *a, **kw: "")
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a, **kw: None)
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: None)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a, **kw: {})
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *a, **kw: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep_backup=True, *a, **kw: {
            **container_mutator.recreate_container(name, keep_backup=keep_backup),
            "was_running": True,
        },
    )

    if flow == "safe_update":
        with pytest.raises(safe_update.RolledBack) as exc_info:
            safe_update.update_container_safely("jellyfin")
        assert exc_info.value.outcome["stuck"] == ["jellyfin"]
    else:
        out = whole_app.run_app_update("job", "stack", ["jellyfin"])
        assert out["error_id"] == "jobs.e.app_update_stuck"

    assert checked_left == [{}]
    left = journal.left()
    assert "jellyfin" in left
    assert left["jellyfin"].get("needs_recovery") is True
    assert not left["jellyfin"].get("restoring")

    failing[0] = False
    expected = "way_back" if fail_step == "delete" else "renamed_back"
    assert settle.settle() == {"jellyfin": expected}
    assert journal.pending() == {} and journal.left() == {}
    assert no_drops == []


def test_mark_recovery_ignores_oserror_on_full_disk(monkeypatch):
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True}}
    _, _, find, base_docker = _stateful_docker(orig)
    real_write = journal.atomic_write_json
    writes = [0]

    def fail_on_mark(path, data):
        writes[0] += 1
        if writes[0] >= 2:
            raise OSError("No space left on device")
        return real_write(path, data)

    def docker(method, path, **kw):
        if path.startswith("/containers/create") or path == f"/containers/{orig['Id']}/rename?name=jellyfin":
            return 500, {"message": "docker error"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(journal, "atomic_write_json", fail_on_mark)
    with pytest.raises(journal.RecoveryPending):
        container_mutator.recreate_container("jellyfin")
    assert writes[0] >= 2
    _other_run(monkeypatch)
    assert "jellyfin" in journal.left()


def test_active_transaction_matches_short_and_long_container_ids():
    long_a, long_b = "a" * 64, "b" * 64
    with journal.transaction("jellyfin", [long_a]):
        with pytest.raises(RuntimeError):
            journal.new_update_id("other", [long_a[:12]])
    with journal.transaction("jellyfin", [long_b[:12]]):
        with pytest.raises(RuntimeError):
            journal.new_update_id("other", [long_b])


@pytest.mark.parametrize("mode", ["corrupt", "malformed", "non_dict", "unreadable"])
def test_check_successor_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, mode):
    from pathlib import Path

    path = Path(app_way_back.WAY_BACK_FILE)
    payloads = {
        "corrupt": b"not json",
        "malformed": b'{"app":{"parts":[{}]}}',
        "non_dict": b"[]",
        "unreadable": b"{}",
    }
    content = payloads[mode]
    path.write_bytes(content)
    if mode == "unreadable":
        monkeypatch.setattr(
            journal, "read_small_file", lambda *a, **kw: (_ for _ in ()).throw(PermissionError("denied"))
        )
    with pytest.raises(RuntimeError, match="saved"):
        app_way_back.check_successor("jellyfin")
    assert path.read_bytes() == content


def test_active_transaction_does_not_conflict_on_12_char_app_name_prefixes():
    with journal.transaction("transmission", ["transmission", "a" * 64]):
        assert journal.new_update_id("transmission-openvpn", ["transmission-openvpn", "b" * 64])
        assert journal.new_update_id("a" * 12 + "-app", ["a" * 12 + "-app"])
        with pytest.raises(RuntimeError):
            journal.new_update_id("transmission", ["transmission"])
        with pytest.raises(RuntimeError):
            journal.new_update_id("other", ["a" * 12])
    with journal.transaction("transmission-openvpn", ["transmission-openvpn", "b" * 64]):
        assert journal.new_update_id("transmission", ["transmission", "a" * 64])
    with journal.transaction("paperless-ng", ["paperless-ng", "c" * 64]):
        assert journal.new_update_id("paperless-ngx", ["paperless-ngx", "d" * 64])
    with journal.transaction("paperless-ngx", ["paperless-ngx", "d" * 64]):
        assert journal.new_update_id("paperless-ng", ["paperless-ng", "c" * 64])
    with journal.transaction("shorthex", ["e" * 12]):
        assert journal.new_update_id("e" * 12 + "-app", ["e" * 12 + "-app"])
        with pytest.raises(RuntimeError):
            journal.new_update_id("other", ["e" * 64])


@pytest.mark.parametrize("mode", ["corrupt", "read_none", "read_oserror"])
def test_mark_recovery_ignores_corrupt_or_unreadable_journal_during_rollback(monkeypatch, no_drops, mode):
    from pathlib import Path

    from backend.services import app_data_guard, docker_updates, safe_update
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    orig = {**MOCK_INSPECT_DATA, "State": {"Running": True, "StartedAt": "t0"}}
    _, _, find, base_docker = _stateful_docker(orig)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-corrupt"}]}
    notices = []
    real_read = journal.read_small_file
    fail_read = [False]

    def maybe_fail_read(path, limit=journal.READ_JSON_MAX):
        if fail_read[0]:
            if mode == "read_oserror":
                raise PermissionError("denied")
            return None
        return real_read(path, limit)

    def docker(method, path, **kw):
        if path.startswith("/containers/create"):
            return 500, {"message": "create failed"}
        if path == f"/containers/{orig['Id']}/rename?name=jellyfin":
            if mode == "corrupt":
                Path(journal._file()).write_bytes(b"not json")
            else:
                fail_read[0] = True
            return 500, {"message": "rename failed"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(journal, "read_small_file", maybe_fail_read)
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(app_data_guard, "_tell_kept", lambda *args: notices.append(args))
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, *a: container_mutator.recreate_container(name, keep_backup=True),
    )

    with pytest.raises(journal.RecoveryPending):
        safe_update.update_container_safely("jellyfin")
    assert no_drops == []
    assert notices == [("jellyfin", guard, "before-corrupt")]
    with pytest.raises(RuntimeError, match="app updates in progress"):
        journal.pending()
    if mode == "corrupt":
        assert Path(journal._file()).read_bytes() == b"not json"
    else:
        fail_read[0] = False
        assert "jellyfin" in journal.pending()


def test_put_back_survives_corrupt_journal_in_end_and_mark_recovery(monkeypatch):
    from pathlib import Path

    from backend.services import docker_updates

    ok_old = {
        "Id": "a" * 64,
        "Name": "/ok.backup.1800000000",
        "State": {"Running": False},
    }
    ok_new = {"Id": "b" * 64, "Name": "/ok", "State": {"Running": True}}
    stuck_old = {
        "Id": "c" * 64,
        "Name": "/stuck.backup.1800000000",
        "State": {"Running": False},
    }
    stuck_new = {"Id": "d" * 64, "Name": "/stuck", "State": {"Running": True}}
    _, _, _, base_docker = _stateful_docker(ok_old, ok_new, stuck_old, stuck_new)

    def docker(method, path, **kw):
        if path == f"/containers/{stuck_old['Id']}/rename?name=stuck":
            return 500, {"message": "rename failed"}
        return base_docker(method, path, **kw)

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(docker_updates, "mark_update_pending", lambda *a, **kw: None)
    journal.note("ok", backup_id=ok_old["Id"], new_id=ok_new["Id"])
    journal.note("stuck", backup_id=stuck_old["Id"], new_id=stuck_new["Id"])
    Path(journal._file()).write_bytes(b"not json")

    done = [
        {"target_name": "ok", "old_id": ok_old["Id"], "new_id": ok_new["Id"]},
        {"target_name": "stuck", "old_id": stuck_old["Id"], "new_id": stuck_new["Id"]},
    ]
    assert app_way_back.put_back(done) == ["stuck"]
    assert Path(journal._file()).read_bytes() == b"not json"
    with pytest.raises(RuntimeError, match="app updates in progress"):
        journal.pending()
    assert Path(journal._file()).read_bytes() == b"not json"


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("mode", ["corrupt", "non_dict", "bad_value", "unreadable_none", "unreadable_oserror"])
def test_go_back_fails_closed_on_corrupt_or_unreadable_journal_without_releasing_copy(
    monkeypatch, no_drops, when, mode
):
    from pathlib import Path

    from backend.services import docker_updates

    bad_payloads = {
        "corrupt": b"not json",
        "non_dict": b"[]",
        "bad_value": b'{"jellyfin": "bad"}',
    }
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-go-back"}]}
    part = {"target_name": "jellyfin", "old_id": "a" * 64, "new_id": "b" * 64}
    app_way_back.remember_way_back("stack", [part], guard=guard, update_id="saved", now=100)
    real_read = journal.read_small_file
    fail_read = [False]

    def maybe_fail_read(path, limit=journal.READ_JSON_MAX):
        if fail_read[0] and path == journal._file():
            if mode == "unreadable_oserror":
                raise PermissionError("denied")
            return None
        return real_read(path, limit)

    def finish_put_back(parts):
        if mode in bad_payloads:
            Path(journal._file()).write_bytes(bad_payloads[mode])
        else:
            fail_read[0] = True
        return []

    monkeypatch.setattr(journal, "read_small_file", maybe_fail_read)
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda *_: None)
    if when == "before":
        if mode in bad_payloads:
            Path(journal._file()).write_bytes(bad_payloads[mode])
        else:
            journal.note("other", backup_id="c" * 64)
            fail_read[0] = True
        monkeypatch.setattr(app_way_back, "put_back", lambda *_: pytest.fail("must not touch Docker"))
    else:
        monkeypatch.setattr(app_way_back, "put_back", finish_put_back)

    with pytest.raises(RuntimeError, match="app updates in progress"):
        app_way_back.go_back("stack", now=101)
    assert no_drops == []
    with pytest.raises(RuntimeError, match="app updates in progress"):
        journal.pending()
    if mode in bad_payloads:
        assert Path(journal._file()).read_bytes() == bad_payloads[mode]
    else:
        fail_read[0] = False
        expected = "other" if when == "before" else "jellyfin"
        assert expected in journal.pending()


def test_settle_preserves_corrupt_way_back_file_across_retries(monkeypatch, no_drops):
    from pathlib import Path

    guard = {"kind": "snapshot", "snapshots": [{"name": "before-corrupt-way-back"}]}
    journal.note("jellyfin", app="jellyfin", guard=guard, backup_id="a" * 64, was_running=True)
    _other_run(monkeypatch)
    path = Path(app_way_back.WAY_BACK_FILE)
    path.write_bytes(b"not json")
    monkeypatch.setattr(container_mutator, "docker_request", lambda *a, **kw: pytest.fail("must not touch Docker"))

    assert settle.settle() == {}
    assert path.read_bytes() == b"not json"
    assert settle.settle() == {}
    assert path.read_bytes() == b"not json"
    assert no_drops == []
    assert "jellyfin" in journal.left()


def test_transaction_and_new_update_id_ignore_empty_names():
    journal.note("existing", app="existing", backup_id="c" * 64, backup_name="")
    with journal.transaction("jellyfin", ["", "a" * 64]):
        assert "" not in journal._active
        assert journal.new_update_id("other", ["", "b" * 64])
        with journal.transaction("other", [""]):
            assert "" not in journal._active
    assert journal._active == {}


@pytest.mark.parametrize("flow", ["safe_update", "whole_app"])
@pytest.mark.parametrize("exc_cls", [OSError, RuntimeError])
def test_remember_way_back_failure_settles_in_same_run_without_harming_healthy_replacement(
    monkeypatch, no_drops, flow, exc_cls
):
    from backend.services import docker_updates, safe_update, whole_app
    from tests.test_container_mutator import MOCK_INSPECT_DATA

    if flow == "safe_update":
        origs = [{**MOCK_INSPECT_DATA, "State": {"Running": True, "Status": "running", "StartedAt": "t0"}}]
        app, part_names = "jellyfin", ["jellyfin"]
    else:
        origs = [
            {
                "Id": "d" * 64,
                "Name": "/db",
                "State": {"Running": True, "Status": "running", "StartedAt": "t0"},
                "Config": {"Image": "postgres:16", "Env": []},
                "HostConfig": {},
                "NetworkSettings": {"Networks": {}},
            },
            {
                "Id": "e" * 64,
                "Name": "/web",
                "State": {"Running": True, "Status": "running", "StartedAt": "t0"},
                "Config": {"Image": "nginx:1.27", "Env": []},
                "HostConfig": {},
                "NetworkSettings": {"Networks": {}},
            },
        ]
        app, part_names = "stack", ["db", "web"]

    state, calls, find, docker = _stateful_docker(*origs)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-wayback-fail"}]}
    real_remember = app_way_back.remember_way_back
    failed_once = [False]

    def fail_once_remember(*a, **kw):
        if not failed_once[0]:
            failed_once[0] = True
            raise exc_cls("way back write failed")
        return real_remember(*a, **kw)

    monkeypatch.setattr(app_way_back, "remember_way_back", fail_once_remember)
    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "wait_healthy", lambda *a, **kw: (True, ""))
    monkeypatch.setattr(safe_update, "wait_for_parts", lambda *a, **kw: None)
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda *a: None)
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a, **kw: {})
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep_backup=True, *a, **kw: {
            **container_mutator.recreate_container(name, keep_backup=keep_backup),
            "was_running": True,
        },
    )

    with pytest.raises(exc_cls, match="way back write failed"):
        if flow == "safe_update":
            safe_update.update_container_safely("jellyfin")
        else:
            whole_app.run_app_update("job", "stack", ["db", "web"])

    left = journal.left()
    assert set(left) == set(part_names)
    assert all(left[name].get("needs_recovery") is True for name in part_names)

    calls_before = len(calls)
    assert settle.settle() == dict.fromkeys(part_names, "way_back")
    assert all(method == "GET" for method, _ in calls[calls_before:])
    for name in part_names:
        live = find(name)
        assert live is not None and live["State"]["Running"] is True
    assert journal.pending() == {} and journal.left() == {}
    assert no_drops == []
    saved = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)
    assert app in saved and {p["target_name"] for p in saved[app]["parts"]} == set(part_names)
    assert journal.new_update_id(app, part_names)


_DAMAGED_WAY_BACK_MODES = [
    "corrupt",
    "non_dict",
    "non_dict_list",
    "malformed",
    "unreadable_none",
    "unreadable_oserror",
]


def _damage_way_back(monkeypatch, mode: str) -> bytes:
    from pathlib import Path

    path = Path(app_way_back.WAY_BACK_FILE)
    valid = (
        '{"other":{"at":100,"until":2000000000,'
        '"parts":[{"target_name":"other","old_id":"' + "9" * 64 + '","new_id":"' + "8" * 64 + '"}]}}'
    ).encode()
    payloads = {
        "corrupt": b"not json",
        "non_dict": b"[]",
        "non_dict_list": b"[1]",
        "malformed": b'{"app":{"parts":[{}]}}',
        "unreadable_none": valid,
        "unreadable_oserror": valid,
    }
    content = payloads[mode]
    path.write_bytes(content)
    if mode.startswith("unreadable"):
        real_read = journal.read_small_file
        target = str(path)

        def fail_way_back(p, limit=journal.READ_JSON_MAX):
            if p == target:
                if mode == "unreadable_oserror":
                    raise PermissionError("denied")
                return None
            return real_read(p, limit)

        monkeypatch.setattr(journal, "read_small_file", fail_way_back)
    return content


def _corrupt_siblings(path):
    return list(path.parent.glob(path.name + ".corrupt-*"))


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_expire_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, no_drops, mode):
    from pathlib import Path

    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    rows = [
        {"Id": "a" * 64, "Names": ["/scrutiny"], "State": "running"},
        {"Id": "b" * 64, "Names": ["/scrutiny.backup.1000"], "State": "exited"},
    ]
    calls = []

    def docker(method, req_path, **kw):
        calls.append((method, req_path))
        if method == "DELETE":
            return 204, None
        return 200, rows

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    with pytest.raises(RuntimeError, match="saved ways back"):
        app_way_back.expire(now=2_000_000_000)
    assert calls == []
    assert no_drops == []
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_way_back_preserves_damaged_file_for_settle_and_prune(monkeypatch, no_drops, caplog, mode):
    from pathlib import Path

    guard = {"kind": "snapshot", "snapshots": [{"name": "before-way-back-read"}]}
    journal.note("jellyfin", app="jellyfin", guard=guard, backup_id="a" * 64, was_running=True)
    _other_run(monkeypatch)
    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    monkeypatch.setattr(container_mutator, "docker_request", lambda *a, **kw: pytest.fail("must not touch Docker"))

    assert app_way_back.way_back(now=101) == {}
    assert "saved ways back" in caplog.text
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []

    assert settle.settle() == {}
    assert no_drops == []
    assert "jellyfin" in journal.left()
    assert path.read_bytes() == content

    def prune_docker(method, req_path, **kw):
        assert method == "GET"
        return 200, [{"Id": "a" * 64, "Names": ["/jellyfin"], "State": "exited"}]

    monkeypatch.setattr(docker_cleanup, "_docker_request", prune_docker)
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda *a: False)
    with pytest.raises(RuntimeError, match="saved ways back"):
        docker_cleanup.prune_stopped_containers()
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


@pytest.mark.parametrize("target", ["way_back", "journal"])
def test_way_back_handles_damaged_state_during_forget(monkeypatch, no_drops, caplog, target):
    from pathlib import Path

    guard = {"kind": "snapshot", "snapshots": [{"name": "before-forget"}]}
    part = {"target_name": "jellyfin", "old_id": "a" * 64, "new_id": "b" * 64}
    app_way_back.remember_way_back("jellyfin", [part], guard=guard, now=100)
    wb_path = Path(app_way_back.WAY_BACK_FILE)
    journal_path = Path(journal._file())

    def containers_gone():
        if target == "way_back":
            wb_path.write_bytes(b"not json")
        else:
            journal_path.write_bytes(b"not json")
        return set()

    monkeypatch.setattr(app_way_back, "_containers_here", containers_gone)
    monkeypatch.setattr(app_way_back, "drop_old", lambda *a, **kw: pytest.fail("must not delete containers"))

    assert app_way_back.way_back(now=101) == {}
    assert "saved ways back" in caplog.text
    assert no_drops == []
    if target == "way_back":
        assert wb_path.read_bytes() == b"not json"
        assert _corrupt_siblings(wb_path) == []
    else:
        assert journal_path.read_bytes() == b"not json"
        assert "jellyfin" in app_way_back.saved_records(app_way_back.WAY_BACK_FILE)


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_go_back_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, no_drops, mode):
    from pathlib import Path

    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    monkeypatch.setattr(app_way_back, "put_back", lambda *a, **kw: pytest.fail("must not touch Docker"))

    with pytest.raises(RuntimeError, match="saved ways back"):
        app_way_back.go_back("other", now=101)
    assert no_drops == []
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_remember_way_back_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, no_drops, mode):
    from pathlib import Path

    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-remember"}]}
    part = {"target_name": "jellyfin", "old_id": "a" * 64, "new_id": "b" * 64}
    journal.note("jellyfin", app="jellyfin", guard=guard, backup_id="a" * 64, new_id="b" * 64)
    monkeypatch.setattr(app_way_back, "drop_old", lambda *a, **kw: pytest.fail("must not delete containers"))

    with pytest.raises(RuntimeError, match="saved ways back"):
        app_way_back.remember_way_back("jellyfin", [part], guard=guard, now=101)
    assert no_drops == []
    assert "jellyfin" in journal.pending()
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


@pytest.mark.parametrize("payload", [b"[]", b"[1]", b"not json", b'{"app":{"parts":[{}]}}'])
def test_whole_app_marks_recovery_when_way_back_becomes_damaged(monkeypatch, no_drops, payload):
    from pathlib import Path

    from backend.services import docker_updates, safe_update, whole_app

    origs = [
        {
            "Id": "d" * 64,
            "Name": "/db",
            "State": {"Running": True, "Status": "running", "StartedAt": "t0"},
            "Config": {"Image": "postgres:16", "Env": []},
            "HostConfig": {},
            "NetworkSettings": {"Networks": {}},
        },
        {
            "Id": "e" * 64,
            "Name": "/web",
            "State": {"Running": True, "Status": "running", "StartedAt": "t0"},
            "Config": {"Image": "nginx:1.27", "Env": []},
            "HostConfig": {},
            "NetworkSettings": {"Networks": {}},
        },
    ]
    _, _, find, docker = _stateful_docker(*origs)
    guard = {"kind": "snapshot", "snapshots": [{"name": "before-whole-app-damaged"}]}
    wb_path = Path(app_way_back.WAY_BACK_FILE)

    def damage_before_remember(*a, **kw):
        wb_path.write_bytes(payload)
        return None

    monkeypatch.setattr(container_mutator, "_docker_request", docker)
    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(container_mutator, "check_port_available", lambda *a, **kw: True)
    monkeypatch.setattr(safe_update, "inspect", lambda ref: dict(find(ref) or {}))
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: guard)
    monkeypatch.setattr(safe_update, "wait_for_parts", damage_before_remember)
    monkeypatch.setattr(docker_updates, "pull_app_images", lambda *a, **kw: {})
    monkeypatch.setattr(
        docker_updates,
        "update_single_container",
        lambda name, keep_backup=True, *a, **kw: {
            **container_mutator.recreate_container(name, keep_backup=keep_backup),
            "was_running": True,
        },
    )

    with pytest.raises(RuntimeError, match="saved ways back"):
        whole_app.run_app_update("job", "stack", ["db", "web"])

    assert wb_path.read_bytes() == payload
    assert _corrupt_siblings(wb_path) == []
    assert no_drops == []
    left = journal.left()
    assert set(left) == {"db", "web"}
    assert all(left[n].get("needs_recovery") is True and left[n].get("keep_data") is True for n in ("db", "web"))


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_forget_restored_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, mode):
    from pathlib import Path

    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    saved = {
        "at": 100,
        "until": 2_000_000_000,
        "parts": [{"target_name": "other", "old_id": "9" * 64, "new_id": "8" * 64}],
    }
    monkeypatch.setattr(app_way_back, "atomic_write_json", lambda *a, **kw: pytest.fail("must not write"))

    with pytest.raises(RuntimeError, match="saved ways back"):
        app_way_back.forget_restored("other", saved, {"other"})
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


@pytest.mark.parametrize("mode", _DAMAGED_WAY_BACK_MODES)
def test_forget_fails_closed_on_corrupt_or_unreadable_way_back(monkeypatch, no_drops, mode):
    from pathlib import Path

    content = _damage_way_back(monkeypatch, mode)
    path = Path(app_way_back.WAY_BACK_FILE)
    inspected = {
        "at": 100,
        "until": 2_000_000_000,
        "parts": [{"target_name": "other", "old_id": "9" * 64, "new_id": "8" * 64}],
    }
    monkeypatch.setattr(app_way_back, "drop_old", lambda *a, **kw: pytest.fail("must not delete containers"))
    monkeypatch.setattr(app_way_back, "atomic_write_json", lambda *a, **kw: pytest.fail("must not write"))

    with pytest.raises(RuntimeError, match="saved ways back"):
        app_way_back._forget({"other": inspected})
    assert no_drops == []
    assert path.read_bytes() == content
    assert _corrupt_siblings(path) == []


def test_forget_skips_write_when_nothing_changed(monkeypatch, no_drops):
    from pathlib import Path

    path = Path(app_way_back.WAY_BACK_FILE)
    inspected = {
        "at": 100,
        "until": 2_000_000_000,
        "parts": [{"target_name": "jellyfin", "old_id": "a" * 64, "new_id": "b" * 64}],
    }
    with monkeypatch.context() as patch:
        patch.setattr(app_way_back, "atomic_write_json", lambda *a, **kw: pytest.fail("must not write"))
        app_way_back._forget({"jellyfin": inspected})
    assert not path.exists()

    part = {"target_name": "jellyfin", "old_id": "a" * 64, "new_id": "b" * 64}
    app_way_back.remember_way_back("jellyfin", [part], now=100)
    saved = app_way_back.saved_records(app_way_back.WAY_BACK_FILE)["jellyfin"]
    journal.note("jellyfin", backup_id="a" * 64)
    with monkeypatch.context() as patch:
        patch.setattr(app_way_back, "drop_old", lambda *a, **kw: pytest.fail("must not delete containers"))
        patch.setattr(app_way_back, "atomic_write_json", lambda *a, **kw: pytest.fail("must not write"))
        app_way_back._forget({"jellyfin": saved})
    assert no_drops == []
    assert "jellyfin" in app_way_back.saved_records(app_way_back.WAY_BACK_FILE)

    journal.end("jellyfin")
    dropped = []
    monkeypatch.setattr(app_way_back, "drop_old", lambda parts: dropped.extend(p["old_id"] for p in parts))
    app_way_back._forget({"jellyfin": saved})
    assert dropped == ["a" * 64]
    assert app_way_back.saved_records(app_way_back.WAY_BACK_FILE) == {}
