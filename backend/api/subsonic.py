"""Kiboto's own music server (mkt-s): the Subsonic / OpenSubsonic API phone players speak, at /rest/.

    /rest/<method> or /rest/<method>.view, GET, or POST with the arguments as a form (formPost)

Methods: ping, getLicense, getOpenSubsonicExtensions, getMusicFolders, getIndexes, getArtists,
getArtist, getAlbum, getSong, getMusicDirectory, getCoverArt, stream, download, search3,
getAlbumList2, getRandomSongs, star, unstar, getStarred2, scrobble, getPlaylists, getPlaylist,
createPlaylist, updatePlaylist, deletePlaylist. Answers are XML, or JSON with f=json.

Before anything else: while the household switch is off every address here answers 404; it answers
over HTTPS only, and only to the home network and Tailscale (403 otherwise), as /dav/ does. A player
signs in with the user name and a music phone password (u= with p= or t= and s=;
services/music_phones.py), never the account password; wrong tries count per address
(FAILS in FAIL_WINDOW) and never lock the account. Each person hears the songs of the Music folders
their folder rights open, and keeps their own stars, play counts and playlists.
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from backend import __version__, rate_limit
from backend.config import logger
from backend.services import music_library as ml
from backend.services import music_phones, music_stream
from backend.services import subsonic_view as sv

router = APIRouter(include_in_schema=False)

VERSION = "1.16.1"
NS = "http://subsonic.org/restapi"
FAILS, FAIL_WINDOW = 10, 600.0
MAX_LIST = 500
MAX_FORM = 256 * 1024
METHOD_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Subsonic's error codes
MISSING, WRONG_SIGN_IN, NOT_ALLOWED, NOT_FOUND, GENERIC = 10, 40, 50, 70, 0


class Failed(Exception):
    def __init__(self, code: int, message: str, status: int = 200):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# --- the answer's form ----------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return _CONTROL.sub("", str(value))


def _into(parent: ET.Element, key: str, value: Any) -> None:
    """A JSON-shaped value as Subsonic's XML: plain values are attributes, objects child elements,
    lists repeated elements, "value" the element's text."""
    if isinstance(value, list):
        for item in value:
            _into(parent, key, item)
        return
    el = ET.SubElement(parent, key)
    if not isinstance(value, dict):
        el.text = _text(value)
        return
    for k, v in value.items():
        if isinstance(v, (dict, list)):
            _into(el, k, v)
        elif k == "value":
            el.text = _text(v)
        else:
            el.set(k, _text(v))


def answer(body: dict[str, Any], fmt: str, failed: Failed | None = None) -> Response:
    head: dict[str, Any] = {"status": "failed" if failed else "ok", "version": VERSION, "type": "kiboto"}
    head.update(serverVersion=__version__, openSubsonic=True)
    if failed:
        body = {"error": {"code": failed.code, "message": failed.message}}
    status = failed.status if failed else 200
    if fmt in ("json", "jsonp"):
        return Response(
            content=_json({"subsonic-response": {**head, **body}}), status_code=status, media_type="application/json"
        )
    root = ET.Element("subsonic-response", {"xmlns": NS, **{k: _text(v) for k, v in head.items()}})
    for k, v in body.items():
        _into(root, k, v)
    data = b'<?xml version="1.0" encoding="UTF-8"?>' + ET.tostring(root, encoding="utf-8", xml_declaration=False)
    return Response(content=data, status_code=status, media_type="application/xml; charset=utf-8")


def _json(value: Any) -> bytes:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# --- one request ----------------------------------------------------------------------------------


