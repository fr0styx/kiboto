"""music-1: the Subsonic calls older and newer players make, on the shared library (music-2/3).

Covered: every new method in XML and JSON; getUser/getUsers only ever about the person signed in
(another name: error 50), with no role beyond stream, download, playlists and covers; getGenres and
getSongsByGenre (several genres per song, any case); getAlbumList, search, search2 and getStarred in
the v1 shapes; setRating (0 to 5, 0 takes it away) shown as userRating and used by the "highest"
list; the play queue by song and by index (OpenSubsonic indexBasedQueue, advertised), with the
player's name; getScanStatus for everyone and startScan for administrators only; bookmarks and
their limit; the person's own avatar; podcasts, shares, videos, the jukebox, chat and accounts
answered empty or refused. Folder rights hold in every list, and kids outside their hours and
guests get nothing."""

from __future__ import annotations

import json
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from backend.api import subsonic
from backend.services import music_library as ml
from backend.services import share_access
from backend.services import subsonic_view as sv
from tests.test_mkts_music_server import (  # noqa: F401  (music: the fixture, by name)
    NS,
    _call,
    _json,
    _mp3,
    _ok,
    _on,
    _password,
    _person,
    _phone,
    music,
)

# the real scan starter: tests/conftest.py stubs it for every test
REAL_SCAN_SOON = subsonic._scan_soon


@pytest.fixture
def songs(music):
    """The three songs of test_mkts' Music folder, plus a live album of two genres in another case."""
    _mp3(music / "The Den Trio" / "Live" / "01 Encore.mp3", "Encore", "The Den Trio", "Live", 2024, "jazz; Blues", 1)
    return music


@pytest.fixture
def sam(client, auth_headers, songs):
    """The server on and sam signed in on a phone: (sam, their headers, call(method, **args) in JSON,
    xml(method, **args) as the parsed root)."""
    _on(client, auth_headers)
    user, h = _person(client)
    pw = _password(client, h)
    phone = _phone()

    def call(method, **args):
        return _call(phone, method, user["username"], pw, f="json", **args)

    def xml(method, **args):
        r = _call(phone, method, user["username"], pw, **args)
        assert r.headers["content-type"].startswith("application/xml"), r.text
        return ET.fromstring(r.content)

    return user, h, call, xml, pw


def _song_ids(call):
    return {s["title"]: s["id"] for s in _ok(call("search3", query=""))["searchResult3"]["song"]}


def _album_ids(call):
    return {a["name"]: a["id"] for a in _ok(call("getAlbumList2", type="alphabeticalByName"))["albumList2"]["album"]}


def _only_ana(monkeypatch, music, who):
    """who may open only the Ana Moss folder of Music from now on."""
    share_access.grant(who["username"], {"Music": "none"})
    real = share_access.grants_for

    def grants(username):
        if username.lower() == who["username"].lower():
            return [(str(music / "Ana Moss"), "read"), (str(music), "none")]
        return real(username)

    monkeypatch.setattr(share_access, "grants_for", grants)
    sv._CACHE.clear()


# --- every method, both forms ---------------------------------------------------------------------


def test_every_new_method_answers_in_xml_and_json(sam):
    user, _h, call, xml, _pw = sam
    song = _song_ids(call)["Low tide"]
    asks = {
        "getUser": {"username": user["username"]},
        "getUsers": {},
        "getGenres": {},
        "getSongsByGenre": {"genre": "Folk"},
        "getAlbumList": {"type": "newest"},
        "search": {"any": "tide"},
        "search2": {"query": "tide"},
        "getStarred": {},
        "setRating": {"id": song, "rating": "4"},
        "savePlayQueue": {"id": song, "current": song, "position": "1000"},
        "getPlayQueue": {},
        "savePlayQueueByIndex": {"id": song, "currentIndex": "0"},
        "getPlayQueueByIndex": {},
        "getScanStatus": {},
        "createBookmark": {"id": song, "position": "5000"},
        "getBookmarks": {},
        "deleteBookmark": {"id": song},
        "getPodcasts": {},
        "getNewestPodcasts": {},
        "getShares": {},
        "getVideos": {},
    }
    for method, args in asks.items():
        assert _ok(call(method, **args))["status"] == "ok", method
        if method != "deleteBookmark":  # it is gone after the JSON call
            root = xml(method, **args)
            assert root.get("status") == "ok", (method, ET.tostring(root))
    refusals = {"startScan": 50, "createShare": 50, "jukeboxControl": 50, "changePassword": 50, "hls": 70}
    for method, code in refusals.items():
        assert _json(call(method))["error"]["code"] == code, method
        assert xml(method).find("s:error", NS).get("code") == str(code), method


