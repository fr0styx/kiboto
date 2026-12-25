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


def test_a_section_comes_a_page_at_a_time_when_asked(client, auth_headers, tree, tmp_path):
    """A11-PERF-11: with `limit`, one page from `offset` with the total and where the next starts;
    without it, the whole section as before (no paging keys)."""
    engine = _index(tmp_path, _library_tree(tree))
    get = lambda **p: client.get("/api/videos/section", params=p, headers=auth_headers)  # noqa: E731
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        whole = get(kind="home").json()
        first = get(kind="home", limit=2).json()
        rest = get(kind="home", limit=2, offset=first["next_offset"]).json()
        shows = get(kind="shows", limit=1).json()
        too_big = get(kind="films", limit=1001)
        negative = get(kind="films", offset=-1)
    assert "total" not in whole and "next_offset" not in whole and len(whole["items"]) == 3
    assert first["items"] == whole["items"][:2] and (first["total"], first["offset"], first["next_offset"]) == (3, 0, 2)
    assert rest["items"] == whole["items"][2:] and rest["next_offset"] is None
    assert len(shows["shows"]) == 1 and shows["total"] == 1 and shows["next_offset"] is None
    assert too_big.status_code == 422 and negative.status_code == 422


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
        assert [
            i["path"] for i in client.get("/api/videos/home?legacy=1", headers=auth_headers).json()["continue"]
        ] == [film]
        client.post("/api/videos/marks", json={"paths": [film], "action": "hide"}, headers=auth_headers)
        assert client.get("/api/videos/home?legacy=1", headers=auth_headers).json()["continue"] == []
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
        recent = client.get("/api/videos/home?legacy=1", headers=auth_headers).json()["recent"]
        assert [i["title"] for i in recent] == ["Old", "New"]
        conn = sqlite3.connect(engine.db_path)  # the index reads New again later: it stays "old here"
        conn.execute(
            "UPDATE indexed_files SET indexed_at = 1900000000 WHERE canonical_path = ?", (new_file_old_here[0],)
        )
        conn.commit()
        conn.close()
        again = client.get("/api/videos/home?legacy=1", headers=auth_headers).json()["recent"]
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
    player = {
        "subSize": "l",
        "subsByAudio": {"en": "off"},
        "audioLang": "de",
        "volume": 0.5,
        "speed": 1.5,
        "subStyle": "mine",
        "autoSkip": True,
    }
    r = client.put(
        "/api/auth/me/preferences",
        json={"player": player, "videos": {"sort": "name", "show": "unwatched"}},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me", headers=auth_headers).json()
    saved = (me.get("preferences") or me.get("user", {}).get("preferences"))["player"]
    assert saved["subSize"] == "l" and saved["speed"] == 1.5 and saved["subsByAudio"] == {"en": "off"}
    assert saved["subStyle"] == "mine" and saved["autoSkip"] is True
    bad_ones = ({"speed": 9}, {"subsByAudio": {"en": "x" * 40}}, {"audioLang": "not a language"}, {"subStyle": "bold"})
    for bad in bad_ones:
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


# --- Home's Up next, new episodes by show, the library line (vidui-a) --------------------------------------


def _clock(monkeypatch):
    """watch_progress's clock, one step of ten seconds per place kept: the order of places never
    depends on how fast the machine is."""
    ticks = iter(range(10_000))
    base = time.time() - 3600
    monkeypatch.setattr(watch_progress, "time", SimpleNamespace(time=lambda: base + 10 * next(ticks)))


def _pictures(engine, paths):
    """Pictures in the index (modality image), as Kib reads them beside the videos."""
    conn = sqlite3.connect(engine.db_path)
    for p in paths:
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at) VALUES (?, ?, ?, ?, 'image', 1, 1, 1)",
            (p, os.path.dirname(p), os.path.basename(p), os.path.splitext(p)[1]),
        )
    conn.commit()
    conn.close()


def _up_tree(root):
    t0 = 1_700_000_000
    office = f"{root}/TV/The Office (2005)"
    harbour = f"{root}/TV/Harbour Lights"
    return [
        *[(f"{office}/Season 1/The.Office.S01E0{n}.mkv", 1, t0, t0) for n in (1, 2, 3)],
        *[(f"{harbour}/Season 1/Harbour.Lights.S01E0{n}.mkv", 1, t0, t0 + n) for n in (1, 2, 3)],
        (f"{root}/Films/Heat (1995).mkv", 10, t0, t0),
        (f"{root}/Films/Alien (1979).mkv", 10, t0, t0),
        (f"{root}/Phone/DCIM/VID_20240512_101500.mp4", 1, t0, t0),
    ]


