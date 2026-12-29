"""Calendar's own store and routes (calcv-a): calendars and who sees them, repeating events and the
"This one / This and later ones / All of them" changes, tasks and day notes, Recently deleted, the
person's settings, the household's shared calendars, the one-time move of the old Calendar's items,
the widget's list and the .ics export."""

import json
import secrets

import pytest

from backend.services import calendar_store as cs
from backend.users_db import create_user


def _person(client, role="share_user", name=""):
    name = name or f"cal{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _overview(client, h, start="2026-12-07", end="2026-12-13"):
    r = client.get(f"/api/calendar/overview?start={start}&end={end}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _add(client, h, **kw):
    body = {"title": "Football training", "date": "2026-12-07", "time": "18:00", "end_time": "19:30", **kw}
    r = client.post("/api/calendar/events", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["event"]


WEEKLY = {"freq": "weekly", "days": ["MO", "WE"], "until": "2027-03-31"}


@pytest.fixture(autouse=True)
def _quiet_push(monkeypatch):
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})


# --- calendars and who sees them -----------------------------------------------------------------


def test_everyone_gets_my_calendar_and_the_family_calendar(client):
    _, h = _person(client)
    data = _overview(client, h)
    kinds = sorted((c["kind"], bool(c.get("main")), bool(c.get("family"))) for c in data["calendars"])
    assert kinds == [("personal", True, False), ("shared", False, True)]
    assert all(c["can_change"] for c in data["calendars"])
    assert data["prefs"]["week_start"] == "mon" and data["prefs"]["notify_kiboto"] is False
    assert data["me"]["kind"] == "adult"


def test_a_weekly_event_shows_on_each_of_its_days(client):
    _, h = _person(client)
    ev = _add(client, h, repeat=WEEKLY, location="Sports hall", reminders=[30, 1440])
    days = [(e["date"], e["time"], e["end_time"]) for e in _overview(client, h)["events"]]
    assert days == [("2026-12-07", "18:00", "19:30"), ("2026-12-09", "18:00", "19:30")]
    full = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    assert full["repeat"]["freq"] == "weekly" and full["repeat"]["days"] == ["MO", "WE"]
    assert full["repeat"]["until"] == "2027-03-31" and not full["repeat"].get("custom")
    assert full["reminders"] == [30, 1440] and full["can_change"] is True


def test_nobody_reads_someone_elses_own_calendar_administrators_included(client, auth_headers):
    _, sam = _person(client)
    ev = _add(client, sam, title="Dentist")
    assert _overview(client, auth_headers)["events"] == []
    assert client.get(f"/api/calendar/events/{ev['id']}", headers=auth_headers).status_code == 404
    assert client.delete(f"/api/calendar/events/{ev['id']}", headers=auth_headers).status_code == 404
    assert client.get("/api/calendar/search?q=dentist", headers=auth_headers).json()["results"] == []


def test_kids_look_at_family_but_keep_their_own(client):
    _, adult = _person(client)
    _, kid = _person(client, "kid")
    family = next(c for c in _overview(client, adult)["calendars"] if c.get("family"))
    _add(client, adult, calendar=family["id"], title="Pizza night")
    seen = _overview(client, kid)
    assert [e["title"] for e in seen["events"]] == ["Pizza night"]
    assert next(c for c in seen["calendars"] if c.get("family"))["can_change"] is False
    r = client.post(
        "/api/calendar/events", json={"title": "x", "date": "2026-12-08", "calendar": family["id"]}, headers=kid
    )
    assert r.status_code == 403 and r.json()["error"] == "calendar_look_only"
    assert (
        client.post("/api/calendar/events", json={"title": "Swim", "date": "2026-12-08"}, headers=kid).status_code
        == 200
    )


def test_guests_have_no_calendar(client):
    _, guest = _person(client, "guest")
    r = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=guest)
    assert r.status_code == 403 and r.json()["error"] == "calendar_no_guests"


def test_the_window_is_limited(client):
    _, h = _person(client)
    assert client.get("/api/calendar/overview?start=2026-01-01&end=2026-06-01", headers=h).status_code == 422
    assert client.get("/api/calendar/overview?start=2026-12-13&end=2026-12-07", headers=h).status_code == 422


# --- the household's shared calendars ------------------------------------------------------------


