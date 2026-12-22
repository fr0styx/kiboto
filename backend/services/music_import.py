"""Kiboto's own music server, music-8: a one-time import from Navidrome (an administrator's button in
Settings › Apps › Music).

Where: the installed Navidrome app's data folder (the folder its container has at /data), file
navidrome.db. Navidrome itself is never changed, stopped or asked: Kiboto copies that file (and its
write-ahead log, when there is one) into its own data folder, reads the copy and deletes it. A copy taken
while Navidrome wrote is taken again (at most three times).

What, per person: a Navidrome account whose name is a person's user name here (an active person who may
use the music server; Kiboto's own "kiboto" account in Navidrome is left out) brings over their playlists
(smart playlists are not: Navidrome works those out itself), their stars on songs, albums and artists,
their play counts and their ratings. A song is matched by its path first (Navidrome's path inside its
container turned into the folder here through the container's mounts, else the song's last three path
parts), then by its tags (title, artist and album; the track or the length decides between two).

Safe to run again: a playlist brought over before is refreshed only while nobody changed it here, and is
not made again once its owner deleted it here; a star or rating the person has here already stays; a play
count becomes the larger of the two, never the sum. Brought-over playlists are not shared with the
household until their owner shares them.

The result (data/music_import.json, administrators only): when and by whom, per person how many
playlists, stars, play counts and ratings came over and how many of their songs were not found, the
Navidrome accounts with no person here, how songs were matched, and at most 50 songs not found (title,
artist, album; never whose they were).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import shutil
import sqlite3
import threading
import time
from collections import Counter
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

DB_NAME = "navidrome.db"
DATA_INSIDE = "/data"  # where the catalog's Navidrome keeps its data inside its container
MAX_DB = 2 * 1024**3
MAX_LISTED = 50
TRIES = 3
TAIL = 3  # a path's last parts that match a song when the folders differ (Artist/Album/file)
SOURCE = ""  # tests: a navidrome.db to read instead of finding Navidrome's
_STATE: dict[str, Any] = {"running": False, "error": ""}
_RUN = threading.Lock()


class NotFound(Exception):
    """Navidrome's data is not here; code says why (the page words it)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _file() -> str:
    return os.path.join(config.DATA_DIR, "music_import.json")


def record() -> dict[str, Any]:
    data = read_json(_file(), {})
    data = data if isinstance(data, dict) else {}
    lists = data.get("playlists")
    data["playlists"] = lists if isinstance(lists, dict) else {}
    return data


@json_locked(lambda *a, **k: _file())
def _save(data: dict[str, Any]) -> None:
    atomic_write_json(_file(), data)


def running() -> bool:
    return bool(_STATE["running"])


# --- finding Navidrome's data -----------------------------------------------------------------------


def _mounts(container: dict[str, Any]) -> list[tuple[str, str]]:
    """(inside, here) of the container's folders, the longest inside first."""
    out = [
        (str(m.get("Destination") or "").rstrip("/") or "/", str(m.get("Source") or ""))
        for m in container.get("Mounts") or []
        if isinstance(m, dict) and m.get("Source") and m.get("Destination")
    ]
    return sorted(out, key=lambda x: -len(x[0]))


def find() -> dict[str, Any]:
    """{"db": navidrome.db's path here, "folder": its folder, "mounts": [(inside, here)]}; NotFound says
    why there is none."""
    if SOURCE:
        return {"db": SOURCE, "folder": os.path.dirname(SOURCE), "mounts": []}
    from backend.services import navidrome_phone

    try:
        container = navidrome_phone.find_server()
    except navidrome_phone.NavidromeError as e:
        raise NotFound("music_import_no_docker", str(e)) from e
    if container is None:
        raise NotFound("music_import_not_installed", "Navidrome is not installed, so there is nothing to bring over.")
    mounts = _mounts(container)
    folder = next((here for inside, here in mounts if inside == DATA_INSIDE), "")
    if not folder:
        raise NotFound("music_import_no_data", "Navidrome's data folder could not be found.")
    path = os.path.join(folder, DB_NAME)
    if not os.path.isfile(path):
        raise NotFound("music_import_no_database", "Navidrome has no library yet: its data folder holds no database.")
    if not os.access(path, os.R_OK):
        raise NotFound("music_import_unreadable", "Kiboto can't read Navidrome's database.")
    return {"db": path, "folder": folder, "mounts": mounts}


def status() -> dict[str, Any]:
    """What Settings › Apps › Music shows: where Navidrome's data is (or why not), whether an import runs,
    and the last one's result."""
    out: dict[str, Any] = {"running": running(), "last": record().get("last"), "error": _STATE["error"]}
    try:
        found = find()
    except NotFound as e:
        return {**out, "found": False, "why": e.code, "message": str(e)}
    return {**out, "found": True, "folder": found["folder"]}


