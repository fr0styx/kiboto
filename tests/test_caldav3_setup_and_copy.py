"""ADR 0026 step 5: the iPhone set-up file for Kiboto's own calendars (no password in it, HTTPS only,
from home or Tailscale only, while phones may sync) and the one copy of the office suite's family
calendar into Family (administrators, from their own link to it, safe to run twice)."""

import plistlib
import secrets

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import calendar_office_copy, calendar_profile, family_dav, firewall, ical
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who
from backend.users_db import create_user

HOME = "192.0.2.20"
PROFILE = "/api/calendar/phones/profile"
LINK = "webcal://192.0.2.5:8093/remote.php/dav/public-calendars/AbCdEf12GhIj?export"
READ_FROM = "http://192.0.2.5:8093/remote.php/dav/public-calendars/AbCdEf12GhIj?export"


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    rate_limit.reset()
    yield
    rate_limit.reset()


def _client(address=HOME, scheme="https"):
    import app as app_module

    return TestClient(app_module.app, base_url=f"{scheme}://nas.example.test", client=(address, 50000))


def _person(client, role="share_user"):
    name = f"c3{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _switch(client, admin, on=True):
    assert client.patch("/api/calendar/phones/household", json={"on": on}, headers=admin).status_code == 200


# --- the iPhone set-up file -------------------------------------------------------------------------


def test_the_set_up_file_holds_the_address_and_user_name_never_a_password():
    data = plistlib.loads(calendar_profile.ios_profile("nas.example.test", 8443, "sam", "u1"))
    assert data["PayloadType"] == "Configuration" and len(data["PayloadContent"]) == 1
    acc = data["PayloadContent"][0]
    assert acc["PayloadType"] == "com.apple.caldav.account"
    assert (acc["CalDAVHostName"], acc["CalDAVPort"], acc["CalDAVUseSSL"]) == ("nas.example.test", 8443, True)
    assert (acc["CalDAVUsername"], acc["CalDAVPrincipalURL"]) == ("sam", "/dav/")
    assert "Password" not in plistlib.dumps(data).decode()
    # the same file each time, so installing it again replaces the account; one per person
    assert calendar_profile.ios_profile("h", None, "sam", "u1") == calendar_profile.ios_profile("h", None, "sam", "u1")
    assert (
        plistlib.loads(calendar_profile.ios_profile("h", None, "sam", "u1"))["PayloadContent"][0]["CalDAVPort"] == 443
    )
    other = plistlib.loads(calendar_profile.ios_profile("h", None, "alex", "u2"))
    assert other["PayloadUUID"] != plistlib.loads(calendar_profile.ios_profile("h", None, "sam", "u1"))["PayloadUUID"]


def test_only_a_name_or_an_address_goes_in_the_file():
    assert calendar_profile.valid_address("nas.example.test") == "nas.example.test"
    assert calendar_profile.valid_address("192.0.2.20") == "192.0.2.20"
    assert calendar_profile.valid_address("[fd7a:115c:a1e0::1]") == "fd7a:115c:a1e0::1"
    for bad in ("", None, "a b", "x" * 300, "-bad.example", "nas.example.test/x", "<x>"):
        assert calendar_profile.valid_address(bad) == "", bad


