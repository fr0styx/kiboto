"""music-2: the music server's library model (tags v2, albums, ids that stay).

Real songs are written for each test with the PyAV Kiboto has (tiny MP3, FLAC, Opus, M4A and WMA files
with tags) in a folder shared as "Music". Covered: the tags v2 reads per format (and what a format's
writer here can't carry, noted, not patched around); several artists and genres; albums grouped by
MusicBrainz id, else by folder (two "Greatest Hits" stay two, CD1/CD2 is one album, a folder of one
album by several artists is a compilation); a moved or renamed song keeps its id, stars, plays and
playlist place; music folders keep their numbers; a v1 library file is upgraded in place (ids kept,
the stars of a compilation v1 split move to the album it became) and nothing happens while the
switch is off; the OpenSubsonic fields players read."""

from __future__ import annotations

import io
import json
import math
import os
import sqlite3
import struct
import wave
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from backend.services import music_library as ml
from backend.services import share_access
from backend.services import subsonic_view as sv
from tests.test_mkts_music_server import _call, _json, _ok, _on, _password, _person, _phone

NS = {"s": "http://subsonic.org/restapi"}
# format -> (container, encoder, rate, sample format, layout, container options)
WRITERS = {
    "mp3": ("mp3", "libmp3lame", 44100, "s16p", "mono", {}),
    "mp3v23": ("mp3", "libmp3lame", 44100, "s16p", "mono", {"id3v2_version": "3"}),
    "flac": ("flac", "flac", 44100, "s16", "mono", {}),
    "opus": ("ogg", "libopus", 48000, "s16", "mono", {}),
    "m4a": ("ipod", "aac", 44100, "fltp", "mono", {}),
    "wma": ("asf", "wmav2", 44100, "fltp", "stereo", {}),
}


def _wav(seconds: float) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        n = int(44100 * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(5000 * math.sin(i / 11))) for i in range(n)))
    return buf.getvalue()


def write_song(path, fmt: str = "mp3", seconds: float = 0.3, **tags: str) -> None:
    """A short song with these tags (ffmpeg's names: album_artist, date, track, disc...)."""
    import av

    container, encoder, rate, sample_format, layout, options = WRITERS[fmt]
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        av.open(io.BytesIO(_wav(seconds)), "r") as src,
        av.open(str(path), "w", format=container, options=options) as out,
    ):
        out.metadata.update(tags)
        st = out.add_stream(encoder, rate=rate)
        st.cctx.layout = layout
        if fmt == "wma":
            st.cctx.bit_rate = 128_000
        rs = av.AudioResampler(format=sample_format, layout=layout, rate=rate)
        for frame in src.decode(src.streams.audio[0]):
            frame.pts = None
            for f in rs.resample(frame):
                for p in st.encode(f):
                    out.mux(p)
        for p in st.encode():
            out.mux(p)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """An empty shared folder "Music" (tests write their songs), as the server sees it."""
    root = (tmp_path / "Music").resolve()
    root.mkdir()
    shares = [{"name": "Music", "path": str(root), "samba": None}]
    monkeypatch.setattr(share_access, "known_shares", lambda: [dict(s) for s in shares])
    from backend import rate_limit
    from backend.api import music_own
    from backend.services import firewall, sleep_wait

    monkeypatch.setattr(music_own, "_scan_soon", ml.scan)  # at once, not on a thread
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    rate_limit.reset()
    yield SimpleNamespace(root=root, shares=shares)
    rate_limit.reset()


def _player(client, auth_headers):
    """The server on (it scans), one person with a phone password: a call returning the JSON body."""
    _on(client, auth_headers)
    user, h = _person(client)
    pw = _password(client, h)
    phone = _phone()

    def call(method, **args):
        return _ok(_call(phone, method, user["username"], pw, f="json", **args))

    call.raw = lambda method, **args: _call(phone, method, user["username"], pw, **args)  # type: ignore[attr-defined]
    call.user = user  # type: ignore[attr-defined]
    return call


def _rescan():
    ml.scan()
    sv._CACHE.clear()


def _albums(call):
    return {
        a["name"] + "|" + a["artist"]: a
        for a in call("getAlbumList2", type="alphabeticalByName", size=500)["albumList2"]["album"]
    }


# --- tags v2 ---------------------------------------------------------------------------------------

