"""Audit 11 reliability fixes in Files (a11rel-a): Replace puts what it replaces in a Recycle Bin on
the item's own disk when the share's bin is on another one, or replaces nothing; it never deletes for
good (A11-REL-8). A copy resumed after a restart skips the files already there, bins none of them,
and goes on into the folder it made, not a new "Folder (2)" (A11-REL-11). Lowering the Bin's keep
time says first what leaves now (A11-REL-20)."""

import errno
import os
import threading
from pathlib import Path

import pytest

from backend import config
from backend.services import fs_transfer as ft
from backend.services import recycle_bin

NOW = 1_800_000_000.0  # a fixed moment: nothing here reads the clock


def _tree(base, files):
    for rel, text in files.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def _contents(base):
    found = set()
    for dirpath, _dirs, files in os.walk(base):
        for name in files:
            if not name.endswith(".trashinfo"):
                with open(os.path.join(dirpath, name)) as f:
                    found.add(f.read())
    return found


@pytest.fixture
def pool(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    root.mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    return root


@pytest.fixture
def nested(pool, monkeypatch):
    """media/movies is a dataset of its own (another st_dev): a rename into media's bin fails with
    EXDEV, as across two file systems; the dataset's own top has a bin a rename reaches."""
    movies = pool / "media" / "movies"
    movies.mkdir(parents=True)
    share_bin = str(pool / "media" / recycle_bin.BIN)
    own_bin = str(movies / recycle_bin.BIN)
    real_rename = os.rename

    def rename(src, dst, *a, **kw):
        if str(src).startswith(str(movies)) and str(dst).startswith(share_bin + os.sep):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(recycle_bin.os, "rename", rename)
    monkeypatch.setattr(recycle_bin, "same_disk_bin", lambda p: own_bin if str(p).startswith(str(movies)) else None)
    return movies


# --- A11-REL-8: Replace never deletes for good ------------------------------------------------------


def test_replacing_a_folder_in_a_nested_dataset_bins_the_old_one_on_its_own_disk(pool, nested):
    _tree(
        pool,
        {"in/Holiday/a.mkv": "new a", "media/movies/Holiday/a.mkv": "old a", "media/movies/Holiday/b.mkv": "old b"},
    )
    res = ft.execute_transfer([str(pool / "in" / "Holiday")], str(nested), action="copy", policy="overwrite")
    assert res["status"] == "ok", res
    assert (nested / "Holiday" / "a.mkv").read_text() == "new a"
    assert _contents(nested / recycle_bin.BIN) == {"old a", "old b"}  # in a bin, not gone


def test_replacing_a_file_in_a_nested_dataset_bins_the_old_one(pool, nested):
    _tree(pool, {"in/a.mkv": "new", "media/movies/a.mkv": "old"})
    ft.execute_transfer([str(pool / "in" / "a.mkv")], str(nested), action="copy", policy="merge")
    assert (nested / "a.mkv").read_text() == "new"
    assert _contents(nested / recycle_bin.BIN) == {"old"}


def test_without_any_bin_replace_is_refused_and_nothing_changes(pool, nested, monkeypatch):
    monkeypatch.setattr(recycle_bin, "same_disk_bin", lambda p: None)
    _tree(pool, {"in/Holiday/a.mkv": "new", "media/movies/Holiday/a.mkv": "old", "in/b.mkv": "new b"})
    _tree(pool, {"media/movies/b.mkv": "old b"})
    res = ft.execute_transfer([str(pool / "in" / "Holiday")], str(nested), action="copy", policy="overwrite")
    res2 = ft.execute_transfer([str(pool / "in" / "b.mkv")], str(nested), action="copy", policy="overwrite")
    assert res["status"] == res2["status"] == "partial"
    assert res["errors"][0]["code"] == "no_bin" and res2["errors"][0]["code"] == "no_bin"
    assert (nested / "Holiday" / "a.mkv").read_text() == "old" and (nested / "b.mkv").read_text() == "old b"
    assert not [n for n in os.listdir(nested) if n.startswith(".")]  # no half-built folder left either


def test_a_move_whose_replace_is_refused_keeps_what_it_took(pool, nested, monkeypatch):
    monkeypatch.setattr(recycle_bin, "same_disk_bin", lambda p: None)
    _tree(pool, {"in/Holiday/a.mkv": "new", "media/movies/Holiday/a.mkv": "old"})
    real_rename = recycle_bin.os.rename

    def no_whole_move(src, dst, *a, **kw):  # the folder can't go in one rename (another disk)
        if str(src) == str(pool / "in" / "Holiday"):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(recycle_bin.os, "rename", no_whole_move)
    res = ft.execute_transfer([str(pool / "in" / "Holiday")], str(nested), action="move", policy="overwrite")
    assert res["status"] == "partial"
    assert (nested / "Holiday" / "a.mkv").read_text() == "old"
    assert _contents(pool) >= {"new", "old"}  # the moved file is kept beside it, nothing lost


def test_outside_the_storage_replace_is_refused_not_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(tmp_path / "elsewhere")])
    _tree(tmp_path, {"src/b.txt": "new b", "dst/b.txt": "old b"})
    res = ft.execute_transfer([str(tmp_path / "src" / "b.txt")], str(tmp_path / "dst"), policy="overwrite")
    assert res["status"] == "partial" and (tmp_path / "dst" / "b.txt").read_text() == "old b"
    with pytest.raises(ft.NoBinHere):
        ft.set_aside(str(tmp_path / "dst" / "b.txt"))


