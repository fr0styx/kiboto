"""Jobs part 2 (jobscv-b): Partly done with the items left out and Retry skipped, Pause and Resume
where the work keeps its place (never by ending it), why a backup failed with advice that fits, and
the rest of the scheduled work in Coming up. System commands are stubbed; no drive is asked."""

import errno
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api import jobs as jobs_api
from backend.services import backup_engine, backup_reasons, jobs, jobs_more, scrub_pause


class _Who:
    def __init__(self, name, *scopes):
        self.username, self._scopes = name, set(scopes)

    def has_scope(self, s):
        return "*" in self._scopes or s in self._scopes


ADMIN = _Who("sam", "*")
ALEX = _Who("alex", "files:read")
DEN = _Who("den", "backup:manage")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "jobs_cleared.json"))
    monkeypatch.setattr(jobs.job_manager, "_history", [])
    monkeypatch.setattr(jobs.job_manager, "_history_loaded", True)
    monkeypatch.setattr(jobs.job_manager, "_cleared", set())
    monkeypatch.setattr(jobs.job_manager, "_jobs", {})
    monkeypatch.setattr(jobs, "SOURCES", {})
    monkeypatch.setattr(jobs, "PAUSERS", dict(jobs.PAUSERS))


# --- why a backup failed ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        ("Upload to b2:x did not finish: Failed to copy: storageQuotaExceeded", "target_full"),
        ("write /mnt/usb/x: no space left on device", "target_full"),
        ("didn't find section in config file", "target_missing"),
        ("oauth2: cannot fetch token: invalid_grant", "auth"),
        ("dial tcp: lookup example.invalid: no such host", "network"),
        ("can't copy - source file is being updated (size changed)", "source_changed"),
        ("something nobody planned for", "other"),
        ("", "other"),
    ],
)
def test_a_failed_backup_has_a_reason(error, reason):
    assert backup_reasons.reason_of(error) == reason
    assert reason == "other" or backup_reasons.ADVICE[reason]


def test_the_files_a_run_left_out_are_plain_and_capped(monkeypatch):
    monkeypatch.setattr(backup_reasons, "SKIPPED_KEEP", 2)
    rows, n = backup_reasons.skipped_files(
        [
            {"file": "/Photos/a.jpg", "error": "open: permission denied"},
            {"file": "Photos/a.jpg", "error": "again"},  # the same file once
            {"file": "b.mov", "error": "input/output error"},
            {"file": "c.txt", "error": "?"},
            {"file": "", "error": "no file"},
        ]
    )
    assert n == 3
    assert rows == [
        {"path": "Photos/a.jpg", "error": "Kiboto may not read it"},
        {"path": "b.mov", "error": "The drive could not read it"},
    ]
    assert backup_reasons.file_reason("changed size") == "It changed while it was copied"
    assert backup_reasons.file_reason("") == "It could not be copied"


def test_the_failure_notice_carries_its_reason_and_english_advice():
    notice = backup_engine._backup_notice({"name": "Docs"}, "j1", "p", error="no space left on device")
    assert notice["meta"]["reason"] == "target_full" and notice["text"]["params"]["reason"] == "target_full"
    assert notice["text"]["msg_key"] == "alert.backup_failed.msg"  # no new alert keys: the page advises
    assert notice["message"].endswith(backup_reasons.ADVICE["target_full"])
    other = backup_engine._backup_notice({"name": "Docs"}, "j1", "p", error="odd")
    assert other["message"] == "Backup job 'Docs' failed: odd" and other["meta"]["reason"] == "other"


# --- a backup that left files out: Partly done, Retry skipped ---------------------------------------


@pytest.fixture
def stored(monkeypatch):
    rows = {}

    def update(job_id, **fields):
        rows.setdefault(job_id, {"id": job_id}).update(fields)

    monkeypatch.setattr(backup_engine, "_update_job_status", update)
    monkeypatch.setattr(backup_engine, "_RUNNING_JOBS", set())  # the runs these tests start and end
    monkeypatch.setattr(backup_engine, "record_backup_history", lambda rec, **_kw: None)
    monkeypatch.setattr(backup_engine, "get_backup_jobs", lambda: list(rows.values()))
    import backend.services.notifications as notifications

    monkeypatch.setattr(notifications, "send_notification", lambda notice, **_kw: None)
    return rows


