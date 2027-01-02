"""Companion must keep the old guests and recovery helper safe until Docker takes over."""

import pytest

from backend import legacy_names
from backend.api import system
from backend.errors import ApiError
from backend.services import lxc_host, lxc_update, self_updater
from tests.test_revert_update import FakeDocker

HELPER = "kiboto-self-updater"
HELPERS = (HELPER, legacy_names.OLD_SELF_UPDATER)
HELPER_ID = "a" * 64
MOUNT = {"Destination": "/app/data", "Source": "/host/data", "RW": True, "Type": "bind"}


class Engine(FakeDocker):
    def __init__(self):
        super().__init__()
        self.mounts = [MOUNT]
        self.helpers = {}
        self.create = 201
        self.start = 204
        self.remove = 204

    def __call__(self, method, path, body=None, timeout=30.0):
        self.calls.append((method, path, body))
        for name in HELPERS:
            if method == "GET" and path == f"/containers/{name}/json":
                return self.helpers.get(name, (404, {}))
        if method == "GET" and path == "/containers/companion/json":
            return 200, {"Id": "trial", "Image": "sha256:new", "Mounts": self.mounts}
        if method == "DELETE":
            return self.remove, {}
        if path == f"/containers/create?name={HELPER}":
            return self.create, {"Id": "b" * 64}
        if path.endswith("/start"):
            return self.start, {}
        self.calls.pop()
        return super().__call__(method, path, body, timeout)

    def helper(self, name, status):
        info = {
            "Id": HELPER_ID,
            "Name": "/" + name,
            "State": {"Status": status, "Running": status == "running"},
            "Config": {"Cmd": ["python3", "-m", "backend.services.self_updater", "--apply"]},
        }
        self.helpers[name] = 200, info


