"""First-party Music Web API (/api/music/*) and OpenSubsonic getSimilarSongs2 / getTopSongs tests."""

from __future__ import annotations

import io
import math
import os
import struct
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import page_key
from backend.services import (
    firewall,
    music_extras,
    music_library,
    music_phones,
    music_stream,
    share_access,
)
from backend.services import subsonic_view as sv
from backend.users_db import create_user, create_user_session, update_user_profile

REAL_START_CONVERSION = music_stream.start_conversion
HOME = "192.0.2.20"

SONGS = [
    ("Ana Moss/Tides/01 Low.mp3", "Low tide", "Ana Moss", "Tides", 2019, "Folk", 1),
    ("Ana Moss/Tides/02 High.mp3", "High tide", "Ana Moss", "Tides", 2019, "Folk", 2),
    ("Nora Vale/Harbor/01 Fog.mp3", "Morning Fog", "Nora Vale", "Harbor", 2020, "Folk", 1),
    ("The Den Trio/Night Bus/01 Stop.mp3", "Last stop", "The Den Trio", "Night Bus", 2023, "Jazz", 1),
]


def _sine_wav(seconds: float = 0.25) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        n = int(44100 * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 15))) for i in range(n)))
    return buf.getvalue()


def _mp3(path: Path, title: str, artist: str, album: str, year: int, genre: str, track: int) -> None:
    import av

    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(io.BytesIO(_sine_wav()), "r") as src, av.open(str(path), "w", format="mp3") as out:
        out.metadata.update(title=title, artist=artist, album=album, date=str(year), genre=genre, track=str(track))
        st = out.add_stream("libmp3lame", rate=44100)
        st.cctx.layout = "mono"
        st.cctx.bit_rate = 128_000
        rs = av.AudioResampler(format="s16p", layout="mono", rate=44100)
        for frame in src.decode(src.streams.audio[0]):
            frame.pts = None
            for f in rs.resample(frame):
                for p in st.encode(f):
                    out.mux(p)
        for p in st.encode():
            out.mux(p)


def _tiny_jpeg(path: Path) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (40, 120, 180)).save(buf, format="JPEG")
    data = buf.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


@pytest.fixture
def env(tmp_path, monkeypatch):
    import secrets

    import app as app_module
    from backend.services import sleep_wait

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setattr("backend.config.DATA_DIR", str(data_dir))
    monkeypatch.setattr(music_library, "DB_FILE", str(data_dir / "music_library.db"))
    monkeypatch.setattr(music_stream, "start_conversion", REAL_START_CONVERSION)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))

    share_dir = (tmp_path / "shares" / "Music").resolve()
    share_dir.mkdir(parents=True)
    for rel, title, artist, album, year, genre, track in SONGS:
        _mp3(share_dir / rel, title, artist, album, year, genre, track)
    _tiny_jpeg(share_dir / "Ana Moss/Tides/cover.jpg")

    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [{"name": "Music", "path": str(share_dir), "samba": None}],
    )
    monkeypatch.setattr(music_library, "music_roots", lambda: [("Music", str(share_dir))])

    tag = secrets.token_hex(3)
    alice_name, bob_name, carl_name = f"alice_{tag}", f"bob_{tag}", f"carl_{tag}"
    admin = create_user(alice_name, "Alice", "AlicePass123!", role_id="superadmin")
    member = create_user(bob_name, "Bob", "BobPass123!", role_id="share_user")
    guest = create_user(carl_name, "Carl", "CarlPass123!", role_id="guest")
    update_user_profile(member["id"], status="active")
    update_user_profile(guest["id"], status="active")

    # Grant bob read access on Music share
    monkeypatch.setattr(share_access, "grants_for", lambda u: [(str(share_dir), "read")] if u == bob_name else [])

    music_phones.set_on(True, actor=alice_name)
    music_library.scan()
    sv.forget()

    def session_headers(user: dict) -> tuple[dict[str, str], str]:
        tok = create_user_session(user["id"], user["username"], "127.0.0.1", "pytest")
        pk = page_key.for_session(tok)
        return {"Cookie": f"kiboto_session={tok}", page_key.HEADER: pk, "Origin": "https://testserver"}, tok

    alice_h, alice_tok = session_headers(admin)
    bob_h, bob_tok = session_headers(member)
    guest_h, _ = session_headers(guest)
    phone_pw, _ = music_phones.make(admin["id"], "Phone")

    client = TestClient(app_module.app, base_url="https://testserver", client=(HOME, 50000))
    yield {
        "client": client,
        "share_dir": share_dir,
        "admin": admin,
        "member": member,
        "guest": guest,
        "alice_h": alice_h,
        "alice_tok": alice_tok,
        "bob_h": bob_h,
        "bob_tok": bob_tok,
        "guest_h": guest_h,
        "phone_pw": phone_pw,
    }
    sv.forget()


