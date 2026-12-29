"""Which disks are here, what is on them, and whether Kiboto may erase one.

Erasing can't be taken back, so every doubt is a reason to refuse: a mark that is not known, two programs that
do not agree, a disk without a serial number of its own. A disk is known by its serial number and never by its
letter, which can lead to another disk at the next look. Everything here only reads, with one exception:
`shut` switches the other disks to read-only in the kernel for as long as the machine is on.

Three looks at a disk go before the first write: when it is shown, when the question about it is answered, and
once more right before Debian's partitioner writes (`still`, called from its commit step). Between the first
and the last the program keeps the disk open: the kernel gives its letter to no other disk meanwhile."""

from __future__ import annotations

import fcntl
import glob
import hashlib
import json
import os
import re
import stat
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

LEAST = 16 * 10**9
LOOK_SECS = 20.0
BLKROSET, BLKROGET, BLKGETSIZE64 = 0x125D, 0x125E, 0x80081272
SYS, DEV = "/sys", "/dev"
_WHOLE = re.compile(r"sd[a-z]+|vd[a-z]+|nvme\d+n\d+|mmcblk\d+|xvd[a-z]+")
# the names udev makes of maker and serial number. The others (wwn, nvme-eui) name the same disk again
_BY_ID = ("ata-", "nvme-", "scsi-", "virtio-", "mmc-", "sas-")
# file systems of one disk alone, which hold files and nothing of a pool
FILES = {"ext2", "ext3", "ext4", "xfs", "ntfs", "exfat", "vfat", "hfs", "hfsplus", "apfs", "f2fs", "jfs", "reiserfs"}
FILES |= {"iso9660", "udf", "squashfs", "swap", "swsuspend", "BitLocker", "ReFS", "ufs", "minix", "nilfs2", "exfs"}
TABLES = {"gpt", "dos", "PMBR", "atari", "mac", "sun", "bsd", "sgi"}
# kinds of partition (GPT) that hold nothing of a person's when no file system is in them
QUIET = {
    "e3c9e316-0b5c-4db8-817d-f92df00215ae",  # Microsoft reserved
    "21686148-6449-6e6f-744e-656564454649",  # BIOS boot
}
# and kinds that say "part of a pool", also when nothing readable is inside any more
POOL_KINDS = {
    "6a898cc3-1dd2-11b2-99a6-080020736631",  # ZFS
    "6a945a3b-1dd2-11b2-99a6-080020736631",  # ZFS, reserved
    "516e7cba-6ecf-11d6-8ff8-00022d09712b",  # ZFS on FreeBSD
    "a19d880f-05fc-4d3b-a006-743f0f84911e",  # RAID
    "e6d6d379-f507-44c2-a23c-238f2a3df928",  # LVM
    "ca7d7ccb-63ed-4c53-861c-1742536059cc",  # LUKS
    "0xfd", "0x8e",
}  # fmt: skip
Run = Callable[[list[str]], tuple[int, str]]


def run(cmd: list[str], given: bytes = b"") -> tuple[int, str]:
    """A program that writes to no disk; (its status, what it printed). -1 when it can't run or takes too long."""
    # Started here, not by the root service (ADR 0006): this runs on the install stick only, as root in
    # Debian's installer, where there is no such service. Nothing of the installed Kiboto imports it.
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=LOOK_SECS, check=False, input=given)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


@dataclass
class Disk:
    dev: str  # /dev/sda: only for this start, and only together with the serial number
    id: str = ""  # ata-Maker_Model_SERIAL
    serial: str = ""
    model: str = ""
    size: int = 0
    place: str = ""  # SATA 2, M.2
    spins: bool = False
    has: str = "empty"  # empty, windows, files, parts
    label: str = ""  # the name of what is on it
    why: str = ""  # why it can't be used: words.why_<...>; "" when it can
    sum: str = field(default="", repr=False)  # everything looked at, to see whether it changed
    ours: bool = False  # refused, but it may be Kiboto's own: installed earlier, or an installation cut off

    @property
    def best(self) -> bool:
        return not self.why and self.has == "empty" and not self.spins


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _ids() -> dict[str, list[str]]:
    """{/dev/sda: [ata-..., scsi-...]} of whole disks, as udev knows them."""
    out: dict[str, list[str]] = {}
    for link in sorted(glob.glob(f"{DEV}/disk/by-id/*")):
        name = os.path.basename(link)
        if name.startswith(_BY_ID) and not re.search(r"-part\d+$", name) and not name.startswith("nvme-eui."):
            out.setdefault(os.path.realpath(link), []).append(name)
    return out


