"""App Center part 2 (appcv-b): the household's choices in App Center → Settings, each one followed.

Every choice not saved keeps what Kiboto did before (7 days of way back, no tidying, no scheduled
cleanup, adults may ask, every alert on). The days chosen are the way back's days; asking can be
turned off; each kind of news about apps can be turned off; the scheduled cleanup of unused images
runs at 04:00 only while the apps' drive is awake; "Restart if it stops" gives up after 5 tries."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.services import app_center_prefs as prefs
from backend.services import app_center_settings as acs
from backend.services import app_requests as ar
from backend.services import app_way_back as wb
from backend.services import docker_updates as du
from backend.services import scheduler
from backend.users_db import create_user, get_user_by_username


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(acs, "SETTINGS_FILE", str(tmp_path / "app_center.json"))
    monkeypatch.setattr(ar, "REQUESTS_FILE", str(tmp_path / "app_requests.json"))
    monkeypatch.setattr(du, "DOCKER_POLICIES_FILE", str(tmp_path / "policies.json"))
    monkeypatch.setattr(wb, "WAY_BACK_FILE", str(tmp_path / "way_back.json"))
    monkeypatch.setattr(du, "_host_auths", lambda: {})
    return tmp_path


@pytest.fixture
def sent(monkeypatch):
    out: list = []
    monkeypatch.setattr(
        "backend.services.notifications.send_notification", lambda *a, **k: out.append(k) or {"dispatched": True}
    )
    return out


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- the choices themselves -------------------------------------------------------------------------


def test_choices_never_saved_are_what_kiboto_did_before():
    assert prefs.read() == {
        "keep_days": 7,
        "tidy_on_remove": False,
        "image_cleanup": "off",
        "others_may_ask": True,
        "alerts": {k: True for k in prefs.ALERTS},
        "install_by": "admins",
        "new_open": "admins",
        "new_reach": "home",
        "new_sign_in": True,
        "power_grace": 0,
        "docker_range": "",
    }
    v = acs.view()
    assert (v["way_back_days"], v["keep_days"], v["image_cleanup"], v["others_may_ask"]) == (7, 7, "off", True)


def test_saved_choices_are_kept_and_a_damaged_file_counts_as_unsaved(files):
    out = prefs.save({"keep_days": 30, "tidy_on_remove": True, "alerts": {"git": False}})
    assert (out["keep_days"], out["tidy_on_remove"], out["alerts"]["git"], out["alerts"]["crash"]) == (
        30,
        True,
        False,
        True,
    )
    out = prefs.save({"alerts": {"crash": False}})
    assert out["alerts"]["git"] is False and out["alerts"]["crash"] is False  # one alert at a time
    assert prefs.keep_days() == 30 and not prefs.alert_on("git") and prefs.alert_on("unknown")
    (files / "app_center_prefs.json").write_text(
        json.dumps({"keep_days": True, "image_cleanup": "hourly", "alerts": []})
    )
    assert prefs.read()["keep_days"] == 7 and prefs.read()["image_cleanup"] == "off"
    (files / "app_center_prefs.json").write_text("[1, 2]")
    assert prefs.read()["others_may_ask"] is True


@pytest.mark.parametrize(
    "bad",
    [
        {"keep_days": 3},
        {"keep_days": True},
        {"tidy_on_remove": "yes"},
        {"image_cleanup": "hourly"},
        {"alerts": {"weather": True}},
        {"alerts": {"crash": "off"}},
        {"alerts": ["crash"]},
    ],
)
def test_bad_choices_are_refused(bad):
    with pytest.raises(ValueError):
        acs.change(bad)
    assert prefs.read()["keep_days"] == 7


def test_settings_api_reads_and_saves_the_choices(client, auth_headers):
    res = client.put(
        "/api/docker/app-center/settings",
        json={"keep_days": 1, "image_cleanup": "weekly", "others_may_ask": False, "alerts": {"updates": False}},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["keep_days"], body["way_back_days"], body["image_cleanup"], body["others_may_ask"]) == (
        1,
        1,
        "weekly",
        False,
    )
    assert body["alerts"]["updates"] is False and body["alerts"]["guard"] is True
    assert client.get("/api/docker/app-center/settings", headers=auth_headers).json()["keep_days"] == 1
    bad = client.put("/api/docker/app-center/settings", json={"alerts": {"weather": True}}, headers=auth_headers)
    assert bad.status_code == 400
    assert client.put("/api/docker/app-center/settings", json={"keep_days": 3}, headers=auth_headers).status_code == 422


def test_a_refused_choice_saves_nothing_else(client, auth_headers):
    res = client.put(
        "/api/docker/app-center/settings",
        json={"default_policy": "auto", "alerts": {"weather": True}},
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert acs.view()["default_policy"] == "notify"


# --- the choices followed ---------------------------------------------------------------------------


def test_the_way_back_lasts_the_days_chosen():
    done = [{"target_name": "photos-web", "old_id": "old1", "new_id": "new1"}]
    prefs.save({"keep_days": 1})
    wb.remember_way_back("photos", done, "abk_1", now=1000.0)
    prefs.save({"keep_days": 30})
    wb.remember_way_back("notes", [{"target_name": "n", "old_id": "o2", "new_id": "n2"}], "abk_2", now=1000.0)
    records = json.loads(Path(wb.WAY_BACK_FILE).read_text())
    assert records["photos"]["until"] == 1000.0 + 86400
    assert records["notes"]["until"] == 1000.0 + 30 * 86400


def test_asking_for_apps_can_be_turned_off(client, sent):
    jo = _login(client, "joaskoff", "share_user")
    prefs.save({"others_may_ask": False})
    assert client.get("/api/apps/requests/mine", headers=jo).json()["can_ask"] is False
    res = client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=jo)
    assert res.status_code == 403 and res.json()["error"] == "app_request_off"
    assert sent == []
    prefs.save({"others_may_ask": True})
    assert client.get("/api/apps/requests/mine", headers=jo).json()["can_ask"] is True


def test_an_app_that_needs_a_look_is_not_told_when_crashes_are_off(monkeypatch):
    from backend.services import app_watch

    monkeypatch.setattr(app_watch, "_TOLD", {})
    monkeypatch.setattr(app_watch, "_DOCKER", {"misses": 0, "told": False})
    told: list = []
    send = lambda title, msg, **k: told.append(k["dedup_key"])  # noqa: E731
    prefs.save({"alerts": {"crash": False}})
    up = {"available": True, "answering": True}
    assert app_watch.look([{"name": "jellyfin", "condition": "crashed", "needs_look": True}], up, send) == []
    assert told == []
    assert app_watch.look([], {"available": True, "answering": False}, send) == []  # Docker itself is still told
    app_watch.look([], {"available": True, "answering": False}, send)
    app_watch.look([], {"available": True, "answering": False}, send)
    assert told  # Docker not answering is not an app's news


def test_update_alerts_follow_their_switches(sent):
    from backend.services import app_updates as au

    prefs.save({"alerts": {"updates": False}})
    au._tell({"": ["jellyfin"], "password": ["vault"], "database": ["immich"]})
    assert [k["dedup_key"] for k in sent] == ["app-updates-password:vault"]  # a waiting database is an update
    sent.clear()
    prefs.save({"alerts": {"updates": True, "password": False}})
    au._tell({"": ["jellyfin"], "password": ["vault"]})
    assert [k["dedup_key"] for k in sent] == ["app-updates:jellyfin"]


def test_the_data_guard_and_git_alerts_follow_their_switches(sent):
    from backend.services import app_data_guard as guard
    from backend.services import git_stacks

    prefs.save({"alerts": {"guard": False, "git": False}})
    guard._tell_kept("photos", {"snapshots": []}, "abk_1")
    git_stacks.tell("site", "0123456789abcdef", "new page")
    assert sent == []
    prefs.save({"alerts": {"guard": True, "git": True}})
    guard._tell_kept("photos", {"snapshots": []}, "abk_1")
    git_stacks.tell("site", "0123456789abcdef", "new page")
    assert len(sent) == 2


# --- the scheduled cleanup of unused images ---------------------------------------------------------


def _at(wday_hour):
    """A local time on the given weekday (0 Monday … 6 Sunday) and hour."""
    wday, hour = wday_hour
    base = time.mktime((2026, 12, 14, hour, 10, 0, 0, 0, -1))  # 14 Dec 2026 is a Monday
    return base + wday * 86400


def test_the_cleanup_is_due_at_four_daily_or_on_sundays():
    assert not prefs.cleanup_due(_at((0, 4)), 0.0)  # off until chosen
    prefs.save({"image_cleanup": "daily"})
    assert prefs.cleanup_due(_at((0, 4)), 0.0)
    assert not prefs.cleanup_due(_at((0, 5)), 0.0)
    assert not prefs.cleanup_due(_at((0, 4)), _at((0, 4)) - 600)  # once a day
    prefs.save({"image_cleanup": "weekly"})
    assert not prefs.cleanup_due(_at((0, 4)), 0.0)
    assert prefs.cleanup_due(_at((6, 4)), 0.0)


def test_the_scheduler_cleans_only_while_the_apps_drive_is_awake(monkeypatch):
    from backend.services import docker_cleanup

    jobs: list = []
    monkeypatch.setattr(docker_cleanup, "start_prune_job", lambda **k: jobs.append(k))
    asleep = {"v": True}
    monkeypatch.setattr(scheduler, "_apps_disk_asleep", lambda: asleep["v"])
    now = _at((0, 4))
    scheduler._maybe_clean_app_images(now)
    assert jobs == []  # off
    prefs.save({"image_cleanup": "daily"})
    scheduler._maybe_clean_app_images(now)
    assert jobs == []  # the drive sleeps: left for the next day
    asleep["v"] = False
    scheduler._maybe_clean_app_images(now + 60)
    assert jobs == []  # tried today already
    scheduler._maybe_clean_app_images(now + 86400)
    assert jobs == [dict(prune_images=True, all_images=True, prune_networks=False, prune_build_cache=False)]


def test_the_apps_drive_is_asked_without_waking_it(monkeypatch):
    from backend.services import app_catalog, container_mutator, sleep_wait

    asked: list = []
    monkeypatch.setattr(app_catalog, "default_storage_root", lambda: "/srv/appdata")
    monkeypatch.setattr(container_mutator, "docker_request", lambda m, p, **k: (200, {"DockerRootDir": "/srv/docker"}))
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: asked.append(p) or p == "/srv/docker")
    assert scheduler._apps_disk_asleep() is True
    assert asked == ["/srv/appdata", "/srv/docker"]

    def no_docker(*a, **k):
        raise OSError("no socket")

    monkeypatch.setattr(container_mutator, "docker_request", no_docker)
    assert scheduler._apps_disk_asleep() is False


# --- Restart if it stops ----------------------------------------------------------------------------


def test_restart_if_it_stops_gives_up_after_five_tries(monkeypatch):
    from backend.hardware import docker_stats
    from backend.services import container_mutator as cmu

    calls: list = []
    monkeypatch.setattr(cmu, "_docker_request", lambda m, p, body=None, **k: calls.append(body) or (200, {}))
    forgot: list = []
    monkeypatch.setattr(docker_stats, "forget_answers", lambda: forgot.append(1))
    cmu.update_container_resources("abc123", restart_policy="on-failure")
    cmu.update_container_resources("abc123", restart_policy="unless-stopped")
    assert calls[0]["RestartPolicy"] == {"Name": "on-failure", "MaximumRetryCount": 5}
    assert calls[1]["RestartPolicy"] == {"Name": "unless-stopped"}
    assert forgot == [1, 1]  # the next list shows the change at once


def test_forget_answers_empties_the_cached_list():
    from backend.hardware import docker_stats

    docker_stats._CACHED_CONTAINERS = [{"name": "x"}]
    docker_stats._LAST_DOCKER_POLL = 99.0
    docker_stats.forget_answers()
    assert docker_stats._CACHED_CONTAINERS == [] and docker_stats._LAST_DOCKER_POLL == 0.0
