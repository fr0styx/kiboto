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
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: True)
    monkeypatch.setattr(vm_qemu.os, "geteuid", lambda: 991)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: state["forgot"].append(vm_id))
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
