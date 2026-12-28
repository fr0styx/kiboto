"""An empty drive is offered for a pool whatever the system disk is, and a drive in use never is.

The system disk used to be known here only by the name virtual machines give it (vda). On a SATA, NVMe
or encrypted one, Kiboto listed its own disk as a pool with every drive of the machine in it: setup
said "Storage ready" and no drive was free."""

import json
import os
import subprocess
from collections import namedtuple

import pytest

from backend.hardware import blockdev, hal, pal_storage
from backend.hardware.pal import generic_linux as gl

GB = 1_000_000_000
Usage = namedtuple("Usage", "total used free")


class Machine:
    """Drives as lsblk, /proc/mounts and /sys show them."""

    def __init__(self, sys):
        self.sys, self.disks, self.mounts = sys, [], []
        (sys / "class/block").mkdir(parents=True)

    def _block(self, name, at):
        at.mkdir(parents=True)
        (self.sys / "class/block" / name).symlink_to(at)

    def drive(self, name, part=None, mounted=(), rota=True):
        self._block(name, self.sys / "devices" / name)
        parts = []
        if part:
            self._block(part, self.sys / "devices" / name / part)
            (self.sys / "devices" / name / part / "partition").write_text("1")
            parts = [{"name": part, "type": "part", "mountpoint": next(iter(mounted), None), "mountpoints": [*mounted]}]
        self.disks.append(
            {"name": name, "kname": name, "type": "disk", "size": 500 * GB, "rota": rota, "children": parts}
        )
        return self

    def mapped(self, name, *under):
        """A device-mapper volume (encryption, LVM) on other block devices."""
        self._block(name, self.sys / "devices/virtual" / name)
        slaves = self.sys / "devices/virtual" / name / "slaves"
        slaves.mkdir()
        for u in under:
            (slaves / u).symlink_to(self.sys / "class/block" / u)
        return self

    def btrfs(self, *parts):
        for p in parts:
            (self.sys / "fs/btrfs/uuid-1/devices" / p).mkdir(parents=True)
        return self

    def mount(self, device, at, fstype="btrfs"):
        self.mounts.append({"device": device, "mountpoint": at, "fstype": fstype, "options": "rw"})
        return self


@pytest.fixture
def machine(monkeypatch, tmp_path):
    m = Machine(tmp_path / "sys")
    adapter = pal_storage.GenericLinuxStorageAdapter()
    monkeypatch.setattr(pal_storage, "_CACHED_ADAPTER", adapter)
    monkeypatch.setattr(adapter, "_parse_mounts", lambda: m.mounts)
    monkeypatch.setattr(adapter, "_parse_mdstat", dict)
    monkeypatch.setattr(adapter, "_is_os_overlay_or_emmc", lambda _p: False)
    monkeypatch.setattr(gl.system_disk, "applies", lambda: True)
    monkeypatch.setattr(hal.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(gl.shutil, "disk_usage", lambda _p: Usage(400 * GB, 10 * GB, 390 * GB))
    monkeypatch.setattr(blockdev, "_sys_root", lambda: str(m.sys))
    monkeypatch.setattr(hal.runtime, "in_container", lambda: False)
    real = os.path.realpath
    monkeypatch.setattr(
        gl.os.path, "realpath", lambda p, **kw: "/dev/dm-1" if p == "/dev/mapper/vg-root" else real(p, **kw)
    )

    def run(cmd, **_kw):
        if cmd[0] == "lsblk":
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"blockdevices": m.disks}), "")
        return subprocess.CompletedProcess(cmd, 1, "", "not here")

    monkeypatch.setattr(hal.subprocess, "run", run)
    pal_storage.invalidate_storage_cache()
    hal.DiskDiscoveryHAL.clear_cache()
    yield m
    pal_storage.invalidate_storage_cache()
    hal.DiskDiscoveryHAL.clear_cache()


@pytest.fixture
def overview(client, auth_headers, machine):
    def ask():
        said = client.get("/api/storage/overview", headers=auth_headers).json()
        return [d["dev"] for d in said["unassigned_disks"]], said["pools"]

    return ask


def _sata(m):
    m.drive("sda", "sda1", ["/var/lib/docker", "/"]).btrfs("sda1").mount("/dev/sda1", "/")


