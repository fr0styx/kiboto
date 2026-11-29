"""Audit A10: scheduled power off with an RTC wake-up, off by default, never off without a wake-up."""

import datetime as dt
import functools

import pytest

from backend.services import power_schedule as ps


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "STATE_FILE", str(tmp_path / "ps.json"))
    rtc = tmp_path / "wakealarm"
    rtc.write_text("")
    monkeypatch.setattr(ps, "RTC_PATHS", (str(rtc),))
    monkeypatch.setattr(ps, "_tell", lambda *a, **k: None)
    return rtc


NIGHT = dt.datetime(2026, 11, 16, 1, 0, 30)  # a Monday 01:00


def test_off_by_default_and_settings_that_cannot_work_are_refused(monkeypatch):
    st = ps.public_state()
    assert st["enabled"] is False and st["wake_possible"] is True
    with pytest.raises(ValueError, match="like 01:00"):
        ps.save(True, "1am", "07:00", [0])
    with pytest.raises(ValueError, match="must differ"):
        ps.save(True, "07:00", "07:00", [0])
    with pytest.raises(ValueError, match="at least one night"):
        ps.save(True, "01:00", "07:00", [])
    monkeypatch.setattr(ps, "RTC_PATHS", ("/nonexistent/wakealarm",))
    with pytest.raises(ValueError, match="wake-up clock"):
        ps.save(True, "01:00", "07:00", [0])
    assert ps.save(False, "23:30", "06:45", [9, 1, 1, 0])["days"] == [0, 1]


def test_switches_off_once_after_setting_and_checking_the_wake_up(_state):
    ps.save(True, "01:00", "07:00", list(range(7)))
    offs = []
    assert ps.tick(NIGHT, busy=lambda: "", power_off=lambda: offs.append(1) or True) == "off"
    woke = dt.datetime.fromtimestamp(int(_state.read_text()))
    assert (woke.hour, woke.minute, woke.date()) == (7, 0, NIGHT.date())
    assert offs == [1] and ps.state()["last_off"] == "2026-11-15"
    assert ps.tick(NIGHT + dt.timedelta(minutes=2), busy=lambda: "", power_off=lambda: offs.append(2) or True) == ""
    assert offs == [1]


def test_never_off_without_a_wake_up(monkeypatch):
    ps.save(True, "01:00", "07:00", list(range(7)))
    offs = []
    assert (
        ps.tick(NIGHT, busy=lambda: "", wake=lambda w, p: False, power_off=lambda: offs.append(1) or True) == "no_wake"
    )
    assert offs == [] and ps.state()["last_note"] == "no_wake"


def test_a_busy_nas_waits_up_to_two_hours_then_switches_off():
    ps.save(True, "01:00", "07:00", list(range(7)))
    t = NIGHT
    for _ in range(4):
        assert ps.tick(t, busy=lambda: "job", power_off=lambda: True) == "postponed"
        t += dt.timedelta(minutes=30)
    assert ps.state()["postponed_min"] == 120
    assert ps.tick(t, busy=lambda: "job", power_off=lambda: True) == "off"


def test_only_on_chosen_nights_and_at_the_time():
    ps.save(True, "23:30", "07:00", [6])  # Sunday nights only
    sunday = dt.datetime(2026, 11, 15, 23, 30, 10)
    monday = dt.datetime(2026, 11, 16, 23, 30, 10)
    assert ps.tick(monday, busy=lambda: "", power_off=lambda: True) == ""
    assert ps.tick(sunday - dt.timedelta(minutes=1), busy=lambda: "", power_off=lambda: True) == ""
    assert ps.tick(sunday, busy=lambda: "", power_off=lambda: True) == "off"
    ps.save(False, "23:30", "07:00", [6])
    assert ps.tick(sunday + dt.timedelta(days=7), busy=lambda: "", power_off=lambda: True) == ""


def test_a_failed_power_off_is_noted_and_the_wake_up_is_set_for_the_next_morning(monkeypatch):
    ps.save(True, "01:00", "07:00", list(range(7)))
    assert ps.tick(NIGHT, busy=lambda: "", power_off=lambda: False) == "failed"
    assert ps.state()["last_note"] == "failed"
    late = dt.datetime(2026, 11, 16, 6, 55)
    assert ps.next_wake(late, "07:00").date() == dt.date(2026, 11, 17)
    # at any other time the loop does nothing. The time is given: with the real clock this failed
    # whenever the tests ran in the minutes after 01:00 (19 Nov 2026, 01:02 UTC)
    at_noon = functools.partial(ps.tick, dt.datetime(2026, 11, 16, 12, 0))
    monkeypatch.setattr(ps, "tick", at_noon)
    assert ps.loop_once() == ""


def test_routes(client, auth_headers):
    assert client.get("/api/system/power-schedule", headers=auth_headers).json()["enabled"] is False
    bad = client.put(
        "/api/system/power-schedule", headers=auth_headers, json={"enabled": True, "off_at": "1", "wake_at": "07:00"}
    )
    assert bad.status_code == 400
    ok = client.put(
        "/api/system/power-schedule",
        headers=auth_headers,
        json={"enabled": True, "off_at": "00:30", "wake_at": "06:30", "days": [5, 6]},
    )
    assert ok.status_code == 200 and ok.json()["days"] == [5, 6]


def test_without_a_shutdown_passed_in_it_does_not_switch_off():
    ps.save(True, "01:00", "07:00", list(range(7)))
    assert ps.tick(NIGHT, busy=lambda: "") == "failed"
    assert ps.state()["last_note"] == "failed"


