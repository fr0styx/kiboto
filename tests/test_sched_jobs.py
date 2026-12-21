"""The main administrator's own scripts in Jobs (sched-1): Coming up lists each one that runs on a
schedule, a run shows while it goes and after it ends, and a failed run needs them. Nobody else sees
any of it, whatever their other rights (the server leaves it out)."""

import time

import pytest

from backend.services import jobs, jobs_schedule, script_jobs
from backend.services import user_scripts as us

MONDAY_0330 = time.mktime((2026, 11, 16, 3, 30, 0, 0, 0, -1))


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "STATE_FILE", str(tmp_path / "scripts.json"))
    monkeypatch.setattr(us, "RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(us, "WORK_DIR", str(tmp_path))
    monkeypatch.setattr(us, "ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "jobs_cleared.json"))
    manager = jobs.JobManager()
    monkeypatch.setattr(jobs, "job_manager", manager)
    monkeypatch.setattr("backend.api.jobs.job_manager", manager)
    us.reset_for_tests()
    yield manager
    for sid in list(us.running()):
        us.stop(sid)
    us.reset_for_tests()


def _other_admin(monkeypatch):
    """An administrator who sees everyone's jobs, but is not the main administrator."""
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {
            "user_id": "u_sam",
            "username": "sam",
            "role_id": "admin_helper",
            "scopes": ["system:manage", "system:config", "system:view", "storage:admin"],
        },
    )
    return {"Authorization": "Bearer x"}


def _wait(sid, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        if sid not in us.running() and us.last_run(sid):
            return us.last_run(sid)
        time.sleep(0.05)
    raise AssertionError("the run did not end")


def _scripts():
    nightly = us.save({"name": "Nightly copy", "body": "true", "schedule": {"kind": "daily", "at": "03:00"}})
    weekly = us.save(
        {"name": "Weekly tidy", "body": "true", "schedule": {"kind": "weekly", "at": "04:00", "days": [6]}}
    )
    paused = us.save({"name": "Paused", "body": "true", "schedule": {"kind": "hourly", "minute": 5}})
    us.set_paused(paused["id"], True)
    by_hand = us.save({"name": "By hand", "body": "true", "schedule": {"kind": "manual"}})
    return nightly, weekly, paused, by_hand


def test_coming_up_names_each_script_that_runs_on_a_schedule():
    nightly, weekly, paused, by_hand = _scripts()
    items = {i["id"]: i for i in jobs_schedule.scripts(MONDAY_0330)}
    assert set(items) == {f"script:{nightly['id']}", f"script:{weekly['id']}"}  # not paused, not by hand
    one = items[f"script:{nightly['id']}"]
    assert one["kind"] == "script" and one["app"] == "tasks" and one["every"] == "daily"
    assert one["title_id"] == "jobs.t.script" and one["title_params"] == {"name": "Nightly copy", "id": nightly["id"]}
    assert one["at"] == us.next_run(us.get(nightly["id"]), MONDAY_0330)
    # only when asked for: the main administrator's
    assert not [i for i in jobs_schedule.coming_up(MONDAY_0330) if i["kind"] == "script"]
    mine = [i for i in jobs_schedule.coming_up(MONDAY_0330, with_scripts=True) if i["kind"] == "script"]
    assert len(mine) == 2


def test_only_the_main_administrator_sees_scripts_in_jobs(client, auth_headers, monkeypatch, fresh):
    _scripts()
    bad = us.save({"name": "Fails", "body": "echo partial; exit 2", "schedule": {"kind": "manual"}})
    us.start(bad["id"], "by_hand", "admin")
    _wait(bad["id"])
    main = client.get("/api/jobs/coming-up", headers=auth_headers).json()
    assert {i["title_params"].get("name") for i in main["items"] if i["kind"] == "script"} == {
        "Nightly copy",
        "Weekly tidy",
    }
    failed = [j for j in client.get("/api/jobs", headers=auth_headers).json()["history"] if j["kind"] == "script"]
    assert len(failed) == 1 and failed[0]["status"] == "error"  # Needs you: a failed run of today
    assert failed[0]["error_id"] == "ev.script_failed_code.msg" and failed[0]["error_params"]["code"] == 2
    assert "partial" not in failed[0]["error"]  # what it printed stays on the scripts page

    import backend.auth

    signed_in = backend.auth.get_current_session
    h = _other_admin(monkeypatch)
    assert script_jobs.visible(None) is False
    theirs = client.get("/api/jobs/coming-up", headers=h).json()
    assert theirs["can_change"] is True and not [i for i in theirs["items"] if i["kind"] == "script"]
    seen = client.get("/api/jobs", headers=h).json()
    assert not [j for part in seen.values() for j in part if j["kind"] == "script"]
    # nor can they take it away from the main administrator's list
    assert client.post(f"/api/jobs/{failed[0]['id']}/dismiss", headers=h).status_code == 404
    client.post("/api/jobs/history/clear", headers=h)
    assert fresh.finished(failed[0]["id"]) is not None
    monkeypatch.setattr(backend.auth, "get_current_session", signed_in)
    assert client.post(f"/api/jobs/{failed[0]['id']}/dismiss", headers=auth_headers).status_code == 200


def test_a_run_shows_while_it_goes_and_how_it_ended(fresh):
    slow = us.save({"name": "Slow", "body": "sleep 30", "schedule": {"kind": "manual"}})
    us.start(slow["id"], "by_hand", "admin")
    going = [j for j in fresh.list(everyone=True)["active"] if j["kind"] == "script"]
    assert len(going) == 1 and going[0]["title_params"]["name"] == "Slow"
    end = time.time() + 5
    while not us.stop(slow["id"]) and time.time() < end:
        time.sleep(0.05)
    _wait(slow["id"])
    ended = [j for j in fresh.list(everyone=True)["history"] if j["kind"] == "script"]
    assert ended[0]["status"] == "cancelled"  # stopped by hand: nothing to look at


def test_a_newer_run_replaces_the_older_failed_one(fresh):
    flaky = us.save({"name": "Flaky", "body": "exit 3", "schedule": {"kind": "manual"}})
    other = us.save({"name": "Other", "body": "exit 4", "schedule": {"kind": "manual"}})

    def run(sid):
        us.start(sid, "by_hand", "admin")
        end = time.time() + 20
        while sid in us.running() and time.time() < end:
            time.sleep(0.05)
        assert sid not in us.running()

    for sid in (flaky["id"], other["id"], flaky["id"]):
        run(sid)

    def failed():
        hist = fresh.list(everyone=True)["history"]
        return sorted(j["title_params"]["name"] for j in hist if j["kind"] == "script" and j["status"] == "error")

    assert failed() == ["Flaky", "Other"]  # one card for Flaky, though it failed twice
    us.save({"name": "Flaky", "body": "true", "schedule": {"kind": "manual"}}, flaky["id"], approved=True)
    run(flaky["id"])
    assert failed() == ["Other"]  # it went well: nothing left to look at


def test_the_words_of_each_end():
    seen = []

    class Fake:
        def finish(self, job_id, status, **kw):
            seen.append((status, kw.get("error_id"), kw.get("error_params")))

    import backend.services.jobs as jm

    real = jm.job_manager
    jm.job_manager = Fake()
    try:
        script_jobs.ended(None, {"ok": True}, "x")  # no job: nothing
        script_jobs.ended("j", {"ok": False, "timed_out": True, "exit_code": -15}, "Late")
        script_jobs.ended("j", {"ok": False, "limit_failed": True, "exit_code": None}, "Fenced")
    finally:
        jm.job_manager = real
    assert seen == [
        ("error", "ev.script_failed_timeout.msg", {"name": "Late", "code": -15}),
        ("error", "ev.script_failed_limit.msg", {"name": "Fenced", "code": "?"}),
    ]
