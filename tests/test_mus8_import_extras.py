"""music-8: a one-time import from Navidrome, and online extras per person.

Covered, import: Navidrome's data is found through its container's /data folder (or why not: not
installed, Docker silent, no data folder, no database); only a copy is read and Navidrome's files are left
as they were; per person of the same name it brings over playlists (not smart ones, not shared), stars on
songs, albums and artists, play counts and ratings, songs matched by path through the container's folders,
by the path's last parts, then by tags; Navidrome accounts with nobody here and Kiboto's own are named or
left out; songs not found are listed without saying whose. Running it again brings nothing over twice: a
playlist is refreshed while unchanged here, kept when changed, not made again once deleted; a play count
is the larger, never the sum; a star or rating here stays. An older Navidrome (owner by name, absolute
paths) reads the same. Administrators only; off while the server is off; logged.

Covered, extras: off for everyone until they turn it on; never for kids (not offered, refused, ignored
even when listed) nor guests; with it off nothing goes online and the calls answer empty. On, players get
an artist's and an album's notes from MusicBrainz, a missing album cover from the Cover Art Archive
(through archive.org only, made a JPEG), and lyrics from LRCLIB (timed, or plain); only names are sent,
with Kiboto's User-Agent; MusicBrainz is asked at most once a second; answers are kept on disk and a
service that failed is not asked again at once; songs only in a private Music folder are never asked
about; turning the server off drops what was kept."""

from __future__ import annotations

import io
import os
import sqlite3
import time

import httpx
import pytest

from backend.services import music_extras, music_folders, music_import, music_library, music_phones, navidrome_phone
from backend.users_db import query_security_audit_logs
from tests.test_mkts_music_server import (  # noqa: F401  (music: the fixture, by name)
    _call,
    _json,
    _ok,
    _on,
    _password,
    _person,
    _phone,
    music,
)

ND_SCHEMA = (
    "CREATE TABLE user (id varchar primary key, user_name varchar, name varchar, password varchar)",
    "CREATE TABLE library (id integer primary key, name varchar, path varchar)",
    """CREATE TABLE media_file (id varchar primary key, path varchar, title varchar, artist varchar, album varchar,
       album_artist varchar, track_number integer, disc_number integer, duration real, album_id varchar,
       artist_id varchar, library_id integer)""",
    "CREATE TABLE artist (id varchar primary key, name varchar)",
    """CREATE TABLE annotation (user_id varchar, item_id varchar, item_type varchar, play_count integer,
       play_date datetime, rating integer, starred bool, starred_at datetime)""",
    """CREATE TABLE playlist (id varchar primary key, name varchar, comment varchar, owner_id varchar,
       public bool, rules varchar)""",
    "CREATE TABLE playlist_tracks (id integer, playlist_id varchar, media_file_id varchar)",
)


