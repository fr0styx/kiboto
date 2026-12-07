"""People's private folders made and retired by the host door through the homes folder held open
(OS10-DOOR-1), and the door's pool answers taken from the kernel, never from pools.json
(OS10-DOOR-13)."""

import os
import types

import pytest

from backend import config, door, door_places
from backend.hardware import fs_quota
from backend.hardware.pal import pool_registry, system_disk
from backend.services import door_homes, homes_versions
from backend.services import user_spaces as us


@pytest.fixture
def homes(monkeypatch, tmp_path):
    storage = tmp_path / "storage"
    pool = storage / "P"
    pool.mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setenv(door.IN_DOOR, "1")
    monkeypatch.setattr("backend.places.homes_root", lambda: str(pool / "homes"))
    monkeypatch.setattr(door_homes, "_ok", lambda args, timeout=60: False)  # no btrfs here
    monkeypatch.setattr(door_homes, "_run", lambda args, timeout=60: None)
    monkeypatch.setattr(fs_quota, "zfs_child_dataset", lambda *a, **_kw: None)
    monkeypatch.setattr(us, "_serves_files", lambda: False)
    monkeypatch.setattr(system_disk, "applies", lambda: False)
    monkeypatch.setattr(homes_versions, "drop_person_snapshots", lambda person: 0)
    monkeypatch.setattr(homes_versions, "person_snapshots", lambda person: [])
    people = {"ana", "ben"}
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"username": u} if u in people else None)
    return pool


def _swap_for_link(pool, target):
    os.rename(pool / "homes", pool / "homes.x")
    os.symlink(target, pool / "homes")


def test_a_home_is_made_in_the_homes_folder(homes):
    got = us.home_in_door("ana", 0)
    assert got["home"] == str(homes / "homes" / "ana")
    assert (homes / "homes" / "ana").is_dir()
    assert oct((homes / "homes" / "ana").stat().st_mode & 0o777) == "0o770"
    assert us.home_in_door("ana", 0)["subvolume"] is False  # there already


def test_a_link_in_place_of_the_homes_folder_is_refused_and_nothing_is_made(homes, tmp_path):
    (homes / "homes").mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    _swap_for_link(homes, scratch)
    with pytest.raises(OSError):
        us.home_in_door("ana", 0)
    with pytest.raises(OSError):
        us.retire_in_door("cleo", "delete")
    assert os.listdir(scratch) == []


def test_retiring_through_a_link_deletes_nothing_outside(homes, tmp_path):
    victim = tmp_path / "scratch"
    (victim / "cleo").mkdir(parents=True)
    (victim / "cleo" / "keep.txt").write_text("x")
    (homes / "homes").mkdir()
    _swap_for_link(homes, victim)
    for choice in ("delete", "keep", "give"):
        with pytest.raises(OSError):
            us.retire_in_door("cleo", choice, "ana" if choice == "give" else "")
    assert (victim / "cleo" / "keep.txt").read_text() == "x"
    assert sorted(os.listdir(victim)) == ["cleo"]


def test_a_persons_folder_that_is_a_link_is_refused(homes, tmp_path):
    victim = tmp_path / "scratch"
    victim.mkdir()
    (victim / "f").write_text("x")
    (homes / "homes").mkdir()
    os.symlink(victim, homes / "homes" / "cleo")
    with pytest.raises(PermissionError):
        us.retire_in_door("cleo", "delete")
    os.symlink(victim, homes / "homes" / "ana")
    with pytest.raises(PermissionError):
        us.home_in_door("ana", 0)
    assert os.listdir(victim) == ["f"]


def test_keep_give_and_delete_work_by_name(homes):
    root = homes / "homes"
    for who in ("cleo", "dan", "eve"):
        (root / who).mkdir(parents=True)
        (root / who / "a.txt").write_text(who)
    kept = us.retire_in_door("cleo", "keep")
    assert kept["files"] == "kept" and os.path.basename(kept["where"]).startswith("cleo-former-")
    assert (root / os.path.basename(kept["where"]) / "a.txt").read_text() == "cleo"
    given = us.retire_in_door("dan", "give", "ana")
    assert given == {"files": "given", "to": "ana", "where": str(root / "ana" / "From dan")}
    assert (root / "ana" / "From dan" / "a.txt").read_text() == "dan" and not (root / "dan").exists()
    assert us.retire_in_door("eve", "delete") == {"files": "deleted"} and not (root / "eve").exists()
    assert us.retire_in_door("fay", "delete") == {"files": "none"}


