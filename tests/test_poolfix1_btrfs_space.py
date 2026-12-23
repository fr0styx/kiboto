"""What a btrfs pool can still hold, on drives of different sizes too (poolfix-1).

A two-copy pool of 1, 1.5 and 3 GiB drives showed 1.37 GB free and 2.95 GB in all (the kernel's
statfs, which pairs the smallest drives first) while it held 2.38 GB. The space is now worked out
from each drive's size and use, as btrfs fills the drives with the most room first."""

import fcntl
import os
import struct

import pytest

from backend.hardware.pal import btrfs_space
from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal.btrfs_space import fits
from backend.hardware.pal.generic_linux import btrfs_room
from backend.hardware.pal_storage import GenericLinuxStorageAdapter

TB = 10**12
MIB = 1024 * 1024
GIB = 1024 * MIB
UUID = "0d68d8be-7771-40fb-bdc4-ea56c44ae2f6"

# [profile, drives' free bytes, what fits]: the same table as frontend/src/__tests__/pool_mixed.test.js
TABLE = [
    ("single", [4 * TB, 4 * TB, 4 * TB], 12 * TB),
    ("single", [12 * TB, 4 * TB, 6 * TB], 22 * TB),
    ("raid0", [12 * TB, 4 * TB, 6 * TB], 22 * TB),
    ("dup", [4 * TB], 2 * TB),
    ("raid1", [4 * TB, 4 * TB, 4 * TB], 6 * TB),
    ("raid1", [12 * TB, 4 * TB, 6 * TB], 10 * TB),
    ("raid1", [12 * TB, 2 * TB], 2 * TB),
    ("raid1", [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 4 * TB),
    ("raid1", [4 * TB], 0),
    ("raid1c3", [4 * TB, 4 * TB, 4 * TB], 4 * TB),
    ("raid1c3", [12 * TB, 4 * TB, 6 * TB], 4 * TB),
    ("raid1c3", [4 * TB, 4 * TB, 4 * TB, 4 * TB, 4 * TB], 20 * TB / 3),
    ("raid1c4", [12 * TB, 4 * TB, 6 * TB], 0),
    ("raid1c4", [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 4 * TB / 3),
    ("raid10", [12 * TB, 4 * TB, 6 * TB], 10 * TB),
    ("raid10", [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 8 * TB / 3),
    ("raid10", [4 * TB, 4 * TB, 4 * TB, 4 * TB], 8 * TB),
    ("raid5", [4 * TB, 4 * TB, 4 * TB], 8 * TB),
    ("raid5", [12 * TB, 4 * TB, 6 * TB], 10 * TB),
    ("raid6", [1 * TB, 1 * TB, 1 * TB, 1 * TB, 4 * TB], 3 * TB),
]


@pytest.mark.parametrize(("profile", "free", "held"), TABLE)
def test_what_fits_per_profile(profile, free, held):
    assert abs(fits(profile, free) - held) / max(held, 1) < 0.001


def test_profiles_it_does_not_know_and_odd_input():
    assert fits("raid7", [4 * TB, 4 * TB]) is None
    assert fits("RAID1", [4 * TB, 4 * TB]) == 4 * TB
    assert fits("raid1", [-5, 4 * TB, 4 * TB]) == 4 * TB  # a drive with less than nothing: nothing
    assert abs(fits("raid10", [4 * TB, 4 * TB, 4 * TB]) - 6 * TB) / (6 * TB) < 0.001  # two at a time, in turn
    assert fits("raid10", [4 * TB]) == 0 and fits("raid6", [4 * TB, 4 * TB]) == 0


def _sysfs(root, total=2 * GIB, used=100 * MIB, kinds=("raid1",)):
    base = root / "fs" / "btrfs" / UUID / "allocation" / "data"
    base.mkdir(parents=True)
    (base / "total_bytes").write_text(f"{total}\n")
    (base / "bytes_used").write_text(f"{used}\n")
    for k in kinds:
        (base / k).mkdir()
    return str(root)


def test_free_space_of_the_trial_pool(tmp_path):
    """The trial's pool: drives of 1, 1.5 and 3 GiB right after it was made, 288 MiB of btrfs's own
    pieces on the two largest. It really held 2,382,364,672 bytes."""
    sys_root = _sysfs(tmp_path, total=0, used=0)
    sizes = [(GIB, 0), (int(1.5 * GIB), 288 * MIB), (3 * GIB, 288 * MIB)]
    free = btrfs_space.free_bytes("/mnt/storage/t5mix", UUID, sys_root, read_drives=lambda mp: sizes)
    assert free == min((5.5 * GIB - 576 * MIB - 3 * MIB) // 2, GIB - MIB + 1.5 * GIB - 289 * MIB)
    assert abs(free - 2_382_364_672) / 2_382_364_672 < 0.01
    # the free part of the pieces made for files counts too
    sys_root = _sysfs(tmp_path / "b", total=2 * GIB, used=100 * MIB)
    sizes = [(8 * GIB, 2 * GIB), (8 * GIB, 2 * GIB)]
    free = btrfs_space.free_bytes("/mnt/storage/media", UUID, sys_root, read_drives=lambda mp: sizes)
    assert free == (2 * GIB - 100 * MIB) + (6 * GIB - MIB)


def test_nothing_is_said_when_it_cannot_be_told(tmp_path):
    two = lambda mp: [(8 * GIB, 0), (8 * GIB, 0)]  # noqa: E731
    assert btrfs_space.free_bytes("/x", "not-a-uuid", str(tmp_path), read_drives=two) is None
    assert btrfs_space.free_bytes("/x", UUID, str(tmp_path), read_drives=two) is None  # not mounted here
    root = _sysfs(tmp_path / "a", kinds=("raid1", "single"))  # a change of profile under way
    assert btrfs_space.free_bytes("/x", UUID, root, read_drives=two) is None
    root = _sysfs(tmp_path / "b", kinds=("raid7",))
    assert btrfs_space.free_bytes("/x", UUID, root, read_drives=two) is None
    root = _sysfs(tmp_path / "c")
    assert btrfs_space.free_bytes("/x", UUID, root, read_drives=lambda mp: None) is None
    (tmp_path / "c" / "fs" / "btrfs" / UUID / "allocation" / "data" / "bytes_used").write_text("lots\n")
    assert btrfs_space.free_bytes("/x", UUID, root, read_drives=two) is None


class _Kernel:
    """The file system's answers to FS_INFO and DEV_INFO: `drives` maps an id to (used, size)."""

    def __init__(self, drives, count=None, fail_info=False):
        self.drives, self.count, self.fail_info = drives, count, fail_info
        self.asked = []

    def __call__(self, fd, request, buf):
        if request == btrfs_space._FS_INFO:
            if self.fail_info:
                raise OSError(25, "Inappropriate ioctl for device")
            count = len(self.drives) if self.count is None else self.count
            struct.pack_into("<QQ", buf, 0, max(self.drives, default=0), count)
            return 0
        assert request == btrfs_space._DEV_INFO
        devid = struct.unpack_from("<Q", buf, 0)[0]
        self.asked.append(devid)
        if devid not in self.drives:
            raise OSError(19, "No such device")
        struct.pack_into("<QQ", buf, 24, *self.drives[devid])
        return 0


def test_each_drive_is_asked_of_the_file_system(tmp_path, monkeypatch):
    kernel = _Kernel({1: (288 * MIB, 3 * GIB), 3: (0, GIB)})  # id 2 was replaced by 3
    monkeypatch.setattr(fcntl, "ioctl", kernel)
    assert btrfs_space.drives(str(tmp_path)) == [(3 * GIB, 288 * MIB), (GIB, 0)]
    assert kernel.asked == [1, 2, 3]
    monkeypatch.setattr(fcntl, "ioctl", _Kernel({1: (0, GIB)}, count=2))  # one drive did not answer
    assert btrfs_space.drives(str(tmp_path)) is None
    monkeypatch.setattr(fcntl, "ioctl", _Kernel({}, fail_info=True))  # not a btrfs folder
    assert btrfs_space.drives(str(tmp_path)) is None
    assert btrfs_space.drives(str(tmp_path / "nope")) is None
    (tmp_path / "file").write_text("")
    assert btrfs_space.drives(str(tmp_path / "file")) is None


def test_the_request_numbers_are_the_kernels():
    # _IOR(0x94, 31, 1024) and _IOWR(0x94, 30, 4096), as linux/btrfs.h says
    assert btrfs_space._FS_INFO == 0x8400941F
    assert btrfs_space._DEV_INFO == 0xD000941E


def test_a_folder_that_is_not_btrfs_answers_nothing(tmp_path):
    if not hasattr(fcntl, "ioctl") or os.uname().sysname != "Linux":
        assert btrfs_space.drives(str(tmp_path)) is None
        return
    found = btrfs_space.drives(str(tmp_path))
    assert found is None or all(size > 0 for size, _used in found)  # a btrfs temp folder answers


class _Pool:
    def __init__(self, used, free, total):
        self.mountpoint, self.used_bytes, self.free_bytes, self.total_bytes, self.used_pct = "/m", used, free, total, 0


def test_the_pool_shows_what_it_holds(monkeypatch):
    pool = _Pool(5_914_624, 1_367_932_928, 2_952_790_016)  # what the trial's page said
    monkeypatch.setattr(btrfs_space, "free_bytes", lambda mp, uuid, sys_root="": 2_380_267_520)
    btrfs_room(pool, UUID)
    assert (pool.free_bytes, pool.total_bytes) == (2_380_267_520, 2_386_182_144)
    assert pool.used_pct == round(5_914_624 / 2_386_182_144 * 100, 1)
    monkeypatch.setattr(btrfs_space, "free_bytes", lambda mp, uuid, sys_root="": None)
    before = _Pool(1, 2, 3)
    btrfs_room(before, UUID)
    assert (before.free_bytes, before.total_bytes) == (2, 3)  # the kernel's figure stays


@pytest.fixture
def nas(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/")  # any folder counts as inside the storage folder
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))

    def run(cmd):
        if cmd[:3] == ["findmnt", "-rno", "UUID"]:
            return 0, UUID + "\n", ""
        return 0, "", ""

    adapter._run_cmd = run
    adapter._discover_hal_disks = lambda: []
    adapter._zfs_pools = lambda: []
    return adapter


def test_the_pools_list_uses_it_for_a_healthy_btrfs_pool(nas, tmp_path, monkeypatch):
    mp = tmp_path / "pools" / "media"
    mp.mkdir(parents=True)
    reg.record("media", "btrfs", "raid1", UUID, [], str(mp))
    seen = []
    monkeypatch.setattr(btrfs_space, "free_bytes", lambda m, uuid, sys_root="": seen.append((m, uuid)) or 7 * GIB)
    pool = next(p for p in nas.list_pools() if p.id == "media")
    assert seen == [(str(mp), UUID)]
    assert pool.free_bytes == 7 * GIB and pool.total_bytes == pool.used_bytes + 7 * GIB
    # a pool waiting for a drive change to be checked keeps the kernel's figure
    rows = reg.load()
    rows[0]["pending_change"] = {"kind": "add"}
    reg._save(rows)
    seen.clear()
    assert next(p for p in nas.list_pools() if p.id == "media").status == "DEGRADED" and seen == []