def _navidrome(folder, sam_name, old=False):
    """A Navidrome database: sam and ghost (nobody here) and Kiboto's own account; four songs (one at its
    path, one moved away from it but tagged the same, one only by its last path parts, one gone); marks
    and two playlists of sam's (one smart)."""
    path = os.path.join(folder, "navidrome.db")
    conn = sqlite3.connect(path)
    for statement in ND_SCHEMA:
        if old:  # before 0.55: absolute paths, no library; a playlist's owner by user name
            statement = statement.replace(", library_id integer", "").replace("owner_id", "owner")
        if old and "library" in statement.split("(")[0]:
            continue
        conn.execute(statement)
    conn.executemany(
        "INSERT INTO user (id, user_name) VALUES (?, ?)",
        [("u1", sam_name), ("u2", "ghost"), ("u3", "kiboto")],
    )
    music = "/music/" if old else ""
    files = [
        ("m1", f"{music}Ana Moss/Tides/01 Low.mp3", "Low tide", "Ana Moss", "Tides", 1, 0.3, "a1"),
        ("m2", f"{music}Old place/High.mp3", "High tide", "Ana Moss", "Tides", 2, 0.3, "a1"),
        ("m3", "/somewhere/else/The Den Trio/Night Bus/01 Stop.mp3", "Bus stop", "Nobody", "Other", 1, 9.0, "a2"),
        ("m4", f"{music}Gone/Gone song.mp3", "Gone song", "Lost Band", "Lost", 1, 3.0, "a3"),
    ]
    if old:
        conn.executemany(
            """INSERT INTO media_file (id, path, title, artist, album, album_artist, track_number, disc_number,
               duration, album_id, artist_id) VALUES (?, ?, ?, ?, ?, '', ?, 1, ?, ?, 'x')""",
            files,
        )
    else:
        conn.execute("INSERT INTO library (id, name, path) VALUES (1, 'Music', '/music')")
        conn.executemany(
            """INSERT INTO media_file (id, path, title, artist, album, album_artist, track_number, disc_number,
               duration, album_id, artist_id, library_id) VALUES (?, ?, ?, ?, ?, '', ?, 1, ?, ?, 'x', 1)""",
            files,
        )
    conn.execute("INSERT INTO artist (id, name) VALUES ('ar1', 'Ana Moss')")
    conn.executemany(
        "INSERT INTO annotation VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("u1", "m1", "media_file", 5, "2024-05-01 12:30:00.123+00:00", 0, 1, "2024-04-01T10:00:00Z"),
            ("u1", "m2", "media_file", 0, None, 4, 0, None),
            ("u1", "m4", "media_file", 2, "2024-05-02 08:00:00", 0, 1, "2024-05-02 08:00:00"),
            ("u1", "a1", "album", 0, None, 5, 1, "2024-04-02 10:00:00"),
            ("u1", "ar1", "artist", 0, None, 0, 1, "2024-04-03 10:00:00"),
            ("u2", "m1", "media_file", 9, "2024-05-01 12:00:00", 0, 1, "2024-04-01 10:00:00"),
        ],
    )
    owner = sam_name if old else "u1"
    conn.executemany(
        f"INSERT INTO playlist (id, name, comment, {'owner' if old else 'owner_id'}, public, rules) VALUES (?, ?, ?, ?, ?, ?)",
        [("p1", "Road trip", "for the car", owner, 1, None), ("p2", "Most played", "", owner, 0, '{"all": []}')],
    )
    conn.executemany(
        "INSERT INTO playlist_tracks VALUES (?, ?, ?)", [(1, "p1", "m2"), (2, "p1", "m1"), (3, "p1", "m4")]
    )
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def navidrome(music, tmp_path, monkeypatch):
    """Navidrome's container: /data its data folder, /music the Music share."""
    data = tmp_path / "appdata" / "navidrome"
    data.mkdir(parents=True)
    container = {
        "Image": "deluan/navidrome:latest",
        "Mounts": [
            {"Type": "bind", "Source": str(data), "Destination": "/data"},
            {"Type": "bind", "Source": str(music), "Destination": "/music"},
        ],
    }
    monkeypatch.setattr(navidrome_phone, "find_server", lambda: container)
    return data


def _songs():
    return {s["title"]: s["id"] for s in music_library.import_index()}


# --- finding Navidrome's data ---------------------------------------------------------------------


def test_navidromes_data_is_found_through_its_container_or_the_reason_is_said(navidrome, monkeypatch):
    assert music_import.status() == {
        "running": False,
        "last": None,
        "error": "",
        "found": False,
        "why": "music_import_no_database",
        "message": "Navidrome has no library yet: its data folder holds no database.",
    }
    _navidrome(navidrome, "sam")
    got = music_import.status()
    assert got["found"] is True and got["folder"] == str(navidrome)
    monkeypatch.setattr(navidrome_phone, "find_server", lambda: None)
    assert music_import.status()["why"] == "music_import_not_installed"
    monkeypatch.setattr(navidrome_phone, "find_server", lambda: {"Mounts": [{"Source": "/x", "Destination": "/m"}]})
    assert music_import.status()["why"] == "music_import_no_data"

    def silent():
        raise navidrome_phone.NavidromeError("Docker does not answer, so Navidrome can't be found.")

    monkeypatch.setattr(navidrome_phone, "find_server", silent)
    assert music_import.status()["why"] == "music_import_no_docker"


# --- bringing it over -----------------------------------------------------------------------------


