"""vmfixh: deleting a machine whose unit kiboto-vm-<id> had failed left it "failed" in the system's
list for good (a deleted machine never starts again, and only a start cleared it). Delete now has the
root service clear its units (and its vTPM unit), and nothing else."""

import subprocess

import pytest

from backend import door
from backend.services import host_door, vm_unit


class Run:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def __call__(self, cmd, timeout=30):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.rc, stdout="", stderr="Unit not loaded." if self.rc else "")


def test_the_root_service_clears_only_the_machines_failed_units():
    run = Run()
    assert vm_unit.forget_here("vm1", run=run) is True
    assert run.calls == [
        ["systemctl", "reset-failed", "kiboto-vm-vm1.service"],
        ["systemctl", "reset-failed", "kiboto-vm-vm1-tpm.service"],
    ]
    assert vm_unit.forget_here("vm1", run=Run(rc=1)) is True  # a unit the system forgot already
    with pytest.raises(ValueError):
        vm_unit.forget_here("../x", run=run)


def test_the_door_takes_exactly_a_machine_id(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    forgot = []
    monkeypatch.setattr(vm_unit, "forget_here", lambda vm_id: forgot.append(vm_id) or True)
    assert host_door.handle({"op": "vm.forget_unit", "args": {"vm_id": "vm1"}}, 991)["ok"]
    assert host_door.handle({"op": "vm.forget_unit", "args": {}}, 991)["ok"] is False
    assert host_door.handle({"op": "vm.forget_unit", "args": {"vm_id": "vm1", "force": True}}, 991)["ok"] is False
    assert forgot == ["vm1"]


def test_the_web_side_asks_the_door_only_where_machines_have_units(monkeypatch):
    calls = []
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, a)))
    monkeypatch.setattr(vm_unit, "in_units", lambda: False)
    vm_unit.forget("vm1")
    assert ("vm.forget_unit", {"vm_id": "vm1"}) not in calls
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    vm_unit.forget("vm1")
    assert calls == [("vm.forget_unit", {"vm_id": "vm1"})]

    def refuse(op, **a):
        raise door.DoorError("no")

    monkeypatch.setattr(door, "call", refuse)
    vm_unit.forget("vm1")  # logged, never raised: the machine is deleted either way


def test_delete_clears_the_units(client, auth_headers, monkeypatch, tmp_path):
    import json

    from backend.api import vms
    from backend.services import vm_qemu, vm_store

    path = tmp_path / "vms.json"
    path.write_text(json.dumps([{"id": "vm-a", "name": "alpha", "state": "stopped"}]))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: False)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda vm_id, force=False: True)
    forgot = []
    monkeypatch.setattr(vms.vm_unit, "forget", lambda vm_id: forgot.append(vm_id))
    r = client.request("DELETE", "/api/vms/vm-a?purge_disks=false", headers={**auth_headers, "X-Confirmed": "true"})
    assert r.status_code == 200, r.text
    assert forgot == ["vm-a"] and json.loads(path.read_text()) == []
