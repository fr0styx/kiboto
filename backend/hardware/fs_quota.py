"""Quotas the filesystem itself enforces (FEAT-10, REL-19).

A limit Kiboto only checks on its own uploads doesn't stop SMB, NFS or WebDAV. Where the
filesystem can hold it, the limit is set there:

    btrfs   a subvolume's quota group (btrfs qgroup limit)
    ZFS     a dataset's refquota
    XFS     a project quota on the folder (xfs_quota), when the volume is mounted with prjquota
    ext4    a project quota on the folder (chattr -p/+P and setquota -P), when the volume has the
            project feature and is mounted with prjquota, and e2fsprogs and quota are installed
            (the standalone OS image; the container image leaves them out for its size budget)

Anything else (ext4 without project quotas, Unraid's /mnt/user, network mounts) stays advisory:
Kiboto checks its own uploads and says so. Each answer says which it is and why.
"""

from __future__ import annotations

import os
import subprocess
import zlib
from collections.abc import Callable
from typing import Any

from backend.hardware.share_compression import mount_for
from backend.proc import run_bounded


def _call(run: Callable, cmd: list[str], timeout: float = 20) -> subprocess.CompletedProcess:
    try:
        return run(cmd, timeout=timeout, capture_output=True, text=True)
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


def _result(enforced: bool, method: str | None, reason: str = "") -> dict[str, Any]:
    return {"enforced": enforced, "method": method, "reason": reason}


def project_id(path: str) -> int:
    """A stable project id for a folder (10000-999999), for XFS and ext4 project quotas."""
    return 10000 + zlib.crc32(os.path.realpath(path).encode()) % 990000


def _btrfs(path: str, limit: int, run: Callable) -> dict[str, Any]:
    """A subvolume's limit (STORAGE-5). Quotas are turned on for the pool only when a folder gets a
    limit, never for a folder without one: quota accounting slows every write and delete on the
    whole pool. Simple quotas (squota: kernel and btrfs-progs 6.7 or later) where supported, as they
    cost far less; they count only what is written once they are on, so a folder that was full
    before can go over its limit by that much. Full quota groups where they are not. Taking the
    last limit off clears that folder's limit and leaves quotas on for the pool: turning them off
    would drop the counting of every other subvolume, and a later limit would start from nothing."""
    if _call(run, ["btrfs", "subvolume", "show", path]).returncode != 0:
        return _result(False, None, "This folder is not a btrfs subvolume, so btrfs can't limit it on its own.")
    quotas_on = _call(run, ["btrfs", "qgroup", "show", path]).returncode == 0
    if not limit and not quotas_on:
        return _result(True, "btrfs-qgroup")  # no limit to hold, and none is turned on for it
    if not quotas_on and _call(run, ["btrfs", "quota", "enable", "--simple", path]).returncode != 0:
        _call(run, ["btrfs", "quota", "enable", path])  # btrfs-progs or a kernel without simple quotas
    res = _call(run, ["btrfs", "qgroup", "limit", str(limit) if limit else "none", path])
    if res.returncode != 0:
        return _result(False, None, f"btrfs refused the limit: {(res.stderr or '').strip()[:200]}")
    return _result(True, "btrfs-qgroup")


PERSON_UIDS = range(1000, 60000)  # people's own accounts (Kiboto OS); not root, system or the file server's


def _zfs(path: str, dataset: str, own: bool, limit: int, run: Callable) -> dict[str, Any]:
    if not own:
        # a person's folder inside a larger dataset (a home in the pool's homes folder): ZFS limits what
        # that person's account writes in the dataset, which also holds over the network
        try:
            uid = os.stat(path).st_uid
        except OSError:
            uid = -1
        if uid not in PERSON_UIDS:
            return _result(False, None, f"This folder is inside the ZFS dataset {dataset}; ZFS limits whole datasets.")
        res = _call(run, ["zfs", "set", f"userquota@{uid}={limit if limit else 'none'}", dataset])
        if res.returncode != 0:
            return _result(False, None, f"ZFS refused the limit: {(res.stderr or '').strip()[:200]}")
        return _result(True, "zfs-userquota")
    res = _call(run, ["zfs", "set", f"refquota={limit if limit else 'none'}", dataset])
    if res.returncode != 0:
        return _result(False, None, f"ZFS refused the limit: {(res.stderr or '').strip()[:200]}")
    return _result(True, "zfs-refquota")


