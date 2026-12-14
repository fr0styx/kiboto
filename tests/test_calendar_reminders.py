"""Calendar reminders that really notify (D2, step 1; calcv-a: events of Calendar's own store):
when a reminder is due (all day, time zones, daylight saving, every date of a repeat), that it is
sent once and only to the people who asked and still see the event, late and missed reminders after
Kiboto was off, and the editor's checks."""

import datetime as dt
import json
import secrets
from zoneinfo import ZoneInfo

import pytest

from backend.services import calendar_reminders as cr
from backend.services import calendar_store
from backend.users_db import create_user

UTC = dt.UTC
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def store_file(monkeypatch):
    """The calendar file (each test has its own, tests/conftest.py), the household in UTC."""
    monkeypatch.setattr(cr, "household_zone", lambda: UTC)
    return calendar_store.DATA_FILE


@pytest.fixture
def sent(monkeypatch):
    """The reminders delivered, instead of pushing them anywhere."""
    out = []
    monkeypatch.setattr(cr, "deliver", lambda item, state, zone, now, **_kw: out.append((item["id"], state)) or True)
    return out


def ts(y, mo, d, h=0, mi=0, sec=0, zone=UTC):
    return dt.datetime(y, mo, d, h, mi, sec, tzinfo=zone).timestamp()


def write(path, events, tasks=()):
    owners = {e.get("notify", ["u1"])[0] if e.get("notify") else "u1" for e in events} | {"u1"}
    cals = [
        {"id": f"cal-{o}", "kind": "personal", "owner": o, "main": True, "name": "", "colour": "teal"} for o in owners
    ]
    for e in events:
        e.setdefault("calendar", "cal-u1")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "calendars": cals,
                "events": list(events),
                "tasks": list(tasks),
                "notes": [],
                "feeds": [],
                "feed_events": [],
            },
            f,
        )


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def note(**kw):
    """An event as the store keeps it (`remind_minutes` sets one reminder for its owner u1)."""
    base = {
        "id": "n1",
        "date": "2026-12-24",
        "time": "14:30",
        "end_date": "2026-12-24",
        "end_time": "15:30",
        "title": "Bake",
        "notify": ["u1"],
        "reminders": [],
        "rrule": "",
        "exdates": [],
        "overrides": {},
        "updated_at": 0,
    }
    minutes = kw.pop("remind_minutes", None)
    out = {**base, **kw}
    if minutes is not None:
        out["reminders"] = [minutes]
    if not out["time"]:
        out["end_time"] = ""
    return out


def _person(client, role="share_user"):
    name = f"cal{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


# ------------------------------------------------------------------ when a reminder is due


def test_timed_item_reminds_minutes_before_its_start():
    assert cr.due_at(note(), 15, UTC) == ts(2026, 12, 24, 14, 15)
    assert cr.due_at(note(), 0, UTC) == ts(2026, 12, 24, 14, 30)
    assert cr.due_at(note(), 1440, UTC) == ts(2026, 12, 23, 14, 30)


def test_no_reminder_and_unreadable_items_have_none():
    assert cr.due_at(note(), None, UTC) is None
    assert cr.due_at(note(), True, UTC) is None
    assert cr.due_at(note(), 7, UTC) is None
    assert cr.due_at(note(date="24.12.2026"), 5, UTC) is None
    assert cr.due_at(note(time="half past two"), 5, UTC) is None
    assert cr.due_at(note(date="2026-02-30"), 5, UTC) is None


def test_all_day_item_counts_from_nine_in_the_morning():
    assert cr.due_at(note(time=""), 0, UTC) == ts(2026, 12, 24, 9)
    assert cr.due_at(note(time=""), 60, UTC) == ts(2026, 12, 24, 8)
    assert cr.due_at(note(time=""), 1440, UTC) == ts(2026, 12, 23, 9)


def test_times_are_in_the_household_time_zone():
    # 14:30 in Berlin in winter is 13:30 UTC
    assert cr.due_at(note(), 0, BERLIN) == ts(2026, 12, 24, 13, 30)
    assert cr.due_at(note(time=""), 0, BERLIN) == ts(2026, 12, 24, 8)


def test_daylight_saving_change():
    # Berlin moves to summer time in the night to 28 March 2027 (02:00 → 03:00)
    all_day = note(date="2027-03-29", time="")
    assert cr.due_at(all_day, 1440, BERLIN) == ts(2027, 3, 28, 9, 0, zone=BERLIN)  # 09:00 on the clock the day before
    assert cr.due_at(all_day, 1440, BERLIN) == ts(2027, 3, 28, 7)  # which is 07:00 UTC in summer time
    timed = note(date="2027-03-28", time="10:00")
    # a day before as elapsed time (iCalendar -PT1440M): 24 hours before 08:00 UTC
    assert cr.due_at(timed, 1440, BERLIN) == ts(2027, 3, 27, 8)
    assert dt.datetime.fromtimestamp(cr.due_at(timed, 1440, BERLIN), BERLIN).hour == 9


