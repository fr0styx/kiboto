"""Disk candidates and exclusive access. No kernel device is opened in these tests."""

import dataclasses
import json
import os
import struct
from io import StringIO

import pytest

from backend.hardware.pal import media_pool_rules, pool_registry
from backend.services import system_disk_pick as p


@pytest.fixture
def pools(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "_media_sequence", lambda name: 111)
    file = tmp_path / "pools.json"
    media = tmp_path / "media.json"
    file.write_text("[{}]")
    media.write_text('{"pools":[{}]}')
    monkeypatch.setattr(pool_registry, "_file", lambda: str(file))
    monkeypatch.setattr(media_pool_rules, "record_file", lambda: str(media))
    monkeypatch.setattr(pool_registry, "load", lambda strict: [{"uuid": "first"}])
    monkeypatch.setattr(pool_registry, "pool_uuids", lambda: {"first"})
    monkeypatch.setattr(pool_registry, "luks_uuids", lambda: {"SEALED"})
    monkeypatch.setattr(media_pool_rules, "records", lambda: [{"drives": [{"uuid": "SECOND"}]}])
    return file, media


def row(name, serial):
    return {
        "type": "disk",
        "name": name,
        "size": 32 * 2**30,
        "maj:min": "8:1",
        "serial": serial,
        "log-sec": 512,
        "path": "/dev/" + name,
    }


def inventory(change, child, extra=()):
    current = row("vda", "system")
    current["children"] = [{"name": "vda2", "type": "part", "uuid": "root"}]
    second = {**row("vdb", "new"), **change}
    if child:
        second["children"] = [{"name": "vdb1", "type": "part", **child}]

    def run(args, timeout):
        if args[0] == "zpool":
            return 0, "/dev/sdc1"
        assert args[0] == "lsblk"
        return 0, json.dumps({"blockdevices": [current, second, *extra, {"type": "disk", "name": "loop0"}]})

    return p.disks({"vda2"}, "root", run=run)


@pytest.mark.parametrize(
    "change,child,why",
    [
        ({}, {}, ""),
        ({"size": 128}, {}, "small"),
        ({"rm": "1"}, {}, "usb"),
        ({"ro": True}, {}, "readonly"),
        ({"serial": ""}, {}, "no_serial"),
        ({"serial": "system"}, {}, "same_serial"),
        ({"tran": "iscsi"}, {}, "far"),
        ({"log-sec": 4096}, {}, "blocks"),
        ({}, {"uuid": "first"}, "pool"),
        ({}, {"uuid": "second"}, "pool"),
        ({}, {"fstype": "crypto_LUKS"}, "locked"),
        ({}, {"fstype": "crypto_LUKS", "uuid": "sealed"}, "pool"),
        ({}, {"fstype": "zfs_member"}, "pool"),
        ({}, {"fstype": "linux_raid_member"}, "pool"),
        ({}, {"mountpoints": ["/srv/data"]}, "in_use"),
        ({}, {"type": "lvm"}, "in_use"),
        ({}, {"name": "sdc1"}, "in_use"),
    ],
)
def test_inventory(pools, monkeypatch, change, child, why):
    monkeypatch.setattr(p, "open", lambda *a, **kw: StringIO(""), raising=False)
    main, other = inventory(change, child)
    assert main.why == "system" and other.why == why
    assert "path" not in other.shown() and "parts" not in other.shown()
    assert main.kind == "virtual"
    if why:
        with pytest.raises(ValueError):
            p.find(other.id, other.seen, [other])
    else:
        assert p.find(other.id, other.seen, [other]) == other


def test_unknown_or_malformed_inventory_fails_closed(pools):
    assert p._known_pools() == ({"first", "second"}, {"sealed"})
    file, media = pools
    file.write_text("[]")
    assert inventory({}, {})[1].why == "no_list"
    media.write_text("{}")
    with pytest.raises(ValueError):
        p._known_pools()
    file.unlink()
    assert not p._rows(str(file), "")
    with pytest.raises(OSError):
        p.disks(set(), run=lambda *a, **kw: (0, "bad"))


