"""Text inside files in the File Explorer's search (ADR 0020): Kib's keyword index with its access
filter, snippets with the words marked, guests refused, encrypted folders said, and the folders an
administrator adds from File Explorer."""

import asyncio
import os
import sqlite3
import time
from unittest.mock import patch

import pytest

from backend.api.files import content_index, search
from backend.auth import AuthenticatedPrincipal
from backend.services import content_search as cs
from backend.services import rag_schema

HOMES = "/mnt/user/homes"


def _person(name, role="share_user"):
    return AuthenticatedPrincipal(username=name, role_id=role, scopes=["shares:read"], is_admin=False)


def _admin():
    return AuthenticatedPrincipal(username="admin", role_id="superadmin", scopes=["*"], is_admin=True)


def _add(conn, path, chunks):
    from backend.services.rag_engine import classify_path_rbac

    tier, owner, share, allowed = classify_path_rbac(path)
    cur = conn.execute(
        "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns, "
        "sha256_hash, visibility_tier, owner_username, share_name, allowed_users_csv, indexed_at, last_verified_at) "
        "VALUES (?, ?, ?, ?, 'document', 1234, ?, 'x', ?, ?, ?, ?, 0, 0)",
        (
            path,
            os.path.dirname(path),
            os.path.basename(path),
            os.path.splitext(path)[1],
            int(time.time() * 1e9),
            tier,
            owner,
            share,
            allowed,
        ),
    )
    for i, text in enumerate(chunks):
        conn.execute(
            "INSERT INTO document_chunks (file_id, chunk_index, file_name, chunk_text, embedding_f32, "
            "visibility_tier, owner_username, share_name, allowed_users_csv) VALUES (?, ?, ?, ?, x'00', ?, ?, ?, ?)",
            (cur.lastrowid, i, os.path.basename(path), text, tier, owner, share, allowed),
        )


@pytest.fixture
def index(tmp_path, monkeypatch):
    from backend import places

    monkeypatch.setattr(places, "homes_root", lambda: HOMES)
    conn = sqlite3.connect(str(tmp_path / "rag.db"), check_same_thread=False)
    conn.executescript(rag_schema.INDEX)
    _add(conn, f"{HOMES}/ann/letters/landlord.txt", ["Dear landlord, the boiler in the flat is broken again."])
    _add(conn, f"{HOMES}/ann/.private/diary.txt", ["the boiler made a noise"])  # a hidden folder
    _add(conn, f"{HOMES}/bob/notes.txt", ["Bob's boiler service is due in March."])
    _add(
        conn, "/mnt/user/family/house/boiler-manual.pdf", ["Boiler model X200: reset the boiler by holding the button."]
    )
    _add(conn, "/mnt/user/family/recipes.txt", ["Boil the eggs for seven minutes."])
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _clean():
    search._SEARCH_CACHE.clear()
    yield
    search._SEARCH_CACHE.clear()


def _family_grant(_user):
    return [("/mnt/user/family", "read")]


def test_all_words_must_match_and_input_is_always_safe():
    q = cs.all_words_query('boiler "broken" OR (flat')
    assert " AND " in q and q.count("(") == q.count(")")
    assert cs.all_words_query("  ") == "" and cs.all_words_query('"') == ""


def test_snippet_parts_mark_the_words():
    parts = cs.snippet_parts(f"the {cs.HIT_START}boiler{cs.HIT_END} is {cs.HIT_START}broken{cs.HIT_END}")
    assert parts == [
        {"text": "the ", "hit": False},
        {"text": "boiler", "hit": True},
        {"text": " is ", "hit": False},
        {"text": "broken", "hit": True},
    ]
    assert cs.snippet_parts("") == []


def test_a_person_finds_text_only_in_files_they_may_open(index):
    with patch("backend.services.share_access.grants_for", _family_grant):
        hits = cs.find(index, ["/mnt/user"], "boiler", _person("ann"))
    paths = [h["path"] for h in hits]
    assert f"{HOMES}/ann/letters/landlord.txt" in paths
    assert "/mnt/user/family/house/boiler-manual.pdf" in paths
    assert f"{HOMES}/bob/notes.txt" not in paths  # someone else's home
    assert f"{HOMES}/ann/.private/diary.txt" not in paths  # a hidden folder, as the name search
    first = next(h for h in hits if h["path"].endswith("landlord.txt"))
    assert first["found_by"] == "text" and "boiler" in first["snippet"] and cs.HIT_START not in first["snippet"]
    assert {"text": "boiler", "hit": True} in [{**p, "text": p["text"].lower()} for p in first["snippet_parts"]]


