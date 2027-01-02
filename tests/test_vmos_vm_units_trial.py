"""Virtual machines in their own units on Kiboto OS, as a trial in a real Kiboto OS machine found them:

- a machine on a bridge gets a tap device of the account QEMU runs as (kiboto-vm), where one of
  the web user's made QEMU fall back to NAT ("could not configure /dev/net/tun");
- the machine's socket folder is made 2770 without a chmod that has the set-group-id bit (refused
  under kiboto.service's RestrictSUIDSGID=yes, which sent the sockets to /tmp in silence);
- Force off ends a machine in its own unit through the root service and says "stopped" only once
  its process is gone.
"""

import os
import stat
import subprocess
import types
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, current_thread

import pytest

from backend import door
from backend.services import ha_folders, host_door, vm_qemu, vm_store, vm_unit

VM_UID, WEB_UID = 990, 991


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))


# --- B1: the tap device belongs to the account QEMU runs as ---------------------------------------
@pytest.fixture
def tap_host(monkeypatch, audit):
    from backend import proc

    state = {"ran": [], "there": set(), "uid": VM_UID, "user": vm_unit.VM_USER}
    monkeypatch.setattr(
        proc,
        "run_bounded",
        lambda cmd, **kw: state["ran"].append(cmd[1:]) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: p == "/sys/class/net/br0/bridge")
    monkeypatch.setattr(host_door.os.path, "exists", lambda p: p in state["there"])
    monkeypatch.setattr(vm_unit, "machine_user", lambda: state["user"])
    monkeypatch.setattr(host_door, "_tap_uid", lambda name: state["uid"])
    uids = {vm_unit.VM_USER: VM_UID, host_door.USER: WEB_UID}
    monkeypatch.setattr(host_door.pwd, "getpwnam", lambda n: types.SimpleNamespace(pw_uid=uids[n]))
    return state


def _tap(**args):
    return host_door.handle({"op": "vm.tap", "args": {"name": "kbt0123abcd", "bridge": "br0", **args}}, 0)


def test_a_new_tap_belongs_to_the_machines_own_user(tap_host):
    assert _tap()["ok"]
    assert tap_host["ran"][0] == ["tuntap", "add", "dev", "kbt0123abcd", "mode", "tap", "user", "kiboto-vm"]
    assert tap_host["ran"][1][-2:] == ["master", "br0"] and tap_host["ran"][2][-1] == "up"


def test_a_tap_of_the_right_user_is_only_attached_again(tap_host):
    tap_host["there"].add("/sys/class/net/kbt0123abcd")
    assert _tap()["ok"]
    assert [step[:2] for step in tap_host["ran"]] == [["link", "set"], ["link", "set"]]


def test_a_tap_left_for_the_web_user_is_made_again_for_the_machine(tap_host):
    tap_host["there"].add("/sys/class/net/kbt0123abcd")
    tap_host["uid"] = WEB_UID
    assert _tap()["ok"]
    assert tap_host["ran"][0] == ["link", "del", "dev", "kbt0123abcd"]
    assert tap_host["ran"][1][-2:] == ["user", "kiboto-vm"] and len(tap_host["ran"]) == 4


def test_without_the_machines_account_the_tap_is_the_web_users(tap_host):
    tap_host["user"] = host_door.USER
    assert _tap()["ok"] and tap_host["ran"][0][-1] == "kiboto"
    tap_host["ran"].clear()
    tap_host["user"] = "root"  # Kiboto as root: the door's taps are still never root's
    assert _tap()["ok"] and tap_host["ran"][0][-1] == "kiboto"


def test_the_tap_owner_is_never_any_other_account(tap_host):
    tap_host["user"] = "mallory"
    reply = _tap()
    assert reply["ok"] is False and "user" in reply["error"] and tap_host["ran"] == []
    assert (
        host_door.handle({"op": "vm.tap", "args": {"name": "kbt0123abcd", "bridge": "br0", "user": "x"}}, 0)["ok"]
        is False
    )  # the caller names no account


def test_the_tap_owner_is_read_from_the_device(tmp_path):
    (tmp_path / "kbt0123abcd").mkdir()
    (tmp_path / "kbt0123abcd" / "owner").write_text("990\n")
    assert host_door._tap_uid("kbt0123abcd", str(tmp_path)) == 990
    assert host_door._tap_uid("kbt00000000", str(tmp_path)) == -1


def test_the_machines_user_is_the_one_its_unit_runs_as(monkeypatch):
    import pwd

    from backend.services import web_user

    monkeypatch.setattr(web_user, "is_on", lambda drop_in=web_user.DROP_IN: False)
    assert vm_unit.machine_user() == "root"
    monkeypatch.setattr(web_user, "is_on", lambda drop_in=web_user.DROP_IN: True)
    monkeypatch.setattr(pwd, "getpwnam", lambda n: types.SimpleNamespace(pw_uid=VM_UID))
    assert vm_unit.machine_user() == "kiboto-vm"

    def missing(name):
        raise KeyError(name)

    monkeypatch.setattr(pwd, "getpwnam", missing)
    assert vm_unit.machine_user() == "kiboto"


# --- B2: the socket folder, never through a chmod with the set-group-id bit -----------------------
@pytest.fixture
def no_setgid_chmod(monkeypatch):
    """kiboto.service's RestrictSUIDSGID=yes: a chmod whose mode has S_ISGID is refused."""
    calls = []
    real = os.chmod

    def chmod(path, mode, *a, **k):
        calls.append((str(path), mode))
        if mode & (stat.S_ISGID | stat.S_ISUID):
            raise PermissionError(1, "Operation not permitted", str(path))
        return real(path, mode, *a, **k)

    monkeypatch.setattr(vm_unit.os, "chmod", chmod)
    return calls


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    shared = tmp_path / "kiboto-vms"
    shared.mkdir(mode=0o770)
    monkeypatch.setattr(vm_unit, "VM_RUN_DIR", str(shared))
    return shared


def test_the_shared_socket_folder_comes_out_group_writable_without_a_chmod(run_dir, no_setgid_chmod):
    old = os.umask(0o022)
    try:
        path = vm_unit.vm_socket_dir("vm1")
    finally:
        os.umask(old)
    assert path == os.path.realpath(run_dir / "vm1")
    assert stat.S_IMODE(os.stat(path).st_mode) & 0o770 == 0o770
    assert no_setgid_chmod == []
    assert os.umask(0o022) == 0o022  # the process's umask is back


