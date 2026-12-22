"""music-7: shared household playlists and now playing on one's own players.

Covered: a playlist is not shared until its owner shares it (a player's updatePlaylist public=true, or My
account › Music); others then see it read only (readonly, refused changes, never deleted by them) with
only the songs their own rights let them hear: its count, length, cover and entries leave out a song of
a folder they can't open, a kid's hidden explicit song and the owner's own Music folder, and a playlist
they hear nothing of is not shown at all, nor one of an account that is no longer active. Only the owner
shares; an administrator can stop a share and sees names and owners only; the security log records it;
an older library file gains the column with every playlist unshared. getNowPlaying tells a person what
their own players play (each phone password or key by name), from scrobble submission=false or a
player's stream; another person, an administrator included, never sees it; it ends with the song,
drops removed players and songs no longer heard, and goes when the server is turned off."""

from __future__ import annotations

import logging
import sqlite3

from backend.services import music_library, music_now, music_phones, share_access
from backend.services import subsonic_view as sv
from backend.users_db import query_security_audit_logs
from backend.users_db import update_user_profile as update_user
from tests.test_mkts_music_server import (  # noqa: F401  (music: the fixture, by name)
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
from tests.test_mus6_keys_folders import _by_key, _code, _key, _own, docs  # noqa: F401  (docs: the fixture)


def _caller(user, pw):
    phone = _phone()

    def call(method, **args):
        return _call(phone, method, user["username"], pw, f="json", **args)

    return call


def _ids(call):
    return {s["title"]: s for s in _ok(call("search3", query=""))["searchResult3"]["song"]}


def _lists(call):
    return {p["name"]: p for p in _ok(call("getPlaylists"))["playlists"]["playlist"]}


def _share(client, h, playlist_id, shared=True):
    return client.put(f"/api/music/own/playlists/{playlist_id}", json={"shared": shared}, headers=h)


# --- shared household playlists -------------------------------------------------------------------


def test_a_playlist_is_shared_only_by_its_owner_and_others_only_read_it(client, auth_headers, music, caplog):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    sam_call, alex_call = _caller(sam, _password(client, sam_h)), _caller(alex, _password(client, alex_h))
    songs = _ids(sam_call)
    made = _ok(sam_call("createPlaylist", name="Road trip", songId=[s["id"] for s in songs.values()]))["playlist"]
    assert made["public"] is False and "readonly" not in made
    # off until the owner shares it: nobody else sees it
    assert _lists(alex_call) == {}
    assert _code(alex_call("getPlaylist", id=made["id"])) == 70
    assert client.get("/api/music/own", headers=sam_h).json()["playlists"] == [
        {"id": made["id"], "name": "Road trip", "songs": 3, "shared": False}
    ]
    caplog.set_level(logging.DEBUG)
    assert _ok(sam_call("updatePlaylist", playlistId=made["id"], public="true"))
    assert _lists(sam_call)["Road trip"]["public"] is True
    seen = _lists(alex_call)["Road trip"]
    assert seen["owner"] == sam["username"] and seen["readonly"] is True and seen["songCount"] == 3
    got = _ok(alex_call("getPlaylist", id=made["id"]))["playlist"]
    assert sorted(e["title"] for e in got["entry"]) == sorted(songs) and got["public"] is True
    # read only for everyone else
    first = next(iter(songs.values()))["id"]
    assert _code(alex_call("updatePlaylist", playlistId=made["id"], songIdToAdd=first)) == 50
    assert _code(alex_call("updatePlaylist", playlistId=made["id"], public="false")) == 50
    assert _code(alex_call("createPlaylist", playlistId=made["id"], songId=first)) == 50
    assert _code(alex_call("deletePlaylist", id=made["id"])) == 50
    assert _code(alex_call("deletePlaylist", id="pl-nothere")) == 70
    assert _code(alex_call("getPlaylists", username=sam["username"])) == 50
    assert _ok(sam_call("getPlaylist", id=made["id"]))["playlist"]["songCount"] == 3
    # each person's stars stay their own in the entries
    assert _ok(alex_call("star", id=first))
    starred = [e for e in _ok(alex_call("getPlaylist", id=made["id"]))["playlist"]["entry"] if "starred" in e]
    assert [e["id"] for e in starred] == [first]
    assert all("starred" not in e for e in _ok(sam_call("getPlaylist", id=made["id"]))["playlist"]["entry"])
    # My account: the owner stops sharing it; another person can't touch it there
    assert _share(client, alex_h, made["id"], False).status_code == 404
    assert _share(client, alex_h, made["id"], True).status_code == 404
    r = _share(client, sam_h, made["id"], False)
    assert r.status_code == 200 and r.json()["playlists"][0]["shared"] is False
    assert _lists(alex_call) == {}
    r = _share(client, sam_h, made["id"], True)
    assert r.status_code == 200 and r.json()["playlists"][0]["shared"] is True
    assert "Road trip" in _lists(alex_call)
    assert _share(client, sam_h, "pl-nothere", True).status_code == 404
    events = [
        (line.get("event_type"), str(line.get("details")))
        for line in query_security_audit_logs(limit=100)
        if str(line.get("event_type", "")).startswith("music.playlist.")
    ]
    assert ("music.playlist.unshared", "{'playlist': 'Road trip'}") in events
    assert ("music.playlist.shared", "{'playlist': 'Road trip'}") in events
    # the owner deletes it: gone for everyone
    assert _ok(sam_call("deletePlaylist", id=made["id"]))
    assert _lists(alex_call) == {}


def test_others_see_only_the_songs_their_own_rights_let_them_hear(client, auth_headers, docs):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    mine = docs.parent / "homes" / sam["username"] / "Music"
    _mp3(mine / "Demo.mp3", "My demo", "Sam", "Demos", 2026, "Pop", 1)
    assert _own(client, sam_h).status_code == 200
    music_library.sync_roots([str(mine)])
    sam_call = _caller(sam, _password(client, sam_h))
    songs = _ids(sam_call)
    assert sorted(songs) == ["High tide", "Last stop", "Low tide", "My demo"]
    pl = _ok(sam_call("createPlaylist", name="Everything", songId=[s["id"] for s in songs.values()]))["playlist"]
    only_mine = _ok(sam_call("createPlaylist", name="Just mine", songId=songs["My demo"]["id"]))["playlist"]
    for p in (pl, only_mine):
        assert _ok(sam_call("updatePlaylist", playlistId=p["id"], public="true"))
    assert _lists(sam_call)["Everything"]["songCount"] == 4

    # an adult with the Music share: the three shared songs, never the owner's own Music folder's
    jo, jo_h = _person(client)
    jo_call = _caller(jo, _password(client, jo_h))
    lists = _lists(jo_call)
    assert list(lists) == ["Everything"]  # "Just mine" holds nothing Jo hears: not shown at all
    assert lists["Everything"]["songCount"] == 3
    entries = _ok(jo_call("getPlaylist", id=pl["id"]))["playlist"]["entry"]
    assert "My demo" not in str(entries) and len(entries) == 3
    assert _code(jo_call("getPlaylist", id=only_mine["id"])) == 70
    assert _code(jo_call("updatePlaylist", playlistId=only_mine["id"], public="false")) == 70
    # an administrator's player too
    boss, boss_h = _person(client, role="admin")
    boss_call = _caller(boss, _password(client, boss_h))
    assert list(_lists(boss_call)) == ["Everything"] and _lists(boss_call)["Everything"]["songCount"] == 3

    # a kid with Hide explicit: the explicit song is left out of the count, length, cover and entries
    kid, kid_h = _person(client, role="kid")
    kid_call = _caller(kid, _password(client, kid_h))
    with music_library.db(write=True) as conn:
        conn.execute("UPDATE songs SET explicit = 'explicit' WHERE title IN ('Low tide', 'High tide')")
    sv.forget()
    assert client.put(f"/api/music/own/kids/{kid['id']}", json={"hide_explicit": True}, headers=auth_headers)
    seen = _lists(kid_call)["Everything"]
    assert seen["songCount"] == 1 and seen["duration"] == int(songs["Last stop"]["duration"])
    assert seen.get("coverArt", "") in ("", songs["Last stop"].get("coverArt", ""))
    entries = _ok(kid_call("getPlaylist", id=pl["id"]))["playlist"]["entry"]
    assert [e["title"] for e in entries] == ["Last stop"]

    # no rights to the Music share: the playlist is not there for them
    share_access.grant(jo["username"], {"Music": "none"})
    sv._CACHE.clear()
    assert _lists(jo_call) == {}
    assert _code(jo_call("getPlaylist", id=pl["id"])) == 70
    # the owner still hears all of it, and changing it keeps the songs others can't hear
    assert _ok(sam_call("updatePlaylist", playlistId=pl["id"], name="All of it"))
    assert _lists(sam_call)["All of it"]["songCount"] == 4


def test_an_administrator_stops_a_share_and_sees_names_and_owners_only(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    sam_call = _caller(sam, _password(client, sam_h))
    songs = _ids(sam_call)
    shared = _ok(sam_call("createPlaylist", name="Party", songId=[s["id"] for s in songs.values()]))["playlist"]
    private = _ok(sam_call("createPlaylist", name="Quiet", songId=songs["Low tide"]["id"]))["playlist"]
    assert _share(client, sam_h, shared["id"]).status_code == 200
    state = client.get("/api/music/own", headers=auth_headers).json()
    assert state["shared_playlists"] == [
        {
            "id": shared["id"],
            "name": "Party",
            "owner": sam["username"],
            "changed": state["shared_playlists"][0]["changed"],
        }
    ]
    assert (
        "shared_playlists" not in client.get("/api/music/own", headers=sam_h).json()
        or not (client.get("/api/music/own", headers=sam_h).json()["shared_playlists"])
    )
    # an administrator can't share another person's playlist, nor see their own ones
    assert _share(client, auth_headers, private["id"], False).status_code == 404
    assert _share(client, auth_headers, shared["id"], True).status_code == 403
    r = _share(client, auth_headers, shared["id"], False)
    assert r.status_code == 200 and r.json()["shared_playlists"] == []
    assert music_library.playlist(shared["id"])["public"] is False
    assert _lists(sam_call)["Party"]["songCount"] == 3  # the owner keeps it, unshared
    line = next(x for x in query_security_audit_logs(limit=100) if x.get("event_type") == "music.playlist.unshared")
    assert sam["username"] in str(line.get("details")) and "Party" in str(line.get("details"))
    # guests and helpers share nothing
    _guest, guest_h = _person(client, role="guest")
    assert _share(client, guest_h, shared["id"]).status_code == 403


def test_a_disabled_owners_playlist_is_no_ones_and_xml_marks_it_read_only(client, auth_headers, music):
    _on(client, auth_headers)
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    sam_call = _caller(sam, _password(client, sam_h))
    alex_pw = _password(client, alex_h)
    songs = _ids(sam_call)
    pl = _ok(sam_call("createPlaylist", name="Morning", songId=songs["High tide"]["id"]))["playlist"]
    assert _ok(sam_call("updatePlaylist", playlistId=pl["id"], public="true", name="Mornings"))
    xml = _call(_phone(), "getPlaylists", alex["username"], alex_pw)
    assert xml.status_code == 200 and b'readonly="true"' in xml.content and b'public="true"' in xml.content
    update_user(sam["id"], status="disabled")
    assert _lists(_caller(alex, alex_pw)) == {}
    assert music_phones.owners({sam["id"], "nobody"}) == {}
    assert client.get("/api/music/own", headers=auth_headers).json()["shared_playlists"] == []


def test_an_older_library_file_gains_sharing_with_every_playlist_unshared(tmp_path, monkeypatch):
    path = tmp_path / "music_library.db"
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE playlists (id TEXT PRIMARY KEY, user TEXT NOT NULL, name TEXT NOT NULL,
           comment TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL)"""
    )
    conn.execute("INSERT INTO playlists VALUES ('pl-old', 'u1', 'Old', '', 1.0, 2.0)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(music_library, "DB_FILE", str(path))
    assert [(p["id"], p["public"]) for p in music_library.playlists("u1")] == [("pl-old", False)]
    assert music_library.shared_playlists() == []
    assert music_library.set_public("pl-old", True, "someone-else") is False
    assert music_library.set_public("pl-old", True, "u1") is True
    assert [p["id"] for p in music_library.shared_playlists()] == ["pl-old"]
    assert music_library.shared_playlists(but="u1") == []
    assert music_library.playlists("u1")[0]["changed"] == 2.0  # sharing is not a change of its songs
    assert music_library.set_public("pl-old", False) is True and music_library.playlist("nothere") is None


# --- now playing on one's own players -------------------------------------------------------------


def test_now_playing_shows_only_ones_own_players_by_name(client, auth_headers, music, caplog):
    _on(client, auth_headers)
    caplog.set_level(logging.DEBUG)
    sam, sam_h = _person(client)
    sam_pw = _password(client, sam_h, "Kitchen phone")
    key = _key(client, sam_h, "Tablet")["key"]
    sam_call = _caller(sam, sam_pw)
    songs = _ids(sam_call)
    assert _ok(sam_call("getNowPlaying"))["nowPlaying"] == {"entry": []}
    assert _ok(sam_call("scrobble", id=songs["Low tide"]["id"], submission="false"))
    assert "playCount" not in _ok(sam_call("getSong", id=songs["Low tide"]["id"]))["song"]  # not a play
    # a player that never says what it plays: its stream counts
    assert _by_key(_phone(), "stream", key, id=songs["Last stop"]["id"]).status_code == 200
    now = _ok(sam_call("getNowPlaying"))["nowPlaying"]["entry"]
    assert {(e["title"], e["playerName"], e["username"]) for e in now} == {
        ("Low tide", "Kitchen phone", sam["username"]),
        ("Last stop", "Tablet", sam["username"]),
    }
    assert {e["playerId"] for e in now} == {1, 2} and all(e["minutesAgo"] == 0 for e in now)
    by_key = _ok(_by_key(_phone(), "getNowPlaying", key))["nowPlaying"]["entry"]
    assert len(by_key) == 2
    # anyone else, an administrator too, sees none of it
    alex, alex_h = _person(client)
    boss, boss_h = _person(client, role="admin")
    for who, h in ((alex, alex_h), (boss, boss_h)):
        other = _caller(who, _password(client, h))
        assert _ok(other("scrobble", id=songs["High tide"]["id"], submission="false"))
        entries = _ok(other("getNowPlaying"))["nowPlaying"]["entry"]
        assert [(e["title"], e["username"]) for e in entries] == [("High tide", who["username"])]
    assert len(_ok(sam_call("getNowPlaying"))["nowPlaying"]["entry"]) == 2
    # once the phone says what it plays, its streams (the next song fetched early) don't count
    assert _ok(_by_key(_phone(), "scrobble", key, id=songs["High tide"]["id"], submission="false"))
    assert _call(_phone(), "stream", sam["username"], sam_pw, id=songs["High tide"]["id"]).status_code == 200
    assert _by_key(_phone(), "stream", key, id=songs["Low tide"]["id"]).status_code == 200
    titles = {e["playerName"]: e["title"] for e in _ok(sam_call("getNowPlaying"))["nowPlaying"]["entry"]}
    assert titles == {"Kitchen phone": "Low tide", "Tablet": "High tide"}
    # a removed key drops out; nothing of it is written to the log
    tablet = music_phones.keys(sam["id"])[0]["token_id"]
    assert client.delete(f"/api/music/own/keys/{tablet}", headers=sam_h).status_code == 200
    assert [e["playerName"] for e in _ok(sam_call("getNowPlaying"))["nowPlaying"]["entry"]] == ["Kitchen phone"]
    assert "Low tide" not in "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")
    # turning the server off forgets it all
    _on(client, auth_headers, on=False)
    _on(client, auth_headers)
    assert _ok(sam_call("getNowPlaying"))["nowPlaying"] == {"entry": []}


def test_now_playing_ends_with_the_song_and_leaves_out_songs_no_longer_heard(client, auth_headers, music):
    _on(client, auth_headers)
    kid, kid_h = _person(client, role="kid")
    kid_call = _caller(kid, _password(client, kid_h))
    songs = _ids(kid_call)
    low = songs["Low tide"]
    assert _ok(kid_call("scrobble", id=["tr-nothere", low["id"], "tr-gone"], submission="false"))
    assert [e["title"] for e in _ok(kid_call("getNowPlaying"))["nowPlaying"]["entry"]] == ["Low tide"]
    with music_library.db(write=True) as conn:
        conn.execute("UPDATE songs SET explicit = 'explicit' WHERE title = 'Low tide'")
    sv.forget()
    client.put(f"/api/music/own/kids/{kid['id']}", json={"hide_explicit": True}, headers=auth_headers)
    assert _ok(kid_call("getNowPlaying"))["nowPlaying"] == {"entry": []}
    assert _ok(kid_call("scrobble", id=low["id"], submission="false"))  # can't be heard: not noted
    assert len(music_now.of(str(kid["id"]))) == 1  # the earlier entry only, still left out above
    # an entry ends once its song would have ended, plus a little
    later = music_now.of(str(kid["id"]))[0]["at"] + float(low["duration"]) + music_now.GRACE_S + 1
    assert music_now.of(str(kid["id"]), now=later) == []
    assert _json(kid_call("getNowPlaying"))["status"] == "ok"


def test_the_now_playing_store_is_bounded_and_keeps_nothing_empty():
    assert music_now.playing("", "p", "tr-a", 10) is False
    assert music_now.playing("u", "", "tr-a", 10) is False
    for n in range(music_now.MAX_PLAYERS + 5):
        assert music_now.playing("u", f"p{n}", "tr-a", 10, now=1000.0 + n)
    kept = music_now.of("u", now=1100.0)
    assert len(kept) == music_now.MAX_PLAYERS and kept[0]["player"] == f"p{music_now.MAX_PLAYERS + 4}"
    # a stale entry goes at the next note; a song's length counts at most LONGEST_S
    music_now.playing("v", "old", "tr-a", 10**9, now=0.0)
    assert music_now.of("v", now=music_now.LONGEST_S + music_now.GRACE_S + 1) == []
    music_now.playing("v", "new", "tr-b", 10, now=music_now.LONGEST_S + music_now.GRACE_S + 1)
    assert set(music_now._NOW["v"]) == {"new"}
    music_now._SAYING.update(f"x{n}" for n in range(music_now.MAX_SAYING))
    assert music_now.playing("w", "said", "tr-a", 10)
    saying = set(music_now._SAYING)
    assert saying == {"said"}
    assert music_now.playing("w", "said", "tr-b", 10, said=False) is False
    music_now.forget()
    assert music_now.of("u") == [] and not music_now._SAYING
