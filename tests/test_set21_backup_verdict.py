"""Are your files safe? (SET-21 stage 1, Backup decision 1 A)."""

import pytest

from backend.services import backup_verdict as bv

NOW = 1_800_000_000.0
DAY = 86400


@pytest.fixture
def world(monkeypatch):
    state = {"repos": [], "copies": [], "rows": []}
    monkeypatch.setattr(bv, "_repos", lambda: state["repos"])
    monkeypatch.setattr(bv, "copies", lambda: state["copies"])
    monkeypatch.setattr(bv, "_protection_rows", lambda now: state["rows"])
    return state


def repo(**kw):
    base = {
        "id": "r1",
        "name": "Office disk",
        "location": "rclone:b2:kiboto",
        "initialized": True,
        "last_backup": NOW - DAY,
        "last_result": "ok",
        "kit_saved_at": NOW - 10 * DAY,
        "same_disk": False,
    }
    return {**base, **kw}


def copy(**kw):
    return {"name": "Office disk", "kind": "cloud", "engine": "offsite", "last_ok": NOW - DAY, **kw}


def test_nothing_set_up(world):
    assert bv.verdict(NOW) == {"level": "none", "newest": None, "issues": []}


def test_fine_with_a_fresh_copy_outside_and_nothing_to_look_at(world):
    world["repos"] = [repo()]
    world["copies"] = [copy()]
    v = bv.verdict(NOW)
    assert v["level"] == "fine" and v["issues"] == []
    assert v["newest"] == {"name": "Office disk", "kind": "cloud", "when": NOW - DAY}


def test_a_failed_run_is_failed(world):
    world["repos"] = [repo(last_result="Fatal: unable to open repository")]
    world["copies"] = [copy()]
    v = bv.verdict(NOW)
    assert (
        v["level"] == "failed" and v["issues"][0]["kind"] == "failed" and "unable to open" in v["issues"][0]["detail"]
    )


def test_what_needs_a_look(world):
    world["repos"] = [
        repo(id="late", last_backup=NOW - 5 * DAY),
        repo(id="never", last_backup=None),
        repo(id="same", location="/mnt/user/backups", same_disk=True),
        repo(id="here", location="/mnt/user/other", same_disk=False),
        repo(id="kit", kit_saved_at=None),
        repo(id="read", last_unreadable=3),
        repo(id="drill", last_drill_result="failed: restored file differs"),
        repo(id="small", last_drill_result="no file small enough to test"),
    ]
    world["copies"] = [copy()]
    kinds = {(i["id"], i["kind"]) for i in bv.verdict(NOW)["issues"]}
    assert kinds == {
        ("late", "late"),
        ("never", "late"),
        ("same", "same_disk"),
        ("here", "here_only"),
        ("kit", "kit"),
        ("read", "unreadable"),
        ("drill", "drill"),
    }
    assert bv.verdict(NOW)["level"] == "look"


@pytest.mark.parametrize(
    ("kind", "days", "current"), [("usb", 4, True), ("usb", 7, True), ("usb", 8, False), ("cloud", 4, False)]
)
def test_backup_and_overview_agree_on_freshness(world, monkeypatch, kind, days, current):
    from backend.services import protection_status

    world["copies"] = [copy(kind=kind, last_ok=NOW - days * DAY)]
    monkeypatch.setattr(protection_status, "copies", lambda: world["copies"])
    assert protection_status.status(NOW)["level"] == ("good" if current else "stale")
    assert bv.verdict(NOW)["level"] == ("fine" if current else "look")


def test_a_usb_disk_gets_a_week(world):
    world["repos"] = [repo(location="/mnt/disks/usb1/kiboto", last_backup=NOW - 5 * DAY)]
    world["copies"] = [copy(kind="usb", last_ok=NOW - 5 * DAY)]
    assert bv.verdict(NOW)["level"] == "fine"
    world["repos"] = [repo(location="/mnt/disks/usb1/kiboto", last_backup=NOW - 8 * DAY)]
    world["copies"] = [copy(kind="usb", last_ok=NOW - 8 * DAY)]
    assert bv.verdict(NOW)["level"] == "look"


def test_copy_jobs_and_replication_count_and_can_be_late(world):
    world["copies"] = [
        copy(name="Nightly copy", engine="copy", last_ok=NOW - DAY),
        copy(name="To the other box", kind="nas", engine="replication", last_ok=None),
    ]
    v = bv.verdict(NOW)
    assert v["level"] == "look"
    assert v["issues"] == [
        {"name": "To the other box", "id": None, "engine": "replication", "kind": "late", "since": None}
    ]
    assert v["newest"]["name"] == "Nightly copy"


