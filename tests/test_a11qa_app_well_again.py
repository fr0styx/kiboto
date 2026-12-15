"""A11-QA-18: an app that needed a look is told again when it works again, under the same Apps
switch, so "needs a look" does not stay in the bell after it recovered."""

import pytest

from backend.services import app_watch

UP = {"available": True, "answering": True}
WELL = [{"name": "jellyfin", "condition": "running", "needs_look": False}]
CRASHED = [{"name": "jellyfin", "condition": "crashed", "needs_look": True}]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(app_watch, "_TOLD", {})
    monkeypatch.setattr(app_watch, "_DOCKER", {"misses": 0, "told": False})


def _sent():
    sent = []
    return sent, lambda title, msg, **k: sent.append((k["level"], k["dedup_key"], k["text"]["title_key"]))


def test_an_app_that_recovers_is_told_once(monkeypatch):
    monkeypatch.setattr(app_watch, "alert_on", lambda kind: True)
    sent, send = _sent()
    app_watch.look(CRASHED, UP, send)
    assert app_watch.look(WELL, UP, send) == ["jellyfin"]
    assert app_watch.look(WELL, UP, send) == []
    assert sent[-1] == ("info", "app_jellyfin_well", "alert.app_well.title")
    assert len(sent) == 2


def test_nothing_is_said_of_a_recovery_the_household_did_not_hear_of(monkeypatch):
    monkeypatch.setattr(app_watch, "alert_on", lambda kind: False)
    sent, send = _sent()
    app_watch.look(CRASHED, UP, send)
    app_watch.look(WELL, UP, send)
    assert sent == []


def test_the_new_words_are_in_every_language():
    from backend import i18n

    for lang in ("en", "de", "es", "fr", "zh"):
        title = i18n.text("alert.app_well.title", "", {"name": "jellyfin"}, lang)
        msg = i18n.text("alert.app_well.msg", "", {"name": "jellyfin"}, lang)
        assert "jellyfin" in title and "jellyfin" in msg, lang