def _with_setgid(monkeypatch, paths):
    """Linux hands a folder's set-group-id bit on to a folder made in it; this Mac does not."""
    real_lstat, real_stat = os.lstat, os.stat

    def add(fn):
        def inner(p, *a, **k):
            st = fn(p, *a, **k)
            if os.fspath(p) in paths:
                return types.SimpleNamespace(st_mode=st.st_mode | stat.S_ISGID, st_uid=st.st_uid)
            return st

        return inner

    monkeypatch.setattr(vm_unit.os, "lstat", add(real_lstat))
    monkeypatch.setattr(vm_unit.os, "stat", add(real_stat))


def test_under_a_setgid_folder_the_bit_comes_from_the_parent_and_is_kept(run_dir, no_setgid_chmod, monkeypatch):
    base = os.path.realpath(run_dir)
    _with_setgid(monkeypatch, {base, os.path.join(base, "vm1")})
    assert vm_unit.vm_socket_dir("vm1") == os.path.join(base, "vm1")
    assert no_setgid_chmod == []


def test_a_folder_without_the_parents_bit_falls_back_to_tmp_and_says_so(run_dir, no_setgid_chmod, monkeypatch, caplog):
    base = os.path.realpath(run_dir)
    _with_setgid(monkeypatch, {base})  # the folder made in it never has the bit
    assert vm_unit.vm_socket_dir("vm1") == "/tmp"
    assert "sockets go to /tmp" in caplog.text and no_setgid_chmod == []


def test_an_old_empty_folder_with_the_wrong_rights_is_made_again(run_dir, no_setgid_chmod):
    old = run_dir / "vm1"
    old.mkdir()
    os.chmod(old, 0o750)  # as an earlier Kiboto left it (2750, its chmod refused)
    no_setgid_chmod.clear()
    path = vm_unit.vm_socket_dir("vm1")
    assert path == os.path.realpath(old) and stat.S_IMODE(os.stat(path).st_mode) & 0o770 == 0o770
    assert no_setgid_chmod == []


def test_an_old_folder_with_something_in_it_is_left_and_said(run_dir, no_setgid_chmod, caplog):
    old = run_dir / "vm1"
    old.mkdir()
    (old / "vm1-qmp.sock").write_text("")
    os.chmod(old, 0o750)
    assert vm_unit.vm_socket_dir("vm1") == "/tmp"
    assert (old / "vm1-qmp.sock").exists() and "could not be made" in caplog.text


def test_the_shared_mode_rule():
    d = stat.S_IFDIR
    assert vm_unit.shared_mode_ok(d | 0o2770, d | 0o2770)
    assert vm_unit.shared_mode_ok(d | 0o770, d | 0o770)
    assert not vm_unit.shared_mode_ok(d | 0o770, d | 0o2770)  # the sockets would lose the group
    assert not vm_unit.shared_mode_ok(d | 0o2750, d | 0o2770)  # QEMU could not make its sockets
    assert not vm_unit.shared_mode_ok(stat.S_IFLNK | 0o2770, d | 0o2770)


def test_ha_folders_never_chmod_a_set_group_id_folder_without_root(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ha_folders.os, "chmod", lambda p, m: calls.append((str(p), m)))
    folder = tmp_path / "made"
    folder.mkdir()
    like = types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o2775)
    real_stat = os.stat
    inherited = {"bit": stat.S_ISGID}

    def fake_stat(p, *a, **k):
        st = real_stat(p, *a, **k)
        return types.SimpleNamespace(st_mode=st.st_mode | inherited["bit"]) if str(p) == str(folder) else st

    monkeypatch.setattr(ha_folders.os, "stat", fake_stat)
    monkeypatch.setattr(ha_folders.os, "geteuid", lambda: 991)
    ha_folders._rights_like(str(folder), like)
    mine = [c for c in calls if c[0] == str(folder)]
    assert mine == []  # the root service gives it the rights after
    inherited["bit"] = 0
    ha_folders._rights_like(str(folder), like)
    assert [c for c in calls if c[0] == str(folder)] == [(str(folder), 0o775)]
    monkeypatch.setattr(ha_folders.os, "geteuid", lambda: 0)
    ha_folders._rights_like(str(folder), like)
    assert calls[-1] == (str(folder), 0o2775)  # root: exactly the shared folder's


# --- B3: Force off on a machine in its own unit ----------------------------------------------------
class Run:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def __call__(self, cmd, timeout=30):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.rc, stdout="", stderr="Unit not loaded." if self.rc else "")


def test_the_root_service_ends_the_machines_unit():
    run = Run()
    assert vm_unit.end_here("vm1", True, run=run) is True
    vm_unit.end_here("vm1", False, run=run)
    assert run.calls == [
        ["systemctl", "kill", "--signal=SIGKILL", "kiboto-vm-vm1.service"],
        # Force off: once the unit is down it is not left listed as a failed unit of the system
        ["systemctl", "show", "-p", "ActiveState", "--value", "kiboto-vm-vm1.service"],
        ["systemctl", "reset-failed", "kiboto-vm-vm1.service"],
        ["systemctl", "kill", "--signal=SIGTERM", "kiboto-vm-vm1.service"],
    ]
    with pytest.raises(ValueError, match="not loaded"):
        vm_unit.end_here("vm1", True, run=Run(rc=1))
    with pytest.raises(ValueError):
        vm_unit.end_here("../x", True, run=run)


def test_a_unit_still_going_down_after_force_off_is_not_reset(monkeypatch):
    monkeypatch.setattr(vm_unit, "wait_unit_gone", lambda unit, run, *_a, **_kw: False)
    run = Run()
    assert vm_unit.end_here("vm1", True, run=run) is True
    assert not [c for c in run.calls if c[:2] == ["systemctl", "reset-failed"]]


def test_the_door_ends_a_unit_only_with_exactly_its_arguments(audit, monkeypatch):
    ended = []
    monkeypatch.setattr(vm_unit, "end_here", lambda vm_id, force: ended.append((vm_id, force)) or True)
    assert host_door.handle({"op": "vm.end_unit", "args": {"vm_id": "vm1", "force": True}}, 991)["ok"]
    assert host_door.handle({"op": "vm.end_unit", "args": {"vm_id": "vm1", "force": "yes"}}, 991)["ok"] is False
    assert host_door.handle({"op": "vm.end_unit", "args": {"vm_id": "vm1"}}, 991)["ok"] is False
    assert ended == [("vm1", True)]
    calls = []
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, a)))
    vm_unit.end("vm1", True)
    assert calls == [("vm.end_unit", {"vm_id": "vm1", "force": True})]


