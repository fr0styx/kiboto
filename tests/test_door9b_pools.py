"""Pool operations in the host door (ADR 0006): what is unmounted, erased, exported, destroyed,
locked or mounted is taken from the kernel's mounts inside the storage root and matched to the pool
by its id, never from the web process's pool list; nothing on the system disk; a folder or device
that would read as an option is refused; new and imported pools are mounted on a folder the door
makes directly in the storage root. Root actions are faked."""

import os
from types import SimpleNamespace

import pytest

from backend import config, door, door_places
from backend.hardware.pal import pool_encryption, pool_live, pool_rules
from backend.hardware.pal import pool_erase as pe
from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal.base import StoragePool
from backend.hardware.pal_storage import GenericLinuxStorageAdapter

STORE = "/mnt/storage"


def _runner(answers=()):
    calls = []

    def run(cmd, **_kw):
        calls.append(cmd)
        for prefix, ans in answers:
            if cmd[: len(prefix)] == prefix:
                return ans
        return 0, "", ""

    run.calls = calls
    return run


@pytest.fixture
def in_door(monkeypatch):
    """The door, with the pool "media" (btrfs, id u-1) mounted at /mnt/storage/media and "tank" (ZFS)."""
    monkeypatch.setattr(config, "POOL_PATH", STORE)
    monkeypatch.setattr(door, "inside", lambda: True)
    monkeypatch.setattr(door_places, "live_pools", lambda: [f"{STORE}/media", f"{STORE}/tank"])
    monkeypatch.setattr(
        door_places,
        "sources",
        lambda mountinfo="", pool_kinds_only=True: [(f"{STORE}/media", "/dev/sdc"), (f"{STORE}/tank", "tank")],
    )
    reg.record("media", "btrfs", "raid1", "u-1", ["/dev/sdc"], f"{STORE}/media")
    reg.record("docs", "ext4", "single", "e-1", ["/dev/sdf"], "/var/lib/docker")  # a row put there by hand


# --- the pool's folder as the kernel has it ---------------------------------------------------------
def test_a_folder_counts_only_while_this_very_pool_is_mounted_there(in_door):
    run = _runner([(["findmnt"], (0, "u-1\n", ""))])
    assert pool_live.mount_of("media", "btrfs", f"{STORE}/media", "u-1", run) == f"{STORE}/media"
    assert pool_live.mount_of("media", "btrfs", f"{STORE}/media", "other", run) == ""  # another filesystem
    assert pool_live.mount_of("media", "btrfs", f"{STORE}/media", "", run) == ""
    assert pool_live.mount_of("docs", "ext4", "/var/lib/docker", "e-1", run) == ""  # not a pool mounted now
    assert pool_live.mount_of("x", "btrfs", f"{STORE}/-a", "u-1", run) == ""
    assert pool_live.mount_of("tank", "zfs", f"{STORE}/tank", "", run) == f"{STORE}/tank"
    assert pool_live.mount_of("other", "zfs", f"{STORE}/tank", "", run) == ""  # another ZFS pool's top
    assert pool_live.mount_of("media", "btrfs", "", "u-1", run) == ""


def test_outside_the_door_the_folder_is_as_given(monkeypatch):
    monkeypatch.setattr(door, "inside", lambda: False)
    assert pool_live.checked("docs", "ext4", "/srv/docs", "e-1", _runner()) == "/srv/docs"


def test_the_system_drives_are_found_under_what_the_system_runs_from():
    run = _runner(
        [
            (["lsblk", "-nrpso", "PATH,TYPE", "/dev/nvme0n1p2"], (0, "/dev/nvme0n1p2 part\n/dev/nvme0n1 disk\n", "")),
            (["lsblk", "-nrpo", "PATH", "/dev/nvme0n1"], (0, "/dev/nvme0n1\n/dev/nvme0n1p1\n/dev/nvme0n1p2\n", "")),
        ]
    )
    got = pool_live.devices_under(["/dev/nvme0n1p2", "overlay"], run)
    assert got == {os.path.realpath(p) for p in ("/dev/nvme0n1", "/dev/nvme0n1p1", "/dev/nvme0n1p2")}


