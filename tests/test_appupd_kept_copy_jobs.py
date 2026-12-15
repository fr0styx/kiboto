"""App Center updates (appupd): after an update the copy kept as the way back is never listed as an
app with an update, the update check's answer follows the new container, a kept copy is refused an
update of its own, and every update (its button, Update all) is a job in Jobs with its steps."""

import threading

import pytest

from backend.services import docker_updates, jobs, safe_update, update_progress, update_runs, whole_app

KEPT = "dozzle.backup.1797276840"
OLD, NEW = "aaaaaaaaaaaa", "bbbbbbbbbbbb"


@pytest.fixture
def cache(monkeypatch):
    """The update check's answer before the update: dozzle has a new version, under name and id."""
    entry = {
        "id": OLD,
        "name": "dozzle",
        "image": "amir20/dozzle:latest",
        "has_update": True,
        "status": "update_available",
        "remote_digest": "sha256:new",
        "local_digest": "amir20/dozzle@sha256:old",
        "update": {"from": "8.1", "to": "8.2"},
    }
    state = {
        "checked_at": 1,
        "total_containers": 1,
        "updates_available_count": 1,
        "containers": {"dozzle": entry, OLD: entry},
        "checked": True,
    }
    monkeypatch.setattr(docker_updates, "_update_cache", state)
    monkeypatch.setattr(docker_updates, "_UPDATING", set())
    return state


@pytest.fixture
def manager(monkeypatch, tmp_path):
    """A Jobs list of its own, its history in a temporary folder."""
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "cleared.json"))
    fresh = jobs.JobManager()
    monkeypatch.setattr(jobs, "job_manager", fresh)
    monkeypatch.setattr(update_runs, "_REPORTS", update_runs.OrderedDict())
    monkeypatch.setattr(update_progress, "storage_slow", lambda: "")
    return fresh


@pytest.fixture(autouse=True)
def _named(monkeypatch):
    """The page sends a container's id; its name (for the job's title) is read from this inspect."""
    names = {OLD: "dozzle", "dozzle": "dozzle", "cccccccccccc": KEPT}
    monkeypatch.setattr(safe_update, "inspect", lambda c: {"Name": f"/{names[c]}"} if c in names else {})


def _mine(listed):
    """Only app-update jobs: another test's background job (a file copy) can end late into this list on CI."""
    return {k: [j for j in v if j.get("kind") == "app_update"] for k, v in listed.items()}


def _docker(monkeypatch, name="dozzle", cid=OLD):
    """A Docker that knows one container and makes a new one for each update (nothing real is touched)."""
    made = []
    monkeypatch.setattr(
        "backend.services.compose_synthesizer.fetch_container_raw_inspect",
        lambda c, **_kw: {
            "Id": cid + "0" * 52,
            "Name": f"/{name}",
            "Config": {"Image": "amir20/dozzle:latest"},
            "State": {"Running": False},
        },
    )
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda img, **_kw: True)

    def recreate(c, **kw):
        made.append((c, kw))
        return {"status": "success", "new_id": NEW, "target_name": name}

    monkeypatch.setattr(docker_updates, "recreate_container", recreate)
    return made


# --- 1. the kept copy is not an app with an update ---------------------------------------------


def test_after_an_update_the_old_id_has_no_entry_and_the_new_container_is_up_to_date(cache, monkeypatch):
    _docker(monkeypatch)
    docker_updates.update_single_container("dozzle", keep_backup=True)
    known = docker_updates.get_cached_update_status()["containers"]
    # the old id is the kept copy's now: its entry (the app's, with an Update button) is gone
    assert OLD not in known
    assert known["dozzle"]["id"] == NEW and known[NEW] is known["dozzle"]
    assert known["dozzle"]["has_update"] is False and known["dozzle"]["status"] == "up_to_date"
    assert known["dozzle"]["local_digest"] == "sha256:new" and "update" not in known["dozzle"]
    assert docker_updates.get_cached_update_status()["updates_available_count"] == 0


def test_the_answer_leaves_kept_copies_out_under_their_name_and_their_id(cache):
    stale = {"id": "cccccccccccc", "name": KEPT, "has_update": True, "status": "update_available"}
    cache["containers"].update({KEPT: stale, "cccccccccccc": stale})
    cache["updates_available_count"] = 2
    status = docker_updates.get_cached_update_status()
    assert set(status["containers"]) == {"dozzle", OLD}
    assert status["updates_available_count"] == 1
    assert KEPT in cache["containers"]  # only the answer is filtered; the cache itself is the check's


