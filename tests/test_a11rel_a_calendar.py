"""Audit 11 reliability fixes in Calendar (a11rel-a): a window save keeps a phone-made repeat rule it
can't show (A11-REL-1), a stale editor save is refused instead of undoing a change made elsewhere
(A11-REL-3), Recently deleted has a cap per person (A11-REL-14), the phones' sync tokens start
again after the store went back in time or the household's time zone changed (A11-REL-12, 19), and
a second office-calendar copy remembers what it brought in before (A11-REL-18)."""

import secrets

import pytest

from backend.services import calendar_store as cs
from backend.users_db import create_user


def _person(client, role="share_user"):
    name = f"rel{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _add(client, h, **kw):
    body = {"title": "Club", "date": "2026-12-08", "time": "18:00", "end_time": "19:00", **kw}
    r = client.post("/api/calendar/events", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["event"]


def _stored(event_id):
    return next(e for e in cs.load()["events"] if e["id"] == event_id)


def _set_rule(event_id, rule):
    def change(store):
        ev = next(e for e in store["events"] if e["id"] == event_id)
        ev["rrule"] = rule

    cs.transact(change)


@pytest.fixture(autouse=True)
def _quiet_push(monkeypatch):
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})


# --- A11-REL-1: a phone-made repeat survives a window save ------------------------------------------

PHONE_RULES = [
    "FREQ=MONTHLY;BYDAY=2TU",
    "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "FREQ=MONTHLY;BYMONTHDAY=-1",
    "FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR",
    "FREQ=WEEKLY;BYDAY=MO;WKST=SU",
]


def _editor_repeat(rep):
    """What the window's editor sent before the fix: freq, every, weekly days, until, count."""
    return {
        "freq": rep["freq"],
        "every": rep["every"],
        "days": rep["days"] if rep["freq"] == "weekly" else [],
        "until": rep["until"],
        "count": rep["count"],
    }


@pytest.mark.parametrize("rule", PHONE_RULES)
@pytest.mark.parametrize("scope", ["all", "later"])
def test_a_title_fix_keeps_a_rule_the_editor_cannot_show(client, rule, scope):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "weekly", "days": ["TU"]})
    _set_rule(ev["id"], rule)
    got = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    body = {"title": "Club night", "repeat": _editor_repeat(got["repeat"])}
    r = client.patch(f"/api/calendar/events/{ev['id']}?scope={scope}&occ=2026-12-08", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["event"]["title"] == "Club night"
    assert _stored(r.json()["event"]["id"])["rrule"] == rule


def test_a_weekday_rule_on_a_daily_repeat_shows_as_custom():
    rep = cs.repeat_of("FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR")
    assert rep["freq"] == "daily" and rep["custom"] is True
    assert not cs.repeat_of("FREQ=WEEKLY;BYDAY=MO,WE").get("custom")


def test_a_new_end_keeps_the_rest_of_a_phone_rule(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "monthly"})
    _set_rule(ev["id"], "FREQ=MONTHLY;BYDAY=2TU;COUNT=12")
    body = {"repeat": {"freq": "monthly", "every": 1, "days": [], "until": "2027-06-30", "count": 0}}
    r = client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert _stored(ev["id"])["rrule"] == "FREQ=MONTHLY;BYDAY=2TU;UNTIL=20270630"


def test_choosing_another_repeat_replaces_the_rule(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "monthly"})
    _set_rule(ev["id"], "FREQ=MONTHLY;BYDAY=2TU")
    body = {"repeat": {"freq": "weekly", "every": 1, "days": ["TU"], "until": "", "count": 0}}
    assert client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json=body, headers=h).status_code == 200
    assert _stored(ev["id"])["rrule"] == "FREQ=WEEKLY;BYDAY=TU"
    body = {"repeat": {"freq": ""}}
    assert client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json=body, headers=h).status_code == 200
    assert _stored(ev["id"])["rrule"] == ""


def test_a_bad_end_is_still_refused_on_a_kept_rule(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "monthly"})
    _set_rule(ev["id"], "FREQ=MONTHLY;BYDAY=2TU")
    body = {"repeat": {"freq": "monthly", "every": 1, "days": [], "until": "2020-01-01", "count": 0}}
    r = client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json=body, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "calendar_bad_repeat"
    body["repeat"].update(until="", count=5000)
    r = client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json=body, headers=h)
    assert r.status_code == 422
    assert _stored(ev["id"])["rrule"] == "FREQ=MONTHLY;BYDAY=2TU"


