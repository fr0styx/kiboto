"""Phones change the calendars at /dav/ (ADR 0026, step 4): a fake phone makes, changes and deletes
events and tasks with the ETags it read (a stale one is refused), Kiboto's Calendar sees each change
and the change journal moves; deleted items wait in Recently deleted and come back; a kid only looks
at Family and shared calendars; another person's calendar answers 404; a weekly event with one moved
and one skipped date goes to the phone and back unchanged; what Kiboto cannot keep is refused."""

import pytest

from backend import rate_limit
from backend.services import caldav_view, caldav_write, firewall, ical, ical_items, ical_store_in, ical_tz, ssrf_guard
from backend.services import calendar_store as cs
from tests.test_caldav1_server import (
    DAV,
    PROPS,
    _basic,
    _dav,
    _discover,
    _event,
    _hrefs,
    _password,
    _person,
    _phone_client,
    _phones_on,
    _prop,
    _xml,
)


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
def berlin(monkeypatch):
    """The household lives in Berlin (the store keeps Berlin's wall-clock times)."""
    monkeypatch.setattr(ical_tz, "household_zone_name", lambda: "Europe/Berlin")


ICS = "text/calendar; charset=utf-8"


def _vevent(uid="PHONE-1", summary="Swim", start="DTSTART;TZID=Europe/Berlin:20261208T180000", extra=""):
    end = start.replace("DTSTART", "DTEND").replace("T180000", "T190000")
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nDTSTAMP:20261201T000000Z\r\n{start}\r\n{end}\r\nSUMMARY:{summary}\r\n{extra}"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def _put(phone, href, auth, text, **headers):
    return phone.put(href, content=text.encode(), headers={**auth, "Content-Type": ICS, **headers})


def _mine(phone, auth, name="My calendar"):
    _p, home, tree = _discover(phone, auth)
    return next(h for h in _hrefs(tree) if h != home and _prop(tree, h, "d:displayname").text == name), tree


def _week(client, h, start="2026-12-07", end="2026-12-13"):
    return client.get(f"/api/calendar/overview?start={start}&end={end}", headers=h).json()


SYNC = """<d:sync-collection xmlns:d="DAV:"><d:sync-token>{token}</d:sync-token><d:sync-level>1</d:sync-level>
  <d:prop><d:getetag/></d:prop></d:sync-collection>"""


