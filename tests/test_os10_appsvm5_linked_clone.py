"""OS10-APPSVM-5: a linked clone of a machine in a dataset or subvolume of its own (Kiboto OS's
default) is refused before the new machine's dataset is made, and a refusal later leaves no empty
folder behind."""

import os

import pytest

from backend.services import vm_clone, vm_places, vm_qemu, vm_store, vm_tools
from tests.vmr_helpers import rec


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(vm_tools, "run", lambda argv, timeout=60, **_kw: "")
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None: {"format": "qcow2"})
    vm_dir = os.path.dirname(vm_store.vm_file("vm-src5", "x"))
    os.makedirs(vm_dir, exist_ok=True)
    disk = os.path.join(vm_dir, "disk.qcow2")
    with open(disk, "w") as f:
        f.write("SYSTEM")
    vm = rec("vm-src5", "src5", disk_path=disk, secondary_disks=[])
    vm_qemu._save_vms([vm])
    return vm


def _new_folders(before):
    top = os.path.dirname(os.path.dirname(vm_store.vm_file("vm-src5", "x")))
    return sorted(set(os.listdir(top)) - before)


def _folders():
    return set(os.listdir(os.path.dirname(os.path.dirname(vm_store.vm_file("vm-src5", "x")))))


def test_a_disk_on_another_file_system_is_refused_before_anything_is_made(source, monkeypatch):
    made = []
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: made.append(vm_id))
    real_stat = os.stat

    def stat(path, *a, **kw):
        st = real_stat(path, *a, **kw)
        if str(path) == source["disk_path"]:  # the machine's own dataset: another st_dev
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1, *tuple(st)[3:]))
        return st

    monkeypatch.setattr(vm_clone.os, "stat", stat)
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(source, [source], "linked5", True, False, None, lambda new: None)
    assert e.value.text_key == "srv.vmx_linked_place" and "full clone" in str(e.value)
    assert made == []


def test_a_raw_disk_is_refused_up_front(source, monkeypatch):
    made = []
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: made.append(vm_id))
    raw = {**source, "disk_format": "raw"}
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(raw, [raw], "linked6", True, False, None, lambda new: None)
    assert e.value.text_key == "srv.vmx_linked_format" and made == []


def test_a_refusal_after_the_folder_was_made_leaves_none(source, monkeypatch):
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None: {"snapshots": [{"name": "s"}]})
    before = _folders()
    with pytest.raises(vm_clone.CopyRefused):
        vm_clone.clone(source, [source], "linked7", True, False, None, lambda new: None)
    assert [f for f in _new_folders(before) if f.startswith("vm-")] == []


def test_a_refused_clones_dataset_is_dropped(monkeypatch):
    dropped = []
    monkeypatch.setattr(vm_places, "kind", lambda path: "dataset")
    monkeypatch.setattr(vm_places, "drop_after_delete", lambda vm_id: dropped.append(vm_id))
    vm_clone._drop_new_place("vm-abcd1234")
    assert dropped == ["vm-abcd1234"]


def test_a_machine_linked_already_needs_no_place_check(source):
    vm_clone._linked_ok({**source, "disk_base": "/x/_bases/b.qcow2"}, {"format": "qcow2", "path": "/gone"})
