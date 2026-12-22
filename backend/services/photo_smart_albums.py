"""Smart albums in Photos: saved searches that fill themselves.

A smart album is a name, the person who made it, the people and groups invited (as a shared album:
photo_albums.invited) and its rules: who is in the photo, where and when it was taken, the camera,
RAW or not, favourites, words Photos' search finds, things Kib saw in it, a folder. "all" asks a
photo to meet every rule, "any" one of them. Kept in data/photo_smart_albums.json; no list of
photos is kept and nothing is copied: each time the album is shown its rules are read against the
asking person's own library (photo_library), so it stays current and lists only photos that person
may open (Photos access is the files' access). Favourites are always the viewer's own.

A card's count and covers are kept a while (_CARDS) and read again when anything they depend on
changes: the index's photos, the album's rules, the viewer's favourites, the faces. Everything is
read from the index, so no drive wakes. Deleting a smart album never touches a photo.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import posixpath
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import index_stamp, photo_albums, photo_formats, photo_index, photo_library

MAX_SMART = 500
MAX_RULES = 10
MAX_TEXT = 200
MAX_CHOICES = 60
MOSAIC = 3
KINDS = ("person", "place", "thing", "date", "camera", "format", "favourite", "words", "folder")
MATCHES = ("all", "any")
FORMATS = ("raw", "plain")  # a RAW file (alone or with its JPEG or HEIC), or a photo without one
CARD_TTL_S = 600.0
MAX_CARDS = 200
_CARDS: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_CARDS_LOCK = threading.Lock()
_EXTRA = ", p.location_label, p.scene_tags_json, p.camera_make, p.camera_model, (p.thumb_webp IS NOT NULL) AS has_thumb"

Refused = photo_albums.Refused


def _file() -> str:
    return os.path.join(config.DATA_DIR, "photo_smart_albums.json")


def _load() -> dict[str, dict[str, Any]]:
    data = read_json(_file(), {}) or {}
    albums = data.get("albums") if isinstance(data, dict) else None
    return albums if isinstance(albums, dict) else {}


def _save(albums: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(_file(), {"albums": albums})


def _user(principal: Any) -> str:
    return str(getattr(principal, "username", "") or "").lower()


def _bad(message: str) -> Refused:
    return Refused(400, "smart_bad_rule", message)


def _text(value: Any, most: int = MAX_TEXT) -> str:
    return " ".join(str(value or "").split())[:most]


def _date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise _bad("A date is YYYY-MM-DD.") from None


def _folder(value: Any) -> str:
    p = str(value or "").rstrip("/")
    if not p.startswith("/") or "\x00" in p or posixpath.normpath(p) != p or len(p) > 4096:
        raise _bad("A folder is a full path.")
    return p


def _rule(raw: Any) -> dict[str, Any]:
    """One rule as it is kept; Refused (400) for one Photos can't search by."""
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        raise _bad("A rule needs a kind Photos can search by.")
    kind = raw["kind"]
    if kind == "person":
        pid = raw.get("id")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            raise _bad("A person rule names a person.")
        return {"kind": kind, "id": pid}
    if kind in ("place", "thing", "camera"):
        key = _text(raw.get("key"))
        if kind == "thing":
            key = key.lower()
        if not key:
            raise _bad("This rule needs a value.")
        return {"kind": kind, "key": key}
    if kind == "date":
        lo, hi = _date(raw.get("from")), _date(raw.get("to"))
        if not (lo or hi) or (lo and hi and lo > hi):
            raise _bad("A date rule needs a first or last day, the first before the last.")
        return {"kind": kind, "from": lo, "to": hi}
    if kind == "format":
        if raw.get("key") not in FORMATS:
            raise _bad("A file kind is raw or plain.")
        return {"kind": kind, "key": raw["key"]}
    if kind == "words":
        q = _text(raw.get("q"))
        if not q:
            raise _bad("A words rule needs words.")
        return {"kind": kind, "q": q}
    if kind == "folder":
        return {"kind": kind, "path": _folder(raw.get("path"))}
    return {"kind": kind}  # favourite


def parse(match: Any, rules: Any) -> tuple[str, list[dict[str, Any]]]:
    """The album's match ("all" or "any") and rules as they are kept, each once, in the given order."""
    if match not in MATCHES:
        raise _bad('Match is "all" or "any".')
    if not isinstance(rules, list) or not rules:
        raise _bad("A smart album needs at least one rule.")
    if len(rules) > MAX_RULES:
        raise _bad(f"A smart album has at most {MAX_RULES} rules.")
    out: list[dict[str, Any]] = []
    for r in rules:
        one = _rule(r)
        if one not in out:
            out.append(one)
    return match, out