def test_household_zone_follows_general(monkeypatch):
    from backend.services import identity

    monkeypatch.setattr(identity, "get_identity", lambda: {"timezone": "Europe/Berlin"})
    assert cr.household_zone() == BERLIN
    monkeypatch.setattr(identity, "get_identity", lambda: {"timezone": "Mars/Base"})
    assert cr.household_zone() is UTC
    monkeypatch.setattr(identity, "get_identity", lambda: {"timezone": ""})
    assert cr.household_zone() is UTC


def test_only_the_offered_choices_are_valid():
    assert all(cr.valid_minutes(m) for m in (None, 0, 5, 15, 30, 60, 120, 1440, 2880, 10080))
    assert not any(cr.valid_minutes(m) for m in (True, False, 7, -5, "15", 15.0, 20160))


# ------------------------------------------------------------------ the scheduler's look


def test_a_due_reminder_is_sent_once(store_file, sent):
    write(store_file, [note(remind_minutes=15), note(id="n2", remind_minutes=15, time="18:00", end_time="19:00")])
    assert cr.tick(ts(2026, 12, 24, 14, 0)) == []
    assert cr.tick(ts(2026, 12, 24, 14, 15, 30)) == ["n1|2026-12-24|15|u1"]
    assert cr.tick(ts(2026, 12, 24, 14, 16, 30)) == []
    assert sent == [("n1", "sent")]
    assert read(store_file)["sent"] == {"n1|2026-12-24|15|u1": ts(2026, 12, 24, 14, 15, 30)}


def test_every_date_of_a_repeat_and_every_reminder_is_sent(store_file, sent):
    write(store_file, [note(rrule="FREQ=DAILY;COUNT=2", reminders=[0, 60])])
    assert cr.tick(ts(2026, 12, 24, 13, 30, 5)) == ["n1|2026-12-24|60|u1"]
    assert cr.tick(ts(2026, 12, 24, 14, 30, 5)) == ["n1|2026-12-24|0|u1"]
    assert cr.tick(ts(2026, 12, 25, 13, 30, 5)) == ["n1|2026-12-25|60|u1"]
    assert [s for s in sent] == [("n1", "sent")] * 3


def test_only_people_who_asked_and_still_see_it_are_reminded(store_file, sent):
    write(
        store_file,
        [
            note(remind_minutes=0, notify=[]),
            note(id="n2", remind_minutes=0, notify=["u2"]),  # u2 is not in u1's own calendar
            note(id="n3", remind_minutes=0, notify=["u2"], invitees=[{"user": "u2", "answer": ""}]),
        ],
    )
    assert sorted(cr.tick(ts(2026, 12, 24, 14, 30, 5))) == ["n2|2026-12-24|0|u2", "n3|2026-12-24|0|u2"]
    assert sent == [("n3", "sent")]


def test_an_old_task_reminder_is_sent_and_done_tasks_are_not(store_file, sent):
    tasks = [
        {
            "id": "t1",
            "calendar": "cal-u1",
            "title": "Pay",
            "due": "2026-12-24",
            "remind_minutes": 0,
            "by": "u1",
            "done": False,
        },
        {
            "id": "t2",
            "calendar": "cal-u1",
            "title": "Done",
            "due": "2026-12-24",
            "remind_minutes": 0,
            "by": "u1",
            "done": True,
        },
    ]
    write(store_file, [], tasks)
    assert cr.tick(ts(2026, 12, 24, 9, 0, 5)) == ["t1|2026-12-24|0|u1"]
    assert sent == [("t1", "sent")]


def test_the_store_is_read_only_when_a_reminder_is_due(store_file, sent, monkeypatch):
    write(store_file, [note(remind_minutes=15)])
    reads = []
    real = calendar_store.load
    monkeypatch.setattr(calendar_store, "load", lambda: reads.append(1) or real())
    cr.tick(ts(2026, 12, 24, 10))
    assert len(reads) == 1  # worked out the next due time once
    for minute in range(1, 30):
        cr.tick(ts(2026, 12, 24, 10, minute))
    assert len(reads) == 1  # nothing due, nothing changed: no reads
    cr.invalidate()
    cr.tick(ts(2026, 12, 24, 10, 31))
    assert len(reads) == 2
    cr.tick(ts(2026, 12, 24, 11, 32))
    assert len(reads) == 3  # an hour on: the dates ahead moved, worked out again
    assert cr.tick(ts(2026, 12, 24, 14, 15, 1)) == ["n1|2026-12-24|15|u1"]