RICH = {
    "title": "Low tide",
    "artist": "Ana Moss",
    "album": "Tides",
    "album_artist": "Ana Moss",
    "date": "2019",
    "genre": "Folk",
    "track": "3/10",
    "disc": "2/2",
    "composer": "Den Writer",
    "MusicBrainz Album Id": "0B1C2D3E-0000-4000-8000-000000000001",
    "MUSICBRAINZ_ALBUMID": "0b1c2d3e-0000-4000-8000-000000000001",
    "artist-sort": "Moss, Ana",
    "album-sort": "Tides (sorted)",
    "title-sort": "Low tide (sorted)",
    "album_artist-sort": "Moss, Ana",
    "compilation": "1",
    "RELEASETYPE": "album; live",
    "ORIGINALDATE": "2001-04-05",
    "bpm": "120",
    "ISRC": "XX0000000001",
    "DISCSUBTITLE": "The second side",
    "REPLAYGAIN_TRACK_GAIN": "-6.50 dB",
    "REPLAYGAIN_TRACK_PEAK": "0.98",
    "ITUNESADVISORY": "1",
    "MOOD": "Calm",
}
# what each format's writer here carries, beyond the common tags: ffmpeg's MP4 writer keeps only
# iTunes' own atoms (no sort, MusicBrainz, ReplayGain or advisory names); its ASF writer gives track,
# disc and date no WM/ names, so tinytag finds none of them in that file
EVERYTHING = {"mb_album", "sort", "compilation", "release", "original", "bpm", "isrc", "subtitle", "gain", "explicit"}
CARRIES = {
    "mp3": EVERYTHING,
    "mp3v23": EVERYTHING,
    "flac": EVERYTHING,
    "opus": EVERYTHING,
    "m4a": {"compilation"},
    "wma": EVERYTHING,
}


@pytest.mark.parametrize("fmt", sorted(WRITERS))
def test_tags_v2_arrive_per_format(lib, fmt):
    path = lib.root / f"song.{WRITERS[fmt][0]}"
    write_song(path, fmt, **RICH)
    got = ml.read_tags(str(path))
    more = json.loads(got["more"])
    assert (got["title"], got["artist"], got["album"], got["album_artist_tag"]) == (
        "Low tide",
        "Ana Moss",
        "Tides",
        "Ana Moss",
    )
    numbers = (None, None, None) if fmt == "wma" else (3, 2, 2019)
    assert (got["track"], got["disc"], got["year"], got["genre"]) == (*numbers, "Folk")
    assert got["tags_v"] == ml.TAGS_VERSION and got["duration"] > 0.2 and got["composer"] == "Den Writer"
    has = CARRIES[fmt]
    assert (got["mb_album"] == "0b1c2d3e-0000-4000-8000-000000000001") == ("mb_album" in has)
    assert (got["sort_album_artist"] == "Moss, Ana" and got["sort_title"] == "Low tide (sorted)") == ("sort" in has)
    assert (got["compilation"] == 1) == ("compilation" in has)
    assert (more.get("release_types") == ["album", "live"]) == ("release" in has)
    assert (more.get("original_date") == "2001-04-05") == ("original" in has)
    assert (more.get("bpm") == 120) == ("bpm" in has)
    assert (more.get("isrc") == ["XX0000000001"]) == ("isrc" in has)
    assert (got["disc_subtitle"] == "The second side") == ("subtitle" in has)
    assert (more.get("replay_gain") == {"trackGain": -6.5, "trackPeak": 0.98}) == ("gain" in has)
    assert (got["explicit"] == "explicit") == ("explicit" in has)
    assert more["samplerate"] in (44100, 48000) and more["channels"] in (1, 2)
    assert more.get("track_total") == (None if fmt == "wma" else 10)


def _tag(**fields):
    """A tinytag-like object: common fields plus `other` (names lowercased, values lists)."""
    other = fields.pop("other", {})
    base = dict.fromkeys(("title", "artist", "albumartist", "album", "genre", "composer", "comment"), "")
    return SimpleNamespace(**{**base, **fields}, other=other, images=SimpleNamespace(any=None))