def test_an_upload_that_left_files_out_is_recorded_as_partly_done(stored, monkeypatch):
    stored["b1"] = {"id": "b1", "name": "Family documents", "last_status": "running"}
    failed = [{"file": f"f{i}.txt", "error": "permission denied"} for i in range(3)]
    rclone = SimpleNamespace(
        start_sync_job=lambda **kw: {"id": "s1"},
        get_sync_job=lambda _id, **_kw: {
            "status": "error",
            "failed_files": failed,
            "files_transferred": 38,
            "error": "3",
        },
    )
    monkeypatch.setattr(backup_engine, "get_rclone_engine", lambda: rclone)
    monkeypatch.setattr(backup_engine, "_resolve_backup_source_dir", lambda *a, **_kw: "/src")
    with pytest.raises(backup_engine.PartlyDone) as caught:
        backup_engine._sync_backup_to_remote(
            job={},
            job_id="b1",
            pal=None,
            pool_id="p",
            subvol="Docs",
            snap_result=None,
            remote_name="cloud",
            remote_path="docs",
            retention=7,
            history_record={},
        )
    assert stored["b1"]["run_sync"] == "s1" and caught.value.n == 3
    backup_engine._record_failure(stored["b1"], "b1", "p", caught.value, {})
    row = stored["b1"]
    assert row["last_status"] == "error" and row["last_skipped_n"] == 3 and row["last_reason"] == "other"
    assert [r["path"] for r in row["last_skipped"]] == ["f0.txt", "f1.txt", "f2.txt"] and row["run_sync"] is None

    row["last_run_at"] = 1_900_000_000.0  # a fixed clock: the run ended ten seconds before "now"
    [job] = jobs._backups(now=1_900_000_010.0)
    assert (job.status, job.retry, job.skipped_n) == ("partial", "backup", 3)
    assert job.error and not job.can_pause


def test_retry_skipped_copies_only_those_files_and_marks_the_backup_good(stored, monkeypatch):
    stored["b1"] = {
        "id": "b1",
        "name": "Family documents",
        "remote_name": "cloud",
        "remote_path": "docs",
        "last_status": "error",
        "last_skipped": [{"path": "a.txt", "error": "x"}, {"path": "b/c.txt", "error": "y"}],
        "last_skipped_n": 2,
    }
    seen = {}

    def sync(**kw):
        seen["files"] = Path(kw["files"]).read_text(encoding="utf-8")
        seen["snap"] = kw["snap_result"]
        return "cloud:docs"

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", sync)
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: None)
    ran = threading.Event()
    monkeypatch.setattr(
        backup_engine.threading,
        "Thread",
        lambda target, args, **kw: SimpleNamespace(start=lambda: (target(*args), ran.set())),
    )
    new_id = backup_engine.retry_skipped("b1", jobs.job_manager, owner="den")
    assert ran.is_set() and seen == {"files": "a.txt\nb/c.txt\n", "snap": None}
    assert stored["b1"]["last_status"] == "success" and stored["b1"]["last_skipped"] == []
    [done] = [j for j in jobs.job_manager.list(everyone=True)["history"] if j["id"] == new_id]
    assert done["status"] == "done" and done["title_id"] == "jobs.w.backup_retry"
    assert "b1" not in backup_engine._RUNNING_JOBS
    with pytest.raises(ValueError):  # nothing left to copy again
        backup_engine.retry_skipped("b1", jobs.job_manager)


def test_a_retry_that_fails_keeps_the_list_and_says_why(stored, monkeypatch):
    stored["b1"] = {"id": "b1", "remote_name": "cloud", "last_skipped": [{"path": "a.txt", "error": "x"}]}

    def sync(**kw):
        raise backup_engine.PartlyDone("still no", [{"path": "a.txt", "error": "x"}], 1)

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", sync)
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: None)
    monkeypatch.setattr(
        backup_engine.threading, "Thread", lambda target, args, **kw: SimpleNamespace(start=lambda: target(*args))
    )
    new_id = backup_engine.retry_skipped("b1", jobs.job_manager)
    assert stored["b1"]["last_skipped_n"] == 1 and stored["b1"]["last_reason"] == "other"
    assert jobs.job_manager.finished(new_id)["status"] == "error"

    def odd(**kw):
        raise KeyError("x")  # anything else still ends the job

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", odd)
    with pytest.raises(KeyError):
        backup_engine.retry_skipped("b1", jobs.job_manager)
    assert "b1" not in backup_engine._RUNNING_JOBS


