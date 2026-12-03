"""Scheduled replication, backup jobs and off-site backups wait while their drives sleep, catch up as
soon as they are awake, and run anyway once their last good run is older than max(3 × interval, a
day) (3 Dec)."""

import time

import pytest

from backend.services import backup_engine, offsite_backup, sleep_wait
from backend.services import replication_engine as re_

DAY = 86400
NOW = time.mktime((2026, 12, 2, 1, 5, 0, 0, 0, -1))  # a Wednesday, 01:05 local time


@pytest.fixture
def drives(monkeypatch):
    """Which pool paths sleep; the pools are /mnt/<pool>."""
    asleep: set[str] = set()
    monkeypatch.setattr(sleep_wait, "_WAITING", set())
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: p in asleep)
    monkeypatch.setattr(sleep_wait, "pool_path", lambda pool, adapter=None: f"/mnt/{pool}")
    return asleep


def test_how_long_a_job_may_wait():
    assert not sleep_wait.overdue(NOW - 23 * 3600, None, 3600, NOW)  # hourly: a day
    assert sleep_wait.overdue(NOW - 25 * 3600, None, 3600, NOW)
    assert not sleep_wait.overdue(NOW - 2.9 * DAY, None, DAY, NOW)  # daily: three days
    assert sleep_wait.overdue(NOW - 3.1 * DAY, None, DAY, NOW)
    assert not sleep_wait.overdue(None, NOW - 20 * DAY, 7 * DAY, NOW)  # weekly, never run: 21 days from made
    assert sleep_wait.overdue(None, NOW - 22 * DAY, 7 * DAY, NOW)
    assert not sleep_wait.overdue(None, None, DAY, NOW)  # nothing to count from: it waits


def _job(**kw):
    return {
        "id": "j1",
        "schedule": "daily",
        "hour": 1,
        "source_pool": "tank",
        "target_type": "local",
        "target_pool": "backup",
        "last_run": NOW - DAY,
        "last_success": NOW - DAY,
        "created_at": NOW - 30 * DAY,
        **kw,
    }


def test_replication_waits_for_sleeping_drives_and_catches_up_when_awake(drives):
    eng = re_.ReplicationEngine()
    assert eng.due(_job(), NOW)  # awake: at its hour, as before
    drives.add("/mnt/tank")
    assert not eng.due(_job(), NOW) and sleep_wait.waiting("replication:j1")
    later = NOW + 3 * 3600  # 04:05, past its hour
    assert not eng.due(_job(), later)  # still asleep
    drives.clear()
    assert eng.due(_job(), later)  # awake: the owed run starts now, not tomorrow at 01:00
    assert not sleep_wait.waiting("replication:j1")
    assert not eng.due(_job(), later + 60)  # owed once only


def test_a_local_target_that_sleeps_holds_the_run_too_a_remote_one_is_not_asked(drives):
    eng = re_.ReplicationEngine()
    drives.add("/mnt/backup")
    assert not eng.due(_job(), NOW)
    sleep_wait.done_waiting("replication:j1")
    assert eng.due(_job(target_type="remote_ssh", target_pool="/srv/copies"), NOW)


def test_replication_runs_anyway_after_three_intervals_or_a_day(drives):
    eng = re_.ReplicationEngine()
    drives.add("/mnt/tank")
    assert not eng.due(_job(last_success=NOW - 2.5 * DAY), NOW)
    assert eng.due(_job(last_success=NOW - 3.5 * DAY), NOW)
    hourly = _job(schedule="hourly", last_run=NOW - 3600)
    assert not eng.due({**hourly, "last_success": NOW - 20 * 3600}, NOW)
    assert eng.due({**hourly, "last_success": NOW - 26 * 3600}, NOW)


def _backup_job(**kw):
    return {"id": "b1", "kind": "data", "source_pool": "tank", "created_at": NOW - 30 * DAY, **kw}


def test_a_backup_job_waits_while_its_pool_sleeps(drives):
    job = _backup_job(last_success_at=NOW - DAY)
    assert not backup_engine._held_for_sleep(job, DAY, NOW)
    drives.add("/mnt/tank")
    assert backup_engine._held_for_sleep(job, DAY, NOW)
    assert not backup_engine._held_for_sleep(_backup_job(last_success_at=NOW - 4 * DAY), DAY, NOW)
    # a settings backup reads the system disk: only a folder destination here is asked about
    remote = {"id": "c1", "kind": "config", "destination_type": "remote"}
    assert not backup_engine._held_for_sleep(remote, DAY, NOW)
    local = {**remote, "destination_type": "local_folder", "local_path": "/mnt/tank/settings"}
    drives.add("/mnt/tank/settings")
    assert backup_engine._held_for_sleep(local, DAY, NOW)


def test_the_backup_scheduler_does_not_start_a_job_whose_drives_sleep(drives, monkeypatch):
    started = []
    job = _backup_job(schedule="hourly", last_run_at=NOW - 2 * 3600, last_success_at=NOW - 2 * 3600)
    monkeypatch.setattr(backup_engine, "read_json_cached", lambda *a, **k: [job])
    monkeypatch.setattr(backup_engine, "execute_backup_job", lambda jid: started.append(jid))
    monkeypatch.setattr(backup_engine.time, "time", lambda: NOW)
    monkeypatch.setattr("backend.services.supervisor.beat", lambda name: None)

    def one_tick():
        monkeypatch.setattr(backup_engine, "_SCHEDULER_RUNNING", True)

        def stop(secs):
            monkeypatch.setattr(backup_engine, "_SCHEDULER_RUNNING", False)
            return False

        monkeypatch.setattr(backup_engine._SCHEDULER_WAKE, "wait", stop)
        backup_engine._backup_scheduler_loop()

    drives.add("/mnt/tank")
    one_tick()
    assert started == []
    drives.clear()
    one_tick()
    for _ in range(100):
        if started:
            break
        time.sleep(0.01)
    assert started == ["b1"]


def test_an_offsite_backup_waits_and_catches_up(drives, monkeypatch):
    repo = {"id": "r1", "hour": 1, "paths": ["/mnt/tank/photos"], "location": "/mnt/disks/usb/backup"}
    repo["last_backup"] = NOW - DAY
    assert offsite_backup._due_and_awake(repo, NOW)
    drives.add("/mnt/disks/usb/backup")  # a destination folder here counts too
    assert not offsite_backup._due_and_awake(repo, NOW)
    drives.clear()
    assert offsite_backup._due_and_awake(repo, NOW + 4 * 3600)  # owed: starts at 05:05
    drives.add("/mnt/tank/photos")
    assert offsite_backup._due_and_awake({**repo, "last_backup": NOW - 4 * DAY}, NOW)
