"""Every video Kib's index knows, with what its path says it is (video_names: film, episode or home
video) and the first time Kiboto saw it (Videos sections, P1-2 and P1-4).

Read from the index's rows alone and kept in memory per index version, so the sections, the show
pages and the Library view never list a folder or open a video: no sleeping drive wakes. Nothing
here is a metadata database: the only thing written down is when each path was first seen (for a
truthful "Recently added", the file's own date says when it was made, not when it arrived) in a
small table beside the watch progress, plus the folder overrides an administrator sets
("This folder holds films / TV shows / home videos") in a JSON file in the data folder.

Whether a video has a poster of its own (poster.jpg, folder.jpg, cover.jpg, Title-poster.jpg next to it,
or in the show's folder for an episode in a season folder) is read from the index's file names too:
Home draws a poster tile only for a real poster, never for a frame grab cropped to its shape.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import index_stamp, rag_schema, video_library, video_names

MAX_ROWS = 50_000  # videos read from the index at most (a household library is far smaller)
MAX_NFO = 20_000  # .nfo files and poster pictures read from the index at most
# the index's .nfo files and the pictures that can be a video's poster (media_sidecars.local_art's
# names); the index keeps a partial index of exactly these rows (rag_schema.idx_files_side)
_SIDE_FILES = rag_schema.SIDE_FILES
FOLDER_KINDS = ("auto", "films", "shows", "home")

_lock = threading.Lock()
_cache: dict[str, Any] = {"key": None, "entries": [], "by_path": {}, "stamp": None}


def kinds_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "videos_folders.json")


def folder_kinds() -> dict[str, str]:
    """The administrators' folder overrides: folder path -> "films" / "shows" / "home"."""
    from backend.fsutil import read_json_cached

    data = read_json_cached(kinds_file(), {}) or {}
    kinds = data.get("kinds") if isinstance(data, dict) else None
    if not isinstance(kinds, dict):
        return {}
    return {str(k): str(v) for k, v in kinds.items() if v in FOLDER_KINDS and v != "auto"}


def set_folder_kind(path: str, kind: str) -> dict[str, str]:
    """Sets (or with "auto" clears) what one folder holds; returns every override."""
    from backend.fsutil import atomic_write_json, locked_json, read_json

    if kind not in FOLDER_KINDS:
        raise ValueError(f"Not a folder kind: {kind}")
    folder = path.rstrip("/") or "/"
    with locked_json(kinds_file()):
        data = read_json(kinds_file(), {}) or {}
        saved = data.get("kinds") if isinstance(data, dict) else None
        kinds: dict[str, str] = dict(saved) if isinstance(saved, dict) else {}
        if kind == "auto":
            kinds.pop(folder, None)
        else:
            kinds[folder] = kind
        atomic_write_json(kinds_file(), {"kinds": kinds})
    return folder_kinds()


# --- when each path was first seen ----------------------------------------------------------------


def _seen_conn() -> Any:
    from backend.services import watch_progress

    return watch_progress.connect()


def _first_seen(rows: list[tuple[str, float]]) -> dict[str, float]:
    """When each path was first seen: kept from earlier reads; a path new to Videos takes the time
    the index first read it (or now)."""
    try:
        conn = _seen_conn()
    except (sqlite3.Error, OSError):
        logger.debug("[Videos] first-seen times could not be read", exc_info=True)
        return {p: t for p, t in rows}
    try:
        known = {r[0]: float(r[1]) for r in conn.execute("SELECT path, seen FROM first_seen")}
        new = [(p, t) for p, t in rows if p not in known]
        if new:
            conn.executemany("INSERT OR IGNORE INTO first_seen (path, seen) VALUES (?, ?)", new)
            known.update(new)
        if len(known) > 2 * len(rows) + 1000:  # files gone from the index long ago
            current = {p for p, _t in rows}
            conn.executemany("DELETE FROM first_seen WHERE path = ?", [(p,) for p in known if p not in current])
        conn.commit()
        return known
    except sqlite3.Error:
        logger.debug("[Videos] first-seen times could not be kept", exc_info=True)
        return {p: t for p, t in rows}
    finally:
        conn.close()


# --- the catalogue --------------------------------------------------------------------------------

_FULL = (
    "SELECT canonical_path, parent_dir, size_bytes, mtime_ns, indexed_at, parse_status FROM indexed_files"
    " WHERE modality = 'video' ORDER BY file_id LIMIT ?"
)
_BARE = (  # an index from before these columns (and the tests' small ones)
    "SELECT canonical_path, parent_dir, size_bytes, mtime_ns, mtime_ns / 1e9, 'ok' FROM indexed_files"
    " WHERE modality = 'video' ORDER BY file_id LIMIT ?"
)


def _key(conn: Any) -> tuple[tuple, bool]:
    """The index's cheap version (counts and newest ids; one row each) and whether it has the newer
    columns. Rows are fetched only when this changed."""
    try:
        key = tuple(
            conn.execute(
                "SELECT COUNT(*), MAX(file_id), MAX(indexed_at) FROM indexed_files WHERE modality = 'video'"
            ).fetchone()
        )
        full = True
    except sqlite3.OperationalError:
        key = tuple(
            conn.execute("SELECT COUNT(*), MAX(mtime_ns) FROM indexed_files WHERE modality = 'video'").fetchone()
        )
        full = False
    nfo = tuple(conn.execute(f"SELECT COUNT(*), MAX(file_id) FROM indexed_files WHERE {_SIDE_FILES}").fetchone())
    return key + nfo, full


