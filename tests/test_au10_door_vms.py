"""The machines' folder inside the host door (OS10-DOOR-4): only the data folder's own `vms` or a
folder on a pool the kernel has mounted, never through a link put in its place; a machine's
subvolume is deleted by its id from the folder held open."""

import os
import types

import pytest

from backend import config, door, door_places, held_subvolume
from backend.hardware.pal import pool_registry, system_disk
from backend.services import pool_places, vm_places


@pytest.fixture
def pool(monkeypatch, tmp_path):
    storage = tmp_path / "storage"
    top = storage / "P"
    top.mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setattr(door_places, "live_pools", lambda: [str(top)])
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    monkeypatch.setattr(pool_registry, "load", lambda: [{"mountpoint": "/run"}])  # the web process's list
    monkeypatch.setenv(door.IN_DOOR, "1")
    return top


def test_the_recorded_place_on_a_live_pool_is_the_root(pool, monkeypatch):
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(pool / "vms"))
    assert vm_places.root() == str(pool / "vms")  # not made yet: make_here makes it
    (pool / "vms").mkdir()
    assert vm_places.root() == str(pool / "vms") and vm_places.managed()


def test_a_link_in_place_of_the_machines_folder_is_refused(pool, monkeypatch, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (pool / "vms").symlink_to(target)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(pool / "vms"))
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.root()
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.make_here("vm-aaa")
    assert os.listdir(target) == []


def test_an_existing_name_through_a_link_is_refused_not_answered_folder(pool, monkeypatch, tmp_path):
    """A trial: place_make for a machine already in the linked folder answered OK "folder", as the
    name's existence was asked before the machines' folder was checked."""
    target = tmp_path / "elsewhere"
    (target / "vm-aaa").mkdir(parents=True)
    (pool / "vms").symlink_to(target)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(pool / "vms"))
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.make_here("vm-aaa")


def test_a_machines_own_folder_that_is_a_link_is_refused(pool, monkeypatch, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (pool / "vms").mkdir()
    (pool / "vms" / "vm-bbb").symlink_to(tmp_path / "elsewhere")
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(pool / "vms"))
    with pytest.raises(vm_places.PlaceRefused, match="is a link"):
        vm_places.make_here("vm-bbb")
    (pool / "vms" / "vm-ccc").mkdir()
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder")
    assert vm_places.make_here("vm-ccc") == "folder"  # a real one that is there is answered as before


def test_a_place_the_pool_list_names_is_not_a_pool_in_the_door(pool, monkeypatch, tmp_path):
    monkeypatch.setattr(pool_places, "vms_root", lambda d: "/run/modprobe.d")
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.root()
    # the data folder's own folder linked elsewhere: refused, nothing made where it points
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(vm_places, "DATA_DIR", str(data))
    (data / "vms").symlink_to(tmp_path / "missing-target")
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(data / "vms"))
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.root()
    os.remove(data / "vms")
    assert vm_places.root() == str(data / "vms")
    assert not vm_places.managed()  # the system disk: machines stay plain folders there


def test_the_web_user_gets_the_folder_not_what_a_link_points_at(monkeypatch, tmp_path):
    import pwd

    seen = []
    monkeypatch.setattr(pwd, "getpwnam", lambda name: types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid()))
    monkeypatch.setattr(vm_places.os, "chown", lambda p, u, g, follow_symlinks=True: seen.append(follow_symlinks))
    vm_places._give_to_web_user(str(tmp_path))
    assert seen == [False]


def test_a_machines_subvolume_is_deleted_by_its_id(pool, monkeypatch):
    from backend.hardware.pal import generic_linux

    (pool / "vms" / "vm-aaa").mkdir(parents=True)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(pool / "vms"))
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda p: "")
    monkeypatch.setattr(generic_linux, "is_subvolume", lambda p: True)
    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256)
    calls = []

    def btrfs(args, timeout=120):
        calls.append(args)
        return types.SimpleNamespace(returncode=0, stdout="300\n")

    monkeypatch.setattr(held_subvolume, "_btrfs", btrfs)
    assert vm_places.drop_here("vm-aaa") is True
    assert calls[-1][:4] == ["subvolume", "delete", "--subvolid", "300"]
    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 12)  # not a subvolume's top after all
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.drop_here("vm-aaa")


def test_outside_the_door_the_machines_folder_is_resolved_as_before(monkeypatch, tmp_path):
    monkeypatch.delenv(door.IN_DOOR, raising=False)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(tmp_path))
    assert vm_places.root() == os.path.realpath(tmp_path)
