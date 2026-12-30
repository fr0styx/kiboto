"""Kiboto's own music server (mkt-s): the Subsonic / OpenSubsonic API phone players speak, at /rest/.

    /rest/<method> or /rest/<method>.view, GET, or POST with the arguments as a form (formPost)

Methods: ping, getLicense, getOpenSubsonicExtensions, getMusicFolders, getIndexes, getArtists,
getArtist, getAlbum, getSong, getMusicDirectory, getCoverArt, stream, download, search3,
getAlbumList2, getRandomSongs, star, unstar, getStarred2, scrobble, getPlaylists, getPlaylist,
createPlaylist, updatePlaylist, deletePlaylist; and since music-1 the calls older and newer players
make: getUser, getUsers (the person themselves only), getGenres, getSongsByGenre, getAlbumList,
search, search2, getStarred, setRating, getPlayQueue, savePlayQueue (and ByIndex: OpenSubsonic's
indexBasedQueue), getScanStatus, startScan (administrators), getBookmarks, createBookmark,
deleteBookmark, getAvatar (one's own); since music-6 tokenInfo; since music-7 getNowPlaying. Podcasts, shares, videos, the jukebox,
chat and accounts answer empty or "not allowed" (REFUSED), so no player breaks on them. Answers are XML, or JSON with
f=json.

Before anything else: while the household switch is off every address here answers 404; it answers
over HTTPS only, and only to the home network and Tailscale (403 otherwise), as /dav/ does. A player
signs in with the user name and a music phone password (u= with p= or t= and s=;
services/music_phones.py), never the account password, or (music-6, OpenSubsonic's
apiKeyAuthentication) with a music key alone (apiKey=; with u, p, t or s too it is error 43, a wrong
key error 44; tokenInfo names the key's person); wrong tries count per address
(FAILS in FAIL_WINDOW) and never lock the account. Each person hears the songs of the Music folders
their folder rights open, and keeps their own stars, play counts and playlists.

music-7: an owner shares a playlist with the household (updatePlaylist public=true; off until they do).
Everyone else sees it, read only, with only the songs they may hear themselves (its count, length and
cover too), and not at all while they may hear none of it; only its owner changes it (Kiboto's My
account › Music shares it too, and an administrator can stop sharing it there). getNowPlaying tells a
person what their own players play (each phone password or music key by its name), never anyone else's
listening (services/music_now.py).

music-8: a person who turned online extras on (never a kid; services/music_extras.py) gets, through the
calls players already make, artist and album notes from MusicBrainz (getArtistInfo, getArtistInfo2,
getAlbumInfo, getAlbumInfo2), lyrics from LRCLIB (getLyrics, and OpenSubsonic's songLyrics:
getLyricsBySongId) and an album's front cover from the Cover Art Archive when it has no picture of its own
(getCoverArt). With extras off they answer empty, as a server with nothing to say does. Nothing is asked
about music only in a person's own private Music folder.

stream sends the file, or the song converted (services/music_stream.py). Since music-4 a conversion
is kept, a busy server makes a player wait a little for a slot, timeOffset (OpenSubsonic
transcodeOffset) and estimateContentLength are honoured, the person's own format is used when the
player names none, and each person has at most four streams at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from backend import __version__, rate_limit
from backend.config import logger
from backend.services import music_extras, music_folders, music_now, music_phones, music_stream
from backend.services import music_library as ml
from backend.services import subsonic_view as sv

router = APIRouter(include_in_schema=False)

VERSION = "1.16.1"
NS = "http://subsonic.org/restapi"
FAILS, FAIL_WINDOW = 10, 600.0
MAX_LIST = 500
MAX_FORM = 256 * 1024
METHOD_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Subsonic's error codes, and OpenSubsonic's for apiKey (music-6): this way of signing in is not the one
# (tokenInfo after a password), two ways at once, a wrong key
MISSING, WRONG_SIGN_IN, NOT_ALLOWED, NOT_FOUND, GENERIC = 10, 40, 50, 70, 0
NOT_THIS_WAY, TWO_WAYS, WRONG_KEY = 42, 43, 44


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
        self._extras: bool | None = None

    @property
    def extras(self) -> bool:
        """music-8: the person's online extras are on."""
        if self._extras is None:
            self._extras = music_phones.extras_on(self.person)
        return self._extras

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
            self._mine = sv.Mine(self.user, extras=self.extras)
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


def _listed(c: Ctx) -> list[sv.Album]:
    """The albums of getAlbumList2's (and getAlbumList's) type, the page asked for."""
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
    return c.page(albums, "size", "offset", 10)


