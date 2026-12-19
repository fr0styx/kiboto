"""FORCE-EJECT: "force" on a busy eject first names the programs holding the pool (name and number);
on the administrator's yes Kiboto's own services are stopped cleanly, an app's container is stopped,
other programs get TERM then KILL after 10 s, and the eject runs. Never the system (pid 1), a kernel
thread or Kiboto's own web or door process. /proc, systemctl, smbcontrol, docker and signals are
fakes here: a pretend /proc tree whose open files go away as the fakes stop them."""

import os
import signal
from unittest.mock import MagicMock, patch

import pytest

from backend.hardware.pal import pool_erase, pool_holders
from backend.hardware.pal.base import StoragePool
from backend.hardware.pal_storage import GenericLinuxStorageAdapter

CONTAINER = "ab" * 32

PROGRAMS = {  # pid: (name, parent, cgroup)
    1234: ("tail", 900, "0::/user.slice/user-1000.slice/session-3.scope"),
    2222: ("rclone", 1, "0::/system.slice/kiboto-sftp.service"),
    3333: ("smbd", 3000, "0::/system.slice/smbd.service"),
    4444: ("jellyfin", 4000, f"0::/system.slice/docker-{CONTAINER}.scope"),
    5555: ("kworker/0:1", 2, "0::/"),
    6666: ("python3", 1, "0::/system.slice/kiboto.service"),
    7777: ("qemu-system-x86", 1, "0::/system.slice/kiboto-vm-3.service"),
    1: ("systemd", 0, "0::/init.scope"),
}


class Box:
    """A pretend machine: a pool mounted at mp, programs holding files there, and fakes that let go of
    them the way the real tools would."""

    def __init__(self, tmp_path, holding):
        self.mp = tmp_path / "pool"
        self.mp.mkdir()
        mp = os.path.realpath(self.mp)
        self.proc = tmp_path / "proc"
        (self.proc / "self").mkdir(parents=True)
        (self.proc / "self" / "mountinfo").write_text(f"40 21 0:44 / {mp} rw - xfs /dev/sdb rw\n")
        for pid in holding:
            self.add(pid, start="1000")
        self.ran, self.signals = [], []
        self.stubborn = {1234}  # ignores TERM

    def add(self, pid, start):
        name, parent, cgroup = PROGRAMS[pid]
        d = self.proc / str(pid)
        (d / "fd").mkdir(parents=True, exist_ok=True)
        (d / "comm").write_text(name + "\n")
        (d / "cgroup").write_text(cgroup + "\n")
        fields = ["S", str(parent)] + ["0"] * 17 + [start] + ["0"] * 5
        (d / "stat").write_text(f"{pid} ({name}) {' '.join(fields)}\n")
        fd = d / "fd" / "3"
        if not fd.is_symlink():
            os.symlink(f"{os.path.realpath(self.mp)}/file-{pid}", fd)

    def let_go(self, pid):
        fd = self.proc / str(pid) / "fd" / "3"
        if fd.is_symlink():
            os.remove(fd)

    def run(self, cmd):
        self.ran.append(cmd)
        if cmd[:2] == ["systemctl", "stop"]:
            for pid, (_n, _p, cgroup) in PROGRAMS.items():
                if cgroup.endswith("/" + cmd[2]):
                    self.let_go(pid)
        elif cmd[0] == "smbcontrol":
            self.let_go(int(cmd[1]))
        elif cmd[:2] == ["docker", "stop"]:
            self.let_go(4444)
        elif cmd[:2] == ["zfs", "get"]:
            return 1, "", ""
        return 0, "", ""

    def kill(self, pid, sig):
        self.signals.append((pid, sig))
        if sig == signal.SIGKILL or pid not in self.stubborn:
            self.let_go(pid)


@pytest.fixture
def box(tmp_path, monkeypatch):
    def make(*holding):
        b = Box(tmp_path, holding)
        monkeypatch.setattr(pool_erase, "PROC", str(b.proc))
        # programs_on excludes its own PID. A container's pytest can be PID 1, or the
        # runner's PID can coincide with any other program in our pretend /proc.
        monkeypatch.setattr(pool_erase, "os", MagicMock(wraps=os, getpid=lambda: 99999))
        monkeypatch.setattr(pool_holders, "_kill", b.kill)
        clock = iter(range(0, 10_000))
        monkeypatch.setattr(pool_holders, "_clock", lambda: float(next(clock)))  # a second a look
        monkeypatch.setattr(pool_holders, "_sleep", lambda secs: None)
        adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path))
        adapter._run_cmd = b.run
        pool = StoragePool(id="usb", name="usb", pool_type="single", fs_type="xfs", mountpoint=str(b.mp))
        adapter.list_pools = lambda: [pool]
        b.nas = adapter
        return b

    return make


def test_each_program_is_told_apart(box):
    b = box(*PROGRAMS)
    kinds = {
        h["pid"]: (h["kind"], h.get("why") or h.get("how") or h.get("container")) for h in pool_holders.on(str(b.mp))
    }
    assert kinds == {
        1: ("protected", "system"),
        1234: ("other", None),
        2222: ("service", "unit"),
        3333: ("service", "smb"),
        4444: ("app", CONTAINER),
        5555: ("protected", "kernel"),
        6666: ("protected", "kiboto"),
        7777: ("service", "unit"),
    }


def test_without_force_each_program_is_named_and_nothing_stops(box):
    b = box(1234, 2222)
    res = b.nas.export_pool("usb", force=False)
    assert res["status"] == "in_use"
    assert res["holders"] == [
        {"pid": 1234, "name": "tail", "kind": "other"},
        {"pid": 2222, "name": "rclone", "kind": "service"},
    ]
    assert "tail (1234), rclone (2222)" in res["message"]
    assert not [c for c in b.ran if c[0] in ("umount", "systemctl", "smbcontrol", "docker")] and b.signals == []