def test_a_phone_makes_changes_and_deletes_an_event_and_it_comes_back(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    mine, tree = _mine(phone, auth)
    privs = [p[0].tag for p in _prop(tree, mine, "d:current-user-privilege-set")]
    assert "{DAV:}write" in privs and "{DAV:}bind" in privs and "{DAV:}unbind" in privs
    assert "PUT" in phone.options("/dav/").headers["allow"]
    token = _xml(_dav(phone, "REPORT", mine, auth, SYNC.format(token=""))).find("d:sync-token", DAV).text
    ctag = _prop(_xml(_dav(phone, "PROPFIND", mine, auth, PROPS)), mine, "cs:getctag").text
    href = f"{mine}PHONE-1.ics"

    r = _put(phone, href, auth, _vevent(), **{"If-None-Match": "*"})
    assert r.status_code == 201, r.text
    week = _week(client, sam_h)
    assert week["phones"] is True
    ev = next(e for e in week["events"] if e["id"] == "PHONE-1")
    assert (ev["title"], ev["date"], ev["time"], ev["end_time"]) == ("Swim", "2026-12-08", "17:00", "18:00")  # in UTC
    assert ev["by"] and ev["notify_me"] is False
    got = phone.get(href, headers=auth)
    assert got.status_code == 200 and ical.parse(got.text).subs("VEVENT")[0].value("UID") == "PHONE-1"
    tag = got.headers["etag"]
    assert _put(phone, href, auth, _vevent(), **{"If-None-Match": "*"}).status_code == 412

    # the journal moved: the phone's next sync names the new event, the calendar's ctag changed
    tree = _xml(_dav(phone, "REPORT", mine, auth, SYNC.format(token=token)))
    assert _hrefs(tree) == [href]
    token = tree.find("d:sync-token", DAV).text
    assert _prop(_xml(_dav(phone, "PROPFIND", mine, auth, PROPS)), mine, "cs:getctag").text != ctag

    # a change with the ETag it read; a stale ETag is refused
    assert _put(phone, href, auth, _vevent(summary="Swim, later"), **{"If-Match": '"stale"'}).status_code == 412
    assert _put(phone, href, auth, _vevent(summary="Swim, later"), **{"If-Match": tag}).status_code == 204
    assert next(e for e in _week(client, sam_h)["events"] if e["id"] == "PHONE-1")["title"] == "Swim, later"
    # Kiboto changes it in between: the phone's ETag is stale now
    tag = phone.get(href, headers=auth).headers["etag"]
    r = client.patch("/api/calendar/events/PHONE-1", json={"title": "Swim (Kiboto)"}, headers=sam_h)
    assert r.status_code == 200, r.text
    assert _put(phone, href, auth, _vevent(summary="Lost"), **{"If-Match": tag}).status_code == 412
    assert _dav(phone, "DELETE", href, auth, **{"If-Match": tag}).status_code == 412
    assert _hrefs(_xml(_dav(phone, "REPORT", mine, auth, SYNC.format(token=token)))) == [href]

    # deleted: gone for the phone, kept in Recently deleted, and put back
    tag = phone.get(href, headers=auth).headers["etag"]
    assert _dav(phone, "DELETE", href, auth, **{"If-Match": tag}).status_code == 204
    assert phone.get(href, headers=auth).status_code == 404
    tree = _xml(_dav(phone, "REPORT", mine, auth, SYNC.format(token=token)))
    assert [s.text for s in tree.findall("d:response/d:status", DAV)] == ["HTTP/1.1 404 Not Found"]
    assert _dav(phone, "DELETE", href, auth).status_code == 404
    deleted = client.get("/api/calendar/deleted", headers=sam_h).json()["items"]
    assert [(d["id"], d["title"]) for d in deleted] == [("PHONE-1", "Swim (Kiboto)")]
    assert client.post("/api/calendar/deleted/PHONE-1/restore", headers=sam_h).status_code == 200
    assert phone.get(href, headers=auth).status_code == 200
    log = cs.load()["sync"]["log"]
    assert [went for _seq, _cal, item, went in log if item == "PHONE-1"] == [0, 0, 0, 1, 0]


def test_a_task_from_a_phone_is_ticked_done_there(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    mine, _tree = _mine(phone, auth)
    todo = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTODO\r\nUID:T-1\r\nSUMMARY:Buy milk\r\nDUE;VALUE=DATE:20261209\r\n"
        "DESCRIPTION:Oat\\, two\r\nSTATUS:NEEDS-ACTION\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
    )
    assert _put(phone, f"{mine}T-1.ics", auth, todo).status_code == 201
    task = next(t for t in _week(client, sam_h)["tasks"] if t["id"] == "T-1")
    assert (task["title"], task["due"], task["notes"], task["done"]) == ("Buy milk", "2026-12-09", "Oat, two", False)
    done = todo.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED")
    assert _put(phone, f"{mine}T-1.ics", auth, done).status_code == 204
    task = next(t for t in _week(client, sam_h)["tasks"] if t["id"] == "T-1")
    assert task["done"] is True and task["done_at"] > 0
    assert _dav(phone, "DELETE", f"{mine}T-1.ics", auth).status_code == 204
    assert [d["kind"] for d in client.get("/api/calendar/deleted", headers=sam_h).json()["items"]] == ["task"]


def test_a_kid_writes_their_own_calendar_and_only_looks_at_family_and_shared(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    sams = _event(client, sam_h, title="Sam's own")
    kid, kid_h = _person(client, "kid")
    shared = client.post(
        "/api/calendar/shared", json={"name": "Football", "members": [kid["id"], sam["id"]]}, headers=auth_headers
    )
    assert shared.status_code == 200, shared.text
    auth = _basic(kid["username"], _password(client, kid_h))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    by_name = {_prop(tree, h, "d:displayname").text: h for h in _hrefs(tree) if h != home}
    assert sorted(by_name) == ["Family", "Football", "My calendar"]
    for name, href in by_name.items():
        privs = [p[0].tag for p in _prop(tree, href, "d:current-user-privilege-set")]
        assert ("{DAV:}write" in privs) is (name == "My calendar"), name
    assert _put(phone, f"{by_name['My calendar']}K-1.ics", auth, _vevent("K-1")).status_code == 201
    for name in ("Family", "Football"):
        r = _put(phone, f"{by_name[name]}K-2.ics", auth, _vevent("K-2"))
        assert r.status_code == 403 and b"need-privileges" in r.content, name
    family_ev = _event(client, sam_h, calendar=by_name["Family"].split("/")[-2], title="Pizza")
    r = _dav(phone, "DELETE", f"{by_name['Family']}{family_ev['id']}.ics", auth)
    assert r.status_code == 403 and b"need-privileges" in r.content
    # Sam's own calendar: not there for the kid, whatever the path
    sam_cal = sams["calendar"]
    assert _put(phone, f"/dav/calendars/{kid['id']}/{sam_cal}/X-1.ics", auth, _vevent("X-1")).status_code == 404
    assert _put(phone, f"/dav/calendars/{sam['id']}/{sam_cal}/X-1.ics", auth, _vevent("X-1")).status_code == 404
    assert _dav(phone, "DELETE", f"/dav/calendars/{kid['id']}/{sam_cal}/{sams['id']}.ics", auth).status_code == 404
    # a name already used by Sam's own event is not the kid's to take
    r = _put(phone, f"{by_name['My calendar']}{sams['id']}.ics", auth, _vevent(f"{sams['id']}@kiboto.local"))
    assert r.status_code == 403 and b"no-uid-conflict" in r.content
    # an adult member writes the shared calendar
    sam_auth = _basic(sam["username"], _password(client, sam_h))
    football = _mine(phone, sam_auth, "Football")[0]
    assert _put(phone, f"{football}S-1.ics", sam_auth, _vevent("S-1")).status_code == 201


def test_a_weekly_event_with_a_moved_and_a_skipped_date_goes_to_the_phone_and_back_unchanged(
    client, auth_headers, berlin
):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    weekly = {"freq": "weekly", "days": ["MO", "WE"], "until": "2027-03-31"}
    ev = _event(client, sam_h, title="Swim; then, tea", repeat=weekly, reminders=[30, "1d@09:00"], location="Pool")
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-09",
        json={"title": "Moved", "time": "17:00"},
        headers=sam_h,
    )
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-14", headers=sam_h).status_code == 200
    before = next(e for e in cs.load()["events"] if e["id"] == ev["id"])
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    mine, _tree = _mine(phone, auth)
    href = f"{mine}{ev['id']}.ics"
    got = phone.get(href, headers=auth)
    r = _put(phone, href, auth, got.text, **{"If-Match": got.headers["etag"]})
    assert r.status_code == 204 and r.headers["etag"] == got.headers["etag"]
    assert next(e for e in cs.load()["events"] if e["id"] == ev["id"]) == before
    assert phone.get(href, headers=auth).text == got.text
    # the phone moves the series an hour later: the dates taken out and the moved one stay as they were
    later = got.text.replace("T180000", "T190000").replace("T193000", "T203000")
    assert _put(phone, href, auth, later, **{"If-Match": got.headers["etag"]}).status_code == 204
    now = next(e for e in cs.load()["events"] if e["id"] == ev["id"])
    assert (now["time"], now["end_time"], now["exdates"], now["rrule"]) == (
        "19:00",
        "20:30",
        ["2026-12-14"],
        before["rrule"],
    )
    assert now["reminders"] == [30, "1d@09:00"]
    days = {e["occ"]: e for e in _week(client, sam_h, "2026-12-07", "2026-12-20")["events"] if e["id"] == ev["id"]}
    assert sorted(days) == ["2026-12-07", "2026-12-09", "2026-12-16"]
    assert days["2026-12-09"]["title"] == "Moved" and days["2026-12-16"]["time"] == "19:00"


def test_what_kiboto_cannot_keep_is_refused(client, auth_headers, monkeypatch):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    mine, _tree = _mine(phone, auth)
    journal = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VJOURNAL\r\nUID:J\r\nEND:VJOURNAL\r\nEND:VCALENDAR\r\n"
    two = (
        _vevent("A").replace("END:VCALENDAR\r\n", "") + _vevent("B").split("VERSION:2.0\r\nPRODID:-//Phone//EN\r\n")[1]
    )
    mixed = two.replace("BEGIN:VEVENT\r\nUID:B", "BEGIN:VTODO\r\nUID:A").replace(
        "END:VEVENT\r\nEND:VCALENDAR", "END:VTODO\r\nEND:VCALENDAR"
    )
    cases = {
        "valid-calendar-data": ["not a calendar", "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nEND:VCALENDAR\r\n"],
        "supported-calendar-component": [journal],
        "valid-calendar-object-resource": [
            two,
            mixed,
            _vevent(extra="RDATE:20261210T180000Z\r\n"),
            _vevent(extra="RRULE:FREQ=HOURLY\r\n"),
            _vevent(start="DTEND:20261208T180000Z"),
        ],
    }
    for name, bodies in cases.items():
        for body in bodies:
            r = _put(phone, f"{mine}N-1.ics", auth, body)
            assert r.status_code == 403 and name.encode() in r.content, (name, body, r.text)
    monkeypatch.setattr(ical_store_in, "MAX_ATTACH", 10)
    r = _put(phone, f"{mine}N-1.ics", auth, _vevent(extra="ATTACH;ENCODING=BASE64;VALUE=BINARY:" + "QUFB" * 8 + "\r\n"))
    assert r.status_code == 403 and b"max-resource-size" in r.content
    r = _put(phone, f"{mine}N-1.ics", auth, "x" * (1024 * 1024 + 1))
    assert r.status_code == 413 and b"max-resource-size" in r.content
    r = phone.put(f"{mine}N-1.ics", content=_vevent().encode(), headers={**auth, "Content-Type": "application/json"})
    assert r.status_code == 415 and b"supported-calendar-data" in r.content
    assert _put(phone, f"{mine}.hidden.ics", auth, _vevent()).status_code == 403
    assert _put(phone, mine, auth, _vevent()).status_code == 405
    assert _put(phone, f"{mine}A.ics", auth, _vevent("SAME")).status_code == 201
    r = _put(phone, f"{mine}B.ics", auth, _vevent("SAME"))
    assert r.status_code == 403 and b"no-uid-conflict" in r.content and f"{mine}A.ics".encode() in r.content
    r = _put(phone, f"{mine}A.ics", auth, _vevent("OTHER"))
    assert r.status_code == 403 and b"no-uid-conflict" in r.content
    for method in ("PROPPATCH", "MKCALENDAR", "MOVE", "COPY"):
        r = _dav(phone, method, f"{mine}A.ics", auth, "BEGIN:VCALENDAR")
        assert r.status_code == 403 and b"need-privileges" in r.content, method
    assert [e["id"] for e in _week(client, sam_h)["events"]] == ["A"]


def test_a_phone_moves_an_event_to_family_and_a_restored_one_gets_a_new_name(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    mine, _tree = _mine(phone, auth)
    family, _tree = _mine(phone, auth, "Family")
    assert _put(phone, f"{mine}M-1.ics", auth, _vevent("M-1")).status_code == 201
    assert _put(phone, f"{family}M-1.ics", auth, _vevent("M-1", "Swim together")).status_code == 204
    assert _dav(phone, "DELETE", f"{mine}M-1.ics", auth).status_code == 404  # it moved, nothing to delete
    ev = next(e for e in _week(client, sam_h)["events"] if e["id"] == "M-1")
    assert ev["calendar"] == family.split("/")[-2] and ev["title"] == "Swim together"
    # deleted, made again by the phone under the same name, then the deleted one put back beside it
    assert _dav(phone, "DELETE", f"{family}M-1.ics", auth).status_code == 204
    assert _put(phone, f"{family}M-1.ics", auth, _vevent("M-1", "Again")).status_code == 201
    assert client.post("/api/calendar/deleted/M-1/restore", headers=sam_h).status_code == 200
    titles = sorted((e["title"], e["id"] == "M-1") for e in _week(client, sam_h)["events"])
    assert titles == [("Again", True), ("Swim together", False)]
    assert len(_hrefs(_xml(_dav(phone, "PROPFIND", family, auth, PROPS, depth="1")))) == 3


# --- the reading on its own ------------------------------------------------------------------------


def _read(text, before=None):
    return ical_store_in.read_object(text.encode(), before)


def test_times_move_into_the_households_zone_and_weekdays_with_them(berlin):
    # a Monday 23:30 in New York is a Tuesday in Berlin: the weekly repeat moves to Tuesday
    ny = _vevent(
        start="DTSTART;TZID=America/New_York:20261207T233000",
        extra="RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20261222T043000Z\r\n",
    )
    ny = ny.replace("DTEND;TZID=America/New_York:20261207T233000", "DURATION:PT1H")
    got = _read(ny).fields
    assert (got["date"], got["time"], got["end_date"], got["end_time"]) == (
        "2026-12-08",
        "05:30",
        "2026-12-08",
        "06:30",
    )
    assert got["rrule"] == "FREQ=WEEKLY;BYDAY=TU;UNTIL=20261222"
    monthly = ny.replace("FREQ=WEEKLY;BYDAY=MO", "FREQ=MONTHLY;BYMONTHDAY=7")
    with pytest.raises(ical_store_in.NotKept):
        _read(monthly)
    # UTC and floating times; an UNTIL before the start's time ends the day before
    utc = _read(_vevent(start="DTSTART:20261208T180000Z", extra="RRULE:FREQ=DAILY;UNTIL=20261210T160000Z\r\n")).fields
    assert (utc["time"], utc["end_time"], utc["rrule"]) == ("19:00", "20:00", "FREQ=DAILY;UNTIL=20261209")
    floating = _read(_vevent(start="DTSTART:20261208T180000")).fields
    assert floating["time"] == "18:00"
    # all day: the end is the day after the last one; a missing or equal end is one day
    all_day = _read(
        _vevent(start="DTSTART;VALUE=DATE:20261224").replace("DTEND;VALUE=DATE:20261224", "DTEND;VALUE=DATE:20261227")
    ).fields
    assert (all_day["date"], all_day["time"], all_day["end_date"]) == ("2026-12-24", "", "2026-12-26")
    one = _read(_vevent(start="DTSTART;VALUE=DATE:20261224")).fields
    assert one["end_date"] == "2026-12-24"
    # a cancelled copy is a date taken out; a copy without changes keeps nothing of its own
    weekly = _vevent(extra="RRULE:FREQ=WEEKLY\r\nEXDATE;TZID=Europe/Berlin:20261215T180000\r\n")
    copy = (
        "BEGIN:VEVENT\r\nUID:PHONE-1\r\nRECURRENCE-ID;TZID=Europe/Berlin:20261222T180000\r\nSTATUS:CANCELLED\r\n"
        "DTSTART;TZID=Europe/Berlin:20261222T180000\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:PHONE-1\r\n"
        "RECURRENCE-ID;TZID=Europe/Berlin:20261229T180000\r\nDTSTART;TZID=Europe/Berlin:20261229T180000\r\n"
        "DTEND;TZID=Europe/Berlin:20261229T190000\r\nSUMMARY:Swim\r\nEND:VEVENT\r\n"
    )
    got = _read(weekly.replace("END:VCALENDAR", copy + "END:VCALENDAR")).fields
    assert got["exdates"] == ["2026-12-15", "2026-12-22"] and got["overrides"] == {"2026-12-29": {}}


def test_alerts_become_reminders():
    def alarms(*triggers, start="DTSTART:20261208T180000"):
        extra = "".join(
            f"BEGIN:VALARM\r\nACTION:{'NONE' if t == 'none' else 'DISPLAY'}\r\nTRIGGER{t if t != 'none' else ':-PT5M'}\r\nEND:VALARM\r\n"
            for t in triggers
        )
        return _read(_vevent(start=start, extra=extra)).fields["reminders"]

    assert alarms(":-PT30M", ":-P1D", ":-PT25H", ":-PT15H") == [30, "1d@17:00", 1440]
    assert alarms(":-PT7M", ";RELATED=END:-PT1H", ":PT5M", ";VALUE=DATE-TIME:20261208T170000Z", "none") == [0, 10]
    assert alarms(":-P30D") == [10080]
    # all day: counted from 09:00 of the day; 09:00 the day before is a day before
    assert alarms(":PT9H", ":-PT15H", ":-PT20H", start="DTSTART;VALUE=DATE:20261208") == [0, 1440, "1d@04:00"]
    # what the item had stays said its way
    before = {"reminders": ["1d@18:00"]}
    got = ical_store_in.read_object(
        _vevent(start="DTSTART:20261208T180000", extra="BEGIN:VALARM\r\nTRIGGER:-P1D\r\nEND:VALARM\r\n").encode(),
        before,
    )
    assert got.fields["reminders"] == ["1d@18:00"]


def test_tasks_and_names():
    task = "BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nUID:T\r\nSUMMARY:Bins\r\nDUE:20261208T230000Z\r\nCOMPLETED:20261208T100000Z\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
    got = _read(task)
    assert got.kind == "task" and got.fields["done"] is True and got.fields["due"] == "2026-12-08"
    assert _read(task, {"done": True, "done_at": 5.0}).fields["done_at"] == 5.0
    with pytest.raises(ical_store_in.NotKept):
        _read(task.replace("SUMMARY:Bins", "RRULE:FREQ=DAILY"))
    with pytest.raises(ical_store_in.NotKept):
        _read(task.replace("END:VTODO", "END:VTODO\r\nBEGIN:VTODO\r\nUID:T\r\nEND:VTODO"))
    with pytest.raises(ical_store_in.NotKept):
        _read(_vevent(start="DTSTART:20269999T180000"))
    assert caldav_write.NAME_RE.match("3F2504E0-4F89-11D3-9A0C-0305E82C3301")
    assert not caldav_write.NAME_RE.match("../x") and not caldav_write.NAME_RE.match("a|b")
    assert caldav_write.uid_of({"id": "abc"}) == "abc@kiboto.local"
    assert ical_items.object_text({"id": "x", "uid": "phone-uid", "title": "T"}, "task").count("UID:phone-uid") == 1
    assert caldav_view.KINDS == {"event": "events", "task": "tasks"}