def test_one_persons_playlists_stars_plays_and_ratings_come_over_once(client, auth_headers, navidrome):
    _on(client, auth_headers)
    sam, _sam_h = _person(client)
    db = _navidrome(navidrome, sam["username"])
    with open(db, "rb") as f:
        before = f.read()
    stamp = os.stat(db).st_mtime_ns
    songs = _songs()
    got = music_import.run(by="admin", now=1000.0)
    # Navidrome's file is only read; the copy is gone
    with open(db, "rb") as f:
        assert f.read() == before
    assert os.stat(db).st_mtime_ns == stamp and sorted(os.listdir(navidrome)) == ["navidrome.db"]
    assert not os.path.exists(os.path.join(os.path.dirname(music_import._file()), "cache", "music-import"))
    uid = str(sam["id"])
    album = next(s["album_id"] for s in music_library.import_index() if s["title"] == "Low tide")
    artist = music_library.make_id("ar", "Ana Moss")
    stars = music_library.stars(uid)
    assert set(stars) == {songs["Low tide"], album, artist}
    assert stars[songs["Low tide"]] == pytest.approx(1711965600.0)  # Navidrome's own time kept
    assert music_library.plays(uid) == {songs["Low tide"]: (5, pytest.approx(1714566600.0))}
    assert music_library.ratings(uid) == {songs["High tide"]: 4, album: 5}
    (pl,) = music_library.playlists(uid)
    assert pl["name"] == "Road trip" and pl["comment"] == "for the car" and pl["public"] is False
    assert pl["songs"] == [songs["High tide"], songs["Low tide"]]  # Navidrome's order; the gone song left out
    (person,) = got["people"]
    assert person == {
        "name": sam["username"],
        "stars": 3,
        "plays": 1,
        "ratings": 2,
        "playlists_made": 1,
        "playlists_smart": 1,
        "missing": 1,
    }
    assert got["nobody"] == ["ghost"]  # Kiboto's own account in Navidrome is left out
    assert got["matched"] == {"path": 1, "tags": 1, "missing": 1}
    assert got["missing"] == [{"title": "Gone song", "artist": "Lost Band", "album": "Lost"}]
    assert got["by"] == "admin" and got["at"] == 1000.0 and music_import.status()["last"] == got

    # again: nothing twice
    again = music_import.run()
    assert again["people"][0]["stars"] == 0 and again["people"][0]["plays"] == 0
    assert again["people"][0]["playlists_updated"] == 1 and "playlists_made" not in again["people"][0]
    assert len(music_library.playlists(uid)) == 1
    assert music_library.plays(uid)[songs["Low tide"]][0] == 5  # the larger, never the sum
    # changed here: left as it is; deleted here: not made again
    music_library.save_playlist(uid, pl["id"], {"songs": [songs["Last stop"]]}, now=time.time() + 5)
    assert music_import.run()["people"][0]["playlists_kept"] == 1
    assert music_library.playlist(pl["id"])["songs"] == [songs["Last stop"]]
    music_library.delete_playlist(uid, pl["id"])
    assert music_import.run()["people"][0]["playlists_gone"] == 1
    assert music_library.playlists(uid) == []


def test_a_rating_or_star_here_stays_and_a_larger_play_count_wins(client, auth_headers, navidrome):
    _on(client, auth_headers)
    sam, _h = _person(client)
    _navidrome(navidrome, sam["username"])
    songs, uid = _songs(), str(sam["id"])
    music_library.set_rating(uid, songs["High tide"], 2)
    for _ in range(7):
        music_library.played(uid, songs["Low tide"], 50.0)
    got = music_import.run()["people"][0]
    assert music_library.ratings(uid)[songs["High tide"]] == 2 and got["ratings"] == 1
    assert music_library.plays(uid)[songs["Low tide"]][0] == 7 and got["plays"] == 0


def test_songs_match_by_tags_and_by_their_last_path_parts(client, auth_headers, navidrome, monkeypatch):
    _on(client, auth_headers)
    sam, _h = _person(client)
    _navidrome(navidrome, sam["username"])
    conn = sqlite3.connect(os.path.join(navidrome, "navidrome.db"))
    # m3: outside Navidrome's folders but its last three path parts are a song here
    conn.execute("INSERT INTO playlist_tracks VALUES (4, 'p1', 'm3')")
    conn.commit()
    conn.close()
    container = navidrome_phone.find_server()
    container["Mounts"] = [m for m in container["Mounts"] if m["Destination"] != "/music"]  # paths unknown here
    got = music_import.run()
    songs = _songs()
    (pl,) = music_library.playlists(str(sam["id"]))
    assert pl["songs"] == [songs["High tide"], songs["Low tide"], songs["Last stop"]]
    # High tide moved in Navidrome's view: its tags match; Low tide and Last stop by their last parts
    assert got["matched"] == {"path": 2, "tags": 1, "missing": 1}


