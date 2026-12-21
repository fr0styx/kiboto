"""Kiboto's own music server (mkt-s): one person's library in the shapes the Subsonic API answers with
(artists, albums and songs by their ID3 tags; ids "ar-", "al-", "tr-"; playlists "pl-").

A person's Library holds only the songs their folder rights open; it is kept for a short while per
person (cached) and made again after every scan. Stars and play counts are read per answer.

Albums are the ones the scan grouped (music_library.group_albums: album ids kept in the library file);
a song the scan has not grouped yet falls back to v1's (album artist, album). Answers carry the
OpenSubsonic fields (artists, albumArtists, contributors, genres, sortName, musicBrainzId, replayGain,
isCompilation, releaseTypes, discTitles, explicitStatus...), from the tags v2 reads.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import threading
import time
from collections import OrderedDict
from typing import Any

from backend.services import music_library as ml

UNKNOWN_ALBUM = ml.UNKNOWN_ALBUM
UNKNOWN_ARTIST = ml.UNKNOWN_ARTIST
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


def _names(text: str, fallback: str) -> list[str]:
    try:
        value = json.loads(text) if text else []
    except ValueError:
        value = []
    names = [str(v) for v in value if str(v).strip()] if isinstance(value, list) else []
    return names or ([fallback] if fallback else [])


def _more(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _date(text: str) -> dict[str, int] | None:
    """OpenSubsonic's ItemDate from "1999", "1999-03" or "1999-03-02"."""
    parts = [p for p in str(text or "").replace("/", "-").split("-")[:3] if p.isdigit()]
    if not parts or not 0 < int(parts[0]) < 10000:
        return None
    return dict(zip(("year", "month", "day"), (int(p) for p in parts), strict=False))


class Library:
    """One person's songs, albums and artists."""

    def __init__(
        self,
        songs: list[dict[str, Any]],
        albums: dict[str, dict[str, Any]] | None = None,
        folders: dict[str, int] | None = None,
    ):
        self.songs: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, Any]] = {}
        self.artists: dict[str, dict[str, Any]] = {}
        grouped = albums or {}
        roots = sorted(dict.fromkeys(s["root"] for s in songs))
        numbers = folders or {}
        self.folders = {root: numbers.get(root) or i + 1 for i, root in enumerate(roots)}
        for s in sorted(songs, key=lambda s: (s["disc"] or 0, s["track"] or 0, s["title"].casefold())):
            self._add(s, grouped)
        for al in self.albums.values():
            self._finish(al)

    def _artist(self, name: str, sort: str = "", mbid: str = "") -> str:
        ar_id = ml.make_id("ar", name)
        ar = self.artists.setdefault(
            ar_id, {"id": ar_id, "name": name, "albums": [], "appears": [], "sort": "", "mbid": ""}
        )
        ar["sort"] = ar["sort"] or sort
        ar["mbid"] = ar["mbid"] or mbid
        return ar_id

    def _add(self, s: dict[str, Any], grouped: dict[str, dict[str, Any]]) -> None:
        al_id = s.get("album_id") or ml.v1_album_id(s)
        info = grouped.get(al_id)
        if info:
            name, shown, names, compilation = info["name"], info["artist"], info["artists"], info["compilation"]
        else:  # not grouped by a v2 scan yet: as v1 did
            name, shown = s["album"] or UNKNOWN_ALBUM, s["album_artist"] or s["artist"] or UNKNOWN_ARTIST
            names, compilation = [shown], 0
        more = _more(s.get("more") or "")
        single = len(names) == 1
        album_artist_ids = [
            self._artist(
                n, s.get("sort_album_artist", "") if single else "", more.get("mb_album_artist", "") if single else ""
            )
            for n in names
        ]
        ar_id = ml.make_id("ar", shown) if single else album_artist_ids[0]
        track_artists = _names(s.get("artists") or "", s["artist"])
        one = len(track_artists) == 1
        artist_ids = [
            self._artist(n, s.get("sort_artist", "") if one else "", more.get("mb_artist", "") if one else "")
            for n in track_artists
        ]
        s = {
            **s,
            "album_id": al_id,
            "artist_id": artist_ids[0] if artist_ids else ar_id,
            "album_artist_id": ar_id,
            "_more": more,
            "_artists": list(zip(artist_ids, track_artists, strict=True)),
            "_album_artists": list(zip(album_artist_ids, names, strict=True)),
            "_album_shown": shown,
            "_genres": _names(s.get("genres") or "", s["genre"]),
        }
        self.songs[s["id"]] = s
        al = self.albums.get(al_id)
        if al is None:
            al = self.albums[al_id] = {
                "id": al_id,
                "name": name,
                "artist": shown,
                "artist_id": ar_id,
                "artists": s["_album_artists"],
                "compilation": bool(compilation),
                "songs": [],
                "cover": "",
                "year": 0,
                "sort": s.get("sort_album") or "",
                "mbid": s.get("mb_album") or "",
                "more": more,
            }
            for a_id in album_artist_ids:
                self.artists[a_id]["albums"].append(al_id)
        al["songs"].append(s["id"])
        al["year"] = al["year"] or s["year"] or 0
        al["cover"] = al["cover"] or (s["id"] if s["art"] or s["cover"] else "")
        for a_id in artist_ids:
            if al_id not in self.artists[a_id]["appears"]:
                self.artists[a_id]["appears"].append(al_id)

    def _finish(self, al: dict[str, Any]) -> None:
        songs = [self.songs[i] for i in al["songs"]]
        first = songs[0]
        al["genre"] = first["genre"]
        al["genres"] = list(dict.fromkeys(g for s in songs for g in s["_genres"]))
        al["added"] = min(s["added"] for s in songs)
        al["duration"] = int(sum(s["duration"] for s in songs))
        al["folder"] = self.folders.get(first["root"], 0)
        titles = {s["disc"]: s.get("disc_subtitle") for s in songs if s["disc"] and s.get("disc_subtitle")}
        al["disc_titles"] = [{"disc": d, "title": t} for d, t in sorted(titles.items())]
        marks = {s.get("explicit") or "" for s in songs}
        al["explicit"] = "explicit" if "explicit" in marks else ("clean" if marks == {"clean"} else "")

    def cover_song(self, item_id: str) -> dict[str, Any] | None:
        """The song whose picture stands for a song, album or artist id."""
        if item_id in self.songs:
            return self.songs[item_id]
        al = self.albums.get(item_id)
        if al is None and item_id in self.artists:
            ar = self.artists[item_id]
            al = next((self.albums[a] for a in ar["albums"] or ar["appears"] if self.albums[a]["cover"]), None)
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
    lib = Library([s for s in ml.all_songs() if readable(s["path"])], ml.albums_table(), ml.folder_ids())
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


