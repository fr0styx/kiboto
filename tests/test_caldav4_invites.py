"""Invitations (ADR 0026, step 8): people at home invited from the Calendar window and from phones see
the event at once and answer; the organizer sees each answer; a no takes it out of their view; kids
are invited and answer but never invite (window and CalDAV); people outside are invited by e-mail
(iMIP), only by an adult organizer, only while outgoing mail is set up and they have an e-mail of
their own, at most 50 an event; a change sends them an update, a cancel or their removal a CANCEL.
No real e-mail is ever sent: the mail server is a fake that keeps the messages."""

import email
import email.policy
import secrets

import pytest

from backend import rate_limit
from backend.services import (
    caldav_view,
    calendar_imip,
    calendar_invites,
    firewall,
    ical,
    ical_tz,
    my_news,
    notif_prefs,
    notifications,
    ssrf_guard,
    web_push,
)
from backend.services import calendar_store as cs
from backend.users_db import create_user
from backend.users_db import update_user_profile as update_user
from tests.test_caldav1_server import (
    DAV,
    PROPS,
    _basic,
    _dav,
    _discover,
    _hrefs,
    _password,
    _phone_client,
    _phones_on,
    _prop,
    _xml,
)

ICS = "text/calendar; charset=utf-8"
MAIL = {"smtp_host": "mail.example.org", "smtp_port": 587, "email_from": "kiboto@example.org"}


class FakeSMTP:
    """The household's mail server in tests: keeps what it was given, sends nothing."""

    def __init__(self, fail=()):
        self.sent = []
        self.fail = set(fail)

    def send_message(self, msg, *_a, **_kw):
        if msg["To"] in self.fail:
            raise OSError("refused")
        self.sent.append(msg)

    def quit(self, *_a, **_kw):
        return None


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda **_kw: [])
    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    monkeypatch.setattr(ical_tz, "household_zone_name", lambda **_kw: "Europe/Berlin")
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
def told(monkeypatch):
    """Who was told about an invitation (notifications.tell_about_me), by kind."""
    out = []
    monkeypatch.setattr(
        notifications, "tell_about_me", lambda username, kind, title, message, **kw: out.append((username, kind, title))
    )
    return out


@pytest.fixture
def mailer(monkeypatch):
    """Outgoing mail set up; sends run at once (not in the background) into a fake server."""
    server = FakeSMTP()
    monkeypatch.setattr(notifications, "load_notification_config", lambda **_kw: dict(MAIL))
    monkeypatch.setattr(calendar_imip, "_connect", lambda _cfg, **_kw: server)
    monkeypatch.setattr(calendar_imip, "RUN", lambda work, **_kw: work())
    return server


def _person(client, role="share_user", mail=""):
    name = f"inv{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    if mail:
        update_user(user["id"], email=mail)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _add(client, h, **kw):
    body = {"title": "Football training", "date": "2026-12-07", "time": "18:00", "end_time": "19:30", **kw}
    return client.post("/api/calendar/events", json=body, headers=h)


def _week(client, h):
    return client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h).json()["events"]


def _ics(msg):
    part = next(p for p in msg.walk() if p.get_content_type() == "text/calendar")
    return part, ical.parse(part.get_content())


# --- the Calendar window ----------------------------------------------------------------------------


