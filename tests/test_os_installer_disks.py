"""Kiboto's own installer: which disks it takes, and that every doubt is a refusal (backend/os_installer/disks.py).

A machine is a folder here: its /sys and /dev/disk/by-id, and image files for disks. What wipefs, blkid and
sfdisk say is given by the test, or comes from the real tools on real file systems where they are installed."""

import itertools
import json
import os
import shutil
import subprocess
import threading

import pytest

from backend.os_installer import disks

GB = 10**9

ESP, RESERVED = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "E3C9E316-0B5C-4DB8-817D-F92DF00215AE"
RESCUE, DATA = "DE94BBA4-06D1-4D40-A16A-BFD50179D6AC", "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"
LINUX = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"


class Machine:
    def __init__(self, tmp, monkeypatch):
        self.sys, self.dev = tmp / "sys", tmp / "dev"
        (self.sys / "block").mkdir(parents=True)
        (self.sys / "class/block").mkdir(parents=True)
        (self.dev / "disk/by-id").mkdir(parents=True)
        monkeypatch.setattr(disks, "SYS", str(self.sys))
        monkeypatch.setattr(disks, "DEV", str(self.dev))
        self.marks, self.tables, self.says, self.kinds = {}, {}, {}, {}

    def disk(
        self,
        name,
        size=250 * GB,
        serial="S1",
        model="Maker SSD",
        link="ata-Maker_{serial}",
        at="ata3/host2",
        spins="0",
        **files,
    ):
        real = self.sys / "devices/pci0" / at / name
        (real / "queue").mkdir(parents=True)
        (real / "device").mkdir()
        (self.sys / "block" / name).symlink_to(real)
        (self.sys / "class/block" / name).symlink_to(real)
        (real / "holders").mkdir()
        for path, text in {"size": size // 512, "device/model": model, "queue/rotational": spins, "removable": "0", "ro": "0", "dev": "8:0",
                           "device/serial": serial, "diskseq": "38", **files}.items():  # fmt: skip
            (real / path).write_text(f"{text}\n")
        image = self.dev / name
        with open(image, "wb") as f:
            f.truncate(4 << 20)
        if link:
            (self.dev / "disk/by-id" / link.format(serial=serial)).symlink_to(image)
        self.marks[str(image)] = []
        return str(image)

    def run(self, cmd):
        dev = cmd[-1]
        if (cmd[0], dev) in self.says:
            return self.says[cmd[0], dev]
        marks = self.marks.get(dev, [])
        if cmd[0] == "wipefs":
            return 0, json.dumps(
                {"signatures": [{"type": t, "label": n, "uuid": "u", "offset": "0x0"} for t, n in marks]}
            ) if marks else ""
        if cmd[0] == "blkid":
            own = [m for m in marks if m[0] not in disks.TABLES]
            return (0, f"TYPE={own[0][0]}\nLABEL={own[0][1]}\n") if own else (2, "")
        return 0, json.dumps(
            {"partitiontable": {"label": self.kinds.get(dev, "gpt"), "partitions": self.tables.get(dev, [])}}
        )

    def part(self, dev, n, kind="0FC63DAF-8483-4772-8E79-3D69D8477DE4", marks=(), size=8192, start=40, **more):
        node = f"{dev}{n}"
        with open(node, "wb") as f:
            f.truncate(size * 512)
        self.marks[dev] = [("gpt", "")]
        self.tables.setdefault(dev, []).append({"node": node, "start": start, "size": size, "type": kind, **more})
        self.marks[node] = list(marks)
        return node

    def look(self, stick=""):
        return {os.path.basename(d.dev): d for d in disks.look(stick, self.run)}


@pytest.fixture
def machine(tmp_path, monkeypatch):
    m = Machine(tmp_path, monkeypatch)
    # an image file is as large as its test needs, not as large as the disk it stands for
    real = disks._blank

    def blank(dev, size, known=()):
        less = size - (small := os.path.getsize(dev))
        moved = [(a - less, b - less) if b == size else (a, min(b, small)) for a, b in known]
        return real(dev, small, moved)

    monkeypatch.setattr(disks, "_blank", blank)
    return m


def fill(path, at, what, size=0):
    with open(path, "r+b") as f:
        f.truncate(max(size, os.path.getsize(path)))
        f.seek(at)
        f.write(what)


