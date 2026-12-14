"""Calendar reminders "N days before, at HH:MM" for timed events (calcv-b, owner 13 Dec): what the
editor may send, when one is due (the person's own time zone, every date of a repeat, both
daylight-saving changes), that it is sent once through the existing path, that minute reminders are
unchanged, and the .ics export."""

import datetime as dt
import secrets
from zoneinfo import ZoneInfo

import pytest

from backend.services import calendar_reminders as cr
from backend.services import calendar_store as cs
from backend.services import ical
from backend.users_db import create_user, update_user_profile
from tests.test_calendar_reminders import _person, note, ts, write

UTC = dt.UTC
BERLIN = ZoneInfo("Europe/Berlin")
NEW_YORK = ZoneInfo("America/New_York")


@pytest.fixture
def store_file(monkeypatch):
    monkeypatch.setattr(cr, "household_zone", lambda: UTC)
    return cs.DATA_FILE


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(cr, "deliver", lambda item, state, zone, now, **_kw: out.append((item["id"], state)) or True)
    return out


# --- what the editor may send ----------------------------------------------------------------------


def test_a_day_and_time_reminder_is_checked_and_kept_in_order():
    assert cs.checked_reminders(["2d@18:00", 30, "1d@09:00", 30, 1440]) == [30, 1440, "1d@09:00", "2d@18:00"]
    assert cs.remind_at("7d@00:00") == (7, 0) and cs.remind_at("1d@23:59") == (1, 23 * 60 + 59)
    for bad in ("0d@09:00", "8d@09:00", "1d@24:00", "1d@9:00", "1d@09:60", "1d09:00", "30", True, 7):
        with pytest.raises(cs.CalendarError):
            cs.checked_reminders([bad])
    assert cs.remind_at(1440) is None and cs.remind_at(None) is None