def test_retry_skipped_refuses_a_running_backup(stored, monkeypatch):
    stored["b1"] = {"id": "b1", "remote_name": "cloud", "last_skipped": [{"path": "a.txt"}]}
    monkeypatch.setattr(backup_engine, "_RUNNING_JOBS", {"b1"})
    with pytest.raises(ValueError, match="already running"):
        backup_engine.retry_skipped("b1", jobs.job_manager)


# --- pausing a backup's upload ------------------------------------------------------------------------


class _Proc:
    def __init__(self):
        self.signals, self.ended = [], False

    def poll(self):
        return 0 if self.ended else None

    def send_signal(self, sig):
        self.signals.append(sig)


def test_an_upload_is_held_and_let_go_never_ended(monkeypatch):
    import signal

    from backend.services.rclone_engine import RcloneEngine

    eng = RcloneEngine.__new__(RcloneEngine)
    eng._sync_jobs = {"s1": {"status": "running"}}
    proc = _Proc()
    eng._procs()["s1"] = proc
    assert eng.pause_sync("s1", True) and eng._sync_jobs["s1"]["status"] == "paused"
    assert not eng.pause_sync("s1", True)  # already paused
    assert eng.pause_sync("s1", False) and eng._sync_jobs["s1"]["status"] == "running"
    assert proc.signals == [signal.SIGSTOP, signal.SIGCONT] and eng._sync_jobs["s1"]["paused_s"] >= 0
    proc.ended = True
    assert not eng.pause_sync("s1", True)
    assert not eng.pause_sync("nope", True)


def test_a_paused_backup_shows_and_resumes_from_jobs(stored, monkeypatch):
    stored["b1"] = {"id": "b1", "name": "Docs", "last_status": "running", "run_sync": "s1"}
    calls = []
    monkeypatch.setattr(
        backup_engine,
        "get_rclone_engine",
        lambda: SimpleNamespace(pause_sync=lambda i, on: calls.append((i, on)) or True),
    )
    monkeypatch.setattr(jobs, "SOURCES", {"backup": (jobs._backups, None)})
    [job] = jobs._backups()
    assert job.status == "running" and job.can_pause
    assert not jobs.job_manager.pause(job.id, True, owner=None, may=lambda s: False)  # backup's own scopes
    assert jobs.job_manager.pause(job.id, True, owner=None, may=lambda s: "backup:manage" in s)
    assert stored["b1"]["paused"] is True and jobs._backups()[0].status == "paused"
    assert jobs_api.pause_job(job.id, ADMIN) == {"status": "paused", "id": job.id}
    for who in (ALEX, DEN):  # a backup is nobody's own job: only those who see everyone's
        with pytest.raises(HTTPException) as nope:
            jobs_api.resume_job(job.id, who)
        assert nope.value.status_code == 404
    assert calls == [("s1", True), ("s1", True)]
    stored["b1"]["last_status"] = "success"
    assert not backup_engine.pause_run("b1", False)


def test_a_wait_for_an_upload_leaves_its_paused_time_out(monkeypatch):
    states = iter([{"status": "paused", "paused_s": 5}] * 3 + [{"status": "success"}] * 3)
    monkeypatch.setattr(backup_engine, "SYNC_POLL_SECONDS", 0)
    rclone = SimpleNamespace(get_sync_job=lambda _id, **_kw: next(states))
    assert backup_engine._wait_for_sync(rclone, "s1")["status"] == "success"


# --- registered jobs and background passes ----------------------------------------------------------


def test_a_registered_job_pauses_only_for_its_owner_or_an_admin():
    seen = []
    job = jobs.job_manager.register("thumbnails", "x", owner="alex", pause=lambda on: seen.append(on) or True)
    plain = jobs.job_manager.register("thumbnails", "y", owner="alex")
    assert job.can_pause and not plain.can_pause
    assert not jobs.job_manager.pause(job.id, True, owner="den")
    assert jobs.job_manager.pause(job.id, True, owner="alex") and jobs.job_manager.pause(job.id, False)
    assert not jobs.job_manager.pause(plain.id, True) and not jobs.job_manager.pause("nothing:1", True)
    assert seen == [True, False]
    jobs.job_manager.finish(job.id, "partial", "2 left", skipped=[{"path": "a"}], skipped_n=2, retry="apps", nope=1)
    done = jobs.job_manager.finished(job.id)
    assert done["status"] == "partial" and done["skipped_n"] == 2 and not done["can_pause"]
    assert jobs.job_manager.finished("job:none") is None


