"""How much a btrfs pool can still hold, also on drives of different sizes.

The kernel's own free space (statfs, what df shows) pairs the smallest drives first: a two-copy pool
of 1, 1.5 and 3 GiB drives said 1.37 GB free while it held 2.38 GB, and `btrfs filesystem usage`'s
"Free (estimated)" divides the unused space by the number of copies, counting the part of the
largest drive that has no partner (2.68 GB). btrfs itself puts each new piece on the drives with
the most room, so what fits is worked out here from each drive's size and what is in use on it.

Each drive's size and use come from the file system's own answer to an open folder of the pool
(BTRFS_IOC_DEV_INFO), which needs no root: Kiboto OS's web process can't open the drives, which
`btrfs filesystem show` does. The free part of the pieces already made for files is the kernel's
/sys/fs/btrfs/<uuid>/allocation/data. Anything that can't be read leaves the kernel's figure.
"""

from __future__ import annotations

import fcntl
import os
import re
import struct
from collections.abc import Callable

from backend.config import HOST_SYS

MIB = 1024 * 1024
SKIP = MIB  # btrfs never writes the first MiB of a drive

# copies of each piece kept on different drives (fixed width); dup keeps two on one drive
_COPIES = {"raid1": 2, "raid1c3": 3, "raid1c4": 4}
# striped kinds: as many drives as have room (rounded to `step`), at least `least`, `off` of them
# hold copies or parity (raid10: half of them)
_STRIPED = {"raid10": (2, 2, "half"), "raid5": (2, 1, 1), "raid6": (3, 1, 2)}
PROFILES = ("single", "raid0", "dup", *_COPIES, *_STRIPED)


def fits(profile: str, free: list[int]) -> int | None:
    """Bytes of files that fit in `free` (each drive's unused bytes) with this data profile, when
    btrfs puts each piece on the drives with the most room. None for a profile not known here."""
    room = sorted((max(0, int(f)) for f in free), reverse=True)
    kind = str(profile or "").lower()
    if kind in ("single", "raid0"):
        return sum(room)
    if kind == "dup":
        return sum(room) // 2
    if kind in _COPIES:
        k = _COPIES[kind]
        if len([r for r in room if r > 0]) < k:
            return 0
        # every piece needs k different drives: a drive can't hold more than one copy of the whole
        return int(min(sum(room[j:]) / (k - j) for j in range(k)))
    if kind in _STRIPED:
        return _striped(room, *_STRIPED[kind])
    return None


def _striped(room: list[int], least: int, step: int, off: int | str) -> int:
    """fits() for the kinds that spread a piece over every drive with room: filled the way btrfs
    does, a little at a time on the drives with the most room."""
    left = [float(r) for r in room]
    quantum = max(sum(left) / 4096, MIB)
    held = 0.0
    for _ in range(200_000):
        left = sorted((r for r in left if r >= 1), reverse=True)
        width = len(left) - len(left) % step
        if width < least:
            break
        data = width // 2 if off == "half" else width - int(off)
        part = left[width - 1]
        if len(left) > width:  # a drive with room left out: the chosen ones come down to it first
            gap = left[width - 1] - left[width]
            part = gap if gap > 0 else min(part, quantum)
        for i in range(width):
            left[i] -= part
        held += part * data
    return int(held)


def _ioc(direction: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (0x94 << 8) | nr


_FS_INFO = _ioc(2, 31, 1024)  # _IOR(BTRFS_IOCTL_MAGIC, 31, struct btrfs_ioctl_fs_info_args)
_DEV_INFO = _ioc(3, 30, 4096)  # _IOWR(BTRFS_IOCTL_MAGIC, 30, struct btrfs_ioctl_dev_info_args)


def drives(mount: str) -> list[tuple[int, int]] | None:
    """(size, bytes in use) of each drive of the btrfs pool mounted at `mount`, as the file system
    says; None when it can't be asked (not btrfs, a drive missing)."""
    try:
        fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = bytearray(1024)
        fcntl.ioctl(fd, _FS_INFO, info)
        max_id, count = struct.unpack_from("<QQ", info, 0)
        found: list[tuple[int, int]] = []
        for devid in range(1, min(max_id, 4096) + 1):
            args = bytearray(4096)
            struct.pack_into("<Q", args, 0, devid)
            try:
                fcntl.ioctl(fd, _DEV_INFO, args)
            except OSError:
                continue  # an id that was given up (a drive removed or replaced)
            used, size = struct.unpack_from("<QQ", args, 24)
            found.append((int(size), int(used)))
        return found if found and len(found) == count else None
    except (OSError, struct.error):
        return None
    finally:
        os.close(fd)


def _data_said(uuid: str, sys_root: str = "") -> tuple[str, int] | None:
    """The data profile and the free bytes in the pieces already made for files, as the kernel
    says; None when it doesn't (not mounted here, a change of profile under way)."""
    if not re.fullmatch(r"[0-9a-f-]{36}", uuid or ""):
        return None
    base = os.path.join(sys_root or HOST_SYS or "/sys", "fs", "btrfs", uuid, "allocation", "data")
    try:
        kinds = [k for k in os.listdir(base) if k in PROFILES]
        with open(os.path.join(base, "total_bytes"), encoding="ascii") as f:
            total = int(f.read().strip())
        with open(os.path.join(base, "bytes_used"), encoding="ascii") as f:
            used = int(f.read().strip())
    except (OSError, ValueError):
        return None
    return (kinds[0], max(0, total - used)) if len(kinds) == 1 else None


def free_bytes(
    mount: str,
    uuid: str,
    sys_root: str = "",
    read_drives: Callable[[str], list[tuple[int, int]] | None] | None = None,
) -> int | None:
    """What the btrfs pool mounted at `mount` can still hold: the free part of its pieces for files,
    and what fits on its drives' unused space. None when that can't be told."""
    said = _data_said(uuid, sys_root)
    if said is None:
        return None
    sizes = (read_drives or drives)(mount)
    if not sizes:
        return None
    more = fits(said[0], [size - used - SKIP for size, used in sizes])
    return None if more is None else said[1] + more