def _album_list2(c: Ctx) -> dict:
    return {"albumList2": {"album": [sv.album(c.lib, a, c.mine) for a in _listed(c)]}}


def _songs_by_genre(c: Ctx) -> dict:
    size, start = c.number("count", 10, 0, MAX_LIST) or 0, c.number("offset", 0) or 0
    songs = sv.songs_by_genre(c.lib, c.need("genre"), c.folder(), start, size)
    return {"songsByGenre": {"song": [sv.song(s, c.mine) for s in songs]}}


def _album_list(c: Ctx) -> dict:
    """getAlbumList (v1): the same lists as getAlbumList2, each album as a folder."""
    return {"albumList": {"album": [sv.album_dir(a, c.mine) for a in _listed(c)]}}


def _artist_v1(c: Ctx, ar: sv.Artist) -> dict[str, Any]:
    return {"id": ar.id, "name": ar.name, **c.mine.marks(ar.id)}


def _search2(c: Ctx) -> dict:
    artists, albums, songs = sv.search(c.lib, c.one("query", "") or "", c.folder())
    return {
        "searchResult2": {
            "artist": [_artist_v1(c, a) for a in c.page(artists, "artistCount", "artistOffset")],
            "album": [sv.album_dir(a, c.mine) for a in c.page(albums, "albumCount", "albumOffset")],
            "song": [sv.song(s, c.mine) for s in c.page(songs, "songCount", "songOffset")],
        }
    }


def _search_v1(c: Ctx) -> dict:
    """search (v1): songs by any words, narrowed by artist, album and title, and newer than a time."""
    fields = {"artist": c.one("artist"), "album": c.one("album"), "title": c.one("title")}
    words = " ".join(w for w in [c.one("any"), *fields.values()] if w)
    _artists, _albums, songs = sv.search(c.lib, words, None)
    for field, value in fields.items():
        if value:
            want = sv.fold(value)
            songs = [s for s in songs if want in sv.fold(getattr(s, field) or "")]
    newer = c.number("newerThan", 0, 0, 10**16) or 0
    if newer:
        songs = [s for s in songs if s.added * 1000 > newer]
    offset = c.number("offset", 0) or 0
    shown = c.page(songs, "count", "offset", 20)
    return {"searchResult": {"offset": offset, "totalHits": len(songs), "match": [sv.song(s, c.mine) for s in shown]}}


def _random_songs(c: Ctx) -> dict:
    args = {"folder": c.folder(), "genre": c.one("genre")}
    args.update(fromYear=c.number("fromYear", None), toYear=c.number("toYear", None))
    songs = sv.random_songs(c.lib, args, c.number("size", 10, 0, MAX_LIST) or 0)
    return {"randomSongs": {"song": [sv.song(s, c.mine) for s in songs]}}


def _similar_songs(key: str) -> Callable[[Ctx], dict]:
    def run(c: Ctx) -> dict:
        item_id = c.need("id")
        if not c.lib.has(item_id):
            raise Failed(NOT_FOUND, "Item not found")
        count = c.number("count", 50, 0, MAX_LIST) or 0
        return {key: {"song": _songs(c, sv.similar_songs(c.lib, item_id, count))}}

    return run


def _top_songs(c: Ctx) -> dict:
    artist = c.one("artist", "") or ""
    count = c.number("count", 50, 0, MAX_LIST) or 0
    return {"topSongs": {"song": _songs(c, sv.top_songs(c.lib, c.mine, artist, count))}}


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


def _starred(c: Ctx) -> dict:
    """getStarred (v1): getStarred2's items, albums as folders."""
    stars, lib = c.mine.stars, c.lib
    artists = [a for a in (lib.artist(i) for i in stars) if a is not None]
    albums = [a for a in (lib.album(i) for i in stars) if a is not None]
    songs = [s for s in (lib.song(i) for i in stars) if s is not None]
    return {
        "starred": {
            "artist": [_artist_v1(c, a) for a in artists],
            "album": [sv.album_dir(a, c.mine) for a in albums],
            "song": [sv.song(s, c.mine) for s in songs],
        }
    }


def _set_rating(c: Ctx) -> dict:
    item, rating = c.need("id"), c.number("rating", None, -1, 6)
    if rating is None:
        raise Failed(MISSING, "Required parameter is missing: rating")
    if not 0 <= rating <= 5:
        raise Failed(GENERIC, "A rating is 0 to 5.")
    if not sv.may_open(item, c.readable):
        raise Failed(NOT_FOUND, "Not found")
    ml.set_rating(c.user, item, rating)
    return {}