def test_what_the_old_table_watched_has_lines(world):
    world["copies"] = [copy(name="Nightly copy", engine="copy"), copy()]
    world["rows"] = [
        {"kind": "backup", "id": "j1", "name": "Nightly copy", "status": "failed", "why": "failed: rclone exited 1"},
        {"kind": "backup", "id": "j2", "name": "Fine job", "status": "ok", "why": ""},
        {"kind": "offsite", "id": "r1", "name": "Office disk", "status": "overdue", "why": "late"},
        {"kind": "snapshot", "id": "photos", "name": "photos", "status": "overdue", "why": ""},
        {"kind": "snapshot", "id": "docs", "name": "docs", "status": "unavailable", "why": "no tools"},
        {"kind": "scrub", "id": "p1", "name": "tank", "status": "overdue", "errors": 0},
        {"kind": "scrub", "id": "p2", "name": "cache", "status": "ok", "errors": 3},
        {"kind": "scrub", "id": "p3", "name": "array", "status": "host_owned", "errors": 0},
    ]
    v = bv.verdict(NOW)
    got = [(i["name"], i["kind"]) for i in v["issues"]]
    assert got == [
        ("Nightly copy", "failed"),
        ("photos", "snap_late"),
        ("tank", "check_late"),
        ("cache", "check_errors"),
    ]
    assert v["level"] == "failed" and v["issues"][3]["count"] == 3


def test_a_failed_snapshot_is_failed_and_snapshots_alone_are_set_up(world):
    world["rows"] = [{"kind": "snapshot", "id": "photos", "name": "photos", "status": "ok"}]
    assert bv.verdict(NOW)["level"] == "look"  # set up, but nothing outside this Kiboto
    world["rows"] = [
        {"kind": "snapshot", "id": "photos", "name": "photos", "status": "failed", "why": "failed: no space"}
    ]
    assert bv.verdict(NOW)["level"] == "failed"


def test_a_disk_check_alone_is_not_a_backup(world):
    world["rows"] = [{"kind": "scrub", "id": "p1", "name": "tank", "status": "ok", "errors": 0}]
    assert bv.verdict(NOW)["level"] == "none"


def test_unreadable_backups_count_as_none_set_up(monkeypatch):
    def broken():
        raise OSError("disk gone")

    monkeypatch.setattr("backend.services.offsite_backup.list_repos", broken)
    monkeypatch.setattr(bv, "copies", lambda: [])
    monkeypatch.setattr(bv, "_protection_rows", lambda now: [])
    assert bv.verdict(NOW)["level"] == "none"


