"""Jobs as the boards draw it (jobscv-a): what each job waits for, "Start now" for a run held for
sleeping drives (asked first by the page, refused without the scopes of the app's own Run now),
one failed job taken off the list, a backup's last run in the history, and "Coming up" read from
the apps' saved schedules without starting or waking anything."""

import time

import pytest
from fastapi import HTTPException

from backend.api import jobs as jobs_api
from backend.services import jobs, jobs_schedule, jobs_waits, sleep_wait


class _Who:
    def __init__(self, name, *scopes):
        self.username, self._scopes = name, set(scopes)

    def has_scope(self, s):
        return "*" in self._scopes or s in self._scopes


ADMIN = _Who("sam", "*")
ALEX = _Who("alex", "files:read")
BACKUP_MANAGER = _Who("den", "backup:manage")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "jobs_cleared.json"))
    monkeypatch.setattr(jobs.job_manager, "_history", [])
    monkeypatch.setattr(jobs.job_manager, "_history_loaded", True)
    monkeypatch.setattr(jobs.job_manager, "_cleared", set())
    monkeypatch.setattr(jobs.job_manager, "_jobs", {})
    monkeypatch.setattr(sleep_wait, "_WAITING", set())
    monkeypatch.setattr(jobs, "SOURCES", {})  # only the work these tests make (other tests leave finished jobs)


# --- waiting for sleeping drives, and Start now ---------------------------------------------------


@pytest.fixture
def backups(monkeypatch):
    from backend.services import backup_engine

    started = []
    rows = [{"id": "b1", "name": "Old projects", "last_status": "idle"}]
    monkeypatch.setattr(backup_engine, "get_backup_jobs", lambda: rows)
    monkeypatch.setattr(backup_engine, "is_job_running", lambda _id: False)
    monkeypatch.setattr(backup_engine, "execute_backup_job", lambda job_id, **_kw: started.append(job_id))

    class _Now:  # the run's thread, run at once: nothing to wait for
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(jobs_waits, "Thread", _Now)
    return started


def test_runs_held_for_sleeping_drives_are_waiting_rows(monkeypatch, backups):
    from backend.services import tiering

    monkeypatch.setattr(tiering, "folders", lambda: [{"id": "t1", "name": "Media"}])
    sleep_wait._WAITING.update({"backup:b1", "tiering:t1", "nobody:x"})
    rows = {j.id: j for j in jobs_waits.waiting()}
    b = rows["wait:backup:b1"]
    assert (b.kind, b.status, b.wait, b.can_start_now) == ("backup", "queued", "drive_asleep", True)
    assert b.title == "Back up “Old projects”" and b.title_params == {"name": "Old projects"}
    t = rows["wait:tiering:t1"]
    assert t.kind == "mover" and not t.can_start_now  # only backups and replications start from Jobs
    assert rows["wait:nobody:x"].title == "Scheduled work"
    # the list shows them to administrators (system jobs), with why they wait
    monkeypatch.setattr(jobs, "SOURCES", {"wait": (jobs_waits.waiting, None)})
    listed = {j["id"]: j for j in jobs.job_manager.list(everyone=True)["active"]}
    assert listed["wait:backup:b1"]["wait"] == "drive_asleep"
    assert jobs.job_manager.list(owner="alex")["active"] == []


def test_a_name_that_cant_be_read_falls_back_to_the_id(monkeypatch):
    from backend.services import backup_engine

    def broken():
        raise OSError("no file")

    monkeypatch.setattr(backup_engine, "get_backup_jobs", broken)
    assert jobs_waits._name_of("backup", "b9") == "b9"
    assert jobs_waits._name_of("vm_snap", "vm1") == "vm1"