def test_up_next_gives_one_card_per_show_in_the_order_watched(client, auth_headers, tree, tmp_path, monkeypatch):
    _clock(monkeypatch)
    engine = _index(tmp_path, _up_tree(tree))
    office, harbour = f"{tree}/TV/The Office (2005)/Season 1", f"{tree}/TV/Harbour Lights/Season 1"
    film, clip = f"{tree}/Films/Heat (1995).mkv", f"{tree}/Phone/DCIM/VID_20240512_101500.mp4"
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", f"{office}/The.Office.S01E01.mkv", 100, 1300)  # started, then another
        watch_progress.put("admin", f"{office}/The.Office.S01E02.mkv", 200, 1300)
        watch_progress.put("admin", film, 600, 6000)
        watch_progress.put("admin", f"{harbour}/Harbour.Lights.S01E01.mkv", 1290, 1300)  # finished
        watch_progress.put("admin", clip, 30, 120)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        default_home = client.get("/api/videos/home", headers=auth_headers).json()
        assert "continue" not in default_home and "next_up" not in default_home and "recent" not in default_home
        home = client.get("/api/videos/home?legacy=1", headers=auth_headers).json()
    up = [(i["name"], i.get("next", False)) for i in home["up_next"]]
    assert up == [
        ("VID_20240512_101500.mp4", False),  # the newest first
        ("Harbour.Lights.S01E02.mkv", True),  # the episode after the finished one
        ("Heat (1995).mkv", False),
        ("The.Office.S01E02.mkv", False),  # one card for the show: the episode watched last
    ]
    assert home["up_next"][2]["position"] == 600 and home["up_next"][2]["duration"] == 6000
    assert "plot" in home["up_next"][0] and "plot" not in home["up_next"][1]
    assert len(home["continue"]) == 4  # the old rows, kept for one release
    assert [i["name"] for i in home["next_up"]] == ["Harbour.Lights.S01E02.mkv"]
    vis = video_catalog.visible(lambda p: True)
    places = video_library.places("admin")
    started = home["continue"]
    assert len(video_sections.up_next(started, vis, places, limit=2)) == 2  # the limit holds
    assert video_sections.up_next(started, vis, places, now=time.time() + 90 * 86400)[1]["name"] == "Heat (1995).mkv"


def test_a_show_taken_off_up_next_stays_off_until_watched_again(client, auth_headers, tree, tmp_path, monkeypatch):
    _clock(monkeypatch)
    engine = _index(tmp_path, _up_tree(tree))
    harbour = f"{tree}/TV/Harbour Lights/Season 1"
    first, second = f"{harbour}/Harbour.Lights.S01E01.mkv", f"{harbour}/Harbour.Lights.S01E02.mkv"
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", first, 1290, 1300)

    def names():
        with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
            return [i["name"] for i in client.get("/api/videos/home", headers=auth_headers).json()["up_next"]]

    assert names() == ["Harbour.Lights.S01E02.mkv"]
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        r = client.post("/api/videos/marks", json={"paths": [second], "action": "hide"}, headers=auth_headers)
    assert r.json() == {"marked": 1, "action": "hide"} and names() == []
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        client.post("/api/videos/marks", json={"paths": [second], "action": "unhide"}, headers=auth_headers)
    assert names() == ["Harbour.Lights.S01E02.mkv"]  # Undo puts it back
    # an episode in progress taken off: the show stays off, even though an earlier one was finished
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", second, 300, 1300)
    watch_progress.mark("admin", [second], "hide")
    assert names() == []
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", second, 1295, 1300)  # watched again: the next one comes
    assert names() == ["Harbour.Lights.S01E03.mkv"]
    marks = watch_progress.marks_for("admin")
    assert all(not m["hidden"] for m in marks.values())
    watch_progress.mark("admin", [first], "watched")
    watch_progress.mark("admin", [first], "unhide")  # unhide leaves watched as it was
    assert watch_progress.marks_for("admin")[first]["finished"] is True