def _rest(client: TestClient, method: str, username: str, phone_pw: str, **params):
    return client.get(
        f"/rest/{method}",
        params={"u": username, "p": phone_pw, "v": "1.16.1", "c": "pytest", "f": "json", **params},
        headers={},
    )


def test_opensubsonic_similar_songs2_and_top_songs(env):
    c, u, pw = env["client"], env["admin"]["username"], env["phone_pw"]
    res = _rest(c, "search3", u, pw, query="Low tide")
    assert res.status_code == 200
    song = res.json()["subsonic-response"]["searchResult3"]["song"][0]
    song_id = song["id"]
    artist_id = song["artistId"]
    album_id = song["albumId"]

    # Record plays so High tide outranks Low tide in getTopSongs
    high = _rest(c, "search3", u, pw, query="High tide").json()["subsonic-response"]["searchResult3"]["song"][0]
    assert _rest(c, "scrobble", u, pw, id=high["id"], submission="true").status_code == 200
    assert _rest(c, "scrobble", u, pw, id=high["id"], submission="true").status_code == 200

    top = _rest(c, "getTopSongs", u, pw, artist="Ana Moss", count="10").json()["subsonic-response"]
    assert top["status"] == "ok"
    titles = [s["title"] for s in top["topSongs"]["song"]]
    assert titles == ["High tide", "Low tide"]

    # Empty artist returns empty list cleanly
    empty_top = _rest(c, "getTopSongs", u, pw, artist="").json()["subsonic-response"]
    assert empty_top["topSongs"]["song"] == []

    # getSimilarSongs2 by song ranks Folk songs (same genre + close year) ahead of Jazz
    sim_song = _rest(c, "getSimilarSongs2", u, pw, id=song_id, count="5").json()["subsonic-response"]
    assert sim_song["status"] == "ok"
    sim_titles = [s["title"] for s in sim_song["similarSongs2"]["song"]]
    assert "Low tide" not in sim_titles
    assert sim_titles[0] in ("High tide", "Morning Fog")
    assert "Morning Fog" in sim_titles[:2]

    # getSimilarSongs (v1) and seeding by artist / album
    sim_ar = _rest(c, "getSimilarSongs2", u, pw, id=artist_id, count="5").json()["subsonic-response"]
    ar_titles = [s["title"] for s in sim_ar["similarSongs2"]["song"]]
    assert ar_titles[0] == "Morning Fog"  # same genre, other artist ranked first

    sim_al = _rest(c, "getSimilarSongs", u, pw, id=album_id, count="5").json()["subsonic-response"]
    assert sim_al["status"] == "ok"
    assert sim_al["similarSongs"]["song"][0]["title"] == "Morning Fog"

    # Unknown item id -> Subsonic error 70
    missing = _rest(c, "getSimilarSongs2", u, pw, id="tr-doesnotexist").json()["subsonic-response"]
    assert missing["status"] == "failed"
    assert missing["error"]["code"] == 70


