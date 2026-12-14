"""Pause and Resume of a pool's scrub from Jobs (jobscv-b), only where the file system keeps its
place: ZFS (`zpool scrub -p`, then `zpool scrub` goes on) and btrfs (`btrfs scrub cancel`, then
`btrfs scrub resume`). The storage layer runs the commands (trigger_scrub, through the host door
where it runs); nothing here asks a drive anything.

btrfs shows a paused scrub as cancelled, so the pools paused from Jobs are remembered in the data
folder: Jobs shows those as paused, with Resume, and not every scrub someone stopped for good.
"""

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

BTRFS_STOPPED = ("aborted", "canceled", "cancelled", "interrupted")


def _file() -> str:
    return os.path.join(config.DATA_DIR, "scrub_paused.json")


def held() -> set[str]:
    """The pools whose scrub was paused from Jobs and not resumed yet."""
    data = read_json(_file(), [])
    return {str(p) for p in data} if isinstance(data, list) else set()


def _note(pool: str, on: bool) -> None:
    with locked_json(_file()):
        pools = held()
        (pools.add if on else pools.discard)(pool)
        atomic_write_json(_file(), sorted(pools))


def pause(pool: str, on: bool, adapter: Any = None) -> bool:
    """Pauses (`on`) or resumes the scrub of `pool`; False where the storage layer can't or refused."""
    if adapter is None:
        from backend.hardware.pal_storage import get_storage_platform

        adapter = get_storage_platform()
    if not getattr(adapter, "SCRUB_PAUSE", False):
        return False
    try:
        res = adapter.trigger_scrub(pool_id=pool, action="pause" if on else "resume")
    except (LookupError, OSError, RuntimeError, ValueError) as e:
        logger.warning("[Jobs] The scrub of %s could not be %s: %s", pool, "paused" if on else "resumed", e)
        return False
    ok = isinstance(res, dict) and res.get("status") in ("paused", "resumed")
    if ok:
        _note(pool, on)
    return ok