def test_an_upload_replace_uses_the_same_disk_bin_or_refuses(pool, nested, monkeypatch):
    from fastapi import HTTPException

    from backend.api.files import uploads

    monkeypatch.setattr(uploads, "record_activity", lambda *a, **_kw: None)
    staged = nested / ".up1"
    staged.write_text("new")
    (nested / "a.mkv").write_text("old")
    landed = uploads._land(str(staged), str(nested), "a.mkv", "replace", None)
    assert Path(landed).read_text() == "new" and _contents(nested / recycle_bin.BIN) == {"old"}
    monkeypatch.setattr(recycle_bin, "same_disk_bin", lambda p: None)
    staged.write_text("newer")
    with pytest.raises(HTTPException) as caught:
        uploads._land(str(staged), str(nested), "a.mkv", "replace", None)
    assert caught.value.status_code == 409 and caught.value.error == "no_bin"
    assert (nested / "a.mkv").read_text() == "new"


def test_previous_versions_replace_current_bins_on_its_own_disk_or_refuses(pool, nested, tmp_path, monkeypatch):
    from backend.services import file_versions

    old = tmp_path / "plan-v1.txt"
    old.write_text("last week")
    monkeypatch.setattr(file_versions, "version_path", lambda path, vid, **_kw: str(old))
    plan = nested / "plan.txt"
    plan.write_text("today")
    file_versions.restore_version(str(plan), "v1", overwrite=True)
    assert plan.read_text() == "last week" and _contents(nested / recycle_bin.BIN) == {"today"}
    monkeypatch.setattr(recycle_bin, "same_disk_bin", lambda p: None)
    old.write_text("two weeks ago")
    with pytest.raises(FileExistsError):
        file_versions.restore_version(str(plan), "v1", overwrite=True)
    assert plan.read_text() == "last week"
    assert not [n for n in os.listdir(nested) if n.startswith(".kiboto-restore-")]


# --- A11-REL-11: a copy resumed after a restart goes on where it stopped -----------------------------


def _wait(manager, task_id):
    """The transfer as its worker thread left it: the thread is waited for, not a time."""
    for worker in threading.enumerate():
        if worker.name == f"transfer-worker-{task_id[:8]}":
            worker.join(120)
    task = manager.get_task(task_id)
    assert task and task["status"] not in ("pending", "running", "paused"), task
    return task


def _crashed(pool, tmp_path, monkeypatch, policy="merge", target_names=None, existed=(False,)):
    import json

    monkeypatch.setattr(ft, "TRANSFERS_FILE", str(tmp_path / "transfers.json"))
    rec = {
        "id": "t1",
        "action": "copy",
        "sources": [str(pool / "src" / "album")],
        "destination": str(pool / "dst"),
        "collision_policy": policy,
        "status": "running",
        "owner": "admin",
        "created_at": NOW,
        "existed": list(existed),
        "target_names": list(target_names or []),
    }
    (tmp_path / "transfers.json").write_text(json.dumps({"tasks": [rec]}))
    manager = ft.TransferTaskManager()
    assert manager.load_interrupted() == 1
    return manager


