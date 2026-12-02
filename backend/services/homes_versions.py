"""Where Samba finds each person's private-folder snapshots (E3), for Windows' Previous Versions.

Below snapshot_service and samba_engine, which both use it (snapshot_service tells samba_engine to
write its settings again, so samba_engine can't import snapshot_service back)."""

from __future__ import annotations

import os
from typing import Any

from backend.fsutil import child_path

HOMES = "homes"  # the private folders' snapshots are named "homes.<person>@auto-…" (snapshot_service)
AUTO_TAG = "@auto-"


def own_unit(path: str) -> bool:
    """A btrfs subvolume's root, or a ZFS dataset's own folder: what a snapshot can be taken of."""
    from backend.hardware.pal.generic_linux import zfs_dataset_at

    try:
        st = os.stat(path)
    except OSError:
        return False
    if st.st_ino == 256:  # every btrfs subvolume's root has inode 256
        return True
    parent = os.path.dirname(path.rstrip("/"))
    try:
        return st.st_dev != os.stat(parent).st_dev and bool(zfs_dataset_at(path))
    except OSError:
        return False


def homes_with_own_unit() -> list[str]:
    """The people whose private folder is a subvolume or dataset of its own (each is snapshotted on
    its own; a plain folder made before that could be is left out)."""
    from backend import places

    root = places.recorded(HOMES)
    try:
        names = sorted(os.listdir(root)) if root else []
    except OSError:
        return []
    return [
        n for n in names if not n.startswith(".") and "@" not in n and "/" not in n and own_unit(os.path.join(root, n))
    ]


def _pool_path(share: str, pal: Any) -> str:
    """The folder of the pool a share's snapshots are on: the platform says where it can, else the
    first pool (snapshot_service._pool_of, the same rule)."""
    where = getattr(pal, "snapshot_pool_of", None)
    pool_id = str(where(share) or "") if callable(where) else ""
    if not pool_id:
        try:
            pools = pal.list_pools()
            pool_id = str(pools[0].id) if pools else "default"
        except (OSError, RuntimeError, ValueError, AttributeError):
            pool_id = "default"
    return str(pal.get_pool_path(pool_id) or "")


def homes_shadow(person: str, pal: Any = None) -> tuple[str, str, str] | None:
    """One person's folder, the folder of its snapshots and their name format, or None when the
    folder keeps none of its own. The format names the person, so on btrfs, where every snapshot of
    the pool is in one folder, only theirs match; Samba fills no name into these settings by itself
    (tried: %S stays as it is)."""
    from backend import places
    from backend.hardware.pal.generic_linux import zfs_dataset_at, zfs_snapshot_part

    root = places.recorded(HOMES)
    if not root or not person or any(c.isspace() for c in person) or "/" in person:
        return None
    home = child_path(root, person)
    if not os.path.isdir(home) or not own_unit(home):
        return None
    try:
        dataset = zfs_dataset_at(home)
    except OSError:
        dataset = ""
    if dataset:  # its own dataset: .zfs/snapshot holds its snapshots alone
        part = zfs_snapshot_part(f"{HOMES}.{person}{AUTO_TAG}")
        return home, os.path.join(home, ".zfs", "snapshot"), f"{part}%Y%m%d-%H%M"
    if pal is None:
        from backend.hardware.pal_storage import get_storage_platform

        pal = get_storage_platform()
    pool = _pool_path(f"{HOMES}.{person}", pal)
    if not pool:
        return None
    literal = f"{HOMES}.{person}{AUTO_TAG}".replace("%", "%%")
    return home, os.path.join(pool, "@snapshots"), f"{literal}%Y%m%d-%H%M"