# ---------- reading the rules against one person's library ----------


class Library:
    """One person's library as one answer reads it: every photo once, and what the rules ask of it
    (a person's photos, a search, the favourites) read once however many albums ask."""

    def __init__(self, principal: Any) -> None:
        self.principal = principal
        rows, swaps = photo_library.library_rows(principal, _EXTRA)
        self.rows = sorted(rows, key=lambda r: (-photo_library._time(r), r["canonical_path"]))
        self.swaps = swaps
        self.leads = set(swaps.values())
        self.people: dict[int, tuple[set[int], str]] = {}
        self.words: dict[str, set[int]] = {}
        self.favs: set[int] | None = None

    def person(self, pid: int) -> tuple[set[int], str]:
        if pid not in self.people:
            from backend.services import photo_faces

            if not photo_faces.settings()["enabled"]:
                self.people[pid] = (set(), "")
            else:
                ids, name = photo_faces.files_and_name(pid, self.principal)
                self.people[pid] = ({self.swaps.get(i, i) for i in ids}, name)
        return self.people[pid]

    def found(self, q: str) -> set[int]:
        if q not in self.words:
            self.words[q] = {int(r["file_id"]) for r in photo_library.search_rows(self.principal, q)[1]}
        return self.words[q]

    def favourites(self) -> set[int]:
        if self.favs is None:
            self.favs = photo_library.favourite_ids(self.principal)
        return self.favs

    def test(self, rule: dict[str, Any]) -> Callable[[Any], bool]:
        """Whether a row of the library meets one rule."""
        kind = rule["kind"]
        if kind in ("person", "favourite", "words"):
            ids = (
                self.person(rule["id"])[0]
                if kind == "person"
                else self.favourites()
                if kind == "favourite"
                else self.found(rule["q"])
            )
            return lambda r: int(r["file_id"]) in ids
        if kind == "place":
            return lambda r: photo_library.place_key(r["location_label"] or "") == rule["key"]
        if kind == "thing":
            return lambda r: rule["key"] in photo_library.tags_of(r["scene_tags_json"])
        if kind == "camera":
            want = rule["key"].casefold()
            return lambda r: camera_of(r).casefold() == want
        if kind == "date":
            lo, hi = rule["from"] or "0000", rule["to"] or "9999"
            return lambda r: lo <= photo_library._day(photo_library._time(r)) <= hi
        if kind == "format":
            raw = rule["key"] == "raw"
            return lambda r: (int(r["file_id"]) in self.leads or photo_formats.is_raw(r["canonical_path"])) == raw
        inside = rule["path"] + "/"  # folder: the folder and every folder below it
        return lambda r: str(r["canonical_path"]).startswith(inside)

    def matching(self, album: dict[str, Any]) -> list[Any]:
        """The library's photos the album's rules take, newest first."""
        tests = [self.test(r) for r in album["rules"]]
        join = all if album.get("match") == "all" else any
        return [r for r in self.rows if join(t(r) for t in tests)]


def camera_of(row: Any) -> str:
    """The camera as Photos' details name it: make and model."""
    return " ".join(x for x in (row["camera_make"], row["camera_model"]) if x).strip()


def _labels(album: dict[str, Any], lib: Library | None, principal: Any) -> list[dict[str, Any]]:
    """The rules as the viewer reads them: a person's name only when they are in photos the viewer
    may open, a folder's name only when the viewer may open the folder (its path only to those who
    change the rules)."""
    readable = photo_index.readable(principal)
    manages = _base(album, principal)["can_manage"]
    out = []
    for r in album["rules"]:
        one = dict(r)
        if r["kind"] == "person":
            one["label"] = lib.person(r["id"])[1] if lib is not None else ""
        elif r["kind"] == "folder":
            one["label"] = posixpath.basename(r["path"]) if readable(r["path"] + "/") else ""
            if not manages:
                del one["path"]
        elif r["kind"] == "place":
            one["label"] = photo_library.place_parts(r["key"])[0]
        out.append(one)
    return out


def _base(album: dict[str, Any], principal: Any) -> dict[str, Any]:
    return {
        "id": album["id"],
        "smart": True,
        "title": album["title"],
        "owner": album["owner"],
        "users": album.get("users", []),
        "groups": album.get("groups", []),
        "created_at": album.get("created_at"),
        "added_at": album.get("changed_at") or album.get("created_at"),
        "match": album.get("match", "all"),
        "can_manage": photo_albums.is_admin(principal) or album.get("owner") == _user(principal),
    }