def test_start_now_starts_a_waiting_backup_once(backups):
    assert jobs_waits.start_now("backup:b1") is False  # it does not wait: nothing to start
    sleep_wait._WAITING.add("backup:b1")
    assert jobs_waits.start_now("backup:b1") is True
    assert backups == ["b1"]
    assert not sleep_wait.waiting("backup:b1")  # it no longer waits
    sleep_wait._WAITING.add("tiering:t1")
    assert jobs_waits.start_now("tiering:t1") is False  # no starter for it


def test_start_now_refuses_a_running_or_gone_backup(monkeypatch, backups):
    from backend.services import backup_engine

    sleep_wait._WAITING.update({"backup:b1", "backup:gone"})
    monkeypatch.setattr(backup_engine, "is_job_running", lambda _id: True)
    assert jobs_waits.start_now("backup:b1") is False
    assert jobs_waits.start_now("backup:gone") is False
    assert sleep_wait.waiting("backup:b1")  # still owed: the scheduler starts it when they wake


def test_start_now_for_a_replication(monkeypatch):
    from backend.services import replication_engine

    class _Eng:
        def __init__(self):
            self.ran = []

        def get_job(self, _id):
            return {"name": "To the other NAS"}

        def run_job_async(self, job_id):
            if job_id == "gone":
                raise ValueError("Job gone not found")
            self.ran.append(job_id)
            return {"status": "started", "job_id": job_id}

    eng = _Eng()
    monkeypatch.setattr(replication_engine, "get_replication_engine", lambda: eng)
    sleep_wait._WAITING.update({"replication:r1", "replication:gone"})
    assert jobs_waits.waiting()[1].title == "Copy “To the other NAS” to its replica"
    assert jobs_waits.start_now("replication:r1") is True and eng.ran == ["r1"]
    assert jobs_waits.start_now("replication:gone") is False


def test_the_start_now_route_checks_who_and_what(backups):
    with pytest.raises(HTTPException) as e:
        jobs_api.start_job_now("job:abc", ADMIN)
    assert e.value.status_code == 404  # not a waiting run
    with pytest.raises(HTTPException) as e:
        jobs_api.start_job_now("wait:tiering:t1", ADMIN)
    assert e.value.status_code == 404  # it can't be started from Jobs
    with pytest.raises(HTTPException) as e:
        jobs_api.start_job_now("wait:backup:b1", ALEX)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        jobs_api.start_job_now("wait:backup:b1", BACKUP_MANAGER)
    assert e.value.status_code == 409  # it no longer waits
    sleep_wait._WAITING.add("backup:b1")
    assert jobs_api.start_job_now("wait:backup:b1", BACKUP_MANAGER) == {"status": "started", "id": "wait:backup:b1"}


def test_a_pass_that_waits_says_why():
    report = jobs.PassReport("photo_thumbs", "Making the small pictures sharper", "jobs.t.photo_thumbs")
    report.note("done", lambda: ("12 left", None))
    (row,) = jobs.job_manager.list(everyone=True)["active"]
    assert row["wait"] == ""
    report.note("standby", lambda: ("12 left", None))
    (row,) = jobs.job_manager.list(everyone=True)["active"]
    assert (row["status"], row["wait"]) == ("paused", "standby")
    report.note("done", lambda: ("11 left", None))
    assert jobs.job_manager.list(everyone=True)["active"][0]["wait"] == ""


# --- one failure taken off the list; a backup's last run ------------------------------------------


def test_dismiss_takes_one_finished_job_off_the_list():
    mine = jobs.job_manager.register("transfer", "Copy", owner="alex")
    jobs.job_manager.finish(mine.id, "error", error="full")
    other = jobs.job_manager.register("transfer", "Copy", owner="den")
    jobs.job_manager.finish(other.id, "error", error="full")
    assert jobs.job_manager.dismiss(other.id, owner="alex") is False  # not theirs
    assert jobs.job_manager.dismiss(mine.id, owner="alex") is True
    assert [j["id"] for j in jobs.job_manager.list(everyone=True)["history"]] == [other.id]
    jobs.job_manager._remember({"id": mine.id, "status": "error"})  # a source can't bring it back
    assert [j["id"] for j in jobs.job_manager.list(everyone=True)["history"]] == [other.id]
    assert jobs.job_manager.dismiss(other.id, everyone=True) is True
    assert jobs.job_manager.dismiss("job:nope", everyone=True) is False