def test_several_artists_and_genres_and_odd_names(monkeypatch):
    # Picard: ARTIST is what is shown, ARTISTS the separate names
    assert ml._many("Ana Moss feat. Den", ["Ana Moss", "Den"], ml.ARTIST_SPLIT) == ["Ana Moss", "Den"]
    # repeated ARTIST values (Vorbis)
    assert ml._many("Ana Moss", ["Den"], ml.ARTIST_SPLIT) == ["Ana Moss", "Den"]
    # one value: split on ; " / " and feat., never inside a name
    assert ml._many("Ana Moss; Den", [], ml.ARTIST_SPLIT) == ["Ana Moss", "Den"]
    assert ml._many("Ana Moss ft. Den / Sam", [], ml.ARTIST_SPLIT) == ["Ana Moss", "Den", "Sam"]
    assert ml._many("AC/DC", [], ml.ARTIST_SPLIT) == ["AC/DC"]
    assert ml._many("Rock/Pop; rock", [], ml.GENRE_SPLIT) == ["Rock", "Pop"]
    assert ml._many("", [], ml.ARTIST_SPLIT) == []
    # names other formats use: MP4 atoms, ASF names, an ID3 UFID, R128 gain, an advisory saying clean
    tag = _tag(
        other={
            "soaa": ["Moss, Ana"],
            "cpil": ["1"],
            "rtng": ["2"],
            "ufid": ["http://musicbrainz.org\x000b1c2d3e-0000-4000-8000-0000000000aa"],
            "r128_track_gain": ["-512"],
            "musicbrainz/album type": ["Compilation"],
        }
    )
    assert ml._other(tag, "sort_album_artist") == ["Moss, Ana"]
    assert ml._other(tag, "compilation") == ["1"]
    assert ml._explicit(ml._other(tag, "explicit")) == "clean"
    more = ml._more(tag)
    assert more["mb_track"] == "0b1c2d3e-0000-4000-8000-0000000000aa"
    assert more["replay_gain"] == {"trackGain": 3.0}  # -512/256 = -2 dB against -23 LUFS, +5 dB
    assert more["release_types"] == ["compilation"]
    assert ml._explicit(["0"]) == "" and ml._explicit(["4"]) == "explicit"


def test_disc_folders_in_five_languages():
    for name, disc in (("CD1", 1), ("cd 2", 2), ("Disc 03", 3), ("Disk 2 - Live", 2), ("Disque 1", 1)):
        assert ml.disc_of_folder(name) == disc
    assert ml.disc_of_folder("Disco 2") == 2 and ml.disc_of_folder("Seite B") == 2 and ml.disc_of_folder("Side A") == 1
    for name in ("Disco Inferno", "Disco 2000", "CDs", "Discography", "Tides", "Side Effects"):
        assert ml.disc_of_folder(name) is None
    assert ml.album_folder("/m/Ana/Tides/CD2/01.mp3") == "/m/Ana/Tides"
    assert ml.album_folder("/m/Ana/Tides/01.mp3") == "/m/Ana/Tides"


# --- albums ---------------------------------------------------------------------------------------


def test_a_compilation_without_album_artist_is_one_various_artists_album(client, auth_headers, lib):
    for n, who in enumerate(("Ana Moss", "Den Trio", "Sam Lee"), 1):
        write_song(
            lib.root / "Summer Mix" / f"{n:02} {who}.mp3",
            title=f"Song {n}",
            artist=who,
            album="Summer Mix",
            track=str(n),
        )
    # one tagged a compilation, a single artist: Various Artists too
    write_song(
        lib.root / "Live Set" / "01.flac", "flac", title="Opening", artist="Den Trio", album="Live Set", compilation="1"
    )
    call = _player(client, auth_headers)
    albums = _albums(call)
    assert set(albums) == {"Summer Mix|Various Artists", "Live Set|Various Artists"}
    mix = call("getAlbum", id=albums["Summer Mix|Various Artists"]["id"])["album"]
    assert mix["songCount"] == 3 and mix["isCompilation"] is True and mix["displayArtist"] == "Various Artists"
    assert [s["artist"] for s in mix["song"]] == ["Ana Moss", "Den Trio", "Sam Lee"]
    assert {s["displayAlbumArtist"] for s in mix["song"]} == {"Various Artists"}
    index = {a["name"] for i in call("getArtists")["artists"]["index"] for a in i["artist"]}
    assert index == {"Various Artists"}
    # a track artist leads to the compilation they sing on
    den = mix["song"][1]["artists"][0]
    assert den["name"] == "Den Trio"
    den_artist = call("getArtist", id=den["id"])["artist"]
    assert den_artist["albumCount"] == 0 and den_artist["roles"] == ["artist"]
    assert {a["name"] for a in den_artist["album"]} == {"Summer Mix", "Live Set"}


