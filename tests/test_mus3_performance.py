"""music-3: the music server at household size (one shared library, folder masks, FTS5, covers kept).

Covered: one Library for everyone, built once per scan; each person's View worked out per folder agrees
with asking song by song for every rights rule (share grants, a grant on one file or a subfolder, homes
folders and folders named like them, appdata, an administrator and another person's home), and would
not without the song-by-song folders (the regression this guards); stream, download, getCoverArt,
scrobble and star build no library and still follow folder rights; search by FTS5 (accents left out,
word prefixes) and without it; one cover id per album, a song's own only when its picture differs;
covers kept per size step with an ETag and 304, trimmed to their cap and dropped when the server is
turned off; and the design's targets on a synthetic 50,000-song library (rows only, no audio)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
import tracemalloc

import pytest

from backend import places
from backend.services import music_library as ml
from backend.services import music_stream, share_access
from backend.services import subsonic_view as sv
from tests.test_mkts_music_server import _call, _json, _ok, _on, _password, _person, _phone
from tests.test_mus2_library_model import lib, write_song  # noqa: F401  (the fixture, by name)

FIELDS = [c.strip() for c in ml.BUILD_COLUMNS.split(",")]


def row(path: str, root: str, **values) -> tuple:
    """One song as the Library is built from it (BUILD_COLUMNS), made up."""
    name = os.path.splitext(os.path.basename(path))[0]
    base = {
        "id": ml.make_id("tr", path),
        "path": path,
        "root": root,
        "title": name,
        "artist": "Ana Moss",
        "album": os.path.basename(os.path.dirname(path)),
        "album_artist": "Ana Moss",
        "track": 1,
        "disc": None,
        "year": 2020,
        "genre": "Folk",
        "duration": 200.0,
        "bitrate": 900,
        "suffix": "flac",
        "size": 20_000_000,
        "art": 0,
        "cover": "",
        "added": 1000.0,
        "artists": "",
        "genres": "",
        "composer": "",
        "sort_title": "",
        "sort_artist": "",
        "sort_album": "",
        "sort_album_artist": "",
        "mb_album": "",
        "explicit": "",
        "disc_subtitle": "",
        "more": "",
        "pic_hash": "",
        "folder_id": 1,
        "album_id": "",
        "album_artists": "",
    }
    base.update(values)
    return tuple(base[f] for f in FIELDS)


def person(name: str = "sam", admin: bool = False) -> dict:
    scopes = ["shares:read", "storage:admin"] if admin else ["shares:read"]
    return {
        "user_id": "u-" + name,
        "username": name,
        "role_id": "admin" if admin else "share_user",
        "role_scopes": scopes,
        "token_id": "t-" + name,
    }


def test_a_song_record_reads_its_row_in_build_columns_order():
    values = {f: f"v{n}" for n, f in enumerate(FIELDS)}
    song = sv._record(tuple(values[f] for f in FIELDS))
    assert sv.Song.__slots__[: len(FIELDS)] == tuple(FIELDS)
    assert all(song[f] == values[f] for f in FIELDS)


# --- who may hear what ------------------------------------------------------------------------------


def _rights_library():
    """Songs under every kind of place a rule can name, two per folder."""
    m, homes = "/mnt/pool/Music", "/mnt/pool/homes"
    folders = [
        f"{m}/Open",  # the share's grant
        f"{m}/Mixed",  # a grant on one file in it
        f"{m}/Deep",  # a grant on a subfolder below it; songs here and there
        f"{m}/Deep/Inner",
        f"{m}/homes",  # named like the homes folder: the name after it decides
        f"{m}/appdata/x",  # never readable
        f"{m}/Locked",  # a grant of none inside the share
        homes,  # songs right in the homes folder
        f"{homes}/sam/Music",  # sam's own
        f"{homes}/alex/Music",  # another person's
    ]
    rows = []
    for f in folders:
        root = homes if f.startswith(homes) else m
        for n in (1, 2):
            rows.append(row(f"{f}/{n:02} Song.flac", root, album=os.path.basename(f), track=n))
    return sv.Library(rows, [], {m: 1, homes: 2}), m, homes


@pytest.mark.parametrize("admin", [False, True])
def test_folder_masks_agree_with_song_by_song_for_every_rule(monkeypatch, admin):
    library, m, homes = _rights_library()
    grants = [
        (f"{homes}/sam", "write"),
        (f"{m}/Mixed/01 Song.flac", "read"),  # one file of a folder
        (f"{m}/Locked", "none"),
        (f"{m}/Deep/Inner", "none"),
        (m, "read"),
    ]
    if not admin:
        grants[-1] = (f"{m}/Open", "read")  # sam: only Open, plus the file and the homes rules
        grants.append((f"{m}/Deep", "read"))
    monkeypatch.setattr(share_access, "grants_for", lambda username: list(grants) if username == "sam" else [])
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [homes])
    from backend.services import music_phones

    who = person("sam", admin)
    readable = music_phones.readable(who)
    view = sv.View(library, readable, sv.song_by_song(sv._rule_paths(who)))
    per_song = [bool(readable(s.path)) for s in library.songs]
    assert [bool(b) for b in view.mask] == per_song
    assert any(per_song) and not all(per_song)
    mixed = {s.path: bool(view.mask[s.idx]) for s in library.songs if "/Mixed/" in s.path}
    if not admin:
        assert mixed == {f"{m}/Mixed/01 Song.flac": True, f"{m}/Mixed/02 Song.flac": False}
        # the regression: one answer per folder, with no folder asked song by song, gets it wrong
        naive = sv.View(library, readable, lambda folder: False)
        assert [bool(b) for b in naive.mask] != per_song
    # the album counts and folders follow the mask
    assert sum(view.counts) == sum(per_song)
    assert set(view.folders.values()) <= {1, 2}


def test_rights_changes_are_seen_at_the_next_answer(client, auth_headers, lib):  # noqa: F811
    write_song(lib.root / "A" / "1.mp3", title="One", artist="Ana Moss", album="Tides")
    write_song(lib.root / "B" / "2.mp3", title="Two", artist="Den Trio", album="Night Bus")
    _on(client, auth_headers)
    sam, h = _person(client)
    pw = _password(client, h)

    def call(method, **args):
        return _ok(_call(_phone(), method, sam["username"], pw, f="json", **args))

    assert len(call("search3", query="")["searchResult3"]["song"]) == 2
    share_access.grant(sam["username"], {"Music": "none"})
    assert call("search3", query="")["searchResult3"]["song"] == []  # no wait for a cache to run out
    share_access.grant(sam["username"], {"Music": "read"})
    assert len(call("search3", query="")["searchResult3"]["song"]) == 2


# --- one library, nothing built for a song ---------------------------------------------------------


def test_one_library_for_everyone_built_once_per_scan(client, auth_headers, lib, monkeypatch):  # noqa: F811
    write_song(lib.root / "A" / "1.mp3", title="One", artist="Ana Moss", album="Tides")
    _on(client, auth_headers)
    builds = []
    real = sv.Library.__init__

    def counted(self, *a, **k):
        builds.append(1)
        real(self, *a, **k)

    monkeypatch.setattr(sv.Library, "__init__", counted)
    people = []
    for _ in range(2):
        who, h = _person(client)
        people.append((who, _password(client, h)))
    for who, pw in people:
        for method in ("getArtists", "getAlbumList2", "search3"):
            _ok(_call(_phone(), method, who["username"], pw, f="json", type="newest", query=""))
    assert len(builds) == 1
    ml.scan()
    _ok(_call(_phone(), "getArtists", people[0][0]["username"], people[0][1], f="json"))
    assert len(builds) == 2


def test_stream_download_cover_scrobble_and_star_build_nothing(client, auth_headers, lib, monkeypatch):  # noqa: F811
    from PIL import Image

    write_song(lib.root / "A" / "1.mp3", title="One", artist="Ana Moss", album="Tides")
    Image.new("RGB", (64, 64), "red").save(lib.root / "A" / "cover.jpg")
    _on(client, auth_headers)
    sam, h = _person(client)
    pw = _password(client, h)
    song = ml.all_songs()[0]
    sv.forget()

    def no_build(*_a, **_k):
        raise AssertionError("a library was built")

    monkeypatch.setattr(sv.Library, "__init__", no_build)
    monkeypatch.setattr(sv, "View", no_build)

    def call(method, **args):
        return _call(_phone(), method, sam["username"], pw, **args)

    assert call("stream", id=song["id"]).content == (lib.root / "A" / "1.mp3").read_bytes()
    assert call("download", id=song["id"]).status_code == 200
    assert call("getCoverArt", id=song["album_id"]).content[:2] == b"\xff\xd8"
    assert call("getCoverArt", id=ml.make_id("ar", "Ana Moss"), size=32).content[:2] == b"\xff\xd8"
    assert _ok(call("scrobble", id=song["id"], f="json"))
    assert _ok(call("star", id=song["id"], albumId=song["album_id"], artistId=ml.make_id("ar", "Ana Moss"), f="json"))
    assert set(ml.stars(sam["id"])) == {song["id"], song["album_id"], ml.make_id("ar", "Ana Moss")}
    assert ml.plays(sam["id"])[song["id"]][0] == 1
    # and folder rights hold for each of them
    share_access.grant(sam["username"], {"Music": "none"})
    for method, args in (
        ("stream", {"id": song["id"]}),
        ("download", {"id": song["id"]}),
        ("getCoverArt", {"id": song["album_id"]}),
        ("getCoverArt", {"id": song["id"]}),
        ("getCoverArt", {"id": ml.make_id("ar", "Ana Moss")}),
    ):
        r = call(method, f="json", **args)
        assert r.status_code == (404 if method == "getCoverArt" else 200)  # no picture: 404, as players read it
        assert r.json()["subsonic-response"]["error"]["code"] == 70
    assert _ok(call("unstar", id=song["id"], f="json"))  # a song they can't hear is left as it is
    assert song["id"] in ml.stars(sam["id"])


def test_an_album_whose_picture_no_scan_chose_yet_shows_its_first(client, auth_headers, lib):  # noqa: F811
    from PIL import Image

    write_song(lib.root / "A" / "1.mp3", title="One", artist="Ana Moss", album="Tides")
    Image.new("RGB", (8, 8), "red").save(lib.root / "A" / "folder.jpg")
    _on(client, auth_headers)
    album_id = ml.all_songs()[0]["album_id"]
    with ml.db(write=True) as conn:  # as an album grouped by music-2 is, before music-3's first scan
        conn.execute("UPDATE albums SET cover_song = '', cover_file = '', cover_hash = ''")
    assert sv.cover_source(album_id, lambda _p: True)["file"] == "folder.jpg"
    assert sv.cover_source(album_id, lambda _p: False) is None
    assert sv.cover_source("pl-1", lambda _p: True) is None


# --- search -------------------------------------------------------------------------------------------


def test_search_by_word_starts_without_accents_and_without_fts(client, auth_headers, lib, monkeypatch):  # noqa: F811
    write_song(lib.root / "B" / "1.mp3", title="Jóga", artist="Björk", album="Homogenic")
    write_song(lib.root / "B" / "2.mp3", title="Hunter", artist="Björk", album="Homogenic")
    write_song(lib.root / "T" / "1.mp3", title="Low tide", artist="Ana Moss", album="Tides")
    _on(client, auth_headers)
    sam, h = _person(client)
    pw = _password(client, h)

    def found(query):
        got = _ok(_call(_phone(), "search3", sam["username"], pw, f="json", query=query))["searchResult3"]
        return (
            sorted(s["title"] for s in got["song"]),
            [a["name"] for a in got["album"]],
            [a["name"] for a in got["artist"]],
        )

    for _round in ("fts", "memory"):
        assert found("bjork") == (["Hunter", "Jóga"], ["Homogenic"], ["Björk"])
        assert found("joga") == (["Jóga"], [], [])
        assert found("tid") == (["Low tide"], ["Tides"], [])
        assert found('"low" tide*') == (["Low tide"], [], [])
        assert found("nothing here") == ([], [], [])
        monkeypatch.setattr(ml, "_NO_FTS", {ml._path()})
    assert ml.fts_query('a "b" *') == '"a"* "b"*'


# --- covers -------------------------------------------------------------------------------------------


def _jpeg(color, side=200) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (side, side), color).save(buf, "JPEG")
    return buf.getvalue()


def _with_tags_and_picture(path, picture: bytes, **tags: str) -> None:
    """The song's sound behind an ID3v2.3 tag with these text frames and a front cover (APIC)."""
    import struct

    data = path.read_bytes()
    if data[:3] == b"ID3":
        size = sum(b << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
        data = data[10 + size :]
    frames = b""
    for frame, text in tags.items():
        body = b"\x00" + text.encode("latin-1")
        frames += frame.encode() + struct.pack(">I", len(body)) + b"\x00\x00" + body
    apic = b"\x00image/jpeg\x00\x03\x00" + picture
    frames += b"APIC" + struct.pack(">I", len(apic)) + b"\x00\x00" + apic
    n = len(frames)
    size = bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])
    path.write_bytes(b"ID3\x03\x00\x00" + size + frames + data)