def test_a_pass_held_from_jobs_stays_paused_until_resumed(monkeypatch):
    monkeypatch.setattr(jobs, "PROGRESS_EVERY_S", 0)
    report = jobs.PassReport("photo_thumbs", "Sharper", "jobs.t.photo_thumbs", pausable=True)
    report.note("done", lambda: ("1 of 2", 50.0))
    job = jobs.job_manager._jobs[report.job_id].job
    assert job.can_pause and job.status == "running"
    assert jobs.job_manager.pause(report.job_id, True)
    report.note("done", lambda: ("1 of 2", 50.0))
    assert job.status == "paused" and report.held.is_set()
    assert report.hold(False) and job.status == "running"
    other = jobs.PassReport("photo_captions", "x", "jobs.t.x")
    other.note("done", lambda: ("", None))
    assert not jobs.job_manager._jobs[other.job_id].job.can_pause


def test_the_sharper_thumbnails_wait_while_held(monkeypatch):
    from backend.services import photo_thumb_redo

    report = jobs.PassReport("photo_thumbs", "x", "y", pausable=True)
    redo = photo_thumb_redo.Redo.__new__(photo_thumb_redo.Redo)
    redo.report = report
    monkeypatch.setattr(photo_thumb_redo, "_lower_priority", lambda: None)
    report.held.set()
    slept = []

    def sleep(s):
        slept.append(s)
        raise StopIteration

    def no_step():
        raise AssertionError("a held pass took a step")

    redo.step = no_step
    with pytest.raises(StopIteration):
        redo.run_forever(sleep)
    assert slept == [photo_thumb_redo.HELD_LOOK_S]


def test_the_thumbnail_backfill_holds_where_it_is(monkeypatch):
    from backend.services import thumb_prefetch

    fill = thumb_prefetch.Backfill.__new__(thumb_prefetch.Backfill)
    fill.job_id, fill.cursor, fill.last_id = None, 5, 10
    fill.idle = lambda: True
    fill._detail = lambda: "5 of 10"
    assert fill.hold(True) and fill.step() == "busy"
    fill.job_id = jobs.job_manager.register("thumbnails", "x", pause=fill.hold).id
    fill._paused()
    job = jobs.job_manager._jobs[fill.job_id].job
    assert (job.status, job.wait, job.detail) == ("paused", "", "5 of 10")
    assert jobs.job_manager.pause(fill.job_id, False) and job.status == "running"
    fill.idle = lambda: False
    fill.step()
    assert job.wait == "busy"


def test_faces_pause_only_while_they_are_read(monkeypatch):
    from backend.services import photo_faces

    monkeypatch.setattr(photo_faces, "running", lambda: False)
    assert jobs_more._faces() == [] and not photo_faces.hold(True)
    monkeypatch.setattr(photo_faces, "running", lambda: True)
    monkeypatch.setattr(jobs, "SOURCES", {"faces": (jobs_more._faces, None)})
    monkeypatch.setattr(jobs, "PAUSERS", {**jobs.PAUSERS, "faces": (jobs_more._pause_faces, ())})
    assert jobs.job_manager.pause("faces:read", True)
    [job] = jobs_more._faces()
    assert (job.status, job.can_pause, job.title_id) == ("paused", True, "jobs.w.faces")
    assert jobs.job_manager.pause("faces:read", False) and not photo_faces.HELD.is_set()


# --- pausing a scrub where the file system keeps its place ------------------------------------------


class _Pal:
    SCRUB_PAUSE = True

    def __init__(self, fs="zfs", code=0):
        from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

        self.real = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
        pool = SimpleNamespace(id="tank", name="tank", status="ONLINE", fs_type=fs, mountpoint="/mnt/tank")
        self.real.resolve_pool = lambda _id, **_kw: pool
        self.cmds = []
        self.real._run_cmd = lambda cmd, **_kw: self.cmds.append(cmd) or (code, "", "")

    def trigger_scrub(self, pool_id, action):
        return self.real._trigger_scrub_here(pool_id, action)


