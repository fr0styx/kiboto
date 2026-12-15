"""Free up space (D3): identical files in the folders one person may read, found only when they
ask, as a job; never another person's private folder; the result kept per person."""

import os
import shutil
import threading
from pathlib import Path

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
    return str(path)


def _all(_path):
    return True


def _sets(result):
    return [sorted(os.path.basename(f["path"]) for f in s["files"]) for s in result["sets"]]


def test_it_finds_identical_files_by_size_ends_and_content(tmp_path):
    film = os.urandom(300 * KB)
    _put(tmp_path / "Films" / "film.mkv", film)
    _put(tmp_path / "Backup" / "film copy.mkv", film)
    _put(tmp_path / "Old" / "film again.mkv", film)
    middle = bytearray(film)
    middle[150 * KB] ^= 0xFF  # same size and ends, another middle: not a copy
    _put(tmp_path / "Other" / "edited.mkv", bytes(middle))
    doc = os.urandom(20 * KB)
    _put(tmp_path / "a" / "doc.pdf", doc)
    _put(tmp_path / "b" / "doc.pdf", doc)
    _put(tmp_path / "a" / "tiny.txt", b"x" * 100)  # under the size floor
    _put(tmp_path / "b" / "tiny.txt", b"x" * 100)
    os.link(tmp_path / "a" / "doc.pdf", tmp_path / "a" / "doc hardlink.pdf")  # the same file, not a copy
    os.symlink(tmp_path / "Films", tmp_path / "link")  # links are not followed
    _put(tmp_path / ".RecycleBin" / "film.mkv", film)  # bins, snapshots and hidden folders: skipped
    _put(tmp_path / "@snapshots" / "x" / "film.mkv", film)
    _put(tmp_path / "#recycle" / "film.mkv", film)
    r = df.find([str(tmp_path)], _all, _all, min_size=4 * KB)
    assert r["complete"] and r["total_sets"] == 2
    assert _sets(r)[0] == ["film again.mkv", "film copy.mkv", "film.mkv"]  # the largest waste first
    assert r["sets"][0]["wasted"] == 2 * 300 * KB and r["sets"][0]["kind"] == "video"
    assert r["wasted_bytes"] == 2 * 300 * KB + 20 * KB
    assert len(r["sets"][1]["files"]) == 2 and r["sets"][1]["kind"] == "document"
    assert r["files"] == 6  # the hard link counted once, the small files and skipped folders not at all


def test_folders_the_person_may_not_open_or_read_are_left_out(tmp_path):
    data = os.urandom(10 * KB)
    for where in ("mine", "theirs", "listed"):
        _put(tmp_path / where / "a.bin", data)
    _put(tmp_path / "listed" / "inner" / "b.bin", data)
    entered = []

    def may_enter(p):
        entered.append(p)
        return not p.endswith("theirs")

    r = df.find([str(tmp_path)], may_enter, lambda p: not p.endswith("listed"), min_size=4 * KB)
    names = {os.path.relpath(f["path"], tmp_path) for s in r["sets"] for f in s["files"]}
    assert names == {"mine/a.bin", "listed/inner/b.bin"}
    assert str(tmp_path / "theirs") in entered and not any("theirs/" in p for p in entered)


def test_a_file_that_changes_before_it_is_read_is_no_copy(tmp_path):
    data = os.urandom(10 * KB)
    a = _put(tmp_path / "a.bin", data)
    _put(tmp_path / "b.bin", data)
    walked = df.walk([str(tmp_path)], _all, _all, threading.Event(), 4 * KB)
    with open(a, "r+b") as f:  # changed after the walk: its size and time no longer match
        f.write(b"changed!")
    os.utime(a, ns=(1, 1))
    sets, _read, errors = df.compare(walked, threading.Event())
    assert sets == [] and errors == 1


def test_cancelling_stops_it_and_the_result_says_so(tmp_path):
    _put(tmp_path / "a" / "x.bin", b"y" * 8 * KB)
    stop = threading.Event()
    stop.set()
    r = df.find([str(tmp_path)], _all, _all, stop, 4 * KB)
    assert r["complete"] is False and r["sets"] == []


def test_a_capped_walk_says_it_is_partial(tmp_path, monkeypatch):
    monkeypatch.setattr(df, "MAX_FILES", 2)
    for n in range(4):
        _put(tmp_path / f"{n}.bin", bytes([n]) * 8 * KB)
    r = df.find([str(tmp_path)], _all, _all, min_size=4 * KB)
    assert r["capped"] and not r["complete"] and r["files"] == 2