def _read(conn: Any, full: bool) -> tuple[list[tuple], set[str], set[str]]:
    """The video rows, the .nfo paths and the poster pictures (lower case, without the extension)."""
    from backend.services.media_sidecars import ART_EXTS

    rows = conn.execute(_FULL if full else _BARE, (MAX_ROWS,)).fetchall()
    nfo: set[str] = set()
    art: set[str] = set()
    for (path,) in conn.execute(f"SELECT canonical_path FROM indexed_files WHERE {_SIDE_FILES} LIMIT ?", (MAX_NFO,)):
        low = str(path).lower()
        stem, ext = os.path.splitext(low)
        if ext == ".nfo":
            nfo.add(low)
        elif ext in ART_EXTS:
            art.add(stem)
    return [tuple(r) for r in rows], nfo, art


def poster_file(path: str, art: set[str]) -> bool:
    """Whether the index knows a poster picture for the video (the names media_sidecars.local_art
    looks for: beside it, or in the show's folder when it sits in a season folder)."""
    from backend.services.media_sidecars import show_folder

    folder, name = os.path.split(path.lower())
    base = os.path.splitext(name)[0]
    stems = [f"{folder}/{s}" for s in (f"{base}-poster", f"{base}-cover", "poster", "folder", "cover")]
    show = show_folder(folder)
    if show:
        stems += [f"{show}/{s}" for s in ("poster", "folder", "cover")]
    return any(s in art for s in stems)


def _entry(
    row: tuple, kinds: dict[str, str], nfo: set[str], seen: dict[str, float], art: set[str] | None = None
) -> dict[str, Any]:
    path, folder, size, mtime_ns, read_at, status = row
    mtime = (int(mtime_ns) / 1e9) if mtime_ns else None
    out: dict[str, Any] = {
        "path": path,
        "folder": folder,
        "name": path.rsplit("/", 1)[-1],
        "size": int(size) if size is not None else None,
        "mtime_ns": int(mtime_ns) if mtime_ns else None,
        "mtime": mtime,
        "read": float(read_at or 0) or None,
        "ok": (status or "ok") == "ok",
        "seen": seen.get(path) or float(read_at or 0) or mtime,
        "left_out": video_library._left_out(path),
        "indexed": True,  # in Kib's index (video_ratings: only indexed home videos skip age limits)
        "poster_file": poster_file(path, art) if art else False,
    }
    out.update(video_names.classify(path, kinds, nfo, mtime))
    return out


def _add_sizes(built: list[dict[str, Any]]) -> None:
    """Each entry's picture size and length (w, h, secs) when the indexer kept them for this very
    file (video_sizes); none for a file changed since it was read."""
    from backend.services import video_sizes

    kept = video_sizes.known({e["path"] for e in built})
    for e in built:
        got = video_sizes.matching(e, kept)
        if got:
            e["w"], e["h"], e["secs"] = got


def entries() -> list[dict[str, Any]]:
    """Every video of the index, classified (an empty list while there is no index); the same list
    object until the index or the folder overrides change. While the index's files are as they
    were at the last look, nothing is read at all (Videos Home asks once per item, A11-PERF-1);
    else only the index's cheap version is read, and rows only when it changed."""
    from backend import encrypted_places

    kinds = folder_kinds()
    kinds_json = json.dumps(kinds, sort_keys=True)
    enc_roots = tuple(sorted(encrypted_places.roots()))
    db_path = video_library.index_path()
    stamp = index_stamp.look(db_path) if db_path else None
    with _lock:
        if stamp is not None and _cache.get("stamp") == stamp and _cache["key"] is not None:
            if _cache["key"][0] == db_path and _cache["key"][2] == kinds_json and _cache["key"][3] == enc_roots:
                return _cache["entries"]
    looked = time.time()
    conn = video_library._index_conn()
    if conn is None:
        return []
    trusted = stamp if index_stamp.settled(stamp, looked) else None
    try:
        key, full = _key(conn)
        full_key = (video_library.index_path(), key, kinds_json, enc_roots)
        with _lock:
            if _cache["key"] == full_key:
                _cache["stamp"] = trusted
                return _cache["entries"]
        rows, nfo, art = _read(conn, full)
    except sqlite3.Error:
        logger.debug("[Videos] the index could not be read for the sections", exc_info=True)
        return []
    finally:
        conn.close()
    seen = _first_seen([(r[0], float(r[4] or 0) or time.time()) for r in rows])
    built = [_entry(r, kinds, nfo, seen, art) for r in rows]
    _add_sizes(built)
    with _lock:
        _cache.update(key=full_key, entries=built, by_path={e["path"]: e for e in built}, stamp=trusted)
    return built


def by_path(path: str) -> dict[str, Any] | None:
    entries()
    with _lock:
        return _cache["by_path"].get(path)


def visible(readable: Callable[[str], bool]) -> list[dict[str, Any]]:
    """The videos this person may open (their share rules, checked without touching the disks), in
    the folders Videos shows: a folder ticked "Photos only" is left out (FM-12)."""
    from backend.services import media_folders

    photos_only = tuple(d.rstrip("/") + "/" for d in media_folders.left_out("videos"))
    return [
        e
        for e in entries()
        if not e["left_out"] and not (photos_only and e["path"].startswith(photos_only)) and readable(e["path"])
    ]


def forget() -> None:
    """Drops the kept catalogue (tests; a flushed index)."""
    with _lock:
        _cache.update(key=None, entries=[], by_path={}, stamp=None)
