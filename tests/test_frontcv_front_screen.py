"""The Front screen app's rules for the small screen (frontcv-a): pages and their order, the night's
clock page, a warning held until someone looks, the page speed kept, and the routes the app uses."""

from __future__ import annotations

from datetime import datetime

import pytest

from backend.hardware import screen
from backend.services import front_screen as fs
from backend.state import Z_STATE

NOW = 1_800_000_000.0  # a fixed clock for every test


@pytest.fixture(autouse=True)
def _screen_file(tmp_path, monkeypatch):
    """Each test has its own screen settings, no backlight and the screen's page state put back."""
    monkeypatch.setattr(screen, "SCREEN_STATE_FILE", str(tmp_path / "screen_state.json"))
    monkeypatch.setattr(screen, "set_screen_brightness", lambda *_a, **_k: True)
    monkeypatch.setattr(screen, "_cached_screen_state", None)
    monkeypatch.setattr(screen, "_screen_checked_at", float("-inf"))
    saved = (Z_STATE.current_lcd_page, Z_STATE.last_lcd_cycle_time, Z_STATE.lcd_cycle_seconds, list(Z_STATE.event_log))
    Z_STATE.set_lcd_page(0, count=len(fs.PAGES))
    with Z_STATE.lock:
        Z_STATE.event_log.clear()
    yield
    Z_STATE.set_lcd_page(saved[0], count=len(fs.PAGES))
    with Z_STATE.lock:
        Z_STATE.last_lcd_cycle_time = saved[1]
        Z_STATE.lcd_cycle_seconds = saved[2]
        Z_STATE.event_log[:] = saved[3]


def _warning(ts=NOW, link="drives", level="warning", title="Drive 2 is failing"):
    return {"id": 1, "ts": ts, "last_ts": ts, "level": level, "title": title, "message": "", "link": link}


def test_defaults_keep_todays_four_pages_and_the_clock_off():
    assert fs.page_order({}) == ["overview", "drives", "network", "copy", "clock"]
    assert fs.pages_off({}) == ["clock"]
    assert fs.shown_pages({}) == [0, 1, 2, 3]
    st = screen.get_screen_state()
    assert (st["night_start"], st["night_end"], st["night_brightness"]) == ("22:00", "07:00", 15)
    assert st["night_mode"] is False  # dims at night only once turned on


def test_order_and_shown_pages_follow_the_choice():
    cfg = {"page_order": ["clock", "network", "bogus", "network"], "pages_off": ["drives", "nope"]}
    assert fs.page_order(cfg) == ["clock", "network", "overview", "drives", "copy"]
    assert fs.pages_off(cfg) == ["drives"]
    assert fs.shown_pages(cfg) == [4, 2, 0, 3]
    assert fs.shown_pages({"pages_off": list(fs.PAGES)}) == [0]  # never an empty screen
    assert fs.step_page(2, cfg) == 0 and fs.step_page(4, cfg, -1) == 3
    assert fs.step_page(1, cfg) == 4  # a page not shown goes to the first shown


def test_night_shows_the_clock_page_only_when_turned_on():
    on = {"night_mode": True}
    assert fs.night_now(on, 23 * 60) and fs.night_now(on, 6 * 60 + 59)
    assert not fs.night_now(on, 7 * 60) and not fs.night_now(on, 21 * 60 + 59)
    assert not fs.night_now({}, 23 * 60)
    assert fs.hold(on, [], 23 * 60) == ("night", fs.CLOCK, None)


def test_a_warning_jumps_to_the_front_until_seen():
    events = [_warning(NOW - 50, title="old"), _warning(NOW, title="Drive 2 is failing")]
    events.append({"level": "info", "link": "drives", "ts": NOW + 5, "title": "fine"})
    events.append(_warning(NOW + 9, link="apps", title="an app"))  # not a drive or backup problem
    assert fs.waiting_warning({}, events) is None  # off until turned on
    cfg = {"warnings_front": True, "seen_upto": NOW - 10, "night_mode": True}
    assert fs.waiting_warning(cfg, events)["title"] == "Drive 2 is failing"
    assert fs.hold(cfg, events, 23 * 60)[:2] == ("warning", 0)  # over the night's clock
    assert fs.waiting_warning({**cfg, "seen_upto": NOW}, events) is None