def test_web_music_status_browse_albums_artists_tracks_search_and_zero_wake(env, monkeypatch):
    c, h = env["client"], env["alice_h"]
    share_prefix = str(env["share_dir"])

    # Guard against ANY disk stat/scandir on the Music share during browse/search/status!
    real_stat = os.stat
    real_scandir = os.scandir

    def no_wake_stat(path, *a, **k):
        if str(path).startswith(share_prefix):
            raise AssertionError(f"Zero-wake violation: os.stat({path})")
        return real_stat(path, *a, **k)

    def no_wake_scandir(path=".", *a, **k):
        if str(path).startswith(share_prefix):
            raise AssertionError(f"Zero-wake violation: os.scandir({path})")
        return real_scandir(path, *a, **k)

    monkeypatch.setattr(os, "stat", no_wake_stat)
    monkeypatch.setattr(os, "scandir", no_wake_scandir)

    st = c.get("/api/music/status", headers=h)
    assert st.status_code == 200
    body = st.json()
    assert body["on"] is True and body["songs"] == 4 and body["albums"] == 3 and body["artists"] == 3

    br = c.get("/api/music/browse", headers=h)
    assert br.status_code == 200
    b = br.json()
    assert b["stats"]["songs"] == 4 and len(b["recently_added"]) == 3
    assert {g["name"] for g in b["genres"]} == {"Folk", "Jazz"}

    al_res = c.get("/api/music/albums?sort=alphabeticalByName&limit=2", headers=h)
    assert al_res.status_code == 200
    assert al_res.json()["total"] == 3 and len(al_res.json()["items"]) == 2
    tides = next(a for a in c.get("/api/music/albums?q=tides", headers=h).json()["items"] if a["name"] == "Tides")

    al_det = c.get(f"/api/music/albums/{tides['id']}", headers=h)
    assert al_det.status_code == 200
    assert [t["title"] for t in al_det.json()["tracks"]] == ["Low tide", "High tide"]
    assert c.get("/api/music/albums/al-nope", headers=h).status_code == 404

    ar_res = c.get("/api/music/artists?q=Ana", headers=h)
    assert ar_res.status_code == 200 and ar_res.json()["total"] == 1
    ana_id = ar_res.json()["items"][0]["id"]
    ar_det = c.get(f"/api/music/artists/{ana_id}", headers=h)
    assert ar_det.status_code == 200
    assert len(ar_det.json()["top_tracks"]) == 2
    assert len(ar_det.json()["similar_tracks"]) >= 1
    assert c.get("/api/music/artists/ar-nope", headers=h).status_code == 404

    tr_genre = c.get("/api/music/tracks?filter=genre&genre=Folk", headers=h)
    assert tr_genre.status_code == 200 and tr_genre.json()["total"] == 3
    tr_rand = c.get("/api/music/tracks?filter=random&limit=2", headers=h)
    assert tr_rand.status_code == 200 and len(tr_rand.json()["items"]) == 2

    sr = c.get("/api/music/search?q=Fog", headers=h)
    assert sr.status_code == 200
    assert sr.json()["tracks"][0]["title"] == "Morning Fog"
    assert c.get("/api/music/search?q=", headers=h).json() == {"artists": [], "albums": [], "tracks": []}


def test_stream_range_kv_and_cover_caching(env):
    c, h, tok = env["client"], env["alice_h"], env["alice_tok"]
    tracks = c.get("/api/music/tracks", headers=h).json()["items"]
    track = next(t for t in tracks if t["title"] == "Low tide")

    # Full stream via signed ?kv= URL (no X-Kiboto-Page header, simulating browser <audio>)
    stream_path = f"/api/music/track/{track['id']}/stream"
    kv = page_key.signature(tok, stream_path)
    r_full = c.get(f"{stream_path}?kv={kv}", headers={"Cookie": f"kiboto_session={tok}"})
    assert r_full.status_code == 200
    assert r_full.headers["content-type"].startswith("audio/mpeg")
    assert r_full.headers.get("accept-ranges") == "bytes"
    assert len(r_full.content) > 100

    # Range 206 Partial Content
    r_part = c.get(stream_path, headers={**h, "Range": "bytes=0-63"})
    assert r_part.status_code == 206
    assert len(r_part.content) == 64
    assert r_part.headers["content-range"].startswith("bytes 0-63/")

    assert c.get("/api/music/track/tr-missing/stream", headers=h).status_code == 404

    # Cover art with Cache-Control, ETag, and 304 Not Modified
    cover_id = track["cover_id"]
    assert cover_id
    r_cov = c.get(f"/api/music/cover/{cover_id}?size=200", headers=h)
    assert r_cov.status_code == 200
    assert r_cov.headers["content-type"].startswith("image/")
    assert "max-age=86400" in r_cov.headers["cache-control"]
    etag = r_cov.headers["etag"]
    r_304 = c.get(f"/api/music/cover/{cover_id}?size=200", headers={**h, "If-None-Match": etag})
    assert r_304.status_code == 304
    assert c.get("/api/music/cover/al-missing", headers=h).status_code == 404