@pytest.mark.parametrize(
    "data,what",
    [
        ({"fstype": "ntfs", "pttype": "dos", "partflags": "0x80"}, "windows"),
        ({"fstype": "ntfs", "pttype": "dos", "partflags": "not set"}, "files"),
        ({"fstype": "ext4", "parttype": p.ESP_TYPE}, "system"),
        ({"uuid": "root"}, "twin"),
        ({"parttype": p.ESP_TYPE}, "unknown"),
    ],
)
def test_descriptions_use_partition_identity(data, what):
    nodes = [row("sdb", "test"), {"type": "part", "label": "Family", **data}]
    assert p._on_it(nodes, "root") == {"what": what, "parts": 1, "names": ["Family"]}
    original = p._picture(nodes)
    nodes[0]["name"] = "sdc"
    assert p._picture(nodes) == original
    nodes[1]["label"] = "Other"
    assert p._picture(nodes) != original


@pytest.fixture
def disk(tmp_path, pools):
    path = tmp_path / "device"
    path.write_bytes(bytes(160000))
    d = inventory({}, {})[1]
    d.path = str(path)
    d.size = path.stat().st_size
    d.parts = [{"path": str(path)}]
    return d


@pytest.mark.parametrize(
    "kind,expected", [("zfs_member", "pool"), ("crypto_LUKS", "locked"), ("linux_raid_member", "pool"), ("ext4", "")]
)
def test_reread_disk_marks_instead_of_trusting_old_discovery(disk, kind, expected):
    assert p._pool_on(disk, False, lambda *a, **kw: (0, "TYPE=" + kind)) == expected

    def run(args, timeout):
        return (8, "") if args[0] == "blkid" else (0, "# header\n1234," + kind)

    assert p._pool_on(disk, False, run) == expected
    assert p._pool_on(disk, False, lambda *a, **kw: (1, "")) == "no_answer"


def test_btrfs_multi_device_blocks_a_standalone_looking_drive(disk):
    with open(disk.path, "r+b") as out:
        out.seek(64 * 1024 + 64)
        out.write(b"_BHRfS_M")
        out.seek(64 * 1024 + 136)
        out.write(struct.pack("<Q", 2))
    assert p._pool_on(disk, False, lambda *a, **kw: (0, "TYPE=btrfs")) == "pool"
    assert not p._pool_on(disk, True, lambda *a, **kw: (0, "TYPE=btrfs"))
    with pytest.raises(ValueError):
        p._btrfs_disks(disk.path + "-missing")


def test_missing_duplicate_and_changed_serial_refuse_before_open(disk):
    for rows, token in [([], disk.seen), ([disk, disk], disk.seen), ([disk], "other")]:
        with pytest.raises(ValueError), p.taken(disk.id, token, lambda rows=rows: rows):
            pytest.fail("acquired unverified disk")
    for path in [disk.path, disk.path + "-missing"]:
        with pytest.raises(ValueError):
            p._open(path)


@pytest.mark.parametrize("problem", ["", "letter", "number", "pool", "short", "replacement", "absent"])
def test_exclusive_access_rechecks_identity_and_releases_on_error(disk, monkeypatch, problem):
    with open(disk.path, "r+b") as fp:
        fd = os.dup(fp.fileno())
        disk.number = p._number(fd)
        again = dataclasses.replace(disk)
        if problem == "letter":
            again.dev = "vdc"
        elif problem == "number":
            again.number = "1:30"
        elif problem == "short":
            again.size += 10000
        look = iter(([disk], [again]))
        monkeypatch.setattr(p, "_open", lambda path: fd)
        monkeypatch.setattr(p, "_held_sequence", lambda fd: {"replacement": 222, "absent": 0}.get(problem, 111))

        def run(args, timeout):
            return 0, "TYPE=zfs_member" if problem == "pool" else ""

        if problem:
            with pytest.raises(ValueError), p.taken(disk.id, disk.seen, lambda: next(look), run):
                pytest.fail("acquired unsafe disk")
        else:
            with p.taken(disk.id, disk.seen, lambda: next(look), run) as held:
                assert held.fd == fd and held.disk == again
        with pytest.raises(OSError):
            os.fstat(fd)


