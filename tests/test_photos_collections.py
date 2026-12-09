"""Photos' Library and Collections: Favourites (the viewer's star) from the index alone, the Library's
status line while Kib reads, and the per-person Memories switch."""

import pytest

from backend.services import kib_favorites, photo_folders, photo_library, photo_settings, rag_engine
from tests.test_photos_app import _login, _person, lib, places, private_is_hidden  # noqa: F401 (fixtures)


@pytest.fixture
def stars(tmp_path, monkeypatch):
    monkeypatch.setattr(kib_favorites, "_file", lambda: str(tmp_path / "kib_favorites.json"))


@pytest.fixture
def prefs_file(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_prefs_file", lambda: str(tmp_path / "photo_prefs.json"))


class _Kib:
    def __init__(self, state="running", where="", queue=(), broken=False):
        self.state, self.where, self.queue, self.broken = state, where, list(queue), broken

    def get_sync_progress(self):
        if self.broken:
            raise RuntimeError("busy")
        return {"state": self.state, "current_path": self.where, "indexed_files": 7}

    def get_deferred_queue(self):
        return [{"path": p} for p in self.queue]


# ---------- Favourites ----------


def test_favourites_are_the_persons_starred_photos_that_their_library_shows(lib, private_is_hidden, stars):
    _engine, root = lib
    ann, bob = _person("ann"), _person("bob")
    assert photo_library.favourite_count(ann) == 0 and photo_library.favourites(ann)["total"] == 0
    for p in (root / "rome.jpg", root / "secret" / "diary.jpg", root / "notes.txt"):
        kib_favorites.toggle(ann, str(p))
        kib_favorites.toggle(bob, str(p))
    # a starred file that is no photo in the index never shows; the secret folder only to ann
    assert photo_library.favourite_count(ann) == 2 and photo_library.favourite_count(bob) == 1
    page = photo_library.favourites(bob)
    assert [i["path"] for d in page["days"] for i in d["items"]] == [str(root / "rome.jpg")]
    assert page["days"][0]["items"][0]["thumb"]  # from the index's small copy
    assert photo_library.favourites(ann, 1, 1)["next_offset"] is None
    assert photo_library.favourite_count(_person("carl")) == 0  # one list per person


def test_the_favourites_route_and_the_overviews_count_and_status(client, auth_headers, lib, stars, monkeypatch):
    _engine, root = lib
    ov = client.get("/api/photos/overview", headers=auth_headers).json()
    assert ov["favourites"] == 0 and ov["reading"] == {"state": "idle", "files": 0, "waiting": 0}
    me = client.get("/api/auth/me", headers=auth_headers).json()
    kib_favorites.toggle(_person(me.get("username") or me["user"]["username"]), str(root / "beach.jpg"))
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _Kib(where=str(root / "kid" / "party.jpg")))
    ov = client.get("/api/photos/overview", headers=auth_headers).json()
    assert ov["favourites"] == 1
    assert ov["reading"] == {"state": "reading", "files": 7, "waiting": 0, "folder": "kid"}  # an admin's view
    fav = client.get("/api/photos/favourites", headers=auth_headers).json()
    assert fav["total"] == 1 and fav["days"][0]["date"] == "2021-06-01"

    kid = _login(client, "phbkid", "kid")
    seen = client.get("/api/photos/overview", headers=kid).json()
    assert seen["favourites"] == 0 and "folder" not in seen["reading"]  # a folder's name stays with admins
    assert client.get("/api/photos/favourites", headers=kid).json()["total"] == 0


def test_no_index_means_no_favourites_counted(client, auth_headers, tmp_path, monkeypatch):
    monkeypatch.setattr(photo_library, "overview", lambda p: {"index": False, "photos": 0})
    called = []
    monkeypatch.setattr(photo_library, "favourite_count", lambda p: called.append(p) or 9)
    assert client.get("/api/photos/overview", headers=auth_headers).json()["favourites"] == 0
    assert called == []


# ---------- the status line ----------


def test_the_status_line_says_what_kib_reads_and_names_the_folder_to_admins_only(monkeypatch):
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    assert photo_folders.reading(True) == {"state": "idle", "files": 0, "waiting": 0}
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _Kib(where="/mnt/user/Photos/2024 Trip/img_1.jpg"))
    assert photo_folders.reading(True)["folder"] == "2024 Trip"
    assert "folder" not in photo_folders.reading(False)
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _Kib(where="/mnt/user/Photos/Garden/"))
    assert photo_folders.reading(True) == {"state": "reading", "files": 7, "waiting": 0, "folder": "Garden"}
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _Kib(state="idle", where="/a/b.jpg", queue=["/x", "/y"]))
    assert photo_folders.reading(True) == {"state": "waiting", "files": 7, "waiting": 2}  # not reading: no folder
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _Kib(broken=True))
    assert photo_folders.reading(True) == {"state": "idle", "files": 0, "waiting": 0}


# ---------- the Memories switch ----------


def test_memories_are_on_by_default_and_each_person_may_turn_them_off(prefs_file):
    assert photo_settings.DEFAULTS["memories"] is True and photo_settings.prefs("ann")["memories"] is True
    assert photo_settings.save_prefs("ann", {"memories": False})["memories"] is False
    assert photo_settings.prefs("bob")["memories"] is True  # one person's choice only
    assert photo_settings.clean_prefs({"memories": "no"})["memories"] is True  # not a yes or no: the default


def test_the_memories_switch_through_the_route(client, auth_headers, prefs_file):
    off = client.put("/api/photos/settings/me", json={"memories": False}, headers=auth_headers)
    assert off.status_code == 200 and off.json()["me"]["memories"] is False
    assert client.get("/api/photos/settings", headers=auth_headers).json()["me"]["memories"] is False
