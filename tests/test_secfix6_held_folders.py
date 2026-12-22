"""secfix-6: a sync or a backup to the cloud recorded with a folder's path takes only that folder.

Someone who may write in a shared folder can put a link where a pair's folder was (or a folder above it)
pointing at Kiboto's data or someone's private folder. Each Sync Hub run and dry run holds the folder
from its shared folder down without following a link and stops before rclone when it is not the folder
the pair was set up with (a clear reason, a 409 on the run routes); a one-way sync and a backup to the
cloud check their folders the same way. Pairs whose folder is fine run as before."""

from __future__ import annotations

import os
import subprocess
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api import sync_hub as hub_api
from backend.auth import AuthenticatedPrincipal
from backend.services import backup_engine as be
from backend.services import held_folder, sync_hub
from backend.services import two_way_sync as tws

ADMIN = AuthenticatedPrincipal({"user_id": "admin", "username": "admin", "role_id": "admin", "scopes": ["*"]})


class Runner:
    """rclone as the test sees it: what it was asked, and a hook to act while it "runs"."""

    def __init__(self, during=None):
        self.cmds: list[list[str]] = []
        self.during = during

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        if self.during and cmd[1] == "bisync":
            self.during()
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def box(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    share = pool / "Family"
    folder = share / "Photos" / "2026"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_text("x")
    data = pool / "appdata" / "kiboto"
    data.mkdir(parents=True)
    (data / "users.db").write_text("secret users")
    home = pool / "homes" / "alice"
    (home / "2026").mkdir(parents=True)
    (home / "2026" / "diary.txt").write_text("private")
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {"Family": str(share)})
    monkeypatch.setattr(tws, "PAIRS_FILE", str(tmp_path / "sync" / "two_way_sync.json"))
    monkeypatch.setattr(tws, "WORKDIR", str(tmp_path / "sync" / "bisync"))
    monkeypatch.setattr(tws, "_RUNNING", set())
    monkeypatch.setattr(tws, "_blocked", lambda pair: None)
    monkeypatch.setattr(tws, "current_bwlimit_spec", lambda: "")
    told: list[str] = []
    monkeypatch.setattr(tws, "_notify", lambda pair, msg: told.append(msg))
    monkeypatch.setattr(tws, "_log_finished", lambda pair: None)
    os.makedirs(tmp_path / "sync")
    tws.save_pair("photos", "Photos", str(folder), "cloud:Photos", check=lambda s: s)
    tws._update("photos", state="active", baseline=True, preview={"ok": True, "at": time.time()})
    return SimpleNamespace(tmp=tmp_path, pool=pool, share=share, folder=folder, data=data, home=home, told=told)


def _swap(path, target):
    """A share writer's move: the folder is renamed away and a link to `target` put in its place."""
    os.rename(path, f"{path}.old")
    os.symlink(str(target), str(path))


def _sends(runner: Runner, where: str) -> bool:
    return any(where in cmd for cmd in runner.cmds)


# --- Sync Hub two-way pairs --------------------------------------------------------------------------------------
def test_a_fine_folder_runs_as_before_and_rclone_gets_the_recorded_path(box):
    run = Runner()
    out = tws.run_now("photos", run=run)
    assert out["last_result"] == "ok" and out["last_result_code"] == "" and out["state"] == "active"
    assert run.cmds and all(str(box.folder) in cmd for cmd in run.cmds)
    assert box.told == []


def test_a_folder_made_a_link_to_the_data_folder_stops_before_rclone(box):
    _swap(box.folder, box.data)
    run = Runner()
    with pytest.raises(tws.FolderMoved):
        tws.run_now("photos", run=run)
    assert run.cmds == []  # nothing was sent anywhere
    pair = tws.get_pair("photos")
    assert pair["last_result_code"] == "folder_moved" and pair["last_result"] == tws.MOVED_TEXT
    assert pair["state"] == "new" and pair["baseline"] is False and pair["preview"] is None
    last = tws.list_history()[0]
    assert last["status"] == "error" and last["error"] == tws.MOVED_TEXT and last["kind"] == "run"
    # stopped: it says so again without telling the administrators twice, and the scheduler leaves it
    with pytest.raises(tws.FolderMoved):
        tws.run_now("photos", run=run)
    assert box.told == [tws.MOVED_TEXT] and run.cmds == []
    assert tws.run_due(now=time.time() + 10 * 86400, start=lambda pid: None) == []