# --- unmount, export, destroy, rename and the rest through resolve_pool ----------------------------
@pytest.fixture
def adapter(in_door):
    a = GenericLinuxStorageAdapter(pool_path=STORE)
    run = _runner([(["findmnt", "-rno", "UUID"], (0, "u-1\n", "")), (["fuser"], (1, "", ""))])
    a._run_cmd = run
    a.list_pools = lambda: [
        StoragePool(id="media", name="media", pool_type="btrfs_raid", fs_type="btrfs", mountpoint=f"{STORE}/media"),
        StoragePool(id="docs", name="docs", pool_type="single", fs_type="ext4", mountpoint="/var/lib/docker"),
        StoragePool(id="fake", name="fake", pool_type="single", fs_type="ext4", mountpoint="-a"),
    ]
    a.ran = run.calls
    return a


def test_a_row_naming_a_system_mount_unmounts_nothing(adapter):
    for pool_id in ("docs", "fake"):
        assert adapter.resolve_pool(pool_id).mountpoint == ""
        with pytest.raises(RuntimeError, match="not mounted"):
            adapter.destroy_pool(pool_id)
        with pytest.raises(RuntimeError, match="not mounted"):
            adapter.export_pool(pool_id, force=True)
        with pytest.raises(ValueError):
            adapter._rename_pool(pool_id, "new")  # relabels only a pool mounted as itself
    assert not [c for c in adapter.ran if c[0] in ("umount", "btrfs")]


def test_the_pool_mounted_as_itself_is_unmounted_with_its_folder_after_the_options(adapter):
    assert adapter.resolve_pool("media").mountpoint == f"{STORE}/media"
    adapter.destroy_pool("media")
    assert ["umount", "-f", "--", f"{STORE}/media"] in adapter.ran
    assert adapter.get_pool_path("media") in (f"{STORE}/media", STORE)  # never a folder a row names
    assert adapter.get_pool_path("docs") != "/var/lib/docker"


# --- erase ------------------------------------------------------------------------------------------
def test_erase_refuses_a_pool_not_mounted_as_itself_and_the_system_drives(in_door, monkeypatch):
    unmounted = SimpleNamespace(id="media", name="media", fs_type="btrfs", pool_type="btrfs_raid", mountpoint="")
    with pytest.raises(pe.EraseRefused, match="not mounted"):
        pe.plan(unmounted, _runner())
    here = SimpleNamespace(**{**vars(unmounted), "mountpoint": f"{STORE}/media"})
    show = (["btrfs", "filesystem", "show"], (0, "uuid: 11111111-2222-3333-4444-555555555555\n path /dev/sdc\n", ""))
    with pytest.raises(pe.EraseRefused, match="not mounted as the pool"):  # another filesystem than the record's
        pe.plan(here, _runner([show]))
    reg.record("media", "btrfs", "raid1", "11111111-2222-3333-4444-555555555555", ["/dev/sdc"], f"{STORE}/media")
    monkeypatch.setattr(pool_live, "system_devices", lambda run: {os.path.realpath("/dev/sdc")})
    with pytest.raises(pe.EraseRefused, match="system runs from"):
        pe.plan(here, _runner([show]))
    monkeypatch.setattr(pool_live, "system_devices", lambda run: set())
    blkid = (["blkid"], (0, "UUID=11111111-2222-3333-4444-555555555555\nTYPE=btrfs\n", ""))
    p = pe.plan(here, _runner([show, blkid]))
    run = _runner()
    assert pe.execute(p, run) == ["/dev/sdc"] and run.calls[0] == ["umount", "--", f"{STORE}/media"]


# --- lock -------------------------------------------------------------------------------------------
def test_lock_unmounts_only_the_pool_mounted_as_itself(in_door, monkeypatch):
    monkeypatch.setattr(pool_encryption, "encryption_status", lambda pool_id, do=None: (True, False))
    reg.record("docs", "ext4", "single", "e-1", ["/dev/sdf"], "/var/lib/docker", luks=["1111-2222"])
    run = _runner([(["findmnt"], (0, "e-1\n", ""))])
    with pytest.raises(RuntimeError, match="not mounted where"):
        pool_encryption.lock_pool_here("docs", do=run)
    assert not [c for c in run.calls if c[0] == "umount"]
    reg.record("media", "btrfs", "raid1", "u-1", ["/dev/sdc"], f"{STORE}/media", luks=["1111-2222"])
    monkeypatch.setattr("backend.hardware.pal.pool_luks.close_all", lambda row, do: None)
    run = _runner([(["findmnt"], (0, "u-1\n", ""))])
    assert pool_encryption.lock_pool_here("media", do=run)["status"] == "locked"
    assert ["umount", "--", f"{STORE}/media"] in run.calls


