"""Kiboto's own music server (mkt-s): one person's library in the shapes the Subsonic API answers with
(artists, albums and songs by their ID3 tags; ids "ar-", "al-", "tr-"; playlists "pl-").

A person's Library holds only the songs their folder rights open; it is kept for a short while per
person (cached) and made again after every scan. Stars and play counts are read per answer.
"""

from __future__ import annotations

import datetime as dt
import os
import random
import threading
import time
from collections import OrderedDict
from typing import Any

from backend.services import music_library as ml

UNKNOWN_ALBUM = "[Unknown Album]"
UNKNOWN_ARTIST = "[Unknown Artist]"
IGNORED_ARTICLES = "The El La Los Las Le Les"
KEEP_S = 60.0
KEEP_PEOPLE = 3
_CACHE: OrderedDict[str, tuple[float, int, Library]] = OrderedDict()
_LOCK = threading.Lock()


def iso(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(float(ts or 0), dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def sort_name(name: str) -> str:
    low = name.casefold()
    for word in IGNORED_ARTICLES.casefold().split():
        if low.startswith(word + " "):
            return low[len(word) + 1 :]
    return low


class Library:
    """One person's songs, albums and artists."""

    def __init__(self, songs: list[dict[str, Any]]):
        self.songs: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, Any]] = {}
        self.artists: dict[str, dict[str, Any]] = {}
        roots = dict.fromkeys(s["root"] for s in songs)
        self.folders = {root: i + 1 for i, root in enumerate(sorted(roots))}
        for s in sorted(songs, key=lambda s: (s["disc"] or 0, s["track"] or 0, s["title"].casefold())):
            artist = s["album_artist"] or s["artist"] or UNKNOWN_ARTIST
            album = s["album"] or UNKNOWN_ALBUM
            ar_id, al_id = ml.make_id("ar", artist), ml.make_id("al", artist, album)
            s = {**s, "album_id": al_id, "artist_id": ar_id}
            self.songs[s["id"]] = s
            al = self.albums.setdefault(
                al_id,
                {"id": al_id, "name": album, "artist": artist, "artist_id": ar_id, "songs": [], "cover": "", "year": 0},
            )
            al["songs"].append(s["id"])
            al["year"] = al["year"] or s["year"] or 0
            al["cover"] = al["cover"] or (s["id"] if s["art"] or s["cover"] else "")
            ar = self.artists.setdefault(ar_id, {"id": ar_id, "name": artist, "albums": []})
            if al_id not in ar["albums"]:
                ar["albums"].append(al_id)
        for al in self.albums.values():
            first = self.songs[al["songs"][0]]
            al["genre"] = first["genre"]
            al["added"] = min(self.songs[i]["added"] for i in al["songs"])
            al["duration"] = int(sum(self.songs[i]["duration"] for i in al["songs"]))
            al["folder"] = self.folders.get(first["root"], 0)

    def cover_song(self, item_id: str) -> dict[str, Any] | None:
        """The song whose picture stands for a song, album or artist id."""
        if item_id in self.songs:
            return self.songs[item_id]
        al = self.albums.get(item_id)
        if al is None and item_id in self.artists:
            al = next((self.albums[a] for a in self.artists[item_id]["albums"] if self.albums[a]["cover"]), None)
        return self.songs.get(al["cover"]) if al and al["cover"] else None

    def in_folder(self, folder: int | None) -> list[dict[str, Any]]:
        albums = list(self.albums.values())
        return [a for a in albums if a["folder"] == folder] if folder else albums


def library_for(person: dict[str, Any], readable: Any, now: float | None = None) -> Library:
    """The person's Library, kept KEEP_S for the last KEEP_PEOPLE people and made again after a scan."""
    now = time.monotonic() if now is None else now
    key, gen = str(person.get("user_id") or ""), ml.generation()
    with _LOCK:
        held = _CACHE.get(key)
        if held and held[1] == gen and now - held[0] < KEEP_S:
            return held[2]
    lib = Library([s for s in ml.all_songs() if readable(s["path"])])
    with _LOCK:
        _CACHE[key] = (now, gen, lib)
        _CACHE.move_to_end(key)
        while len(_CACHE) > KEEP_PEOPLE:
            _CACHE.popitem(last=False)
    return lib


# --- the answers' shapes --------------------------------------------------------------------------