def test_the_set_up_file_comes_over_https_at_home_while_phones_sync(auth_headers):
    phone = _client()
    user, h = _person(phone)
    _switch(phone, auth_headers, False)
    r = phone.get(PROFILE, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_phones_off"
    _switch(phone, auth_headers)
    r = phone.get(PROFILE, headers=h)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-apple-aspen-config")
    assert "mobileconfig" in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    acc = plistlib.loads(r.content)["PayloadContent"][0]
    assert (acc["CalDAVHostName"], acc["CalDAVPort"], acc["CalDAVUseSSL"]) == ("nas.example.test", 443, True)
    assert acc["CalDAVUsername"] == user["username"]


def test_no_set_up_file_over_plain_http_from_outside_or_for_guests(auth_headers):
    _switch(_client(), auth_headers)
    plain = _client(scheme="http")
    _user, h = _person(plain)
    r = plain.get(PROFILE, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_profile_where"
    away = _client("198.51.100.7")
    assert away.get(PROFILE, headers=h).json()["error"] == "calendar_profile_where"
    _guest, g = _person(_client(), role="guest")
    assert _client().get(PROFILE, headers=g).status_code == 403


# --- the office suite's family calendar, copied once --------------------------------------------------


def _ics(tag):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Office//EN\r\n"
        "BEGIN:VTIMEZONE\r\nTZID:UTC\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\nTZOFFSETFROM:+0000\r\n"
        "TZOFFSETTO:+0000\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
        f"BEGIN:VEVENT\r\nUID:swim-{tag}\r\nSUMMARY:Swimming\r\nDTSTART:20261110T170000\r\n"
        "DTEND:20261110T180000\r\nRRULE:FREQ=WEEKLY;COUNT=5\r\nEND:VEVENT\r\n"
        f"BEGIN:VEVENT\r\nUID:swim-{tag}\r\nRECURRENCE-ID:20261117T170000\r\nSUMMARY:Swimming (late)\r\n"
        "DTSTART:20261117T180000\r\nDTEND:20261117T190000\r\nEND:VEVENT\r\n"
        f"BEGIN:VTODO\r\nUID:bins-{tag}\r\nSUMMARY:Put the bins out\r\nDUE;VALUE=DATE:20261112\r\nEND:VTODO\r\n"
        f"BEGIN:VEVENT\r\nUID:extra-{tag}\r\nSUMMARY:Odd dates\r\nDTSTART;VALUE=DATE:20261201\r\n"
        "RDATE;VALUE=DATE:20261205\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:No UID\r\nDTSTART;VALUE=DATE:20261202\r\nEND:VEVENT\r\n"
        f"BEGIN:VJOURNAL\r\nUID:note-{tag}\r\nSUMMARY:A journal\r\nEND:VJOURNAL\r\n"
        "END:VCALENDAR\r\n"
    )


def _family_items(tag):
    store = cs.load()
    fam = cs.family_of(store)["id"]
    return [
        i
        for key in ("events", "tasks")
        for i in store.get(key, [])
        if i.get("calendar") == fam and tag in str(i.get("uid"))
    ]


def test_the_copy_brings_each_event_and_task_once():
    tag = secrets.token_hex(4)
    admin = Who("admin-c3", "admin", True)
    cal = ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True)
    first = calendar_office_copy.copy(cal, admin)
    assert (first.events, first.tasks, first.already, first.skipped) == (1, 1, 0, 2)  # RDATE and no UID
    items = {i["uid"]: i for i in _family_items(tag)}
    swim, bins = items[f"swim-{tag}"], items[f"bins-{tag}"]
    assert (swim["title"], swim["date"], swim["time"], swim["rrule"]) == (
        "Swimming",
        "2026-11-10",
        "17:00",
        "FREQ=WEEKLY;COUNT=5",
    )
    assert swim["overrides"]["2026-11-17"]["time"] == "18:00" and swim["by"] == "admin-c3"
    assert (bins["title"], bins["due"], bins["done"]) == ("Put the bins out", "2026-11-12", False)
    # again: nothing twice, and a change made in Kiboto since stays
    cs.transact(lambda s: next(i for i in s["events"] if i.get("uid") == f"swim-{tag}").update(title="Swim club"))
    again = calendar_office_copy.copy(cal, admin)
    assert (again.events, again.tasks, again.already) == (0, 0, 2)
    assert sorted(i["title"] for i in _family_items(tag)) == ["Put the bins out", "Swim club"]


def test_what_was_deleted_in_kiboto_does_not_come_back():
    tag = secrets.token_hex(4)
    admin = Who("admin-c3", "admin", True)
    cal = ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True)
    calendar_office_copy.copy(cal, admin)

    def drop(store):
        ev = next(i for i in store["events"] if i.get("uid") == f"swim-{tag}")
        cs.delete_event(store, ev, "all", "", admin.uid)

    cs.transact(drop)
    again = calendar_office_copy.copy(cal, admin)
    assert (again.events, again.already) == (0, 2)
    assert [i["title"] for i in _family_items(tag)] == ["Put the bins out"]