def test_two_greatest_hits_stay_two_and_one_album_on_two_discs_is_one(client, auth_headers, lib):
    for folder, year in (("Hits 1999", "1999"), ("Hits 2010", "2010")):
        for n in (1, 2):
            write_song(
                lib.root / "Ana Moss" / folder / f"{n}.mp3",
                title=f"Hit {year}-{n}",
                artist="Ana Moss",
                album="Greatest Hits",
                date=year,
                track=str(n),
            )
    from PIL import Image

    tides = lib.root / "Ana Moss" / "Tides"
    write_song(tides / "CD1" / "01.mp3", title="Low", artist="Ana Moss", album="Tides", track="1")
    write_song(
        tides / "CD2" / "01.mp3", title="High", artist="Ana Moss", album="Tides", track="1", DISCSUBTITLE="Night"
    )
    Image.new("RGB", (32, 32), "green").save(tides / "cover.jpg")
    call = _player(client, auth_headers)
    hits = [
        a
        for a in call("getAlbumList2", type="alphabeticalByName")["albumList2"]["album"]
        if a["name"] == "Greatest Hits"
    ]
    assert len(hits) == 2 and len({a["id"] for a in hits}) == 2 and sorted(a["year"] for a in hits) == [1999, 2010]
    assert all(a["songCount"] == 2 for a in hits)
    # the first keeps the id v1 would give it; the other gets its own
    assert ml.make_id("al", "Ana Moss", "Greatest Hits") in {a["id"] for a in hits}
    two = next(
        a for a in call("getAlbumList2", type="alphabeticalByName")["albumList2"]["album"] if a["name"] == "Tides"
    )
    album = call("getAlbum", id=two["id"])["album"]
    assert [(s["discNumber"], s["title"]) for s in album["song"]] == [(1, "Low"), (2, "High")]  # discs from the folders
    assert album["discTitles"] == [{"disc": 2, "title": "Night"}]
    cover = call.raw("getCoverArt", id=album["song"][1]["id"])  # CD2 shows the album's picture above it
    assert cover.status_code == 200 and cover.content[:2] == b"\xff\xd8"
    # ids hold over another scan
    _rescan()
    assert {a["id"] for a in hits} == {
        a["id"]
        for a in call("getAlbumList2", type="alphabeticalByName")["albumList2"]["album"]
        if a["name"] == "Greatest Hits"
    }


def test_one_musicbrainz_album_split_over_folders_is_one(client, auth_headers, lib):
    mbid = "0b1c2d3e-0000-4000-8000-0000000000bb"
    write_song(
        lib.root / "Rips" / "a.mp3",
        title="One",
        artist="Den Trio",
        album="Night Bus",
        track="1",
        MUSICBRAINZ_ALBUMID=mbid,
    )
    write_song(
        lib.root / "Later rips" / "b.mp3",
        title="Two",
        artist="Den Trio",
        album="Night Bus",
        track="2",
        MUSICBRAINZ_ALBUMID=mbid,
    )
    write_song(lib.root / "Other" / "c.mp3", title="Three", artist="Den Trio", album="Night Bus", track="3")
    call = _player(client, auth_headers)
    buses = [
        a for a in call("getAlbumList2", type="alphabeticalByName")["albumList2"]["album"] if a["name"] == "Night Bus"
    ]
    assert sorted(a["songCount"] for a in buses) == [1, 2]
    joined = next(a for a in buses if a["songCount"] == 2)
    assert call("getAlbum", id=joined["id"])["album"]["musicBrainzId"] == mbid


# --- ids that stay ----------------------------------------------------------------------------------


