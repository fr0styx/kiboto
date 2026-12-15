"""Photos' Look-alikes (D3): the sets a page at a time, each photo with what the grid knows of it and
whether the person may move it, the one to keep suggested, and the sets a person hid left out."""

import shutil
from types import SimpleNamespace

import pytest

from backend import config
from backend.services import photo_alike, photo_library, photo_settings
from backend.services.rag_engine import RagSearchEngine

SET_A, SET_B, SET_C = "a" * 16, "b" * 16, "c" * 16


def _f(file_id, path, size, mtime_ns=1_000):
    return {"file_id": file_id, "path": path, "name": path.rsplit("/", 1)[1], "size": size, "mtime_ns": mtime_ns}


def _groups():
    return [
        {
            "kind": "photo",
            "id": SET_A,
            "wasted_bytes": 900,
            "files": [_f(1, "/mnt/user/photos/a.jpg", 1000), _f(2, "/mnt/user/backup/a.jpg", 900)],
        },
        {
            "kind": "photo",
            "id": SET_B,
            "wasted_bytes": 500,
            "files": [_f(3, "/mnt/user/photos/b.jpg", 600), _f(4, "/mnt/user/locked/b.jpg", 500)],
        },
        {
            "kind": "photo",
            "id": SET_C,
            "wasted_bytes": 100,
            "files": [_f(5, "/mnt/user/photos/c.jpg", 200), _f(6, "/mnt/user/photos/c2.jpg", 100)],
        },
    ]


class Engine:
    def __init__(self):
        self.asked = []

    def duplicates(self, principal, limit, kind=None, offset=0, skip=(), **_kw):
        """As rag_engine_search.duplicates pages and leaves out (tested on a real index below)."""
        self.asked.append((limit, kind, offset, set(skip)))
        groups = [g for g in _groups() if g["id"] not in skip]
        return {
            "groups": groups[offset : offset + limit],
            "total_groups": len(groups),
            "wasted_bytes": sum(g["wasted_bytes"] for g in groups),
            "hidden": 3 - len(groups),
        }


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def index(monkeypatch):
    """What the grid knows of each photo: a bigger picture for the backup copy of a.jpg."""
    sizes = {2: (4000, 3000)}

    def details(ids, principal, sleep=None, **_kw):
        return {
            i: {
                "width": sizes.get(i, (2000, 1500))[0],
                "height": sizes.get(i, (2000, 1500))[1],
                "taken_at": "2025-07-12T10:21:00",
                "thumb": True,
                "thumb_edge": 512,
                "asleep": i == 3,
            }
            for i in ids
        }

    monkeypatch.setattr(photo_library, "details", details)
    monkeypatch.setattr(
        photo_alike, "indexed_path_checker", lambda principal, write=False, **_kw: lambda p: "/locked/" not in p
    )


def test_the_suggested_one_has_the_most_pixels_then_is_oldest_then_largest():
    a = {"path": "/x/a.jpg", "size": 10, "width": 100, "height": 100, "taken_at": "2024-01-01T00:00:00"}
    b = {"path": "/x/b.jpg", "size": 5, "width": 200, "height": 100, "taken_at": "2025-01-01T00:00:00"}
    assert photo_alike.suggested([a, b]) == "/x/b.jpg"  # more pixels wins over older
    b["width"] = 100
    assert photo_alike.suggested([a, b]) == "/x/a.jpg"  # same pixels: the older camera date
    c = {"path": "/x/c.jpg", "size": 50, "width": 100, "height": 100, "mtime_ns": 1}
    assert photo_alike.suggested([b, c]) == "/x/b.jpg"  # a camera date counts before none
    d = {**a, "path": "/x/d.jpg", "size": 99}
    assert photo_alike.suggested([a, d]) == "/x/d.jpg"  # all else the same: the larger file


def test_a_page_says_what_the_grid_knows_and_who_may_move(data_dir, index):
    engine = Engine()
    who = SimpleNamespace(username="Sam")
    page = photo_alike.page(engine, who, 0, 2)
    assert engine.asked == [(2, "photo", 0, set())]
    assert [g["id"] for g in page["groups"]] == [SET_A, SET_B]
    assert (page["total_groups"], page["wasted_bytes"], page["hidden"], page["offset"]) == (3, 1500, 0, 0)
    a, b = page["groups"]
    assert a["keep"] == "/mnt/user/backup/a.jpg"  # the larger picture, though the smaller file
    first = a["files"][0]
    assert {k: first[k] for k in ("width", "height", "taken_at", "thumb", "thumb_edge", "asleep", "may_move")} == {
        "width": 2000,
        "height": 1500,
        "taken_at": "2025-07-12T10:21:00",
        "thumb": True,
        "thumb_edge": 512,
        "asleep": False,
        "may_move": True,
    }
    assert first["size"] == 1000 and first["mtime_ns"] == 1_000  # the old fields stay
    assert [f["may_move"] for f in b["files"]] == [True, False]
    assert b["files"][0]["asleep"] is True
    assert [g["id"] for g in photo_alike.page(engine, who, 2, 2)["groups"]] == [SET_C]


