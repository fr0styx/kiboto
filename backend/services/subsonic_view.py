"""Kiboto's own music server (mkt-s): the library in the shapes the Subsonic API answers with
(artists, albums and songs by their ID3 tags; ids "ar-", "al-", "tr-"; playlists "pl-").

One Library for the whole household (music-3), built once per scan from the library file: songs,
albums and artists as small records, in a fixed order, with the album lists pre-sorted. What one person
may hear is a View: a mask over it, worked out per folder, not per song (a folder's songs share its
rights; a folder some rule looks inside, such as a grant on one file, is checked song by song), kept per
(person, scan, rights). stream, download, getCoverArt, scrobble and star never build either: they read
one song or album row and ask one rights question (one_song, one_album, may_open).

Albums are the ones the scan grouped (music_library.group_albums). Answers carry the OpenSubsonic fields
(artists, albumArtists, contributors, genres, sortName, musicBrainzId, replayGain, isCompilation,
releaseTypes, discTitles, explicitStatus...). An album has one picture id, its own ("al-"); a song
carries its own ("tr-") only when the picture in its tags differs from its album's.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from backend.services import music_library as ml

UNKNOWN_ALBUM = ml.UNKNOWN_ALBUM
UNKNOWN_ARTIST = ml.UNKNOWN_ARTIST
IGNORED_ARTICLES = "The El La Los Las Le Les"
KEEP_PEOPLE = 8
# (person) -> (rights stamp, scan generation, View)
_CACHE: OrderedDict[str, tuple[tuple, int, View]] = OrderedDict()
_LOCK = threading.Lock()
_SHARED: dict[str, Any] = {"gen": -1, "lib": None}
_BUILD = threading.Lock()


def iso(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(float(ts or 0), dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def sort_name(name: str) -> str:
    low = name.casefold()
    for word in IGNORED_ARTICLES.casefold().split():
        if low.startswith(word + " "):
            return low[len(word) + 1 :]
    return low


def fold(text: str) -> str:
    """Casefolded without accents: "Björk" and "bjork" match."""
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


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


# --- the records -----------------------------------------------------------------------------------


class Song:
    """One song: its BUILD_COLUMNS (in that order: _song unpacks them), then what the build works out.
    s["x"] reads s.x."""

    __slots__ = (
        "id",
        "path",
        "root",
        "title",
        "artist",
        "album",
        "album_artist",
        "track",
        "disc",
        "year",
        "genre",
        "duration",
        "bitrate",
        "suffix",
        "size",
        "art",
        "cover",
        "added",
        "artists",
        "genres",
        "composer",
        "sort_title",
        "sort_artist",
        "sort_album",
        "sort_album_artist",
        "mb_album",
        "explicit",
        "disc_subtitle",
        "more",
        "pic_hash",
        "folder_id",
        "album_id",
        "album_artists",
        "idx",
        "dir",
        "aidx",
        "artist_id",
        "artist_pairs",
        "album_artist_pairs",
        "album_shown",
        "genre_list",
        "cover_id",
    )
    id: str
    path: str
    root: str
    title: str
    artist: str
    album: str
    album_artist: str
    track: int | None
    disc: int | None
    year: int | None
    genre: str
    duration: float
    bitrate: int
    suffix: str
    size: int
    art: int
    cover: str
    added: float
    artists: str
    genres: str
    composer: str
    sort_title: str
    sort_artist: str
    sort_album: str
    sort_album_artist: str
    mb_album: str
    explicit: str
    disc_subtitle: str
    more: str
    pic_hash: str
    folder_id: int
    album_id: str
    album_artists: str
    idx: int
    dir: int
    aidx: int
    artist_id: str
    artist_pairs: tuple
    album_artist_pairs: tuple
    album_shown: str
    genre_list: tuple
    cover_id: str

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    @property
    def more_d(self) -> dict[str, Any]:
        return _more(self.more)


class Album:
    __slots__ = (
        "idx",
        "id",
        "name",
        "artist",
        "artist_id",
        "artists",
        "compilation",
        "songs",
        "year",
        "genre",
        "genres",
        "added",
        "duration",
        "folder",
        "sort",
        "mbid",
        "more",
        "disc_titles",
        "explicit",
        "cover",
        "cover_song",
        "cover_file",
        "cover_hash",
        "order",
    )
    idx: int
    id: str
    name: str
    artist: str
    artist_id: str
    artists: tuple
    compilation: bool
    songs: list[Any]
    year: int
    genre: str
    genres: tuple
    added: float
    duration: int
    folder: int
    sort: str
    mbid: str
    more: str
    disc_titles: list[dict[str, Any]]
    explicit: str
    cover: str
    cover_song: str
    cover_file: str
    cover_hash: str
    order: tuple

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


class Artist:
    __slots__ = (
        "idx",
        "id",
        "name",
        "albums",
        "appears",
        "sort",
        "mbid",
        "cover",
    )
    idx: int
    id: str
    name: str
    albums: list[int]
    appears: list[int]
    sort: str
    mbid: str
    cover: bool

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


def artist_order(ar: Artist) -> str:
    """How an artist sorts: its sort tag, else its name without a leading article."""
    return ar.sort.casefold() if ar.sort else sort_name(ar.name)


def explicit_of(songs: Iterable[Song]) -> str:
    """An album's mark from its songs: "explicit" if any is, "clean" if all are, else ""."""
    marks = {s.explicit or "" for s in songs}
    return "explicit" if "explicit" in marks else ("clean" if marks == {"clean"} else "")


