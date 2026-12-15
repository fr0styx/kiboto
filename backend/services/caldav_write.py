"""Phones change the calendars at /dav/ (ADR 0026, step 4): PUT makes or changes one event or task,
DELETE moves one to Recently deleted (30 days). By the store's own rules: a person writes the
calendars they may change in the Calendar window (their own; Family and the shared ones they are in,
unless they are a kid, who only looks at those); another person's calendar answers 404.

    put(who, cal_id, name, body, if_match, if_none_match, zone)    -> Done (201 made, 204 changed)
    delete(who, cal_id, name, if_match, zone)                      -> None

Both raise Refused(status, precondition). A phone's If-Match carries the ETag it read: when the item
changed since, the write is refused (412) and the phone reads it again; If-None-Match: * makes only
a new item. Without either the newest write wins. Every change goes through calendar_store.transact,
so the change journal (sync-token, getctag) moves and the Calendar window shows it.

Invitations (RFC 6638 as far as phones need it; ADR 0026 step 8): a phone that writes ATTENDEEs on an
event is its person inviting them, by the Calendar window's rules (calendar_invites.check: a kid
invites nobody, only the organizer invites by e-mail); an object without any ATTENDEE leaves the
people invited as they were. A person invited to an event in a calendar they may not change (or in
Invitations) answers by writing it with their own PARTSTAT: only that answer is taken, and a DELETE
there says no. Done.work is what calendar_invites.deliver does after the save.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from backend.config import logger
from backend.services import caldav_view, calendar_invites, ical_items, ical_store_in
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who

DAV = "DAV:"
CALDAV = ical_store_in.CALDAV
# the name a phone gives an object (its UID, or a UUID): also the item's id in the store, so it goes
# into the window's addresses and the reminders' marks as it is
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@~+=-]{0,199}$")


class Refused(Exception):
    """A write the server refuses: the HTTP status and the precondition it names (may be empty)."""

    def __init__(self, status: int, ns: str = "", name: str = "", href: str = "", said: tuple[str, str] = ("", "")):
        super().__init__(f"{status} {name}")
        self.status, self.ns, self.name, self.href = status, ns, name, href
        self.said = said  # (locale key, English): the reason in the person's words, beside the precondition


@dataclass
class Done:
    status: int
    item: dict[str, Any]
    kind: str
    work: list[calendar_invites.Work] = field(default_factory=list)


def uid_of(item: dict[str, Any]) -> str:
    """The UID the read side writes for an item: the phone's own, else Kiboto's."""
    return str(item.get("uid") or f"{item.get('id')}@kiboto.local")


def _all(store: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [(kind, i) for kind, key in caldav_view.KINDS.items() for i in store.get(key, []) if i.get("id")]


def _calendar(store: dict[str, Any], who: Who, cal_id: str) -> dict[str, Any]:
    cal = cs.calendar(store, cal_id)
    if not cal or not cs.can_read(cal, who):
        raise Refused(404)
    if not cs.can_change(cal, who):
        raise Refused(403, DAV, "need-privileges")
    return cal


def _matches(header: str, tag: str | None) -> bool:
    """Whether an If-Match / If-None-Match value names the item's ETag ("*": any)."""
    if tag is None:
        return False
    wanted = [t.strip().removeprefix("W/") for t in header.split(",") if t.strip()]
    return "*" in wanted or tag in wanted


def _conditions(here: tuple[str, dict[str, Any]] | None, if_match: str, if_none_match: str, zone: str) -> None:
    tag = caldav_view.etag(here[1], here[0], zone) if here else None
    if if_none_match and _matches(if_none_match, tag):
        raise Refused(412)
    if if_match and not _matches(if_match, tag):
        raise Refused(412)


def apply_fields(item: dict[str, Any], kind: str, fields: dict[str, Any], uid: str) -> bool:
    """The phone's fields onto the item; whether anything Kiboto keeps changed."""
    before = dict(item)
    item.update(fields)
    if kind == "event":  # what the window's own events always have
        for key, empty in (("rrule", ""), ("exdates", []), ("overrides", {}), ("reminders", []), ("notify", [])):
            item.setdefault(key, empty)
        item.setdefault("invitees", [])
    if uid != f"{item['id']}@kiboto.local":
        item["uid"] = uid
    changed = item != before
    if changed:
        item["updated_at"] = time.time()
    return changed