def test_the_routes_take_and_give_back_a_day_and_time_reminder(client):
    _, h = _person(client)
    body = {"title": "Dentist", "date": "2026-12-10", "time": "14:30", "reminders": ["1d@09:00", 30]}
    r = client.post("/api/calendar/events", json=body, headers=h)
    assert r.status_code == 200, r.text
    ev = r.json()["event"]
    assert ev["reminders"] == [30, "1d@09:00"]
    got = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    assert got["reminders"] == [30, "1d@09:00"]
    r = client.patch(f"/api/calendar/events/{ev['id']}", json={"reminders": ["9d@09:00"]}, headers=h)
    assert r.status_code == 422 and "calendar_bad_remind" in r.text
    r = client.patch(f"/api/calendar/events/{ev['id']}", json={"reminders": ["2d@07:15"]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["event"]["reminders"] == ["2d@07:15"]


# --- when it is due ----------------------------------------------------------------------------------


def test_a_timed_event_is_reminded_on_the_clock_days_before():
    assert cr.due_at(note(), "1d@09:00", UTC) == ts(2026, 12, 23, 9)
    assert cr.due_at(note(), "7d@00:00", UTC) == ts(2026, 12, 17)
    assert cr.due_at(note(time=""), "2d@18:00", UTC) == ts(2026, 12, 22, 18)
    assert cr.due_at(note(date="bad"), "1d@09:00", UTC) is None
    # minute reminders are as they were
    assert cr.due_at(note(), 1440, UTC) == ts(2026, 12, 23, 14, 30)


def test_both_daylight_saving_changes_keep_the_clock_time():
    # Berlin: summer time from the night to 29 March 2026, winter time from the night to 25 October 2026
    spring = note(date="2026-03-30", time="14:00")
    assert cr.due_at(spring, "1d@09:00", BERLIN) == ts(2026, 3, 29, 7)  # 09:00 summer time
    assert cr.due_at(spring, "2d@09:00", BERLIN) == ts(2026, 3, 28, 8)  # 09:00 winter time
    autumn = note(date="2026-10-26", time="14:00")
    assert cr.due_at(autumn, "1d@09:00", BERLIN) == ts(2026, 10, 25, 8)  # 09:00 winter time
    assert cr.due_at(autumn, "2d@09:00", BERLIN) == ts(2026, 10, 24, 7)  # 09:00 summer time
    # a day before as elapsed time (minutes) moves on the clock across the change; this does not
    assert dt.datetime.fromtimestamp(cr.due_at(spring, 2880, BERLIN), BERLIN).hour == 13
    assert dt.datetime.fromtimestamp(cr.due_at(spring, "2d@14:00", BERLIN), BERLIN).hour == 14
    # 02:30 does not exist on 29 March: it falls an hour later on the clock, not lost
    assert cr.due_at(spring, "1d@02:30", BERLIN) == ts(2026, 3, 29, 1, 30)


def test_every_date_of_a_repeat_gets_its_own_across_the_change():
    weekly = note(date="2026-03-16", time="18:00", rrule="FREQ=WEEKLY", reminders=["1d@09:00"])
    store = {"events": [weekly], "sent": {}}
    before = cr.alarms(store, BERLIN, ts(2026, 3, 20))
    after = cr.alarms(store, BERLIN, ts(2026, 3, 25))
    assert ("n1|2026-03-23|1d@09:00|u1", ts(2026, 3, 22, 8)) in [(k, d) for d, k, _i in before]
    assert ("n1|2026-03-30|1d@09:00|u1", ts(2026, 3, 29, 7)) in [(k, d) for d, k, _i in after]
    for due, _k, _i in before + after:
        assert dt.datetime.fromtimestamp(due, BERLIN).strftime("%H:%M") == "09:00"


def test_the_time_is_in_the_reminded_persons_own_zone(monkeypatch):
    user = create_user(f"calzone{secrets.token_hex(3)}", "Zone", "GoodPass123!", role_id="share_user")
    ev = note(notify=[user["id"]], reminders=["1d@09:00"])
    store = {"events": [ev], "sent": {}}
    now = ts(2026, 12, 22)
    assert [d for d, _k, _i in cr.alarms(store, UTC, now)] == [ts(2026, 12, 23, 9)]
    update_user_profile(user["id"], preferences={"timezone": "America/New_York"})
    assert [d for d, _k, _i in cr.alarms(store, UTC, now)] == [ts(2026, 12, 23, 9, zone=NEW_YORK)]
    for follows in ("auto", "Nowhere/Atlantis"):
        update_user_profile(user["id"], preferences={"timezone": follows})
        assert cr.person_zone(user["id"], BERLIN) is BERLIN
    assert cr.person_zone("nobody", BERLIN) is BERLIN
    # minute reminders never look a person up
    monkeypatch.setattr(cr, "person_zone", lambda *a, **_kw: pytest.fail("looked up"))
    assert len(cr.alarms({"events": [note(remind_minutes=30)], "sent": {}}, UTC, now)) == 1


def test_it_is_sent_once_on_the_existing_path(store_file, sent):
    write(store_file, [note(rrule="FREQ=DAILY;COUNT=2", reminders=["1d@09:00", 15])])
    assert cr.tick(ts(2026, 12, 23, 8, 59)) == []
    assert cr.tick(ts(2026, 12, 23, 9, 0, 30)) == ["n1|2026-12-24|1d@09:00|u1"]
    assert cr.tick(ts(2026, 12, 23, 9, 1, 30)) == []
    assert cr.tick(ts(2026, 12, 24, 9, 0, 30)) == ["n1|2026-12-25|1d@09:00|u1"]
    assert cr.tick(ts(2026, 12, 24, 14, 15, 30)) == ["n1|2026-12-24|15|u1"]
    assert sent == [("n1", "sent")] * 3


# --- the .ics export ---------------------------------------------------------------------------------


def test_the_export_writes_it_as_a_trigger_before_the_start(client):
    _, h = _person(client)
    for body in (
        {"title": "Dentist", "date": "2026-12-10", "time": "14:30", "reminders": ["1d@09:00", 30]},
        {"title": "Trip", "date": "2026-12-12", "time": "", "reminders": ["2d@18:00"]},
    ):
        assert client.post("/api/calendar/events", json=body, headers=h).status_code == 200
    text = client.get("/api/calendar/export", headers=h).text
    events = ical.parse(text).subs("VEVENT")
    triggers = sorted(a.value("TRIGGER") for ev in events for a in ev.subs("VALARM"))
    # 1 day before 14:30 at 09:00 is 29.5 hours before; 2 days before a day at 18:00 is 30 hours before
    assert triggers == ["-PT1770M", "-PT1800M", "-PT30M"]