def test_lyrics_star_scrobble_and_playlists_crud_sharing(env, monkeypatch):
    c, alice_h, bob_h = env["client"], env["alice_h"], env["bob_h"]
    tracks = c.get("/api/music/tracks", headers=alice_h).json()["items"]
    t1, t2 = tracks[0], tracks[1]

    # Lyrics when online extras are off
    lyr_off = c.get(f"/api/music/track/{t1['id']}/lyrics", headers=alice_h)
    assert lyr_off.status_code == 200
    assert lyr_off.json()["available"] is False and lyr_off.json()["extras_enabled"] is False

    # Enable extras and mock LRCLIB response
    music_phones.set_extras(env["admin"]["id"], True)
    monkeypatch.setattr(
        music_extras,
        "lyrics",
        lambda artist, title, album="", duration=0.0: {
            "plain": "Line one\nLine two",
            "synced": [(1000, "Line one"), (4500, "Line two")],
            "instrumental": False,
        },
    )
    lyr_on = c.get(f"/api/music/track/{t1['id']}/lyrics", headers=alice_h).json()
    assert lyr_on["available"] is True and len(lyr_on["synced"]) == 2
    assert lyr_on["synced"][0] == {"start_ms": 1000, "text": "Line one"}

    # Star toggle + explicit unstar + starred tracks filter
    assert c.post(f"/api/music/track/{t1['id']}/star", headers=alice_h).json()["starred"] is True
    assert len(c.get("/api/music/tracks?filter=starred", headers=alice_h).json()["items"]) == 1
    assert (
        c.post(f"/api/music/track/{t1['id']}/star", json={"starred": False}, headers=alice_h).json()["starred"] is False
    )

    # Scrobble now-playing & submission -> appears in recent tracks
    assert (
        c.post(f"/api/music/track/{t1['id']}/scrobble", json={"submission": False}, headers=alice_h).status_code == 200
    )
    assert (
        c.post(f"/api/music/track/{t1['id']}/scrobble", json={"submission": True}, headers=alice_h).status_code == 200
    )
    recent = c.get("/api/music/tracks?filter=recent", headers=alice_h).json()["items"]
    assert recent[0]["id"] == t1["id"]

    # Playlists CRUD & household sharing
    created = c.post(
        "/api/music/playlists",
        json={"name": "Road Trip", "comment": "Evening drive", "song_ids": [t1["id"]]},
        headers=alice_h,
    )
    assert created.status_code == 200
    pl_id = created.json()["playlist"]["id"]
    assert created.json()["playlist"]["song_count"] == 1

    # Bob cannot see Alice's private playlist yet
    assert c.get(f"/api/music/playlists/{pl_id}", headers=bob_h).status_code == 404

    # Alice adds track 2, renames, and shares with household
    upd = c.put(
        f"/api/music/playlists/{pl_id}",
        json={"name": "Coast Drive", "add_song_ids": [t2["id"]], "shared": True},
        headers=alice_h,
    )
    assert upd.status_code == 200
    assert upd.json()["playlist"]["name"] == "Coast Drive"
    assert upd.json()["playlist"]["song_count"] == 2
    assert upd.json()["playlist"]["shared"] is True

    # Bob sees it read-only, cannot modify or delete
    bob_lists = c.get("/api/music/playlists", headers=bob_h).json()["items"]
    assert len(bob_lists) == 1 and bob_lists[0]["editable"] is False
    assert c.get(f"/api/music/playlists/{pl_id}", headers=bob_h).status_code == 200
    assert c.put(f"/api/music/playlists/{pl_id}", json={"name": "Hijack"}, headers=bob_h).status_code == 404
    assert c.delete(f"/api/music/playlists/{pl_id}", headers=bob_h).status_code == 404

    # Alice removes index 0, then deletes playlist
    rem = c.put(f"/api/music/playlists/{pl_id}", json={"remove_indexes": [0]}, headers=alice_h)
    assert rem.status_code == 200 and rem.json()["playlist"]["song_count"] == 1
    assert c.delete(f"/api/music/playlists/{pl_id}", headers=alice_h).status_code == 200
    assert c.delete(f"/api/music/playlists/{pl_id}", headers=alice_h).status_code == 404