@pytest.fixture
def engine(monkeypatch, tmp_path):
    docker = Engine()
    monkeypatch.setattr(system.config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(lxc_host, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(lxc_host, "companion_records", lambda: [])
    monkeypatch.setattr(lxc_update, "_pending", None)
    monkeypatch.setattr(self_updater, "_docker_request", docker)
    monkeypatch.setattr(system, "machines_first", lambda: pytest.fail("VMs stopped before Docker took over"))
    return docker


@pytest.mark.parametrize("restore", [None, "saved"])
@pytest.mark.parametrize("fault", ["absent", "readonly", "create", "start"])
def test_failed_launch_leaves_virtual_machines_running(engine, restore, fault):
    if fault == "absent":
        engine.mounts = []
    if fault == "readonly":
        engine.mounts = [dict(MOUNT, RW=False)]
    if fault == "create":
        engine.create = 409  # another process got the name after the check
    if fault == "start":
        engine.start = 500
    try:
        assert not system._replace_companion("image", "companion", restore)
    except ApiError as error:
        assert error.status_code == 409
    if fault in ("absent", "readonly"):
        assert all(method == "GET" for method, _, _ in engine.calls)
    assert lxc_update._pending is None


def test_an_update_during_trial_health_checks_leaves_recovery_running(engine, tmp_path, monkeypatch):
    refusals = []

    checks = []

    def health(cid, dwell=None, *, require_ready=False):
        checks.append((cid, require_ready))
        if cid == "cur123":
            return require_ready, "original ready"
        engine.helper(HELPER, "running")
        before = len(engine.calls)
        with pytest.raises(ApiError) as error:
            system._replace_companion("second", "companion")
        refusals.append((error.value.status_code, engine.calls[before:]))
        return False, "unhealthy"

    monkeypatch.setattr(self_updater, "_wait_until_healthy", health)
    monkeypatch.setattr(self_updater.time, "sleep", lambda secs: None)
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto-toolkit", "image", data_dir=str(tmp_path))
    # The rollback catches exceptions in the health probe, so assert outside it.
    assert checks == [("new123456789", False), ("cur123", True)]
    [(status, calls)] = refusals
    assert status == 409 and calls and all(method == "GET" for method, _, _ in calls)
    assert self_updater.last_update_result(str(tmp_path))["result"] == "rolled_back"
    assert ("POST", "/containers/cur123/start", None) in engine.calls


@pytest.mark.parametrize("name", HELPERS)
@pytest.mark.parametrize("status", ["created", "running", "restarting", "paused", "unknown"])
def test_spawn_never_displaces_a_possible_owner(engine, name, status):
    engine.helper(name, status)
    assert not self_updater.spawn_self_updater("image", "companion")
    assert all(method == "GET" for method, _, _ in engine.calls)


@pytest.mark.parametrize("name", HELPERS)
@pytest.mark.parametrize("status", ["exited", "dead"])
def test_only_confirmed_stale_helpers_are_removed_by_id_without_force(engine, name, status):
    engine.helper(name, status)
    assert self_updater.spawn_self_updater("image", "companion")
    changes = [(m, p) for m, p, _ in engine.calls if m != "GET"]
    assert changes == [
        ("DELETE", f"/containers/{HELPER_ID}"),
        ("POST", f"/containers/create?name={HELPER}"),
        ("POST", f"/containers/{'b' * 64}/start"),
    ]


@pytest.mark.parametrize("fault", ["unreachable", "invalid", "foreign", "id", "running", "conflict"])
def test_uncertain_helper_is_never_forced_out(engine, fault):
    engine.helper(HELPER, "exited")
    _, helper = engine.helpers[HELPER]
    if fault == "unreachable":
        engine.helpers[HELPER] = 503, {}
    if fault == "invalid":
        engine.helpers[HELPER] = 200, []
    if fault == "foreign":
        helper["Config"]["Cmd"] = ["other"]
    if fault == "id":
        helper["Id"] = ""
    if fault == "running":
        helper["State"]["Running"] = True
    if fault == "conflict":
        engine.remove = 409  # started between inspection and removal
    assert not self_updater.spawn_self_updater("image", "companion")
    changes = [(m, p) for m, p, _ in engine.calls if m != "GET"]
    assert changes == ([("DELETE", f"/containers/{HELPER_ID}")] if fault == "conflict" else [])


@pytest.mark.parametrize("fault", ["active", "mount", "create", "start"])
def test_light_machine_stop_is_guarded_and_undone_on_failed_handoff(engine, monkeypatch, fault):
    from backend.services import update_held

    actions = []
    monkeypatch.setattr(lxc_host, "companion_records", lambda: [{"spec": {"name": "web"}}])
    monkeypatch.setattr(lxc_host, "state_of", lambda name: "stopped")
    monkeypatch.setattr(update_held, "stop_for_update", lambda: actions.append("stop") or ["web"])
    monkeypatch.setattr(update_held, "start_again", lambda names: actions.extend(names))
    if fault == "active":
        engine.helper(HELPER, "running")
    if fault == "mount":
        engine.mounts = []
    if fault == "create":
        engine.create = 409
    if fault == "start":
        engine.start = 500
    try:
        assert not system._replace_companion("image", "companion", stop_machines=True)
    except ApiError as error:
        assert error.status_code == 409
    assert actions == ([] if fault in ("active", "mount") else ["stop", "web"])


def test_verified_mount_replaced_before_launch(engine):
    assert not self_updater.spawn_self_updater("image", "companion", verified_data="/old/data")
    assert all(method == "GET" for method, _, _ in engine.calls)


def test_lost_start_reply_when_docker_started_the_helper_keeps_light_machines_off(engine, monkeypatch):
    from backend.services import update_held

    monkeypatch.setattr(update_held, "stop_for_update", lambda: ["web"])
    monkeypatch.setattr(update_held, "start_again", lambda names: pytest.fail("restarted during the update"))
    monkeypatch.setattr(system.threading.Thread, "start", lambda thread: None)
    cid = "b" * 64

    def docker(method, path, **kwargs):
        if path == f"/containers/{cid}/start":
            raise TimeoutError("response lost")
        if path == f"/containers/{cid}/json":
            return 200, {"Id": cid, "State": {"Running": True}}
        return engine(method, path, **kwargs)

    monkeypatch.setattr(self_updater, "_docker_request", docker)
    assert system._replace_companion("image", "companion", stop_machines=True)


@pytest.mark.parametrize("fault", ["stuck", "unknown", "untracked", "success"])
def test_original_needs_orderly_shutdown_before_snapshot(tmp_path, engine, monkeypatch, fault):
    from backend.services import data_snapshot

    data = str(tmp_path)
    app = self_updater._Swap("companion", "cur123", data_identity=self_updater._data_identity(data))
    calls = []

    def docker(method, path, **kwargs):
        calls.append(path)
        if "/top?" in path:
            if fault == "unknown":
                return 503, {}
            rows = [["1", "python3"]]
            if fault == "untracked":
                rows.append(["21", "qemu-system-x86"])
            return 200, {"Processes": rows}
        if path == "/containers/cur123/json" and fault == "stuck":
            return 200, {"Id": "cur123", "State": {"Running": True, "Pid": 42}}
        return engine(method, path, **kwargs)

    monkeypatch.setattr(self_updater, "_docker_request", docker)
    monkeypatch.setattr(self_updater, "_wait_until_healthy", lambda *a, **kw: (True, "ok"))
    if fault == "success":
        self_updater._stop_for_replacement(app, "image", data, False)
    else:
        with pytest.raises(SystemExit):
            self_updater._stop_for_replacement(app, "image", data, False)
    stops = [path for path in calls if "/stop?" in path]
    if fault in ("unknown", "untracked"):
        assert not stops
    else:
        assert stops == ["/containers/cur123/stop?t=-1&signal=SIGTERM"]
        assert "/containers/cur123/json" in calls
    assert not data_snapshot.list_snapshots(data)


@pytest.mark.parametrize("shutdown", [False, True])
def test_helper_preflight_failure_recovers_autostart_only_after_exit(engine, monkeypatch, shutdown):
    from tests.test_update_held import Machines

    box = Machines(monkeypatch, {"web": "running", "db": "running", "off": "stopped"}, autostart={"web", "off"})
    workers = []
    monkeypatch.setattr(system.Z_STATE, "shutting_down", False)
    monkeypatch.setattr(system.threading.Thread, "start", lambda thread: workers.append(thread))
    assert system._replace_companion("image", "companion", stop_machines=True)
    assert box.stopped == ["db", "web"] and not box.started
    engine.helper(HELPER, "running")
    events = iter(["unreachable", "exit"])

    def advance(seconds):
        assert not box.started
        if next(events) == "unreachable":
            engine.helpers[HELPER] = 503, {}
        else:
            engine.helpers.clear()
            system.Z_STATE.shutting_down = shutdown

    monkeypatch.setattr(system.time, "sleep", advance)
    [watcher] = workers
    watcher.run()
    assert box.started == ([] if shutdown else ["web"])


@pytest.mark.parametrize("outcome", ["shutdown", "save", "stuck", "killed", "missing", "mount", "lost"])
def test_owner_finishes_guests_before_docker_stop(engine, tmp_path, monkeypatch, outcome):
    import json
    import threading
    from unittest.mock import Mock

    from backend.api import vms
    from backend.services import vm_qemu, vm_save, vm_start_checks, vm_store

    folder = str(tmp_path)
    records = [{"id": name, "ram_gb": 32, "state": "running"} for name in ("router", "work")]
    (tmp_path / "vms.json").write_text(json.dumps(records))
    handles = {vm["id"]: Mock(poll=Mock(return_value=None)) for vm in records}
    if outcome == "missing":
        handles["router"] = None
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {k: {"proc": p} for k, p in handles.items()})
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: records)
    monkeypatch.setattr(system.Z_STATE, "shutting_down", False)
    actions = []
    workers = []
    start = threading.Thread.start

    def capture(thread):
        workers.append(thread)

    def shutdown(**kwargs):
        assert kwargs == {"turn_off": False, "keep_own_units": True}
        assert vms.VM_START_LOCK.locked()
        for vm in records:
            if outcome == "stuck" and vm["id"] == "work":
                continue
            actions.append(vm["id"])
            handles[vm["id"]].poll.return_value = -9 if outcome == "killed" else 0
            vm.update(state="stopped", start_again=True)
            if outcome == "save":
                vm["loadvm_next_start"] = vm_save.SAVED
        return {"shut_down": [] if outcome == "save" else actions.copy(), "turned_off": []}

    monkeypatch.setattr(vm_qemu, "shut_down_all", shutdown)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda name: handles[name].poll() is None)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *args: None)
    monkeypatch.setattr(vm_qemu, "_get_qemu_vnc_port", lambda *args: 5901)

    def restart(vm, port):
        assert vms.VM_START_LOCK.locked()
        actions.append("resume " + vm["id"])
        return True, None

    monkeypatch.setattr(vm_start_checks, "start_problem", lambda *a: None)
    monkeypatch.setattr(vm_qemu, "_start_qemu", restart)
    monkeypatch.setattr(threading.Thread, "start", capture)
    assert system._replace_companion("image", "companion")
    monkeypatch.setattr(threading.Thread, "start", start)
    body = next(b for m, p, b in engine.calls if "/create?" in p)
    [entry] = body["Env"]
    key, value = entry.split("=", 1)
    monkeypatch.setenv(key, value)
    engine.helper(HELPER, "running")

    def docker(method, path, **kwargs):
        if "/top?" in path:
            rows = [["1", "python3"]]
            rows.extend(["22", "qemu-system-x86"] for proc in handles.values() if not proc or proc.poll() is None)
            return 200, {"Processes": rows}
        if "/stop?" in path:
            assert vms.VM_START_LOCK.locked()
            actions.append("stop")
            if outcome == "lost":
                return 500, {}
            system.Z_STATE.shutting_down = True
        return engine(method, path, **kwargs)

    monkeypatch.setattr(self_updater, "_docker_request", docker)
    monkeypatch.setattr(self_updater, "_wait_until_healthy", lambda *a, **kw: (True, "ok"))
    app = self_updater._Swap("companion", "cur123", data_identity=self_updater._data_identity(folder))
    [worker] = workers
    worker.start()
    try:
        if outcome == "mount":
            app.data_identity = (0, 0)
        if outcome in ("shutdown", "save"):
            self_updater._stop_for_replacement(app, "image", folder, False)
        else:
            with pytest.raises(SystemExit):
                self_updater._stop_for_replacement(app, "image", folder, False)
    finally:
        engine.helpers.clear()
        worker.join(5)
    assert not worker.is_alive() and not vms.VM_START_LOCK.locked()
    expected = {
        "shutdown": ["router", "work", "stop"],
        "save": ["router", "work", "stop"],
        "mount": [],
        "missing": [],
        "stuck": ["router", "resume router"],
        "killed": ["router", "work", "resume router", "resume work"],
        "lost": ["router", "work", "stop", "resume router", "resume work"],
    }[outcome]
    assert actions == expected