# --- A11-REL-3: a stale editor save is refused --------------------------------------------------------


def test_the_editor_gets_a_version_and_a_stale_save_is_refused(client, monkeypatch):
    from backend.services import calendar_invites

    sent = []
    monkeypatch.setattr(calendar_invites, "deliver", lambda works, who, **_kw: sent.extend(works))
    _, h = _person(client)
    ev = _add(client, h, location="Hall")
    opened = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    assert opened["version"]
    # a phone (or another window) moves it meanwhile
    moved = client.patch(f"/api/calendar/events/{ev['id']}", json={"time": "15:00", "end_time": "16:00"}, headers=h)
    assert moved.status_code == 200
    sent.clear()
    stale = {"reminders": [10], "time": "18:00", "end_time": "19:00", "version": opened["version"]}
    r = client.patch(f"/api/calendar/events/{ev['id']}", json=stale, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_changed"
    kept = _stored(ev["id"])
    assert kept["time"] == "15:00" and kept["reminders"] != [10]
    assert sent == []  # nothing told to anyone: no cancellation on a stale save


def test_a_save_with_the_current_version_goes_through_and_gets_a_new_one(client):
    _, h = _person(client)
    ev = _add(client, h)
    opened = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    r = client.patch(
        f"/api/calendar/events/{ev['id']}", json={"title": "Club 2", "version": opened["version"]}, headers=h
    )
    assert r.status_code == 200, r.text
    assert r.json()["event"]["version"] and r.json()["event"]["version"] != opened["version"]


def test_one_date_of_a_series_checks_the_series_version(client):
    _, h = _person(client)
    ev = _add(client, h, repeat={"freq": "weekly", "days": ["TU"]})
    opened = client.get(f"/api/calendar/events/{ev['id']}", headers=h).json()["event"]
    client.patch(f"/api/calendar/events/{ev['id']}?scope=all", json={"location": "Gym"}, headers=h)
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-15",
        json={"title": "Away game", "version": opened["version"]},
        headers=h,
    )
    assert r.status_code == 409


def test_a_look_only_notify_switch_ignores_the_version(client):
    _, adult = _person(client)
    _, kid = _person(client, "kid")
    cals = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=adult).json()["calendars"]
    fam = next(c for c in cals if c.get("family"))
    ev = _add(client, adult, calendar=fam["id"])
    r = client.patch(f"/api/calendar/events/{ev['id']}", json={"notify_me": True, "version": "old"}, headers=kid)
    assert r.status_code == 200, r.text


# --- A11-REL-12 / A11-REL-19: phones start again after the file went back or the zone changed --------


def _synced_store():
    """A store phones have synced: a few changes, a token at the last of them, the mark written."""
    from backend.services import caldav_view

    for n in range(3):
        cs.transact(
            lambda s, n=n: s.setdefault("events", []).append({"id": f"e{n}", "calendar": "fam", "title": f"E{n}"})
        )
    store = cs.load()
    return store, caldav_view.sync_token(store)


def test_a_calendar_file_put_back_from_a_backup_makes_phones_read_everything_again():
    import shutil

    from backend.services import caldav_view

    _synced_store()
    shutil.copy(cs.DATA_FILE, cs.DATA_FILE + ".old")  # the snapshot, at this point
    for n in range(3, 6):  # later changes a phone already has
        cs.transact(lambda s, n=n: s["events"].append({"id": f"e{n}", "calendar": "fam", "title": f"E{n}"}))
    phone = caldav_view.sync_token(cs.load())
    shutil.copy(cs.DATA_FILE + ".old", cs.DATA_FILE)  # "Start from before an update"
    for n in range(10, 15):  # the household goes on from the older file, past the phone's number
        cs.transact(lambda s, n=n: s["events"].append({"id": f"x{n}", "calendar": "fam", "title": f"X{n}"}))
    store = cs.load()
    assert caldav_view.changes(store, "fam", phone) is None  # too old: the phone reads all again
    assert caldav_view.sync_token(store) != phone


