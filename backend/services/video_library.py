"""The Videos app's home: Continue watching, Recently added, the person's video folders and a
search by name.

Everything here is read from records Kiboto already keeps: Kib's file index (indexed_files, the
rows whose modality is "video") and the watch-progress database. No folder is listed and no video
is opened, so opening the app never wakes a sleeping drive. A video's poster comes from the
picture cache alone while its drive sleeps (known by the size and time the index holds); the
poster route makes one only for an awake drive.

Not a media library: no scraping, no collections, no second database. Jellyfin is the app for that.
"""

from __future__ import annotations

import os
import re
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
RECENT_MAX = 24
FOLDERS_MAX = 40
SEARCH_MAX = 100
FOLDER_ITEMS_MAX = 500
SCAN_ROWS = 600  # rows read from the index before the share rules leave some out
POSTER_SIZE = 360
FALLBACK_SIZES = (360, 256)  # the poster size, then File Explorer's thumbnail size (often cached already)

Readable = Callable[[str], bool]
Where = tuple[str, list[Any]]  # an access rule on indexed_files, as SQL and its parameters
EVERYONE: Where = ("1=1", [])


def access_clause(principal: Any) -> Where:
    """The index's own access rule for this person (the shares, homes and grants they may read), so
    the newest rows read are rows they may open: a person who sees few folders still gets a full
    list. The per-path check afterwards stays the final word."""
    from backend.services.rag_engine_search import RagSearchMixin

    sql, params = RagSearchMixin._build_rbac_clause(principal, "")
    return sql, list(params)


def _index_conn() -> Any:
    """A read-only connection to Kib's index when it is already open; None otherwise (never starts one)."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE
        if engine is None or not os.path.exists(engine.db_path):
            return None
        return engine._get_conn(readonly=True)
    except (sqlite3.Error, OSError, AttributeError):
        logger.debug("[Videos] the index could not be opened", exc_info=True)
        return None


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


def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS


def _left_out(path: str) -> bool:
    """Hidden files and folders, Recycle Bins and app folders are not shown."""
    from backend.fsutil import is_protected

    return any(part.startswith(".") for part in path.split("/") if part) or is_protected(path)


def poster_url(path: str, mtime_ns: int | None = None) -> str:
    params: dict[str, Any] = {"path": path}
    if mtime_ns:
        params["v"] = format(int(mtime_ns), "x")
    return "/api/videos/poster?" + urlencode(params)


def _item(path: str, size: int | None, mtime_ns: int | None, places: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": path,
        "name": path.rsplit("/", 1)[-1],
        "size": int(size) if size is not None else None,
        "mtime": (int(mtime_ns) / 1e9) if mtime_ns else None,
        "poster_url": poster_url(path, mtime_ns),
    }
    place = places.get(path)
    if place:
        out["progress"] = {k: place[k] for k in ("position", "duration", "finished")}
    return out


def places(user: str) -> dict[str, dict[str, Any]]:
    """The person's places in videos, by the path each was last played from (database only)."""
    from backend.services import watch_progress

    out: dict[str, dict[str, Any]] = {}
    for p in watch_progress.places(user):  # newest first: the newest place of a path wins
        out.setdefault(p["path"], p)
    return out


def recent(
    readable: Readable, user_places: dict[str, dict[str, Any]], limit: int = RECENT_MAX, where: Where = EVERYONE
) -> list[dict]:
    """Videos the index saw most recently changed (new downloads, copies), newest first."""
    rows = _rows(
        f"SELECT canonical_path, size_bytes, mtime_ns FROM indexed_files WHERE modality = 'video' AND ({where[0]})"
        " ORDER BY mtime_ns DESC LIMIT ?",
        (*where[1], SCAN_ROWS),
    )
    out = []
    for path, size, mtime_ns in rows:
        if _left_out(path) or not readable(path):
            continue
        out.append(_item(path, size, mtime_ns, user_places))
        if len(out) >= limit:
            break
    return out


def _folder(path: str, count: int, latest: str | None, mtime_ns: int | None) -> dict[str, Any]:
    parent = path.rstrip("/").rsplit("/", 1)[0]
    return {
        "path": path,
        "name": path.rstrip("/").rsplit("/", 1)[-1] or path,
        "parent": parent.rsplit("/", 1)[-1] if parent else "",
        "count": count,
        "poster_url": poster_url(latest, mtime_ns) if latest else None,
    }


def folders(
    readable: Readable, user_places: dict[str, dict[str, Any]], limit: int = FOLDERS_MAX, where: Where = EVERYONE
) -> list[dict]:
    """Folders holding videos the person may open, the most recently changed first; folders known
    only from what the person watched come after."""
    # SQLite gives the bare columns of the row holding MAX(): the folder's newest video
    rows = _rows(
        "SELECT parent_dir, canonical_path, MAX(mtime_ns), COUNT(*) FROM indexed_files WHERE modality = 'video'"
        f" AND ({where[0]}) GROUP BY parent_dir ORDER BY MAX(mtime_ns) DESC LIMIT ?",
        (*where[1], SCAN_ROWS),
    )
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for folder, latest, mtime_ns, count in rows:
        if _left_out(latest) or not readable(latest):
            continue
        seen.add(folder)
        out.append(_folder(folder, int(count), latest, mtime_ns))
    watched: dict[str, list[str]] = {}
    for path in user_places:
        folder = path.rsplit("/", 1)[0]
        if folder and folder not in seen and is_video(path) and not _left_out(path) and readable(path):
            watched.setdefault(folder, []).append(path)
    out += [_folder(folder, len(paths), paths[0], None) for folder, paths in watched.items()]
    return out[:limit]


def _natural(name: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def folder_items(folder: str, readable: Readable, user_places: dict[str, dict[str, Any]]) -> list[dict]:
    """The videos in one folder as the index and the person's places know them (the folder itself
    is not listed, so its drive stays asleep)."""
    folder = folder.rstrip("/") or "/"
    rows = _rows(
        "SELECT canonical_path, size_bytes, mtime_ns FROM indexed_files WHERE modality = 'video' AND parent_dir = ?"
        " LIMIT ?",
        (folder, FOLDER_ITEMS_MAX),
    )
    found = {path: _item(path, size, mtime_ns, user_places) for path, size, mtime_ns in rows}
    for path in user_places:
        if path not in found and path.rsplit("/", 1)[0] == folder and is_video(path):
            found[path] = _item(path, None, None, user_places)
    items = [i for p, i in found.items() if not _left_out(p) and readable(p)]
    return sorted(items, key=lambda i: _natural(i["name"]))


def search(
    query: str, readable: Readable, user_places: dict[str, dict[str, Any]], where: Where = EVERYONE
) -> list[dict]:
    """Videos whose name holds the words, from the index and the person's places."""
    q = " ".join(query.lower().split())[:100]
    if not q:
        return []
    rows = _rows(
        "SELECT canonical_path, size_bytes, mtime_ns FROM indexed_files WHERE modality = 'video'"
        f" AND instr(lower(file_name), ?) > 0 AND ({where[0]}) ORDER BY mtime_ns DESC LIMIT ?",
        (q, *where[1], SCAN_ROWS * 4),
    )
    found = {path: _item(path, size, mtime_ns, user_places) for path, size, mtime_ns in rows}
    for path in user_places:
        if path not in found and is_video(path) and q in path.rsplit("/", 1)[-1].lower():
            found[path] = _item(path, None, None, user_places)
    out = [i for p, i in found.items() if not _left_out(p) and readable(p)]
    return out[:SEARCH_MAX]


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
