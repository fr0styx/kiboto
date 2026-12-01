"""
Checks before a disk is formatted into a pool (SEC-08).

`zpool create -f` and `mkfs -f` destroy whatever is on a disk. Before that, a
disk must be a whole block device that is not mounted (by the host or this
container), not used as swap, not part of an md/LVM/dm device or an imported ZFS\npool, and, unless the
user explicitly agreed to erase it, carries no partition table or filesystem.
"""

import contextlib
import json
import os
import stat
import subprocess

from backend.config import HOST_DEV, HOST_PROC, HOST_SYS, logger


def _is_block(path: str) -> bool:
    try:
        return stat.S_ISBLK(os.stat(path).st_mode)
    except OSError:
        return False


def _kernel_name(path: str) -> str:
    return os.path.basename(os.path.realpath(path))


def _sys_block(name: str) -> str:
    from backend.fsutil import resolve_within

    if not name or "/" in name or chr(92) in name or name in (".", ".."):
        return ""
    for base in (HOST_SYS, "/sys"):
        sys_root = os.path.realpath(base)
        block_root = os.path.join(sys_root, "block")
        try:
            entries = os.listdir(block_root)
        except OSError:
            continue
        matched = next((e for e in entries if e == name), "")
        if not matched:
            continue
        # Linux /sys/block/<dev> entries are symlinks into /sys/devices/.../block/<dev>.
        p = resolve_within(os.path.join(block_root, matched), sys_root)
        if p and p.startswith(sys_root.rstrip(os.sep) + os.sep) and os.path.isdir(p):
            return p
    return ""


def _partitions(name: str) -> list[str]:
    sb = _sys_block(name)
    if not sb:
        return []
    try:
        return sorted(e for e in os.listdir(sb) if e.startswith(name) and os.path.isdir(os.path.join(sb, e)))
    except OSError:
        return []


def _holders(name: str) -> list[str]:
    found: list[str] = []
    sb = _sys_block(name)
    if not sb:
        return found
    for sub in [""] + _partitions(name):
        h = os.path.join(sb, sub, "holders") if sub else os.path.join(sb, "holders")
        with contextlib.suppress(OSError):
            found += os.listdir(h)
    return found


def _mounted_sources() -> dict[str, str]:
    """kernel device name -> mount point, from the host's and this container's mount tables."""
    out: dict[str, str] = {}
    for table in (os.path.join(HOST_PROC, "1", "mounts"), "/proc/self/mounts"):
        try:
            with open(table, encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].startswith("/dev/"):
                        out.setdefault(os.path.basename(os.path.realpath(parts[0])), parts[1])
                        out.setdefault(os.path.basename(parts[0]), parts[1])
        except OSError:
            continue
    for table in (os.path.join(HOST_PROC, "swaps"), "/proc/swaps"):
        try:
            with open(table, encoding="utf-8", errors="replace") as f:
                for line in f.readlines()[1:]:
                    dev = line.split()[0] if line.split() else ""
                    if dev.startswith("/dev/"):
                        out.setdefault(os.path.basename(os.path.realpath(dev)), "[swap]")
        except OSError:
            continue
    return out


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    """The read-only tools this check asks (blkid, zpool list, lsblk), each with a time limit."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=15)


def _signature(path: str) -> str | None:
    """Filesystem / partition-table type found on the device, '' when blank, None when it can't be read."""
    try:
        res = _run(["blkid", "-p", "-o", "export", path])
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"[DiskSafety] blkid could not check {path}: {e}")
        return None
    for line in res.stdout.splitlines():
        if line.startswith(("TYPE=", "PTTYPE=")):
            return line.split("=", 1)[1]
    if res.returncode not in (0, 2):  # 2 = nothing found; anything else is an error
        logger.warning("[DiskSafety] blkid exited %s on %s: %s", res.returncode, path, res.stderr.strip()[:200])
        return None
    return ""