def test_an_older_navidrome_reads_the_same(client, auth_headers, navidrome):
    _on(client, auth_headers)
    sam, _h = _person(client)
    _navidrome(navidrome, sam["username"], old=True)
    got = music_import.run()
    songs = _songs()
    (pl,) = music_library.playlists(str(sam["id"]))
    assert pl["songs"] == [songs["High tide"], songs["Low tide"]] and got["people"][0]["playlists_made"] == 1


def test_a_damaged_or_changing_copy(client, auth_headers, navidrome, monkeypatch):
    _on(client, auth_headers)
    with open(os.path.join(navidrome, "navidrome.db"), "wb") as f:
        f.write(b"not a database" * 100)
    with pytest.raises(music_import.NotFound) as e:
        music_import.run()
    assert e.value.code == "music_import_damaged" and not music_import.running()
    music_import.run_quietly()
    assert music_import.status()["error"] == "music_import_damaged"
    # Navidrome wrote while it was copied: copied again
    sam, _h = _person(client)
    os.remove(os.path.join(navidrome, "navidrome.db"))
    _navidrome(navidrome, sam["username"])
    real = music_import._stamp
    stamps = iter([(1, 1), (0, 0), (2, 2), (0, 0), (2, 2), (0, 0), (2, 2), (0, 0)])
    monkeypatch.setattr(music_import, "_stamp", lambda path: next(stamps))
    monkeypatch.setattr(music_import.time, "sleep", lambda s: None)
    assert music_import.run()["people"][0]["playlists_made"] == 1
    monkeypatch.setattr(music_import, "_stamp", real)
    assert real(os.path.join(navidrome, "nothing-here")) == (0, 0)
    music_import.run_quietly()
    assert music_import.status()["error"] == ""


def test_one_import_at_a_time(navidrome, monkeypatch):
    _navidrome(navidrome, "sam")
    assert music_import._RUN.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError):
            music_import.run()
        music_import.run_quietly()
        assert music_import.status()["error"] == "music_import_failed"
    finally:
        music_import._RUN.release()