@pytest.fixture
def unit_machine(tmp_path, monkeypatch):
    """vm1 running in its own unit as kiboto-vm, seen from the web user."""
    pid_file = tmp_path / "qemu.pid"
    pid_file.write_text("4242")
    state = {"alive": True, "ended": [], "forgot": [], "killed": []}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"vm1": {"proc": None, "pid": 4242, "unit": True}})
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / name))
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: state["alive"])
    state["in_own_unit"] = vm_qemu.in_own_unit
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: True)
    monkeypatch.setattr(vm_qemu.os, "geteuid", lambda: 991)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id, **kw: state["forgot"].append(vm_id))
    monkeypatch.setattr(vm_qemu, "UNIT_END_POLL", 0)

    def end(vm_id, force):  # the unit's process goes once it is signalled
        state["ended"].append((vm_id, force))
        state["alive"] = False

    monkeypatch.setattr(vm_unit, "end", end)
    state["pid_file"] = pid_file
    return state


def test_force_off_ends_a_unit_machine_through_the_root_service(unit_machine):
    assert vm_qemu._sync_cleanup_qemu_process("vm1", force=True) is True
    assert unit_machine["ended"] == [("vm1", True)] and unit_machine["forgot"] == ["vm1"]
    assert not unit_machine["pid_file"].exists() and "vm1" not in vm_store._RUNNING_QEMU_PROCS


def test_a_unit_machine_that_does_not_go_stays_running(unit_machine, monkeypatch, caplog):
    monkeypatch.setattr(vm_qemu, "UNIT_END_SECS", 0)

    def refused(vm_id, force):
        raise door.DoorError("Unit not loaded.", "value")

    monkeypatch.setattr(vm_unit, "end", refused)
    assert vm_qemu._sync_cleanup_qemu_process("vm1", force=True) is False
    assert "could not be ended" in caplog.text
    assert unit_machine["pid_file"].exists() and unit_machine["forgot"] == []
    assert vm_store._RUNNING_QEMU_PROCS["vm1"]["pid"] == 4242  # still known as running


def test_a_signal_this_process_may_not_send_leaves_it_running(unit_machine, monkeypatch):
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: False)

    def kill(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(vm_qemu.os, "kill", kill)
    assert vm_qemu._sync_cleanup_qemu_process("vm1", force=True) is False

    def gone(pid, sig):
        raise ProcessLookupError(3, "No such process")

    monkeypatch.setattr(vm_qemu.os, "kill", gone)
    assert vm_qemu._sync_cleanup_qemu_process("vm1", force=True) is True and unit_machine["forgot"] == ["vm1"]


def test_force_off_that_did_not_end_it_is_said_and_not_saved_as_stopped(client, auth_headers, tmp_path, monkeypatch):
    import json

    from backend.api import vms as vms_api

    path = tmp_path / "vms.json"
    path.write_text(json.dumps([{"id": "vm-a", "name": "alpha", "state": "running"}]))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda vm_id, force=False: False)
    r = client.post("/api/vms/vm-a/action", json={"action": "force_off"}, headers=auth_headers)
    assert r.status_code == 500 and "could not be turned off" in r.json()["detail"]
    assert json.loads(path.read_text())[0]["state"] == "running"


@pytest.fixture
def shutdown(unit_machine, monkeypatch, tmp_path):
    """A fake clock so stalled guests cannot slow these checks or involve a host."""
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    monkeypatch.setattr(
        vm_qemu, "time", types.SimpleNamespace(monotonic=lambda: now[0], time=lambda: 200 + now[0], sleep=sleep)
    )
    monkeypatch.setattr(vm_qemu, "UNIT_END_POLL", 0.2)
    monkeypatch.setattr(vm_unit, "process_start_ticks", lambda pid: 123)
    machine = {"id": "vm1", "name": "Den", "state": "running", "uptime_seconds": 99}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [machine])
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *args: machine.update(fields) or machine)
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: {"error": "offline"})
    events = []
    monkeypatch.setattr(vm_qemu, "add_event", lambda *args: events.append(args[1]))
    return now, machine, events


@pytest.mark.parametrize("unknown", ["pid_file", "identity", "cgroup"])
def test_restart_preserves_unadopted_guest_of_unknown_ownership(shutdown, unit_machine, monkeypatch, unknown):
    _, machine, events = shutdown
    vm_store._RUNNING_QEMU_PROCS.clear()
    if unknown == "pid_file":
        unit_machine["pid_file"].write_text("")
    elif unknown == "identity":
        monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda *a: None)
    else:
        real_open = open

        def inspect(path, *args, **kwargs):
            if path == "/proc/4242/cgroup":
                raise PermissionError
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(vm_qemu, "in_own_unit", unit_machine["in_own_unit"])
        monkeypatch.setattr(vm_qemu, "open", inspect, raising=False)
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: pytest.fail("unit ownership unknown"))
    monkeypatch.setattr(vm_qemu, "_saved_as_is", lambda *a, **kw: pytest.fail("unit ownership unknown"))
    result = vm_qemu.shut_down_all(wait_secs=1, keep_own_units=True, save=False)
    assert result["still_running"] == ["Den"] and machine["state"] == "running"
    assert not events and not unit_machine["forgot"]


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("when", ["request", "grace", "exit_probe", "signal_probe"])
def test_shutdown_only_acts_on_the_original_run(shutdown, unit_machine, monkeypatch, tracked, when):
    now, machine, events = shutdown
    entries = vm_store._RUNNING_QEMU_PROCS
    if not tracked:
        entries.clear()
    replacement = {"pid": 4242 if tracked else 9898, "unit": True}
    signals = []
    asked = []

    def restart():
        if tracked:
            entries["vm1"] = replacement
        unit_machine["pid_file"].write_text(str(replacement["pid"]))
        machine.update(state="running", uptime_seconds=1)

    def request(vm_id, **kwargs):
        asked.append(vm_id)
        if when == "request":
            restart()
        return when == "grace"

    def sleep(seconds):
        now[0] += seconds
        restart()

    def identity(pid, vm_id):
        if asked and when == "exit_probe":
            restart()
            return False
        return not signals

    def in_unit(pid):
        if when == "signal_probe":
            restart()
        return True

    monkeypatch.setattr(vm_qemu.time, "sleep", sleep)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", identity)
    monkeypatch.setattr(vm_qemu, "in_own_unit", in_unit)
    monkeypatch.setattr(door, "call", lambda *a, **kw: signals.append(kw))
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert asked == ["vm1"] and not signals and not unit_machine["forgot"] and not events
    assert result["still_running"] == ["Den"] and not result["turned_off"] and not result["shut_down"]
    assert machine["state"] == "running" and machine["uptime_seconds"] == 1
    assert not tracked or entries.get("vm1") is replacement
    assert unit_machine["pid_file"].read_text() == str(replacement["pid"])