@pytest.mark.parametrize(
    "system",
    [
        {"uuids": {"e-1"}, "devices": set()},  # / or /boot itself, by its id
        {"uuids": set(), "devices": {os.path.realpath("/dev/sdz2")}},  # another partition of the system disk
    ],
)
def test_taking_in_by_label_refuses_the_systems_own_filesystems(store, monkeypatch, system):
    """OS10-STORAGE-8: an ext4 /boot labelled "boot" is not a pool, whatever its label says."""
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: system["uuids"])
    monkeypatch.setattr(pool_live, "system_devices", lambda run: system["devices"])
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    run = _runner([(["findmnt", "-rno", "UUID"], (0, "e-1\n", "")), (["findmnt"], (0, "/dev/sdz2[/]\n", ""))])
    a._run_cmd = run
    with pytest.raises(Exception, match="on the system disk"):
        a._import_pool_here("boot", fs_type="ext4")
    assert ["umount", "--", str(store / "boot")] in run.calls
    assert reg.find("boot") is None and not (store / "boot").exists()  # its folder made for it is gone too


def test_taking_in_by_label_still_takes_a_pool_that_is_not_the_system(store, monkeypatch):
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: {"sys-1"})
    monkeypatch.setattr(pool_live, "system_devices", lambda run: {os.path.realpath("/dev/sda2")})
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    run = _runner([(["findmnt", "-rno", "UUID"], (0, "e-1\n", "")), (["findmnt"], (0, "/dev/sdz1\n", ""))])
    a._run_cmd = run
    assert a._import_pool_here("docs", fs_type="btrfs")["status"] == "imported"
    assert not [c for c in run.calls if c[0] == "umount"] and reg.find("docs")["uuid"] == "e-1"


@pytest.mark.parametrize("why", ["system", "no_such_pool"])
def test_a_refused_or_failed_take_in_through_the_door_leaves_no_folder(store, monkeypatch, why):
    """The door makes the folder before the take-in (door_mount_target): a take-in that is refused
    or finds no such filesystem removes it again, so no empty unwritable folder stays behind."""
    from backend.services import host_door

    monkeypatch.setattr(pool_live, "system_uuids", lambda run: {"e-1"})
    monkeypatch.setattr(pool_live, "system_devices", lambda run: set())
    kw = {"pool_id": "boot", "fs_type": "ext4", "guid": "", "target_mount": None, "force": False}
    host_door._imported(kw)
    assert (store / "boot").is_dir()  # made by the door's check
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    if why == "system":
        run = _runner([(["findmnt", "-rno", "UUID"], (0, "e-1\n", "")), (["findmnt"], (0, "/dev/sdz2\n", ""))])
        a._run_cmd = run
        with pytest.raises(Exception, match="on the system disk"):
            a._import_pool_here(**kw)
    else:
        run = _runner([(["mount"], (32, "", "can't find LABEL=boot"))])
        a._run_cmd = run
        assert a._import_pool_here(**kw)["status"] == "error"
    assert ["chattr", "-i", str(store / "boot")] in run.calls
    assert not (store / "boot").exists() and reg.find("boot") is None


def test_a_failed_take_in_keeps_the_folder_of_a_recorded_pool(store):
    """An empty folder a recorded pool mounts on (away or locked now) keeps its protection."""
    (store / "docs").mkdir()
    reg.record("docs", "ext4", "single", "e-1", ["/dev/sdf"], str(store / "docs"))
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    run = _runner([(["mount"], (32, "", "can't find LABEL=other"))])
    a._run_cmd = run
    assert a._import_pool_here("other", fs_type="ext4", target_mount=str(store / "docs"))["status"] == "error"
    assert (store / "docs").is_dir() and ["chattr", "-i", str(store / "docs")] not in run.calls
    assert not reg.unclaimed_folder(str(store / "missing"))


# --- the record at boot -----------------------------------------------------------------------------
def test_a_record_naming_the_system_disk_is_never_mounted(monkeypatch):
    monkeypatch.setattr(config, "POOL_PATH", STORE)
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: {"sys-1"})
    run = _runner()
    row = {"name": "home", "fs_type": "btrfs", "uuid": "sys-1", "mountpoint": f"{STORE}/home"}
    assert "system disk" in reg.bring_back(row, run)
    assert not [c for c in run.calls if c[0] == "mount"]
    other = {**row, "uuid": "u-9", "options": "subvolid=5"}
    assert "subvolid" in reg.bring_back(other, run) and not [c for c in run.calls if c[0] == "mount"]


