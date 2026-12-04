"""Kept copies in Storage (storage re-audit ST-11): what restores, rollbacks and conversions kept aside
is listed with its size, deleted only by a person after a confirmation, and an administrator is
reminded after a week, then monthly. Kiboto never deletes one by itself."""

import os
import time

import pytest

from backend import config
from backend.fsutil import reset_protected_dirs
from backend.services import kept_copies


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
    from backend.services import apps_place

    monkeypatch.setattr(apps_place, "roots", lambda: [str(storage / "appdata")])
    reset_protected_dirs()
    yield {"tmp": tmp, "data": data, "storage": storage}
    reset_protected_dirs()


def _kept(pool, name="Photos.before-rollback-20261204-101500", files=None):
    path = pool["storage"] / name
    path.mkdir()
    for fname, body in (files or {"a.jpg": "12345", "sub/b.jpg": "678"}).items():
        (path / fname).parent.mkdir(parents=True, exist_ok=True)
        (path / fname).write_text(body)
    return str(path)


def test_a_kept_copy_is_listed_with_its_size_and_age(pool):
    path = _kept(pool)
    cid = kept_copies.note(path, "rollback", "Photos")
    listed = kept_copies.listing(now=time.time() + 8 * 86400)
    [row] = listed["copies"]
    assert row["id"] == cid and row["path"] == path and row["origin"] == "rollback" and row["label"] == "Photos"
    assert (row["size"], row["files"], row["age_days"]) == (8, 2, 8)
    assert listed["total"] == 8
    # noted twice (the same folder): listed once
    kept_copies.note(path, "rollback", "Photos")
    assert len(kept_copies.listing()["copies"]) == 1
    assert kept_copies.note(path, "something_else") == "" and kept_copies.note("", "rollback") == ""


def test_a_copy_removed_by_hand_leaves_the_list(pool):
    import shutil

    path = _kept(pool)
    kept_copies.note(path, "rollback", "Photos")
    shutil.rmtree(path)
    assert kept_copies.listing()["copies"] == []
    assert kept_copies._rows() == []


def test_delete_removes_the_folder_and_the_row(pool):
    path = _kept(pool)
    cid = kept_copies.note(path, "rollback", "Photos")
    res = kept_copies.delete(cid, owner="admin", background=False)
    assert res["status"] == "started" and res["job"]
    assert not os.path.exists(path) and kept_copies.listing()["copies"] == []
    assert (pool["storage"] / "Photos").is_dir()  # the share itself is never touched


def test_a_partial_delete_keeps_the_row_and_says_how_much_is_left(pool, monkeypatch):
    path = _kept(pool)
    cid = kept_copies.note(path, "app_restore", "kuma")
    monkeypatch.setattr(kept_copies, "remove", lambda p: [os.path.join(p, "a.jpg")])
    kept_copies.delete(cid, background=False)
    [row] = kept_copies.listing()["copies"]
    assert row["left"] == 1 and row["deleting"] is False


@pytest.mark.parametrize(
    "make, why",
    [
        (lambda p: str(p["storage"] / "Photos"), "not_a_kept_copy"),  # not a kept copy's name
        (lambda p: str(p["tmp"] / "elsewhere.before-restore-20261204-101500"), "outside_storage"),
        (lambda p: str(p["data"] / "x.before-restore-20261204-101500"), "outside_storage"),
    ],
)
def test_only_a_kept_copy_inside_the_storage_is_deleted(pool, make, why):
    path = make(pool)
    os.makedirs(path, exist_ok=True)
    assert kept_copies._deletable(path) == why
    rows = [{"id": "a" * 12, "path": path, "origin": "rollback", "made_at": time.time()}]
    kept_copies._save(rows)
    with pytest.raises(ValueError, match=why):
        kept_copies.delete("a" * 12, background=False)
    assert os.path.isdir(path)


def test_a_link_or_kiboto_data_is_never_deleted(pool, monkeypatch):
    real = _kept(pool, "Photos.before-restore-20261204-101500")
    link = str(pool["storage"] / "Docs.before-restore-20261204-101500")
    os.symlink(real, link)
    assert kept_copies._deletable(link) == "not_a_kept_copy"
    inside = pool["storage"] / "appdata" / "kiboto.before-restore-20261204-101500"
    (inside / "data").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(inside / "data"))
    reset_protected_dirs()
    assert kept_copies._deletable(str(inside)) == "kiboto_data"
    assert kept_copies._deletable(real) == ""


def test_unknown_ids_and_a_second_delete_are_refused(pool):
    with pytest.raises(KeyError):
        kept_copies.delete("nope")
    with pytest.raises(KeyError):
        kept_copies.delete("b" * 12)
    path = _kept(pool)
    cid = kept_copies.note(path, "rollback", "Photos")
    kept_copies._update(cid, deleting=True, deleting_run=kept_copies._RUN)  # by this run of Kiboto
    with pytest.raises(ValueError, match="already"):
        kept_copies.delete(cid)


