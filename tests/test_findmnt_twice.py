"""A mount findmnt lists twice on one folder is still one mount.

In Kiboto's own mount namespace (ProtectSystem=strict with /mnt writable) a pool the door mounts
after Kiboto started shows twice in the mount table, so `findmnt -M <folder>` printed the same line
twice. Read as one value, a mounted pool in use was shown as missing with a critical alert; the
same reads decide which pool is erased, whether a mount is the system disk, and what an imported
pool is recorded as. Every such read takes the line for the mount on top."""

import os
from types import SimpleNamespace

import pytest

from backend import config, door_places
from backend.hardware import findmnt_said
from backend.hardware.pal import generic_linux, pool_live
from backend.hardware.pal import pool_erase as pe
from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal.base import PlatformCapabilityError
from backend.hardware.pal_storage import GenericLinuxStorageAdapter

STORE = "/mnt/storage"


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    monkeypatch.setattr(config, "POOL_PATH", STORE)


def _twice(said: dict[str, str]):
    """findmnt answering each column with the same line twice; every other tool says nothing."""
    calls = []

    def run(cmd, **_kw):
        calls.append(cmd)
        if cmd[0] == "findmnt":
            line = said.get(cmd[2], "")
            return 0, f"{line}\n{line}\n", ""
        return 1, "", ""

    run.calls = calls
    return run


def test_the_line_on_top_is_read():
    assert findmnt_said.top("u-1\nu-1\n") == "u-1"
    assert findmnt_said.top("  u-1  \n") == "u-1"
    assert findmnt_said.top("lower\nupper\n") == "upper"  # the mount on top is listed last
    assert findmnt_said.top("") == ""
    assert findmnt_said.top("\n\n") == ""  # no id on either line: still none


def test_a_pool_listed_twice_is_there():
    row = {"name": "dt", "fs_type": "btrfs", "uuid": "69da-u", "mountpoint": f"{STORE}/dt"}
    run = _twice({"UUID": "69da-u"})
    assert reg.is_there(row, run) is True
    assert reg.is_there({**row, "uuid": "someone-else"}, run) is False


def test_a_pool_listed_twice_without_an_id_is_found_by_its_kind_and_source(tmp_path, monkeypatch):
    """Inside a container findmnt gives no UUID: the FSTYPE and SOURCE reads are lines too."""
    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path / "sys"))
    monkeypatch.setattr(config, "HOST_DEV", "/host/dev")
    (tmp_path / "sys" / "fs" / "btrfs" / "b-1").mkdir(parents=True)
    fast = {"name": "fast", "fs_type": "btrfs", "uuid": "b-1", "mountpoint": f"{STORE}/fast"}
    assert reg.is_there(fast, _twice({"UUID": "", "FSTYPE": "btrfs"})) is True

    said = {"UUID": "", "FSTYPE": "", "SOURCE": "/dev/nvme0n1[/@shares]"}
    run = _twice(said)
    base = run

    def with_blkid(cmd, **_kw):
        if cmd[0] == "blkid":
            base.calls.append(cmd)
            return 0, "e-9\n", ""
        return base(cmd)

    plain = {"name": "plain", "fs_type": "ext4", "uuid": "e-9", "mountpoint": f"{STORE}/plain"}
    assert reg.is_there(plain, with_blkid) is True
    assert run.calls[-1] == ["blkid", "-s", "UUID", "-o", "value", "/host/dev/nvme0n1"]


def test_the_door_matches_a_pool_listed_twice(monkeypatch):
    monkeypatch.setattr(door_places, "live_pools", lambda: [f"{STORE}/media"])
    run = _twice({"UUID": "u-1"})
    assert pool_live.mount_of("media", "btrfs", f"{STORE}/media", "u-1", run) == f"{STORE}/media"
    assert pool_live.mount_of("media", "btrfs", f"{STORE}/media", "u-2", run) == ""
    assert pool_live.uuids_at((f"{STORE}/media",), run) == {"u-1"}


def test_an_ext4_pool_listed_twice_can_be_erased_as_recorded():
    reg.record("docs", "ext4", "single", "e-1", ["/dev/sdf"], f"{STORE}/docs")
    run = _twice({"UUID,SOURCE": "e-1 /dev/sdf"})
    pool = SimpleNamespace(id="docs", mountpoint=f"{STORE}/docs")
    assert pe.pool_id_and_devices(pool, "ext4", run) == ("e-1", ["/dev/sdf"])
    with pytest.raises(pe.EraseRefused):
        pe.pool_id_and_devices(pool, "ext4", _twice({"UUID,SOURCE": "e-2 /dev/sdf"}))


def test_the_system_disk_listed_twice_is_still_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(pool_live, "system_uuids", lambda _run: {"s-1"})
    monkeypatch.setattr(pool_live, "system_devices", lambda _run: set())
    monkeypatch.setattr(reg, "unprotect", lambda *_a, **_kw: None)
    run = _twice({"UUID": "s-1", "SOURCE": "/dev/sda2"})
    with pytest.raises(PlatformCapabilityError):
        generic_linux._never_the_system_disk(run, "sys", str(tmp_path / "sys"), made=False)
    assert ["umount", "--", str(tmp_path / "sys")] in run.calls
    monkeypatch.setattr(pool_live, "system_uuids", lambda _run: set())
    monkeypatch.setattr(pool_live, "system_devices", lambda _run: {os.path.realpath("/dev/sda2")})
    with pytest.raises(PlatformCapabilityError):  # by its device when the id is not the system's
        generic_linux._never_the_system_disk(_twice({"UUID": "x", "SOURCE": "/dev/sda2"}), "sys", "/x", made=False)


def test_a_pool_taken_in_and_listed_twice_is_recorded_with_its_own_id(tmp_path, monkeypatch):
    store = tmp_path.resolve() / "storage"
    store.mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(pool_live, "system_uuids", lambda _run: {"sys-1"})
    monkeypatch.setattr(pool_live, "system_devices", lambda _run: set())
    a = GenericLinuxStorageAdapter(pool_path=str(store))
    said = _twice({"UUID": "e-1", "SOURCE": "/dev/sdz1"})
    a._run_cmd = lambda cmd, **_kw: (0, "", "") if cmd[0] != "findmnt" else said(cmd)
    assert a._import_pool_here("docs", fs_type="ext4")["status"] == "imported"
    assert reg.find("docs")["uuid"] == "e-1" and reg.find("docs")["members"] == ["/dev/sdz1"]