def test_household_invite_answer_and_the_organizer_sees_it(client, told):
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    r = _add(client, sam_h, invitees=[alex["id"]])
    assert r.status_code == 200, r.text
    ev = r.json()["event"]
    assert told == [(alex["username"], calendar_invites.KIND, told[0][2])] and ev["organizer"] is True
    seen = _week(client, alex_h)
    assert [e["id"] for e in seen] == [ev["id"]] and seen[0]["invited"]["answer"] == ""
    assert seen[0]["organizer"] is False
    for answer in ("maybe", "yes"):
        r = client.post(f"/api/calendar/events/{ev['id']}/answer", json={"answer": answer}, headers=alex_h)
        assert r.status_code == 200
        full = client.get(f"/api/calendar/events/{ev['id']}", headers=sam_h).json()["event"]
        assert full["invitees"] == [{"user": alex["id"], "name": alex["username"], "answer": answer}] or (
            full["invitees"][0]["answer"] == answer
        )
    # No: it leaves their view, the organizer still sees the answer, and they may change their mind
    client.post(f"/api/calendar/events/{ev['id']}/answer", json={"answer": "no"}, headers=alex_h)
    assert _week(client, alex_h) == []
    assert _week(client, sam_h)[0]["invitees"][0]["answer"] == "no"
    assert client.get(f"/api/calendar/events/{ev['id']}", headers=alex_h).status_code == 200
    # inviting the same person again tells nobody twice
    told.clear()
    client.patch(f"/api/calendar/events/{ev['id']}", json={"title": "Football"}, headers=sam_h)
    assert told == []


def test_kids_are_invited_and_answer_but_never_invite(client, told, mailer):
    sam, sam_h = _person(client, mail="sam@example.org")
    kid, kid_h = _person(client, "kid")
    r = _add(client, sam_h, invitees=[kid["id"]])
    assert r.status_code == 200 and told[0][0] == kid["username"]
    ev = r.json()["event"]
    r = client.post(f"/api/calendar/events/{ev['id']}/answer", json={"answer": "yes"}, headers=kid_h)
    assert r.status_code == 200
    r = _add(client, kid_h, invitees=[sam["id"]])
    assert r.status_code == 403 and r.json()["error"] == "calendar_kid_invite"
    r = _add(client, kid_h, outside=["coach@example.org"])
    assert r.status_code == 403 and r.json()["error"] == "calendar_kid_invite"
    own = _add(client, kid_h).json()["event"]
    r = client.patch(f"/api/calendar/events/{own['id']}", json={"invitees": [sam["id"]]}, headers=kid_h)
    assert r.status_code == 403 and r.json()["error"] == "calendar_kid_invite"
    assert client.get("/api/calendar/people", headers=kid_h).json()["mail"] == "kid"
    assert mailer.sent == []


def test_guests_are_never_invited(client, told):
    _sam, sam_h = _person(client)
    guest, _gh = _person(client, "guest")
    r = _add(client, sam_h, invitees=[guest["id"]])
    assert r.status_code == 422 and r.json()["error"] == "calendar_bad_invitee"


def test_outside_invites_need_outgoing_mail_and_an_own_address(client, monkeypatch):
    _sam, sam_h = _person(client)
    monkeypatch.setattr(notifications, "load_notification_config", lambda **_kw: {})
    assert client.get("/api/calendar/people", headers=sam_h).json()["mail"] == "no_mail"
    r = _add(client, sam_h, outside=["coach@example.org"])
    assert r.status_code == 409 and r.json()["error"] == "calendar_no_mail"
    monkeypatch.setattr(notifications, "load_notification_config", lambda **_kw: dict(MAIL))
    assert client.get("/api/calendar/people", headers=sam_h).json()["mail"] == "no_reply_to"
    r = _add(client, sam_h, outside=["coach@example.org"])
    assert r.status_code == 409 and r.json()["error"] == "calendar_no_reply_to"
    r = _add(client, sam_h, outside=["not an address"])
    assert r.status_code == 422 and r.json()["error"] == "calendar_bad_email"


def test_fifty_one_outside_addresses_are_refused(client, mailer):
    _sam, sam_h = _person(client, mail="sam@example.org")
    many = [f"p{i}@example.org" for i in range(51)]
    r = _add(client, sam_h, outside=many)
    assert r.status_code == 422 and r.json()["error"] == "calendar_too_many_outside"
    assert mailer.sent == []
    r = _add(client, sam_h, outside=many[:50])
    assert r.status_code == 200 and len(mailer.sent) == 50


