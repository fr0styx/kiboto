"""What a phone sees of Calendar (ADR 0026): the calendars, events and tasks of calendar_store as
CalDAV resources, for one person, by the store's own rules (calendar_store.readable).

    calendars(store, who)            the calendars the person may read: My calendar first, then Family
    items(store, cal_id)             the events and tasks in one calendar
    find(store, who, cal_id, iid)    one of them, or None (another person's, or gone)
    etag(item, kind, zone)           changes whenever the phone's copy would
    ctag / sync_token / changes      from the store's change journal (calendar_store.journal)
    in_range(item, kind, lo, hi)     whether a calendar-query's time-range takes it

Day notes and outside links (feeds) are not synced. Events of calendars the person does not read,
where they are invited (and have not said no), are in one more calendar of theirs, Invitations
(INVITED, ADR 0026 step 8): there they answer, and nothing else changes. Every event someone is
invited to names its organizer and attendees (people_of) as RFC 6638 phones show them.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from backend.services import calendar_store as cs
from backend.services.calendar_store import Who

SYNC_NS = "https://kiboto.net/ns/sync/"
# the iCalendar Kiboto writes for one item; a new one changes every ETag (2: organizer and attendees)
FORMAT = "2"
INVITED = "invited"  # the calendar of events one is invited to from calendars one does not read
KINDS = {"event": "events", "task": "tasks"}
COLOURS = {
    "teal": "#33CDB8FF",
    "slate": "#6F8EA8FF",
    "amber": "#F2A76BFF",
    "violet": "#B49CF0FF",
    "green": "#46C776FF",
    "coral": "#F07A6AFF",
    "blue": "#5B9CF0FF",
}


def calendars(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    """The calendars the person reads, as the Calendar window lists them: their own (My calendar
    first), then Family, then the other shared ones they are in."""

    def order(cal: dict[str, Any]) -> tuple[int, float]:
        rank = 0 if cal.get("main") else 1 if cal.get("kind") == "personal" else 2 if cal.get("family") else 3
        return rank, float(cal.get("created_at") or 0)

    return sorted(cs.readable(store, who), key=order)


def readable(store: dict[str, Any], who: Who, cal_id: str) -> dict[str, Any] | None:
    if cal_id == INVITED:
        return {"id": INVITED, "kind": INVITED} if who.uid and who.kind != "guest" else None
    cal = cs.calendar(store, cal_id)
    return cal if cal and cs.can_read(cal, who) else None


def answer_of(ev: dict[str, Any], uid: str) -> str | None:
    """The person's answer to an invitation ('' not yet), or None when they are not invited."""
    mine = next((i for i in ev.get("invitees") or [] if i.get("user") == uid), None)
    return None if mine is None else str(mine.get("answer") or "")


def invited(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    """The events the person is invited to in calendars they do not read, but those they said no to."""
    out = []
    for ev in store.get("events", []):
        answer = answer_of(ev, who.uid)
        if answer is None or answer == "no" or not ev.get("id"):
            continue
        cal = cs.calendar(store, str(ev.get("calendar") or ""))
        if not cal or not cs.can_read(cal, who):
            out.append(ev)
    return out


def items(store: dict[str, Any], cal_id: str) -> list[tuple[str, dict[str, Any]]]:
    """(kind, item) of every event and task in the calendar."""
    out = []
    for kind, key in KINDS.items():
        out += [(kind, i) for i in store.get(key, []) if i.get("calendar") == cal_id and i.get("id")]
    return out


def items_for(store: dict[str, Any], who: Who, cal_id: str) -> list[tuple[str, dict[str, Any]]]:
    """items(), and for Invitations the events the person is invited to there."""
    if cal_id == INVITED:
        return [("event", e) for e in invited(store, who)] if who.kind != "guest" else []
    return items(store, cal_id)


def find(store: dict[str, Any], who: Who, cal_id: str, item_id: str) -> tuple[str, dict[str, Any]] | None:
    if not readable(store, who, cal_id):
        return None
    return next(((k, i) for k, i in items_for(store, who, cal_id) if i.get("id") == item_id), None)


def invited_tag(store: dict[str, Any], who: Who, zone: str) -> str:
    """Invitations' ctag and sync-token: changes whenever one of its events does, or one comes or goes."""
    marks = sorted((e["id"], etag(e, "event", zone)) for e in invited(store, who))
    return hashlib.sha256(json.dumps(marks).encode("utf-8")).hexdigest()[:24]


PARTSTAT = {"yes": "ACCEPTED", "maybe": "TENTATIVE", "no": "DECLINED", "": "NEEDS-ACTION"}


def people_of(ev: dict[str, Any], names: dict[str, str]) -> dict[str, Any] | None:
    """Who an event names when someone is invited (ical_items.add_people): the organizer (who made
    it), also as the first attendee, then the people at home with their answers and the people
    invited by e-mail. People at home are named by their address at home, never their own e-mail."""
    from backend.services import calendar_invites

    if not ev.get("invitees") and not ev.get("outside"):
        return None
    org = str(ev.get("by") or "")
    me = (names.get(org, ""), calendar_invites.address(org))
    attendees = [(*me, "ACCEPTED", False)]
    for i in ev.get("invitees") or []:
        answer = str(i.get("answer") or "")
        uid = str(i.get("user") or "")
        attendees.append(
            (names.get(uid, ""), calendar_invites.address(uid), PARTSTAT.get(answer, "NEEDS-ACTION"), not answer)
        )
    attendees += [("", f"mailto:{m}", "NEEDS-ACTION", False) for m in ev.get("outside") or []]
    return {"organizer": me, "attendees": attendees}


def etag(item: dict[str, Any], kind: str, zone: str) -> str:
    """A strong ETag from what the phone's copy is made of: the item, the household's time zone and
    the form Kiboto writes. Worked out without writing the iCalendar text."""
    blob = json.dumps([FORMAT, kind, zone, item], sort_keys=True, default=str)
    return '"' + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32] + '"'