def _song(row: tuple, pool: dict) -> Song:
    """A Song from a BUILD_COLUMNS row; repeated words (artist, album, genre, folder...) kept once
    (pool) for the whole library."""
    s = Song()
    (
        s.id,
        s.path,
        root,
        s.title,
        artist,
        album,
        album_artist,
        s.track,
        s.disc,
        s.year,
        genre,
        s.duration,
        s.bitrate,
        suffix,
        s.size,
        s.art,
        s.cover,
        s.added,
        artists,
        genres,
        composer,
        s.sort_title,
        sort_artist,
        sort_album,
        sort_album_artist,
        mb_album,
        explicit,
        disc_subtitle,
        s.more,
        pic_hash,
        s.folder_id,
        album_id,
        album_artists,
    ) = row
    p = pool.setdefault
    s.root, s.artist, s.album, s.album_artist, s.genre = (
        p(root, root),
        p(artist, artist),
        p(album, album),
        p(album_artist, album_artist),
        p(genre, genre),
    )
    s.suffix, s.artists, s.genres, s.composer = (
        p(suffix, suffix),
        p(artists, artists),
        p(genres, genres),
        p(composer, composer),
    )
    s.sort_artist, s.sort_album, s.sort_album_artist = (
        p(sort_artist, sort_artist),
        p(sort_album, sort_album),
        p(sort_album_artist, sort_album_artist),
    )
    s.mb_album, s.explicit, s.disc_subtitle = (
        p(mb_album, mb_album),
        p(explicit, explicit),
        p(disc_subtitle, disc_subtitle),
    )
    s.pic_hash, s.album_id, s.album_artists = (
        p(pic_hash, pic_hash),
        p(album_id, album_id),
        p(album_artists, album_artists),
    )
    return s


