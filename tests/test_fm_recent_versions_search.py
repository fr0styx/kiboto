"""FM-1: a person's recent files, whether a file has earlier versions (without waking a disk),
and search pages with filters."""

import os
import time
from unittest.mock import patch

import pytest

from backend import db
from backend.api import file_versions as versions_api
from backend.api.files import recent, search
from backend.auth import AuthenticatedPrincipal
from backend.services import file_activity, file_versions


@pytest.fixture(autouse=True)
def _fresh():
    db.init_db()
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")
    recent._OPENED.clear()
    file_versions._AVAILABLE.clear()
    search._SEARCH_CACHE.clear()
    yield
    recent._OPENED.clear()
    search._SEARCH_CACHE.clear()


def _person(name):
    return AuthenticatedPrincipal(username=name, role_id="share_user", scopes=["shares:read"], is_admin=False)


def _admin():
    return AuthenticatedPrincipal(username="admin", role_id="superadmin", scopes=["*"], is_admin=True)


# --- recent files -----------------------------------------------------------------------------


@pytest.fixture
def homes_at_mnt_user(monkeypatch):
    from backend import places

    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/user/homes")


def test_recent_is_the_persons_own_newest_first(homes_at_mnt_user):
    bob, ann = _person("bob"), _person("ann")
    home = "/mnt/user/homes/bob"
    file_activity.record("upload", f"{home}/a.jpg", bob)
    file_activity.record("rename", f"{home}/b.txt", bob, target=f"{home}/c.txt")
    file_activity.record("upload", "/mnt/user/homes/ann/secret.pdf", ann)  # someone else's
    file_activity.record("delete", f"{home}/gone.txt", bob)
    file_activity.record("move", f"{home}/a.jpg", bob, target=f"{home}/Photos")
    file_activity.record("extract", f"{home}/z.zip", bob, target=f"{home}/unzipped")
    recent.note_opened("bob", f"{home}/notes.md")
    items = recent.recent_for(bob, 50)
    assert [(i["path"], i["action"]) for i in items] == [
        (f"{home}/notes.md", "opened"),
        (f"{home}/unzipped", "created"),
        (f"{home}/Photos/a.jpg", "moved"),  # where it is now; the upload's old place is left out
        (f"{home}/c.txt", "moved"),
    ]
    assert items[0]["name"] == "notes.md" and items[0]["ts"] >= items[1]["ts"]
    # a folder is said where the action shows it; a move does not, so the page leaves it open
    assert [i.get("is_dir") for i in items] == [False, True, None, None]
    assert len(recent.recent_for(bob, 2)) == 2


def test_recent_leaves_out_what_the_person_may_no_longer_open(homes_at_mnt_user):
    bob = _person("bob")
    file_activity.record("upload", "/mnt/user/family/trip.jpg", bob)
    file_activity.record("upload", "/mnt/user/homes/bob/mine.jpg", bob)
    with patch("backend.services.share_access.grants_for", lambda _u: []):  # the family share was taken away
        assert [i["name"] for i in recent.recent_for(bob, 50)] == ["mine.jpg"]


def test_opening_a_file_adds_it_for_that_person_only(client, auth_headers, tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    (root / "film.mkv").write_text("f")
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        assert (
            client.post("/api/fs/recent", json={"path": str(root / "film.mkv")}, headers=auth_headers).status_code
            == 200
        )
        got = client.get("/api/fs/recent?limit=5", headers=auth_headers).json()
    first = got["items"][0]
    assert (first["path"], first["name"], first["action"]) == (str(root / "film.mkv"), "film.mkv", "opened")
    assert recent.recent_for(_person("bob"), 5) == []
    for i in range(recent.OPENED_PER_PERSON + 5):
        recent.note_opened("admin", f"/x/{i}")
    assert len(recent._OPENED["admin"]) == recent.OPENED_PER_PERSON  # bounded
    recent.note_opened("", "/x/nobody")
    assert "" not in recent._OPENED


# --- previous versions ------------------------------------------------------------------------


def test_versions_available_is_cheap_and_remembered(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    (root / "doc.odt").write_text("now")
    calls = []

    def listing(path):
        calls.append(path)
        return [{"id": "zfs:a"}, {"id": "zfs:b"}]

    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
        patch.object(file_versions, "list_versions", listing),
        patch("backend.api.files.browse.folder_asleep", lambda _p: False),
    ):
        first = versions_api.versions_available(str(root / "doc.odt"), _admin())
        again = versions_api.versions_available(str(root / "doc.odt"), _admin())
    assert first == again == {"available": True, "count": 2, "state": "ok"}
    assert len(calls) == 1


def test_versions_on_a_sleeping_disk_are_not_looked_for(tmp_path):
    root = tmp_path / "share"
    root.mkdir()

    def no_look(_path):
        raise AssertionError("the sleeping disk was read")

    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
        patch.object(file_versions, "list_versions", no_look),
        patch("backend.api.files.browse.folder_asleep", lambda _p: True),
    ):
        got = versions_api.versions_available(str(root / "doc.odt"), _admin())
    assert got == {"available": False, "count": 0, "state": "asleep"}