def test_shutdown_rechecks_the_run_after_a_blocked_identity_probe(unit_machine, monkeypatch):
    entered, release = Event(), Event()
    signals = []
    calls = []

    def probe(pid, vm_id):
        calls.append(pid)
        if len(calls) == 3:  # first alive, still alive, then checking before force
            entered.set()
            release.wait(timeout=5)
        return not signals

    monkeypatch.setattr(vm_qemu, "_pid_is_machine", probe)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm1", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: {})
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda *a, **kw: False)
    monkeypatch.setattr(door, "call", lambda *a, **kw: signals.append(kw))
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(vm_qemu.shut_down_all, wait_secs=2, come_back=False)
        try:
            assert entered.wait(timeout=1)
            replacement = {"pid": 9898, "unit": True}
            vm_store._RUNNING_QEMU_PROCS["vm1"] = replacement
        finally:
            release.set()
        assert task.result(timeout=1)["still_running"] == ["vm1"]
    assert not signals and not unit_machine["forgot"]
    assert vm_store._RUNNING_QEMU_PROCS["vm1"] is replacement


def test_exit_record_rechecks_run_after_reading_inventory(unit_machine, monkeypatch):
    machine = {"id": "vm1", "state": "running"}
    replacement = {"pid": 9898}
    written = []

    def load(*args, **kwargs):
        if written:
            vm_store._RUNNING_QEMU_PROCS["vm1"] = replacement
        return [machine.copy()]

    def request(*args, **kwargs):
        unit_machine["alive"] = False
        return True

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [machine])
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "read_json", load)
    monkeypatch.setattr(vm_qemu, "_save_vms", lambda vms: written.append(vms[0]["state"]))
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert written == ["shutting_down"]
    assert result["not_recorded"] == ["vm1"] and vm_store._RUNNING_QEMU_PROCS["vm1"] is replacement


def test_rewritten_pid_file_is_a_new_run_even_when_pid_is_reused(shutdown, unit_machine, monkeypatch, tmp_path):
    vm_store._RUNNING_QEMU_PROCS.clear()
    path = unit_machine["pid_file"]
    new_pid = tmp_path / "replacement.pid"
    new_pid.write_text(path.read_text())

    def request(*a, **kw):
        new_pid.replace(path)
        return False

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(door, "call", lambda *a, **kw: pytest.fail("reused PID"))
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert result["still_running"] == ["Den"] and not unit_machine["forgot"]
    assert shutdown[1]["state"] == "running"


def test_unit_stop_excludes_start_until_cleanup_finishes(shutdown, unit_machine, monkeypatch):
    attempts = []
    machine = shutdown[1]
    monkeypatch.setattr(vm_qemu, "_running_or_held", lambda *a: (True, None))

    def end(*a, **kw):
        unit_machine["alive"] = False
        attempts.append(vm_qemu._start_qemu(machine, 5901))

    monkeypatch.setattr(door, "call", end)
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert result["turned_off"] == ["Den"]
    assert attempts == [(False, vm_unit.STILL_STOPPING)]
    assert vm_qemu._start_qemu(machine, 5901) == (True, None)


@pytest.mark.parametrize("tracked", [True, False])
def test_restart_intent_survives_reconciliation_before_first_write(shutdown, unit_machine, monkeypatch, tracked):
    _, machine, _ = shutdown
    if not tracked:
        vm_store._RUNNING_QEMU_PROCS.clear()

    def request(vm_id, **kwargs):
        unit_machine["alive"] = False
        vm_store._RUNNING_QEMU_PROCS.pop(vm_id, None)
        unit_machine["pid_file"].unlink()
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    result = vm_qemu.shut_down_all(wait_secs=1, save=False)
    assert result == {"shut_down": ["Den"], "turned_off": []}
    assert machine["state"] == "stopped" and machine.get("start_again") is True


@pytest.mark.parametrize("kept", [True, False])
@pytest.mark.parametrize("failure", ["missing", "io"])
def test_unrecorded_restart_is_reported_even_without_exit(shutdown, monkeypatch, kept, failure):
    def missing(*args):
        if failure == "io":
            raise OSError("inventory unavailable")
        return None

    monkeypatch.setattr(vm_qemu, "save_fields", missing)
    result = vm_qemu.shut_down_all(wait_secs=0, save=False, keep_own_units=kept, turn_off=False)
    assert result["not_recorded"] == ["Den"]
    assert result.get("still_running", []) == ([] if kept else ["Den"])
    assert shutdown[1]["state"] == "running"


def test_process_start_ticks_ignore_parentheses_in_the_command_name(monkeypatch, tmp_path):
    stat_file = tmp_path / "stat"

    def read(path, mode):
        assert path == "/proc/4242/stat"
        return stat_file.open(mode)

    monkeypatch.setattr(vm_unit, "open", read, raising=False)
    assert vm_unit.process_start_ticks(4242) is None
    stat_file.write_bytes(b"4242 (bad) S")
    assert vm_unit.process_start_ticks(4242) is None
    stat_file.write_bytes(b"4242 (a ) name) S " + b"0 " * 18 + b"123 456")
    assert vm_unit.process_start_ticks(4242) == 123


def test_door_refuses_invalid_run_or_unavailable_pidfd(audit, monkeypatch):
    monkeypatch.setattr(vm_unit, "time", types.SimpleNamespace(monotonic_ns=lambda: 0))
    monkeypatch.setattr(vm_unit, "os", types.SimpleNamespace())
    args = {"vm_id": "vm1", "pid": 4242, "force": True, "start_ticks": 123, "deadline_ns": 100}
    for invalid in ({"vm_id": "../vm1"}, {"pid": 1}, {"pid": True}, {"start_ticks": 0}, {"deadline_ns": 10**20}, {}):
        reply = host_door.handle({"op": "vm.end_run", "args": {**args, **invalid}}, 991)
        assert not reply["ok"]
    assert "safely" in reply["error"]