def _scrobble(c: Ctx) -> dict:
    if (c.one("submission", "true") or "true").lower() == "false":
        _now_playing_said(c)  # "now playing": kept in memory for the person's own players only (music-7)
        return {}
    times = c.many("time")
    for n, song_id in enumerate(c.many("id")):
        if sv.one_song(song_id, c.readable) is not None:
            try:
                at = int(times[n]) / 1000 if n < len(times) else time.time()
            except ValueError:
                at = time.time()
            ml.played(c.user, song_id, at)
    return {}


# --- playlists (each person's own; since music-7 the household's shared ones, read only) -----------


def _playlist(c: Ctx, pl: dict[str, Any], entries: bool, owner: str = "") -> dict[str, Any]:
    """A playlist as the person may hear it: only their songs (count, length and cover too). owner: the
    user name of another person's shared one, which is read only here."""
    songs = [s for s in (c.lib.song(i) for i in pl["songs"]) if s is not None]
    own = pl["user"] == c.user
    out: dict[str, Any] = {
        "id": pl["id"],
        "name": pl["name"],
        "comment": pl["comment"],
        "owner": c.person.get("username", "") if own else owner,
        "public": bool(pl.get("public")),
        "songCount": len(songs),
        "duration": int(sum(s.duration for s in songs)),
        "created": sv.iso(pl["created"]),
        "changed": sv.iso(pl["changed"]),
    }
    if not own:
        out["readonly"] = True  # OpenSubsonic: only its owner changes it
    cover = next((s.cover_id for s in songs if s.cover_id), "")
    if cover:
        out["coverArt"] = cover
    if entries:
        out["entry"] = [sv.song(s, c.mine) for s in songs]
    return out


def _shared(c: Ctx) -> list[tuple[dict[str, Any], str]]:
    """The other people's shared playlists this person hears at least one song of, with their owners."""
    lists = ml.shared_playlists(but=c.user)
    names = music_phones.owners({p["user"] for p in lists})
    return [(p, names[p["user"]]) for p in lists if p["user"] in names and any(c.lib.song(i) for i in p["songs"])]


def _seen(c: Ctx, playlist_id: str) -> tuple[dict[str, Any], str] | None:
    """The person's own playlist, or another person's shared one they hear a song of; None for any other."""
    pl = ml.playlist(playlist_id)
    if pl is None:
        return None
    if pl["user"] == c.user:
        return pl, ""
    return next(((p, o) for p, o in _shared(c) if p["id"] == playlist_id), None) if pl["public"] else None


def _own(c: Ctx, playlist_id: str) -> dict[str, Any]:
    """The person's own playlist to change; another person's shared one is "not allowed" (read only)."""
    seen = _seen(c, playlist_id)
    if seen is None:
        raise Failed(NOT_FOUND, "Playlist not found")
    if seen[0]["user"] != c.user:
        raise Failed(NOT_ALLOWED, "Only its owner can change this playlist")
    return seen[0]


def _playlists(c: Ctx) -> dict:
    who = c.one("username")
    if who and who.casefold() != str(c.person.get("username") or "").casefold():
        raise Failed(NOT_ALLOWED, "Only your own playlists")
    mine = [_playlist(c, p, False) for p in ml.playlists(c.user)]
    return {"playlists": {"playlist": mine + [_playlist(c, p, False, o) for p, o in _shared(c)]}}


def _get_playlist(c: Ctx) -> dict:
    pl, owner = _found(_seen(c, c.need("id")), "Playlist")
    return {"playlist": _playlist(c, pl, True, owner)}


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
    public = (c.one("public") or "").lower()
    changes = {"name": c.one("name"), "comment": c.one("comment"), "songs": shown + hidden}
    if public in ("true", "false"):
        changes["public"] = public == "true"  # music-7: shared with the household, or not
    try:
        ml.save_playlist(c.user, pl["id"], changes)
    except ValueError as e:
        raise Failed(GENERIC, str(e)) from e
    return {}


def _delete_playlist(c: Ctx) -> dict:
    playlist_id = c.need("id")
    if not ml.delete_playlist(c.user, playlist_id):
        _own(c, playlist_id)  # another person's shared one: not allowed; anything else: not found
        raise Failed(NOT_FOUND, "Playlist not found")
    return {}


# --- now playing: the person's own players only (music-7) -----------------------------------------


def _now_playing_said(c: Ctx) -> None:
    """scrobble submission=false: the last of its songs the person may hear plays now on this player."""
    for song_id in reversed(c.many("id")):
        s = sv.one_song(song_id, c.readable)
        if s is not None:
            music_now.playing(c.user, str(c.person.get("token_id") or ""), s.id, s.duration)
            return


