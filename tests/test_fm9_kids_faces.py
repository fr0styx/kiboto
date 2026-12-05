"""OS9-FILESMEDIA-14 and -24: a kid allowed in People is allowed as that account, not by a name a
new kid can take over; an account that becomes a kid has its faces forgotten; people left without
faces go before new faces are grouped."""

import sqlite3

import pytest

from backend import config
from backend.services import photo_faces, photo_index

KID = {"username": "kiddo", "id": "u-1", "home": "/s/homes/kiddo"}


@pytest.fixture
def household(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    accounts = [dict(KID)]
    monkeypatch.setattr(photo_faces, "kids", lambda: [dict(a) for a in accounts])
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    return accounts


def test_an_allowed_name_taken_by_a_new_account_is_not_allowed(household):
    photo_faces.save_settings(True, ["kiddo"])
    assert photo_faces.blocked_kids() == []
    household[0]["id"] = "u-2"  # the kid was removed and another made with the same name
    assert [k["username"] for k in photo_faces.blocked_kids()] == ["kiddo"]
    photo_faces.save_settings(None, ["kiddo"])  # allowed again, as the new account
    assert photo_faces.blocked_kids() == []
    photo_faces.save_settings(False, None)  # other changes keep whom the name stands for
    household[0]["id"] = "u-3"
    assert [k["username"] for k in photo_faces.blocked_kids()] == ["kiddo"]


def test_a_list_saved_before_accounts_were_kept_is_honoured(household, tmp_path):
    (tmp_path / "photo_faces.json").write_text('{"enabled": true, "kids_allowed": ["kiddo"], "gen": 1}')
    assert photo_faces.blocked_kids() == []


def _index(rows):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, owner_username TEXT);"
        "CREATE TABLE photo_faces (face_id INTEGER PRIMARY KEY, file_id INTEGER, person_id INTEGER);"
    )
    for i, (path, owner, has_face) in enumerate(rows, 1):
        conn.execute("INSERT INTO indexed_files VALUES (?, ?, ?)", (i, path, owner))
        if has_face:
            conn.execute("INSERT INTO photo_faces (file_id) VALUES (?)", (i,))
    return conn


def test_faces_of_a_kid_not_allowed_are_forgotten_once(household, monkeypatch):
    forgotten = []
    monkeypatch.setattr(photo_faces, "forget_kids", lambda kids: forgotten.append([k["username"] for k in kids]))
    monkeypatch.setattr(photo_faces, "_engine", lambda: None)
    rows = [("/s/homes/kiddo/a.jpg", "kiddo", True), ("/s/family/b.jpg", "mum", True)]
    monkeypatch.setattr(photo_index, "_conn", lambda _e: _index(rows))
    photo_faces._forget_blocked({"enabled": True, "kids_allowed": []})
    assert forgotten == [["kiddo"]]
    rows[0] = ("/s/homes/kiddo/a.jpg", "kiddo", False)  # nothing of theirs is left: nothing to do
    photo_faces._forget_blocked({"enabled": True, "kids_allowed": []})
    assert forgotten == [["kiddo"]]
    monkeypatch.setattr(photo_index, "_conn", lambda _e: pytest.fail("the index was opened"))
    photo_faces._forget_blocked({"enabled": True, "kids_allowed": ["kiddo"]})  # allowed: not even asked


def test_start_forgets_before_it_reads(household, monkeypatch):
    monkeypatch.undo()
    calls = []
    monkeypatch.setattr(photo_faces, "settings", lambda: {"enabled": True, "kids_allowed": []})
    monkeypatch.setattr(photo_faces, "_forget_blocked", lambda cfg: calls.append("forget"))
    monkeypatch.setattr(photo_faces, "pending", lambda name, cfg=None: calls.append("pending") or False)
    monkeypatch.setattr(photo_faces, "_reader_name", lambda: "m")
    assert photo_faces.start() is False and calls == ["forget", "pending"]


def test_people_without_faces_go_before_grouping():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        "CREATE TABLE photo_faces (face_id INTEGER PRIMARY KEY, file_id INTEGER, person_id INTEGER, model TEXT,"
        " vec BLOB);"
        "CREATE TABLE photo_face_people (person_id INTEGER PRIMARY KEY, centroid BLOB, faces INTEGER);"
        "INSERT INTO photo_face_people VALUES (7, NULL, 3);"
    )

    class M:
        name = "m"

    photo_faces.group(conn, M())
    assert conn.execute("SELECT COUNT(*) FROM photo_face_people").fetchone()[0] == 0
