"""Generic Linux: Btrfs, ZFS and mdadm pools, Samba and NFS shares managed here.

Part of the storage abstraction layer (backend/hardware/pal); split out of pal_storage.py (ARC-5)."""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Enum, StrEnum
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend import door, legacy_names
from backend.config import HOST_DEV, HOST_PROC, HOST_SYS, POOL_PATH, logger
from backend.fsutil import atomic_write_json, child_path, held_path, read_small_file
from backend.hardware import findmnt_said, fs_quota
from backend.hardware.pal import base as pal_base
from backend.hardware.pal import (
    btrfs_space,
    held_places,
    media_pool_rules,
    pool_probe,
    pool_registry,
    pool_rules,
    system_disk,
    worm_locks,
)
from backend.hardware.pal.base import (
    NetworkShare,
    PlatformCapabilities,
    PlatformCapabilityError,
    PlatformType,
    PoolMember,
    PoolUsedElsewhere,
    StoragePlatformAdapter,
    StoragePool,
    _whole_disk,
)
from backend.hardware.share_compression import md_compression, pool_compression
from backend.hardware.unraid import _find_emhttp_dir, read_unraid_status
from backend.ignored_errors import ignored
from backend.settings import test_mode


def fs_of(path: str, mounts: str = "/proc/mounts") -> str:
    """The filesystem type of the mount that holds path ("" when it can't be told), by the longest
    mount point in /proc/mounts that contains it."""
    path = os.path.realpath(path)
    best, fs = "", ""
    try:
        with open(mounts, encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt = parts[1].replace("\\040", " ")
                inside = path == mnt or path.startswith(mnt.rstrip("/") + "/")
                if inside and len(mnt) >= len(best):
                    best, fs = mnt, parts[2]
    except OSError:
        return ""
    return fs


def is_subvolume(path: str) -> bool:
    """Whether path is the top folder of a btrfs subvolume (its inode number is always 256)."""
    try:
        return os.stat(path).st_ino == 256 and fs_of(path) == "btrfs"
    except OSError:
        return False


_AUTO_STAMP = re.compile(r"@auto-(\d{8})-(\d{4})(\d{2})?$")


def _snapshot_time(name: str, path: str) -> float:
    """When a snapshot was taken. Kiboto's own names carry it ("<share>@auto-YYYYMMDD-HHMM", in UTC);
    the top folder's mtime is the share's, not the snapshot's, so it is only the fallback for other names."""
    import calendar

    m = _AUTO_STAMP.search(name)
    if m:
        with contextlib.suppress(ValueError):  # only looks like Kiboto's ("@auto-20261399-2500"): the folder's time
            return float(calendar.timegm(time.strptime(m.group(1) + m.group(2) + (m.group(3) or "00"), "%Y%m%d%H%M%S")))
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _mount_rows(mounts: str = "/proc/mounts") -> list[tuple[str, str, str]]:
    try:
        with open(mounts, encoding="utf-8") as f:
            rows = [line.split() for line in f]
    except OSError:
        return []
    return [(r[0].replace("\\040", " "), r[1].replace("\\040", " "), r[2]) for r in rows if len(r) >= 3]


def _rotation_until(keys: dict) -> float:
    """Until when a new recovery key waits to be confirmed (key_status's "rotation"), else 0."""
    rot = keys.get("rotation") if isinstance(keys, dict) else None
    return float(rot.get("expires_at") or 0) if isinstance(rot, dict) else 0.0


def _share_folder_on(share: str, rows: list[dict[str, Any]]) -> str:
    """The folder of that name at the top of a recorded pool, where a share's folder is made
    (_create_snapshot_here looks there too); "" when no pool has one."""
    for row in rows:
        try:
            cands = (
                child_path(os.path.join(row["mountpoint"], "@shares"), share),
                child_path(row["mountpoint"], share),
            )
        except ValueError:
            return ""  # not one folder name
        found = next((c for c in cands if os.path.isdir(c)), "")
        if found:
            return found
    return ""


def _zfs_pool_with(share: str, at: str = "") -> str:
    """The ZFS pool that has a mounted dataset of the share's name right under it ("pool/share"):
    a folder made as a dataset with no SMB or NFS export, on a pool Kiboto has no record of or
    whose record names another folder. With `at`, only a dataset mounted there (a share's own
    folder). "" when there is none, or more than one pool has one."""
    if not share or "/" in share or "@" in share:
        return ""
    found = {
        ds.split("/", 1)[0]
        for ds, mnt in zfs_mounts().items()
        if ds.count("/") == 1 and ds.split("/", 1)[1] == share and (not at or os.path.realpath(mnt) == at)
    }
    return found.pop() if len(found) == 1 else ""


def is_mount_point(path: str, mounts: str = "/proc/mounts") -> bool:
    """Whether something is mounted at path. os.path.ismount() also says yes for every btrfs
    subvolume (it has a device number of its own), which kept the swap rollback from ever running."""
    real = os.path.realpath(path)
    return any(mnt == real for _dev, mnt, _fs in _mount_rows(mounts))


# Where ZFS snapshots are mounted to be read when .zfs/snapshot can't show them (in a container)
SNAPSHOT_VIEWS = os.path.join(tempfile.gettempdir(), "kiboto-snapshot-views")


def zfs_mounts(mounts: str = "/proc/mounts") -> dict[str, str]:
    """Mounted ZFS datasets: dataset name -> mount point. A bind mount of a folder in a dataset (the
    read-only hold over a share while it is converted) is listed under the dataset's name too, after
    the dataset's own mount: the first one is the dataset's, so a bind never stands in for it."""
    found: dict[str, str] = {}
    for dev, mnt, fs in _mount_rows(mounts):
        if fs == "zfs":
            found.setdefault(dev, mnt)
    return found


def zfs_snapshot_named(items: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """A pool's ZFS snapshot (from _zfs_snapshots) by the name Kiboto gave it, or by the name ZFS
    knows it by ("tank/photos@x", or "photos@x" when only one dataset has it), as `zfs list` shows."""
    own = next((s for s in items if s["name"] == name), None)
    if own or "@" not in name:
        return own
    full = next((s for s in items if s.get("zfs") == name), None)
    tail = [s for s in items if str(s.get("zfs") or "").rsplit("/", 1)[-1] == name]
    return full or (tail[0] if len(tail) == 1 else None)


def zfs_dataset_at(path: str, mounts: str = "/proc/mounts") -> str:
    """The ZFS dataset mounted exactly at path ("" when there is none)."""
    path = os.path.realpath(path)
    return next((ds for ds, mnt in zfs_mounts(mounts).items() if mnt == path), "")


def own_usage(path: str, run) -> tuple[int, int] | None:
    """A shared folder's own (used, limit) where the filesystem already keeps it: a ZFS dataset's
    "used" and quota, or a btrfs subvolume's qgroup when quotas are on. Read from metadata, never
    by walking the files, which would wake sleeping drives (B35, confirmed 11 Nov 2026). None when
    the folder has no figure of its own; limit 0 means no quota."""
    from backend.hardware.pal.base import storage_tools

    tools = storage_tools()
    if tools.get("zfs"):
        ds = zfs_dataset_at(path)
        if ds:
            code, out, _ = run(["zfs", "get", "-Hp", "-o", "value", "used,quota", ds])
            vals = out.split() if code == 0 else []
            if len(vals) == 2 and vals[0].isdigit():
                return int(vals[0]), int(vals[1]) if vals[1].isdigit() else 0
    if tools.get("btrfs") and is_subvolume(path):
        # qgroupid rfer excl max_rfer [path]; it fails when quotas are off
        code, out, _ = run(["btrfs", "qgroup", "show", "-f", "-r", "--raw", path])
        for line in out.splitlines() if code == 0 else []:
            parts = line.split()
            if len(parts) >= 3 and re.fullmatch(r"0/\d+", parts[0]) and parts[1].isdigit():
                return int(parts[1]), int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    return None


ZFS_NAME_PROP = "org.kiboto:name"  # the snapshot's own name: ZFS names can't hold its "@"
# btrfs's "ERROR: Not a Btrfs subvolume: Invalid argument", in plain words: a folder made before shares
# were subvolumes of their own has no snapshots; "Make it snapshot-ready" (NREL-5) makes it one
NOT_A_SUBVOLUME = (
    "{name} is a plain folder, not a Btrfs subvolume of its own, so it can't have snapshots. "
    'Use "Make it snapshot-ready" on its snapshot schedule to turn it into one.'
)
# a ZFS pool whose top dataset does not mount has its folder on the system disk: lock files can't go there
NO_LOCK_HERE = (
    "{pool}'s own folder is not on the pool (its top dataset does not mount there), so a locked snapshot "
    "of {share} can't be kept. Take the snapshot without a lock."
)
NO_SUCH_ZFS_POOL = "No ZFS pool named {pool} was found on the drives attached here, so nothing was taken in."
ZFS_HOLD_TAG = "kiboto-worm"  # a hold stops zfs destroy, even by root, until released


def zfs_snapshot_part(name: str) -> str:
    """A snapshot name ZFS accepts after the "@": letters, digits and _ . : - only."""
    return re.sub(r"[^A-Za-z0-9_.:-]", "-", name)[:200] or "snapshot"


def _tree_bytes(path: str) -> int:
    """The bytes of the files under path, links not followed."""
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                continue
    return total


# The kinds of pool Kiboto makes. Pools of other kinds (XFS, for one) are still read and shown.
POOL_KINDS = ("zfs", "btrfs", "ext4")
BTRFS_MOUNT_OPTIONS = "compress=zstd:1,noatime,space_cache=v2"


def _used_elsewhere(said: str) -> bool:
    """True for zpool's refusal of a pool that another system last had open."""
    return "another system" in said or "import -f" in said


def btrfs_busy(sys_root: str = "") -> bool:
    """Whether a mounted btrfs pool is replacing a drive, balancing or resizing: the kernel tells
    anyone, where Kiboto OS's web process may not ask btrfs itself."""
    base = os.path.join(sys_root or (HOST_SYS or "/sys"), "fs", "btrfs")
    try:
        pools = [p for p in os.listdir(base) if re.fullmatch(r"[0-9a-f-]{36}", p)]
    except OSError:
        return False
    for uuid in pools:
        try:
            with open(os.path.join(base, uuid, "exclusive_operation"), encoding="utf-8") as f:
                if f.read().strip() not in ("", "none", "balance paused"):
                    return True
        except OSError:
            continue
    return False


def btrfs_sysfs(uuid: str, sys_root: str = "") -> tuple[list[str], bool] | None:
    """What the kernel says of a mounted btrfs pool, readable without root (Kiboto OS's web process
    cannot run `btrfs filesystem show`): its present drives, and whether one of its drives is missing.
    None when it is not mounted here or the kernel is too old to say."""
    base = os.path.join(sys_root or (HOST_SYS or "/sys"), "fs", "btrfs", uuid)
    if not re.fullmatch(r"[0-9a-f-]{36}", uuid or "") or not os.path.isdir(os.path.join(base, "devinfo")):
        return None
    missing = False
    for devid in os.listdir(os.path.join(base, "devinfo")):
        try:
            with open(os.path.join(base, "devinfo", devid, "missing"), encoding="utf-8") as f:
                missing = missing or f.read().strip() == "1"
        except OSError:
            return None
    try:
        present = sorted(os.listdir(os.path.join(base, "devices")))
    except OSError:
        present = []
    return present, missing


def btrfs_room(pool: StoragePool, uuid: str, sys_root: str = "") -> None:
    """A btrfs pool's free space and size as it really holds them, on drives of different sizes too
    (btrfs_space): the kernel's figure stays when the drives can't be asked."""
    free = btrfs_space.free_bytes(pool.mountpoint or "", uuid, sys_root)
    if free is None:
        return
    pool.free_bytes = free
    pool.total_bytes = pool.used_bytes + free
    pool.used_pct = round(pool.used_bytes / pool.total_bytes * 100, 1) if pool.total_bytes else 0.0


def imported_members(fs_type: str, uuid: str, source: str, sys_root: str = "") -> tuple[list[str], str]:
    """The drives and the data profile recorded for a pool that was imported. A btrfs pool of several
    drives is mounted from one of them: all of them are recorded (so none is offered for a new pool),
    and its profile too, so a mirror that comes up with a drive gone still opens read-only at start."""
    members = [source] if source else []
    if fs_type != "btrfs":
        return members, ""
    kernel = btrfs_sysfs(uuid, sys_root)
    if kernel and kernel[0]:
        members = [f"/dev/{name}" for name in kernel[0]]
    profiles = pal_base.btrfs_data_profiles(source, (sys_root,) if sys_root else None) if source else []
    return members, (profiles[0] if len(profiles) == 1 else "")


def _lock_file(meta_path: str) -> dict[str, Any] | None:
    """A lock file beside the snapshots, as written ({"worm_mode", "retention_until", ...}): read
    never through a link and no more than a lock file holds. None when it can't be read."""
    try:
        meta = json.loads(read_small_file(meta_path, 64 * 1024) or b"null")
    except (OSError, ValueError) as e:
        logger.warning("[PAL] The lock file %s can't be read: %s", os.path.basename(meta_path), e)
        return None
    return meta if isinstance(meta, dict) else None


def _snapshot_ident(run: Callable[[list[str]], tuple[int, str, str]], zfs_name: str, path: str) -> str:
    """A snapshot's identity, which no rename changes: the ZFS snapshot's guid, else the btrfs
    subvolume's UUID ("" when neither can be read)."""
    if zfs_name:
        return worm_locks.zfs_guid(zfs_name, run)
    if not os.path.isdir(path) or os.path.islink(path):
        return ""
    return worm_locks.btrfs_ident(path, run)


def _friendly_storage_error(action: str, raw: str, pool_id: str) -> str:
    """Maps raw mount / zpool stderr text to a plain-English operational message."""
    low = (raw or "").lower()
    if any(k in low for k in ("busy", "already mounted", "in use")):
        return f"Pool '{pool_id}' is busy or already in use."
    if any(k in low for k in ("can't find", "can't lookup", "no such device", "does not exist", "special device")):
        return f"No matching filesystem was found for '{pool_id}' on the connected drives."
    if any(k in low for k in ("wrong fs type", "bad superblock", "unrecognized", "corrupt")):
        return f"The filesystem on '{pool_id}' could not be recognized or appears damaged."
    if any(k in low for k in ("permission denied", "operation not permitted")):
        return f"Permission was denied while opening '{pool_id}'."
    if any(k in low for k in ("i/o error", "input/output error")):
        return f"A disk read error occurred while opening '{pool_id}'."
    if action == "zfs_import":
        if any(k in low for k in ("currently unavailable", "faulted", "missing", "corrupted data")):
            return f"OpenZFS pool '{pool_id}' cannot be imported because one or more devices is currently unavailable."
        return f"OpenZFS pool '{pool_id}' could not be imported. Check the system logs for details."
    if action == "remount":
        return f"Pool '{pool_id}' could not be switched to writable mode. Check the system logs for details."
    return f"Pool '{pool_id}' could not be mounted. Check the system logs for details."


def _foreign_pool_id(label: str, fs_type: str, uuid: str, taken: set[str]) -> str:
    """Derives a safe, collision-free pool_id for a discovered foreign non-ZFS filesystem."""
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", (label or "").strip()).strip(".-")
    if not clean or not re.match(r"^[A-Za-z0-9_]", clean):
        clean = f"{fs_type}_{uuid[:8]}"
    base = clean[:56]
    if base not in taken:
        return base
    suffix = uuid.replace("-", "")[:6] or "1"
    cand = f"{base[:49]}_{suffix}"
    n = 2
    while cand in taken:
        cand = f"{base[:45]}_{suffix}_{n}"
        n += 1
    return cand


def _never_the_system_disk(
    run: Callable[[list[str]], tuple[int, str, str]], pool_id: str, mnt: str, made: bool
) -> None:
    """What was just mounted by its label must not be one of the system's own filesystems (/,
    /boot, /boot/efi) nor be on the drives they are on: the same check as at start (bring_back).
    Such a mount is undone and refused."""
    from backend.hardware.pal import pool_live

    _c, uuid, _e = run(["findmnt", "-rno", "UUID", "-M", mnt])
    _c, src, _e = run(["findmnt", "-rno", "SOURCE", "-M", mnt])
    source = findmnt_said.top(src).split("[", 1)[0]  # btrfs adds the subvolume: /dev/sdb[/@shares]
    uuid = findmnt_said.top(uuid)
    system = (uuid and uuid in pool_live.system_uuids(run)) or (
        source.startswith("/dev/") and os.path.realpath(source) in pool_live.system_devices(run)
    )
    if not system:
        return
    run(["umount", "--", mnt])
    if made:
        pool_registry.unprotect(mnt, run)
        with contextlib.suppress(OSError):
            os.rmdir(mnt)
    logger.warning("[Storage] %s was not taken in: it is on the system disk", pool_id)
    raise PlatformCapabilityError(
        f"{pool_id} is on the system disk (one of the system's own filesystems), so it can't be taken in as a pool."
    )


def _renamed_pool_folder(adapter: "GenericLinuxStorageAdapter", name: str, res: dict[str, Any]) -> str:
    """The folder a renamed pool mounts on, read without it being mounted: a ZFS rename exports
    and imports the pool, so an encrypted one comes back locked with its folder not there. ""
    when it can't be told, and never the storage folder itadapter."""
    mp = str(res.get("mountpoint") or "")
    if res.get("fs_type") == "zfs":  # where its root dataset mounts (Kiboto's pools keep their folder)
        code, out, _ = adapter._run_cmd(["zfs", "get", "-H", "-o", "value", "mountpoint", name])
        mp = out.strip() if code == 0 else ""
    if not mp.startswith("/"):
        mp = str((pool_registry.find(name) or {}).get("mountpoint") or "")
    real = os.path.realpath(mp) if mp.startswith("/") else ""
    return "" if real in ("", "/", os.path.realpath(adapter._pool_path)) else real


def _holds_the_pool(pool_id: str, root: str) -> bool:
    """Whether `root`, the folder of a pool Kiboto made or took in, has a file system mounted on it
    now. A locked or away pool leaves its empty, unwritable folder on the system disk, and so does
    a ZFS pool whose top dataset does not mount (canmount=off): what is written there lands on the
    system disk. The main storage folder and folders of pools Kiboto has no record of: True."""
    if pool_id in ("", "default_pool", "default") or not pool_registry.find(pool_id):
        return True
    return is_mount_point(root)


def _not_mounted(pool_id: str, share: str) -> str:
    return f"{pool_id} is not mounted here, so no snapshot of {share} was taken."


def _snapshot_root(adapter: "GenericLinuxStorageAdapter", pool_id: str, subvol_name: str) -> tuple[str, str, str]:
    """(pool, its folder, why it is refused) for a snapshot of a share. A pool Kiboto made or
    took in that has the share itself (its folder, or its own ZFS dataset of that name wherever
    that is mounted) is the one snapshotted, even when another pool has a share of that name
    too. A pool named that is not mounted (locked, away, a ZFS root that does not mount) is
    refused, never another pool's share of that name taken in its place. A pool named that is
    mounted but has no such share: the share's own pool, where known (a schedule may name the
    first pool). A recorded pool whose folder is not found never has the storage folder taken in
    its place: that is refused too."""
    named = bool(pool_id) and pool_id not in ("default_pool", "default") and pool_registry.find(pool_id)
    if named:
        own = _own_share_root(adapter, pool_id, subvol_name)
        if own:
            return pool_id, own, ""
        if not _holds_the_pool(pool_id, adapter.get_pool_path(pool_id)):  # locked: never another pool's share
            return pool_id, "", _not_mounted(pool_id, subvol_name)
    pool_id = adapter.snapshot_pool_of(subvol_name) or pool_id  # the share's own pool, where known
    root = adapter.get_pool_path(pool_id)
    recorded = pool_id not in ("", "default_pool", "default") and pool_registry.find(pool_id)
    if recorded and (
        os.path.normpath(root) == os.path.normpath(adapter._pool_path) or not _holds_the_pool(pool_id, root)
    ):
        return pool_id, root, _not_mounted(pool_id, subvol_name)
    return pool_id, root, ""


def _own_share_root(adapter: "GenericLinuxStorageAdapter", pool_id: str, subvol_name: str) -> str:
    """The folder of the pool that holds a share of that name as its own ("" when it has none):
    the pool's folder, while the pool is mounted on it, with the share in @shares or at its top,
    or the folder that the pool's own ZFS dataset <pool>/<share> is mounted in."""
    root = adapter.get_pool_path(pool_id)
    if os.path.normpath(root) != os.path.normpath(adapter._pool_path) and _holds_the_pool(pool_id, root):
        try:
            if any(os.path.isdir(child_path(d, subvol_name)) for d in (os.path.join(root, "@shares"), root)):
                return root
        except ValueError:
            return ""
    mnt = zfs_mounts().get(f"{pool_id}/{subvol_name}", "") if "/" not in subvol_name else ""
    return os.path.dirname(mnt) if mnt and os.path.basename(mnt) == subvol_name else ""


def zfs_names_by_folder(adapter: "GenericLinuxStorageAdapter", tops: list[str]) -> dict[str, dict[str, str]]:
    """For each pool folder, its ZFS snapshots now: Kiboto's name -> ZFS name (worm_locks)."""
    by_name = {os.path.basename(t): t for t in tops}
    found: dict[str, dict[str, str]] = {}
    for s in adapter._zfs_snapshots("", [(name, top) for name, top in by_name.items()]):
        found.setdefault(by_name[str(s["pool_id"])], {})[str(s["name"])] = str(s["zfs"])
    return found


def members_after_replace(name: str, old: str, new: str) -> list[str] | None:
    """The record of a pool Kiboto made follows a replacement: the drive replaced goes, the new one
    comes. A btrfs drive that was missing has no name: the record keeps the drives the kernel still
    lists for the pool. Written here, by Kiboto's own process, so the record stays its own file."""
    row = pool_registry.find(name)
    if row is None or not new:
        return None
    if row.get("luks"):
        # an encrypted pool: old and new are its containers (/dev/mapper/kb-<pool>-<n>, which keep
        # their names), and the kernel lists only those; the record names the drives under them
        from backend.hardware.pal import drive_replace

        members = drive_replace.luks_members(row)
        if members is not None:
            pool_registry.set_members(name, members)
        return members

    def disk(path: str) -> str:
        return re.sub(r"-part\d+$", "", path)

    kept = [m for m in row.get("members") or [] if disk(m) != disk(old)]
    if row["fs_type"] == "btrfs" and len(kept) == len(row.get("members") or []):
        kernel = btrfs_sysfs(str(row.get("uuid") or ""))
        if kernel is not None:
            kept = [m for m in kept if _whole_disk(os.path.basename(os.path.realpath(m))) in kernel[0]]
    members = kept if new in kept else [*kept, new]
    pool_registry.set_members(name, members)
    return members


def members_after_grow(name: str, added: list[str], profile: str = "") -> list[str] | None:
    """The record of a pool Kiboto made follows drives added from the app (and a btrfs pool made a
    mirror). Written by Kiboto's own process, so the record stays its own file."""
    row = pool_registry.find(name)
    if row is None or not added:
        return None
    members = list(row.get("members") or [])
    members += [d for d in added if d not in members]
    pool_registry.set_members(name, members, profile)
    return members


def btrfs_missing_members(members: list[PoolMember], shown: str) -> list[PoolMember]:
    """The members, with the ones `btrfs filesystem show` does not list as present marked MISSING.
    A missing drive shows as "devid 2 size 0 used 0 path  MISSING"; present ones by their path."""
    present = {
        _whole_disk(os.path.basename(m.group(1)))
        for m in re.finditer(r"^\s*devid\s+\d+\s.*?\spath\s+(/dev/\S+)\s*$", shown, re.M)
    }
    if not present:
        return members
    return [
        m if (m.device and _whole_disk(m.device) in present) else m.model_copy(update={"status": "MISSING"})
        for m in members
    ]


_BUSY_WAIT_SECS = 1.0  # between tries of an export ZFS calls busy


ZFS_COMPAT = "openzfs-2.3-linux"  # Debian 13's own ZFS
ZFS_COMPAT_DIRS = ("/usr/share/zfs/compatibility.d", "/etc/zfs/compatibility.d")


def zfs_compat_args() -> list[str]:
    """A new ZFS pool keeps to the features of ZFS 2.3, Debian 13's own, so it opens there and on
    every later ZFS. A ZFS without that feature list (older than 2.3) makes the pool as it can."""
    for folder in ZFS_COMPAT_DIRS:
        if os.path.isfile(os.path.join(folder, ZFS_COMPAT)):
            return ["-o", f"compatibility={ZFS_COMPAT}"]
    return []


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def zfs_mounts_outside(
    name: str, folder: str, run: Callable[[list[str]], tuple[int, str, str]]
) -> list[dict[str, str]]:
    """The pool's file systems that would mount outside `folder` (its own folder in the storage
    folder) once it is imported for good: each {"dataset", "mountpoint"}, the mount point as the
    pool has it (without the altroot of a read-only take-in). "none" and "legacy" never mount."""
    _c, alt, _e = run(["zpool", "get", "-H", "-o", "value", "altroot", name])
    alt = alt.strip().rstrip("/") if alt.strip() not in ("", "-") else ""
    code, out, _e = run(["zfs", "list", "-H", "-o", "name,mountpoint", "-r", "-t", "filesystem", name])
    found = []
    for line in out.splitlines() if code == 0 else []:
        dataset, _tab, mp = line.partition("\t")
        if not mp.startswith("/"):
            continue  # none, legacy, -
        if alt and _inside(mp, alt):
            mp = mp[len(alt) :] or "/"
        if not _inside(os.path.normpath(mp), os.path.normpath(folder)):
            found.append({"dataset": dataset, "mountpoint": mp})
    return found


def drop_empty_folders(folder: str, below: list[str] | None = None) -> int:
    """Empty folders under `folder` that a pool's mounts left on the system disk, removed: the
    read-only look at a ZFS pool from elsewhere (altroot) makes one for each of its file systems
    (folder/tank, folder/var/lib/x). Only `below` (mount points as the pool states them) when given,
    with their empty parents up to `folder`, else every empty folder under it. Never a mount point,
    never a folder with anything in it, never `folder` itself. Returns how many went."""
    top = os.path.normpath(folder)
    if below is None:
        paths = [d for d, _subs, _files in os.walk(top, topdown=False) if d != top]
    else:
        paths = [os.path.normpath(os.path.join(top, b.lstrip("/"))) for b in below]
    gone = 0
    for path in paths:
        while path != top and _inside(path, top) and not os.path.islink(path) and not os.path.ismount(path):
            try:
                os.rmdir(path)  # only when empty
            except OSError:
                break
            gone += 1
            if below is None:
                break  # the walk reaches the parents by itself
            path = os.path.dirname(path)
    return gone


def zfs_mount_inside(
    name: str, folder: str, outside: list[dict[str, str]], run: Callable[[list[str]], tuple[int, str, str]]
) -> None:
    """After the person agreed (STORAGE-3), with the pool imported unmounted (-N): its root mounts on
    `folder`, every other file system listed in `outside` takes its place under its parent again
    (zfs inherit), then the pool's file systems are mounted."""
    if any(o["dataset"] == name for o in outside):
        run(["zfs", "set", f"mountpoint={folder}", name])
    for o in outside:
        if o["dataset"] != name:
            run(["zfs", "inherit", "mountpoint", o["dataset"]])
    zfs_mount_all(name, run)


def zfs_mount_all(
    name: str, run: Callable[[list[str]], tuple[int, str, str]], options: list[str] | None = None
) -> None:
    """Each file system of the pool that mounts by itself (canmount on), mounted (with these
    temporary `options`). One that won't (locked, already mounted) is left as it is."""
    code, out, _e = run(["zfs", "list", "-H", "-o", "name,canmount", "-r", "-t", "filesystem", name])
    for line in out.splitlines() if code == 0 else []:
        dataset, _tab, canmount = line.partition("\t")
        if canmount.strip() == "on":
            run(["zfs", "mount", *(options or []), dataset])


def _in_use(pool_id: str, held: list[dict[str, Any]]) -> dict[str, Any]:
    """The answer while programs hold files on a pool being ejected: each by name and number, so the
    administrator can close them or agree to have them stopped (FORCE-EJECT)."""
    from backend.hardware.pal import pool_holders

    names = ", ".join(f"{h['name']} ({h['pid']})" for h in held[:20])
    cant = [h for h in held if h["kind"] == "protected"]
    why = " Kiboto can't stop the system itself, a kernel task or Kiboto, so it stays." if cant else ""
    return {
        "status": "in_use",
        "pool_id": pool_id,
        "holders": pool_holders.shown(held[:20]),
        "message": f"Storage pool '{pool_id}' is in use by {len(held)} program(s): {names}.{why}",
    }


def _through_door(op: str, here: Any, **args: Any) -> Any:
    """`here(**args)`, or the same in the host door where it runs (ADR 0006). The door runs this
    adapter too, so what it answers is what `here` would; a platform refusal comes back as one."""
    from backend import door

    try:
        return door.via(op, here, **args)
    except door.DoorError as e:
        kinds: dict[str, type[Exception]] = {
            "capability": PlatformCapabilityError,
            "used_elsewhere": PoolUsedElsewhere,
            "lookup": LookupError,
        }
        if e.kind in kinds:
            raise kinds[e.kind](str(e)) from None
        raise


def _as_mounted(pool: StoragePool, run: Callable[[list[str]], tuple[int, str, str]]) -> StoragePool:
    """In the host door, the pool's folder only as the kernel has it mounted now (pool_live): a
    folder the web process's pool list names is never unmounted, erased or relabelled."""
    from backend.hardware.pal import pool_live

    row = pool_registry.find(pool.id) or {}
    mp = pool_live.checked(pool.id, pool.fs_type, pool.mountpoint or "", str(row.get("uuid") or ""), run)
    return pool if mp == (pool.mountpoint or "") else pool.model_copy(update={"mountpoint": mp})


def _said_plainly(e: Any, pool_id: str) -> str:
    """An erase refusal's sentence for the person; what the tool said goes to the log only."""
    if getattr(e, "detail", ""):
        logger.warning("[Storage] Erasing %s was refused: %s (the tool said: %s)", pool_id, e, e.detail)
    return str(e)


def _md_mounts(md_dev: str, mounts: list[dict[str, str]]) -> tuple[set[str], list[str]]:
    """The names an md array goes by (itself and what stands on it: bcache, dm) and the mounts of
    those. The host's mounts are listed too (/proc/1/mounts), with paths this container may not
    see: a mount it can measure comes first, so the size and use are the filesystem's."""
    md_devices = {md_dev, f"/dev/{md_dev}"}
    for s_base in (pal_base.HOST_SYS, "/sys", "/host/sys"):
        if not s_base:
            continue
        holders_dir = os.path.join(s_base, "block", md_dev, "holders")
        if os.path.isdir(holders_dir):
            try:
                for h in os.listdir(holders_dir):
                    md_devices.update((h, f"/dev/{h}", f"/dev/mapper/{h}"))
            except Exception:
                ignored("backend.hardware.pal_storage.GenericLinuxStorageAdapter.list_pools")
    md_mounts = [m.get("mountpoint", "") for m in mounts if any(t in m.get("device", "") for t in md_devices)]
    md_mounts.sort(key=lambda mp: not os.path.ismount(mp))
    return md_devices, md_mounts


def _mount_device(mounts: list[dict[str, str]], path: str) -> str:
    """The device of the mount `path` is on (the longest mountpoint that holds it); "" if none."""
    best, device = "", ""
    for m in mounts:
        mp = m.get("mountpoint", "")
        if mp and (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best):
            best, device = mp, m.get("device", "")
    return device


_SAMBA_PROVIDER: dict[str, Any] = {}
_NFS_PROVIDER: dict[str, Any] = {}


def register_samba_provider(*, get_engine: Any, validate_share_path: Any, share_config_cls: Any) -> None:
    """Register Samba service hooks so hardware.pal.generic_linux never imports services.samba_engine."""
    _SAMBA_PROVIDER.update(
        get_engine=get_engine,
        validate_share_path=validate_share_path,
        share_config_cls=share_config_cls,
    )


def register_nfs_provider(*, get_engine: Any, can_serve: Any, home_network: Any, export_rule_cls: Any) -> None:
    """Register NFS service hooks so hardware.pal.generic_linux never imports services.nfs_engine."""
    _NFS_PROVIDER.update(
        get_engine=get_engine,
        can_serve=can_serve,
        home_network=home_network,
        export_rule_cls=export_rule_cls,
    )


def _nfs_can_serve() -> bool:
    fn = _NFS_PROVIDER.get("can_serve")
    return bool(fn()) if fn is not None else False


def _nfs_home_network() -> str:
    fn = _NFS_PROVIDER.get("home_network")
    return str(fn()) if fn is not None else "192.168.0.0/16"


def _nfs_engine() -> Any:
    fn = _NFS_PROVIDER.get("get_engine")
    if fn is None:
        raise RuntimeError("NFS provider is not registered")
    return fn()


def _nfs_export_rule_cls() -> Any:
    cls = _NFS_PROVIDER.get("export_rule_cls")
    if cls is None:
        raise RuntimeError("NFS provider is not registered")
    return cls


def _samba_engine() -> Any:
    fn = _SAMBA_PROVIDER.get("get_engine")
    if fn is None:
        raise RuntimeError("Samba provider is not registered")
    return fn()


def _samba_validate_share_path(path: str) -> str:
    fn = _SAMBA_PROVIDER.get("validate_share_path")
    return str(fn(path)) if fn is not None else path


def _samba_share_config_cls() -> Any:
    cls = _SAMBA_PROVIDER.get("share_config_cls")
    if cls is None:
        raise RuntimeError("Samba provider is not registered")
    return cls


def _not_for_luks(pool_id: str, what: str) -> None:
    """A btrfs or ext4 pool on LUKS drives is not renamed, ejected or disconnected yet: its drives are
    opened under its name, and it could not be found again while closed (B16). Lock it instead."""
    if pool_registry.on_luks(pool_id):
        raise RuntimeError(f"An encrypted btrfs or ext4 pool can't be {what} yet; lock it instead.")


def _restore_encrypted_zfs_after_rename(run_cmd: Any, pool_name: str, res: dict[str, Any]) -> None:
    """After exporting and re-importing a renamed ZFS pool, reload its key and mount its datasets
    when auto-unlock is configured, or mark it locked in `res` when manual unlock is required."""
    from backend.hardware.pal import pool_encryption

    def _do(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        return run_cmd(cmd, feed=feed) if feed is not None else run_cmd(cmd)

    try:
        encrypted, locked = pool_encryption.zfs_encryption_status(pool_name, do=_do)
    except (ValueError, RuntimeError):
        return
    if not encrypted:
        return
    res["encrypted"] = True
    if not locked:
        res["locked"] = False
        return
    if pool_encryption.has_saved_key(pool_name):
        try:
            pool_encryption.unlock_pool_here(pool_name, use_saved=True, do=_do)
            res["locked"] = False
            res["auto_unlocked"] = True
            return
        except (pool_encryption.KeyRefused, ValueError, RuntimeError) as e:
            logger.warning("[PAL] Renamed encrypted ZFS pool %s could not be auto-unlocked: %s", pool_name, e)
            res["locked"] = True
            res["auto_unlocked"] = False
            res["unlock_error"] = str(e)
            return
    res["locked"] = True
    res["auto_unlocked"] = False
    res["message"] = (
        f"Pool '{pool_name}' was renamed and remains locked; unlock it with its recovery key to mount its datasets."
    )


def _seal_after_create(name: str, recovery_key: str) -> str:
    """The new pool's key sealed to this machine, or "" when that failed. The pool and its key
    exist by then: an error here answered "not created" for a pool that was there, and its
    recovery key was never shown, so after the next start nobody could open it (B3-2). It now
    asks for its key at each start until automatic unlock is turned on again."""
    from backend.hardware.pal import pool_encryption

    try:
        return pool_encryption.seal_key(name, recovery_key)
    except (RuntimeError, ValueError, OSError) as e:
        logger.warning("[Storage] %s: automatic unlock could not be set up: %s", name, e)
        return ""


def _still_in(pfd: int, full_path: str) -> None:
    """The folder at `full_path` is the one by its name in the folder held open as `pfd` (when it is
    there at all): ValueError when a folder on the way was swapped for a link meanwhile."""
    name = os.path.basename(full_path.rstrip("/"))
    try:
        held = os.stat(name, dir_fd=pfd, follow_symlinks=False)
    except FileNotFoundError:
        return
    try:
        seen = os.stat(full_path)
    except OSError:
        seen = None
    if seen is None or (seen.st_dev, seen.st_ino) != (held.st_dev, held.st_ino):
        raise ValueError("The shared folder's place changed while it was made; nothing more was done.")


def _no_link_on_the_way(path: str) -> None:
    """Checked again right before root sets a limit by the folder's name (OS9-DOOR-29): OSError when
    a folder on the way, or the folder itself, is a link now. A missing folder is the limit's to say."""
    try:
        os.close(_open_nofollow(path))
    except FileNotFoundError:
        return


def _make_share_dir_in(adapter, full_path: str, parent: str, pfd: int) -> str:
    """_make_share_dir's work in the parent held open as pfd: a btrfs subvolume or ZFS dataset (so it can be
    snapshotted) is made in that very folder, and a dataset mounted there, never by the folder's name."""
    name = os.path.basename(full_path.rstrip("/"))
    try:
        os.stat(name, dir_fd=pfd, follow_symlinks=False)
    except FileNotFoundError:
        try:
            return held_places.make(adapter._run_cmd, pfd, parent, name)
        except FileExistsError:
            logger.debug("[PAL] %s was made by someone else meanwhile: left as it is", full_path)
        except OSError as e:
            logger.warning("[PAL] Could not pre-create share dir %s: %s", full_path, e)
    else:
        logger.debug("[PAL] %s is there already: left as it is", full_path)
    return "folder"


_Run = Callable[[list[str]], tuple[int, str, str]]


def _carry_changes(run: _Run, old: str, src: str, dst: str) -> None:
    """What changed in the old folder (`src`: it, or the fd path it is held at) while it was copied,
    copied into the share at `dst`, never over a newer file."""
    code, _, err = run(["cp", "-a", "-u", "--reflink=auto", os.path.join(src, "."), dst])
    if code:
        logger.warning("[PAL] what changed in %s while it was copied was not all carried over: %s", old, err)


_DIR_NOFOLLOW = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _same_entry(dir_fd: int, name: str, fd: int) -> None:
    """`name` in the folder held by `dir_fd` is still the folder held by `fd` (OSError otherwise)."""
    if not _same(os.lstat(name, dir_fd=dir_fd), os.fstat(fd)):
        raise FileNotFoundError(f"{name} was replaced while it was being made")


def _open_nofollow(folder: str, create: bool = False) -> int:
    """`folder` opened from the top one folder at a time, never through a link (OSError then);
    missing folders on the way made (0755, as makedirs did) when `create`."""
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(os.sep, flags)
    try:
        for part in [p for p in folder.split(os.sep) if p and p != "."]:
            if part == "..":
                raise PermissionError("no way up in a shared folder's path")
            try:
                nxt = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o755, dir_fd=fd)
                nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise
    return fd


def _running_containers() -> list[dict[str, Any]]:
    """Docker's running containers with their mounts; none when Docker does not answer."""
    from backend.docker_client import docker_request

    try:
        status, found = docker_request("GET", "/containers/json", timeout=10)
    except (OSError, RuntimeError):  # no Docker here: the open-files check still runs
        return []
    return found if status == 200 and isinstance(found, list) else []


def _mounted_again(p: dict[str, Any], run: Callable[[list[str]], tuple[int, str, str]]) -> None:
    """An erase that stopped before any drive was erased: a pool it unmounted is mounted again, so
    it is not left registered but unreachable (and the erase can be tried again)."""
    mp = str(p.get("mountpoint") or "")
    row = pool_registry.find(str(p.get("pool") or ""))
    if not mp or not row or os.path.ismount(mp) or p.get("kind") == "zfs":
        return
    why = pool_registry.bring_back(row, run)
    if why:
        logger.warning("[Storage] %s stays unmounted after the stopped erase: %s", p.get("name"), why)
    else:
        logger.warning("[Storage] %s is mounted again: nothing was erased", p.get("name"))


class GenericLinuxStorageAdapter(StoragePlatformAdapter):
    """
    Generic Linux Storage Platform Adapter.
    Operates in Active Provisioner Mode (or Observer Mode when unprivileged).
    Supports Btrfs multi-device pools, ext4/xfs volumes, subvolume snapshots,
    and managed Samba/WebDAV shares.
    """

    SCRUB_PAUSE = True  # trigger_scrub pauses and resumes a ZFS or btrfs scrub (Jobs, jobscv-b)

    def __init__(self, pool_path: str | None = None):
        self._pool_path = pool_path or pal_base.POOL_PATH or "/mnt/storage"

    def _nested_subvolumes(self, path: str) -> bool:
        """Whether a subvolume holds subvolumes of its own (True when it can't be told)."""
        code, out, _ = self._run_cmd(["btrfs", "subvolume", "list", "-o", path])
        return code != 0 or bool(out.strip())

    def can_swap_in(self, live_root: str, snap_path: str) -> bool:
        """Whether a share can be rolled back by swapping its snapshot in (NREL-7): both are btrfs
        subvolumes, the share isn't mounted on its own and holds no subvolume of its own (a
        snapshot doesn't take those along)."""
        return (
            is_subvolume(live_root)
            and is_subvolume(snap_path)
            and not is_mount_point(live_root)
            and not self._nested_subvolumes(live_root)
        )

    def _carry_over(self, src: str, dest: str) -> None:
        """dest becomes a copy of src that shares its blocks (reflink): no room, little time."""
        if os.path.lexists(dest):
            if os.path.isdir(dest) and not os.path.islink(dest):
                shutil.rmtree(dest)
            else:
                os.unlink(dest)
        if not os.path.lexists(src):
            return
        code, _, err = self._run_cmd(["cp", "-a", "--reflink=always", src, dest])
        if code:
            raise RuntimeError(f"{os.path.basename(src)} could not be carried over ({err}); nothing was changed.")

    def swap_in_snapshot(self, live_root: str, snap_path: str, keep: tuple[str, ...]) -> None:
        """Rolls a share back by putting a writable clone of the snapshot in its place: seconds,
        no data copied, no room needed. The entries named in keep stay as they are now. Raises
        when it can't, with the share left as it was."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        new, old = f"{live_root}.rollback-{stamp}", f"{live_root}.before-rollback-{stamp}"
        code, _, err = self._run_cmd(["btrfs", "subvolume", "snapshot", snap_path, new])
        if code:
            raise RuntimeError(f"The snapshot could not be cloned ({err}); nothing was changed.")
        try:
            for name in keep:
                self._carry_over(os.path.join(live_root, name), os.path.join(new, name))
            os.rename(live_root, old)
            try:
                os.rename(new, live_root)
            except OSError:
                os.rename(old, live_root)
                raise
        except (OSError, RuntimeError):
            self._run_cmd(["btrfs", "subvolume", "delete", new])
            raise
        code, _, err = self._run_cmd(["btrfs", "subvolume", "delete", old])
        if code:  # the share is rolled back; only the old copy is left over
            logger.warning("[PAL] %s could not be removed: %s", old, err)

    def can_convert(self, path: str) -> bool:
        """Whether a share that is a plain folder can become a btrfs subvolume or, on a ZFS pool, a
        dataset of its own, so its snapshots work (NREL-5)."""
        from backend.hardware.pal.base import storage_tools

        if not os.path.isdir(path) or os.path.ismount(path):
            return False
        fs = fs_of(path)
        if fs == "btrfs":
            return not is_subvolume(path) and storage_tools()["btrfs"]
        if fs == "zfs":
            parent = os.path.dirname(path.rstrip("/")) or "/"
            return storage_tools()["zfs"] and not zfs_dataset_at(path) and bool(zfs_dataset_at(parent))
        return False

    def _catch_up(self, old: str, path: str) -> None:
        """After the swap: what changed in the old folder while it was copied (a write that came in
        before the share was held, or between the hold and the rename) is copied into the share,
        never over a newer file. The old folder stays either way."""
        _carry_changes(self._run_cmd, old, old, path)

    def convert_to_subvolume(self, path: str, before_swap: Callable[[], None] | None = None) -> str:
        """Makes a folder share a subvolume with the same name and files: a new subvolume gets a
        copy that shares their blocks, then the two swap names (before_swap runs just before, once
        the copy is made: the caller lifts its read-only hold there). Returns the old folder, which
        the caller keeps; on failure the share is left as it was. On ZFS it becomes a dataset."""
        if fs_of(path) == "zfs":
            return self._convert_to_dataset(path, before_swap)
        # The new subvolume and the old folder stand beside the share, in a folder the web process may
        # write in (a pool's top), under names it can guess. So the parent is held open, the copy is
        # made into the new subvolume held open (never by its name: a link put there would have had
        # root copy the share's files into a system folder), and the names are swapped only while
        # each still is the folder that was made (OS10-DOOR-10).
        parent, name = os.path.split(path.rstrip("/"))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        new_name, old_name = f"{name}.subvolume-{stamp}", f"{name}.before-subvolume-{stamp}"
        new, old = os.path.join(parent, new_name), os.path.join(parent, old_name)
        pfd = _open_nofollow(parent or "/")
        try:
            at = held_path(pfd, parent)
            code, _, err = self._run_cmd(["btrfs", "subvolume", "create", f"{at}/{new_name}"])
            if code:
                raise RuntimeError(f"The subvolume could not be made ({err}); nothing was changed.")
            try:
                nfd = os.open(new_name, _DIR_NOFOLLOW, dir_fd=pfd)
            except OSError:  # replaced at once: whatever is there now is not deleted
                logger.warning("[PAL] %s was replaced as it was made; it is left as it is", new)
                raise
            try:
                return _fill_and_swap(self._run_cmd, (pfd, parent), name, (new_name, old_name), nfd, before_swap)
            finally:
                os.close(nfd)
        finally:
            os.close(pfd)

    def _convert_to_dataset(self, path: str, before_swap: Callable[[], None] | None = None) -> str:
        """A folder share on a ZFS pool becomes a dataset with the same name and files: a dataset
        beside it gets a copy (ZFS can't share blocks across datasets, so there must be room), the
        folder steps aside and the dataset is renamed into its place. Returns the old folder."""
        parent = os.path.dirname(path.rstrip("/")) or "/"
        name = os.path.basename(path.rstrip("/"))
        parent_ds = zfs_dataset_at(parent)
        if not parent_ds:
            raise RuntimeError("The folder above this share isn't a ZFS dataset; nothing was changed.")
        need = _tree_bytes(path)
        free = shutil.disk_usage(parent).free
        if need > free:
            raise RuntimeError(
                f"Not enough free space: the files take {need / 1e9:.1f} GB and {free / 1e9:.1f} GB is free; nothing was changed."
            )
        stamp = time.strftime("%Y%m%d-%H%M%S")
        tmp_ds = f"{parent_ds}/{name}.dataset-{stamp}"
        tmp_path = os.path.join(parent, f"{name}.dataset-{stamp}")
        code, _, err = self._run_cmd(["zfs", "create", tmp_ds])
        if code or not os.path.isdir(tmp_path):
            raise RuntimeError(f"The dataset could not be made ({err}); nothing was changed.")
        # mounted exactly at its folder (a link put at that name before the mount would have laid it
        # over the folder the link named), then copied into it held open, never by its name
        if zfs_mounts().get(tmp_ds) != tmp_path:
            self._run_cmd(["zfs", "destroy", "-r", tmp_ds])
            raise RuntimeError("The dataset was not opened where it was made; nothing was changed.")
        try:
            tfd = _open_nofollow(tmp_path)
            sfd = _open_nofollow(path)
        except OSError:
            self._run_cmd(["zfs", "destroy", "-r", tmp_ds])
            raise
        try:
            src, dst = held_path(sfd, path), held_path(tfd, tmp_path)
            code, _, err = self._run_cmd(["cp", "-a", os.path.join(src, "."), dst])
        finally:
            os.close(sfd)
            os.close(tfd)
        if code:
            self._run_cmd(["zfs", "destroy", "-r", tmp_ds])
            raise RuntimeError(f"The files could not be copied over ({err}); nothing was changed.")
        old = os.path.join(parent, f"{name}.before-dataset-{stamp}")
        try:
            if before_swap is not None:
                before_swap()
            os.rename(path, old)
        except (OSError, RuntimeError):
            self._run_cmd(["zfs", "destroy", "-r", tmp_ds])
            raise
        code, _, err = self._run_cmd(["zfs", "rename", tmp_ds, f"{parent_ds}/{name}"])
        if code:
            os.rename(old, path)
            self._run_cmd(["zfs", "destroy", "-r", tmp_ds])
            raise RuntimeError(f"The dataset could not take the share's place ({err}); nothing was changed.")
        self._catch_up(old, path)
        return old

    def _make_share_dir(self, full_path: str) -> str:
        """The share's folder (NREL-5). On btrfs it is a subvolume and on ZFS a dataset, so the
        default snapshots and quotas work on it; elsewhere, or if that fails, a plain folder.
        Returns which it made. Its parent is held open from the top without following a link
        (OS9-DOOR-29): a plain folder is made in that very folder, and whatever was made must be
        the folder found there by name, or nothing more is done with it."""
        parent = os.path.dirname(full_path.rstrip("/")) or "/"
        pfd = _open_nofollow(parent, create=True)  # OSError: a link on the way
        try:
            made = _make_share_dir_in(self, full_path, parent, pfd)
            _still_in(pfd, full_path)
        finally:
            os.close(pfd)
        return made

    def get_platform_type(self) -> PlatformType:
        return PlatformType.GENERIC_LINUX

    def get_capabilities(self) -> PlatformCapabilities:
        from backend.hardware.pal.base import storage_tools

        can_serve = _nfs_can_serve

        tools = storage_tools()
        has_cow = tools["btrfs"] or tools["zfs"]
        # NREL-5: btrfs subvolume or ZFS dataset snapshots, so the pool must be one of those
        pool_fs = fs_of(self._pool_path)
        snapshots = (tools["btrfs"] and pool_fs == "btrfs") or (tools["zfs"] and pool_fs == "zfs")
        # pools inside the main storage folder (a machine set up for Kiboto) have snapshots of their own
        snapshots = snapshots or any(tools.get(r.get("fs_type") or "") for r in pool_registry.load())
        missing = [n for n in ("btrfs", "zfs", "mdadm") if not tools[n]]
        return PlatformCapabilities(
            platform=PlatformType.GENERIC_LINUX,
            is_observer_mode=False,
            can_create_pools=True,
            can_destroy_pools=True,
            can_manage_shares=True,
            # REL-4: offer only what the tools in this image can do
            can_trigger_scrub=has_cow or tools["mdadm"],
            can_snapshot=snapshots,
            storage_tools=tools,
            nfs_served=can_serve(),
            supported_filesystems=[f for f in ("btrfs", "ext4", "zfs") if f == "ext4" or tools[f]],
            description="Active Provisioner Mode: Bare-metal Linux host detected. Pool and share management enabled."
            + (f" Not available here: {', '.join(missing)} tools are missing." if missing else ""),
        )

    def _run_cmd(self, cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
        """Runs a system command with error capture."""
        try:
            res = subprocess.run(cmd, input=feed, capture_output=True, text=True, timeout=60)
            return res.returncode, res.stdout.strip(), res.stderr.strip()
        except FileNotFoundError:
            return 127, "", f"Command not found: {cmd[0]}"
        except subprocess.TimeoutExpired:
            return 124, "", "Command timed out"
        except Exception:
            logger.warning("[PAL] %s could not be run", cmd[0], exc_info=True)
            return 1, "", f"{cmd[0]} could not be run. The server log says why."

    def _resolve_disk_path(self, disk: str) -> str:
        """
        Resolves relative or bare disk names to canonical block device path,
        strictly preferring persistent /dev/disk/by-id/ identifiers to prevent
        device node shuffling from corrupting external USB/TB and SATA pools.
        """
        d = disk.strip()
        # If already specified as a by-id or by-path canonical path
        if "/disk/by-" in d:
            if os.path.exists(d):
                return d
            host_p = os.path.join(pal_base.HOST_DEV, d.lstrip("/"))
            if os.path.exists(host_p):
                return host_p
            return d

        # Determine target dev name (e.g. "sda", "nvme1n1")
        base_name = os.path.basename(d)

        # Search for canonical persistent /dev/disk/by-id/ symlink
        for by_id_dir in ["/dev/disk/by-id", os.path.join(pal_base.HOST_DEV, "disk/by-id")]:
            if os.path.isdir(by_id_dir):
                try:
                    candidates = []
                    for entry in os.listdir(by_id_dir):
                        # Skip partition links
                        if re.search(r"-part\d+$", entry):
                            continue
                        link_path = os.path.join(by_id_dir, entry)
                        try:
                            target = os.path.realpath(link_path)
                            if os.path.basename(target) == base_name:
                                candidates.append(link_path)
                        except OSError:
                            continue

                    if candidates:
                        # Rank candidates: wwn- > ata- / nvme- > usb- > scsi-
                        def _rank(p: str) -> int:
                            name = os.path.basename(p)
                            if name.startswith("wwn-"):
                                return 0
                            if name.startswith("ata-") or name.startswith("nvme-"):
                                return 1
                            if name.startswith("usb-"):
                                return 2
                            if name.startswith("scsi-"):
                                return 3
                            return 4

                        candidates.sort(key=_rank)
                        return candidates[0]
                except Exception as e:
                    logger.debug(f"[PAL] by-id resolution error for {disk}: {e}")

        # Fallback to standard block device node
        if d.startswith("/"):
            if os.path.exists(d):
                return d
            host_disk = os.path.join(pal_base.HOST_DEV, d.lstrip("/"))
            if os.path.exists(host_disk):
                return host_disk
            return d

        for base in [pal_base.HOST_DEV, "/dev"]:
            cand = os.path.join(base, d)
            if os.path.exists(cand):
                return cand
        return f"/dev/{d}"

    _busy_cache_ts: float = 0.0
    _busy_cache_val: bool = False

    def is_storage_busy(self) -> bool:
        """Checks if a scrub or balance is actively running across Btrfs or OpenZFS pools (10s TTL cache)."""
        if test_mode():
            return self._check_is_storage_busy_uncached()
        now = time.time()
        if now - getattr(self, "_busy_cache_ts", 0.0) < 10.0:
            return getattr(self, "_busy_cache_val", False)

        val = self._check_is_storage_busy_uncached()
        self._busy_cache_ts = now
        self._busy_cache_val = val
        return val

    def _check_is_storage_busy_uncached(self) -> bool:
        from backend import runtime

        # btrfs answers these for root only: without root (Kiboto OS) they failed once a minute, two
        # programs started for nothing; the kernel's own word (btrfs_busy) is read instead
        if not runtime.without_root():
            # Check Btrfs scrub (e.g. "scrub status for ...: running" vs "no scrub running")
            code, out, _ = self._run_cmd(["btrfs", "scrub", "status", self._pool_path])
            out_l = out.lower()
            if code == 0 and ("running" in out_l and "no scrub" not in out_l and "not running" not in out_l):
                return True
            # Check Btrfs balance (e.g. "Balance on ... is running" vs "No balance found on ...")
            code, out, _ = self._run_cmd(["btrfs", "balance", "status", self._pool_path])
            out_l = out.lower()
            if code == 0 and ("is running" in out_l or "balance running" in out_l):
                return True
        if btrfs_busy():
            return True
        # Check OpenZFS scrub/resilver
        code, out, _ = self._run_cmd(["zpool", "status"])
        out_l = out.lower()
        return bool(code == 0 and ("scrub in progress" in out_l or "resilver in progress" in out_l))

    def resolve_pool(self, pool_id: str) -> StoragePool:
        """The pool an id names, with its kind and its real folder (SET-06, engine rule 1). Scrub,
        eject, rename, remove and the monthly check all ask here. Each of them used to work the
        path out for itself, as "<pool folder>/<id>"; ids are device names, so for a btrfs,
        ext4, XFS or md pool that folder does not exist, and every scrub ran on the main pool.
        An id may carry "zfs:" in front (older callers); "default" is the main pool."""
        wanted = str(pool_id or "").strip()
        if wanted.startswith(("zfs:", "zpool:")):
            wanted = wanted.split(":", 1)[1]
        if wanted in ("", "default"):
            wanted = "default_pool"
        pools = self.list_pools()
        found = next((p for p in pools if p.id == wanted), None) or next((p for p in pools if p.name == wanted), None)
        if found is None and wanted == "default_pool":
            # the main pool is always there, also where the list shows it under another id
            at_main = next((p for p in pools if p.mountpoint == self._pool_path), None)
            found = at_main or StoragePool(
                id="default_pool",
                name="Primary Storage Pool",
                pool_type="single",
                fs_type=self._fs_type_at(self._pool_path),
                mountpoint=self._pool_path,
            )
        if found is None:
            raise LookupError(f"There is no pool “{pool_id}” on this system.")
        return _as_mounted(found, self._run_cmd)

    def _fs_type_at(self, path: str) -> str:
        """The file system a folder is on, from the mount table; "unknown" when it does not say."""
        best, fs_type = "", "unknown"
        for m in self._parse_mounts():
            target = str(m.get("target") or m.get("mountpoint") or "")
            if target and (path == target or path.startswith(target.rstrip("/") + "/")) and len(target) > len(best):
                best, fs_type = target, str(m.get("fstype") or m.get("fs_type") or "unknown")
        return fs_type

    def trigger_scrub(self, pool_id: str, action: str = "start") -> dict[str, Any]:
        """Starts, stops or reads the check of the pool that is named: `zpool scrub` for ZFS,
        `btrfs scrub` on the pool's own folder for btrfs. Other file systems have no check of
        their own; the answer says so and nothing is started. Through the host door where it
        runs (ADR 0006)."""
        return _through_door("storage.scrub", self._trigger_scrub_here, pool_id=pool_id, action=str(action))

    def _trigger_scrub_here(self, pool_id: str, action: str = "start") -> dict[str, Any]:
        self._busy_cache_ts = 0.0
        pool = self.resolve_pool(pool_id)
        if pool.status == "MISSING":
            raise RuntimeError(f"{pool.name} was not found: its drives are not connected, or it could not be opened.")
        acts = ("start", "cancel", "pause", "resume")
        base = {"pool_id": pool.id, "pool": pool.name, "action": action if action in acts else "status"}
        if pool.fs_type == "zfs":
            # pause and resume (Jobs, jobscv-b): ZFS keeps the scrub's place; `zpool scrub` goes on from it
            cmd = {
                "start": ["zpool", "scrub", pool.id],
                "cancel": ["zpool", "scrub", "-s", pool.id],
                "pause": ["zpool", "scrub", "-p", pool.id],
                "resume": ["zpool", "scrub", pool.id],
            }.get(action)
            if cmd is None:
                _code, out, err = self._run_cmd(["zpool", "status", pool.id])
                state = "active" if "scrub in progress" in out.lower() else "idle"
                return {**base, "platform": "zfs", "status": state, "raw": out or err}
            return self._scrub_answer({**base, "platform": "zfs"}, pool, action, *self._run_cmd(cmd))
        if pool.fs_type != "btrfs" or not pool.mountpoint:
            return {
                **base,
                "platform": "generic_linux",
                "status": "unsupported",
                "message": f"{pool.name} is {pool.fs_type}, which has no check of its own. Nothing was started.",
            }
        target = pool.mountpoint
        if action in acts:
            # btrfs pauses by cancelling, which keeps the place, and `btrfs scrub resume` goes on from it
            verb = {"pause": "cancel"}.get(action, action)
            answer = self._run_cmd(["btrfs", "scrub", verb, target])
            return self._scrub_answer({**base, "platform": "generic_linux"}, pool, action, *answer)
        _code, out, err = self._run_cmd(["btrfs", "scrub", "status", "-d", target])
        idle = "no scrub running" in out.lower() or "not running" in out.lower()
        return {**base, "platform": "generic_linux", "status": "idle" if idle else "active", "raw": out or err}

    @staticmethod
    def _scrub_answer(base: dict[str, Any], pool: StoragePool, action: str, code: int, out: str, err: str) -> dict:
        """What a start or a stop answers. The message names the pool only when it worked: it said
        "Scrub initiated on ..." also when the command had failed."""
        ok = code == 0
        done = {"start": "started", "pause": "paused", "resume": "resumed"}.get(action, "cancelled")
        said = f"The check of {pool.name} was {done}." if ok else f"The check of {pool.name} could not be {done}."
        return {**base, "status": done if ok else "error", "output": out or err, "message": said}

    def _main_pool_facts(self) -> tuple[str, str]:
        """The main pool's file system and its level, as measured: (fs_type, profile).

        It was always called btrfs, and its level was guessed as "raid1" whenever the NAS had two
        drives and btrfs gave no answer, which the page then showed as "parity protected". When
        `btrfs filesystem df` failed, `btrfs filesystem show` was run on the folder: that looks at
        every drive, and the statistics collector did it every 30 seconds (SET-09).

        btrfs is asked about the folder itself (one call that touches no drive). Where it answers,
        the pool is btrfs with the level it names. Where it does not, the file system is the one
        the mount table gives for exactly this folder, else "unknown": the folder may be mapped
        into the container from another place, so a parent's file system proves nothing."""
        code, out, _ = self._run_cmd(["btrfs", "filesystem", "df", self._pool_path])
        if code == 0 and out.strip():
            for line in out.strip().splitlines():
                match = re.search(r"^Data,\s*([A-Za-z0-9_]+):", line)
                if match:
                    return "btrfs", match.group(1).lower()
            return "btrfs", ""
        for m in self._parse_mounts():
            if str(m.get("target") or m.get("mountpoint") or "").rstrip("/") == self._pool_path.rstrip("/"):
                return str(m.get("fstype") or m.get("fs_type") or "unknown"), ""
        return "unknown", ""

    def _recorded_pool(
        self, row: dict[str, Any], hal_disks: dict[str, PoolMember], there: bool | None = None
    ) -> StoragePool:
        """One pool from its record: its real size and state when it is there, else MISSING."""
        if there is None:
            there = pool_registry.is_there(row, self._run_cmd)
        members: list[PoolMember] = []
        for path in row.get("members") or []:
            dev = os.path.basename(os.path.realpath(path)) if os.path.exists(path) else ""
            known = hal_disks.get(_whole_disk(dev)) if dev else None
            if known:
                members.append(known)
            else:
                members.append(
                    PoolMember(
                        name=os.path.basename(path),
                        device=dev,
                        id=os.path.basename(path),
                        status="OK" if dev else "MISSING",
                    )
                )
        profile = row.get("profile") or "single"
        fs = row["fs_type"]
        protected = profile in ("raid1", "raid10", "mirror", "raidz1", "raidz2", "raidz3")
        kind = (
            ("zfs_raid" if profile.startswith("raidz") else "zfs_mirror" if profile == "mirror" else "zfs_single")
            if fs == "zfs"
            else ("btrfs_raid" if fs == "btrfs" and profile != "single" else "single")
        )
        pool = StoragePool(
            id=row["name"],
            name=row["name"],
            pool_type=kind,
            fs_type=fs,
            fs_profile=profile,
            status="MISSING",
            mountpoint=row["mountpoint"],
            members=members,
            parity_protected=protected and not row.get("pending_change"),
        )
        if row.get("luks"):  # btrfs or ext4 on LUKS (B16): locked until its drives are opened
            from backend.hardware.pal import pool_encryption

            pool.encrypted, pool.locked = True, not there
            keys = pool_encryption.key_status(row["name"])
            pool.auto_unlock, pool.key_rotation_until = bool(keys.get("auto_unlock")), _rotation_until(keys)
            if not there and members and all(m.status != "MISSING" for m in members):
                pool.status = "ONLINE"  # its drives are all here: it waits for its key, as a locked ZFS pool
        if not there:
            return pool
        try:
            u = shutil.disk_usage(row["mountpoint"])
            pool.total_bytes, pool.used_bytes, pool.free_bytes = u.total, u.used, u.free
            pool.used_pct = round(u.used / u.total * 100, 1) if u.total else 0.0
        except OSError:
            ignored("backend.hardware.pal_storage.GenericLinuxStorageAdapter._recorded_pool")
        gone = any(m.status == "MISSING" for m in members)
        if fs == "btrfs" and not gone:  # a pool mounted without one of its drives says so itself
            kernel = btrfs_sysfs(str(row.get("uuid") or ""))
            if kernel is not None:
                present, gone = kernel
                if gone:  # which one: a drive of the record that is not among the pool's own now
                    pool.members = members = [
                        m
                        if (m.device and _whole_disk(m.device) in present)
                        else m.model_copy(update={"status": "MISSING"})
                        for m in members
                    ]
            else:
                _code, shown, _err = self._run_cmd(["btrfs", "filesystem", "show", row["mountpoint"]])
                gone = "missing" in shown.lower()
                if gone:  # which one: a drive of the record that btrfs no longer lists
                    pool.members = members = btrfs_missing_members(members, shown)
        pool.status = "DEGRADED" if gone or row.get("pending_change") else "HEALTHY"
        if fs == "btrfs" and pool.status == "HEALTHY" and pool.free_bytes:
            btrfs_room(pool, str(row.get("uuid") or ""))
        opts = [o.strip() for o in str(row.get("options") or "").split(",") if o.strip()]
        pool.read_only = "ro" in opts
        if not pool.read_only:
            try:
                if os.path.ismount(row["mountpoint"]) and (
                    os.statvfs(row["mountpoint"]).f_flag & getattr(os, "ST_RDONLY", 1)
                ):
                    pool.read_only = True
            except OSError:
                ignored("backend.hardware.pal.generic_linux.GenericLinuxStorageAdapter._recorded_pool.statvfs")
        pool.compression = pool_compression(fs, row["mountpoint"])
        return pool

    def _main_pool_members(self, hal_disks: dict[str, PoolMember]) -> list[PoolMember]:
        """The drives under the main folder's own file system. Every drive of the machine used to be
        listed there, also the drives of other pools and drives that are in no pool at all."""
        code, out, _ = self._run_cmd(["findmnt", "-rno", "SOURCE,FSTYPE", "--target", self._pool_path])
        found = out.split()
        if code != 0 or not found:
            return []
        devices: list[str] = []
        if len(found) > 1 and found[1] == "btrfs":  # a btrfs file system names all its drives itself
            _c, shown, _e = self._run_cmd(["btrfs", "filesystem", "show", self._pool_path])
            devices = re.findall(r"\spath\s+(\S+)", shown)
        if not devices and found[0].startswith("/dev/"):
            devices = [found[0].split("[")[0]]  # "/dev/sda1[/subvol]" names a subvolume after the device
        names = sorted({_whole_disk(os.path.basename(os.path.realpath(d))) for d in devices})
        return [hal_disks[n] for n in names if n in hal_disks]

    def _zfs_pools(self) -> list[StoragePool]:
        """Every imported ZFS pool, as zpool reports it."""
        pools: list[StoragePool] = []
        code, zout, _ = self._run_cmd(["zpool", "list", "-Hp", "-o", "name,size,alloc,free,health"])
        if code == 0 and zout.strip():
            for line in zout.strip().splitlines():
                parts = line.split("\t")
                if len(parts) >= 5:
                    zp_name = parts[0].strip()
                    zp_size, zp_alloc, zp_free, zp_health = (
                        parts[1].strip(),
                        parts[2].strip(),
                        parts[3].strip(),
                        parts[4].strip(),
                    )
                    try:
                        z_total = int(zp_size) if zp_size.isdigit() else 0
                        z_used = int(zp_alloc) if zp_alloc.isdigit() else 0
                        z_free = int(zp_free) if zp_free.isdigit() else 0
                        z_pct = round(z_used / z_total * 100, 1) if z_total > 0 else 0.0
                    except Exception:
                        z_total, z_used, z_free, z_pct = 0, 0, 0, 0.0

                    # zpool counts the drives whole, parity included: a raidz1 of three 8 GB drives is
                    # "24 GB" there. What can be stored is what the pool's own dataset has used and free.
                    u_code, u_out, _ = self._run_cmd(["zfs", "list", "-Hp", "-o", "used,avail", zp_name])
                    usable = u_out.split()
                    if u_code == 0 and len(usable) == 2 and all(x.isdigit() for x in usable):
                        z_used, z_free = int(usable[0]), int(usable[1])
                        z_total = z_used + z_free
                        z_pct = round(z_used / z_total * 100, 1) if z_total > 0 else 0.0

                    from backend.hardware.pal import pool_encryption

                    _, zmnt, _ = self._run_cmd(
                        ["zfs", "get", "-Hp", "-o", "value", "mountpoint,encryption,keystatus", zp_name]
                    )
                    z_mount, z_encrypted, z_locked = pool_encryption.parse_zfs_props(zmnt, f"/{zp_name}")
                    z_keys = pool_encryption.key_status(zp_name) if z_encrypted else {}
                    z_auto_unlock = bool(z_keys.get("auto_unlock"))

                    _, zstat, _ = self._run_cmd(["zpool", "status", zp_name])
                    z_profile = "single"
                    zstat_l = zstat.lower()
                    if "raidz3" in zstat_l:
                        z_profile = "raidz3"
                    elif "raidz2" in zstat_l:
                        z_profile = "raidz2"
                    elif "raidz1" in zstat_l:
                        z_profile = "raidz1"
                    elif "mirror" in zstat_l:
                        z_profile = "mirror"

                    z_members = self._parse_zpool_members(zp_name)
                    _, z_ro, _ = self._run_cmd(["zpool", "get", "-H", "-o", "value", "readonly", zp_name])

                    pools.append(
                        StoragePool(
                            id=zp_name,
                            name=zp_name,
                            pool_type="zfs_raid"
                            if z_profile in ("raidz1", "raidz2", "raidz3")
                            else ("zfs_mirror" if z_profile == "mirror" else "zfs_single"),
                            fs_type="zfs",
                            fs_profile=z_profile,
                            status="HEALTHY" if zp_health == "ONLINE" else zp_health,
                            mountpoint=z_mount,
                            total_bytes=z_total,
                            used_bytes=z_used,
                            free_bytes=z_free,
                            used_pct=z_pct,
                            members=z_members,
                            parity_protected=z_profile in ("raidz1", "raidz2", "raidz3", "mirror"),
                            autotrim=True,
                            compression=pool_compression("zfs", z_mount, zp_name),
                            read_only=z_ro.strip() == "on",
                            encrypted=z_encrypted,
                            locked=z_locked,
                            auto_unlock=z_auto_unlock,
                            key_rotation_until=_rotation_until(z_keys),
                        )
                    )
        return pools

    def list_pools(self) -> list[StoragePool]:
        pools: list[StoragePool] = []
        is_overlay = self._is_os_overlay_or_emmc(self._pool_path)
        hal_disks = {d.name: d for d in self._discover_hal_disks()}
        mounts = self._parse_mounts()
        claimed_mount_paths: set[str] = set()
        claimed_devices: set[str] = set()  # the block devices a listed pool stands on

        pools.extend(_discover_md_pools(self, hal_disks, mounts, claimed_mount_paths, claimed_devices))

        recorded = [r for r in pool_registry.load() if not r.get("ejected")]
        for row in recorded:
            if row["fs_type"] != "zfs":
                pools.append(self._recorded_pool(row, hal_disks))
                claimed_mount_paths.add(row["mountpoint"])

        pools.extend(_discover_block_mount_pools(self, hal_disks, mounts, pools, claimed_mount_paths, claimed_devices))
        pools.extend(self._zfs_pools())

        for row in recorded:
            if row["fs_type"] == "zfs" and not any(p.id == row["name"] for p in pools):
                pools.append(self._recorded_pool(row, hal_disks, there=False))

        _append_default_or_boot_pool(self, hal_disks, mounts, pools, claimed_devices, is_overlay)
        return pools

    def _share_figures(self, path: str) -> dict:
        """Used, free and total for a share card: the folder's own where the filesystem keeps it
        (usage_is_own), else the pool's, which the card shows as free space only (SET-14, B35)."""
        try:
            u = shutil.disk_usage(path if os.path.exists(path) else self._pool_path)
            tot, usd, fre = u.total, u.used, u.free
        except OSError:
            tot, usd, fre = 0, 0, 0
        own = own_usage(path, self._run_cmd) if os.path.isdir(path) else None
        if own:
            usd, limit = own
            fre = max(0, limit - usd) if limit else fre
            tot = usd + fre
        pct = round(usd / tot * 100, 1) if tot > 0 else 0.0
        return {"used_bytes": usd, "free_bytes": fre, "total_bytes": tot, "used_pct": pct, "usage_is_own": bool(own)}

    @staticmethod
    def _mark_away(shares: list[NetworkShare]) -> list[NetworkShare]:
        """A folder on a pool that is away says so: it shows empty, not lost."""
        from backend.hardware.pal import system_disk

        rows = pool_registry.load()
        managed = system_disk.applies()
        for share in shares:
            share.pool_away = pool_registry.away_pool_of(share.mountpoint, rows) if rows else ""
            share.on_system_disk = managed and system_disk.on_it(share.mountpoint, rows)
        return shares

    def list_shares(self) -> list[NetworkShare]:
        shares_map: dict[str, NetworkShare] = {}
        # 1. Inspect Samba Engine shares
        try:
            engine = _samba_engine()
            samba_shares = engine.list_shares()
            for s in samba_shares:
                mount_p = s.path
                fig = self._share_figures(mount_p)

                shares_map[s.name] = NetworkShare(
                    name=s.name,
                    comment=s.comment or "Kiboto Managed Share",
                    security="public" if s.guest_ok else "private",
                    export_smb=True,
                    export_nfs=False,
                    export_webdav=True,
                    cache_mode="none",
                    mountpoint=mount_p,
                    **fig,
                )
        except Exception as e:
            logger.debug("[PAL] SambaEngine shares query fallback: %s", e)

        # 2. Inspect NFS Engine exports
        try:
            nfs_engine = _nfs_engine()
            for n in nfs_engine.list_exports():
                if n.name in shares_map:
                    shares_map[n.name].export_nfs = True
                else:
                    mount_p = n.path
                    fig = self._share_figures(mount_p)

                    shares_map[n.name] = NetworkShare(
                        name=n.name,
                        comment=n.comment or "Kiboto Managed NFS Export",
                        security="public" if n.clients == "*" else "private",
                        export_smb=False,
                        export_nfs=True,
                        export_webdav=False,
                        cache_mode="none",
                        mountpoint=mount_p,
                        **fig,
                    )
        except Exception as e:
            logger.debug("[PAL] NfsEngine exports query fallback: %s", e)

        if shares_map:
            return self._mark_away(list(shares_map.values()))

        # 3. Filesystem directory fallback
        if os.path.isdir(self._pool_path):
            try:
                for entry in sorted(os.listdir(self._pool_path)):
                    sub_p = os.path.join(self._pool_path, entry)
                    if os.path.isdir(sub_p) and not entry.startswith((".", "@")):
                        fig = self._share_figures(sub_p)
                        shares_map[entry] = NetworkShare(
                            name=entry,
                            comment="Managed Linux Share",
                            security="public",
                            export_smb=True,
                            export_nfs=False,
                            export_webdav=True,
                            cache_mode="none",
                            mountpoint=sub_p,
                            **fig,
                        )
            except Exception as e:
                logger.debug(f"[PAL] Error listing generic shares: {e}")
        return list(shares_map.values())

    def _must_luks(self, cmd: list[str], what: str, name: str, luks: list[str]) -> str:
        """_must, closing the pool's freshly made LUKS containers when the step fails (else a retry
        finds the drives in use until the next restart)."""
        try:
            return self._must(cmd, what)
        except RuntimeError:
            if luks:
                from backend.hardware.pal import pool_luks

                pool_luks.close_all({"name": name, "luks": luks}, self._run_cmd)
            raise

    def _must(self, cmd: list[str], what: str, feed: str | None = None) -> str:
        """Runs a step of pool creation; a failure stops it with the tool's own message."""
        code, out, err = self._run_cmd(cmd) if feed is None else self._run_cmd(cmd, feed=feed)
        if code != 0:
            raise RuntimeError(f"{what} failed ({code}): {(err or out or 'no output')[:300]}")
        return out

    def create_pool(
        self,
        name: str,
        fs_type: str,
        profile: str,
        disks: list[str],
        mountpoint: str,
        encrypt: bool = False,
        auto_unlock: bool = True,
    ) -> dict[str, Any]:
        """Creates a multi-device Btrfs, OpenZFS, ext4, or XFS storage pool.
        Through the host door where it runs (ADR 0006)."""
        return _through_door(
            "storage.create_pool",
            self._create_pool_here,
            name=name,
            fs_type=fs_type,
            profile=profile,
            disks=list(disks),
            mountpoint=mountpoint or "",
            encrypt=bool(encrypt),
            auto_unlock=bool(auto_unlock),
        )

    def _create_pool_here(
        self,
        name: str,
        fs_type: str,
        profile: str,
        disks: list[str],
        mountpoint: str,
        encrypt: bool = False,
        auto_unlock: bool = True,
    ) -> dict[str, Any]:
        """create_pool's own work, in this process."""
        if not disks:
            raise ValueError("At least one disk must be specified to create a storage pool")

        resolved_disks = [self._resolve_disk_path(d) for d in disks]
        profile_lower = profile.lower()
        fs_lower = fs_type.lower()
        if fs_lower not in POOL_KINDS:  # also keeps an unknown kind from answering "provisioned" with nothing made
            raise ValueError(f"Kiboto makes {', '.join(POOL_KINDS)} pools, not {fs_type}.")

        profile_lower = pool_rules.pool_layout(fs_lower, profile_lower, len(resolved_disks))

        target_mount = mountpoint.strip() or os.path.join(self._pool_path, name)
        try:
            os.makedirs(target_mount, exist_ok=True)
        except OSError as e:
            logger.warning(f"[PAL] Could not pre-create target mount dir {target_mount}: {e}")
        if fs_lower == "zfs":  # ZFS mounts over its folder: unwritable whenever the pool is not there
            pool_registry.protect_zfs_folder(target_mount, self._run_cmd, self._pool_path)
        else:
            pool_registry.protect(target_mount, self._run_cmd)

        recovery_key = ""
        sealed_to = ""
        luks: list[str] = []
        if encrypt and fs_lower != "zfs":
            # btrfs and ext4 go on LUKS2 containers keyed by the same kind of recovery key (B16)
            from backend import machine_key
            from backend.hardware.pal import pool_luks

            recovery_key = machine_key.new_recovery_key()
            resolved_disks_raw = list(resolved_disks)
            resolved_disks, luks = pool_luks.format_drives(name, resolved_disks_raw, recovery_key, self._run_cmd)
        else:
            resolved_disks_raw = list(resolved_disks)
        if fs_lower == "zfs":
            # ashift=12 (4Kn/512e modern sector alignment), zstd compression, posixacl, xattr=sa
            vdev_type = "" if profile_lower == "single" else profile_lower
            vdev_args = [vdev_type] + resolved_disks if vdev_type else resolved_disks
            enc_args: list[str] = []
            feed: str | None = None
            if encrypt:
                from backend import machine_key
                from backend.hardware.pal import pool_encryption

                recovery_key = machine_key.new_recovery_key()
                enc_args = pool_encryption.create_args()
                feed = f"{recovery_key}\n{recovery_key}\n"
            cmd = [
                "zpool",
                "create",
                "-f",
                "-o",
                "ashift=12",
                *zfs_compat_args(),
                "-O",
                "compression=zstd",
                "-O",
                "acltype=posixacl",
                "-O",
                "xattr=sa",
                "-O",
                "atime=off",
                # Debian's own cron scrubs every pool monthly unless told not to: scrubs run when
                # chosen on the Protection page (B5)
                "-O",
                f"{pool_registry.DEBIAN_SCRUB}=disable",
                *(a for k, v in pool_registry.ZFS_SAFE.items() for a in ("-O", f"{k}={v}")),  # DOOR-19
                *enc_args,
                "-m",
                target_mount,
                name,
            ] + vdev_args
            self._must(cmd, "zpool create", feed=feed)

        elif fs_lower == "btrfs":
            cmd = ["mkfs.btrfs", "-f", "-L", name, "-m", profile_lower, "-d", profile_lower] + resolved_disks
            self._must_luks(cmd, "mkfs.btrfs", name, luks)

            # Mount with modern zstd compression and fast noatime
            mount_cmd = [
                "mount",
                "-o",
                pool_registry.safe_options(BTRFS_MOUNT_OPTIONS),
                "--",
                resolved_disks[0],
                target_mount,
            ]
            self._must_luks(mount_cmd, "mount", name, luks)

            # Create default subvolumes for shares and snapshots
            self._run_cmd(["btrfs", "subvolume", "create", os.path.join(target_mount, "@shares")])
            self._run_cmd(["btrfs", "subvolume", "create", os.path.join(target_mount, "@snapshots")])

        elif fs_lower == "ext4":
            self._must_luks(["mkfs.ext4", "-F", "-L", name, resolved_disks[0]], "mkfs.ext4", name, luks)
            mount_cmd = ["mount", "-o", pool_registry.safe_options(), "--", resolved_disks[0], target_mount]
            self._must_luks(mount_cmd, "mount", name, luks)

        pool_registry.record(
            name,
            fs_lower,
            profile_lower,
            pool_registry.read_uuid(fs_lower, name, resolved_disks[0], self._run_cmd),
            resolved_disks_raw,
            target_mount,
            options=BTRFS_MOUNT_OPTIONS if fs_lower == "btrfs" else "",
            luks=luks,
        )
        if encrypt and auto_unlock:
            sealed_to = _seal_after_create(name, recovery_key)
        if sealed_to:  # it unlocks by itself: the machine's recovery key opens it too (A1)
            from backend.hardware.pal import pool_keybox

            if not pool_keybox.store({"name": name, "fs_type": fs_lower, "luks": luks}, recovery_key, self._run_cmd):
                logger.warning("[Storage] %s has no key box yet: this machine's data key is not open", name)
        out: dict[str, Any] = {
            "status": "provisioned",
            "name": name,
            "fs_type": fs_lower,
            "profile": profile_lower,
            "mountpoint": target_mount,
            "disks": resolved_disks,
            "created_at": time.time(),
            "encrypted": bool(encrypt),
        }
        if encrypt:
            out["recovery_key"] = recovery_key
            out["auto_unlock"] = bool(sealed_to)
            out["sealed_to"] = sealed_to
            if auto_unlock and not sealed_to:
                out["auto_unlock_failed"] = True
        return out

    def rename_pool(self, pool_id: str, new_name: str) -> dict[str, Any]:
        """Renames a pool; its record takes the new name with it.
        Through the host door where it runs (ADR 0006). Kiboto's own record of locked snapshots
        follows the pool's new name, as root's does in the door."""
        res = _through_door("storage.rename_pool", self._rename_pool_here, pool_id=pool_id, new_name=new_name)
        if isinstance(res, dict) and res.get("status") == "renamed" and not door.inside():
            old_n = str(res.get("old_name") or res.get("pool_id") or pool_id)
            new_n = str(res.get("new_name") or res.get("name") or new_name).strip()
            with contextlib.suppress(OSError):  # the lock files beside the snapshots moved with the pool
                worm_locks.web_rename_pool(old_n, new_n, _renamed_pool_folder(self, new_n, res))
        return res

    def _rename_pool_here(self, pool_id: str, new_name: str) -> dict[str, Any]:
        """rename_pool's own work, in this process."""
        _not_for_luks(pool_id, "renamed")
        res = self._rename_pool(pool_id, new_name)
        if res.get("status") == "renamed":
            old_n = str(res.get("old_name") or res.get("pool_id") or pool_id)
            new_n = str(res.get("new_name") or res.get("name") or new_name).strip()
            pool_registry.rename(old_n, new_n)
            if door.inside():  # the locked snapshots' record follows the pool's new name and folder
                worm_locks.rename_pool(old_n, new_n, _renamed_pool_folder(self, new_n, res))
            from backend.hardware.pal import pool_encryption

            try:
                pool_encryption.move_key(old_n, new_n)
            except (RuntimeError, ValueError, OSError) as e:
                logger.warning("[PAL] Could not move saved key for renamed pool %s -> %s: %s", old_n, new_n, e)
                res["key_move_error"] = str(e)
            if res.get("fs_type") == "zfs":
                _restore_encrypted_zfs_after_rename(self._run_cmd, new_n, res)
        return res

    def _rename_pool(self, pool_id: str, new_name: str) -> dict[str, Any]:
        """Renames a storage pool (ZFS export/import, Btrfs label) and creates compatibility symlink."""
        if not new_name or not new_name.strip():
            raise ValueError("New pool name cannot be empty")
        clean_name = new_name.strip()
        if pool_id == clean_name:
            return {
                "status": "unchanged",
                "pool_id": pool_id,
                "name": clean_name,
                "message": "Pool name unchanged",
            }

        pool = self.resolve_pool(pool_id)
        pool_id = pool.id
        if pool.fs_type == "zfs":
            exp_code, _, exp_err = self._run_cmd(["zpool", "export", pool_id])
            if exp_code != 0 and exp_code != 127:
                raise RuntimeError(f"Failed to export zpool '{pool_id}': {exp_err or 'active I/O or busy'}")

            imp_code, _, imp_err = self._run_cmd(["zpool", "import", pool_id, clean_name])
            if imp_code != 0 and imp_code != 127:
                self._run_cmd(["zpool", "import", pool_id])
                raise RuntimeError(f"Failed to import zpool as '{clean_name}': {imp_err}")

            old_mnt = child_path(self._pool_path, pool_id)  # names, never paths (the API checks them too)
            new_mnt = child_path(self._pool_path, clean_name)
            try:
                if os.path.exists(old_mnt) and not os.path.islink(old_mnt):
                    try:
                        os.rmdir(old_mnt)
                    except Exception:
                        ignored("backend.hardware.pal_storage.GenericLinuxStorageAdapter.rename_pool")
                if not os.path.exists(old_mnt):
                    os.symlink(new_mnt, old_mnt)
                    logger.info("[PAL] Created compatibility symlink %s -> %s", old_mnt, new_mnt)
            except Exception as e:
                logger.warning("[PAL] Could not create compatibility symlink %s -> %s: %s", old_mnt, new_mnt, e)

            return {
                "status": "renamed",
                "old_name": pool_id,
                "new_name": clean_name,
                "fs_type": "zfs",
                "mountpoint": new_mnt,
                "compat_symlink": old_mnt,
            }

        # 2. btrfs: the label is the pool's name, set on the pool's own folder. Nothing else can be
        # renamed here, and a rename that did not happen is not reported as one.
        if pool.fs_type != "btrfs" or not pool.mountpoint:
            raise ValueError(f"{pool.name} is {pool.fs_type}: only ZFS and btrfs pools can be renamed here.")
        code, out, err = self._run_cmd(["btrfs", "filesystem", "label", pool.mountpoint, clean_name])
        if code != 0:
            raise RuntimeError(f"{pool.name} could not be renamed: {(err or out or 'the label was not set').strip()}")
        return {
            "status": "renamed",
            "old_name": pool.name,
            "new_name": clean_name,
            "fs_type": "btrfs",
            "mountpoint": pool.mountpoint,
            "compat_symlink": None,
        }

    def _no_merged_folder(self, pool: StoragePool) -> None:
        """A pool that holds one side of a merged folder is not taken away (data tiering)."""
        from backend import merged_folders

        held = merged_folders.held_on(pool.mountpoint or "")
        if held:
            raise RuntimeError(
                f"{pool.name} holds part of the merged folder {held[0]}: files of that folder are on it. "
                "It cannot be removed while that is so."
            )

    def destroy_pool(self, pool_id: str) -> dict[str, Any]:
        """Disconnects the pool that is named, at once and without export_pool's open-file check.
        Nothing on its drives changes, so the answer is "disconnected", not "destroyed". A ZFS pool
        is exported: an unmount alone leaves it imported, with its other datasets still mounted.

        Through the host door where it runs (ADR 0006)."""
        return _through_door("storage.destroy_pool", self._destroy_pool_here, pool_id=pool_id)

    def _destroy_pool_here(self, pool_id: str) -> dict[str, Any]:
        """destroy_pool's own work, in this process."""
        _not_for_luks(pool_id, "disconnected")
        pool = self.resolve_pool(pool_id)
        self._no_merged_folder(pool)
        if pool.fs_type == "zfs":
            cmd = ["zpool", "export", "-f", pool.id]
        elif not pool.mountpoint:
            raise RuntimeError(f"{pool.name} is not mounted, so there is nothing to disconnect.")
        else:
            cmd = ["umount", "-f", "--", pool.mountpoint]
        code, out, err = self._run_cmd(cmd)
        if code != 0:
            raise RuntimeError(f"{pool.name} could not be disconnected: {(err or out or 'it is in use').strip()}")
        pool_registry.set_ejected(pool.id, True)
        if pool.fs_type == "zfs":
            pool_registry.protect_zfs(pool_registry.find(pool.id), self._run_cmd, self._pool_path)
        elif pool.mountpoint:
            pool_registry.protect(pool.mountpoint, self._run_cmd)
        return {"status": "disconnected", "pool_id": pool.id, "mountpoint": pool.mountpoint}

    def scrub_result(self, pool: StoragePool) -> dict[str, Any] | None:
        """btrfs gives its last scrub only to root (Kiboto OS's web process is refused): there it is
        read through the host door. ZFS's is open to anyone."""
        from backend import runtime

        if pool.fs_type == "btrfs" and runtime.without_root():
            return _through_door("storage.scrub_result", self._scrub_result_here, pool_id=pool.id)
        return super().scrub_result(pool)

    def scrub_result_of(self, pool_id: str) -> dict[str, Any] | None:
        """scrub_result for a pool named by its id (the host door's operation)."""
        return self.scrub_result(self.resolve_pool(pool_id))

    def _scrub_result_here(self, pool_id: str) -> dict[str, Any] | None:
        return super().scrub_result(self.resolve_pool(pool_id))

    def replace_plan(self, pool_id: str) -> dict[str, Any]:
        """What "Replace a drive" offers for this pool. Through the host door where it runs: reading
        a btrfs pool's devices is root's."""
        return _through_door("storage.replace_plan", self._replace_plan_here, pool_id=pool_id)

    def _replace_plan_here(self, pool_id: str) -> dict[str, Any]:
        from backend.hardware.pal import drive_replace

        return drive_replace.for_the_page(drive_replace.plan(self.resolve_pool(pool_id), self._run_cmd))

    def replace_drive(self, pool_id: str, old: str, new: str, key: str = "") -> dict[str, Any]:
        """Starts rebuilding `old` onto the empty drive `new`. Through the host door where it runs.
        Answers {"started": True, ...} or {"started": False, "why": key, "message": ...}. `key`: an
        encrypted pool's recovery key, typed when the machine keeps none for it (B3-10)."""
        if key:
            done = _through_door(
                "storage.replace_drive_key", self._replace_drive_here, pool_id=pool_id, old=old, new=new, key=key
            )
        else:
            done = _through_door("storage.replace_drive", self._replace_drive_here, pool_id=pool_id, old=old, new=new)
        if isinstance(done, dict) and done.get("started") and not done.get("pending"):
            members_after_replace(pool_id, str(done.get("old") or ""), str(done.get("new") or ""))
        return done

    def erase_drive(self, path: str, confirm: str) -> dict[str, Any]:
        """Erases a used drive nothing uses, for a replacement. Through the host door where it runs.
        Answers {"erased": True, ...} or {"erased": False, "why": key, "message": ...}."""
        return _through_door("storage.erase_drive", self._erase_drive_here, path=path, confirm=confirm)

    def _erase_drive_here(self, path: str, confirm: str) -> dict[str, Any]:
        from backend.hardware.pal import drive_replace

        try:
            return drive_replace.erase(path, confirm, self._run_cmd)
        except drive_replace.ReplaceError as e:
            return {"erased": False, "why": e.key, "message": e.reason}

    def drive_use(self, pool_id: str, serial: str, out: bool, dev: str = "") -> dict[str, Any]:
        """Takes the pool's drive with this serial, on the drive with kernel name `dev`, out of use
        (`out`) or puts it back, every rule checked again where it runs (drive_out). Through the host
        door where it runs ("storage.drive_use_on"; the serial-only operation stays for an older
        caller during an update). Answers {"done": True, "out": ..., "member": ...} or
        {"done": False, "why": key, "message": ...}."""
        if not dev:
            return _through_door("storage.drive_use", self._drive_use_here, pool_id=pool_id, serial=serial, out=out)
        return _through_door(
            "storage.drive_use_on", self._drive_use_here, pool_id=pool_id, serial=serial, dev=dev, out=out
        )

    def _drive_use_here(self, pool_id: str, serial: str, out: bool, dev: str = "") -> dict[str, Any]:
        from backend.hardware.pal import drive_out, pool_live

        pool = self.resolve_pool(pool_id)
        try:
            if out:
                system = pool_live.system_devices(self._run_cmd)
                return drive_out.take_out(pool, serial, self._run_cmd, system, dev=dev)
            return drive_out.put_back(pool, serial, self._run_cmd, dev=dev)
        except drive_out.OutError as e:
            return {"done": False, "why": e.key, "message": e.reason}

    def spare_plan(self, pool_id: str) -> dict[str, Any]:
        """What copying a failing drive to a spare needs of this pool (ADR 0018). Through the host
        door where it runs, as the replace plan."""
        return _through_door("storage.spare_plan", self._spare_plan_here, pool_id=pool_id)

    def _spare_plan_here(self, pool_id: str) -> dict[str, Any]:
        from backend.hardware.pal import spare_copy

        return spare_copy.plan(self.resolve_pool(pool_id), self._run_cmd)

    def copy_to_spare(self, pool_id: str, failing: str, spare: str) -> dict[str, Any]:
        """Starts copying the failing drive (serial) onto the spare (serial), every rule checked again
        where it runs. Answers {"started": True, ...} or {"started": False, "why": key, "message": ...}.
        The pool's record keeps the failing drive until the copy is done (finish_spare_copy): a copy
        that stops leaves it naming the drive that still holds the data."""
        return _through_door(
            "storage.copy_to_spare", self._copy_to_spare_here, pool_id=pool_id, failing=failing, spare=spare
        )

    def _copy_to_spare_here(self, pool_id: str, failing: str, spare: str) -> dict[str, Any]:
        from backend.hardware.pal import drive_replace, spare_copy

        try:
            return spare_copy.start(self.resolve_pool(pool_id), failing, spare, self._run_cmd)
        except drive_replace.ReplaceError as e:
            return {"started": False, "why": e.key, "message": e.reason}

    def finish_spare_copy(self, pool_id: str, failing: str, spare: str, old: str = "", new: str = "") -> dict[str, Any]:
        """After a copy to a spare ended: the spare joined, the old drive out (an mdadm array's
        copied drive is removed from it). Through the host door where it runs. Once the spare has
        joined, the pool's record follows: `old` out, `new` in (copy_to_spare's answer; none for a
        hot spare, which only stands in)."""
        done = _through_door(
            "storage.finish_spare_copy", self._finish_spare_copy_here, pool_id=pool_id, failing=failing, spare=spare
        )
        if isinstance(done, dict) and done.get("ended") and done.get("joined") and new:
            members_after_replace(pool_id, old, new)
        return done

    def _finish_spare_copy_here(self, pool_id: str, failing: str, spare: str) -> dict[str, Any]:
        from backend.hardware.pal import spare_copy

        return spare_copy.finish(self.resolve_pool(pool_id), failing, spare, self._run_cmd)

    def _replace_drive_here(self, pool_id: str, old: str, new: str, key: str = "") -> dict[str, Any]:
        from backend.hardware.pal import drive_replace

        pool = self.resolve_pool(pool_id)
        if pool.read_only:
            return {"started": False, "why": "read_only", "message": "Allow changes to this pool first."}
        try:
            return drive_replace.start(pool, old, new, self._run_cmd, key=key)
        except drive_replace.ReplaceError as e:
            return {"started": False, "why": e.key, "message": e.reason}

    def grow_plan(self, pool_id: str) -> dict[str, Any]:
        """What "Add a drive" offers for this pool. Through the host door where it runs: reading a
        btrfs pool's devices is root's."""
        return _through_door("storage.grow_plan", self._grow_plan_here, pool_id=pool_id)

    def _grow_plan_here(self, pool_id: str) -> dict[str, Any]:
        from backend.hardware.pal import pool_grow

        return pool_grow.plan(self.resolve_pool(pool_id), self._run_cmd)

    def grow_pool(self, pool_id: str, way: str, to: str, drives: list[str]) -> dict[str, Any]:
        """Adds empty drives to the pool. Through the host door where it runs. Answers
        {"started": True, ...} or {"started": False, "why": key, "message": ...}."""
        done = _through_door(
            "storage.grow_pool", self._grow_pool_here, pool_id=pool_id, way=way, to=to, drives=list(drives)
        )
        if isinstance(done, dict) and done.get("started") and not (way == "mirror" and done.get("profile") == "single"):
            members_after_grow(pool_id, [str(d) for d in done.get("added") or []], str(done.get("profile") or ""))
        return done

    def _grow_pool_here(self, pool_id: str, way: str, to: str, drives: list[str]) -> dict[str, Any]:
        from backend.hardware.pal import pool_grow

        try:
            return pool_grow.start(self.resolve_pool(pool_id), way, to, [str(d) for d in drives], self._run_cmd)
        except pool_grow.GrowError as e:
            return {"started": False, "why": e.key, "message": e.reason}

    def erase_plan(self, pool_id: str) -> dict[str, Any]:
        """The drives a pool's own tool lists, each confirmed by its on-disk label (S29). Through the
        host door where it runs: reading drives' labels and a btrfs pool's devices is root's."""
        return _through_door("storage.erase_plan", self._erase_plan_here, pool_id=pool_id)

    def _erase_plan_here(self, pool_id: str) -> dict[str, Any]:
        from backend.hardware.pal import pool_erase

        try:
            p = pool_erase.plan(self.resolve_pool(pool_id), self._run_cmd)
        except pool_erase.EraseRefused as e:
            raise RuntimeError(_said_plainly(e, pool_id)) from e
        # the snapshots under a lock that still runs: compliance refuses the erase, governance warns
        return {**p, "locks": self.locked_snapshots(p["pool"])}

    def locked_snapshots(self, pool_id: str) -> list[dict[str, Any]]:
        """The pool's snapshots whose WORM lock still runs (WORM-ERASE): each {"name", "mode",
        "until"}, compliance first, then by date. In the door, root's own record counts (by name or
        the snapshot's identity) as delete_snapshot reads it; elsewhere the lock file beside them
        and Kiboto's own record."""
        return [{k: v for k, v in x.items() if k != "zfs"} for x in self._locks(pool_id)]

    def can_time_lock(self) -> bool:
        """Kiboto takes and deletes the snapshots here, so it keeps their time locks."""
        return True

    def snapshot_sizes(self, pool_id: str, names: list[str]) -> dict[str, int | None]:
        """The bytes each of these ZFS snapshots holds alone (its "used": what deleting it would
        free); None for the others (btrfs: snapshot_locks asks the pool's subvolume list)."""
        zfs = {
            str(s["zfs"]): str(s["name"]) for s in self.list_snapshots(pool_id) if s.get("zfs") and s["name"] in names
        }
        out: dict[str, int | None] = dict.fromkeys(names)
        if zfs:
            code, said, _ = self._run_cmd(["zfs", "list", "-Hp", "-t", "snapshot", "-o", "name,used", *sorted(zfs)])
            for line in said.splitlines() if code == 0 else []:
                full, _, used = line.partition("\t")
                if full in zfs and used.strip().isdigit():
                    out[zfs[full]] = int(used.strip())
        return out

    def zfs_lock_ends(self, pool_id: str, full_name: str) -> float:
        """When the lock on a ZFS snapshot (pool/dataset@part) ends; 0 when none runs. The ZFS
        snapshot list in Storage deletes by this name and must refuse what delete_snapshot refuses."""
        return max((float(x["until"]) for x in self._locks(pool_id) if x.get("zfs") == full_name), default=0.0)

    def _locks(self, pool_id: str) -> list[dict[str, Any]]:
        snaps = self.list_snapshots(pool_id)
        pool_path = os.path.realpath(self.get_pool_path(pool_id))
        zfs = {str(s["name"]): str(s["zfs"]) for s in snaps if s.get("zfs")}
        now, found = time.time(), []
        for snap in snaps:
            name = str(snap["name"])
            held = None
            if door.inside():
                meta = os.path.join(pool_path, "@snapshots", f".{name}.worm.json")
                ident = _snapshot_ident(self._run_cmd, str(snap.get("zfs") or ""), str(snap.get("path") or ""))
                held = worm_locks.in_door(pool_id, pool_path, name, meta, ident, self._run_cmd, zfs)
            held = worm_locks.strongest(held, snap) or {}
            mode, until = str(held.get("worm_mode") or "").lower(), float(held.get("retention_until") or 0)
            if mode in worm_locks.MODES and until > now:
                found.append({"name": name, "mode": mode, "until": until, "zfs": str(snap.get("zfs") or "")})
        return sorted(found, key=lambda x: (worm_locks.MODES.index(x["mode"]), x["until"]))

    def erase_pool(self, pool_id: str) -> dict[str, Any]:
        """Deletes the pool and erases exactly the drives the plan confirmed (S29).
        Through the host door where it runs (ADR 0006)."""
        return _through_door("storage.erase_pool", self._erase_pool_here, pool_id=pool_id)

    def _erase_pool_here(self, pool_id: str) -> dict[str, Any]:
        """erase_pool's own work, in this process."""
        from backend.hardware.pal import pool_erase

        self._no_merged_folder(self.resolve_pool(pool_id))
        p: dict[str, Any] = {}
        try:
            p = pool_erase.plan(self.resolve_pool(pool_id), self._run_cmd)
            pool_erase.no_compliance_lock(p, self.locked_snapshots(p["pool"]))
            pool_erase.holders(p, self._run_cmd, _running_containers())
            erased = pool_erase.execute(p, self._run_cmd)
        except pool_erase.EraseRefused as e:
            if p and not e.erased:
                _mounted_again(p, self._run_cmd)
            raise RuntimeError(_said_plainly(e, pool_id)) from e
        logger.warning("[Storage] pool %s deleted, drives erased: %s", p["pool"], erased)
        pool_registry.forget(p["pool"])
        from backend.hardware.pal import pool_encryption

        pool_encryption.forget_key(p["pool"])
        mp = p.get("mountpoint") or ""
        if mp and os.path.isdir(mp) and not os.path.ismount(mp):
            pool_registry.unprotect(mp, self._run_cmd)
            drop_empty_folders(mp)  # mount folders a read-only look at it made (altroot)
            try:
                os.rmdir(mp)  # only when empty
            except OSError:
                ignored("backend.hardware.pal_storage.GenericLinuxStorageAdapter.erase_pool")
        return {"status": "erased", "pool_id": p["pool"], "drives": erased, "whole_disks": p.get("whole_disks") or []}

    def export_pool(self, pool_id: str, force: bool = False, pids: list[int] | None = None) -> dict[str, Any]:
        """Safely flushes dirty write cache, checks active file handles, and exports or unmounts a storage pool.
        While programs hold files on it the answer is {"status": "in_use", "holders": [...]}; with
        `force` and `pids`, the programs the administrator agreed to are stopped first
        (pool_holders, FORCE-EJECT). Through the host door where it runs (ADR 0006)."""
        return _through_door(
            "storage.export_pool",
            self._export_pool_here,
            pool_id=pool_id,
            force=bool(force),
            pids=[int(p) for p in pids or []],
        )

    def _export_pool_here(self, pool_id: str, force: bool = False, pids: list[int] | None = None) -> dict[str, Any]:
        """export_pool's own work, in this process."""
        _not_for_luks(pool_id, "ejected")
        pool = self.resolve_pool(pool_id)
        self._no_merged_folder(pool)
        pool_id = pool.id
        is_zfs = pool.fs_type == "zfs"

        target_mount = pool.mountpoint or ""
        if not is_zfs and not target_mount:
            raise RuntimeError(f"{pool.name} is not mounted, so there is nothing to eject.")
        if is_zfs:
            c_mnt, o_mnt, _ = self._run_cmd(["zfs", "get", "-H", "-o", "value", "mountpoint", pool_id])
            if c_mnt == 0 and o_mnt.strip() and o_mnt.strip() != "none":
                target_mount = o_mnt.strip()

        # The programs holding files on it, read from /proc itself: Kiboto OS has no fuser
        from backend.hardware.pal import pool_holders

        held = pool_holders.on(target_mount) if os.path.exists(target_mount) else []
        again: list[str] = []
        if held and force:  # stopped as the administrator agreed, or named again (FORCE-EJECT)
            ok = {p for p in pids or [] if isinstance(p, int) and not isinstance(p, bool)}
            held, again = pool_holders.stop(held, ok, target_mount, self._run_cmd)
        if held:
            pool_holders.start_again(again, self._run_cmd)
            return _in_use(pool_id, held)
        try:
            return self._export_now(pool, is_zfs, target_mount, force)
        finally:
            pool_holders.start_again(again, self._run_cmd)

    def _export_now(self, pool: StoragePool, is_zfs: bool, target_mount: str, force: bool) -> dict[str, Any]:
        """The export itself, once nothing holds the pool."""
        pool_id = pool.id
        # Flush filesystem write caches
        self._run_cmd(["sync"])

        if is_zfs:
            exp_cmd = ["zpool", "export", "-f", pool_id] if force else ["zpool", "export", pool_id]
            c_exp, _, err_exp = self._run_cmd(exp_cmd)
            if c_exp != 0:
                raise RuntimeError(f"Failed to export zpool '{pool_id}': {err_exp or 'busy or in use'}")
            fs_type = "zfs"
            pool_registry.protect_zfs(pool_registry.find(pool_id), self._run_cmd, self._pool_path)
        else:
            um_cmd = ["umount", "-f", "--", target_mount] if force else ["umount", "--", target_mount]
            c_um, _, err_um = self._run_cmd(um_cmd)
            if c_um != 0:
                raise RuntimeError(f"Failed to unmount pool '{pool_id}': {err_um or 'busy or in use'}")
            fs_type = "generic"
            pool_registry.protect(target_mount, self._run_cmd)

        pool_registry.set_ejected(pool_id, True)  # away on purpose: not mounted at start, not missing
        return {
            "status": "exported",
            "pool_id": pool_id,
            "fs_type": fs_type,
            "mountpoint": target_mount,
            "safe_to_disconnect": True,
            "message": f"Storage pool '{pool_id}' safely exported and flushed. Safe to disconnect cable.",
        }

    def _export_when_free(self, name: str, tries: int = 5) -> tuple[int, str, str]:
        """zpool export, tried again while ZFS answers "busy": just after an import, udev and the
        mounting of the pool's datasets can hold it for a moment (seen in the real-tools tests)."""
        code, out, err = 1, "", ""
        for attempt in range(tries):
            code, out, err = self._run_cmd(["zpool", "export", name])
            if code == 0 or "busy" not in (err or out) or attempt == tries - 1:
                break
            self._run_cmd(["udevadm", "settle", "--timeout=5"])
            time.sleep(_BUSY_WAIT_SECS)
        return code, out, err

    def _look_at(self, name: str, which: str, force: bool) -> tuple[int, str, str]:
        """A ZFS pool opened for reading only, by `which` (its id or name), never over a folder of
        the system's (STORAGE-3): imported unmounted first; when every file system of it mounts
        inside its own folder in the storage folder (a pool Kiboto made elsewhere) they are mounted
        there, else it is opened again with that folder as its altroot (-R), so /tank or
        /var/lib/... land inside it. The import's (code, out, err)."""
        own = os.path.join(self._pool_path, pool_rules.pool_id(name))
        look = ["zpool", "import", "-o", "readonly=on", "-o", "cachefile=none"]
        forced = ["-f"] if force else []
        code, out, err = self._run_cmd([*look, "-N", *forced, which])
        if code != 0:
            return code, out, err
        safe = ",".join(pool_registry.SAFE_OPTIONS)
        if not zfs_mounts_outside(name, own, self._run_cmd):
            zfs_mount_all(name, self._run_cmd, ["-o", safe])
            return code, out, err
        code, out, err = self._export_when_free(name)
        if code == 0:
            code, out, err = self._run_cmd([*look, "-o", safe, "-R", own, *forced, which])
        return code, out, err

    def allow_changes(self, pool_id: str, rewrite: bool = False) -> dict[str, Any]:
        """Opens for writing a ZFS pool that was imported read-only, and writes it down as one of
        this system's pools. The person answered the "used by another system" question at import,
        so that refusal is passed here.

        Its file systems mount inside its own folder in the storage folder (STORAGE-3). Where one
        would mount elsewhere (/tank, over /var/lib), nothing changes until the person agrees:
        without `rewrite` the answer is {"status": "asks", "outside": [...]} and the pool stays as it
        is; with it they are moved under the pool's folder first.

        Through the host door where it runs (ADR 0006)."""
        return _through_door("storage.allow_changes", self._allow_changes_here, pool_id=pool_id, rewrite=bool(rewrite))

    def _allow_changes_here(self, pool_id: str, rewrite: bool = False) -> dict[str, Any]:
        """allow_changes's own work, in this process."""
        pool = self.resolve_pool(pool_id)
        if not pool.read_only:
            return {"status": "unchanged", "pool_id": pool.id}
        if pool.fs_type != "zfs":
            mnt = pool.mountpoint
            if not mnt:
                raise RuntimeError(f"{pool.name} is not mounted and could not be switched to writable mode.")
            row = pool_registry.find(pool.id)
            row_opts = [o.strip() for o in str((row or {}).get("options") or "").split(",") if o.strip()]
            if pool.status == "DEGRADED" or "degraded" in row_opts:
                raise RuntimeError(
                    f"{pool.name} is degraded and cannot be switched to writable mode until its drives are healthy."
                )
            if row is not None and "ro" not in row_opts:
                raise RuntimeError(
                    f"{pool.name} was set read-only by the system and cannot be switched to writable mode here."
                )
            remount_opts = "remount,rw," + pool_registry.safe_options()
            code, out, err = self._run_cmd(["mount", "-o", remount_opts, "--", mnt])
            if code != 0:
                raw = (err or out or "").strip()
                logger.warning("[Storage] remount rw failed for %s (%s): %s", pool.id, mnt, raw)
                raise RuntimeError(_friendly_storage_error("remount", raw, pool.name))
            if row:
                opts = ",".join(o for o in row_opts if o != "ro")
                pool_registry.set_options(pool.id, opts)
            return {"status": "writable", "pool_id": pool.id}
        own = os.path.join(self._pool_path, pool.id)
        outside = zfs_mounts_outside(pool.id, own, self._run_cmd)
        if outside and not rewrite:
            return {"status": "asks", "pool_id": pool.id, "folder": own, "outside": outside}
        guid = pool_registry.read_uuid("zfs", pool.id, "", self._run_cmd) or pool.id
        code, out, err = self._export_when_free(pool.id)
        if code != 0:
            raise RuntimeError(f"{pool.name} is in use and could not be reopened: {(err or out).strip()}")
        held = ["-N"] if outside else []  # nothing mounts before its place is inside the pool's folder
        code, out, err = self._run_cmd(["zpool", "import", *held, guid])
        if code != 0 and _used_elsewhere(err or out):
            code, out, err = self._run_cmd(["zpool", "import", *held, "-f", guid])
        if code != 0:
            self._look_at(pool.id, guid, True)  # back to reading only, as it was
            raise RuntimeError(f"{pool.name} could not be opened for changes: {(err or out).strip()}")
        if outside:
            # the read-only look made a folder on the system disk for each of these: gone before the
            # pool's root mounts over them and hides them
            drop_empty_folders(own, [o["mountpoint"] for o in outside])
            zfs_mount_inside(pool.id, own, outside, self._run_cmd)
        _c, zmnt, _e = self._run_cmd(["zfs", "get", "-Hp", "-o", "value", "mountpoint", pool.id])
        row = pool_registry.record(
            pool.id, "zfs", pool.fs_profile or "", guid, [], zmnt.strip() or f"/{pool.id}", origin="imported"
        )
        pool_registry.make_safe(row, self._run_cmd)  # one of this system's pools now: kept nosuid,nodev (DOOR-19)
        # whether its root dataset mounts on its folder, written down now (root_mounts), and that empty
        # folder unwritable while the pool is locked or away
        pool_registry.protect_zfs(pool_registry.find(pool.id), self._run_cmd, self._pool_path)
        return {"status": "writable", "pool_id": pool.id}

    def import_pool(
        self, pool_id: str, fs_type: str = "zfs", target_mount: str | None = None, force: bool = False, guid: str = ""
    ) -> dict[str, Any]:
        """Imports an external storage pool from an attached enclosure.
        Through the host door where it runs (ADR 0006)."""
        return _through_door(
            "storage.import_pool",
            self._import_pool_here,
            pool_id=pool_id,
            fs_type=fs_type,
            target_mount=target_mount,
            force=bool(force),
            guid=str(guid or ""),
        )

    def _import_pool_here(
        self, pool_id: str, fs_type: str = "zfs", target_mount: str | None = None, force: bool = False, guid: str = ""
    ) -> dict[str, Any]:
        """import_pool's own work, in this process."""
        fs_lower = fs_type.lower()
        row = pool_registry.find(pool_id)
        if row and row["fs_type"] != "zfs":  # a pool Kiboto knows: mounted where and how it was
            why = pool_registry.bring_back(row, self._run_cmd)
            if why:
                raise RuntimeError(f"{pool_id} could not be mounted: {why}")
            pool_registry.set_ejected(pool_id, False)
            return {
                "status": "imported",
                "pool_id": pool_id,
                "fs_type": row["fs_type"],
                "mountpoint": row["mountpoint"],
                "message": f"Pool '{pool_id}' imported at {row['mountpoint']}",
            }
        if fs_lower == "zfs":
            from backend.hardware.pal import pool_encryption

            if row:  # ejected here: it comes back as it was
                why = pool_registry.bring_back(row, self._run_cmd)
                if why:
                    raise RuntimeError(f"Failed to import zpool '{pool_id}': {why}")
                pool_registry.set_ejected(pool_id, False)
                pool_encryption.unlock_at_boot(pool_id, do=self._run_cmd)
                try:
                    enc, locked = pool_encryption.zfs_encryption_status(pool_id, do=self._run_cmd)
                except (ValueError, RuntimeError):
                    enc, locked = False, False
                return {
                    "status": "imported",
                    "pool_id": pool_id,
                    "fs_type": "zfs",
                    "read_only": False,
                    "encrypted": enc,
                    "locked": locked,
                    "message": f"OpenZFS pool '{pool_id}' successfully imported.",
                }
            # A pool from elsewhere is opened for reading only and is not kept across a restart:
            # nothing on it changes until the person allows changes (allow_changes). Its datasets are
            # mounted without set-user-ID files or devices (DOOR-19), for this import only.
            zfs_guid = str(guid or "")
            if zfs_guid and not re.fullmatch(r"[0-9]{1,24}", zfs_guid):
                raise ValueError("OpenZFS pool ID must be numeric.")
            if not zfs_guid and str(pool_id).startswith("-"):
                raise ValueError("OpenZFS pool name cannot start with a hyphen.")
            code, out, err = self._look_at(pool_id, zfs_guid or pool_id, force)
            if code != 0:
                why = (err or out).strip()
                if not force and _used_elsewhere(why):
                    raise PoolUsedElsewhere(f"{pool_id} was last used by another system.")
                if "no such pool" in why.lower():  # a name no attached drive carries: not a fault of the system
                    raise LookupError(NO_SUCH_ZFS_POOL.format(pool=pool_id))
                logger.warning("[Storage] zpool import failed for %s: %s", pool_id, why)
                raise RuntimeError(_friendly_storage_error("zfs_import", why, pool_id))
            try:
                enc, locked = pool_encryption.zfs_encryption_status(pool_id, do=self._run_cmd)
            except (ValueError, RuntimeError):
                enc, locked = False, False
            return {
                "status": "imported",
                "pool_id": pool_id,
                "fs_type": "zfs",
                "read_only": True,
                "encrypted": enc,
                "locked": locked,
                "message": f"OpenZFS pool '{pool_id}' is open for reading. Nothing on it was changed.",
            }
        else:
            self._run_cmd(["btrfs", "device", "scan"])
            pool_root = os.path.realpath(self._pool_path)
            if target_mount:
                cand = os.path.realpath(target_mount)
                if not cand.startswith(pool_root.rstrip(os.sep) + os.sep):
                    raise ValueError("Pool mount folder must be inside the storage folder.")
                mnt = pool_root
                for part in os.path.relpath(cand, pool_root).split(os.sep):
                    mnt = child_path(mnt, part)
            else:
                mnt = child_path(pool_root, pool_id)
            # made for this take-in: here, or a moment ago by the host door (door_mount_target)
            made = not os.path.isdir(mnt) or (pool_rules.made_for_take_in(mnt) and pool_registry.unclaimed_folder(mnt))
            os.makedirs(mnt, exist_ok=True)
            pool_registry.protect(mnt, self._run_cmd)
            fs_uuid = str(guid or "")
            if fs_uuid and not re.fullmatch(r"[0-9A-Fa-f][0-9A-Fa-f-]{7,39}", fs_uuid):
                raise ValueError("Filesystem UUID is not in a valid format.")
            # Foreign non-ZFS pools open read-only by default (matching ZFS import safety) until allow_changes.
            safe = ["-o", pool_registry.safe_options("ro")]  # DOOR-19
            if fs_lower in ("btrfs", "ext4", "xfs"):  # only the kind asked for, never whatever has the label
                safe = ["-t", fs_lower, *safe]
            if fs_uuid:
                code, out, err = self._run_cmd(["mount", *safe, "-U", fs_uuid, "--", mnt])
                if code != 0:
                    code, out, err = self._run_cmd(["mount", *safe, "--", f"/dev/disk/by-uuid/{fs_uuid}", mnt])
            else:
                code, out, err = self._run_cmd(["mount", *safe, "-L", pool_id, "--", mnt])
                if code != 0:
                    code, out, err = self._run_cmd(["mount", *safe, "--", f"/dev/disk/by-label/{pool_id}", mnt])
            if code == 0:
                _never_the_system_disk(self._run_cmd, pool_id, mnt, made)
            if code != 0 and made:  # no such pool: the folder made for it does not stay behind, locked
                pool_registry.unprotect(mnt, self._run_cmd)
                with contextlib.suppress(OSError):
                    os.rmdir(mnt)
            if code == 0 and fs_lower in pool_registry.KINDS:
                _c, said, _e = self._run_cmd(["findmnt", "-rno", "UUID", "-M", mnt])
                _c, src, _e = self._run_cmd(["findmnt", "-rno", "SOURCE", "-M", mnt])
                uuid = findmnt_said.top(said) or fs_uuid
                members, profile = imported_members(fs_lower, uuid, findmnt_said.top(src))
                members = [pool_registry.lasting_name(m) for m in members]  # /dev/vde can be another drive tomorrow
                pool_registry.record(pool_id, fs_lower, profile, uuid, members, mnt, options="ro", origin="imported")
            if code != 0:
                raw = (err or out or "").strip()
                logger.warning("[Storage] mount failed for %s (%s): %s", pool_id, fs_lower, raw)
                return {
                    "status": "error",
                    "pool_id": pool_id,
                    "fs_type": fs_lower,
                    "mountpoint": mnt,
                    "message": _friendly_storage_error("mount", raw, pool_id),
                }
            return {
                "status": "imported",
                "pool_id": pool_id,
                "fs_type": fs_lower,
                "mountpoint": mnt,
                "read_only": True,
                "message": f"Pool '{pool_id}' is open for reading at {mnt}. Nothing on it was changed.",
            }

    def discover_external_pools(self) -> list[dict[str, Any]]:
        """Scans for unmounted external storage pools available to import. `zpool import` lists them
        for root only (Kiboto OS's web process got "permission denied" and an empty list): through
        the host door where it runs."""
        return _through_door("storage.discover_pools", self._discover_here)

    def _discover_here(self) -> list[dict[str, Any]]:
        discovered = []
        code, out, err = self._run_cmd(["zpool", "import"])
        if code != 0 and pool_probe.zfs_missing(code, err):
            # no ZFS on this machine yet (ADR 0027): its pools are seen by the drives' own type, and
            # the page adds ZFS before it imports one
            discovered += [
                {"pool_id": m["name"], "fs_type": "zfs", "status": "NEEDS_ZFS", "numeric_id": m["id"]}
                | {"detachable": True, "needs_zfs": True}
                for m in pool_probe.zfs_members(self._run_cmd)
            ]
        if code == 0 and out.strip():
            current_pool = {}
            for line in out.splitlines():
                line_str = line.strip()
                if line_str.startswith("pool:"):
                    if current_pool.get("pool_id"):
                        discovered.append(current_pool)
                    current_pool = {
                        "pool_id": line_str.split(":", 1)[1].strip(),
                        "fs_type": "zfs",
                        "status": "ONLINE",
                        "detachable": True,
                    }
                elif line_str.startswith("id:") and current_pool:
                    current_pool["numeric_id"] = line_str.split(":", 1)[1].strip()
                elif line_str.startswith("state:") and current_pool:
                    current_pool["status"] = line_str.split(":", 1)[1].strip()
            if current_pool.get("pool_id"):
                discovered.append(current_pool)

        # a btrfs or ext4 pool that was ejected here can be found again by its record
        known_rows = pool_registry.load()
        known_uuids = {str(r.get("uuid") or "").lower() for r in known_rows if r.get("uuid")}
        used_ids = {str(d.get("pool_id") or "") for d in discovered} | {str(r.get("name") or "") for r in known_rows}
        for row in known_rows:
            if row.get("ejected") and row["fs_type"] != "zfs" and row.get("uuid"):
                code, _, _ = self._run_cmd(["blkid", "-U", row["uuid"]])
                if code == 0:
                    discovered.append(
                        {"pool_id": row["name"], "fs_type": row["fs_type"], "status": "EJECTED", "detachable": True}
                    )
                    used_ids.add(row["name"])

        # Unmounted foreign btrfs, ext4, xfs, and assembled mdadm filesystems off the system disk
        for item in pool_probe.foreign_filesystems(self._run_cmd):
            uuid = item["uuid"]
            if uuid.lower() in known_uuids:
                continue
            pid = _foreign_pool_id(item["label"], item["fs_type"], uuid, used_ids)
            used_ids.add(pid)
            entry: dict[str, Any] = {
                "pool_id": pid,
                "fs_type": item["fs_type"],
                "status": "ONLINE",
                "uuid": uuid,
                "label": item["label"],
                "disks": item["disks"],
                "foreign": True,
                "detachable": True,
            }
            if item.get("md_array"):
                entry["md_array"] = True
            discovered.append(entry)
        return discovered

    def _default_share_folder(self, name: str) -> str:
        if not system_disk.applies():
            return os.path.join(self._pool_path, name)
        folder = system_disk.default_folder(name)  # on a machine set up for Kiboto: on the first pool
        if not folder:
            from backend.errors import SaidError

            raise SaidError(*system_disk.NO_POOL)
        return folder

    @staticmethod
    def _not_on_the_system_disk(full_path: str) -> str:
        problem = system_disk.new_share_problem(full_path)
        if problem:
            from backend.errors import SaidError

            raise SaidError(*problem)
        return full_path

    def make_share_folder(self, path: str, quota_bytes: int = 0) -> dict[str, Any]:
        """A new shared folder's own folder (_make_share_dir) and its size limit (fs_quota), as
        {"made", "quota"}, "quota" None for no limit. Through the host door where it runs (ADR
        0006); the door checks the folder is inside the storage roots and off the system disk."""
        return _through_door("storage.share_folder", self._share_folder_here, path=path, quota_bytes=int(quota_bytes))

    def set_share_limit(self, path: str, quota_bytes: int = 0) -> dict[str, Any]:
        """Sets (or with 0 clears) an existing shared folder's size limit in its filesystem (B14);
        through the host door where it runs, which checks the folder as for a new share."""
        return _through_door("storage.share_limit", self._share_limit_here, path=path, quota_bytes=int(quota_bytes))

    def _share_limit_here(self, path: str, quota_bytes: int = 0) -> dict[str, Any]:
        _no_link_on_the_way(path)
        return fs_quota.apply(path, quota_bytes, person_quota=False)

    def _share_folder_here(self, path: str, quota_bytes: int = 0) -> dict[str, Any]:
        made = self._make_share_dir(path)
        if quota_bytes <= 0:
            return {"made": made, "quota": None}
        _no_link_on_the_way(path)
        return {"made": made, "quota": fs_quota.apply(path, quota_bytes)}

    def create_share(
        self,
        name: str,
        path: str,
        comment: str = "",
        security: str = "public",
        read_only: bool = False,
        export_smb: bool = True,
        export_nfs: bool = False,
        quota_gb: int = 0,
        user_permissions: dict[str, str] | None = None,
        nfs_squash: str = "all_squash",
        nfs_anonuid: int = 65534,
        nfs_anongid: int = 100,
        nfs_sync: bool = True,
        nfs_clients: str = "",
    ) -> dict[str, Any]:
        """Provisions a network share and syncs with SambaEngine and NfsEngine."""
        if export_nfs:
            from backend.errors import SaidError

            if not _nfs_can_serve():  # no setting that nothing serves
                raise SaidError(
                    "This install has no NFS server, so folders can't be shared over NFS here.", "nfs_no_server"
                )
        full_path = self._not_on_the_system_disk(_samba_validate_share_path(path or self._default_share_folder(name)))
        if export_smb and _SAMBA_PROVIDER.get("share_config_cls") is not None:
            _samba_share_config_cls().refuse_new_path(full_path)  # private folders: their own share only (FM-25a)
        if export_nfs:  # refuse bad NFS settings before anything is created
            rule_cls = _nfs_export_rule_cls()
            rule_cls.refuse_unsafe(nfs_squash or "all_squash", nfs_anonuid, nfs_anongid)  # never root for a client
            rule_cls.refuse_new_path(full_path)
            try:
                rule_cls(
                    name=name,
                    path=full_path,
                    clients=nfs_clients.strip() or _nfs_home_network(),
                    squash=nfs_squash or "all_squash",
                    comment=comment,
                )
            except Exception as e:
                raise ValueError(f"Invalid NFS export settings: {e}") from e
        quota = self.make_share_folder(full_path, quota_gb * 1024**3 if quota_gb > 0 else 0)["quota"]  # FEAT-10

        # Shares R4: the people chosen go into share access (the route does it), not into lists of the share's own
        user_perms = user_permissions or {}

        if export_smb:
            try:
                engine = _samba_engine()
                share_cfg_cls = _samba_share_config_cls()
                share_cfg = share_cfg_cls(
                    name=name,
                    path=full_path,
                    comment=comment,
                    read_only=read_only,
                    guest_ok=(security == "public"),
                    browseable=True,
                    quota_gb=quota_gb if quota_gb > 0 else None,
                )
                engine.add_or_update_share(share_cfg)
            except ValueError:
                raise  # refused settings (SEC-06): stop here, before anything is exported over NFS
            except Exception as e:
                logger.warning(f"[PAL] SambaEngine registration failed: {e}")

        if export_nfs:
            rule_cls = _nfs_export_rule_cls()
            try:
                rule = rule_cls(
                    name=name,
                    path=full_path,
                    clients=nfs_clients.strip() or _nfs_home_network(),
                    permission="ro" if read_only else "rw",
                    squash=nfs_squash or "all_squash",
                    anonuid=nfs_anonuid,
                    anongid=nfs_anongid,
                    sync_mode="sync" if nfs_sync else "async",
                    comment=comment,
                )
            except Exception as e:  # pydantic ValidationError: a refused setting
                raise ValueError(f"Invalid NFS export settings: {e}") from e
            try:
                _nfs_engine().add_or_update_export(rule)
            except Exception as e:
                logger.warning(f"[PAL] NfsEngine registration failed: {e}")

        return {
            "status": "created",
            "name": name,
            "mountpoint": full_path,
            "comment": comment,
            "security": security,
            "read_only": read_only,
            "export_smb": export_smb,
            "export_nfs": export_nfs,
            "quota_gb": quota_gb,
            "quota_enforcement": quota,
            "user_permissions": user_perms,
        }

    def delete_share(self, name: str) -> dict[str, Any]:
        """Deletes a network share from Samba and NFS configurations."""
        try:
            _samba_engine().remove_share(name)
        except Exception as e:
            logger.warning(f"[PAL] Failed deleting share from SambaEngine: {e}")

        try:
            _nfs_engine().remove_export(name)
        except Exception as e:
            logger.warning(f"[PAL] Failed deleting share from NfsEngine: {e}")

        return {"status": "deleted", "name": name}

    def snapshot_pool_of(self, share: str) -> str:
        """The pool a share's folder is on, by Kiboto's record of its pools ("" when on none of
        them: then the main storage folder is meant)."""
        rows = [r for r in pool_registry.load() if r.get("mountpoint") and not r.get("ejected")]
        if not share:
            return ""
        where = next((s.mountpoint for s in self.list_shares() if s.name == share and s.mountpoint), "")
        if not where and (share == "homes" or share.startswith("homes.")):  # private folders (B8b)
            from backend import places

            where = places.recorded("homes")
        if not where:  # a share with no SMB or NFS export is in no file server's list: its folder by name
            where = _share_folder_on(share, rows)
        if not where:  # or a dataset of that name on a ZFS pool, wherever the pool is mounted
            return _zfs_pool_with(share)
        real = os.path.realpath(where) if where else ""
        best = ("", 0)
        for row in rows:
            mp = os.path.realpath(row["mountpoint"])
            if real and (real == mp or real.startswith(mp + "/")) and len(mp) > best[1]:
                best = (str(row["name"]), len(mp))
        return best[0] or _zfs_pool_with(share, at=real)  # a share on a ZFS pool with no record of it

    def share_can_snapshot(self, share: str) -> bool:
        """Whether the pool the share is on keeps snapshots (an ext4 pool does not). A folder on none
        of Kiboto's recorded pools: the main storage folder decides, as before."""
        from backend.hardware.pal.base import storage_tools

        fs = self._pool_fs(self.snapshot_pool_of(share))
        return not fs or bool(storage_tools().get(fs))

    @staticmethod
    def _pool_fs(pool_id: str) -> str:
        """The file system Kiboto recorded for a pool it made or took in ("" for any other)."""
        row = pool_registry.find(pool_id) if pool_id else None
        return str((row or {}).get("fs_type") or "")

    def _snap_roots(self, pool_id: str) -> list[tuple[str, str]]:
        """(pool, folder) pairs a snapshot listing covers: one pool; for the default pool the main
        storage folder and every pool Kiboto mounted."""
        if pool_id and pool_id not in ("default_pool", "default"):
            return [(pool_id, self.get_pool_path(pool_id))]
        roots = [(pool_id or "default", self._pool_path)]
        for row in pool_registry.load():
            mp = row.get("mountpoint") or ""
            if mp and not row.get("ejected") and os.path.isdir(mp) and mp != self._pool_path:
                roots.append((str(row["name"]), mp))
        return roots

    def create_snapshot(
        self,
        pool_id: str,
        subvol_name: str,
        snapshot_name: str,
        readonly: bool = True,
        worm_mode: str | None = None,
        retention_days: int | None = None,
    ) -> dict[str, Any]:
        """Creates an atomic Btrfs subvolume snapshot with optional Two-Tier WORM immutability;
        through the host door where it runs (ADR 0006). A locked one is also written into the web
        process's own record of locks (worm_locks.web_add), which only adds locks."""
        res = _through_door(
            "storage.create_snapshot",
            self._create_snapshot_here,
            pool_id=pool_id,
            subvol_name=subvol_name,
            snapshot_name=snapshot_name,
            readonly=bool(readonly),
            worm_mode=None if worm_mode is None else str(worm_mode),
            retention_days=None if retention_days is None else int(retention_days),
        )
        mode, until = str(res.get("worm_mode") or "").lower(), res.get("retention_until")
        if res.get("status") == "created" and mode in worm_locks.MODES and until and not door.inside():
            try:
                pool_path = os.path.realpath(self.get_pool_path(pool_id))
                worm_locks.web_add(pool_id, pool_path, snapshot_name, mode, float(until))
            except OSError:  # the snapshot and the lock beside it are there; the log says the record is not
                logger.warning("[PAL] %s: the lock was not written into Kiboto's record", snapshot_name, exc_info=True)
        return res

    def _create_snapshot_here(
        self,
        pool_id: str,
        subvol_name: str,
        snapshot_name: str,
        readonly: bool = True,
        worm_mode: str | None = None,
        retention_days: int | None = None,
    ) -> dict[str, Any]:
        pool_id, root, refused = _snapshot_root(self, pool_id, subvol_name)
        if refused:  # never another pool's folder of that name, nor the storage folder in place of the pool's
            return {"status": "error", "source": "", "snapshot": "", "code": 1, "output": refused}
        if subvol_name.startswith("homes."):  # one person's private folder, its own subvolume or dataset (B8b)
            from backend import places

            src_path = child_path(places.recorded("homes") or os.path.join(root, "homes"), subvol_name[len("homes.") :])
        else:
            src_path = child_path(os.path.join(root, "@shares"), subvol_name)
            if not os.path.exists(src_path):
                src_path = child_path(root, subvol_name)
        from backend import merged_folders

        merge = merged_folders.of(src_path)
        if merge is not None:  # a merged folder: its own files are in the hidden folder beside it
            src_path = merge["fast"]

        # a ZFS pool whose top dataset does not mount: its folder is on the system disk (T25-4)
        on_pool = _holds_the_pool(pool_id, root)
        if not on_pool and worm_mode in ("compliance", "governance"):
            return {
                "status": "error",
                "source": "",
                "snapshot": "",
                "code": 1,
                "output": NO_LOCK_HERE.format(pool=pool_id, share=subvol_name),
            }
        snaps_dir = os.path.join(root, "@snapshots")
        try:
            if on_pool:  # never a folder of snapshots on the system disk
                os.makedirs(snaps_dir, exist_ok=True)
        except OSError as e:
            logger.warning(f"[PAL] Could not pre-create snapshots dir {snaps_dir}: {e}")
        dest_path = child_path(snaps_dir, snapshot_name)

        # Force readonly for WORM snapshots
        if worm_mode in ("compliance", "governance"):
            readonly = True

        dataset = zfs_dataset_at(src_path)
        if not os.path.exists(src_path):  # never "Could not statfs" from a guess at the folder
            code, out, err = 1, "", f"No folder or ZFS dataset named {subvol_name} was found on Kiboto's pools."
        elif dataset:  # ZFS snapshots are always read-only; WORM ones are also held
            full = f"{dataset}@{zfs_snapshot_part(snapshot_name)}"
            code, out, err = self._run_cmd(["zfs", "snapshot", "-o", f"{ZFS_NAME_PROP}={snapshot_name}", full])
            if code == 0 and worm_mode in ("compliance", "governance"):
                hold, _, herr = self._run_cmd(["zfs", "hold", ZFS_HOLD_TAG, full])
                if hold:
                    logger.warning("[PAL] %s: no hold (%s); the lock is Kiboto's own only", full, herr)
            dest_path = child_path(os.path.join(src_path, ".zfs", "snapshot"), zfs_snapshot_part(snapshot_name))
            readonly = True
        elif fs_of(src_path) == "zfs":
            code, out, err = (
                1,
                "",
                f"{subvol_name} is a folder, not a ZFS dataset of its own; it can't be snapshotted alone.",
            )
        elif not on_pool:
            code, out, err = 1, "", _not_mounted(pool_id, subvol_name)
        elif self._pool_fs(pool_id) not in ("btrfs", "zfs", ""):
            code, out, err = 1, "", f"{subvol_name} is on {self._pool_fs(pool_id)}, which keeps no snapshots."
        else:
            cmd = ["btrfs", "subvolume", "snapshot"]
            if readonly:
                cmd.append("-r")
            cmd.extend([src_path, dest_path])
            code, out, err = self._run_cmd(cmd)
            if code and "not a btrfs subvolume" in f"{err} {out}".lower():
                said = NOT_A_SUBVOLUME.format(name=subvol_name)
                out, err = "", said.split(". ")[0] + "." if subvol_name.startswith("homes.") else said

        now = time.time()
        retention_until = None
        if worm_mode in ("compliance", "governance"):
            most = worm_locks.MAX_COMPLIANCE_DAYS if worm_mode == "compliance" else worm_locks.MAX_DAYS
            days = min(retention_days, most) if (retention_days and retention_days > 0) else 30
            retention_until = now + (days * 86400)
        if code == 0 and retention_until is not None and worm_mode:  # a lock only for a snapshot that exists
            if door.inside():  # root's own record decides; the file below is for the page
                ident = _snapshot_ident(
                    self._run_cmd, f"{dataset}@{zfs_snapshot_part(snapshot_name)}" if dataset else "", dest_path
                )
                worm_locks.add(pool_id, os.path.realpath(root), snapshot_name, worm_mode, retention_until, ident)
            worm_meta = {
                "snapshot_name": snapshot_name,
                "pool_id": pool_id,
                "subvol_name": subvol_name,
                "worm_mode": worm_mode.lower(),
                "created_at": now,
                "retention_until": retention_until,
            }
            meta_path = child_path(snaps_dir, f".{snapshot_name}.worm.json")
            try:
                atomic_write_json(meta_path, worm_meta, indent=2)
            except Exception as e:
                logger.warning(f"[PAL] Failed saving WORM metadata: {e}")

        return {
            "status": "created" if code == 0 else "error",  # 127 = btrfs missing: not created (REL-4)
            "source": src_path,
            "snapshot": dest_path,
            "readonly": readonly,
            "worm_mode": worm_mode,
            "retention_until": retention_until,
            "code": code,
            "output": out or err,
        }

    def list_snapshots(self, pool_id: str) -> list[dict[str, Any]]:
        """Lists active Btrfs subvolume snapshots with WORM immutability metadata."""
        roots = self._snap_roots(pool_id)
        snapshots: list[dict[str, Any]] = []
        for pid, root in roots:
            snapshots += self._btrfs_snapshots(pid, os.path.join(root, "@snapshots"))
        return snapshots + self._zfs_snapshots(pool_id, roots)

    def _btrfs_snapshots(self, pool_id: str, snaps_dir: str) -> list[dict[str, Any]]:
        snapshots: list[dict[str, Any]] = []
        if os.path.isdir(snaps_dir):
            try:
                for entry in sorted(os.listdir(snaps_dir)):
                    if entry.startswith("."):
                        continue
                    p = os.path.join(snaps_dir, entry)
                    if os.path.isdir(p):
                        item = {
                            "name": entry,
                            "path": p,
                            "created_at": _snapshot_time(entry, p),
                            "pool_id": pool_id,
                            "worm_mode": None,
                            "retention_until": None,
                            "is_immutable": False,
                        }
                        self._read_worm(item)
                        snapshots.append(item)
            except Exception as e:
                logger.debug(f"[PAL] Snapshot list error: {e}")
        return snapshots

    def _read_worm(self, item: dict[str, Any]) -> None:
        """Fills in a snapshot's WORM lock from its metadata file and Kiboto's own record of locks
        (the one that holds most), when it has one."""
        pool_id = str(item.get("pool_id") or "")
        root = self.get_pool_path(pool_id)
        meta_path = os.path.join(root, "@snapshots", f".{item['name']}.worm.json")
        meta = _lock_file(meta_path) if os.path.isfile(meta_path) else None
        meta = worm_locks.strongest(meta, worm_locks.web_lock_for(pool_id, os.path.realpath(root), str(item["name"])))
        if meta:
            item["worm_mode"] = meta.get("worm_mode")
            item["retention_until"] = meta.get("retention_until")
            item["is_immutable"] = (meta.get("retention_until") or 0) > time.time()

    def _zfs_snapshots(self, pool_id: str, roots: list[tuple[str, str]] | None = None) -> list[dict[str, Any]]:
        """Snapshots of the ZFS datasets mounted inside this pool, under their own names, with
        the path ZFS shows them at (.zfs/snapshot in the dataset)."""
        from backend.hardware.pal.base import storage_tools

        if not storage_tools()["zfs"]:
            return []
        code, out, _ = self._run_cmd(
            [
                "zfs",
                "list",
                "-H",
                "-p",
                "-t",
                "snapshot",
                "-o",
                f"name,creation,{ZFS_NAME_PROP},{legacy_names.OLD_ZFS_NAME_PROP}",
            ]
        )
        if code:
            return []
        mounts = zfs_mounts()
        where = [(pid, os.path.realpath(r).rstrip("/")) for pid, r in (roots or self._snap_roots(pool_id))]
        items = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 3 or "@" not in parts[0]:
                continue
            dataset, part = parts[0].split("@", 1)
            mnt = mounts.get(dataset, "")
            held = [(len(r), pid) for pid, r in where if mnt and (mnt == r or mnt.startswith(r + "/"))]
            if not held:
                continue
            # the snapshot's own name: its property, or the one of before the rebrand until moved
            own = next((p for p in parts[2:4] if p not in ("", "-")), "")
            item = {
                "name": own or part,
                "path": os.path.join(mnt, ".zfs", "snapshot", part),
                "created_at": float(parts[1]) if parts[1].isdigit() else 0.0,
                "pool_id": max(held)[1],
                "worm_mode": None,
                "retention_until": None,
                "is_immutable": False,
                "zfs": parts[0],
            }
            self._read_worm(item)
            items.append(item)
        return items

    def readable_snapshot_path(self, snap: dict[str, Any]) -> str:
        """Where a snapshot's files can be read. ZFS shows a snapshot at .zfs/snapshot/<name> by
        mounting it on first access, which the kernel doesn't do inside a container: there the
        folder reads as empty, and a rollback from it removed the share's files. A ZFS snapshot
        whose folder reads as empty is mounted read-only under SNAPSHOT_VIEWS and read there;
        it is unmounted before the snapshot is deleted."""
        path, name = str(snap.get("path") or ""), str(snap.get("zfs") or "")
        if not name:
            return path
        try:
            if os.listdir(path):
                return path
        except OSError:  # no folder there either: the mount below is the way to read it
            logger.debug("[PAL] %s can't be listed; mounting the snapshot instead", path)
        view = self._view_dir(name)
        if is_mount_point(view):
            return view
        os.makedirs(view, mode=0o700, exist_ok=True)
        code, _, err = self._run_cmd(["mount", "-t", "zfs", "-o", "ro", name, view])
        if code:
            raise RuntimeError(f"The snapshot can't be read here ({(err or '').strip() or 'mount failed'}).")
        return view

    @staticmethod
    def _view_dir(zfs_name: str) -> str:
        return os.path.join(SNAPSHOT_VIEWS, re.sub(r"[^A-Za-z0-9._-]", "_", zfs_name))

    def _release_view(self, zfs_name: str) -> None:
        view = self._view_dir(zfs_name)
        if is_mount_point(view):
            self._run_cmd(["umount", view])
        with contextlib.suppress(OSError):
            os.rmdir(view)

    def delete_snapshot(
        self,
        pool_id: str,
        snapshot_name: str,
        break_glass: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        """Deletes a Btrfs subvolume snapshot, strictly enforcing Two-Tier WORM immutability;
        through the host door where it runs (ADR 0006). A time-locked one (compliance) is refused
        until its date, whoever asks. Once deleted, its lock leaves Kiboto's own record."""
        res = _through_door(
            "storage.delete_snapshot",
            self._delete_snapshot_here,
            pool_id=pool_id,
            snapshot_name=snapshot_name,
            break_glass=bool(break_glass),
            reason=str(reason or ""),
        )
        if isinstance(res, dict) and res.get("status") == "deleted" and not door.inside():
            pool_path = os.path.realpath(self.get_pool_path(pool_id))
            with contextlib.suppress(OSError):  # a lock left in the record has ended by now: it lifts nothing
                worm_locks.web_drop(pool_id, pool_path, str(res.get("snapshot") or snapshot_name))
        return res

    def _delete_snapshot_here(
        self,
        pool_id: str,
        snapshot_name: str,
        break_glass: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        zsnaps = self._zfs_snapshots(pool_id)
        zsnap = zfs_snapshot_named(zsnaps, snapshot_name)
        if zsnap:  # its own name from here on: the lock below is kept under it
            snapshot_name = zsnap["name"]
        snaps_dir = os.path.normpath(os.path.join(self.get_pool_path(pool_id), "@snapshots"))
        target_path = child_path(snaps_dir, snapshot_name)  # never a live subvolume via ../ (WORM)
        meta_path = os.path.normpath(os.path.join(snaps_dir, f".{snapshot_name}.worm.json"))
        if not meta_path.startswith(snaps_dir + os.sep):  # the normalised path is the one used below
            raise ValueError("Use a single name, without / and not . or ..")
        # by the snapshot's own identity too: a locked snapshot renamed first is still the locked one
        ident = _snapshot_ident(self._run_cmd, zsnap["zfs"] if zsnap else "", target_path) if door.inside() else ""
        pool_path = os.path.realpath(self.get_pool_path(pool_id))
        zfs = {str(s["name"]): str(s["zfs"]) for s in zsnaps if s.get("zfs")}  # locks taken in get their guids
        held = worm_locks.in_door(pool_id, pool_path, snapshot_name, meta_path, ident, self._run_cmd, zfs)
        # the file is the web process's: never read through a link, nor more than a lock file
        meta = worm_locks.strongest(
            held,
            worm_locks.web_lock_for(pool_id, pool_path, snapshot_name),
            _lock_file(meta_path) if os.path.isfile(meta_path) else None,
        )
        if meta and time.time() < float(meta["retention_until"]):
            if str(meta["worm_mode"]).lower() == "compliance":  # a time lock: nobody lifts it (mkt-h)
                raise PlatformCapabilityError(worm_locks.locked_text(snapshot_name, float(meta["retention_until"])))
            if not break_glass:
                raise PlatformCapabilityError(
                    f"Governance WORM lock active: Snapshot '{snapshot_name}' requires Break-Glass authorization and audit justification to delete."
                )

        # If break_glass was invoked for governance snapshot, log security audit event
        if break_glass:
            try:
                from backend.users_db import log_security_event

                log_security_event(
                    event_type="worm_break_glass_delete",
                    status="success",
                    details={"snapshot": snapshot_name, "pool_id": pool_id, "reason": reason},
                )
            except Exception as e:
                logger.warning(f"[PAL] Security audit log error: {e}")

        if zsnap:
            self._release_view(zsnap["zfs"])  # a mounted snapshot can't be destroyed
            for tag in (ZFS_HOLD_TAG, legacy_names.OLD_ZFS_HOLD):  # fails when there was no hold
                self._run_cmd(["zfs", "release", tag, zsnap["zfs"]])
            code, out, err = self._run_cmd(["zfs", "destroy", zsnap["zfs"]])
            target_path = zsnap["path"]
        else:
            code, out, err = self._run_cmd(["btrfs", "subvolume", "delete", target_path])
        if code == 0 and door.inside():
            worm_locks.drop(pool_id, pool_path, snapshot_name, ident)
        if os.path.isfile(meta_path) and code == 0:
            with contextlib.suppress(OSError):
                os.remove(meta_path)

        # a missing tool (127) deleted nothing: it is an error like any other
        res: dict[str, Any] = {
            "status": "deleted" if code == 0 else "error",
            "snapshot": snapshot_name,
            "path": target_path,
            "code": code,
        }
        said = (err or out or "").strip()
        if code not in (0, 127) and not zsnap and not os.path.lexists(target_path):  # not btrfs's "Could not statfs"
            res["message"] = f"There is no snapshot named {snapshot_name} on this pool."
        elif code != 0:
            res["message"] = said or "The snapshot could not be deleted."
        return res

    def restore_snapshot(self, pool_id: str, snapshot_name: str, target_subvol: str = "") -> dict[str, Any]:
        """Restores or rolls back a Btrfs subvolume snapshot into active subvolume path."""
        root = self.get_pool_path(pool_id)
        snap_path = child_path(os.path.join(root, "@snapshots"), snapshot_name)
        if not os.path.exists(snap_path):
            return {"status": "error", "message": f"Snapshot {snapshot_name} not found at {snap_path}", "code": 1}

        subvol = target_subvol.strip()
        if not subvol:
            subvol = snapshot_name.split("_")[0] if "_" in snapshot_name else "restored_" + snapshot_name

        dest_dir = os.path.join(root, "@shares")
        with contextlib.suppress(OSError):
            os.makedirs(dest_dir, exist_ok=True)
        dest_path = child_path(dest_dir, subvol)

        archived_path = None
        if os.path.exists(dest_path):
            ts = int(time.time())
            archived_path = f"{dest_path}.pre_restore.{ts}"
            try:
                os.rename(dest_path, archived_path)
            except OSError as e:
                logger.warning(f"[PAL] Could not archive pre-existing subvolume {dest_path}: {e}")

        # Btrfs snapshot restore creates a writable subvolume clone from the read-only snapshot
        cmd = ["btrfs", "subvolume", "snapshot", snap_path, dest_path]
        code, out, err = self._run_cmd(cmd)
        if code != 0 and archived_path and not os.path.exists(dest_path):
            try:  # nothing was restored: the folder that was set aside goes back to its place
                os.rename(archived_path, dest_path)
                archived_path = None
            except OSError as e:
                logger.warning("[PAL] Could not put %s back after a failed restore: %s", archived_path, e)

        return {
            "status": "restored" if code == 0 else "error",
            "snapshot": snap_path,
            "target": dest_path,
            "archived_previous": archived_path,
            "code": code,
            "output": out or err,
        }

    def get_pool_path(self, pool_id: str) -> str:
        """Returns root mountpoint for a generic Linux storage pool."""
        if not pool_id or pool_id in ("default_pool", "default"):
            return self._pool_path
        row = pool_registry.find(pool_id)
        if row and row.get("mountpoint"):  # in the host door only where the kernel has it mounted
            from backend.hardware.pal import pool_live

            mp = pool_live.checked(
                str(row["name"]), str(row.get("fs_type")), row["mountpoint"], str(row.get("uuid") or ""), self._run_cmd
            )
            if mp and os.path.isdir(mp):
                return mp
        # a folder of the storage folder by its single name: "../etc" or "/etc" is no pool of it
        base = os.path.normpath(self._pool_path)
        cand = os.path.normpath(os.path.join(base, pool_id))
        if not cand.startswith(base.rstrip(os.sep) + os.sep) or os.sep in pool_id:
            return self._pool_path
        return cand if os.path.exists(cand) else self._pool_path


def _discover_md_pools(
    adapter: "GenericLinuxStorageAdapter",
    hal_disks: dict[str, PoolMember],
    mounts: list[dict[str, str]],
    claimed_mount_paths: set[str],
    claimed_devices: set[str],
) -> list[StoragePool]:
    """Discovers mdadm Linux software RAID arrays larger than 20 GiB."""
    out: list[StoragePool] = []
    mdstats = adapter._parse_mdstat()
    data_md_arrays = [m for m, i in mdstats.items() if i.get("size_bytes", 0) >= 20 * 1024 * 1024 * 1024]
    has_multiple_md = len(data_md_arrays) > 1
    for md_dev, info in sorted(mdstats.items()):
        size_b = info.get("size_bytes", 0)
        if size_b < 20 * 1024 * 1024 * 1024:
            continue
        level = info.get("level", "raid5").lower()
        degraded = info.get("degraded", False)
        members: list[PoolMember] = []
        for m_token in info.get("members", []):
            clean_disk = _whole_disk(m_token)
            members.append(
                hal_disks[clean_disk]
                if clean_disk in hal_disks
                else PoolMember(
                    name=m_token,
                    device=clean_disk,
                    id=m_token,
                    type="Data" if "nvme" not in clean_disk else "Cache",
                    role="data" if "nvme" not in clean_disk else "cache",
                    status="OK" if not degraded else "DEGRADED",
                )
            )
        mount_path = None
        md_devices, md_mounts = _md_mounts(md_dev, mounts)
        if md_mounts:
            mount_path = md_mounts[0]
            claimed_mount_paths.update(md_mounts)
            claimed_devices.update(d for d in md_devices if d.startswith("/dev/"))
        size_b, used_b, free_b, pct, resolved_fstype = adapter._get_mount_or_device_usage(
            mount_path=mount_path, dev_name=md_dev, fallback_total=size_b
        )
        is_nvme = "nvme" in str(members[0].device if members else "")
        prefix = (
            "NVMe Storage Array" if is_nvme else ("Primary Storage Array" if not has_multiple_md else "Storage Array")
        )
        name = f"{prefix} {md_dev.upper()} ({level.upper()})" if has_multiple_md else f"{prefix} ({level.upper()})"
        out.append(
            StoragePool(
                id=md_dev,
                name=name,
                pool_type=f"md_{level}",
                fs_type=resolved_fstype or ("btrfs" if mount_path and "btrfs" in str(mounts) else "ext4"),
                fs_profile=level,
                status="DEGRADED" if degraded else "HEALTHY",
                mountpoint=mount_path or f"/{md_dev}",
                total_bytes=size_b,
                used_bytes=used_b,
                free_bytes=free_b,
                used_pct=pct,
                members=members,
                parity_protected=level in ("raid1", "raid5", "raid6", "raid10"),
                autotrim="nvme" in str(members),
                compression=md_compression(str(resolved_fstype or mounts), mount_path),
            )
        )
    return out


def _drives_under(device: str, fstype: str) -> list[str] | None:
    """The whole drives a mounted file system stands on, through partitions, encryption, LVM and every
    drive of a btrfs; None when they can't be told. Read from /sys: no root, and no drive wakes."""
    from backend.hardware import blockdev

    name = os.path.basename(os.path.realpath(device))  # /dev/mapper/vg-root is dm-0 to the kernel
    return (blockdev.btrfs_disks(name) if fstype == "btrfs" else blockdev.physical_disks(name)) or None


def _discover_block_mount_pools(
    adapter: "GenericLinuxStorageAdapter",
    hal_disks: dict[str, PoolMember],
    mounts: list[dict[str, str]],
    existing: list[StoragePool],
    claimed_mount_paths: set[str],
    claimed_devices: set[str],
) -> list[StoragePool]:
    """Discovers bcache and standalone block-device mounts >= 20 GiB not claimed by RAID or registry."""
    out: list[StoragePool] = []
    root = next((m for m in mounts if m.get("mountpoint") == "/"), None) if system_disk.applies() else None
    system = set(_drives_under(root["device"], root.get("fstype", "")) or []) if root else set()
    for m in mounts:
        dev = m.get("device", "")
        mp = m.get("mountpoint", "")
        fstype = m.get("fstype", "")
        if not (
            dev.startswith("/dev/bcache")
            or (dev.startswith(("/dev/sd", "/dev/nvme", "/dev/mapper")) and not dev.startswith("/dev/mmcblk"))
        ):
            continue
        if adapter._is_os_overlay_or_emmc(mp) or mp in claimed_mount_paths:
            continue
        if mp.startswith(media_pool_rules.MEDIA_ROOT + "/"):
            continue  # a drive of a media pool (mkt-v): shown with its pool, never as a pool of its own
        if any(p.id == os.path.basename(dev) or p.mountpoint == mp for p in existing + out) or dev in claimed_devices:
            continue
        drives = _drives_under(dev, fstype)
        if root and (dev == root["device"] or (drives and system.issuperset(drives))):
            continue  # Kiboto OS's own disk is no pool: setup said "Storage ready" and offered no drive
        try:
            u = shutil.disk_usage(mp)
            tot, usd, fre = u.total, u.used, u.free
        except Exception:
            continue
        if tot < 20 * 1024 * 1024 * 1024:
            continue
        # only the drives it stands on: every drive used to count, so an empty one was never free. Where
        # they can't be told, every drive still counts: better none offered than one with files on it
        known = hal_disks if drives is None else [d for d in drives if d in hal_disks]
        pool_members = [hal_disks[d] for d in known]
        dev_base = os.path.basename(dev)
        p_name = (
            "Fast Storage & Apps Pool (Btrfs)" if "bcache" in dev or "nvme" in dev else f"{dev_base} ({fstype.upper()})"
        )
        claimed_devices.add(dev)
        out.append(
            StoragePool(
                id=dev_base,
                name=p_name,
                pool_type="btrfs" if fstype == "btrfs" else "single",
                fs_type=fstype,
                fs_profile="single",
                status="HEALTHY",
                mountpoint=mp,
                total_bytes=tot,
                used_bytes=usd,
                free_bytes=fre,
                used_pct=round(usd / tot * 100, 1) if tot > 0 else 0.0,
                members=pool_members,
                parity_protected=True,
            )
        )
    return out


EMMC_NAME = "System Boot Flash (eMMC)"


def _system_disk_name(mounts: list[dict[str, str]], path: str, appliance: bool) -> str:
    """The name of the system disk's entry when there is no pool: an eMMC only when it is one (the
    appliance's read-only system, or an mmcblk device); otherwise the disk's model, or "System disk".
    A virtual machine's system disk was listed as the appliance's eMMC."""
    if appliance:
        return EMMC_NAME
    device = os.path.basename(_mount_device(mounts, path) or "")
    if not device:
        return "System disk"
    from backend.hardware import blockdev

    # the whole disk under a partition, or under an encrypted or mirrored system (the first of them)
    disk = next(iter(blockdev.physical_disks(device, HOST_SYS)), "") or device
    if disk.startswith("mmcblk"):
        return EMMC_NAME
    try:
        with open(os.path.join(HOST_SYS, "block", disk, "device", "model"), encoding="utf-8", errors="replace") as f:
            model = " ".join(f.read().split())
    except OSError:
        model = ""
    return f"System disk ({model})" if model else "System disk"


def _append_default_or_boot_pool(
    adapter: "GenericLinuxStorageAdapter",
    hal_disks: dict[str, PoolMember],
    mounts: list[dict[str, str]],
    pools: list[StoragePool],
    claimed_devices: set[str],
    is_overlay: bool,
) -> None:
    """Adds the default pool at adapter._pool_path, or a fallback boot-flash entry when no pool exists."""
    if not is_overlay and (os.path.ismount(adapter._pool_path) or not system_disk.applies()):
        total, used, free = 0, 0, 0
        try:
            u = shutil.disk_usage(adapter._pool_path if os.path.exists(adapter._pool_path) else "/")
            total, used, free = u.total, u.used, u.free
        except Exception:
            ignored("backend.hardware.pal_storage.GenericLinuxStorageAdapter.list_pools")
        fs_type, profile = adapter._main_pool_facts()
        parity_protected = profile in ("raid1", "raid10", "raid5", "raid6")
        same_device = _mount_device(mounts, adapter._pool_path) in claimed_devices
        if not same_device and not any(p.mountpoint == adapter._pool_path for p in pools):
            pools.insert(
                0,
                StoragePool(
                    id="default_pool",
                    name="Primary Storage Pool",
                    pool_type="btrfs_raid" if parity_protected or profile == "raid0" else "single",
                    fs_type=fs_type,
                    fs_profile=profile,
                    status="HEALTHY",
                    mountpoint=adapter._pool_path,
                    total_bytes=total,
                    used_bytes=used,
                    free_bytes=free,
                    used_pct=round(used / total * 100, 1) if total > 0 else 0.0,
                    members=adapter._main_pool_members(hal_disks),
                    parity_protected=parity_protected,
                    autotrim=True,
                    compression=pool_compression(fs_type, adapter._pool_path),
                ),
            )
    elif not pools:
        place = adapter._pool_path if os.path.exists(adapter._pool_path) else "/"
        try:
            u = shutil.disk_usage(place)
            total, used, free = u.total, u.used, u.free
        except Exception:
            total, used, free = 0, 0, 0
        pools.append(
            StoragePool(
                id="system_flash",
                name=_system_disk_name(mounts, place, is_overlay),
                pool_type="os_boot",
                fs_type="overlay",
                status="HEALTHY",
                mountpoint=adapter._pool_path,
                total_bytes=total,
                used_bytes=used,
                free_bytes=free,
                used_pct=round(used / total * 100, 1) if total > 0 else 0.0,
                members=[],
                parity_protected=False,
            )
        )


def _drop_made(run: _Run, pfd: int, parent: str, nfd: int, made: str) -> None:
    """The subvolume made for a conversion (held by `nfd`), deleted by its id: never by a name
    someone could have put a link at."""
    from backend import held_subvolume

    code, out, _ = run(["btrfs", "inspect-internal", "rootid", held_path(nfd, made)])
    sid = (out or "").strip()
    if code == 0 and sid.isdigit() and sid not in ("0", "5"):
        try:  # btrfs-progs deletes by id only given a subvolume's top (DOOR-9)
            tfd, top = held_subvolume.held_top(pfd, parent)
        except OSError:
            tfd, top = os.open(".", _DIR_NOFOLLOW, dir_fd=pfd), parent  # let btrfs say why
        try:
            code, _, err = run(["btrfs", "subvolume", "delete", "--subvolid", sid, held_path(tfd, top)])
        finally:
            os.close(tfd)
        if code == 0:
            return
    logger.warning("[PAL] the subvolume made in %s for a conversion could not be removed", parent)


def _copy_share(run: _Run, held: tuple[int, str], name: str, dst: str) -> os.stat_result:
    """The share copied from itself held open into `dst` (the new subvolume's held path); returns what
    the share was (its stat), RuntimeError when the copy failed. The share is let go of at once: held
    inside the read-only mount over it, it kept that mount busy, so the hold could never be lifted
    before the swap (DOOR-10 found in a trial)."""
    pfd, parent = held
    sfd = os.open(name, _DIR_NOFOLLOW, dir_fd=pfd)
    try:
        was = os.fstat(sfd)
        code, _, err = run(
            ["cp", "-a", "--reflink=always", os.path.join(held_path(sfd, os.path.join(parent, name)), "."), dst]
        )
    finally:
        os.close(sfd)
    if code:
        raise RuntimeError(f"The files could not be copied over ({err}); nothing was changed.")
    return was


def _fill_and_swap(
    run: _Run,
    held: tuple[int, str],
    name: str,
    names: tuple[str, str],
    nfd: int,
    before_swap: Callable[[], None] | None,
) -> str:
    """convert_to_subvolume's copy and swap: the share copied into the subvolume made (held by
    `nfd`) from the share held open, then the names swapped by the parent held open (`held`: its fd
    and path), each checked to still be the folder made; on failure the subvolume made goes. Once the
    hold is lifted the share is opened again and must be the very folder copied (the read-only mount
    over it is the same folder), or nothing is swapped."""
    pfd, parent = held
    new_name, old_name = names
    path, made = os.path.join(parent, name), os.path.join(parent, new_name)
    try:
        was = _copy_share(run, held, name, held_path(nfd, made))
        if before_swap is not None:
            before_swap()
        sfd = os.open(name, _DIR_NOFOLLOW, dir_fd=pfd)
    except (OSError, RuntimeError):
        _drop_made(run, pfd, parent, nfd, made)
        raise
    try:
        try:
            if not _same(os.fstat(sfd), was):
                raise FileNotFoundError(f"{path} was replaced while it was copied; nothing was changed")
            os.rename(name, old_name, src_dir_fd=pfd, dst_dir_fd=pfd)
        except OSError:
            _drop_made(run, pfd, parent, nfd, made)
            raise
        try:
            _same_entry(pfd, new_name, nfd)
            os.rename(new_name, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            _same_entry(pfd, name, nfd)
        except OSError:
            with contextlib.suppress(OSError):
                if _same(os.lstat(name, dir_fd=pfd), os.fstat(nfd)):
                    os.rename(name, new_name, src_dir_fd=pfd, dst_dir_fd=pfd)
            os.rename(old_name, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            _drop_made(run, pfd, parent, nfd, made)
            raise
        moved = os.path.join(parent, old_name)
        _carry_changes(run, moved, held_path(sfd, moved), held_path(nfd, path))
    finally:
        os.close(sfd)
    return os.path.join(parent, old_name)