def test_kids_search_text_too_but_guests_do_not(index):
    assert cs.allowed(_person("kim", role="kid")) and not cs.allowed(_person("gus", role="guest"))
    assert not cs.allowed(None)
    with patch("backend.services.share_access.grants_for", lambda _u: []):
        hits = cs.find(index, [HOMES], "boiler", _person("kim", role="kid"))
    assert hits == []  # nothing of anyone else's


def test_the_folder_searched_limits_the_text_hits(index):
    hits = cs.find(index, ["/mnt/user/family"], "boiler", _admin())
    assert [h["path"] for h in hits] == ["/mnt/user/family/house/boiler-manual.pdf"]
    assert cs.find(index, ["/mnt/user/family"], "boiler service", _admin()) == []  # every word
    everything = cs.find(index, ["/"], "boiler", _admin())
    assert len(everything) == 3  # every home for an administrator (the hidden folder stays out)


def test_a_shared_folder_encrypted_as_a_whole_is_never_found_either(index, monkeypatch, tmp_path):
    from backend import encrypted_places

    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "places.json"))
    _add(index, "/mnt/user/secret/plan.txt", ["boiler plan"])  # as if it had slipped in
    assert any(h["path"] == "/mnt/user/secret/plan.txt" for h in cs.find(index, ["/"], "boiler", _admin()))
    encrypted_places.register("/mnt/user/secret", "zfs", "secret-1")
    assert all("/mnt/user/secret/" not in h["path"] for h in cs.find(index, ["/"], "boiler", _admin()))


def test_encrypted_folders_are_never_found_and_the_answer_says_so(index, monkeypatch):
    from backend.services import encrypted_index

    _add(index, "/mnt/encrypted/vault/tax.txt", ["boiler invoice"])  # as if it had slipped in
    assert all("/mnt/encrypted/" not in h["path"] for h in cs.find(index, ["/"], "boiler", _admin()))
    monkeypatch.setattr(encrypted_index, "folders", lambda: {"vault": {"share": "family", "people": ["ann"]}})
    assert cs.encrypted_in(["/mnt"], _person("ann")) is True
    assert cs.encrypted_in(["/mnt/encrypted/vault/sub"], _person("ann")) is True
    assert cs.encrypted_in(["/mnt"], _person("bob")) is False  # not on its list
    assert cs.encrypted_in(["/mnt/user/family"], _person("ann")) is False


def test_coverage_follows_the_folders_kib_reads():
    watched, excluded = ["/mnt/user/family"], ["/mnt/user/family/old"]
    assert cs.covered("/mnt/user/family/house", watched, excluded)
    assert not cs.covered("/mnt/user/family/old/x", watched, excluded)
    assert not cs.covered("/mnt/user/media", watched, excluded)
    assert not cs.covered("/mnt/encrypted/vault", ["/mnt"], [])
    assert cs.covered(None, watched, []) and not cs.covered(None, [], [])


def test_index_everyone_s_home_is_whether_kib_reads_the_homes_folder(monkeypatch):
    from backend import places

    monkeypatch.setattr(places, "homes_root", lambda: HOMES)
    assert cs.homes_in_index([HOMES + "/"]) and not cs.homes_in_index([HOMES + "/ann"])


def test_no_index_means_names_only(monkeypatch):
    monkeypatch.setattr(cs, "open_index", lambda: None)
    assert cs.search(["/mnt/user"], "boiler", _admin()) == ([], "none")


def test_a_damaged_index_answers_names_only(monkeypatch):
    class Broken:
        def execute(self, *_a):
            raise sqlite3.DatabaseError("malformed")

        def close(self):
            pass

    monkeypatch.setattr(cs, "open_index", lambda: Broken())
    assert cs.search(["/mnt/user"], "boiler", _admin()) == ([], "none")


def test_open_index_without_an_index(monkeypatch, tmp_path):
    from backend.services import rag_engine

    monkeypatch.setattr(rag_engine, "RAG_DB_PATH", str(tmp_path / "none.db"))
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    assert cs.open_index() is None


# --- the search route -------------------------------------------------------------------------


@pytest.fixture
def tree(tmp_path, index, monkeypatch):
    root = tmp_path / "family"
    (root / "house").mkdir(parents=True)
    (root / "house" / "boiler-manual.pdf").write_text("x")
    (root / "boiler room.jpg").write_text("x")
    _add(index, str(root / "house" / "boiler-manual.pdf"), ["reset the boiler"])
    _add(index, str(root / "house" / "invoice.txt"), ["the plumber fixed the boiler"])
    index.commit()

    class Lent:
        def execute(self, *a):
            return index.execute(*a)

        def close(self):
            pass

    monkeypatch.setattr(cs, "open_index", lambda: Lent())
    monkeypatch.setattr(cs, "watched_folders", lambda: ([str(root)], []))
    monkeypatch.setattr(search, "_asleep", lambda _r: False)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        yield root