@pytest.mark.parametrize("change", ["none", "late", "expired", "replaced", "reused", "disconnected", "unreadable"])
def test_door_force_is_bound_to_original_run_and_deadline(shutdown, unit_machine, audit, monkeypatch, change):
    now, machine, _ = shutdown
    sent, closed, commands = [], [], []
    gone = [False]

    def run(cmd, timeout):
        if cmd[:2] == ["systemctl", "show"] and "MainPID" in cmd:
            assert cmd[-1] == "kiboto-vm-vm1"
            assert 0 < timeout <= 1
            if change == "expired":
                now[0] = 1.0
            if change == "disconnected":
                gone[0] = True
            return subprocess.CompletedProcess(cmd, 0, stdout="9898" if change == "replaced" else "4242")
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="inactive")

    def send(fd, sig):
        sent.append((fd, sig))
        unit_machine["alive"] = False

    def dispatch(op, *, timeout, **args):
        if change == "late":
            now[0] += timeout
        if change == "reused":
            monkeypatch.setattr(vm_unit, "process_start_ticks", lambda pid: 456)
        reply = host_door.handle({"op": op, "args": args}, 991)
        if not reply["ok"]:
            raise door.DoorError(reply["error"], "value")
        return reply["result"]

    if change == "unreadable":
        monkeypatch.setattr(vm_unit, "process_start_ticks", lambda pid: None)
    monkeypatch.setattr(vm_unit, "_run", run)
    monkeypatch.setattr(vm_unit, "time", types.SimpleNamespace(monotonic_ns=lambda: int(now[0] * 1e9)))
    monkeypatch.setattr(vm_unit, "os", types.SimpleNamespace(pidfd_open=lambda pid: pid + 1, close=closed.append))
    monkeypatch.setattr(vm_unit, "signal", types.SimpleNamespace(pidfd_send_signal=send, SIGKILL=9))
    monkeypatch.setattr(host_door, "_gone", lambda conn: lambda: gone[0])
    monkeypatch.setattr(door, "call", dispatch)
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert not commands  # no kill or reset by a reusable unit name
    if change == "none":
        assert sent == [(4243, 9)] and result["turned_off"] == ["Den"]
    else:
        assert not sent and result["still_running"] == ["Den"]
        assert machine["state"] == "shutting_down" and not unit_machine["forgot"]
    assert closed == ([] if change in ("unreadable", "late") else [4243])


def test_saved_guest_with_missing_exit_record_is_not_announced_as_saved(shutdown, unit_machine, monkeypatch):
    from backend.services import vm_household, vm_save

    def save(vm, command, alive, end):
        unit_machine["alive"] = False
        vm_store._RUNNING_QEMU_PROCS["vm1"]["ended"] = True
        end("vm1")

    monkeypatch.setattr(vm_household, "saves_at_shutdown", lambda: True)
    monkeypatch.setattr(vm_save, "save", save)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *args: None)
    result = vm_qemu.shut_down_all(wait_secs=1, save=True)
    assert result["not_recorded"] == ["Den"] and not shutdown[2]


def test_shutdown_does_not_reconcile_a_replacement_during_grace(shutdown, unit_machine, monkeypatch):
    replacement = {"pid": 9898, "unit": True, "ended": True}

    def request(*a, **kw):
        vm_store._RUNNING_QEMU_PROCS["vm1"] = replacement
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: pid == 4242)
    result = vm_qemu.shut_down_all(wait_secs=1, save=False)
    assert vm_store._RUNNING_QEMU_PROCS.get("vm1") is replacement
    assert result["still_running"] == ["Den"] and not unit_machine["forgot"]


def test_missing_exit_record_is_reported(shutdown, unit_machine, monkeypatch):
    def request(*args, **kwargs):
        unit_machine["alive"] = False
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *args: None)
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert result["shut_down"] == result["not_recorded"] == ["Den"]


def test_refused_shutdown_is_never_recorded_as_turned_off(shutdown, unit_machine, monkeypatch, caplog):
    now, machine, events = shutdown

    def refused(*args, **kw):
        raise door.DoorError("Unit not loaded.", "value")

    monkeypatch.setattr(vm_unit, "end", refused)
    monkeypatch.setattr(door, "call", refused)
    result = vm_qemu.shut_down_all(wait_secs=0.35, come_back=False)
    assert result == {"shut_down": [], "turned_off": [], "still_running": ["Den"]}
    assert machine["state"] == "shutting_down" and machine["uptime_seconds"] == 99
    assert unit_machine["pid_file"].exists() and not unit_machine["forgot"]
    assert now[0] <= 0.35 and not events and "vm1" in caplog.text
    assert vm_qemu._is_qemu_process_alive("vm1")


def test_guest_stop_and_confirmation_share_the_emergency_budget(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    calls = []

    def end(operation, *, timeout, vm_id, force, pid, start_ticks, deadline_ns):
        assert (pid, start_ticks, deadline_ns) == (4242, 123, 3_250_000_000)
        calls.append((operation, vm_id, force, timeout))
        now[0] += timeout
        raise door.DoorLost("No reply")

    monkeypatch.setattr(door, "call", end)
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: {"return": {}})
    result = vm_qemu.shut_down_all(wait_secs=3.25, come_back=False)
    assert result["still_running"] == ["Den"]
    assert len(calls) == 1 and calls[0][:3] == ("vm.end_run", "vm1", True)
    assert 0 < calls[0][3] <= 1 and now[0] == pytest.approx(3.25)
    assert not events and machine["state"] == "shutting_down"


def test_an_unconfirmed_direct_signal_does_not_remove_the_guest(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: False)
    monkeypatch.setattr(vm_qemu.os, "kill", lambda pid, sig: None)
    result = vm_qemu.shut_down_all(wait_secs=0.25, come_back=False)
    assert result["still_running"] == ["Den"] and result["turned_off"] == []
    assert now[0] <= 0.25 and machine["state"] == "shutting_down" and not events
    assert unit_machine["pid_file"].exists() and not unit_machine["forgot"]


def test_leave_running_respects_fractional_wait(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: {"return": {}})
    result = vm_qemu.shut_down_all(wait_secs=0.25, come_back=False, turn_off=False)
    assert now[0] == pytest.approx(0.25)
    assert result["still_running"] == ["Den"] and not unit_machine["ended"] and not events
    assert machine["state"] == "shutting_down"


def test_stalled_resume_stops_late_requests(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    machine["state"] = "paused"
    calls = []

    def stalled(vm_id, command, *args, deadline):
        assert deadline == 0.9
        calls.append(command)
        now[0] = 1
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "_qmp_command", stalled)
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert calls == ["cont"] and result["still_running"] == ["Den"]
    assert not unit_machine["ended"] and not events