def test_a_kid_cannot_copy_into_family():
    cal = ical.parse(_ics(secrets.token_hex(4)), ical.FEED_LIMITS, lenient=True)
    with pytest.raises(cs.CalendarError):
        calendar_office_copy.copy(cal, Who("kid-c3", "kid", False))


def test_one_copy_brings_at_most_max_items(monkeypatch):
    monkeypatch.setattr(calendar_office_copy, "MAX_ITEMS", 1)
    tag = secrets.token_hex(4)
    got = calendar_office_copy.copy(
        ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True), Who("admin-c3", "admin", True)
    )
    assert (got.events + got.tasks, got.skipped) == (1, 3)  # one in; the other two and the one with no UID not
    assert len(_family_items(tag)) == 1


def test_groups_keep_each_uid_with_its_changed_dates():
    parts, bad = calendar_office_copy.groups(ical.parse(_ics("g"), ical.FEED_LIMITS, lenient=True))
    assert bad == 1
    assert [[c.name for c in p.children] for p in parts] == [
        ["VTIMEZONE", "VEVENT", "VEVENT"],
        ["VTIMEZONE", "VTODO"],
        ["VTIMEZONE", "VEVENT"],
    ]


@pytest.fixture
def office(monkeypatch):
    found = {"name": "office-suite", "running": True, "port": 8093}
    monkeypatch.setattr(family_dav, "office_container", lambda: found)
    monkeypatch.setattr(family_dav, "own_ips", lambda: {"192.0.2.5"})  # the link names this NAS (A11-SEC-7)
    return found


@pytest.fixture
def fetched(monkeypatch):
    calls, answer = [], {"status": 200, "body": _ics(secrets.token_hex(4)).encode()}

    def fake(url, context="public", **_kw):
        calls.append((url, context))
        return answer["status"], {"content-type": "text/calendar; charset=utf-8"}, answer["body"]

    monkeypatch.setattr("backend.services.safe_fetch.safe_fetch", fake)
    return calls, answer


def test_an_administrator_copies_from_their_own_link_to_the_office_suite(client, auth_headers, office, fetched):
    calls, answer = fetched
    feed = client.post("/api/calendar/feeds", json={"name": "Family", "url": LINK}, headers=auth_headers).json()["feed"]
    r = client.post("/api/calendar/office-copy", json={"feed_id": feed["id"]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    got = r.json()
    assert calls[-1] == (READ_FROM, "lan")
    assert (got["events"], got["tasks"], got["already"], got["skipped"]) == (1, 1, 0, 2)
    again = client.post("/api/calendar/office-copy", json={"feed_id": feed["id"]}, headers=auth_headers).json()
    assert (again["events"], again["tasks"], again["already"]) == (0, 0, 2)
    # the office suite does not answer: nothing copied, said so
    answer["status"] = 503
    r = client.post("/api/calendar/office-copy", json={"feed_id": feed["id"]}, headers=auth_headers)
    assert r.status_code == 502 and r.json()["error"] == "calendar_office_unread"


def test_the_copy_is_refused_for_other_links_and_people(client, auth_headers, office, fetched, monkeypatch):
    calls, _answer = fetched
    r = client.post("/api/calendar/office-copy", json={"feed_id": "nope"}, headers=auth_headers)
    assert r.status_code == 404
    feed = client.post("/api/calendar/feeds", json={"name": "Family", "url": LINK}, headers=auth_headers).json()["feed"]
    _user, h = _person(client)
    r = client.post("/api/calendar/office-copy", json={"feed_id": feed["id"]}, headers=h)
    assert r.status_code == 403
    # the office suite moved to another port: the link is no longer its family calendar
    office["port"] = 9999
    before = len(calls)
    r = client.post("/api/calendar/office-copy", json={"feed_id": feed["id"]}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "calendar_not_office"
    assert len(calls) == before