def test_an_administrator_manages_people_but_never_reads_events(client, auth_headers):
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    _, den_h = _person(client)
    r = client.post(
        "/api/calendar/shared",
        json={"name": "Football club", "colour": "violet", "members": [sam["id"], alex["id"]]},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    club = r.json()["calendar"]
    _add(client, sam_h, calendar=club["id"], title="Match: away game")
    assert [e["title"] for e in _overview(client, alex_h)["events"]] == ["Match: away game"]
    assert _overview(client, den_h)["events"] == []
    assert _overview(client, auth_headers)["events"] == []  # the administrator is not one of its people
    house = client.get("/api/calendar/household", headers=auth_headers).json()
    row = next(c for c in house["calendars"] if c["id"] == club["id"])
    assert sorted(m["id"] for m in row["members"]) == sorted([sam["id"], alex["id"]])
    assert "events" not in row
    assert client.get("/api/calendar/household", headers=sam_h).status_code == 403
    assert client.post("/api/calendar/shared", json={"name": "x"}, headers=sam_h).status_code == 403
    client.patch(f"/api/calendar/shared/{club['id']}", json={"members": [sam["id"]]}, headers=auth_headers)
    assert _overview(client, alex_h)["events"] == []


def test_family_keeps_everyone_and_stays(client, auth_headers):
    house = client.get("/api/calendar/household", headers=auth_headers).json()
    family = next(c for c in house["calendars"] if c["family"])
    assert (
        client.patch(f"/api/calendar/shared/{family['id']}", json={"members": []}, headers=auth_headers).status_code
        == 409
    )
    assert client.delete(f"/api/calendar/shared/{family['id']}", headers=auth_headers).status_code == 409
    assert (
        client.post("/api/calendar/shared", json={"name": "x", "members": ["nobody"]}, headers=auth_headers).status_code
        == 422
    )
    assert (
        client.post("/api/calendar/shared", json={"name": "x", "colour": "pink"}, headers=auth_headers).status_code
        == 422
    )


# --- changing one date, later ones or all of them ------------------------------------------------


def test_this_one_changes_only_that_date(client):
    _, h = _person(client)
    ev = _add(client, h, repeat=WEEKLY)
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-09",
        json={"time": "17:00", "end_time": "18:00", "title": "Training (early)"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    got = [(e["date"], e["time"], e["title"]) for e in _overview(client, h)["events"]]
    assert got == [("2026-12-07", "18:00", "Football training"), ("2026-12-09", "17:00", "Training (early)")]


def test_this_and_later_ones_split_the_series(client):
    _, h = _person(client)
    ev = _add(client, h, repeat=WEEKLY)
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=later&occ=2026-12-09", json={"location": "New hall"}, headers=h
    )
    assert r.status_code == 200
    later = r.json()["event"]
    assert later["id"] != ev["id"] and later["date"] == "2026-12-09"
    got = [(e["date"], e["location"], e["id"] == ev["id"]) for e in _overview(client, h, end="2026-12-20")["events"]]
    assert got == [
        ("2026-12-07", "", True),
        ("2026-12-09", "New hall", False),
        ("2026-12-14", "New hall", False),
        ("2026-12-16", "New hall", False),
    ]


def test_all_of_them_moves_the_series_as_far_as_the_date(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "weekly"})
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=all&occ=2026-12-14",
        json={"date": "2026-12-15", "time": "19:00", "end_time": "20:00"},
        headers=h,
    )
    assert r.status_code == 200
    got = [(e["date"], e["time"]) for e in _overview(client, h, end="2026-12-20")["events"]]
    assert got == [("2026-12-08", "19:00"), ("2026-12-15", "19:00")]


def test_a_count_repeat_split_keeps_the_count(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "daily", "count": 5})
    client.patch(f"/api/calendar/events/{ev['id']}?scope=later&occ=2026-12-09", json={"title": "Later"}, headers=h)
    got = [(e["date"], e["title"]) for e in _overview(client, h)["events"]]
    assert got == [
        ("2026-12-07", "Football training"),
        ("2026-12-08", "Football training"),
        ("2026-12-09", "Later"),
        ("2026-12-10", "Later"),
        ("2026-12-11", "Later"),
    ]