def test_the_import_routes_are_for_administrators_while_the_server_is_on(client, auth_headers, navidrome, monkeypatch):
    sam, sam_h = _person(client)
    assert client.get("/api/music/own/import", headers=sam_h).status_code == 403
    assert client.post("/api/music/own/import", headers=sam_h).status_code == 403
    r = client.post("/api/music/own/import", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "music_server_off"
    _on(client, auth_headers)
    r = client.post("/api/music/own/import", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "music_import_no_database"
    assert client.get("/api/music/own/import", headers=auth_headers).json()["why"] == "music_import_no_database"
    _navidrome(navidrome, sam["username"])
    from backend.api import music_own

    monkeypatch.setattr(music_own, "_import_soon", lambda by: music_import.run(by))
    r = client.post("/api/music/own/import", headers=auth_headers)
    assert r.status_code == 200 and r.json()["found"] is True
    last = client.get("/api/music/own/import", headers=auth_headers).json()["last"]
    assert last["people"][0]["name"] == sam["username"] and last["by"]
    events = [e["event_type"] for e in query_security_audit_logs(limit=50)]
    assert "music.import.navidrome" in events
    monkeypatch.setattr(music_import, "_STATE", {"running": True, "error": ""})
    r = client.post("/api/music/own/import", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "music_import_running"


# --- online extras --------------------------------------------------------------------------------

MB_ARTIST = "11111111-2222-3333-4444-555555555555"
MB_GROUP = "66666666-7777-8888-9999-000000000000"


def _jpeg(side=900):
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (side, side), "blue").save(out, "JPEG")
    return out.getvalue()


def _online(calls, art_to="https://archive.org/download/mbid/front.jpg"):
    def handler(request):
        calls.append(request)
        host, path = request.url.host, request.url.path
        if host == "musicbrainz.org" and path == "/ws/2/artist/":
            return httpx.Response(200, json={"artists": [{"id": MB_ARTIST, "name": "The Den Trio", "score": 100}]})
        if host == "musicbrainz.org" and path == f"/ws/2/artist/{MB_ARTIST}":
            found = {"id": MB_ARTIST, "type": "Group", "area": {"name": "Sweden"}, "life-span": {"begin": "1999"}}
            found["genres"] = [{"name": "jazz", "count": 3}, {"name": "swing", "count": 1}]
            found["disambiguation"] = "trio from Den"
            return httpx.Response(200, json=found)
        if host == "musicbrainz.org" and path == "/ws/2/release-group/":
            group = {"id": MB_GROUP, "title": "Night Bus", "score": 100, "primary-type": "Album"}
            group["first-release-date"] = "2023-04-01"
            return httpx.Response(200, json={"release-groups": [group]})
        if host == "coverartarchive.org":
            return httpx.Response(307, headers={"location": art_to})
        if host == "archive.org":
            return httpx.Response(200, content=_jpeg())
        if host == "lrclib.net":
            found = [
                {"trackName": "Last stop", "artistName": "Someone Else", "duration": 0.3, "plainLyrics": "no"},
                {
                    "trackName": "Last stop",
                    "artistName": "The Den Trio",
                    "duration": 0.3,
                    "syncedLyrics": "[00:02.50] two\n[00:01.00] one\nno time",
                    "plainLyrics": "one\ntwo",
                },
            ]
            return httpx.Response(200, json=found)
        return httpx.Response(404)

    return handler


def _extras(client, h, on=True):
    return client.put("/api/music/own/extras", json={"on": on}, headers=h)


def _ready(client, auth_headers, role="share_user"):
    _on(client, auth_headers)
    user, h = _person(client, role=role)
    pw = _password(client, h)
    phone = _phone()

    def call(method, **args):
        return _call(phone, method, user["username"], pw, f="json", **args)

    call.password = pw
    return user, h, call


def _ids(call):
    found = _ok(call("search3", query=""))["searchResult3"]
    return {s["title"]: s for s in found["song"]}, {a["name"]: a for a in found["album"]}


def test_extras_are_off_until_a_person_turns_them_on_and_never_for_kids(client, auth_headers, music, monkeypatch):
    calls = []
    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(_online(calls)))
    sam, sam_h, call = _ready(client, auth_headers)
    state = client.get("/api/music/own", headers=sam_h).json()
    assert state["extras"] is False and state["may_extras"] is True
    songs, albums = _ids(call)
    # off: nothing goes online and the calls answer empty
    assert _ok(call("getArtistInfo2", id=songs["Last stop"]["artistId"]))["artistInfo2"] == {"similarArtist": []}
    assert _ok(call("getAlbumInfo2", id=albums["Night Bus"]["id"]))["albumInfo"] == {}
    assert _ok(call("getLyricsBySongId", id=songs["Last stop"]["id"]))["lyricsList"] == {"structuredLyrics": []}
    assert _ok(call("getLyrics", artist="The Den Trio", title="Last stop"))["lyrics"] == {}
    assert "coverArt" not in albums["Night Bus"]
    assert _no_cover(call("getCoverArt", id=albums["Night Bus"]["id"]))
    assert calls == []
    # a kid: not offered, refused, and ignored even when listed
    kid, kid_h = _person(client, role="kid")
    assert client.get("/api/music/own", headers=kid_h).json()["may_extras"] is False
    r = _extras(client, kid_h)
    assert r.status_code == 403 and r.json()["error"] == "music_extras_not_for_kids"
    assert _extras(client, kid_h, on=False).status_code == 200
    music_phones.set_extras(str(kid["id"]), True)
    assert music_phones.extras_on({"user_id": str(kid["id"]), "role_id": "kid"}) is False
    assert client.get("/api/music/own", headers=kid_h).json()["extras"] is False
    _g, guest_h = _person(client, role="guest")
    assert _extras(client, guest_h).status_code == 403
    # on for sam only
    assert _extras(client, sam_h).json()["extras"] is True
    assert music_phones.extras_people() == sorted([str(sam["id"]), str(kid["id"])])
    assert _extras(client, sam_h, on=False).json()["extras"] is False


def test_artist_album_cover_and_lyrics_come_from_the_three_services(client, auth_headers, music, monkeypatch):
    calls = []
    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(_online(calls)))
    sam, sam_h, call = _ready(client, auth_headers)
    _extras(client, sam_h)
    songs, albums = _ids(call)
    info = _ok(call("getArtistInfo2", id=songs["Last stop"]["artistId"]))["artistInfo2"]
    assert info["musicBrainzId"] == MB_ARTIST
    assert info["biography"] == "Group from Sweden, since 1999. Trio from Den. Genres: jazz, swing."
    assert _ok(call("getArtistInfo", id=albums["Night Bus"]["id"]))["artistInfo"]["musicBrainzId"] == MB_ARTIST
    notes = _ok(call("getAlbumInfo2", id=albums["Night Bus"]["id"]))["albumInfo"]
    assert notes == {"notes": "Album, first released 2023-04-01.", "musicBrainzId": MB_GROUP}
    assert _ok(call("getAlbumInfo", id=songs["Last stop"]["id"]))["albumInfo"]["musicBrainzId"] == MB_GROUP
    # an album with no picture names a cover now, fetched from the Cover Art Archive through archive.org
    night = _ok(call("getAlbum", id=albums["Night Bus"]["id"]))["album"]
    assert night["coverArt"] == night["id"] and night["song"][0]["coverArt"] == night["id"]
    r = call("getCoverArt", id=night["id"], size=100)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    from PIL import Image

    assert max(Image.open(io.BytesIO(r.content)).size) <= 100
    again = call("getCoverArt", id=songs["Last stop"]["id"], size=100, **{})
    assert again.status_code == 200
    has = _phone().get(
        "/rest/getCoverArt",
        params={"u": sam["username"], "p": call.password, "id": night["id"], "size": 100},
        headers={"If-None-Match": r.headers["etag"]},
    )
    assert has.status_code == 304  # the player has it: nothing read or sent
    # an album with its own picture never goes online
    tides = albums["Tides"]
    assert call("getCoverArt", id=tides["id"]).status_code == 200
    # lyrics: timed from LRCLIB, the right artist's, lines in order
    got = _ok(call("getLyricsBySongId", id=songs["Last stop"]["id"]))["lyricsList"]["structuredLyrics"]
    assert got == [
        {
            "displayArtist": "The Den Trio",
            "displayTitle": "Last stop",
            "lang": "und",
            "offset": 0,
            "synced": True,
            "line": [{"start": 1000, "value": "one"}, {"start": 2500, "value": "two"}],
        }
    ]
    plain = _ok(call("getLyrics", artist="The Den Trio", title="last stop"))["lyrics"]
    assert plain == {"artist": "The Den Trio", "title": "Last stop", "value": "one\ntwo"}
    assert _ok(call("getLyrics", artist="Nobody", title="Last stop"))["lyrics"] == {}
    assert _ok(call("getLyrics", title=""))["lyrics"] == {}
    # only names went out, with Kiboto's User-Agent and nothing of the person or the files
    hosts = {c.url.host for c in calls}
    assert hosts == {"musicbrainz.org", "coverartarchive.org", "archive.org", "lrclib.net"}
    for c in calls:
        assert c.headers["user-agent"].startswith("Kiboto/") and "github.com/fr0styx/kiboto" in c.headers["user-agent"]
        sent = str(c.url)
        assert sam["username"] not in sent and str(music) not in sent and "mp3" not in sent
        assert "duration" not in sent
    lrc = [c for c in calls if c.url.host == "lrclib.net"]
    assert dict(lrc[0].url.params) == {
        "track_name": "Last stop",
        "artist_name": "The Den Trio",
        "album_name": "Night Bus",
    }
    # kept: asked once
    before = len(calls)
    _ok(call("getArtistInfo2", id=songs["Last stop"]["artistId"]))
    _ok(call("getLyricsBySongId", id=songs["Last stop"]["id"]))
    assert call("getCoverArt", id=night["id"], size=64).status_code == 200
    assert len(calls) == before
    assert _ok(call("getOpenSubsonicExtensions"))["openSubsonicExtensions"][-1] == {
        "name": "songLyrics",
        "versions": [1],
    }
    # the server turned off: what was kept goes
    assert os.listdir(music_extras.cache_dir())
    _on(client, auth_headers, on=False)
    assert not os.path.exists(music_extras.cache_dir())


