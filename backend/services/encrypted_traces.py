"""Names of files inside encrypted folders that were kept before NSEC-3 reached the media caches
and watch progress (FM-1), forgotten once after the upgrade.

Since then nothing new is written (encrypted_places.inside_encrypted gates each cache). What older versions
left stays until size pruning, so the first media sweep after a start does this once:

- watch progress keeps each place, with only the encrypted folder as its path
  (watch_progress.forget_encrypted_names);
- the seek-preview sheets, subtitle tracks and kept converted copies made before this start are
  removed. Their names are hashes of the path, so the ones of encrypted folders can't be picked
  out; they are made again by themselves when a film is played.

A marker in the data folder records that it ran. Running it again changes nothing; the log says
how many places and cache entries went, never their names.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import time

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json

MARKER = ".encrypted-traces-fm1"
# the caches keyed by a file's path: trickplay.cache_dir(), subtitles.cache_dir(), video_compat.cache_dir()
CACHES = ("trickplay", "subs", "video")
_done: list[bool] = []


def _marker() -> str:
    return os.path.join(config.DATA_DIR, MARKER)


def cache_dirs() -> list[str]:
    return [os.path.join(config.DATA_DIR, "cache", name) for name in CACHES]


def _clear(folder: str, before: float) -> int:
    """Removes what `folder` held before `before` (a copy being made now stays); returns how many."""
    removed = 0
    try:
        entries = list(os.scandir(folder))
    except FileNotFoundError:
        return 0
    for entry in entries:
        try:
            if entry.stat(follow_symlinks=False).st_mtime >= before:
                continue
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
            removed += 1
        except FileNotFoundError:
            continue
    return removed


def forget_once(before: float | None = None) -> dict[str, int] | None:
    """Forgets the names once (see above); None when it ran before. `before`: cache entries older
    than this go (default: when this process started)."""
    if _done or os.path.exists(_marker()):
        _done.append(True)
        return None
    if before is None:
        from backend.state import Z_STATE

        before = Z_STATE.boot_time
    from backend.services import watch_progress

    try:
        places = watch_progress.forget_encrypted_names()
    except sqlite3.Error as e:
        logger.warning("[Media] Watch progress could not be cleaned of encrypted folders' names: %s", e)
        return None  # asked again at the next sweep
    entries = sum(_clear(folder, before) for folder in cache_dirs())
    atomic_write_json(_marker(), {"at": time.time(), "places": places, "cache_entries": entries})
    _done.append(True)
    logger.info(
        "[Media] Names inside encrypted folders forgotten: %d watch places changed, %d cache entries removed",
        places,
        entries,
    )
    return {"places": places, "cache_entries": entries}