def test_an_empty_ssd_is_the_best_choice_and_named_by_its_serial_number(machine):
    machine.disk("sda", serial="S64ENS0R4F2K")
    d = machine.look()["sda"]
    assert (d.why, d.has, d.best, d.id, d.serial, d.place) == (
        "",
        "empty",
        True,
        "ata-Maker_S64ENS0R4F2K",
        "S64ENS0R4F2K",
        "SATA 3",
    )


def test_a_spinning_or_used_disk_is_never_the_best_choice(machine):
    machine.disk("sda", serial="A", spins="1")
    dev = machine.disk("sdb", serial="B")
    machine.part(dev, 1, marks=[("ntfs", "Windows")], kind="EBD0A0A2-B9E5-4433-87C0-68B6B72699C7")
    machine.part(dev, 2, kind=RESERVED)
    machine.part(dev, 3, marks=[("vfat", "")], kind=ESP)
    seen = machine.look()
    assert not seen["sda"].best
    assert not seen["sda"].why
    assert (seen["sdb"].has, seen["sdb"].why, seen["sdb"].best) == ("windows", "", False)


@pytest.mark.parametrize(
    ("has", "name", "parts"),
    [
        ("files", "Family photos", [("exfat", DATA, "Family photos")]),
        ("files", "Family photos", [("ntfs", "7", "Family photos")]),
        ("files", "Films", [("", RESERVED, ""), ("ntfs", DATA, "Films")]),  # Windows prepares any disk so
        ("files", "", [("BitLocker", DATA, "")]),
        ("files", "", [("", RESERVED, ""), ("BitLocker", DATA, "")]),
        ("windows", "Data", [("vfat", ESP, ""), ("", RESERVED, ""), ("ntfs", DATA, "Data")]),
        ("windows", "", [("vfat", ESP, ""), ("BitLocker", DATA, "")]),
        ("windows", "", [("ntfs", "7", ""), ("ntfs", "27", "")]),
        ("windows", "Old PC", [("ntfs", "7", "Old PC", True)]),
        ("files", "Films", [("exfat", "7", "Films", True)]),
        ("files", "Films", [("ntfs", DATA, "Films", True)]),  # GPT has no active partition
        ("files", "Films", [("ntfs", "7", "Films", "?")]),
        ("files", "STICK", [("vfat", "c", "STICK", True)]),
        ("windows", "", [("ntfs", RESCUE, "")]),
        ("windows", "", [("", RESCUE, "")]),
        ("files", "root", [("vfat", ESP, ""), ("ext4", LINUX, "root")]),
        ("parts", "", [("", LINUX, "")]),
        ("parts", "", [("", RESERVED, "")]),
    ],
)
def test_photos_are_never_called_windows_and_always_count_as_something(machine, has, name, parts):
    """The same table as the second system disk's page (test_sysdisk1_pick.py), so both say the same."""
    dev = machine.disk("sda")
    for n, (fs, kind, label, *active) in enumerate(parts, 1):
        machine.part(
            dev, n, marks=[(fs, label)] if fs else [], kind=kind, **({"bootable": active[0]} if active else {})
        )
        machine.kinds[dev] = "gpt" if "-" in kind else "dos"
    d = machine.look()["sda"]
    assert (d.why, d.has, d.label, d.best) == ("", has, name, has == "empty")


def test_a_whole_disk_under_bitlocker_holds_data(machine):
    machine.marks[machine.disk("sda")] = [("BitLocker", "")]
    d = machine.look()["sda"]
    assert (d.why, d.has, d.best) == ("", "files", False)


@pytest.mark.parametrize(
    "kind",
    ["zfs_member", "btrfs", "linux_raid_member", "isw_raid_member", "ddf_raid_member", "LVM2_member", "LVM1_member", "bcache", "ceph_bluestore",
     "stratis", "drbd", "bcachefs", "some_new_member"],
)  # fmt: skip
@pytest.mark.parametrize("inside", [False, True])
def test_a_disk_of_a_pool_is_refused(machine, kind, inside):
    dev = machine.disk("sda")
    if inside:
        machine.part(dev, 1, marks=[(kind, "tank")])
    else:
        machine.marks[dev] = [(kind, "tank")]
    d = machine.look()["sda"]
    assert (d.why, d.label) == ("pool", "tank")


