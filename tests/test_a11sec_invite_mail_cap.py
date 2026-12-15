"""A11-SEC-6: each person sends at most 100 invitation e-mails an hour and 300 a day (owner's safe
default, option a). A save past it is refused in plain words (the Calendar window: 429; a phone:
CalDAV 403 with Kiboto's message element) and logged; nothing of it is saved and no e-mail goes. A
save that only sends cancels is never refused, but its e-mails count."""

import secrets

import pytest

from backend.services import calendar_invites
from backend.services import calendar_store as cs
from tests.test_caldav1_server import _phone_client
from tests.test_caldav4_invites import (  # noqa: F401  (fixtures)
    _add,
    _cal_href,
    _person,
    _phone,
    _put,
    _quiet,
    _vevent,
    mailer,
)


def _own(name):
    """An account e-mail no other test's account carries (one address names one person, A11-SEC-9)."""
    return f"{name}-{secrets.token_hex(3)}@example.org"


def _fifty(tag):
    return [f"{tag}{i}@example.org" for i in range(50)]


def test_the_window_refuses_past_the_hourly_cap_and_says_why(client, mailer, monkeypatch):
    from backend import users_db

    logged = []
    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **kw: logged.append((a, kw)))
    _sam, sam_h = _person(client, mail=_own("sam"))
    assert _add(client, sam_h, outside=_fifty("a")).status_code == 200
    assert _add(client, sam_h, outside=_fifty("b")).status_code == 200
    assert len(mailer.sent) == 100
    before = len(cs.load().get("events") or [])
    r = _add(client, sam_h, outside=["one.more@example.org"])
    assert r.status_code == 429 and r.json()["error"] == "calendar_mail_cap"
    assert "household’s mail account" in r.text or "household's mail account" in r.text
    assert len(mailer.sent) == 100 and len(cs.load().get("events") or []) == before  # nothing saved, nothing sent
    (args, kw) = logged[-1]
    assert args[:2] == ("calendar.invite_mail", "failure") and kw["details"]["capped"] is True
    # an event without e-mails is still saved; another person has a cap of their own
    assert _add(client, sam_h, title="Just mine").status_code == 200
    _alex, alex_h = _person(client, mail=_own("alex"))
    assert _add(client, alex_h, outside=["coach@example.org"]).status_code == 200


def test_cancels_always_go_and_count(client, mailer):
    _sam, sam_h = _person(client, mail=_own("sam"))
    ev = _add(client, sam_h, outside=_fifty("a")).json()["event"]
    assert _add(client, sam_h, outside=_fifty("b")[:49]).status_code == 200  # 99 now
    mailer.sent.clear()
    r = client.delete(f"/api/calendar/events/{ev['id']}?scope=all", headers=sam_h)
    assert r.status_code == 200 and len(mailer.sent) == 50  # cancelling is never held
    r = _add(client, sam_h, outside=["late@example.org"])
    assert r.status_code == 429  # the cancels counted: 149 this hour


def test_the_day_cap_and_the_hour_passing():
    who = cs.Who("u-sam", "adult")
    t0 = 1_000_000.0

    def save(n, at):
        work = calendar_invites.Work(mail=[calendar_invites.Mail("REQUEST", {}, ["x"] * n, "u-sam", "invite")])
        calendar_invites._count_mail(work, who, now=at)

    save(100, t0)
    with pytest.raises(cs.CalendarError):
        save(1, t0 + 60)
    save(100, t0 + 3601)  # an hour later
    save(100, t0 + 7202)
    with pytest.raises(cs.CalendarError) as e:
        save(1, t0 + 10803)  # 300 today
    assert e.value.status == 429 and e.value.code == "calendar_mail_cap"
    save(1, t0 + 86401)  # the first hundred are a day old


def test_a_phone_past_the_cap_gets_the_reason_and_nothing_is_saved(client, auth_headers, mailer):
    sam, sam_h = _person(client, mail=_own("sam"))
    auth = _phone(client, auth_headers, sam, sam_h)
    phone = _phone_client()
    mine, _n = _cal_href(phone, auth, "My calendar")
    assert _add(client, sam_h, outside=_fifty("a")).status_code == 200
    assert _add(client, sam_h, outside=_fifty("b")).status_code == 200
    people = (
        f"ORGANIZER:{calendar_invites.address(sam['id'])}\r\n"
        "ATTENDEE;CN=Coach;PARTSTAT=NEEDS-ACTION:mailto:coach@example.org\r\n"
    )
    r = _put(phone, f"{mine}swim.ics", auth, _vevent(extra=people), **{"If-None-Match": "*"})
    assert r.status_code == 403, r.text
    assert "need-privileges" in r.text and "mail account" in r.text  # Kiboto's own message element
    assert not any(e["id"] == "swim" for e in cs.load().get("events") or [])
    assert len(mailer.sent) == 100