def test_one_cover_id_per_album_kept_per_size_with_etag(client, auth_headers, lib, tmp_path):  # noqa: F811
    tides = lib.root / "Tides"
    for n in (1, 2, 3):
        write_song(tides / f"{n}.mp3", title=f"Song {n}")
        picture = _jpeg("blue" if n == 3 else "red")  # the third, a single, has its own
        _with_tags_and_picture(
            tides / f"{n}.mp3", picture, TIT2=f"Song {n}", TPE1="Ana Moss", TALB="Tides", TRCK=str(n)
        )
    loose = lib.root / "Loose"
    write_song(loose / "a.mp3", title="A", artist="Den Trio", album="Night Bus")
    (loose / "scan.png").write_bytes(_png())  # the folder's only picture is its cover
    _on(client, auth_headers)
    sam, h = _person(client)
    pw = _password(client, h)

    def call(method, headers=None, **args):
        params = {"u": sam["username"], "p": pw, "v": "1.16.1", "c": "t", **args}
        return _phone().get(f"/rest/{method}", params=params, headers=headers or {})

    albums = {
        a["name"]: a for a in _ok(call("getAlbumList2", type="alphabeticalByName", f="json"))["albumList2"]["album"]
    }
    tide = albums["Tides"]
    songs = _ok(call("getAlbum", id=tide["id"], f="json"))["album"]["song"]
    assert tide["coverArt"] == tide["id"]
    assert [s["coverArt"] for s in songs] == [tide["id"], tide["id"], songs[2]["id"]]
    night = _ok(call("getAlbum", id=albums["Night Bus"]["id"], f="json"))["album"]
    assert night["coverArt"] == night["id"] and night["song"][0]["coverArt"] == night["id"]
    png = call("getCoverArt", id=night["id"])
    assert png.headers["content-type"] == "image/png"
    # sizes 300 and 320 share one kept file (512), each answered at its own size, with an ETag
    first = call("getCoverArt", id=tide["id"], size=300)
    second = call("getCoverArt", id=tide["id"], size=320)
    from PIL import Image

    assert Image.open(io.BytesIO(first.content)).size == (200, 200)  # never made bigger
    assert first.headers["cache-control"] == "private, max-age=604800" and first.headers["etag"]
    assert first.headers["etag"] != second.headers["etag"]
    kept = sorted(os.listdir(music_stream.art_dir()))
    assert len([k for k in kept if k.endswith("-512")]) == 1
    again = call("getCoverArt", headers={"If-None-Match": first.headers["etag"]}, id=tide["id"], size=300)
    assert again.status_code == 304 and again.content == b""
    small = call("getCoverArt", id=tide["id"], size=40)
    assert Image.open(io.BytesIO(small.content)).size == (40, 40)
    own = call("getCoverArt", id=songs[2]["id"], size=64)
    assert Image.open(io.BytesIO(own.content)).getpixel((5, 5))[2] > 200  # the blue one
    # the cache keeps to its cap, the least recently read going first
    names = sorted(
        os.listdir(music_stream.art_dir()), key=lambda n: os.stat(os.path.join(music_stream.art_dir(), n)).st_mtime
    )
    old = os.path.join(music_stream.art_dir(), names[0])
    os.utime(old, (1, 1))
    total = sum(os.path.getsize(os.path.join(music_stream.art_dir(), n)) for n in names)
    assert music_stream.trim_covers(cap=total - 1) >= 1 and not os.path.exists(old)
    assert music_stream.trim_covers(cap=10**9) == 0
    # off: the kept covers and the library in memory go
    _on(client, auth_headers, on=False)
    assert not os.path.exists(music_stream.art_dir()) and sv.shared(build=False) is None


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (30, 30), "green").save(buf, "PNG")
    return buf.getvalue()


