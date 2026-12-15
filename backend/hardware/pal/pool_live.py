"""Pools as the kernel has them mounted now, for the host door (ADR 0006).

The pool list (storage/pools.json) is the web process's file. A row naming /var/lib/docker, /boot/efi
or "-a" as a pool's folder would have root unmount it, erase what is on it or relabel it. So in the
door, an operation that unmounts, erases, exports, destroys, locks, renames, grows or balances a
pool takes its folder from the kernel: the row's folder only while a pool is mounted there, strictly
inside the storage root (door_places.live_pools), and only when what is mounted there is that very
pool (its UUID; for ZFS its own name). Nothing on the system disk is ever a pool's."""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from backend import door, door_places
from backend.hardware import findmnt_said

Runner = Callable[[list[str]], tuple[int, str, str]]
SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi")


def mount_of(name: str, fs_type: str, mountpoint: str, uuid: str, run: Runner) -> str:
    """The pool's folder as the kernel has it mounted now, or "" (see above)."""
    mp = os.path.normpath(mountpoint) if mountpoint else ""
    if not mp or "/-" in mp or mp not in door_places.live_pools():
        return ""
    if fs_type == "zfs":
        return mp if dict(door_places.sources()).get(mp) == name else ""
    code, out, _ = run(["findmnt", "-rno", "UUID", "-M", mp])
    return mp if code == 0 and uuid and findmnt_said.top(out) == uuid else ""


def checked(name: str, fs_type: str, mountpoint: str, uuid: str, run: Runner) -> str:
    """mount_of in the host door; elsewhere (a process that is root itself) the folder as given."""
    if not door.inside():
        return mountpoint
    return mount_of(name, fs_type, mountpoint, uuid, run)


def system_devices(run: Runner) -> set[str]:
    """Every device on the drives the system runs from (/, /boot, /boot/efi). A system on ZFS
    (root-on-ZFS) mounts a dataset, not a device: its pool's drives are read from `zpool list`
    (A11-SEC-12), so a drive of the system's own pool is never taken out of use."""
    sources = [src for mp, src in door_places.sources(pool_kinds_only=False) if mp in SYSTEM_MOUNTS]
    found = devices_under(sources, run)
    for pool in sorted({_zfs_pool(src) for src in sources if not src.startswith("/dev/")} - {""}):
        found |= devices_under(zfs_leaves(pool, run), run)
    return found


_ZFS_POOL = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,254}$")


def _zfs_pool(source: str) -> str:
    """The pool a ZFS dataset's name belongs to ("rpool/ROOT/debian" -> "rpool"), "" for anything else."""
    pool = source.split("/", 1)[0]
    return pool if _ZFS_POOL.match(pool) and pool not in ("overlay", "tmpfs", "none") else ""


def zfs_leaves(pool: str, run: Runner) -> list[str]:
    """The devices a ZFS pool is made of, as `zpool list -vHP` names them (full paths); [] when it is
    no ZFS pool or cannot be read."""
    code, out, _ = run(["zpool", "list", "-vHP", pool])
    if code != 0:
        return []
    return sorted({word for line in out.splitlines() for word in line.split()[:1] if word.startswith("/dev/")})


def devices_under(sources: list[str], run: Runner) -> set[str]:
    """The drives `sources` sit on, their partitions and what is opened on them, as lsblk says, by
    their real paths."""
    found: set[str] = set()
    for source in sources:
        if not source.startswith("/dev/"):
            continue
        code, out, _ = run(["lsblk", "-nrpso", "PATH,TYPE", source])  # the device and what it sits on
        for line in out.splitlines() if code == 0 else []:
            path, _, kind = line.partition(" ")
            if kind.strip() != "disk":
                continue
            code2, below, _ = run(["lsblk", "-nrpo", "PATH", path])
            found |= {p.strip() for p in below.splitlines() if p.strip()} if code2 == 0 else {path}
    return {os.path.realpath(p) for p in found}


def live_members(run: Runner) -> tuple[set[str], set[str]]:
    """(devices, filesystem ids) of the pools mounted now (door_places.live_pools), as the kernel
    says, never the pool list: the drives each pool's filesystem sits on with every partition, and
    the ids those filesystems carry, which also name a btrfs pool's other drives (the kernel lists
    one of them as the mount's source). A device in either is in a pool."""
    live = door_places.live_pools()
    sources = [src for mp, src in door_places.sources() if mp in live]
    return devices_under(sources, run), uuids_at(tuple(live), run)


def in_live_pool(nodes: list[dict[str, object]], run: Runner) -> bool:
    """Whether any of `nodes` (lsblk rows with path and uuid) is part of a pool mounted now."""
    devices, uuids = live_members(run)
    for n in nodes:
        path, uuid = str(n.get("path") or ""), str(n.get("uuid") or "")
        if (path and os.path.realpath(path) in devices) or (uuid and uuid in uuids):
            return True
    return False


def system_uuids(run: Runner) -> set[str]:
    """The ids of the filesystems the system runs from: never a pool's."""
    return uuids_at(SYSTEM_MOUNTS, run)


def uuids_at(folders: tuple[str, ...], run: Runner) -> set[str]:
    """The ids of the filesystems mounted on `folders`, as findmnt says."""
    out = set()
    for mp in folders:
        code, said, _ = run(["findmnt", "-rno", "UUID", "-M", mp])
        if code == 0 and findmnt_said.top(said):
            out.add(findmnt_said.top(said))
    return out