def test_a_folder_above_made_a_link_to_a_private_folder_stops_too(box):
    _swap(box.share / "Photos", box.home)  # Photos/2026 now reaches homes/alice/2026
    run = Runner()
    with pytest.raises(tws.FolderMoved):
        tws.run_now("photos", run=run)
    assert run.cmds == [] and tws.get_pair("photos")["last_result_code"] == "folder_moved"


def test_a_folder_that_is_no_longer_in_a_shared_folder_stops(box, monkeypatch):
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {})
    with pytest.raises(tws.FolderMoved):
        tws.run_now("photos", run=Runner())


def test_the_dry_run_stops_too_and_runs_again_once_the_folder_is_back(box):
    _swap(box.folder, box.data)
    run = Runner()
    with pytest.raises(tws.FolderMoved):
        tws.preview("photos", run=run)
    assert run.cmds == [] and tws.list_history()[0]["kind"] == "preview"
    os.unlink(box.folder)
    os.rename(f"{box.folder}.old", box.folder)
    summary = tws.preview("photos", run=run)
    assert summary["ok"] is True and _sends(run, str(box.folder))
    pair = tws.get_pair("photos")
    assert pair["state"] == "previewed" and pair["last_result_code"] == "" and pair["last_result"] == ""


def test_a_folder_swapped_while_it_ran_stops_and_nothing_is_handed_over(box, monkeypatch):
    from backend import owned, runtime

    handed: list[str] = []
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    monkeypatch.setattr(owned, "give_back", lambda top, keep_out=None: handed.append(top))
    run = Runner(during=lambda: _swap(box.folder, box.data))
    out = tws.run_now("photos", run=run)
    assert out["last_result_code"] == "folder_moved" and out["state"] == "new"
    assert handed == [] and box.told == [tws.MOVED_TEXT]


def test_a_friends_folder_run_still_goes_through_its_own_check(box):
    # execute() (fed_folders_sync) holds its folder itself: a pair without `held` is run as given
    pair = {"id": "f", "name": "F", "local": "/nowhere/at/all", "remote": "r:x", "baseline": True}
    assert tws.execute(pair, True, Runner())["ok"] is True


def test_the_run_routes_answer_409(box, client, auth_headers, monkeypatch):
    _swap(box.folder, box.data)
    monkeypatch.setattr(tws, "run_bounded", Runner())
    assert client.post("/api/sync/pairs/photos/run", headers=auth_headers).status_code == 409
    assert client.post("/api/sync/pairs/photos/preview", headers=auth_headers).status_code == 409


def test_sync_hub_s_run_answers_409_and_starts_nothing(box, monkeypatch):
    started: list[str] = []
    monkeypatch.setattr(sync_hub, "_in_test_mode", lambda: False)
    monkeypatch.setattr(sync_hub.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: started.append(1)))
    monkeypatch.setattr(sync_hub, "_state_file", lambda: str(box.tmp / "sync" / "sync_hub_state.json"))
    _swap(box.folder, box.data)
    with pytest.raises(sync_hub.SyncConflictError, match="moved, replaced or made a link"):
        sync_hub.run_pair("photos", ADMIN)
    assert started == [] and tws.get_pair("photos")["last_result_code"] == "folder_moved"