def _copied_before(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(src.read_text())
    st = os.stat(src)
    os.utime(dst, (st.st_atime, st.st_mtime))


def test_a_resumed_copy_copies_only_what_it_had_not_finished(pool, tmp_path, monkeypatch):
    _tree(pool, {f"src/album/{n}.jpg": f"photo {n}" for n in "abcde"})
    for n in "abc":  # three of five were copied before the restart
        _copied_before(pool / "src" / "album" / f"{n}.jpg", pool / "dst" / "album" / f"{n}.jpg")
    copied = []
    real = ft._copy_file_resilient
    monkeypatch.setattr(
        ft, "_copy_file_resilient", lambda s, d, *a, **kw: copied.append(os.path.basename(s)) or real(s, d, *a, **kw)
    )
    manager = _crashed(pool, tmp_path, monkeypatch)
    new = manager.resume_interrupted("t1")
    assert _wait(manager, new.id)["status"] == "completed"
    assert sorted(copied) == ["d.jpg", "e.jpg"]
    assert not (pool / "dst" / recycle_bin.BIN).exists() and not (pool / "dst" / "album" / recycle_bin.BIN).exists()
    assert sorted(os.listdir(pool / "dst" / "album")) == [f"{n}.jpg" for n in "abcde"]


def test_a_file_that_differs_is_still_copied_on_resume(pool, tmp_path, monkeypatch):
    _tree(pool, {"src/album/a.jpg": "the new photo", "dst/album/a.jpg": "older"})
    manager = _crashed(pool, tmp_path, monkeypatch)
    new = manager.resume_interrupted("t1")
    assert _wait(manager, new.id)["status"] == "completed"
    assert (pool / "dst" / "album" / "a.jpg").read_text() == "the new photo"


def test_keep_both_names_the_copy_before_it_starts_and_a_resume_goes_on_into_it(pool, tmp_path, monkeypatch):
    _tree(pool, {"src/album/a.jpg": "a", "src/album/b.jpg": "b", "dst/album/old.jpg": "theirs"})
    names = ft.kept_both_names([str(pool / "src" / "album")], str(pool / "dst"), None, "keep_both", None)
    assert names == ["album (1)"]
    assert ft.kept_both_names([str(pool / "src" / "album")], str(pool / "dst"), None, "merge", None) is None
    # the copy into "album (1)" was cut off after a.jpg
    _copied_before(pool / "src" / "album" / "a.jpg", pool / "dst" / "album (1)" / "a.jpg")
    manager = _crashed(pool, tmp_path, monkeypatch, policy="keep_both", target_names=names)
    new = manager.resume_interrupted("t1")
    assert _wait(manager, new.id)["status"] == "completed"
    assert sorted(os.listdir(pool / "dst")) == ["album", "album (1)"]  # no "album (2)" with half of it
    assert sorted(os.listdir(pool / "dst" / "album (1)")) == ["a.jpg", "b.jpg"]
    assert new.existed == [False]  # an undo still bins the copy it made


def test_a_new_keep_both_copy_records_where_it_lands(pool, tmp_path, monkeypatch):
    monkeypatch.setattr(ft, "TRANSFERS_FILE", str(tmp_path / "transfers.json"))
    _tree(pool, {"src/album/a.jpg": "a", "dst/album/old.jpg": "theirs"})
    manager = ft.TransferTaskManager()
    task = manager.submit_transfer([str(pool / "src" / "album")], str(pool / "dst"), collision_policy="keep_both")
    assert task.target_names == ["album (1)"] and task.existed == [False]
    assert _wait(manager, task.id)["status"] == "completed"
    assert (pool / "dst" / "album (1)" / "a.jpg").read_text() == "a"


# --- A11-REL-20: a lower bin rule says first what leaves for good -------------------------------------


@pytest.fixture
def bins(tmp_path, monkeypatch):
    from test_set05_bin_rules import DAY

    monkeypatch.setattr(recycle_bin.config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(tmp_path / "data")
    b = tmp_path / "share" / recycle_bin.BIN
    os.makedirs(b / "files")
    os.makedirs(b / "info")
    monkeypatch.setattr(recycle_bin, "_disk_bytes", lambda d: 1000)  # 10 %: 100 bytes
    monkeypatch.setattr(recycle_bin, "asleep", lambda d: False)
    monkeypatch.setattr(recycle_bin, "home_bins", lambda: [])
    recycle_bin.grace_start(NOW - 400 * DAY)
    return str(b)


def test_the_bin_says_what_a_lower_rule_would_empty_and_the_rule_then_empties_just_that(bins, monkeypatch):
    from test_set05_bin_rules import DAY, _put

    now = NOW
    _put(bins, "old", 60, 20, now)
    _put(bins, "new", 30, 2, now)
    assert recycle_bin.auto_empty(bins, now=now, force=True) == 0  # under 30 days and 10 %: both stay
    assert recycle_bin.leaving_under(30, 10, now) == {"items": 0, "bytes": 0, "asleep": 0}
    assert recycle_bin.leaving_under(7, 10, now) == {"items": 1, "bytes": 60, "asleep": 0}
    assert recycle_bin.leaving_under(30, 5, now) == {"items": 1, "bytes": 60, "asleep": 0}  # 90 > 50: the oldest
    assert recycle_bin.leaving_under(7, 5, now)["items"] == 1
    monkeypatch.setattr(recycle_bin, "keep_secs", lambda: 7 * DAY)
    assert recycle_bin.auto_empty(bins, now=now + 1, force=True) == 1  # what was said, no more
    monkeypatch.setattr(recycle_bin, "asleep", lambda d: True)
    assert recycle_bin.leaving_under(7, 5, now) == {"items": 0, "bytes": 0, "asleep": 1}  # never read asleep


def test_the_preview_takes_only_the_offered_values(client, auth_headers, bins):
    r = client.get("/api/fs/settings/bin-leaving", params={"keep_days": 3, "max_percent": 10}, headers=auth_headers)
    assert r.status_code == 400
    r = client.get("/api/fs/settings/bin-leaving", params={"keep_days": 7, "max_percent": 10}, headers=auth_headers)
    assert r.status_code == 200 and set(r.json()) == {"items", "bytes", "asleep"}