class Library:
    """Every song of the household, once; nobody's rights applied (see View)."""

    def __init__(self, rows: Iterable[tuple], albums: list[tuple], folders: dict[str, int], gen: int = 0):
        self.gen = gen
        self.folders = folders
        self.albums: list[Album] = []
        self.album_by_id: dict[str, int] = {}
        self.artists: list[Artist] = []
        self.artist_by_id: dict[str, int] = {}
        self.dirs: list[str] = []
        pool: dict = {}
        self._appears: set[tuple[str, int]] = set()
        grouped = {a[0]: a for a in albums}
        dir_of: dict[str, int] = {}
        pairs: dict[tuple[str, str], tuple] = {}
        songs = []
        for row in rows:
            s = _song(row, pool)
            folder = s.path.rpartition("/")[0]
            d = dir_of.get(folder)
            if d is None:
                d = dir_of[folder] = len(dir_of)
            s.dir = d
            genres = pairs.get(("g", s.genres or s.genre))
            if genres is None:
                genres = pairs[("g", s.genres or s.genre)] = tuple(_names(s.genres, s.genre))
            s.genre_list = genres
            who = pairs.get(("a", s.artists or s.artist))
            if who is None:
                who = pairs[("a", s.artists or s.artist)] = tuple(
                    (self._artist(n), n) for n in _names(s.artists, s.artist)
                )
            s.artist_pairs = who
            songs.append(s)
        self.dirs = list(dir_of)
        songs.sort(key=lambda s: (s.disc or 0, s.track or 0, s.title.casefold()))
        for s in songs:
            self._place(s, grouped, pool)
        for al in self.albums:
            self._finish(al)
        self._order(songs)
        del self._appears

    def _artist(self, name: str) -> str:
        ar_id = ml.make_id("ar", name)
        if ar_id not in self.artist_by_id:
            ar = Artist()
            ar.idx, ar.id, ar.name, ar.albums, ar.appears, ar.sort, ar.mbid, ar.cover = (
                len(self.artists),
                ar_id,
                name,
                [],
                [],
                "",
                "",
                False,
            )
            self.artist_by_id[ar_id] = ar.idx
            self.artists.append(ar)
        return ar_id

    def artist_of(self, ar_id: str) -> Artist:
        return self.artists[self.artist_by_id[ar_id]]

    def _new_album(self, al_id: str, s: Song, info: tuple | None) -> Album:
        al = Album()
        if info:
            _id, name, shown, artists, compilation, _folder, cover_song, cover_file, cover_hash = info
            names = _names(artists, shown)
        else:  # not grouped by a v2 scan yet: as v1 did
            name, shown = s.album or UNKNOWN_ALBUM, s.album_artist or s.artist or UNKNOWN_ARTIST
            names, compilation, cover_song, cover_file, cover_hash = [shown], 0, "", "", ""
        single = len(names) == 1
        ids = [self._artist(n) for n in names]
        if single:
            ar = self.artist_of(ids[0])
            ar.sort = ar.sort or s.sort_album_artist
            ar.mbid = ar.mbid or _more(s.more).get("mb_album_artist", "")
        al.idx, al.id, al.name, al.artist, al.artist_id = len(self.albums), al_id, name, shown, ids[0]
        al.artists = tuple(zip(ids, names, strict=True))
        al.compilation, al.songs, al.year, al.sort, al.mbid, al.more = (
            bool(compilation),
            [],
            0,
            s.sort_album,
            s.mb_album,
            s.more,
        )
        al.cover_song, al.cover_file, al.cover_hash = cover_song, cover_file, cover_hash
        for a_id in ids:
            self.artist_of(a_id).albums.append(al.idx)
        self.albums.append(al)
        return al

    def _place(self, s: Song, grouped: dict[str, tuple], pool: dict) -> None:
        al_id = s.album_id or ml.v1_album_id(s)
        idx = self.album_by_id.get(al_id)
        al = self.albums[idx] if idx is not None else self._new_album(al_id, s, grouped.get(al_id))
        self.album_by_id[al_id] = al.idx
        s.album_id, s.aidx, s.album_shown, s.album_artist_pairs = (
            pool.setdefault(al_id, al_id),
            al.idx,
            al.artist,
            al.artists,
        )
        s.artist_id = s.artist_pairs[0][0] if s.artist_pairs else al.artist_id
        if len(s.artist_pairs) == 1:
            ar = self.artist_of(s.artist_id)
            ar.sort = ar.sort or s.sort_artist
        al.songs.append(s)
        al.year = al.year or s.year or 0
        for a_id, _n in s.artist_pairs:
            if (a_id, al.idx) not in self._appears:
                self._appears.add((a_id, al.idx))
                self.artist_of(a_id).appears.append(al.idx)

    def _finish(self, al: Album) -> None:
        songs: list[Any] = al.songs
        first = songs[0]
        al.genre = first.genre
        al.genres = tuple(dict.fromkeys(g for s in songs for g in s.genre_list))
        al.added = min(s.added for s in songs)
        al.duration = int(sum(s.duration for s in songs))
        al.folder = self.folders.get(first.root) or 0
        titles = {s.disc: s.disc_subtitle for s in songs if s.disc and s.disc_subtitle}
        al.disc_titles = [{"disc": d, "title": t} for d, t in sorted(titles.items())]
        al.explicit = explicit_of(songs)
        if not al.cover_song:  # not grouped by a v2 scan: v1's choice, the first song with a picture
            al.cover_song = next((s.id for s in songs if s.art or s.cover), "")
        al.cover = al.id if al.cover_song else ""
        for s in songs:
            own = al.cover_hash and s.art and s.pic_hash and s.pic_hash != al.cover_hash
            s.cover_id = s.id if own or (not al.cover and (s.art or s.cover)) else al.cover
        for a_id, _n in al.artists:
            ar = self.artist_of(a_id)
            ar.cover = ar.cover or bool(al.cover)

    def _order(self, songs: list[Song]) -> None:
        """Songs in a fixed order (album artist, album, disc, track: how a full sync pages through them),
        each album's songs as indexes into it, and the album lists players ask for, pre-sorted."""
        for al in self.albums:
            ar = self.artist_of(al.artist_id)
            al.order = (artist_order(ar), (al.sort or al.name).casefold(), al.id)
        by_album = sorted(self.albums, key=lambda a: a.order)
        self.songs: list[Song] = []
        for al in by_album:
            members: list[Any] = al.songs
            al.songs = list(range(len(self.songs), len(self.songs) + len(members)))
            for s in members:
                s.idx = len(self.songs)
                self.songs.append(s)
        self.by_id = {s.id: s.idx for s in self.songs}
        self.newest = sorted(self.albums, key=lambda a: -a.added)
        self.by_name = sorted(self.albums, key=lambda a: sort_name(a.sort or a.name))
        self.by_artist = sorted(self.albums, key=lambda a: (a.order[0], a.year, sort_name(a.name)))
        self.artist_index = sorted(self.artists, key=artist_order)
        self.folded_artists = [fold(a.name) for a in self.artists]
        self.folded_albums = [fold(a.name + " " + a.artist) for a in self.albums]

    def song(self, song_id: str) -> Song | None:
        idx = self.by_id.get(song_id)
        return self.songs[idx] if idx is not None else None

    def album(self, album_id: str) -> Album | None:
        idx = self.album_by_id.get(album_id)
        return self.albums[idx] if idx is not None else None


def shared(build: bool = True) -> Library | None:
    """The household's Library for the current scan; built here once per scan (one build at a time),
    or None when it is not built and build is False."""
    gen = ml.generation()
    lib = _SHARED["lib"]
    if lib is not None and _SHARED["gen"] == gen:
        return lib
    if not build:
        return None
    with _BUILD:
        if _SHARED["lib"] is not None and _SHARED["gen"] == ml.generation():
            return _SHARED["lib"]
        with ml.build_rows() as (songs, albums, folders, gen):
            lib = Library(songs, albums, folders, gen)
        _SHARED["lib"], _SHARED["gen"] = lib, gen
        with _LOCK:  # views of the last scan's library would keep it in memory
            for key in [k for k, held in _CACHE.items() if held[1] != gen]:
                del _CACHE[key]
        return lib


