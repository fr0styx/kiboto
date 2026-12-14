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
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from backend.config import logger
from backend.services import caldav_view, ical_items, ical_store_in
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who

DAV = "DAV:"
CALDAV = ical_store_in.CALDAV
# the name a phone gives an object (its UID, or a UUID): also the item's id in the store, so it goes
# into the window's addresses and the reminders' marks as it is
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@~+=-]{0,199}$")


class Refused(Exception):
    """A write the server refuses: the HTTP status and the precondition it names (may be empty)."""

    def __init__(self, status: int, ns: str = "", name: str = "", href: str = ""):
        super().__init__(f"{status} {name}")
        self.status, self.ns, self.name, self.href = status, ns, name, href


@dataclass
class Done:
    status: int
    item: dict[str, Any]
    kind: str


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
        cal = _calendar(store, who, cal_id)
        found = next(((k, i) for k, i in _all(store) if i["id"] == name), None)
        here = found if found and found[1].get("calendar") == cal["id"] else None
        _conditions(here, if_match, if_none_match, zone)
        try:
            parsed = ical_store_in.read_object(body, found[1] if found else None)
        except ical_store_in.NotKept as e:
            raise Refused(403, CALDAV, e.name) from e
        if found:
            _may_take(store, who, found, parsed)
            kind, item = found
            item["calendar"] = cal["id"]  # a phone moves an event to another calendar as a new PUT
            changed = apply_fields(item, kind, parsed.fields, parsed.uid)
            logger.info("[CalDAV] a phone %s %s %s", "changed" if changed else "sent unchanged", kind, name)
            return Done(204, item, kind)
        same = next((i for k, i in caldav_view.items(store, cal["id"]) if uid_of(i) == parsed.uid), None)
        if same is not None:
            raise Refused(403, CALDAV, "no-uid-conflict", f"{same['id']}.ics")
        now = time.time()
        item = {"id": name, "calendar": cal["id"], "by": who.uid, "created_at": now, "updated_at": now}
        apply_fields(item, parsed.kind, parsed.fields, parsed.uid)
        item["updated_at"] = now
        store.setdefault(caldav_view.KINDS[parsed.kind], []).append(item)
        logger.info("[CalDAV] a phone added %s %s", parsed.kind, name)
        return Done(201, item, parsed.kind)

    return cs.transact(change)


def _may_take(store: dict[str, Any], who: Who, found: tuple[str, dict[str, Any]], parsed: Any) -> None:
    """An item that exists takes the phone's version only when it is the same UID and kind, in a
    calendar the person may change (moving it here from another of theirs included)."""
    kind, item = found
    was = cs.calendar(store, str(item.get("calendar") or ""))
    if not was or not cs.can_change(was, who) or kind != parsed.kind or uid_of(item) != parsed.uid:
        raise Refused(403, CALDAV, "no-uid-conflict")


def delete(who: Who, cal_id: str, name: str, if_match: str = "", zone: str = "") -> None:
    """Moves the event or task to Recently deleted (30 days); the phones see it gone."""

    def remove(store: dict[str, Any]) -> None:
        cal = cs.calendar(store, cal_id)
        found = caldav_view.find(store, who, cal_id, name) if cal else None
        if not cal or not found:
            raise Refused(404)
        _calendar(store, who, cal_id)
        _conditions(found, if_match, "", zone)
        kind, item = found
        if kind == "event":
            cs.delete_event(store, item, "all", "", who.uid)
        else:
            cs.put_away(store, "task", item, who.uid)
            store["tasks"] = [t for t in store.get("tasks", []) if t is not item]
        logger.info("[CalDAV] a phone deleted %s %s", kind, name)

    cs.transact(remove)


def same_text(done: Done, body: bytes, zone: str) -> bool:
    """Whether the object the phone reads now is exactly what it sent (then the PUT may give its
    ETag; otherwise the phone must read it again, RFC 4791 §5.3.4)."""
    text = ical_items.object_text(done.item, done.kind, zone or None)
    sent = body.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return text.replace("\r\n", "\n") == sent