# --- the copy ---------------------------------------------------------------------------------------


def _stamp(path: str) -> tuple[int, int]:
    try:
        st = os.stat(path)
    except OSError:
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def copy_db(source: str, into: str) -> str:
    """A copy of Navidrome's database (with its write-ahead log) in `into`; taken again while Navidrome
    wrote during the copy. Navidrome's files are only read."""
    if os.path.getsize(source) > MAX_DB:
        raise NotFound("music_import_too_big", "Navidrome's database is too large to bring over.")
    os.makedirs(into, mode=0o700, exist_ok=True)
    target = os.path.join(into, DB_NAME)
    for _try in range(TRIES):
        before = (_stamp(source), _stamp(source + "-wal"))
        for suffix in ("", "-wal"):
            with contextlib.suppress(FileNotFoundError):  # no write-ahead log: nothing waits in one
                os.remove(target + suffix)
            if suffix == "" or os.path.isfile(source + suffix):
                shutil.copyfile(source + suffix, target + suffix)
        if (_stamp(source), _stamp(source + "-wal")) == before:
            break
        time.sleep(0.5)
    try:
        conn = sqlite3.connect(target)
        try:
            ok = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        ok = None
    if not ok or ok[0] != "ok":
        raise NotFound("music_import_damaged", "The copy of Navidrome's database could not be read. Try again.")
    return target


# --- reading the copy -------------------------------------------------------------------------------


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}  # table: a fixed name of ours


def _when(value: Any) -> float:
    """Navidrome's times ("2024-05-01 12:30:00.123+00:00", "2024-05-01T12:30:00Z") as seconds, else 0."""
    text = str(value or "").strip().replace("T", " ")[:19]
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.UTC).timestamp()
    except ValueError:
        return 0.0


