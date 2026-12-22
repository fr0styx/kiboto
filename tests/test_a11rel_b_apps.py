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
        journal.note(part, app="paperless", backup_id=old, target_name=part, was_running=True)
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
    journal.note("jellyfin", backup_id="old123456789abc", target_name="jellyfin")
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


def test_a_note_that_cannot_be_written_is_only_logged(monkeypatch, tmp_path):
    monkeypatch.setattr(journal, "_file", lambda: str(tmp_path / "no-such-folder" / "notes.json"))
    journal.note("jellyfin", backup_id="x")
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