def test_rbac_guest_forbidden(env):
    c, guest_h = env["client"], env["guest_h"]
    assert c.get("/api/music/browse", headers=guest_h).status_code == 403
    assert c.get("/api/music/albums", headers=guest_h).status_code == 403
    st = c.get("/api/music/status", headers=guest_h)
    assert st.status_code == 200 and st.json()["may_use"] is False


def test_embedded_cover_zero_wake_and_online_cover_fallback(env, monkeypatch):
    from PIL import Image

    c, h = env["client"], env["alice_h"]
    # Test cached_cover zero-wake path directly
    art_dir = Path(music_stream.art_dir())
    art_dir.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 200, 100)).save(buf, format="JPEG")
    jpg = buf.getvalue()
    (art_dir / "deadbeef-512").write_bytes(jpg)
    src = {"path": "/nonexistent/sleeping/disk/song.mp3", "file": "", "hash": "deadbeef"}
    hit = music_stream.cached_cover(src, 512)
    assert hit is not None and hit[0] == jpg and hit[1] == "image/jpeg"
    etag = hit[2]
    hit_304 = music_stream.cached_cover(src, 512, etag)
    assert hit_304 == (None, "", etag)
    # Resized from cached step without touching source path
    hit_small = music_stream.cached_cover(src, 300)
    assert hit_small is not None and hit_small[0] is not None and len(hit_small[0]) > 0
    # cover() uses cached_cover first and never touches nonexistent path
    via_cover = music_stream.cover(src, 512)
    assert via_cover is not None and via_cover[0] == jpg

    # Online cover fallback for album with no local art (Night Bus)
    music_phones.set_extras(env["admin"]["id"], True)
    albums = c.get("/api/music/albums?q=Night", headers=h).json()["items"]
    night_bus_id = albums[0]["id"]
    monkeypatch.setattr(music_extras, "album_art", lambda artist, album, mbid="": jpg)
    r_online = c.get(f"/api/music/cover/{night_bus_id}?size=200", headers=h)
    assert r_online.status_code == 200 and r_online.headers["content-type"].startswith("image/")
    r_online_304 = c.get(
        f"/api/music/cover/{night_bus_id}?size=200",
        headers={**h, "If-None-Match": r_online.headers["etag"]},
    )
    assert r_online_304.status_code == 304