def test_a_moved_and_renamed_song_keeps_its_id_stars_plays_and_playlist_place(client, auth_headers, lib):
    old = lib.root / "Inbox" / "track01.mp3"
    write_song(old, title="Low tide", artist="Ana Moss", album="Tides", track="1")
    write_song(lib.root / "Inbox" / "track02.mp3", title="High tide", artist="Ana Moss", album="Tides", track="2")
    call = _player(client, auth_headers)
    album = next(iter(_albums(call).values()))
    songs = call("getAlbum", id=album["id"])["album"]["song"]
    low = songs[0]["id"]
    call("star", id=low, albumId=album["id"])
    call("scrobble", id=low, time=1765800000000)
    made = call("createPlaylist", name="Road", songId=[songs[1]["id"], low])["playlist"]
    # tidied into Artist/Album with new names, and one more song added there
    dest = lib.root / "Ana Moss" / "Tides"
    dest.mkdir(parents=True)
    os.rename(old, dest / "01 Low tide.mp3")
    os.rename(lib.root / "Inbox" / "track02.mp3", dest / "02 High tide.mp3")
    write_song(dest / "03 Slack.mp3", title="Slack", artist="Ana Moss", album="Tides", track="3")
    _rescan()
    moved = call("getSong", id=low)["song"]
    assert moved["path"] == "Ana Moss/Tides/01 Low tide.mp3"
    assert moved["playCount"] == 1 and "starred" in moved
    assert [e["id"] for e in call("getPlaylist", id=made["id"])["playlist"]["entry"]] == [songs[1]["id"], low]
    # the album moved whole: same id, its star kept
    again = call("getAlbum", id=album["id"])["album"]
    assert again["songCount"] == 3 and "starred" in again
    with ml.db() as conn:
        assert conn.execute("SELECT moved_from FROM songs WHERE id = ?", (low,)).fetchone()[0] == str(old)
    # a different song at the old name is a new song with a new id
    write_song(old, seconds=0.6, title="Low tide", artist="Ana Moss", album="Tides", track="1")
    _rescan()
    fresh = next(s for s in ml.all_songs() if s["path"] == str(old))
    assert fresh["id"] not in (low, songs[1]["id"])


def test_music_folders_keep_their_numbers(client, auth_headers, lib, tmp_path):
    write_song(lib.root / "a.mp3", title="One", artist="Ana Moss", album="Tides")
    call = _player(client, auth_headers)
    assert call("getMusicFolders")["musicFolders"]["musicFolder"] == [{"id": 1, "name": "Music"}]
    first = (tmp_path / "AAA" / "music").resolve()  # sorts before the first: v1 would have renumbered
    write_song(first / "b.mp3", title="Two", artist="Den Trio", album="Night Bus")
    lib.shares.append({"name": "music", "path": str(first), "samba": None})
    share_access.grant(call.user["username"], {"music": "read"})
    _rescan()
    folders = call("getMusicFolders")["musicFolders"]["musicFolder"]
    assert sorted((f["id"], f["name"]) for f in folders) == [(1, "Music"), (2, "music")]
    night = call("getAlbumList2", type="alphabeticalByName", musicFolderId=2)["albumList2"]["album"]
    assert [a["name"] for a in night] == ["Night Bus"]
    assert ml.folder_ids() == {str(lib.root): 1, str(first): 2}


# --- the upgrade from v1 -------------------------------------------------------------------------

V1_SCHEMA = (
    """CREATE TABLE songs (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, root TEXT NOT NULL,
       mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
       album TEXT NOT NULL, album_artist TEXT NOT NULL, track INTEGER, disc INTEGER, year INTEGER,
       genre TEXT NOT NULL, duration REAL NOT NULL, bitrate INTEGER NOT NULL, suffix TEXT NOT NULL,
       art INTEGER NOT NULL, cover TEXT NOT NULL, added REAL NOT NULL)""",
    "CREATE INDEX songs_root ON songs (root)",
    "CREATE TABLE stars (user TEXT NOT NULL, item TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (user, item))",
    "CREATE TABLE plays (user TEXT NOT NULL, song TEXT NOT NULL, count INTEGER NOT NULL, last REAL NOT NULL, PRIMARY KEY (user, song))",
    "CREATE TABLE playlists (id TEXT PRIMARY KEY, user TEXT NOT NULL, name TEXT NOT NULL, comment TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL)",
    "CREATE TABLE playlist_songs (playlist TEXT NOT NULL, pos INTEGER NOT NULL, song TEXT NOT NULL, PRIMARY KEY (playlist, pos))",
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)
V1_COLUMNS = "id, path, root, title, artist, album, album_artist, track, disc, year, genre, duration, bitrate, suffix, size, art, cover, added"