@pytest.mark.parametrize(
    "fault",
    ["denied", "lost", "gateway", "started", "restarting", "pid", "foreign", "name", "cmd", "conflict"],
)
def test_proxy_denial_releases_light_machines_only_after_removing_our_unused_helper(engine, monkeypatch, fault):
    from tests.test_update_held import Machines

    box = Machines(monkeypatch, {"web": "running"}, autostart={"web"})
    workers = []
    monkeypatch.setattr(system.threading.Thread, "start", lambda thread: workers.append(thread))
    cid = "b" * 64
    deleted = []

    def docker(method, path, **kwargs):
        if path == f"/containers/{cid}/start":
            engine.helper(HELPER, "created")
            _, info = engine.helpers[HELPER]
            info["Id"] = cid
            info["Config"]["Cmd"] = engine.calls[-1][2]["Cmd"]
            info["State"].update(Pid=0, StartedAt="0001-01-01T00:00:00Z", Restarting=False)
            if fault == "lost":
                raise TimeoutError("start still pending")
            if fault == "gateway":
                return 503, {"message": "proxy unavailable"}
            if fault == "started":
                info["State"]["StartedAt"] = "2026-01-01T00:00:00Z"
            if fault == "restarting":
                info["State"]["Restarting"] = True
            if fault == "pid":
                info["State"]["Pid"] = 42
            if fault == "foreign":
                info["Id"] = HELPER_ID
            if fault == "name":
                info["Name"] = "/other-helper"
            if fault == "cmd":
                info["Config"]["Cmd"] = ["other"]
            return 403, {"message": "start refused"}
        if path == f"/containers/{cid}/json":
            return engine.helpers[HELPER]
        if method == "DELETE":
            deleted.append(path)
            if fault == "conflict":
                return 409, {}
            engine.helpers.clear()
            return 204, {}
        return engine(method, path, **kwargs)

    monkeypatch.setattr(self_updater, "_docker_request", docker)
    if fault == "denied":
        assert not system._replace_companion("image", "companion", stop_machines=True)
        assert box.stopped == box.started == ["web"]
        assert not workers and lxc_update._pending is None and not self_updater.helper_active()
        monkeypatch.setattr(self_updater, "_docker_request", engine)
        assert system._replace_companion("image", "companion", stop_machines=True)
        assert box.stopped == ["web", "web"] and len(workers) == 1
    else:
        with pytest.raises(ApiError):
            system._replace_companion("image", "companion", stop_machines=True)
        assert not box.started and len(workers) == 1 and self_updater.helper_active()
    assert deleted == ([f"/containers/{cid}"] if fault in ("denied", "conflict") else [])


