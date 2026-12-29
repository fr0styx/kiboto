"""Kiboto's own installer: which disks it takes, and that every doubt is a refusal (backend/os_installer/disks.py).

A machine is a folder here: its /sys and /dev/disk/by-id, and image files for disks. What wipefs, blkid and
sfdisk say is given by the test, or comes from the real tools on real file systems where they are installed."""

import json
import os
import shutil
import subprocess

import pytest

from backend.os_installer import disks

GB = 10**9


class Machine:
    def __init__(self, tmp, monkeypatch):
        self.sys, self.dev = tmp / "sys", tmp / "dev"
        (self.sys / "block").mkdir(parents=True)
        (self.sys / "class/block").mkdir(parents=True)
        (self.dev / "disk/by-id").mkdir(parents=True)
        monkeypatch.setattr(disks, "SYS", str(self.sys))
        monkeypatch.setattr(disks, "DEV", str(self.dev))
        self.marks, self.tables, self.says = {}, {}, {}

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
                           "device/serial": serial, **files}.items():  # fmt: skip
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
        return 0, json.dumps({"partitiontable": {"label": "gpt", "partitions": self.tables.get(dev, [])}})

    def part(self, dev, n, kind="0FC63DAF-8483-4772-8E79-3D69D8477DE4", marks=(), size=8192):
        node = f"{dev}{n}"
        with open(node, "wb") as f:
            f.truncate(size * 512)
        self.marks[dev] = [("gpt", "")]
        self.tables.setdefault(dev, []).append({"node": node, "size": size, "type": kind})
        self.marks[node] = list(marks)
        return node

    def look(self, stick=""):
        return {os.path.basename(d.dev): d for d in disks.look(stick, self.run)}


@pytest.fixture
def machine(tmp_path, monkeypatch):
    m = Machine(tmp_path, monkeypatch)
    # an image file is as large as its test needs, not as large as the disk it stands for
    real = disks._blank
    monkeypatch.setattr(disks, "_blank", lambda dev, _size: real(dev, os.path.getsize(dev)))
    return m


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
    machine.part(dev, 2, kind="E3C9E316-0B5C-4DB8-817D-F92DF00215AE")
    seen = machine.look()
    assert not seen["sda"].best
    assert not seen["sda"].why
    assert (seen["sdb"].has, seen["sdb"].why, seen["sdb"].best) == ("windows", "", False)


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


@pytest.mark.parametrize("at", [0, 512 * 1024, (2 << 20) + 4096, (4 << 20) - 5])
def test_a_disk_without_marks_that_is_not_empty_is_refused(machine, at):
    dev = machine.disk("sda")
    with open(dev, "r+b") as f:
        f.seek(at // 4096 * 4096 if (1 << 20) < at < (3 << 20) else at)
        f.write(b"data")
    if (1 << 20) < at < (3 << 20):  # between the ends only some places are looked at
        step = (4 << 20) // 63 // 4096 * 4096
        with open(dev, "r+b") as f:
            f.seek(step * 33)
            f.write(b"data")
    assert machine.look()["sda"].why == "unknown"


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


def test_a_disk_that_was_changed_meanwhile_is_not_held(machine, monkeypatch):
    machine.disk("sda")
    d = machine.look()["sda"]
    Held(monkeypatch, d.size + 512)
    with pytest.raises(OSError, match="another disk"):
        disks.hold(d)


def test_all_other_disks_are_shut_and_opened_again(machine, monkeypatch):
    for name in ("sda", "sdb", "sdc", "sdd"):
        machine.disk(name, serial=name, **({"ro": "1"} if name == "sdd" else {}))
    said = {}

    def ioctl(fd, what, value):
        path = os.readlink(f"/proc/self/fd/{fd}") if os.path.isdir("/proc/self/fd") else opened[fd]
        name = os.path.basename(path)
        if what == disks.BLKROSET:
            said[name] = int.from_bytes(value, "little")
            return value
        return (1 if stuck else said[name]).to_bytes(4, "little")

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
    disks.shut(more)
    assert said == {"sdc": 1}
    disks.free(more)
    assert said == {"sdc": 0}
    stuck = True
    with pytest.raises(OSError, match="did not become"):
        disks.free(more)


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