def test_a_picture_outside_the_archive_or_not_a_picture_is_refused(client, auth_headers, music, monkeypatch):
    calls = []
    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(_online(calls, "https://evil.example/x.jpg")))
    sam, sam_h, call = _ready(client, auth_headers)
    _extras(client, sam_h)
    _songs_, albums = _ids(call)
    assert _no_cover(call("getCoverArt", id=albums["Night Bus"]["id"]))
    assert "evil.example" not in {c.url.host for c in calls}
    assert music_extras._jpeg(b"<svg onload=alert(1)>") is None
    out = io.BytesIO()
    from PIL import Image

    Image.new("RGB", (8, 8)).save(out, "GIF")
    assert music_extras._jpeg(out.getvalue()) is None


def test_nothing_is_asked_about_a_private_music_folder(client, auth_headers, music, monkeypatch):
    calls = []
    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(_online(calls)))
    sam, sam_h, call = _ready(client, auth_headers)
    _extras(client, sam_h)
    songs, albums = _ids(call)
    monkeypatch.setattr(music_folders, "private", lambda: {str(music): str(sam["id"])})
    assert "biography" not in _ok(call("getArtistInfo2", id=songs["Last stop"]["artistId"]))["artistInfo2"]
    assert _ok(call("getLyricsBySongId", id=songs["Last stop"]["id"]))["lyricsList"] == {"structuredLyrics": []}
    assert _no_cover(call("getCoverArt", id=albums["Night Bus"]["id"]))
    assert calls == []


