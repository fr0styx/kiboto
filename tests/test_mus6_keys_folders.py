"""music-6: music keys (OpenSubsonic apiKeyAuthentication), folders administrators add, and each
person's own Music folder.

Covered: a key per phone made, listed (never the key) and removed; the key alone signs a player in,
tokenInfo names its person; a key beside u/p/t/s is error 43, a wrong one error 44 and a wrong try;
a key never opens the API or works as a password, a password never works as a key; a new account
password and Lost phone take keys too; the extension is advertised. An administrator adds a shared
folder or a folder inside one (never a link, a private folder, the system's folders, Kiboto's data, a
folder missing or one overlapping the library) and removes it, its songs leaving the library; folder
rights decide who hears it. A person's own Music folder is off until they turn it on, needs a folder
named Music, and is heard only by them (never an administrator, in lists, streams or covers); an album
of it is never grouped with songs from elsewhere; turning it off takes its songs out."""

from __future__ import annotations

import logging
import os

import pytest

from backend import places, rate_limit
from backend.api import subsonic
from backend.services import music_folders, music_library, music_phones, share_access
from backend.services import subsonic_view as sv
from backend.users_db import query_security_audit_logs, update_user_password
from backend.users_db import update_user_profile as update_user
from tests.test_mkts_music_server import (  # noqa: F401  (music: the fixture, by name)
    SONGS,
    _call,
    _json,
    _mp3,
    _ok,
    _on,
    _password,
    _person,
    _phone,
    _scan_now,
    music,
)