def test_sets_a_person_hid_stay_hidden_from_them_alone(data_dir, index):
    assert photo_settings.mark_not_alike("Sam", SET_B) == 1
    engine = Engine()
    page = photo_alike.page(engine, SimpleNamespace(username="sam"), 0, 30)
    assert engine.asked == [(30, "photo", 0, {SET_B})]
    assert [g["id"] for g in page["groups"]] == [SET_A, SET_C]
    assert (page["total_groups"], page["wasted_bytes"], page["hidden"]) == (2, 1000, 1)
    other = photo_alike.page(Engine(), SimpleNamespace(username="alex"), 0, 30)
    assert other["total_groups"] == 3 and other["hidden"] == 0
    assert photo_settings.mark_not_alike("sam", SET_B, hidden=False) == 0  # the toast's Undo
    assert photo_settings.not_alike("sam") == set()


def test_the_hidden_list_keeps_the_newest_and_goes_with_the_person(data_dir, monkeypatch):
    monkeypatch.setattr(photo_settings, "MAX_NOT_ALIKE", 2)
    for set_id in (SET_A, SET_B, SET_C, SET_C):
        photo_settings.mark_not_alike("den", set_id)
    assert photo_settings.not_alike("den") == {SET_B, SET_C}
    photo_settings.save_prefs("den", {"square": True})
    photo_settings.forget_person("Den")
    assert photo_settings.not_alike("den") == set()
    assert photo_settings.prefs("den")["square"] is False


def test_a_broken_hidden_file_hides_nothing(data_dir):
    (data_dir / "photo_not_alike.json").write_text('{"ana": "not a list"}')
    assert photo_settings.not_alike("ana") == set()
    assert photo_settings.mark_not_alike("ana", SET_A) == 1


def test_the_hide_route_is_the_persons_own(client, auth_headers, data_dir):
    r = client.post("/api/photos/look-alikes/hide", json={"id": SET_A}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"status": "ok", "hidden": 1}
    r = client.post("/api/photos/look-alikes/hide", json={"id": SET_A, "hidden": False}, headers=auth_headers)
    assert r.json()["hidden"] == 0
    assert client.post("/api/photos/look-alikes/hide", json={"id": "../x"}, headers=auth_headers).status_code == 422


def test_the_duplicates_route_pages_photos(client, auth_headers, data_dir, index, monkeypatch):
    monkeypatch.setattr("backend.api.media.get_rag_engine", lambda: Engine())
    r = client.get("/api/media/duplicates?kind=photo&offset=1&limit=1", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [g["id"] for g in body["groups"]] == [SET_B] and body["total_groups"] == 3 and body["offset"] == 1
    assert body["groups"][0]["keep"] == "/mnt/user/photos/b.jpg"


@pytest.mark.usefixtures("search_as_system")
def test_the_index_pages_its_sets_and_leaves_out_those_skipped(tmp_path):
    root = tmp_path / "library"
    for name, text in (("a.txt", "Alpha " * 400), ("b.txt", "Beta " * 200)):
        (root / "one").mkdir(parents=True, exist_ok=True)
        (root / "one" / name).write_text(text)
        (root / "two").mkdir(exist_ok=True)
        shutil.copy2(root / "one" / name, root / "two" / name)
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    try:
        engine.index_directory(str(root), respect_standby=False, max_files=0)
        every = engine.duplicates(kind="file")
        assert every["total_groups"] == 2 and every["hidden"] == 0
        big, small = every["groups"]  # the most space to free first
        assert big["wasted_bytes"] > small["wasted_bytes"]
        second = engine.duplicates(limit=1, kind="file", offset=1)
        assert [g["id"] for g in second["groups"]] == [small["id"]] and second["total_groups"] == 2
        left = engine.duplicates(kind="file", skip={big["id"]})
        assert [g["id"] for g in left["groups"]] == [small["id"]]
        assert (left["total_groups"], left["wasted_bytes"], left["hidden"]) == (1, small["wasted_bytes"], 1)
    finally:
        engine.close()