def test_force_stops_what_was_agreed_cleanly_first_then_ejects(box):
    b = box(1234, 2222, 3333, 4444, 7777)
    res = b.nas.export_pool("usb", force=True, pids=[1234, 2222, 3333, 4444, 7777])
    assert res["status"] == "exported"
    steps = [c[:3] for c in b.ran if c[0] in ("systemctl", "smbcontrol", "docker", "umount")]
    assert steps == [
        ["systemctl", "stop", "kiboto-sftp.service"],
        ["systemctl", "stop", "kiboto-vm-3.service"],
        ["smbcontrol", "3333", "shutdown"],
        ["docker", "stop", "-t"],
        ["umount", "-f", "--"],
        ["systemctl", "start", "kiboto-sftp.service"],  # serves the other pools: on again; the machine stays off
    ]
    assert b.signals == [(1234, signal.SIGTERM), (1234, signal.SIGKILL)]  # TERM, then KILL once the wait ran out


def test_a_program_that_closes_on_term_is_never_killed(box):
    b = box(1234)
    b.stubborn = set()
    assert b.nas.export_pool("usb", force=True, pids=[1234])["status"] == "exported"
    assert b.signals == [(1234, signal.SIGTERM)]


def test_a_program_not_on_the_list_agreed_to_stops_nothing(box):
    b = box(1234, 2222)
    res = b.nas.export_pool("usb", force=True, pids=[2222])  # tail started using it after the question
    assert res["status"] == "in_use" and [h["pid"] for h in res["holders"]] == [1234, 2222]
    assert not [c for c in b.ran if c[0] in ("umount", "systemctl")] and b.signals == []


@pytest.mark.parametrize("pid", [1, 5555, 6666])
def test_the_system_a_kernel_task_or_kiboto_itself_is_never_stopped(box, pid):
    b = box(1234, pid)
    res = b.nas.export_pool("usb", force=True, pids=[1234, pid])
    assert res["status"] == "in_use" and "Kiboto can't stop" in res["message"]
    assert next(h for h in res["holders"] if h["pid"] == pid)["kind"] == "protected"
    assert b.signals == [] and not [c for c in b.ran if c[0] in ("umount", "systemctl", "docker")]


def test_a_number_given_to_a_new_program_is_not_signalled(box, monkeypatch):
    b = box(1234)
    listed = pool_holders.on(str(b.mp))
    b.add(1234, start="2000")  # the listed tail ended; a new program has its number
    left, again = pool_holders.stop(listed, {1234}, str(b.mp), b.run, str(b.proc))
    assert b.signals == [] and [h["pid"] for h in left] == [1234] and again == []


def test_still_held_after_kill_is_said_and_services_start_again(box, monkeypatch):
    b = box(1234, 2222)
    monkeypatch.setattr(b, "kill", lambda pid, sig: b.signals.append((pid, sig)))  # stuck in the kernel
    monkeypatch.setattr(pool_holders, "_kill", b.kill)
    res = b.nas.export_pool("usb", force=True, pids=[1234, 2222])
    assert res["status"] == "in_use" and [h["pid"] for h in res["holders"]] == [1234]
    assert ["systemctl", "start", "kiboto-sftp.service"] in b.ran and not [c for c in b.ran if c[0] == "umount"]


def test_a_container_docker_cannot_stop_is_ended_like_any_program(box, monkeypatch):
    b = box(4444)
    run = b.run
    monkeypatch.setattr(b.nas, "_run_cmd", lambda cmd: (1, "", "no docker") if cmd[0] == "docker" else run(cmd))
    assert b.nas.export_pool("usb", force=True, pids=[4444])["status"] == "exported"
    assert b.signals == [(4444, signal.SIGTERM)]


def test_the_route_names_the_programs_and_passes_the_agreed_numbers(client, auth_headers):
    platform = MagicMock()
    platform.get_capabilities.return_value.can_export_pools = True
    held = [{"pid": 1234, "name": "tail", "kind": "other"}]
    platform.export_pool.return_value = {"status": "in_use", "holders": held, "message": "in use by tail (1234)."}
    with patch("backend.api.storage.get_storage_platform", return_value=platform):
        res = client.post("/api/storage/pools/usb/export", json={"force": False}, headers=auth_headers)
        assert res.status_code == 409 and res.json()["error"] == "pool_in_use" and res.json()["holders"] == held
        platform.export_pool.assert_called_with(pool_id="usb", force=False, pids=[])
        platform.export_pool.return_value = {"status": "exported"}
        res = client.post("/api/storage/pools/usb/export", json={"force": True, "pids": [1234]}, headers=auth_headers)
        assert res.status_code == 200
        platform.export_pool.assert_called_with(pool_id="usb", force=True, pids=[1234])
        bad = client.post("/api/storage/pools/usb/export", json={"force": True, "pids": [1]}, headers=auth_headers)
        assert bad.status_code == 422  # pid 1 is never one to stop


def test_the_door_takes_what_the_adapter_sends(monkeypatch):
    from backend import door
    from backend.services import host_door

    calls = []
    adapter = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    monkeypatch.setattr(door, "available", lambda sock=door.SOCK: True)
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, a)) or {"status": "exported"})
    adapter.export_pool("usb", force=True, pids=[1234])
    assert calls == [("storage.export_pool", {"pool_id": "usb", "force": True, "pids": [1234]})]
    host_door._checked({"op": calls[0][0], "args": calls[0][1]})