def test_the_dismiss_route(monkeypatch):
    done = jobs.job_manager.register("transfer", "Copy", owner="alex")
    jobs.job_manager.finish(done.id, "error")
    with pytest.raises(HTTPException) as e:
        jobs_api.dismiss_job(done.id, _Who("den", "files:read"))
    assert e.value.status_code == 404
    assert jobs_api.dismiss_job(done.id, ALEX) == {"cleared": 1}


def test_a_backups_last_run_reaches_the_history_once_per_run(monkeypatch):
    from backend.services import backup_engine

    now = 1_800_000_000.0
    rows = [
        {
            "id": "b1",
            "name": "Family",
            "last_status": "error",
            "last_error": "USB drive gone",
            "last_run_at": now - 600,
        },
        {"id": "b2", "name": "Photos", "last_status": "success", "last_run_at": now - 5 * 86400},
        {"id": "b3", "name": "Music", "last_status": "running", "last_started_at": now - 60},
        {"id": "b4", "name": "Never", "last_status": "idle"},
    ]
    monkeypatch.setattr(backup_engine, "get_backup_jobs", lambda: rows)
    out = {j.id: j for j in jobs._backups(now)}
    assert set(out) == {f"backup:b1:{int(now - 600)}", "backup:b3"}  # an old run is not offered again
    failed = out[f"backup:b1:{int(now - 600)}"]
    assert (failed.status, failed.error, failed.finished_at) == ("error", "USB drive gone", now - 600)
    assert out["backup:b3"].status == "running" and out["backup:b3"].finished_at is None


# --- Coming up ----------------------------------------------------------------------------------


def test_next_at_lands_on_its_hour_and_day():
    now = time.mktime((2026, 12, 13, 10, 30, 0, 0, 0, -1))  # Sun 13 Dec 2026, 10:30 here
    t = time.localtime(jobs_schedule.next_at(now, 2))
    assert (t.tm_mday, t.tm_hour, t.tm_min) == (14, 2, 0)  # tonight's 02:00 is tomorrow's date
    t = time.localtime(jobs_schedule.next_at(now, 11, 15))
    assert (t.tm_mday, t.tm_hour, t.tm_min) == (13, 11, 15)
    t = time.localtime(jobs_schedule.next_at(now, 4, weekday=6))
    assert (t.tm_mday, t.tm_wday) == (20, 6)  # next Sunday: today's 04:00 has passed
    t = time.localtime(jobs_schedule.next_at(now, 1, month_day=1))
    assert (t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour) == (2027, 1, 1, 1)


class _Platform:
    """A storage layer for Coming up: "unraid" runs its own checks; "generic_linux" is Kiboto's own."""

    def __init__(self, name="unraid", pools=()):
        self.name, self.pools = name, list(pools)

    def get_platform_type(self):
        return type("T", (), {"value": self.name})()

    def get_capabilities(self):
        return type("C", (), {"can_trigger_scrub": True})()

    def list_pools(self):
        return self.pools

    def scrub_result(self, pool):
        return {"finished_at": pool.finished}


def _no_more_schedules(monkeypatch, tmp_path, platform=None):
    """The schedules jobscv-b added to Coming up, each from an empty or known place: no pool of
    Kiboto's own, no app hour, no replica or machine plans, a data folder copied a day ago."""
    from backend import config
    from backend.hardware import pal_storage
    from backend.services import app_center_settings, replication_engine, scheduler, vm_backup_plans

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: platform or _Platform())
    monkeypatch.setattr(app_center_settings, "SETTINGS_FILE", str(tmp_path / "app_center.json"))
    monkeypatch.setattr(scheduler, "_APP_UPDATES", {"at": 0.0, "running": False})
    monkeypatch.setattr(replication_engine, "REPLICATION_JOBS_FILE", str(tmp_path / "replication.json"))
    monkeypatch.setattr(vm_backup_plans, "PLANS_FILE", str(tmp_path / "vm_plans.json"))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))