def _serial(name: str) -> str:
    """The serial number the kernel read from the disk itself."""
    base = f"{SYS}/block/{name}"
    for path in ("serial", "device/serial"):
        if said := _read(f"{base}/{path}"):
            return " ".join(said.split())
    try:  # SCSI and SATA: page 0x80 of what the disk says about itself (4 bytes, then the number)
        with open(f"{base}/device/vpd_pg80", "rb") as f:
            page = f.read(256)
        return " ".join(page[4 : 4 + page[3]].decode("ascii", "replace").split()) if len(page) > 4 else ""
    except OSError:
        return ""


def _place(name: str) -> str:
    path = os.path.realpath(f"{SYS}/block/{name}")
    if "/usb" in path:
        return "USB"
    if name.startswith("nvme"):
        return "NVMe"
    if name.startswith("mmcblk"):
        return "eMMC"
    port = re.search(r"/ata(\d+)/", path)
    return f"SATA {port[1]}" if port else ""


def _used(name: str) -> bool:
    """Mounted, swap, or held by something (RAID, LVM, encryption), the disk or a part of it."""
    parts = [name, *(os.path.basename(p) for p in glob.glob(f"{SYS}/block/{name}/{name}*"))]
    if any(os.listdir(d) for p in parts if os.path.isdir(d := f"{SYS}/class/block/{p}/holders")):
        return True
    numbers = {_read(f"{SYS}/class/block/{p}/dev") for p in parts} - {""}
    mounted = {line.split()[2] for line in _read("/proc/self/mountinfo").splitlines()}
    swaps = {os.path.basename(line.split()[0]) for line in _read("/proc/swaps").splitlines()[1:]}
    return bool(numbers & mounted or swaps & set(parts))


def _marks(dev: str, run: Run) -> list[dict[str, str]] | None:
    """Every mark on a disk or a part of it, at any place (wipefs), and what blkid takes it for. None when
    either can't say."""
    code, said = run(["wipefs", "--no-act", "--json", "--output", "OFFSET,TYPE,LABEL,UUID", dev])
    if code != 0:
        return None
    try:
        found = [{k: str(v or "") for k, v in m.items()} for m in json.loads(said or "{}").get("signatures", [])]
    except (ValueError, AttributeError):
        return None
    code, said = run(["blkid", "--probe", "--output", "export", dev])
    # 0: one clear answer; 2: nothing known on it; 8: more than one answer, which is a doubt like any other
    if code not in (0, 2, 8):
        return None
    one = dict(line.split("=", 1) for line in said.splitlines() if "=" in line)
    kinds = {m["type"] for m in found}
    if code == 8:
        found.append({"type": "several", "label": "", "uuid": "", "offset": ""})
    elif one.get("TYPE") and one["TYPE"] not in kinds:
        found.append({"type": one["TYPE"], "label": one.get("LABEL", ""), "uuid": one.get("UUID", ""), "offset": ""})
    return found