def test_a_restored_file_is_seen_before_any_change_is_made():
    import shutil

    from backend.services import caldav_view

    _synced_store()
    shutil.copy(cs.DATA_FILE, cs.DATA_FILE + ".old")
    cs.transact(lambda s: s["events"].append({"id": "later", "calendar": "fam", "title": "Later"}))
    phone = caldav_view.sync_token(cs.load())
    shutil.copy(cs.DATA_FILE + ".old", cs.DATA_FILE)
    assert caldav_view.changes(cs.load(), "fam", phone) is None
    assert cs.load()["sync"]["epoch"] == cs.load()["sync"]["epoch"]  # and only once


def test_the_sync_goes_on_as_before_while_nothing_went_back():
    from backend.services import caldav_view

    _, token = _synced_store()
    cs.transact(lambda s: s["events"].append({"id": "e9", "calendar": "fam", "title": "E9"}))
    assert caldav_view.changes(cs.load(), "fam", token) == (["e9"], [])


def test_a_new_household_time_zone_makes_phones_read_everything_again(monkeypatch):
    from backend.services import caldav_view, ical_tz

    monkeypatch.setattr(ical_tz, "household_zone_name", lambda: "Europe/Berlin")
    _, token = _synced_store()
    assert cs.load()["sync"]["zone"] == "Europe/Berlin"
    assert caldav_view.changes(cs.load(), "fam", token) == ([], [])
    monkeypatch.setattr(ical_tz, "household_zone_name", lambda: "America/New_York")
    store = cs.load()
    assert caldav_view.changes(store, "fam", token) is None and store["sync"]["zone"] == "America/New_York"


def test_the_sync_mark_is_never_in_a_backup_or_a_snapshot():
    from backend.services import backup_engine, data_snapshot

    assert backup_engine._machine_only([cs.SYNC_MARK_NAME])
    assert not data_snapshot._wanted_file(cs.SYNC_MARK_NAME)


# --- A11-REL-14: Recently deleted and subscribed links have a cap per person ------------------------


def test_recently_deleted_keeps_5000_of_one_persons_the_oldest_going_first(monkeypatch):
    assert cs.MAX_DELETED == 5_000
    monkeypatch.setattr(cs, "MAX_DELETED", 3)
    store = {
        "calendars": [],
        "deleted": [{"id": "theirs", "kind": "event", "item": {"id": "theirs"}, "at": 1.0, "by": "mum"}],
    }
    clock = iter(range(100, 200))
    monkeypatch.setattr(cs.time, "time", lambda: float(next(clock)))
    for n in range(5):
        cs.put_away(store, "event", {"id": f"e{n}"}, "phone")
    assert [d["id"] for d in store["deleted"]] == ["theirs", "e2", "e3", "e4"]  # another person's stays


def test_a_create_and_delete_loop_never_grows_recently_deleted_past_the_cap(client, auth_headers, monkeypatch):
    monkeypatch.setattr(cs, "MAX_DELETED", 5)
    for n in range(8):
        ev = _add(client, auth_headers, title=f"Loop {n}")
        r = client.request("DELETE", f"/api/calendar/events/{ev['id']}", json={"scope": "all"}, headers=auth_headers)
        assert r.status_code == 200, r.text
    assert len(cs.load()["deleted"]) == 5
    shown = client.get("/api/calendar/deleted", headers=auth_headers).json()
    titles = [
        d["item"]["title"] if "item" in d else d.get("title") for d in shown.get("items", shown.get("deleted", []))
    ]
    assert "Loop 7" in titles and "Loop 0" not in titles