@pytest.mark.parametrize(
    ("fs", "pause_cmd", "resume_cmd"),
    [
        ("zfs", ["zpool", "scrub", "-p", "tank"], ["zpool", "scrub", "tank"]),
        ("btrfs", ["btrfs", "scrub", "cancel", "/mnt/tank"], ["btrfs", "scrub", "resume", "/mnt/tank"]),
    ],
)
def test_a_scrub_pauses_and_resumes_where_its_file_system_keeps_the_place(
    fs, pause_cmd, resume_cmd, tmp_path, monkeypatch
):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    pal = _Pal(fs)
    assert scrub_pause.pause("tank", True, pal) and scrub_pause.held() == {"tank"}
    assert scrub_pause.pause("tank", False, pal) and scrub_pause.held() == set()
    assert pal.cmds == [pause_cmd, resume_cmd]
    assert not scrub_pause.pause("tank", True, _Pal(fs, code=1)) and scrub_pause.held() == set()
    assert not scrub_pause.pause("tank", True, SimpleNamespace(SCRUB_PAUSE=False))


def test_a_scrub_that_cannot_be_reached_is_not_paused(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))

    def gone(**_kw):
        raise RuntimeError("tank was not found")

    assert not scrub_pause.pause("tank", True, SimpleNamespace(SCRUB_PAUSE=True, trigger_scrub=gone))


def test_a_paused_zfs_scrub_reads_as_paused():
    from backend.hardware.pal.scrub_parse import parse_zpool_scan

    scan = parse_zpool_scan(
        "  scan: scrub paused since Sun Dec 13 03:00:00 2026\n"
        "\tscrub started on Sun Dec 13 01:00:00 2026\n"
        "\t1.20T / 2.40T scanned, 600G / 2.40T issued\n"
        "\t0B repaired, 25.00% done\n"
    )
    assert scan and scan["state"] == "paused" and scan["kind"] == "scrub"


def test_pool_checks_offer_pause_where_it_keeps_its_place(monkeypatch, tmp_path):
    from backend import config
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(jobs_more, "_POOL_CHECKS", {"at": 0.0, "jobs": []})
    from backend.hardware.pal import scrub_parse

    monkeypatch.setattr(
        scrub_parse,
        "parse_zpool_scan",
        lambda block, **_kw: (
            {"state": "paused", "kind": "scrub"} if "tank" in block else {"state": "running", "kind": "resilver"}
        ),
    )
    monkeypatch.setattr(jobs_more, "_zfs_blocks", lambda out, **_kw: {"tank": "tank", "fast": "fast"})
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "media", "fs_type": "btrfs"}])
    scrub_pause._note("media", True)

    class _Adapter:
        SCRUB_PAUSE = True

        def _run_cmd(self, cmd):
            return 0, "", ""

        def scrub_result_of(self, _name):
            return {"state": "canceled"}

    rows = {j.id: j for j in jobs_more._pool_checks(_Adapter(), now=1e9)}
    assert (rows["storage:check:tank"].status, rows["storage:check:tank"].can_pause) == ("paused", True)
    assert not rows["storage:check:fast"].can_pause  # a rebuild never pauses
    assert (rows["storage:check:media"].status, rows["storage:check:media"].can_pause) == ("paused", True)
    seen = []
    monkeypatch.setattr(scrub_pause, "pause", lambda pool, on, **_kw: seen.append((pool, on)) or True)
    assert jobs_more._pause_check("check:media", False) and not jobs_more._pause_check("other:x", True)
    assert seen == [("media", False)]


# --- copies and moves that left items out ------------------------------------------------------------


