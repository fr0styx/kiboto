"""Kiboto's own music server (mkt-s): the library of the household's Music folders, and what each
person keeps there (stars, play counts, playlists).

Music folders: every shared folder named "Music" (any case; the folder the catalog's music apps are
given), and since music-6 the folders administrators add and each person's own Music folder they turned
on (music_folders.py; a person's own is heard only by them, and its albums are never grouped with
anyone else's songs). A scan walks them (never following links, at most MAX_DEPTH folders down, hidden folders left
out), reads each new or changed song's tags with tinytag (the reader Kiboto has; no new library) and
notes the picture of its folder (cover.jpg, folder.jpg, ...). A folder whose drive sleeps is left for
a later scan (sleep_wait.path_asleep, asked without waking it) and keeps what it had. The scan runs
while the household switch is on: when it is turned on, then every SCAN_EVERY_S from the scheduler.
Since music-5 the hourly round is a walk (walk: one stat per known folder, and only changed folders
listed again, scan_folders), the full scan runs at night, and the change watch (music_watch.py) scans
the folders it saw change.

Library model (v2, music-2): the tags tinytag gives beyond the common ones (MusicBrainz ids, sort
names, compilation, release type, ReplayGain, several artists or genres...) come from its `other`
fields (TAG_NAMES). Albums are grouped once at the end of a scan (_derive): by MusicBrainz album id,
else by (album name, album artist, album folder), where the album folder of a song in a "CD1" or
"Disc 2" folder is the one above it, and a folder of one album name with several artists and no album
artist is a compilation ("Various Artists"). Ids stay: a song moved or renamed keeps its id (and with
it stars, plays and playlist places), music folders keep their numbers, and an album id that went
(a compilation once split per artist, a moved album) is given to the album holding most of its songs,
or its stars move there once (meta "album_moves").

Who sees what is not decided here: every song is kept once, and the server filters them by the
person's folder rights on each answer (music_phones.readable).

File: data/music_library.db (songs, stars, plays, playlists, playlist_songs, folders, albums, meta; and
since music-1 each person's ratings, play queue and bookmarks). Since music-7 a playlist can be shared
with the household by its owner (playlists.public, off until they share it); who hears which of its
songs is decided per person, as everywhere else.
A v1 file gains columns and tables only; nothing is dropped, so v1 code still reads it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import struct
import threading
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator
from typing import Any

from backend import config
from backend.config import logger

DB_FILE = ""  # tests point it at their own folder; else data/music_library.db
SCAN_EVERY_S = 3600
MAX_SONGS = 300_000
MAX_DEPTH = 12
MAX_PLAYLISTS = 500
MAX_PLAYLIST_SONGS = 5000
MAX_QUEUE_SONGS = 5000
MAX_BOOKMARKS = 1000
MAX_COMMENT = 500
BATCH = 500
SCHEMA_VERSION = 4
TAGS_VERSION = 2  # a song read with an older reader is read again by the next scan
DERIVE_VERSION = 3  # albums, covers, artists and the search index are made again once after an update
MAX_MOVES_KEPT = 200
UNKNOWN_ALBUM = "[Unknown Album]"
UNKNOWN_ARTIST = "[Unknown Artist]"
VARIOUS = "Various Artists"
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
PICTURES = (".jpg", ".jpeg", ".png")
SONG_COLUMNS = (
    "id, path, root, title, artist, album, album_artist, track, disc, year, genre, duration, bitrate, "
    "suffix, size, art, cover, added, album_artist_tag, artists, album_artists, genres, composer, sort_title, "
    "sort_artist, sort_album, sort_album_artist, mb_album, compilation, explicit, disc_subtitle, more, pic_hash, "
    "folder_id, album_id"
)
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS songs (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, root TEXT NOT NULL,
       mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
       album TEXT NOT NULL, album_artist TEXT NOT NULL, track INTEGER, disc INTEGER, year INTEGER,
       genre TEXT NOT NULL, duration REAL NOT NULL, bitrate INTEGER NOT NULL, suffix TEXT NOT NULL,
       art INTEGER NOT NULL, cover TEXT NOT NULL, added REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS songs_root ON songs (root)",
    "CREATE INDEX IF NOT EXISTS songs_artist ON songs (artist)",
    "CREATE INDEX IF NOT EXISTS songs_album_name ON songs (album)",
    "CREATE INDEX IF NOT EXISTS songs_genre ON songs (genre)",
    "CREATE INDEX IF NOT EXISTS songs_added ON songs (added DESC)",
    "CREATE TABLE IF NOT EXISTS stars (user TEXT NOT NULL, item TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (user, item))",
    """CREATE TABLE IF NOT EXISTS plays (user TEXT NOT NULL, song TEXT NOT NULL, count INTEGER NOT NULL,
       last REAL NOT NULL, PRIMARY KEY (user, song))""",
    """CREATE TABLE IF NOT EXISTS playlists (id TEXT PRIMARY KEY, user TEXT NOT NULL, name TEXT NOT NULL,
       comment TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS playlist_songs (playlist TEXT NOT NULL, pos INTEGER NOT NULL, song TEXT NOT NULL,
       PRIMARY KEY (playlist, pos))""",
    "CREATE INDEX IF NOT EXISTS playlists_user_changed ON playlists (user, changed DESC)",
    "CREATE INDEX IF NOT EXISTS playlist_songs_song ON playlist_songs (song)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # v2: each music folder's number, kept for good (a player keeps musicFolderId)
    "CREATE TABLE IF NOT EXISTS folders (id INTEGER PRIMARY KEY, root TEXT NOT NULL UNIQUE, name TEXT NOT NULL)",
    # v2: the albums the last scan grouped (its key, the id it keeps, what it shows)
    """CREATE TABLE IF NOT EXISTS albums (id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
       artist TEXT NOT NULL, artists TEXT NOT NULL, compilation INTEGER NOT NULL, folder_id INTEGER NOT NULL)""",
    # v3: which artist (album artist or a song's own) each song is by, for an artist's picture or star
    """CREATE TABLE IF NOT EXISTS song_artists (song TEXT NOT NULL, artist TEXT NOT NULL, role TEXT NOT NULL,
       PRIMARY KEY (artist, role, song))""",
    # v4 (music-1): each person's ratings (1-5) of songs, albums and artists
    """CREATE TABLE IF NOT EXISTS ratings (user TEXT NOT NULL, item TEXT NOT NULL, rating INTEGER NOT NULL,
       at REAL NOT NULL, PRIMARY KEY (user, item))""",
    # v4: each person's play queue (song ids as a JSON list; current is an index into it, -1 for none)
    """CREATE TABLE IF NOT EXISTS play_queue (user TEXT PRIMARY KEY, songs TEXT NOT NULL, current INTEGER NOT NULL,
       position_ms INTEGER NOT NULL, changed REAL NOT NULL, changed_by TEXT NOT NULL)""",
    # v4: each person's bookmarks, one per song
    """CREATE TABLE IF NOT EXISTS bookmarks (user TEXT NOT NULL, song TEXT NOT NULL, position_ms INTEGER NOT NULL,
       comment TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL, PRIMARY KEY (user, song))""",
    # music-5: each folder a scan went into and its last change (mtime) then; the hourly walk stats these
    # and lists again only those that changed, and the change watch watches them
    "CREATE TABLE IF NOT EXISTS dirs (path TEXT PRIMARY KEY, root TEXT NOT NULL, mtime_ns INTEGER NOT NULL)",
)
# v3 columns of albums: its picture (a folder picture next to cover_song, else the picture in the tags of
# cover_song, whose hash is cover_hash) and how many songs it has
ALBUM_COLUMNS = (
    ("cover_song", "TEXT NOT NULL DEFAULT ''"),
    ("cover_file", "TEXT NOT NULL DEFAULT ''"),
    ("cover_hash", "TEXT NOT NULL DEFAULT ''"),
)
# music-7: whether the owner shares the playlist with the household (Subsonic's public; 0 until they do)
PLAYLIST_COLUMNS = (("public", "INTEGER NOT NULL DEFAULT 0"),)
# songs by words, accents left out ("Bjork" finds "Björk"); SQLite's FTS5, as Notes uses
FTS = """CREATE VIRTUAL TABLE IF NOT EXISTS fts_songs USING fts5(song_id UNINDEXED, title, artist, album,
   album_artist, composer, genre, tokenize = "unicode61 remove_diacritics 2")"""
# v2 columns of songs (added to a v1 file; JSON lists as text; `more` holds the rest as a JSON object)
V2_COLUMNS = (
    ("tags_v", "INTEGER NOT NULL DEFAULT 0"),
    ("album_artist_tag", "TEXT NOT NULL DEFAULT ''"),
    ("artists", "TEXT NOT NULL DEFAULT ''"),
    ("album_artists", "TEXT NOT NULL DEFAULT ''"),
    ("genres", "TEXT NOT NULL DEFAULT ''"),
    ("composer", "TEXT NOT NULL DEFAULT ''"),
    ("sort_title", "TEXT NOT NULL DEFAULT ''"),
    ("sort_artist", "TEXT NOT NULL DEFAULT ''"),
    ("sort_album", "TEXT NOT NULL DEFAULT ''"),
    ("sort_album_artist", "TEXT NOT NULL DEFAULT ''"),
    ("mb_album", "TEXT NOT NULL DEFAULT ''"),
    ("compilation", "INTEGER NOT NULL DEFAULT 0"),
    ("explicit", "TEXT NOT NULL DEFAULT ''"),
    ("disc_subtitle", "TEXT NOT NULL DEFAULT ''"),
    ("more", "TEXT NOT NULL DEFAULT ''"),
    ("pic_hash", "TEXT NOT NULL DEFAULT ''"),
    ("folder_id", "INTEGER NOT NULL DEFAULT 0"),
    ("album_key", "TEXT NOT NULL DEFAULT ''"),
    ("album_id", "TEXT NOT NULL DEFAULT ''"),
    ("moved_from", "TEXT NOT NULL DEFAULT ''"),
)
_SCAN = threading.Lock()
_STATE: dict[str, Any] = {"scanning": False, "generation": 0}
_MIGRATED: set[tuple[str, int]] = set()
_MIGRATE = threading.Lock()
_NO_FTS: set[str] = set()  # files whose SQLite has no FTS5: search reads the library in memory


def _path() -> str:
    return DB_FILE or os.path.join(config.DATA_DIR, "music_library.db")


def _file_key(path: str) -> tuple[str, int]:
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    return (abs_p, ino)


def _ensure_ready(path: str) -> None:
    """Creates tables and runs one-time migrations once per `(abs_path, st_ino)`."""
    key = _file_key(path)
    if key[1] != 0 and key in _MIGRATED:
        return
    from backend.sqlite_conn import connect

    with _MIGRATE:
        key = _file_key(path)
        if key[1] != 0 and key in _MIGRATED:
            return
        conn = connect("music", path, readonly=False)
        try:
            for statement in SCHEMA:
                conn.execute(statement)
            have = {r[1] for r in conn.execute("PRAGMA table_info(songs)")}
            for name, kind in V2_COLUMNS:
                if name not in have:
                    with contextlib.suppress(sqlite3.OperationalError):  # another process added it meanwhile
                        conn.execute(f"ALTER TABLE songs ADD COLUMN {name} {kind}")
            conn.execute("CREATE INDEX IF NOT EXISTS songs_album ON songs (album_id)")
            have = {r[1] for r in conn.execute("PRAGMA table_info(albums)")}
            for name, kind in ALBUM_COLUMNS:
                if name not in have:
                    with contextlib.suppress(sqlite3.OperationalError):
                        conn.execute(f"ALTER TABLE albums ADD COLUMN {name} {kind}")
            have = {r[1] for r in conn.execute("PRAGMA table_info(playlists)")}
            for name, kind in PLAYLIST_COLUMNS:
                if name not in have:
                    with contextlib.suppress(sqlite3.OperationalError):
                        conn.execute(f"ALTER TABLE playlists ADD COLUMN {name} {kind}")
            conn.execute("CREATE INDEX IF NOT EXISTS playlists_public_changed ON playlists (public, changed DESC)")
            try:
                conn.execute(FTS)
            except sqlite3.OperationalError:
                logger.warning("[Music] this SQLite has no FTS5: search reads the library instead")
                _NO_FTS.add(path)
            if not conn.execute("SELECT 1 FROM folders LIMIT 1").fetchone():
                roots = sorted(r[0] for r in conn.execute("SELECT DISTINCT root FROM songs"))
                conn.executemany(
                    "INSERT INTO folders (id, root, name) VALUES (?, ?, ?)",
                    [(n, root, os.path.basename(root)) for n, root in enumerate(roots, 1)],
                )
                conn.execute("UPDATE songs SET folder_id = (SELECT id FROM folders WHERE folders.root = songs.root)")
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
            conn.commit()
        finally:
            conn.close()
        new_key = _file_key(path)
        if new_key[1] != 0:
            _MIGRATED.add(new_key)


@contextlib.contextmanager
def db(write: bool = False) -> Iterator[sqlite3.Connection]:
    """A connection with the tables made; a write one commits at the end (or rolls back on an error)."""
    from backend.sqlite_conn import connect

    path = _path()
    _ensure_ready(path)
    conn = connect("music", path, readonly=not write)
    done = False
    try:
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
    """[(name, path)] of the library's folders: every shared folder named Music (any case), by name, then
    (music-6) the folders administrators added and people's own Music folders (music_folders.roots)."""
    from backend.services import music_folders

    return music_folders.roots()


def within(path: str, roots: list[str]) -> str:
    """The normalised path when it lies inside one of the roots, else "" (checked where it is read)."""
    norm = os.path.normpath(str(path or ""))
    for root in roots:
        if norm.startswith(root.rstrip("/") + os.sep):
            return norm
    return ""


def folder_ids() -> dict[str, int]:
    """{root: its musicFolderId}: numbers kept for good, a new folder gets the next one."""
    with db() as conn:
        return {r["root"]: int(r["id"]) for r in conn.execute("SELECT id, root FROM folders")}


def _number_folders(conn: sqlite3.Connection, roots: list[tuple[str, str]]) -> dict[str, int]:
    have = {r["root"]: int(r["id"]) for r in conn.execute("SELECT id, root FROM folders")}
    for name, root in sorted(roots, key=lambda x: x[1]):
        if root not in have:
            have[root] = max(have.values(), default=0) + 1
            conn.execute("INSERT INTO folders (id, root, name) VALUES (?, ?, ?)", (have[root], root, name))
    return have


# --- reading tags ---------------------------------------------------------------------------------

# what tinytag 2 puts in `other` (names lowercased): ID3 TXXX descriptions and unknown frame ids, Vorbis
# comment names, MP4 atoms and freeform names, ASF names without "WM/"; first one found wins
TAG_NAMES: dict[str, tuple[str, ...]] = {
    "mb_track": ("musicbrainz_trackid", "musicbrainz track id", "musicbrainz/track id"),
    "mb_album": ("musicbrainz_albumid", "musicbrainz album id", "musicbrainz/album id"),
    "mb_artist": ("musicbrainz_artistid", "musicbrainz artist id", "musicbrainz/artist id"),
    "mb_album_artist": ("musicbrainz_albumartistid", "musicbrainz album artist id", "musicbrainz/album artist id"),
    "mb_release_group": (
        "musicbrainz_releasegroupid",
        "musicbrainz release group id",
        "musicbrainz/release group id",
    ),
    "sort_title": ("titlesort", "tsot", "sonm", "titlesortorder", "title-sort", "sort_name"),
    "sort_artist": ("artistsort", "tsop", "soar", "artistsortorder", "artist-sort", "sort_artist"),
    "sort_album": ("albumsort", "tsoa", "soal", "albumsortorder", "album-sort", "sort_album"),
    "sort_album_artist": (
        "albumartistsort",
        "tso2",
        "soaa",
        "albumartistsortorder",
        "album_artist-sort",
        "sort_album_artist",
    ),
    "compilation": ("compilation", "tcmp", "cpil", "iscompilation"),
    "release_types": ("releasetype", "musicbrainz album type", "musicbrainz/album type"),
    "original_date": ("originaldate", "tdor", "originalyear", "originalreleaseyear", "originalreleasetime"),
    "bpm": ("bpm", "tbpm", "tmpo", "beatsperminute"),
    "isrc": ("isrc", "tsrc"),
    "disc_subtitle": ("set_subtitle", "discsubtitle", "tsst"),
    "mood": ("mood", "tmoo"),
    "explicit": ("itunesadvisory", "rtng", "explicit"),
    "track_gain": ("replaygain_track_gain",),
    "track_peak": ("replaygain_track_peak",),
    "album_gain": ("replaygain_album_gain",),
    "album_peak": ("replaygain_album_peak",),
    "r128_track": ("r128_track_gain",),
    "r128_album": ("r128_album_gain",),
}
# several artists or genres in one value, when the tag has no separate values ("AC/DC" stays whole)
ARTIST_SPLIT = re.compile(r"\s*;\s*|\s+/\s+|\s+(?:feat\.|ft\.|featuring)\s+", re.IGNORECASE)
GENRE_SPLIT = re.compile(r"\s*[;/,]\s*")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_GAIN = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _number(value: Any) -> int | None:
    try:
        return int(str(value).split("/")[0].strip()[:4]) if value not in (None, "") else None
    except ValueError:
        return None


def _other(tag: Any, kind: str) -> list[str]:
    """Every value tinytag gave for one of the names of a field (TAG_NAMES), first name first."""
    other = getattr(tag, "other", None) or {}
    for name in TAG_NAMES[kind]:
        values = [str(v).strip() for v in other.get(name) or () if str(v).strip()]
        if values:
            return values
    return []


def _many(main: str, extra: list[str], split: re.Pattern[str]) -> list[str]:
    """The separate values of an artist or genre tag. tinytag gives the first value as the field and
    the rest in `other`; when those rest are the parts of the first (Picard's ARTIST "A feat. B" with
    ARTISTS "A", "B"), the parts are the values. With one value, it is split (ARTIST_SPLIT)."""
    if extra:
        values = extra if all(e.casefold() in main.casefold() for e in extra) else [main, *extra]
    else:
        values = [p for p in split.split(main) if p] if main else []
    seen: dict[str, str] = {}
    for v in values:
        seen.setdefault(v.strip().casefold(), v.strip())
    return [v for v in seen.values() if v]


def _gain(value: list[str]) -> float | None:
    found = _GAIN.search(value[0]) if value else None
    return round(float(found.group(0)), 2) if found else None


def _replay_gain(tag: Any) -> dict[str, float]:
    """OpenSubsonic's replayGain from ReplayGain tags, or R128 ones (Q7.8 dB against -23 LUFS: +5 dB to
    ReplayGain's reference, as players expect)."""
    out = {}
    for kind, key in (("track_gain", "trackGain"), ("album_gain", "albumGain")):
        found = _gain(_other(tag, kind))
        r128 = _gain(_other(tag, "r128_track" if kind == "track_gain" else "r128_album"))
        if found is None and r128 is not None:
            found = round(r128 / 256 + 5, 2)
        if found is not None:
            out[key] = found
    for kind, key in (("track_peak", "trackPeak"), ("album_peak", "albumPeak")):
        found = _gain(_other(tag, kind))
        if found is not None:
            out[key] = found
    return out


def _explicit(values: list[str]) -> str:
    """iTunes advisory (1 or 4 explicit, 2 clean), or an "explicit" tag: "explicit", "clean" or ""."""
    v = (values[0] if values else "").strip().casefold()
    if v in ("1", "4", "yes", "true", "explicit"):
        return "explicit"
    return "clean" if v in ("2", "clean") else ""


def _mb_track(tag: Any) -> str:
    found = _other(tag, "mb_track")
    if found:
        return found[0]
    for value in (getattr(tag, "other", None) or {}).get("ufid") or ():  # ID3 UFID: owner URL, NUL, id
        if "musicbrainz" in str(value):
            hit = _UUID.search(str(value))
            if hit:
                return hit.group(0).lower()
    return ""


def _more(tag: Any) -> dict[str, Any]:
    """What a song shows and nothing sorts or groups by, kept as one JSON object (only what is set)."""
    out: dict[str, Any] = {}
    for kind in ("mb_artist", "mb_album_artist", "mb_release_group"):
        found = _other(tag, kind)
        if found:
            out[kind] = found[0]
    mb_track = _mb_track(tag)
    if mb_track:
        out["mb_track"] = mb_track
    types = [t.strip().casefold() for v in _other(tag, "release_types") for t in GENRE_SPLIT.split(v) if t.strip()]
    if types:
        out["release_types"] = list(dict.fromkeys(types))
    found = _other(tag, "original_date")
    if found:
        out["original_date"] = found[0][:10]
    bpm = _number((_other(tag, "bpm") or [""])[0].split(".")[0])
    if bpm:
        out["bpm"] = bpm
    for kind, name in (("isrc", "isrc"), ("mood", "moods")):
        found = _other(tag, kind)
        if found:
            out[name] = found
    comment = str(getattr(tag, "comment", "") or "").strip()
    if comment:
        out["comment"] = comment[:1000]
    for name, key in (("samplerate", "samplerate"), ("bitdepth", "bitdepth"), ("channels", "channels")):
        value = getattr(tag, name, None)
        if value:
            out[key] = int(value)
    for name in ("track_total", "disc_total"):
        value = _number(getattr(tag, name, None))
        if value:
            out[name] = value
    gain = _replay_gain(tag)
    if gain:
        out["replay_gain"] = gain
    return out


def _json_list(values: list[str]) -> str:
    return json.dumps(values, ensure_ascii=False) if values else ""


def read_tags(path: str) -> dict[str, Any]:
    """A song's tags (tinytag); a file it can't read keeps its name as the title."""
    from tinytag import TinyTag, TinyTagException

    name = os.path.splitext(os.path.basename(path))[0]
    try:
        tag = TinyTag.get(path, image=True)
    except (TinyTagException, OSError, ValueError, LookupError, EOFError, struct.error):
        logger.debug("[Music] no tags read from a song", exc_info=True)  # listed by its name, the scan goes on
        tag = None
    other = getattr(tag, "other", None) or {}
    artist = str(getattr(tag, "artist", "") or "").strip()
    album_artist = str(getattr(tag, "albumartist", "") or "").strip()
    genre = str(getattr(tag, "genre", "") or "").strip()
    picture = tag.images.any if tag is not None else None
    data = getattr(picture, "data", b"") or b""
    first = _other(tag, "compilation")
    return {
        "title": str(getattr(tag, "title", "") or "").strip() or name,
        "artist": artist,
        "album": str(getattr(tag, "album", "") or "").strip(),
        "album_artist": album_artist or artist,
        "track": _number(getattr(tag, "track", None)),
        "disc": _number(getattr(tag, "disc", None)),
        "year": _number(getattr(tag, "year", None)),
        "genre": genre,
        "duration": float(getattr(tag, "duration", 0) or 0),
        "bitrate": int(getattr(tag, "bitrate", 0) or 0),
        "art": 1 if picture is not None else 0,
        "album_artist_tag": album_artist,
        "artists": _json_list(_many(artist, [str(v) for v in other.get("artist") or ()], ARTIST_SPLIT)),
        "album_artists": _json_list(
            _many(album_artist, [str(v) for v in other.get("albumartist") or ()], ARTIST_SPLIT)
        ),
        "genres": _json_list(_many(genre, [str(v) for v in other.get("genre") or ()], GENRE_SPLIT)),
        "composer": str(getattr(tag, "composer", "") or "").strip(),
        "sort_title": (_other(tag, "sort_title") or [""])[0],
        "sort_artist": (_other(tag, "sort_artist") or [""])[0],
        "sort_album": (_other(tag, "sort_album") or [""])[0],
        "sort_album_artist": (_other(tag, "sort_album_artist") or [""])[0],
        "mb_album": (_other(tag, "mb_album") or [""])[0].lower(),
        "compilation": 1 if first and first[0].strip().casefold() in ("1", "true", "yes") else 0,
        "explicit": _explicit(_other(tag, "explicit")),
        "disc_subtitle": (_other(tag, "disc_subtitle") or [""])[0],
        "more": json.dumps(_more(tag), ensure_ascii=False, separators=(",", ":")) if tag is not None else "",
        "pic_hash": hashlib.blake2b(data, digest_size=8).hexdigest() if data else "",
        "tags_v": TAGS_VERSION,
    }


# --- the scan -------------------------------------------------------------------------------------


def _cover_of(folder: str, entries: list[os.DirEntry[str]], above: str) -> str:
    """The folder's picture: cover.jpg and the like, else its only picture, else (a "CD2" folder) "../"
    and its album folder's picture."""
    cover = next((e.name for e in entries if e.name.casefold() in COVERS and e.is_file(follow_symlinks=False)), "")
    if not cover:  # no cover.jpg: a folder's only picture is its cover
        pictures = [e for e in entries if e.name.casefold().endswith(PICTURES) and not e.name.startswith(".")]
        if len(pictures) == 1 and pictures[0].is_file(follow_symlinks=False):
            cover = pictures[0].name
    if not cover and above and disc_of_folder(os.path.basename(folder)):
        cover = "../" + above  # a CD2 folder without a picture shows its album's
    return cover


def _walk(
    root: str, dirs: dict[str, int] | None = None, depth: int = 0, above: str = ""
) -> Iterator[tuple[str, os.stat_result, str]]:
    """(path, stat, the folder's picture) of each song under root; links are never followed, and an
    encrypted folder is never read: its songs' names would be kept outside it. `dirs` (music-5) gets
    each folder gone into with its last change, read before the folder is listed (a change made while
    it is listed is seen by the next walk); `depth` and `above` when root is a folder inside a Music
    folder."""
    from backend.encrypted_places import inside_encrypted

    stack = [(root, depth, above)]
    while stack:
        folder, depth, above = stack.pop()
        if inside_encrypted(folder, resolve=False):
            continue
        try:
            changed = os.stat(folder).st_mtime_ns
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        if dirs is not None:
            dirs[folder] = changed
        cover = _cover_of(folder, entries, above)
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if depth < MAX_DEPTH:
                    stack.append((e.path, depth + 1, "" if cover.startswith("../") else cover))
            elif os.path.splitext(e.name)[1].casefold() in AUDIO and e.is_file(follow_symlinks=False):
                with contextlib.suppress(OSError):  # gone while the scan ran
                    yield e.path, e.stat(follow_symlinks=False), cover


_INSERT = f"""INSERT INTO songs (id, path, root, mtime_ns, size, title, artist, album, album_artist, track, disc,
   year, genre, duration, bitrate, suffix, art, cover, added, folder_id, {", ".join(n for n, _ in V2_COLUMNS[:16])})
   VALUES (:id, :path, :root, :mtime_ns, :size, :title, :artist, :album, :album_artist, :track, :disc,
   :year, :genre, :duration, :bitrate, :suffix, :art, :cover, :added, :folder_id,
   {", ".join(":" + n for n, _ in V2_COLUMNS[:16])})
   ON CONFLICT(path) DO UPDATE SET mtime_ns = excluded.mtime_ns, size = excluded.size, cover = excluded.cover,
   folder_id = excluded.folder_id, title = excluded.title, artist = excluded.artist, album = excluded.album,
   album_artist = excluded.album_artist, track = excluded.track, disc = excluded.disc, year = excluded.year,
   genre = excluded.genre, duration = excluded.duration, bitrate = excluded.bitrate, art = excluded.art,
   {", ".join(f"{n} = excluded.{n}" for n, _ in V2_COLUMNS[:16])}"""
# a song that went and one that came with the same (size, title, artist, album) and a duration within
# a second is the same song moved or renamed
_MOVE_KEY = ("size", "title", "artist", "album")


class _Seen:
    """What one scan found: new paths (for move matching), paths that went, and whether anything changed;
    music-5: the folders it went into with their last change (the change watch watches new ones too)."""

    def __init__(self) -> None:
        self.fresh: list[dict[str, Any]] = []
        self.gone: list[dict[str, Any]] = []
        self.changed = False
        self.dirs: dict[str, int] = {}
        self._gone_ids: set[str] = set()

    def went(self, rows: Iterable[Any]) -> None:
        """Notes songs that went, each once (a folder and the folder above it may both say so)."""
        for r in rows:
            if r["id"] not in self._gone_ids:
                self._gone_ids.add(r["id"])
                self.gone.append(dict(r))


def _free_id(conn: sqlite3.Connection, path: str) -> str:
    """make_id of the path, unless a moved song keeps that id already (then one more word)."""
    song_id = make_id("tr", path)
    while conn.execute("SELECT 1 FROM songs WHERE id = ?", (song_id,)).fetchone():
        song_id = make_id("tr", path, uuid.uuid4().hex)
    return song_id


_GONE_COLUMNS = f"id, path, added, album_id, duration, {', '.join(_MOVE_KEY)}"
_KNOWN_COLUMNS = "path, mtime_ns, size, cover, tags_v"


def _below(top: str) -> tuple[str, str]:
    """The paths under a folder, as `path >= ? AND path < ?` ("0" comes right after "/")."""
    top = top.rstrip("/")
    return top + "/", top + "0"


def _known(rows: Iterable[Any]) -> dict[str, tuple]:
    return {r["path"]: (r["mtime_ns"], r["size"], r["cover"], r["tags_v"]) for r in rows}


def _take(
    conn: sqlite3.Connection,
    song: tuple[str, os.stat_result, str],
    known: dict[str, tuple],
    where: tuple[str, int, float],
    seen_all: _Seen,
) -> bool:
    """Adds or updates one song, its tags read only when it is new or changed; whether it wrote.
    where: (its Music folder, that folder's number, now)."""
    path, st, cover = song
    root, folder_id, now = where
    if known.get(path) == (st.st_mtime_ns, st.st_size, cover, TAGS_VERSION):
        return False
    tags = read_tags(path)
    if tags["disc"] is None:  # no disc tag: a "CD2" folder's number
        tags["disc"] = disc_of_folder(os.path.basename(os.path.dirname(path)))
    row = {
        **tags,
        "id": _free_id(conn, path) if path not in known else "",
        "path": path,
        "root": root,
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "suffix": os.path.splitext(path)[1].lstrip(".").casefold(),
        "cover": cover,
        "added": now,
        "folder_id": folder_id,
    }
    conn.execute(_INSERT, row)
    if path not in known:
        seen_all.fresh.append({k: row[k] for k in ("id", "path", "duration", *_MOVE_KEY)})
    seen_all.changed = True
    return True


def _note_went(conn: sqlite3.Connection, went: list[str], seen_all: _Seen) -> None:
    for i in range(0, len(went), BATCH):
        part = went[i : i + BATCH]
        marks = ",".join("?" * len(part))
        seen_all.went(conn.execute(f"SELECT {_GONE_COLUMNS} FROM songs WHERE path IN ({marks})", part))


def _scan_tree(
    conn: sqlite3.Connection,
    where: tuple[str, int, float],
    top: str,
    room: int,
    seen_all: _Seen,
    start: tuple[int, str] = (0, ""),
) -> int:
    """Adds and updates the songs under `top` (a Music folder, or since music-5 a new folder inside one)
    and notes the ones that went; how many it has. The folders it went into are kept with their last
    change (table dirs), unless the song limit cut it short (then they are listed again next time).
    where: (the Music folder, its number, now); start: top's depth and the picture of the folder above."""
    root = where[0]
    if top == root:
        known = _known(conn.execute(f"SELECT {_KNOWN_COLUMNS} FROM songs WHERE root = ?", (root,)))
    else:
        known = _known(conn.execute(f"SELECT {_KNOWN_COLUMNS} FROM songs WHERE path >= ? AND path < ?", _below(top)))
    seen: set[str] = set()
    dirs: dict[str, int] = {}
    pending = 0
    cut = False
    for song in _walk(top, dirs, *start):
        if len(seen) >= room:
            logger.warning("[Music] more than %d songs: the rest wait", MAX_SONGS)
            cut = True
            break
        seen.add(song[0])
        if _take(conn, song, known, where, seen_all):
            pending += 1
            if pending >= BATCH:
                conn.commit()
                pending = 0
    _note_went(conn, [p for p in known if p not in seen], seen_all)
    if not cut:
        conn.execute("DELETE FROM dirs WHERE path = ? OR (path >= ? AND path < ?)", (top, *_below(top)))
        conn.executemany(
            "INSERT OR REPLACE INTO dirs (path, root, mtime_ns) VALUES (?, ?, ?)",
            [(d, root, m) for d, m in dirs.items()],
        )
        seen_all.dirs.update(dirs)
    conn.commit()
    return len(seen)


def _scan_root(conn: sqlite3.Connection, root: str, now: float, room: int, folder_id: int, seen_all: _Seen) -> int:
    """Adds and updates the songs under one root and notes the ones that went; how many it has."""
    return _scan_tree(conn, (root, folder_id, now), root, room, seen_all)


def _forget_tree(conn: sqlite3.Connection, top: str, seen_all: _Seen) -> None:
    """A folder that went (deleted, moved away, made a link): its songs went, and its folders are forgotten."""
    lo, hi = _below(top)
    seen_all.went(conn.execute(f"SELECT {_GONE_COLUMNS} FROM songs WHERE path >= ? AND path < ?", (lo, hi)))
    conn.execute("DELETE FROM dirs WHERE path = ? OR (path >= ? AND path < ?)", (top, lo, hi))


def _above_cover(root: str, folder: str) -> str:
    """The picture of the folder above a "CD2" folder (what _walk passes down), else ""."""
    if folder == root or not disc_of_folder(os.path.basename(folder)):
        return ""
    parent = os.path.dirname(folder)
    try:
        with os.scandir(parent) as it:
            cover = _cover_of(parent, sorted(it, key=lambda e: e.name), "")
    except OSError:
        return ""
    return "" if cover.startswith("../") else cover


def _depth(root: str, folder: str) -> int:
    return 0 if folder == root else folder[len(root) :].strip("/").count("/") + 1


def _scan_folder(
    conn: sqlite3.Connection, where: tuple[str, int, float], folder: str, room: int, seen_all: _Seen
) -> None:
    """music-5: one folder the change watch or the walk found changed. Its own songs are brought in
    line, a new folder in it is scanned whole and the songs of one that went are taken out; the other
    folders in it are left as they are (each is watched and walked on its own)."""
    from backend.encrypted_places import inside_encrypted

    root = where[0]
    depth = _depth(root, folder)
    try:
        st = os.lstat(folder)
        if not stat.S_ISDIR(st.st_mode) or depth > MAX_DEPTH or inside_encrypted(folder, resolve=False):
            raise NotADirectoryError(folder)
        with os.scandir(folder) as it:
            entries = sorted(it, key=lambda e: e.name)
    except (FileNotFoundError, NotADirectoryError):
        _forget_tree(conn, folder, seen_all)
        return
    except OSError:  # unreadable for now (a drive error): the library keeps what it had
        logger.debug("[Music] could not list %s", folder, exc_info=True)
        return
    cover = _cover_of(folder, entries, _above_cover(root, folder))
    lo, hi = _below(folder)
    mine = "path >= ? AND path < ? AND instr(substr(path, ?), '/') = 0"  # right in this folder
    known = _known(conn.execute(f"SELECT {_KNOWN_COLUMNS} FROM songs WHERE {mine}", (lo, hi, len(lo) + 1)))
    kept_dirs = {r["path"] for r in conn.execute(f"SELECT path FROM dirs WHERE {mine}", (lo, hi, len(lo) + 1))}
    seen: set[str] = set()
    present: set[str] = set()
    for e in entries:
        if e.name.startswith("."):
            continue
        if e.is_dir(follow_symlinks=False):
            present.add(e.path)
        elif os.path.splitext(e.name)[1].casefold() in AUDIO and e.is_file(follow_symlinks=False) and len(seen) < room:
            with contextlib.suppress(OSError):  # gone meanwhile
                song = (e.path, e.stat(follow_symlinks=False), cover)
                seen.add(e.path)
                _take(conn, song, known, where, seen_all)
    _note_went(conn, [p for p in known if p not in seen], seen_all)
    for gone in sorted(kept_dirs - present):
        _forget_tree(conn, gone, seen_all)
    if depth < MAX_DEPTH:
        for new in sorted(present - kept_dirs):
            _scan_tree(conn, where, new, room, seen_all, (depth + 1, "" if cover.startswith("../") else cover))
    conn.execute("INSERT OR REPLACE INTO dirs (path, root, mtime_ns) VALUES (?, ?, ?)", (folder, root, st.st_mtime_ns))
    seen_all.dirs[folder] = st.st_mtime_ns


def _move_key(row: dict[str, Any]) -> tuple:
    return (int(row["size"]), *(str(row[k]).casefold() for k in _MOVE_KEY[1:]))


def _keep_moved(conn: sqlite3.Connection, seen: _Seen) -> int:
    """A song that went and came back elsewhere (moved, renamed, tidied by Kiboto) keeps its id, and with
    it stars, plays and playlist places; then the songs that went are taken out. seen.fresh keeps only
    the songs that are really new. How many moved."""
    came: dict[tuple, list[dict[str, Any]]] = {}
    for row in seen.fresh:
        came.setdefault(_move_key(row), []).append(row)
    moved = 0
    for old in seen.gone:
        match = next(
            (r for r in came.get(_move_key(old), []) if abs(float(r["duration"]) - float(old["duration"])) <= 1.0),
            None,
        )
        conn.execute("DELETE FROM songs WHERE id = ?", (old["id"],))
        if match is None:
            continue
        came[_move_key(old)].remove(match)
        conn.execute(
            "UPDATE songs SET id = ?, added = ?, album_id = ?, moved_from = ? WHERE id = ?",
            (old["id"], old["added"], old["album_id"], old["path"], match["id"]),
        )
        seen.fresh.remove(match)
        moved += 1
    if seen.gone:
        seen.changed = True
    conn.commit()
    return moved


# --- albums ---------------------------------------------------------------------------------------

DISC_FOLDER = re.compile(
    r"^(?:cd|disc|disk|disque|disco|dvd|disquette)\s*[-_.#]?\s*(\d{1,3})(?:\s*[-:_.(\[].*)?$", re.IGNORECASE
)
SIDE_FOLDER = re.compile(r"^(?:side|seite|face|cara|lado)\s*[-_.]?\s*([a-h]|\d{1,2})$", re.IGNORECASE)


def disc_of_folder(name: str) -> int | None:
    """The disc a folder's name stands for ("CD1", "Disc 2", "Disk 03 - Live", "Side B"), else None."""
    hit = DISC_FOLDER.match(name.strip())
    if hit:
        return int(hit.group(1))
    hit = SIDE_FOLDER.match(name.strip())
    if hit:
        word = hit.group(1)
        return int(word) if word.isdigit() else ord(word.casefold()) - ord("a") + 1
    return None


def album_folder(path: str) -> str:
    """The folder that stands for a song's album: its own, or the one above a disc folder."""
    folder = os.path.dirname(path)
    return os.path.dirname(folder) if disc_of_folder(os.path.basename(folder)) else folder


def _list(text: str) -> list[str]:
    try:
        value = json.loads(text) if text else []
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def v1_album_id(row: Any) -> str:
    """The album id v1 gave a song: (album artist, else artist; album), names casefolded."""
    artist = row["album_artist"] or row["artist"] or UNKNOWN_ARTIST
    return make_id("al", artist, row["album"] or UNKNOWN_ALBUM)


def _album_artist(row: Any, various: set[tuple[str, str]]) -> tuple[str, list[str]]:
    """(the album artist shown, the album's artists) for one song."""
    tag = row["album_artist_tag"] if row["tags_v"] else row["album_artist"]
    if tag:
        return tag, _list(row["album_artists"]) or [tag]
    if row["album"] and (row["compilation"] or (album_folder(row["path"]), row["album"].casefold()) in various):
        return VARIOUS, [VARIOUS]
    artist = row["artist"] or UNKNOWN_ARTIST
    return artist, [artist]


def group_albums(rows: list[Any], private: Iterable[str] = ()) -> dict[str, dict[str, Any]]:
    """{album key: {name, artist, artists, compilation, folder_id, songs: [rows]}}. The key is the
    MusicBrainz album id, else (album name, album artist, album folder): two "Greatest Hits" in two
    folders stay two, the discs of one album in CD1/CD2 folders are one, and a folder holding one album
    name by several artists with no album artist (or tagged a compilation) is "Various Artists".
    music-6: a song of a person's own Music folder (`private`: those folders) is never on an album with
    songs from elsewhere, even with the same MusicBrainz id: its key also holds its folder."""
    own = set(private)
    artists_in: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        tag = r["album_artist_tag"] if r["tags_v"] else r["album_artist"]
        if r["album"] and not tag:
            artists_in.setdefault((album_folder(r["path"]), r["album"].casefold()), set()).add(r["artist"].casefold())
    various = {k for k, names in artists_in.items() if len(names) > 1}
    albums: dict[str, dict[str, Any]] = {}
    for r in rows:
        shown, names = _album_artist(r, various)
        name = r["album"] or UNKNOWN_ALBUM
        mbid = r["mb_album"] if r["tags_v"] else ""
        key = "mb:" + mbid if mbid else "\0".join((name.casefold(), shown.casefold(), album_folder(r["path"])))
        if mbid and own and r["root"] in own:
            key += "\0" + r["root"]
        al = albums.setdefault(
            key,
            {
                "name": name,
                "artist": shown,
                "artists": names,
                "compilation": 1 if shown == VARIOUS or r["compilation"] else 0,
                "folder_id": int(r["folder_id"] or 0),
                "songs": [],
            },
        )
        al["songs"].append(r)
    return albums


def _album_ids(albums: dict[str, dict[str, Any]], stored: dict[str, str], before: dict[str, str]) -> dict[str, str]:
    """{key: album id}. A key the last scan had keeps its id. A new one takes the id most of its songs
    had before (a moved album; v1's ids on the first v2 scan), when no album has it yet, else gets
    make_id of (artist, name) as v1 did, or with its key when that is taken."""
    ids: dict[str, str] = {}
    used: set[str] = set()
    for key in albums:
        if key in stored:
            ids[key] = stored[key]
            used.add(stored[key])
    for key in sorted((k for k in albums if k not in ids), key=lambda k: (-len(albums[k]["songs"]), k)):
        al = albums[key]
        had = Counter(before[r["id"]] for r in al["songs"] if before.get(r["id"]))
        pick = next((i for i, _n in sorted(had.items(), key=lambda x: (-x[1], x[0])) if i not in used), "")
        if not pick:
            pick = make_id("al", al["artist"], al["name"])
            if pick in used:
                pick = make_id("al", al["artist"], al["name"], key)
        ids[key] = pick
        used.add(pick)
    return ids


def _move_album_stars(conn: sqlite3.Connection, moves: dict[str, str], now: float) -> None:
    """Stars on an album id that went move to the album holding most of its songs (once), noted in meta."""
    for old, new in moves.items():
        conn.execute(
            "INSERT OR IGNORE INTO stars (user, item, at) SELECT user, ?, at FROM stars WHERE item = ?", (new, old)
        )
        conn.execute("DELETE FROM stars WHERE item = ?", (old,))
    row = conn.execute("SELECT value FROM meta WHERE key = 'album_moves'").fetchone()
    try:
        kept = json.loads(row["value"]) if row else []
    except ValueError:
        kept = []
    kept += [{"from": a, "to": b, "at": now} for a, b in sorted(moves.items())]
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('album_moves', ?)", (json.dumps(kept[-MAX_MOVES_KEPT:]),)
    )