def _v1_file(root, user_id: str) -> dict[str, str]:
    """A library file as v1 left it for the songs under root: v1's ids (song by path, album by album
    artist or artist and album: a compilation split per artist), a star on two of its albums and a
    song, a play and a playlist. {name: id}."""
    from tinytag import TinyTag

    conn = sqlite3.connect(ml._path())
    for statement in V1_SCHEMA:
        conn.execute(statement)
    ids = {}
    for path in sorted(p for p in root.rglob("*.mp3")):
        tag = TinyTag.get(str(path))
        st = path.stat()
        song_id = ml.make_id("tr", str(path))
        album_artist = tag.albumartist or tag.artist or ""
        conn.execute(
            f"INSERT INTO songs ({V1_COLUMNS}, mtime_ns) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                song_id,
                str(path),
                str(root),
                tag.title,
                tag.artist,
                tag.album,
                album_artist,
                int(tag.track or 0),
                None,
                None,
                "",
                tag.duration,
                128,
                "mp3",
                st.st_size,
                0,
                "",
                1000.0,
                st.st_mtime_ns,
            ),
        )
        ids[tag.title] = song_id
        ids["album:" + tag.artist] = ml.make_id("al", album_artist, tag.album)
    conn.executemany(
        "INSERT INTO stars (user, item, at) VALUES (?, ?, 500.0)",
        [(user_id, ids["album:Den Trio"]), (user_id, ids["album:Sam Lee"]), (user_id, ids["Song 2"])],
    )
    conn.execute("INSERT INTO plays (user, song, count, last) VALUES (?, ?, 4, 600.0)", (user_id, ids["Song 1"]))
    conn.execute("INSERT INTO playlists VALUES ('pl-1', ?, 'Old list', '', 1.0, 1.0)", (user_id,))
    conn.execute("INSERT INTO playlist_songs VALUES ('pl-1', 0, ?)", (ids["Song 3"],))
    conn.execute("INSERT INTO meta VALUES ('scanned_at', '1000.0')")
    conn.commit()
    conn.close()
    return ids


def test_a_v1_library_is_upgraded_in_place_and_nothing_happens_while_off(client, auth_headers, lib):
    for n, who in enumerate(("Ana Moss", "Den Trio", "Sam Lee"), 1):
        write_song(
            lib.root / "Summer Mix" / f"{n:02}.mp3", title=f"Song {n}", artist=who, album="Summer Mix", track=str(n)
        )
    sam, sam_h = _person(client)
    ids = _v1_file(lib.root, sam["id"])
    # off: /rest/ answers nothing and no scan runs (the settings card only reads; the file gains columns)
    assert client.get("/api/music/own", headers=auth_headers).json()["on"] is False
    assert _phone().get("/rest/ping").status_code == 404
    with ml.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 0
        assert {r["tags_v"] for r in conn.execute("SELECT tags_v FROM songs")} == {0}
        assert conn.execute("SELECT id, root FROM folders").fetchall()[0]["id"] == 1
    # on: one longer scan reads every song's tags again
    _on(client, auth_headers)
    pw = _password(client, sam_h)

    def call(method, **args):
        return _ok(_call(_phone(), method, sam["username"], pw, f="json", **args))

    with ml.db() as conn:
        rows = conn.execute("SELECT id, tags_v, album_id, folder_id FROM songs").fetchall()
        assert {r["tags_v"] for r in rows} == {ml.TAGS_VERSION} and {r["folder_id"] for r in rows} == {1}
        assert {r["id"] for r in rows} == {ids["Song 1"], ids["Song 2"], ids["Song 3"]}
        assert conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == str(
            ml.SCHEMA_VERSION
        )
        moves = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'album_moves'").fetchone()[0])
    albums = call("getAlbumList2", type="alphabeticalByName")["albumList2"]["album"]
    assert [(a["name"], a["artist"], a["songCount"]) for a in albums] == [("Summer Mix", "Various Artists", 3)]
    mix = albums[0]
    # the merged album keeps the id most of its songs had (ties: the smaller id); the other two v1
    # album ids moved to it, and the two stars on them became one
    v1_ids = {ids["album:Ana Moss"], ids["album:Den Trio"], ids["album:Sam Lee"]}
    assert mix["id"] == min(v1_ids)
    assert {m["from"] for m in moves} == v1_ids - {mix["id"]} and {m["to"] for m in moves} == {mix["id"]}
    starred = call("getStarred2")["starred2"]
    assert [a["id"] for a in starred["album"]] == [mix["id"]] and [s["title"] for s in starred["song"]] == ["Song 2"]
    assert call("getSong", id=ids["Song 1"])["song"]["playCount"] == 4
    assert [e["id"] for e in call("getPlaylist", id="pl-1")["playlist"]["entry"]] == [ids["Song 3"]]
    assert call("getMusicFolders")["musicFolders"]["musicFolder"] == [{"id": 1, "name": "Music"}]
    # v1's own reads still work on the upgraded file (a downgrade keeps working)
    conn = sqlite3.connect(ml._path())
    assert len(conn.execute(f"SELECT {V1_COLUMNS} FROM songs").fetchall()) == 3
    conn.close()
    # a second scan moves nothing again
    _rescan()
    with ml.db() as conn:
        assert json.loads(conn.execute("SELECT value FROM meta WHERE key = 'album_moves'").fetchone()[0]) == moves