class Mine:
    """What the person keeps: stars and play counts, read once per answer."""

    def __init__(self, user: str):
        self.stars = ml.stars(user)
        self.plays = ml.plays(user)

    def marks(self, item_id: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if item_id in self.stars:
            out["starred"] = iso(self.stars[item_id])
        if item_id in self.plays:
            out["playCount"], out["played"] = self.plays[item_id][0], iso(self.plays[item_id][1])
        return out


def song(lib: Library, s: dict[str, Any], mine: Mine) -> dict[str, Any]:
    out = {
        "id": s["id"],
        "parent": s["album_id"],
        "isDir": False,
        "title": s["title"],
        "album": s["album"] or UNKNOWN_ALBUM,
        "artist": s["artist"] or s["album_artist"] or UNKNOWN_ARTIST,
        "track": s["track"],
        "year": s["year"],
        "genre": s["genre"] or None,
        "coverArt": s["id"] if s["art"] or s["cover"] else lib.albums[s["album_id"]]["cover"] or None,
        "size": s["size"],
        "contentType": ml.AUDIO.get("." + s["suffix"], "application/octet-stream"),
        "suffix": s["suffix"],
        "duration": int(s["duration"]),
        "bitRate": s["bitrate"] or None,
        "path": os.path.relpath(s["path"], s["root"]),
        "discNumber": s["disc"],
        "created": iso(s["added"]),
        "albumId": s["album_id"],
        "artistId": s["artist_id"],
        "type": "music",
        "isVideo": False,
        **mine.marks(s["id"]),
    }
    return {k: v for k, v in out.items() if v is not None}


def album(al: dict[str, Any], mine: Mine) -> dict[str, Any]:
    out = {
        "id": al["id"],
        "name": al["name"],
        "artist": al["artist"],
        "artistId": al["artist_id"],
        "coverArt": al["cover"] or None,
        "songCount": len(al["songs"]),
        "duration": al["duration"],
        "created": iso(al["added"]),
        "year": al["year"] or None,
        "genre": al["genre"] or None,
        **mine.marks(al["id"]),
    }
    return {k: v for k, v in out.items() if v is not None}


def album_dir(al: dict[str, Any], mine: Mine) -> dict[str, Any]:
    """An album as a folder of getMusicDirectory."""
    out = {"id": al["id"], "parent": al["artist_id"], "isDir": True, "title": al["name"], "album": al["name"]}
    out.update(artist=al["artist"], year=al["year"] or None, coverArt=al["cover"] or None, **mine.marks(al["id"]))
    return {k: v for k, v in out.items() if v is not None}


def artist(lib: Library, ar: dict[str, Any], mine: Mine) -> dict[str, Any]:
    out = {"id": ar["id"], "name": ar["name"], "albumCount": len(ar["albums"]), **mine.marks(ar["id"])}
    cover = lib.cover_song(ar["id"])
    if cover:
        out["coverArt"] = ar["id"]
    return out


def indexes(lib: Library, mine: Mine, folder: int | None) -> list[dict[str, Any]]:
    """Artists under their first letter (articles left out), "#" for the rest."""
    keep = {a["artist_id"] for a in lib.in_folder(folder)}
    groups: dict[str, list[dict[str, Any]]] = {}
    for ar in sorted(lib.artists.values(), key=lambda a: sort_name(a["name"])):
        if ar["id"] in keep:
            first = sort_name(ar["name"])[:1].upper()
            groups.setdefault(first if first.isalpha() else "#", []).append(artist(lib, ar, mine))
    return [{"name": k, "artist": v} for k, v in sorted(groups.items())]


def _words(query: str) -> list[str]:
    return [w for w in query.replace('"', " ").casefold().split() if w != "*"]


def search(lib: Library, query: str) -> tuple[list[dict], list[dict], list[dict]]:
    """Artists, albums and songs whose names hold every word of the query (all for an empty one)."""
    words = _words(query)

    def hit(*texts: str) -> bool:
        joined = " ".join(texts).casefold()
        return all(w in joined for w in words)

    artists = sorted((a for a in lib.artists.values() if hit(a["name"])), key=lambda a: sort_name(a["name"]))
    albums = sorted((a for a in lib.albums.values() if hit(a["name"], a["artist"])), key=lambda a: a["name"].casefold())
    songs = [s for s in lib.songs.values() if hit(s["title"], s["artist"], s["album"])]
    return artists, albums, songs


def album_list(lib: Library, mine: Mine, kind: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    """getAlbumList2's albums of a kind, before paging. Raises ValueError for an unknown kind."""
    albums = lib.in_folder(args.get("folder"))
    plays = {a["id"]: sum(mine.plays.get(s, (0, 0.0))[0] for s in a["songs"]) for a in albums}
    last = {a["id"]: max((mine.plays.get(s, (0, 0.0))[1] for s in a["songs"]), default=0.0) for a in albums}
    if kind == "random":
        return random.sample(albums, len(albums))
    if kind == "newest":
        return sorted(albums, key=lambda a: -a["added"])
    if kind in ("frequent", "highest"):  # no ratings here: the most played stand for the highest rated
        return sorted((a for a in albums if plays[a["id"]]), key=lambda a: -plays[a["id"]])
    if kind == "recent":
        return sorted((a for a in albums if last[a["id"]]), key=lambda a: -last[a["id"]])
    if kind == "alphabeticalByName":
        return sorted(albums, key=lambda a: sort_name(a["name"]))
    if kind == "alphabeticalByArtist":
        return sorted(albums, key=lambda a: (sort_name(a["artist"]), a["year"], sort_name(a["name"])))
    if kind == "starred":
        return sorted((a for a in albums if a["id"] in mine.stars), key=lambda a: -mine.stars[a["id"]])
    if kind == "byYear":
        lo, hi = int(args.get("fromYear") or 0), int(args.get("toYear") or 0)
        picked = [a for a in albums if min(lo, hi) <= (a["year"] or 0) <= max(lo, hi)]
        return sorted(picked, key=lambda a: a["year"], reverse=lo > hi)
    if kind == "byGenre":
        genre = str(args.get("genre") or "").casefold()
        return sorted((a for a in albums if a["genre"].casefold() == genre), key=lambda a: sort_name(a["name"]))
    raise ValueError(kind)


def random_songs(lib: Library, args: dict[str, Any], size: int) -> list[dict[str, Any]]:
    songs = list(lib.songs.values())
    genre = str(args.get("genre") or "").casefold()
    lo, hi = args.get("fromYear"), args.get("toYear")
    if args.get("folder"):
        songs = [s for s in songs if lib.folders.get(s["root"]) == args["folder"]]
    if genre:
        songs = [s for s in songs if s["genre"].casefold() == genre]
    if lo is not None:
        songs = [s for s in songs if (s["year"] or 0) >= int(lo)]
    if hi is not None:
        songs = [s for s in songs if (s["year"] or 0) <= int(hi)]
    return random.sample(songs, min(size, len(songs)))
