"""Each video's picture size and length, for the facts on a show's page: the resolution chip
("1080p") and an episode's length before anyone played it.

Written only while Kib's indexer reads a video anyway (rag_engine_indexing, right after it
fingerprinted the file, so its drive is awake), never by a pass of its own: nothing here wakes a
drive. Only the file's headers are read (PyAV opens the container, no frame is decoded). Read back
by the size and modification time the index holds, so a video changed since then, or one read
before this was kept, has no size until the indexer reads it again. Nothing is kept for a video in
an encrypted folder (NSEC-3). The rows live in the Videos database beside the first-seen times
(watch_progress.connect).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("kiboto.video_sizes")

# the long and the short side a picture needs at least for each name (a 2.39:1 film of 1920 x 800 is
# 1080p, so is a phone's portrait clip of 1080 x 1920)
LABELS = (("4K", 3800, 2000), ("1440p", 2500, 1400), ("1080p", 1900, 1000), ("720p", 1260, 700), ("SD", 700, 460))


def read(path: str) -> tuple[int, int, float] | None:
    """(width, height, seconds) from the file's headers, or None when it is not a video PyAV reads."""
    import av
    from av.error import FFmpegError

    from backend.services.media_info import main_video

    try:
        with av.open(path, "r") as container:
            s = main_video(container)
            ctx = getattr(s, "codec_context", None)
            w, h = int(getattr(ctx, "width", 0) or 0), int(getattr(ctx, "height", 0) or 0)
            secs = container.duration / 1_000_000 if container.duration else 0.0
    except (FFmpegError, OSError, ValueError, UnicodeDecodeError):
        logger.debug("[Videos] no picture size read", exc_info=True)
        return None
    return (w, h, round(float(secs), 1)) if w > 0 and h > 0 else None


def remember(
    path: str, size: int, mtime_ns: int, reader: Callable[[str], tuple[int, int, float] | None] = read
) -> bool:
    """Keeps the size and length of a video the indexer is reading now; False when none was kept."""
    from backend.encrypted_places import inside_encrypted
    from backend.services import watch_progress

    if inside_encrypted(path):
        return False
    got = reader(path)
    if not got:
        return False
    try:
        conn = watch_progress.connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO video_sizes (path, size, mtime_ns, w, h, secs) VALUES (?, ?, ?, ?, ?, ?)",
                (path, int(size), int(mtime_ns), *got),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("[Videos] the picture size could not be kept", exc_info=True)
        return False
    return True


def known(current: set[str] | None = None) -> dict[str, tuple[int, int, int, int, float]]:
    """Every kept size: path -> (size, mtime_ns, width, height, seconds). With `current` (the paths
    the index holds now), rows of videos long gone from the index are dropped."""
    from backend.services import watch_progress

    try:
        conn = watch_progress.connect()
        try:
            rows: dict[str, tuple[int, int, int, int, float]] = {
                r[0]: (int(r[1]), int(r[2]), int(r[3]), int(r[4]), float(r[5] or 0))
                for r in conn.execute("SELECT path, size, mtime_ns, w, h, secs FROM video_sizes")
            }
            if current is not None and len(rows) > 2 * len(current) + 1000:
                conn.executemany("DELETE FROM video_sizes WHERE path = ?", [(p,) for p in rows if p not in current])
                conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("[Videos] the picture sizes could not be read", exc_info=True)
        return {}
    return rows


def kept_for(paths: list[str]) -> dict[str, tuple[int, int, float]]:
    """The kept (size, mtime_ns, seconds) of these paths only, for a short list such as Files'
    recent files (filescv-f); the database only, no file is opened."""
    from backend.services import watch_progress

    wanted = sorted({p for p in paths if p})[:500]
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    try:
        conn = watch_progress.connect()
        try:
            rows = conn.execute(f"SELECT path, size, mtime_ns, secs FROM video_sizes WHERE path IN ({marks})", wanted)
            return {r[0]: (int(r[1]), int(r[2]), float(r[3] or 0)) for r in rows}
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("[Videos] the kept lengths could not be read", exc_info=True)
        return {}


def matching(entry: dict[str, Any], kept: dict[str, tuple]) -> tuple[int, int, float] | None:
    """The kept (width, height, seconds) of an index entry, only when the file is still the one read."""
    row = kept.get(entry.get("path") or "")
    if not row or row[0] != entry.get("size") or row[1] != entry.get("mtime_ns"):
        return None
    return int(row[2]), int(row[3]), float(row[4] or 0)


def label(w: int | None, h: int | None) -> str:
    """ "1080p", "4K"…; '' for a small or unknown picture."""
    if not w or not h:
        return ""
    long, short = max(w, h), min(w, h)
    for name, need_long, need_short in LABELS:
        if long >= need_long or short >= need_short:
            return name
    return ""