def test_remembered_version_counts_are_bounded(monkeypatch):
    monkeypatch.setattr(file_versions, "AVAILABLE_KEPT", 2)
    monkeypatch.setattr(file_versions, "list_versions", lambda _p: [])
    for name in ("/a", "/b", "/c"):
        assert file_versions.count_versions(name) == 0
    assert len(file_versions._AVAILABLE) == 2


# --- search -----------------------------------------------------------------------------------


@pytest.fixture
def files(tmp_path):
    root = tmp_path / "share"
    (root / "trip").mkdir(parents=True)
    (root / "trip" / "beach.jpg").write_bytes(b"j" * 5000)
    (root / "trip" / "beach.mp4").write_bytes(b"v" * 100)
    (root / "trip" / "beach notes.txt").write_text("t")
    (root / "beach house").mkdir()
    old = root / "trip" / "old beach.jpg"
    old.write_bytes(b"o" * 10)
    os.utime(old, (time.time() - 90 * 86400, time.time() - 90 * 86400))
    return root


def _search(client, headers, root, query):
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
        patch.object(search, "_asleep", lambda _r: False),
    ):
        res = client.get(f"/api/fs/search?path={root}{query}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_search_filters_and_folder_of_each_result(client, auth_headers, files):
    photos = _search(client, auth_headers, files, "&q=beach&type=photo")
    assert sorted(r["name"] for r in photos["results"]) == ["beach.jpg", "old beach.jpg"]
    assert photos["results"][0]["dir"] == str(files / "trip") and photos["items"] == photos["results"]
    assert [r["name"] for r in _search(client, auth_headers, files, "&q=beach&type=folder")["results"]] == [
        "beach house"
    ]
    week = _search(client, auth_headers, files, f"&q=beach&type=photo&modified_after={time.time() - 7 * 86400}")
    assert [r["name"] for r in week["results"]] == ["beach.jpg"]
    dated = _search(client, auth_headers, files, "&q=beach&type=photo&modified_after=2000-01-01")
    assert dated["total"] == 2
    big = _search(client, auth_headers, files, "&q=beach&size_min=1000")
    assert [r["name"] for r in big["results"]] == ["beach.jpg"]
    small = _search(client, auth_headers, files, "&q=beach&size_max=200")
    assert "beach house" not in [r["name"] for r in small["results"]]  # a size filter is for files
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(files)]):
        bad = client.get(f"/api/fs/search?path={files}&q=beach&modified_after=last-tuesday", headers=auth_headers)
    assert bad.status_code == 422


def test_search_pages_say_whether_there_is_more(client, auth_headers, files):
    first = _search(client, auth_headers, files, "&q=beach&limit=2")
    assert first["total"] == 5 and first["more"] is True
    last = _search(client, auth_headers, files, "&q=beach&limit=2&offset=4")
    assert last["more"] is False and len(last["results"]) == 1


def test_a_filter_alone_finds_without_words(client, auth_headers, files):
    assert sorted(r["name"] for r in _search(client, auth_headers, files, "&type=video")["results"]) == ["beach.mp4"]
    assert _search(client, auth_headers, files, "")["results"] == []  # nothing asked, nothing found


def test_search_scope_everywhere_ignores_the_folder(client, auth_headers, files):
    asked = []

    def index(root, query, recursive, principal):  # what the index knows: every folder, no disk read
        asked.append(root)
        return [{"name": "beach house", "path": str(files / "beach house"), "is_dir": True, "size": 0, "mtime": 0}]

    def names(scope):
        with (
            patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(files)]),
            patch.object(search, "_asleep", lambda _r: False),
            patch.object(search, "_index_hits", index),
        ):
            res = client.get(f"/api/fs/search?q=beach&scope={scope}&path={files / 'trip'}", headers=auth_headers)
        assert res.status_code == 200, res.text
        return res.json()

    assert "beach house" not in [r["name"] for r in names("here")["results"]]  # below the folder only
    assert asked == []  # an awake folder is read, not the index
    found = names("everywhere")
    assert "beach house" in [r["name"] for r in found["results"]]
    assert found["partial"] == "index" and asked == [str(files)]


def test_search_everywhere_reads_no_folder(client, auth_headers, files):
    """Everywhere is answered by the index alone: no folder is listed, so no drive wakes (filesui-a)."""

    def no_walk(*a, **k):
        raise AssertionError("a folder was read for a search of everywhere")

    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(files)]),
        patch.object(search, "_asleep", lambda _r: False),
        patch.object(search, "_walk", no_walk),
        patch.object(search, "_index_hits", lambda *a: []),
    ):
        res = client.get("/api/fs/search?q=beach&scope=everywhere", headers=auth_headers)
    assert res.status_code == 200 and res.json()["results"] == [] and res.json()["partial"] == "index"