def _blank(dev: str, size: int) -> bool | None:
    """Whether a disk without any mark is empty: its first and last MiB and 62 places between are all zeros."""
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        one = 1 << 20
        if any(os.pread(fd, one, at) != bytes(one) for at in (0, max(0, size - one))):
            return False
        step = max(4096, size // 63 // 4096 * 4096)
        return not any(any(os.pread(fd, 4096, at)) for at in range(step, size - 4096, step))
    except OSError:
        return None
    finally:
        os.close(fd)


def _parts(dev: str, run: Run) -> tuple[str, list[dict[str, Any]]] | None:
    """(kind of table, its parts); None when it can't be read."""
    code, said = run(["sfdisk", "--json", dev])
    if code != 0:
        return None
    try:
        table = json.loads(said)["partitiontable"]
        return str(table.get("label", "")), list(table.get("partitions", []))
    except (ValueError, KeyError, TypeError):
        return None


def pool_mark(kind: str) -> bool:
    return kind in ("btrfs", "bcache", "bcachefs", "ceph_bluestore", "stratis", "drbd") or kind.endswith("_member")


def _on(disk: Disk, run: Run) -> list[Any]:
    """Fills in what is on the disk, or why it can't be used. The answer is everything that was seen."""
    marks = _marks(disk.dev, run)
    if marks is None:
        disk.why = "silent"
        return []
    seen: list[Any] = [marks]
    tables = [m for m in marks if m["type"] in TABLES]
    others = [m for m in marks if m["type"] not in TABLES]
    kinds: list[tuple[str, dict[str, str]]] = [(m["type"], m) for m in others]
    windows = unread = False
    if tables:
        read = _parts(disk.dev, run)
        if read is None:
            disk.why = "unknown"
            return seen
        seen.append(read)
        for part in read[1]:
            of = str(part.get("type", "")).lower()
            of = of if "-" in of else f"0x{of}"
            inside = _marks(str(part.get("node", "")), run)
            if inside is None:
                disk.why = "silent"
                return seen
            seen.append(inside)
            windows = windows or of == "e3c9e316-0b5c-4db8-817d-f92df00215ae"
            kinds += [(m["type"], m) for m in inside if m["type"] not in TABLES]
            if of in POOL_KINDS and not inside:
                disk.why = "pool"
            elif any(m["type"] in TABLES for m in inside) and not any(m["type"] in FILES for m in inside):
                unread = unread or of not in ("0x5", "0xf", "0x85")  # a part that is a table of its own
            elif not inside and of not in QUIET:
                size = int(part.get("size", 0)) * 512
                blank = _blank(str(part["node"]), size) if size > 1 << 20 else True
                if blank is None:
                    disk.why = "silent"
                    return seen
                unread = unread or not blank
    pools = [m for kind, m in kinds if pool_mark(kind)]
    if pools or disk.why:
        disk.why, disk.label = "pool", next((m["label"] for m in pools if m["label"]), "")
    elif any(kind == "crypto_LUKS" for kind, _m in kinds):
        disk.why = "locked"
    elif unread or any(kind not in FILES for kind, _m in kinds):
        disk.why = "unknown"
    elif kinds:
        disk.has = "windows" if windows or any(k == "BitLocker" for k, _m in kinds) else "files"
        disk.label = next((m["label"] for k, m in kinds if m["label"] and k != "swap"), "")
    elif tables:
        disk.has = "parts"
    else:
        blank = _blank(disk.dev, disk.size)
        seen.append(blank)
        disk.why = "" if blank else "silent" if blank is None else "unknown"
    # what Kiboto's installation leaves: one of several parts holds a btrfs without a name, or is encrypted
    disk.ours = len(seen) > 3 and (
        (disk.why == "pool" and not disk.label and {m["type"] for m in pools} == {"btrfs"}) or disk.why == "locked"
    )
    return seen


def look(stick: str = "", run: Run = run) -> list[Disk]:
    """Every whole disk of the machine, in the order of their places. `stick`: the disk installed from."""
    names = sorted(os.listdir(f"{SYS}/block") if os.path.isdir(f"{SYS}/block") else [])
    names = [n for n in names if _WHOLE.fullmatch(n) and _read(f"{SYS}/block/{n}/size") not in ("", "0")]
    ids = _ids()
    serials = {n: _serial(n) for n in names}
    out = []
    for name in names:
        dev = f"{DEV}/{name}"
        d = Disk(dev, serial=serials[name], place=_place(name))
        d.size = int(_read(f"{SYS}/block/{name}/size")) * 512  # always counted in 512 bytes
        d.model = " ".join(_read(f"{SYS}/block/{name}/device/{f}") for f in ("vendor", "model"))
        d.model = " ".join(d.model.replace("ATA ", " ").split())
        d.spins = _read(f"{SYS}/block/{name}/queue/rotational") == "1"
        own = ids.get(os.path.realpath(dev), [])
        d.id = own[0] if own else ""
        seen = _judged(d, name, stick, list(serials.values()), run)
        d.sum = sum_of(d, seen)
        out.append(d)
    return sorted(out, key=lambda d: (d.place == "USB", _natural(d.place), _natural(d.dev)))


def _judged(d: Disk, name: str, stick: str, serials: list[str], run: Run) -> list[Any]:
    base = f"{SYS}/block/{name}"
    if d.dev == stick:
        d.why = "stick"
    elif d.place == "USB" or _read(f"{base}/removable") == "1":
        d.why = "usb"
    elif not d.serial or not d.id or serials.count(d.serial) != 1:
        d.why = "serial"
    elif _used(name):
        d.why = "used"
    elif d.size < LEAST:
        d.why = "small"
    if d.why:
        return []
    seen = _on(d, run)
    if not d.why and _read(f"{base}/ro") != "0":
        d.why = "readonly"
    return seen


def _natural(text: str) -> list[Any]:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", text)]


def sum_of(d: Disk, seen: list[Any]) -> str:
    said = json.dumps([d.id, d.serial, d.size, d.why, d.has, seen], sort_keys=True)
    return hashlib.sha256(said.encode()).hexdigest()


def hold(d: Disk) -> int:
    """Opens the chosen disk to keep it: while it is open, its letter goes to no other disk, and once it is
    pulled out, whoever writes to that letter gets an error. OSError when it is not the disk any more."""
    fd = os.open(d.dev, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    right = False
    try:
        right = _size(fd) == d.size and _serial(os.path.basename(d.dev)) == d.serial
    finally:
        if not right:
            os.close(fd)
    if not right:
        raise OSError(f"{d.dev} is another disk now")
    return fd


def _size(fd: int) -> int:
    return int.from_bytes(fcntl.ioctl(fd, BLKGETSIZE64, bytes(8)), "little")


def still(d: Disk, fd: int, stick: str = "", run: Run = run) -> str:
    """Right before the first write: "" when the disk is exactly as it was shown, else what changed: gone,
    other, marks, or why it can't be used."""
    try:
        with open(d.dev, "rb") as f:
            held, now = os.fstat(fd), os.fstat(f.fileno())
            if not stat.S_ISBLK(held.st_mode) or not stat.S_ISBLK(now.st_mode):
                return "gone"
            if held.st_rdev != now.st_rdev:
                return "other"
        if _size(fd) != d.size:
            return "gone"
        os.pread(fd, 4096, 0)
    except OSError:
        return "gone"
    found = [n for n in look(stick, run) if n.dev == d.dev]
    if not found:
        return "gone"
    new = found[0]
    if (new.id, new.serial, new.size) != (d.id, d.serial, d.size):
        return "other"
    if new.why:
        return new.why
    if new.sum != d.sum:
        return "marks"
    try:  # the kernel's own word that nobody uses it
        os.close(os.open(d.dev, os.O_RDONLY | os.O_EXCL | os.O_CLOEXEC))
    except OSError:
        return "used"
    return ""


def others(chosen: Disk, among: list[Disk], stick: str = "") -> list[str]:
    """The disks that `shut` closes for writing: all but the chosen one, the stick and those that are closed."""
    return [
        d.dev
        for d in among
        if d.dev not in (chosen.dev, stick) and _read(f"{SYS}/block/{os.path.basename(d.dev)}/ro") != "1"
    ]


def shut(devs: list[str]) -> None:
    """These disks become read-only in the kernel until the machine restarts: nothing that runs in the
    installer can write to one of them, nor to a part of it. OSError when one can't be switched."""
    for dev in devs:
        _read_only(dev, True)


def free(devs: list[str]) -> None:
    """The way back, when the questions begin again."""
    for dev in devs:
        _read_only(dev, False)


def _read_only(dev: str, on: bool) -> None:
    fd = os.open(dev, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, BLKROSET, (1 if on else 0).to_bytes(4, "little"))
        if int.from_bytes(fcntl.ioctl(fd, BLKROGET, bytes(4)), "little") != (1 if on else 0):
            raise OSError(f"{dev} did not become read-only")
    finally:
        os.close(fd)
