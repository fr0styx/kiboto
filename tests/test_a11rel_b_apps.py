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
    rec = app_way_back.read_json(app_way_back.WAY_BACK_FILE, {})["jellyfin"]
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
    parts = app_way_back.read_json(app_way_back.WAY_BACK_FILE, {})["paperless"]["parts"]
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
    assert app_way_back.read_json(app_way_back.WAY_BACK_FILE, {}) == {}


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
    monkeypatch.setattr(container_mutator, "docker_request", lambda *a, **k: (204, {}))
    monkeypatch.setattr("backend.services.docker_updates.mark_update_pending", lambda name: None, raising=False)
    app_way_back.put_back([{"target_name": "immich", "old_id": "o", "new_id": "n", "backup_name": "immich.backup.1"}])
    assert journal._notes() == {}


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
    saved = app_way_back.read_json(app_way_back.WAY_BACK_FILE)["jellyfin"]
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
    record = app_way_back.read_json(app_way_back.WAY_BACK_FILE)["shop"]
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