def test_an_e_mail_invitation_its_update_and_its_cancel(client, mailer, monkeypatch):
    from backend import users_db

    logged = []
    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **kw: logged.append((a, kw)))
    sam, sam_h = _person(client, mail="Sam@Example.org")
    alex, alex_h = _person(client, mail="alex@example.org")
    r = _add(
        client,
        sam_h,
        location="Sports hall",
        notes="Bring boots",
        reminders=[30],
        outside=["coach@example.org", "Ref@Example.org", "alex@example.org"],
    )
    assert r.status_code == 200, r.text
    ev = r.json()["event"]
    # an account's own address invites that person at home, never by e-mail
    assert [i["user"] for i in ev["invitees"]] == [alex["id"]]
    assert [o["email"] for o in ev["outside"]] == ["coach@example.org", "ref@example.org"]
    assert sorted(m["To"] for m in mailer.sent) == ["coach@example.org", "ref@example.org"]
    msg = email.message_from_bytes(mailer.sent[0].as_bytes(), policy=email.policy.default)
    assert msg["Subject"] == "Invitation: Football training"
    assert "sam@example.org" in msg["Reply-To"] and "kiboto@example.org" in msg["From"]
    part, cal = _ics(msg)
    assert part.get_param("method") == "REQUEST" and cal.value("METHOD") == "REQUEST"
    vev = cal.subs("VEVENT")[0]
    assert vev.value("ORGANIZER").lower() == "mailto:sam@example.org"
    # each message names the organizer and that one person only; reminders stay at home
    assert [p.value for p in vev.all("ATTENDEE")] == [f"mailto:{msg['To']}"]
    assert not vev.subs("VALARM") and vev.value("LOCATION") == "Sports hall"
    text = msg.get_body(("plain",)).get_content()
    assert "Bring boots" in text and "2026-12-07 18:00–19:30 (Europe/Berlin)" in text
    assert any(p.get_filename() == "invite.ics" for p in msg.walk())
    # one Activity line with counts only
    (args, kw) = logged[-1]
    assert args[:2] == ("calendar.invite_mail", "success") and kw["details"]["sent"] == 2
    assert "coach" not in str(kw) and "Football" not in str(kw)
    full = client.get(f"/api/calendar/events/{ev['id']}", headers=sam_h).json()["event"]
    assert all(o["sent_at"] > 0 and not o["failed"] for o in full["outside"])
    # alex sees who is invited by e-mail but may not change it
    r = client.patch(f"/api/calendar/events/{ev['id']}", json={"outside": []}, headers=alex_h)
    assert r.status_code == 403
    # a change: an update to everyone with a higher SEQUENCE
    mailer.sent.clear()
    client.patch(f"/api/calendar/events/{ev['id']}", json={"time": "17:00", "end_time": "18:30"}, headers=sam_h)
    assert sorted(m["Subject"] for m in mailer.sent) == ["Changed: Football training"] * 2
    _p, cal = _ics(mailer.sent[0])
    assert cal.subs("VEVENT")[0].value("SEQUENCE") == "1"
    # taking one off the list: a CANCEL to that person only
    mailer.sent.clear()
    client.patch(f"/api/calendar/events/{ev['id']}", json={"outside": ["coach@example.org"]}, headers=sam_h)
    assert [(m["To"], m["Subject"]) for m in mailer.sent] == [("ref@example.org", "Cancelled: Football training")]
    _p, cal = _ics(mailer.sent[0])
    assert cal.value("METHOD") == "CANCEL" and cal.subs("VEVENT")[0].value("STATUS") == "CANCELLED"
    # the whole event deleted: a CANCEL to who is left, and it is gone for the people at home
    mailer.sent.clear()
    assert client.delete(f"/api/calendar/events/{ev['id']}?scope=all", headers=sam_h).status_code == 200
    assert [(m["To"], m["Subject"]) for m in mailer.sent] == [("coach@example.org", "Cancelled: Football training")]
    assert _week(client, alex_h) == []