def test_the_extensions_list_names_the_index_based_queue_without_a_sign_in(sam):
    body = _ok(_phone().get("/rest/getOpenSubsonicExtensions", params={"f": "json"}))
    assert {"name": "indexBasedQueue", "versions": [1]} in body["openSubsonicExtensions"]
    assert {"name": "formPost", "versions": [1]} in body["openSubsonicExtensions"]
    root = ET.fromstring(_phone().get("/rest/getOpenSubsonicExtensions").content)
    names = [e.get("name") for e in root.findall("s:openSubsonicExtensions", NS)]
    # music-6: apiKey; music-8: lyrics (online extras)
    assert names == ["formPost", "indexBasedQueue", "transcodeOffset", "apiKeyAuthentication", "songLyrics"]


# --- the person -----------------------------------------------------------------------------------


def test_get_user_is_only_ever_the_person_signed_in(sam, auth_headers):
    user, _h, call, xml, pw = sam
    me = _ok(call("getUser", username=user["username"].upper()))["user"]
    assert me["username"] == user["username"] and me["folder"] == [1]
    assert me["streamRole"] and me["downloadRole"] and me["playlistRole"] and me["coverArtRole"]
    assert not any(me[r] for r in subsonic.NO_ROLES)
    assert _ok(call("getUser"))["user"]["username"] == user["username"]  # no name: themselves
    assert _json(call("getUser", username="admin"))["error"]["code"] == 50
    assert _json(call("getUser", username="nobody-here"))["error"]["code"] == 50  # the same: no one is confirmed
    assert _ok(call("getUsers"))["users"]["user"] == [me]
    root = xml("getUser", username=user["username"])
    el = root.find("s:user", NS)
    assert el.get("adminRole") == "false" and [f.text for f in el.findall("s:folder", NS)] == ["1"]
    for method in ("getUser", "getUsers"):  # the phone password is never in an answer
        assert pw not in call(method).text


