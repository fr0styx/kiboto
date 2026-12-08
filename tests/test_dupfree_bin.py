"""Free up space (D3): the extra copies go to the Recycle Bin, never the copy kept, and only
copies that are still as the search saw them, where the person may write."""

import os
import shutil

import pytest

from backend import config
from backend.services import dup_finder as df
from backend.services import share_access
from backend.users_db import create_user, get_user_by_username

KB = 1024


def _put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return os.path.realpath(path)


def _login(client, username, role_id="share_user", password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def films(monkeypatch):
    """Three copies of one film and two of a song in dupb_family (Dee writes there, Eli only
    reads), found by a search that runs at once."""
    pool = config.POOL_PATH
    root = os.path.join(pool, "dupb_family")
    film, song = os.urandom(12 * KB), os.urandom(9 * KB)
    paths = {
        "a": _put(os.path.join(root, "film.mkv"), film),
        "b": _put(os.path.join(root, "old", "film.mkv"), film),
        "c": _put(os.path.join(root, "older", "film.mkv"), film),
        "s1": _put(os.path.join(root, "song.flac"), song),
        "s2": _put(os.path.join(root, "music", "song.flac"), song),
    }
    real = os.path.realpath(root)
    levels = {"dupb_dee": "write", "dupb_eli": "read"}

    def level(username, path, **_kw):
        p = os.path.realpath(path)
        if p == real or p.startswith(real + "/"):
            return levels.get(username, "none")
        return "list" if p == os.path.realpath(pool) else "none"

    monkeypatch.setattr(share_access, "level_for", level)
    monkeypatch.setattr(share_access, "grants_for", lambda u, **_kw: [(real, levels[u])] if u in levels else [])
    monkeypatch.setattr(df, "_spawn", lambda work, name, **_kw: work())
    yield paths
    shutil.rmtree(root, ignore_errors=True)


def _search(client, headers):
    assert client.post("/api/fs/duplicates/scan", json={"min_size": 4096}, headers=headers).status_code == 200


def _bin(client, headers, sets, source="files"):
    return client.post("/api/fs/duplicates/bin", json={"source": source, "sets": sets}, headers=headers)


def _errors(r):
    return {x["path"]: x.get("error") for x in r.json()["results"] if not x["ok"]}


def test_extra_copies_go_to_the_recycle_bin_and_leave_the_result(client, films):
    dee = _login(client, "dupb_dee")
    _search(client, dee)
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["b"], films["c"]]}])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["moved"] == 2 and body["freed_bytes"] == 2 * 12 * KB
    assert all(x["trash_id"] for x in body["results"])
    assert os.path.exists(films["a"]) and not os.path.exists(films["b"]) and not os.path.exists(films["c"])
    left = client.get("/api/fs/duplicates", params={"limit": 200}, headers=dee).json()["result"]
    paths = {os.path.realpath(f["path"]) for s in left["sets"] for f in s["files"]}
    assert films["a"] not in paths and films["s1"] in paths  # the film's set is done, the song's stays


def test_the_copy_kept_never_goes_not_even_by_two_crossing_choices(client, films):
    dee = _login(client, "dupb_dee")
    _search(client, dee)
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["a"], films["b"]]}])
    assert _errors(r) == {films["a"]: "kept"} and os.path.exists(films["a"])
    r = _bin(client, dee, [{"keep": films["s1"], "move": [films["s2"]]}, {"keep": films["s2"], "move": [films["s1"]]}])
    assert r.json()["status"] == "failed" and set(_errors(r).values()) == {"kept"}
    assert os.path.exists(films["s1"]) and os.path.exists(films["s2"])


def test_a_copy_that_changed_since_the_search_stays(client, films):
    dee = _login(client, "dupb_dee")
    _search(client, dee)
    with open(films["b"], "ab") as f:
        f.write(b"more")
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["b"], films["c"]]}])
    assert _errors(r) == {films["b"]: "changed"} and r.json()["status"] == "partial"
    assert os.path.exists(films["b"]) and not os.path.exists(films["c"])


def test_when_the_copy_kept_changed_or_went_the_others_stay(client, films):
    dee = _login(client, "dupb_dee")
    _search(client, dee)
    os.utime(films["a"], ns=(10**9, 10**9))
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["b"]]}])
    assert _errors(r) == {films["b"]: "keep_changed"} and os.path.exists(films["b"])
    os.remove(films["s1"])
    r = _bin(client, dee, [{"keep": films["s1"], "move": [films["s2"]]}])
    assert _errors(r) == {films["s2"]: "keep_changed"} and os.path.exists(films["s2"])