def test_a_failed_send_is_shown_and_counted(client, mailer, monkeypatch):
    mailer.fail = {"bounce@example.org"}
    _sam, sam_h = _person(client, mail="sam@example.org")
    ev = _add(client, sam_h, outside=["bounce@example.org", "ok@example.org"]).json()["event"]
    full = client.get(f"/api/calendar/events/{ev['id']}", headers=sam_h).json()["event"]
    assert {o["email"]: o["failed"] for o in full["outside"]} == {"bounce@example.org": True, "ok@example.org": False}


def test_a_mail_server_that_is_not_reached_fails_every_send(client, monkeypatch):
    def down(_cfg, **_kw):
        raise OSError("no route")

    monkeypatch.setattr(notifications, "load_notification_config", lambda **_kw: dict(MAIL))
    monkeypatch.setattr(calendar_imip, "_connect", down)
    monkeypatch.setattr(calendar_imip, "RUN", lambda work, **_kw: work())
    _sam, sam_h = _person(client, mail="sam@example.org")
    ev = _add(client, sam_h, outside=["coach@example.org"]).json()["event"]
    full = client.get(f"/api/calendar/events/{ev['id']}", headers=sam_h).json()["event"]
    assert full["outside"][0]["failed"] is True


def test_deleting_one_date_of_a_series_updates_the_people_invited_by_e_mail(client, mailer):
    _sam, sam_h = _person(client, mail="sam@example.org")
    weekly = {"freq": "weekly", "days": ["MO"], "until": "2027-03-31"}
    ev = _add(client, sam_h, repeat=weekly, outside=["coach@example.org"]).json()["event"]
    mailer.sent.clear()
    r = client.delete(f"/api/calendar/events/{ev['id']}?scope=one&occ=2026-12-14", headers=sam_h)
    assert r.status_code == 200
    assert [m["Subject"] for m in mailer.sent] == ["Changed: Football training"]
    _p, cal = _ics(mailer.sent[0])
    assert "EXDATE" in ical.serialize(cal)
    # "This and later ones": the old series is changed, the new one invited anew
    mailer.sent.clear()
    r = client.patch(
        f"/api/calendar/events/{ev['id']}?scope=later&occ=2027-01-04", json={"title": "Winter training"}, headers=sam_h
    )
    assert r.status_code == 200
    assert sorted(m["Subject"] for m in mailer.sent) == ["Changed: Football training", "Invitation: Winter training"]


def test_the_bell_and_push_carry_invitations(client):
    assert "calendar_invite" in notif_prefs.APPS["calendar"]
    assert "calendar_invite" in web_push.KID_KINDS
    assert my_news.LINKS["calendar_invite"] == "calendar"


def test_an_invitation_reaches_the_bell(client, monkeypatch):
    lines = []
    monkeypatch.setattr(my_news, "add", lambda username, kind, *a, **kw: lines.append((username, kind)))
    sam, sam_h = _person(client)
    alex, _ah = _person(client)
    assert _add(client, sam_h, invitees=[alex["id"]]).status_code == 200
    assert lines == [(alex["username"], "calendar_invite")]
    assert sam


# --- phones (CalDAV scheduling) ---------------------------------------------------------------------


def _phone(client, admin, user, h):
    _phones_on(client, admin)
    return _basic(user["username"], _password(client, h))


def _vevent(uid="PHONE-1", summary="Swim", extra=""):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;TZID=Europe/Berlin:20261208T180000\r\n"
        f"DTEND;TZID=Europe/Berlin:20261208T190000\r\nSUMMARY:{summary}\r\n{extra}END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def _put(phone, href, auth, text, **headers):
    return phone.put(href, content=text.encode(), headers={**auth, "Content-Type": ICS, **headers})


def _cal_href(phone, auth, name):
    _p, home, tree = _discover(phone, auth)
    names = {h: (_prop(tree, h, "d:displayname").text or "") for h in _hrefs(tree) if h != home}
    return next((h for h, n in names.items() if n == name), None), names