def forget() -> None:
    """The server was turned off: the library and the views go from memory."""
    with _LOCK:
        _CACHE.clear()
    _SHARED["lib"], _SHARED["gen"] = None, -1


# --- who may hear what -----------------------------------------------------------------------------


def _rule_paths(person: dict[str, Any]) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """(the person's grants, their token folders, the homes folders): what their rights name."""
    from backend import places
    from backend.services import music_phones, path_access
    from backend.services.share_access import grants_for

    username = str(person.get("username") or "").lower()
    grants = list(grants_for(username)) if username else []
    folders = path_access.token_folders(music_phones.principal(person))
    return grants, folders, places.homes_roots(resolve=False)


def rights_stamp(rules: tuple[list[tuple[str, str]], list[str], list[str]], person: dict[str, Any]) -> tuple:
    """Everything a person's rights depend on: when it changes, their View is worked out again."""
    grants, folders, homes = rules
    scopes = tuple(sorted(str(s) for s in person.get("role_scopes") or ()))
    return (str(person.get("role_id") or ""), scopes, tuple(grants), tuple(folders), tuple(homes))


def song_by_song(rules: tuple[list[tuple[str, str]], list[str], list[str]]) -> Callable[[str], bool]:
    """Whether a folder's songs must be asked about one by one: a rule names a path inside it (a grant
    on one file or a subfolder, a token folder), or it is a homes folder or named like one (the name
    after "homes" decides), or a snapshot area (whose paths stand for others)."""
    grants, folders, homes = rules
    inside: set[str] = set()
    for path in [g for g, _level in grants] + folders + homes:
        parent = os.path.dirname(os.path.normpath(path))
        while parent and parent not in inside:
            inside.add(parent)
            if parent == "/":
                break
            parent = os.path.dirname(parent)
    homes_set = {os.path.normpath(h) for h in homes}

    def check(folder: str) -> bool:
        base = os.path.basename(folder).casefold()
        return folder in inside or folder in homes_set or base == "homes" or "/@snapshots/" in folder + "/"

    return check


class View:
    """One person's part of the Library: which songs they may hear (a mask over lib.songs), how many of
    each album, and which music folders. hide_explicit (a kid's Hide explicit switch) leaves out every
    song tagged explicit, and so an album or artist with nothing else."""

    def __init__(
        self,
        lib: Library,
        readable: Callable[[str], bool],
        one_by_one: Callable[[str], bool],
        hide_explicit: bool = False,
    ):
        self.lib = lib
        dir_ok = bytearray(len(lib.dirs))
        exact = bytearray(len(lib.dirs))
        first = [""] * len(lib.dirs)
        for s in lib.songs:
            if not first[s.dir] and not (hide_explicit and s.explicit == "explicit"):
                first[s.dir] = s.path  # the folder's rights are asked with a song the person may hear
        for d, folder in enumerate(lib.dirs):
            exact[d] = not one_by_one(folder)
            dir_ok[d] = 1 if exact[d] and first[d] and readable(first[d]) else 0
        mask = bytearray(len(lib.songs))
        counts = [0] * len(lib.albums)
        for s in lib.songs:
            ok = dir_ok[s.dir] if exact[s.dir] else (1 if readable(s.path) else 0)
            if ok and not (hide_explicit and s.explicit == "explicit"):
                mask[s.idx] = 1
                counts[s.aidx] += 1
        self.mask, self.counts = mask, counts
        self.folders = {
            root: n for root, n in lib.folders.items() if any(counts[a.idx] and a.folder == n for a in lib.albums)
        }
        self._visible: list[int] | None = None
        self.genres: list[dict[str, Any]] | None = None  # getGenres, worked out when first asked

    # songs
    def song(self, song_id: str) -> Song | None:
        idx = self.lib.by_id.get(song_id)
        return self.lib.songs[idx] if idx is not None and self.mask[idx] else None

    def has(self, item_id: str) -> bool:
        return self.song(item_id) is not None or self.album(item_id) is not None or self.artist(item_id) is not None

    def visible(self) -> list[int]:
        if self._visible is None:
            self._visible = [i for i, ok in enumerate(self.mask) if ok]
        return self._visible

    def songs_of(self, al: Album) -> list[Song]:
        return [self.lib.songs[i] for i in al.songs if self.mask[i]]

    # albums
    def album(self, album_id: str) -> Album | None:
        idx = self.lib.album_by_id.get(album_id)
        return self.lib.albums[idx] if idx is not None and self.counts[idx] else None

    def albums(self, order: list[Album] | None = None, folder: int | None = None) -> Iterator[Album]:
        for al in self.lib.albums if order is None else order:
            if self.counts[al.idx] and (not folder or al.folder == folder):
                yield al

    # artists
    def artist(self, artist_id: str) -> Artist | None:
        idx = self.lib.artist_by_id.get(artist_id)
        if idx is None:
            return None
        ar = self.lib.artists[idx]
        return ar if any(self.counts[a] for a in ar.albums or ar.appears) else None

    def albums_of(self, ar: Artist) -> list[Album]:
        """The artist's own albums by year; for one who only sings on others' (a compilation), those."""
        own = [self.lib.albums[a] for a in (ar.albums or ar.appears) if self.counts[a]]
        return sorted(own, key=lambda a: (a.year, a.name))


