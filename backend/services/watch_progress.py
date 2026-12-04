"""
Where each person stopped in a video or song, kept on the server so another browser or phone
picks up there (data/media_progress.db).

A file is known by a fingerprint of its content (its size and its first and last 64 KB), not by
its path: renaming or moving it keeps the place. The last path it was played from is kept for
"Continue watching", which lists what a person started and has not finished, newest first, and
only what they can still open (checked by the share rules without touching the disks).

A file inside an open encrypted folder keeps its place by its fingerprint like any other, but only
the encrypted folder is written down as its path, never the file's name (NSEC-3, as the activity
log does); such a place is not listed in "Continue watching" or the Videos app.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Any

CHUNK = 64 * 1024
FINISHED_AT = 0.92  # past this share of the length a video counts as watched
MIN_POSITION_S = 15.0  # less than this is not worth continuing
KEEP_ROWS_PER_PERSON = 2000
_init_lock = threading.Lock()
_ready: set[str] = set()


def db_path() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "media_progress.db")


def fingerprint(path: str) -> str:
    """The file's identity across renames and moves: size plus its first and last 64 KB."""
    size = os.path.getsize(path)
    h = hashlib.sha256(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(CHUNK))
        if size > CHUNK:
            f.seek(max(CHUNK, size - CHUNK))
            h.update(f.read(CHUNK))
    return "c1:" + h.hexdigest()[:40]


def _conn():
    from backend.sqlite_conn import connect

    path = db_path()
    conn = connect("media", path)
    if path not in _ready:
        with _init_lock:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS progress (
                    user TEXT NOT NULL, file_id TEXT NOT NULL, path TEXT NOT NULL,
                    position REAL NOT NULL, duration REAL NOT NULL, finished INTEGER NOT NULL,
                    updated REAL NOT NULL, PRIMARY KEY (user, file_id))"""
            )
            conn.execute("CREATE INDEX IF NOT EXISTS progress_recent ON progress (user, finished, updated)")
            conn.commit()
            _ready.add(path)
    return conn


def _kept_path(path: str) -> str:
    """The path written down for a file: the open encrypted folder (/mnt/encrypted/<name>) for a
    file inside one, the file's own path otherwise."""
    from backend.fsutil import ENCRYPTED_ROOT, inside_encrypted

    if not inside_encrypted(path):
        return path
    rest = os.path.realpath(path)[len(ENCRYPTED_ROOT) + 1 :]
    return f"{ENCRYPTED_ROOT}/{rest.split('/')[0]}"


def _hidden(stored: str) -> bool:
    """A place whose path is only an encrypted folder (its file's name was never written down)."""
    from backend.fsutil import ENCRYPTED_ROOT

    return stored.startswith(ENCRYPTED_ROOT + "/")


def _row(r) -> dict[str, Any]:
    return {
        "path": r["path"],
        "position": r["position"],
        "duration": r["duration"],
        "finished": bool(r["finished"]),
        "updated": r["updated"],
    }


def get(user: str, path: str) -> dict[str, Any] | None:
    fid = fingerprint(path)
    conn = _conn()
    try:
        r = conn.execute("SELECT * FROM progress WHERE user=? AND file_id=?", (user.lower(), fid)).fetchone()
    finally:
        conn.close()
    if not r:
        return None
    row = _row(r)
    if _hidden(row["path"]):
        row["path"] = path  # asked by the file itself: its name never came from the database
    return {**row, "file_id": fid}


def put(user: str, path: str, position: float, duration: float, finished: bool | None = None) -> dict[str, Any]:
    position = max(0.0, float(position))
    duration = max(0.0, float(duration))
    done = bool(finished) if finished is not None else bool(duration and position >= duration * FINISHED_AT)
    fid = fingerprint(path)
    now = time.time()
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO progress (user, file_id, path, position, duration, finished, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (user, file_id) DO UPDATE SET path=excluded.path, position=excluded.position,
               duration=excluded.duration, finished=excluded.finished, updated=excluded.updated""",
            (user.lower(), fid, _kept_path(path), position, duration, int(done), now),
        )
        conn.execute(
            """DELETE FROM progress WHERE user=? AND file_id NOT IN (
               SELECT file_id FROM progress WHERE user=? ORDER BY updated DESC LIMIT ?)""",
            (user.lower(), user.lower(), KEEP_ROWS_PER_PERSON),
        )
        conn.commit()
    finally:
        conn.close()
    return {"path": path, "position": position, "duration": duration, "finished": done, "updated": now, "file_id": fid}


def recent_unfinished(user: str, readable, limit: int = 20) -> list[dict[str, Any]]:
    """What the person started and has not finished, newest first; `readable(path)` filters."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM progress WHERE user=? AND finished=0 AND position>=? ORDER BY updated DESC LIMIT ?",
            (user.lower(), MIN_POSITION_S, limit * 3),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        if not _hidden(r["path"]) and readable(r["path"]):
            out.append(_row(r))
            if len(out) >= limit:
                break
    return out


def in_folder(user: str, folder: str, limit: int = 500) -> list[dict[str, Any]]:
    """The person's places in files directly inside `folder`, by the path each was last played
    from (read from the database only: no file is opened, so no disk wakes)."""
    prefix = folder.rstrip("/") + "/"
    pattern = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM progress WHERE user=? AND path LIKE ? ESCAPE '\\' ORDER BY updated DESC LIMIT ?",
            (user.lower(), pattern, limit * 4),
        ).fetchall()
    finally:
        conn.close()
    seen: set[str] = set()
    out = []
    for r in rows:
        rest = r["path"][len(prefix) :]  # LIKE ignores case: check the prefix exactly
        if not r["path"].startswith(prefix) or not rest or "/" in rest or r["path"] in seen:
            continue
        seen.add(r["path"])
        out.append(_row(r))
        if len(out) >= limit:
            break
    return out


def places(user: str, limit: int = KEEP_ROWS_PER_PERSON) -> list[dict[str, Any]]:
    """Every place the person has, newest first, by the path each file was last played from
    (the database only: no file is opened)."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM progress WHERE user=? ORDER BY updated DESC LIMIT ?", (user.lower(), limit)
        ).fetchall()
    finally:
        conn.close()
    return [_row(r) for r in rows if not _hidden(r["path"])]


def forget_user(user: str) -> int:
    conn = _conn()
    try:
        n = conn.execute("DELETE FROM progress WHERE user=?", (user.lower(),)).rowcount
        conn.commit()
    finally:
        conn.close()
    return n


def forget_encrypted_names() -> int:
    """Places written before NSEC-3 reached watch progress name a file inside an encrypted folder:
    each keeps its place, with only the encrypted folder as its path (as put() writes it now).
    The database is compacted after a change, so the old names leave its free pages too.
    Returns how many places changed; a second run changes none."""
    from backend.fsutil import ENCRYPTED_ROOT

    if not os.path.exists(db_path()):
        return 0
    root = ENCRYPTED_ROOT + "/"
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT user, file_id, path FROM progress WHERE substr(path, 1, ?) = ?", (len(root), root)
        ).fetchall()
        changed = 0
        for r in rows:
            folder = root + r["path"][len(root) :].split("/")[0]
            if folder != r["path"]:
                conn.execute("UPDATE progress SET path=? WHERE user=? AND file_id=?", (folder, r["user"], r["file_id"]))
                changed += 1
        conn.commit()
        if changed:
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return changed