def test_a_reminder_up_to_an_hour_late_is_sent_saying_so(store_file, sent):
    write(store_file, [note(remind_minutes=0, updated_at=ts(2026, 12, 1))])
    assert cr.tick(ts(2026, 12, 24, 15, 0)) == ["n1|2026-12-24|0|u1"]  # Kiboto was off from 14:00 to 15:00
    assert sent == [("n1", "late")]


def test_an_older_reminder_is_marked_missed_not_sent(store_file, sent):
    write(store_file, [note(remind_minutes=0, updated_at=ts(2026, 12, 1))])
    assert cr.tick(ts(2026, 12, 24, 16, 0)) == ["n1|2026-12-24|0|u1"]
    assert sent == []
    assert "n1|2026-12-24|0|u1" in read(store_file)["sent"]


def test_a_reminder_set_after_its_time_is_sent_on_time(store_file, sent):
    # at 14:20, a reminder an hour before something at 14:30: due at 13:30, sent at once, not "late"
    write(store_file, [note(remind_minutes=60, updated_at=ts(2026, 12, 24, 14, 20))])
    assert cr.tick(ts(2026, 12, 24, 14, 21)) == ["n1|2026-12-24|60|u1"]
    assert sent == [("n1", "sent")]


def test_sent_marks_are_kept_twelve_days(store_file, sent):
    write(store_file, [note(remind_minutes=0)])
    data = read(store_file)
    data["sent"] = {"old|2026-12-01|0|u1": ts(2026, 12, 1)}
    with open(store_file, "w", encoding="utf-8") as f:
        json.dump(data, f)
    cr.tick(ts(2026, 12, 24, 14, 30, 5))
    assert list(read(store_file)["sent"]) == ["n1|2026-12-24|0|u1"]


def test_state_for_edges():
    assert cr.state_for(0, 1000.0, 1000.0 + cr.LATE_AFTER_S) == "sent"
    assert cr.state_for(0, 1000.0, 1001.0 + cr.LATE_AFTER_S) == "late"
    assert cr.state_for(0, 1000.0, 1000.0 + cr.MISSED_AFTER_S) == "missed"


def test_scheduler_runs_the_look(monkeypatch):
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(cr, "tick", lambda now=None, **_kw: calls.append(now) or [])
    scheduler._run_calendar_reminders(123.0)
    assert calls == [123.0]

    def broken(now=None, **_kw):
        raise OSError("disk gone")

    monkeypatch.setattr(cr, "tick", broken)
    scheduler._run_calendar_reminders(124.0)  # said in the log, the scheduler goes on


# ------------------------------------------------------------------ delivery: the owner only


def test_reminder_goes_to_the_owners_devices_only(client, store_file, monkeypatch, tmp_path):
    from backend.services import notifications, web_push

    owner, _ = _person(client)
    other, _ = _person(client)
    subs = {
        "https://push.example.com/owner": {
            "user": owner["username"],
            "p256dh": "x",
            "auth": "y",
            "ua": "",
            "created": 1,
        },
        "https://push.example.com/other": {
            "user": other["username"],
            "p256dh": "x",
            "auth": "y",
            "ua": "",
            "created": 1,
        },
    }
    monkeypatch.setattr(web_push, "_load_subs", lambda: subs)
    pushed = []
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **_kw: pushed.append((sub["endpoint"], msg)) or 201)
    personal = []
    monkeypatch.setattr(notifications, "notify_person", lambda *a, **k: personal.append(a) or True)
    monkeypatch.setattr(notifications, "get_routes", lambda: {})
    monkeypatch.setattr(notifications, "person_language", lambda _u: "en")

    ev = note(remind_minutes=15, notify=[owner["id"]], notes="Oven at 180\nthen icing", calendar=f"cal-{owner['id']}")
    write(store_file, [ev])
    assert cr.tick(ts(2026, 12, 24, 14, 15, 20)) == [f"n1|2026-12-24|15|{owner['id']}"]
    assert [p[0] for p in pushed] == ["https://push.example.com/owner"]
    msg = pushed[0][1]
    assert msg["title"] == "Bake"
    assert msg["body"] == "Today at 14:30\nOven at 180"
    assert msg["url"] == "/#/calendar/2026-12-24"
    assert personal == []  # no personal route set: no ntfy or e-mail


def test_reminder_uses_the_owners_route_and_language(client, monkeypatch):
    from backend.services import notifications, web_push

    owner, _ = _person(client)
    pushed, personal = [], []
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: pushed.append((title, body, kw)) or {})
    monkeypatch.setattr(notifications, "notify_person", lambda u, t, m, **k: personal.append((u, t, m)) or True)
    monkeypatch.setattr(notifications, "get_routes", lambda: {owner["username"]: {"ntfy_topic": "den-sam"}})
    monkeypatch.setattr(notifications, "person_language", lambda _u: "de")
    item = {**note(date="2026-12-25", time=""), "owner": owner["id"]}
    assert cr.deliver(item, "late", UTC, ts(2026, 12, 24, 9, 30)) is True
    title, body, kw = pushed[0]
    assert kw["users"] == [owner["username"]]
    assert body.splitlines() == ["Morgen, ganztägig", "Verspätet: Kiboto war zur Erinnerungszeit ausgeschaltet."]
    assert personal == [(owner["username"], "Bake", body)]


