"""A15: on Kiboto OS each virtual machine runs in a systemd unit of its own, so Kiboto's restarts and
updates leave it running; the machine's own shutdown still shuts it down cleanly."""

import json
import os
import socket
import subprocess
import threading

import pytest

from backend.services import vm_unit

QEMU = ["/usr/bin/qemu-system-x86_64", "-name", "vm1", "-qmp", "unix:/tmp/vm1-qmp.sock,server,nowait"]


FIND = {"find": lambda name: f"/usr/bin/{name}"}


class Run:
    def __init__(self, show=""):
        self.calls, self.show = [], show

    def __call__(self, cmd, timeout=30):
        self.calls.append(cmd)
        out = self.show if cmd[:2] == ["systemctl", "show"] else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def test_a_machine_starts_in_its_own_unit_as_kibotos_user():
    run = Run(show="4242\n")
    pid = vm_unit.start_here("vm1", QEMU, "/var/lib/kiboto/vms/vm1/qemu.log", run=run, user="kiboto", **FIND)
    assert pid == 4242
    assert ["systemctl", "reset-failed", "kiboto-vm-vm1"] in run.calls
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    assert cmd[cmd.index("--unit") + 1] == "kiboto-vm-vm1" and "--uid=kiboto" in cmd and "--gid=users" in cmd
    props = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-p"]
    assert "KillMode=mixed" in props and "Environment=KB_LOG=/var/lib/kiboto/vms/vm1/qemu.log" in props
    # root never opens the log: the unit's errors go to the journal (only the shell's own word, LOG_SHELL)
    assert not any(p.startswith(("StandardError=", "StandardOutput=")) and ":" in p for p in props)
    assert "StandardError=journal" in props
    assert (
        "ExecStop=/opt/kiboto/current/venv/bin/python -I /opt/kiboto/current/backend/services/vm_unit.py stop vm1 $MAINPID"
        in props
    )
    assert "NoNewPrivileges=yes" in props and "CapabilityBoundingSet=" in props and "RestrictSUIDSGID=yes" in props
    assert "SupplementaryGroups=kvm" in props
    tail = cmd[cmd.index("--") + 1 :]
    assert tail[:4] == ["/bin/sh", "-c", vm_unit.LOG_SHELL, "kiboto-vm"] and tail[4:] == QEMU


def test_the_vtpm_gets_a_unit_of_its_own_without_the_power_button():
    run = Run(show="77\n")
    swtpm = ["/usr/bin/swtpm", "socket", "--tpm2"]
    assert vm_unit.start_here("vm1", swtpm, "/v/swtpm.log", tpm=True, run=run, user="kiboto", **FIND) == 77
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    assert cmd[cmd.index("--unit") + 1] == "kiboto-vm-vm1-tpm" and not any("ExecStop" in a for a in cmd)
    assert ["systemctl", "stop", "kiboto-vm-vm1-tpm"] in run.calls  # one left from a failed start


def test_the_door_runs_its_own_copy_of_the_program_never_the_one_named(tmp_path):
    run = Run(show="5\n")
    vm_unit.start_here(
        "vm1", ["/var/lib/kiboto/x/qemu-system-x86_64", "-name", "vm1"], "/v/q.log", run=run, user="kiboto", **FIND
    )
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    assert cmd[cmd.index("--") + 5] == "/usr/bin/qemu-system-x86_64"
    mine = tmp_path / "qemu-system-x86_64"
    mine.write_text("#!/bin/sh\n")
    mine.chmod(0o777)
    with pytest.raises(ValueError):
        vm_unit.program("qemu-system-x86_64", dirs=(str(tmp_path),))  # not root's, writable by all
    with pytest.raises(ValueError):
        vm_unit.program("bash")


def test_the_machine_stops_before_its_vtpm_and_as_root_without_the_hardening():
    run = Run(show="5\n")
    vm_unit.start_here("vm1", [*QEMU, "-tpmdev", "emulator,id=tpm0"], "/v/q.log", run=run, user="root", **FIND)
    cmd = next(c for c in run.calls if c[0] == "systemd-run")
    props = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-p"]
    assert "After=kiboto-vm-vm1-tpm.service" in props and "NoNewPrivileges=yes" not in props