@pytest.mark.parametrize("kind", sorted(disks.POOL_KINDS))
def test_a_part_that_says_pool_is_enough_when_nothing_readable_is_in_it(machine, kind):
    dev = machine.disk("sda")
    machine.part(dev, 1, kind=kind.removeprefix("0x"))
    assert machine.look()["sda"].why == "pool"


def test_a_pool_beside_a_file_system_still_refuses(machine):
    dev = machine.disk("sda")
    machine.part(dev, 1, marks=[("ext4", "data")])
    machine.part(dev, 2, marks=[("zfs_member", "tank")])
    assert machine.look()["sda"].why == "pool"


def test_a_refused_disk_that_may_be_an_installation_that_was_cut_off_is_marked(machine):
    """Never offered, only explained: power that went while installing leaves such a disk."""
    esp = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
    for name, mark in (
        ("sda", ("btrfs", "")),
        ("sdb", ("crypto_LUKS", "")),
        ("sdc", ("btrfs", "tank")),
        ("sdd", ("zfs_member", "")),
    ):
        dev = machine.disk(name, serial=name)
        machine.part(dev, 1, kind=esp, marks=[("vfat", "")])
        machine.part(dev, 2, marks=[mark])
    whole = machine.disk("sde", serial="sde")
    machine.marks[whole] = [("btrfs", "")]
    seen = machine.look()
    assert {n: d.ours for n, d in seen.items()} == {"sda": True, "sdb": True, "sdc": False, "sdd": False, "sde": False}
    assert [d.why for d in seen.values()] == ["pool", "locked", "pool", "pool", "pool"]


def test_an_encrypted_disk_and_an_unknown_one_are_refused(machine):
    a, b = machine.disk("sda", serial="A"), machine.disk("sdb", serial="B")
    machine.marks[a] = [("crypto_LUKS", "")]
    machine.marks[b] = [("never_heard_of_it", "")]
    seen = machine.look()
    assert (seen["sda"].why, seen["sdb"].why) == ("locked", "unknown")


MIB = 1 << 20


@pytest.mark.parametrize("at", [0, MIB + 512, 16 * MIB - 5, 84 * MIB, 100 * MIB - 5])
def test_a_disk_without_marks_that_is_not_empty_is_refused(machine, at):
    """The first and last 16 MiB are read whole: an old pool's mark behind a wiped table is often at 1 MiB."""
    dev = machine.disk("sda")
    fill(dev, at, b"data", size=100 * MIB)
    assert machine.look()["sda"].why == "unknown"


def test_between_the_ends_about_a_thousand_places_are_read(machine, tmp_path, monkeypatch):
    dev = machine.disk("sda")
    fill(dev, 0, b"", size=8 << 30)  # no space is taken: a file with a hole
    read, real = [], os.pread
    monkeypatch.setattr(disks.os, "pread", lambda fd, n, at: read.append((at, n)) or real(fd, n, at))
    assert machine.look()["sda"].has == "empty"
    places = [at for at, n in read if n == 4096]
    assert 950 < len(places) < 1050
    assert max(b - a for a, b in itertools.pairwise(places)) < 10 * MIB
    fill(dev, places[500], b"x")
    assert machine.look()["sda"].why == "unknown"


def test_a_new_table_over_an_old_pool_is_not_called_empty(machine):
    """Another system's "initialize disk" writes a table over the pool's mark and leaves its data."""
    reserved = "E3C9E316-0B5C-4DB8-817D-F92DF00215AE"
    a, b, c = (machine.disk(f"sd{x}", serial=x) for x in "abc")
    machine.part(a, 1, kind=reserved, size=32 * 2048)
    fill(a, 40 * MIB, b"x" * MIB, size=64 * MIB)
    machine.part(b, 1, size=8192)  # beside an empty part
    fill(b, 6 * MIB, b"x", size=64 * MIB)
    machine.marks[c], machine.tables[c] = [("gpt", "")], []  # no part at all
    fill(c, 17 * 1024, b"x")
    assert [d.why for d in machine.look().values()] == ["unknown"] * 3


