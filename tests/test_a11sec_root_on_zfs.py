"""A11-SEC-12: the host door's system-drive guard catches a system that runs from ZFS (root-on-ZFS).
`/` is then a dataset ("rpool/ROOT/debian"), not a device, so the drives of its pool come from
`zpool list -vHP`; "take out of use" refuses them as the system's own."""

import os

import pytest

from backend import door_places
from backend.hardware.pal import drive_out, pool_live
from tests.test_drvcv_i_drive_out import (
    TANK,
    Runner,
    member,
    plan,
    the_plan,  # noqa: F401  (the fixture)
)

SYSTEM_DEVICES = pool_live.system_devices  # the real one: conftest stubs it for every other test

ZPOOL = (
    "rpool\t928G\t12G\t916G\t-\t-\t1%\t1%\t1.00x\tONLINE\t-\n"
    "\tmirror-0\t928G\t12G\t916G\t-\t-\t1%\t1.29%\t-\tONLINE\n"
    "\t/dev/disk/by-id/ata-A-part3\t930G\t-\t-\t-\t-\t-\t-\t-\tONLINE\n"
    "\t/dev/disk/by-id/ata-B-part3\t930G\t-\t-\t-\t-\t-\t-\t-\tONLINE\n"
)


def _run(calls):
    def run(cmd):
        calls.append(list(cmd))
        if cmd[:3] == ["zpool", "list", "-vHP"]:
            return (0, ZPOOL, "") if cmd[3] == "rpool" else (1, "", "cannot open")
        if cmd[:2] == ["lsblk", "-nrpso"]:
            disk = cmd[-1].removesuffix("-part3").removesuffix("1")
            return 0, f"{cmd[-1]} part\n{disk} disk\n", ""
        if cmd[:2] == ["lsblk", "-nrpo"]:
            return 0, f"{cmd[-1]}\n{cmd[-1]}-part3\n", ""
        return 1, "", ""

    return run


@pytest.fixture
def mounts(monkeypatch):
    rows = [("/", "rpool/ROOT/debian"), ("/boot/efi", "/dev/sda1"), ("/mnt/pool", "tank"), ("/run", "tmpfs")]
    monkeypatch.setattr(door_places, "sources", lambda pool_kinds_only=True, **_kw: list(rows))
    monkeypatch.setattr(os.path, "realpath", lambda p, **_kw: p)
    return rows


def test_the_drives_of_a_zfs_system_pool_are_the_systems(mounts):
    calls = []
    got = SYSTEM_DEVICES(_run(calls))
    assert {"/dev/disk/by-id/ata-A-part3", "/dev/disk/by-id/ata-B-part3", "/dev/disk/by-id/ata-A"} <= got
    assert "/dev/sda" in got  # the EFI partition's drive, as before
    asked = [c for c in calls if c[0] == "zpool"]
    assert asked == [["zpool", "list", "-vHP", "rpool"]]  # only the system's own mounts: never tank


def test_a_pool_that_cannot_be_read_adds_nothing(mounts):
    mounts[0] = ("/", "overlay")  # a container's root: no pool asked
    calls = []
    SYSTEM_DEVICES(_run(calls))
    assert not [c for c in calls if c[0] == "zpool"]
    assert pool_live.zfs_leaves("nopool", _run([])) == []
    assert pool_live._zfs_pool("-rf/x") == "" and pool_live._zfs_pool("rpool/ROOT/debian") == "rpool"


def test_take_out_refuses_a_drive_of_the_systems_zfs_pool(mounts, the_plan):
    system = SYSTEM_DEVICES(_run([]))
    the_plan["plan"] = plan(
        members=[member("/dev/disk/by-id/ata-A-part3", "SA"), member("/dev/disk/by-id/ata-B-part3", "SB")]
    )
    run = Runner()
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "SB", run, system_devices=system)
    assert e.value.key == "system" and not [c for c in run.calls if c[0] == "zpool"]