def test_deleting_one_date_later_ones_or_all(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "daily"})
    assert (
        client.delete(f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-08", headers=h).json()["deleted"] == "one"
    )
    assert (
        client.delete(f"/api/calendar/events/{ev['id']}?scope=later&occ=2026-12-11", headers=h).json()["deleted"]
        == "later"
    )
    assert [e["date"] for e in _overview(client, h)["events"]] == ["2026-12-07", "2026-12-09", "2026-12-10"]
    assert client.delete(f"/api/calendar/events/{ev['id']}?scope=all", headers=h).json()["deleted"] == "all"
    assert _overview(client, h)["events"] == [] and _overview(client, h)["deleted"] == 1
    items = client.get("/api/calendar/deleted", headers=h).json()["items"]
    assert [i["title"] for i in items] == ["Football training"]
    assert client.post(f"/api/calendar/deleted/{items[0]['id']}/restore", headers=h).status_code == 200
    assert len(_overview(client, h)["events"]) == 3


def test_the_editor_checks_what_it_gets(client):
    _, h = _person(client)
    bad = [
        {"title": "x", "date": "2026-12-07", "time": "18:00", "end_time": "17:00"},
        {"title": "x", "date": "2026-12-07", "time": "25:00"},
        {"title": "x", "date": "2026-12-07", "reminders": [7]},
        {"title": "x", "date": "2026-12-07", "repeat": {"freq": "weekly", "until": "2026-01-01"}},
        {"title": "x", "date": "2026-12-07", "invitees": ["someone@example.org"]},
        {"title": "x", "date": "2026-12-07", "calendar": "nope"},
    ]
    for body in bad:
        assert client.post("/api/calendar/events", json=body, headers=h).status_code in (404, 422), body
    allday = _add(client, h, time="", end_time="", end_date="2026-12-08", title="Trip")
    assert allday["time"] == "" and allday["end_date"] == "2026-12-08"
    assert [e["date"] for e in _overview(client, h, start="2026-12-08", end="2026-12-08")["events"]] == ["2026-12-07"]


# --- invitations ---------------------------------------------------------------------------------


def test_invited_people_see_the_event_answer_and_ask_for_reminders(client, monkeypatch):
    from backend.services import web_push

    told = []
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: told.append((title, kw["users"])) or {})
    sam, sam_h = _person(client, name=f"sam{secrets.token_hex(2)}")
    alex, alex_h = _person(client)
    ev = _add(client, sam_h, invitees=[alex["id"], sam["id"]])
    assert [i["user"] for i in ev["invitees"]] == [alex["id"]]  # not oneself
    assert told and told[0][1] == [alex["username"]] and "invited you" in told[0][0]
    seen = _overview(client, alex_h)["events"]
    assert seen[0]["invited"]["answer"] == "" and seen[0]["invited"]["by"] == sam["username"]
    assert (
        client.patch(f"/api/calendar/events/{ev['id']}", json={"title": "mine now"}, headers=alex_h).status_code == 403
    )
    assert client.patch(f"/api/calendar/events/{ev['id']}", json={"notify_me": True}, headers=alex_h).status_code == 200
    r = client.post(f"/api/calendar/events/{ev['id']}/answer", json={"answer": "maybe"}, headers=alex_h)
    assert r.json()["event"]["invitees"][0]["answer"] == "maybe"
    full = client.get(f"/api/calendar/events/{ev['id']}", headers=sam_h).json()["event"]
    assert full["invitees"][0]["answer"] == "maybe" and full["notify_me"] is False
    _, den_h = _person(client)
    assert (
        client.post(f"/api/calendar/events/{ev['id']}/answer", json={"answer": "yes"}, headers=den_h).status_code == 404
    )


# --- tasks, notes, settings, own calendars -------------------------------------------------------


def test_tasks_and_day_notes(client):
    _, h = _person(client)
    t = client.post("/api/calendar/tasks", json={"title": "Return library books"}, headers=h).json()["task"]
    assert client.post("/api/calendar/tasks", json={"title": "x", "due": "soon"}, headers=h).status_code == 422
    client.patch(f"/api/calendar/tasks/{t['id']}", json={"done": True, "due": "2026-12-11"}, headers=h)
    n = client.post(
        "/api/calendar/day-notes", json={"date": "2026-12-10", "text": "Piano lesson moved to room 4."}, headers=h
    ).json()["note"]
    client.patch(f"/api/calendar/day-notes/{n['id']}", json={"text": "Room 5"}, headers=h)
    data = _overview(client, h)
    assert [(x["title"], x["done"], x["due"]) for x in data["tasks"]] == [("Return library books", True, "2026-12-11")]
    assert [(x["text"], x["mine"]) for x in data["notes"]] == [("Room 5", True)]
    client.delete(f"/api/calendar/tasks/{t['id']}", headers=h)
    client.delete(f"/api/calendar/day-notes/{n['id']}", headers=h)
    assert sorted(i["kind"] for i in client.get("/api/calendar/deleted", headers=h).json()["items"]) == ["note", "task"]