def test_only_copies_of_the_same_set_in_the_persons_own_search(client, films):
    dee = _login(client, "dupb_dee")
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["b"]]}])  # no search yet
    assert _errors(r) == {films["b"]: "not_in_set"}
    _search(client, dee)
    r = _bin(client, dee, [{"keep": films["a"], "move": [films["s1"]]}])  # the song is no copy of the film
    assert _errors(r) == {films["s1"]: "not_in_set"} and os.path.exists(films["s1"])


def test_someone_who_only_reads_moves_nothing(client, films):
    eli = _login(client, "dupb_eli")
    _search(client, eli)
    r = _bin(client, eli, [{"keep": films["a"], "move": [films["b"]]}])
    assert r.json()["status"] == "failed" and _errors(r)[films["b"]] == "refused"
    assert os.path.exists(films["b"])


def test_a_hard_link_of_the_copy_kept_is_not_a_copy(client, films):
    dee = _login(client, "dupb_dee")
    _search(client, dee)
    os.remove(films["b"])
    os.link(films["a"], films["b"])  # now the same file, with the time and size the search saw
    seen = df.recorded(df.last_result("dupb_dee"))
    seen[films["b"]][1].pop("ino")  # as Photos' copies are recorded: no file identity to compare
    from backend.api import duplicate_files as api
    from backend.api.duplicate_files import BinSet

    s = BinSet(keep=films["a"], move=[films["b"]])
    assert api._check(films["b"], s, seen, {films["a"]}, set()) == "same_file"


def test_photos_that_look_the_same_come_from_kibs_index(client, auth_headers, films, monkeypatch):
    groups = [
        {
            "kind": "photo",
            "id": "p1",
            "files": [
                {"path": films["s1"], "size": 9 * KB, "mtime_ns": os.lstat(films["s1"]).st_mtime_ns},
                {"path": films["s2"], "size": 9 * KB, "mtime_ns": os.lstat(films["s2"]).st_mtime_ns},
            ],
        }
    ]
    asked, forgotten = [], []

    class Engine:
        def duplicates(self, principal, limit, kind=None, **_kw):
            asked.append(kind)
            return {"groups": groups, "total_groups": 1, "wasted_bytes": 9 * KB}

        def forget_paths(self, paths, **_kw):
            forgotten.extend(paths)
            return len(paths)

    # the index is open, whatever another test left in the data folder: the move also takes the photo out of it
    engine = Engine()
    monkeypatch.setattr("backend.services.rag_engine._RAG_ENGINE", engine)
    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", lambda: engine)
    r = _bin(client, auth_headers, [{"keep": films["s1"], "move": [films["s2"]]}], source="photos")
    assert r.json()["status"] == "ok" and asked == ["photo"]
    assert os.path.exists(films["s1"]) and not os.path.exists(films["s2"])
    assert [os.path.basename(p) for p in forgotten] == [os.path.basename(films["s2"])]


def test_a_guest_cannot_move_anything(client, films):
    guest = _login(client, "dupb_guest", role_id="guest")
    assert _bin(client, guest, [{"keep": films["a"], "move": [films["b"]]}]).status_code == 403


def test_forget_takes_moved_files_out_of_the_kept_result(monkeypatch, tmp_path):
    monkeypatch.setattr(df, "RESULT_DIR", str(tmp_path))
    files = [{"path": f"/p/{n}", "mtime_ns": 1, "dev": 1, "ino": n} for n in range(3)]
    data = {
        "owner": "dee",
        "total_sets": 2,
        "wasted_bytes": 30,
        "sets": [{"id": "x", "size": 10, "wasted": 20, "files": files}],
    }
    data["sets"].append({"id": "y", "size": 10, "wasted": 10, "files": files[:2]})
    df.atomic_write_json(df._result_path("dee"), data)
    df.forget("dee", ["/p/0"])
    got = df.last_result("dee")
    assert got["total_sets"] == 1 and got["wasted_bytes"] == 10 and [s["id"] for s in got["sets"]] == ["x"]
    assert df.last_result("Someone") is None
