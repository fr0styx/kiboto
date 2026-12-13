"""Scheduled copies wait while their drives sleep (replication, backup jobs, off-site backups).

A run reads its source (and writes a target on this machine), so it would wake sleeping drives. As
snapshot schedules already do (snapshot_service.drives_asleep), a run whose drives are known to be
asleep waits: it is marked as waiting and starts as soon as they are awake, at the next minute's
look. One whose last good run is older than max(3 × its interval, a day) runs anyway, so a copy
never falls far behind because the drives happen to sleep at its hour.

The check asks without waking anything (rag_standby.is_backing_disk_in_standby: the kernel's and
SMART's cached spin state, never a read of the drive); a drive that can't be placed counts as awake,
so a run is never skipped for good."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from typing import Any

from backend.config import logger

DAY = 86400
_WAITING: set[str] = set()
_LOCK = threading.Lock()


def path_asleep(path: str) -> bool:
    """True only when the drive(s) under `path` are known to be asleep (asked without waking them)."""
    if not path:
        return False
    try:
        from backend.hardware import power_state
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(path, unknown=power_state.CHECK))
    except (ImportError, OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Schedules] standby check for %s failed", path, exc_info=True)
        return False


def pool_path(pool_id: str, adapter: Any = None) -> str:
    """Where a pool is mounted ("" when that can't be told)."""
    try:
        if adapter is None:
            from backend.hardware.pal_storage import get_storage_platform

            adapter = get_storage_platform()
        return str(adapter.get_pool_path(pool_id) or "")
    except (ImportError, OSError, ValueError, RuntimeError, AttributeError, KeyError):
        logger.debug("[Schedules] no path for pool %s", pool_id, exc_info=True)
        return ""


def overdue(last_success: float | None, since: float | None, interval: float, now: float) -> bool:
    """Whether a job has gone so long without a good run that it runs even with its drives asleep:
    more than max(3 × interval, a day) since its last success (or since it was made, never yet)."""
    base = float(last_success or since or 0)
    return base > 0 and now - base > max(3 * float(interval), DAY)


def waiting(key: str) -> bool:
    """Whether a run was held back for sleeping drives and is still owed."""
    with _LOCK:
        return key in _WAITING


def waiting_keys() -> list[str]:
    """Every run held back for sleeping drives and still owed (Jobs lists them as waiting)."""
    with _LOCK:
        return sorted(_WAITING)


def done_waiting(key: str) -> None:
    with _LOCK:
        _WAITING.discard(key)


def hold(
    key: str,
    paths: Iterable[str],
    last_success: float | None,
    since: float | None,
    interval: float,
    now: float,
    asleep: Callable[[str], bool] | None = None,
) -> bool:
    """True when a due run should wait: one of its drives sleeps and it is not overdue. The run is
    then marked as owed (waiting) and starts at the first look that finds the drives awake."""
    asleep = asleep or path_asleep
    sleeping = next((p for p in paths if p and asleep(p)), "")
    if sleeping and not overdue(last_success, since, interval, now):
        with _LOCK:
            fresh = key not in _WAITING
            _WAITING.add(key)
        if fresh:
            logger.info("[Schedules] %s waits: the drives under %s are asleep", key, sleeping)
        return True
    if sleeping:
        logger.info("[Schedules] %s runs although its drives sleep: no good run for too long", key)
    done_waiting(key)
    return False