def test_the_principal_names_its_addresses_inbox_and_outbox(client, auth_headers, mailer):
    sam, sam_h = _person(client, mail="sam@example.org")
    auth = _phone(client, auth_headers, sam, sam_h)
    phone = _phone_client()
    assert "calendar-auto-schedule" in phone.options("/dav/").headers["DAV"]
    body = (
        "<d:propfind xmlns:d='DAV:' xmlns:c='urn:ietf:params:xml:ns:caldav'><d:prop><c:calendar-user-address-set/>"
        "<c:schedule-outbox-URL/><c:schedule-inbox-URL/><c:calendar-user-type/></d:prop></d:propfind>"
    )
    principal = f"/dav/principals/{sam['id']}/"
    tree = _xml(_dav(phone, "PROPFIND", principal, auth, body))
    addrs = [e.text for e in _prop(tree, principal, "c:calendar-user-address-set").findall("d:href", DAV)]
    assert addrs == [calendar_invites.address(sam["id"]), "mailto:sam@example.org", principal]
    outbox = _prop(tree, principal, "c:schedule-outbox-URL").find("d:href", DAV).text
    inbox = _prop(tree, principal, "c:schedule-inbox-URL").find("d:href", DAV).text
    assert _prop(tree, principal, "c:calendar-user-type").text == "INDIVIDUAL"
    tree = _xml(_dav(phone, "PROPFIND", outbox, auth, PROPS))
    assert _prop(tree, outbox, "d:resourcetype").find("c:schedule-outbox", DAV) is not None
    tree = _xml(_dav(phone, "PROPFIND", inbox, auth, PROPS, depth="1"))
    assert _hrefs(tree) == [inbox]
    report = "<c:calendar-query xmlns:d='DAV:' xmlns:c='urn:ietf:params:xml:ns:caldav'><d:prop><d:getetag/></d:prop></c:calendar-query>"
    assert _hrefs(_xml(_dav(phone, "REPORT", inbox, auth, report, depth="1"))) == []
    # a free-busy question: Kiboto keeps none, so every person asked gets "not supported"
    fb = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\nMETHOD:REQUEST\r\nBEGIN:VFREEBUSY\r\n"
        "UID:fb1\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261207T000000Z\r\nDTEND:20261208T000000Z\r\n"
        "ORGANIZER:mailto:sam@example.org\r\nATTENDEE:mailto:coach@example.org\r\nEND:VFREEBUSY\r\nEND:VCALENDAR\r\n"
    )
    r = phone.post(outbox, content=fb.encode(), headers={**auth, "Content-Type": ICS})
    assert r.status_code == 200 and "5.3" in r.text and "coach@example.org" in r.text
    assert phone.post(inbox, content=fb.encode(), headers={**auth, "Content-Type": ICS}).status_code == 403
    assert mailer.sent == []


