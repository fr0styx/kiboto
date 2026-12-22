"""mkt-s: Kiboto's own music server for phone players (Subsonic / OpenSubsonic at /rest/).

Real songs are made for each test (short MP3s with tags, written with the PyAV Kiboto has) in a
folder shared as "Music"; a phone is a TestClient from a home address over HTTPS. Covered: off by
default; sign-in only with a music phone password (plain, enc:, md5 token), never the account or a
calendar phone password, wrong tries limited per address; guests, helpers and kids outside their
hours refused; folder rights decide what a person hears; the scan skips a sleeping drive and follows
no link; the answers in XML and JSON as the spec shapes them; streaming the original, a conversion,
a download and a cover; stars, play counts and each person's own playlists."""

from __future__ import annotations

import asyncio
import binascii
import hashlib
import io
import json
import math
import os
import secrets
import struct
import wave
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import calendar_devices, firewall, music_library, music_phones, music_stream, share_access
from backend.services import subsonic_view as sv
from backend.users_db import create_user, update_user_password
from backend.users_db import update_user_profile as update_user

# the real conversion starter: tests/conftest.py stubs it for every other test file
REAL_START_CONVERSION = music_stream.start_conversion


@pytest.fixture(autouse=True)
def _real_conversions(monkeypatch):
    monkeypatch.setattr(music_stream, "start_conversion", REAL_START_CONVERSION)


HOME = "192.0.2.20"
NS = {"s": "http://subsonic.org/restapi"}
SONGS = [
    # file, title, artist, album, year, genre, track
    ("Ana Moss/Tides/01 Low.mp3", "Low tide", "Ana Moss", "Tides", 2019, "Folk", 1),
    ("Ana Moss/Tides/02 High.mp3", "High tide", "Ana Moss", "Tides", 2019, "Folk", 2),
    ("The Den Trio/Night Bus/01 Stop.mp3", "Last stop", "The Den Trio", "Night Bus", 2023, "Jazz", 1),
]


def _sine_wav(seconds: float = 0.3) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        n = int(44100 * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 15))) for i in range(n)))
    return buf.getvalue()


def _mp3(path, title, artist, album, year, genre, track):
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


def _scan_now(lib):
    """A scan that really runs: another one still holding the scan lock (a round of an earlier test)
    makes a scan return "busy" at once, which left the library empty now and then on CI."""
    import time as _time

    for _ in range(200):
        if not lib.scan().get("busy"):
            return
        _time.sleep(0.05)
    raise AssertionError("the music scan stayed busy")


@pytest.fixture
def music(tmp_path, monkeypatch):
    """A shared folder "Music" with three songs and a folder picture, and one other shared folder."""
    from PIL import Image

    root = (tmp_path / "Music").resolve()
    for rel, *tags in SONGS:
        _mp3(root / rel, *tags)
    Image.new("RGB", (64, 64), "red").save(root / "Ana Moss" / "Tides" / "folder.jpg")
    docs = (tmp_path / "Docs").resolve()
    docs.mkdir()
    shares = [{"name": "Music", "path": str(root), "samba": None}, {"name": "Docs", "path": str(docs), "samba": None}]
    monkeypatch.setattr(share_access, "known_shares", lambda: [dict(s) for s in shares])
    from backend.services import sleep_wait

    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)  # the Mac's temp folders count as asleep
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    from backend.api import music_own

    monkeypatch.setattr(music_own, "_scan_soon", lambda: _scan_now(music_library))  # at once, not on a thread
    rate_limit.reset()
    yield root
    rate_limit.reset()


def _phone(address=HOME, scheme="https"):
    import app as app_module

    return TestClient(app_module.app, base_url=f"{scheme}://testserver", client=(address, 50000))