class Ctx:
    """The request's arguments, the person, their view of the library (worked out when first asked)
    and their rights for one item at a time (stream, cover, star: no library is built for those)."""

    def __init__(self, args: dict[str, list[str]], person: dict[str, Any], headers: Any = None):
        self.args, self.person, self.headers = args, person, headers or {}
        self.user = str(person.get("user_id") or "")
        self._lib: sv.View | None = None
        self._mine: sv.Mine | None = None
        self._readable: Callable[[str], bool] | None = None

    def one(self, name: str, default: str | None = None) -> str | None:
        values = self.args.get(name)
        return values[0] if values else default

    def need(self, name: str) -> str:
        value = self.one(name)
        if value is None or value == "":
            raise Failed(MISSING, f"Required parameter is missing: {name}")
        return value

    def many(self, name: str) -> list[str]:
        return list(self.args.get(name) or [])

    def number(self, name: str, default: int | None, low: int = 0, high: int = 10**9) -> int | None:
        value = self.one(name)
        if value is None or value == "":
            return default
        try:
            return max(low, min(high, int(value)))
        except ValueError as e:
            raise Failed(GENERIC, f"{name} is not a number") from e

    @property
    def readable(self) -> Callable[[str], bool]:
        if self._readable is None:
            self._readable = music_phones.readable(self.person)
        return self._readable

    @property
    def lib(self) -> sv.View:
        if self._lib is None:
            self._lib = sv.library_for(self.person, self.readable)
        return self._lib

    @property
    def mine(self) -> sv.Mine:
        if self._mine is None:
            self._mine = sv.Mine(self.user)
        return self._mine

    def folder(self) -> int | None:
        return self.number("musicFolderId", None)

    def page(self, items: list, count: str, offset: str, default: int = 20) -> list:
        size = self.number(count, default, 0, MAX_LIST) or 0
        start = self.number(offset, 0) or 0
        return items[start : start + size]


def _found(item: Any, what: str) -> Any:
    if item is None:
        raise Failed(NOT_FOUND, f"{what} not found")
    return item


# --- the methods ----------------------------------------------------------------------------------


def _folders(c: Ctx) -> dict:
    names = {path: name for name, path in ml.music_roots()}
    rows = [
        {"id": n, "name": names.get(root, "Music")} for root, n in sorted(c.lib.folders.items(), key=lambda x: x[1])
    ]
    return {"musicFolders": {"musicFolder": rows}}


def _indexes(c: Ctx) -> dict:
    scanned = ml.summary()["scanned_at"] or 0
    index = sv.indexes(c.lib, c.mine, c.folder())
    return {"indexes": {"lastModified": int(scanned * 1000), "ignoredArticles": sv.IGNORED_ARTICLES, "index": index}}


def _artists(c: Ctx) -> dict:
    return {"artists": {"ignoredArticles": sv.IGNORED_ARTICLES, "index": sv.indexes(c.lib, c.mine, c.folder())}}


def _artist(c: Ctx) -> dict:
    ar = _found(c.lib.artist(c.need("id")), "Artist")
    albums = [sv.album(c.lib, a, c.mine) for a in c.lib.albums_of(ar)]
    return {"artist": {**sv.artist(c.lib, ar, c.mine), "album": albums}}


def _songs(c: Ctx, songs: list[sv.Song]) -> list[dict[str, Any]]:
    return [sv.song(s, c.mine) for s in songs]


def _album(c: Ctx) -> dict:
    al = _found(c.lib.album(c.need("id")), "Album")
    return {"album": {**sv.album(c.lib, al, c.mine), "song": _songs(c, c.lib.songs_of(al))}}


def _song(c: Ctx) -> dict:
    return {"song": sv.song(_found(c.lib.song(c.need("id")), "Song"), c.mine)}


def _directory(c: Ctx) -> dict:
    item_id = c.need("id")
    ar = c.lib.artist(item_id) if item_id.startswith("ar-") else None
    if ar is not None:
        kids = [sv.album_dir(a, c.mine) for a in c.lib.albums_of(ar)]
        return {"directory": {"id": ar.id, "name": ar.name, "child": kids}}
    al = _found(c.lib.album(item_id), "Directory")
    out = {"id": al.id, "name": al.name, "parent": al.artist_id, "child": _songs(c, c.lib.songs_of(al))}
    return {"directory": out}


def _search3(c: Ctx) -> dict:
    artists, albums, songs = sv.search(c.lib, c.one("query", "") or "", c.folder())
    return {
        "searchResult3": {
            "artist": [sv.artist(c.lib, a, c.mine) for a in c.page(artists, "artistCount", "artistOffset")],
            "album": [sv.album(c.lib, a, c.mine) for a in c.page(albums, "albumCount", "albumOffset")],
            "song": [sv.song(s, c.mine) for s in c.page(songs, "songCount", "songOffset")],
        }
    }


