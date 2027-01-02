"""Which disk Kiboto may erase to put itself on it (a second system disk, a move), and erasing it.

Root's side only. The web process names a disk by its serial number, never by a letter (sda is
another disk after a restart), and says which picture of it the person saw (`seen`). Root reads
everything else itself, and refuses a disk that belongs to a pool (in use now or not), holds the
running system, is in use, or doesn't answer. Looking (disks) reads udev's records alone and wakes
no drive. Taking one (taken) opens it for this work alone, which the kernel refuses while anything
uses it, looks at it once more while it is held, and reads the disk itself for the mark of a pool;
the erasing goes through that same open disk. A disk in doubt is refused."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import struct
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from backend import machine_key
from backend.config import logger
from backend.errors import SaidError
from backend.fsutil import read_small_file

Run = Callable[..., tuple[int, str]]

COLUMNS = (
    "NAME,MAJ:MIN,PATH,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINTS,SERIAL,MODEL,TRAN,RM,RO,ROTA,LOG-SEC,"
    "PTTYPE,PARTFLAGS,PARTTYPE,PARTTYPENAME,PARTUUID"
)
_DISK = re.compile(r"^(?:sd[a-z]+|hd[a-z]|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
# the marks of a pool or a volume, in use or not: such a disk is a member of something bigger
POOL_MARKS = {"zfs_member", "linux_raid_member", "LVM2_member", "LVM1_member", "bcache", "ddf_raid_member"} | {
    "bcachefs",
    "ceph_bluestore",
    "drbd",
    "stratis",
    "vdo",
    "VMFS_volume_member",
}
FAR = {"iscsi", "fc", "fcoe", "sbp"}  # a disk of another machine
LOCKED = {"crypto_LUKS"}  # may be a pool's: what is in it can't be seen
# partitions by their type: Windows' own rescue (0x27 on an old partition table) and the one it reserves
ESP_TYPE = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
BIOS_TYPE = "21686148-6449-6E6F-744E-656564454649"
RESCUE, RESERVED = {"de94bba4-06d1-4d40-a16a-bfd50179d6ac", "0x27"}, "e3c9e316-0b5c-4db8-817d-f92df00215ae"
LINUX = {"btrfs", "ext4", "ext3", "xfs", "f2fs"}
MIN_SIZE = 16 * 10**9
ANSWER_SECS = 20.0
MIB = 1024 * 1024
BTRFS_MARKS = (64 * 1024, 64 * MIB, 256 * 1024 * MIB)  # where btrfs keeps its (copies of the) super block
_BLKRRPART = 0x125F
_BLKFLSBUF = 0x1261

# the reasons, in the order a person can do something about them; the page words them (sysdisk.no_*)
WHY = {
    "system": "Kiboto runs from this disk.",
    "in_use": "This disk is in use.",
    "pool": "This disk belongs to a storage pool.",
    "locked": "This disk is encrypted, so Kiboto can't see whether it belongs to a pool.",
    "no_list": "Kiboto can't read its list of pools, so it can't tell which disks are free.",
    "far": "This disk is in another machine.",
    "usb": "This is a USB drive or a card.",
    "readonly": "This disk can't be written to.",
    "no_serial": "This disk has no serial number, so it can't be told apart from another one.",
    "same_serial": "Two disks give the same serial number, so they can't be told apart.",
    "blocks": "This disk works in another block size than the system disk.",
    "small": "This disk is too small.",
}


def refuse(why: str) -> SaidError:
    """A refusal the page words (srv.sysdisk_no_<why>)."""
    more = {
        "gone": "This disk is not there any more.",
        "changed": "The disk is not as it was shown. Look at it again.",
        "no_answer": "The disk doesn't answer.",
        "failed": "The disk could not be prepared.",
    }
    return SaidError({**WHY, **more}[why], f"sysdisk_no_{why}")


def run_tool(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    code, out, err = machine_key.run(cmd, timeout=timeout)
    return code, out if code == 0 else (err or out)


@dataclass
class Disk:
    """One whole disk as udev knows it, and why it can't be taken ("" when it can)."""

    id: str  # its serial number: how it is named everywhere outside this module
    dev: str
    path: str
    number: str  # the kernel's major:minor
    size: int
    model: str
    kind: str  # nvme, ssd, hdd, virtual
    block: int
    parts: list[dict[str, Any]] = field(default_factory=list)  # itself, then what is on it
    on_it: dict[str, Any] = field(default_factory=dict)  # for the person: what is on it
    seen: str = ""  # the picture: another disk, size or content gives another one
    why: str = ""
    sequence: int = 0

    def shown(self) -> dict[str, Any]:
        """What the page may know of it."""
        keep = ("id", "dev", "size", "model", "kind", "on_it", "seen", "why")
        return {k: getattr(self, k) for k in keep}