def put(
    who: Who, cal_id: str, name: str, body: bytes, if_match: str = "", if_none_match: str = "", zone: str = ""
) -> Done:
    """Makes (201) or changes (204) the event or task `name` in the calendar."""
    if not NAME_RE.match(name):
        raise Refused(403, CALDAV, "valid-calendar-object-resource")

    def change(store: dict[str, Any]) -> Done:
        answering = _answering(store, who, cal_id, name)
        if answering is not None:
            return _reply(who, answering, body, if_match, if_none_match, zone)
        cal = _calendar(store, who, cal_id)
        found = next(((k, i) for k, i in _all(store) if i["id"] == name), None)
        here = found if found and found[1].get("calendar") == cal["id"] else None
        _conditions(here, if_match, if_none_match, zone)
        parsed = _read(body, found[1] if found else None)
        if found:
            _may_take(store, who, found, parsed)
            kind, item = found
            before = calendar_invites.snap(item)
            item["calendar"] = cal["id"]  # a phone moves an event to another calendar as a new PUT
            changed = apply_fields(item, kind, parsed.fields, parsed.uid)
            work = _people(item, parsed, who, before) if kind == "event" else []
            logger.info("[CalDAV] a phone %s %s %s", "changed" if changed else "sent unchanged", kind, name)
            return Done(204, item, kind, work)
        same = next((i for k, i in caldav_view.items(store, cal["id"]) if uid_of(i) == parsed.uid), None)
        if same is not None:
            raise Refused(403, CALDAV, "no-uid-conflict", f"{same['id']}.ics")
        if cs.room_for(store, who.uid) <= 0:  # cs.MAX_ITEMS each: 507 quota-not-exceeded (RFC 4331 §6)
            raise Refused(507, DAV, "quota-not-exceeded")
        now = time.time()
        item = {"id": name, "calendar": cal["id"], "by": who.uid, "created_at": now, "updated_at": now}
        apply_fields(item, parsed.kind, parsed.fields, parsed.uid)
        item["updated_at"] = now
        work = _people(item, parsed, who, None) if parsed.kind == "event" else []
        store.setdefault(caldav_view.KINDS[parsed.kind], []).append(item)
        logger.info("[CalDAV] a phone added %s %s", parsed.kind, name)
        return Done(201, item, parsed.kind, work)

    return cs.transact(change)


def _read(body: bytes, before: dict[str, Any] | None) -> ical_store_in.Parsed:
    try:
        return ical_store_in.read_object(body, before)
    except ical_store_in.NotKept as e:
        raise Refused(403, CALDAV, e.name) from e


# --- invitations (ADR 0026 step 8) ------------------------------------------------------------------


def _answering(store: dict[str, Any], who: Who, cal_id: str, name: str) -> dict[str, Any] | None:
    """The event a write only answers: one in Invitations (a new name there is refused), or one the
    person is invited to in a calendar they read but may not change (a kid on Family)."""
    if cal_id == caldav_view.INVITED:
        found = caldav_view.find(store, who, cal_id, name)
        if found is None:
            raise Refused(403, DAV, "need-privileges")
        return found[1]
    cal = cs.calendar(store, cal_id)
    if not cal or not cs.can_read(cal, who) or cs.can_change(cal, who):
        return None
    ev = next((i for k, i in caldav_view.items(store, cal_id) if k == "event" and i["id"] == name), None)
    return ev if ev is not None and caldav_view.answer_of(ev, who.uid) is not None else None


def _own_answer(who: Who, attendees: list[tuple[str, str]]) -> str | None:
    """The answer the person's own ATTENDEE line gives (PARTSTAT), or None when it names them not."""
    known = cs.names()
    by_mail = calendar_invites.emails()
    for addr, partstat in attendees:
        if calendar_invites.uid_of(addr, known, by_mail) == who.uid:
            return calendar_invites.ANSWER_OF.get(partstat, "")
    return None


def _reply(who: Who, ev: dict[str, Any], body: bytes, if_match: str, if_none_match: str, zone: str) -> Done:
    """An invited person's phone answers: only their PARTSTAT is taken; the event stays as it is."""
    _conditions(("event", ev), if_match, if_none_match, zone)
    parsed = _read(body, ev)
    if parsed.kind != "event" or parsed.uid != uid_of(ev):
        raise Refused(403, CALDAV, "no-uid-conflict")
    answer = _own_answer(who, parsed.attendees)
    mine = next((i for i in ev.get("invitees") or [] if i.get("user") == who.uid), None)
    if answer is not None and mine is not None and mine.get("answer", "") != answer:
        mine["answer"] = answer
        logger.info("[CalDAV] a phone answered an invitation to %s", ev.get("id"))
    return Done(204, ev, "event")


