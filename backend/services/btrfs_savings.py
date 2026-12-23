"""What compression saves on a Btrfs pool, measured when an administrator asks (later-compression).

ZFS keeps its numbers; Btrfs does not, so its pools offer "Measure savings" in Settings › Storage.
A measurement reads every file on the pool (compsize, through the host door on Kiboto OS: see
hardware/pal/btrfs_compsize.py), takes long and wakes sleeping drives, so it never starts by itself
or on a schedule. It runs in the background as a job in the Jobs centre, one at a time per pool,
and Cancel (on the pool or in Jobs) ends it. The result is kept with its date until the pool is
measured again; a measurement that fails or is cancelled keeps the one before.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import door
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

RESULTS = os.path.join(DATA_DIR, "btrfs-savings.json")  # {pool id: {at, disk_bytes, uncompressed_bytes, ratio}}
OP = "storage.btrfs_compsize"
CAN_KEEP_SECS = 600  # whether this container can measure a pool, kept like the pools' compression

_LOCK = threading.Lock()
_RUNNING: dict[str, dict[str, Any]] = {}  # pool id -> {since, stop (Event), job}
_FAILED: dict[str, dict[str, Any]] = {}  # pool id -> {at, error}: the last try, until the next
_KEPT: dict[str, Any] = {}  # "results": the file's content once read; "can:<mount>": (at, bool)


def _results_locked() -> dict[str, Any]:
    if "results" not in _KEPT:
        data = read_json(RESULTS, {})
        _KEPT["results"] = data if isinstance(data, dict) else {}
    return _KEPT["results"]


def _results() -> dict[str, Any]:
    with _LOCK:
        return dict(_results_locked())


def _sees_btrfs(mountpoint: str) -> bool:
    """Whether this process sees the pool as a Btrfs mount of its own (Companion's container)."""
    from backend.hardware import share_compression

    m = share_compression.mount_for(mountpoint) if mountpoint.startswith("/") else None
    return bool(m and m["fstype"] == "btrfs" and m["mountpoint"].rstrip("/") == mountpoint.rstrip("/"))


def can_measure(mountpoint: str) -> bool:
    """Kiboto OS measures through its root service. Companion measures in its own container, which
    needs compsize, root and the pool's own mount inside it; a Btrfs pool of the system beside it
    that the container does not see (a pool behind a merged share folder) can't be measured there."""
    if door.available():
        return True
    key = f"can:{mountpoint}"
    hit = _KEPT.get(key)
    if hit and time.monotonic() - hit[0] < CAN_KEEP_SECS:
        return hit[1]
    able = bool(shutil.which("compsize")) and os.geteuid() == 0 and _sees_btrfs(mountpoint)
    _KEPT[key] = (time.monotonic(), able)
    return able


def state_of(pool_id: str, mountpoint: str) -> dict[str, Any]:
    """What the pool's details show: the kept measurement, one under way, why the last one failed,
    and whether it can be measured here. Reads no drive."""
    out: dict[str, Any] = {"can_measure": can_measure(mountpoint)}
    with _LOCK:
        kept = _results_locked().get(pool_id)
        if isinstance(kept, dict):
            out["measured"] = {k: kept.get(k) for k in ("at", "disk_bytes", "uncompressed_bytes", "ratio")}
        run = _RUNNING.get(pool_id)
        if run:
            out["measuring"] = {"since": run["since"], "job": run["job"]}
        failed = _FAILED.get(pool_id)
        if failed:
            out["failed"] = dict(failed)
    return out


def _measure(pool_id: str, stop: threading.Event) -> dict[str, Any]:
    """Totals from compsize: in the root service where there is one, else in this process."""
    from backend.hardware.pal import btrfs_compsize

    if not door.available():
        try:
            return btrfs_compsize.measure_here(pool_id, stop.is_set)
        except btrfs_compsize.Stopped as e:
            if stop.is_set():
                raise door.DoorStopped() from e
            raise RuntimeError(str(e) or "Measurement timed out") from e
    try:
        return door.call_watched(OP, stop.is_set, pool_id=pool_id)
    except door.DoorStopped:
        raise
    except door.DoorError as e:
        raise e.as_error() from None


def start(pool_id: str, pool_name: str, owner: str | None = None, measure: Callable[..., Any] = _measure) -> str:
    """Starts measuring one pool in the background; its job id. ValueError("already_running") while
    the pool is being measured."""
    from backend.services.jobs import job_manager

    stop = threading.Event()
    with _LOCK:
        if pool_id in _RUNNING:
            raise ValueError("already_running")
        job = job_manager.register(
            "compress_measure",
            f"Compression savings of {pool_name}",
            owner=owner,
            cancel=stop.set,
            title_id="jobs.compress_measure",
            title_params={"pool": pool_name},
        )
        _RUNNING[pool_id] = {"since": time.time(), "stop": stop, "job": job.id}
        _FAILED.pop(pool_id, None)

    def run() -> None:
        status, error = "done", None
        try:
            totals = measure(pool_id, stop)
            entry = {
                "at": time.time(),
                **{k: totals[k] for k in ("disk_bytes", "uncompressed_bytes", "ratio")},
            }
            with _LOCK:
                results = dict(_results_locked())
                results[pool_id] = entry
                atomic_write_json(RESULTS, results)
                _KEPT["results"] = results
        except door.DoorStopped:
            status = "cancelled"
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as e:  # told on the pool and in Jobs
            status, error = "error", str(e) or e.__class__.__name__
            logger.warning("[Savings] measuring %s failed: %s", pool_id, error)
        finally:
            with _LOCK:
                _RUNNING.pop(pool_id, None)
                if error:
                    _FAILED[pool_id] = {"at": time.time(), "error": error[:200]}
            job_manager.finish(job.id, status=status, error=error)

    threading.Thread(target=run, name=f"compress-measure-{pool_id}", daemon=True).start()
    return job.id


def cancel(pool_id: str) -> bool:
    """Ends the pool's measurement under way (its program is ended by its process id); False when none runs."""
    with _LOCK:
        run = _RUNNING.get(pool_id)
    if not run:
        return False
    run["stop"].set()
    return True