def _key(client, h, name="Pixel"):
    r = client.post("/api/music/own/keys", json={"name": name}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _by_key(phone, method, key, **args):
    return phone.get(f"/rest/{method}", params={"apiKey": key, "v": "1.16.1", "c": "test", "f": "json", **args})


def _code(r):
    return _json(r)["error"]["code"]


# --- music keys -----------------------------------------------------------------------------------


def test_a_key_alone_signs_a_player_in_and_is_shown_once(client, auth_headers, music, caplog):
    sam, sam_h = _person(client)
    assert client.post("/api/music/own/keys", json={"name": "Pixel"}, headers=sam_h).status_code == 409  # off
    _on(client, auth_headers)
    caplog.set_level(logging.DEBUG)
    made = _key(client, sam_h)
    key = made["key"]
    assert key.startswith("kbm_") and len(key) == 47 and made["item"]["masked_token"] != key
    state = client.get("/api/music/own", headers=sam_h).json()
    assert [k["name"] for k in state["keys"]] == ["Pixel"] and key not in str(state)
    assert state["passwords"] == []  # a key is no phone password
    phone = _phone()
    assert _ok(_by_key(phone, "ping", key))["status"] == "ok"
    assert _ok(_by_key(phone, "tokenInfo", key))["tokenInfo"] == {"username": sam["username"]}
    songs = _ok(_by_key(phone, "search3", key, query=""))["searchResult3"]["song"]
    assert len(songs) == 3
    me = _ok(_by_key(phone, "getUser", key))["user"]
    assert me["username"] == sam["username"]
    # the key is never written anywhere: not the log, not the security log
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")  # httpx: the test's own client
    assert key not in ours
    lines = query_security_audit_logs(limit=200)
    assert all(key not in str(line) for line in lines)
    assert any(
        line.get("event_type") == "api_token.created" and music_phones.KEY_SCOPE in str(line.get("details"))
        for line in lines
    )


def test_keys_follow_the_extension_rules_and_open_nothing_else(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    key = _key(client, sam_h)["key"]
    pw = _password(client, sam_h)
    phone = _phone()
    # a user name or a password beside the key: two ways at once
    assert _code(_by_key(phone, "ping", key, u=sam["username"])) == subsonic.TWO_WAYS
    assert _code(_by_key(phone, "ping", key, p=pw)) == 43
    # a wrong key, a phone password given as a key, a key given as a password
    assert _code(_by_key(phone, "ping", key[:-1] + ("A" if key[-1] != "A" else "B"))) == subsonic.WRONG_KEY
    assert _code(_by_key(phone, "ping", pw)) == 44
    assert _code(_call(phone, "ping", sam["username"], key, f="json")) == 40
    # tokenInfo after a password sign-in: not this way
    assert _code(_call(phone, "tokenInfo", sam["username"], pw, f="json")) == subsonic.NOT_THIS_WAY
    # never the API's bearer token
    assert client.get("/api/music/own", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    ext = _ok(phone.get("/rest/getOpenSubsonicExtensions", params={"f": "json"}))["openSubsonicExtensions"]
    assert {"name": "apiKeyAuthentication", "versions": [1]} in ext


def test_wrong_keys_count_as_wrong_tries(client, auth_headers, music):
    _on(client, auth_headers)
    _sam, sam_h = _person(client)
    key = _key(client, sam_h)["key"]
    phone = _phone()
    rate_limit.reset()
    for _ in range(subsonic.FAILS):
        assert _code(_by_key(phone, "ping", "kbm_" + "x" * 43)) == 44
    r = _by_key(phone, "ping", key)
    assert r.status_code == 429 and r.json()["subsonic-response"]["error"]["code"] == 40


def test_removed_keys_and_new_passwords_and_lost_phones_stop_keys(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    phone = _phone()
    first = _key(client, sam_h, "Old")
    assert client.delete(f"/api/music/own/keys/{first['item']['token_id']}", headers=sam_h).status_code == 200
    assert client.delete(f"/api/music/own/keys/{first['item']['token_id']}", headers=sam_h).status_code == 404
    assert _code(_by_key(phone, "ping", first["key"])) == 44
    second = _key(client, sam_h, "New")["key"]
    assert _ok(_by_key(phone, "ping", second))
    update_user_password(sam["id"], "AnotherPass456!")
    assert _code(_by_key(phone, "ping", second)) == 44 and music_phones.keys(sam["id"]) == []
    music_phones.make_key(sam["id"], "Again")
    from backend.services import lost_device

    assert lost_device._remove_phones(sam, ("", "admin")) == ["Again"]
    assert music_phones.keys(sam["id"]) == []


def test_guests_and_helpers_get_no_key_and_a_full_list_says_so(client, auth_headers, music, monkeypatch):
    _on(client, auth_headers)
    _g, guest_h = _person(client, role="guest")
    assert client.post("/api/music/own/keys", json={"name": "x"}, headers=guest_h).status_code == 403
    _sam, sam_h = _person(client)
    assert client.post("/api/music/own/keys", json={"name": "  "}, headers=sam_h).status_code == 422

    def full(*_a, **_k):
        raise ValueError("full")

    monkeypatch.setattr(music_phones, "make_key", full)
    r = client.post("/api/music/own/keys", json={"name": "x"}, headers=sam_h)
    assert r.status_code == 409 and "music keys" in r.json()["detail"]


def test_a_kid_outside_their_hours_is_refused_with_a_key(client, auth_headers, music, monkeypatch):
    _on(client, auth_headers)
    _kid, kid_h = _person(client, role="kid")
    key = _key(client, kid_h)["key"]
    from backend import signin_hours

    monkeypatch.setattr(signin_hours, "network_open", lambda user: False)
    assert _code(_by_key(_phone(), "ping", key)) == 44


# --- folders administrators add -------------------------------------------------------------------


@pytest.fixture
def docs(music, monkeypatch):
    """The Docs shared folder (beside Music) with a Concerts folder of one song, and an appdata share."""
    docs = music.parent / "Docs"
    _mp3(docs / "Concerts" / "Live 1.mp3", "Encore", "Jo Band", "Live", 2020, "Rock", 1)
    appdata = (music.parent / "appdata").resolve()
    appdata.mkdir()
    shares = [
        {"name": "Music", "path": str(music), "samba": None},
        {"name": "Docs", "path": str(docs), "samba": None},
        {"name": "appdata", "path": str(appdata), "samba": None},
    ]
    monkeypatch.setattr(share_access, "known_shares", lambda: [dict(s) for s in shares])
    monkeypatch.setattr(places, "homes_root", lambda: str(music.parent / "homes"))
    return docs


def _add(client, h, path, action="add"):
    return client.post("/api/music/own/folders", json={"action": action, "path": str(path)}, headers=h)


def test_an_administrator_adds_a_folder_inside_a_share_and_rights_decide(client, auth_headers, docs):
    _on(client, auth_headers)
    sam, sam_h = _person(client)  # Music only
    jo, jo_h = _person(client)
    share_access.grant(jo["username"], {"Music": "read", "Docs": "read"})
    assert _add(client, sam_h, docs / "Concerts").status_code == 403  # administrators only
    r = _add(client, auth_headers, docs / "Concerts")
    assert r.status_code == 200, r.text
    folders = {f["path"]: f for f in r.json()["library_folders"]}
    assert folders[str(docs / "Concerts")]["kind"] == "added" and folders[str(docs.parent / "Music")]["kind"] == "named"
    assert folders[str(docs / "Concerts")]["place"] == ["Docs", "Concerts"]
    assert folders[str(docs.parent / "Music")]["place"] == ["Music"]
    assert music_folders.place(str(docs.parent.parent / "Elsewhere")) == ["Elsewhere"]  # outside every share
    assert music_folders.added() == [str(docs / "Concerts")]
    music_library.sync_roots([str(docs / "Concerts")])
    state = client.get("/api/music/own", headers=auth_headers).json()
    assert {f["name"]: f["songs"] for f in state["library_folders"]} == {"Music": 3, "Concerts": 1}
    phone = _phone()
    jo_pw, sam_pw = _password(client, jo_h), _password(client, sam_h)
    titles = {
        s["title"]
        for s in _ok(_call(phone, "search3", jo["username"], jo_pw, f="json", query=""))["searchResult3"]["song"]
    }
    assert "Encore" in titles and len(titles) == 4
    names = [
        f["name"]
        for f in _ok(_call(phone, "getMusicFolders", jo["username"], jo_pw, f="json"))["musicFolders"]["musicFolder"]
    ]
    assert names == ["Music", "Concerts"]
    sams = _ok(_call(phone, "search3", sam["username"], sam_pw, f="json", query="Encore"))["searchResult3"]
    assert sams.get("song", []) == []
    # removing it takes its songs out
    assert _add(client, auth_headers, docs / "Concerts", "remove").status_code == 200
    assert _add(client, auth_headers, docs / "Concerts", "remove").status_code == 404
    music_library.sync_roots()
    sv._CACHE.clear()
    titles = {
        s["title"]
        for s in _ok(_call(phone, "search3", jo["username"], jo_pw, f="json", query=""))["searchResult3"]["song"]
    }
    assert "Encore" not in titles and len(titles) == 3


def test_what_can_not_be_added(client, auth_headers, docs, tmp_path):
    _on(client, auth_headers)
    homes = docs.parent / "homes" / "admin"
    homes.mkdir(parents=True)
    os.symlink(docs / "Concerts", docs / "Link")
    outside = tmp_path / "outside"
    outside.mkdir()

    def refused(path, words, code=""):
        r = _add(client, auth_headers, path)
        assert r.status_code == 422, r.text
        assert words in r.json()["detail"], r.json()
        assert not code or r.json()["error"] == code
        return r.json()

    refused(docs / "Link", "link", "music_folder_link")
    refused(homes, "Private folders", "music_folder_private")
    refused(docs.parent / "appdata", "Choose a shared folder")
    refused(outside, "Choose a shared folder")
    refused("relative/path", "Choose a shared folder")
    refused(docs / "Missing", "not there")
    body = refused(docs.parent / "Music" / "Ana Moss", "in the library already, in Music", "music_folder_inside")
    assert body["params"] == {"name": "Music"}
    assert _add(client, auth_headers, docs / "Concerts").status_code == 200
    refused(docs / "Concerts", "in the library already")
    refused(docs, "Concerts is inside this folder")


def test_added_folders_have_a_limit_and_kibotos_data_is_refused(docs, monkeypatch):
    from backend import fsutil

    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [str(docs / "Concerts")])
    with pytest.raises(music_folders.Refused, match="encrypted"):
        music_folders.checked(str(docs / "Concerts"))
    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [])
    monkeypatch.setattr(music_folders, "MAX_ADDED", 0)
    with pytest.raises(ValueError, match="At most 0"):
        music_folders.add(str(docs / "Concerts"))


# --- each person's own Music folder ---------------------------------------------------------------


def _own(client, h, on=True):
    return client.put("/api/music/own/home", json={"on": on}, headers=h)


def test_ones_own_music_is_off_until_turned_on_and_heard_only_by_them(client, auth_headers, docs):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    jo, jo_h = _person(client)
    assert client.get("/api/music/own", headers=sam_h).json()["home"] == {"on": False, "folder": "", "songs": 0}
    r = _own(client, sam_h)
    assert r.status_code == 409 and "named Music" in r.json()["detail"]
    mine = docs.parent / "homes" / sam["username"] / "music"  # any case
    _mp3(mine / "Demo.mp3", "My demo", "Sam", "Demos", 2026, "Pop", 1)
    r = _own(client, sam_h)
    assert r.status_code == 200, r.text
    assert music_folders.home_folder(sam["id"]) == "music"
    music_library.sync_roots([str(mine)])
    assert client.get("/api/music/own", headers=sam_h).json()["home"] == {"on": True, "folder": "music", "songs": 1}
    admin_state = client.get("/api/music/own", headers=auth_headers).json()
    assert str(mine) not in str(admin_state["library_folders"])  # not listed for administrators either
    phone = _phone()
    sam_pw, jo_pw = _password(client, sam_h), _password(client, jo_h)
    found = _ok(_call(phone, "search3", sam["username"], sam_pw, f="json", query="demo"))["searchResult3"]["song"]
    assert [s["title"] for s in found] == ["My demo"]
    demo = found[0]
    folders = _ok(_call(phone, "getMusicFolders", sam["username"], sam_pw, f="json"))["musicFolders"]["musicFolder"]
    assert music_folders.MY_MUSIC in [f["name"] for f in folders]
    # anyone else, an administrator's player too: not in search, lists, streams, covers or stars
    boss, boss_h = _person(client, role="admin")
    boss_pw = _password(client, boss_h)
    for user, pw in ((jo["username"], jo_pw), (boss["username"], boss_pw)):
        assert _ok(_call(phone, "search3", user, pw, f="json", query="demo"))["searchResult3"].get("song", []) == []
        albums = _ok(_call(phone, "getAlbumList2", user, pw, f="json", type="alphabeticalByName"))["albumList2"]
        assert "Demos" not in str(albums)
        assert _code(_call(phone, "stream", user, pw, f="json", id=demo["id"])) == 70
        cover = _call(phone, "getCoverArt", user, pw, f="json", id=demo["albumId"])
        assert cover.status_code == 404 and cover.json()["subsonic-response"]["error"]["code"] == 70
        _call(phone, "star", user, pw, f="json", id=demo["id"])
        assert _ok(_call(phone, "getStarred2", user, pw, f="json"))["starred2"].get("song", []) == []
        names = [
            f["name"] for f in _ok(_call(phone, "getMusicFolders", user, pw, f="json"))["musicFolders"]["musicFolder"]
        ]
        assert music_folders.MY_MUSIC not in names
    assert _call(phone, "stream", sam["username"], sam_pw, id=demo["id"]).status_code == 200
    # off: its songs leave the library
    assert _own(client, sam_h, on=False).status_code == 200
    music_library.sync_roots()
    sv._CACHE.clear()
    assert (
        _ok(_call(phone, "search3", sam["username"], sam_pw, f="json", query="demo"))["searchResult3"].get("song", [])
        == []
    )


def test_guests_and_helpers_have_no_own_music_and_people_who_leave_drop_out(client, auth_headers, docs):
    _guest, guest_h = _person(client, role="guest")
    assert _own(client, guest_h).status_code == 403
    helper, _helper_h = _person(client)
    sam, _sam_h = _person(client)
    (docs.parent / "homes" / sam["username"] / "Music").mkdir(parents=True)
    music_folders.set_home(sam["id"], "Music")
    music_folders.set_home(helper["id"], "Music")  # turned on while an adult, then made a helper
    update_user(helper["id"], role_id="helper")
    music_folders.set_home("no-such-account", "Music")
    assert [uid for _n, _p, uid in music_folders.homes()] == [sam["id"]]
    assert music_folders.private() == {str(docs.parent / "homes" / sam["username"] / "Music"): sam["id"]}


def test_heard_by_shuts_other_peoples_private_folders(docs):
    homes = str(docs.parent / "homes")
    sam = {"user_id": "u-sam", "username": "Sam"}
    ok = music_folders.heard_by(sam)
    assert ok(f"{homes}/sam/Music/a.mp3") and not ok(f"{homes}/jo/Music/a.mp3")
    assert ok(str(docs / "Concerts" / "Live 1.mp3"))


def test_an_own_album_is_never_grouped_with_songs_from_elsewhere():
    base = {
        "title": "t",
        "artist": "A",
        "album": "Same",
        "album_artist": "A",
        "album_artist_tag": "A",
        "album_artists": "",
        "compilation": 0,
        "mb_album": "1234",
        "folder_id": 1,
        "tags_v": 2,
    }
    rows = [
        {**base, "id": "tr-1", "path": "/mnt/user/Music/Same/1.mp3", "root": "/mnt/user/Music"},
        {**base, "id": "tr-2", "path": "/mnt/user/homes/sam/Music/Same/1.mp3", "root": "/mnt/user/homes/sam/Music"},
    ]
    assert len(music_library.group_albums(rows)) == 1
    assert len(music_library.group_albums(rows, ["/mnt/user/homes/sam/Music"])) == 2


def test_folders_changed_brings_the_library_and_watch_in_line(client, auth_headers, docs, monkeypatch):
    from backend.services import music_watch

    started = []
    monkeypatch.setattr(music_watch.WATCH, "start", lambda roots, kept: started.append(roots))
    music_folders.add(str(docs / "Concerts"))
    music_watch.folders_changed([str(docs / "Concerts")])
    assert music_library.root_counts() == {str(docs / "Concerts"): 1}
    assert [p for _n, p in started[-1]] == [str(docs.parent / "Music"), str(docs / "Concerts")]
    _scan_now(music_library)
    assert music_library.root_counts()[str(docs.parent / "Music")] == len(SONGS)
    assert music_library.sync_roots(wait=0)["busy"] is False


def test_a_busy_scan_makes_sync_wait_then_give_up(monkeypatch):
    lock = music_library._SCAN
    assert lock.acquire(blocking=False)
    try:
        assert music_library.sync_roots(wait=0.01)["busy"] is True
    finally:
        lock.release()


def test_readable_never_opens_someone_elses_own_music_whatever_their_rights(docs, monkeypatch):
    """Even rights that open everything (an administrator's) never open another person's own Music
    folder, wherever their private folder is."""
    from backend.services import calendar_files

    monkeypatch.setattr(calendar_files, "readable_by", lambda principal: lambda path: True)
    monkeypatch.setattr(music_folders, "homes", lambda: [(music_folders.MY_MUSIC, "/srv/sam-music", "u-sam")])
    homes = str(docs.parent / "homes")
    jo = {"user_id": "u-jo", "username": "jo", "role_id": "admin", "role_scopes": ["*"]}
    sam = {"user_id": "u-sam", "username": "sam", "role_id": "share_user", "role_scopes": []}
    assert not music_phones.readable(jo)("/srv/sam-music/a.mp3")
    assert not music_phones.readable(jo)(f"{homes}/sam/Music/a.mp3")
    assert music_phones.readable(jo)(str(docs / "Concerts" / "Live 1.mp3"))
    assert music_phones.readable(sam)("/srv/sam-music/a.mp3")