def _album_list2(c: Ctx) -> dict:
    kind = c.need("type")
    args = {"folder": c.folder(), "genre": c.one("genre"), "fromYear": c.one("fromYear"), "toYear": c.one("toYear")}
    if kind == "byYear" and (args["fromYear"] is None or args["toYear"] is None):
        raise Failed(MISSING, "Required parameter is missing: fromYear, toYear")
    if kind == "byGenre" and not args["genre"]:
        raise Failed(MISSING, "Required parameter is missing: genre")
    want = (c.number("offset", 0) or 0) + (c.number("size", 10, 0, MAX_LIST) or 0)
    try:
        albums = sv.album_list(c.lib, c.mine, kind, args, want)
    except ValueError as e:
        raise Failed(GENERIC, f"Unknown list type: {kind}") from e
    return {"albumList2": {"album": [sv.album(c.lib, a, c.mine) for a in c.page(albums, "size", "offset", 10)]}}


def _random_songs(c: Ctx) -> dict:
    args = {"folder": c.folder(), "genre": c.one("genre")}
    args.update(fromYear=c.number("fromYear", None), toYear=c.number("toYear", None))
    songs = sv.random_songs(c.lib, args, c.number("size", 10, 0, MAX_LIST) or 0)
    return {"randomSongs": {"song": [sv.song(s, c.mine) for s in songs]}}


def _star(on: bool) -> Callable[[Ctx], dict]:
    def run(c: Ctx) -> dict:
        wanted = c.many("id") + c.many("albumId") + c.many("artistId")
        items = [i for i in dict.fromkeys(wanted) if sv.may_open(i, c.readable)]
        ml.set_stars(c.user, items, on)
        return {}

    return run


def _starred2(c: Ctx) -> dict:
    stars, lib = c.mine.stars, c.lib
    artists = [a for a in (lib.artist(i) for i in stars) if a is not None]
    albums = [a for a in (lib.album(i) for i in stars) if a is not None]
    songs = [s for s in (lib.song(i) for i in stars) if s is not None]
    return {
        "starred2": {
            "artist": [sv.artist(lib, a, c.mine) for a in artists],
            "album": [sv.album(lib, a, c.mine) for a in albums],
            "song": [sv.song(s, c.mine) for s in songs],
        }
    }


def _scrobble(c: Ctx) -> dict:
    if (c.one("submission", "true") or "true").lower() == "false":
        return {}  # "now playing": nothing is kept
    times = c.many("time")
    for n, song_id in enumerate(c.many("id")):
        if sv.one_song(song_id, c.readable) is not None:
            try:
                at = int(times[n]) / 1000 if n < len(times) else time.time()
            except ValueError:
                at = time.time()
            ml.played(c.user, song_id, at)
    return {}


# --- playlists (each person's own) ----------------------------------------------------------------


def _playlist(c: Ctx, pl: dict[str, Any], entries: bool) -> dict[str, Any]:
    songs = [s for s in (c.lib.song(i) for i in pl["songs"]) if s is not None]
    out: dict[str, Any] = {
        "id": pl["id"],
        "name": pl["name"],
        "comment": pl["comment"],
        "owner": c.person.get("username", ""),
        "public": False,
        "songCount": len(songs),
        "duration": int(sum(s.duration for s in songs)),
        "created": sv.iso(pl["created"]),
        "changed": sv.iso(pl["changed"]),
    }
    cover = next((s.cover_id for s in songs if s.cover_id), "")
    if cover:
        out["coverArt"] = cover
    if entries:
        out["entry"] = [sv.song(s, c.mine) for s in songs]
    return out


def _own(c: Ctx, playlist_id: str) -> dict[str, Any]:
    pl = next((p for p in ml.playlists(c.user) if p["id"] == playlist_id), None)
    if pl is None:
        raise Failed(NOT_FOUND, "Playlist not found")
    return pl