def _key(album: dict[str, Any], principal: Any) -> tuple | None:
    """What a card's count and covers depend on: the album's rules, who asks (their folders), every
    write to the index (photos, places, tags and faces live there), the viewer's favourites and the
    faces switch. None when nothing is kept: no index, an age limit, or a write too recent to trust."""
    who = photo_library._who(principal)
    stamp = index_stamp.look(photo_index._engine().db_path) if who is not None else None
    if who is None or not index_stamp.settled(stamp, time.time()):
        return None
    kinds = {r["kind"] for r in album["rules"]}
    rules = json.dumps([album.get("match"), album["rules"]], sort_keys=True)
    favs: Any = None
    if "favourite" in kinds:
        from backend.services import kib_favorites

        favs = hashlib.sha256("\n".join(kib_favorites.load(principal)).encode()).hexdigest()
    faces: Any = None
    if "person" in kinds:
        from backend.services import photo_faces

        faces = (photo_faces.settings()["enabled"], photo_faces.generation())
    return (album["id"], rules, who, stamp, favs, faces)


def card(album: dict[str, Any], principal: Any, lib: Callable[[], Library]) -> dict[str, Any]:
    """An album's card for this person: how many photos it takes that they may open, the newest three
    with a small picture in the index (`covers`), when the newest was taken, its rules in words."""
    key = _key(album, principal)
    now = time.monotonic()
    with _CARDS_LOCK:
        for k in [k for k, v in _CARDS.items() if now - v["at"] >= CARD_TTL_S]:
            del _CARDS[k]
        kept = _CARDS.get(key) if key is not None else None
    if kept is None:
        library = lib()
        rows = library.matching(album)
        ids = [int(r["file_id"]) for r in rows if r["has_thumb"]][:MOSAIC]
        edges = photo_index.edges(ids)
        kept = {
            "at": now,
            "count": len(rows),
            "covers": [{"file_id": i, "edge": edges.get(i, 0)} for i in ids],
            "newest": photo_library._time(rows[0]) if rows else None,
            "rules": _labels(album, library, principal),
        }
        if key is not None:
            with _CARDS_LOCK:
                _CARDS[key] = kept
                while len(_CARDS) > MAX_CARDS:
                    _CARDS.popitem(last=False)
    covers = kept["covers"]
    return {
        **_base(album, principal),
        "rules": kept["rules"],
        "count": kept["count"],
        "covers": covers,
        "cover_id": covers[0]["file_id"] if covers else None,
        "cover_edge": covers[0]["edge"] if covers else 0,
        "newest": kept["newest"],
    }


def forget_cards() -> None:
    """Drops every kept card (tests)."""
    with _CARDS_LOCK:
        _CARDS.clear()


def _once(principal: Any) -> Callable[[], Library]:
    """The person's library, read the first time an album needs it and then shared."""
    kept: list[Library] = []

    def get() -> Library:
        if not kept:
            kept.append(Library(principal))
        return kept[0]

    return get


def _shown(principal: Any) -> list[dict[str, Any]]:
    me = _user(principal)
    return [a for a in _load().values() if photo_albums.invited(a, me)]


def mine(principal: Any, bare: bool = False) -> list[dict[str, Any]]:
    """The smart albums this person made or is invited to, newest first, each read as them; `bare`:
    without reading any (the sidebar's count)."""
    albums = _shown(principal)
    lib = _once(principal)
    found = [_base(a, principal) if bare else card(a, principal, lib) for a in albums]
    found.sort(key=lambda a: -(a["created_at"] or 0))
    return found


def _get(albums: dict[str, dict[str, Any]], album_id: str, principal: Any) -> dict[str, Any]:
    album = albums.get(album_id)
    if album is None or not (photo_albums.invited(album, _user(principal)) or photo_albums.is_admin(principal)):
        raise Refused(404, "album_not_found", "This album is not there, or you are not invited.")
    return album


def view(album_id: str, principal: Any, offset: int = 0, limit: int = 200) -> dict[str, Any]:
    """A page of the album's photos this person may open, by day, newest first."""
    album = _get(_load(), album_id, principal)
    lib = Library(principal)
    rows = lib.matching(album)
    lights: list[photo_library.Light] = [(int(r["file_id"]), r["canonical_path"], photo_library._time(r)) for r in rows]
    return {
        **_base(album, principal),
        "rules": _labels(album, lib, principal),
        **photo_library.page(lights, principal, offset, limit),
    }