def test_the_tables_own_sectors_and_empty_parts_are_nothing(machine):
    a, b = machine.disk("sda", serial="A"), machine.disk("sdb", serial="B")
    machine.part(a, 1)
    fill(a, 0, b"x" * 34 * 512, size=64 * MIB)  # GPT: its first sectors and its last
    fill(a, 64 * MIB - 33 * 512, b"x" * 33 * 512)
    machine.part(b, 1, kind="83")
    machine.marks[b] = [("dos", "")]
    machine.says["sfdisk", b] = (0, json.dumps({"partitiontable": {"label": "dos", "partitions": machine.tables[b]}}))
    fill(b, 0, b"x" * 512)
    seen = machine.look()
    assert [(d.why, d.has) for d in seen.values()] == [("", "parts")] * 2
    fill(b, 512, b"x")
    assert machine.look()["sdb"].why == "unknown"


def test_a_small_part_is_read_too(machine):
    dev = machine.disk("sda")
    node = machine.part(dev, 1, size=1024)
    assert machine.look()["sda"].has == "parts"
    fill(node, 500 * 1024, b"x")
    assert machine.look()["sda"].why == "unknown"


@pytest.mark.parametrize("kind", sorted(disks.SPREAD))
def test_a_volume_over_several_disks_is_refused_also_when_its_files_can_be_read(machine, kind):
    machine.part(machine.disk("sda"), 1, kind=kind.removeprefix("0x"), marks=[("ntfs", "Family")])
    assert machine.look()["sda"].why == "pool"


def test_a_disk_that_hangs_holds_up_no_other(machine, monkeypatch):
    slow, go_on = machine.disk("sda", serial="A"), threading.Event()
    machine.disk("sdb", serial="B")
    machine.disk("sdc", serial="C")
    monkeypatch.setattr(disks, "DISK_SECS", 0.3)
    real = machine.run

    def run(cmd):
        if cmd[-1] == slow:
            go_on.wait(20)
        if cmd[-1].endswith("sdc"):
            raise ValueError("what nobody thought of")
        return real(cmd)

    machine.run = run
    try:
        assert [d.why for d in machine.look().values()] == ["silent", "", "silent"]
    finally:
        go_on.set()


def test_a_disk_that_comes_or_goes_is_seen_without_reading_one(machine):
    first = disks.there()
    machine.disk("sda", link="")
    second = disks.there()
    (machine.dev / "disk/by-id/ata-Maker_S1").symlink_to(machine.dev / "sda")  # udev knows it a moment later
    third = disks.there()
    assert len({first, second, third}) == 3
    machine.disk("loop0", serial="L", link="")
    assert disks.there() == third


def test_a_part_without_a_file_system_that_is_not_empty_is_refused(machine):
    dev = machine.disk("sda")
    node = machine.part(dev, 1)
    assert machine.look()["sda"].has == "parts"
    with open(node, "r+b") as f:
        f.write(b"something")
    assert machine.look()["sda"].why == "unknown"


@pytest.mark.parametrize(
    ("tool", "answer"),
    [("wipefs", (1, "")), ("wipefs", (-1, "")), ("wipefs", (0, "not json")), ("blkid", (4, "")), ("blkid", (-1, ""))],
)
def test_a_tool_that_does_not_answer_is_a_refusal(machine, tool, answer):
    machine.says[tool, machine.disk("sda")] = answer
    assert machine.look()["sda"].why == "silent"


def test_two_tools_that_do_not_agree_are_a_refusal(machine):
    a, b = machine.disk("sda", serial="A"), machine.disk("sdb", serial="B")
    machine.says["blkid", a] = (0, "TYPE=zfs_member\nLABEL=tank\n")  # wipefs saw nothing
    machine.says["blkid", b] = (8, "")  # more than one answer
    seen = machine.look()
    assert (seen["sda"].why, seen["sdb"].why) == ("pool", "unknown")


def test_a_table_that_cannot_be_read_is_a_refusal(machine):
    dev = machine.disk("sda")
    machine.part(dev, 1)
    machine.says["sfdisk", dev] = (1, "")
    assert machine.look()["sda"].why == "unknown"


def test_disks_that_are_never_offered(machine):
    stick = machine.disk("sda", serial="A")
    machine.disk("sdb", serial="B", at="usb2/2-1")
    machine.disk("sdc", serial="", link="ata-Maker_none")
    machine.disk("sdd", serial="D", link="")
    machine.disk("sde", serial="SAME", link="ata-One_{serial}")
    machine.disk("sdf", serial="SAME", link="ata-Two_{serial}")
    machine.disk("sdg", serial="G", size=15 * GB)
    machine.disk("sdh", serial="H", ro="1")
    machine.disk("sdi", serial="I", removable="1")
    held = machine.sys / "devices/pci0/ata3/host2"
    machine.disk("sdj", serial="J")
    (held / "sdj/holders/dm-0").mkdir()
    why = {n: d.why for n, d in machine.look(stick).items()}
    assert why == {"sda": "stick", "sdb": "usb", "sdc": "serial", "sdd": "serial", "sde": "serial", "sdf": "serial", "sdg": "small", "sdh": "readonly",
                   "sdi": "usb", "sdj": "used"}  # fmt: skip