def test_a_record_names_its_device_after_the_options_end(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))
    run = _runner([(["findmnt"], (1, "", ""))])
    row = {"name": "media", "fs_type": "ext4", "uuid": "e-1", "mountpoint": str(tmp_path / "media")}
    reg.bring_back(row, run)
    assert ["mount", "-o", "nosuid,nodev", "--", "UUID=e-1", str(tmp_path / "media")] in run.calls


def test_the_system_ids_are_what_the_system_runs_from():
    run = _runner([(["findmnt", "-rno", "UUID", "-M", "/"], (0, "sys-1\n", "")), (["findmnt"], (1, "", ""))])
    assert pool_live.uuids_at(pool_live.SYSTEM_MOUNTS, run) == {"sys-1"}


# --- where a new or imported pool is mounted ---------------------------------------------------------
@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "storage"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    return root


def test_a_pool_is_mounted_on_a_folder_the_door_makes_in_the_storage_root(store):
    assert pool_rules.door_mount_target(str(store / "media")) == str(store / "media")
    assert (store / "media").is_dir() and not (store / "media").is_symlink()
    assert pool_rules.door_mount_target(str(store / "media")) == str(store / "media")  # there already


@pytest.mark.parametrize("why", ["nested", "dash", "dot", "link", "file", "writable_root", "outside"])
def test_any_other_mount_folder_is_refused(store, tmp_path, why):
    target = store / "media"
    if why == "nested":
        (store / "tank").mkdir()
        target = store / "tank" / "media"  # inside a pool the web user may write
    elif why == "dash":
        target = store / "-a"
    elif why == "dot":
        target = store / ".hidden"
    elif why == "link":
        (tmp_path / "etc").mkdir()
        os.symlink(tmp_path / "etc", store / "media")
    elif why == "file":
        (store / "media").write_text("x")
    elif why == "writable_root":
        os.chmod(store, 0o777)
    elif why == "outside":
        target = tmp_path / "media"
    with pytest.raises(ValueError):
        pool_rules.door_mount_target(str(target))


def test_the_door_checks_where_new_and_imported_pools_go(store, monkeypatch):
    from backend.services import host_door

    monkeypatch.setattr("backend.hardware.disk_safety.check_disks", lambda disks, allow_erase=False: [])
    kw = {"name": "media", "fs_type": "btrfs", "profile": "single", "disks": ["/dev/sdz"], "mountpoint": ""}
    host_door._new_pool(kw)
    assert kw["mountpoint"] == str(store / "media") and (store / "media").is_dir()
    (store / "tank").mkdir()
    with pytest.raises(ValueError):
        host_door._new_pool({**kw, "mountpoint": str(store / "tank" / "inner")})
    imp = {"pool_id": "docs", "fs_type": "ext4", "guid": "", "target_mount": None}
    host_door._imported(imp)
    assert imp["target_mount"] == str(store / "docs")
    zfs = {"pool_id": "tank2", "fs_type": "zfs", "guid": "", "target_mount": None}
    host_door._imported(zfs)
    assert zfs["target_mount"] is None and not (store / "tank2").exists()  # ZFS mounts where its pool says


def test_new_and_imported_pools_name_their_device_after_the_options_end(store):
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    run = _runner([(["findmnt"], (0, "e-1\n", ""))])
    a._run_cmd = run
    (store / "docs").mkdir()
    a._import_pool_here("docs", fs_type="ext4", target_mount=str(store / "docs"))
    assert ["mount", "-t", "ext4", "-o", "ro,nosuid,nodev", "-L", "docs", "--", str(store / "docs")] in run.calls


def test_a_failed_take_in_through_the_door_keeps_a_folder_that_was_there_before(store):
    """Only a folder the door made for this take-in is removed again: an empty folder that was
    already in the storage root stays, as does its protection."""
    from backend.services import host_door

    (store / "kept").mkdir()
    kw = {"pool_id": "kept", "fs_type": "ext4", "guid": "", "target_mount": None, "force": False}
    host_door._imported(kw)
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    run = _runner([(["mount"], (32, "", "can't find LABEL=kept"))])
    a._run_cmd = run
    assert a._import_pool_here(**kw)["status"] == "error"
    assert (store / "kept").is_dir() and ["chattr", "-i", str(store / "kept")] not in run.calls