def _walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    out = [node]
    for child in node.get("children") or []:
        out += _walk(child)
    return out


def _yes(value: Any) -> bool:
    return value is True or str(value) in ("1", "true", "True")


def _kind(row: dict[str, Any], name: str) -> str:
    if name.startswith("nvme"):
        return "nvme"
    if name.startswith(("vd", "xvd")):
        return "virtual"
    return "hdd" if _yes(row.get("rota")) else "ssd"


def _old_start(part: dict[str, Any]) -> bool:
    """The partition an old PC starts Windows from: ntfs with the start mark of a DOS table. FAT and exFAT
    carry that mark on many USB sticks and cards as well."""
    if part.get("fstype") != "ntfs" or part.get("pttype") != "dos":
        return False
    try:
        return int(str(part.get("partflags") or "0"), 0) == 0x80
    except ValueError:
        return False


def _windows(parts: list[dict[str, Any]], kinds: set[str], marks: set[str]) -> bool:
    """Whether a Windows is on these partitions. Its reserved partition and BitLocker are also on disks
    that only hold somebody's files, so they say it only beside a partition to start from; ntfs and
    exFAT alone never do."""
    if any(_old_start(p) for p in parts):
        return True
    return bool(kinds & RESCUE) or (ESP_TYPE.lower() in kinds and (RESERVED in kinds or "BitLocker" in marks))


def _on_it(nodes: list[dict[str, Any]], system_uuid: str) -> dict[str, Any]:
    """What a person knows the disk by: an old state of this system, a Windows, another system, files or
    nothing. The names on it are always among it: "Family photos" says more than any of these."""
    marks = {str(n.get("fstype") or "") for n in nodes} - {""}
    parts = [n for n in nodes[1:] if n.get("type") == "part"]
    named = [str(n.get("label") or "").strip() for n in nodes if str(n.get("label") or "").strip()]
    kinds = {str(n.get("parttype") or "").lower() for n in parts}
    if system_uuid and any(str(n.get("uuid") or "") == system_uuid for n in nodes):
        what = "twin"  # it was one of the two system disks
    elif _windows(parts, kinds, marks):
        what = "windows"
    elif kinds & {ESP_TYPE.lower(), BIOS_TYPE.lower()} and marks & LINUX:
        what = "system"  # a Linux to start from, which another machine's Kiboto is too
    elif marks:
        what = "files"
    elif parts or nodes[0].get("pttype"):
        what = "unknown"
    else:
        what = "nothing"
    return {"what": what, "parts": len(parts), "names": named[:4]}


def _media_sequence(name: str) -> int:
    """The kernel changes this even when replacement media has the same name and serial."""
    try:
        with open(f"/sys/class/block/{name}/diskseq", encoding="ascii") as seq:
            return max(0, int(seq.read()))
    except (OSError, ValueError):
        return 0


def _held_sequence(fd: int) -> int:
    try:
        return int.from_bytes(fcntl.ioctl(fd, 0x80081280, bytes(8)), "little")  # BLKGETDISKSEQ
    except OSError:
        return 0


def _picture(nodes: list[dict[str, Any]], sequence: int = 0) -> str:
    keys = ("name", "size", "type", "fstype", "label", "uuid", "pttype", "partuuid", "serial", "model")
    rows = [[str(n.get(k) or "") for k in keys[1:]] for n in nodes]  # never the letter: it may change
    return hashlib.sha256(json.dumps([sequence, rows]).encode()).hexdigest()[:20]


def _rows(path: str, part: str) -> int:
    """How many pools this list has; one that isn't there has none. Asked before anything else opens it: the
    web process may write there, so never through a link, and a pipe holds nobody up."""
    if not os.path.lexists(path):
        return 0
    data = read_small_file(path)
    rows = json.loads(data) if data is not None else None
    rows = rows.get(part) if part and isinstance(rows, dict) else rows
    if not isinstance(rows, list):
        raise ValueError(f"{path} can't be read")
    return len(rows)