def test_new_episodes_come_grouped_by_show_with_the_shows_own_picture(tree, tmp_path, monkeypatch):
    t0 = 1_700_000_000
    day = 86400
    harbour = f"{tree}/TV/Harbour Lights"
    rows = [
        (f"{harbour}/Season 1/Harbour.Lights.S01E01.mkv", 1, t0, t0),  # long before the new ones
        *[(f"{harbour}/Season 2/Harbour.Lights.S02E0{n}.mkv", 1, t0, t0 + 60 * day + n) for n in (5, 6, 7)],
        (f"{tree}/TV/Quiet Rivers/Quiet.Rivers.S01E01.mkv", 1, t0, t0 + 30 * day),
        (f"{tree}/Films/Heat (1995).mkv", 10, t0, t0 + 10 * day),
        (f"{tree}/Films/Alien (1979).mkv", 10, t0, t0 + 20 * day),
        (f"{tree}/Phone/DCIM/VID_20240512_101500.mp4", 1, t0, t0 + 5 * day),
    ]
    engine = _index(tmp_path, rows)
    _pictures(engine, [f"{tree}/Films/folder.jpg", f"{harbour}/poster.png", f"{harbour}/Season 2/notes.txt"])
    art = "/api/videos/art?id=t1&kind=poster&v=1"
    wide = "/api/videos/art?id=t1&kind=backdrop&v=1"
    real_online = video_sections._online
    monkeypatch.setattr(
        video_sections,
        "_online",
        lambda e: (art, "12", wide) if e.get("show") == "Harbour Lights" else real_online(e),
    )
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        vis = video_catalog.visible(lambda p: True)
        places = {f"{harbour}/Season 2/Harbour.Lights.S02E05.mkv": {"finished": True, "updated": 5.0}}
        shows = video_sections.new_shows(vis, places)
        films = video_sections.new_of(vis, places, "film")
        clips = video_sections.new_of(vis, places, "home")
        eps = {e["path"]: video_sections.item(e, places) for e in vis if e["kind"] == "episode"}
    harbour_card = shows[0]
    assert [s["name"] for s in shows] == ["Harbour Lights", "Quiet Rivers"]
    assert (harbour_card["count"], harbour_card["unwatched"]) == (3, 2)
    assert harbour_card["first"] == {"season": 2, "episode": 5} and harbour_card["last"] == {"season": 2, "episode": 7}
    assert harbour_card["poster_url"] == art and harbour_card["backdrop_url"] == wide
    assert harbour_card["art"] == "poster" and harbour_card["rating"] == "12"
    rivers = shows[1]
    assert rivers["count"] == 1 and rivers["art"] == "frame" and rivers["poster_url"].startswith("/api/videos/poster?")
    # an episode shows its show's cached poster, never a frame of itself
    new_ep = eps[f"{harbour}/Season 2/Harbour.Lights.S02E06.mkv"]
    assert (new_ep["poster_url"], new_ep["art"], new_ep["backdrop_url"]) == (art, "poster", wide)
    assert eps[f"{tree}/TV/Quiet Rivers/Quiet.Rivers.S01E01.mkv"]["art"] == "frame"
    # films: newest first; a folder.jpg beside them in the index is a real poster
    assert [(f["title"], f["art"]) for f in films] == [("Alien", "poster"), ("Heat", "poster")]
    assert [(c["name"], c["art"]) for c in clips] == [("VID_20240512_101500.mp4", "frame")]
    assert len(video_sections.new_shows(vis, places, limit=1)) == 1


def test_a_poster_beside_the_video_or_in_the_shows_folder_counts(tree):
    art = {f"{tree}/films/heat (1995)-poster".lower(), f"{tree}/tv/show/folder".lower()}
    assert video_catalog.poster_file(f"{tree}/Films/Heat (1995).mkv", art) is True
    assert video_catalog.poster_file(f"{tree}/Films/Alien.mkv", art) is False
    assert video_catalog.poster_file(f"{tree}/TV/Show/Season 2/Show.S02E01.mkv", art) is True
    assert video_catalog.poster_file(f"{tree}/TV/Show/Extras/Show.S02E01.mkv", art) is False


def test_the_library_line_on_home(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos

    films, shows, private = f"{tree}/Films", f"{tree}/TV", f"{tree}/Private"
    engine = _index(tmp_path, _up_tree(tree))
    engine.get_sync_progress = lambda: {"state": "running", "current_path": f"{films}/Heat.mkv", "indexed_files": 9}
    engine.get_deferred_queue = lambda: [{"path": private}]
    engine.get_config = lambda: {"enabled": True, "watched_paths": [films, shows, private]}
    monkeypatch.setattr(video_library, "asleep", lambda p: p == shows)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        admin = client.get("/api/videos/home", headers=auth_headers).json()
        headers = _login(client, f"vs_{uuid.uuid4().hex[:6]}", "share_user")
        monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: "/Private" not in path)
        other = client.get("/api/videos/home", headers=headers).json()
        engine.get_sync_progress = lambda: {}
        idle = client.get("/api/videos/home", headers=headers).json()
    assert admin["status"] == {
        "folders": 3,
        "videos": 9,
        "asleep": ["TV", "Private"],
        "reading": {"active": True, "files": 9, "folder": "Films"},
    }
    assert other["status"]["folders"] == 2 and other["status"]["asleep"] == ["TV"] and "Private" not in str(other)
    assert idle["status"]["reading"] == {"active": False, "files": 0, "folder": ""}