def test_a_phone_invites_and_the_invitees_phone_answers(client, auth_headers, mailer, told):
    sam, sam_h = _person(client, mail="sam@example.org")
    alex, alex_h = _person(client)
    sam_auth = _phone(client, auth_headers, sam, sam_h)
    alex_auth = _phone(client, auth_headers, alex, alex_h)
    phone = _phone_client()
    mine, _n = _cal_href(phone, sam_auth, "My calendar")
    people = (
        f"ORGANIZER:{calendar_invites.address(sam['id'])}\r\n"
        f"ATTENDEE;PARTSTAT=ACCEPTED:{calendar_invites.address(sam['id'])}\r\n"
        f"ATTENDEE;CN=Alex;PARTSTAT=NEEDS-ACTION:{calendar_invites.address(alex['id'])}\r\n"
        "ATTENDEE;CN=Coach;PARTSTAT=NEEDS-ACTION:mailto:coach@example.org\r\n"
    )
    r = _put(phone, f"{mine}swim.ics", sam_auth, _vevent(extra=people), **{"If-None-Match": "*"})
    assert r.status_code == 201, r.text
    assert [m["To"] for m in mailer.sent] == ["coach@example.org"] and told[0][0] == alex["username"]
    ev = next(e for e in cs.load()["events"] if e["id"] == "swim")
    assert ev["invitees"] == [{"user": alex["id"], "answer": ""}] and ev["outside"] == ["coach@example.org"]
    # the organizer's phone reads the people back
    got = _people_of(phone.get(f"{mine}swim.ics", headers=sam_auth).text)
    assert got == [
        (calendar_invites.address(sam["id"]), "ACCEPTED", None),
        (calendar_invites.address(alex["id"]), "NEEDS-ACTION", "TRUE"),
        ("mailto:coach@example.org", "NEEDS-ACTION", None),
    ]
    # alex's phone shows it in Invitations (Sam's own calendar is not theirs to read)
    inv, names = _cal_href(phone, alex_auth, "Invitations")
    assert inv and inv.endswith(f"/{caldav_view.INVITED}/"), names
    tree = _xml(_dav(phone, "PROPFIND", inv, alex_auth, PROPS, depth="1"))
    assert f"{inv}swim.ics" in _hrefs(tree)
    privs = _xml_text(_prop(tree, inv, "d:current-user-privilege-set"))
    assert "write-content" in privs and "bind" not in privs.replace("unbind", "")
    text = phone.get(f"{inv}swim.ics", headers=alex_auth)
    etag = text.headers["ETag"]
    # their answer: only their own PARTSTAT is taken, the title they changed is not
    answer = _answered(
        text.text, calendar_invites.address(alex["id"]), "ACCEPTED", **{"SUMMARY:Swim": "SUMMARY:Mine now"}
    )
    r = _put(phone, f"{inv}swim.ics", alex_auth, answer, **{"If-Match": etag})
    assert r.status_code == 204, r.text
    ev = next(e for e in cs.load()["events"] if e["id"] == "swim")
    assert ev["invitees"][0]["answer"] == "yes" and ev["title"] == "Swim"
    assert _week_titles(client, sam_h) == [("Swim", "yes")]
    # a new item in Invitations is refused; a delete there says no and Invitations goes away
    assert _put(phone, f"{inv}new.ics", alex_auth, _vevent(uid="NEW")).status_code == 403
    assert phone.delete(f"{inv}swim.ics", headers=alex_auth).status_code == 204
    ev = next(e for e in cs.load()["events"] if e["id"] == "swim")
    assert ev["invitees"][0]["answer"] == "no" and ev.get("calendar")
    inv, _n = _cal_href(phone, alex_auth, "Invitations")
    assert inv is None


def _answered(text, addr, partstat, **swap):
    """The object a phone sends back after its person answered: their ATTENDEE line with the new PARTSTAT."""
    lines = ical.unfold(text)
    out = [
        f"ATTENDEE;PARTSTAT={partstat}:{addr}" if ln.startswith("ATTENDEE") and ln.endswith(addr) else ln
        for ln in lines
    ]
    body = "\r\n".join(out) + "\r\n"
    for a, b in swap.items():
        body = body.replace(a, b)
    return body


def _people_of(text):
    vev = ical.parse(text).subs("VEVENT")[0]
    return [(p.value, p.param("PARTSTAT"), p.param("RSVP")) for p in vev.all("ATTENDEE")]


def _xml_text(node):
    import xml.etree.ElementTree as ET

    return ET.tostring(node, encoding="unicode") if node is not None else ""


def _week_titles(client, h):
    return [(e["title"], (e.get("invitees") or [{}])[0].get("answer")) for e in _week(client, h)]