def colour(cal: dict[str, Any]) -> str:
    return COLOURS.get(str(cal.get("colour") or ""), COLOURS["teal"])


# --- the change journal ----------------------------------------------------------------------------


def _sync(store: dict[str, Any]) -> dict[str, Any]:
    return store.get("sync") or {}


def ctag(store: dict[str, Any], cal_id: str) -> str:
    sync = _sync(store)
    return f"{sync.get('epoch') or 'new'}-{int((sync.get('cals') or {}).get(cal_id) or 0)}"


def sync_token(store: dict[str, Any]) -> str:
    sync = _sync(store)
    return f"{SYNC_NS}{sync.get('epoch') or 'new'}-{int(sync.get('seq') or 0)}"


def changes(store: dict[str, Any], cal_id: str, token: str) -> tuple[list[str], list[str]] | None:
    """(changed, gone): the item ids of the calendar that changed or went since the token; None when
    the token is not one of this store's or older than what the journal remembers (the phone then
    reads the whole calendar again)."""
    sync = _sync(store)
    if not token.startswith(SYNC_NS):
        return None
    epoch, _, seq_text = token[len(SYNC_NS) :].rpartition("-")
    if epoch != (sync.get("epoch") or "new") or not seq_text.isdigit():
        return None
    seq = int(seq_text)
    if seq > int(sync.get("seq") or 0) or seq < int(sync.get("floor") or 0):
        return None
    last: dict[str, int] = {}
    for entry_seq, entry_cal, item_id, went in sync.get("log") or []:
        if entry_seq > seq and entry_cal == cal_id and not str(item_id).startswith("cal:"):
            last[item_id] = went
    here = {i["id"] for _k, i in items(store, cal_id)}
    changed = sorted(i for i in last if i in here)
    went = sorted(i for i in last if i not in here)
    return changed, went


# --- calendar-query's time-range ------------------------------------------------------------------


def in_range(item: dict[str, Any], kind: str, lo: dt.date | None, hi: dt.date | None) -> bool:
    """Whether an event happens (any of its dates), or a task is due, on a day in [lo, hi). A task
    with no due day is always taken. Days are the household's; a phone's range in UTC is widened to
    whole days, so it may get a little more than it asked for, never less."""
    if lo is None and hi is None:
        return True
    lo = lo or dt.date(1971, 1, 1)
    hi = hi or lo + dt.timedelta(days=366 * 5)
    if kind == "task":
        due = str(item.get("due") or "")
        return not due or lo.isoformat() <= due < hi.isoformat()
    try:
        if (hi - lo).days > 366 * 5:  # a very wide range: every event that starts before its end
            return cs.day_of(item["date"]) < hi
        return bool(cs.occurrences(item, lo, hi))
    except (KeyError, ValueError):
        return False
