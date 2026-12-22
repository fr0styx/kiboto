"""E2: once a day every app's new versions are told about once or installed by themselves, as each
app chose (tell me is the default). E3: an update keeps a way back for some days, and a copy of the
app's folders is made before a whole-app update (no copy, no update)."""

import json

import pytest

from backend.services import app_updates as au
from backend.services import app_way_back as wb


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "WAY_BACK_FILE", str(tmp_path / "way_back.json"))
    monkeypatch.setattr(au, "ANNOUNCED_FILE", str(tmp_path / "announced.json"))
    return tmp_path


DONE = [{"target_name": "photos-web", "old_id": "old1", "new_id": "new1", "backup_name": "photos-web-old"}]


def test_an_app_follows_its_parts_choices():
    assert au._choice([{"update_policy": "auto"}, {"update_policy": "auto"}]) == "auto"
    assert au._choice([{"update_policy": "auto"}, {"update_policy": "notify"}]) == "notify"
    assert au._choice([{"update_policy": "auto"}, {"update_policy": "off"}]) == "off"
    assert au._choice([{}]) == "notify"  # nothing chosen: told about


def test_a_way_back_lasts_its_days_and_then_the_old_containers_go(files, monkeypatch):
    from backend.services import whole_app

    dropped = []
    monkeypatch.setattr(wb, "drop_old", lambda parts: dropped.extend(p["old_id"] for p in parts))
    wb.remember_way_back("photos", DONE, "abk_photos_1", now=1000.0)
    wb.remember_way_back("empty", [{"target_name": "x"}], now=1000.0)  # nothing kept: no way back
    assert wb.way_back(now=2000.0) == {
        "photos": {
            "until": 1000.0 + wb.WAY_BACK_DAYS * 86400,
            "backup_id": "abk_photos_1",
            "parts": ["photos-web"],
            "kept": ["photos-web-old"],  # the Apps window shows the old one under its app
            "kept_ids": ["old1"],
            "data": "backup",
        }
    }
    assert wb.expire(now=2000.0) == [] and dropped == []
    later = 1000.0 + wb.WAY_BACK_DAYS * 86400 + 1
    assert wb.way_back(now=later) == {}
    assert wb.expire(now=later) == ["photos"] and dropped == ["old1"]


def test_going_back_puts_the_old_containers_back_and_stops_auto_updates(files, monkeypatch):
    from backend.services import docker_updates, whole_app

    monkeypatch.setattr(wb, "put_back", lambda parts: [])
    chosen = {}
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda n, p: chosen.update({n: p}))
    wb.remember_way_back("photos", DONE, "abk_photos_1", now=1000.0)
    res = wb.go_back("photos", now=2000.0)
    assert res == {"app": "photos", "stuck": [], "backup_id": "abk_photos_1"}
    assert chosen == {"photos-web": "notify"}
    assert wb.way_back(now=2000.0) == {}
    with pytest.raises(ValueError):
        wb.go_back("photos", now=2000.0)  # once only


def _daily(monkeypatch, entries, listed):
    from backend.services import container_mutator, docker_updates, notifications

    monkeypatch.setattr(docker_updates, "check_all_container_updates", lambda force=False: {"containers": entries})
    monkeypatch.setattr(container_mutator, "docker_request", lambda m, p: (200, listed))
    sent, installed = [], []
    monkeypatch.setattr(notifications, "send_notification", lambda **k: sent.append(k))
    monkeypatch.setattr(au, "_install", lambda app, stack, parts: installed.append((app, stack)))
    return sent, installed


LISTED = [
    {"Names": ["/photos-web"], "Labels": {au.PROJECT: "photos"}},
    {"Names": ["/photos-db"], "Labels": {au.PROJECT: "photos"}},
    {"Names": ["/kuma"], "Labels": {}},
    {"Names": ["/quiet"], "Labels": {}},
]


def test_each_new_version_is_told_once_and_auto_apps_install_it(files, monkeypatch):
    entries = {
        "photos-web": {"name": "photos-web", "has_update": True, "update_policy": "notify", "remote_digest": "sha:a"},
        "abc123": {"name": "photos-web", "has_update": True, "update_policy": "notify", "remote_digest": "sha:a"},
        "photos-db": {"name": "photos-db", "has_update": False, "update_policy": "notify"},
        "kuma": {"name": "kuma", "has_update": True, "update_policy": "auto", "remote_digest": "sha:k"},
        "quiet": {"name": "quiet", "has_update": True, "update_policy": "off", "remote_digest": "sha:q"},
    }
    sent, installed = _daily(monkeypatch, entries, LISTED)
    assert au.daily() == {"installed": ["kuma"], "told": ["photos"]}
    assert installed == [("kuma", "")]
    assert sent[0]["event_type"] == "container" and "photos" in sent[0]["message"]
    assert sent[0]["text"]["title_key"] == "alert.app_updates.title"
    sent.clear()
    assert au.daily()["told"] == []  # the same version: not told again
    entries["photos-web"]["remote_digest"] = entries["abc123"]["remote_digest"] = "sha:b"  # one container, two keys
    assert au.daily()["told"] == ["photos"]  # a newer one is


def test_an_auto_app_that_fails_to_update_is_logged_not_fatal(files, monkeypatch):
    entries = {"kuma": {"name": "kuma", "has_update": True, "update_policy": "auto", "remote_digest": "sha:k"}}
    _daily(monkeypatch, entries, LISTED)

    def boom(app, stack, parts):
        raise RuntimeError("registry down")

    monkeypatch.setattr(au, "_install", boom)
    assert au.daily() == {"installed": [], "told": []}


def test_installing_a_whole_app_or_a_container_on_its_own(files, monkeypatch):
    from backend.services import whole_app

    started = []
    monkeypatch.setattr(whole_app, "start_app_update", lambda stack, owner=None: started.append(stack))
    au._install("photos", "photos", [])
    assert started == ["photos"]
    from backend.services import update_runs

    jobs = []
    monkeypatch.setattr(update_runs, "start_container_job", lambda name, owner=None: jobs.append(name))
    au._install("kuma", "", [])
    assert jobs == ["kuma"]  # a job with the safe update, never pulled inline by the daily look


def test_the_routes(client, auth_headers, files, monkeypatch):
    from backend.services import whole_app

    monkeypatch.setattr(wb, "put_back", lambda parts: [])
    wb.remember_way_back("photos", DONE, "abk_1")
    said = client.get("/api/docker/apps/way-back", headers=auth_headers).json()
    assert list(said["apps"]) == ["photos"] and said["keep_days"] in (1, 7, 30)
    r = client.post("/api/docker/apps/photos/go-back", headers=auth_headers)
    assert r.status_code == 200 and r.json()["stuck"] == []
    assert client.post("/api/docker/apps/photos/go-back", headers=auth_headers).status_code == 404
    assert client.post("/api/docker/apps/bad%20name/go-back", headers=auth_headers).status_code == 400
    assert json.loads((files / "way_back.json").read_text()) == {}


def test_the_scheduler_looks_once_a_day_and_clears_old_ways_back(monkeypatch):
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(wb, "expire", lambda: calls.append("expire"))
    monkeypatch.setattr(au, "daily", lambda: calls.append("daily"))
    monkeypatch.setattr(scheduler, "_APP_UPDATES", {"at": 0.0, "running": False})

    class Now:
        def __init__(self, target, daemon, name):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(scheduler.threading, "Thread", Now)
    scheduler._maybe_check_app_updates(100000.0)
    scheduler._maybe_check_app_updates(100000.0 + 60)
    assert calls == ["expire", "daily"]