@pytest.fixture
def schedules(monkeypatch, tmp_path):
    from backend.services import backup_engine, offsite_backup, rag_engine, scheduler, snapshot_service

    now = time.mktime((2026, 12, 13, 10, 30, 0, 0, 0, -1))
    monkeypatch.setattr(
        backup_engine,
        "get_backup_jobs",
        lambda: [
            {
                "id": "b1",
                "name": "Family documents",
                "schedule": "daily",
                "last_run_at": now - 3600,
                "retention_count": 7,
            },
            {"id": "b2", "name": "By hand", "schedule": "manual"},
            {"id": "b3", "name": "Off", "schedule": "daily", "enabled": False},
        ],
    )
    monkeypatch.setattr(
        offsite_backup, "list_repos", lambda: [{"id": "o1", "name": "Cloud", "hour": 3}, {"id": "o2", "hour": None}]
    )
    monkeypatch.setattr(
        snapshot_service,
        "list_schedules",
        lambda: (
            [{"share": s, "every": "daily", "last_run": now - 7200} for s in ("Photos", "Documents", "Music", "Films")]
            + [{"share": "Scratch", "every": "hourly", "last_run": now - 4000}]
        ),
    )
    smart = {
        "enabled": True,
        "short_test_interval": "weekly",
        "short_test_day": 6,
        "short_test_hour": 4,
        "extended_test_interval": "monthly",
        "extended_test_day": 15,
        "extended_test_hour": 3,
        "scrub_interval": "monthly",
        "scrub_day": 1,
        "scrub_hour": 1,
    }
    monkeypatch.setattr(scheduler, "get_smart_schedule", lambda: smart)
    _no_more_schedules(monkeypatch, tmp_path)
    cfg = tmp_path / "rag_config.json"
    cfg.write_text('{"enabled": true, "watched_paths": ["/data/Documents"]}')
    monkeypatch.setattr(rag_engine, "RAG_CONFIG_PATH", str(cfg))
    return now, smart, cfg


def test_coming_up_lists_every_apps_schedule_soonest_first(schedules):
    now, _smart, _cfg = schedules
    items = jobs_schedule.coming_up(now)
    by_id = {i["id"]: i for i in items}
    assert set(by_id) == {
        "backup:b1",
        "offsite:o1",
        "snapshots:daily",
        "snapshots:hourly",
        "smart:short",
        "smart:long",
        "scrub:default",
        "apps:updates",
        "data:daily",
        "kib:read",
    }
    assert by_id["backup:b1"]["at"] == now - 3600 + 86400 and by_id["backup:b1"]["note_params"] == {"n": 7}
    assert by_id["snapshots:hourly"]["at"] == now  # already due: it may be waiting for its drives
    assert by_id["snapshots:daily"]["note"] == "Documents, Films, Music +1"
    assert by_id["smart:short"]["app"] == "drive-health" and time.localtime(by_id["smart:short"]["at"]).tm_wday == 6
    assert time.localtime(by_id["scrub:default"]["at"]).tm_mday == 1
    assert by_id["kib:read"]["at"] is None and by_id["kib:read"]["every"] == "idle"
    ats = [i["at"] for i in items if i["at"] is not None]
    assert ats == sorted(ats) and items[-1]["id"] == "kib:read"  # waiting for an idle NAS goes last