def test_a_service_that_fails_is_not_asked_again_at_once(monkeypatch):
    calls = []

    def down(request):
        calls.append(request)
        return httpx.Response(503)

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(down))
    assert music_extras.artist_info("Ana Moss") is None
    assert music_extras.artist_info("Ana Moss") is None
    assert len(calls) == 1
    assert music_extras.artist_info("[Unknown Artist]") is None and music_extras.album_info("x", "") is None
    assert music_extras.album_art("x", "[Unknown Album]") is None and music_extras.lyrics("", "t") is None


def test_answers_kept_and_their_age(monkeypatch):
    calls = []

    def nothing(request):
        calls.append(request)
        return httpx.Response(200, json={"artists": []})

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(nothing))
    assert music_extras.artist_info("Ana Moss") is None
    assert music_extras.artist_info("ana  moss") is None  # the same name: kept "nothing there"
    assert len(calls) == 1
    key = music_extras.key_of("artist", "Ana Moss")
    path = os.path.join(music_extras.cache_dir(), key + ".json")
    old = time.time() - music_extras.NONE_TTL_S - 10
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'{{"at": {old}, "found": false, "data": null}}')
    assert music_extras.artist_info("Ana Moss") is None and len(calls) == 2
    with open(path, "w", encoding="utf-8") as f:
        f.write("[1, 2]")
    assert music_extras._kept(key) is None


def test_musicbrainz_is_asked_at_most_once_a_second(monkeypatch):
    monkeypatch.setattr(music_extras, "GAP_S", 0.2)
    monkeypatch.setattr(music_extras, "_LAST", {"at": 0.0, "written": 0})
    start = time.monotonic()
    music_extras._gate()
    music_extras._gate()
    music_extras._gate()
    assert time.monotonic() - start >= 0.39


def test_lrc_lines_and_the_cache_trim(monkeypatch):
    assert music_extras.timed("[01:02.50] words\n[00:01] first\n[00:03:25]x\nplain") == [
        (1000, "first"),
        (3250, "x"),
        (62500, "words"),
    ]
    for n in range(5):
        music_extras._write(f"f{n}.json", b"x" * 1000)
    assert music_extras.trim(cap=2500) == 3
    assert len(os.listdir(music_extras.cache_dir())) == 2
    assert music_extras.trim() == 0
    music_extras.forget()
    music_extras.drop_cache()
    assert music_extras.trim() == 0


def test_a_player_waits_only_a_little(monkeypatch):
    gate = __import__("threading").Event()

    def slow():
        gate.wait(5)
        return {"mbid": "x", "bio": "late"}

    assert music_extras.ask("slow-1", slow, wait=0.05) is None
    assert music_extras.ask("slow-1", slow, wait=0) is None  # the same question waits on the first
    gate.set()
    for _ in range(100):
        if music_extras._kept("slow-1"):
            break
        time.sleep(0.02)
    assert music_extras.ask("slow-1", slow) == {"mbid": "x", "bio": "late"}
    monkeypatch.setattr(music_extras, "MAX_WAITING", 0)
    assert music_extras.ask("full-1", slow, wait=0) is None


def _no_cover(r):
    """getCoverArt without a picture: the protocol's error 70, with HTTP 404 (trialfix-2)."""
    return r.status_code == 404 and r.json()["subsonic-response"]["error"]["code"] == 70


# --- trialfix-2: one question once, MusicBrainz's waits, no names in the journal ----------------------


