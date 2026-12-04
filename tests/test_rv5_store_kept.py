"""R5-SECSTORE-3 and -10: kept copies stay listed while their pool is away, a delete or a count that a
restart cut short is cleared or started again, and on Kiboto OS the door counts and deletes copies the
web process can't read."""

import os
import shutil
import time

import pytest

from backend import config, door
from backend.fsutil import reset_protected_dirs
from backend.services import host_door, kept_copies, sleep_wait


@pytest.fixture
def pool(tmp_path, monkeypatch):
    tmp = tmp_path.resolve()
    data, storage = tmp / "data", tmp / "pool"
    data.mkdir()
    (storage / "Photos").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(storage)])
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    monkeypatch.setattr(kept_copies, "_through_door", lambda: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(storage / "appdata")])
    reset_protected_dirs()
    yield {"tmp": tmp, "data": data, "storage": storage}
    reset_protected_dirs()


def _kept(where, name="Photos.before-rollback-20261204-101500"):
    path = where / name
    (path / "sub").mkdir(parents=True)
    (path / "a.jpg").write_text("12345")
    (path / "sub" / "b.jpg").write_text("678")
    return str(path)


# ---- R5-SECSTORE-3: a pool that is away ----


def test_a_copy_on_a_pool_that_is_not_mounted_stays_listed(pool):
    disk = pool["storage"] / "disk2"
    (disk / "appdata").mkdir(parents=True)
    path = _kept(disk / "appdata", "kuma.before-restore-20261204-101500")
    cid = kept_copies.note(path, "app_restore", "kuma")
    shutil.rmtree(disk / "appdata")  # the pool's folders are gone with it
    [row] = kept_copies.listing()["copies"]
    assert row["id"] == cid and row["away"] is True and row["size"] == 8
    assert [r["id"] for r in kept_copies._rows()] == [cid] and "away" not in kept_copies._rows()[0]
    with pytest.raises(ValueError):
        kept_copies.delete(cid, background=False)  # a folder that is not there is never "deleted"


def test_an_empty_mount_point_or_another_filesystem_means_away(pool, monkeypatch):
    mnt = pool["storage"] / "nvme"
    mnt.mkdir()
    path = _kept(mnt)
    kept_copies.note(path, "rollback", "Photos")
    shutil.rmtree(path)  # the pool is not mounted: its mount point is empty
    assert [r["away"] for r in kept_copies.listing()["copies"]] == [True]
    (mnt / "lost+found").mkdir()  # something else is there, on another filesystem
    rows = kept_copies._rows()
    rows[0]["dev"] = os.stat(mnt).st_dev + 1
    kept_copies._save(rows)
    assert [r["away"] for r in kept_copies.listing()["copies"]] == [True]
    rows[0]["dev"] = os.stat(mnt).st_dev  # the same filesystem, the folder gone: removed by hand
    kept_copies._save(rows)
    assert kept_copies.listing()["copies"] == [] and kept_copies._rows() == []


# ---- R5-SECSTORE-3: a restart in the middle ----


def test_a_delete_a_restart_cut_short_may_be_started_again(pool):
    path = _kept(pool["storage"])
    cid = kept_copies.note(path, "rollback", "Photos")
    kept_copies._update(cid, deleting=True, deleting_run="an-earlier-run")
    [row] = kept_copies.listing()["copies"]
    assert not row.get("deleting") and "deleting" not in kept_copies._rows()[0]
    assert kept_copies.due(kept_copies._rows(), time.time() + 8 * 86400)  # reminded again too
    kept_copies._update(cid, deleting=True, deleting_run="an-earlier-run")
    kept_copies.delete(cid, background=False)
    assert not os.path.exists(path) and kept_copies._rows() == []


def test_a_stale_delete_whose_folder_is_gone_leaves_the_list(pool):
    path = _kept(pool["storage"])
    cid = kept_copies.note(path, "rollback", "Photos")
    kept_copies._update(cid, deleting=True, deleting_run="an-earlier-run")
    shutil.rmtree(path)
    assert kept_copies.listing()["copies"] == []


def test_a_count_a_restart_cut_short_is_done_again_once_unless_the_drive_sleeps(pool, monkeypatch):
    path = _kept(pool["storage"])
    cid = kept_copies.note(path, "rollback", "Photos")
    kept_copies._update(cid, size=None, files=None, count_run="an-earlier-run")
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: True)
    counted = []
    real = kept_copies._count_now
    monkeypatch.setattr(kept_copies, "_count_now", lambda i, p: counted.append(p) or real(i, p))
    assert kept_copies.listing()["copies"][0]["size"] is None and counted == []  # asleep: not woken
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: False)
    kept_copies.listing()
    assert counted == [path] and kept_copies._rows()[0]["size"] == 8
    kept_copies._update(cid, size=None)  # still none: not counted again in this run
    kept_copies.listing()
    assert counted == [path]


# ---- R5-SECSTORE-10: the door counts and deletes ----


@pytest.fixture
def through_door(pool, monkeypatch):
    calls = []

    def call(op, **kw):
        calls.append(op)
        return host_door.OPERATIONS[op].run(**kw)

    monkeypatch.setattr(kept_copies, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", call)
    return calls


def test_on_kiboto_os_the_door_counts_and_deletes(pool, through_door):
    path = _kept(pool["storage"])
    cid = kept_copies.note(path, "rollback", "Photos")
    assert kept_copies._rows()[0]["size"] == 8 and through_door == ["kept_copies.count"]
    kept_copies.delete(cid, background=False)
    assert through_door == ["kept_copies.count", "kept_copies.delete"] and not os.path.exists(path)


def test_the_door_counts_and_deletes_only_kept_copies(pool, through_door):
    photos = str(pool["storage"] / "Photos")
    with pytest.raises(PermissionError):
        host_door.OPERATIONS["kept_copies.delete"].run(path=photos)
    with pytest.raises(PermissionError):
        host_door.OPERATIONS["kept_copies.count"].run(path=str(pool["data"]))
    real = _kept(pool["storage"])
    link = str(pool["storage"] / "Docs.before-restore-20261204-101500")
    os.symlink(real, link)
    with pytest.raises(PermissionError):
        host_door.OPERATIONS["kept_copies.delete"].run(path=link)
    assert os.path.isdir(photos) and os.path.isdir(real)


def test_a_door_that_fails_leaves_the_copy_listed_with_what_is_left(pool, through_door, monkeypatch):
    path = _kept(pool["storage"])
    cid = kept_copies.note(path, "rollback", "Photos")

    def broken(op, **kw):
        raise door.DoorError("the door stopped")

    monkeypatch.setattr(door, "call", broken)
    assert kept_copies.count(path) == (8, 2)  # counted here instead, as far as it can
    kept_copies.delete(cid, background=False)
    [row] = kept_copies.listing()["copies"]
    assert row["left"] == 1 and not row.get("deleting") and os.path.isdir(path)