# ── Kiboto OS: the web process is not root, so the host door sets the clock (ADR 0006) ──


@pytest.fixture
def not_root(monkeypatch):
    """The clock file is there but this process may not write it, and a door answers."""
    asked = []
    monkeypatch.setattr(ps, "_mine", lambda path: False)
    monkeypatch.setattr(ps.door, "available", lambda *a: True)
    monkeypatch.setattr(ps.door, "call", lambda op, **args: asked.append((op, args)) or True)
    return asked


def test_without_a_door_a_clock_this_process_cannot_write_is_no_clock(_state, monkeypatch):
    monkeypatch.setattr(ps, "_mine", lambda path: False)
    monkeypatch.setattr(ps.door, "available", lambda *a: False)
    assert ps.rtc_path() == "" and ps.public_state()["wake_possible"] is False


def test_with_a_door_the_schedule_can_be_turned_on_and_the_door_sets_the_clock(_state, not_root):
    assert ps.rtc_path() == str(_state) and ps.public_state()["wake_possible"] is True
    ps.save(True, "01:00", "07:00", list(range(7)))
    assert ps.tick(NIGHT, busy=lambda: "", power_off=lambda: True) == "off"
    wake = int(dt.datetime(2026, 11, 16, 7, 0).timestamp())
    assert not_root == [("power.wake", {"epoch": wake})]
    assert _state.read_text() == ""  # this process wrote nothing itself


def test_a_door_that_refuses_means_no_switch_off(_state, not_root, monkeypatch):
    def refuse(op, **args):
        raise ps.door.DoorError("a wake-up time is within the next two days", "value")

    monkeypatch.setattr(ps.door, "call", refuse)
    ps.save(True, "01:00", "07:00", list(range(7)))
    offs = []
    assert ps.tick(NIGHT, busy=lambda: "", power_off=lambda: offs.append(1) or True) == "no_wake"
    assert offs == []


def test_a_clock_that_did_not_take_the_time_means_no_switch_off(_state, not_root, monkeypatch):
    monkeypatch.setattr(ps.door, "call", lambda op, **args: False)
    ps.save(True, "01:00", "07:00", list(range(7)))
    assert ps.tick(NIGHT, busy=lambda: "", power_off=lambda: True) == "no_wake"


def test_the_door_sets_only_a_time_in_the_next_two_days(_state, monkeypatch):
    monkeypatch.setattr(ps.time, "time", lambda: 1_000_000)
    assert ps.wake_at(1_000_000 + 6 * 3600) is True
    assert _state.read_text() == str(1_000_000 + 6 * 3600)
    for bad in (999_999, 1_000_000, 1_000_000 + ps.WAKE_WITHIN + 1):
        with pytest.raises(ValueError, match="next two days"):
            ps.wake_at(bad)
    assert _state.read_text() == str(1_000_000 + 6 * 3600)


def test_the_door_refuses_where_there_is_no_clock(monkeypatch):
    monkeypatch.setattr(ps.time, "time", lambda: 1_000_000)
    monkeypatch.setattr(ps, "RTC_PATHS", ("/nonexistent/wakealarm",))
    with pytest.raises(ValueError, match="no wake-up clock"):
        ps.wake_at(1_003_600)


def test_the_door_has_the_operation_and_takes_only_a_number(_state, monkeypatch):
    from backend.services import host_door

    assert host_door.OPERATIONS["power.wake"].args == {"epoch": (int,)}
    monkeypatch.setattr(ps.time, "time", lambda: 1_000_000)
    assert host_door.handle({"op": "power.wake", "args": {"epoch": 1_003_600}}, 0) == {"ok": True, "result": True}
    assert _state.read_text() == "1003600"
    for bad in ("1003600", "/etc/passwd", 1.5, None):
        assert host_door.handle({"op": "power.wake", "args": {"epoch": bad}}, 0)["ok"] is False
    assert host_door.handle({"op": "power.wake", "args": {"epoch": 1_003_600, "path": "/etc/x"}}, 0)["ok"] is False
    assert _state.read_text() == "1003600"


EVENING = dt.datetime(2026, 11, 29, 17, 0, 30)  # a Sunday 17:00


def _off(when, offs):
    return ps.tick(when, busy=lambda: "", power_off=lambda: offs.append(when) or True)


def test_a_changed_schedule_runs_after_an_earlier_switch_off_that_night():
    ps.save(True, "17:00", "17:30", list(range(7)))
    offs = []
    assert _off(EVENING, offs) == "off" and ps.state()["last_off"] == "2026-11-29"
    ps.save(True, "17:58", "18:15", list(range(7)))  # back on, and a later time chosen
    assert ps.state()["last_off"] == ""
    later = EVENING.replace(minute=58)
    assert _off(later, offs) == "off" and offs == [EVENING, later]


def test_other_nights_are_a_new_schedule_too():
    ps.save(True, "17:00", "17:30", [6])
    offs = []
    assert _off(EVENING, offs) == "off"
    ps.save(True, "17:00", "17:30", [5, 6])
    assert ps.state()["last_off"] == ""


def test_saving_the_same_schedule_again_does_not_switch_off_twice():
    ps.save(True, "17:00", "17:30", list(range(7)))
    offs = []
    assert _off(EVENING, offs) == "off"
    ps.save(True, "17:00", "17:45", list(range(6, -1, -1)))  # same time and nights, another wake-up
    assert ps.state()["last_off"] == "2026-11-29"
    assert _off(EVENING + dt.timedelta(minutes=2), offs) == "" and offs == [EVENING]