def _people(
    item: dict[str, Any], parsed: ical_store_in.Parsed, who: Who, before: dict[str, Any] | None
) -> list[calendar_invites.Work]:
    """The people the phone's ATTENDEEs name, by the window's rules; then what happens after the save.
    Without any ATTENDEE the people invited stay as they were."""
    item.setdefault("invitees", [])
    if parsed.has_attendees:
        known = cs.names()
        by_mail = calendar_invites.emails()
        organizer = str(item.get("by") or who.uid)
        uids, outside = calendar_invites.resolve([a for a, _p in parsed.attendees], known, by_mail)
        had = {i.get("user"): str(i.get("answer") or "") for i in item.get("invitees") or []}
        item["invitees"] = [{"user": u, "answer": had.get(u, "")} for u in uids if u != organizer and u in known]
        if len(item["invitees"]) > cs.MAX_INVITEES:
            raise Refused(403, DAV, "need-privileges")
        own = _own_answer(who, parsed.attendees)
        for i in item["invitees"]:
            if i["user"] == who.uid and own is not None:
                i["answer"] = own
        if outside or item.get("outside"):
            item["outside"] = outside
    try:
        calendar_invites.check(before, item, who)
    except cs.CalendarError as e:
        logger.info("[CalDAV] a phone's invitation was refused: %s", e.code)
        raise Refused(403, DAV, "need-privileges") from e
    try:
        return [calendar_invites.settle(before, item, who)]
    except cs.CalendarError as e:  # past the person's e-mail cap (A11-SEC-6): nothing is saved
        raise Refused(403, DAV, "need-privileges", said=("err." + e.code, str(e))) from e


def _may_take(store: dict[str, Any], who: Who, found: tuple[str, dict[str, Any]], parsed: Any) -> None:
    """An item that exists takes the phone's version only when it is the same UID and kind, in a
    calendar the person may change (moving it here from another of theirs included)."""
    kind, item = found
    was = cs.calendar(store, str(item.get("calendar") or ""))
    if not was or not cs.can_change(was, who) or kind != parsed.kind or uid_of(item) != parsed.uid:
        raise Refused(403, CALDAV, "no-uid-conflict")


def delete(who: Who, cal_id: str, name: str, if_match: str = "", zone: str = "") -> list[calendar_invites.Work]:
    """Moves the event or task to Recently deleted (30 days); the phones see it gone. An invited
    person deleting an event they may not change (or one in Invitations) says no to it instead.
    Returns what happens after the save (people invited by e-mail are told it is cancelled)."""

    def remove(store: dict[str, Any]) -> list[calendar_invites.Work]:
        cal = cs.calendar(store, cal_id) or caldav_view.readable(store, who, cal_id)
        found = caldav_view.find(store, who, cal_id, name) if cal else None
        if not cal or not found:
            raise Refused(404)
        answering = _answering(store, who, cal_id, name)
        if answering is not None:
            _conditions(("event", answering), if_match, "", zone)
            for i in answering.get("invitees") or []:
                if i.get("user") == who.uid:
                    i["answer"] = "no"
            logger.info("[CalDAV] a phone said no to %s", name)
            return []
        _calendar(store, who, cal_id)
        _conditions(found, if_match, "", zone)
        kind, item = found
        work = []
        if kind == "event":
            before = calendar_invites.snap(item)
            went = cs.delete_event(store, item, "all", "", who.uid)
            work = [calendar_invites.settle(before, None if went == "all" else item, who)]
        else:
            cs.put_away(store, "task", item, who.uid)
            store["tasks"] = [t for t in store.get("tasks", []) if t is not item]
        logger.info("[CalDAV] a phone deleted %s %s", kind, name)
        return work

    return cs.transact(remove)


def same_text(done: Done, body: bytes, zone: str, names: dict[str, str] | None = None) -> bool:
    """Whether the object the phone reads now is exactly what it sent (then the PUT may give its
    ETag; otherwise the phone must read it again, RFC 4791 §5.3.4)."""
    people = caldav_view.people_of(done.item, names or {}) if done.kind == "event" else None
    text = ical_items.object_text(done.item, done.kind, zone or None, people)
    sent = body.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return text.replace("\r\n", "\n") == sent