def test_unknown_start_keeps_light_machine_recovery_until_exit(engine, monkeypatch):
    from tests.test_update_held import Machines

    box = Machines(monkeypatch, {"web": "running"}, autostart={"web"})
    workers = []
    monkeypatch.setattr(system.Z_STATE, "shutting_down", False)
    monkeypatch.setattr(system.threading.Thread, "start", lambda thread: workers.append(thread))

    def docker(method, path, **kwargs):
        if path == f"/containers/{'b' * 64}/start":
            engine.helper(HELPER, "created")
            raise TimeoutError("start still pending")
        return engine(method, path, **kwargs)

    monkeypatch.setattr(self_updater, "_docker_request", docker)
    with pytest.raises(ApiError):
        system._replace_companion("image", "companion", stop_machines=True)
    assert not box.started
    engine.helpers.clear()
    [watcher] = workers
    watcher.run()
    assert box.started == ["web"]


def test_expired_request_cannot_stop_guests_after_waiting_for_a_launch(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from backend.fsutil import write_data_json

    token = "a" * 32
    name = self_updater._guest_file(token)
    write_data_json(str(tmp_path), name, {"guests": 1})
    active = [True]
    monkeypatch.setattr(system.Z_STATE, "shutting_down", False)
    monkeypatch.setattr(self_updater, "helper_active", lambda: active[0])
    monkeypatch.setattr(self_updater, "_finish_guests", lambda *a: pytest.fail("the helper exited"))

    @contextmanager
    def launch():
        (tmp_path / name).unlink()
        active[0] = False
        yield

    self_updater.watch_handoff(str(tmp_path), token, launch(), [])
    assert not (tmp_path / name).exists()


@pytest.mark.parametrize("finished", [True, False])
def test_serial_saves_can_outlast_the_old_docker_timeout(tmp_path, engine, monkeypatch, finished):
    from backend.fsutil import write_data_json

    folder = str(tmp_path)
    token = "e" * 32
    clock = [0]
    monkeypatch.setenv("KIBOTO_GUEST_HANDOFF", token)
    monkeypatch.setattr(self_updater.time, "monotonic", lambda: clock[0])
    counts = iter([2, 0])
    monkeypatch.setattr(self_updater, "_qemu_count", lambda *a, **kw: next(counts))

    def advance(seconds):
        clock[0] += 700
        reply = {"ready": True} if finished and clock[0] == 1400 else {"saving": True}
        write_data_json(folder, self_updater._guest_file(token), reply)

    monkeypatch.setattr(self_updater.time, "sleep", advance)
    if finished:
        self_updater._prepare_original("cur123", folder)
        assert clock == [1400]
    else:
        with pytest.raises(self_updater._UpdateFailed):
            self_updater._prepare_original("cur123", folder)
    assert not any("/stop?" in path for _, path, _ in engine.calls)
