"""Front screen follow-up (frontcv-b): "Turn off when idle" (off by default; a warning, a card copy, a
press of the front button or a sign-in brings the screen back) and Colours "Same as Appearance" (the
first administrator's look mapped to the screen's palettes, for both renderers)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.hardware import screen
from backend.services import button_listener as bl
from backend.services import front_screen as fs
from backend.state import Z_STATE

NOW = 1_800_000_000.0
LONG_AGO = float("-inf")  # the last thing happened "forever" ago: asleep once a time is chosen
JUST_NOW = float("inf")  # never asleep, whatever the clock says


@pytest.fixture(autouse=True)
def _screen_file(tmp_path, monkeypatch):
    """Own screen settings, no backlight, an empty event log and no copy running."""
    monkeypatch.setattr(screen, "SCREEN_STATE_FILE", str(tmp_path / "screen_state.json"))
    monkeypatch.setattr(screen, "set_screen_brightness", lambda *_a, **_k: True)
    monkeypatch.setattr(screen, "_cached_screen_state", None)
    monkeypatch.setattr(screen, "_screen_checked_at", float("-inf"))
    monkeypatch.setattr(screen, "_IDLE", {"at": JUST_NOW})
    monkeypatch.setattr(fs, "_KEPT", {"warn_ts": 0.0, "look": None, "look_at": float("-inf")})
    monkeypatch.setattr(Z_STATE, "copy_active", False)
    saved = list(Z_STATE.event_log)
    with Z_STATE.lock:
        Z_STATE.event_log.clear()
    yield
    with Z_STATE.lock:
        Z_STATE.event_log[:] = saved


def _warning(ts=NOW, link="drives"):
    return {"id": 1, "ts": ts, "last_ts": ts, "level": "warning", "title": "Drive 2 is failing", "link": link}


def test_idle_is_off_by_default_and_takes_only_the_offered_times():
    assert screen.idle_after(screen.get_screen_state()) == 0
    screen._IDLE["at"] = LONG_AGO
    assert screen.idle_asleep() is False  # off: the screen stays on however long nothing happens
    assert screen.get_effective_brightness() == 100
    assert screen.idle_after({"idle_off": 1800}) == 1800
    assert screen.idle_after({"idle_off": 1234}) == 0 and screen.idle_after({"idle_off": "x"}) == 0


def test_the_screen_goes_dark_after_the_chosen_time_and_comes_back():
    screen.save_screen_state({"idle_off": 600})
    screen._IDLE["at"] = 1000.0
    assert screen.idle_asleep(None, 1599.0) is False
    assert screen.idle_asleep(None, 1600.0) is True
    screen._IDLE["at"] = LONG_AGO
    assert screen.get_effective_brightness() == 0  # both renderers blank on 0
    assert fs.lcd_stats(now=NOW)["asleep"] is True
    Z_STATE.ui_wake.clear()
    assert screen.note_activity() is True  # it was off: it comes back at once
    assert Z_STATE.lcd_wake.is_set()
    assert screen.get_effective_brightness() == 100 and fs.lcd_stats(now=NOW)["asleep"] is False
    assert screen.note_activity() is False  # already on


def test_a_new_warning_a_held_one_or_a_card_copy_wakes_it():
    screen.save_screen_state({"idle_off": 1800})
    screen._IDLE["at"] = LONG_AGO
    assert fs.wake_for([_warning(NOW, link="apps")], None) is False  # not a drive or backup problem
    assert screen.idle_asleep()
    assert fs.wake_for([_warning(NOW)], None) is True
    assert not screen.idle_asleep()
    screen._IDLE["at"] = LONG_AGO
    assert fs.wake_for([_warning(NOW)], None) is False  # the same warning wakes it once
    assert fs.wake_for([_warning(NOW)], ("warning", 0, _warning(NOW))) is True  # held until seen
    screen._IDLE["at"] = LONG_AGO
    Z_STATE.copy_active = True
    assert fs.wake_for([], None) is True and not screen.idle_asleep()


def test_the_stats_tick_wakes_the_screen_for_a_warning():
    screen.save_screen_state({"idle_off": 600})
    screen._IDLE["at"] = LONG_AGO
    fs.tick(NOW)
    assert screen.idle_asleep()  # nothing new: stays dark
    with Z_STATE.lock:
        Z_STATE.event_log.insert(0, _warning(NOW))
    fs.tick(NOW + 1)
    assert not screen.idle_asleep()


@pytest.fixture
def press(tmp_path, monkeypatch):
    seen = {"pages": 0}
    monkeypatch.setattr(bl, "_next_lcd_page", lambda: seen.__setitem__("pages", seen["pages"] + 1))
    monkeypatch.setattr(bl, "BUTTON_CFG_FILE", str(tmp_path / "button_state.json"))
    monkeypatch.setattr("backend.services.copy_engine.read_media_slots", lambda **_kw: {"sd": {"size": 0}})
    return seen


def test_a_press_on_a_dark_screen_only_wakes_it(press):
    screen.save_screen_state({"idle_off": 600})
    screen._IDLE["at"] = LONG_AGO
    bl.handle_press()
    assert press["pages"] == 0 and not screen.idle_asleep()  # back on, on the page it had
    bl.handle_press()
    assert press["pages"] == 1  # the next press turns the page as before


def test_the_routes_save_the_idle_time_and_a_sign_in_wakes(client, auth_headers):
    r = client.post("/api/screen", json={"idle_off": 1800}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["idle_off"] == 1800
    assert client.get("/api/screen", headers=auth_headers).json()["idle_off"] == 1800
    assert client.post("/api/screen", json={"idle_off": 1234}, headers=auth_headers).status_code == 422
    screen._IDLE["at"] = LONG_AGO
    assert client.get("/api/lcd/page", headers=auth_headers).json()["asleep"] is True
    assert client.post("/api/auth/login", json={"password": "admin"}).status_code == 200
    assert not screen.idle_asleep()
    screen._IDLE["at"] = LONG_AGO
    assert client.post("/api/lcd/page", json={"page": 1}, headers=auth_headers).json()["asleep"] is False


def test_a_look_becomes_the_screens_palette_and_accent():
    assert fs.look_colours({}) == {"lcd_theme": "cyber", "lcd_custom_accent": "#33cdb8"}
    assert fs.look_colours({"theme": "fjord", "mode": "dark"}) == {
        "lcd_theme": "sapphire",
        "lcd_custom_accent": "#64bdf8",
    }
    assert fs.look_colours({"theme": "moss", "mode": "light"}) == {"lcd_theme": "light", "lcd_custom_accent": "#567e32"}
    own = fs.look_colours({"theme": "canyon", "mode": "auto", "accent": "#AA0011"})
    assert own == {"lcd_theme": "amber", "lcd_custom_accent": "#aa0011"}
    assert fs.look_colours({"theme": "nope", "accent": "red"})["lcd_theme"] == "cyber"
    assert fs.screen_prefs({"lcd_theme": "amber", "x": 1}) == {"lcd_theme": "amber", "x": 1}  # a screen theme stays
    assert fs.screen_prefs(None) == {}


def test_the_main_colours_match_the_theme_palettes():
    root = Path(__file__).resolve().parent.parent
    themes = json.loads((root / "scripts" / "theme_palettes.json").read_text())["themes"]
    for name, (dark, light) in fs.LOOK_PRIMARY.items():
        assert (themes[name]["dark"]["primary"], themes[name]["light"]["primary"]) == (dark, light)
    assert set(fs.LOOK_SCREEN) == set(themes)


def test_same_as_appearance_follows_the_first_administrators_look(first_admin_db, client, auth_headers, monkeypatch):
    r = client.put(
        "/api/auth/me/preferences", json={"look": {"theme": "heather", "mode": "dark"}}, headers=auth_headers
    )
    assert r.status_code == 200, r.text
    got = fs.screen_prefs({"lcd_theme": "appearance", "lcd_custom_accent": "#123456"})
    assert got == {"lcd_theme": "amethyst", "lcd_custom_accent": "#c69ef4", "lcd_look": "appearance"}
    client.put("/api/auth/me/preferences", json={"look": {"theme": "moss", "mode": "light"}}, headers=auth_headers)
    assert fs.screen_prefs({"lcd_theme": "appearance"})["lcd_theme"] == "light"  # read again after a save
    # the stats and the built-in renderer's preview get the colours, the saved choice stays
    monkeypatch.setattr(Z_STATE, "cached_stats", {"lcd": {}})
    r = client.post("/api/system/client-preferences", json={"lcd_theme": "appearance"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["preferences"]["lcd_theme"] == "appearance"
    assert Z_STATE.cached_stats["client_preferences"]["lcd_theme"] == "light"
    assert Z_STATE.cached_stats["client_preferences"]["lcd_look"] == "appearance"
    assert client.get("/api/lcd/preview.png?theme=appearance", headers=auth_headers).status_code == 200


def test_no_administrator_look_is_the_default_one(monkeypatch):
    monkeypatch.setattr(
        "backend.users_db.list_users", lambda **_kw: [{"id": "k1", "status": "active", "role_id": "kid"}]
    )
    assert fs.first_admin_look(5.0) == {}
    monkeypatch.setattr("backend.users_db.list_users", lambda **_kw: pytest.fail("read again within 30 s"))
    assert fs.first_admin_look(20.0) == {}  # kept for a while
    fs.forget_look()

    def broken(**_kw):
        raise OSError("no database")

    monkeypatch.setattr("backend.users_db.list_users", broken)
    assert fs.screen_prefs({"lcd_theme": "appearance"})["lcd_theme"] == "cyber"