@pytest.mark.parametrize("block", ["activity", "exit_record", "request_record"])
def test_emergency_shutdown_stops_both_guests_even_when_recording_blocks(monkeypatch, block):
    machines = [{"id": i, "state": "running"} for i in ("vm1", "vm2")]
    requests, stopped, logged = [], [], []
    blocked, release, finished = Event(), Event(), Event()

    def save(vm_id, fields, *args):
        if vm_id == "vm1" and (block, fields["state"]) in (
            ("exit_record", "stopped"),
            ("request_record", "shutting_down"),
        ):
            blocked.set()
            release.wait(timeout=5)

    def record(level, title, message, details):
        if block == "activity":
            blocked.set()
            release.wait(timeout=5)
        logged.append(message)
        if len(logged) == 2:
            finished.set()

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: machines)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda i, **kw: True)
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda i: 777)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda i, **kw: requests.append(i) or False)
    monkeypatch.setattr(vm_qemu, "save_fields", save)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda i, **kw: stopped.append(i) is None)
    monkeypatch.setattr(vm_qemu, "add_event", record)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            task = pool.submit(vm_qemu.shut_down_all, wait_secs=0.25, come_back=False)
            assert blocked.wait(timeout=2)
            result = task.result(timeout=1)
            assert requests == ["vm1", "vm2"]
            assert result["turned_off"] == stopped == requests
            if block == "activity":
                assert not logged
            else:
                assert "vm1" in result["not_recorded"]
        finally:
            release.set()
    assert finished.wait(timeout=2)
    assert "'vm1'" in logged[0] and "'vm2'" in logged[1]


@pytest.mark.parametrize("step", ["inventory", "requested", "confirmed"])
def test_emergency_shutdown_bounds_inventory_io(monkeypatch, step):
    entered, release, finished = Event(), Event(), Event()
    machine = {"id": "vm1", "state": "running"}

    def stall(at):
        if step == at:
            entered.set()
            release.wait(timeout=5)
            finished.set()

    def load(**kw):
        stall("inventory")
        return [machine]

    def save(vm_id, fields, *args):
        stall("confirmed" if fields["state"] == "stopped" else "requested")

    alive = iter([True, False, False])
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"vm1": {"pid": 777}})
    monkeypatch.setattr(vm_qemu, "_load_vms", load)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda i, **kw: next(alive))
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda *a, **kw: True)
    monkeypatch.setattr(vm_qemu, "save_fields", save)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda *a, **kw: None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            task = pool.submit(vm_qemu.shut_down_all, wait_secs=0.08, come_back=False)
            assert entered.wait(timeout=2)
            result = task.result(timeout=1)
            if step != "inventory":
                assert result["shut_down"] == result["not_recorded"] == ["vm1"]
            else:
                assert result["still_running"] == ["vm1"]
        finally:
            release.set()
    assert finished.wait(timeout=2)


def test_urgent_stops_never_resolve_pool_for_tracked_guests(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    other = {"id": "vm2", "state": "running", "name": "Office"}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [machine, other])
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm2", {"pid": 4243})
    monkeypatch.setattr(vm_store, "vm_file", lambda *a: pytest.fail("pool access"))
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: False)
    killed = []
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: pid not in killed)
    monkeypatch.setattr(vm_qemu.os, "kill", lambda pid, sig: killed.append(pid))
    result = vm_qemu.shut_down_all(wait_secs=0.08, come_back=False)
    assert result["turned_off"] == ["Den", "Office"] and killed == [4242, 4243]
    assert not vm_store._RUNNING_QEMU_PROCS
    assert unit_machine["pid_file"].exists()  # normal reconciliation rechecks stale PIDs
    assert now[0] <= 0.08


@pytest.mark.parametrize("old_run", ["child", "unit", "tracked", "pid_file"])
def test_expired_probe_never_removes_a_restarted_guest(monkeypatch, tmp_path, old_run):
    import time

    entered, release = Event(), Event()
    workers = []

    def blocked_exit(*args):
        workers.append(current_thread())
        entered.set()
        release.wait(timeout=5)
        return False

    pid_file = tmp_path / "qemu.pid"
    pid_file.write_text("4242")
    old = {"pid": 4242}
    if old_run == "unit":
        old["unit"] = True
    if old_run == "child":
        old["proc"] = types.SimpleNamespace(poll=blocked_exit)
    tracked = {} if old_run == "pid_file" else {"vm1": old}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", tracked)
    monkeypatch.setattr(vm_store, "vm_file", lambda *args: str(pid_file))
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", blocked_exit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            probe = pool.submit(vm_qemu._shutdown_alive, "vm1", time.monotonic() + 0.2)
            assert entered.wait(timeout=2)
            assert probe.result(timeout=1) is None
            replacement = {"pid": 9898}
            tracked["vm1"] = replacement
            pid_file.write_text("9898")
        finally:
            release.set()
    workers[0].join(timeout=2)
    assert not workers[0].is_alive()
    assert "gone_at" not in old
    assert tracked.get("vm1") is replacement
    assert pid_file.read_text() == "9898"


def test_emergency_inventory_does_not_reconcile_stale_state(monkeypatch, tmp_path):
    path = tmp_path / "vms.json"
    path.write_text('[{"id":"vm1","state":"stopped"}]')
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vm_qemu, "_reconcile_vm_states", lambda *a: pytest.fail("mutating reconciliation"))
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda *a, **kw: True)
    requests = []
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda i, **kw: requests.append(i) or False)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)
    result = vm_qemu.shut_down_all(wait_secs=0.5, come_back=False, turn_off=False)
    assert result["still_running"] == requests == ["vm1"]


def test_stalled_identity_check_cannot_send_a_late_signal(monkeypatch):
    import time

    entered, release, finished = Event(), Event(), Event()
    signals = []

    def probe(pid, vm_id):
        entered.set()
        release.wait(timeout=5)
        finished.set()
        return True

    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"vm1": {"pid": 4242}})
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", probe)
    monkeypatch.setattr(vm_qemu, "_signal", lambda *args: signals.append(args) or True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            task = pool.submit(
                vm_qemu._sync_cleanup_qemu_process, "vm1", force=True, urgent=True, deadline=time.monotonic() + 0.2
            )
            assert entered.wait(timeout=2)
            assert not task.result(timeout=1)
        finally:
            release.set()
    assert finished.wait(timeout=2)
    assert not signals and "vm1" in vm_store._RUNNING_QEMU_PROCS


def test_blocked_pid_lookup_cannot_delay_other_guests(monkeypatch):
    machines = [{"id": i, "state": "running"} for i in ("vm1", "vm2")]
    entered, release, finished = Event(), Event(), Event()
    requests = []

    def path(vm_id, name):
        assert vm_id == "vm1"
        entered.set()
        release.wait(timeout=5)
        finished.set()
        raise FileNotFoundError

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: machines)
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"vm2": {"pid": 4242}})
    monkeypatch.setattr(vm_store, "vm_file", path)
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda *a: True)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda i, **kw: requests.append(i) or False)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda *a, **kw: True)
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a: None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            task = pool.submit(vm_qemu.shut_down_all, wait_secs=0.25, come_back=False)
            assert entered.wait(timeout=2)
            result = task.result(timeout=1)
            assert result["still_running"] == ["vm1"]
            assert requests == result["turned_off"] == ["vm2"]
        finally:
            release.set()
    assert finished.wait(timeout=2)


