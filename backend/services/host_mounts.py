"""Read-only mounted filesystems, read-only mount health, and inode capacity inspector.

Reads `/proc/mounts` and calls `os.statvfs()` strictly on local kernel filesystems (skipping
FUSE, SMB/CIFS, NFS, and autofs so it never hangs or wakes remote mounts). Surfaces:
- Used / free byte capacity and usage percentage
- Used / free inode counts and inode exhaustion warnings (>= 85% warn, >= 95% critical)
- Unexpected read-only (`ro`) mount detection on writable filesystem types
Never polled on idle/page-load paths; called only on demand.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from typing import Any

_LOCAL_FS_TYPES = frozenset(
    {
        "ext2",
        "ext3",
        "ext4",
        "xfs",
        "btrfs",
        "zfs",
        "vfat",
        "exfat",
        "ntfs3",
        "f2fs",
        "tmpfs",
        "overlay",
    }
)
_SKIP_MOUNT_PREFIXES = ("/proc", "/sys", "/dev/pts", "/dev/mqueue", "/dev/hugepages", "/run/credentials")
_EXPECTED_RO_PREFIXES = ("/boot/efi", "/usr", "/lib", "/etc/hosts", "/etc/resolv.conf", "/etc/hostname")

StatVfs = Callable[[str], Any]


def _unescape_mount_path(raw: str) -> str:
    return raw.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def _should_skip_mount(mountpoint: str, fstype: str) -> bool:
    if fstype not in _LOCAL_FS_TYPES:
        return True
    if not mountpoint.startswith("/"):
        return True
    return any(mountpoint == p or mountpoint.startswith(p + "/") for p in _SKIP_MOUNT_PREFIXES)


def parse_proc_mounts(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/mounts` into deduplicated local filesystem mount entries."""
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        device = _unescape_mount_path(parts[0])
        mountpoint = _unescape_mount_path(parts[1])
        fstype = parts[2].lower()
        opts = [o.strip() for o in parts[3].split(",") if o.strip()]
        if _should_skip_mount(mountpoint, fstype):
            continue
        if mountpoint in seen:
            continue
        seen.add(mountpoint)
        entries.append(
            {
                "device": device,
                "mountpoint": mountpoint,
                "fstype": fstype,
                "read_only": "ro" in opts,
                "options": ",".join(opts[:6]),
            }
        )
    return entries


def _classify_health(
    mountpoint: str, fstype: str, read_only: bool, space_pct: float, inode_pct: float | None
) -> tuple[str, str]:
    if inode_pct is not None and inode_pct >= 95.0:
        return "critical", "Inode table is nearly exhausted; new files cannot be created."
    if space_pct >= 95.0:
        return "critical", "Filesystem is nearly full."
    if (
        read_only
        and fstype not in ("tmpfs", "overlay")
        and not any(mountpoint == p or mountpoint.startswith(p + "/") for p in _EXPECTED_RO_PREFIXES)
    ):
        return "attention", "Mounted read-only; check kernel logs for I/O or filesystem errors."
    if inode_pct is not None and inode_pct >= 85.0:
        return "attention", "High inode utilization; many small files may exhaust inodes."
    if space_pct >= 85.0:
        return "attention", "High disk space utilization."
    return "ok", ""


def collect(
    mounts_path: str = "/proc/mounts",
    statvfs_fn: StatVfs | None = None,
) -> dict[str, Any]:
    """Reads mounted local filesystems with space and inode usage statistics."""
    raw = ""
    with contextlib.suppress(OSError):
        with open(mounts_path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    if not raw:
        return {"available": False, "mount_count": 0, "attention_count": 0, "mounts": []}

    stat_fn = statvfs_fn or os.statvfs
    parsed = parse_proc_mounts(raw)
    rows: list[dict[str, Any]] = []
    attention = 0

    for item in parsed:
        mp = item["mountpoint"]
        try:
            st = stat_fn(mp)
        except OSError:
            continue
        frsize = int(getattr(st, "f_frsize", 0) or getattr(st, "f_bsize", 0) or 0)
        blocks = int(getattr(st, "f_blocks", 0) or 0)
        bfree = int(getattr(st, "f_bfree", 0) or 0)
        bavail = int(getattr(st, "f_bavail", 0) or 0)
        total_bytes = max(0, blocks * frsize)
        if total_bytes <= 0:
            continue
        used_bytes = max(0, (blocks - bfree) * frsize)
        avail_bytes = max(0, bavail * frsize)
        space_pct = round((used_bytes / total_bytes) * 100.0, 1)

        inodes_total = int(getattr(st, "f_files", 0) or 0)
        inodes_free = int(getattr(st, "f_ffree", 0) or 0)
        inodes_used = max(0, inodes_total - inodes_free) if inodes_total > 0 else 0
        inode_pct = round((inodes_used / inodes_total) * 100.0, 1) if inodes_total > 0 else None

        status, hint = _classify_health(mp, item["fstype"], item["read_only"], space_pct, inode_pct)
        if status != "ok":
            attention += 1

        rows.append(
            {
                "device": item["device"],
                "mountpoint": mp,
                "fstype": item["fstype"],
                "read_only": item["read_only"],
                "options": item["options"],
                "total_bytes": total_bytes,
                "used_bytes": used_bytes,
                "avail_bytes": avail_bytes,
                "space_pct": space_pct,
                "inodes_total": inodes_total,
                "inodes_used": inodes_used,
                "inode_pct": inode_pct,
                "status": status,
                "hint": hint,
            }
        )

    rank = {"critical": 0, "attention": 1, "ok": 2}
    rows.sort(key=lambda r: (rank.get(r["status"], 9), -float(r["space_pct"]), r["mountpoint"]))
    return {
        "available": True,
        "mount_count": len(rows),
        "attention_count": attention,
        "mounts": rows,
    }