def _playlists(c: Ctx) -> dict:
    who = c.one("username")
    if who and who.casefold() != str(c.person.get("username") or "").casefold():
        raise Failed(NOT_ALLOWED, "Only your own playlists")
    return {"playlists": {"playlist": [_playlist(c, p, False) for p in ml.playlists(c.user)]}}


def _get_playlist(c: Ctx) -> dict:
    return {"playlist": _playlist(c, _own(c, c.need("id")), True)}


def _create_playlist(c: Ctx) -> dict:
    playlist_id, name = c.one("playlistId", "") or "", c.one("name")
    if not playlist_id and not name:
        raise Failed(MISSING, "Required parameter is missing: name or playlistId")
    songs = [i for i in c.many("songId") if c.lib.song(i)]
    if playlist_id:
        hidden = [i for i in _own(c, playlist_id)["songs"] if not c.lib.song(i)]
        songs += hidden  # songs the person can't open now stay where they were kept
    try:
        playlist_id = ml.save_playlist(c.user, playlist_id, {"name": name, "songs": songs})
    except LookupError as e:
        raise Failed(NOT_FOUND, "Playlist not found") from e
    except ValueError as e:
        raise Failed(GENERIC, str(e)) from e
    return {"playlist": _playlist(c, _own(c, playlist_id), True)}


def _update_playlist(c: Ctx) -> dict:
    pl = _own(c, c.need("playlistId"))
    shown = [i for i in pl["songs"] if c.lib.song(i)]
    hidden = [i for i in pl["songs"] if not c.lib.song(i)]
    drop = set()
    for value in c.many("songIndexToRemove"):
        if value.isdigit():
            drop.add(int(value))
    shown = [s for n, s in enumerate(shown) if n not in drop]
    shown += [i for i in c.many("songIdToAdd") if c.lib.song(i)]
    try:
        ml.save_playlist(
            c.user, pl["id"], {"name": c.one("name"), "comment": c.one("comment"), "songs": shown + hidden}
        )
    except ValueError as e:
        raise Failed(GENERIC, str(e)) from e
    return {}


def _delete_playlist(c: Ctx) -> dict:
    if not ml.delete_playlist(c.user, c.need("id")):
        raise Failed(NOT_FOUND, "Playlist not found")
    return {}


# --- files ----------------------------------------------------------------------------------------


def _cover(c: Ctx) -> Response:
    """A cover by its id: one album's picture for all its songs, made smaller once per size step and
    kept (music_stream.cover); a player that has it already gets 304."""
    source = sv.cover_source(c.need("id"), c.readable)
    has = str(c.headers.get("if-none-match") or "")
    got = music_stream.cover(source, c.number("size", 0, 0, 4000) or 0, has) if source else None
    if not got:
        raise Failed(NOT_FOUND, "Cover art not found")
    data, kind, tag = got
    headers = {"Cache-Control": f"private, max-age={music_stream.COVER_MAX_AGE}", "ETag": tag}
    if data is None:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=kind, headers=headers)


def _file(c: Ctx, song: sv.Song, attachment: bool) -> Response:
    path = music_stream.checked(song.path)
    if not path:
        raise Failed(NOT_FOUND, "Song not found")
    kind = ml.AUDIO.get("." + song.suffix, "application/octet-stream")
    name = song.path.rsplit("/", 1)[-1] if attachment else None
    return FileResponse(path, media_type=kind, filename=name, content_disposition_type="attachment")


def _stream(c: Ctx) -> Response:
    song = _found(sv.one_song(c.need("id"), c.readable), "Song")
    wanted = music_stream.plan(
        {"suffix": song.suffix, "bitrate": song.bitrate},
        c.number("maxBitRate", 0, 0, 10_000) or 0,
        c.one("format", "") or "",
    )
    if wanted:
        started = music_stream.start_conversion(song.path, *wanted)
        if started:
            chunks, kind = started
            return StreamingResponse(chunks, media_type=kind, headers={"Cache-Control": "no-store"})
    return _file(c, song, attachment=False)