def test_slow_child_does_not_consume_the_next_guests_budget(shutdown, unit_machine, monkeypatch):
    now, machine, events = shutdown
    other = {"id": "vm2", "state": "running", "name": "Office"}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [machine, other])
    waits = []

    def wait(timeout):
        waits.append(timeout)
        now[0] += timeout
        raise subprocess.TimeoutExpired("qemu", timeout)

    proc = types.SimpleNamespace(poll=lambda: None, wait=wait, kill=lambda: None)
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm1", {"proc": proc, "pid": 4242})
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm2", {"unit": True, "pid": 4321})
    monkeypatch.setattr(
        vm_qemu, "save_fields", lambda vm_id, fields, *a: (machine if vm_id == "vm1" else other).update(fields)
    )

    def end(operation, *, timeout, vm_id, force, **kwargs):
        assert vm_id == "vm2"
        waits.append(timeout)
        unit_machine["alive"] = False

    monkeypatch.setattr(door, "call", end)
    result = vm_qemu.shut_down_all(wait_secs=4, come_back=False)
    assert waits == [2, 2]
    assert result["still_running"] == ["Den"] and result["turned_off"] == ["Office"]
    assert machine["state"] == "shutting_down" and other["state"] == "stopped"
    assert events == ["VM Turned Off"] and unit_machine["forgot"] == ["vm2"]


@pytest.mark.parametrize("stored", [True, False])
def test_unreadable_process_is_neither_signalled_nor_forgotten(tmp_path, monkeypatch, stored):
    real_open = open
    pid_file = tmp_path / "qemu.pid"
    pid_file.write_text("4242")

    def inspect(path, *args, **kwargs):
        if path == "/proc/4242/cmdline":
            raise PermissionError("temporarily unavailable")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(vm_qemu, "open", inspect, raising=False)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / name))
    entries = {"vm1": {"pid": 4242}} if stored else {}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", entries)
    monkeypatch.setattr(vm_qemu, "_signal", lambda *a, **kw: pytest.fail("identity not verified"))
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda *a, **kw: pytest.fail("still tracked"))
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: {"error": "offline"})
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm1", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a, **kw: None)
    assert vm_qemu._is_qemu_process_alive("vm1")
    result = vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert result["still_running"] == ["vm1"] and not result["turned_off"]
    assert pid_file.exists() and ("vm1" in entries) == stored


def test_unreadable_after_signal_does_not_confirm_exit(shutdown, unit_machine, monkeypatch):
    now, _, events = shutdown
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: False)

    def lose_visibility(pid, sig):
        monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: None)

    monkeypatch.setattr(vm_qemu.os, "kill", lose_visibility)
    result = vm_qemu.shut_down_all(wait_secs=0.5, come_back=False)
    assert result["still_running"] == ["Den"] and not result["turned_off"]
    assert now[0] <= 0.5 and not events and unit_machine["pid_file"].exists()


def test_emergency_skips_post_stop_disk_inspection_and_monitor_wait(monkeypatch):
    monkeypatch.setattr(vm_qemu, "_drop_left_save", lambda i: pytest.fail("disk access"))
    monkeypatch.setattr(vm_qemu, "AFTER_STOP", [lambda i: pytest.fail("unexpected cleanup")])
    monkeypatch.setattr(vm_qemu, "_remove_socket_in", lambda *a: pytest.fail("socket access"))
    monkeypatch.setattr(vm_qemu.vm_guest, "_forget_vm_ip", lambda i: pytest.fail("IP lock"))
    monkeypatch.setattr(vm_qemu.vm_guest, "forget_agent", lambda i: pytest.fail("agent cache"))
    closed = []
    monkeypatch.setattr(vm_qemu._QMP_ENGINE, "close", lambda vm_id, **kw: closed.append((vm_id, kw)))
    vm_qemu._forget_process("vm1", urgent=True)
    assert closed == [("vm1", {"wait": False})]


def test_emergency_shutdown_bypasses_busy_stats_until_restart(monkeypatch, tmp_path):
    stats = vm_qemu.vm_stats
    busy = Lock()
    monkeypatch.setattr(stats, "_LOCK", busy)
    monkeypatch.setattr(stats, "_HISTORY", {"vm1": {"ram": [20]}})
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm1", "state": "running"}])
    alive = iter([True, False, False])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda i, **kw: next(alive))
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda i: 777)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda *a, **kw: True)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)
    monkeypatch.setattr(vm_qemu._QMP_ENGINE, "close", lambda *a, **kw: None)
    with ThreadPoolExecutor(max_workers=1) as pool, busy:
        # A pending statistics file read must not block even an already confirmed exit.
        result = pool.submit(vm_qemu.shut_down_all, wait_secs=0.2, come_back=False).result(timeout=2)
        assert result["shut_down"] == ["vm1"]

    # A cancelled host shutdown may allow a fresh start in the very same process.
    monkeypatch.setattr(vm_qemu, "_running_or_held", lambda *a: None)
    monkeypatch.setattr(vm_qemu.pool_places, "vms_root", lambda d: str(tmp_path))
    monkeypatch.setattr(vm_qemu, "test_mode", lambda: True)
    monkeypatch.setattr(vm_qemu, "_keep_started_with", lambda *a: None)
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    assert vm_qemu._start_qemu({"id": "vm1", "name": "Den"}, 5901)[0]
    assert "vm1" not in stats._HISTORY


def test_paused_guest_monitor_gets_one_deadline_and_no_cleanup_wait(monkeypatch):
    commands = []
    cleanup = []
    clock = [20.0]

    def execute(vm_id, command, args, timeout, *, deadline):
        commands.append((command, deadline))
        clock[0] += 0.1
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "time", types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 100))
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm1", "state": "paused"}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **kw: len(commands) < 2)
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda vm_id: 777)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *args: None)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id, *, urgent: cleanup.append(urgent))
    monkeypatch.setattr(vm_qemu._QMP_ENGINE, "execute", execute)
    result = vm_qemu.shut_down_all(wait_secs=2, come_back=False)
    assert commands == [("cont", 21.8), ("system_powerdown", 21.8)]
    assert cleanup == [True] and result["shut_down"] == ["vm1"]


