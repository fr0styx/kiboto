"""OS10-APPSVM-9: a machine that is being moved into its own dataset, restored, backed up, or whose
disks a clone is filling or copying from, is not deleted; the list says so, so Delete is not offered."""

import pytest

from backend.api import vms as vms_api
from backend.services import vm_backup, vm_clone, vm_store
from tests.vmr_helpers import rec


@pytest.fixture
def machines(monkeypatch):
    src = rec("vm-del9", "del9")
    copy = rec("vm-cpy9", "cpy9", cloned_from="vm-del9", cloning="job:7")
    vms = [src, copy]
    monkeypatch.setattr(vms_api.vm_qemu, "_load_vms", lambda: [dict(v) for v in vms])
    monkeypatch.setattr(vms_api.vm_qemu, "_save_vms", lambda v: vms.__setitem__(slice(None), v))
    monkeypatch.setattr(vms_api.vm_qemu, "_sync_cleanup_qemu_process", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_store, "MOVING", set())
    monkeypatch.setattr(vm_backup, "_RUNNING", set())
    monkeypatch.setattr(vm_clone, "still_copying", lambda vm: False)
    return vms


def test_each_hold_is_said(machines, monkeypatch):
    src, copy = machines
    assert vms_api.delete_hold(src, machines) == ""
    monkeypatch.setattr(vm_store, "MOVING", {"vm-del9"})
    assert "moved or restored" in vms_api.delete_hold(src, machines)
    monkeypatch.setattr(vm_store, "MOVING", set())
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-del9"})
    assert "backup" in vms_api.delete_hold(src, machines)
    monkeypatch.setattr(vm_backup, "_RUNNING", set())
    monkeypatch.setattr(vm_clone, "still_copying", lambda vm: vm.get("id") == "vm-cpy9")
    assert "still being copied" in vms_api.delete_hold(copy, machines)
    assert "copy of this machine" in vms_api.delete_hold(src, machines)


def test_delete_refuses_with_the_reason_and_keeps_the_machine(machines, monkeypatch):
    monkeypatch.setattr(vm_store, "MOVING", {"vm-del9"})
    with pytest.raises(vms_api.HTTPException) as e:
        vms_api.delete_vm("vm-del9", True, None)
    assert e.value.status_code == 409 and "moved or restored" in e.value.detail
    assert [v["id"] for v in machines] == ["vm-del9", "vm-cpy9"]


def test_the_list_carries_the_hold(client, auth_headers, machines, monkeypatch):
    monkeypatch.setattr(vms_api.vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-del9"})
    listed = {v["id"]: v for v in client.get("/api/vms?light=1", headers=auth_headers).json()}
    assert "backup" in listed["vm-del9"]["held"] and listed["vm-cpy9"]["held"] == ""
