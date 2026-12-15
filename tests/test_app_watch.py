"""Apps that need a look, and Docker not answering, are told once each (services/app_watch.py)."""

import pytest

from backend.services import app_watch


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(app_watch, "_TOLD", {})
    monkeypatch.setattr(app_watch, "_DOCKER", {"misses": 0, "told": False})


def _sent():
    sent = []
    return sent, lambda title, msg, **k: sent.append((k["event_type"], k["dedup_key"], k["text"]["title_key"]))


UP = {"available": True, "answering": True}


def test_an_app_that_crashes_is_told_once_and_again_after_it_was_well():
    sent, send = _sent()
    well = [{"name": "jellyfin", "condition": "running", "needs_look": False}]
    crashed = [{"name": "jellyfin", "condition": "crashed", "needs_look": True}]
    assert app_watch.look(well, UP, send) == []
    assert app_watch.look(crashed, UP, send) == ["jellyfin"]
    assert app_watch.look(crashed, UP, send) == []  # told once
    app_watch.look(well, UP, send)
    assert app_watch.look(crashed, UP, send) == ["jellyfin"]
    crash = ("container", "app_jellyfin_crashed", "alert.app_crashed.title")
    assert sent == [crash, ("container", "app_jellyfin_well", "alert.app_well.title"), crash]  # A11-QA-18


def test_restarting_and_unhealthy_have_their_own_words():
    sent, send = _sent()
    app_watch.look(
        [
            {"name": "immich", "condition": "restarting", "needs_look": True},
            {"name": "paperless", "condition": "unhealthy", "needs_look": True},
            {"name": "nameless"},
            {"name": "", "condition": "crashed", "needs_look": True},
        ],
        UP,
        send,
    )
    assert [s[2] for s in sent] == ["alert.app_restarting.title", "alert.app_unhealthy.title"]


def test_docker_not_answering_twice_is_told_once_then_its_return():
    sent, send = _sent()
    down = {"available": True, "answering": False}
    stale = [{"name": "jellyfin", "condition": "crashed", "needs_look": True}]
    assert app_watch.look(stale, down, send) == []  # one miss: a slow answer, not yet
    assert app_watch.look(stale, down, send) == ["docker"]
    assert app_watch.look(stale, down, send) == []
    assert app_watch.look([], UP, send) == []
    assert [s[2] for s in sent] == ["alert.docker_down.title", "alert.docker_back.title"]


def test_no_docker_at_all_is_not_an_alert():
    sent, send = _sent()
    assert app_watch.look([], {"available": False, "answering": False}, send) == []
    assert sent == []


def test_removed_apps_are_forgotten():
    sent, send = _sent()
    app_watch.look([{"name": "old", "condition": "dead", "needs_look": True}], UP, send)
    app_watch.look([], UP, send)
    assert app_watch._TOLD == {}


def test_it_reads_dockers_own_list(monkeypatch):
    from backend.hardware import docker_stats

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda force=False: [])
    monkeypatch.setattr(docker_stats, "docker_state", lambda: dict(UP))
    assert app_watch.look(send=lambda *a, **k: None) == []