def test_give_across_filesystems_copies_through_the_held_folders(homes, monkeypatch):
    root = homes / "homes"
    (root / "dan").mkdir(parents=True)
    (root / "dan" / "a.txt").write_text("dan")
    calls = []
    monkeypatch.setattr(door_homes, "_same_fs", lambda a, b: False)  # each folder on a filesystem of its own
    monkeypatch.setattr(door_homes, "_ok", lambda args, timeout=60: calls.append(args) or args[0] == "cp")
    assert us.retire_in_door("dan", "give", "ana")["files"] == "given"
    assert any(c[:3] == ["cp", "-a", "--"] for c in calls)


def test_a_btrfs_home_is_deleted_by_its_id(homes, monkeypatch):
    from backend import held_subvolume

    (homes / "homes" / "eve").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256)  # a subvolume's top

    def btrfs(args, timeout=120):
        calls.append(args)
        return types.SimpleNamespace(returncode=0, stdout="261\n")

    monkeypatch.setattr(held_subvolume, "_btrfs", btrfs)
    assert us.retire_in_door("eve", "delete") == {"files": "deleted"}
    assert calls[0][:2] == ["inspect-internal", "rootid"]
    assert calls[1][:4] == ["subvolume", "delete", "--subvolid", "261"]


def test_a_zfs_home_is_destroyed_and_renamed_by_its_dataset(homes, monkeypatch):
    (homes / "homes" / "eve").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(door_homes, "_dataset_of", lambda fd, where: "tank/homes/eve")
    monkeypatch.setattr(door_homes, "_ok", lambda args, timeout=60: calls.append(args) or True)
    us.retire_in_door("eve", "keep")
    assert calls[0][:4] == ["zfs", "rename", "--", "tank/homes/eve"]
    us.retire_in_door("eve", "delete")
    assert calls[1] == ["zfs", "destroy", "-r", "--", "tank/homes/eve"]


def test_the_limit_is_set_on_the_held_folder(homes, monkeypatch):
    seen = []
    # the folder held open reaches apply as /proc/self/fd/N on Linux: seen as the folder it is, while it is held
    monkeypatch.setattr(
        fs_quota, "apply", lambda path, limit, **_kw: seen.append(os.path.realpath(path)) or {"enforced": False}
    )
    us.home_in_door("ana", 10)
    us.home_in_door("ben", 5, only_limit=True)  # not made: the tools find nothing
    assert len(seen) == 2 and os.path.realpath(seen[0]) == os.path.realpath(homes / "homes" / "ana")
    assert seen[1].endswith("/ben")


def test_a_new_zfs_homes_folder_lets_the_web_user_in(homes, monkeypatch):
    granted = []
    monkeypatch.setattr(
        fs_quota, "zfs_child_dataset", lambda parent, name, **_kw: os.mkdir(os.path.join(parent, name)) or "x"
    )
    monkeypatch.setattr("backend.owned.grant_web_user", lambda fd: granted.append(fd) or True)
    assert door_homes.make("ana")[1] is True
    assert len(granted) == 2  # the homes dataset and the person's


def test_the_door_reads_pools_from_the_kernel_not_the_pool_list(monkeypatch):
    monkeypatch.setattr(pool_registry, "load", lambda: [{"mountpoint": "/run"}, {"mountpoint": "/etc"}])
    monkeypatch.setattr(door_places, "live_pools", lambda: ["/mnt/storage/P"])
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    assert system_disk.on_it("/run/x") is False  # outside the door the list is read
    monkeypatch.setenv(door.IN_DOOR, "1")
    assert system_disk.on_it("/run/x") is True
    assert system_disk.on_it("/etc/systemd/system") is True
    assert system_disk.on_it("/mnt/storage/P/vms") is False
    assert system_disk.home_place("/etc/x/homes/ana") == "waits"


def test_held_refuses_what_is_outside_storage(homes, tmp_path):
    with pytest.raises(PermissionError):
        door_places.held(str(tmp_path))
    with pytest.raises(ValueError):
        door_places.held("relative")
    fd = door_places.held(str(homes))
    os.close(fd)