def test_inaccessible_pid_file_retains_unconfirmed_guest(monkeypatch, tmp_path):
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path))  # opening a directory fails
    assert vm_qemu._is_qemu_process_alive("vm1")
    assert not vm_qemu._sync_cleanup_qemu_process("vm1", force=True)


@pytest.mark.parametrize("contents", ["", "  ", "0", "-1", "4_242", "not-a-number"])
def test_partial_or_invalid_pid_is_not_proof_of_exit(tmp_path, monkeypatch, contents):
    pid_file = tmp_path / "qemu.pid"
    pid_file.write_text(contents)
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(pid_file))
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda *a: pytest.fail("invalid PID"))
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm1", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a, **kw: {"error": "offline"})
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda *a, **kw: pytest.fail("unconfirmed stop"))
    assert vm_qemu._is_qemu_process_alive("vm1")
    assert vm_qemu.shut_down_all(wait_secs=1, come_back=False)["still_running"] == ["vm1"]
    assert pid_file.read_text() == contents

    # The writer completed. Now we can verify the recorded process is gone.
    pid_file.write_text("4242")
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: False)
    assert not vm_qemu._is_qemu_process_alive("vm1")
    assert not pid_file.exists()


@pytest.mark.parametrize("blocked_at", ["inventory", "requested", "confirmed"])
def test_emergency_shutdown_bounds_each_vm_lock_acquisition(shutdown, unit_machine, monkeypatch, blocked_at):
    now, machine, events = shutdown
    waits = []
    releases = []
    busy = ["inventory", "requested", "confirmed"].index(blocked_at)

    def acquire(*, timeout):
        assert 0 <= timeout <= 0.125 - now[0]
        waits.append(timeout)
        if len(waits) == busy + 1:
            now[0] += timeout
            return False
        now[0] += 0.01
        return True

    monkeypatch.setattr(vm_qemu, "VMS_LOCK", types.SimpleNamespace(acquire=acquire, release=lambda: releases.append(1)))

    def ask(vm_id, **kw):
        assert blocked_at != "inventory"
        if blocked_at == "confirmed":
            unit_machine["alive"] = False
            vm_store._RUNNING_QEMU_PROCS["vm1"]["ended"] = True
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", ask)
    result = vm_qemu.shut_down_all(wait_secs=0.125, come_back=False)
    assert len(waits) == busy + 1 and len(releases) == busy and now[0] <= 0.125
    assert not events and not unit_machine["ended"]
    if blocked_at == "confirmed":
        assert result["shut_down"] == ["Den"] and result["not_recorded"] == ["Den"]
    else:
        assert result["still_running"] == (["vm1"] if blocked_at == "inventory" else ["Den"])
        assert unit_machine["pid_file"].exists() and machine["state"] == "running"


def test_monitor_directory_change_after_shutdown_request_is_not_an_exit(tmp_path, monkeypatch):
    import io

    machine = {"id": "vm1", "state": "running"}
    pid_file = tmp_path / "qemu.pid"
    pid_file.write_text("4242")
    entries = {"vm1": {"pid": 4242}}
    original = "/run/kiboto-vms/vm1"
    real_open = open

    def inspect(path, *args, **kwargs):
        if path == "/proc/4242/cmdline":
            return io.BytesIO(
                b"qemu-system-x86_64\x00-chardev\x00socket,id=qmp0,path=/run/kiboto-vms/vm1/vm1-qmp.sock,server=on,wait=off"
                b"\x00-mon\x00chardev=qmp0,mode=control\x00"
            )
        return real_open(path, *args, **kwargs)

    def request(*args, **kwargs):
        monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: "/tmp")
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "open", inspect, raising=False)
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: original)
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", entries)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / name))
    monkeypatch.setattr(vm_qemu, "_signal", lambda *args: pytest.fail("identity uncertain"))
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda *args, **kw: None)
    monkeypatch.setattr(vm_qemu, "_qmp_command", request)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [machine])
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *args: machine.update(fields) or machine)
    assert vm_qemu._pid_is_machine(4242, "vm1") is True
    result = vm_qemu.shut_down_all(wait_secs=0.5, come_back=False)
    assert result == {"shut_down": [], "turned_off": [], "still_running": ["vm1"]}
    assert vm_qemu._pid_is_machine(4242, "vm1") is None
    assert machine["state"] == "shutting_down" and pid_file.exists() and "vm1" in entries


@pytest.mark.parametrize(
    ("command", "identity"),
    [
        (b"/usr/bin/qemu-system-x86_64\0-qmp\0unix:/tmp/vm1-qmp.sock,server,nowait\0", True),
        (
            b"qemu-system-aarch64\0-chardev\0socket,id=qmp0,path=/tmp/vm1-qmp.sock,server=on,wait=off"
            b"\0-mon\0chardev=qmp0,mode=control\0",
            True,
        ),
        (
            b"qemu-system-x86_64\0-chardev\0socket,id=qmp0,path=/tmp/vm1-qmp.sock,server=on,wait=off"
            b"\0-serial\0chardev:qmp0\0",
            None,
        ),
        (
            b"qemu-system-x86_64\0-chardev\0socket,id=qmp0,path=/tmp/vm1-qmp.sock,server=off"
            b"\0-mon\0chardev=qmp0,mode=control\0",
            None,
        ),
        (b"qemu-system-x86_64\0-qmp\0unix:/tmp/vm1-qmp.sock,server=off\0", None),
        (b"qemu-system-x86_64\0-drive\0/tmp/vm1-qmp.sock\0", None),
        (b"other\0-qmp\0unix:/tmp/vm1-qmp.sock,server,nowait\0", None),
        (b"other\0/tmp/vm1-qmp.sock\0", None),
        (b"qemu-system-x86_64\0-qmp\0unix:/tmp/vm2-qmp.sock,server,nowait\0", False),
    ],
)
def test_only_qemu_monitor_arguments_confirm_identity(monkeypatch, command, identity):
    import io

    monkeypatch.setattr(vm_qemu, "open", lambda *args: io.BytesIO(command), raising=False)
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: "/run/kiboto-vms/vm1")
    assert vm_qemu._pid_is_machine(4242, "vm1") is identity