def test_the_reminder_comes_after_a_week_then_monthly_and_deletes_nothing(pool, monkeypatch):
    from backend.services import notifications

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: sent.append((a, k)))
    path = _kept(pool)
    kept_copies.note(path, "rollback", "Photos")
    made = kept_copies._rows()[0]["made_at"]
    assert kept_copies.remind(made + 6 * 86400) == 0 and sent == []
    assert kept_copies.remind(made + 7 * 86400) == 1
    (title, _msg), kw = sent[0]
    assert title == "1 kept copy takes up 0.0 GB" and kw["event_type"] == "storage"
    assert kw["text"]["title_key"] == "alert.kept_copies.title" and kw["text"]["params"]["n"] == 1
    assert kept_copies.remind(made + 8 * 86400) == 0  # once, not every day
    assert kept_copies.remind(made + 37 * 86400) == 1  # then a month later
    assert os.path.isdir(path)


def test_the_scheduler_reminds_once_a_day(monkeypatch):
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(kept_copies, "remind", lambda now: calls.append(now))
    monkeypatch.setitem(scheduler._KEPT_COPIES, "at", 0.0)
    scheduler._maybe_remind_kept_copies(100000.0)
    scheduler._maybe_remind_kept_copies(100000.0 + 3600)
    assert calls == [100000.0]


def test_rollbacks_and_conversions_are_listed_from_the_web_process(pool, monkeypatch):
    from backend.services import snapshot_service

    path = _kept(pool)
    snapshot_service._list_kept(path, "rollback", "Photos")
    snapshot_service._list_kept("", "rollback", "Photos")  # nothing kept: nothing listed
    snapshot_service._list_kept({"not": "a path"}, "rollback", "Photos")
    assert [r["path"] for r in kept_copies.listing()["copies"]] == [path]


def test_a_rollback_job_lists_its_kept_folder(pool, monkeypatch):
    from backend.services import snapshot_service
    from backend.services.jobs import job_manager

    path = _kept(pool)
    monkeypatch.setattr(snapshot_service, "_rollback_copy", lambda *a: {"kept": path, "detail": "done"})
    job = job_manager.register("rollback", "t")
    snapshot_service._rollback_job(job.id, "Photos", "Photos@x", "/s", "/l", [], None)
    assert [r["origin"] for r in kept_copies.listing()["copies"]] == ["rollback"]


def test_the_root_services_answer_is_listed_too(pool, monkeypatch):
    from backend.services import snapshot_service

    path = _kept(pool, "Photos.before-subvolume-20261204-101500")
    started = []

    class Now:
        def __init__(self, target=None, **kw):
            self.target = target

        def start(self):
            started.append(1)
            self.target()

    monkeypatch.setattr(snapshot_service, "threading", type("T", (), {"Thread": Now}))
    snapshot_service._in_a_job("convert", "Photos", None, lambda: {"kept": path, "detail": "ready"})
    assert started == [1]
    assert [r["origin"] for r in kept_copies.listing()["copies"]] == ["subvolume"]


@pytest.mark.real_confirmations
def test_the_routes_list_and_delete_only_with_a_confirmation(client, auth_headers, pool):
    path = _kept(pool)
    cid = kept_copies.note(path, "rollback", "Photos")
    r = client.get("/api/kept-copies", headers=auth_headers)
    assert r.status_code == 200 and [c["id"] for c in r.json()["copies"]] == [cid]
    r = client.delete(f"/api/kept-copies/{cid}", headers=auth_headers)
    assert r.status_code == 428 and os.path.isdir(path)
    token = client.post(
        "/api/confirmations", json={"action": "storage.kept_copy.delete", "target": cid}, headers=auth_headers
    ).json()["token"]
    r = client.delete(f"/api/kept-copies/{cid}", headers={**auth_headers, "X-Confirm-Token": token})
    assert r.status_code == 200 and r.json()["status"] == "started"
    assert not os.path.exists(path)
    token = client.post(
        "/api/confirmations", json={"action": "storage.kept_copy.delete", "target": cid}, headers=auth_headers
    ).json()["token"]
    r = client.delete(f"/api/kept-copies/{cid}", headers={**auth_headers, "X-Confirm-Token": token})
    assert r.status_code == 404


def test_a_folder_that_is_not_a_kept_copy_is_refused_by_the_route(client, auth_headers, pool):
    kept_copies._save([{"id": "c" * 12, "path": str(pool["storage"] / "Photos"), "origin": "rollback"}])
    token = client.post(
        "/api/confirmations", json={"action": "storage.kept_copy.delete", "target": "c" * 12}, headers=auth_headers
    ).json()["token"]
    r = client.delete(f"/api/kept-copies/{'c' * 12}", headers={**auth_headers, "X-Confirm-Token": token})
    assert r.status_code == 409 and (pool["storage"] / "Photos").is_dir()