def test_settings_are_checked_and_kept(client):
    _, h = _person(client)
    r = client.patch(
        "/api/calendar/prefs",
        json={"week_start": "sun", "remind_default": -1, "hidden": ["a"], "notify_kiboto": False},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["prefs"]["week_start"] == "sun"
    assert client.get("/api/calendar/prefs", headers=h).json()["prefs"]["hidden"] == ["a"]
    for bad in ({"week_start": "tue"}, {"day_start": "8am"}, {"remind_default": 7}, {"view": "year"}):
        assert client.patch("/api/calendar/prefs", json=bad, headers=h).status_code == 422


def test_kiboto_reminders_are_off_until_a_person_turns_them_on():
    """Nobody is notified by Kiboto until they opt in; a choice someone made is kept either way."""
    store = {"prefs": {"on": {"notify_kiboto": True}, "off": {"notify_kiboto": False}, "other": {"view": "month"}}}
    assert cs.prefs_of(store, "new")["notify_kiboto"] is False  # never touched: the new default
    assert cs.prefs_of(store, "other")["notify_kiboto"] is False  # changed something else only
    assert cs.prefs_of(store, "on")["notify_kiboto"] is True  # turned it on: kept
    assert cs.prefs_of(store, "off")["notify_kiboto"] is False


def test_a_person_who_turned_kiboto_reminders_on_keeps_them(client):
    _, h = _person(client)
    assert client.get("/api/calendar/prefs", headers=h).json()["prefs"]["notify_kiboto"] is False
    client.patch("/api/calendar/prefs", json={"notify_kiboto": True}, headers=h)
    assert client.get("/api/calendar/prefs", headers=h).json()["prefs"]["notify_kiboto"] is True
    client.patch("/api/calendar/prefs", json={"view": "month"}, headers=h)  # another setting leaves it be
    assert client.get("/api/calendar/prefs", headers=h).json()["prefs"]["notify_kiboto"] is True


def test_own_calendars_come_and_go(client):
    _, h = _person(client)
    work = client.post("/api/calendar/calendars", json={"name": "Work", "colour": "slate"}, headers=h).json()[
        "calendar"
    ]
    _add(client, h, calendar=work["id"], title="Standup")
    client.post("/api/calendar/tasks", json={"title": "Report", "calendar": work["id"]}, headers=h)
    assert (
        client.patch(f"/api/calendar/calendars/{work['id']}", json={"name": "Office"}, headers=h).json()["calendar"][
            "name"
        ]
        == "Office"
    )
    main = next(c for c in _overview(client, h)["calendars"] if c.get("main"))
    assert client.delete(f"/api/calendar/calendars/{main['id']}", headers=h).status_code == 409
    assert client.delete(f"/api/calendar/calendars/{work['id']}", headers=h).json()["moved_to_deleted"] == 2
    items = client.get("/api/calendar/deleted", headers=h).json()["items"]
    assert len(items) == 2
    client.post(f"/api/calendar/deleted/{items[0]['id']}/restore", headers=h)
    assert _overview(client, h)["deleted"] == 1  # the one put back went to My calendar


def test_search_finds_events_and_tasks(client):
    _, h = _person(client)
    _add(client, h, title="Piano · Ana", location="Music school", repeat={"freq": "weekly"})
    client.post("/api/calendar/tasks", json={"title": "Buy piano book"}, headers=h)
    found = client.get("/api/calendar/search?q=piano", headers=h).json()["results"]
    assert sorted(f["kind"] for f in found) == ["event", "task"]
    assert client.get("/api/calendar/search?q=music%20school", headers=h).json()["results"][0]["kind"] == "event"


def test_deleted_items_go_after_thirty_days(client):
    _, h = _person(client)
    ev = _add(client, h)
    client.delete(f"/api/calendar/events/{ev['id']}", headers=h)
    store = cs.load()
    at = store["deleted"][0]["at"]  # counted from the moment it was deleted, not from the test's clock
    assert cs.purge_deleted(store, at + cs.KEEP_DELETED_S - 60) == 0
    assert cs.purge_deleted(store, at + cs.KEEP_DELETED_S + 60) == 1 and store["deleted"] == []


# --- the old Calendar's items move over once -----------------------------------------------------


def test_old_items_move_once_into_my_calendar(first_admin_db, client, auth_headers):
    owner, h = _person(client)
    old = [
        {
            "id": "r1",
            "owner": owner["id"],
            "date": "2026-12-08",
            "time": "09:30",
            "title": "Dentist",
            "type": "reminder",
            "remind_minutes": 30,
            "description": "Bring the card",
        },
        {
            "id": "t1",
            "owner": owner["id"],
            "date": "2026-12-09",
            "time": "12:00",
            "title": "Pay the bill",
            "type": "task",
            "completed": True,
        },
        {
            "id": "n1",
            "owner": owner["id"],
            "date": "2026-12-10",
            "time": "12:00",
            "title": "Bins",
            "type": "note",
            "description": "Blue one",
        },
        {
            "id": "s1",
            "owner": owner["id"],
            "date": "2026-12-11",
            "time": "",
            "title": "Sent",
            "type": "event",
            "remind_minutes": 0,
            "remind_state": "sent",
            "reminded_at": 5.0,
        },
        {"id": "o1", "date": "2026-12-12", "time": "", "title": "Before owners", "type": "event"},
    ]
    with open(cs.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump({"notes": old, "feeds": [], "feed_events": []}, f)
    data = _overview(client, h)
    assert [(e["title"], e["time"], e["end_time"], e["reminders"], e["notify_me"]) for e in data["events"]] == [
        ("Dentist", "09:30", "10:30", [30], True),
        ("Sent", "", "", [0], True),
    ]
    assert [(t["title"], t["done"], t["due"]) for t in data["tasks"]] == [("Pay the bill", True, "2026-12-09")]
    assert [n["text"] for n in data["notes"]] == ["Bins\nBlue one"]
    admin = _overview(client, auth_headers)
    assert [e["title"] for e in admin["events"]] == ["Before owners"]
    store = cs.load()
    assert set(store["moved"]) == {"r1", "t1", "n1", "s1", "o1"}
    assert any(k.endswith("|2026-12-11|0|" + owner["id"]) for k in store["sent"])
    assert cs.migrate(store, "") == 0  # a second run moves nothing
    assert len(store["notes"]) == 5  # the old list stays for one release


def test_without_an_administrator_ownerless_notes_wait(monkeypatch):
    store = {"notes": [{"id": "o1", "date": "2026-12-12", "title": "x", "type": "note"}]}
    assert cs.migrate(store, "") == 0 and "o1" not in store["moved"]
    assert cs.migrate(store, "adm") == 1 and store["day_notes"][0]["by"] == "adm"


# --- the desktop widget, the export, the person's data -------------------------------------------


def test_the_widget_list_has_every_date(client):
    _, h = _person(client)
    _add(client, h, repeat=WEEKLY)
    client.post("/api/calendar/tasks", json={"title": "Boots", "due": "2026-12-11"}, headers=h)
    client.post("/api/calendar/day-notes", json={"date": "2026-12-10", "text": "Room 4\nthe green book"}, headers=h)
    got = client.get("/api/calendar/events?start_date=2026-12-01&end_date=2026-12-31", headers=h).json()
    assert [(e["date"], e["type"], e["title"]) for e in got["events"]][:5] == [
        ("2026-12-07", "event", "Football training"),
        ("2026-12-09", "event", "Football training"),
        ("2026-12-10", "note", "Room 4"),
        ("2026-12-11", "task", "Boots"),
        ("2026-12-14", "event", "Football training"),
    ]
    main = next(c for c in _overview(client, h)["calendars"] if c.get("main"))
    client.patch("/api/calendar/prefs", json={"hidden": [main["id"]]}, headers=h)
    assert (
        client.get("/api/calendar/events?start_date=2026-12-01&end_date=2026-12-31", headers=h).json()["events"] == []
    )


def test_the_export_has_repeats_places_reminders_and_tasks(client):
    from backend.services import ical

    _, h = _person(client)
    ev = _add(client, h, repeat=WEEKLY, location="Hall, side door", reminders=[30])
    client.delete(f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-09", headers=h)
    _add(client, h, title="Trip", time="", end_time="", end_date="2026-12-12")
    client.post("/api/calendar/tasks", json={"title": "Boots", "due": "2026-12-11"}, headers=h)
    text = client.get("/api/calendar/export", headers=h).text
    cal = ical.parse(text)
    events = cal.subs("VEVENT")
    assert len(events) == 2 and len(cal.subs("VTODO")) == 1
    assert "RRULE:FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270331" in text
    assert "EXDATE;TZID=" in text and "LOCATION:Hall\\, side door" in text and "TRIGGER:-PT30M" in text
    assert "DTEND;VALUE=DATE:20261213" in text


def test_a_persons_data_export_holds_their_calendar(client, auth_headers):
    from backend.services import user_data

    owner, h = _person(client)
    _add(client, h, title="Mine")
    data = user_data._calendar({"id": owner["id"]})
    assert [e["title"] for e in data["events"]] == ["Mine"] and data["calendars"][0]["main"] is True