def _download(c: Ctx) -> Response:
    return _file(c, _found(sv.one_song(c.need("id"), c.readable), "Song"), attachment=True)


METHODS: dict[str, Callable[[Ctx], Any]] = {
    "ping": lambda c: {},
    "getLicense": lambda c: {"license": {"valid": True}},
    "getOpenSubsonicExtensions": lambda c: {"openSubsonicExtensions": [{"name": "formPost", "versions": [1]}]},
    "getMusicFolders": _folders,
    "getIndexes": _indexes,
    "getArtists": _artists,
    "getArtist": _artist,
    "getAlbum": _album,
    "getSong": _song,
    "getMusicDirectory": _directory,
    "getCoverArt": _cover,
    "stream": _stream,
    "download": _download,
    "search3": _search3,
    "getAlbumList2": _album_list2,
    "getRandomSongs": _random_songs,
    "star": _star(True),
    "unstar": _star(False),
    "getStarred2": _starred2,
    "scrobble": _scrobble,
    "getPlaylists": _playlists,
    "getPlaylist": _get_playlist,
    "createPlaylist": _create_playlist,
    "updatePlaylist": _update_playlist,
    "deletePlaylist": _delete_playlist,
}
# methods that need no sign-in, as the protocol has it
OPEN = ("getOpenSubsonicExtensions",)


# --- signing in -----------------------------------------------------------------------------------


async def _arguments(request: Request) -> dict[str, list[str]]:
    args: dict[str, list[str]] = {}
    for k, v in request.query_params.multi_items():
        args.setdefault(k, []).append(v)
    if request.method == "POST" and "x-www-form-urlencoded" in request.headers.get("content-type", ""):
        body = await request.body()
        if len(body) > MAX_FORM:
            raise Failed(GENERIC, "The request is too large", 413)
        for k, v in urllib.parse.parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True):
            args.setdefault(k, []).append(v)
    return args


def _sign_in(request: Request, args: dict[str, list[str]]) -> dict[str, Any]:
    """The person a player signs in as; Failed for a wrong or missing password and after too many."""
    from backend.auth import counter_ip
    from backend.users_db import note_token_use, renew_token_if_due

    ip = counter_ip(request)
    key = f"subsonic.fail:{ip}"
    wait = rate_limit.waiting(key, FAILS, FAIL_WINDOW)
    if wait:
        raise Failed(WRONG_SIGN_IN, f"Too many wrong sign-ins. Try again in {wait} s.", 429)
    first = {k: (v[0] if v else "") for k, v in args.items()}
    user = first.get("u", "")
    if not user or not (first.get("p") or first.get("t")):
        raise Failed(MISSING, "Required parameter is missing: u, and p or t and s")
    person = music_phones.check(user, first.get("p", ""), first.get("t", ""), first.get("s", ""))
    if person is None:
        rate_limit.hit(key, FAILS, FAIL_WINDOW)
        logger.info("[Music] a wrong phone password from %s", ip)
        raise Failed(WRONG_SIGN_IN, "Wrong username or password.")
    note_token_use(person["token_id"], ip)
    renew_token_if_due(person)
    return person


@router.api_route("/rest/{method}", methods=["GET", "POST"])
async def subsonic(method: str, request: Request) -> Response:
    """Every Subsonic method: the switch, where the request came from, the sign-in, then the method."""
    from backend.api.caldav import open_to

    on = await asyncio.to_thread(music_phones.is_on)
    refused = open_to(request, on)
    if refused is not None:
        return refused
    name = method.removesuffix(".view")
    fmt = (request.query_params.get("f") or "xml").lower()
    run = METHODS.get(name) if METHOD_RE.match(name) else None
    try:
        args = await _arguments(request)
        fmt = (args.get("f") or [fmt])[0].lower()
        if run is None:
            raise Failed(GENERIC, "Not implemented here", 404)
        person = {} if name in OPEN else await asyncio.to_thread(_sign_in, request, args)
        got = await asyncio.to_thread(run, Ctx(args, person, request.headers))
    except Failed as e:
        return answer({}, fmt, e)
    return got if isinstance(got, Response) else answer(got, fmt)