def _players(user: str) -> dict[str, tuple[int, str]]:
    """The person's phone passwords and music keys: {token id: (a number that stays, its name)}."""
    items = sorted(music_phones.listing(user) + music_phones.keys(user), key=lambda p: (p["created_at"], p["token_id"]))
    return {p["token_id"]: (n, str(p["name"])) for n, p in enumerate(items, 1)}


def _now_playing(c: Ctx) -> dict:
    """getNowPlaying: what the person's own players play now, each by its name; never another person's."""
    players = _players(c.user) if c.user else {}
    now = time.time()
    out = []
    for e in music_now.of(c.user, now):
        s, player = c.lib.song(e["song"]), players.get(e["player"])
        if s is None or player is None:  # a song they may no longer hear, a phone password removed
            continue
        row = {**sv.song(s, c.mine), "username": c.person.get("username", "")}
        row.update(minutesAgo=int(max(0.0, now - e["at"]) // 60), playerId=player[0], playerName=player[1])
        out.append(row)
    return {"nowPlaying": {"entry": out}}


# --- the person: their account, play queue, bookmarks; the scan -----------------------------------


def _yourself(c: Ctx) -> None:
    """Accounts are Kiboto's: a player may ask about the person signed in, nobody else."""
    who = c.one("username")
    if who and who.casefold() != str(c.person.get("username") or "").casefold():
        raise Failed(NOT_ALLOWED, "Only your own account")


def _user_row(c: Ctx) -> dict[str, Any]:
    """The person as Subsonic's user: what a player may do here (stream, download, playlists, covers;
    never settings, accounts, shares, podcasts or the jukebox) and their music folders."""
    roles: dict[str, bool] = {name: name in ROLES for name in ROLES + NO_ROLES}
    return {"username": c.person.get("username", ""), **roles, "folder": sorted(c.lib.folders.values())}


ROLES = ("scrobblingEnabled", "downloadRole", "playlistRole", "coverArtRole", "streamRole")
NO_ROLES = (
    "adminRole",
    "settingsRole",
    "uploadRole",
    "commentRole",
    "podcastRole",
    "jukeboxRole",
    "shareRole",
    "videoConversionRole",
)


def _user(c: Ctx) -> dict:
    _yourself(c)
    return {"user": _user_row(c)}


def _users(c: Ctx) -> dict:
    return {"users": {"user": [_user_row(c)]}}


def _avatar(c: Ctx) -> Response:
    """The person's own Kiboto picture (an uploaded one; a ready-made drawing is a picture players
    can't show, so it is "not found" as no picture is)."""
    from backend.services import avatars

    _yourself(c)
    path = avatars.picture_file(c.user) if c.user else None
    data = b""
    if path:
        with contextlib.suppress(OSError), open(path, "rb") as f:  # removed meanwhile: as no picture
            data = f.read(4 * 1024 * 1024)
    if not data:
        raise Failed(NOT_FOUND, "No picture")
    return Response(content=data, media_type="image/webp", headers={"Cache-Control": "private, max-age=3600"})


def _queue(c: Ctx, by_index: bool) -> dict:
    """The person's play queue, as they may hear it now (a song whose folder was shut is left out)."""
    q = ml.play_queue(c.user)
    if q is None:
        return {}
    kept = [(n, s) for n, s in enumerate(c.lib.song(i) for i in q["songs"]) if s is not None]
    now = next((k for k, (n, _s) in enumerate(kept) if n == q["current"]), None)
    out: dict[str, Any] = {"username": c.person.get("username", "")}
    if now is not None:
        out.update({"currentIndex": now} if by_index else {"current": kept[now][1].id})
    out.update(position=q["position"], changed=sv.iso(q["changed"]), changedBy=q["changed_by"])
    out["entry"] = [sv.song(s, c.mine) for _n, s in kept]
    return {"playQueueByIndex" if by_index else "playQueue": out}


def _save_queue(c: Ctx, by_index: bool) -> dict:
    """Keeps the queue a player sends (songs the person may hear; others are left out), with the song
    playing and where in it; no songs clears it."""
    asked = c.many("id")
    if len(asked) > ml.MAX_QUEUE_SONGS:
        raise Failed(GENERIC, f"A play queue holds at most {ml.MAX_QUEUE_SONGS} songs.")
    kept = [(n, i) for n, i in enumerate(asked) if c.lib.song(i) is not None]
    if by_index:
        at = c.number("currentIndex", 0 if asked else None, -1)
        if asked and (at is None or not 0 <= at < len(asked)):
            raise Failed(GENERIC, "currentIndex is outside the queue")
        now = next((k for k, (n, _i) in enumerate(kept) if n == at), -1)
    else:
        current = c.one("current")
        now = next((k for k, (_n, i) in enumerate(kept) if i == current), -1)
    songs = [i for _n, i in kept]
    position = c.number("position", 0) or 0
    ml.save_play_queue(c.user, songs, now, position, _CONTROL.sub("", c.one("c", "") or ""))
    return {}


def _bookmarks(c: Ctx) -> dict:
    out = []
    for b in ml.bookmarks(c.user):
        s = c.lib.song(b["song"])
        if s is None:
            continue
        row = {"position": int(b["position_ms"]), "username": c.person.get("username", ""), "comment": b["comment"]}
        row.update(created=sv.iso(b["created"]), changed=sv.iso(b["changed"]), entry=sv.song(s, c.mine))
        out.append(row)
    return {"bookmarks": {"bookmark": out}}


def _create_bookmark(c: Ctx) -> dict:
    song = _found(sv.one_song(c.need("id"), c.readable), "Song")
    position = c.number("position", None)
    if position is None:
        raise Failed(MISSING, "Required parameter is missing: position")
    try:
        ml.save_bookmark(c.user, song.id, position, c.one("comment", "") or "")
    except ValueError as e:
        raise Failed(GENERIC, str(e)) from e
    return {}


def _delete_bookmark(c: Ctx) -> dict:
    if not ml.delete_bookmark(c.user, c.need("id")):
        raise Failed(NOT_FOUND, "Bookmark not found")
    return {}


def _is_admin(c: Ctx) -> bool:
    from backend.auth import has_scope

    return has_scope([str(s) for s in c.person.get("role_scopes") or []], "system:config")


def _scan_status(c: Ctx) -> dict:
    """Whether a scan runs, how many songs the person hears, how many music folders, the last scan."""
    state = ml.summary()
    out: dict[str, Any] = {"scanning": state["scanning"], "count": len(c.lib.visible())}
    out["folderCount"] = len(c.lib.folders)
    if state["scanned_at"]:
        out["lastScan"] = sv.iso(state["scanned_at"])
    return {"scanStatus": out}


def _scan_soon() -> None:
    threading.Thread(target=ml.scan, name="music-scan", daemon=True).start()


def _start_scan(c: Ctx) -> dict:
    """An administrator's player asks for a scan now (Kiboto's own "Look for new music")."""
    if not _is_admin(c):
        raise Failed(NOT_ALLOWED, "Only an administrator can start a scan")
    if not ml.summary()["scanning"]:
        _scan_soon()
    out = _scan_status(c)
    out["scanStatus"]["scanning"] = True
    return out


# --- calls answered empty or refused, so no player breaks (podcasts, shares, videos, accounts) ------

MANAGE_IN_KIBOTO = "Manage this in Kiboto"


def _empty(key: str, inner: str) -> Callable[[Ctx], dict]:
    return lambda c: {key: {inner: []}}


def _refuse(message: str) -> Callable[[Ctx], dict]:
    def run(c: Ctx) -> dict:
        raise Failed(NOT_ALLOWED, message)

    return run


def _none_here(what: str) -> Callable[[Ctx], dict]:
    def run(c: Ctx) -> dict:
        raise Failed(NOT_FOUND, f"{what} not found")

    return run


REFUSED: dict[str, Callable[[Ctx], dict]] = {
    "getPodcasts": _empty("podcasts", "channel"),
    "getNewestPodcasts": _empty("newestPodcasts", "episode"),
    "getPodcastEpisode": _none_here("Podcast episode"),
    **dict.fromkeys(
        (
            "refreshPodcasts",
            "createPodcastChannel",
            "deletePodcastChannel",
            "deletePodcastEpisode",
            "downloadPodcastEpisode",
        ),
        _refuse("Podcasts are not kept here"),
    ),
    "getShares": _empty("shares", "share"),
    **dict.fromkeys(("createShare", "updateShare", "deleteShare"), _refuse("Share links are made in Kiboto's Files")),
    "getVideos": _empty("videos", "video"),
    **dict.fromkeys(("getVideoInfo", "getCaptions", "hls"), _none_here("Video")),
    **dict.fromkeys(
        (
            "jukeboxControl",
            "getChatMessages",
            "addChatMessage",
            "createUser",
            "updateUser",
            "deleteUser",
            "changePassword",
        ),
        _refuse(MANAGE_IN_KIBOTO),
    ),
}


# --- files ----------------------------------------------------------------------------------------


def _cover(c: Ctx) -> Response:
    """A cover by its id: one album's picture for all its songs, made smaller once per size step and
    kept (music_stream.cover); a player that has it already gets 304. No picture (none of its own, none online,
    or not one the person may see) is the protocol's error 70 with HTTP 404, so a player that looks only at the
    status, or reads any 200 as a picture, shows its own placeholder instead of keeping a broken picture."""
    source = sv.cover_source(c.need("id"), c.readable)
    has = str(c.headers.get("if-none-match") or "")
    got = music_stream.cover(source, c.number("size", 0, 0, 4000) or 0, has) if source else None
    if not got and source is None and c.extras:
        got = _online_cover(c, has)
    if not got:
        raise Failed(NOT_FOUND, "Cover art not found", 404)
    data, kind, tag = got
    headers = {"Cache-Control": f"private, max-age={music_stream.COVER_MAX_AGE}", "ETag": tag}
    if data is None:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=kind, headers=headers)


# --- online extras (music-8) -------------------------------------------------------------------------


def _public(songs: list[sv.Song]) -> bool:
    """Whether any of these songs lies outside every person's own private Music folder: nothing is asked
    online about music that is only in one."""
    private = music_folders.private()
    return any(s.root not in private for s in songs)


def _online_cover(c: Ctx, has: str) -> tuple[bytes | None, str, str] | None:
    """An album's front cover from the Cover Art Archive, for an album (or a song of one) with no picture
    of its own that the person may hear."""
    item = c.need("id")
    album_id = item
    if item.startswith("tr-"):
        song = sv.one_song(item, c.readable)
        album_id = song.album_id if song else ""
    al = c.lib.album(album_id) if album_id.startswith("al-") else None
    if al is None or not _public(c.lib.songs_of(al)):
        return None
    size = c.number("size", 0, 0, 4000) or 0
    words = al.mbid or f"{al.artist}\0{al.name}"
    tag = '"' + music_extras.key_of("art", words) + f'-{size}"'
    if has and tag in has:
        return None, "", tag
    data = music_extras.album_art(al.artist, al.name, al.mbid)
    if not data:
        return None
    small, kind = music_stream.resized(data, "image/jpeg", size)
    return small, kind, tag


def _artist_info(key: str) -> Callable[[Ctx], dict]:
    def run(c: Ctx) -> dict:
        item = c.need("id")
        ar = c.lib.artist(item)
        if ar is None and item.startswith("al-"):  # getArtistInfo (v1) may be given an album folder
            al = c.lib.album(item)
            ar = c.lib.artist(al.artist_id) if al else None
        ar = _found(ar, "Artist")
        out: dict[str, Any] = {"similarArtist": []}
        songs = [s for al in c.lib.albums_of(ar) for s in c.lib.songs_of(al)]
        info = music_extras.artist_info(ar.name, ar.mbid) if c.extras and _public(songs) else None
        if info:
            out.update(biography=info["bio"], musicBrainzId=info["mbid"])
        elif ar.mbid:
            out["musicBrainzId"] = ar.mbid
        return {key: out}

    return run


def _album_info(c: Ctx) -> dict:
    item = c.need("id")
    album_id = item
    if item.startswith("tr-"):
        song = c.lib.song(item)
        album_id = song.album_id if song else ""
    al = _found(c.lib.album(album_id), "Album")
    out: dict[str, Any] = {}
    info = music_extras.album_info(al.artist, al.name, al.mbid) if c.extras and _public(c.lib.songs_of(al)) else None
    if info:
        out.update(notes=info["notes"], musicBrainzId=info["mbid"])
    elif al.mbid:
        out["musicBrainzId"] = al.mbid
    return {"albumInfo": out}


def _song_lyrics(c: Ctx, s: sv.Song) -> dict[str, Any] | None:
    if not c.extras or not _public([s]):
        return None
    return music_extras.lyrics(s.artist or s.album_artist, s.title, s.album, s.duration)


def _lyrics(c: Ctx) -> dict:
    """Subsonic's getLyrics (artist, title): a song by that title (and artist) the person may hear."""
    title, artist = sv.fold(c.one("title", "") or ""), sv.fold(c.one("artist", "") or "")
    if not title:
        return {"lyrics": {}}
    _a, _b, found = sv.search(c.lib, c.one("title", "") or "", None)
    song = next(
        (
            s
            for s in found
            if sv.fold(s.title) == title and (not artist or artist in sv.fold(f"{s.artist} {s.album_artist}"))
        ),
        None,
    )
    got = _song_lyrics(c, song) if song is not None else None
    if not got or got.get("instrumental"):
        return {"lyrics": {}}
    return {
        "lyrics": {"artist": song.artist if song else "", "title": song.title if song else "", "value": got["plain"]}
    }


def _lyrics_by_song(c: Ctx) -> dict:
    """OpenSubsonic's getLyricsBySongId: timed lyrics when LRCLIB has them, else the words alone."""
    s = _found(c.lib.song(c.need("id")), "Song")
    got = _song_lyrics(c, s)
    if not got or got.get("instrumental"):
        return {"lyricsList": {"structuredLyrics": []}}
    who = {"displayArtist": s.artist or s.album_artist, "displayTitle": s.title, "lang": "und", "offset": 0}
    if got["synced"]:
        lines = [{"start": ms, "value": words} for ms, words in got["synced"]]
        return {"lyricsList": {"structuredLyrics": [{**who, "synced": True, "line": lines}]}}
    lines = [{"value": words} for words in got["plain"].splitlines()]
    return {"lyricsList": {"structuredLyrics": [{**who, "synced": False, "line": lines}]}}


def _file(c: Ctx, song: sv.Song, attachment: bool) -> Response:
    path = music_stream.checked(song.path)
    if not path:
        raise Failed(NOT_FOUND, "Song not found")
    kind = ml.AUDIO.get("." + song.suffix, "application/octet-stream")
    name = song.path.rsplit("/", 1)[-1] if attachment else None
    return FileResponse(path, media_type=kind, filename=name, content_disposition_type="attachment")


class _Streamed(Response):
    """A stream's answer, worked out when it is sent: a conversion waits there for a free slot (the
    event loop is not held, nor a worker thread), then the kept file, the conversion as it is written or
    the original file is sent. The person's hold on one of their streams is given back at the end."""

    def __init__(self, c: Ctx, song: sv.Song, ticket: music_stream.Ticket | None, give_back: Callable[[], None]):
        super().__init__(status_code=200)
        self._c, self._song, self._ticket, self._give_back = c, song, ticket, give_back

    async def _inner(self) -> Response:
        c, ticket = self._c, self._ticket
        got = await ticket.ready(whole="range" in c.headers) if ticket else None
        if got is None or ticket is None:
            return _file(c, self._song, attachment=False)
        if got.path:  # kept: ranges, and its exact length
            return FileResponse(got.path, media_type=got.media, headers={"Cache-Control": "private, max-age=86400"})
        headers = {"Cache-Control": "no-store"}
        length = 0
        if (c.one("estimateContentLength") or "").lower() == "true":
            length = music_stream.estimate(self._song.duration - ticket.offset, ticket.kbps, ticket.fmt)
        if length:
            headers["Content-Length"] = str(length)
        return StreamingResponse(got.chunks(length), media_type=got.media, headers=headers)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            try:
                inner = await self._inner()
            except Failed as e:
                inner = answer({}, (self._c.one("f") or "xml").lower(), e)
            await inner(scope, receive, send)
        finally:
            self._give_back()


def _offset(c: Ctx) -> float:
    """timeOffset (OpenSubsonic transcodeOffset): seconds into the song a conversion starts at."""
    value = c.one("timeOffset") or ""
    try:
        return max(0.0, min(float(value), 24 * 3600.0)) if value else 0.0
    except ValueError as e:
        raise Failed(GENERIC, "timeOffset is not a number") from e


def _stream(c: Ctx) -> Response:
    """The song's sound: its file, or converted when the player asks (format, maxBitRate; the person's
    own format when the player names none), from timeOffset on, with estimateContentLength."""
    song = _found(sv.one_song(c.need("id"), c.readable), "Song")
    wanted = music_stream.plan(
        {"suffix": song.suffix, "bitrate": song.bitrate},
        c.number("maxBitRate", 0, 0, 10_000) or 0,
        c.one("format", "") or "",
        music_phones.preferred_format(c.user),
    )
    ticket = music_stream.start_conversion(song.path, *wanted, offset=_offset(c)) if wanted else None
    give_back = music_stream.hold_stream(c.user)
    if give_back is None:
        raise Failed(GENERIC, f"Too many players at once: at most {music_stream.MAX_STREAMS} songs play at a time.")
    # music-7: a player that never says what it plays is taken at its word when a stream starts
    music_now.playing(c.user, str(c.person.get("token_id") or ""), song.id, song.duration, said=False)
    return _Streamed(c, song, ticket, give_back)


def _download(c: Ctx) -> Response:
    return _file(c, _found(sv.one_song(c.need("id"), c.readable), "Song"), attachment=True)


def _token_info(c: Ctx) -> dict:
    """OpenSubsonic's tokenInfo: whose music key signed this player in (a password sign-in has none)."""
    if not c.person.get("by_key"):
        raise Failed(NOT_THIS_WAY, "Sign in with an API key to ask about it")
    return {"tokenInfo": {"username": str(c.person.get("username") or "")}}


METHODS: dict[str, Callable[[Ctx], Any]] = {
    "ping": lambda c: {},
    "getLicense": lambda c: {"license": {"valid": True}},
    "getOpenSubsonicExtensions": lambda c: {"openSubsonicExtensions": EXTENSIONS},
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
    "getSimilarSongs": _similar_songs("similarSongs"),
    "getSimilarSongs2": _similar_songs("similarSongs2"),
    "getTopSongs": _top_songs,
    "star": _star(True),
    "unstar": _star(False),
    "getStarred2": _starred2,
    "scrobble": _scrobble,
    "getPlaylists": _playlists,
    "getPlaylist": _get_playlist,
    "createPlaylist": _create_playlist,
    "updatePlaylist": _update_playlist,
    "deletePlaylist": _delete_playlist,
    # music-1
    "getUser": _user,
    "getUsers": _users,
    "getAvatar": _avatar,
    "getGenres": lambda c: {"genres": {"genre": sv.genres(c.lib)}},
    "getSongsByGenre": _songs_by_genre,
    "getAlbumList": _album_list,
    "search": _search_v1,
    "search2": _search2,
    "getStarred": _starred,
    "setRating": _set_rating,
    "getPlayQueue": lambda c: _queue(c, False),
    "savePlayQueue": lambda c: _save_queue(c, False),
    "getPlayQueueByIndex": lambda c: _queue(c, True),
    "savePlayQueueByIndex": lambda c: _save_queue(c, True),
    "getScanStatus": _scan_status,
    "startScan": _start_scan,
    "getBookmarks": _bookmarks,
    "createBookmark": _create_bookmark,
    "deleteBookmark": _delete_bookmark,
    # music-6
    "tokenInfo": _token_info,
    # music-7
    "getNowPlaying": _now_playing,
    # music-8: online extras, for a person who turned them on
    "getArtistInfo": _artist_info("artistInfo"),
    "getArtistInfo2": _artist_info("artistInfo2"),
    "getAlbumInfo": _album_info,
    "getAlbumInfo2": _album_info,
    "getLyrics": _lyrics,
    "getLyricsBySongId": _lyrics_by_song,
    **REFUSED,
}
# what getOpenSubsonicExtensions says this server does beyond Subsonic 1.16.1
EXTENSIONS = [
    {"name": "formPost", "versions": [1]},
    {"name": "indexBasedQueue", "versions": [1]},
    {"name": "transcodeOffset", "versions": [1]},  # music-4: stream's timeOffset
    {"name": "apiKeyAuthentication", "versions": [1]},  # music-6: apiKey=, tokenInfo, errors 42-44
    {"name": "songLyrics", "versions": [1]},  # music-8: getLyricsBySongId (online extras)
]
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
    if "apiKey" in first:
        person = _by_key(first, key, ip)
    else:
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


def _by_key(first: dict[str, str], key: str, ip: str) -> dict[str, Any]:
    """music-6: the person a music key signs in (OpenSubsonic apiKeyAuthentication). A user name or a
    password beside it is two ways at once (43, as the extension asks); a wrong key counts as a wrong try."""
    if any(first.get(k) for k in ("u", "p", "t", "s")):
        raise Failed(TWO_WAYS, "Multiple conflicting authentication mechanisms provided")
    person = music_phones.check_key(first.get("apiKey", ""))
    if person is None:
        rate_limit.hit(key, FAILS, FAIL_WINDOW)
        logger.info("[Music] a wrong music key from %s", ip)
        raise Failed(WRONG_KEY, "Invalid API key")
    return {**person, "by_key": True}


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
        if run is None:  # players expect the protocol's own failure (HTTP 200), not a 404 they read as no server
            raise Failed(GENERIC, "not implemented")
        person = {} if name in OPEN else await asyncio.to_thread(_sign_in, request, args)
        got = await asyncio.to_thread(run, Ctx(args, person, request.headers))
    except Failed as e:
        return answer({}, fmt, e)
    return got if isinstance(got, Response) else answer(got, fmt)