def test_tick_holds_moves_off_hidden_pages_and_turns_on_time(monkeypatch):
    screen.save_screen_state({"cycle_seconds": 10, "pages_off": ["drives", "clock"]})
    with Z_STATE.lock:
        Z_STATE.last_lcd_cycle_time = NOW
    assert fs.tick(NOW + 5) == 0
    assert fs.tick(NOW + 10) == 2  # drives is off: overview -> network
    Z_STATE.set_lcd_page(1, count=len(fs.PAGES))
    assert fs.tick(NOW + 11) == 0  # a page just taken off moves on at once
    screen.save_screen_state({"warnings_front": True, "seen_upto": NOW - 1})
    Z_STATE.set_lcd_page(3, count=len(fs.PAGES))
    with Z_STATE.lock:
        Z_STATE.event_log.insert(0, _warning(NOW))
    assert fs.tick(NOW + 100) == 0
    stats = fs.lcd_stats(now=NOW + 100)
    assert stats["held"] == "warning" and stats["warning"] == "Drive 2 is failing" and stats["next_in"] == 0
    assert fs.mark_seen(NOW + 1)["held"] == ""
    assert screen.get_screen_state()["seen_upto"] == NOW + 1
    fs.mark_seen(NOW - 100)  # never goes back
    assert screen.get_screen_state()["seen_upto"] == NOW + 1


def test_pause_and_turn_page(monkeypatch):
    screen.save_screen_state({"cycle_seconds": 10})
    fs.pause(True, NOW)
    stats = fs.lcd_stats(now=NOW)
    assert stats["next_in"] == fs.HOLD_SECS + 10 and stats["pages"] == [0, 1, 2, 3]
    fs.pause(False, NOW)
    assert fs.lcd_stats(now=NOW)["next_in"] == 10
    assert fs.turn_page(-1) == 3 and fs.turn_page(1) == 0


def test_settings_update_starts_warnings_from_now(monkeypatch):
    monkeypatch.setattr(fs.time, "time", lambda: NOW)
    out = fs.settings_update({"warnings_front": True, "page_order": ["copy"], "pages_off": ["x", "clock"]})
    assert out["seen_upto"] == NOW
    assert out["page_order"][0] == "copy" and out["pages_off"] == ["clock"]
    screen.save_screen_state(out)
    assert "seen_upto" not in fs.settings_update({"warnings_front": True})  # already on: kept
    assert fs.cycle_seconds({}) == int(Z_STATE.lcd_cycle_seconds or 0)
    assert fs.cycle_seconds({"cycle_seconds": "bad"}) == 0


def test_routes_save_the_pages_hold_and_seen(client, auth_headers, monkeypatch):
    r = client.post("/api/screen", json={"pages_off": ["network"], "page_order": ["drives"]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pages_off"] == ["network"] and body["page_order"][:2] == ["drives", "overview"]
    assert "seen_upto" not in body
    got = client.get("/api/screen", headers=auth_headers).json()
    assert got["warnings_front"] is False and got["pages_off"] == ["network"]
    r = client.post("/api/lcd/page", json={"page": 4, "cycle_seconds": 15, "hold": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["page"] == 4 and r.json()["next_in"] > 15
    assert screen.get_screen_state()["cycle_seconds"] == 15  # kept across a restart
    assert client.get("/api/lcd/page", headers=auth_headers).json()["pages"] == [
        1,
        0,
        3,
        4,
    ]  # the clock is on once the list is chosen
    assert client.post("/api/lcd/cycle", headers=auth_headers).json()["page"] == 1
    assert client.post("/api/screen/seen", headers=auth_headers).json() == {"held": ""}
    assert client.get("/api/lcd/preview.png?page=4", headers=auth_headers).status_code == 200


def test_marking_everything_read_lets_the_screen_go(client, auth_headers):
    screen.save_screen_state({"warnings_front": True, "seen_upto": 1.0})
    with Z_STATE.lock:
        Z_STATE.event_log.insert(0, _warning(1000.0))
    assert fs.lcd_stats()["held"] == "warning"
    r = client.put("/api/auth/me/preferences", json={"events_seen": 2000.0}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert fs.lcd_stats()["held"] == ""


def test_pil_draws_the_clock_page_and_a_held_warning():
    from backend.services import lcd_pil

    when = datetime(2026, 12, 13, 23, 5)
    img = lcd_pil.render_frame({"lcd": {"page": 4, "pages": [0, 4]}}, now=when)
    assert img.size == (640, 172)
    blank = lcd_pil.render_frame({"lcd": {"page": 4, "pages": [0, 4]}}, now=datetime(2026, 12, 13, 1, 1))
    assert img.tobytes() != blank.tobytes()  # the time is drawn
    held = {"lcd": {"page": 0, "held": "warning", "warning": "Drive 2 is failing"}, "status": "OK"}
    assert lcd_pil.render_frame(held, now=when).tobytes() != lcd_pil.render_frame({"status": "OK"}, now=when).tobytes()