def test_the_route_answers(client, auth_headers, world):
    world["repos"] = [repo()]
    world["copies"] = [copy(last_ok=None)]
    r = client.get("/api/system/protection/verdict", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["level"] in ("look", "fine", "failed", "none")


@pytest.fixture
def replications(monkeypatch):
    from types import SimpleNamespace

    from backend.services import protection_jobs

    jobs = []
    monkeypatch.setattr("backend.services.offsite_backup.list_repos", lambda: [])
    monkeypatch.setattr("backend.services.backup_engine.get_backup_jobs", lambda: [])
    monkeypatch.setattr("backend.services.vm_backup_plans.list_plans", lambda: [])
    monkeypatch.setattr("backend.services.pc_backup.overdue", lambda now: [])
    monkeypatch.setattr("backend.services.snapshot_service.list_schedules", lambda: [])
    monkeypatch.setattr(protection_jobs, "_snapshots", lambda now: [])
    monkeypatch.setattr(protection_jobs, "_scrubs", lambda now: [])
    monkeypatch.setattr(
        "backend.services.replication_engine.get_replication_engine", lambda: SimpleNamespace(list_jobs=lambda: jobs)
    )
    return jobs


@pytest.mark.parametrize("target", ["remote_ssh", "remote_wireguard"])
def test_manual_replication_is_not_fine_or_overdue_before_its_first_copy(replications, target):
    from backend.services import backup_watch, protection_jobs, protection_status

    job = {
        "id": "photos",
        "name": "Photos",
        "target_type": target,
        "schedule": "manual",
        "created_at": NOW - 30 * DAY,
        "last_completed_status": None,
    }
    replications.append(job)
    for status in ("idle", "running"):
        job["last_status"] = status
        (row,) = protection_jobs.jobs(NOW)
        assert row["status"] == "unavailable" and row["last_ok"] is None
        assert backup_watch.overdue_backups(NOW) == []
        assert bv.verdict(NOW)["level"] == "look"
        assert protection_status.status(NOW)["copies"] == 0

    job.update(last_status="success", last_success=NOW)
    assert protection_jobs.jobs(NOW)[0]["status"] == "ok"
    assert bv.verdict(NOW)["level"] == "fine"


def test_first_scheduled_replication_becomes_overdue_only_after_its_grace_period(replications):
    from backend.services import protection_jobs

    replications.append({"id": "photos", "target_type": "remote_ssh", "schedule": "daily", "created_at": NOW})
    assert protection_jobs.jobs(NOW + DAY)[0]["status"] == "unavailable"
    assert protection_jobs.jobs(NOW + 3 * DAY)[0]["status"] == "overdue"


@pytest.mark.parametrize("schedule", ["daily", "manual"])
def test_latest_replication_failed_but_the_previous_copy_is_still_usable(replications, schedule):
    from backend.services import protection_jobs, protection_status

    job = {
        "id": "r1",
        "name": "Photos",
        "target_type": "remote_ssh",
        "schedule": schedule,
        "last_status": "error",
        "last_error": "private transfer diagnostic",
        "last_success": NOW - 3600,
        "last_run": NOW - 60,
    }
    replications.append(job)
    v = bv.verdict(NOW)
    assert v["level"] == "failed"
    assert v["newest"] == {"name": "Photos", "kind": "nas", "when": NOW - 3600}
    assert [(i["kind"], i["engine"], i["id"]) for i in v["issues"]] == [("failed", "replication", "r1")]
    (row,) = protection_jobs.jobs(NOW)
    assert row["status"] == "failed" and row["last_ok"] == NOW - 3600
    st = protection_status.status(NOW)
    assert st["level"] == "stale" and st["last_good"] == NOW - 3600
    assert st["copies"] == 0 and not st["where"]
    assert job["last_error"] not in str((v, st, row))

    job.update(last_status="success", last_success=NOW)
    assert bv.verdict(NOW)["level"] == "fine"
    assert protection_status.status(NOW)["level"] == "good"


def test_replication_issues_are_matched_by_job_even_when_names_repeat(replications):
    failed = {"id": "a", "name": "Photos", "target_type": "remote_wireguard", "last_status": "error"}
    replications.extend([failed, dict(failed, id="b", last_status="idle")])
    v = bv.verdict(NOW)
    assert v["level"] == "failed" and v["newest"] is None
    assert [(i["kind"], i["id"]) for i in v["issues"]] == [("failed", "a"), ("late", "b")]


def test_local_replication_failure_is_reported_without_claiming_an_outside_copy(replications):
    from backend.services import protection_status

    replications.append({"id": "a", "name": "Local", "last_status": "error", "last_success": NOW})
    v = bv.verdict(NOW)
    assert v["level"] == "failed" and v["newest"] is None
    assert protection_status.status(NOW)["level"] == "none"


def test_replication_failure_survives_an_unreadable_protection_table(replications, monkeypatch):
    replications.append({"id": "a", "target_type": "remote_ssh", "last_status": "error", "last_success": NOW})
    monkeypatch.setattr(bv, "_protection_rows", lambda now: [])
    assert bv.verdict(NOW)["level"] == "failed"


def test_running_replication_keeps_last_completed_result_until_success(replications, monkeypatch):
    from types import SimpleNamespace

    from backend.services import backup_watch, protection_jobs, protection_status

    job = {
        "id": "r1",
        "name": "Photos",
        "schedule": "daily",
        "target_type": "remote_ssh",
        "last_status": "running",
        "last_success": NOW - 60,
    }
    history = [
        {"job_id": "r1", "timestamp": NOW - 60, "status": "success"},
        {"job_id": "r1", "timestamp": NOW - 30, "status": "error", "error": "private detail"},
        {"job_id": "other", "timestamp": NOW - 5, "status": "success"},
    ]
    engine = SimpleNamespace(list_jobs=lambda: [job], get_history=lambda limit: history[-limit:])
    monkeypatch.setattr("backend.services.replication_engine.get_replication_engine", lambda: engine)
    assert bv.verdict(NOW)["level"] == "failed"
    assert protection_jobs.jobs(NOW)[0]["status"] == "failed"
    st = protection_status.status(NOW)
    assert st["level"] == "stale" and st["last_good"] == NOW - 60
    assert "private detail" not in str(st) and job["last_status"] == "running"
    assert backup_watch.overdue_backups(NOW)[0]["why"] == "its last run failed"
    history.append({"job_id": "r1", "timestamp": NOW, "status": "success"})
    assert backup_watch.overdue_backups(NOW) == []
    assert bv.verdict(NOW)["level"] == "fine"
    assert protection_status.status(NOW)["level"] == "good"


@pytest.mark.parametrize("age", [3 * 3600, 4 * DAY])
def test_overdue_hourly_replication_is_late_once_even_when_also_stale(replications, age):
    from backend.services import protection_jobs

    job = {
        "id": "hourly",
        "name": "Photos",
        "target_type": "remote_ssh",
        "schedule": "hourly",
        "created_at": NOW - 7 * DAY,
        "last_status": "success",
        "last_success": NOW - age,
    }
    replications.extend([job, dict(job, id="daily", schedule="daily", last_success=NOW - 3600)])
    assert protection_jobs.jobs(NOW)[0]["status"] == "overdue"
    v = bv.verdict(NOW)
    assert v["level"] == "look"
    assert v["issues"] == [
        {"name": "Photos", "id": "hourly", "engine": "replication", "kind": "late", "since": NOW - age}
    ]
    assert v["newest"]["when"] == NOW - 3600


def test_failed_replication_survives_history_eviction_and_repeated_retries(replications, monkeypatch, tmp_path):
    from backend.services import protection_jobs, protection_status, replication_engine

    jobs, history = tmp_path / "jobs.json", tmp_path / "history.json"
    monkeypatch.setattr(replication_engine, "REPLICATION_JOBS_FILE", str(jobs))
    monkeypatch.setattr(replication_engine, "REPLICATION_HISTORY_FILE", str(history))
    engine = replication_engine.ReplicationEngine()
    engine.create_job({"id": "photos", "name": "Photos", "target_type": "remote_ssh", "schedule": "manual"})
    engine.update_job_status("photos", "success", last_success=NOW - 60)
    engine.update_job_status("photos", "error", error="private detail")
    assert engine.get_job("photos")["last_completed_status"] == "error"
    # Reproduce rollover through the normal history writer without 100 disk writes.
    recent = [{"job_id": "other", "status": "success", "timestamp": NOW}] * 99
    replication_engine.atomic_write_json(str(history), engine.get_history() + recent)
    engine._record_history("other", "success", None, 0)
    assert {h["job_id"] for h in engine.get_history(limit=100)} == {"other"}
    # Reload the job as a new process would, and reject any dependency on the run log.
    engine = replication_engine.ReplicationEngine()
    monkeypatch.setattr(replication_engine, "get_replication_engine", lambda: engine)
    monkeypatch.setattr(engine, "get_history", lambda **kw: pytest.fail("read global history"))
    for _ in range(2):
        engine.update_job_status("photos", "running")
        assert engine.get_job("photos")["last_status"] == "running"
        assert protection_jobs.jobs(NOW)[0]["status"] == "failed"
        v = bv.verdict(NOW)
        assert v["level"] == "failed" and v["newest"]["when"] == NOW - 60
        assert protection_status.status(NOW)["level"] == "stale"
        assert "private detail" not in str(v)
    engine.update_job_status("photos", "success", last_success=NOW)
    assert engine.get_job("photos")["last_completed_status"] == "success"
    engine.update_job_status("photos", "running")
    assert bv.verdict(NOW)["level"] == "fine"


def test_retry_preserves_a_failure_saved_before_per_job_outcomes(replications, monkeypatch, tmp_path):
    from backend.services import replication_engine

    path = str(tmp_path / "jobs.json")
    monkeypatch.setattr(replication_engine, "REPLICATION_JOBS_FILE", path)
    engine = replication_engine.ReplicationEngine()
    monkeypatch.setattr(replication_engine, "get_replication_engine", lambda: engine)
    monkeypatch.setattr(engine, "get_history", lambda **kw: pytest.fail("read global history"))
    job = {"id": "old", "target_type": "remote_ssh", "last_status": "error", "last_success": NOW - 60}
    replication_engine.atomic_write_json(path, [job])
    engine.update_job_status("old", "running")
    assert bv.verdict(NOW)["level"] == "failed"


def test_scheduled_retry_keeps_failure_in_backup_watch_and_overview_until_success(replications, monkeypatch, tmp_path):
    from backend.services import backup_watch, replication_engine, status_summary

    monkeypatch.setattr(replication_engine, "REPLICATION_JOBS_FILE", str(tmp_path / "jobs.json"))
    monkeypatch.setattr(replication_engine, "REPLICATION_HISTORY_FILE", str(tmp_path / "history.json"))
    engine = replication_engine.ReplicationEngine()
    monkeypatch.setattr(replication_engine, "get_replication_engine", lambda: engine)
    engine.create_job({"id": "photos", "name": "Photos", "schedule": "daily"})
    now = replication_engine.time.time()
    engine.update_job_status("photos", "success", last_success=now - 60)
    for status in ("error", "running"):
        engine.update_job_status("photos", status)
        assert backup_watch.overdue_backups(now) == [
            {"id": "photos", "name": "Photos", "kind": "replication", "why": "its last run failed"}
        ]
        assert [row["id"] for row in status_summary._backups()] == ["backup:photos"]
    engine.update_job_status("photos", "success", last_success=now)
    assert backup_watch.overdue_backups(now) == []
    assert status_summary._backups() == []
