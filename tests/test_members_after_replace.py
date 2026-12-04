"""After a drive was replaced from the app, the pool's record names the drives it is on now."""

import os

from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_registry


def _record(tmp_path, monkeypatch, fs, members):
    monkeypatch.setattr(pool_registry, "DATA_DIR", str(tmp_path))
    pool_registry.record("media", fs, "raid1", "0d68d8be-7771-40fb-bdc4-ea56c44ae2f6", members, "/mnt/storage/media")


def test_the_replaced_drive_goes_and_the_new_one_comes(tmp_path, monkeypatch):
    _record(tmp_path, monkeypatch, "zfs", ["/dev/disk/by-id/virtio-KBTESTDISK1", "/dev/disk/by-id/virtio-KBTESTDISK6"])
    got = gl.members_after_replace(
        "media", "/dev/disk/by-id/virtio-KBTESTDISK6-part1", "/dev/disk/by-id/virtio-KBTESTDISK4"
    )
    assert got == ["/dev/disk/by-id/virtio-KBTESTDISK1", "/dev/disk/by-id/virtio-KBTESTDISK4"]
    assert pool_registry.find("media")["members"] == got
    assert gl.members_after_replace("nothing", "a", "b") is None


def test_a_missing_btrfs_drive_is_the_one_the_kernel_no_longer_lists(tmp_path, monkeypatch):
    dev = tmp_path / "dev"
    dev.mkdir()
    (dev / "vdd").write_text("")
    (dev / "vde").write_text("")
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    os.symlink(dev / "vdd", by_id / "virtio-KBTESTDISK3")
    os.symlink(dev / "vde", by_id / "virtio-KBTESTDISK4")
    _record(tmp_path, monkeypatch, "btrfs", [str(by_id / "virtio-KBTESTDISK3"), str(by_id / "virtio-KBTESTDISK4")])
    monkeypatch.setattr(gl, "btrfs_sysfs", lambda uuid: (["vdd"], True))
    got = gl.members_after_replace("media", "missing drive 2", "/dev/disk/by-id/virtio-KBTESTDISK2")
    assert got == [str(by_id / "virtio-KBTESTDISK3"), "/dev/disk/by-id/virtio-KBTESTDISK2"]


def test_the_record_follows_only_a_started_replacement(monkeypatch):
    seen = []
    monkeypatch.setattr(gl, "members_after_replace", lambda *a: seen.append(a))
    adapter = gl.GenericLinuxStorageAdapter.__new__(gl.GenericLinuxStorageAdapter)
    monkeypatch.setattr(gl, "_through_door", lambda op, here, **kw: {"started": True, "old": "o", "new": "n"})
    adapter.replace_drive("media", "o", "n")
    monkeypatch.setattr(gl, "_through_door", lambda op, here, **kw: {"started": False, "why": "busy"})
    adapter.replace_drive("media", "o", "n")
    assert seen == [("media", "o", "n")]


U0, U1, U_SPARE = (f"{n}{n}{n}{n}{n}{n}{n}{n}-1111-4111-8111-11111111111{n}" for n in (0, 1, 2))


def _luks_machine(tmp_path, monkeypatch, links):
    """/dev/disk/by-uuid with each LUKS container's drive, and each drive's lasting name."""
    from backend.hardware.pal import drive_replace, pool_luks

    dev, by_uuid = tmp_path / "dev", tmp_path / "by-uuid"
    dev.mkdir()
    by_uuid.mkdir()
    for u, disk in links.items():
        (dev / disk).write_text("")
        os.symlink(dev / disk, by_uuid / u)
    monkeypatch.setattr(pool_luks, "BY_UUID", str(by_uuid))
    monkeypatch.setattr(drive_replace, "by_id", lambda path: f"/dev/disk/by-id/ata-{os.path.basename(path)}")
    monkeypatch.setattr(gl, "btrfs_sysfs", lambda uuid: (["dm-0", "dm-1"], False))  # the kernel names the mappers
    monkeypatch.setattr(pool_registry, "DATA_DIR", str(tmp_path))


def test_an_encrypted_pool_keeps_naming_its_drives_after_a_copy_to_a_spare(tmp_path, monkeypatch):
    """The copy answers old = new = /dev/mapper/kb-<pool>-0 (the container keeps its name and moves
    onto the spare): the record names the spare and the other drive, never the mapper."""
    _luks_machine(tmp_path, monkeypatch, {U0: "sdb", U1: "sdc", U_SPARE: "sdd"})
    members = ["/dev/disk/by-id/ata-sdb", "/dev/disk/by-id/ata-sdc"]
    pool_registry.record(
        "lb", "btrfs", "raid1", "0d68d8be-7771-40fb-bdc4-ea56c44ae2f6", members, "/mnt/storage/lb", luks=[U0, U1]
    )
    pool_registry.set_luks("lb", [U_SPARE, U1])  # the copy switched place 0 to the spare (switch_luks_copy)
    got = gl.members_after_replace("lb", "/dev/mapper/kb-lb-0", "/dev/mapper/kb-lb-0")
    assert got == ["/dev/disk/by-id/ata-sdd", "/dev/disk/by-id/ata-sdc"]
    assert pool_registry.find("lb")["members"] == got


def test_an_encrypted_pool_whose_drive_cannot_be_found_keeps_its_record(tmp_path, monkeypatch):
    _luks_machine(tmp_path, monkeypatch, {U0: "sdb"})  # place 1's container is not there now
    members = ["/dev/disk/by-id/ata-sdb", "/dev/disk/by-id/ata-sdc"]
    pool_registry.record(
        "lb", "btrfs", "raid1", "0d68d8be-7771-40fb-bdc4-ea56c44ae2f6", members, "/mnt/storage/lb", luks=[U0, U1]
    )
    assert gl.members_after_replace("lb", "", "/dev/mapper/kb-lb-1") is None
    assert pool_registry.find("lb")["members"] == members  # never emptied, never a mapper path