# --- household size -----------------------------------------------------------------------------------

WORDS = [f"{a}{b}" for a in ("river", "night", "stone", "light", "glass") for b in ("fall", "song", "line", "way")]


def _big_library(songs: int = 50_000) -> dict:
    """A library file of `songs` made-up songs: 1,000 album artists, 5 albums each, 10 songs an album,
    one folder per album, a picture in the tags of half of them. Search indexed, albums grouped."""
    root = "/bench/Music"
    rows, albums = [], []
    per_album = 10
    for n in range(songs):
        artist_n, album_n, track = n // (5 * per_album), (n // per_album) % 5, n % per_album + 1
        artist = f"Artist {artist_n:04d}"
        album = f"Album {album_n} of {artist_n}"
        album_id = ml.make_id("al", artist, album)
        path = f"{root}/{artist}/{album}/{track:02d} {WORDS[n % 20]} {WORDS[(n // 20) % 20]} {n}.flac"
        values = dict(zip(FIELDS, row(path, root), strict=True))
        values.update(
            title=f"{WORDS[n % 20]} {WORDS[(n // 20) % 20]} {n}",
            artist=artist,
            album=album,
            album_artist=artist,
            track=track,
            year=1960 + artist_n % 60,
            added=1000.0 + n,
            album_id=album_id,
            art=n % 2,
            pic_hash=f"{album_id[3:]}" if n % 2 else "",
            more='{"samplerate":44100,"channels":2}',
        )
        rows.append(values)
        if track == 1:
            albums.append(
                (
                    album_id,
                    "k" + album_id,
                    album,
                    artist,
                    json.dumps([artist]),
                    0,
                    1,
                    values["id"],
                    "",
                    values["pic_hash"],
                )
            )
    with ml.db(write=True) as conn:
        conn.executemany(
            f"""INSERT INTO songs ({", ".join(FIELDS)}, mtime_ns, tags_v) VALUES ({", ".join("?" * len(FIELDS))}, 1, 2)""",
            [tuple(r[f] for f in FIELDS) for r in rows],
        )
        conn.executemany(
            """INSERT INTO albums (id, key, name, artist, artists, compilation, folder_id, cover_song, cover_file,
               cover_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            albums,
        )
        conn.execute("INSERT INTO folders (id, root, name) VALUES (1, ?, 'Music')", (root,))
        conn.execute(
            """INSERT INTO fts_songs (song_id, title, artist, album, album_artist, composer, genre)
               SELECT id, title, artist, album, album_artist, composer, genre FROM songs"""
        )
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('derived_v', ?)", (str(ml.DERIVE_VERSION),))
    return {"root": root}


@contextlib.contextmanager
def _untraced():
    """Coverage's tracer paused: it slows Python several times over, and these lines run under it in
    the other tests."""
    try:
        import coverage

        cov = coverage.Coverage.current()
    except ImportError:
        cov = None
    if cov is not None:
        cov.stop()
    try:
        yield
    finally:
        if cov is not None:
            cov.start()


def _best(runs: int, fn) -> float:
    """The quickest of a few runs, in seconds of this thread's processor time: a test machine busy with
    other work (other test workers, other builds) slows the clock, not the work."""
    times = []
    for _ in range(runs):
        start = time.thread_time()
        fn()
        times.append(time.thread_time() - start)
    return min(times)


def test_fifty_thousand_songs_within_the_design_targets(monkeypatch):
    """The design's targets at 50k songs: build < 3 s and < 120 MB, a person's mask < 300 ms, a
    search3 page < 50 ms, a getAlbumList2 "newest" page < 20 ms. The real numbers go in the PR."""
    with _untraced():
        _measure(monkeypatch)


def _measure(monkeypatch) -> None:
    big = _big_library()
    monkeypatch.setattr(share_access, "grants_for", lambda username: [(big["root"], "read")])
    from backend.services import music_phones

    who = person("sam")
    built = _best(2, lambda: (sv.forget(), sv.shared()))
    sv.forget()
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    library = sv.shared()
    grown = tracemalloc.get_traced_memory()[1] - before
    tracemalloc.stop()
    assert library is not None and len(library.songs) == 50_000 and len(library.albums) == 5_000
    readable = music_phones.readable(who)
    masked = _best(3, lambda: sv.View(library, music_phones.readable(who), sv.song_by_song(sv._rule_paths(who))))
    view = sv.library_for(who, readable)
    assert sum(view.mask) == 50_000
    mine = sv.Mine(who["user_id"])

    def search_page():
        _artists, _albums, songs = sv.search(view, "riverfall night", None)
        assert len(songs) > 100
        return [sv.song(s, mine) for s in songs[:20]]

    def newest_page():
        albums = sv.album_list(view, mine, "newest", {"folder": None}, 120)
        return [sv.album(view, a, mine) for a in albums[100:120]]

    searched = _best(3, search_page)
    listed = _best(3, newest_page)
    numbers = {"build_s": built, "build_mb": grown / 2**20, "mask_s": masked, "search_s": searched, "newest_s": listed}
    print("music-3 benchmark at 50k songs:", {k: round(v, 3) for k, v in numbers.items()})
    assert built < 3.0 and grown < 120 * 2**20
    assert masked < 0.3
    assert searched < 0.05
    assert listed < 0.02