def library_for(person: dict[str, Any], readable: Callable[[str], bool]) -> View:
    """The person's View of the shared Library, kept per (person, scan, rights) for KEEP_PEOPLE people."""
    lib = shared()
    assert lib is not None
    from backend.services import music_phones

    key = str(person.get("user_id") or "")
    rules = _rule_paths(person)
    hide = music_phones.hides_explicit(person)
    stamp = (*rights_stamp(rules, person), hide)
    with _LOCK:
        held = _CACHE.get(key)
        if held and held[0] == stamp and held[1] == lib.gen:
            _CACHE.move_to_end(key)
            return held[2]
    view = View(lib, readable, song_by_song(rules), hide)
    with _LOCK:
        _CACHE[key] = (stamp, lib.gen, view)
        _CACHE.move_to_end(key)
        while len(_CACHE) > KEEP_PEOPLE:
            _CACHE.popitem(last=False)
    return view


# --- one item, no library built (stream, download, cover, scrobble, star) -------------------------


def _record(row: tuple) -> Song:
    return _song(row, {})


def one_song(song_id: str, readable: Callable[[str], bool]) -> Song | None:
    """A song the person may hear: from the built Library when there is one, else its row."""
    lib = shared(build=False)
    s = lib.song(song_id) if lib else None
    if s is None and lib is None and song_id.startswith("tr-"):
        row = ml.song_row(song_id)
        s = _record(row) if row else None
    return s if s is not None and readable(s.path) else None


def may_open(item_id: str, readable: Callable[[str], bool]) -> bool:
    """A song, album or artist id the person may hear at least one song of (no library built)."""
    if item_id.startswith("tr-"):
        return one_song(item_id, readable) is not None
    if item_id.startswith(("al-", "ar-")):
        return any(readable(p) for p in ml.paths_of(item_id))
    return False


def cover_source(item_id: str, readable: Callable[[str], bool]) -> dict[str, Any] | None:
    """Where the picture for a cover id is, when the person may hear its song or album: {"path": the
    song, "file": a picture beside it ("" for the one in its tags), "hash": the tags' picture hash}."""
    if item_id.startswith("tr-"):
        s = one_song(item_id, readable)
        if s is None:
            return None
        if s.art:
            return {"path": s.path, "file": "", "hash": s.pic_hash}
        if s.cover:
            return {"path": s.path, "file": s.cover, "hash": ""}
        return cover_source(s.album_id, readable) if s.album_id else None
    albums = [item_id] if item_id.startswith("al-") else ml.artist_albums(item_id) if item_id.startswith("ar-") else []
    for album_id in albums:
        al = ml.album_row(album_id)
        if not al or not any(readable(p) for p in ml.paths_of(album_id)):
            continue
        chosen = al["cover_song"]
        row = ml.song_row(chosen or ml.first_pictured(album_id))  # not chosen by a scan yet: the first with one
        if row is None:
            continue
        s = _record(row)
        if chosen:
            return {"path": s.path, "file": al["cover_file"], "hash": al["cover_hash"] or s.pic_hash}
        return {"path": s.path, "file": "" if s.art else s.cover, "hash": s.pic_hash}
    return None


# --- the answers' shapes --------------------------------------------------------------------------