def test_write_plan_and_cleanup_use_only_temporary_file(tmp_path, disk, monkeypatch):
    layout = p.Layout(swap="983ffded-5340-4659-93e0-cdd540ad0d4e")
    assert p.ESP_TYPE in layout.table(128 * p.MIB, 64 * p.MIB, 512)
    assert p.BIOS_TYPE in p.Layout().table(0, 0, 512)
    with open(disk.path, "r+b") as fp:
        fp.write(b"z" * disk.size)
        held = p.Taken(fp.fileno(), disk)
        commands = []

        def run(args, timeout):
            commands.append(args)
            return 0, ""

        monkeypatch.setattr(p.fcntl, "ioctl", lambda fd, *a: None)
        monkeypatch.setattr(p, "open", lambda *a, **kw: StringIO("128"), raising=False)

        def partition(args, feed, timeout):
            assert args[0] == "sfdisk" and args[-1] == disk.path
            assert "uuid=" + layout.swap in feed
            return 0, "", ""

        monkeypatch.setattr(p.machine_key, "run", partition)
        p.erase(held, layout, 128 * p.MIB, 64 * p.MIB, run)
        assert os.pread(fp.fileno(), disk.size, 0) == bytes(disk.size)
        assert commands[0][0] == "udevadm"
        p.empty(held, run)
        monkeypatch.setattr(p.machine_key, "run", lambda *a, **kw: (1, "", "busy"))
        with pytest.raises(ValueError):
            p.erase(held, layout, 128 * p.MIB, 64 * p.MIB, run)


def test_disk_identity_changes_with_media_even_at_same_address(pools, monkeypatch):
    old = inventory({}, {})[1]
    monkeypatch.setattr(p, "_media_sequence", lambda name: 112)
    assert old.seen != inventory({}, {})[1].seen
    monkeypatch.setattr(p, "_media_sequence", lambda name: 0)
    assert inventory({}, {})[1].why == "no_answer"


def test_late_probe_keeps_its_own_disk_after_original_descriptor_is_reused(tmp_path, monkeypatch):
    """Delay the probe until the original descriptor refers to an unrelated file."""
    import threading

    disk, other = tmp_path / "disk", tmp_path / "unrelated"
    disk.write_bytes(b"A" * 4096 + b"B" * 4096)
    other.write_bytes(b"X" * 8192)
    started, resume = threading.Event(), threading.Event()
    workers, reads = [], []
    pread = os.pread

    def pause(probe, command):
        workers.append((threading.current_thread(), probe))
        started.set()
        if not resume.wait(10):
            raise OSError("probe did not resume")

    def read(probe, count, position):
        data = pread(probe, count, position)
        reads.append((probe, data[:1]))
        return data

    monkeypatch.setattr(p.fcntl, "ioctl", pause)
    monkeypatch.setattr(p.os, "pread", read)
    with disk.open("rb") as a, other.open("rb") as b:
        try:
            assert not p._answers(a.fileno(), 8192, secs=0)
            assert started.wait(5)
            worker, probe = workers[0]
            os.dup2(b.fileno(), a.fileno())
        finally:
            resume.set()
        worker.join(5)
        assert not worker.is_alive()
        assert reads == [(probe, b"A"), (probe, b"B")]
        assert pread(a.fileno(), 1, 0) == b"X"
        with pytest.raises(OSError):
            os.fstat(probe)


@pytest.mark.parametrize("failure", ["dup", "start", "read"])
def test_an_unavailable_probe_refuses_the_disk_without_leaking_handles(tmp_path, monkeypatch, failure):
    copies = []
    dup = os.dup

    def duplicate(fd):
        if failure == "dup":
            raise OSError("out of file descriptors")
        copies.append(dup(fd))
        return copies[-1]

    def no_thread(thread):
        raise RuntimeError("no thread available")

    def no_read(*args):
        raise OSError("read failed")

    monkeypatch.setattr(p.os, "dup", duplicate)
    if failure == "start":
        monkeypatch.setattr(p.threading.Thread, "start", no_thread)
    if failure == "read":
        monkeypatch.setattr(p.os, "pread", no_read)
    with (tmp_path / "disk").open("w+b") as f:
        assert not p._answers(f.fileno(), 8192)
        assert os.fstat(f.fileno()).st_size == 0
        assert len(copies) == (0 if failure == "dup" else 1)
        for probe in copies:
            with pytest.raises(OSError):
                os.fstat(probe)