def choices(principal: Any) -> dict[str, Any]:
    """What the rules can name, from this person's library: the named people, places, things, cameras
    and folders with photos, most photos first."""
    lib = Library(principal)
    cams: dict[str, int] = {}
    folders: dict[str, int] = {}
    for r in lib.rows:
        if cam := camera_of(r):
            cams[cam] = cams.get(cam, 0) + 1
        folder = posixpath.dirname(r["canonical_path"])
        folders[folder] = folders.get(folder, 0) + 1
    smart = photo_library.smart_albums(principal)
    people: list[dict[str, Any]] = []
    from backend.services import photo_faces

    if photo_faces.settings()["enabled"]:
        people = [
            {"id": p["person_id"], "name": p["name"], "count": p["count"]}
            for p in photo_faces.people(principal)
            if p["name"]
        ]

    def ranked(counts: dict[str, int]) -> list[dict[str, Any]]:
        return [{"key": k, "count": n} for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:MAX_CHOICES]

    return {
        "people": people[:MAX_CHOICES],
        "places": [{"key": p["key"], "name": p["name"], "count": p["count"]} for p in smart["places"]],
        "things": [{"key": t["key"], "count": t["count"]} for t in smart["things"]],
        "cameras": ranked(cams),
        "folders": [{**f, "name": posixpath.basename(f["key"])} for f in ranked(folders)],
    }


# ---------- making, changing and deleting ----------


@json_locked(lambda *a, **k: _file())
def create(
    principal: Any, title: str, match: Any, rules: Any, users: list[str] | None, groups: list[str] | None
) -> dict[str, Any]:
    if getattr(principal, "role_id", "") == "guest":
        raise Refused(403, "album_guest", "Guests can't make albums.")
    how, kept = parse(match, rules)
    albums = _load()
    if len(albums) >= MAX_SMART:
        raise Refused(409, "album_too_many", "This Kiboto has as many albums as it keeps. Delete one first.")
    me = _user(principal)
    people, teams = photo_albums._who(users, groups, me)
    album_id = secrets.token_hex(8)
    now = time.time()
    albums[album_id] = {
        "id": album_id,
        "title": photo_albums._title(title),
        "owner": me,
        "users": people,
        "groups": teams,
        "created_at": now,
        "changed_at": now,
        "match": how,
        "rules": kept,
    }
    _save(albums)
    return card(albums[album_id], principal, _once(principal))


@json_locked(lambda *a, **k: _file())
def update(album_id: str, principal: Any, changes: dict[str, Any]) -> dict[str, Any]:
    """Renames the album, changes its rules or who is invited: its maker or an administrator."""
    albums = _load()
    album = _get(albums, album_id, principal)
    if not _base(album, principal)["can_manage"]:
        raise Refused(403, "album_not_yours", "Only the person who made the album can change it.")
    if changes.get("title") is not None:
        album["title"] = photo_albums._title(changes["title"])
    if changes.get("rules") is not None or changes.get("match") is not None:
        album["match"], album["rules"] = parse(
            changes.get("match") if changes.get("match") is not None else album.get("match", "all"),
            changes.get("rules") if changes.get("rules") is not None else album["rules"],
        )
        album["changed_at"] = time.time()
    if changes.get("users") is not None or changes.get("groups") is not None:
        album["users"], album["groups"] = photo_albums._who(
            changes["users"] if changes.get("users") is not None else album.get("users", []),
            changes["groups"] if changes.get("groups") is not None else album.get("groups", []),
            album["owner"],
        )
    _save(albums)
    return card(album, principal, _once(principal))


@json_locked(lambda *a, **k: _file())
def delete(album_id: str, principal: Any) -> None:
    """Deletes the album: its rules go; no photo is touched."""
    albums = _load()
    album = _get(albums, album_id, principal)
    if not _base(album, principal)["can_manage"]:
        raise Refused(403, "album_not_yours", "Only the person who made the album can delete it.")
    del albums[album_id]
    _save(albums)


@json_locked(lambda *a, **k: _file())
def forget_person(username: str) -> list[str]:
    """A deleted account: its smart albums go and its name leaves every invitation, so a new account
    with the same name gets none of it. Returns the ids of the albums deleted."""
    name = str(username or "").strip().lower()
    if not name:
        return []
    albums = _load()
    gone = [aid for aid, a in albums.items() if a.get("owner") == name]
    changed = bool(gone)
    for aid in gone:
        del albums[aid]
    for album in albums.values():
        if name in album.get("users", []):
            album["users"] = [u for u in album["users"] if u != name]
            changed = True
    if changed:
        _save(albums)
    return gone