def test_a_kids_phone_may_not_invite_but_answers(client, auth_headers, mailer):
    sam, sam_h = _person(client, mail="sam@example.org")
    kid, kid_h = _person(client, "kid")
    kid_auth = _phone(client, auth_headers, kid, kid_h)
    phone = _phone_client()
    mine, _n = _cal_href(phone, kid_auth, "My calendar")
    attendee = f"ATTENDEE:{calendar_invites.address(sam['id'])}\r\n"
    r = _put(phone, f"{mine}k1.ics", kid_auth, _vevent(uid="K1", extra=attendee))
    assert r.status_code == 403 and "need-privileges" in r.text
    r = _put(phone, f"{mine}k2.ics", kid_auth, _vevent(uid="K2", extra="ATTENDEE:mailto:coach@example.org\r\n"))
    assert r.status_code == 403
    assert _put(phone, f"{mine}k3.ics", kid_auth, _vevent(uid="K3")).status_code == 201
    assert mailer.sent == []
    # invited to a Family event (Family is theirs to look at only): their phone's answer is taken
    family = cs.transact(cs.family_of)
    ev = _add(client, sam_h, calendar=family["id"], invitees=[kid["id"]]).json()["event"]
    fam, _n = _cal_href(phone, kid_auth, "Family")
    got = phone.get(f"{fam}{ev['id']}.ics", headers=kid_auth)
    assert got.status_code == 200
    answer = _answered(got.text, calendar_invites.address(kid["id"]), "TENTATIVE")
    r = _put(phone, f"{fam}{ev['id']}.ics", kid_auth, answer, **{"If-Match": got.headers["ETag"]})
    assert r.status_code == 204, r.text
    stored = next(e for e in cs.load()["events"] if e["id"] == ev["id"])
    assert stored["invitees"][0]["answer"] == "maybe"
    # not invited: still look only
    other = _add(client, sam_h, calendar=family["id"]).json()["event"]
    got = phone.get(f"{fam}{other['id']}.ics", headers=kid_auth)
    assert _put(phone, f"{fam}{other['id']}.ics", kid_auth, got.text).status_code == 403


def test_a_phone_without_attendees_keeps_the_people_invited(client, auth_headers, mailer):
    sam, sam_h = _person(client, mail="sam@example.org")
    alex, _ah = _person(client)
    sam_auth = _phone(client, auth_headers, sam, sam_h)
    phone = _phone_client()
    ev = _add(client, sam_h, invitees=[alex["id"]], outside=["coach@example.org"]).json()["event"]
    mine, _n = _cal_href(phone, sam_auth, "My calendar")
    uid = ical.parse(phone.get(f"{mine}{ev['id']}.ics", headers=sam_auth).text).subs("VEVENT")[0].value("UID")
    mailer.sent.clear()
    r = _put(phone, f"{mine}{ev['id']}.ics", sam_auth, _vevent(uid=uid, summary="Football later"))
    assert r.status_code == 204, r.text
    stored = next(e for e in cs.load()["events"] if e["id"] == ev["id"])
    assert [i["user"] for i in stored["invitees"]] == [alex["id"]] and stored["outside"] == ["coach@example.org"]
    # what it says changed: the person invited by e-mail gets the update
    assert [(m["To"], m["Subject"]) for m in mailer.sent] == [("coach@example.org", "Changed: Football later")]
    # the organizer's phone takes coach off and adds nobody: a cancel to coach
    mailer.sent.clear()
    me = f"ATTENDEE;PARTSTAT=ACCEPTED:{calendar_invites.address(sam['id'])}\r\n"
    r = _put(phone, f"{mine}{ev['id']}.ics", sam_auth, _vevent(uid=uid, summary="Football later", extra=me))
    assert r.status_code == 204, r.text
    stored = next(e for e in cs.load()["events"] if e["id"] == ev["id"])
    assert stored["invitees"] == [] and stored["outside"] == []
    assert [(m["To"], m["Subject"]) for m in mailer.sent] == [("coach@example.org", "Cancelled: Football later")]


def test_invitations_sync_token(client, auth_headers):
    sam, sam_h = _person(client)
    alex, alex_h = _person(client)
    alex_auth = _phone(client, auth_headers, alex, alex_h)
    phone = _phone_client()
    _add(client, sam_h, invitees=[alex["id"]])
    inv, _n = _cal_href(phone, alex_auth, "Invitations")
    sync = """<d:sync-collection xmlns:d="DAV:"><d:sync-token>{token}</d:sync-token><d:sync-level>1</d:sync-level>
  <d:prop><d:getetag/></d:prop></d:sync-collection>"""
    tree = _xml(_dav(phone, "REPORT", inv, alex_auth, sync.format(token=""), depth="1"))
    assert len(_hrefs(tree)) == 1
    token = tree.find("d:sync-token", DAV).text
    assert _hrefs(_xml(_dav(phone, "REPORT", inv, alex_auth, sync.format(token=token), depth="1"))) == []
    _add(client, sam_h, title="Second", invitees=[alex["id"]])
    r = _dav(phone, "REPORT", inv, alex_auth, sync.format(token=token), depth="1")
    assert r.status_code == 403 and "valid-sync-token" in r.text
    assert sam