def test_a_person_has_at_most_20_subscribed_links(client, auth_headers, monkeypatch):
    from backend.services import calendar_feeds

    monkeypatch.setattr(calendar_feeds, "MAX_FEEDS", 2)
    monkeypatch.setattr(calendar_feeds, "feed_target", lambda url: ("1.2.3.4", "public", ""))
    monkeypatch.setattr(calendar_feeds, "read", lambda *a, **_kw: None)
    for n in range(2):
        r = client.post(
            "/api/calendar/feeds", json={"name": f"L{n}", "url": f"https://cal.example.org/{n}"}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
    r = client.post(
        "/api/calendar/feeds", json={"name": "L3", "url": "https://cal.example.org/3"}, headers=auth_headers
    )
    assert r.status_code == 409 and "At most" in r.json()["detail"]


def test_a_persons_links_keep_at_most_their_cap_of_events(monkeypatch):
    from backend.services import calendar_feeds

    monkeypatch.setattr(calendar_feeds, "MAX_PERSON_EVENTS", 5)
    store = {
        "feeds": [
            {"id": "a", "url": "u-a", "owner": "p1"},
            {"id": "b", "url": "u-b", "owner": "p1"},
            {"id": "c", "url": "u-c", "owner": "p2"},
        ],
        "feed_events": [{"feed_id": "a", "n": n} for n in range(3)] + [{"feed_id": "c", "n": n} for n in range(4)],
    }
    calendar_feeds.keep(
        store, {"id": "b", "url": "u-b", "event_count": 9}, [{"feed_id": "b", "n": n} for n in range(9)]
    )
    assert sum(1 for e in store["feed_events"] if e["feed_id"] == "b") == 2  # 3 of a + 2 of b = 5
    assert sum(1 for e in store["feed_events"] if e["feed_id"] == "c") == 4  # another person's untouched
    assert store["feeds"][1]["event_count"] == 2


def test_links_of_an_account_that_is_gone_are_not_read_and_their_events_go(monkeypatch):
    from backend.services import calendar_feeds

    now = 1_800_000_000.0
    cs.transact(
        lambda s: s.update(
            feeds=[
                {"id": "kept", "url": "https://x/kept", "enabled": True, "owner": "u1"},
                {"id": "old", "url": "https://x/old", "enabled": True, "owner": "gone-user"},
            ],
            feed_events=[{"feed_id": "old", "title": "Old"}, {"feed_id": "kept", "title": "Kept"}],
        )
    )
    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"id": "u1"}])
    read = []
    monkeypatch.setattr(
        calendar_feeds, "read", lambda feed, now, fetch=None: read.append(feed["id"]) or feed.update(last_tried=now)
    )
    assert calendar_feeds.refresh_due(now, is_online=lambda: True) == 1 and read == ["kept"]
    store = cs.load()
    assert [e["feed_id"] for e in store["feed_events"]] == ["kept"]
    assert [f["id"] for f in store["feeds"]] == ["kept", "old"]  # the link itself stays
    assert calendar_feeds.refresh_due(now + 60, is_online=lambda: True) == 0  # and is not looked at again at once
    monkeypatch.setattr("backend.users_db.list_users", lambda: [])  # an empty list can't be right
    assert calendar_feeds.owners_gone([{"owner": "u1"}]) == set()


# --- A11-REL-18: a second office copy remembers what the first brought in ----------------------------


def test_a_second_office_copy_brings_back_nothing_deleted_long_ago_or_moved_out_of_family():
    from test_caldav3_setup_and_copy import _family_items, _ics

    from backend.services import calendar_office_copy, ical
    from backend.services.calendar_store import Who

    tag = secrets.token_hex(4)
    admin = Who("admin-r18", "admin", True)
    cal = ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True)
    first = calendar_office_copy.copy(cal, admin)
    assert (first.events, first.tasks) == (1, 1)

    def away(store):
        swim = next(i for i in store["events"] if i.get("uid") == f"swim-{tag}")
        cs.delete_event(store, swim, "all", "", admin.uid)
        for d in store["deleted"]:
            d["at"] -= 31 * 86400  # deleted more than 30 days ago: gone from Recently deleted too
        bins = next(i for i in store["tasks"] if i.get("uid") == f"bins-{tag}")
        bins["calendar"] = cs.personal_of(store, admin.uid)["id"]  # moved to My calendar

    cs.transact(away)
    cs.transact(lambda s: None)  # the next change empties what is past 30 days
    assert not [d for d in cs.load().get("deleted", []) if tag in str(d["item"].get("uid"))]
    again = calendar_office_copy.copy(cal, admin)
    assert (again.events, again.tasks, again.already) == (0, 0, 2)
    assert _family_items(tag) == []


def test_the_office_copy_list_is_capped_oldest_first(monkeypatch):
    from backend.services import calendar_office_copy

    monkeypatch.setattr(calendar_office_copy, "COPIED_KEEP", 3)
    store = {"office_copied": ["a", "b", "c"]}
    calendar_office_copy._remember(store, ["b", "d"])
    assert store["office_copied"] == ["c", "b", "d"]