# --- what players read ----------------------------------------------------------------------------


def test_opensubsonic_fields_in_json_and_xml(client, auth_headers, lib):
    write_song(
        lib.root / "Ana Moss" / "Tides" / "01.flac",
        "flac",
        title="Low tide",
        artist="Ana Moss feat. Den Trio",
        ARTISTS="Ana Moss",
        album="Tides",
        album_artist="Ana Moss",
        genre="Folk; Jazz",
        composer="Den Writer",
        track="1",
        date="2019",
        ORIGINALDATE="2001-04",
        RELEASETYPE="album",
        **{"album_artist-sort": "Moss, Ana", "REPLAYGAIN_TRACK_GAIN": "-3 dB", "ITUNESADVISORY": "2"},
    )
    # ARTISTS twice is not something this writer does: give the second name through a song of its own
    write_song(
        lib.root / "Ana Moss" / "Tides" / "02.flac",
        "flac",
        title="Slack",
        artist="Ana Moss; Den Trio",
        album="Tides",
        album_artist="Ana Moss",
        track="2",
    )
    call = _player(client, auth_headers)
    album = next(iter(_albums(call).values()))
    got = call("getAlbum", id=album["id"])["album"]
    assert (
        got["artists"] == [{"id": ml.make_id("ar", "Ana Moss"), "name": "Ana Moss"}]
        and got["displayArtist"] == "Ana Moss"
    )
    assert got["isCompilation"] is False and got["releaseTypes"] == ["album"]
    assert got["originalReleaseDate"] == {"year": 2001, "month": 4}
    assert got["genres"] == [{"name": "Folk"}, {"name": "Jazz"}] and got["explicitStatus"] == ""
    low, slack = got["song"]
    assert low["displayArtist"] == "Ana Moss feat. Den Trio" and [a["name"] for a in low["artists"]] == ["Ana Moss"]
    assert [a["name"] for a in slack["artists"]] == ["Ana Moss", "Den Trio"]
    assert low["albumArtists"] == got["artists"] and low["displayAlbumArtist"] == "Ana Moss"
    assert low["contributors"] == [
        {"role": "composer", "artist": {"id": ml.make_id("ar", "Den Writer"), "name": "Den Writer"}}
    ]
    assert low["replayGain"] == {"trackGain": -3.0} and low["explicitStatus"] == "clean" and low["mediaType"] == "song"
    assert low["samplingRate"] == 44100 and low["channelCount"] == 1 and low["bitDepth"] == 16
    den = call("getArtist", id=slack["artists"][1]["id"])["artist"]
    assert den["name"] == "Den Trio" and [a["name"] for a in den["album"]] == ["Tides"]
    ana = call("getArtists")["artists"]["index"][0]["artist"][0]
    assert ana["name"] == "Ana Moss" and ana["sortName"] == "Moss, Ana" and ana["roles"] == ["albumartist", "artist"]
    assert call("getArtists")["artists"]["index"][0]["name"] == "M"  # filed by its sort name
    root = ET.fromstring(call.raw("getAlbum", id=album["id"]).content)
    song = root.find("s:album/s:song", NS)
    assert song.find("s:replayGain", NS).get("trackGain") == "-3.0"
    assert song.find("s:contributors", NS).get("role") == "composer"
    assert song.find("s:contributors/s:artist", NS).get("name") == "Den Writer"
    assert [g.get("name") for g in root.findall("s:album/s:genres", NS)] == ["Folk", "Jazz"]
    assert root.find("s:album/s:originalReleaseDate", NS).get("year") == "2001"