def album_cover(songs: list[Any]) -> tuple[str, str, str]:
    """(cover_song, cover_file, cover_hash) of an album: the first folder picture of its songs, else the
    picture most of its songs carry in their tags, else none."""
    for r in songs:
        if r["cover"]:
            return r["id"], r["cover"], ""
    hashes = Counter(r["pic_hash"] for r in songs if r["art"] and r["pic_hash"])
    if not hashes:
        return "", "", ""
    best = max(hashes.items(), key=lambda x: (x[1], x[0]))[0]
    return next(r["id"] for r in songs if r["pic_hash"] == best), "", best


def _song_artists(conn: sqlite3.Connection, albums: dict[str, dict[str, Any]]) -> None:
    """Every (song, artist id, role) of the library again: album artists and the songs' own artists."""
    rows = set()
    for al in albums.values():
        album_ids = (
            [make_id("ar", al["artist"])] if len(al["artists"]) == 1 else [make_id("ar", n) for n in al["artists"]]
        )
        for r in al["songs"]:
            rows.update((r["id"], a, "albumartist") for a in album_ids)
            names = _list(r["artists"]) or ([r["artist"]] if r["artist"] else [])
            rows.update((r["id"], make_id("ar", n), "artist") for n in names)
    conn.execute("DELETE FROM song_artists")
    conn.executemany("INSERT INTO song_artists (song, artist, role) VALUES (?, ?, ?)", sorted(rows))


