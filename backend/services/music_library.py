"""Kiboto's own music server (mkt-s): the library of the household's Music folders, and what each
person keeps there (stars, play counts, playlists).

Music folders: every shared folder named "Music" (any case; the folder the catalog's music apps are
given). A scan walks them (never following links, at most MAX_DEPTH folders down, hidden folders left
out), reads each new or changed song's tags with tinytag (the reader Kiboto has; no new library) and
notes the picture of its folder (cover.jpg, folder.jpg, ...). A folder whose drive sleeps is left for
a later scan (sleep_wait.path_asleep, asked without waking it) and keeps what it had. The scan runs
while the household switch is on: when it is turned on, then every SCAN_EVERY_S from the scheduler.

Who sees what is not decided here: every song is kept once, and the server filters them by the
person's folder rights on each answer (music_phones.readable).

File: data/music_library.db (songs, stars, plays, playlists, playlist_songs, meta).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
import struct
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

from backend import config
from backend.config import logger

DB_FILE = ""  # tests point it at their own folder; else data/music_library.db
SCAN_EVERY_S = 3600
MAX_SONGS = 300_000
MAX_DEPTH = 12
MAX_PLAYLISTS = 500
MAX_PLAYLIST_SONGS = 5000
BATCH = 500
AUDIO = {
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".aif": "audio/aiff",
    ".aiff": "audio/aiff",
    ".wma": "audio/x-ms-wma",
}
COVERS = ("cover.jpg", "folder.jpg", "front.jpg", "album.jpg", "cover.png", "folder.png", "front.png")
SONG_COLUMNS = (
    "id, path, root, title, artist, album, album_artist, track, disc, year, genre, duration, bitrate, "
    "suffix, size, art, cover, added"
)
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS songs (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, root TEXT NOT NULL,
       mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
       album TEXT NOT NULL, album_artist TEXT NOT NULL, track INTEGER, disc INTEGER, year INTEGER,
       genre TEXT NOT NULL, duration REAL NOT NULL, bitrate INTEGER NOT NULL, suffix TEXT NOT NULL,
       art INTEGER NOT NULL, cover TEXT NOT NULL, added REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS songs_root ON songs (root)",
    "CREATE TABLE IF NOT EXISTS stars (user TEXT NOT NULL, item TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (user, item))",
    """CREATE TABLE IF NOT EXISTS plays (user TEXT NOT NULL, song TEXT NOT NULL, count INTEGER NOT NULL,
       last REAL NOT NULL, PRIMARY KEY (user, song))""",
    """CREATE TABLE IF NOT EXISTS playlists (id TEXT PRIMARY KEY, user TEXT NOT NULL, name TEXT NOT NULL,
       comment TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS playlist_songs (playlist TEXT NOT NULL, pos INTEGER NOT NULL, song TEXT NOT NULL,
       PRIMARY KEY (playlist, pos))""",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)
_SCAN = threading.Lock()
_STATE: dict[str, Any] = {"scanning": False, "generation": 0}


def _path() -> str:
    return DB_FILE or os.path.join(config.DATA_DIR, "music_library.db")


@contextlib.contextmanager
def db(write: bool = False) -> Iterator[sqlite3.Connection]:
    """A connection with the tables made; a write one commits at the end (or rolls back on an error)."""
    from backend.sqlite_conn import connect

    conn = connect("music", _path())
    done = False
    try:
        for statement in SCHEMA:
            conn.execute(statement)
        yield conn
        done = True
    finally:
        if write and done:
            conn.commit()
        elif write:
            conn.rollback()
        conn.close()


def make_id(kind: str, *words: str) -> str:
    """A short id that stays the same for the same song path, album or artist: "tr-", "al-", "ar-"."""
    text = "\0".join(w.casefold() if kind != "tr" else w for w in words)
    return f"{kind}-" + hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=8).hexdigest()


# --- the folders ----------------------------------------------------------------------------------


def music_roots() -> list[tuple[str, str]]:
    """[(name, path)] of every shared folder named Music (any case), by name."""
    from backend.services.share_access import known_shares

    found = {}
    for share in known_shares():
        name, path = str(share.get("name") or ""), str(share.get("path") or "")
        if name.casefold() == "music" and path.startswith("/"):
            found[name] = os.path.normpath(path)
    return sorted(found.items())


def within(path: str, roots: list[str]) -> str:
    """The normalised path when it lies inside one of the roots, else "" (checked where it is read)."""
    norm = os.path.normpath(str(path or ""))
    for root in roots:
        if norm.startswith(root.rstrip("/") + os.sep):
            return norm
    return ""


# --- the scan -------------------------------------------------------------------------------------


def _number(value: Any) -> int | None:
    try:
        return int(str(value).split("/")[0].strip()[:4]) if value not in (None, "") else None
    except ValueError:
        return None


def read_tags(path: str) -> dict[str, Any]:
    """A song's tags (tinytag); a file it can't read keeps its name as the title."""
    from tinytag import TinyTag, TinyTagException

    name = os.path.splitext(os.path.basename(path))[0]
    try:
        tag = TinyTag.get(path, image=True)
    except (TinyTagException, OSError, ValueError, LookupError, EOFError, struct.error):
        logger.debug("[Music] no tags read from a song", exc_info=True)  # listed by its name, the scan goes on
        tag = None
    artist = str(getattr(tag, "artist", "") or "").strip()
    return {
        "title": str(getattr(tag, "title", "") or "").strip() or name,
        "artist": artist,
        "album": str(getattr(tag, "album", "") or "").strip(),
        "album_artist": str(getattr(tag, "albumartist", "") or "").strip() or artist,
        "track": _number(getattr(tag, "track", None)),
        "disc": _number(getattr(tag, "disc", None)),
        "year": _number(getattr(tag, "year", None)),
        "genre": str(getattr(tag, "genre", "") or "").strip(),
        "duration": float(getattr(tag, "duration", 0) or 0),
        "bitrate": int(getattr(tag, "bitrate", 0) or 0),
        "art": 1 if tag is not None and tag.images.any is not None else 0,
    }


def _walk(root: str) -> Iterator[tuple[str, os.stat_result, str]]:
    """(path, stat, the folder's picture) of each song under root; links are never followed, and an
    encrypted folder is never read: its songs' names would be kept outside it."""
    from backend.encrypted_places import inside_encrypted

    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        if inside_encrypted(folder, resolve=False):
            continue
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        cover = next((e.name for e in entries if e.name.casefold() in COVERS and e.is_file(follow_symlinks=False)), "")
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if depth < MAX_DEPTH:
                    stack.append((e.path, depth + 1))
            elif os.path.splitext(e.name)[1].casefold() in AUDIO and e.is_file(follow_symlinks=False):
                with contextlib.suppress(OSError):  # gone while the scan ran
                    yield e.path, e.stat(follow_symlinks=False), cover


def _scan_root(conn: sqlite3.Connection, root: str, now: float, room: int) -> int:
    """Adds and updates the songs under one root and takes out the ones that went; how many it has."""
    known = {
        r["path"]: (r["mtime_ns"], r["size"], r["cover"])
        for r in conn.execute("SELECT path, mtime_ns, size, cover FROM songs WHERE root = ?", (root,))
    }
    seen: set[str] = set()
    pending = 0
    for path, st, cover in _walk(root):
        if len(seen) >= room:
            logger.warning("[Music] more than %d songs: the rest wait", MAX_SONGS)
            break
        seen.add(path)
        if known.get(path) == (st.st_mtime_ns, st.st_size, cover):
            continue
        tags = read_tags(path)
        conn.execute(
            """INSERT INTO songs (id, path, root, mtime_ns, size, title, artist, album, album_artist, track, disc,
               year, genre, duration, bitrate, suffix, art, cover, added)
               VALUES (:id, :path, :root, :mtime_ns, :size, :title, :artist, :album, :album_artist, :track, :disc,
               :year, :genre, :duration, :bitrate, :suffix, :art, :cover, :added)
               ON CONFLICT(path) DO UPDATE SET mtime_ns = excluded.mtime_ns, size = excluded.size,
               title = excluded.title, artist = excluded.artist, album = excluded.album,
               album_artist = excluded.album_artist, track = excluded.track, disc = excluded.disc,
               year = excluded.year, genre = excluded.genre, duration = excluded.duration,
               bitrate = excluded.bitrate, art = excluded.art, cover = excluded.cover""",
            {
                **tags,
                "id": make_id("tr", path),
                "path": path,
                "root": root,
                "mtime_ns": st.st_mtime_ns,
                "size": st.st_size,
                "suffix": os.path.splitext(path)[1].lstrip(".").casefold(),
                "cover": cover,
                "added": now,
            },
        )
        pending += 1
        if pending >= BATCH:
            conn.commit()
            pending = 0
    gone = [(p,) for p in known if p not in seen]
    conn.executemany("DELETE FROM songs WHERE path = ?", gone)
    conn.commit()
    return len(seen)


def scan(now: float | None = None) -> dict[str, Any]:
    """Brings the library in line with the Music folders whose drives are awake. One scan at a time:
    a second one asked meanwhile returns at once."""
    if not _SCAN.acquire(blocking=False):
        return {"scanned": [], "asleep": [], "busy": True}
    now = time.time() if now is None else now
    from backend.services import sleep_wait

    _STATE["scanning"] = True
    done, asleep = [], []
    try:
        roots = music_roots()
        with db(write=True) as conn:
            paths = [p for _, p in roots]
            for (root,) in conn.execute("SELECT DISTINCT root FROM songs").fetchall():
                if root not in paths:  # a Music folder that is no longer shared, or renamed
                    conn.execute("DELETE FROM songs WHERE root = ?", (root,))
            count = 0
            for name, root in roots:
                if sleep_wait.path_asleep(root):
                    asleep.append(name)
                    continue
                count += _scan_root(conn, root, now, max(0, MAX_SONGS - count))
                done.append(name)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('scanned_at', ?)", (str(now),))
            conn.commit()
        _STATE["generation"] += 1
        logger.info("[Music] library scanned: %d folders, %d asleep", len(done), len(asleep))
    finally:
        _STATE["scanning"] = False
        _SCAN.release()
    return {"scanned": done, "asleep": asleep, "busy": False}


def generation() -> int:
    """Grows with every scan: what was read from the library before is stale."""
    return int(_STATE["generation"])


def summary() -> dict[str, Any]:
    """Counts and the last scan, for the settings card."""
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS songs, COUNT(DISTINCT album_artist || char(0) || album) AS albums FROM songs"
        ).fetchone()
        scanned = conn.execute("SELECT value FROM meta WHERE key = 'scanned_at'").fetchone()
    return {
        "songs": int(row["songs"]),
        "albums": int(row["albums"]),
        "scanned_at": float(scanned["value"]) if scanned else None,
        "scanning": bool(_STATE["scanning"]),
    }


def all_songs() -> list[dict[str, Any]]:
    with db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT {SONG_COLUMNS} FROM songs")]


# --- what each person keeps -----------------------------------------------------------------------


def stars(user: str) -> dict[str, float]:
    with db() as conn:
        return {r["item"]: float(r["at"]) for r in conn.execute("SELECT item, at FROM stars WHERE user = ?", (user,))}


def set_stars(user: str, items: list[str], on: bool, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with db(write=True) as conn:
        if on:
            conn.executemany(
                "INSERT OR IGNORE INTO stars (user, item, at) VALUES (?, ?, ?)", [(user, i, now) for i in items]
            )
        else:
            conn.executemany("DELETE FROM stars WHERE user = ? AND item = ?", [(user, i) for i in items])


def plays(user: str) -> dict[str, tuple[int, float]]:
    with db() as conn:
        rows = conn.execute("SELECT song, count, last FROM plays WHERE user = ?", (user,))
        return {r["song"]: (int(r["count"]), float(r["last"])) for r in rows}


def played(user: str, song: str, at: float) -> None:
    with db(write=True) as conn:
        conn.execute(
            """INSERT INTO plays (user, song, count, last) VALUES (?, ?, 1, ?)
               ON CONFLICT(user, song) DO UPDATE SET count = count + 1, last = MAX(last, excluded.last)""",
            (user, song, at),
        )


def playlists(user: str) -> list[dict[str, Any]]:
    """The person's own playlists (nobody else's), newest change first, each with its song ids."""
    with db() as conn:
        lists = [dict(r) for r in conn.execute("SELECT * FROM playlists WHERE user = ? ORDER BY changed DESC", (user,))]
        for pl in lists:
            rows = conn.execute("SELECT song FROM playlist_songs WHERE playlist = ? ORDER BY pos", (pl["id"],))
            pl["songs"] = [r["song"] for r in rows]
    return lists


def save_playlist(user: str, playlist_id: str, changes: dict[str, Any], now: float | None = None) -> str:
    """Makes a playlist (no id) or changes one of the person's own: name, comment, songs (the whole
    list). Raises LookupError for another person's or a missing one, ValueError past the limits."""
    now = time.time() if now is None else now
    songs = changes.get("songs")
    if songs is not None and len(songs) > MAX_PLAYLIST_SONGS:
        raise ValueError(f"A playlist holds at most {MAX_PLAYLIST_SONGS} songs.")
    with db(write=True) as conn:
        if not playlist_id:
            count = conn.execute("SELECT COUNT(*) FROM playlists WHERE user = ?", (user,)).fetchone()[0]
            if count >= MAX_PLAYLISTS:
                raise ValueError(f"At most {MAX_PLAYLISTS} playlists each.")
            playlist_id = "pl-" + uuid.uuid4().hex[:16]
            conn.execute(
                "INSERT INTO playlists (id, user, name, comment, created, changed) VALUES (?, ?, ?, '', ?, ?)",
                (playlist_id, user, str(changes.get("name") or "")[:200], now, now),
            )
        elif not conn.execute("SELECT 1 FROM playlists WHERE id = ? AND user = ?", (playlist_id, user)).fetchone():
            raise LookupError(playlist_id)
        if changes.get("name") is not None:
            conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (str(changes["name"])[:200], playlist_id))
        if changes.get("comment") is not None:
            conn.execute("UPDATE playlists SET comment = ? WHERE id = ?", (str(changes["comment"])[:200], playlist_id))
        if songs is not None:
            conn.execute("DELETE FROM playlist_songs WHERE playlist = ?", (playlist_id,))
            conn.executemany(
                "INSERT INTO playlist_songs (playlist, pos, song) VALUES (?, ?, ?)",
                [(playlist_id, i, s) for i, s in enumerate(songs)],
            )
        conn.execute("UPDATE playlists SET changed = ? WHERE id = ?", (now, playlist_id))
    return playlist_id


def delete_playlist(user: str, playlist_id: str) -> bool:
    with db(write=True) as conn:
        went = conn.execute("DELETE FROM playlists WHERE id = ? AND user = ?", (playlist_id, user)).rowcount
        if went:
            conn.execute("DELETE FROM playlist_songs WHERE playlist = ?", (playlist_id,))
    return bool(went)