def test_an_end_read_after_a_new_start_is_not_the_old_runs():
    run = Run(show="ExecMainCode=1\nExecMainStatus=0\nExecMainPID=99\n")
    assert vm_unit.exit_status("vm1", run, pid=42) is None
    assert vm_unit.exit_status("vm1", run, pid=99) == 0


def test_the_old_runs_watcher_leaves_a_new_run_alone(monkeypatch):
    from backend.services import vm_qemu, vm_store

    ended = []
    monkeypatch.setattr(vm_qemu, "_after_end", lambda vm_id, rc, log: ended.append(rc))
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm1", {"pid": 99, "unit": True})
    vm_qemu._unit_ended("vm1", 42, -9, "/x")
    assert ended == [] and "ended" not in vm_store._RUNNING_QEMU_PROCS["vm1"]
    vm_qemu._unit_ended("vm1", 99, -9, "/x")
    assert ended == [-9] and vm_store._RUNNING_QEMU_PROCS["vm1"]["ended"] is True


def test_a_unit_machine_counts_as_running_until_its_end_is_written_down(monkeypatch):
    from backend.services import vm_qemu, vm_store

    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: False)
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm1", {"pid": 42, "unit": True})
    assert vm_qemu._is_qemu_process_alive("vm1") is True
    vm_store._RUNNING_QEMU_PROCS["vm1"]["ended"] = True
    assert vm_qemu._is_qemu_process_alive("vm1") is False
    assert "vm1" not in vm_store._RUNNING_QEMU_PROCS


def test_kiboto_stopping_right_after_its_start_reads_the_pid_file(monkeypatch):
    from backend.services import vm_qemu, vm_store

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm1", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda vm_id: 4242)
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: pid == 4242)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *a: fields)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: pytest.fail("asked to shut down"))
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    assert vm_qemu.shut_down_all(turn_off=False, keep_own_units=True) == {"shut_down": [], "turned_off": []}


@pytest.mark.parametrize(
    "vm_id,argv,tpm",
    [
        ("vm1", ["/bin/sh", "-c", "id"], False),
        ("vm1", ["qemu-system-x86_64"], False),  # not an absolute path
        ("vm1", ["/usr/bin/swtpm"], False),  # swtpm only in the vTPM unit
        ("vm1", QEMU, True),
        ("../etc", QEMU, False),
        ("vm1", [*QEMU, "bad\x00arg"], False),
    ],
)
def test_nothing_else_starts_in_a_machines_unit(vm_id, argv, tpm):
    with pytest.raises(ValueError):
        vm_unit.start_here(vm_id, argv, "/v/q.log", tpm=tpm, run=Run(), user="kiboto", **FIND)


def test_the_door_chooses_the_log_itself(monkeypatch, tmp_path):
    from backend.services import host_door, vm_store

    got = {}
    (tmp_path / "vms" / "vm1").mkdir(parents=True)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: f"{tmp_path}/vms/{vm_id}/{name}")
    monkeypatch.setattr(
        vm_unit, "start_here", lambda vm_id, argv, log, tpm=False, cpus="", **_kw: got.update(log=log, tpm=tpm) or 9
    )
    op = host_door.OPERATIONS["vm.run_unit"]
    assert set(op.args) == {"vm_id", "argv", "tpm", "cpus"}  # no path from the web process
    assert op.run("vm1", QEMU, False, "") == 9 and got == {"log": f"{tmp_path}/vms/vm1/qemu.log", "tpm": False}
    op.run("vm1", ["/usr/bin/swtpm"], True, "")
    assert got["log"] == f"{tmp_path}/vms/vm1/swtpm.log"


@pytest.mark.parametrize(
    "show,rc",
    [
        ("ExecMainCode=1\nExecMainStatus=0\n", 0),
        ("ExecMainCode=1\nExecMainStatus=1\n", 1),
        ("ExecMainCode=2\nExecMainStatus=9\n", -9),
    ],
)
def test_how_the_machine_ended_is_read_from_systemd(show, rc):
    assert vm_unit.exit_status("vm1", run=Run(show=show)) == rc