def test_an_avatar_is_the_persons_own_upload(sam, monkeypatch, tmp_path):
    user, _h, call, _xml, _pw = sam
    from backend.services import avatars

    assert _json(call("getAvatar", username=user["username"]))["error"]["code"] == 70
    picture = tmp_path / "me.webp"
    picture.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    monkeypatch.setattr(avatars, "picture_file", lambda uid, small=False: str(picture) if uid == user["id"] else None)
    r = call("getAvatar", username=user["username"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp" and r.content.startswith(b"RIFF")
    assert _json(call("getAvatar", username="admin"))["error"]["code"] == 50
    monkeypatch.setattr(avatars, "picture_file", lambda uid, small=False: str(tmp_path / "gone.webp"))
    assert _json(call("getAvatar"))["error"]["code"] == 70  # removed meanwhile


# --- genres ---------------------------------------------------------------------------------------


def test_genres_count_songs_and_albums_per_genre_in_any_case(sam):
    _user, _h, call, xml, _pw = sam
    found = _ok(call("getGenres"))["genres"]["genre"]
    assert found == [
        {"songCount": 1, "albumCount": 1, "value": "Blues"},
        {"songCount": 2, "albumCount": 1, "value": "Folk"},
        {"songCount": 2, "albumCount": 2, "value": "Jazz"},  # "Jazz" and "jazz" are one
    ]
    root = xml("getGenres")
    assert [(g.text, g.get("songCount")) for g in root.findall("s:genres/s:genre", NS)][1] == ("Folk", "2")


def test_songs_by_genre_page_and_folder(sam):
    _user, _h, call, _xml, _pw = sam
    jazz = _ok(call("getSongsByGenre", genre="JAZZ"))["songsByGenre"]["song"]
    assert sorted(s["title"] for s in jazz) == ["Encore", "Last stop"]
    one = _ok(call("getSongsByGenre", genre="jazz", count="1", offset="1"))["songsByGenre"]["song"]
    assert [s["title"] for s in one] == [jazz[1]["title"]]
    assert _ok(call("getSongsByGenre", genre="jazz", count="0"))["songsByGenre"]["song"] == []
    assert len(_ok(call("getSongsByGenre", genre="Folk", musicFolderId="1"))["songsByGenre"]["song"]) == 2
    assert _ok(call("getSongsByGenre", genre="Folk", musicFolderId="9"))["songsByGenre"]["song"] == []
    assert _json(call("getSongsByGenre"))["error"]["code"] == 10


# --- v1 lists -------------------------------------------------------------------------------------


def test_album_list_v1_has_folder_shaped_albums(sam):
    _user, _h, call, xml, _pw = sam
    albums = _ok(call("getAlbumList", type="alphabeticalByName"))["albumList"]["album"]
    assert [a["title"] for a in albums] == ["Live", "Night Bus", "Tides"]
    assert all(a["isDir"] is True and a["parent"].startswith("ar-") and a["created"] for a in albums)
    assert albums[2]["coverArt"] == albums[2]["id"] and albums[2]["genre"] == "Folk"
    assert [a["title"] for a in _ok(call("getAlbumList", type="byGenre", genre="folk"))["albumList"]["album"]] == [
        "Tides"
    ]
    assert len(_ok(call("getAlbumList", type="newest", size="1"))["albumList"]["album"]) == 1
    assert _json(call("getAlbumList", type="nonsense"))["error"]["code"] == 0
    assert _json(call("getAlbumList"))["error"]["code"] == 10
    root = xml("getAlbumList", type="alphabeticalByName")
    assert [a.get("title") for a in root.findall("s:albumList/s:album", NS)] == ["Live", "Night Bus", "Tides"]


def test_search2_and_search_v1(sam):
    _user, _h, call, _xml, _pw = sam
    found = _ok(call("search2", query="den"))["searchResult2"]
    assert [a["name"] for a in found["artist"]] == ["The Den Trio"] and set(found["artist"][0]) == {"id", "name"}
    assert sorted(a["title"] for a in found["album"]) == ["Live", "Night Bus"]
    assert all(a["isDir"] for a in found["album"])
    every = _ok(call("search2", query="", songCount="500"))["searchResult2"]
    assert len(every["song"]) == 4
    v1 = _ok(call("search", any="tide"))["searchResult"]
    assert v1["totalHits"] == 2 and v1["offset"] == 0 and {m["title"] for m in v1["match"]} == {"Low tide", "High tide"}
    assert _ok(call("search", title="high"))["searchResult"]["totalHits"] == 1
    assert _ok(call("search", artist="den", album="live"))["searchResult"]["match"][0]["title"] == "Encore"
    assert _ok(call("search", any="tide", count="1", offset="1"))["searchResult"]["offset"] == 1
    assert len(_ok(call("search", any="tide", count="1", offset="1"))["searchResult"]["match"]) == 1
    assert _ok(call("search", any="tide", newerThan=str(10**15)))["searchResult"]["totalHits"] == 0
    assert _ok(call("search", any="tide", newerThan="1"))["searchResult"]["totalHits"] == 2


def test_starred_v1_lists_the_same_items_as_starred2(sam):
    _user, _h, call, _xml, _pw = sam
    song, album = _song_ids(call)["Last stop"], _album_ids(call)["Tides"]
    artist = _ok(call("getAlbum", id=album))["album"]["artistId"]
    _ok(call("star", id=song, albumId=album, artistId=artist))
    v1 = _ok(call("getStarred"))["starred"]
    v2 = _ok(call("getStarred2"))["starred2"]
    assert [s["id"] for s in v1["song"]] == [s["id"] for s in v2["song"]] == [song]
    assert [a["id"] for a in v1["album"]] == [album] and v1["album"][0]["isDir"] is True
    assert [a["id"] for a in v1["artist"]] == [artist] and v1["artist"][0]["starred"]


# --- ratings --------------------------------------------------------------------------------------


def test_ratings_show_everywhere_and_order_the_highest_list(sam):
    _user, _h, call, _xml, _pw = sam
    ids, albums = _song_ids(call), _album_ids(call)
    _ok(call("setRating", id=ids["Last stop"], rating="5"))
    _ok(call("setRating", id=albums["Tides"], rating="2"))
    assert _ok(call("getSong", id=ids["Last stop"]))["song"]["userRating"] == 5
    assert _ok(call("getAlbum", id=albums["Tides"]))["album"]["userRating"] == 2
    _ok(call("scrobble", id=ids["Encore"]))  # played, not rated: after the rated ones
    highest = [a["name"] for a in _ok(call("getAlbumList2", type="highest"))["albumList2"]["album"]]
    assert highest == ["Night Bus", "Tides", "Live"]
    _ok(call("setRating", id=ids["Low tide"], rating="5"))  # Tides: (2 + 5) / 2
    _ok(call("setRating", id=ids["Last stop"], rating="3"))
    assert [a["name"] for a in _ok(call("getAlbumList2", type="highest"))["albumList2"]["album"]][:2] == [
        "Tides",
        "Night Bus",
    ]
    _ok(call("setRating", id=ids["Last stop"], rating="0"))  # taken away
    assert "userRating" not in _ok(call("getSong", id=ids["Last stop"]))["song"]
    assert _json(call("setRating", id=ids["Low tide"], rating="6"))["error"]["code"] == 0
    assert _json(call("setRating", id=ids["Low tide"], rating="x"))["error"]["code"] == 0
    assert _json(call("setRating", id=ids["Low tide"]))["error"]["code"] == 10
    assert _json(call("setRating", id="tr-0000000000000000", rating="3"))["error"]["code"] == 70
    artist = _ok(call("getAlbum", id=albums["Tides"]))["album"]["artistId"]
    _ok(call("setRating", id=artist, rating="4"))
    assert _ok(call("getArtist", id=artist))["artist"]["userRating"] == 4


def test_rating_storage_refuses_out_of_range_and_zero_takes_it_away():
    with pytest.raises(ValueError):
        ml.set_rating("u1", "tr-a", 7)
    ml.set_rating("u1", "tr-a", 3, now=1.0)
    ml.set_rating("u1", "tr-a", 4, now=2.0)
    assert ml.ratings("u1") == {"tr-a": 4} and ml.ratings("u2") == {}
    ml.set_rating("u1", "tr-a", 0)
    assert ml.ratings("u1") == {}


# --- the play queue -------------------------------------------------------------------------------


def test_play_queue_by_song_and_by_index(sam):
    user, _h, call, xml, _pw = sam
    ids = _song_ids(call)
    queue = [ids["Low tide"], ids["Last stop"], ids["Low tide"]]
    assert _ok(call("getPlayQueue")).get("playQueue") is None  # none kept yet
    _ok(call("savePlayQueue", id=queue, current=ids["Last stop"], position="61000", c="Feishin"))
    got = _ok(call("getPlayQueue"))["playQueue"]
    assert [e["id"] for e in got["entry"]] == queue and got["current"] == ids["Last stop"]
    assert got["position"] == 61000 and got["changedBy"] == "Feishin" and got["username"] == user["username"]
    assert got["changed"].endswith("Z")
    by_index = _ok(call("getPlayQueueByIndex"))["playQueueByIndex"]
    assert by_index["currentIndex"] == 1 and "current" not in by_index
    _ok(call("savePlayQueueByIndex", id=queue, currentIndex="2", position="5"))
    assert _ok(call("getPlayQueueByIndex"))["playQueueByIndex"]["currentIndex"] == 2  # the second "Low tide"
    assert _ok(call("getPlayQueue"))["playQueue"]["current"] == ids["Low tide"]
    assert _json(call("savePlayQueueByIndex", id=queue, currentIndex="3"))["error"]["code"] == 0
    assert _json(call("savePlayQueueByIndex", id=queue, currentIndex="-1"))["error"]["code"] == 0
    root = xml("getPlayQueue")
    el = root.find("s:playQueue", NS)
    assert el.get("current") == ids["Low tide"] and len(el.findall("s:entry", NS)) == 3
    _ok(call("savePlayQueue", id=[ids["Encore"], "tr-0000000000000000"], current="tr-0000000000000000"))
    got = _ok(call("getPlayQueue"))["playQueue"]
    assert [e["id"] for e in got["entry"]] == [ids["Encore"]] and "current" not in got  # unknown: left out
    _ok(call("savePlayQueue"))  # no songs: cleared
    assert "playQueue" not in _ok(call("getPlayQueue"))


def test_play_queue_limits_and_storage(monkeypatch, sam):
    _user, _h, call, _xml, _pw = sam
    monkeypatch.setattr(ml, "MAX_QUEUE_SONGS", 2)
    song = _song_ids(call)["Low tide"]
    assert _json(call("savePlayQueue", id=[song] * 3))["error"]["code"] == 0
    with pytest.raises(ValueError):
        ml.save_play_queue("u1", ["a", "b", "c"], 0, 0, "x")
    ml.save_play_queue("u1", ["a", "b"], 5, -3, "P" * 100, now=7.0)
    assert ml.play_queue("u1") == {
        "songs": ["a", "b"],
        "current": -1,
        "position": 0,
        "changed": 7.0,
        "changed_by": "P" * 64,
    }


# --- the scan -------------------------------------------------------------------------------------


def test_scan_status_for_everyone_start_scan_for_administrators(sam, client, monkeypatch):
    _user, _h, call, xml, _pw = sam
    status = _ok(call("getScanStatus"))["scanStatus"]
    assert status["scanning"] is False and status["count"] == 4 and status["folderCount"] == 1
    assert status["lastScan"].endswith("Z")
    assert _json(call("startScan"))["error"]["code"] == 50
    asked = []
    monkeypatch.setattr(subsonic, "_scan_soon", lambda: asked.append(1))
    boss, boss_h = _person(client, role="superadmin")
    pw = _password(client, boss_h)
    started = _ok(_call(_phone(), "startScan", boss["username"], pw, f="json"))["scanStatus"]
    assert started["scanning"] is True and asked == [1]
    monkeypatch.setitem(ml._STATE, "scanning", True)  # one already running: not a second
    _ok(_call(_phone(), "startScan", boss["username"], pw, f="json"))
    assert asked == [1]
    assert xml("getScanStatus").find("s:scanStatus", NS).get("count") == "4"


def test_scan_status_before_any_scan_has_no_last_scan(client, auth_headers, songs, monkeypatch):
    _on(client, auth_headers)
    monkeypatch.setattr(ml, "summary", lambda: {"scanning": True, "scanned_at": None, "songs": 0, "albums": 0})
    user, h = _person(client)
    pw = _password(client, h)
    status = _ok(_call(_phone(), "getScanStatus", user["username"], pw, f="json"))["scanStatus"]
    assert status["scanning"] is True and "lastScan" not in status


def test_the_scan_thread_runs_the_library_scan(monkeypatch):
    import threading

    ran = threading.Event()
    monkeypatch.setattr(ml, "scan", lambda *_a: ran.set())
    REAL_SCAN_SOON()
    assert ran.wait(5)


# --- bookmarks ------------------------------------------------------------------------------------


def test_bookmarks_are_kept_moved_and_removed(sam, monkeypatch):
    user, _h, call, _xml, _pw = sam
    ids = _song_ids(call)
    _ok(call("createBookmark", id=ids["Low tide"], position="1000", comment="the chorus"))
    _ok(call("createBookmark", id=ids["Last stop"], position="2000"))
    marks = _ok(call("getBookmarks"))["bookmarks"]["bookmark"]
    assert {b["entry"]["id"]: b["position"] for b in marks} == {ids["Low tide"]: 1000, ids["Last stop"]: 2000}
    low = next(b for b in marks if b["entry"]["id"] == ids["Low tide"])
    assert low["comment"] == "the chorus" and low["username"] == user["username"] and low["created"].endswith("Z")
    monkeypatch.setattr(ml, "MAX_BOOKMARKS", 2)
    assert _json(call("createBookmark", id=ids["Encore"], position="1"))["error"]["code"] == 0  # a third: no
    _ok(call("createBookmark", id=ids["Low tide"], position="3000"))  # moving one still works
    marks = _ok(call("getBookmarks"))["bookmarks"]["bookmark"]
    assert marks[0]["entry"]["id"] == ids["Low tide"] and marks[0]["position"] == 3000
    _ok(call("deleteBookmark", id=ids["Low tide"]))
    assert _json(call("deleteBookmark", id=ids["Low tide"]))["error"]["code"] == 70
    assert _json(call("createBookmark", id=ids["Encore"]))["error"]["code"] == 10
    assert _json(call("createBookmark", id="tr-0000000000000000", position="1"))["error"]["code"] == 70
    long = "x" * 900
    _ok(call("createBookmark", id=ids["Encore"], position="1", comment=long))
    kept = [b for b in ml.bookmarks(user["id"]) if b["song"] == ids["Encore"]]
    assert len(kept[0]["comment"]) == ml.MAX_COMMENT


# --- answered empty or refused --------------------------------------------------------------------


def test_podcasts_shares_videos_and_accounts_answer_empty_or_refused(sam):
    _user, _h, call, xml, _pw = sam
    assert _ok(call("getPodcasts"))["podcasts"] == {"channel": []}
    assert _ok(call("getNewestPodcasts"))["newestPodcasts"] == {"episode": []}
    assert _ok(call("getShares"))["shares"] == {"share": []}
    assert _ok(call("getVideos"))["videos"] == {"video": []}
    assert xml("getPodcasts").find("s:podcasts", NS) is not None
    for method in ("getPodcastEpisode", "getVideoInfo", "getCaptions", "hls"):
        assert _json(call(method, id="x"))["error"]["code"] == 70, method
    refused = [m for m, run in subsonic.REFUSED.items() if m not in ("getPodcastEpisode", "getVideoInfo")]
    for method in refused:
        body = _json(call(method, id="x"))
        if "error" in body:
            assert body["error"]["code"] in (50, 70), method
    for method in ("createUser", "updateUser", "deleteUser", "changePassword", "jukeboxControl", "addChatMessage"):
        error = _json(call(method, username="admin", message="x"))["error"]
        assert error == {"code": 50, "message": subsonic.MANAGE_IN_KIBOTO}, method
    assert _json(call("createShare", id="x"))["error"]["code"] == 50
    assert _json(call("refreshPodcasts"))["error"]["code"] == 50


# --- folder rights, kids and guests ---------------------------------------------------------------


def test_folder_rights_hold_in_every_new_list(sam, songs, monkeypatch):
    user, _h, call, _xml, _pw = sam
    ids = _song_ids(call)
    den = [ids["Last stop"], ids["Encore"]]
    _ok(call("savePlayQueue", id=[ids["Low tide"], *den], current=ids["Encore"]))
    _ok(call("createBookmark", id=ids["Encore"], position="10"))
    _ok(call("star", id=den[0]))
    _ok(call("setRating", id=den[0], rating="5"))
    _only_ana(monkeypatch, songs, user)
    assert [g["value"] for g in _ok(call("getGenres"))["genres"]["genre"]] == ["Folk"]
    assert _ok(call("getSongsByGenre", genre="Jazz"))["songsByGenre"]["song"] == []
    assert [a["title"] for a in _ok(call("getAlbumList", type="newest"))["albumList"]["album"]] == ["Tides"]
    assert [a["name"] for a in _ok(call("getAlbumList2", type="highest"))["albumList2"]["album"]] == []
    found = _ok(call("search2", query="", songCount="50"))["searchResult2"]
    assert {s["title"] for s in found["song"]} == {"Low tide", "High tide"} and len(found["album"]) == 1
    assert _ok(call("search", any="stop"))["searchResult"]["totalHits"] == 0
    assert _ok(call("getStarred"))["starred"]["song"] == []
    queue = _ok(call("getPlayQueue"))["playQueue"]
    assert [e["title"] for e in queue["entry"]] == ["Low tide"] and "current" not in queue
    assert _ok(call("getBookmarks"))["bookmarks"]["bookmark"] == []
    assert _ok(call("getScanStatus"))["scanStatus"]["count"] == 2
    assert _json(call("setRating", id=den[1], rating="1"))["error"]["code"] == 70
    assert _json(call("createBookmark", id=den[1], position="1"))["error"]["code"] == 70
    _ok(call("savePlayQueue", id=[*den, ids["High tide"]], current=den[0]))
    assert [e["title"] for e in _ok(call("getPlayQueue"))["playQueue"]["entry"]] == ["High tide"]
    _ok(call("savePlayQueueByIndex", id=[den[0], ids["High tide"]], currentIndex="0"))
    assert "currentIndex" not in _ok(call("getPlayQueueByIndex"))["playQueueByIndex"]
    share_access.grant(user["username"], {"Music": "none"})
    monkeypatch.setattr(share_access, "grants_for", lambda username: [])
    sv._CACHE.clear()
    assert _ok(call("getUser"))["user"]["folder"] == []


def test_kids_follow_their_hours_and_may_not_start_a_scan(client, auth_headers, songs, monkeypatch):
    _on(client, auth_headers)
    kid, kid_h = _person(client, role="kid")
    pw = _password(client, kid_h)
    phone = _phone()
    assert _ok(_call(phone, "getGenres", kid["username"], pw, f="json"))
    assert _json(_call(phone, "startScan", kid["username"], pw, f="json"))["error"]["code"] == 50
    me = _ok(_call(phone, "getUser", kid["username"], pw, f="json"))["user"]
    assert me["adminRole"] is False and me["streamRole"] is True
    from backend import signin_hours

    monkeypatch.setattr(signin_hours, "account_allowed", lambda user, *a, **k: False)
    for method in ("getUser", "getPlayQueue", "getBookmarks", "getScanStatus"):
        assert _json(_call(phone, method, kid["username"], pw, f="json"))["error"]["code"] == 40, method
    guest, guest_h = _person(client, role="guest")
    assert client.post("/api/music/own/passwords", json={"name": "P"}, headers=guest_h).status_code == 403


def test_what_one_person_keeps_is_never_anothers(sam, client):
    user, _h, call, _xml, _pw = sam
    song = _song_ids(call)["Low tide"]
    _ok(call("setRating", id=song, rating="5"))
    _ok(call("savePlayQueue", id=song))
    _ok(call("createBookmark", id=song, position="9"))
    alex, alex_h = _person(client)
    pw = _password(client, alex_h)

    def other(method, **args):
        return _ok(_call(_phone(), method, alex["username"], pw, f="json", **args))

    assert "userRating" not in other("getSong", id=song)["song"]
    assert "playQueue" not in other("getPlayQueue")
    assert other("getBookmarks")["bookmarks"]["bookmark"] == []
    assert _json(_call(_phone(), "deleteBookmark", alex["username"], pw, f="json", id=song))["error"]["code"] == 70


# --- the library file -----------------------------------------------------------------------------


def test_an_older_library_file_gains_the_new_tables_and_keeps_its_own(tmp_path, monkeypatch):
    path = tmp_path / "music_library.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE stars (user TEXT NOT NULL, item TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (user, item))"
    )
    conn.execute("INSERT INTO stars VALUES ('u1', 'tr-a', 1.0)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(ml, "DB_FILE", str(path))
    assert ml.stars("u1") == {"tr-a": 1.0}
    with ml.db() as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        version = c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
    assert {"ratings", "play_queue", "bookmarks", "stars", "songs"} <= tables and version == "4"


def test_answers_have_no_control_characters_from_a_players_name(sam):
    _user, _h, call, xml, _pw = sam
    song = _song_ids(call)["Low tide"]
    _ok(call("savePlayQueue", id=song, c="Bad\x01Name"))
    assert _ok(call("getPlayQueue"))["playQueue"]["changedBy"] == "BadName"
    assert xml("getPlayQueue").find("s:playQueue", NS).get("changedBy") == "BadName"
    assert json.loads(call("getPlayQueue").content)
