"""One way to open Kiboto's SQLite databases (ARC-30).

Each database has a profile: the pragmas every connection to it gets, and whether it goes
through db_crypto (the AI databases can be encrypted with the AI data key). The helpers in
users_db, db, ai_conversations_db and rag_engine all open through connect(), so a pragma is
changed in one place and two connections to one file never disagree.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from typing import Any

_COMMON = ("synchronous=NORMAL", "busy_timeout=15000")
# Keep per-connection SQLite caches modest and let the OS kernel page cache serve hot DB pages
# instead of mapping multi-ten-MB files into process RSS (hardware budget backend-memory).
_PLAIN_FAST = (*_COMMON, "temp_store=MEMORY", "cache_size=-4000", "mmap_size=0")
PROFILES: dict[str, dict[str, Any]] = {
    # people, sessions, tokens, audit: foreign keys hold the links between them
    "users": {"crypto": False, "wal": True, "pragmas": (*_PLAIN_FAST, "foreign_keys=ON")},
    # the metrics history: sequential reads for charts without pinning 64–256 MB into backend RSS
    "history": {
        "crypto": False,
        "wal": True,
        "pragmas": (*_COMMON, "mmap_size=0", "cache_size=-4000", "temp_store=MEMORY"),
    },
    # Ask Kib's conversations (may be encrypted)
    "ai_conversations": {"crypto": True, "wal": True, "pragmas": (*_COMMON, "foreign_keys=ON")},
    # the AI search index (may be encrypted; rag_engine also loads sqlite-vec and caps the WAL)
    "rag_index": {"crypto": True, "wal": True, "pragmas": (*_COMMON, "foreign_keys=ON", "temp_store=MEMORY")},
    # where each person stopped in a video or song (watch_progress.py)
    "media": {"crypto": False, "wal": True, "pragmas": _PLAIN_FAST},
    # chunked uploads that survive a restart (upload_sessions.py, ADR 0023)
    "uploads": {"crypto": False, "wal": True, "pragmas": _PLAIN_FAST},
    # contacts phones sync (contacts_store.py, CardDAV)
    "contacts": {"crypto": False, "wal": True, "pragmas": _PLAIN_FAST},
    # Kiboto's own music server: the library, stars, plays and playlists (music_library.py, mkt-s)
    "music": {"crypto": False, "wal": True, "pragmas": _PLAIN_FAST},
    # Built-in Notes app: notebooks, notes, revisions and FTS5 index on system disk (notes_store.py)
    # (secure_delete: what is deleted is overwritten, so a locked notebook's words never stay in free space)
    "notes": {"crypto": False, "wal": True, "pragmas": (*_PLAIN_FAST, "foreign_keys=ON", "secure_delete=ON")},
    # household paperwork metadata, OCR text, and FTS5 index (papers_store.py)
    "papers": {"crypto": False, "wal": True, "pragmas": (*_PLAIN_FAST, "foreign_keys=ON")},
}


_WAL_READY: set[tuple[str, int]] = set()

# Bounded idle-expiring read-only connection pool for high-frequency unencrypted DBs (users.db, history.db).
# Keyed by (profile, abs_path, st_ino, row_factory) so test tmp_paths and restored DB files never hit stale handles.
RO_POOL_MAX = 2
RO_POOL_MAX_KEYS = 16
RO_POOL_IDLE_SECS = 60.0
_RO_POOL_LOCK = threading.Lock()
_RO_POOLS: dict[tuple[str, str, int, bool], list[tuple[sqlite3.Connection, float]]] = {}


def _close_quietly(conn: Any) -> None:
    with contextlib.suppress(sqlite3.Error):
        conn.close()


def _sweep_ro_pools_locked(now: float) -> list[sqlite3.Connection]:
    expired: list[sqlite3.Connection] = []
    empty_keys: list[tuple[str, str, int, bool]] = []
    for key, slots in _RO_POOLS.items():
        kept: list[tuple[sqlite3.Connection, float]] = []
        for conn, used_at in slots:
            if now - used_at >= RO_POOL_IDLE_SECS:
                expired.append(conn)
            else:
                kept.append((conn, used_at))
        if kept:
            _RO_POOLS[key] = kept
        else:
            empty_keys.append(key)
    for key in empty_keys:
        _RO_POOLS.pop(key, None)
    return expired


def close_ro_pools(path: str | None = None) -> None:
    """Closes all (or one path's) pooled read-only connections."""
    target = os.path.abspath(path) if path is not None else None
    to_close: list[sqlite3.Connection] = []
    with _RO_POOL_LOCK:
        for key in list(_RO_POOLS):
            if target is None or key[1] == target:
                for conn, _ in _RO_POOLS.pop(key, []):
                    to_close.append(conn)
    for conn in to_close:
        _close_quietly(conn)


def sweep_idle_ro_pools(now: float | None = None) -> int:
    """Closes expired idle read-only connections from the pool; returns how many closed."""
    ts = time.monotonic() if now is None else now
    with _RO_POOL_LOCK:
        expired = _sweep_ro_pools_locked(ts)
    for conn in expired:
        _close_quietly(conn)
    return len(expired)


def _acquire_ro(name: str, abs_p: str, ino: int, row_factory: bool, timeout: float) -> sqlite3.Connection:
    key = (name, abs_p, ino, row_factory)
    now = time.monotonic()
    conn: sqlite3.Connection | None = None
    with _RO_POOL_LOCK:
        expired = _sweep_ro_pools_locked(now)
        slots = _RO_POOLS.get(key)
        if slots:
            conn, _ = slots.pop()
            if not slots:
                _RO_POOLS.pop(key, None)
    for stale in expired:
        _close_quietly(stale)
    if conn is not None:
        return conn
    fresh: sqlite3.Connection = connect(name, abs_p, readonly=True, row_factory=row_factory, timeout=timeout)
    fresh.execute("PRAGMA query_only=ON;")
    return fresh


def _release_ro(name: str, abs_p: str, ino: int, row_factory: bool, conn: sqlite3.Connection, healthy: bool) -> None:
    if not healthy:
        _close_quietly(conn)
        return
    try:
        if conn.in_transaction:
            conn.rollback()
        conn.execute("PRAGMA shrink_memory;")
        cur_ino = os.stat(abs_p).st_ino
    except (OSError, sqlite3.Error):
        _close_quietly(conn)
        return
    if cur_ino != ino:
        _close_quietly(conn)
        return
    key = (name, abs_p, ino, row_factory)
    now = time.monotonic()
    evicted: list[sqlite3.Connection] = []
    kept = False
    with _RO_POOL_LOCK:
        evicted.extend(_sweep_ro_pools_locked(now))
        # Drop any older inode buckets for the same (name, abs_p)
        for k in list(_RO_POOLS):
            if k[0] == name and k[1] == abs_p and k[2] != ino:
                for old_c, _ in _RO_POOLS.pop(k, []):
                    evicted.append(old_c)
        if key not in _RO_POOLS and len(_RO_POOLS) >= RO_POOL_MAX_KEYS:
            oldest_key = next(iter(_RO_POOLS))
            for old_c, _ in _RO_POOLS.pop(oldest_key, []):
                evicted.append(old_c)
        slots = _RO_POOLS.setdefault(key, [])
        if len(slots) < RO_POOL_MAX:
            slots.append((conn, now))
            kept = True
    for old_c in evicted:
        _close_quietly(old_c)
    if not kept:
        _close_quietly(conn)


@contextlib.contextmanager
def pooled_readonly(
    name: str, path: str, *, row_factory: bool = True, timeout: float = 15.0
) -> Iterator[sqlite3.Connection]:
    """Borrows a pooled read-only connection keyed by `(name, abs_path, st_ino, row_factory)`.

    Falls back to a non-pooled connection if the database file does not yet exist on disk.
    """
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    if ino == 0:
        conn = connect(name, path, readonly=False, row_factory=row_factory, timeout=timeout)
        try:
            yield conn
        finally:
            _close_quietly(conn)
        return
    conn = _acquire_ro(name, abs_p, ino, row_factory, timeout)
    healthy = False
    try:
        yield conn
        healthy = True
    finally:
        _release_ro(name, abs_p, ino, row_factory, conn, healthy)


def connect(name: str, path: str, *, readonly: bool = False, row_factory: bool = True, timeout: float = 15.0) -> Any:
    """A connection to database `name` at `path`, with that database's pragmas applied."""
    profile = PROFILES[name]
    if not readonly:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    module: Any = sqlite3
    if profile["crypto"]:
        from backend import db_crypto

        module = db_crypto.sqlite3  # SQLCipher's driver when installed: its own Row and errors
        conn = db_crypto.connect(path, readonly=readonly, cipher=True, timeout=timeout, check_same_thread=False)
    elif readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout, check_same_thread=False)
    else:
        conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False)
    if row_factory:
        conn.row_factory = module.Row
    try:
        if profile.get("wal") and not readonly:
            abs_p = os.path.abspath(path)
            try:
                ino = os.stat(abs_p).st_ino
            except OSError:
                ino = 0
            key = (abs_p, ino)
            if ino == 0 or key not in _WAL_READY:
                conn.execute("PRAGMA journal_mode=WAL;")
                try:
                    _WAL_READY.add((abs_p, os.stat(abs_p).st_ino))
                except OSError:
                    ino = 0
        for pragma in profile["pragmas"]:
            conn.execute(f"PRAGMA {pragma};")
    except Exception:
        conn.close()
        raise
    return conn