def _people(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"id": i, "name": n} for i, n in pairs]


def song(lib: Library, s: dict[str, Any], mine: Mine) -> dict[str, Any]:
    more = s["_more"]
    composers = _names("", s.get("composer") or "")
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
        # OpenSubsonic
        "mediaType": "song",
        "sortName": s.get("sort_title") or "",
        "musicBrainzId": more.get("mb_track", ""),
        "artists": _people(s["_artists"]),
        "displayArtist": s["artist"] or s["album_artist"] or UNKNOWN_ARTIST,
        "albumArtists": _people(s["_album_artists"]),
        "displayAlbumArtist": s["_album_shown"],
        "contributors": [{"role": "composer", "artist": {"id": ml.make_id("ar", c), "name": c}} for c in composers],
        "displayComposer": s.get("composer") or None,
        "genres": [{"name": g} for g in s["_genres"]],
        "bitDepth": more.get("bitdepth"),
        "samplingRate": more.get("samplerate"),
        "channelCount": more.get("channels"),
        "bpm": more.get("bpm"),
        "comment": more.get("comment"),
        "isrc": more.get("isrc") or [],
        "moods": more.get("moods") or [],
        "replayGain": more.get("replay_gain") or None,
        "explicitStatus": s.get("explicit") or "",
    }
    return {k: v for k, v in out.items() if v is not None}


def _album_plays(al: dict[str, Any], mine: Mine) -> dict[str, Any]:
    counts = [mine.plays[i] for i in al["songs"] if i in mine.plays]
    if not counts:
        return {}
    return {"playCount": sum(c for c, _ in counts), "played": iso(max(at for _, at in counts))}


def album(al: dict[str, Any], mine: Mine) -> dict[str, Any]:
    more = al["more"]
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
        **_album_plays(al, mine),
        **mine.marks(al["id"]),
        # OpenSubsonic
        "sortName": al["sort"],
        "musicBrainzId": al["mbid"],
        "artists": _people(al["artists"]),
        "displayArtist": al["artist"],
        "isCompilation": al["compilation"],
        "releaseTypes": more.get("release_types") or [],
        "originalReleaseDate": _date(more.get("original_date") or ""),
        "genres": [{"name": g} for g in al["genres"]],
        "discTitles": al["disc_titles"],
        "explicitStatus": al["explicit"],
    }
    return {k: v for k, v in out.items() if v is not None}


def album_dir(al: dict[str, Any], mine: Mine) -> dict[str, Any]:
    """An album as a folder of getMusicDirectory."""
    out = {"id": al["id"], "parent": al["artist_id"], "isDir": True, "title": al["name"], "album": al["name"]}
    out.update(artist=al["artist"], year=al["year"] or None, coverArt=al["cover"] or None, **mine.marks(al["id"]))
    return {k: v for k, v in out.items() if v is not None}


def artist_order(ar: dict[str, Any]) -> str:
    """How an artist sorts: its sort tag, else its name without a leading article."""
    return ar["sort"].casefold() if ar["sort"] else sort_name(ar["name"])


def artist(lib: Library, ar: dict[str, Any], mine: Mine) -> dict[str, Any]:
    out = {"id": ar["id"], "name": ar["name"], "albumCount": len(ar["albums"]), **mine.marks(ar["id"])}
    cover = lib.cover_song(ar["id"])
    if cover:
        out["coverArt"] = ar["id"]
    roles = (["albumartist"] if ar["albums"] else []) + (["artist"] if ar["appears"] else [])
    out.update(sortName=ar["sort"], musicBrainzId=ar["mbid"], roles=roles)
    return out


def indexes(lib: Library, mine: Mine, folder: int | None) -> list[dict[str, Any]]:
    """Album artists under their first letter (articles left out, or by their sort tag), "#" for the rest."""
    keep = {i for a in lib.in_folder(folder) for i, _n in a["artists"]} | {
        a["artist_id"] for a in lib.in_folder(folder)
    }
    groups: dict[str, list[dict[str, Any]]] = {}
    for ar in sorted(lib.artists.values(), key=artist_order):
        if ar["id"] in keep:
            first = artist_order(ar)[:1].upper()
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

    artists = sorted((a for a in lib.artists.values() if a["albums"] and hit(a["name"])), key=artist_order)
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