def _known_pools() -> tuple[set[str], set[str]]:
    """The file system ids and the encrypted containers of every pool Kiboto knows, here now or not:
    root's own record of the merged pools, and the list the web process keeps. That list can only add
    refusals: what a disk itself says (its marks) is always asked too. Raises OSError or ValueError when
    one of the lists can't be read whole, or a pool in it has nothing to know its disks by."""
    from backend.hardware.pal import media_pool_rules, pool_registry

    there = _rows(pool_registry._file(), ""), _rows(media_pool_rules.record_file(), "pools")
    pools, media = pool_registry.load(strict=True), media_pool_rules.records()
    if there != (len(pools), len(media)):  # one that isn't used is one whose disks can't be told
        raise ValueError("a list of pools has one in it that can't be read")
    # ZFS and arrays mark each disk; any other pool is known by its id alone
    if any(not (r.get("uuid") or r.get("luks") or r.get("fs_type") == "zfs") for r in pools):
        raise ValueError("a pool in the list has no id")
    if any(not d.get("uuid") for r in media for d in r["drives"]):
        raise ValueError("a drive of a merged pool has no id")
    ids, locked = pool_registry.pool_uuids(), {u.lower() for u in pool_registry.luks_uuids()}
    for row in media:
        ids |= {str(d.get("uuid") or "").strip().lower() for d in row["drives"]}
    return ids - {""}, locked


def _used_now(run: Run) -> set[str]:
    """The devices swap, a RAID array or an imported ZFS pool uses, as the kernel names them."""
    names: set[str] = set()
    for path, pattern in (("/proc/swaps", r"^/dev/(\S+)"), ("/proc/mdstat", r"\b([a-z]+[a-z0-9]*)\[\d+\]")):
        try:
            with open(path, encoding="utf-8") as f:
                names |= set(re.findall(pattern, f.read(), re.M))
        except OSError:
            continue
    code, out = run(["zpool", "status", "-P", "-L"], timeout=30)
    if code == 0:
        names |= {os.path.basename(os.path.realpath(p)) for p in re.findall(r"(/dev/\S+)", out)}
    return names


def _why_not(row: dict[str, Any], nodes: list[dict[str, Any]], facts: dict[str, Any]) -> str:
    """Why this disk is not one to erase, "" when it is."""
    names = {str(n.get("name") or "") for n in nodes}
    marks = {str(n.get("fstype") or "") for n in nodes}
    ids = {str(n.get("uuid") or "").lower() for n in nodes} - {""}
    if names & facts["system"]:
        return "system"
    mounted = any(m for n in nodes for m in (n.get("mountpoints") or []))
    if mounted or names & facts["used"] or any(n.get("type") != "part" for n in nodes[1:]):
        return "in_use"
    twin = facts["system_uuid"].lower()
    several = {i for i in ids if facts["ids"].get(i, 0) > 1 and i != twin}  # btrfs over several disks
    if marks & POOL_MARKS or ids & facts["pools"] or several or any(m.endswith("_raid_member") for m in marks):
        return "pool"
    if facts["no_list"]:
        return "no_list"
    if marks & LOCKED:
        return "pool" if ids & facts["locked"] else "locked"
    if row.get("tran") in FAR:
        return "far"
    if row.get("tran") == "usb" or _yes(row.get("rm")) or _is_card(str(row.get("name"))):
        return "usb"
    if _yes(row.get("ro")):
        return "readonly"
    serial = str(row.get("serial") or "").strip()
    if not serial:
        return "no_serial"
    if facts["serials"].get(serial, 0) > 1:
        return "same_serial"
    if facts["block"] and int(row.get("log-sec") or 0) != facts["block"]:
        return "blocks"
    if int(row.get("size") or 0) < facts["at_least"]:
        return "small"
    return ""


def _is_card(name: str) -> bool:
    """An SD card (built-in eMMC says MMC: a system may be on it)."""
    if not name.startswith("mmcblk"):
        return False
    try:
        with open(f"/sys/block/{name}/device/type", encoding="ascii") as f:
            return f.read().strip() != "MMC"
    except OSError:
        return True