def test_names_and_text_inside_puts_text_hits_first(client, auth_headers, tree):
    res = client.get(f"/api/fs/search?path={tree}&q=boiler&match=content", headers=auth_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    found = [(r["name"], r["found_by"]) for r in body["results"]]
    assert found[:2] == [("invoice.txt", "text"), ("boiler-manual.pdf", "text")] or found[:2] == [
        ("boiler-manual.pdf", "text"),
        ("invoice.txt", "text"),
    ]
    assert ("boiler room.jpg", "name") in found and len(found) == 3  # the manual only once
    assert body["match"] == "content"
    ti = body["text_index"]
    assert {k: ti[k] for k in ("state", "covered", "encrypted_skipped", "text_hits", "index_all_homes")} == {
        "state": "ready",
        "covered": True,
        "encrypted_skipped": False,
        "text_hits": 2,
        "index_all_homes": False,
    }
    assert ti["homes"].endswith("homes")
    invoice = next(r for r in body["results"] if r["name"] == "invoice.txt")
    assert invoice["dir"] == str(tree / "house") and any(p["hit"] for p in invoice["snippet_parts"])
    names = client.get(f"/api/fs/search?path={tree}&q=boiler", headers=auth_headers).json()
    assert names["match"] == "names" and "text_index" not in names
    assert sorted(r["name"] for r in names["results"]) == ["boiler room.jpg", "boiler-manual.pdf"]


def test_text_hits_page_and_filter_like_names(client, auth_headers, tree):
    first = client.get(f"/api/fs/search?path={tree}&q=boiler&match=content&limit=2", headers=auth_headers).json()
    assert first["more"] is True and first["total"] == 3
    rest = client.get(f"/api/fs/search?path={tree}&q=boiler&match=content&limit=2&offset=2", headers=auth_headers)
    assert rest.json()["text_index"]["text_hits"] == 2 and len(rest.json()["results"]) == 1
    docs = client.get(f"/api/fs/search?path={tree}&q=boiler&match=content&type=document", headers=auth_headers)
    assert all(r["name"].endswith((".pdf", ".txt")) for r in docs.json()["results"])


def test_guests_get_names_only(tree):
    with pytest.raises(Exception) as err:
        asyncio.run(search.fs_search(q="boiler", path=str(tree), match="content", principal=_person("gus", "guest")))
    assert getattr(err.value, "status_code", None) == 403


# --- the folders text search covers -----------------------------------------------------------


@pytest.fixture
def kib_folders(monkeypatch):
    calls = []
    state = {"watched": []}

    def fake_change(action, path):
        calls.append((action, path))
        if action == "add" and path not in state["watched"]:
            state["watched"].append(path)
        if action == "remove":
            state["watched"] = [w for w in state["watched"] if w != path]
        return "sleepy" in path

    from backend import places

    monkeypatch.setattr(cs, "change_folder", fake_change)
    monkeypatch.setattr(cs, "watched_folders", lambda: (list(state["watched"]), []))
    monkeypatch.setattr(places, "homes_root", lambda: HOMES)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", ["/mnt/user", "/mnt/encrypted"]):
        yield calls, state


def test_an_administrator_adds_a_folder_from_file_explorer(client, auth_headers, kib_folders):
    calls, _state = kib_folders
    res = client.post("/api/fs/content-index", json={"path": "/mnt/user/family/"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert calls == [("add", "/mnt/user/family")] and res.json()["covered"] is True
    assert res.json()["queued"] is False
    sleepy = client.post("/api/fs/content-index", json={"path": "/mnt/user/sleepy"}, headers=auth_headers)
    assert sleepy.json()["queued"] is True  # read once its disk is awake anyway
    got = client.get("/api/fs/content-index?path=/mnt/user/family/house", headers=auth_headers).json()
    assert got["covered"] and got["can_add"] and got["allowed"] and not got["index_all_homes"]


def test_encrypted_folders_cannot_be_added(client, auth_headers, kib_folders):
    calls, _state = kib_folders
    res = client.post("/api/fs/content-index", json={"path": "/mnt/encrypted/vault"}, headers=auth_headers)
    assert res.status_code == 400 and calls == []
    got = client.get("/api/fs/content-index?path=/mnt/encrypted/vault", headers=auth_headers).json()
    assert got["encrypted"] is True and got["covered"] is False


def test_index_everyone_s_home_is_off_until_turned_on(client, auth_headers, kib_folders):
    calls, _state = kib_folders
    assert client.get("/api/fs/content-index", headers=auth_headers).json()["index_all_homes"] is False
    on = client.put("/api/fs/content-index/settings", json={"index_all_homes": True}, headers=auth_headers)
    assert on.status_code == 200 and on.json()["index_all_homes"] is True
    off = client.put("/api/fs/content-index/settings", json={"index_all_homes": False}, headers=auth_headers)
    assert off.json()["index_all_homes"] is False
    assert calls == [("add", HOMES), ("remove", HOMES)]


def test_only_kib_managers_add_folders():
    assert content_index._may_manage(_admin())
    assert not content_index._may_manage(_person("ann"))
    state = content_index._state(None, _person("ann"))
    assert state["can_add"] is False and state["allowed"] is True


def test_folders_outside_storage_are_refused(client, auth_headers, kib_folders):
    calls, _state = kib_folders
    for bad in ("/etc", "relative/path"):
        res = client.post("/api/fs/content-index", json={"path": bad}, headers=auth_headers)
        assert res.status_code == 403
    assert calls == []


def test_a_folder_inside_a_forgotten_one_is_refused_with_its_name(client, auth_headers, monkeypatch):
    def refuse(_action, _path):
        raise cs.FolderRefused("Kib was told to forget /mnt/user/old, which holds this folder.")

    monkeypatch.setattr(cs, "change_folder", refuse)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", ["/mnt/user"]):
        res = client.post("/api/fs/content-index", json={"path": "/mnt/user/old/x"}, headers=auth_headers)
    assert res.status_code == 400 and "/mnt/user/old" in res.text


# --- change_folder: the same rules as Kib's folder settings ------------------------------------


class FakeRag:
    def __init__(self, watched=(), excluded=(), enabled=True):
        self.cfg = {
            "watched_paths": list(watched),
            "excluded_paths": list(excluded),
            "enabled": enabled,
            "auto_learn_on_spinup": True,
            "respect_standby": True,
        }
        self.queued, self.unqueued, self.synced = [], [], []

    def get_config(self):
        return dict(self.cfg)

    def update_config(self, updates):
        self.cfg.update(updates)
        return dict(self.cfg)

    def enqueue_deferred_path(self, path, reason="", priority=1):
        self.queued.append(path)

    def remove_deferred_path(self, path):
        self.unqueued.append(path)

    def is_within_learning_schedule(self):
        return (True, "")

    def start_background_sync(self, **kw):
        self.synced.append(kw["paths"])


@pytest.fixture
def rag(monkeypatch):
    import backend.services.rag_engine as engine
    import backend.services.rag_standby as standby

    fake = FakeRag(watched=["/mnt/user/media"], excluded=["/mnt/user/family", "/mnt/user/old"])
    monkeypatch.setattr(engine, "get_rag_engine", lambda: fake)
    monkeypatch.setattr(standby, "is_backing_disk_in_standby", lambda p: "sleepy" in p)
    return fake


def test_adding_a_forgotten_folder_again_takes_it_off_the_forgotten_list(rag):
    assert cs.change_folder("add", "/mnt/user/family") is False
    assert rag.cfg["watched_paths"] == ["/mnt/user/media", "/mnt/user/family"]
    assert rag.cfg["excluded_paths"] == ["/mnt/user/old"]
    assert rag.synced == []  # never read in tests
    with pytest.raises(cs.FolderRefused, match="/mnt/user/old"):
        cs.change_folder("add", "/mnt/user/old/letters")


def test_a_folder_on_a_sleeping_disk_waits_and_removing_takes_it_off(rag):
    assert cs.change_folder("add", "/mnt/user/sleepy") is True
    assert rag.queued == ["/mnt/user/sleepy"]
    cs.change_folder("add", "/mnt/user/media")  # already there: listed once
    assert rag.cfg["watched_paths"].count("/mnt/user/media") == 1
    assert cs.change_folder("remove", "/mnt/user/sleepy") is False
    assert "/mnt/user/sleepy" not in rag.cfg["watched_paths"] and rag.unqueued == ["/mnt/user/sleepy"]


def test_read_soon_only_when_kib_may(monkeypatch):
    import backend.settings as settings

    monkeypatch.setattr(settings, "test_mode", lambda: False)
    on, off = FakeRag(), FakeRag(enabled=False)
    cs._read_soon(on, on.cfg, "/mnt/user/a")
    cs._read_soon(off, off.cfg, "/mnt/user/a")
    assert on.synced == [["/mnt/user/a"]] and off.synced == []
