"""The richer Videos home (P1): sections guessed from paths, TV shows with seasons and Next up,
"Recently added" by the first time Kiboto saw a file, marks and lists kept by path, the Library
view, a detail page and a search by title, show and spoken words. Every test uses a made-up index
of a made-up tree under tmp: no folder is listed and no video opened (the drive "sleeps")."""

import os
import sqlite3
import time
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.services import video_catalog, video_library, video_lists, video_names, video_sections, watch_progress
from backend.users_db import create_user


@pytest.fixture()
def tree(monkeypatch, tmp_path):
    """A data folder of its own, a fresh catalogue, and a 'drive' (a folder name) nothing may list."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setattr(video_catalog, "_cache", {"key": None, "entries": [], "by_path": {}})
    monkeypatch.setattr(watch_progress, "_ready", set())
    monkeypatch.setattr(video_library, "asleep", lambda p: True)  # every drive sleeps
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: pytest.fail("a video was opened"))
    return f"/mnt/vh-{uuid.uuid4().hex[:8]}"


def _index(tmp_path, rows, chunks=None):
    """A Kib index with the real columns: (path, size, mtime_s, indexed_at[, status]) rows and,
    for some paths, the text Kib read from them (chunks: path -> [text])."""
    db = tmp_path / f"index-{uuid.uuid4().hex[:6]}.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT UNIQUE, parent_dir TEXT,"
        " file_name TEXT, file_ext TEXT, modality TEXT, size_bytes INTEGER, mtime_ns INTEGER, indexed_at REAL,"
        " parse_status TEXT DEFAULT 'ok', visibility_tier TEXT DEFAULT 'public_share', owner_username TEXT DEFAULT '',"
        " share_name TEXT DEFAULT '', allowed_users_csv TEXT DEFAULT '*')"
    )
    conn.execute(
        "CREATE TABLE document_chunks (chunk_id INTEGER PRIMARY KEY, file_id INTEGER, chunk_index INTEGER, chunk_text TEXT)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE rag_chunks_fts USING fts5(file_name, heading_context, chunk_text, doc_metadata_json,"
        " content='document_chunks', content_rowid='chunk_id')"
    )
    for row in rows:
        path, size, mtime, read_at, *status = row
        ext = os.path.splitext(path)[1].lower()
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at, parse_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                path,
                os.path.dirname(path),
                os.path.basename(path),
                ext,
                "document" if ext == ".nfo" else "video",
                size,
                int(mtime * 1e9),
                read_at,
                status[0] if status else "ok",
            ),
        )
    for path, texts in (chunks or {}).items():
        fid = conn.execute("SELECT file_id FROM indexed_files WHERE canonical_path = ?", (path,)).fetchone()[0]
        for i, text in enumerate(texts):
            cid = conn.execute(
                "INSERT INTO document_chunks (file_id, chunk_index, chunk_text) VALUES (?, ?, ?)", (fid, i, text)
            ).lastrowid
            conn.execute(
                "INSERT INTO rag_chunks_fts (rowid, file_name, heading_context, chunk_text, doc_metadata_json)"
                " VALUES (?, ?, '', ?, '{}')",
                (cid, os.path.basename(path), text),
            )
    conn.commit()
    conn.close()
    return SimpleNamespace(db_path=str(db), _get_conn=lambda readonly=False: sqlite3.connect(db))


def _no_disk(root):
    real_scandir, real_listdir = os.scandir, os.listdir

    def guard(real):
        def call(path=".", *a, **k):
            if str(path).startswith(root):
                raise AssertionError("a folder was listed")
            return real(path, *a, **k)

        return call

    return patch.multiple(os, scandir=guard(real_scandir), listdir=guard(real_listdir))


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"password": password, "username": username})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _library_tree(root):
    t0 = 1_700_000_000
    return [
        (f"{root}/Films/Alien (1979)/Alien.1979.1080p.mkv", 10, t0, t0),
        (f"{root}/Films/Heat.mkv", 10, t0 + 5, t0 + 5),
        (f"{root}/TV/The Office (2005)/Season 1/The.Office.S01E01.mkv", 1, t0, t0),
        (f"{root}/TV/The Office (2005)/Season 1/The.Office.S01E02.mkv", 1, t0, t0),
        (f"{root}/TV/The Office (2005)/Season 2/The.Office.S02E01.The.Dundies.mkv", 1, t0, t0),
        (f"{root}/TV/The Office (2005)/Season 2/The.Office.S02E02.mkv", 1, t0, t0),
        (f"{root}/TV/The Office (2005)/Specials/The.Office.S00E01.mkv", 1, t0, t0),
        (f"{root}/Downloads/The.Office.S02E03.720p.mkv", 1, t0, t0),  # the same show elsewhere
        (f"{root}/Phone/DCIM/VID_20240512_101500.mp4", 1, t0, t0),
        (f"{root}/Phone/DCIM/PXL_20231224_183000.mp4", 1, t0, t0),
        (f"{root}/Clips/party.mov", 1, 1_717_000_000, t0),
    ]


# --- names --------------------------------------------------------------------------------------------


def test_the_kind_comes_from_the_path_alone():
    c = video_names.classify
    assert c("/m/Films/Alien (1979)/Alien.1979.1080p.mkv") == {"kind": "film", "title": "Alien", "year": 1979}
    assert c("/m/Films/Heat.mkv")["kind"] == "film"  # a Movies/Films folder
    ep = c("/m/TV/The Office (2005)/Season 2/The.Office.S02E03.The.Fire.720p.mkv")
    assert ep["kind"] == "episode" and (ep["show"], ep["season"], ep["episode"], ep["title"], ep["year"]) == (
        "The Office",
        2,
        3,
        "The Fire",
        2005,
    )
    assert c("/m/Show/Season 1/01 - Pilot.mkv") | {} == {
        "kind": "episode",
        "show": "Show",
        "show_key": "show",
        "year": None,
        "season": 1,
        "episode": 1,
        "title": "Pilot",
    }
    assert c("/m/Show/Specials/Show.S00E01.mkv")["season"] == 0
    assert c("/m/Shows/Bluey/S01E02.mkv")["show"] == "Bluey"  # no name in the file: its folder
    assert c("/m/Phone/VID_20240512_101500.mp4") == {
        "kind": "home",
        "title": "VID_20240512_101500",
        "month": "2024-05",
        "home_by": "guess",  # a camera name is a guess: age limits judge it like any video
    }
    assert c("/m/Phone/DCIM/clip.mp4")["home_by"] == "homedir"
    assert c("/m/stuff/clip.mov", overrides={"/m/stuff": "home"})["home_by"] == "folder"
    assert c("/m/stuff/clip.mov", mtime=1_717_000_000)["month"] == "2024-05"  # the file's date
    assert c("/m/stuff/clip.mov")["month"] == ""
    assert c("/m/stuff/Some Film.mkv")["kind"] == "home"  # no year, no film folder
    assert c("/m/stuff/Some Film.mkv", overrides={"/m/stuff": "films"})["kind"] == "film"
    assert c("/m/stuff/Some Film.mkv", overrides={"/m": "home", "/m/stuff": "shows"})["kind"] == "episode"
    assert c("/m/stuff/Some Film.mkv", nfo={"/m/stuff/movie.nfo"})["kind"] == "film"
    assert c("/m/stuff/Ep one.mkv", nfo={"/m/stuff/tvshow.nfo"})["kind"] == "episode"
    assert c("/m/TV/Bluey/Bluey Christmas.mkv")["kind"] == "episode"  # under a TV folder
    assert video_names.folder_title("Show (2019)") == ("Show", 2019)
    assert video_names.home_date("nothing") is None


# --- sections ------------------------------------------------------------------------------------------


def test_sections_from_a_tree_wake_nothing(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library_tree(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        home = client.get("/api/videos/home", headers=auth_headers).json()
        films = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        shows = client.get("/api/videos/section", params={"kind": "shows"}, headers=auth_headers).json()
        clips = client.get("/api/videos/section", params={"kind": "home"}, headers=auth_headers).json()
        show = client.get("/api/videos/show", params={"key": "theoffice"}, headers=auth_headers).json()
        missing = client.get("/api/videos/show", params={"key": "nope"}, headers=auth_headers)
        bad = client.get("/api/videos/section", params={"kind": "music"}, headers=auth_headers)
    assert home["counts"] == {"films": 2, "shows": 1, "home": 3} and home["why"] == ""
    assert [(i["title"], i["year"]) for i in films["items"]] == [("Alien", 1979), ("Heat", None)]
    assert films["items"][0]["rating"] is None  # the seam for age ratings
    office = shows["shows"][0]
    assert (office["name"], office["count"], office["seasons"], office["year"]) == ("The Office", 6, [1, 2, 0], 2005)
    assert [i["month"] for i in clips["items"]] == ["2024-05", "2024-05", "2023-12"]
    assert [s["season"] for s in show["seasons"]] == [1, 2, 0]  # Specials last
    season2 = [(e["episode"], e["ep_title"]) for e in show["seasons"][1]["episodes"]]
    assert season2 == [(1, "The Dundies"), (2, ""), (3, "")]  # the Downloads one merged in
    assert show["next"]["episode"] == 1 and show["next_how"] == "start"
    assert missing.status_code == 404 and bad.status_code == 422


def test_an_override_fixes_a_wrong_guess_and_only_admins_set_it(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos

    engine = _index(tmp_path, [(f"{tree}/Old/Some Film.mkv", 1, 1, 1)])
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        before = client.get("/api/videos/home", headers=auth_headers).json()["counts"]
        r = client.put("/api/videos/library/kind", json={"path": f"{tree}/Old", "kind": "films"}, headers=auth_headers)
        after = client.get("/api/videos/home", headers=auth_headers).json()["counts"]
        folder = client.get("/api/videos/folder", params={"path": f"{tree}/Old"}, headers=auth_headers).json()
        client.put("/api/videos/library/kind", json={"path": f"{tree}/Old", "kind": "auto"}, headers=auth_headers)
        again = client.get("/api/videos/home", headers=auth_headers).json()["counts"]
        headers = _login(client, f"vo_{uuid.uuid4().hex[:6]}", "share_user")
        refused = client.put("/api/videos/library/kind", json={"path": f"{tree}/Old", "kind": "home"}, headers=headers)
        monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: False)
        hidden = client.put(
            "/api/videos/library/kind", json={"path": f"{tree}/Old", "kind": "home"}, headers=auth_headers
        )
    assert before["home"] == 1 and after["films"] == 1 and again["home"] == 1
    assert r.json()["kinds"] == {f"{tree}/Old": "films"}
    assert folder["kind"] == "films" and folder["can_manage"] is True
    assert refused.status_code == 403 and hidden.status_code == 404
    with pytest.raises(ValueError):
        video_catalog.set_folder_kind("/x", "music")


def test_next_up_follows_finished_episodes_across_seasons(tree, tmp_path):
    engine = _index(tmp_path, _library_tree(tree))
    show = f"{tree}/TV/The Office (2005)"
    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p),
    ):
        watch_progress.put("ann", f"{show}/Season 1/The.Office.S01E01.mkv", 590, 600)
        vis = video_catalog.visible(lambda p: True)
        up = video_sections.next_up(vis, video_library.places("ann"))
        assert [i["path"].rsplit("/", 1)[-1] for i in up] == ["The.Office.S01E02.mkv"]
        watch_progress.put("ann", f"{show}/Season 1/The.Office.S01E02.mkv", 595, 600)  # the season's end
        up = video_sections.next_up(vis, video_library.places("ann"))
        assert [i["path"].rsplit("/", 1)[-1] for i in up] == ["The.Office.S02E01.The.Dundies.mkv"]
        watch_progress.put("ann", f"{show}/Season 2/The.Office.S02E01.The.Dundies.mkv", 100, 600)  # started
        places = video_library.places("ann")
        assert video_sections.next_up(vis, places) == []  # it is in Continue watching instead
        page = video_sections.show("theoffice", vis, places)
        assert page["next_how"] == "resume" and page["next"]["episode"] == 1
        assert video_sections.next_up(vis, places, now=time.time() + 90 * 86400) == []  # too long ago
        assert video_sections.next_up(vis, video_library.places("bob")) == []  # per person


def test_marks_never_open_a_file_and_follow_the_person(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library_tree(tree))
    s1 = f"{tree}/TV/The Office (2005)/Season 1"
    eps = [f"{s1}/The.Office.S01E01.mkv", f"{s1}/The.Office.S01E02.mkv"]
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        r = client.post(
            "/api/videos/marks",
            json={"paths": [*eps, "/elsewhere/notes.txt"], "action": "watched"},
            headers=auth_headers,
        )
        show = client.get("/api/videos/show", params={"key": "theoffice"}, headers=auth_headers).json()
        shows = client.get("/api/videos/section", params={"kind": "shows"}, headers=auth_headers).json()["shows"]
        bad = client.post("/api/videos/marks", json={"paths": eps, "action": "loved"}, headers=auth_headers)
    assert r.json() == {"marked": 2, "action": "watched"}
    assert [e["progress"]["finished"] for e in show["seasons"][0]["episodes"]] == [True, True]
    assert shows[0]["watched"] == 2 and show["next"]["season"] == 2 and bad.status_code == 422
    assert watch_progress.marks_for("other") == {}  # someone else sees no ticks


def test_continue_watching_can_be_cleared_without_losing_the_place(client, auth_headers, tree, tmp_path):
    film = f"{tree}/Films/Heat.mkv"
    engine = _index(tmp_path, _library_tree(tree))
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", film, 600, 6000)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        assert [i["path"] for i in client.get("/api/videos/home", headers=auth_headers).json()["continue"]] == [film]
        client.post("/api/videos/marks", json={"paths": [film], "action": "hide"}, headers=auth_headers)
        assert client.get("/api/videos/home", headers=auth_headers).json()["continue"] == []
        assert client.get("/api/media/continue", headers=auth_headers).json()["items"] == []
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        assert watch_progress.get("admin", film)["position"] == 600  # Play still offers Resume
        watch_progress.mark("admin", [film], "unwatched")
        assert watch_progress.get("admin", film)["position"] == 0.0  # not watched: from the top
        watch_progress.mark("admin", [film], "watched")
        assert watch_progress.get("admin", film)["finished"] is True
        watch_progress.put("admin", film, 700, 6000)  # played again: the place wins, the mark goes
        assert watch_progress.marks_for("admin") == {} and watch_progress.get("admin", film)["finished"] is False
        watch_progress.mark("admin", [f"{tree}/Films/Alien.mkv"], "watched")
        assert watch_progress.get("admin", f"{tree}/Films/Alien.mkv")["finished"] is True  # a mark alone
        assert watch_progress.get("admin", f"{tree}/Films/Other.mkv") is None
        watch_progress.forget_user("admin")
    assert watch_progress.marks_for("admin") == {}
    with pytest.raises(ValueError):
        watch_progress.mark("admin", [film], "loved")


def test_recently_added_is_when_kiboto_first_saw_a_file(client, auth_headers, tree, tmp_path):
    old_file_new_here = (f"{tree}/Films/Old (1950).mkv", 1, 1_000_000, 1_800_000_000)  # copied in last
    new_file_old_here = (f"{tree}/Films/New (2024).mkv", 1, 1_799_000_000, 1_700_000_000)
    engine = _index(tmp_path, [old_file_new_here, new_file_old_here])
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        recent = client.get("/api/videos/home", headers=auth_headers).json()["recent"]
        assert [i["title"] for i in recent] == ["Old", "New"]
        conn = sqlite3.connect(engine.db_path)  # the index reads New again later: it stays "old here"
        conn.execute(
            "UPDATE indexed_files SET indexed_at = 1900000000 WHERE canonical_path = ?", (new_file_old_here[0],)
        )
        conn.commit()
        conn.close()
        again = client.get("/api/videos/home", headers=auth_headers).json()["recent"]
    assert [i["title"] for i in again] == ["Old", "New"]
    assert again[1]["seen"] == 1_700_000_000


def test_lists_are_personal_and_family_and_filtered_per_person(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos, videos_lists

    engine = _index(tmp_path, _library_tree(tree))
    kids_film, grown_film = f"{tree}/Films/Heat.mkv", f"{tree}/Films/Alien (1979)/Alien.1979.1080p.mkv"
    kid = f"vk_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid, "kid")
    rule = lambda p: lambda path: p.role_id != "kid" or "Alien" not in path  # noqa: E731
    monkeypatch.setattr(videos, "indexed_path_checker", rule)
    monkeypatch.setattr(videos_lists, "indexed_path_checker", rule)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        made = client.post("/api/videos/lists", json={"name": "  Movie   night "}, headers=auth_headers)
        lid = made.json()["id"]
        client.post(
            f"/api/videos/lists/{lid}/items",
            json={"paths": [kids_film, grown_film], "action": "add"},
            headers=auth_headers,
        )
        client.post("/api/videos/lists/mine/items", json={"paths": [grown_film], "action": "add"}, headers=auth_headers)
        kid_sees = client.get("/api/videos/lists", headers=kid_headers).json()
        kid_adds = client.post(
            f"/api/videos/lists/{lid}/items", json={"paths": [kids_film], "action": "remove"}, headers=kid_headers
        )
        kid_makes = client.post("/api/videos/lists", json={"name": "Mine"}, headers=kid_headers)
        kid_own = client.post(
            "/api/videos/lists/mine/items",
            json={"paths": [kids_film, grown_film], "action": "add"},
            headers=kid_headers,
        )
        admin_sees = client.get("/api/videos/lists", headers=auth_headers).json()
        home = client.get("/api/videos/home", headers=kid_headers).json()
        item = client.get("/api/videos/item", params={"path": kids_film}, headers=auth_headers).json()
        renamed = client.patch(f"/api/videos/lists/{lid}", json={"name": "Friday films"}, headers=auth_headers)
        gone = client.delete(f"/api/videos/lists/{lid}", headers=auth_headers)
        twice = client.delete(f"/api/videos/lists/{lid}", headers=auth_headers)
        nothing = client.post(
            "/api/videos/lists/mine/items", json={"paths": ["relative"], "action": "remove"}, headers=kid_headers
        )
    assert made.status_code == 201 and made.json()["name"] == "Movie night"
    family = next(lst for lst in kid_sees["lists"] if lst["family"])
    assert [i["path"] for i in family["items"]] == [kids_film] and family["can_edit"] is False  # not Alien
    assert kid_sees["can_make"] is False and kid_sees["lists"][0] == {
        "id": "mine",
        "name": "",
        "family": False,
        "count": 0,
        "can_edit": True,
        "items": [],
    }
    assert kid_adds.status_code == 403 and kid_adds.json()["error"] == "list_not_allowed"
    assert kid_makes.status_code == 403 and kid_own.json()["changed"] == 1  # Alien skipped
    assert [i["path"] for i in admin_sees["lists"][0]["items"]] == [grown_film]  # each their own My list
    assert [lst["name"] for lst in home["lists"]] == ["", "Movie night"]
    assert item["lists"] == [lid]
    assert renamed.json()["name"] == "Friday films" and gone.json() == {"deleted": str(lid)}
    assert twice.status_code == 404 and nothing.json()["changed"] == 0


def test_list_rules(tree):
    with pytest.raises(video_lists.ListError) as e:
        video_lists.create("ann", "share_user", "   ")
    assert e.value.key == "bad_name"
    lid = video_lists.create("ann", "share_user", "A")["id"]
    with pytest.raises(video_lists.ListError):
        video_lists.change("ann", "share_user", 999, ["/a.mkv"], "add")
    with pytest.raises(ValueError):
        video_lists.change("ann", "share_user", lid, ["/a.mkv"], "move")
    with pytest.raises(video_lists.ListError):
        video_lists.rename("ann", "share_user", "mine", "B")
    with pytest.raises(video_lists.ListError):
        video_lists.delete("ann", "share_user", "x")
    assert video_lists.get("ann", "zz") is None and video_lists.get("ann", lid)["name"] == "A"
    assert video_lists.change("ann", "share_user", "mine", ["/a.mkv"], "remove") == 0  # no list yet: nothing
    video_lists.change("ann", "share_user", "mine", ["/a.mkv"], "add")
    with patch.object(video_lists, "MAX_ITEMS", 1), pytest.raises(video_lists.ListError) as full:
        video_lists.change("ann", "share_user", "mine", ["/b.mkv"], "add")
    assert full.value.key == "full"
    with patch.object(video_lists, "MAX_FAMILY_LISTS", 1), pytest.raises(video_lists.ListError) as many:
        video_lists.create("ann", "share_user", "B")
    assert many.value.key == "too_many"
    video_lists.forget_user("ann")
    assert video_lists.get("ann", "mine")["items"] == [] and video_lists.get("bob", lid)["name"] == "A"


def test_a_deleted_account_takes_its_places_marks_and_own_list_with_it(tree, monkeypatch):
    from backend.api import auth as auth_api

    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: f"fp:{p}")  # a place saved while playing
    watch_progress.put("cleo", "/m/a.mkv", 30, 100)
    watch_progress.mark("cleo", ["/m/b.mkv"], "watched")
    video_lists.change("cleo", "share_user", "mine", ["/m/a.mkv"], "add")
    family = video_lists.create("cleo", "share_user", "Cleo's picks")["id"]
    auth_api._forget_name_grants("cleo")
    assert watch_progress.get("cleo", "/m/a.mkv") is None and watch_progress.marks_for("cleo") == {}
    assert video_lists.get("cleo", "mine")["items"] == []
    assert video_lists.get("dan", family)["name"] == "Cleo's picks"  # the household keeps it


# --- the Library view ----------------------------------------------------------------------------------


def test_the_library_view_for_admins_and_others(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos
    from backend.services import video_sources

    films, private = f"{tree}/Films", f"{tree}/Private"
    rows = _library_tree(tree) + [(f"{private}/Secret (2001).mkv", 1, 1, 1_700_000_100, "error")]
    engine = _index(tmp_path, rows)
    engine.get_sync_progress = lambda: {"state": "running", "current_path": f"{films}/Heat.mkv", "indexed_files": 7}
    engine.get_deferred_queue = lambda: [{"path": private}]
    engine.get_config = lambda: {
        "enabled": True,
        "watched_paths": [films, private, f"{tree}/Empty"],
        "excluded_paths": [f"{tree}/Junk"],
    }
    monkeypatch.setattr(video_library, "asleep", lambda p: p.endswith("/Empty"))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        admin = client.get("/api/videos/library", headers=auth_headers).json()
        headers = _login(client, f"vl_{uuid.uuid4().hex[:6]}", "share_user")
        monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: "/Private" not in path)
        other = client.get("/api/videos/library", headers=headers).json()
        tops = client.get("/api/videos/folder", headers=headers).json()["folders"]
    by = {f["name"]: f for f in admin["folders"]}
    assert admin["can_manage"] is True and admin["excluded"] == [f"{tree}/Junk"]
    assert (by["Films"]["count"], by["Films"]["state"]) == (2, "reading")
    assert (by["Private"]["state"], by["Private"]["errors"], by["Private"]["last_read"]) == (
        "waiting",
        1,
        1_700_000_100,
    )
    assert (by["Empty"]["count"], by["Empty"]["state"]) == (0, "waiting")
    assert admin["reading"] == {"active": True, "files": 7, "waiting": 1, "folder": "Films"}
    assert other["can_manage"] is False and [f["name"] for f in other["folders"]] == ["Films", "Empty"]
    assert "Private" not in str(other) and other["total"] == 11
    assert "Films" in [f["name"] for f in tops] and "Private" not in str(tops)
    # why there is nothing yet, in words the page can say
    assert video_sources._why({"enabled": False}, [], False, 0) == "kib_off"
    assert video_sources._why({}, [], False, 0) == "no_folders"
    assert video_sources._why({}, ["/a"], True, 0) == "reading"
    assert video_sources._why({}, ["/a"], False, 3) == ""


def test_the_library_says_why_nothing_is_there(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.services import rag_engine, video_sources

    monkeypatch.setattr(rag_engine, "RAG_CONFIG_PATH", str(tmp_path / "rag.json"))
    with patch("backend.services.rag_engine._RAG_ENGINE", None):
        lib = client.get("/api/videos/library", headers=auth_headers).json()
        home = client.get("/api/videos/home", headers=auth_headers).json()
        (tmp_path / "rag.json").write_text('{"watched_paths": ["/mnt/x"]}')
        assert video_sources.kib_config()["watched_paths"] == ["/mnt/x"]
        assert video_sources.why(lambda p: True, 0) == "not_read"
    assert lib["why"] == "no_folders" and lib["folders"] == [] and lib["kib"] == {"enabled": True, "indexed": False}
    assert home["why"] == "no_folders" and home["can_manage"] is True and home["can_make_lists"] is True
    engine = _index(tmp_path, [])
    engine.get_config = lambda: {"watched_paths": ["/mnt/x"]}
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        assert video_sources.why(lambda p: True, 0) == "no_videos"
        assert video_sources._progress() == {} and video_sources._waiting() == []


# --- the detail page and search --------------------------------------------------------------------------


def test_the_detail_page_reads_the_index_not_the_file(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos

    film = f"{tree}/Films/Alien (1979)/Alien.1979.1080p.mkv"
    nfo = f"{tree}/Films/Alien (1979)/movie.nfo"
    rows = _library_tree(tree) + [(nfo, 1, 1, 1)]
    chunks = {
        film: ["Video Title: Alien 1979\nFile Name: Alien.1979.1080p.mkv\nPlot: A crew meets something.\nFormat: .mkv"],
        nfo: ["<movie><title>Alien</title><year>1979</year><plot>Not this one</plot></movie>"],
    }
    engine = _index(tmp_path, rows, chunks)
    calls = []
    # a list of its own for this test (monkeypatch puts the real one back): clearing the shared list
    # removed the real TMDb provider for every later test in the same worker
    providers = [
        lambda it: calls.append(it["path"]) or {"plot": "online", "rating": "15"},
        lambda it: 1 / 0,  # a broken provider never breaks the page
    ]
    monkeypatch.setattr(video_sections, "DETAILS_PROVIDERS", providers)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        page = client.get("/api/videos/item", params={"path": film}, headers=auth_headers).json()
        unknown = client.get("/api/videos/item", params={"path": f"{tree}/x/Other.mkv"}, headers=auth_headers).json()
        doc = client.get("/api/videos/item", params={"path": nfo}, headers=auth_headers)
        monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: False)
        refused = client.get("/api/videos/item", params={"path": film}, headers=auth_headers)
    assert page["asleep"] is True and page["known"] is True and page["folder"] == f"{tree}/Films/Alien (1979)"
    assert page["details"] == {"plot": "A crew meets something.", "title": "Alien", "year": 1979, "rating": "15"}
    assert page["item"]["title"] == "Alien" and calls[0] == film
    assert unknown["known"] is False and unknown["details"] == {"plot": "online", "rating": "15"}
    assert doc.status_code == 404 and refused.status_code == 404


def test_search_finds_titles_shows_seasons_and_spoken_words(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.services import ai_access, video_sources

    clip = f"{tree}/Phone/DCIM/VID_20240512_101500.mp4"
    chunks = {clip: ["Transcript of VID_20240512_101500.mp4:\nwe should fix the roof before winter"]}
    engine = _index(tmp_path, _library_tree(tree), chunks)
    monkeypatch.setattr(video_sources, "kib_config", lambda: {})
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        office = client.get("/api/videos/search", params={"q": "office s2"}, headers=auth_headers).json()
        alien = client.get("/api/videos/search", params={"q": "ALIEN"}, headers=auth_headers).json()
        roof = client.get("/api/videos/search", params={"q": "the roof"}, headers=auth_headers).json()
        monkeypatch.setattr(ai_access, "allowed", lambda *a, **k: False)
        roof_off = client.get("/api/videos/search", params={"q": "roof"}, headers=auth_headers).json()
        empty = client.get("/api/videos/search", params={"q": "  "}, headers=auth_headers).json()
    assert [s["name"] for s in office["groups"]["shows"]] == ["The Office"]
    assert sorted(e["episode"] for e in office["groups"]["episodes"]) == [1, 2, 3]
    assert office["groups"]["films"] == [] and [i["title"] for i in alien["items"]] == ["Alien"]
    assert [i["path"] for i in roof["spoken"]] == [clip] and roof["items"] == []
    assert roof_off["spoken"] == [] and empty["items"] == [] and empty["spoken"] == []
    assert video_sections._fts_words("?!") == ""


def test_folders_inside_folders(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library_tree(tree))
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", f"{tree}/TV/Loose.mkv", 30, 600)  # played, not in the index
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        tv = client.get("/api/videos/folder", params={"path": f"{tree}/TV"}, headers=auth_headers).json()
        season = client.get(
            "/api/videos/folder", params={"path": f"{tree}/TV/The Office (2005)/Season 1"}, headers=auth_headers
        ).json()
    assert [(f["name"], f["count"]) for f in tv["folders"]] == [("The Office (2005)", 5)]
    assert [i["name"] for i in tv["items"]] == ["Loose.mkv"]
    assert [i["episode"] for i in season["items"]] == [1, 2] and season["folders"] == []


# --- player settings follow the person ---------------------------------------------------------------------


def test_player_settings_and_the_videos_view_follow_the_person(client, auth_headers):
    player = {"subSize": "l", "subsByAudio": {"en": "off"}, "audioLang": "de", "volume": 0.5, "speed": 1.5}
    r = client.put(
        "/api/auth/me/preferences",
        json={"player": player, "videos": {"sort": "name", "show": "unwatched"}},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me", headers=auth_headers).json()
    saved = (me.get("preferences") or me.get("user", {}).get("preferences"))["player"]
    assert saved["subSize"] == "l" and saved["speed"] == 1.5 and saved["subsByAudio"] == {"en": "off"}
    for bad in ({"speed": 9}, {"subsByAudio": {"en": "x" * 40}}, {"audioLang": "not a language"}):
        assert client.put("/api/auth/me/preferences", json={"player": bad}, headers=auth_headers).status_code == 422


def test_a_kids_own_phone_uploads_are_their_camera_folder(monkeypatch):
    """FM-9: a clip sent with Kiboto's own phone uploader is a home video the household marked, so a
    kid's age limit lets it through like DCIM."""
    from backend.services import photo_settings, video_ratings

    path = f"/mnt/storage/homes/kid/{photo_settings.PHONE_UPLOADS}/clip-0001.mov"
    entry = {**video_names.classify(path), "path": path, "indexed": True}
    assert entry["kind"] == "home" and entry["home_by"] == "homedir"
    monkeypatch.setattr(video_ratings, "limit_for", lambda _u: {"country": "US", "max_age": 13, "unrated": False})
    check = video_ratings.gate("kid")
    assert check is not None and check(entry)


def test_a_folder_ticked_photos_only_stays_out_of_videos(monkeypatch):
    """FM-12: the per-folder "Photos only" tick leaves the folder's clips out of Videos (its sections and
    lists all start from the visible list); "both" and "Videos only" keep them."""
    from backend.services import media_folders

    clips = [
        {"path": "/mnt/vh/Family photos/clip.mp4", "left_out": False},
        {"path": "/mnt/vh/Family photos 2/clip.mp4", "left_out": False},
        {"path": "/mnt/vh/Films/a.mkv", "left_out": False},
    ]
    monkeypatch.setattr(video_catalog, "entries", lambda: clips)
    monkeypatch.setattr(media_folders, "table", lambda: {"/mnt/vh/Family photos": "photos", "/mnt/vh/Films": "videos"})
    shown = [e["path"] for e in video_catalog.visible(lambda _p: True)]
    assert shown == ["/mnt/vh/Family photos 2/clip.mp4", "/mnt/vh/Films/a.mkv"]
    monkeypatch.setattr(media_folders, "table", lambda: {})
    assert len(video_catalog.visible(lambda _p: True)) == 3