def _person(client, role="share_user", music="read"):
    name = f"mks{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    share_access.grant(name, {"Music": music})
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _on(client, admin, on=True):
    r = client.put("/api/music/own", json={"on": on}, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def _password(client, h, name="Phone"):
    r = client.post("/api/music/own/passwords", json={"name": name}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["password"]


def _call(phone, method, user, password, **args):
    return phone.get(f"/rest/{method}", params={"u": user, "p": password, "v": "1.16.1", "c": "test", **args})


def _json(r):
    assert r.status_code == 200, r.text
    return r.json()["subsonic-response"]


def _ok(r):
    body = _json(r)
    assert body["status"] == "ok", body
    return body


def _ready(client, auth_headers):
    """The server on, a person with a phone password: (person, their headers, a call with it)."""
    _on(client, auth_headers)
    user, h = _person(client)
    pw = _password(client, h)
    phone = _phone()

    def call(method, **args):
        return _call(phone, method, user["username"], pw, f="json", **args)

    return user, h, call


# --- the switch and signing in --------------------------------------------------------------------


def test_off_by_default_then_on_scans_and_answers_ping_in_xml_and_json(client, auth_headers, music):
    sam, sam_h = _person(client)
    assert client.get("/api/music/own", headers=sam_h).json()["on"] is False
    assert _phone().get("/rest/ping").status_code == 404
    r = client.post("/api/music/own/passwords", json={"name": "Phone"}, headers=sam_h)
    assert r.status_code == 409
    assert client.put("/api/music/own", json={"on": True}, headers=sam_h).status_code == 403  # administrators only
    state = _on(client, auth_headers)
    assert state["on"] and state["folders"] == ["Music"] and state["songs"] == 3 and state["albums"] == 2
    pw = _password(client, sam_h, "Sam's phone")
    assert len(pw) == 19 and pw.count("-") == 3
    mine = client.get("/api/music/own", headers=sam_h).json()
    assert mine["path"] == "/rest" and mine["user"] == sam["username"] and mine["folders"] == []
    assert [p["name"] for p in mine["passwords"]] == ["Sam's phone"]
    phone = _phone()
    r = _call(phone, "ping.view", sam["username"], pw)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    root = ET.fromstring(r.content)  # our own answer, read by the stdlib in tests
    assert root.tag == "{http://subsonic.org/restapi}subsonic-response"
    assert root.get("status") == "ok" and root.get("version") == "1.16.1" and root.get("openSubsonic") == "true"
    body = _ok(_call(phone, "ping", sam["username"], pw, f="json"))
    assert body["type"] == "kiboto" and body["openSubsonic"] is True and body["serverVersion"]
    # a form POST answers the same (OpenSubsonic formPost)
    form = {"u": sam["username"], "p": pw, "f": "json", "v": "1.16.1", "c": "t"}
    assert _ok(phone.post("/rest/ping", data=form))["status"] == "ok"
    _on(client, auth_headers, on=False)
    assert _call(phone, "ping", sam["username"], pw).status_code == 404


def test_token_and_enc_sign_ins_work_with_a_phone_password_only(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    pw = _password(client, sam_h)
    phone = _phone()
    name = sam["username"]
    enc = "enc:" + binascii.hexlify(pw.encode()).decode()
    assert _ok(_call(phone, "ping", name, enc, f="json"))
    salt = "c19b2d"

    def by_token(typed, salt=salt):
        token = hashlib.md5((typed + salt).encode(), usedforsecurity=False).hexdigest()
        return phone.get("/rest/ping", params={"u": name, "t": token, "s": salt, "f": "json", "v": "1.16.1", "c": "t"})

    # a player hashes what the person typed: the password as shown, with its dashes (most players), or its letters
    assert _ok(by_token(pw)) and pw.count("-") == 3
    assert _ok(by_token(pw.replace("-", "")))
    assert _ok(by_token(pw, salt="9f8e7d6c5b"))
    # nothing else: another case, spaces, a dash too many
    assert pw == pw.lower()
    for typed in (pw.upper(), pw.replace("-", " "), pw + "-", "-" + pw.replace("-", "")):
        assert _json(by_token(typed))["error"]["code"] == 40, typed
    bad = hashlib.md5(("GoodPass123!" + salt).encode(), usedforsecurity=False).hexdigest()
    r = phone.get("/rest/ping", params={"u": name, "t": bad, "s": salt, "f": "json", "v": "1.16.1", "c": "t"})
    assert _json(r)["error"]["code"] == 40
    # the account password and a calendar phone password never open it
    assert _json(_call(phone, "ping", name, "GoodPass123!", f="json"))["error"]["code"] == 40
    cal_pw, _item = calendar_devices.make(sam["id"], "Calendar phone")
    assert _json(_call(phone, "ping", name, cal_pw, f="json"))["error"]["code"] == 40
    # and a music one never opens /dav/
    assert calendar_devices.check(name, pw) is None
    missing = _json(phone.get("/rest/ping", params={"f": "json"}))
    assert missing["status"] == "failed" and missing["error"]["code"] == 10
    # what makes and removes one is in the security log
    from backend.users_db import query_security_audit_logs

    lines = [
        e
        for e in query_security_audit_logs(limit=200)
        if (e.get("details") or {}).get("scopes") == [music_phones.SCOPE]
    ]
    assert any(e["event_type"] == "api_token.created" for e in lines)


def test_a_wrong_token_counts_once_toward_the_wait(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    pw = _password(client, sam_h)
    phone = _phone("192.0.2.23")
    salt = "a1b2c3d4"
    wrong = hashlib.md5(("aaaa-bbbb-cccc-dddd" + salt).encode(), usedforsecurity=False).hexdigest()
    params = {"u": sam["username"], "t": wrong, "s": salt, "f": "json", "v": "1.16.1", "c": "t"}
    for _ in range(9):  # FAILS is 10: two forms tried per wrong token must not make it 18
        assert _json(phone.get("/rest/ping", params=params))["error"]["code"] == 40
    right = hashlib.md5((pw + salt).encode(), usedforsecurity=False).hexdigest()
    assert _ok(phone.get("/rest/ping", params={**params, "t": right}))
    assert _json(phone.get("/rest/ping", params=params))["error"]["code"] == 40  # the tenth
    r = phone.get("/rest/ping", params={**params, "t": right})
    assert r.status_code == 429


def test_the_forms_a_person_can_type():
    assert music_phones.typed_forms("abcdefghijkmnpqr") == ("abcd-efgh-ijkm-npqr", "abcdefghijkmnpqr")
    assert music_phones.typed_forms("abc") == ("abc",)


def test_wrong_tries_wait_per_address_and_removed_or_changed_passwords_stop(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    pw = _password(client, sam_h)
    phone = _phone()
    for _ in range(10):
        assert _json(_call(phone, "ping", sam["username"], "aaaa-bbbb-cccc-dddd", f="json"))["error"]["code"] == 40
    r = _call(phone, "ping", sam["username"], pw, f="json")
    assert r.status_code == 429 and r.json()["subsonic-response"]["error"]["code"] == 40
    other = _phone("192.0.2.21")
    assert _ok(_call(other, "ping", sam["username"], pw, f="json"))
    item = client.get("/api/music/own", headers=sam_h).json()["passwords"][0]
    assert item["last_used_ip"] == "192.0.2.21"
    assert client.delete(f"/api/music/own/passwords/{item['token_id']}", headers=sam_h).status_code == 200
    assert client.delete(f"/api/music/own/passwords/{item['token_id']}", headers=sam_h).status_code == 404
    assert _json(_call(other, "ping", sam["username"], pw, f="json"))["error"]["code"] == 40
    assert music_phones.forget_copies_of_gone() == 0  # removing it dropped its copy too
    # a new account password removes every music phone password, and the copy goes at the next round
    pw2 = _password(client, sam_h)
    assert _ok(_call(other, "ping", sam["username"], pw2, f="json"))
    assert update_user_password(sam["id"], "NewPass456!")
    assert _json(_call(other, "ping", sam["username"], pw2, f="json"))["error"]["code"] == 40
    assert music_phones.forget_copies_of_gone() == 1


def test_guests_helpers_and_kids_outside_their_hours_are_refused(client, auth_headers, music, monkeypatch):
    _on(client, auth_headers)
    guest, guest_h = _person(client, role="guest")
    r = client.post("/api/music/own/passwords", json={"name": "Phone"}, headers=guest_h)
    assert r.status_code == 403
    kid, kid_h = _person(client, role="kid")
    kid_pw = _password(client, kid_h)
    phone = _phone()
    assert _ok(_call(phone, "ping", kid["username"], kid_pw, f="json"))
    from backend import signin_hours

    allowed = signin_hours.account_allowed
    monkeypatch.setattr(signin_hours, "account_allowed", lambda user, *a, **k: False)
    assert _json(_call(phone, "ping", kid["username"], kid_pw, f="json"))["error"]["code"] == 40
    monkeypatch.setattr(signin_hours, "account_allowed", allowed)
    helper, helper_h = _person(client)
    helper_pw = _password(client, helper_h)
    update_user(helper["id"], role_id="helper")
    assert _json(_call(_phone("192.0.2.22"), "ping", helper["username"], helper_pw, f="json"))["error"]["code"] == 40
    assert music_phones.may_use("helper") is False and music_phones.may_use("kid") is True


def test_only_home_and_tailscale_over_https(client, auth_headers, music):
    sam, h, _call_json = _ready(client, auth_headers)
    pw = _password(client, h)
    assert _call(_phone("198.51.100.7"), "ping", sam["username"], pw).status_code == 403
    assert _call(_phone(scheme="http"), "ping", sam["username"], pw).status_code == 403
    r = _call(_phone(), "noSuchMethod", sam["username"], pw, f="json")
    said = _json(r)  # HTTP 200 with the protocol's failure, as players expect (not a 404)
    assert said["status"] == "failed" and said["error"] == {"code": 0, "message": "not implemented"}
    xml = ET.fromstring(_call(_phone(), "noSuchMethod.view", sam["username"], pw).content)
    assert xml.get("status") == "failed" and xml.find("s:error", NS).attrib == {
        "code": "0",
        "message": "not implemented",
    }
    ext = _ok(_phone().get("/rest/getOpenSubsonicExtensions", params={"f": "json"}))
    assert ext["openSubsonicExtensions"][0] == {"name": "formPost", "versions": [1]}  # music-1 adds more
    xml = ET.fromstring(_phone().get("/rest/getOpenSubsonicExtensions").content)
    found = xml.find("s:openSubsonicExtensions", NS)
    assert found.get("name") == "formPost" and found.find("s:versions", NS).text == "1"


# --- the library ----------------------------------------------------------------------------------


def test_browsing_by_artist_album_and_song(client, auth_headers, music):
    _user, _h, call = _ready(client, auth_headers)
    assert _ok(call("getLicense"))["license"]["valid"] is True
    assert _ok(call("getMusicFolders"))["musicFolders"]["musicFolder"] == [{"id": 1, "name": "Music"}]
    artists = _ok(call("getArtists"))["artists"]
    assert artists["ignoredArticles"] == sv.IGNORED_ARTICLES
    by_letter = {i["name"]: [a["name"] for a in i["artist"]] for i in artists["index"]}
    assert by_letter == {"A": ["Ana Moss"], "D": ["The Den Trio"]}  # "The" left out of the order
    ana = artists["index"][0]["artist"][0]
    assert ana["albumCount"] == 1 and ana["coverArt"] == ana["id"]
    indexes = _ok(call("getIndexes"))["indexes"]
    assert indexes["lastModified"] > 0 and len(indexes["index"]) == 2
    artist = _ok(call("getArtist", id=ana["id"]))["artist"]
    assert [a["name"] for a in artist["album"]] == ["Tides"]
    album = _ok(call("getAlbum", id=artist["album"][0]["id"]))["album"]
    assert album["songCount"] == 2 and album["year"] == 2019 and album["genre"] == "Folk"
    assert [s["title"] for s in album["song"]] == ["Low tide", "High tide"]
    first = album["song"][0]
    assert first["path"] == "Ana Moss/Tides/01 Low.mp3" and not first["path"].startswith("/")
    assert first["suffix"] == "mp3" and first["contentType"] == "audio/mpeg" and first["isDir"] is False
    assert first["albumId"] == album["id"] and first["artistId"] == ana["id"] and first["track"] == 1
    assert _ok(call("getSong", id=first["id"]))["song"]["title"] == "Low tide"
    directory = _ok(call("getMusicDirectory", id=ana["id"]))["directory"]
    assert directory["child"][0]["isDir"] is True and directory["child"][0]["title"] == "Tides"
    songs_dir = _ok(call("getMusicDirectory", id=album["id"]))["directory"]
    assert len(songs_dir["child"]) == 2 and songs_dir["parent"] == ana["id"]
    missing = _json(call("getAlbum", id="al-0000"))
    assert missing["status"] == "failed" and missing["error"]["code"] == 70
    assert _json(call("getSong"))["error"]["code"] == 10


def test_search_lists_and_random(client, auth_headers, music):
    _user, _h, call = _ready(client, auth_headers)
    found = _ok(call("search3", query="tide"))["searchResult3"]
    assert sorted(s["title"] for s in found["song"]) == ["High tide", "Low tide"]
    assert [a["name"] for a in found["album"]] == ["Tides"] and found["artist"] == []
    everything = _ok(call("search3", query='""', songCount=500))["searchResult3"]  # how players sync it all
    assert len(everything["song"]) == 3 and len(everything["album"]) == 2 and len(everything["artist"]) == 2
    page = _ok(call("search3", query="", songCount=1, songOffset=2))["searchResult3"]
    assert len(page["song"]) == 1

    def names(kind, **args):
        return [a["name"] for a in _ok(call("getAlbumList2", type=kind, **args))["albumList2"]["album"]]

    assert names("alphabeticalByName") == ["Night Bus", "Tides"]
    assert names("alphabeticalByArtist") == ["Tides", "Night Bus"]
    assert sorted(names("newest")) == ["Night Bus", "Tides"] and sorted(names("random")) == ["Night Bus", "Tides"]
    assert names("byYear", fromYear=2020, toYear=2030) == ["Night Bus"]
    assert names("byGenre", genre="folk") == ["Tides"]
    assert names("frequent") == [] and names("recent") == [] and names("starred") == []
    assert _json(call("getAlbumList2", type="byYear"))["error"]["code"] == 10
    assert _json(call("getAlbumList2", type="nonsense"))["error"]["code"] == 0
    assert _json(call("getAlbumList2"))["error"]["code"] == 10
    assert len(_ok(call("getRandomSongs", size=2))["randomSongs"]["song"]) == 2
    jazz = _ok(call("getRandomSongs", genre="Jazz", fromYear=2020))["randomSongs"]["song"]
    assert [s["title"] for s in jazz] == ["Last stop"]
    assert _json(call("getRandomSongs", size="lots"))["error"]["code"] == 0


def test_stars_scrobbles_and_own_playlists(client, auth_headers, music):
    user, _h, call = _ready(client, auth_headers)
    album = _ok(call("getAlbumList2", type="alphabeticalByName"))["albumList2"]["album"][1]
    songs = _ok(call("getAlbum", id=album["id"]))["album"]["song"]
    assert _ok(call("star", id=songs[0]["id"], albumId=album["id"]))
    starred = _ok(call("getStarred2"))["starred2"]
    assert [s["id"] for s in starred["song"]] == [songs[0]["id"]] and [a["id"] for a in starred["album"]] == [
        album["id"]
    ]
    assert "starred" in _ok(call("getSong", id=songs[0]["id"]))["song"]
    assert _ok(call("unstar", id=songs[0]["id"]))
    assert _ok(call("getStarred2"))["starred2"]["song"] == []
    assert _ok(call("scrobble", id=songs[1]["id"], submission="false"))
    assert "playCount" not in _ok(call("getSong", id=songs[1]["id"]))["song"]
    assert _ok(call("scrobble", id=songs[1]["id"], time=1765800000000))
    played = _ok(call("getSong", id=songs[1]["id"]))["song"]
    assert played["playCount"] == 1 and played["played"].startswith("2025-12-15")
    assert [a["name"] for a in _ok(call("getAlbumList2", type="frequent"))["albumList2"]["album"]] == ["Tides"]
    assert [a["name"] for a in _ok(call("getAlbumList2", type="recent"))["albumList2"]["album"]] == ["Tides"]
    made = _ok(call("createPlaylist", name="Road trip", songId=[songs[0]["id"], songs[1]["id"]]))["playlist"]
    assert made["songCount"] == 2 and made["owner"] == user["username"] and made["public"] is False
    assert _ok(call("updatePlaylist", playlistId=made["id"], name="Long road", songIndexToRemove=0))
    got = _ok(call("getPlaylist", id=made["id"]))["playlist"]
    assert got["name"] == "Long road" and [e["id"] for e in got["entry"]] == [songs[1]["id"]]
    again = _ok(call("createPlaylist", playlistId=made["id"], songId=songs[0]["id"]))["playlist"]
    assert [e["id"] for e in again["entry"]] == [songs[0]["id"]]
    assert [p["name"] for p in _ok(call("getPlaylists"))["playlists"]["playlist"]] == ["Long road"]
    # another person neither sees nor changes it
    alex, alex_h = _person(client)
    alex_pw = _password(client, alex_h)
    other = _call(_phone(), "getPlaylist", alex["username"], alex_pw, f="json", id=made["id"])
    assert _json(other)["error"]["code"] == 70
    assert _ok(_call(_phone(), "getPlaylists", alex["username"], alex_pw, f="json"))["playlists"]["playlist"] == []
    assert _json(call("getPlaylists", username=alex["username"]))["error"]["code"] == 50
    assert _json(call("createPlaylist"))["error"]["code"] == 10
    assert _ok(call("deletePlaylist", id=made["id"]))
    assert _json(call("deletePlaylist", id=made["id"]))["error"]["code"] == 70


def test_folder_rights_decide_what_a_person_hears(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    pw = _password(client, sam_h)
    phone = _phone()
    some = _ok(_call(phone, "search3", sam["username"], pw, f="json", query=""))["searchResult3"]["song"]
    assert len(some) == 3
    share_access.grant(sam["username"], {"Music": "none"})
    sv._CACHE.clear()  # the library a person hears is kept a minute
    nothing = _ok(_call(phone, "search3", sam["username"], pw, f="json", query=""))["searchResult3"]
    assert nothing == {"artist": [], "album": [], "song": []}
    r = _call(phone, "stream", sam["username"], pw, f="json", id=some[0]["id"])
    assert _json(r)["error"]["code"] == 70
    assert _ok(_call(phone, "getMusicFolders", sam["username"], pw, f="json"))["musicFolders"]["musicFolder"] == []


def test_a_kids_hide_explicit_leaves_explicit_songs_out_everywhere(client, auth_headers, music):
    _on(client, auth_headers)
    kid, kid_h = _person(client, role="kid")
    pw = _password(client, kid_h)
    phone = _phone()

    def call(method, **args):
        return _call(phone, method, kid["username"], pw, f="json", **args)

    with music_library.db(write=True) as conn:  # as the scan reads an iTunes advisory or an explicit tag
        conn.execute("UPDATE songs SET explicit = 'explicit' WHERE title IN ('Low tide', 'Last stop')")
    sv.forget()
    songs = {s["title"]: s for s in _ok(call("search3", query=""))["searchResult3"]["song"]}
    assert sorted(songs) == ["High tide", "Last stop", "Low tide"]  # off for every kid until turned on
    low, bus = songs["Low tide"], songs["Last stop"]
    assert client.get("/api/music/own/kids", headers=auth_headers).json() == {"hide_explicit": []}
    assert client.get("/api/music/own/kids", headers=kid_h).status_code == 403  # not the kid's own to change

    r = client.put(f"/api/music/own/kids/{kid['id']}", json={"hide_explicit": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"user_id": str(kid["id"]), "hide_explicit": True}
    assert client.get("/api/music/own/kids", headers=auth_headers).json() == {"hide_explicit": [str(kid["id"])]}
    found = _ok(call("search3", query=""))["searchResult3"]
    assert [x["title"] for x in found["song"]] == ["High tide"]
    assert [a["name"] for a in found["album"]] == ["Tides"] and [a["name"] for a in found["artist"]] == ["Ana Moss"]
    assert _ok(call("search3", query="stop"))["searchResult3"] == {"artist": [], "album": [], "song": []}
    tides = _ok(call("getAlbum", id=low["albumId"]))["album"]
    assert [x["title"] for x in tides["song"]] == ["High tide"] and tides["songCount"] == 1
    assert tides["explicitStatus"] == ""  # the album as the kid hears it
    assert _json(call("getAlbum", id=bus["albumId"]))["error"]["code"] == 70
    names = [a["name"] for a in _ok(call("getAlbumList2", type="alphabeticalByName"))["albumList2"]["album"]]
    assert names == ["Tides"]
    for method in ("getSong", "stream", "download"):
        assert _json(call(method, id=low["id"]))["error"]["code"] == 70, method
    assert _ok(call("star", id=low["id"])) and _ok(call("getStarred2"))["starred2"]["song"] == []
    assert (
        _ok(call("scrobble", id=low["id"]))
        and "playCount" not in _ok(call("getSong", id=songs["High tide"]["id"]))["song"]
    )
    made = _ok(call("createPlaylist", name="Mix", songId=[low["id"], songs["High tide"]["id"]]))["playlist"]
    assert made["songCount"] == 1

    # an adult hears everything still; the switch is only for kids
    sam, sam_h = _person(client)
    sam_pw = _password(client, sam_h)
    everything = _ok(_call(_phone(), "search3", sam["username"], sam_pw, f="json", query=""))["searchResult3"]
    assert len(everything["song"]) == 3
    r = client.put(f"/api/music/own/kids/{sam['id']}", json={"hide_explicit": True}, headers=auth_headers)
    assert r.status_code == 409
    assert (
        client.put("/api/music/own/kids/nobody", json={"hide_explicit": True}, headers=auth_headers).status_code == 404
    )
    assert music_phones.hides_explicit({"user_id": str(kid["id"]), "role_id": "kid"}) is True
    assert music_phones.hides_explicit({"user_id": str(kid["id"]), "role_id": "share_user"}) is False  # grown up

    r = client.put(f"/api/music/own/kids/{kid['id']}", json={"hide_explicit": False}, headers=auth_headers)
    assert r.status_code == 200 and music_phones.hiding_explicit() == []
    assert len(_ok(call("search3", query=""))["searchResult3"]["song"]) == 3
    assert _ok(call("getSong", id=low["id"]))


# --- files ----------------------------------------------------------------------------------------


def test_stream_download_conversion_and_cover(client, auth_headers, music):
    _user, _h, call = _ready(client, auth_headers)
    song = next(s for s in _ok(call("search3", query="low"))["searchResult3"]["song"])
    original = (music / song["path"]).read_bytes()
    r = call("stream", id=song["id"])
    assert r.status_code == 200 and r.content == original and r.headers["content-type"] == "audio/mpeg"
    ranged = _phone().get(
        "/rest/stream",
        params={"u": _user["username"], "p": _password(client, _h), "id": song["id"]},
        headers={"Range": "bytes=0-9"},
    )
    assert ranged.status_code == 206 and ranged.content == original[:10]
    assert call("stream", id=song["id"], format="raw", maxBitRate=32).content == original
    converted = call("stream", id=song["id"], maxBitRate=64)
    assert converted.status_code == 200 and converted.headers["content-type"] == "audio/mpeg"
    assert converted.content[:3] == b"ID3" and converted.content != original
    opus = call("stream", id=song["id"], format="opus")
    assert opus.headers["content-type"] == "audio/ogg" and opus.content[:4] == b"OggS"
    aac = call("stream", id=song["id"], format="aac", maxBitRate=96)
    assert aac.headers["content-type"] == "audio/aac" and aac.content[:2] == b"\xff\xf1"
    download = call("download", id=song["id"])
    assert download.content == original and "attachment" in download.headers["content-disposition"]
    cover = call("getCoverArt", id=song["albumId"])
    assert cover.status_code == 200 and cover.content[:2] == b"\xff\xd8"  # the folder's picture
    small = call("getCoverArt", id=song["id"], size=16)
    from PIL import Image

    assert Image.open(io.BytesIO(small.content)).size == (16, 16)
    other = next(s for s in _ok(call("search3", query="stop"))["searchResult3"]["song"])
    assert "coverArt" not in other
    r = call("getCoverArt", id=other["id"])
    assert r.status_code == 404 and r.json()["subsonic-response"]["error"]["code"] == 70


def test_conversion_plan_and_a_busy_server_sends_the_original(music, monkeypatch):
    mp3 = {"suffix": "mp3", "bitrate": 128}
    assert music_stream.plan(mp3, 0, "") is None
    assert music_stream.plan(mp3, 320, "") is None
    assert music_stream.plan(mp3, 64, "") == ("mp3", 64)
    assert music_stream.plan(mp3, 0, "mp3") is None
    assert music_stream.plan(mp3, 0, "opus") == ("opus", 192)
    assert music_stream.plan({"suffix": "flac", "bitrate": 0}, 128, "flac") == ("mp3", 128)
    assert music_stream.plan(mp3, 64, "raw") is None
    path = str(music / SONGS[0][0])
    monkeypatch.setattr(music_stream, "WAIT_S", 0.2)  # music-4: a busy server makes a player wait first
    for _ in range(music_stream.MAX_CONVERSIONS):
        assert music_stream._SLOTS.acquire(blocking=False)
    try:
        ticket = music_stream.start_conversion(path, "mp3", 64)
        assert ticket is not None and asyncio.run(ticket.ready()) is None
    finally:
        for _ in range(music_stream.MAX_CONVERSIONS):
            music_stream._SLOTS.release()
    assert music_stream.start_conversion("/etc/passwd", "mp3", 64) is None


def test_every_file_read_is_inside_a_music_folder(music, tmp_path):
    inside = str(music / SONGS[0][0])
    assert music_stream.checked(inside) == inside
    assert music_stream.checked(str(music) + "/../Docs/x.mp3") == ""
    assert music_stream.checked("/etc/passwd") == ""
    secret = tmp_path / "Docs" / "secret.mp3"
    secret.write_bytes(b"not music")
    os.symlink(secret, music / "link.mp3")
    assert music_stream.checked(str(music / "link.mp3")) == ""
    assert music_stream.picture({"art": 0, "cover": "../../Docs/secret.mp3", "path": inside}) is None


# --- the scan -------------------------------------------------------------------------------------


def test_the_scan_skips_a_sleeping_drive_follows_no_link_and_keeps_up_with_changes(music, tmp_path, monkeypatch):
    from backend.services import sleep_wait

    outside = tmp_path / "Docs" / "Other"
    _mp3(outside / "x.mp3", "Outside", "Nobody", "Elsewhere", 2001, "Pop", 1)
    os.symlink(outside, music / "linked")
    _mp3(music / ".hidden" / "y.mp3", "Hidden", "Nobody", "Hidden", 2001, "Pop", 1)
    (music / "notes.txt").write_text("not a song")
    assert music_library.scan(now=1000.0) == {"scanned": ["Music"], "asleep": [], "busy": False}
    titles = sorted(s["title"] for s in music_library.all_songs())
    assert titles == ["High tide", "Last stop", "Low tide"]
    assert music_library.summary()["scanned_at"] == 1000.0
    gen = music_library.generation()
    # asleep: nothing is read and what the library had stays
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: True)
    os.remove(music / SONGS[2][0])
    assert music_library.scan(now=2000.0)["asleep"] == ["Music"]
    assert len(music_library.all_songs()) == 3 and music_library.generation() == gen + 1
    # awake again: the song that went is gone and a changed one is read again
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    _mp3(music / SONGS[0][0], "Low tide (live)", "Ana Moss", "Tides", 2019, "Folk", 1)
    music_library.scan(now=3000.0)
    assert sorted(s["title"] for s in music_library.all_songs()) == ["High tide", "Low tide (live)"]
    assert next(s for s in music_library.all_songs() if s["title"] == "High tide")["added"] == 1000.0
    # a Music folder no longer shared: its songs go
    monkeypatch.setattr(share_access, "known_shares", lambda: [])
    music_library.scan(now=4000.0)
    assert music_library.all_songs() == []


def test_a_file_without_tags_is_listed_by_name_and_one_scan_runs_at_a_time(music):
    (music / "Loose").mkdir()
    (music / "Loose" / "Voice memo.mp3").write_bytes(b"\x00" * 64)
    tags = music_library.read_tags(str(music / "Loose" / "Voice memo.mp3"))
    assert tags["title"] == "Voice memo" and tags["artist"] == "" and tags["art"] == 0
    assert music_library._SCAN.acquire(blocking=False)
    try:
        assert music_library.scan()["busy"] is True
    finally:
        music_library._SCAN.release()


def test_the_hourly_round_runs_only_while_on(client, auth_headers, music):
    assert music_phones.due(10_000.0) is False
    _on(client, auth_headers)
    assert music_phones.due(10_000.0) is True and music_phones.due(10_100.0) is False
    os.remove(music / SONGS[1][0])
    music_phones.tick()
    assert len(music_library.all_songs()) == 2
    from backend.services import scheduler

    scheduler._run_music_accounts(20_000.0)  # starts the round on its own thread; never raises


def test_an_administrator_scans_now_and_the_lost_phone_takes_music_passwords(client, auth_headers, music):
    sam, sam_h = _person(client)
    assert client.post("/api/music/own/scan", headers=auth_headers).status_code == 409
    _on(client, auth_headers)
    os.remove(music / SONGS[1][0])
    state = client.post("/api/music/own/scan", headers=auth_headers).json()
    assert state["songs"] == 2 and state["scanning"] is False
    _password(client, sam_h, "Old phone")
    from backend.services import lost_device

    names = lost_device._remove_phones(sam, ("", "admin"))
    assert names == ["Old phone"] and music_phones.listing(sam["id"]) == []


def test_xml_shapes_lists_as_repeated_elements(client, auth_headers, music):
    user, h, _call_json = _ready(client, auth_headers)
    pw = _password(client, h)
    r = _call(_phone(), "getAlbumList2", user["username"], pw, type="alphabeticalByName")
    root = ET.fromstring(r.content)
    albums = root.findall("s:albumList2/s:album", NS)
    assert [a.get("name") for a in albums] == ["Night Bus", "Tides"] and albums[1].get("songCount") == "2"
    r = _call(_phone(), "getAlbum", user["username"], pw, id=albums[1].get("id"))
    songs = ET.fromstring(r.content).findall("s:album/s:song", NS)
    assert [s.get("title") for s in songs] == ["Low tide", "High tide"] and songs[0].get("isDir") == "false"
    failed = ET.fromstring(_call(_phone(), "getSong", user["username"], pw).content)
    assert failed.get("status") == "failed" and failed.find("s:error", NS).get("code") == "10"
    assert json.loads(_call(_phone(), "ping", user["username"], pw, f="json").content)["subsonic-response"]


def _with_picture(path, picture: bytes) -> None:
    """Puts an ID3v2.3 tag with a front cover (APIC) in front of the song's sound."""
    data = path.read_bytes()
    if data[:3] == b"ID3":
        size = sum(b << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
        data = data[10 + size :]
    title = b"\x00" + b"Last stop"
    apic = b"\x00image/jpeg\x00\x03\x00" + picture
    frames = b"TIT2" + struct.pack(">I", len(title)) + b"\x00\x00" + title
    frames += b"APIC" + struct.pack(">I", len(apic)) + b"\x00\x00" + apic
    n = len(frames)
    size = bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])
    path.write_bytes(b"ID3\x03\x00\x00" + size + frames + data)


def test_a_songs_own_picture_odd_sign_ins_and_a_damaged_folder_picture(client, auth_headers, music, monkeypatch):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "blue").save(buf, "JPEG")
    _with_picture(music / SONGS[2][0], buf.getvalue())
    (music / "Ana Moss" / "Tides" / "folder.jpg").write_bytes(b"not a picture")
    user, h, call = _ready(client, auth_headers)
    stop = next(s for s in _ok(call("search3", query="stop"))["searchResult3"]["song"])
    own = call("getCoverArt", id=stop["id"], size=20)
    assert own.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(own.content)).size == (20, 20)
    tide = next(s for s in _ok(call("search3", query="low"))["searchResult3"]["song"])
    damaged = call("getCoverArt", id=tide["albumId"], size=20)
    assert damaged.content == b"not a picture"  # sent as it is when it can't be made smaller
    assert _json(_call(_phone(), "ping", user["username"], "enc:zz", f="json"))["error"]["code"] == 40
    pw = _password(client, h)
    from backend import secret_box

    def broken(_value):
        raise secret_box.SecretBoxError("another key")

    monkeypatch.setattr(secret_box, "unseal", broken)
    salt = "a1b2c3d4"
    token = hashlib.md5((pw.replace("-", "") + salt).encode(), usedforsecurity=False).hexdigest()
    params = {"u": user["username"], "t": token, "s": salt, "f": "json"}
    assert _json(_phone().get("/rest/ping", params=params))["error"]["code"] == 40
    big = _phone().post("/rest/ping", data={"f": "json", "x": "y" * 300_000})
    assert big.status_code == 413