def _xfs(path: str, mountpoint: str, options: str, limit: int, run: Callable) -> dict[str, Any]:
    if not any(o in options.split(",") for o in ("prjquota", "pquota", "pqnoenforce")):
        return _result(False, None, "This XFS volume is mounted without project quotas (prjquota).")
    pid = project_id(path)
    steps = [
        ["xfs_quota", "-x", "-c", f"project -s -p {path} {pid}", mountpoint],
        ["xfs_quota", "-x", "-c", f"limit -p bhard={limit if limit else 0} {pid}", mountpoint],
    ]
    for cmd in steps:
        res = _call(run, cmd)
        if res.returncode != 0:
            return _result(
                False, None, f"xfs_quota refused the limit: {(res.stderr or res.stdout or '').strip()[:200]}"
            )
    return _result(True, "xfs-project")


def _ext4(path: str, mountpoint: str, options: str, limit: int, run: Callable) -> dict[str, Any]:
    if "prjquota" not in options.split(","):
        return _result(False, None, "This ext4 volume is mounted without project quotas (prjquota).")
    pid = project_id(path)
    blocks_kib = -(-limit // 1024) if limit else 0  # setquota counts 1 KiB blocks
    steps = [
        ["chattr", "-R", "-p", str(pid), "+P", path],  # the folder and what is in it join the project
        ["setquota", "-P", str(pid), "0", str(blocks_kib), "0", "0", mountpoint],
    ]
    for cmd in steps:
        res = _call(run, cmd)
        if res.returncode == 127:
            return _result(False, None, f"{cmd[0]} isn't installed here, so ext4 can't limit the folder on its own.")
        if res.returncode != 0:
            return _result(False, None, f"{cmd[0]} refused the limit: {(res.stderr or res.stdout or '').strip()[:200]}")
    return _result(True, "ext4-project")


def apply(
    path: str,
    limit_bytes: int,
    run: Callable = run_bounded,
    mounts: list[dict[str, str]] | None = None,
    person_quota: bool = True,
) -> dict[str, Any]:
    """Sets (or with 0 clears) the filesystem's own limit on a folder. Never raises. `person_quota`
    False: a folder inside a larger ZFS dataset is not limited through its owner's quota (that is
    for a person's own folder; for a shared folder it would limit the person everywhere, B14)."""
    if not os.path.isdir(path):
        return _result(False, None, "The folder doesn't exist.")
    m = mount_for(path, mounts)
    fs = m["fstype"] if m else ""
    limit = max(0, int(limit_bytes or 0))
    if fs == "btrfs":
        return _btrfs(path, limit, run)
    if fs == "zfs" and m:
        own = os.path.realpath(path).rstrip("/") == (m["mountpoint"].rstrip("/") or "/")
        if not own and not person_quota:
            return _result(
                False, None, f"This folder is inside the ZFS dataset {m['device']}; ZFS limits whole datasets."
            )
        return _zfs(path, m["device"], own, limit, run)
    if fs == "xfs" and m:
        return _xfs(path, m["mountpoint"], m["options"], limit, run)
    if fs == "ext4" and m and "prjquota" in m["options"].split(","):
        return _ext4(path, m["mountpoint"], m["options"], limit, run)
    label = {
        "fuse.shfs": "Unraid's user shares",
        "ext4": "ext4 here",
        "nfs": "a network mount",
        "nfs4": "a network mount",
        "cifs": "a network mount",
    }
    where = label.get(fs, fs or "this filesystem")
    return _result(False, None, f"{where} can't enforce a folder limit; Kiboto checks its own uploads.")


def zfs_child_dataset(
    parent: str, name: str, run: Callable = run_bounded, mounts: list[dict[str, str]] | None = None
) -> str | None:
    """Creates <dataset of parent>/<name> when parent is itself a ZFS dataset's mount point, so a
    person's home can carry its own refquota. Returns the new folder, or None when not ZFS."""
    m = mount_for(parent, mounts)
    if not m or m["fstype"] != "zfs":
        return None
    if os.path.realpath(parent).rstrip("/") != (m["mountpoint"].rstrip("/") or "/"):
        return None
    if _call(run, ["zfs", "create", f"{m['device']}/{name}"]).returncode != 0:
        return None
    return os.path.join(parent, name)