def _nvme(m):
    m.drive("nvme0n1", "nvme0n1p2", ["/"], rota=False).btrfs("nvme0n1p2").mount("/dev/nvme0n1p2", "/")


def _encrypted(m):
    m.drive("sda", "sda5", ["/", "/var/log"]).mapped("dm-0", "sda5").mapped("dm-1", "dm-0").btrfs("dm-1")
    m.mount("/dev/mapper/vg-root", "/").mount("/dev/mapper/vg-root", "/var/log")


def _virtual(m):
    m.drive("vda", "vda1", ["/"]).btrfs("vda1").mount("/dev/vda1", "/")


@pytest.mark.parametrize("system", [_sata, _nvme, _encrypted, _virtual])
def test_the_empty_drives_are_free_and_the_system_disk_is_no_pool(machine, overview, system):
    system(machine)
    machine.drive("sdb").drive("nvme1n1", rota=False)
    free, pools = overview()
    assert free == ["sdb", "nvme1n1"]
    assert [p["pool_type"] for p in pools] == ["os_boot"]  # the kind setup doesn't take for storage


def test_another_part_of_the_system_disk_is_no_pool_either(machine, overview):
    _sata(machine)
    machine._block("sda3", machine.sys / "devices/sda/sda3")
    (machine.sys / "devices/sda/sda3/partition").write_text("3")
    machine.mount("/dev/sda3", "/home", "ext4").drive("sdb")
    free, pools = overview()
    assert free == ["sdb"] and [p["pool_type"] for p in pools] == ["os_boot"]


def test_a_mounted_drive_counts_alone_and_the_empty_one_stays_free(machine, overview):
    _sata(machine)
    machine.drive("sdb", "sdb1", ["/mnt/old"]).mount("/dev/sdb1", "/mnt/old", "ext4").drive("sdc")
    free, pools = overview()
    assert free == ["sdc"]
    assert [(p["id"], [m["name"] for m in p["members"]]) for p in pools] == [("sdb1", ["sdb"])]


def test_every_drive_of_a_btrfs_is_in_use_though_the_mount_names_one(machine, overview):
    _nvme(machine)
    machine.drive("sdb", "sdb1", ["/mnt/old"]).drive("sdc", "sdc1").drive("sdd")
    for p in ("sdb1", "sdc1"):
        (machine.sys / "fs/btrfs/uuid-2/devices" / p).mkdir(parents=True)
    machine.mount("/dev/sdb1", "/mnt/old")
    free, pools = overview()
    assert free == ["sdd"] and [m["name"] for m in pools[0]["members"]] == ["sdb", "sdc"]


def test_no_drive_is_offered_when_a_mounts_drives_cannot_be_told(machine, overview):
    _sata(machine)
    machine.drive("sdb").drive("sdc").mount("/dev/mapper/unknown", "/mnt/old", "ext4")
    assert overview()[0] == []


def test_a_small_mounted_drive_is_in_use_though_it_is_no_pool(machine, overview, monkeypatch):
    _sata(machine)
    machine.drive("sdb", "sdb1", ["/mnt/stick"]).mount("/dev/sdb1", "/mnt/stick", "ext4").drive("sdc")
    monkeypatch.setattr(gl.shutil, "disk_usage", lambda _p: Usage(8 * GB, GB, 7 * GB))
    free, pools = overview()
    assert free == ["sdc"] and [p["pool_type"] for p in pools] == ["os_boot"]


def test_the_setting_still_names_the_system_drive_where_it_cannot_be_seen(machine, overview, monkeypatch):
    monkeypatch.setattr(gl.system_disk, "applies", lambda: False)
    monkeypatch.setattr(hal.runtime, "managed_host", lambda: False)
    monkeypatch.setattr(hal, "OS_NVME", "nvme1n1")
    machine.drive("sdb").drive("nvme1n1", rota=False)
    assert overview()[0] == ["sdb"]


def test_elsewhere_than_on_kiboto_os_the_hosts_mounts_stay_listed(machine, overview, monkeypatch):
    monkeypatch.setattr(gl.system_disk, "applies", lambda: False)
    _sata(machine)
    machine.drive("sdb")
    free, pools = overview()
    assert free == ["sdb"] and "sda1" in [p["id"] for p in pools]
