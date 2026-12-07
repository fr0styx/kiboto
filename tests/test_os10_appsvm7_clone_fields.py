"""OS10-APPSVM-7: a clone or a "restore as new" takes over none of the original's notes about its
own folder or its linked base, and a kept folder is removed only for the machine it belongs to."""

import os

import pytest

from backend.services import vm_backup, vm_clone, vm_places, vm_qemu, vm_store, vm_tools
from tests.vmr_helpers import rec

NOTES = {
    "place_kept": "/pool/vms/vm-orig7.before-dataset-20261201-101010",
    "replaced_kept": "/pool/vms/vm-orig7.replaced",
    "restore_kept": "/pool/vms/vm-orig7.restore",
    "cloning": "job:1",
    "last_error": "boom",
}


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(vm_tools, "run", lambda argv, timeout=60, **_kw: "")
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None: {"format": "qcow2"})
    monkeypatch.setattr(vm_tools, "convert", lambda *a, **_kw: None)
    vm_dir = os.path.dirname(vm_store.vm_file("vm-orig7", "x"))
    os.makedirs(vm_dir, exist_ok=True)
    disk = os.path.join(vm_dir, "disk.qcow2")
    with open(disk, "w") as f:
        f.write("SYSTEM")
    vm = rec("vm-orig7", "orig7", disk_path=disk, disk_base="/pool/vms/_bases/b.qcow2", linked_clone=True, **NOTES)
    vm_qemu._save_vms([vm])
    return vm


def test_a_full_clone_takes_none_of_the_originals_notes(source):
    saved = []
    vm_clone.clone(source, [source], "copy7", False, False, None, saved.append)
    new = saved[0]
    assert not [k for k in ("disk_base", "linked_clone", *NOTES) if new.get(k)]  # last_error is set to None
    assert new["cloned_from"] == "vm-orig7"


def test_a_restore_as_new_takes_none_of_them():
    cfg = rec("vm-orig7", "orig7", disk_base="/b", linked_clone=True, **NOTES)
    out = vm_backup._new_identity(cfg, "copy8", set())
    assert out["id"] != "vm-orig7" and not {"disk_base", "linked_clone", *NOTES} & set(out)


def test_a_kept_folder_goes_only_for_its_own_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path))
    dropped = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, drop=(), **_kw: dropped.append((vm_id, drop)))
    kept = tmp_path / "vm-orig7.before-dataset-20261201-101010"
    kept.mkdir()
    # a copy that took the note over: the note goes, the original's folder stays
    assert vm_places.forget_kept({"id": "vm-copy7", "place_kept": str(kept)})
    assert kept.is_dir() and dropped == [("vm-copy7", ("place_kept",))]
    assert vm_places.forget_kept({"id": "vm-orig7", "place_kept": str(kept)})
    assert not kept.exists()