class Mine:
    """What the person keeps: stars, ratings and play counts, read once per answer. extras (music-8): the
    person's online extras are on, so an album with no picture of its own still names a cover (the
    Cover Art Archive's, fetched when a player asks for it)."""

    def __init__(self, user: str, extras: bool = False):
        self.extras = extras
        self.stars = ml.stars(user)
        self.plays = ml.plays(user)
        self.ratings = ml.ratings(user)

    def marks(self, item_id: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if item_id in self.stars:
            out["starred"] = iso(self.stars[item_id])
        if item_id in self.ratings:
            out["userRating"] = self.ratings[item_id]
        if item_id in self.plays:
            out["playCount"], out["played"] = self.plays[item_id][0], iso(self.plays[item_id][1])
        return out


def _people(pairs: tuple) -> list[dict[str, str]]:
    return [{"id": i, "name": n} for i, n in pairs]


def song(s: Song, mine: Mine) -> dict[str, Any]:
    more = s.more_d
    composers = _names("", s.composer or "")
    out = {
        "id": s.id,
        "parent": s.album_id,
        "isDir": False,
        "title": s.title,
        "album": s.album or UNKNOWN_ALBUM,
        "artist": s.artist or s.album_artist or UNKNOWN_ARTIST,
        "track": s.track,
        "year": s.year,
        "genre": s.genre or None,
        "coverArt": s.cover_id or (s.album_id if mine.extras else "") or None,
        "size": s.size,
        "contentType": ml.AUDIO.get("." + s.suffix, "application/octet-stream"),
        "suffix": s.suffix,
        "duration": int(s.duration),
        "bitRate": s.bitrate or None,
        "path": os.path.relpath(s.path, s.root),
        "discNumber": s.disc,
        "created": iso(s.added),
        "albumId": s.album_id,
        "artistId": s.artist_id,
        "type": "music",
        "isVideo": False,
        **mine.marks(s.id),
        # OpenSubsonic
        "mediaType": "song",
        "sortName": s.sort_title or "",
        "musicBrainzId": more.get("mb_track", ""),
        "artists": _people(s.artist_pairs),
        "displayArtist": s.artist or s.album_artist or UNKNOWN_ARTIST,
        "albumArtists": _people(s.album_artist_pairs),
        "displayAlbumArtist": s.album_shown,
        "contributors": [{"role": "composer", "artist": {"id": ml.make_id("ar", c), "name": c}} for c in composers],
        "displayComposer": s.composer or None,
        "genres": [{"name": g} for g in s.genre_list],
        "bitDepth": more.get("bitdepth"),
        "samplingRate": more.get("samplerate"),
        "channelCount": more.get("channels"),
        "bpm": more.get("bpm"),
        "comment": more.get("comment"),
        "isrc": more.get("isrc") or [],
        "moods": more.get("moods") or [],
        "replayGain": more.get("replay_gain") or None,
        "explicitStatus": s.explicit or "",
    }
    return {k: v for k, v in out.items() if v is not None}


def _album_plays(ids: list[str], mine: Mine) -> dict[str, Any]:
    counts = [mine.plays[i] for i in ids if i in mine.plays]
    if not counts:
        return {}
    return {"playCount": sum(c for c, _ in counts), "played": iso(max(at for _, at in counts))}


def album(view: View, al: Album, mine: Mine) -> dict[str, Any]:
    """An album as the person hears it: its count and length are those of their songs."""
    lib = view.lib
    whole = view.counts[al.idx] == len(al.songs)
    songs = [lib.songs[i] for i in al.songs] if whole else view.songs_of(al)
    more = _more(al.more)
    out = {
        "id": al.id,
        "name": al.name,
        "artist": al.artist,
        "artistId": al.artist_id,
        "coverArt": al.cover or (al.id if mine.extras else None),
        "songCount": len(songs),
        "duration": al.duration if whole else int(sum(s.duration for s in songs)),
        "created": iso(al.added),
        "year": al.year or None,
        "genre": al.genre or None,
        **(_album_plays([s.id for s in songs], mine) if mine.plays else {}),
        **mine.marks(al.id),
        # OpenSubsonic
        "sortName": al.sort,
        "musicBrainzId": al.mbid,
        "artists": _people(al.artists),
        "displayArtist": al.artist,
        "isCompilation": al.compilation,
        "releaseTypes": more.get("release_types") or [],
        "originalReleaseDate": _date(more.get("original_date") or ""),
        "genres": [{"name": g} for g in al.genres],
        "discTitles": al.disc_titles,
        "explicitStatus": al.explicit if whole else explicit_of(songs),
    }
    return {k: v for k, v in out.items() if v is not None}


def album_dir(al: Album, mine: Mine) -> dict[str, Any]:
    """An album as a folder of getMusicDirectory (and of the v1 lists: getAlbumList, search2, getStarred)."""
    out = {"id": al.id, "parent": al.artist_id, "isDir": True, "title": al.name, "album": al.name}
    cover = al.cover or (al.id if mine.extras else None)
    out.update(artist=al.artist, year=al.year or None, genre=al.genre or None, coverArt=cover)
    out.update(created=iso(al.added), **mine.marks(al.id))
    return {k: v for k, v in out.items() if v is not None}


def artist(view: View, ar: Artist, mine: Mine) -> dict[str, Any]:
    out = {
        "id": ar.id,
        "name": ar.name,
        "albumCount": sum(1 for a in ar.albums if view.counts[a]),
        **mine.marks(ar.id),
    }
    if ar.cover:
        out["coverArt"] = ar.id
    roles = (["albumartist"] if ar.albums else []) + (["artist"] if ar.appears else [])
    out.update(sortName=ar.sort, musicBrainzId=ar.mbid, roles=roles)
    return out


def indexes(view: View, mine: Mine, folder: int | None) -> list[dict[str, Any]]:
    """Album artists under their first letter (articles left out, or by their sort tag), "#" for the rest."""
    keep = {a_id for al in view.albums(folder=folder) for a_id, _n in al.artists}
    groups: dict[str, list[dict[str, Any]]] = {}
    for ar in view.lib.artist_index:
        if ar.id in keep:
            first = artist_order(ar)[:1].upper()
            groups.setdefault(first if first.isalpha() else "#", []).append(artist(view, ar, mine))
    return [{"name": k, "artist": v} for k, v in sorted(groups.items())]


def _words(query: str) -> list[str]:
    return [fold(w.rstrip("*")) for w in query.replace('"', " ").split() if w.rstrip("*")]


def search(view: View, query: str, folder: int | None) -> tuple[list[Artist], list[Album], list[Song]]:
    """Album artists and albums whose names hold every word of the query, songs whose words start with
    them (FTS5; all for an empty query, in the library's fixed order)."""
    lib = view.lib
    words = _words(query)
    if not words:
        artists = [a for a in lib.artist_index if a.albums and view.artist(a.id)]
        albums = list(view.albums(lib.by_name, folder))
        return artists, albums, [lib.songs[i] for i in view.visible() if not folder or _in(lib, i, folder)]
    artists = [
        a
        for a in lib.artist_index
        if a.albums and all(w in lib.folded_artists[a.idx] for w in words) and view.artist(a.id)
    ]
    albums = [a for a in view.albums(lib.by_name, folder) if all(w in lib.folded_albums[a.idx] for w in words)]
    found = ml.search_ids(query)
    if found is None:  # no FTS5 here, or not indexed yet: read the library
        hits = [s.idx for s in lib.songs if all(w in fold(f"{s.title} {s.artist} {s.album}") for w in words)]
    else:
        hits = sorted(i for i in (lib.by_id.get(x) for x in found) if i is not None)
    songs = [lib.songs[i] for i in hits if view.mask[i] and (not folder or _in(lib, i, folder))]
    return artists, albums, songs


def _in(lib: Library, idx: int, folder: int) -> bool:
    return lib.folders.get(lib.songs[idx].root) == folder


def album_list(view: View, mine: Mine, kind: str, args: dict[str, Any], want: int) -> list[Album]:
    """getAlbumList2's albums of a kind, the first `want` of them. Raises ValueError for an unknown kind."""
    lib, folder = view.lib, args.get("folder")
    if kind in ("newest", "alphabeticalByName", "alphabeticalByArtist"):
        order = {"newest": lib.newest, "alphabeticalByName": lib.by_name, "alphabeticalByArtist": lib.by_artist}[kind]
        out = []
        for al in view.albums(order, folder):
            out.append(al)
            if len(out) >= want:
                break
        return out
    albums = list(view.albums(folder=folder))
    if kind == "random":
        return random.sample(albums, min(want, len(albums)))
    if kind in ("frequent", "highest", "recent"):
        plays: dict[int, int] = {}
        last: dict[int, float] = {}
        for song_id, (count, at) in mine.plays.items():
            s = view.song(song_id)
            if s is not None:
                a = s.aidx
                plays[a] = plays.get(a, 0) + count
                last[a] = max(last.get(a, 0.0), at)
        if kind == "highest":  # the rated first, best first; then the most played stand for the rest
            scores = rated_albums(view, mine)
            rated = sorted((a for a in albums if a.idx in scores), key=lambda a: (-scores[a.idx], -plays.get(a.idx, 0)))
            return rated + sorted(
                (a for a in albums if a.idx in plays and a.idx not in scores), key=lambda a: -plays[a.idx]
            )
        picked = [a for a in albums if a.idx in plays]
        key = (lambda a: -plays[a.idx]) if kind != "recent" else (lambda a: -last[a.idx])
        return sorted(picked, key=key)
    if kind == "starred":
        return sorted((a for a in albums if a.id in mine.stars), key=lambda a: -mine.stars[a.id])
    if kind == "byYear":
        lo, hi = int(args.get("fromYear") or 0), int(args.get("toYear") or 0)
        picked = [a for a in albums if min(lo, hi) <= (a.year or 0) <= max(lo, hi)]
        return sorted(picked, key=lambda a: a.year, reverse=lo > hi)
    if kind == "byGenre":
        genre = str(args.get("genre") or "").casefold()
        return sorted((a for a in albums if a.genre.casefold() == genre), key=lambda a: sort_name(a.name))
    raise ValueError(kind)


def rated_albums(view: View, mine: Mine) -> dict[int, float]:
    """{album index: the average of the person's rating of the album and of its songs} for the albums
    they rated (or rated songs of) and may hear."""
    votes: dict[int, list[int]] = {}
    for item, rating in mine.ratings.items():
        s = view.song(item) if item.startswith("tr-") else None
        al = view.album(item) if item.startswith("al-") else None
        idx = s.aidx if s is not None else al.idx if al is not None else None
        if idx is not None:
            votes.setdefault(idx, []).append(rating)
    return {idx: sum(v) / len(v) for idx, v in votes.items()}


def genres(view: View) -> list[dict[str, Any]]:
    """getGenres: each genre of the person's songs (a song of several genres counts in each), with how
    many of their songs and albums it has; one entry per genre whatever its case (named as most of its
    songs spell it), by name."""
    lib = view.lib
    if view.genres is None:
        spellings: dict[str, dict[str, int]] = {}
        songs: dict[str, int] = {}
        albums: dict[str, set[int]] = {}
        for i in view.visible():
            s = lib.songs[i]
            for g in s.genre_list:
                key = g.casefold()
                spelt = spellings.setdefault(key, {})
                spelt[g] = spelt.get(g, 0) + 1
                songs[key] = songs.get(key, 0) + 1
                albums.setdefault(key, set()).add(s.aidx)
        names = {k: min(v, key=lambda g: (-v[g], g)) for k, v in spellings.items()}
        view.genres = [
            {"songCount": songs[k], "albumCount": len(albums[k]), "value": names[k]}
            for k in sorted(names, key=lambda k: (fold(names[k]), names[k]))
        ]
    return view.genres


def songs_by_genre(view: View, genre: str, folder: int | None, start: int, size: int) -> list[Song]:
    """getSongsByGenre: the person's songs of a genre (any case; one of a song's genres), in the
    library's fixed order, `size` of them from `start`."""
    lib, want = view.lib, genre.casefold()
    found: list[Song] = []
    if size <= 0:
        return found
    seen = 0
    for i in view.visible():
        s = lib.songs[i]
        if (not folder or _in(lib, i, folder)) and any(g.casefold() == want for g in s.genre_list):
            if seen >= start:
                found.append(s)
                if len(found) >= size:
                    break
            seen += 1
    return found


def random_songs(view: View, args: dict[str, Any], size: int) -> list[Song]:
    lib = view.lib
    songs = [lib.songs[i] for i in view.visible()]
    genre = str(args.get("genre") or "").casefold()
    lo, hi = args.get("fromYear"), args.get("toYear")
    if args.get("folder"):
        songs = [s for s in songs if lib.folders.get(s.root) == args["folder"]]
    if genre:
        songs = [s for s in songs if s.genre.casefold() == genre]
    if lo is not None:
        songs = [s for s in songs if (s.year or 0) >= int(lo)]
    if hi is not None:
        songs = [s for s in songs if (s.year or 0) <= int(hi)]
    return random.sample(songs, min(size, len(songs)))


def _seed_context(view: View, item_id: str) -> tuple[set[str], set[str], int, set[str], bool]:
    """Extract (genres_cf, artist_ids, avg_year, exclude_song_ids, prefer_other_artists) from a song/album/artist."""
    s = view.song(item_id)
    if s is not None:
        genres = {g.casefold() for g in s.genre_list if g}
        artists = {aid for aid, _ in s.artist_pairs}
        return genres, artists, s.year or 0, {s.id}, False
    al = view.album(item_id)
    if al is not None:
        songs = view.songs_of(al)
        genres = {g.casefold() for song_item in songs for g in song_item.genre_list if g}
        artists = {aid for aid, _ in al.artists}
        return genres, artists, al.year or 0, {song_item.id for song_item in songs}, False
    ar = view.artist(item_id)
    if ar is not None:
        albums = view.albums_of(ar)
        songs = [song_item for album_item in albums for song_item in view.songs_of(album_item)]
        genres = {g.casefold() for song_item in songs for g in song_item.genre_list if g}
        years = [song_item.year for song_item in songs if song_item.year]
        avg_year = round(sum(years) / len(years)) if years else 0
        return genres, {ar.id}, avg_year, set(), True
    return set(), set(), 0, set(), False


def similar_songs(view: View, item_id: str, count: int = 50) -> list[Song]:
    """OpenSubsonic getSimilarSongs / getSimilarSongs2: rank visible songs by shared genre,
    artist relation, and release-year proximity from the in-memory SQLite view (zero disk reads)."""
    if count <= 0:
        return []
    genres, seed_artists, seed_year, exclude_ids, prefer_other_artists = _seed_context(view, item_id)
    if not genres and not seed_artists and not seed_year:
        return []
    lib = view.lib
    scored: list[tuple[int, int, str, Song]] = []
    for idx in view.visible():
        cand = lib.songs[idx]
        if cand.id in exclude_ids:
            continue
        cand_genres = {g.casefold() for g in cand.genre_list if g}
        cand_artists = {aid for aid, _ in cand.artist_pairs}
        same_artist = bool(cand_artists & seed_artists)
        genre_hits = len(cand_genres & genres)
        score = genre_hits * 4
        if same_artist:
            score += 1 if prefer_other_artists else 3
        if seed_year and cand.year:
            diff = abs(cand.year - seed_year)
            if diff <= 5:
                score += 2
            elif diff <= 12:
                score += 1
        if score > 0:
            other_bonus = 2 if (prefer_other_artists and not same_artist and genre_hits > 0) else 0
            scored.append((score + other_bonus, genre_hits, cand.id, cand))
    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    return [row[3] for row in scored[:count]]


def top_songs(view: View, mine: Mine, artist_name: str, count: int = 50) -> list[Song]:
    """OpenSubsonic getTopSongs: visible songs for an artist ranked by play count, stars, and rating."""
    if count <= 0:
        return []
    target = fold(artist_name or "").strip()
    if not target:
        return []
    lib = view.lib
    matched: list[Song] = []
    for idx in view.visible():
        cand = lib.songs[idx]
        names = [n for _, n in cand.artist_pairs] + [n for _, n in cand.album_artist_pairs]
        if any(fold(n) == target for n in names):
            matched.append(cand)
    matched.sort(
        key=lambda s: (
            -(mine.plays.get(s.id, (0, 0.0))[0]),
            -(1 if s.id in mine.stars else 0),
            -(mine.ratings.get(s.id, 0)),
            -(s.year or 0),
            s.disc or 0,
            s.track or 0,
            s.title.casefold(),
        )
    )
    return matched[:count]