# --- detail and show pages, browse grids, home videos (vidui-b) --------------------------------------


def test_a_home_video_is_called_by_when_it_was_taken():
    assert video_names.home_taken("VID_20240512_101500.mp4") == "2024-05-12T10:15"
    assert video_names.home_taken("PXL_20231224_1830.mp4") == "2023-12-24T18:30"
    assert video_names.home_taken("2022-07-04 fireworks.mov") == "2022-07-04"
    assert video_names.home_taken("party.mov", 1_717_000_000) == "2024-05-29"  # the file's date, in UTC
    assert video_names.home_taken("party.mov") == ""
    for name in ("VID_20240512_101500.mp4", "IMG_1234.MOV", "20240512_101500.mp4", "2024-05-12.mp4"):
        assert video_names.machine_named(name), name
    for name in ("party.mov", "Birthday 2024-05-12.mp4", "Grandma's garden.mp4"):
        assert not video_names.machine_named(name), name


def test_items_carry_what_the_new_pages_need(client, auth_headers, tree, tmp_path, monkeypatch):
    """Home videos say when they were taken and whether their name is a camera's; an episode on its
    show's page has its own picture (not the show's poster); films and shows carry their genres and
    the age their rating suits, all from the index and the cache, with nothing listed or opened."""
    from backend.services import video_meta, video_online

    hit = {"found": True, "id": "t9", "genres": ["Drama", "Mystery", "Crime", "War", "History"], "certs": {}}
    monkeypatch.setattr(video_meta, "for_entry", lambda e: hit if e.get("kind") in ("film", "episode") else None)
    monkeypatch.setattr(video_online, "country", lambda: "US")
    art = "/api/videos/art?id=t9&kind=poster&v=1"
    monkeypatch.setattr(
        video_sections,
        "_online",
        lambda e: (art, "PG-13", None) if e.get("kind") in ("film", "episode") else (None, None, None),
    )
    engine = _index(tmp_path, _library_tree(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        clips = client.get("/api/videos/section", params={"kind": "home"}, headers=auth_headers).json()["items"]
        films = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()["items"]
        shows = client.get("/api/videos/section", params={"kind": "shows"}, headers=auth_headers).json()["shows"]
        show = client.get("/api/videos/show", params={"key": "theoffice"}, headers=auth_headers).json()
    by_name = {c["name"]: c for c in clips}
    assert by_name["VID_20240512_101500.mp4"]["taken"] == "2024-05-12T10:15"
    assert by_name["VID_20240512_101500.mp4"]["auto_name"] is True
    assert (by_name["party.mov"]["taken"], by_name["party.mov"]["auto_name"]) == ("2024-05-29", False)
    assert films[0]["genres"] == ["Drama", "Mystery", "Crime", "War"] and films[0]["age"] == 13
    assert shows[0]["genres"] == ["Drama", "Mystery", "Crime", "War"] and shows[0]["age"] == 13
    first = show["seasons"][0]["episodes"][0]
    assert first["poster_url"] == art  # the card keeps the show's poster
    assert first["still_url"].startswith("/api/videos/poster?") and "S01E01" in first["still_url"]
    assert "genres" not in first and first["age"] == 13


def test_the_videos_view_keeps_density_and_hide_spoilers(client, auth_headers):
    view = {"sort": "rating", "show": "all", "density": "compact", "spoilers": True}
    r = client.put("/api/auth/me/preferences", json={"videos": view}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["videos"] == view
    r = client.put("/api/auth/me/preferences", json={"videos": {"sort": "name"}}, headers=auth_headers)
    assert r.json()["preferences"]["videos"] == {
        "sort": "name",
        "show": "all",
        "density": "comfortable",
        "spoilers": False,
    }
    for bad in ({"density": "huge"}, {"sort": "loudness"}):
        assert client.put("/api/auth/me/preferences", json={"videos": bad}, headers=auth_headers).status_code == 422