def _derive(conn: sqlite3.Connection, now: float, new: set[str]) -> int:
    """Groups the songs into albums (group_albums), gives each its id (_album_ids), moves the stars of
    album ids that went, and writes the albums. `new`: ids of songs that had no album before (a v1 song
    had the one v1 gave it). How many albums."""
    rows = conn.execute(
        """SELECT id, path, root, title, artist, artists, album, album_artist, album_artist_tag, album_artists,
           compilation, mb_album, folder_id, tags_v, album_id, album_key, disc, track, art, cover, pic_hash FROM songs
           ORDER BY disc, track, path"""
    ).fetchall()
    from backend.services import music_folders

    albums = group_albums(rows, music_folders.private())
    stored = {r["key"]: r["id"] for r in conn.execute("SELECT key, id FROM albums")}
    before = {r["id"]: r["album_id"] or ("" if r["id"] in new else v1_album_id(r)) for r in rows}
    ids = _album_ids(albums, stored, before)
    now_ids = set(ids.values())
    holders: dict[str, Counter] = {}
    for key, al in albums.items():
        for r in al["songs"]:
            old = before[r["id"]]
            if old and old not in now_ids:
                holders.setdefault(old, Counter())[ids[key]] += 1
    moves = {old: max(c.items(), key=lambda x: (x[1], x[0]))[0] for old, c in holders.items()}
    if moves:
        _move_album_stars(conn, moves, now)
    changed = [
        (ids[key], key, r["id"])
        for key, al in albums.items()
        for r in al["songs"]
        if r["album_id"] != ids[key] or r["album_key"] != key
    ]
    conn.executemany("UPDATE songs SET album_id = ?, album_key = ? WHERE id = ?", changed)
    conn.execute("DELETE FROM albums")
    conn.executemany(
        """INSERT INTO albums (id, key, name, artist, artists, compilation, folder_id, cover_song, cover_file,
           cover_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                ids[k],
                k,
                a["name"],
                a["artist"],
                json.dumps(a["artists"], ensure_ascii=False),
                a["compilation"],
                a["folder_id"],
                *album_cover(a["songs"]),
            )
            for k, a in albums.items()
        ],
    )
    _song_artists(conn, albums)
    if _path() not in _NO_FTS:
        conn.execute("DELETE FROM fts_songs")
        conn.execute(
            """INSERT INTO fts_songs (song_id, title, artist, album, album_artist, composer, genre)
               SELECT id, title, artist, album, album_artist, composer, genre FROM songs"""
        )
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('derived_v', ?)", (str(DERIVE_VERSION),))
    conn.commit()
    return len(albums)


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
        seen = _Seen()
        with db(write=True) as conn:
            paths = [p for _, p in roots]
            for (root,) in conn.execute("SELECT DISTINCT root FROM songs").fetchall():
                if root not in paths:  # a Music folder that is no longer shared, or renamed
                    conn.execute("DELETE FROM songs WHERE root = ?", (root,))
                    seen.changed = True
            for (root,) in conn.execute("SELECT DISTINCT root FROM dirs").fetchall():
                if root not in paths:
                    conn.execute("DELETE FROM dirs WHERE root = ?", (root,))
            numbers = _number_folders(conn, roots)
            count = 0
            for name, root in roots:
                if sleep_wait.path_asleep(root):
                    asleep.append(name)
                    continue
                count += _scan_root(conn, root, now, max(0, MAX_SONGS - count), numbers[root], seen)
                done.append(name)
            _keep_moved(conn, seen)
            derived = conn.execute("SELECT value FROM meta WHERE key = 'derived_v'").fetchone()
            if seen.changed or not derived or derived["value"] != str(DERIVE_VERSION):
                _derive(conn, now, {r["id"] for r in seen.fresh})
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('scanned_at', ?)", (str(now),))
            conn.commit()
        _STATE["generation"] += 1
        logger.info("[Music] library scanned: %d folders, %d asleep", len(done), len(asleep))
    finally:
        _STATE["scanning"] = False
        _SCAN.release()
    return {"scanned": done, "asleep": asleep, "busy": False}


def sync_roots(new: Iterable[str] = (), now: float | None = None, wait: float = 900.0) -> dict[str, Any]:
    """music-6: a folder was added or removed, or a person turned their own Music folder on or off. Waits
    for a scan that runs (up to `wait` seconds), then takes out the songs of folders no longer in the
    library and scans the new ones whole (those on sleeping drives wait for the walk)."""
    if not _SCAN.acquire(timeout=wait):
        return {"busy": True, "changed": False, "dirs": {}, "asleep": []}
    now = time.time() if now is None else now
    _STATE["scanning"] = True
    try:
        roots = music_roots()
        paths = [p for _, p in roots]
        with db(write=True) as conn:
            gone = [r[0] for r in conn.execute("SELECT DISTINCT root FROM songs") if r[0] not in paths]
            for root in gone:
                conn.execute("DELETE FROM songs WHERE root = ?", (root,))
            for (root,) in conn.execute("SELECT DISTINCT root FROM dirs").fetchall():
                if root not in paths:
                    conn.execute("DELETE FROM dirs WHERE root = ?", (root,))
            if gone:
                _derive(conn, now, set())
        if gone:
            _STATE["generation"] += 1
        out = _by_folders([p for p in sorted(set(new)) if p in paths], now, roots)
        out["removed"] = len(gone)
        return out
    finally:
        _STATE["scanning"] = False
        _SCAN.release()


def root_counts() -> dict[str, int]:
    """music-6: {library folder: how many songs it has}, for the settings card."""
    with db() as conn:
        return {r[0]: int(r[1]) for r in conn.execute("SELECT root, COUNT(*) FROM songs GROUP BY root")}


def _root_of(folder: str, paths: list[str]) -> str:
    return next((p for p in paths if folder == p or folder.startswith(p.rstrip("/") + "/")), "")


def _by_folders(folders: list[str], now: float, roots: list[tuple[str, str]]) -> dict[str, Any]:
    """music-5: scan_folders' and walk's work, with the scan lock held. A Music folder with no folders
    kept yet (new, or kept by a version before music-5) is scanned whole."""
    from backend.services import sleep_wait

    paths = [p for _, p in roots]
    seen = _Seen()
    awake: dict[str, bool] = {}
    with db(write=True) as conn:
        numbers = _number_folders(conn, roots)
        whole = {p for p in paths if not conn.execute("SELECT 1 FROM dirs WHERE root = ? LIMIT 1", (p,)).fetchone()}
        room = max(0, MAX_SONGS - int(conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0]))
        for folder in folders:
            root = _root_of(folder, paths)
            if not root:
                continue
            if root not in awake:
                awake[root] = not sleep_wait.path_asleep(root)
            if not awake[root]:
                continue
            where = (root, numbers[root], now)
            if root in whole:
                whole.discard(root)
                _scan_tree(conn, where, root, room, seen)
            else:
                _scan_folder(conn, where, folder, room, seen)
        _keep_moved(conn, seen)
        if seen.changed:
            _derive(conn, now, {r["id"] for r in seen.fresh})
        conn.commit()
    if seen.changed:
        _STATE["generation"] += 1
    asleep = sorted(name for name, p in roots if awake.get(p) is False)
    return {"busy": False, "changed": seen.changed, "dirs": seen.dirs, "asleep": asleep}


def scan_folders(folders: Iterable[str], now: float | None = None) -> dict[str, Any]:
    """music-5: brings the library in line for these folders only (what the change watch saw change):
    each one's own songs, new folders in it whole, and the songs of folders in it that went. Folders on
    a sleeping drive wait for the walk. One scan at a time: while another runs, {"busy": True}.
    The answer: whether anything changed, the folders gone into ({path: last change}), and the Music
    folders that were asleep."""
    if not _SCAN.acquire(blocking=False):
        return {"busy": True, "changed": False, "dirs": {}, "asleep": []}
    _STATE["scanning"] = True
    try:
        return _by_folders(sorted(set(folders)), time.time() if now is None else now, music_roots())
    finally:
        _STATE["scanning"] = False
        _SCAN.release()


def _changed_below(root: str, kept: dict[str, int]) -> list[str]:
    """The folders under root (root too) whose last change differs from the one kept: one stat each,
    nothing listed. A folder that went is seen by the folder above it."""
    children: dict[str, list[str]] = {}
    lo, _hi = _below(root)
    for path in kept:
        if path.startswith(lo):
            children.setdefault(os.path.dirname(path), []).append(path)
    out = []
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            changed = os.stat(folder, follow_symlinks=False).st_mtime_ns
        except OSError:
            continue
        if kept.get(folder) != changed:
            out.append(folder)
        stack.extend(children.get(folder, ()))
    return out


def walk(now: float | None = None) -> dict[str, Any]:
    """music-5: the walk (every hour, or every six while the change watch runs): every folder the
    library knows is looked at (one stat, no listing) and only the ones whose last change differs are
    listed again, as scan_folders does. That sees songs added, removed or renamed, not a song tagged
    again in place (the nightly full scan does). Music folders on sleeping drives are left for later."""
    if not _SCAN.acquire(blocking=False):
        return {"busy": True, "changed": False, "dirs": {}, "asleep": []}
    from backend.services import sleep_wait

    now = time.time() if now is None else now
    _STATE["scanning"] = True
    try:
        roots = music_roots()
        with db() as conn:
            kept = {r["path"]: int(r["mtime_ns"]) for r in conn.execute("SELECT path, mtime_ns FROM dirs")}
        changed: list[str] = []
        asleep = []
        for name, root in roots:
            if sleep_wait.path_asleep(root):
                asleep.append(name)
            else:
                changed += _changed_below(root, kept) if root in kept else [root]
        out = _by_folders(changed, now, roots)
        with db(write=True) as conn:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('walked_at', ?)", (str(now),))
        out["asleep"] = sorted(set(asleep) | set(out["asleep"]))
        out["looked"] = len(changed)
        return out
    finally:
        _STATE["scanning"] = False
        _SCAN.release()


def kept_folders() -> dict[str, list[str]]:
    """music-5: {Music folder: the folders the library knows in it}, for the change watch."""
    out: dict[str, list[str]] = {}
    with db() as conn:
        for r in conn.execute("SELECT root, path FROM dirs ORDER BY path"):
            out.setdefault(r["root"], []).append(r["path"])
    return out


def generation() -> int:
    """Grows with every scan: what was read from the library before is stale."""
    return int(_STATE["generation"])


def summary() -> dict[str, Any]:
    """Counts and the last scan, for the settings card."""
    with db() as conn:
        songs = conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
        albums = (
            conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
            or conn.execute("SELECT COUNT(DISTINCT album_artist || char(0) || album) FROM songs").fetchone()[0]
        )
        scanned = conn.execute("SELECT value FROM meta WHERE key = 'scanned_at'").fetchone()
        walked = conn.execute("SELECT value FROM meta WHERE key = 'walked_at'").fetchone()
    return {
        "songs": int(songs),
        "albums": int(albums),
        "scanned_at": float(scanned["value"]) if scanned else None,
        "walked_at": float(walked["value"]) if walked else None,  # music-5: the last walk
        "scanning": bool(_STATE["scanning"]),
    }


def all_songs() -> list[dict[str, Any]]:
    with db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT {SONG_COLUMNS} FROM songs")]


def albums_table() -> dict[str, dict[str, Any]]:
    """{album id: name, artist, artists, compilation, folder_id} as the last scan grouped them."""
    with db() as conn:
        rows = conn.execute("SELECT id, name, artist, artists, compilation, folder_id FROM albums")
        return {r["id"]: {**dict(r), "artists": _list(r["artists"])} for r in rows}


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


def _with_songs(conn: sqlite3.Connection, rows: Iterable[Any]) -> list[dict[str, Any]]:
    lists = [dict(r) for r in rows]
    if not lists:
        return lists
    by_pl: dict[str, list[str]] = {str(pl["id"]): [] for pl in lists}
    ids = list(by_pl)
    for idx in range(0, len(ids), 900):
        chunk = ids[idx : idx + 900]
        placeholders = ",".join("?" * len(chunk))
        found = conn.execute(
            f"SELECT playlist, song FROM playlist_songs WHERE playlist IN ({placeholders}) ORDER BY playlist, pos",
            chunk,
        )
        for r in found:
            by_pl[str(r["playlist"])].append(str(r["song"]))
    for pl in lists:
        pl["songs"] = by_pl[str(pl["id"])]
        pl["public"] = bool(pl.get("public"))
    return lists


def playlists(user: str) -> list[dict[str, Any]]:
    """The person's own playlists (nobody else's), newest change first, each with its song ids."""
    with db() as conn:
        return _with_songs(conn, conn.execute("SELECT * FROM playlists WHERE user = ? ORDER BY changed DESC", (user,)))


def shared_playlists(but: str = "") -> list[dict[str, Any]]:
    """music-7: the playlists their owners share with the household (but `but`'s own), newest change first,
    each with all its song ids: whoever asks is shown only the songs they may hear."""
    with db() as conn:
        rows = conn.execute("SELECT * FROM playlists WHERE public = 1 AND user != ? ORDER BY changed DESC", (but,))
        return _with_songs(conn, rows)


def playlist(playlist_id: str) -> dict[str, Any] | None:
    """One playlist by its id, whoever owns it (the caller decides who may see or change it)."""
    with db() as conn:
        found = _with_songs(conn, conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)))
    return found[0] if found else None


def set_public(playlist_id: str, on: bool, user: str | None = None) -> bool:
    """music-7: shares a playlist with the household or stops sharing it. With `user`, only that person's own
    (its owner); without, any (an administrator stopping a share). Its songs and its last change stay."""
    with db(write=True) as conn:
        if user is None:
            res = conn.execute("UPDATE playlists SET public = ? WHERE id = ?", (int(bool(on)), playlist_id))
        else:
            res = conn.execute(
                "UPDATE playlists SET public = ? WHERE id = ? AND user = ?", (int(bool(on)), playlist_id, user)
            )
    return bool(res.rowcount)


def save_playlist(user: str, playlist_id: str, changes: dict[str, Any], now: float | None = None) -> str:
    """Makes a playlist (no id) or changes one of the person's own: name, comment, songs (the whole
    list), and since music-7 whether it is shared (public). Raises LookupError for another person's or a
    missing one, ValueError past the limits."""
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
        if changes.get("public") is not None:  # music-7: a player's updatePlaylist public=
            conn.execute("UPDATE playlists SET public = ? WHERE id = ?", (int(bool(changes["public"])), playlist_id))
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


def ratings(user: str) -> dict[str, int]:
    """The person's ratings: {song, album or artist id: 1 to 5}."""
    with db() as conn:
        rows = conn.execute("SELECT item, rating FROM ratings WHERE user = ?", (user,))
        return {r["item"]: int(r["rating"]) for r in rows}