def disks(system: set[str], system_uuid: str = "", at_least: int = MIN_SIZE, run: Run = run_tool) -> list[Disk]:
    """Every whole disk, those that can't be taken with the reason. `system`: the partitions the running
    system is on. Reads udev's records; no drive is woken. OSError when they can't be read."""
    code, out = run(["lsblk", "-J", "-b", "-o", COLUMNS], timeout=30)
    try:
        rows = json.loads(out)["blockdevices"] if code == 0 else None
    except (ValueError, KeyError, TypeError):
        rows = None
    if rows is None:
        raise OSError(errno.EIO, "the disks could not be listed")
    rows = [r for r in rows if r.get("type") == "disk" and _DISK.match(str(r.get("name") or ""))]
    trees = [_walk(r) for r in rows]
    serials: dict[str, int] = {}
    ids: dict[str, int] = {}
    block = 0
    for row, nodes in zip(rows, trees, strict=True):
        serial = str(row.get("serial") or "").strip()
        serials[serial] = serials.get(serial, 0) + 1
        for i in {str(n.get("uuid") or "").lower() for n in nodes} - {""}:
            ids[i] = ids.get(i, 0) + 1
        if {str(n.get("name")) for n in nodes} & system:
            block = int(row.get("log-sec") or 0)
    pools: set[str] = set()
    locked: set[str] = set()
    no_list = False
    try:
        pools, locked = _known_pools()
    except (OSError, ValueError) as e:  # then no disk is offered at all
        logger.error("[System disk] the lists of pools: %s", e)
        no_list = True
    facts = {
        "system": system,
        "system_uuid": system_uuid,
        "used": _used_now(run),
        "ids": ids,
        "pools": pools,
        "locked": locked,
        "no_list": no_list,
        "serials": serials,
        "block": block,
        "at_least": max(at_least, MIN_SIZE),
    }
    found = []
    for row, nodes in zip(rows, trees, strict=True):
        name = str(row["name"])
        sequence = _media_sequence(name)
        found.append(
            Disk(
                id=str(row.get("serial") or "").strip(),
                dev=name,
                path=str(row.get("path") or f"/dev/{name}"),
                number=str(row.get("maj:min") or "").strip(),
                size=int(row.get("size") or 0),
                model=str(row.get("model") or "").strip(),
                kind=_kind(row, name),
                block=int(row.get("log-sec") or 0),
                parts=nodes,
                on_it=_on_it(nodes, system_uuid),
                seen=_picture(nodes, sequence),
                sequence=sequence,
                why=_why_not(row, nodes, facts) or ("" if sequence else "no_answer"),
            )
        )
    return found


# --- taking one -----------------------------------------------------------------------------------


@dataclass
class Taken:
    """A disk opened for this work alone. Nothing else can use it until the block ends."""

    fd: int
    disk: Disk


def find(ident: str, seen: str, among: list[Disk]) -> Disk:
    """The disk with this serial number, as the person saw it; else the refusal."""
    here = [d for d in among if ident and d.id == ident]
    if not here:
        raise refuse("gone")
    if len(here) > 1:
        raise refuse("same_serial")
    if here[0].why:
        raise refuse(here[0].why)
    if not seen or here[0].seen != seen:
        raise refuse("changed")
    return here[0]


