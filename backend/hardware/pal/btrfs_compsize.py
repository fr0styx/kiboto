"""What compression saves on a Btrfs pool, measured on demand with compsize (later-compression).

Btrfs keeps no running total of it: compsize reads the extents of every file on the pool, which
takes long on a large pool and wakes sleeping drives. So it runs only when an administrator asks
(Settings › Storage, "Measure savings"), never by itself, and here only as the host door's
storage.btrfs_compsize (ADR 0006): its one argument is a pool id, which is looked up here; the
mount point is never taken from the caller. compsize runs at the lowest CPU and disk priority, for
at most LIMIT_SECS, one at a time per pool, and is ended by its process id when the caller goes
away (Cancel closes the connection) or the time runs out. Only the totals come back.

Companion runs measure_here in its own process (no door), where the container sees the pool.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger

LIMIT_SECS = 2 * 3600  # a walk over every file of a large pool of slow drives
LOOK_EVERY = 1.0  # seconds between two looks whether the caller went away
COMPSIZE = "compsize"

_LOCK = threading.Lock()
_RUNNING: set[str] = set()  # pools measured now, in this process


class Stopped(RuntimeError):
    """The measurement was ended before it finished: Cancel, or its time ran out."""


def command(mount: str) -> list[str]:
    """compsize with byte counts (-b) on one filesystem only (-x), at idle CPU and disk priority."""
    return ["nice", "-n", "19", "ionice", "-c", "3", COMPSIZE, "-b", "-x", mount]


def parse(out: str) -> dict[str, Any]:
    """The totals of `compsize -b` output: bytes on the drives, bytes before compression, and the
    ratio between them. compsize's TOTAL line reads "TOTAL <pct>% <disk> <uncompressed> <referenced>"."""
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "TOTAL":
            try:
                disk, plain = int(parts[2]), int(parts[3])
            except ValueError:
                break
            if disk < 0 or plain < 0:
                break
            return {
                "disk_bytes": disk,
                "uncompressed_bytes": plain,
                "ratio": round(plain / disk, 2) if disk else 1.0,
            }
    raise RuntimeError("compsize gave no totals")


def _mount_of(pool_id: str) -> str:
    """The pool's own Btrfs mount point, from the live pool list and the kernel's mounts."""
    from backend.hardware import share_compression
    from backend.hardware.pal import btrfs_maintenance

    mount = btrfs_maintenance.mount_of(pool_id)
    m = share_compression.mount_for(mount)
    if not m or m["fstype"] != "btrfs" or (m["mountpoint"].rstrip("/") or "/") != (mount.rstrip("/") or "/"):
        raise ValueError(f"Pool {pool_id} is not a mounted Btrfs pool.")
    if (mount.rstrip("/") or "/") == "/":
        raise ValueError("The system disk is not measured.")
    return mount


def _no_one_left() -> bool:
    return False


def measure_here(
    pool_id: str,
    gone: Callable[[], bool] = _no_one_left,
    *,
    mount_of: Callable[[str], str] = _mount_of,
    limit: float = LIMIT_SECS,
    every: float = LOOK_EVERY,
) -> dict[str, Any]:
    """Measures one pool and returns {disk_bytes, uncompressed_bytes, ratio}. Stopped when `gone()`
    says the caller left or `limit` seconds passed; ValueError for a pool that is not a mounted Btrfs
    pool or is measured already; RuntimeError when compsize is missing or fails."""
    mount = mount_of(pool_id)
    if not shutil.which(COMPSIZE):
        raise RuntimeError("The compsize program is not installed.")
    with _LOCK:
        if pool_id in _RUNNING:
            raise ValueError("This pool is being measured already.")
        _RUNNING.add(pool_id)
    try:
        return _run(command(mount), gone, limit, every)
    finally:
        with _LOCK:
            _RUNNING.discard(pool_id)


def _run(cmd: list[str], gone: Callable[[], bool], limit: float, every: float) -> dict[str, Any]:
    proc = subprocess.Popen(  # noqa: S603  a fixed program; the mount point was looked up here
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    end = time.monotonic() + limit
    while True:
        try:
            out, err = proc.communicate(timeout=every)
            break
        except subprocess.TimeoutExpired:
            cancelled = gone()
            if cancelled or time.monotonic() >= end:
                proc.kill()  # this very process, by its id: nice and ionice run compsize in their place
                proc.communicate()
                why = "it was cancelled" if cancelled else "it took longer than allowed"
                logger.info("[compsize] pid %s ended: %s", proc.pid, why)
                raise Stopped(f"The measurement was stopped: {why}.") from None
    if proc.returncode != 0 and "no files" in (err or "").lower():
        return {"disk_bytes": 0, "uncompressed_bytes": 0, "ratio": 1.0}  # an empty pool: nothing to save
    if proc.returncode != 0:
        logger.warning("[compsize] exited %s: %s", proc.returncode, (err or "").strip()[-300:])
        raise RuntimeError(f"compsize could not measure this pool (exit {proc.returncode}).")
    return parse(out)
