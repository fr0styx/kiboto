"""Chunked uploads that survive a restart (ADR 0023): each upload's session and the pieces that
arrived are kept in data/uploads.db, so a phone that slept, a closed page or an update doesn't
end an upload. The pieces themselves stay in the upload's staging folder inside the destination.

Asking what arrived reads this database only: no disk of a share is touched. For a destination
inside an open encrypted folder the file name is not written here: only its hash is, and the real
name is kept in a small file inside the staging folder, which lies in the encrypted folder.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Any

TTL_S = 72 * 3600  # an unfinished upload waits this long after its last piece (Files' Settings may change it)
MAX_OPEN = 20  # unfinished uploads per person
MAX_STAGED = 20 * 1024**3  # bytes of unfinished uploads per person
NAME_FILE = ".name"
_init_lock = threading.Lock()
_ready: set[str] = set()


def ttl_s() -> int:
    """How long an unfinished upload waits after its last piece: Files' household setting
    "Keep unfinished uploads" (filescv-c), TTL_S until it is changed."""
    from backend.services import files_settings

    return files_settings.unfinished_secs()


def db_path() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "uploads.db")


def _conn() -> Any:
    from backend.sqlite_conn import connect

    path = db_path()
    conn = connect("uploads", path)
    if path not in _ready:
        with _init_lock:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS uploads (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, dest_dir TEXT NOT NULL, dest_asked TEXT NOT NULL,
                    name_or_hash TEXT NOT NULL, hidden_name INTEGER NOT NULL, size INTEGER NOT NULL,
                    chunk_size INTEGER NOT NULL, total_chunks INTEGER NOT NULL, on_conflict TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, last_modified REAL, sort_by_date INTEGER NOT NULL,
                    staging_dir TEXT NOT NULL, temp_path TEXT NOT NULL,
                    created_at REAL NOT NULL, touched_at REAL NOT NULL)"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS upload_chunks (
                    upload_id TEXT NOT NULL, idx INTEGER NOT NULL, bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
                    PRIMARY KEY (upload_id, idx))"""
            )
            conn.execute("CREATE INDEX IF NOT EXISTS uploads_owner ON uploads (owner, touched_at)")
            conn.commit()
            _ready.add(path)
    return conn


def name_hash(name: str) -> str:
    return "h:" + hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:40]