@pytest.mark.asyncio
async def test_sync_hub_s_routes_answer_409(box, monkeypatch):
    monkeypatch.setattr(sync_hub, "_state_file", lambda: str(box.tmp / "sync" / "sync_hub_state.json"))
    monkeypatch.setattr(tws, "run_bounded", Runner())
    _swap(box.folder, box.data)
    with pytest.raises(HTTPException) as e:
        await hub_api.preview_sync_pair("photos", principal=ADMIN)
    assert e.value.status_code == 409 and "moved, replaced or made a link" in e.value.detail
    # once stopped, the run route says why even where runs are only simulated
    monkeypatch.setattr(sync_hub, "_in_test_mode", lambda: True)
    with pytest.raises(HTTPException) as e:
        await hub_api.run_sync_pair("photos", principal=ADMIN)
    assert e.value.status_code == 409


def test_sync_hub_starts_a_fine_pair_as_before(box, monkeypatch):
    started: list[str] = []
    monkeypatch.setattr(sync_hub, "_in_test_mode", lambda: False)
    monkeypatch.setattr(sync_hub.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: started.append(1)))
    monkeypatch.setattr(sync_hub, "_state_file", lambda: str(box.tmp / "sync" / "sync_hub_state.json"))
    assert sync_hub.run_pair("photos", ADMIN)["status"] == "started" and started == [1]


def test_the_stop_reason_reaches_sync_hub_s_pair_card():
    out = hub_api.CloudPairOut.model_validate(
        {
            "id": "p",
            "name": "P",
            "provider": "Cloud",
            "remote_type": "drive",
            "local_path": "/x",
            "remote_path": "r:x",
            "direction": "two-way",
            "every_hours": 6,
            "status": "error",
            "state": "new",
            "paused": False,
            "running": False,
            "last_result": tws.MOVED_TEXT,
            "last_result_code": "folder_moved",
            "can_run": False,
        }
    )
    assert out.last_result_code == "folder_moved"


# --- one-way syncs and copies with the cloud ---------------------------------------------------------------------
class Engine:
    def __init__(self):
        self.jobs: list[dict] = []

    def checked_location(self, spec, confine_local=True):
        return os.path.realpath(spec) if spec.startswith("/") else spec

    def start_sync_job(self, **kw):
        self.jobs.append(kw)
        return {"id": "j1", "status": "running"}


@pytest.fixture
def one_way(box, monkeypatch):
    eng = Engine()
    monkeypatch.setattr("backend.api.remotes.get_rclone_engine", lambda: eng)
    return eng


def _sync(client, auth_headers, src, dst, action="copy"):
    body = {"src": str(src), "dst": str(dst), "action": action}
    return client.post("/api/remotes/sync", json=body, headers=auth_headers)


def test_a_one_way_copy_of_a_fine_folder_gets_its_path(box, one_way, client, auth_headers):
    assert _sync(client, auth_headers, box.folder, "cloud:Photos").status_code == 200
    assert one_way.jobs[-1]["src"] == str(box.folder)
    # a file of it, and a folder not made yet that the copy makes
    assert _sync(client, auth_headers, box.folder / "a.jpg", "cloud:a.jpg").status_code == 200
    assert one_way.jobs[-1]["src"] == str(box.folder / "a.jpg")
    assert _sync(client, auth_headers, "cloud:Photos", box.folder / "new" / "deeper").status_code == 200
    assert one_way.jobs[-1]["dst"] == str(box.folder / "new" / "deeper")


def test_a_one_way_copy_through_a_link_in_a_shared_folder_is_refused(box, one_way, client, auth_headers):
    _swap(box.share / "Photos", box.home)
    for src in (box.folder, box.share / "Photos", box.folder / "diary.txt"):
        assert _sync(client, auth_headers, src, "cloud:Photos").status_code == 409
    assert _sync(client, auth_headers, "cloud:Photos", box.folder / "new", "sync").status_code == 409
    os.symlink(str(box.data / "users.db"), str(box.share / "users.db"))
    assert _sync(client, auth_headers, box.share / "users.db", "cloud:u").status_code == 409
    assert one_way.jobs == []


