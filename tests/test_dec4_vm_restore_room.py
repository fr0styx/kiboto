"""Restoring a VM backup onto a pool short of space (4 Dec): only the safe way (room for a whole copy
first), refused before anything starts, saying how many GB are missing (rounded up) and on which pool."""

import asyncio
import collections
import os

import pytest

from backend.services import vm_backup

usage = collections.namedtuple("usage", "total used free")
GB = 1024**3


def test_missing_gb_rounds_up_and_is_at_least_one():
    assert vm_backup.missing_gb(3 * GB, 1 * GB) == 2
    assert vm_backup.missing_gb(3 * GB + 1, 1 * GB) == 3
    assert vm_backup.missing_gb(GB + 5, GB) == 1
    assert vm_backup.missing_gb(10, 10) == 1


def test_the_message_names_the_pool_and_the_missing_gb():
    e = vm_backup.NotEnoughRoom(int(5.2 * GB), 2 * GB, "tank")
    assert e.missing_gb == 4 and e.pool == "tank"
    assert str(e).startswith("Not enough free space on tank to restore this machine: 4 GB more is needed")
    assert vm_backup.NotEnoughRoom(2 * GB, GB).pool == "its storage"


def test_the_pool_is_the_recorded_pool_or_the_mount(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_registry

    pool = tmp_path / "tank"
    (pool / "vms" / "vm-1").mkdir(parents=True)
    rows = [{"name": "tank", "mountpoint": str(pool)}, {"name": "outer", "mountpoint": str(tmp_path)}]
    monkeypatch.setattr(pool_registry, "load", lambda: rows)
    assert vm_backup.pool_name(str(pool / "vms" / "vm-1")) == "tank"  # the deepest recorded pool wins
    assert vm_backup.pool_name(str(pool / "vms" / "vm-new")) == "tank"  # not made yet: its parent's
    monkeypatch.setattr(pool_registry, "load", lambda: [])
    monkeypatch.setattr(vm_backup.os.path, "ismount", lambda p: os.path.realpath(p) == os.path.realpath(str(pool)))
    assert vm_backup.pool_name(str(pool / "vms" / "vm-1")) == os.path.realpath(str(pool))


def _record(tmp_path, size):
    folder = tmp_path / "backup"
    (folder / "vm_data").mkdir(parents=True)
    (folder / "vm_data" / "disk.qcow2").write_bytes(b"n" * size)
    return {"id": "vmb_1", "type": "vm", "vm_id": "vm-1", "filepath": str(folder)}


def test_a_restore_short_of_space_is_refused_before_anything_is_made(tmp_path, monkeypatch):
    from backend.services import app_backup, vm_places, vm_qemu, vm_store

    record = _record(tmp_path, 4096)
    vms = tmp_path / "pool" / "vms"
    vms.mkdir(parents=True)
    monkeypatch.setattr(app_backup, "get_app_backups_registry", lambda: [record])
    monkeypatch.setattr(vm_backup, "_manifest", lambda r: {"vm_config": {"id": "vm-1", "name": "win"}, "disks": []})
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [])
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(vms / vm_id / name))
    monkeypatch.setattr(vm_places, "hold", lambda vm_id, said: True)
    monkeypatch.setattr(vm_places, "release", lambda vm_id: None)
    made = []
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: made.append(vm_id) or "")
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    monkeypatch.setattr(vm_backup, "pool_name", lambda path: "tank")
    monkeypatch.setattr(vm_backup.shutil, "disk_usage", lambda p: usage(10 * GB, 10 * GB - 1024, 1024))
    wrote = []
    monkeypatch.setattr(vm_backup, "_write_all", lambda *a: wrote.append(a))
    with pytest.raises(vm_backup.NotEnoughRoom) as e:
        vm_backup.restore("vmb_1", as_new=True, name="win-copy")
    assert e.value.pool == "tank" and e.value.missing_gb == 1
    assert made == [] and wrote == [] and os.listdir(vms) == []  # nothing made, nothing written
    with pytest.raises(vm_backup.NotEnoughRoom):
        vm_backup.restore("vmb_1")  # over the machine itself: the same check first
    assert wrote == []


def test_the_route_says_the_missing_gb_and_the_pool(monkeypatch):
    from backend.api import vms as vms_api
    from backend.errors import ApiError

    def no_room(*a):
        raise vm_backup.NotEnoughRoom(int(7.5 * GB), 2 * GB, "fast")

    monkeypatch.setattr(vm_backup, "restore", no_room)
    with pytest.raises(ApiError) as e:
        asyncio.run(vms_api.restore_virtual_machine_backup("vmb_1"))
    assert e.value.status_code == 507 and e.value.error == "no_room"
    assert e.value.text["params"]["missing"] == 6 and e.value.text["params"]["pool"] == "fast"
    assert "on fast to restore this machine: 6 GB more is needed" in e.value.detail