def test_loops_and_other_devices_are_not_disks(machine):
    for name in ("loop0", "sr0", "dm-0", "md127", "zram0"):
        machine.disk(name, serial=name)
    assert machine.look() == {}


def test_the_sum_changes_with_whatever_is_seen(machine):
    dev = machine.disk("sda")
    first = machine.look()["sda"].sum
    assert machine.look()["sda"].sum == first
    machine.part(dev, 1, marks=[("ext4", "photos")])
    second = machine.look()["sda"].sum
    machine.marks[f"{dev}1"] = [("ext4", "other")]
    assert len({first, second, machine.look()["sda"].sum}) == 3


class Held:
    """What the kernel says about an open disk, for `still`."""

    def __init__(self, monkeypatch, size, number=1):
        self.size, self.number, self.exclusive = size, {}, True
        self.default = number
        real_fstat, real_open = os.fstat, os.open

        class Stat:
            def __init__(s, st, rdev):
                s._st, s.st_mode, s.st_rdev = st, 0o060660, rdev

            def __getattr__(s, what):
                return getattr(s._st, what)

        monkeypatch.setattr(disks.os, "fstat", lambda fd: Stat(real_fstat(fd), self.number.get(fd, self.default)))
        monkeypatch.setattr(disks, "_size", lambda _fd: self.size)
        monkeypatch.setattr(disks, "sequence", lambda _fd: 38)

        def opened(path, flags, *more):
            if flags & os.O_EXCL and not flags & os.O_CREAT:
                if not self.exclusive:
                    raise OSError("busy")
                flags &= ~os.O_EXCL
            return real_open(path, flags, *more)

        monkeypatch.setattr(disks.os, "open", opened)


def test_right_before_the_write_the_disk_has_to_be_the_same(machine, monkeypatch):
    dev = machine.disk("sda")
    d = machine.look()["sda"]
    kernel = Held(monkeypatch, d.size)
    fd = disks.hold(d)
    try:
        assert disks.still(d, fd, run=machine.run) == ""
        kernel.exclusive = False
        assert disks.still(d, fd, run=machine.run) == "used"
        kernel.exclusive = True
        kernel.size = 0  # pulled out: the open disk has no size any more
        assert disks.still(d, fd, run=machine.run) == "gone"
        kernel.size = d.size
        kernel.number[fd] = 7  # the letter leads to another one
        assert disks.still(d, fd, run=machine.run) == "other"
        kernel.number.clear()
        machine.part(dev, 1, marks=[("ext4", "new")])
        assert disks.still(d, fd, run=machine.run) == "marks"
        machine.marks[f"{dev}1"] = [("zfs_member", "tank")]
        assert disks.still(d, fd, run=machine.run) == "pool"
        (machine.sys / "devices/pci0/ata3/host2/sda/device/serial").write_text("ANOTHER\n")
        assert disks.still(d, fd, run=machine.run) == "other"
        os.unlink(dev)
        assert disks.still(d, fd, run=machine.run) == "gone"
    finally:
        os.close(fd)


def test_a_reinserted_disk_with_the_same_serial_needs_a_new_choice(machine, monkeypatch):
    machine.disk("sda")
    d = machine.look()["sda"]
    before = disks.there()
    seq = machine.sys / "block/sda/diskseq"
    seq.write_text("39\n")
    assert before != disks.there()
    assert machine.look()["sda"].sum != d.sum
    Held(monkeypatch, d.size)
    monkeypatch.setattr(disks, "sequence", lambda _fd: 39)
    with pytest.raises(OSError, match="another disk"):
        disks.hold(d)
    seq.unlink()
    assert machine.look()["sda"].why == "silent"


def test_a_disk_that_was_changed_meanwhile_is_not_held(machine, monkeypatch):
    machine.disk("sda")
    d = machine.look()["sda"]
    Held(monkeypatch, d.size + 512)
    with pytest.raises(OSError, match="another disk"):
        disks.hold(d)


