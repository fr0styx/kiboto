"""OS9-FILESMEDIA-11: a merged (tiered) folder and an open encrypted folder sleep with the disks
they keep their files on; a FUSE folder not known here counts as unknown (asleep), never as diskless."""

import pytest

from backend import merged_folders
from backend.hardware import blockdev
from tests.test_ai08_blockdev import _sys, mnt


@pytest.fixture
def layout(tmp_path, monkeypatch):
    sysroot = _sys(
        tmp_path,
        {
            "sdb": {"parts": ["sdb1"], "majmin": "8:17", "majmin_part": "sdb1"},
            "nvme0n1": {"rot": "0", "majmin": "259:0"},
        },
    )
    mounts = [
        mnt("/", "ext4", "/dev/nvme0n1", "259:0"),
        mnt("/mnt/slow", "ext4", "/dev/sdb1", "8:17"),
        mnt("/mnt/storage/Photos", "fuse.mergerfs", "photos"),
        mnt("/mnt/storage/Docs", "fuse.mergerfs", "/mnt/fast/.docs:/mnt/slow/.docs"),
        mnt("/mnt/storage/Fast", "fuse.mergerfs", "/mnt/fast/.a:/mnt/fast/.b"),
        mnt("/mnt/slow/Vault/open", "fuse.gocryptfs", "/mnt/slow/Vault/.cipher"),
        mnt("/mnt/odd", "fuse.mystery", "mystery"),
        mnt("/mnt/loop", "fuse.mergerfs", "/mnt/loop/x"),
    ]
    monkeypatch.setattr(
        merged_folders,
        "merges",
        lambda: [{"name": "Photos", "path": "/mnt/storage/Photos", "fast": "/mnt/fast/.p", "slow": "/mnt/slow/.p"}],
    )
    return mounts, sysroot


def test_a_merged_folder_has_the_disks_of_both_sides(layout):
    mounts, sysroot = layout
    assert blockdev.disks_for_path("/mnt/storage/Photos/2024/a.jpg", mounts, sysroot) == ["sdb"]
    assert blockdev.disks_for_path("/mnt/storage/Docs/a.txt", mounts, sysroot) == ["sdb"]
    assert blockdev.disks_for_path("/mnt/storage/Fast/a.txt", mounts, sysroot) == []  # both sides on the SSD


def test_an_encrypted_folder_has_the_disks_of_its_cipher_folder(layout):
    mounts, sysroot = layout
    assert blockdev.disks_for_path("/mnt/slow/Vault/open/a.txt", mounts, sysroot) == ["sdb"]


def test_unknown_fuse_and_loops_fail_closed(layout):
    mounts, sysroot = layout
    assert blockdev.disks_for_path("/mnt/odd/a", mounts, sysroot) is None
    assert blockdev.disks_for_path("/mnt/loop/a", mounts, sysroot) is None
    named = [mnt("/m", "fuse.mergerfs", "branches"), mnt("/c", "fuse.gocryptfs", "cipher")]
    assert blockdev.disks_for_path("/m/a", named, sysroot) is None
    assert blockdev.disks_for_path("/c/a", named, sysroot) is None