def test_an_update_of_a_kept_copy_is_refused_before_anything_runs(cache, monkeypatch):
    made = _docker(monkeypatch, name=KEPT, cid="cccccccccccc")
    with pytest.raises(docker_updates.KeptCopy):
        docker_updates.update_single_container("cccccccccccc")  # asked for by its id
    assert made == []


def test_the_update_button_refuses_a_kept_copy_with_409(client, auth_headers, monkeypatch):
    tried = []
    monkeypatch.setattr(safe_update, "update_container_safely", lambda *a, **_kw: tried.append(a) or {})
    monkeypatch.setattr(update_runs, "start_container_job", lambda *a, **_kw: tried.append(a) or {})
    for body in ({}, {"as_job": True}):
        r = client.post(f"/api/docker/containers/{KEPT}/update-image", json=body, headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "kept_copy"
        assert r.json()["text"]["msg_key"] == "srv.update_kept_copy"
    assert tried == []


def test_the_update_button_answers_409_when_an_id_turns_out_to_be_a_kept_copy(client, auth_headers, monkeypatch):
    def update(name, *a, **_kw):
        raise docker_updates.KeptCopy(docker_updates.kept_copy_said(KEPT))

    monkeypatch.setattr(safe_update, "update_container_safely", update)
    r = client.post("/api/docker/containers/cccccccccccc/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "kept_copy"
    monkeypatch.setattr(safe_update, "inspect", lambda c: {})  # not found by its name: the update itself says so
    r = client.post("/api/docker/containers/cccccccccccc/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "kept_copy"


def test_an_apps_update_leaves_its_kept_copy_out(monkeypatch):
    monkeypatch.setattr(
        "backend.services.docker_stacks.app_details",
        lambda stack: {"containers": [{"name": "dozzle", "id": NEW}, {"name": KEPT, "id": OLD}]},
    )
    known = {
        "dozzle": {"name": "dozzle", "has_update": True},
        OLD: {"name": "dozzle", "has_update": True},  # an answer from before the update
    }
    monkeypatch.setattr(docker_updates, "check_all_container_updates", lambda force=False: {"containers": known})
    assert whole_app.parts_with_updates("dozzle") == ["dozzle"]


# --- 3. every update is a job in Jobs ----------------------------------------------------------


def test_the_update_button_is_a_job_while_it_runs_and_done_after(client, auth_headers, manager, monkeypatch):
    during = []

    def update(name, database_ok=False, reauth=None, bar=None):
        bar.say(0.0, "Keeping a copy first", "jobs.d.app_copy_first", {})
        during.extend(_mine(manager.list(everyone=True))["active"])
        return {"status": "success", "new_id": NEW}

    monkeypatch.setattr(safe_update, "update_container_safely", update)
    r = client.post(f"/api/docker/containers/{OLD}/update-image", headers=auth_headers)  # the page sends its id
    assert r.status_code == 200
    (job,) = during
    assert job["kind"] == "app_update" and job["status"] == "running"
    assert (job["title"], job["title_id"], job["title_params"]) == (
        "Updating dozzle",
        "jobs.d.app_updating",
        {"name": "dozzle"},
    )
    assert job["detail_id"] == "jobs.d.app_copy_first" and job["owner"]
    listed = _mine(manager.list(everyone=True))
    assert listed["active"] == []
    assert [(j["id"], j["status"]) for j in listed["history"]] == [(job["id"], "done")]


def test_an_update_put_back_ends_its_job_as_failed(client, auth_headers, manager, monkeypatch):
    def update(name, *a, **_kw):
        raise safe_update.RolledBack({"app": name, "reason": "it stopped (exit code 1)", "log_tail": "boom"})

    monkeypatch.setattr(safe_update, "update_container_safely", update)
    r = client.post("/api/docker/containers/dozzle/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "update_rolled_back"
    (done,) = _mine(manager.list(everyone=True))["history"]
    assert done["status"] == "error" and done["error_params"]["failed"] == "dozzle"


def test_an_update_that_stops_to_ask_leaves_no_job(client, auth_headers, manager, monkeypatch):
    def update(name, *a, **_kw):
        raise docker_updates.DatabaseUpgradeWaiting(name, "postgres:15", "postgres:16")

    monkeypatch.setattr(safe_update, "update_container_safely", update)
    r = client.post("/api/docker/containers/dozzle/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "database_upgrade_waiting"
    assert _mine(manager.list(everyone=True)) == {"active": [], "history": []}
    assert not update_runs._REPORTS


def test_a_failed_update_ends_its_job_with_the_reason(manager, monkeypatch):
    def update(name, *a, **_kw):
        raise RuntimeError("no space left on device")

    monkeypatch.setattr(safe_update, "update_container_safely", update)
    with pytest.raises(RuntimeError):
        update_runs.update_now("dozzle", "sam")
    (done,) = _mine(manager.list(everyone=True))["history"]
    assert done["status"] == "error" and done["owner"] == "sam"
    (line,) = [ln for r in update_runs._REPORTS.values() for ln in r["apps"]]
    assert line["status"] == "failed" and "no space left" in line["reason"]


def test_update_all_names_how_many_apps_it_updates(manager, monkeypatch):
    apps = [
        ("dozzle", {"stack": "", "parts": [{"name": "dozzle"}]}),
        ("kuma", {"stack": "", "parts": [{"name": "kuma"}]}),
    ]
    monkeypatch.setattr(update_runs, "candidates", lambda only=None: apps if only is None else apps[:1])
    monkeypatch.setattr(update_progress, "copy_weights", lambda names: [1.0] * len(names))
    ended = threading.Event()
    monkeypatch.setattr(update_runs, "_run_app", lambda job_id, app, info, bar=None: update_runs._line(app, "updated"))
    real_finish = update_runs._finish
    monkeypatch.setattr(update_runs, "_finish", lambda job_id, lines: real_finish(job_id, lines) or ended.set())
    res = update_runs.start_update_all("sam")
    assert ended.wait(5)
    (job,) = [j for j in manager.list(everyone=True)["history"] if j["id"] == res["job_id"]]
    assert (job["title"], job["title_id"], job["title_params"], job["status"]) == (
        "Updating 2 apps",
        "jobs.t.apps_updating",
        {"count": 2},
        "done",
    )
    ended.clear()
    one = update_runs.start_update_all("sam", only=["dozzle"])
    assert ended.wait(5)
    (job,) = [j for j in manager.list(everyone=True)["history"] if j["id"] == one["job_id"]]
    assert (job["title"], job["title_id"], job["title_params"]) == (
        "Updating dozzle",
        "jobs.d.app_updating",
        {"name": "dozzle"},
    )


def test_one_update_says_each_step_on_the_bar(cache, manager, monkeypatch):
    seen = []
    monkeypatch.setattr(manager, "update", lambda job_id, **f: seen.append(f))
    made = _docker(monkeypatch)
    monkeypatch.setattr(safe_update, "inspect", lambda n: {"Id": OLD, "Name": "/dozzle", "State": {}})
    monkeypatch.setattr(docker_updates, "check_database_jump", lambda info, ok: None)
    monkeypatch.setattr(safe_update, "guard_data", lambda app, inspects, stack="", **_kw: {"kind": "none"})
    monkeypatch.setattr("backend.services.app_way_back.remember_way_back", lambda *a, **_kw: None)
    safe_update.update_container_safely("dozzle", bar=update_progress.Bar("job:1").part(0))
    assert made and [ln["detail_id"] for ln in seen] == [
        "jobs.d.app_copy_first",
        "jobs.d.app_updating",
        "jobs.d.apply_getting",
        "appact.restart_doing",
    ]
    assert seen[2]["detail_params"]["image"] == "amir20/dozzle:latest"
    percents = [ln["percent"] for ln in seen]
    assert percents == sorted(percents) and percents[-1] < 80.0
    assert docker_updates.STEP.get() is None  # said only inside its own update


def test_a_whole_apps_parts_say_their_steps_in_their_own_share(manager, monkeypatch):
    seen = []
    monkeypatch.setattr(manager, "update", lambda job_id, **f: seen.append(f))
    steps = update_progress.AppSteps(update_progress.Bar("job:1").part(0))
    steps.updating(1, 2, "db")
    steps.step("getting", "postgres:16")
    steps.step("restarting", "db")
    steps.step("other", "x")  # a step it does not know says nothing
    assert [ln["detail_id"] for ln in seen] == ["jobs.d.app_updating", "jobs.d.apply_getting", "appact.restart_doing"]
    assert [round(ln["percent"], 6) for ln in seen] == [40.0, 44.0, 64.0]
    update_progress.AppSteps(None).step("getting", "x")  # outside a job: nothing
    assert len(seen) == 3