def set_rating(user: str, item: str, rating: int, now: float | None = None) -> None:
    """Rates an item 1 to 5; 0 takes the rating away. Raises ValueError for anything else."""
    if not 0 <= rating <= 5:
        raise ValueError("A rating is 0 to 5.")
    now = time.time() if now is None else now
    with db(write=True) as conn:
        if rating:
            conn.execute(
                """INSERT INTO ratings (user, item, rating, at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user, item) DO UPDATE SET rating = excluded.rating, at = excluded.at""",
                (user, item, rating, now),
            )
        else:
            conn.execute("DELETE FROM ratings WHERE user = ? AND item = ?", (user, item))


def play_queue(user: str) -> dict[str, Any] | None:
    """The person's saved play queue: {songs, current (an index, -1 for none), position (ms), changed,
    changed_by (the player's name)}, or None."""
    with db() as conn:
        row = conn.execute("SELECT * FROM play_queue WHERE user = ?", (user,)).fetchone()
    if row is None:
        return None
    songs = _list(row["songs"])
    return {
        "songs": songs,
        "current": int(row["current"]),
        "position": int(row["position_ms"]),
        "changed": float(row["changed"]),
        "changed_by": str(row["changed_by"]),
    }


def save_play_queue(
    user: str, songs: list[str], current: int, position_ms: int, client: str, now: float | None = None
) -> None:
    """Keeps the person's play queue (one per person; a later save replaces it, an empty one clears
    it). Raises ValueError past MAX_QUEUE_SONGS."""
    if len(songs) > MAX_QUEUE_SONGS:
        raise ValueError(f"A play queue holds at most {MAX_QUEUE_SONGS} songs.")
    now = time.time() if now is None else now
    current = current if 0 <= current < len(songs) else -1
    with db(write=True) as conn:
        if not songs:
            conn.execute("DELETE FROM play_queue WHERE user = ?", (user,))
            return
        conn.execute(
            """INSERT OR REPLACE INTO play_queue (user, songs, current, position_ms, changed, changed_by)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user, json.dumps(songs), current, max(0, position_ms), now, client[:64]),
        )


def bookmarks(user: str) -> list[dict[str, Any]]:
    """The person's bookmarks, the latest changed first."""
    with db() as conn:
        rows = conn.execute("SELECT * FROM bookmarks WHERE user = ? ORDER BY changed DESC, song", (user,))
        return [dict(r) for r in rows]


def save_bookmark(user: str, song: str, position_ms: int, comment: str, now: float | None = None) -> None:
    """Makes or moves the person's bookmark in a song. Raises ValueError when they already have
    MAX_BOOKMARKS others (counted in the same statement that adds it)."""
    now = time.time() if now is None else now
    with db(write=True) as conn:
        added = conn.execute(
            """INSERT INTO bookmarks (user, song, position_ms, comment, created, changed)
               SELECT ?, ?, ?, ?, ?, ?
               WHERE EXISTS (SELECT 1 FROM bookmarks WHERE user = ? AND song = ?)
                  OR (SELECT COUNT(*) FROM bookmarks WHERE user = ?) < ?
               ON CONFLICT(user, song) DO UPDATE SET position_ms = excluded.position_ms,
                  comment = excluded.comment, changed = excluded.changed""",
            (user, song, max(0, position_ms), comment[:MAX_COMMENT], now, now, user, song, user, MAX_BOOKMARKS),
        ).rowcount
    if not added:
        raise ValueError(f"At most {MAX_BOOKMARKS} bookmarks each.")


def delete_bookmark(user: str, song: str) -> bool:
    with db(write=True) as conn:
        return bool(conn.execute("DELETE FROM bookmarks WHERE user = ? AND song = ?", (user, song)).rowcount)


# --- reading the library without building it (one song, one album: stream, cover, star) ----------

# what the in-memory library (subsonic_view.Library) is built from, in this order
BUILD_COLUMNS = (
    "id, path, root, title, artist, album, album_artist, track, disc, year, genre, duration, bitrate, suffix, "
    "size, art, cover, added, artists, genres, composer, sort_title, sort_artist, sort_album, sort_album_artist, "
    "mb_album, explicit, disc_subtitle, more, pic_hash, folder_id, album_id, album_artists"
)


@contextlib.contextmanager
def build_rows() -> Iterator[tuple[Iterator[tuple], list[tuple], dict[str, int], int]]:
    """(songs as BUILD_COLUMNS tuples, read as they are used, so they are never all held twice; albums
    (id, name, artist, artists, compilation, folder_id, cover_song, cover_file, cover_hash); {root: folder
    id}; the scan generation), all read in one transaction."""
    gen = generation()
    with db() as conn:
        conn.row_factory = None
        conn.execute("BEGIN")
        albums = conn.execute(
            "SELECT id, name, artist, artists, compilation, folder_id, cover_song, cover_file, cover_hash FROM albums"
        ).fetchall()
        folders = {root: int(n) for n, root in conn.execute("SELECT id, root FROM folders")}
        yield conn.execute(f"SELECT {BUILD_COLUMNS} FROM songs"), albums, folders, gen
        conn.rollback()


def song_row(song_id: str) -> tuple | None:
    """One song as a BUILD_COLUMNS tuple, or None."""
    with db() as conn:
        conn.row_factory = None
        return conn.execute(f"SELECT {BUILD_COLUMNS} FROM songs WHERE id = ?", (song_id,)).fetchone()


def first_pictured(album_id: str) -> str:
    """The id of an album's first song with a picture (its own or its folder's), or ""."""
    with db() as conn:
        row = conn.execute(
            "SELECT id FROM songs WHERE album_id = ? AND (art = 1 OR cover != '') ORDER BY disc, track, path LIMIT 1",
            (album_id,),
        ).fetchone()
        return row["id"] if row else ""


def album_row(album_id: str) -> dict[str, Any] | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
        return dict(row) if row else None


def paths_of(item_id: str, limit: int = 2000) -> list[str]:
    """The paths of an album's songs (al-), or an artist's (ar-: as album artist first), at most limit."""
    with db() as conn:
        if item_id.startswith("ar-"):
            rows = conn.execute(
                """SELECT s.path FROM song_artists a JOIN songs s ON s.id = a.song WHERE a.artist = ?
                   ORDER BY a.role, s.path LIMIT ?""",
                (item_id, limit),
            )
        else:
            rows = conn.execute("SELECT path FROM songs WHERE album_id = ? LIMIT ?", (item_id, limit))
        return [r["path"] for r in rows]


def explicit_paths() -> frozenset[str]:
    """The paths of the songs tagged explicit (for a kid whose music leaves them out)."""
    with db() as conn:
        return frozenset(r["path"] for r in conn.execute("SELECT path FROM songs WHERE explicit = 'explicit'"))


def artist_albums(artist_id: str) -> list[str]:
    """The album ids an artist is on (album artist first), for an artist's picture."""
    with db() as conn:
        rows = conn.execute(
            """SELECT s.album_id, MIN(a.role) AS role FROM song_artists a JOIN songs s ON s.id = a.song
               WHERE a.artist = ? GROUP BY s.album_id ORDER BY role, s.album_id""",
            (artist_id,),
        )
        return [r["album_id"] for r in rows if r["album_id"]]


def fts_query(query: str) -> str:
    """The words of a player's search as an FTS5 query: each word a quoted prefix, all of them needed."""
    words = [w for w in query.replace('"', " ").split() if w != "*"]
    return " ".join('"' + w.rstrip("*") + '"*' for w in words if w.rstrip("*"))


def search_ids(query: str) -> list[str] | None:
    """The ids of the songs whose words start with every word of the query (FTS5), or None when this
    library can't search that way (no FTS5, or not indexed since the update): the caller reads instead."""
    text = fts_query(query)
    if not text:
        return []
    with db() as conn:
        if _path() in _NO_FTS:
            return None
        done = conn.execute("SELECT value FROM meta WHERE key = 'derived_v'").fetchone()
        if not done or done["value"] != str(DERIVE_VERSION):
            return None
        try:
            return [r[0] for r in conn.execute("SELECT song_id FROM fts_songs WHERE fts_songs MATCH ?", (text,))]
        except sqlite3.OperationalError:
            return None


# --- a one-time import from Navidrome (music-8) -----------------------------------------------------


def import_index() -> list[dict[str, Any]]:
    """Every song as the import matches it: id, path, root, title, artist, album, album_artist, track, disc,
    duration, album_id."""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, path, root, title, artist, album, album_artist, track, disc, duration, album_id FROM songs"
        )
        return [dict(r) for r in rows]