def test_blocker4_cover_zero_wake_on_folder_cache_hit_and_sleeping_drive(env, monkeypatch):
    from backend.services import sleep_wait

    c, h = env["client"], env["alice_h"]
    share_prefix = str(env["share_dir"])
    tracks = c.get("/api/music/tracks", headers=h).json()["items"]
    track = next(t for t in tracks if t["title"] == "Low tide")
    cover_id = track["cover_id"]

    # Warm folder-cover cache on system disk
    r1 = c.get(f"/api/music/cover/{cover_id}?size=200", headers=h)
    assert r1.status_code == 200
    etag = r1.headers["etag"]

    # Subsequent cache hit and 304 MUST NEVER stat the share folder
    real_stat = os.stat

    def no_wake_stat(path, *a, **k):
        if str(path).startswith(share_prefix):
            raise AssertionError(f"Zero-wake violation on cached folder cover: os.stat({path})")
        return real_stat(path, *a, **k)

    monkeypatch.setattr(os, "stat", no_wake_stat)
    r2 = c.get(f"/api/music/cover/{cover_id}?size=200", headers=h)
    assert r2.status_code == 200
    r3 = c.get(f"/api/music/cover/{cover_id}?size=200", headers={**h, "If-None-Match": etag})
    assert r3.status_code == 304

    # On cache miss while drive is asleep, return 404 without touching disk
    music_stream.drop_caches()
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: True)
    r_asleep = c.get(f"/api/music/cover/{cover_id}?size=200", headers=h)
    assert r_asleep.status_code == 404


def test_blocker2_and_blocker9_cast_server_off_stream_hold_and_playlist_remove_indexes(env, monkeypatch):
    from backend.services import cast, cast_session

    c, h = env["client"], env["alice_h"]
    tracks = c.get("/api/music/tracks", headers=h).json()["items"]
    t1, t2 = tracks[0], tracks[1]

    # Blocker #2: POST /api/music/track/{id}/cast
    monkeypatch.setattr(cast, "settings", lambda: {"enabled": False})
    assert (
        c.post(f"/api/music/track/{t1['id']}/cast", json={"device": "dev-1", "start": 12}, headers=h).status_code == 409
    )

    calls = []
    monkeypatch.setattr(cast, "settings", lambda: {"enabled": True})
    monkeypatch.setattr(
        cast_session,
        "start",
        lambda dev, real_path, name, owner, at, raw_path: (
            calls.append((dev, real_path, name, owner, at, raw_path)) or {"id": "cs-1", "state": "playing"}
        ),
    )
    r_cast = c.post(f"/api/music/track/{t1['id']}/cast", json={"device": "dev-1", "start": 15.5}, headers=h)
    assert r_cast.status_code == 200 and r_cast.json()["id"] == "cs-1"
    assert len(calls) == 1 and calls[0][0] == "dev-1" and calls[0][4] == 15.5
    assert c.post("/api/music/track/tr-missing/cast", json={"device": "dev-1"}, headers=h).status_code == 404

    # Blocker #9c: playlist remove_indexes maps visible indices past hidden/stale song ids
    uid = env["admin"]["id"]
    pl_id = music_library.save_playlist(
        uid, "", {"name": "HiddenFirst", "songs": ["tr-stale-gone", t1["id"], t2["id"]]}
    )
    upd = c.put(f"/api/music/playlists/{pl_id}", json={"remove_indexes": [0]}, headers=h)
    assert upd.status_code == 200
    assert [tr["id"] for tr in upd.json()["tracks"]] == [t2["id"]]

    # Blocker #9b: stream hold released if start_conversion raises
    released = []
    monkeypatch.setattr(music_stream, "hold_stream", lambda _u: lambda: released.append(1))
    monkeypatch.setattr(music_stream, "plan", lambda *_a, **_k: ("mp3", 128))

    def boom(*_a, **_k):
        raise ValueError("conversion boom")

    monkeypatch.setattr(music_stream, "start_conversion", boom)
    with pytest.raises(ValueError, match="conversion boom"):
        c.get(f"/api/music/track/{t1['id']}/stream?format=mp3&maxBitRate=128", headers=h)
    assert released == [1]

    # Blocker #9a: when music server is off, /status returns 200 on=False while other endpoints return 404
    music_phones.set_on(False, actor=env["admin"]["username"])
    st = c.get("/api/music/status", headers=h)
    assert st.status_code == 200 and st.json()["on"] is False and st.json()["songs"] == 0
    assert c.get("/api/music/browse", headers=h).status_code == 404
    assert c.get("/api/music/albums", headers=h).status_code == 404
    assert c.get("/api/music/playlists", headers=h).status_code == 404
    assert c.get(f"/api/music/track/{t1['id']}/stream", headers=h).status_code == 404