def test_coming_up_follows_what_is_turned_off(schedules):
    now, smart, cfg = schedules
    smart.update(enabled=False, scrub_interval="disabled")
    cfg.write_text('{"enabled": true, "watched_paths": ["/x"], "schedule_enabled": true, "schedule_start": "01:30"}')
    by_id = {i["id"]: i for i in jobs_schedule.coming_up(now)}
    assert not {"smart:short", "smart:long", "scrub:default"} & set(by_id)
    kib = by_id["kib:read"]
    assert kib["every"] == "window" and kib["note_params"] == {"start": "01:30", "end": "06:00"}
    assert time.localtime(kib["at"])[3:5] == (1, 30)
    cfg.write_text('{"enabled": true, "watched_paths": ["/x"], "schedule_enabled": true, "schedule_start": "soon"}')
    assert {i["id"]: i for i in jobs_schedule.coming_up(now)}["kib:read"]["at"] is None
    cfg.write_text('{"enabled": false}')
    assert "kib:read" not in {i["id"] for i in jobs_schedule.coming_up(now)}


def test_a_schedule_that_cant_be_read_is_left_out(schedules, monkeypatch):
    from backend.services import offsite_backup

    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr(offsite_backup, "list_repos", broken)
    ids = {i["id"] for i in jobs_schedule.coming_up(schedules[0])}
    assert "offsite:o1" not in ids and "backup:b1" in ids


def test_coming_up_route_for_everyone_with_change_for_admins(schedules, client, auth_headers):
    body = client.get("/api/jobs/coming-up", headers=auth_headers).json()
    assert body["can_change"] is True and {i["id"] for i in body["items"]} >= {"backup:b1", "kib:read"}
    assert jobs_api.jobs_coming_up(ALEX)["can_change"] is False


def _english():
    import json
    import re
    from pathlib import Path

    en = (Path(__file__).parent.parent / "frontend/src/locales/en.js").read_text(encoding="utf-8")
    return {k: json.loads(v) for k, v in re.findall(r'^  "((?:jobs\.w|jobs\.cu)\.[\w.]+)": (".*"),$', en, re.M)}


def _fill(words, params):
    for k, v in (params or {}).items():
        words = words.replace("{" + k + "}", str(v))
    return words


def test_the_server_sends_the_same_english_as_the_page(schedules, monkeypatch, tmp_path):
    """English readers get these words from the server (en-late leaves jobs.w.* and jobs.cu.* out)."""
    en = _english()
    for _kind, key, words in jobs_waits._TITLES.values():
        assert en[key] == words, key
    now, _smart, cfg = schedules
    from backend.services import calendar_store

    calendar_store.transact(lambda s: s.update(feeds=[{"id": "f1", "url": "https://cal.example.org/a.ics"}]))
    seen = set()
    for kib in (
        '{"enabled": true, "watched_paths": ["/x"]}',
        '{"enabled": true, "watched_paths": ["/x"], "schedule_enabled": true}',
    ):
        cfg.write_text(kib)
        for item in jobs_schedule.coming_up(now):
            for part in ("title", "note"):
                key = item[part + "_id"]
                if key:
                    seen.add(key)
                    assert _fill(en[key], item[part + "_params"]) == item[part], key
    # where Kiboto owns the pools: each pool's own monthly check instead of the single one
    from backend.services import protection_jobs

    pool = type("P", (), {"id": "tank", "name": "Media", "fs_type": "zfs", "finished": now - 40 * 86400})()
    _no_more_schedules(monkeypatch, tmp_path, _Platform("generic_linux", [pool]))
    monkeypatch.setattr(protection_jobs, "scrub_enabled", lambda p, s=None: True)
    monkeypatch.setattr(protection_jobs, "scrub_settings", lambda: {})
    for item in jobs_schedule.coming_up(now):
        for part in ("title", "note"):
            key = item[part + "_id"]
            if key:
                seen.add(key)
                assert _fill(en[key], item[part + "_params"]) == item[part], key
    assert {k for k in en if k.startswith("jobs.cu.")} <= seen