def artist_known(artist_id: str) -> bool:
    with db() as conn:
        return conn.execute("SELECT 1 FROM song_artists WHERE artist = ? LIMIT 1", (artist_id,)).fetchone() is not None


def import_marks(
    user: str,
    stars: dict[str, float],
    plays: dict[str, tuple[int, float]],
    ratings: dict[str, tuple[int, float]],
) -> dict[str, int]:
    """music-8: stars, play counts and ratings brought over for one person, safe to bring over again: a star
    or a rating the person has here already stays as it is, and a play count becomes the larger of the two
    (never added up). How many of each were new or raised."""
    with db(write=True) as conn:
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO stars (user, item, at) VALUES (?, ?, ?)", [(user, i, at) for i, at in stars.items()]
        )
        starred = conn.total_changes - before
        before = conn.total_changes
        conn.executemany(
            """INSERT INTO plays (user, song, count, last) VALUES (?, ?, ?, ?)
               ON CONFLICT(user, song) DO UPDATE SET count = excluded.count, last = MAX(last, excluded.last)
               WHERE excluded.count > count""",
            [(user, s, int(n), at) for s, (n, at) in plays.items() if n > 0],
        )
        played = conn.total_changes - before
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO ratings (user, item, rating, at) VALUES (?, ?, ?, ?)",
            [(user, i, int(r), at) for i, (r, at) in ratings.items() if 1 <= r <= 5],
        )
        rated = conn.total_changes - before
    return {"stars": starred, "plays": played, "ratings": rated}