def test_the_stop_command_presses_the_power_button(tmp_path, monkeypatch):
    path = f"/tmp/kbt-{os.getpid()}-qmp.sock"
    heard = []
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def serve():
        conn, _ = srv.accept()
        conn.sendall(b'{"QMP": {}}\n')
        for _ in range(2):
            heard.append(json.loads(conn.recv(4096).decode())["execute"])
            conn.sendall(b'{"return": {}}\n')
        conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        assert vm_unit._qmp(path, "system_powerdown") is True
        t.join(2)
        assert heard == ["qmp_capabilities", "system_powerdown"]
    finally:
        srv.close()
        os.unlink(path)
    assert vm_unit.stop("../x", 0) == 2
    assert vm_unit.stop("nosuchvm", 0, wait_secs=0) == 0  # no monitor: systemd ends what is left
    assert vm_unit.main(["x", "bogus"]) == 2
    assert vm_unit.main(["x", "stop", "nosuchvm", "notapid"]) == 0


def test_kiboto_stopping_leaves_unit_machines_running_but_marked_to_come_back(monkeypatch):
    from backend.services import vm_qemu, vm_store

    saved = {}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm1", "name": "HA", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: True)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *a: saved.update({vm_id: fields}) or fields)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: pytest.fail("asked to shut down"))
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm1", {"pid": 4242})
    assert vm_qemu.shut_down_all(turn_off=False, keep_own_units=True) == {"shut_down": [], "turned_off": []}
    assert saved == {"vm1": {"start_again": True}}


def test_a_machine_still_running_in_its_unit_is_watched_again_at_start(monkeypatch, tmp_path):
    from backend.services import vm_qemu, vm_store

    (tmp_path / "vm1").mkdir()
    (tmp_path / "vm1" / "qemu.pid").write_text("4242")
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / vm_id / name))
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm1", "vnc_port": 5901}, {"id": "vm2"}])
    monkeypatch.setattr(vm_qemu, "_pid_is_machine", lambda pid, vm_id: True)
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: pid == 4242)
    watched = []
    monkeypatch.setattr(vm_unit, "watch", lambda vm_id, pid, log, on_end: watched.append((vm_id, pid)))
    monkeypatch.setattr(vm_qemu._QMP_ENGINE, "watch", lambda vm_id: watched.append(("qmp", vm_id)))
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {})
    assert vm_qemu.adopt_running() == ["vm1"]
    assert (
        vm_store._RUNNING_QEMU_PROCS["vm1"]["pid"] == 4242 and vm_store._RUNNING_QEMU_PROCS["vm1"]["vnc_port"] == 5901
    )
    assert watched == [("vm1", 4242), ("qmp", "vm1")]


def test_a_unit_is_recognised_by_its_cgroup(tmp_path, monkeypatch):
    from backend.services import vm_qemu

    real_open = open

    def fake_open(path, *a, **k):
        if path == "/proc/1/cgroup":
            return real_open(tmp_path / "cg", *a, **k)
        return real_open(path, *a, **k)

    (tmp_path / "cg").write_text("0::/system.slice/kiboto-vm-vm1.service\n")
    monkeypatch.setattr("builtins.open", fake_open)
    assert vm_qemu.in_own_unit(1) is True
    (tmp_path / "cg").write_text("0::/system.slice/kiboto.service\n")
    assert vm_qemu.in_own_unit(1) is False


def test_the_stop_command_runs_as_a_plain_script_without_kibotos_config(tmp_path):
    """At shutdown the unit's stop command can't load backend.config (no data folder for it there):
    the file must run on its own with only the standard library."""
    import sys as _sys

    path = os.path.join(os.path.dirname(vm_unit.__file__), "vm_unit.py")
    done = subprocess.run(
        [_sys.executable, "-I", path, "stop", "nosuchvm", "0"],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