def test_a_cover_never_asks_musicbrainz_the_albums_question_again(monkeypatch):
    calls = []

    def nothing(request):
        calls.append(request)
        return httpx.Response(200, json={"release-groups": [], "artists": []})

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(nothing))
    assert music_extras.album_info("Ana Moss", "Harbour") is None  # nothing there: kept
    assert music_extras.album_art("Ana Moss", "Harbour") is None
    assert len(calls) == 1  # the cover used the kept "nothing there"
    assert music_extras.album_art("Ana Moss", "Open Field") is None  # the cover first this time
    assert music_extras.album_info("Ana Moss", "Open Field") is None
    assert len(calls) == 2
    assert {c.url.host for c in calls} == {"musicbrainz.org"}


@pytest.mark.parametrize("cover_first", [False, True], ids=["notes-first", "cover-first"])
def test_a_failed_album_question_is_not_asked_again_for_the_other_one(monkeypatch, cover_first):
    calls, answer = [], [httpx.Response(503, headers={"Retry-After": "0"})]

    def busy(request):
        calls.append(request)
        return answer[0]

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(busy))
    monkeypatch.setattr(music_extras, "_UNTIL", {"at": 0.0})
    both = [music_extras.album_info, music_extras.album_art]
    for look in reversed(both) if cover_first else both:
        assert look("Ana Moss", "Harbour") is None
    assert [c.url.host for c in calls] == ["musicbrainz.org"]
    # later, when it may be asked again, one question serves both
    monkeypatch.setattr(music_extras, "FAILED_S", 0.0)
    answer[0] = httpx.Response(200, json={"release-groups": []})
    for look in both:
        assert look("Ana Moss", "Harbour") is None
    assert len(calls) == 2


def test_musicbrainz_asking_to_wait_is_respected(monkeypatch):
    calls = []
    answers = [httpx.Response(503, headers={"Retry-After": "120"}), httpx.Response(200, json={"artists": []})]

    def busy(request):
        calls.append(request)
        return answers.pop(0) if answers else httpx.Response(200, json={"artists": []})

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(busy))
    assert music_extras.artist_info("Ana Moss") is None
    assert len(calls) == 1 and music_extras._UNTIL["at"] - time.monotonic() > 100
    assert music_extras.artist_info("Den Trio") is None  # another artist: nothing sent while it asked to wait
    assert music_extras.artist_info("Den Trio") is None  # and not asked again at once afterwards either
    assert len(calls) == 1
    assert music_extras.lyrics("Den Trio", "Last stop") is None  # LRCLIB is not MusicBrainz: asked
    assert {c.url.host for c in calls} == {"musicbrainz.org", "lrclib.net"}
    monkeypatch.setattr(music_extras, "_UNTIL", {"at": time.monotonic() + 0.05})  # a short wait is waited out
    music_extras.forget()
    assert music_extras.artist_info("Den Trio") is None
    assert [c.url.host for c in calls].count("musicbrainz.org") == 2


@pytest.mark.parametrize(
    ("header", "least", "most"),
    [
        ({}, 25, 31),
        ({"Retry-After": "soon"}, 25, 31),
        ({"Retry-After": "99999"}, 3500, 3601),
        ({"Retry-After": "0"}, 0, 2),
    ],
)
def test_how_long_musicbrainz_is_left_alone(monkeypatch, header, least, most):
    monkeypatch.setattr(music_extras, "GAP_S", 1.1)
    music_extras._slow_down(httpx.Response(429, headers=header))
    left = music_extras._UNTIL["at"] - time.monotonic()
    assert least <= left <= most


def test_the_journal_names_the_service_never_the_song(monkeypatch, caplog):
    said = []
    monkeypatch.setattr(music_extras.logger, "info", lambda msg, *args: said.append(msg % args))
    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    caplog.set_level("INFO", logger="httpx")
    assert music_extras.lyrics("Ana Moss", "Harbour Song", "Open Field") is None
    assert [r for r in caplog.records if r.name == "httpx"] == []  # httpx's own line, with the address, is left out
    assert len(said) == 2 and all(
        line.startswith("[Music] online extras: lrclib.net answered 200 (request ") for line in said
    )
    assert not any("Harbour" in line or "Ana" in line or "Open" in line for line in said)
    other = httpx.URL("https://example.org/a?q=Harbour")
    record = __import__("logging").LogRecord("httpx", 20, "", 0, "HTTP Request: %s %s", ("GET", other), None)
    assert music_extras._NO_NAMES.filter(record) is True  # other services' lines stay as they were
    record.args = ("GET", httpx.URL("https://musicbrainz.org/ws/2/artist/?query=x"))
    assert music_extras._NO_NAMES.filter(record) is False
