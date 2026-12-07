"""Where Samba finds each person's private-folder snapshots (E3), for Windows' Previous Versions.

Below snapshot_service and samba_engine, which both use it (snapshot_service tells samba_engine to
write its settings again, so samba_engine can't import snapshot_service back)."""

from __future__ import annotations

import os
from typing import Any

from backend.config import logger
from backend.fsutil import child_path
from backend.hardware.pal.base import PlatformCapabilityError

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


def _pool_id(share: str, pal: Any) -> str:
    """The pool a share's snapshots are on: the platform says where it can, else the first pool
    (snapshot_service._pool_of, the same rule)."""
    where = getattr(pal, "snapshot_pool_of", None)
    pool_id = str(where(share) or "") if callable(where) else ""
    if not pool_id:
        try:
            pools = pal.list_pools()
            pool_id = str(pools[0].id) if pools else "default"
        except (OSError, RuntimeError, ValueError, AttributeError):
            pool_id = "default"
    return pool_id


def _pool_path(share: str, pal: Any) -> str:
    """The folder of the pool a share's snapshots are on."""
    return str(pal.get_pool_path(_pool_id(share, pal)) or "")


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


# --- a removed person's snapshots (STORAGE-1) ---------------------------------------------------------


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def _run(cmd: list[str]) -> bool:
    import subprocess

    try:
        return subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def person_snapshots(person: str, pal: Any = None) -> list[dict[str, Any]]:
    """Every snapshot of one private folder by its folder's name ("homes.<person>@..."). A person
    with the same name made later would see these as their own Previous versions."""
    if not person or "/" in person or "@" in person:
        return []
    pal = pal or _pal()
    prefix = f"{HOMES}.{person}@"
    try:
        listed = pal.list_snapshots(_pool_id(f"{HOMES}.{person}", pal))
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.warning("[Snapshots] the snapshots of a removed person's folder could not be listed", exc_info=True)
        return []
    return [s for s in listed if str(s.get("name", "")).startswith(prefix)]


def drop_person_snapshots(person: str, pal: Any = None) -> int:
    """A removed person's private-folder snapshots deleted (their files were deleted or given to
    someone). How many went; one that is locked or fails stays, and the log says so."""
    pal = pal or _pal()
    gone = 0
    for snap in person_snapshots(person, pal):
        name = str(snap["name"])
        try:
            res = pal.delete_snapshot(str(snap.get("pool_id") or "default"), name)
        except (OSError, RuntimeError, ValueError, LookupError, PlatformCapabilityError) as e:
            logger.warning("[Snapshots] %s was kept: %s", name, e)  # a lock or a failed delete: kept, and said
            continue
        if isinstance(res, dict) and (res.get("status") == "error" or res.get("success") is False):
            logger.warning("[Snapshots] %s was kept: %s", name, res.get("message") or res.get("error") or "not deleted")
            continue
        gone += 1
    return gone


def rename_person_snapshots(person: str, new: str, pal: Any = None, run: Any = None) -> int:
    """A removed person's private-folder snapshots follow their kept folder's new name
    ("homes.<new>@..."), so they stay with those files and never show under the old name again.
    How many were renamed."""
    from backend.hardware.pal.generic_linux import ZFS_NAME_PROP, zfs_snapshot_part

    if not new or "/" in new or "@" in new or new == person:
        return 0
    run = run or _run
    done = 0
    for snap in person_snapshots(person, pal):
        name = str(snap["name"])
        renamed = f"{HOMES}.{new}{name[len(HOMES) + 1 + len(person) :]}"
        if snap.get("zfs"):  # dataset@part: the part and Kiboto's own name for it
            dataset = str(snap["zfs"]).split("@", 1)[0]
            target = f"{dataset}@{zfs_snapshot_part(renamed)}"
            ok = run(["zfs", "rename", str(snap["zfs"]), target]) and run(
                ["zfs", "set", f"{ZFS_NAME_PROP}={renamed}", target]
            )
        else:  # a btrfs snapshot is a folder in the pool's snapshots folder
            path = str(snap.get("path") or "")
            try:
                os.rename(path, child_path(os.path.dirname(path), renamed))
                ok = True
            except (OSError, ValueError):
                ok = False
        if ok:
            done += 1
        else:
            logger.warning("[Snapshots] %s could not be renamed with its folder", name)
    return done