def test_a_one_way_copy_outside_the_shared_folders_stays_as_checked(box, one_way, client, auth_headers):
    elsewhere = box.tmp / "usb"
    elsewhere.mkdir()
    assert _sync(client, auth_headers, elsewhere, "cloud:usb").status_code == 200
    assert one_way.jobs[-1]["src"] == os.path.realpath(elsewhere)


# --- the held folder itself ----------------------------------------------------------------------------------------
def test_held_folder_refuses_names_that_climb_and_a_file_that_is_a_link(box):
    with pytest.raises(held_folder.NotHeld):
        held_folder.hold(str(box.share), ["..", "appdata"], shared=False)
    with pytest.raises(held_folder.NotHeld):
        held_folder.hold_shared("Family/Photos")
    with pytest.raises(held_folder.NotHeld):
        held_folder.checked_shared(str(box.folder / "missing"))
    fd, where = held_folder.hold_shared(str(box.folder))
    try:
        assert where == str(box.folder) and held_folder.still(fd, where)
        _swap(box.folder, box.data)
        assert not held_folder.still(fd, where)
    finally:
        os.close(fd)
    assert not held_folder._a_file(str(box.share), ["nothing"])


# --- backups to the cloud ------------------------------------------------------------------------------------------
class Rclone:
    def __init__(self):
        self.syncs: list[dict] = []

    def start_sync_job(self, **kw):
        self.syncs.append(kw)
        return {"id": f"s{len(self.syncs)}"}

    def get_sync_job(self, job_id):
        return {"status": "success", "error": None}

    def list_dirs(self, location):
        return []

    def purge(self, location):
        return None


@pytest.fixture
def backup(box, monkeypatch):
    rclone = Rclone()
    pal = SimpleNamespace(create_snapshot=lambda **k: {}, get_pool_path=lambda p: str(box.pool))
    monkeypatch.setattr(be, "get_storage_platform", lambda: pal)
    monkeypatch.setattr(be, "prune_job_snapshots", lambda *a: [])
    monkeypatch.setattr(be, "get_rclone_engine", lambda: rclone)
    monkeypatch.setattr(be, "BACKUP_JOBS_FILE", str(box.tmp / "jobs.json"))
    monkeypatch.setattr(be, "BACKUP_HISTORY_FILE", str(box.tmp / "history.json"), raising=False)
    monkeypatch.setattr(be, "_writes_frozen", lambda: False)
    monkeypatch.setattr("backend.services.backup_hooks.run_dumps", lambda paths: [])

    def job(source):
        return be.save_backup_job({"name": "Photos", "source_subvolume": source, "remote_name": "cloud"})

    return SimpleNamespace(rclone=rclone, job=job)


def test_a_backup_of_a_fine_folder_copies_it_as_before(box, backup):
    rec = be.execute_backup_job(backup.job("Family/Photos")["id"])
    assert rec["status"] == "success" and backup.rclone.syncs[0]["src"] == str(box.share / "Photos")


def test_a_backup_whose_folder_was_made_a_link_copies_nothing(box, backup):
    _swap(box.share / "Photos", box.home)
    job = backup.job("Family/Photos/2026")
    rec = be.execute_backup_job(job["id"])
    assert rec["status"] != "success" and backup.rclone.syncs == []
    saved = next(j for j in be.get_backup_jobs() if j["id"] == job["id"])
    assert "moved, replaced or made a link" in str(saved.get("last_error"))


def test_the_backup_source_is_checked_again_where_rclone_gets_it(box, backup):
    pal = be.get_storage_platform()
    assert be._resolve_backup_source_dir(pal, "default", "Family/Photos", None) == str(box.share / "Photos")
    _swap(box.share / "Photos", box.data)
    with pytest.raises(ValueError, match="made a link"):
        be._resolve_backup_source_dir(pal, "default", "Family/Photos", None)
    assert be._held_source(pal, "default", "") == "" and be._held_source(pal, "default", "Nothing/here") == ""
