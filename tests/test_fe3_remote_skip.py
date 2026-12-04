"""Text search, Kib's index and live folders (ADR 0019/0020) leave cloud folders and other servers
(ADR 0021) alone: nothing is added, read, looked up or followed there, so indexing never pulls
files over the internet or from another server."""

import sqlite3
from unittest.mock import patch

import pytest

from backend import config
from backend.api import media
from backend.api.files import live, search
from backend.auth import AuthenticatedPrincipal
from backend.services import content_search as cs
from backend.services import live_folders, rag_schema
from backend.services.rag_engine import RagSearchEngine
from backend.services.rag_engine_indexing import left_out, refused_root


def _admin():
    return AuthenticatedPrincipal(username="admin", role_id="superadmin", scopes=["*"], is_admin=True)


@pytest.fixture
def remotes(tmp_path, monkeypatch):
    root = tmp_path / "remotes"
    (root / "gdrive" / "docs").mkdir(parents=True)
    (root / "gdrive" / "docs" / "boiler.txt").write_text("the boiler manual, in the cloud\n")
    monkeypatch.setattr(config, "REMOTES_PATH", str(root))
    search._SEARCH_CACHE.clear()
    yield root
    search._SEARCH_CACHE.clear()


def test_left_out_and_refused_roots(remotes):
    assert left_out(f"{remotes}/gdrive/docs") and left_out(str(remotes))
    assert not left_out("/mnt/user/family")
    refused = refused_root(f"{remotes}/gdrive", {"excluded_paths": []})
    assert refused and refused["status"] == "remote" and refused["indexed_files"] == 0
    assert refused_root("/mnt/user/family", {"excluded_paths": []}) is None
    forgotten = refused_root("/mnt/user/old/x", {"excluded_paths": ["/mnt/user/old"]})
    assert forgotten and forgotten["status"] == "excluded"


def test_kib_never_reads_a_cloud_folder_or_walks_into_one(remotes, tmp_path, monkeypatch):
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    try:
        res = engine.index_directory(f"{remotes}/gdrive", respect_standby=False)
        assert res["status"] == "remote" and res["indexed_files"] == 0
        # a folder Kib reads that holds the folder of remotes: the walk steps over it
        home = tmp_path / "library"
        home.mkdir()
        (home / "note.txt").write_text("the boiler at home\n")
        monkeypatch.setattr(config, "REMOTES_PATH", str(home / "clouds"))
        (home / "clouds" / "gdrive").mkdir(parents=True)
        (home / "clouds" / "gdrive" / "far.txt").write_text("the boiler far away\n")
        engine.index_directory(str(home), respect_standby=False)
        conn = sqlite3.connect(tmp_path / "rag.db")
        try:
            paths = [r[0] for r in conn.execute("SELECT canonical_path FROM indexed_files")]
        finally:
            conn.close()
        assert paths == [str(home / "note.txt")]
    finally:
        engine.close()


def test_a_cloud_folder_is_never_looked_up_in_the_index(remotes, tmp_path):
    conn = sqlite3.connect(str(tmp_path / "idx.db"))
    conn.executescript(rag_schema.INDEX)
    asked = []

    class Spy:
        def execute(self, *a):
            asked.append(a)
            return conn.execute(*a)

    assert cs.find(Spy(), [f"{remotes}/gdrive"], "boiler", _admin()) == []
    assert asked == []  # not even asked
    assert cs._shown(f"{remotes}/gdrive/docs/boiler.txt", ["/"]) is False  # a row that slipped in stays out
    assert cs.covered(f"{remotes}/gdrive", [str(remotes)], []) is False
    conn.close()


def test_a_cloud_folder_cannot_be_added_to_the_text_index(client, auth_headers, remotes, monkeypatch):
    called = []
    monkeypatch.setattr(cs, "change_folder", lambda action, path: called.append((action, path)))
    monkeypatch.setattr(cs, "watched_folders", lambda: ([], []))
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", ["/mnt/user", str(remotes)]):
        res = client.post("/api/fs/content-index", json={"path": f"{remotes}/gdrive"}, headers=auth_headers)
        assert res.status_code == 400 and "Cloud folders" in res.text and called == []
        got = client.get(f"/api/fs/content-index?path={remotes}/gdrive", headers=auth_headers).json()
    assert got["remote"] is True and got["covered"] is False


def test_change_folder_refuses_clouds_but_may_take_one_off(remotes, monkeypatch):
    import backend.services.rag_engine as engine

    class Rag:
        cfg = {"watched_paths": [f"{remotes}/gdrive"], "excluded_paths": []}

        def get_config(self):
            return dict(self.cfg)

        def update_config(self, updates):
            self.cfg = {**self.cfg, **updates}
            return self.cfg

        def remove_deferred_path(self, path):
            pass

    rag = Rag()
    monkeypatch.setattr(engine, "get_rag_engine", lambda: rag)
    with pytest.raises(cs.FolderRefused, match="Cloud folders"):
        cs.change_folder("add", f"{remotes}/gdrive/docs")
    assert cs.change_folder("remove", f"{remotes}/gdrive") is False  # one that slipped in can still go
    assert rag.cfg["watched_paths"] == []


def test_searching_inside_a_cloud_folder_finds_names_only(client, auth_headers, remotes, monkeypatch):
    from backend.services import remote_search

    monkeypatch.setattr(
        remote_search,
        "search",
        lambda root, q, rec: ([{"name": "boiler.txt", "path": f"{root}/docs/boiler.txt", "is_dir": False}], None),
    )
    monkeypatch.setattr(cs, "search", lambda *a: pytest.fail("the index was asked about a cloud folder"))
    monkeypatch.setattr(cs, "watched_folders", lambda: ([str(remotes)], []))
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(remotes)]):
        res = client.get(f"/api/fs/search?path={remotes}/gdrive&q=boiler&match=content", headers=auth_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert [(r["name"], r["found_by"]) for r in body["results"]] == [("boiler.txt", "name")]
    assert body["text_index"]["remote"] is True and body["text_index"]["covered"] is False


def test_kib_settings_refuse_the_folder_of_remotes_itself(remotes):
    with pytest.raises(Exception) as err:
        media._not_a_cloud(str(remotes), "watched_paths")
    assert getattr(err.value, "status_code", None) == 400
    media._not_a_cloud(str(remotes), "excluded_paths")


def test_a_cloud_folder_is_never_followed(remotes, monkeypatch):
    monkeypatch.setattr(live_folders, "disk_asleep", lambda p: False)
    monkeypatch.setattr(live, "check_user_path_access", lambda *a, **k: None)
    monkeypatch.setattr(live, "resolve_within", lambda *a: pytest.fail("a cloud folder was resolved"))
    monkeypatch.setattr(live_folders.LIVE, "watch", lambda *a: pytest.fail("a cloud folder was watched"))
    got = live._follow(f"{remotes}/gdrive/docs", "win-12345678", _admin())
    assert got == {"live": False, "reason": "remote", "note": None}