def test_who_is_at_a_letter_is_told_without_a_look_at_what_is_on_it(machine, monkeypatch):
    monkeypatch.setattr(disks, "sequence", lambda _fd: 38)
    """Between two writes: what is on the disk has changed by then, and a full look takes its time."""
    machine.disk("sda", serial="ONE")
    d = machine.look()["sda"]
    assert disks.who(d.dev) == [d.dev, d.id, d.serial, d.size, 38]
    assert disks.who("/dev/none")[1:] == ["", "", 0, 0]


def test_all_other_disks_are_shut_and_opened_again(machine, monkeypatch):
    for name in ("sda", "sdb", "sdc", "sdd"):
        machine.disk(name, serial=name, **({"ro": "1"} if name == "sdd" else {}))
    said = {}
    seq = 22

    def ioctl(fd, what, value):
        path = os.readlink(f"/proc/self/fd/{fd}") if os.path.isdir("/proc/self/fd") else opened[fd]
        name = os.path.basename(path)
        if what == disks.BLKGETDISKSEQ:
            return seq.to_bytes(8, "little")
        if what == disks.BLKROSET:
            said[name] = int.from_bytes(value, "little")
            return value
        return (1 if stuck else said.get(name, 0)).to_bytes(4, "little")

    opened, stuck, real = {}, False, os.open

    def note(path, flags, *more):
        fd = real(path, flags, *more)
        opened[fd] = str(path)
        return fd

    monkeypatch.setattr(disks.os, "open", note)
    monkeypatch.setattr(disks.fcntl, "ioctl", ioctl)
    seen = machine.look()
    more = disks.others(seen["sda"], list(seen.values()), seen["sdb"].dev)
    assert [os.path.basename(d) for d in more] == [
        "sdc"
    ]  # not the chosen one, the stick, and one that is closed anyway
    record = disks.shut(more[0])
    assert record == f"{more[0]}:22"
    assert said == {"sdc": 1}
    assert not disks.shut(more[0])  # already read-only: no permission to reopen
    for replacement in (23, 0):  # same path, different medium or no proof of identity
        seq = replacement
        with pytest.raises(OSError, match="changed|unknown disk sequence"):
            disks.free(record)
        assert said == {"sdc": 1}
    seq = 22
    with pytest.raises(OSError):
        disks.free(more[0])  # old or incomplete record
    assert said == {"sdc": 1}
    disks.free(record)
    assert said == {"sdc": 0}
    stuck = True
    with pytest.raises(OSError, match="did not become"):
        disks.free(record)
    os.unlink(more[0])
    with pytest.raises(FileNotFoundError):
        disks.free(record)


# --- the real tools on real file systems, in files


def _tool(*names):
    return pytest.mark.skipif(any(not shutil.which(n) for n in (*names, "wipefs", "blkid")), reason=f"needs {names}")


@pytest.mark.parametrize(
    ("make", "why", "has"),
    [
        pytest.param(["mkfs.ext4", "-q", "-L", "photos"], "", "files", marks=_tool("mkfs.ext4")),
        pytest.param(["mkfs.xfs", "-q", "-L", "photos"], "", "files", marks=_tool("mkfs.xfs")),
        pytest.param(["mkfs.vfat", "-n", "PHOTOS"], "", "files", marks=_tool("mkfs.vfat")),
        pytest.param(["mkfs.btrfs", "-q", "-L", "tank"], "pool", "", marks=_tool("mkfs.btrfs")),
        pytest.param(["mkswap"], "", "files", marks=_tool("mkswap")),
    ],
)
def test_real_file_systems_in_files(machine, monkeypatch, make, why, has):
    dev = machine.disk("sda")
    with open(dev, "wb") as f:
        f.truncate(400 << 20)
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}:/usr/sbin:/sbin")
    subprocess.run([*make, dev], check=True, capture_output=True)
    d = next(d for d in disks.look() if d.dev == dev)
    assert (d.why, d.has if not why else "") == (why, has)


def test_a_tool_that_is_not_there_or_hangs_says_nothing(monkeypatch):
    assert disks.run(["/no/such/tool"]) == (-1, "")
    monkeypatch.setattr(disks, "LOOK_SECS", 0.05)
    assert disks.run(["sleep", "5"]) == (-1, "")