def test_unraid_drive_views_are_not_a_second_copy():
    assert df.drive_view("/mnt/disk1") and df.drive_view("/mnt/cache")
    assert not df.drive_view("/mnt/user") and not df.drive_view("/mnt/disks")
    assert not df.drive_view("/mnt/disk1/films") and not df.drive_view("/srv/disk1")


def test_only_the_kept_sets_are_the_largest(monkeypatch):
    monkeypatch.setattr(df, "MAX_SETS", 2)
    sets = [{"wasted": w} for w in (5, 50, 1, 20)]
    s = df.summary(sets)
    assert [x["wasted"] for x in s["sets"]] == [50, 20] and s["total_sets"] == 4 and s["wasted_bytes"] == 76


# --- the API --------------------------------------------------------------------------------


def _login(client, username, role_id="share_user", password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def tree(monkeypatch):
    """family (Bea may read), office (only admins), Bea's and Cal's private folders; one film in
    each, the same bytes everywhere. The search runs at once, in the request."""
    film = os.urandom(12 * KB)
    pool = config.POOL_PATH
    made = [os.path.join(pool, n) for n in ("dupf_family", "dupf_office")]
    paths = {
        "family": _put(os.path.join(pool, "dupf_family", "film.mkv"), film),
        "family2": _put(os.path.join(pool, "dupf_family", "copy", "film.mkv"), film),
        "office": _put(os.path.join(pool, "dupf_office", "film.mkv"), film),
        "bea": _put(os.path.join(pool, "homes", "dupf_bea", "film.mkv"), film),
        "cal": _put(os.path.join(pool, "homes", "dupf_cal", "film.mkv"), film),
    }
    family = os.path.realpath(os.path.join(pool, "dupf_family"))
    real = os.path.realpath

    def level(username, path, **_kw):
        p = real(path)
        if username == "dupf_bea" and (p == family or p.startswith(family + "/")):
            return "read"
        if p.startswith(real(os.path.join(pool, "homes", username)) + "/") or p == real(
            os.path.join(pool, "homes", username)
        ):
            return "write"
        return "list" if p in (real(pool), real(os.path.join(pool, "homes"))) else "none"

    monkeypatch.setattr(share_access, "level_for", level)
    home = os.path.realpath(os.path.join(pool, "homes", "dupf_bea"))
    monkeypatch.setattr(
        share_access, "grants_for", lambda u, **_kw: [(home, "write"), (family, "read")] if u == "dupf_bea" else []
    )
    monkeypatch.setattr(df, "_spawn", lambda work, name, **_kw: work())
    yield paths
    for d in made + [os.path.join(pool, "homes", "dupf_bea"), os.path.join(pool, "homes", "dupf_cal")]:
        shutil.rmtree(d, ignore_errors=True)


def _found(client, headers):
    r = client.get("/api/fs/duplicates", params={"limit": 200}, headers=headers)
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    return {os.path.realpath(f["path"]) for s in res["sets"] for f in s["files"]} if res else None


def test_a_person_finds_copies_only_where_they_may_read(client, tree):
    bea = _login(client, "dupf_bea")
    assert client.get("/api/fs/duplicates", headers=bea).json()["result"] is None  # nothing before the first run
    r = client.post("/api/fs/duplicates/scan", json={"min_size": 4096}, headers=bea)
    assert r.status_code == 200, r.text
    found = _found(client, bea)
    mine = {os.path.realpath(tree[k]) for k in ("family", "family2", "bea")}
    assert mine <= found
    assert os.path.realpath(tree["office"]) not in found and os.path.realpath(tree["cal"]) not in found
    one = client.get("/api/fs/duplicates", params={"limit": 200}, headers=bea).json()["result"]
    s = next(
        s for s in one["sets"] if os.path.realpath(tree["bea"]) in {os.path.realpath(f["path"]) for f in s["files"]}
    )
    assert {"name", "dir", "mtime", "newest", "oldest"} <= set(s["files"][0]) and "ino" not in s["files"][0]
    # Cal has not looked: Bea's result is hers alone
    assert client.get("/api/fs/duplicates", headers=_login(client, "dupf_cal")).json()["result"] is None


def test_an_administrator_never_walks_into_another_persons_private_folder(client, auth_headers, tree):
    assert client.post("/api/fs/duplicates/scan", json={"min_size": 4096}, headers=auth_headers).status_code == 200
    found = _found(client, auth_headers)
    assert {os.path.realpath(tree[k]) for k in ("family", "family2", "office")} <= found
    assert not {os.path.realpath(tree[k]) for k in ("bea", "cal")} & found
    jobs = client.get("/api/jobs", headers=auth_headers).json()
    assert any(j["kind"] == "dup_files" and j["status"] == "done" for j in jobs["history"])


def test_a_second_search_while_one_runs_is_refused(client, tree, monkeypatch):
    bea = _login(client, "dupf_bea")
    monkeypatch.setitem(df._RUNNING, "dupf_bea", ("job:x", threading.Event()))
    r = client.post("/api/fs/duplicates/scan", json={}, headers=bea)
    assert r.status_code == 409
    got = client.get("/api/fs/duplicates", headers=bea).json()
    assert got["running"] and got["job_id"] == "job:x"


def test_files_the_person_may_no_longer_read_leave_the_kept_result(client, tree, monkeypatch):
    bea = _login(client, "dupf_bea")
    client.post("/api/fs/duplicates/scan", json={"min_size": 4096}, headers=bea)
    assert os.path.realpath(tree["family"]) in _found(client, bea)
    home = os.path.realpath(os.path.dirname(tree["bea"]))
    monkeypatch.setattr(share_access, "grants_for", lambda u, **_kw: [(home, "write")])  # family taken away
    assert not _found(client, bea) & {os.path.realpath(tree["family"]), os.path.realpath(tree["family2"])}


def test_the_size_floor_has_a_least(client, tree):
    bea = _login(client, "dupf_bea")
    assert client.post("/api/fs/duplicates/scan", json={"min_size": 10}, headers=bea).status_code == 422


def test_the_job_belongs_to_the_person_as_their_jobs_know_them(tmp_path, monkeypatch):
    """Jobs lists and cancels a person's own jobs by their name as signed in: a name kept with
    capitals from before names were lower case still sees (and may stop) its search."""
    from backend.services.jobs import job_manager

    monkeypatch.setattr(df, "RESULT_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(df, "_spawn", lambda work, name, **_kw: None)
    job_id = df.start("Dupf_Old", [str(tmp_path)], _all, _all)
    mine = job_manager.list(owner="Dupf_Old", everyone=False)
    assert job_id in {j["id"] for j in mine["active"]}
    assert job_manager.cancel(job_id, owner="Dupf_Old", everyone=False)
    job_manager.finish(job_id, status="cancelled")


def test_progress_is_said_while_one_group_of_same_size_files_is_read(tmp_path, monkeypatch):
    """A folder of same-size videos is one size group: how far it got shows while it is read,
    not only once the whole group is done."""
    for n in range(4):
        _put(tmp_path / f"{n}.bin", b"v" * 64 * KB)
    clock = iter(range(0, 10_000, 3))
    monkeypatch.setattr(df.time, "monotonic", lambda: next(clock))
    walked = df.walk([str(tmp_path)], _all, _all, threading.Event(), 4 * KB)
    said = []
    df.compare(walked, threading.Event(), lambda read, percent: said.append(read))
    assert len(said) >= 4 and said == sorted(said) and said[0] < said[-1]


def test_stopping_a_search_keeps_the_last_whole_result(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(df, "RESULT_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(df, "_spawn", lambda work, name, **_kw: work())
    os.makedirs(df.RESULT_DIR)
    earlier = {"complete": True, "sets": [{"id": "a1"}], "owner": "dupf_stop"}
    with open(df._result_path("dupf_stop"), "w") as f:
        json.dump(earlier, f)

    def stopped(_roots, _enter, _read, cancel, _floor, _report):
        cancel.set()
        return {"complete": False, "sets": []}

    monkeypatch.setattr(df, "find", stopped)
    df.start("dupf_stop", [str(tmp_path)], _all, _all)
    with open(df._result_path("dupf_stop")) as f:
        assert json.load(f) == earlier


def test_the_window_lays_out_short_content_from_the_top_on_phones():
    css = (Path(__file__).parent.parent / "frontend/src/styles/63-duplicates.css").read_text()
    body = css.split(".dup-body {", 1)[1].split("}", 1)[0]
    assert "align-content: start" in body
    phone = css.split("@media (max-width: 768px)", 1)[1]
    assert "flex-wrap: nowrap; overflow-x: auto" in phone.split(".dup-strip {", 1)[1].split("}", 1)[0]  # one strip


def test_the_moved_words_do_not_promise_space_before_the_bin_is_emptied():
    en = (Path(__file__).parent.parent / "frontend/src/locales/en.js").read_text()
    line = next(x for x in en.splitlines() if x.startswith('  "fsp.moved":'))
    assert "emptied" in line
