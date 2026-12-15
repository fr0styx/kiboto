"""Audit 11 reliability fixes in Jobs and backups (a11rel-a): "Retry skipped" copies every file a
backup left out, in chunks, and calls the backup good only when none remain (A11-REL-2); the Jobs
history stops rewriting itself on every look once Files keeps 100 finished transfers, keeps registered
jobs' results in their own slot, and trims cleared ids by when they were cleared (A11-REL-10)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import backup_engine, jobs

# --- A11-REL-2: Retry skipped copies every left-out file ---------------------------------------------


@pytest.fixture
def stored(monkeypatch, tmp_path):
    rows = {}

    def update(job_id, **fields):
        rows.setdefault(job_id, {"id": job_id}).update(fields)

    monkeypatch.setattr(backup_engine, "_update_job_status", update)
    monkeypatch.setattr(backup_engine, "_RUNNING_JOBS", set())
    monkeypatch.setattr(backup_engine, "record_backup_history", lambda rec, **_kw: None)
    monkeypatch.setattr(backup_engine, "get_backup_jobs", lambda: list(rows.values()))
    monkeypatch.setattr(backup_engine, "SKIPPED_DIR", str(tmp_path / "backup_skipped"), raising=False)
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: None)
    monkeypatch.setattr(
        backup_engine.threading, "Thread", lambda target, args, **kw: SimpleNamespace(start=lambda: target(*args))
    )
    import backend.services.notifications as notifications

    monkeypatch.setattr(notifications, "send_notification", lambda notice, **_kw: None)
    return rows


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "jobs_cleared.json"))
    monkeypatch.setattr(jobs, "SOURCES", {})
    return jobs.JobManager()


def _left_out(n):
    return [f"Photos/{i:05d}.jpg" for i in range(n)]


def _failed_run(stored, monkeypatch, paths):
    """A backup run whose upload left `paths` out (as rclone lists them), recorded as the engine does."""
    stored["b1"] = {"id": "b1", "name": "Photos", "remote_name": "cloud", "remote_path": "p", "last_status": "running"}
    failed = [{"file": p, "error": "no space left on device"} for p in paths]
    rclone = SimpleNamespace(
        start_sync_job=lambda **kw: {"id": "s1"},
        get_sync_job=lambda _id, **_kw: {"status": "error", "failed_files": failed, "files_transferred": 9},
    )
    monkeypatch.setattr(backup_engine, "get_rclone_engine", lambda: rclone)
    monkeypatch.setattr(backup_engine, "_resolve_backup_source_dir", lambda *a, **_kw: "/src")
    with pytest.raises(backup_engine.PartlyDone) as caught:
        backup_engine._sync_backup_to_remote(
            job={},
            job_id="b1",
            pal=None,
            pool_id="p",
            subvol="Photos",
            snap_result=None,
            remote_name="cloud",
            remote_path="p",
            retention=7,
            history_record={},
        )
    backup_engine._record_failure(stored["b1"], "b1", "p", caught.value, {})
    assert stored["b1"]["last_skipped_n"] == len(paths) and len(stored["b1"]["last_skipped"]) == min(100, len(paths))


def test_a_retry_copies_all_2345_left_out_files_in_chunks_then_the_backup_is_good(stored, monkeypatch, manager):
    paths = _left_out(2345)
    _failed_run(stored, monkeypatch, paths)
    monkeypatch.setattr(backup_engine, "RETRY_CHUNK", 1000)
    chunks = []

    def sync(**kw):
        chunks.append(Path(kw["files"]).read_text(encoding="utf-8").splitlines())
        return "cloud:p"

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", sync)
    new_id = backup_engine.retry_skipped("b1", manager, owner="den")
    assert [len(c) for c in chunks] == [1000, 1000, 345]
    assert [p for c in chunks for p in c] == paths
    row = stored["b1"]
    assert row["last_status"] == "success" and row["last_skipped_n"] == 0 and row["last_success_at"]
    assert manager.finished(new_id)["status"] == "done"


def test_a_backup_stays_amber_while_some_files_are_still_left_out(stored, monkeypatch, manager):
    paths = _left_out(250)
    _failed_run(stored, monkeypatch, paths)
    monkeypatch.setattr(backup_engine, "RETRY_CHUNK", 100)
    stored["b1"]["last_success_at"] = 5.0

    def sync(**kw):
        listed = Path(kw["files"]).read_text(encoding="utf-8").splitlines()
        if listed[0] == paths[100]:  # the second chunk: one file still does not fit
            raise backup_engine.PartlyDone("1 left", [{"path": listed[3], "error": "x"}], 1, paths=[listed[3]])
        return "cloud:p"

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", sync)
    new_id = backup_engine.retry_skipped("b1", manager)
    row = stored["b1"]
    assert row["last_success_at"] == 5.0 and row.get("last_status") != "success"
    assert row["last_skipped_n"] == 1 and [r["path"] for r in row["last_skipped"]] == [paths[103]]
    assert manager.finished(new_id)["status"] == "error"
    # the next retry copies only the one still left out
    sent = []
    monkeypatch.setattr(
        backup_engine,
        "_sync_backup_to_remote",
        lambda **kw: sent.append(Path(kw["files"]).read_text(encoding="utf-8")) or "cloud:p",
    )
    backup_engine.retry_skipped("b1", manager)
    assert sent == [paths[103] + "\n"] and stored["b1"]["last_status"] == "success"


def test_a_retry_cut_off_keeps_every_file_not_yet_copied(stored, monkeypatch, manager):
    paths = _left_out(300)
    _failed_run(stored, monkeypatch, paths)
    monkeypatch.setattr(backup_engine, "RETRY_CHUNK", 100)
    calls = []

    def sync(**kw):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("the target went away")
        return "cloud:p"

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", sync)
    backup_engine.retry_skipped("b1", manager)
    assert len(calls) == 2 and stored["b1"]["last_skipped_n"] == 200
    assert stored["b1"].get("last_status") != "success"


def test_without_the_full_list_the_retry_runs_the_whole_backup(stored, monkeypatch, manager):
    """A list from before this fix kept only 100 of the names: the retry copies the folder again
    (only what is missing goes), never a part of it that would call the backup good."""
    stored["b1"] = {
        "id": "b1",
        "remote_name": "cloud",
        "last_status": "error",
        "last_skipped": [{"path": p, "error": "x"} for p in _left_out(100)],
        "last_skipped_n": 2345,
    }
    seen = []
    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", lambda **kw: seen.append(kw["files"]) or "c")
    backup_engine.retry_skipped("b1", manager)
    assert seen == [None] and stored["b1"]["last_status"] == "success"


def test_a_list_written_for_another_run_is_not_trusted(stored, monkeypatch, manager, tmp_path):
    _failed_run(stored, monkeypatch, _left_out(150))
    Path(backup_engine._skipped_path("b1")).write_text("other.txt\n" * 150, encoding="utf-8")
    seen = []
    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", lambda **kw: seen.append(kw["files"]) or "c")
    backup_engine.retry_skipped("b1", manager)
    assert seen == [None]


def test_a_good_run_or_a_deleted_job_leaves_no_list_behind(stored, monkeypatch, manager):
    _failed_run(stored, monkeypatch, _left_out(120))
    assert Path(backup_engine._skipped_path("b1")).exists()
    backup_engine._record_failure(stored["b1"], "b1", "p", OSError("offline"), {})
    assert not Path(backup_engine._skipped_path("b1")).exists()
    _failed_run(stored, monkeypatch, _left_out(120))
    monkeypatch.setattr(backup_engine, "BACKUP_JOBS_FILE", str(Path(backup_engine.SKIPPED_DIR).parent / "j.json"))
    Path(backup_engine.BACKUP_JOBS_FILE).write_text(json.dumps([{"id": "b1"}]), encoding="utf-8")
    monkeypatch.setattr(backup_engine, "get_backup_jobs", lambda: [{"id": "b1"}])
    assert backup_engine.delete_backup_job("b1")
    assert not Path(backup_engine._skipped_path("b1")).exists()


# --- A11-REL-10: the Jobs history is written only when something new ended ---------------------------


def _done_transfers(n, start=1000.0):
    return [
        jobs.Job(id=f"transfer:t{i:03d}", kind="transfer", title="Copy", status="done", finished_at=start + i)
        for i in range(n)
    ]


def test_101_finished_transfers_cost_no_writes_on_the_second_look(manager, monkeypatch):
    done = _done_transfers(101)
    monkeypatch.setattr(jobs, "SOURCES", {"transfer": (lambda: done, None)})
    writes = []
    monkeypatch.setattr(jobs, "atomic_write_json", lambda path, data, **_kw: writes.append(path))
    manager.list(everyone=True)
    first = len(writes)
    manager.list(everyone=True)
    assert len(writes) == first  # the second look writes nothing
    ids = {j["id"] for j in manager.list(everyone=True)["history"]}
    assert len(ids) == jobs.HISTORY_KEEP and "transfer:t000" not in ids and "transfer:t100" in ids


def test_a_partly_done_update_survives_many_finished_transfers(manager, monkeypatch):
    reg = manager.register("apps", "Update all")
    manager.finish(reg.id, "partial", skipped=[{"path": "jellyfin"}], skipped_n=1, retry="apps")
    monkeypatch.setattr(jobs, "SOURCES", {"transfer": (lambda: _done_transfers(150), None)})
    manager.list(everyone=True)
    manager.list(everyone=True)
    assert manager.finished(reg.id)["status"] == "partial"


def test_cleared_ids_are_trimmed_oldest_first_not_by_name(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "CLEARED_KEEP", 3)
    manager._load_history()
    for name in ("zeta", "yank", "xray", "alfa"):  # cleared in this order; "alfa" last
        manager._history.append({"id": f"job:{name}", "status": "done", "owner": None})
        assert manager.dismiss(f"job:{name}", everyone=True)
    kept = json.loads(Path(jobs.CLEARED_FILE).read_text(encoding="utf-8"))
    assert kept == ["job:yank", "job:xray", "job:alfa"]
    again = jobs.JobManager()
    again._load_history()
    assert "job:alfa" in again._cleared and "job:zeta" not in again._cleared


# --- A11-REL-2: Files keeps every item a copy left out, for Retry skipped ------------------------------


def test_a_copy_that_left_out_150_items_keeps_them_all_for_the_retry(client, auth_headers, monkeypatch, tmp_path):
    from backend.services import fs_transfer

    monkeypatch.setattr(fs_transfer, "SKIPPED_DIR", str(tmp_path / "transfer_skipped"))
    monkeypatch.setattr(fs_transfer, "TRANSFERS_FILE", str(tmp_path / "transfers.json"))
    task = fs_transfer.TransferTask("t150", "copy", ["/pool/Den/album"], "/pool/Sam")
    task.status = fs_transfer.TransferTaskStatus.COMPLETED
    errors = [
        {"path": f"/pool/Den/album/{i:03d}.jpg", "code": "full", "error": "The drive is full"} for i in range(150)
    ]
    fs_transfer._keep_all_skipped(task.id, errors)
    task.result = {"errors": errors[: fs_transfer.SKIPPED_KEEP], "failed": 150}
    monkeypatch.setattr(fs_transfer.transfer_manager, "_tasks", {})
    monkeypatch.setattr(fs_transfer.transfer_manager, "_history", __import__("collections").deque([task]))
    assert len(fs_transfer.transfer_manager.skipped_of("t150")) == 100
    rows = fs_transfer.transfer_manager.skipped_of("t150", everyone=True)
    assert len(rows) == 150 and rows[149] == {
        "path": "/pool/Den/album/149.jpg",
        "to": "/pool/Sam/album",
        "name": "149.jpg",
        "code": "full",
        "error": "",
    }
    r = client.get("/api/fs/transfers/t150/skipped", headers=auth_headers)
    assert r.status_code == 200 and len(r.json()["items"]) == 150
    assert client.get("/api/fs/transfers/nope/skipped", headers=auth_headers).status_code == 404
    # a list the transfers no longer remember goes when they are saved
    fs_transfer._keep_all_skipped("gone", errors)
    fs_transfer.transfer_manager._persist()
    assert os.listdir(fs_transfer.SKIPPED_DIR) == ["t150.json"]
    fs_transfer._keep_all_skipped("few", errors[:3])  # a short list is in the task already
    assert os.listdir(fs_transfer.SKIPPED_DIR) == ["t150.json"]


# --- A11-REL-21: the settings backup is always one its restore takes ----------------------------------


def _data(tmp_path, monkeypatch, files):
    data = tmp_path / "data"
    data.mkdir()
    for name, size in files.items():
        (data / name).write_bytes(os.urandom(size))  # random: the zip can't make it smaller
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    monkeypatch.setattr(backup_engine, "_seal_rclone", lambda: False)
    monkeypatch.setattr(backup_engine, "_snapshot_db_bytes", lambda path, clear=(): Path(path).read_bytes())
    return data


def test_a_backup_too_large_for_its_restore_leaves_out_the_caches_and_still_restores(tmp_path, monkeypatch):
    _data(tmp_path, monkeypatch, {"settings.json": 3000, "tiering_opens.db": 9000, "uploads.db": 2000})
    monkeypatch.setattr(backup_engine, "MAX_RESTORE_BYTES", 8000)
    zipped = backup_engine.generate_backup_zip_stream()
    import zipfile

    with zipfile.ZipFile(zipped) as z:
        names = set(z.namelist())
    assert "settings.json" in names and not names & {"tiering_opens.db", "uploads.db"}
    zipped.seek(0)
    target = tmp_path / "restored"
    target.mkdir()
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(target))
    backup_engine.restore_backup_archive(zipped, snapshot=False)  # the restore takes it
    assert (target / "settings.json").stat().st_size == 3000


def test_a_backup_still_too_large_is_not_made_and_says_why(tmp_path, monkeypatch, client, auth_headers):
    _data(tmp_path, monkeypatch, {"settings.json": 3000, "ai_conversations.db": 9000})
    monkeypatch.setattr(backup_engine, "MAX_RESTORE_BYTES", 8000)
    with pytest.raises(backup_engine.BackupTooLarge, match="larger than a restore takes"):
        backup_engine.generate_backup_zip_stream()
    r = client.post("/api/system/backup", json={"passphrase": "long enough pass"}, headers=auth_headers)
    assert r.status_code == 507 and "larger than a restore takes" in r.json()["detail"]


def test_too_many_files_count_as_too_large(tmp_path, monkeypatch):
    _data(tmp_path, monkeypatch, {f"s{n}.json": 10 for n in range(6)})
    monkeypatch.setattr(backup_engine, "MAX_MEMBER_COUNT", 4)
    with pytest.raises(backup_engine.BackupTooLarge):
        backup_engine.generate_backup_zip_stream()


def test_a_full_size_backup_restores(tmp_path, monkeypatch):
    """At the limits as they are: the largest backup the build lets through, the restore takes."""
    import zipfile

    data = _data(tmp_path, monkeypatch, {})
    monkeypatch.setattr(backup_engine, "MAX_RESTORE_BYTES", 64 * 1024)
    room = backup_engine.MAX_RESTORE_BYTES - 4096  # the manifest is counted too
    (data / "big.json").write_bytes(os.urandom(room))
    zipped = backup_engine.generate_backup_zip_stream()
    with zipfile.ZipFile(zipped) as z:
        assert sum(m.file_size for m in z.infolist()) <= backup_engine.MAX_RESTORE_BYTES
    zipped.seek(0)
    target = tmp_path / "restored"
    target.mkdir()
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(target))
    backup_engine.restore_backup_archive(zipped, snapshot=False)
    assert (target / "big.json").stat().st_size == room