def _open(path: str) -> int:
    try:
        fd = os.open(path, os.O_RDWR | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        logger.warning("[System disk] %s could not be opened alone: %s", path, e)
        raise refuse("in_use" if e.errno == errno.EBUSY else "no_answer") from e
    if not stat.S_ISBLK(os.fstat(fd).st_mode):
        os.close(fd)
        raise refuse("gone")
    return fd


def _number(fd: int) -> str:
    dev = os.fstat(fd).st_rdev
    return f"{os.major(dev)}:{os.minor(dev)}"


def _answers(fd: int, size: int, secs: float | None = None) -> bool:
    """Probe the end blocks on a separate thread. After a timeout taken() releases its handle
    immediately, so a late probe must never use that descriptor number again."""
    try:
        probe = os.dup(fd)
    except OSError as e:
        logger.warning("[System disk] could not hold the disk for a read: %s", e)
        return False
    ok: list[bool] = []

    def ask() -> None:
        try:
            with contextlib.suppress(OSError):
                fcntl.ioctl(probe, _BLKFLSBUF)
            ok.append(len(os.pread(probe, 4096, 0)) == 4096 and len(os.pread(probe, 4096, size - 4096)) == 4096)
        except OSError as e:
            logger.warning("[System disk] the disk did not answer: %s", e)
        finally:
            os.close(probe)

    try:
        t = threading.Thread(target=ask, daemon=True, name="system-disk-answer")
        t.start()
    except (OSError, RuntimeError) as e:
        os.close(probe)
        logger.warning("[System disk] could not start the read: %s", e)
        return False
    t.join(ANSWER_SECS if secs is None else secs)
    return not t.is_alive() and ok == [True]


def _btrfs_disks(path: str) -> int:
    """How many disks the btrfs on this partition spans, read from it; 0 when there is none."""
    try:
        with open(path, "rb") as f:
            f.seek(BTRFS_MARKS[0])
            head = f.read(144)
    except OSError as e:
        raise refuse("no_answer") from e
    return struct.unpack_from("<Q", head, 136)[0] if head[64:72] == b"_BHRfS_M" else 0


def _pool_on(disk: Disk, twin: bool, run: Run) -> str:
    """The mark of a pool on the disk itself (udev's record of it may be old), read partition by
    partition. `twin`: it was one of the two system disks, so a file system over two is expected."""
    for node in disk.parts:
        path = str(node.get("path") or "")
        code, said = run(["blkid", "-p", "-o", "export", path], timeout=30)
        kinds = re.findall(r"^TYPE=(\S+)", said, re.M) if code == 0 else []
        if code not in (0, 2):  # 2: nothing found. Two marks at once (8) are looked at one by one
            code, said = run(["wipefs", "--no-act", "--parsable", path], timeout=30)
            if code != 0:
                return "no_answer"
            kinds = [k for line in said.splitlines() if not line.startswith("#") for k in line.split(",")]
        if any(k in POOL_MARKS or k.endswith("_raid_member") for k in kinds):
            return "pool"
        if any(k in LOCKED for k in kinds):
            return "locked"
        if not twin and _btrfs_disks(path) > 1:
            return "pool"
    return ""


@contextlib.contextmanager
def taken(ident: str, seen: str, look: Callable[[], list[Disk]], run: Run = run_tool) -> Iterator[Taken]:
    """The disk `ident`, held for this work alone and looked at again while it is held. `look` lists the
    disks afresh each time. Refusals leave it untouched."""
    first = find(ident, seen, look())
    fd = _open(first.path)
    try:
        disk = find(ident, seen, look())  # now that nobody else can take it, and its letter stays its own
        if disk.dev != first.dev or disk.number != _number(fd):
            raise refuse("changed")
        if not _answers(fd, disk.size):
            raise refuse("no_answer")
        why = _pool_on(disk, disk.on_it.get("what") == "twin", run)
        if why:
            raise refuse(why)
        if not disk.sequence or disk.sequence != first.sequence or disk.sequence != _held_sequence(fd):
            raise refuse("changed")
        yield Taken(fd, disk)
    finally:
        os.close(fd)


# --- erasing it -----------------------------------------------------------------------------------


def _zero(fd: int, start: int, length: int, size: int) -> None:
    start = max(0, start)
    end = min(size, start + length)
    while start < end:
        done = os.pwrite(fd, bytes(min(MIB, end - start)), start)
        if done <= 0:
            raise refuse("failed")
        start += done


def _clear(fd: int, spans: list[tuple[int, int]], size: int) -> None:
    """Every place where a file system, a pool or a partition table keeps its mark, in each span (start,
    length): the first and last 2 MiB, and where btrfs keeps its copies. What an old partition left
    there would come back to life inside a new one."""
    for start, length in spans:
        _zero(fd, start, min(2 * MIB, length), size)
        _zero(fd, start + max(0, length - 2 * MIB), min(2 * MIB, length), size)
        for at in BTRFS_MARKS[1:]:
            if at + 4096 <= length:
                _zero(fd, start + at, 4096, size)


def _spans(disk: Disk) -> list[tuple[int, int]]:
    out = [(0, disk.size)]
    for node in disk.parts[1:]:
        name = str(node.get("name") or "")
        try:
            with open(f"/sys/class/block/{name}/start", encoding="ascii") as f:
                out.append((int(f.read()) * 512, int(node.get("size") or 0)))
        except (OSError, ValueError) as e:  # its place is not known: it can't be cleared, so not used
            raise refuse("changed") from e
    return out


LINUX_TYPE = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
SWAP_TYPE = "0657FD6D-A4AB-43C4-84E5-0933C84B4F4F"


@dataclass
class Layout:
    """The partitions Kiboto makes, each by the id it gave it: no later step names one by a letter."""

    start: str = field(default_factory=lambda: str(uuid.uuid4()))
    system: str = field(default_factory=lambda: str(uuid.uuid4()))
    swap: str = ""

    def table(self, esp_bytes: int, swap_bytes: int, block: int) -> str:
        """sfdisk's script: the start partition (EFI, or the place BIOS's GRUB wants), swap when asked
        for, and the rest for the system."""
        lines = ["label: gpt", "unit: sectors", ""]
        first = MIB // block
        size = (esp_bytes or MIB) // block
        kind = ESP_TYPE if esp_bytes else BIOS_TYPE
        lines.append(f'start={first}, size={size}, type={kind}, uuid={self.start}, name="Kiboto start"')
        if self.swap:
            lines.append(f'size={swap_bytes // block}, type={SWAP_TYPE}, uuid={self.swap}, name="Kiboto swap"')
        lines.append(f'type={LINUX_TYPE}, uuid={self.system}, name="Kiboto system"')
        return "\n".join(lines) + "\n"


def by_id(partuuid: str) -> str:
    if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", partuuid):
        raise refuse("changed")
    return f"/dev/disk/by-partuuid/{partuuid}"


def erase(held: Taken, layout: Layout, esp_bytes: int, swap_bytes: int = 0, run: Run = run_tool) -> None:
    """The held disk erased and given Kiboto's partitions. From the first write on nothing of what was
    on it can be had back; everything that could refuse has been asked before."""
    disk, fd = held.disk, held.fd
    spans = _spans(disk)
    logger.warning("[System disk] erasing %s (%s, serial number %s)", disk.path, disk.model, disk.id)
    _clear(fd, spans, disk.size)
    os.fsync(fd)
    code, out, err = machine_key.run(
        ["sfdisk", "--quiet", "--force", "--no-reread", "--no-tell-kernel", "--wipe", "never", disk.path],
        feed=layout.table(esp_bytes, swap_bytes, disk.block),
        timeout=60,
    )
    if code != 0:
        logger.warning("[System disk] sfdisk refused %s: %s", disk.path, err or out)
        raise refuse("failed")
    fcntl.ioctl(fd, _BLKFLSBUF)
    fcntl.ioctl(fd, _BLKRRPART)  # allowed while this very handle holds the disk
    run(["udevadm", "settle", "--timeout=20"], timeout=30)
    new = [p for p in (layout.start, layout.swap, layout.system) if p]
    places = []
    for part in new:
        name = os.path.basename(os.path.realpath(by_id(part)))
        try:
            with open(f"/sys/class/block/{name}/start", encoding="ascii") as f:
                start = int(f.read()) * 512
            with open(f"/sys/class/block/{name}/size", encoding="ascii") as f:
                places.append((start, int(f.read()) * 512))
        except (OSError, ValueError) as e:
            logger.warning("[System disk] a new partition of %s did not appear: %s", disk.path, e)
            raise refuse("failed") from e
    _clear(fd, places, disk.size)  # what lay in the middle of an old partition is at the start of a new one
    os.fsync(fd)
    fcntl.ioctl(fd, _BLKFLSBUF)


def empty(held: Taken, run: Run = run_tool) -> None:
    """The held disk without its partitions and marks: nothing starts from it, and it counts as empty."""
    disk, fd = held.disk, held.fd
    spans = _spans(disk)
    logger.warning("[System disk] emptying %s (%s, serial number %s)", disk.path, disk.model, disk.id)
    _clear(fd, spans, disk.size)
    os.fsync(fd)
    fcntl.ioctl(fd, _BLKFLSBUF)
    fcntl.ioctl(fd, _BLKRRPART)
    run(["udevadm", "settle", "--timeout=20"], timeout=30)