def create(s: dict[str, Any], now: float | None = None) -> None:
    """Keeps a new upload. For a hidden name the real one goes into the staging folder."""
    now = time.time() if now is None else now
    hidden = bool(s.get("hidden_name"))
    if hidden:
        with open(os.path.join(s["staging_dir"], NAME_FILE), "w", encoding="utf-8") as f:
            f.write(s["filename"])
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO uploads (id, owner, dest_dir, dest_asked, name_or_hash, hidden_name, size, chunk_size,
                total_chunks, on_conflict, fingerprint, last_modified, sort_by_date, staging_dir, temp_path,
                created_at, touched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                s["upload_id"],
                str(s["owner"]).lower(),
                s["dest_dir"],
                s.get("dest_asked") or s["dest_dir"],
                name_hash(s["filename"]) if hidden else s["filename"],
                1 if hidden else 0,
                int(s["total_size"]),
                int(s["chunk_size"]),
                int(s["total_chunks"]),
                s.get("on_conflict") or "keep_both",
                s.get("fingerprint") or "",
                s.get("last_modified"),
                1 if s.get("sort_by_date") else 0,
                s["staging_dir"],
                s["temp_path"],
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _filename(r: Any) -> str:
    if not r["hidden_name"]:
        return r["name_or_hash"]
    try:
        with open(os.path.join(r["staging_dir"], NAME_FILE), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _session(r: Any, chunks: list[Any], with_name: bool) -> dict[str, Any]:
    return {
        "upload_id": r["id"],
        "created_by": r["owner"],
        "target_dir": r["dest_dir"],
        "dest_asked": r["dest_asked"],
        "filename": _filename(r) if with_name else None,
        "hidden_name": bool(r["hidden_name"]),
        "total_size": r["size"],
        "chunk_size": r["chunk_size"],
        "total_chunks": r["total_chunks"],
        "on_conflict": r["on_conflict"],
        "fingerprint": r["fingerprint"],
        "last_modified": r["last_modified"],
        "sort_by_date": bool(r["sort_by_date"]),
        "staging_dir": r["staging_dir"],
        "temp_path": r["temp_path"],
        "created_at": r["created_at"],
        "touched_at": r["touched_at"],
        "chunks_received": {int(c["idx"]) for c in chunks},
        "chunk_bytes": {int(c["idx"]): int(c["bytes"]) for c in chunks},
        "chunk_sha256": {int(c["idx"]): c["sha256"] for c in chunks},
        "expires_at": r["touched_at"] + ttl_s(),
    }


def get(upload_id: str, with_name: bool = True) -> dict[str, Any] | None:
    """The upload, or None. `with_name=False` reads the database only (a hidden name needs the
    staging folder, which is on the destination's disk)."""
    conn = _conn()
    try:
        r = conn.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
        if r is None:
            return None
        chunks = conn.execute("SELECT idx, bytes, sha256 FROM upload_chunks WHERE upload_id=?", (upload_id,)).fetchall()
    finally:
        conn.close()
    return _session(r, chunks, with_name)


def add_chunk(upload_id: str, idx: int, nbytes: int, sha256: str, now: float | None = None) -> None:
    """A piece arrived (again: it replaces the one before)."""
    now = time.time() if now is None else now
    conn = _conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO upload_chunks (upload_id, idx, bytes, sha256) VALUES (?,?,?,?)",
            (upload_id, int(idx), int(nbytes), sha256),
        )
        conn.execute("UPDATE uploads SET touched_at=? WHERE id=?", (now, upload_id))
        conn.commit()
    finally:
        conn.close()


def forget_chunk(upload_id: str, idx: int) -> None:
    """A piece found damaged when the file is put together: it counts as not arrived, to be sent again."""
    conn = _conn()
    try:
        conn.execute("DELETE FROM upload_chunks WHERE upload_id=? AND idx=?", (upload_id, int(idx)))
        conn.commit()
    finally:
        conn.close()


def drop(upload_id: str) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM upload_chunks WHERE upload_id=?", (upload_id,))
        conn.execute("DELETE FROM uploads WHERE id=?", (upload_id,))
        conn.commit()
    finally:
        conn.close()


def touched_at(upload_id: str) -> float | None:
    """When the upload last heard from its page; None when it is not kept here."""
    conn = _conn()
    try:
        r = conn.execute("SELECT touched_at FROM uploads WHERE id=?", (upload_id,)).fetchone()
    finally:
        conn.close()
    return None if r is None else float(r["touched_at"])


def open_for(owner: str) -> tuple[int, int]:
    """(how many, how many bytes) of the person's unfinished uploads."""
    conn = _conn()
    try:
        r = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM uploads WHERE owner=?", (owner.lower(),)
        ).fetchone()
    finally:
        conn.close()
    return int(r["n"]), int(r["b"])


def find(owner: str, folders: list[str], filename: str, size: int, fingerprint: str) -> dict[str, Any] | None:
    """The person's own unfinished upload of this file into one of `folders`, newest first."""
    names = (filename, name_hash(filename))
    marks = ",".join("?" * len(folders))
    conn = _conn()
    try:
        r = conn.execute(
            f"""SELECT id FROM uploads WHERE owner=? AND size=? AND fingerprint=? AND name_or_hash IN (?,?)
                AND (dest_dir IN ({marks}) OR dest_asked IN ({marks})) ORDER BY touched_at DESC LIMIT 1""",
            (owner.lower(), int(size), fingerprint, *names, *folders, *folders),
        ).fetchone()
    finally:
        conn.close()
    return None if r is None else get(r["id"], with_name=False)


def expired(now: float | None = None) -> list[dict[str, Any]]:
    """Uploads whose last piece is older than ttl_s()."""
    now = time.time() if now is None else now
    keep = ttl_s()
    conn = _conn()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM uploads WHERE touched_at < ?", (now - keep,))]
    finally:
        conn.close()
    return [s for s in (get(i, with_name=False) for i in ids) if s]


def all_open() -> list[tuple[str, str, int]]:
    """(owner, id, size) of every unfinished upload: their quota holds after a restart."""
    conn = _conn()
    try:
        return [(r["owner"], r["id"], int(r["size"])) for r in conn.execute("SELECT owner, id, size FROM uploads")]
    finally:
        conn.close()