def read(path: str) -> dict[str, Any]:
    """What the import needs of a Navidrome database: accounts, songs, marks, playlists, artists."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        media = _columns(conn, "media_file")
        libraries: dict[Any, str] = {}
        if "library_id" in media and _columns(conn, "library"):
            libraries = {r["id"]: str(r["path"] or "") for r in conn.execute("SELECT id, path FROM library")}
        lib = "library_id" if "library_id" in media else "NULL"
        files = {
            str(r["id"]): {**dict(r), "path": _full(str(r["path"] or ""), libraries.get(r["lib"], ""))}
            for r in conn.execute(
                f"""SELECT id, path, title, artist, album, album_artist, track_number, disc_number, duration,
                    album_id, {lib} AS lib FROM media_file"""
            )
        }
        users = {str(r["id"]): str(r["user_name"]) for r in conn.execute("SELECT id, user_name FROM user")}
        marks = [dict(r) for r in conn.execute("SELECT * FROM annotation")]
        lists = _playlists(conn)
        artists = {}
        if _columns(conn, "artist"):
            artists = {str(r["id"]): str(r["name"] or "") for r in conn.execute("SELECT id, name FROM artist")}
    finally:
        conn.close()
    return {"files": files, "users": users, "marks": marks, "playlists": lists, "artists": artists}


def _full(path: str, library: str) -> str:
    if path.startswith("/") or not library:
        return path
    return library.rstrip("/") + "/" + path


def _playlists(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cols = _columns(conn, "playlist")
    owner = "owner_id" if "owner_id" in cols else "owner"
    rules = "rules" if "rules" in cols else "NULL"
    out = []
    for r in conn.execute(f"SELECT id, name, comment, {owner} AS owner, {rules} AS rules FROM playlist ORDER BY name"):
        smart = str(r["rules"] or "").strip() not in ("", "null", "{}")
        tracks = conn.execute("SELECT media_file_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY id", (r["id"],))
        out.append(
            {
                "id": str(r["id"]),
                "name": str(r["name"] or ""),
                "comment": str(r["comment"] or ""),
                "owner": str(r["owner"] or ""),
                "smart": smart,
                "songs": [] if smart else [str(t[0]) for t in tracks],
            }
        )
    return out


# --- matching songs ---------------------------------------------------------------------------------


def _fold(text: Any) -> str:
    from backend.services.subsonic_view import fold

    return " ".join(fold(str(text or "")).split())


def _tail(path: str) -> str:
    return "/".join(path.replace("\\", "/").rstrip("/").split("/")[-TAIL:])


class Matcher:
    """Navidrome's songs matched to the library's: by path (through the container's folders), by the last
    parts of the path, then by tags."""

    def __init__(self, songs: list[dict[str, Any]], mounts: list[tuple[str, str]]):
        self.mounts = mounts
        self.by_path = {os.path.normpath(s["path"]): s for s in songs}
        tails: dict[str, list[dict[str, Any]]] = {}
        tags: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for s in songs:
            tails.setdefault(_tail(s["path"]), []).append(s)
            for who in {s["artist"], s["album_artist"]} - {""}:
                tags.setdefault((_fold(s["title"]), _fold(who), _fold(s["album"])), []).append(s)
        self.by_tail = {k: v[0] for k, v in tails.items() if len(v) == 1}
        self.by_tags = tags
        self.how: Counter[str] = Counter()
        self._seen: dict[str, dict[str, Any] | None] = {}

    def here(self, inside: str) -> str:
        """Navidrome's path inside its container as the folder here, or "" outside its folders."""
        for into, here in self.mounts:
            if inside == into or inside.startswith(into.rstrip("/") + "/"):
                return os.path.normpath(here + inside[len(into.rstrip("/")) :])
        return ""

    def quietly(self, f: dict[str, Any]) -> dict[str, Any] | None:
        """The song here, not counted in how songs were matched (an album's songs, to find the album)."""
        return self._seen[str(f["id"])] if str(f["id"]) in self._seen else self._match(f)[0]

    def song(self, f: dict[str, Any]) -> dict[str, Any] | None:
        key = str(f["id"])
        if key not in self._seen:
            self._seen[key], how = self._match(f)
            self.how[how] += 1
        return self._seen[key]

    def _match(self, f: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        path = str(f.get("path") or "")
        found = self.by_path.get(self.here(path)) if path.startswith("/") else None
        found = found or self.by_tail.get(_tail(path)) if path else found
        if found is not None:
            return found, "path"
        title, album = _fold(f.get("title")), _fold(f.get("album"))
        many: list[dict[str, Any]] = []
        for who in {str(f.get("artist") or ""), str(f.get("album_artist") or "")} - {""}:
            many += [s for s in self.by_tags.get((title, _fold(who), album), []) if s not in many]
        if not many:
            return None, "missing"
        same = [
            s for s in many if s["track"] == f.get("track_number") and (s["disc"] or 1) == (f.get("disc_number") or 1)
        ]
        pool = same or many
        length = float(f.get("duration") or 0)
        return min(pool, key=lambda s: abs(float(s["duration"] or 0) - length)), "tags"


# --- bringing it over -------------------------------------------------------------------------------


def _people(users: dict[str, str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """{navidrome account id: the person here} and the Navidrome accounts with nobody of that name."""
    from backend.services import music_phones, navidrome_phone
    from backend.users_db import get_user_by_username

    matched: dict[str, dict[str, Any]] = {}
    nobody: list[str] = []
    for nd_id, name in sorted(users.items(), key=lambda x: x[1].lower()):
        if name.lower() == navidrome_phone.OWN_ACCOUNT:
            continue
        user = get_user_by_username(name)
        if user and user.get("status") == "active" and music_phones.may_use(str(user.get("role_id") or "")):
            matched[nd_id] = user
        else:
            nobody.append(name)
    return matched, nobody


def _marks(nd: dict[str, Any], m: Matcher, nd_user: str, missing: set[str]) -> tuple[dict, dict, dict]:
    """One person's stars, play counts and ratings, as ids here."""
    from backend.services import music_library as ml

    files, stars, plays, ratings = nd["files"], {}, {}, {}
    mine = [a for a in nd["marks"] if str(a.get("user_id")) == nd_user]
    wanted = {str(a.get("item_id")) for a in mine if a.get("item_type") == "album"}
    albums: dict[str, Counter[str]] = {}
    for f in files.values():  # a Navidrome album is the album here most of its matched songs are in
        s = m.quietly(f) if str(f.get("album_id")) in wanted else None
        if s is not None and s["album_id"]:
            albums.setdefault(str(f["album_id"]), Counter())[s["album_id"]] += 1
    for a in mine:
        kind, item = str(a.get("item_type") or ""), str(a.get("item_id") or "")
        here = ""
        if kind == "media_file" and item in files:
            s = m.song(files[item])
            here = s["id"] if s else ""
            if not s:
                missing.add(item)
        elif kind == "album" and item in albums:
            here = albums[item].most_common(1)[0][0]
        elif kind == "artist" and nd["artists"].get(item):
            ar = ml.make_id("ar", nd["artists"][item])
            here = ar if ml.artist_known(ar) else ""
        if not here:
            continue
        if a.get("starred"):
            stars[here] = _when(a.get("starred_at")) or time.time()
        if kind == "media_file" and int(a.get("play_count") or 0) > 0:
            plays[here] = (int(a["play_count"]), _when(a.get("play_date")) or time.time())
        if 1 <= int(a.get("rating") or 0) <= 5:
            ratings[here] = (int(a["rating"]), time.time())
    return stars, plays, ratings


def _lists(nd: dict[str, Any], m: Matcher, nd_user: str, user: dict[str, Any], rec: dict, missing: set[str]) -> dict:
    """One person's playlists: made, refreshed while unchanged here, or left as they are."""
    from backend.services import music_library as ml

    counts = Counter[str]()
    owner_name = nd["users"].get(nd_user, "")
    uid = str(user["id"])
    for pl in nd["playlists"]:
        if pl["owner"] not in (nd_user, owner_name):
            continue
        if pl["smart"]:
            counts["smart"] += 1
            continue
        songs = []
        for f_id in pl["songs"]:
            s = m.song(nd["files"][f_id]) if f_id in nd["files"] else None
            if s is None:
                missing.add(f_id)
            else:
                songs.append(s["id"])
        songs = songs[: ml.MAX_PLAYLIST_SONGS]
        key = f"{nd_user}/{pl['id']}"
        was = rec["playlists"].get(key)
        if isinstance(was, dict):
            here = ml.playlist(str(was.get("id") or ""))
            if here is None or here["user"] != uid:
                counts["gone"] += 1  # deleted here: not made again
                continue
            if abs(float(here["changed"]) - float(was.get("changed") or 0)) > 0.001:
                counts["kept"] += 1  # changed here since: left as it is
                continue
            ml.save_playlist(uid, here["id"], {"songs": songs})
            counts["updated"] += 1
            pl_id = here["id"]
        else:
            try:
                pl_id = ml.save_playlist(uid, "", {"name": pl["name"], "comment": pl["comment"], "songs": songs})
            except ValueError:
                counts["full"] += 1
                continue
            counts["made"] += 1
        changed = (ml.playlist(pl_id) or {}).get("changed")
        rec["playlists"][key] = {"id": pl_id, "changed": changed}
    return counts


def run(by: str = "", now: float | None = None) -> dict[str, Any]:
    """Brings over what Navidrome kept for each matching person; the result (also kept as the last one).
    Raises NotFound when Navidrome's data is not there, RuntimeError while another import runs."""
    from backend.services import music_library as ml

    if not _RUN.acquire(blocking=False):
        raise RuntimeError("An import from Navidrome is running already.")
    _STATE.update(running=True, error="")
    into = os.path.join(config.DATA_DIR, "cache", "music-import")
    try:
        found = find()
        nd = read(copy_db(found["db"], into))
        m = Matcher(ml.import_index(), found["mounts"])
        people, nobody = _people(nd["users"])
        rec = record()
        out_people, missing_all = [], set()
        for nd_user, user in people.items():
            missing: set[str] = set()
            stars, plays, ratings = _marks(nd, m, nd_user, missing)
            done = ml.import_marks(str(user["id"]), stars, plays, ratings)
            lists = _lists(nd, m, nd_user, user, rec, missing)
            out_people.append(
                {
                    "name": str(user["username"]),
                    **done,
                    **{f"playlists_{k}": v for k, v in lists.items()},
                    "missing": len(missing),
                }
            )
            missing_all |= missing
        result = {
            "at": time.time() if now is None else now,
            "by": by,
            "people": out_people,
            "nobody": nobody,
            "matched": {"path": m.how["path"], "tags": m.how["tags"], "missing": m.how["missing"]},
            "missing": [_named(nd["files"][i]) for i in sorted(missing_all, key=lambda i: _sort(nd["files"][i]))][
                :MAX_LISTED
            ],
        }
        rec["last"] = result
        _save(rec)
        return result
    finally:
        shutil.rmtree(into, ignore_errors=True)
        _STATE["running"] = False
        _RUN.release()


def _named(f: dict[str, Any]) -> dict[str, str]:
    return {
        "title": str(f.get("title") or ""),
        "artist": str(f.get("artist") or ""),
        "album": str(f.get("album") or ""),
    }


def _sort(f: dict[str, Any]) -> tuple[str, str, str]:
    return (_fold(f.get("artist")), _fold(f.get("album")), _fold(f.get("title")))


def run_quietly(by: str = "") -> None:
    """run() for a thread: what went wrong is logged and shown in Settings (its code), never raised."""
    try:
        run(by)
    except NotFound as e:
        _STATE["error"] = e.code
        logger.warning("[Music] the import from Navidrome stopped: %s", e)
    except (RuntimeError, OSError, sqlite3.Error, ValueError, LookupError) as e:
        _STATE["error"] = "music_import_failed"
        logger.warning("[Music] the import from Navidrome stopped: %s", type(e).__name__)
