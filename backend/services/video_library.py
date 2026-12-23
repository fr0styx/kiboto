"""The Videos app's home: Continue watching, Recently added, the person's video folders and a
search by name.

Everything here is read from records Kiboto already keeps: Kib's file index (indexed_files, the
rows whose modality is "video") and the watch-progress database. No folder is listed and no video
is opened, so opening the app never wakes a sleeping drive. A video's poster comes from the
picture cache alone while its drive sleeps (known by the size and time the index holds); the
poster route makes one only for an awake drive.

The sections (films, TV shows, home videos), show pages and lists build on this in video_catalog.py
and video_sections.py. Still not a metadata library: no scraping, no catalogue of film details.
Jellyfin is the app for that.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from backend.config import logger

VIDEO_EXTS = (
    ".mp4",
    ".m4v",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
    ".m2ts",
    ".mts",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".ogv",
)
POSTER_SIZE = 360
FALLBACK_SIZES = (360, 256)  # the poster size, then File Explorer's thumbnail size (often cached already)

Readable = Callable[[str], bool]
Where = tuple[str, list[Any]]  # an access rule on indexed_files, as SQL and its parameters
EVERYONE: Where = ("1=1", [])


def access_clause(principal: Any, alias: str = "") -> Where:
    """The index's own access rule for this person (the shares, homes and grants they may read), so
    the newest rows read are rows they may open: a person who sees few folders still gets a full
    list. The per-path check afterwards stays the final word."""
    from backend.services.rag_engine_search import RagSearchMixin

    sql, params = RagSearchMixin._build_rbac_clause(principal, alias)
    return sql, list(params)


def _index_conn() -> Any:
    """A read-only connection to Kib's index when it is already open; None otherwise (never starts one)."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE
        if engine is None or not os.path.exists(engine.db_path):
            return None
        pooled = getattr(engine, "open_ro_pooled", None)
        return pooled(need_vec=False) if callable(pooled) else engine._get_conn(readonly=True)
    except (sqlite3.Error, OSError, AttributeError):
        logger.debug("[Videos] the index could not be opened", exc_info=True)
        return None


def index_path() -> str:
    """Where Kib's index lives ("" while no index is open)."""
    from backend.services import rag_engine

    engine = rag_engine._RAG_ENGINE
    return str(getattr(engine, "db_path", "") or "") if engine is not None else ""


def indexed() -> bool:
    conn = _index_conn()
    if conn is None:
        return False
    conn.close()
    return True


def _rows(sql: str, params: tuple) -> list[tuple]:
    conn = _index_conn()
    if conn is None:
        return []
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error:
        logger.debug("[Videos] an index query failed", exc_info=True)
        return []
    finally:
        conn.close()


def index_facts(paths: list[str]) -> dict[str, tuple[int, int]]:
    """The size and modification time Kib's index holds for each of these files (none for a file
    it does not hold, or while no index is open): what tells a kept fact still belongs to the file."""
    wanted = sorted({p for p in paths if p})[:500]
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    rows = _rows(
        f"SELECT canonical_path, size_bytes, mtime_ns FROM indexed_files WHERE canonical_path IN ({marks})",
        tuple(wanted),
    )
    return {str(r[0]): (int(r[1] or 0), int(r[2] or 0)) for r in rows}


def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS


def _left_out(path: str) -> bool:
    """Hidden files and folders, Recycle Bins, app folders and encrypted folders are not shown."""
    from backend.encrypted_places import inside_encrypted
    from backend.fsutil import is_protected

    hidden = any(part.startswith(".") for part in path.split("/") if part)
    return hidden or is_protected(path) or inside_encrypted(path, resolve=False)


def poster_url(path: str, mtime_ns: int | None = None) -> str:
    params: dict[str, Any] = {"path": path}
    if mtime_ns:
        params["v"] = format(int(mtime_ns), "x")
    return "/api/videos/poster?" + urlencode(params)


def backdrop_url(path: str, mtime_ns: int | None = None) -> str:
    params: dict[str, Any] = {"path": path, "kind": "backdrop"}
    if mtime_ns:
        params["v"] = format(int(mtime_ns), "x")
    return "/api/videos/poster?" + urlencode(params)


def places(user: str) -> dict[str, dict[str, Any]]:
    """The person's places in videos, by the path each was last played from, with their newer marks
    (watched, not watched, off Continue watching) applied; a video only marked has a place at 0
    (database only)."""
    from backend.services import watch_progress

    out: dict[str, dict[str, Any]] = {}
    for p in watch_progress.places(user):  # newest first: the newest place of a path wins
        out.setdefault(p["path"], p)
    for path, mark in watch_progress.marks_for(user).items():
        start = {"path": path, "position": 0.0, "duration": 0.0, "finished": False, "updated": 0.0}
        out[path] = watch_progress.merged(out.get(path) or start, mark)
    return out


# --- posters ------------------------------------------------------------------------------------


def asleep(path: str) -> bool:
    """Whether the drive holding `path` sleeps (or can't be placed), checked without waking it."""
    from backend.services.rag_standby import is_backing_disk_in_standby

    try:
        return bool(is_backing_disk_in_standby(path))
    except (OSError, ValueError):
        logger.debug("[Videos] standby check failed for a poster", exc_info=True)
        return True


def cached_poster(path: str) -> bytes | None:
    """A poster already in the picture cache for a video the index knows; nothing is read from the
    video's drive."""
    from backend.services import thumbs

    rows = _rows("SELECT size_bytes, mtime_ns FROM indexed_files WHERE canonical_path = ? LIMIT 1", (path,))
    if not rows:
        return None
    size, mtime_ns = rows[0]
    for limit in FALLBACK_SIZES:
        data = thumbs.cached_for(path, int(size), int(mtime_ns), limit)
        if data:
            return data
    return None


def cached_backdrop(backdrop_path: str | None) -> bytes | None:
    """A backdrop already in the thumbnail cache for an indexed fanart/backdrop picture (never wakes)."""
    if not backdrop_path:
        return None
    from backend.services import thumbs

    rows = _rows("SELECT size_bytes, mtime_ns FROM indexed_files WHERE canonical_path = ? LIMIT 1", (backdrop_path,))
    if not rows:
        return None
    size, mtime_ns = rows[0]
    for limit in (1280, 1920):
        data = thumbs.cached_for(backdrop_path, int(size), int(mtime_ns), limit)
        if data:
            return data
    return None