def test_a_deleted_or_locked_owner_gets_nothing(monkeypatch):
    from backend.services import web_push

    pushed = []
    monkeypatch.setattr(web_push, "notify", lambda *a, **k: pushed.append(a) or {})
    assert cr.deliver({**note(), "owner": "no-such-id"}, "sent", UTC, ts(2026, 12, 24, 14, 30)) is False
    assert pushed == []


def test_when_text_in_words():
    now = ts(2026, 12, 24, 8)
    assert cr.when_text(note(), UTC, now, "en") == "Today at 14:30"
    assert cr.when_text(note(date="2026-12-25"), UTC, now, "en") == "Tomorrow at 14:30"
    assert cr.when_text(note(date="2027-01-02"), UTC, now, "en") == "2027-01-02 at 14:30"
    assert cr.when_text(note(time=""), UTC, now, "en") == "Today, all day"
    assert cr.when_text(note(time="", date="2027-01-02"), UTC, now, "fr") == "2027-01-02, toute la journée"


# ------------------------------------------------------------------ the editor


def test_api_saves_validates_and_rearms(client, auth_headers, store_file):
    base = {"date": "2026-12-24", "time": "14:30", "title": "Bake"}
    for bad in ([7], [True], ["15"], [-5], [0, 5, 10, 15, 30, 60]):
        res = client.post("/api/calendar/events", json={**base, "reminders": bad}, headers=auth_headers)
        assert res.status_code == 422, bad
    plain = client.post("/api/calendar/events", json=base, headers=auth_headers).json()["event"]
    assert plain["reminders"] == [] and plain["notify_me"] is False
    made = client.post(
        "/api/calendar/events", json={**base, "reminders": [15, 15, 0], "notify_me": True}, headers=auth_headers
    ).json()["event"]
    assert made["reminders"] == [0, 15] and made["notify_me"] is True

    url = f"/api/calendar/events/{made['id']}"
    client.patch(url, json={"reminders": []}, headers=auth_headers)
    stored = next(e for e in read(store_file)["events"] if e["id"] == made["id"])
    assert stored["reminders"] == []
    assert client.patch(url, json={"reminders": [20160]}, headers=auth_headers).status_code == 422
    assert client.patch(url, json={"date": "25.12.2026"}, headers=auth_headers).status_code == 422


def test_api_change_wakes_the_look(client, auth_headers, store_file):
    gen = calendar_store.generation()
    client.post(
        "/api/calendar/events", json={"date": "2026-12-24", "title": "x", "reminders": [0]}, headers=auth_headers
    )
    assert calendar_store.generation() > gen


def test_nobody_sets_a_reminder_on_someone_elses_item(client, store_file):
    _, alice = _person(client)
    _, bob = _person(client)
    made = client.post(
        "/api/calendar/events", json={"date": "2026-12-24", "title": "Alice's", "reminders": [5]}, headers=alice
    ).json()["event"]
    res = client.patch(f"/api/calendar/events/{made['id']}", json={"reminders": [0]}, headers=bob)
    assert res.status_code == 404
    assert read(store_file)["events"][0]["reminders"] == [5]


def test_a_kid_sets_reminders_on_their_own_items(client, store_file):
    kid, kid_h = _person(client, role="kid")
    res = client.post(
        "/api/calendar/events",
        json={"date": "2026-12-24", "title": "Swim", "reminders": [60], "notify_me": True},
        headers=kid_h,
    )
    assert res.status_code == 200, res.text
    assert read(store_file)["events"][0]["notify"] == [kid["id"]]


def test_export_carries_the_reminder_as_an_alarm(client, auth_headers, store_file):
    for body in (
        {"date": "2026-12-24", "time": "14:30", "title": "Timed", "reminders": [15]},
        {"date": "2026-12-24", "time": "", "title": "All day", "reminders": [1440]},
        {"date": "2026-12-24", "time": "", "title": "Morning", "reminders": [0]},
        {"date": "2026-12-24", "time": "", "title": "None"},
    ):
        assert client.post("/api/calendar/events", json=body, headers=auth_headers).status_code == 200
    ics = client.get("/api/calendar/export", headers=auth_headers).text
    assert "TRIGGER:-PT15M" in ics
    assert "TRIGGER:-PT900M" in ics  # 09:00 the day before: 540 - 1440 minutes from the day's start
    assert "TRIGGER:PT540M" in ics
    assert ics.count("BEGIN:VALARM") == 3
