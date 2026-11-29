"""OS Boot Environments & Root Resilience Inspection (Batch 5.1).

Provides:
- Zero-wake root filesystem layout detection (ZFS, Btrfs, ext4; RAID1 mirror & LUKS root status).
- Listing and atomic creation of pre-upgrade OS root snapshots (`kiboto-pre-<version>-<stamp>`)
  on ZFS or Btrfs root filesystems with bounded retention (`MAX_BOOT_ENVS = 5`).
- Detection of offline ISO bundle cache (`/var/cache/kiboto/offline`).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import HOST_PROC, logger

BOOT_ENV_PREFIX = "kiboto-pre-"
MAX_BOOT_ENVS = 5
OFFLINE_CACHE_DIR = "/var/cache/kiboto/offline"
_SAFE_TAG_RE = re.compile(r"^[a-zA-Z0-9._-]{1,48}$")


def _read_proc_mounts() -> str:
    for path in (os.path.join(HOST_PROC, "mounts"), "/proc/mounts"):
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                return f.read()
        except OSError:
            continue
    return ""


def _read_mdstat() -> str:
    for path in (os.path.join(HOST_PROC, "mdstat"), "/proc/mdstat"):
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                return f.read()
        except OSError:
            continue
    return ""


def detect_root_layout(
    *,
    mounts_text: str | None = None,
    mdstat_text: str | None = None,
) -> dict[str, Any]:
    """Inspect root mount (`/`) filesystem type, mirror redundancy, and LUKS encryption."""
    raw = _read_proc_mounts() if mounts_text is None else mounts_text
    root_source = ""
    root_fs = "unknown"
    root_opts = ""
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] == "/":
            root_source, root_fs, root_opts = parts[0], parts[2], parts[3]
            if root_fs != "rootfs":
                break

    md = _read_mdstat() if mdstat_text is None else mdstat_text
    encrypted_root = root_source.startswith("/dev/mapper/") or "crypt" in root_source.lower()
    mirrored = (
        root_source.startswith("/dev/md")
        or ("raid1" in md.lower() and (root_source.startswith("/dev/md") or encrypted_root))
        or "raid1" in root_opts.lower()
    )
    supports_boot_envs = root_fs in ("zfs", "btrfs")
    return {
        "root_fs": root_fs,
        "root_source": root_source,
        "mirrored": mirrored,
        "encrypted_root": encrypted_root,
        "supports_boot_envs": supports_boot_envs,
    }


def _default_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    from backend import machine_key

    rc, out, err = machine_key.run(cmd)
    if rc != 0:
        raise subprocess.CalledProcessError(rc, cmd, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr=err)


def list_boot_environments(
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    btrfs_snap_dir: str = "/.snapshots",
) -> list[dict[str, str]]:
    """List Kiboto pre-upgrade OS boot environment snapshots newest-first."""
    info = detect_root_layout() if layout is None else layout
    fs = info.get("root_fs")
    runner = run_fn or _default_run
    out: list[dict[str, str]] = []

    if fs == "zfs":
        dataset = str(info.get("root_source") or "")
        zfs_bin = shutil.which("zfs") or "/usr/sbin/zfs"
        if not dataset:
            return []
        try:
            res = runner([zfs_bin, "list", "-H", "-t", "snapshot", "-o", "name,creation", "-S", "creation", dataset])
            for line in (res.stdout or "").splitlines():
                parts = line.split("\t", 1)
                snap_full = parts[0].strip()
                snap_name = snap_full.split("@", 1)[1] if "@" in snap_full else snap_full
                if snap_name.startswith(BOOT_ENV_PREFIX):
                    out.append(
                        {
                            "name": snap_name,
                            "target": snap_full,
                            "created": parts[1].strip() if len(parts) > 1 else "",
                            "fs": "zfs",
                        }
                    )
        except (OSError, subprocess.SubprocessError):
            logger.debug("boot_environments: zfs list failed", exc_info=True)
    elif fs == "btrfs":
        try:
            if os.path.isdir(btrfs_snap_dir):
                for entry in sorted(os.listdir(btrfs_snap_dir), reverse=True):
                    if entry.startswith(BOOT_ENV_PREFIX):
                        full = os.path.join(btrfs_snap_dir, entry)
                        out.append({"name": entry, "target": full, "created": "", "fs": "btrfs"})
        except OSError:
            logger.debug("boot_environments: btrfs snapshot dir unreadable", exc_info=True)
    return out


def create_pre_upgrade_snapshot(
    target_version: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    btrfs_snap_dir: str = "/.snapshots",
    now: float | None = None,
) -> dict[str, Any]:
    """Create an atomic read-only pre-upgrade OS boot snapshot on ZFS or Btrfs roots."""
    clean_ver = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(target_version or "upgrade").strip()).strip("-") or "upgrade"
    if not _SAFE_TAG_RE.fullmatch(clean_ver):
        clean_ver = clean_ver[:48]
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() if now is None else now))
    snap_name = f"{BOOT_ENV_PREFIX}{clean_ver}-{stamp}"

    info = detect_root_layout() if layout is None else layout
    fs = info.get("root_fs")
    runner = run_fn or _default_run

    if fs == "zfs":
        dataset = str(info.get("root_source") or "")
        if not dataset:
            return {"ok": False, "skipped": True, "reason": "unknown_zfs_root"}
        zfs_bin = shutil.which("zfs") or "/usr/sbin/zfs"
        target = f"{dataset}@{snap_name}"
        runner([zfs_bin, "snapshot", target])
        existing = list_boot_environments(layout=info, run_fn=runner)
        pruned: list[str] = []
        for old in existing[MAX_BOOT_ENVS:]:
            runner([zfs_bin, "destroy", old["target"]])
            pruned.append(old["name"])
        return {"ok": True, "name": snap_name, "target": target, "fs": "zfs", "pruned": pruned}

    if fs == "btrfs":
        btrfs_bin = shutil.which("btrfs") or "/usr/bin/btrfs"
        os.makedirs(btrfs_snap_dir, exist_ok=True)
        target = os.path.join(btrfs_snap_dir, snap_name)
        runner([btrfs_bin, "subvolume", "snapshot", "-r", "/", target])
        existing = list_boot_environments(layout=info, run_fn=runner, btrfs_snap_dir=btrfs_snap_dir)
        pruned = []
        for old in existing[MAX_BOOT_ENVS:]:
            runner([btrfs_bin, "subvolume", "delete", old["target"]])
            pruned.append(old["name"])
        return {"ok": True, "name": snap_name, "target": target, "fs": "btrfs", "pruned": pruned}

    return {"ok": False, "skipped": True, "reason": f"unsupported_root_fs:{fs}"}


def boot_environment_status(
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    offline_cache_dir: str = OFFLINE_CACHE_DIR,
) -> dict[str, Any]:
    """Return structured OS root resilience and boot environment snapshot status."""
    info = detect_root_layout() if layout is None else layout
    snaps = list_boot_environments(layout=info, run_fn=run_fn) if info.get("supports_boot_envs") else []
    return {
        **info,
        "max_boot_envs": MAX_BOOT_ENVS,
        "snapshots": snaps,
        "offline_cache_present": os.path.isdir(offline_cache_dir),
    }
