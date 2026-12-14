"""Phones read the calendars at /dav/ (ADR 0026, step 2): a fake phone session (PROPFIND -> REPORT ->
GET) for an adult, a kid (Family to look at only), a guest (nothing) and an administrator (nobody
else's own calendars); wrong and removed phone passwords; the household switch off (404); an address
outside home and Tailscale (403); writes refused; the limits on what a request may be."""

import base64
import logging
import secrets

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import caldav_view, firewall, ical, ssrf_guard
from backend.services import calendar_store as cs
from backend.users_db import create_user
from backend.users_db import update_user_profile as update_user

HOME = "192.0.2.20"
DAV = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/"}


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    rate_limit.reset()
    yield
    rate_limit.reset()


def _phone_client(address=HOME, scheme="https"):
    import app as app_module

    return TestClient(app_module.app, base_url=f"{scheme}://testserver", client=(address, 50000))


def _person(client, role="share_user"):
    name = f"dav{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _phones_on(client, admin, on=True):
    assert client.patch("/api/calendar/phones/household", json={"on": on}, headers=admin).status_code == 200


def _password(client, h):
    r = client.post("/api/calendar/phones", json={"name": "Phone"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["password"]


def _basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def _dav(phone, method, path, auth, body="", depth="0", **headers):
    hdrs = {**auth, "Depth": depth, "Content-Type": "application/xml; charset=utf-8", **headers}
    return phone.request(method, path, content=body.encode() if body else None, headers=hdrs)


def _xml(r):
    import xml.etree.ElementTree as ET

    assert r.status_code == 207, (r.status_code, r.text)
    return ET.fromstring(r.content)  # our own answer, not a request: the stdlib reads it in tests


def _hrefs(tree):
    return [e.text for e in tree.findall("d:response/d:href", DAV)]


def _prop(tree, href, name):
    for resp in tree.findall("d:response", DAV):
        if resp.find("d:href", DAV).text == href:
            for stat in resp.findall("d:propstat", DAV):
                if "200" in stat.find("d:status", DAV).text:
                    found = stat.find(f"d:prop/{name}", DAV)
                    if found is not None:
                        return found
    return None


PROPS = """<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"
 xmlns:cs="http://calendarserver.org/ns/" xmlns:ic="http://apple.com/ns/ical/"><d:prop>
 <d:resourcetype/><d:displayname/><cs:getctag/><d:sync-token/><ic:calendar-color/><d:getetag/>
 <c:supported-calendar-component-set/><d:current-user-privilege-set/><d:quota-available-bytes/>
 </d:prop></d:propfind>"""


def _event(client, h, **kw):
    body = {"title": "Football training", "date": "2026-12-07", "time": "18:00", "end_time": "19:30", **kw}
    r = client.post("/api/calendar/events", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["event"]


def _discover(phone, auth):
    """What a phone does first: who am I, where is my calendar home, which calendars are in it."""
    tree = _xml(
        _dav(
            phone,
            "PROPFIND",
            "/dav/",
            auth,
            "<d:propfind xmlns:d='DAV:'><d:prop><d:current-user-principal/></d:prop></d:propfind>",
        )
    )
    principal = _prop(tree, "/dav/", "d:current-user-principal").find("d:href", DAV).text
    tree = _xml(
        _dav(
            phone,
            "PROPFIND",
            principal,
            auth,
            "<d:propfind xmlns:d='DAV:' xmlns:c='urn:ietf:params:xml:ns:caldav'><d:prop><c:calendar-home-set/></d:prop></d:propfind>",
        )
    )
    home = _prop(tree, principal, "c:calendar-home-set").find("d:href", DAV).text
    tree = _xml(_dav(phone, "PROPFIND", home, auth, PROPS, depth="1"))
    return principal, home, tree


def test_an_adult_phone_reads_its_calendars_events_and_tasks(client, auth_headers, caplog):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    _alex, alex_h = _person(client)
    weekly = {"freq": "weekly", "days": ["MO", "WE"], "until": "2027-03-31"}
    ev = _event(client, sam_h, title="Dentist; then, swim", repeat=weekly, reminders=[30], location="Sports hall")
    # one date changed on its own, one taken out
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-09",
        json={"title": "Moved swim", "time": "17:00"},
        headers=sam_h,
    )
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-14", headers=sam_h).status_code == 200
    task = client.post("/api/calendar/tasks", json={"title": "Buy milk", "due": "2026-12-08"}, headers=sam_h).json()[
        "task"
    ]
    family = next(
        c
        for c in client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=alex_h).json()[
            "calendars"
        ]
        if c.get("family")
    )
    _event(client, alex_h, calendar=family["id"], title="Pizza night", date="2026-12-11")
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    caplog.set_level(logging.DEBUG)

    principal, home, tree = _discover(phone, auth)
    assert principal == f"/dav/principals/{sam['id']}/" and home == f"/dav/calendars/{sam['id']}/"
    cals = [h for h in _hrefs(tree) if h != home]
    assert len(cals) == 2  # My calendar and Family, nobody else's
    mine = next(h for h in cals if _prop(tree, h, "d:displayname").text == "My calendar")
    fam = next(h for h in cals if _prop(tree, h, "d:displayname").text == "Family")
    assert _prop(tree, mine, "d:resourcetype").find("c:calendar", DAV) is not None
    comps = [c.get("name") for c in _prop(tree, mine, "c:supported-calendar-component-set")]
    assert comps == ["VEVENT", "VTODO"]
    privs = [p[0].tag for p in _prop(tree, fam, "d:current-user-privilege-set")]
    assert "{DAV:}read" in privs and "{DAV:}write" in privs  # an adult changes Family (step 4)
    assert _prop(tree, mine, "cs:getctag").text and _prop(tree, mine, "d:sync-token").text.startswith(
        caldav_view.SYNC_NS
    )
    missing = [
        s
        for r in tree.findall("d:response", DAV)
        if r.find("d:href", DAV).text == mine
        for s in r.findall("d:propstat", DAV)
        if "404" in s.find("d:status", DAV).text
    ]
    assert missing and missing[0].find("d:prop/d:quota-available-bytes", DAV) is not None

    # the week of 7 December: the repeat and its moved date, the task
    query = """<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/></d:prop>
      <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range start="20261207T000000Z" end="20261214T000000Z"/>
      </c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"""
    got = _hrefs(_xml(_dav(phone, "REPORT", mine, auth, query, depth="1")))
    assert got == [f"{mine}{ev['id']}.ics"]
    later = query.replace("20261207T000000Z", "20280101T000000Z").replace("20261214T000000Z", "20280201T000000Z")
    assert _hrefs(_xml(_dav(phone, "REPORT", mine, auth, later, depth="1"))) == []
    todo = query.replace('name="VEVENT"', 'name="VTODO"')
    assert _hrefs(_xml(_dav(phone, "REPORT", mine, auth, todo, depth="1"))) == [f"{mine}{task['id']}.ics"]

    multiget = f"""<c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/><c:calendar-data/></d:prop>
      <d:href>{mine}{ev["id"]}.ics</d:href><d:href>https://testserver{mine}{task["id"]}.ics</d:href><d:href>{mine}nothing.ics</d:href></c:calendar-multiget>"""
    tree = _xml(_dav(phone, "REPORT", mine, auth, multiget, depth="1"))
    text = _prop(tree, f"{mine}{ev['id']}.ics", "c:calendar-data").text
    cal = ical.parse(text)
    events = cal.subs("VEVENT")
    assert len(events) == 2 and events[0].text("SUMMARY") == "Dentist; then, swim"
    assert events[0].value("RRULE").startswith("FREQ=WEEKLY") and "BYDAY=MO,WE" in events[0].value("RRULE")
    assert events[0].get("EXDATE").value == "20261214T180000" and events[0].subs("VALARM")
    assert events[1].get("RECURRENCE-ID").value == "20261209T180000" and events[1].text("SUMMARY") == "Moved swim"
    assert events[1].get("DTSTART").value == "20261209T170000" and cal.subs("VTIMEZONE")
    assert cal.get("METHOD") is None
    assert _prop(tree, f"{mine}{task['id']}.ics", "d:getetag") is not None
    statuses = [s.text for s in tree.findall("d:response/d:status", DAV)]
    assert statuses == ["HTTP/1.1 404 Not Found"]

    r = phone.get(f"{mine}{task['id']}.ics", headers=auth)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    todo_obj = ical.parse(r.text).subs("VTODO")[0]
    assert todo_obj.text("SUMMARY") == "Buy milk" and todo_obj.value("DUE") == "20261208"
    assert phone.get(f"{mine}{task['id']}.ics", headers={**auth, "If-None-Match": r.headers["etag"]}).status_code == 304
    assert phone.head(f"{mine}{task['id']}.ics", headers=auth).headers["etag"] == r.headers["etag"]
    fam_items = _hrefs(_xml(_dav(phone, "PROPFIND", fam, auth, PROPS, depth="1")))
    assert len(fam_items) == 2  # the calendar and Pizza night
    # the text of events is never written to the log
    assert "Dentist" not in caplog.text and "Buy milk" not in caplog.text


def test_sync_collection_answers_what_changed_and_what_went(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    one = _event(client, sam_h, title="One")
    two = _event(client, sam_h, title="Two", date="2026-12-08")
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    mine = next(h for h in _hrefs(tree) if h != home and _prop(tree, h, "d:displayname").text == "My calendar")
    ctag = _prop(tree, mine, "cs:getctag").text
    sync = """<d:sync-collection xmlns:d="DAV:"><d:sync-token>{token}</d:sync-token><d:sync-level>1</d:sync-level>
      <d:prop><d:getetag/></d:prop></d:sync-collection>"""
    tree = _xml(_dav(phone, "REPORT", mine, auth, sync.format(token="")))
    assert sorted(_hrefs(tree)) == sorted([f"{mine}{one['id']}.ics", f"{mine}{two['id']}.ics"])
    token = tree.find("d:sync-token", DAV).text
    assert _hrefs(_xml(_dav(phone, "REPORT", mine, auth, sync.format(token=token)))) == []

    assert (
        client.patch(f"/api/calendar/events/{one['id']}", json={"title": "One, later"}, headers=sam_h).status_code
        == 200
    )
    assert client.delete(f"/api/calendar/events/{two['id']}", headers=sam_h).status_code == 200
    tree = _xml(_dav(phone, "REPORT", mine, auth, sync.format(token=token)))
    by_href = {r.find("d:href", DAV).text: r for r in tree.findall("d:response", DAV)}
    assert set(by_href) == {f"{mine}{one['id']}.ics", f"{mine}{two['id']}.ics"}
    assert by_href[f"{mine}{two['id']}.ics"].find("d:status", DAV).text == "HTTP/1.1 404 Not Found"
    assert tree.find("d:sync-token", DAV).text != token
    tree = _xml(_dav(phone, "PROPFIND", mine, auth, PROPS))
    assert _prop(tree, mine, "cs:getctag").text != ctag

    for stale in (caldav_view.SYNC_NS + "other-1", "urn:x", caldav_view.SYNC_NS + "new-99999"):
        r = _dav(phone, "REPORT", mine, auth, sync.format(token=stale))
        assert r.status_code == 403 and b"valid-sync-token" in r.content


def test_a_kid_reads_family_and_their_own_and_nobody_elses(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    _event(client, sam_h, title="Sam's own")
    kid, kid_h = _person(client, "kid")
    _event(client, kid_h, title="Swim")
    auth = _basic(kid["username"], _password(client, kid_h))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    names = sorted(_prop(tree, h, "d:displayname").text for h in _hrefs(tree) if h != home)
    assert names == ["Family", "My calendar"]
    for h in _hrefs(tree):
        if h != home:
            privs = [p[0].tag for p in _prop(tree, h, "d:current-user-privilege-set")]
            looks = ["{DAV:}read", "{DAV:}read-current-user-privilege-set"]
            mine = _prop(tree, h, "d:displayname").text == "My calendar"
            assert privs == looks + (
                ["{DAV:}write", "{DAV:}write-content", "{DAV:}bind", "{DAV:}unbind"] if mine else []
            )
    # Sam's principal and calendar home answer 404 to the kid's phone
    assert _dav(phone, "PROPFIND", f"/dav/principals/{sam['id']}/", auth, PROPS).status_code == 404
    assert _dav(phone, "PROPFIND", f"/dav/calendars/{sam['id']}/", auth, PROPS, depth="1").status_code == 404
    sams = cs.personal_of(cs.load(), sam["id"])["id"]
    assert _dav(phone, "PROPFIND", f"/dav/calendars/{kid['id']}/{sams}/", auth, PROPS).status_code == 404


def test_an_administrator_never_sees_anothers_own_calendar(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    _event(client, sam_h, title="Dentist")
    admin, admin_h = _person(client, "superadmin")
    auth = _basic(admin["username"], _password(client, admin_h))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    assert sorted(_prop(tree, h, "d:displayname").text for h in _hrefs(tree) if h != home) == ["Family", "My calendar"]
    sams = cs.personal_of(cs.load(), sam["id"])["id"]
    assert _dav(phone, "PROPFIND", f"/dav/calendars/{admin['id']}/{sams}/", auth, PROPS).status_code == 404


def test_a_guest_and_wrong_or_removed_passwords_get_nothing_and_never_lock_the_account(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    password = _password(client, sam_h)
    phone = _phone_client()
    r = _dav(phone, "PROPFIND", "/dav/", {}, PROPS)
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    assert _dav(phone, "PROPFIND", "/dav/", _basic(sam["username"], "GoodPass123!"), PROPS).status_code == 401
    assert _dav(phone, "PROPFIND", "/dav/", {"Authorization": "Basic !!"}, PROPS).status_code == 401
    for _ in range(9):  # with the account password above: ten wrong tries
        assert (
            _dav(phone, "PROPFIND", "/dav/", _basic(sam["username"], "aaaa-bbbb-cccc-dddd"), PROPS).status_code == 401
        )
    r = _dav(phone, "PROPFIND", "/dav/", _basic(sam["username"], "aaaa-bbbb-cccc-dddd"), PROPS)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # the address waits; the account does not: Sam still signs in, and from another address the phone works
    assert (
        client.post("/api/auth/login", json={"username": sam["username"], "password": "GoodPass123!"}).status_code
        == 200
    )
    other = _phone_client("192.0.2.21")
    assert _dav(other, "PROPFIND", "/dav/", _basic(sam["username"], password), PROPS).status_code == 207
    item = client.get("/api/calendar/phones", headers=sam_h).json()["passwords"][0]
    assert item["last_used_ip"] == "192.0.2.21" and item["last_used_at"]
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=sam_h).status_code == 200
    assert _dav(other, "PROPFIND", "/dav/", _basic(sam["username"], password), PROPS).status_code == 401
    guest, guest_h = _person(client)
    guest_pw = _password(client, guest_h)
    update_user(guest["id"], role_id="guest")
    assert _dav(other, "PROPFIND", "/dav/", _basic(guest["username"], guest_pw), PROPS).status_code == 401


def test_switch_off_answers_404_and_only_home_and_tailscale_over_https_are_answered(client, auth_headers, monkeypatch):
    monkeypatch.setattr(firewall, "came_by_mesh", lambda *_a, **_kw: True)  # came in through Tailscale (secfix1)
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    r = phone.get("/.well-known/caldav", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/dav/"
    assert _dav(_phone_client("100.101.102.103"), "PROPFIND", "/dav/", auth, PROPS).status_code == 207
    assert _dav(_phone_client("fd7a:115c:a1e0::5"), "PROPFIND", "/dav/", auth, PROPS).status_code == 207
    assert _dav(_phone_client("198.51.100.7"), "PROPFIND", "/dav/", auth, PROPS).status_code == 403
    assert _dav(_phone_client("not-an-address"), "PROPFIND", "/dav/", auth, PROPS).status_code == 403
    assert _dav(phone, "PROPFIND", "/dav/", auth, PROPS, **{"Tailscale-Funnel-Request": "?1"}).status_code == 403
    assert _dav(_phone_client(scheme="http"), "PROPFIND", "/dav/", auth, PROPS).status_code == 403
    _phones_on(client, auth_headers, False)
    assert _dav(phone, "PROPFIND", "/dav/", auth, PROPS).status_code == 404
    assert phone.get("/.well-known/caldav", follow_redirects=False).status_code == 404
    assert phone.options("/dav/").status_code == 404


def test_writes_are_refused_and_requests_are_limited(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, sam_h = _person(client)
    ev = _event(client, sam_h, title="Mine")
    auth = _basic(sam["username"], _password(client, sam_h))
    phone = _phone_client()
    r = phone.options("/dav/")
    assert r.status_code == 200 and "calendar-access" in r.headers["dav"] and "MKCALENDAR" not in r.headers["allow"]
    cal = f"/dav/calendars/{sam['id']}/{ev['calendar']}/"
    for method in ("PROPPATCH", "MKCALENDAR", "MOVE"):
        r = _dav(phone, method, f"{cal}{ev['id']}.ics", auth, "BEGIN:VCALENDAR")
        assert r.status_code == 403 and b"need-privileges" in r.content, method
    r = _dav(phone, "PUT", f"{cal}{ev['id']}.ics", auth, "BEGIN:VCALENDAR", **{"Content-Type": "text/calendar"})
    assert r.status_code == 403 and b"valid-calendar-data" in r.content
    assert phone.get(cal, headers=auth).status_code == 405
    assert _dav(phone, "PROPFIND", cal, auth, PROPS, depth="infinity").status_code == 403
    assert _dav(phone, "PROPFIND", cal, auth, "x" * (1024 * 1024 + 1)).status_code == 413
    bomb = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]><d:propfind xmlns:d="DAV:"><d:prop>&a;</d:prop></d:propfind>'
    assert _dav(phone, "PROPFIND", cal, auth, bomb).status_code == 400
    assert _dav(phone, "PROPFIND", cal, auth, "<not xml").status_code == 400
    many = "".join(f"<d:href>{cal}{n}.ics</d:href>" for n in range(501))
    body = f'<c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/></d:prop>{many}</c:calendar-multiget>'
    assert _dav(phone, "REPORT", cal, auth, body).status_code == 403
    other = '<d:expand-property xmlns:d="DAV:"/>'
    r = _dav(phone, "REPORT", cal, auth, other)
    assert r.status_code == 403 and b"supported-report" in r.content
    assert _dav(phone, "REPORT", cal, auth, "").status_code == 400
    assert _dav(phone, "PROPFIND", f"/dav/elsewhere/{sam['id']}/", auth, PROPS).status_code == 404
    assert phone.get(f"{cal}nothing.ics", headers=auth).status_code == 404
    # allprop and propname
    tree = _xml(_dav(phone, "PROPFIND", cal, auth, "<d:propfind xmlns:d='DAV:'><d:propname/></d:propfind>"))
    assert _prop(tree, cal, "d:displayname") is not None and _prop(tree, cal, "d:displayname").text is None
    tree = _xml(_dav(phone, "PROPFIND", cal, auth, ""))
    assert _prop(tree, cal, "cs:getctag").text


# --- the parts on their own ------------------------------------------------------------------------


def test_xml_refuses_document_types_and_is_limited(monkeypatch):
    from backend.services import caldav_xml as X

    assert X.parse(b"  ") is None
    root = X.parse(b'<d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><x:y xmlns:x="urn:x"/></d:prop></d:propfind>')
    assert (root.ns, root.name) == ("DAV:", "propfind")
    assert [(c.ns, c.name) for c in root.find("DAV:", "prop").children] == [("DAV:", "getetag"), ("urn:x", "y")]
    assert len(root.walk("DAV:", "getetag")) == 1
    for bad in (
        b'<!DOCTYPE a SYSTEM "file:///etc/passwd"><a/>',
        b"<a><b></a>",
        b'<!DOCTYPE a [<!ENTITY e "x">]><a>&e;</a>',
    ):
        with pytest.raises(X.XmlError):
            X.parse(bad)
    monkeypatch.setattr(X, "MAX_DEPTH", 3)
    with pytest.raises(X.XmlError):
        X.parse(b"<a><b><c><d/></c></b></a>")
    monkeypatch.setattr(X, "MAX_ELEMENTS", 3)
    with pytest.raises(X.XmlError):
        X.parse(b"<a><b/><b/><b/></a>")
    monkeypatch.setattr(X, "MAX_TEXT", 4)
    with pytest.raises(X.XmlError):
        X.parse(b"<a>hello</a>")
    assert X.prop("urn:x", "y") == '<x:y xmlns:x="urn:x"/>' and X.prop("", "y", "1") == "<y>1</y>"
    assert X.text("<&>") == "&lt;&amp;&gt;"


def test_the_journal_forgets_old_changes_and_old_tokens_then_read_all_again(monkeypatch):
    monkeypatch.setattr(cs, "SYNC_KEEP", 3)
    store = {"calendars": [{"id": "c1"}], "events": []}
    token0 = caldav_view.sync_token(store)
    for n in range(3):
        before = cs.marks(store)
        store["events"].append({"id": f"e{n}", "calendar": "c1", "date": "2026-12-07"})
        assert cs.journal(store, before) == 1
    before = cs.marks(store)
    assert cs.journal(store, before) == 0  # nothing changed: no new number
    token3 = caldav_view.sync_token(store)
    assert caldav_view.changes(store, "c1", token3) == ([], [])
    before = cs.marks(store)
    store["events"][0]["calendar"] = "c2"  # moved to another calendar: gone here, new there
    cs.journal(store, before)
    assert caldav_view.changes(store, "c1", token3) == ([], ["e0"])
    assert caldav_view.changes(store, "c2", token3) == (["e0"], [])
    assert store["sync"]["floor"] >= 1 and len(store["sync"]["log"]) == 3
    assert caldav_view.changes(store, "c1", token0) is None  # from before the store had a journal
    assert caldav_view.changes(store, "c1", caldav_view.SYNC_NS + store["sync"]["epoch"] + "-0") is None
    assert caldav_view.changes(store, "c1", caldav_view.SYNC_NS + store["sync"]["epoch"] + "-x") is None
    assert caldav_view.ctag(store, "c2").endswith("-4") and caldav_view.ctag(store, "c9").endswith("-0")


def test_time_ranges_and_colours():
    import datetime as dt

    d = dt.date
    task = {"due": "2026-12-08"}
    assert caldav_view.in_range({}, "task", d(2026, 12, 7), d(2026, 12, 8)) is True  # no due day
    assert caldav_view.in_range(task, "task", d(2026, 12, 7), d(2026, 12, 8)) is False
    assert caldav_view.in_range(task, "task", d(2026, 12, 8), None) is True
    ev = {"date": "2026-12-07", "time": "", "end_date": "2026-12-07"}
    assert caldav_view.in_range(ev, "event", None, None) is True
    assert caldav_view.in_range(ev, "event", d(2026, 12, 1), d(2026, 12, 8)) is True
    assert caldav_view.in_range(ev, "event", d(2000, 1, 1), d(2030, 1, 1)) is True  # very wide
    assert caldav_view.in_range(ev, "event", d(2026, 12, 8), d(2026, 12, 9)) is False
    assert caldav_view.in_range({"date": "bad"}, "event", d(2026, 12, 8), d(2026, 12, 9)) is False
    assert caldav_view.colour({"colour": "violet"}) == "#B49CF0FF"
    assert caldav_view.colour({"colour": "?"}) == "#33CDB8FF"


def test_an_all_day_event_and_a_done_task_as_a_phone_reads_them():
    from backend.services import ical_items

    text = ical_items.object_text(
        {"id": "e1", "title": "Holiday", "date": "2026-12-24", "end_date": "2026-12-26", "updated_at": 1797000000},
        "event",
        "UTC",
    )
    ev = ical.parse(text).subs("VEVENT")[0]
    assert ev.value("DTSTART") == "20261224" and ev.value("DTEND") == "20261227"
    assert ev.value("DTSTAMP") == "20261211T144000Z" and "VTIMEZONE" not in text
    task = ical.parse(ical_items.object_text({"id": "t1", "title": "Done", "done": True}, "task", "UTC")).subs("VTODO")[
        0
    ]
    assert task.value("STATUS") == "COMPLETED"
    with pytest.raises(ValueError):
        ical_items.object_text({"id": "x", "date": "no"}, "event", "UTC")


def test_straight_is_from_home_without_the_address():
    from backend.services import home_address

    assert home_address.straight("192.0.2.5", {}, "192.0.2.5") is True
    assert home_address.straight("192.0.2.5", {"CF-Ray": "1"}, "192.0.2.5") is False
    assert home_address.straight("192.0.2.5", {"X-Forwarded-For": "192.0.2.5"}, "192.0.2.9") is False
    assert home_address.from_home("192.0.2.5", {}, "192.0.2.5") is True


def test_a_timed_repeat_ends_in_utc_as_phones_ask():
    from backend.services import ical_items

    item = {"id": "e1", "title": "Swim", "date": "2026-12-07", "time": "18:00", "end_time": "19:00"}
    item["rrule"] = "FREQ=WEEKLY;BYDAY=MO;UNTIL=20270329"
    text = ical_items.object_text(item, "event", "America/New_York")
    assert "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20270330T035959Z" in text
    item.update(time="", end_time="")  # an all-day repeat keeps its date
    assert "UNTIL=20270329\r\n" in ical_items.object_text(item, "event", "America/New_York")