def test_a_folder_copy_goes_on_past_a_file_it_cannot_copy(tmp_path, monkeypatch):
    from backend.services import fs_transfer

    src, dst = tmp_path / "src", tmp_path / "dst"
    (src / "deep").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "deep/c.txt"):
        (src / name).write_text(name)
    real = fs_transfer._transfer_single_file

    def single(s, d, **kw):
        if s.endswith("b.txt"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(s, d, **kw)

    monkeypatch.setattr(fs_transfer, "_transfer_single_file", single)
    stats = {"transferred": 0, "skipped": 0, "merged_dirs": 0, "errors": []}
    fs_transfer.merge_directory_tree(str(src), str(dst), action="copy", policy="merge", stats=stats)
    assert (dst / "a.txt").exists() and (dst / "deep" / "c.txt").exists() and not (dst / "b.txt").exists()
    assert stats["errors"] == [{"path": str(src / "b.txt"), "code": "full", "error": "The drive is full"}]
    with pytest.raises(OSError):  # without a list to note it in, the error goes up as before
        fs_transfer.merge_directory_tree(
            str(src),
            str(tmp_path / "dst2"),
            action="copy",
            policy="merge",
            stats={"transferred": 0, "skipped": 0, "merged_dirs": 0},
        )


def test_a_transfer_that_left_items_out_is_partly_done(monkeypatch):
    from backend.services import fs_transfer

    task = fs_transfer.TransferTask.__new__(fs_transfer.TransferTask)
    task.id, task.sources, task.destination, task.target_names = "t1", ["/pool/Den/album"], "/pool/Sam", []
    task.result = {"errors": [{"path": "/pool/Den/album/x.jpg", "code": "full", "error": "The drive is full"}]}
    task.target = lambda i: os.path.join(task.destination, os.path.basename(task.sources[i]))
    monkeypatch.setattr(fs_transfer.transfer_manager, "_tasks", {"t1": task})
    assert fs_transfer.transfer_manager.skipped_of("t1") == [
        {
            "path": "/pool/Den/album/x.jpg",
            "to": "/pool/Sam/album",
            "name": "x.jpg",
            "code": "full",
            "error": "The drive is full",
        }
    ]
    assert fs_transfer.transfer_manager.skipped_of("none") == []
    row = {
        "id": "t1",
        "status": "completed",
        "action": "copy",
        "sources": task.sources,
        "destination": "/pool/Sam",
        "total_files": 41,
        "collision_policy": "rename",
        "result": {"failed": 3},
    }
    monkeypatch.setattr(fs_transfer.transfer_manager, "list_tasks", lambda: [row])
    [job] = jobs._transfers()
    assert (job.status, job.retry, job.skipped_n, job.retry_with) == (
        "partial",
        "files",
        3,
        {"action": "copy", "policy": "rename"},
    )
    assert job.title == "3 of 41 files couldn’t be copied to Sam" and job.title_id == "jobs.w.partly_copy"
    row.update(total_files=0, action="move")
    [job] = jobs._transfers()
    assert job.status == "partial" and job.title_id == "jobs.t.move"
    row.update(action="archive_create")
    assert jobs._transfers()[0].status == "done"


# --- Update all that updated only some apps ----------------------------------------------------------


def test_update_all_that_updated_some_apps_is_partly_done(monkeypatch):
    from backend.services import update_runs

    job = jobs.job_manager.register("apps_update_all", "Update all apps")
    lines = [
        {"app": "photos", "status": "updated"},
        {"app": "music", "status": "failed", "reason": "its new version did not start"},
    ]
    update_runs._finish(job.id, lines)
    done = jobs.job_manager.finished(job.id)
    assert (done["status"], done["retry"], done["skipped_n"]) == ("partial", "apps", 1)
    assert done["skipped"] == [{"path": "music", "error": "its new version did not start"}]
    none = jobs.job_manager.register("apps_update_all", "Update all apps")
    update_runs._finish(none.id, [lines[1]])
    assert jobs.job_manager.finished(none.id)["status"] == "error"


# --- the routes ----------------------------------------------------------------------------------


def _partial(job_id, retry, skipped):
    jobs.job_manager._remember({"id": job_id, "status": "partial", "retry": retry, "skipped": skipped, "kind": "x"})


def test_retry_skipped_route_asks_the_scopes_of_the_work(monkeypatch):
    from backend.services import update_runs

    started = []
    monkeypatch.setattr(
        backup_engine, "retry_skipped", lambda job_id, jm, owner, **_kw: started.append(job_id) or "job:new"
    )
    monkeypatch.setattr(
        update_runs,
        "start_update_all",
        lambda owner, only, **_kw: started.append(only) or {"status": "started", "job_id": "job:apps"},
    )
    _partial("backup:b1:100", "backup", [{"path": "a"}])
    _partial("job:apps1", "apps", [{"path": "music"}, {"path": ""}])
    with pytest.raises(HTTPException) as refused:
        jobs_api.retry_skipped("backup:b1:100", ALEX)
    assert refused.value.status_code == 403
    assert jobs_api.retry_skipped("backup:b1:100", DEN) == {"status": "started", "id": "job:new"}
    assert jobs_api.retry_skipped("job:apps1", ADMIN) == {"status": "started", "id": "job:apps"}
    assert started == ["b1", ["music"]]
    with pytest.raises(HTTPException) as missing:
        jobs_api.retry_skipped("job:none", ADMIN)
    assert missing.value.status_code == 404

    def busy(*a):
        raise ValueError("This backup is already running.")

    monkeypatch.setattr(backup_engine, "retry_skipped", busy)
    with pytest.raises(HTTPException) as clash:
        jobs_api.retry_skipped("backup:b1:100", ADMIN)
    assert clash.value.status_code == 409
    monkeypatch.setattr(update_runs, "start_update_all", lambda owner, only, **_kw: {"status": "up_to_date"})
    with pytest.raises(HTTPException) as nothing:
        jobs_api.retry_skipped("job:apps1", ADMIN)
    assert nothing.value.status_code == 409


def test_pause_routes_over_http(client, auth_headers):
    job = jobs.job_manager.register("thumbnails", "x", pause=lambda on: True)
    res = client.post(f"/api/jobs/{job.id}/pause", headers=auth_headers)
    assert res.status_code == 200 and res.json()["status"] == "paused"
    assert client.post(f"/api/jobs/{job.id}/resume", headers=auth_headers).json()["status"] == "running"
    assert client.post("/api/jobs/job:none/pause", headers=auth_headers).status_code == 404
    assert client.post("/api/jobs/job:none/retry-skipped", headers=auth_headers).status_code == 404


# --- Coming up: the rest of the scheduled work ------------------------------------------------------


def test_coming_up_lists_replicas_and_machine_plans(monkeypatch, tmp_path):
    from backend.fsutil import atomic_write_json
    from backend.services import jobs_schedule, replication_engine, vm_backup_plans

    now = time.mktime((2026, 12, 13, 10, 30, 0, 0, 0, -1))
    rep = tmp_path / "rep.json"
    atomic_write_json(
        str(rep),
        [
            {"id": "r1", "name": "Den’s photos", "schedule": "daily", "hour": 2, "last_run": now - 12 * 3600},
            {"id": "r2", "schedule": "hourly", "last_run": now - 7200},
            {"id": "r3", "schedule": "manual"},
            {"id": "r4", "schedule": "daily", "enabled": False},
            "broken",
        ],
    )
    monkeypatch.setattr(replication_engine, "REPLICATION_JOBS_FILE", str(rep))
    rows = {i["id"]: i for i in jobs_schedule._replication(now)}
    assert set(rows) == {"replication:r1", "replication:r2"}
    assert time.localtime(rows["replication:r1"]["at"])[2:4] == (14, 2)
    assert rows["replication:r2"]["at"] == now and rows["replication:r1"]["title_params"] == {"name": "Den’s photos"}
    monkeypatch.setattr(
        vm_backup_plans,
        "list_plans",
        lambda: [
            {"id": "p1", "name": "Ana’s machines", "schedule": "weekly", "hour": 4, "last_run": now - 3600},
            {"id": "p2", "schedule": "daily", "enabled": False},
        ],
    )
    [plan] = jobs_schedule._vm_plans(now)
    assert plan["id"] == "vm_plan:p1" and time.localtime(plan["at"]).tm_wday == 6 and plan["app"] == "vm"


def test_coming_up_reads_the_app_update_hour_and_the_data_folder_copies(monkeypatch, tmp_path):
    from backend import config
    from backend.services import app_center_settings, data_health, jobs_schedule, scheduler

    now = time.mktime((2026, 12, 13, 10, 30, 0, 0, 0, -1))
    monkeypatch.setattr(app_center_settings, "check_hour", lambda: 4)
    [apps] = jobs_schedule._app_updates(now)
    assert time.localtime(apps["at"])[2:4] == (14, 4) and apps["app"] == "containers"
    monkeypatch.setattr(app_center_settings, "check_hour", lambda: None)
    monkeypatch.setattr(scheduler, "_APP_UPDATES", {"at": now - 3600})
    assert jobs_schedule._app_updates(now)[0]["at"] == now - 3600 + scheduler.APP_UPDATES_EVERY_SECS
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    copies = tmp_path / data_health.DAILY_SUBDIR
    copies.mkdir(parents=True)
    (copies / "2026-12-13").mkdir()
    os.utime(copies / "2026-12-13", (now - 3600, now - 3600))
    [data] = jobs_schedule._data_folder(now)
    assert data["at"] == now - 3600 + data_health.DAILY_EVERY_SECS and data["note_id"] == "jobs.cu.data_note"