def _zfs_members() -> dict[str, str]:
    """kernel device name -> pool, for every device of every imported ZFS pool."""
    try:
        res = _run(["zpool", "list", "-v", "-H", "-P"])
    except (OSError, subprocess.SubprocessError):
        return {}  # no ZFS tools: no pools can be imported
    out: dict[str, str] = {}
    pool = ""
    for line in res.stdout.splitlines():
        fields = line.split("\t")
        if fields and fields[0] and not line.startswith(("\t", " ")):
            pool = fields[0]
            continue
        dev = next((f.strip() for f in fields if f.strip().startswith("/dev/")), "")
        if dev:
            out[os.path.basename(os.path.realpath(dev))] = pool
            out[os.path.basename(dev)] = pool
    return out


def _same_filesystem_as_mounted(mounts: dict[str, str]) -> dict[str, str]:
    """kernel device name -> mount point, for every device that carries a filesystem that is mounted
    from another device: a btrfs pool of several drives is in the mount table under one of them only,
    and has no holders, so its other drives looked free and could be erased (the same rule as
    drive_replace.used_drives: a member of a mounted pool shares its filesystem UUID)."""
    try:
        res = _run(["lsblk", "-J", "-o", "NAME,UUID"])
        tree = json.loads(res.stdout or "{}").get("blockdevices") or []
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    flat: list[dict] = []

    def walk(nodes: list) -> None:
        for n in nodes or []:
            if isinstance(n, dict):
                flat.append(n)
                walk(n.get("children") or [])

    walk(tree)
    mounted_at = {
        str(n.get("uuid")): mounts[str(n.get("name"))] for n in flat if n.get("uuid") and str(n.get("name")) in mounts
    }
    return {str(n.get("name")): mounted_at[str(n.get("uuid"))] for n in flat if str(n.get("uuid") or "") in mounted_at}


def check_disks(disks: list[str], allow_erase: bool = False) -> list[dict[str, str]]:
    """Returns one problem per disk that must not be formatted (empty list = all clear)."""
    problems: list[dict[str, str]] = []
    mounts = _mounted_sources()
    zfs = _zfs_members()
    pooled = _same_filesystem_as_mounted(mounts)
    for disk in disks:
        real = os.path.realpath(disk)
        if not (real.startswith("/dev/") or real.startswith(os.path.realpath(HOST_DEV) + "/")) or not _is_block(real):
            problems.append({"disk": disk, "reason": "not a block device"})
            continue
        name = _kernel_name(real)
        if _sys_block(name) == "":
            problems.append({"disk": disk, "reason": "not a whole disk (partition or unknown device)"})
            continue
        used = [n for n in [name] + _partitions(name) if n in mounts]
        if used:
            problems.append({"disk": disk, "reason": f"in use: {used[0]} is mounted at {mounts[used[0]]}"})
            continue
        shared = next((n for n in [name] + _partitions(name) if n in pooled), "")
        if shared:
            problems.append({"disk": disk, "reason": f"in use: part of the filesystem mounted at {pooled[shared]}"})
            continue
        holders = _holders(name)
        if holders:
            problems.append({"disk": disk, "reason": f"part of {', '.join(sorted(set(holders)))} (RAID/LVM/dm)"})
            continue
        in_pool = next((zfs[n] for n in [name] + _partitions(name) if n in zfs), "")
        if in_pool:  # imported pools are not in the mount table and have no holders
            problems.append({"disk": disk, "reason": f"in use by the ZFS pool {in_pool}"})
            continue
        if not allow_erase:
            sig = _signature(real)
            parts = _partitions(name)
            if sig is None:
                problems.append({"disk": disk, "reason": "could not check that it is empty", "erasable": "true"})
            elif sig or parts:
                what = sig or f"{len(parts)} partition(s)"
                problems.append({"disk": disk, "reason": f"contains data ({what})", "erasable": "true"})
    return problems