# --- the mail pieces --------------------------------------------------------------------------------


class _Conn:
    made = []

    def __init__(self, host, port, timeout=0, context=None, **_kw):
        self.calls = [("open", host, port, type(self).__name__)]
        _Conn.made.append(self)

    def starttls(self, context=None, **_kw):
        self.calls.append(("starttls",))

    def login(self, user, password, **_kw):
        self.calls.append(("login", user))


class _SSL(_Conn):
    pass


def test_the_mail_server_is_reached_as_the_alert_e_mails_reach_it(monkeypatch):
    _Conn.made = []
    monkeypatch.setattr(calendar_imip.smtplib, "SMTP", _Conn)
    monkeypatch.setattr(calendar_imip.smtplib, "SMTP_SSL", _SSL)
    monkeypatch.setattr(ssrf_guard, "validate_mail_host", lambda host, **_kw: (host != "127.0.0.1", "loopback"))
    calendar_imip._connect({"smtp_host": "mail.example.org", "smtp_port": 465, "smtp_user": "u@example.org"})
    calendar_imip._connect({"smtp_host": "mail.example.org", "smtp_port": 587})
    calendar_imip._connect({"smtp_host": "mail.example.org", "smtp_port": 25, "smtp_tls": False})
    assert [c.calls for c in _Conn.made] == [
        [("open", "mail.example.org", 465, "_SSL"), ("login", "u@example.org")],
        [("open", "mail.example.org", 587, "_Conn"), ("starttls",)],
        [("open", "mail.example.org", 25, "_Conn")],
    ]
    with pytest.raises(OSError):
        calendar_imip._connect({"smtp_host": "127.0.0.1"})


def test_when_an_event_is_written_in_numbers():
    assert calendar_imip.when_line({"date": "2026-12-24"}, "Europe/Berlin") == "2026-12-24"
    assert calendar_imip.when_line({"date": "2026-12-24", "end_date": "2026-12-26"}, "UTC") == "2026-12-24 – 2026-12-26"
    over_night = {"date": "2026-12-31", "time": "22:00", "end_date": "2027-01-01", "end_time": "01:00"}
    assert calendar_imip.when_line(over_night, "UTC") == "2026-12-31 22:00 – 2027-01-01 01:00 (UTC)"
    assert calendar_imip.clean_email("mailto:Sam%40Example.org") == "sam@example.org"
    assert calendar_imip.clean_email("not mail") == "" and calendar_imip.sender({"smtp_user": "x"}) == ""


def test_a_background_send_that_fails_never_raises(monkeypatch):
    def boom(*_a, **_kw):
        raise OSError("down")

    monkeypatch.setattr(calendar_imip, "send", boom)
    monkeypatch.setattr(calendar_imip, "RUN", lambda work, **_kw: work())
    calendar_imip.send_later([calendar_invites.Mail("REQUEST", {"id": "x"}, ["a@example.org"], "u", "invite")], "u")


def test_addresses_name_people_at_home():
    known = {"u-sam": "Sam", "u-alex": "Alex"}
    by_mail = {"alex@example.org": "u-alex"}
    addrs = [
        "/dav/principals/u-sam/",
        "https://nas.example.org/dav/principals/u-alex/",
        "mailto:ALEX@example.org",
        calendar_invites.address("u-nobody"),
        "mailto:coach@example.org",
        "mailto:coach@example.org",
        "urn:uuid:1234",
    ]
    assert calendar_invites.resolve(addrs, known, by_mail) == (["u-sam", "u-alex"], ["coach@example.org"])
