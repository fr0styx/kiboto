"""Copies the office suite's family calendar into Kiboto's Family calendar, once (ADR 0026 step 5,
the owner's answer 13): no live link; the office suite keeps its own.

It reads only the read-only path the household already set up: the office suite's own subscription
link (its Calendar › Share › Copy subscription link), which a person added as a link in Calendar and
which family_dav.family_calendar_url lets Kiboto read on this NAS. It asks for no password and keeps
none.

    groups(cal)      -> each UID's event (with its changed dates) or task, as a calendar of its own
    copy(cal, who)   -> Counts: events and tasks that came in, already here, not kept

Safe to run twice: an event or task whose UID is already in Family, or in Recently deleted from it,
is left as it is, so what was changed or deleted in Kiboto since stays so and nothing comes twice.
Each event or task is read as a phone's would be (ical_store_in), so what Kiboto cannot keep (a
repeat it does not work out, extra dates) is counted as not kept and the rest still comes in.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from backend.services import caldav_view, caldav_write, ical, ical_store_in
from backend.services import calendar_store as cs
from backend.services.calendar_store import CalendarError, Who

MAX_ITEMS = 5000  # new events and tasks one copy brings in; the rest are counted as not kept


@dataclass
class Counts:
    events: int = 0
    tasks: int = 0
    already: int = 0
    skipped: int = 0


def groups(cal: ical.Component) -> tuple[list[ical.Component], int]:
    """Each UID's events or task as a calendar of its own (with the calendar's time zones), and how
    many components had no usable UID."""
    zones = [c for c in cal.children if c.name == "VTIMEZONE"]
    by_uid: dict[str, list[ical.Component]] = {}
    bad = 0
    for comp in cal.children:
        if comp.name not in ical_store_in.KINDS:
            continue
        uid = comp.value("UID")
        if not uid.strip() or not ical.valid_uid(uid):
            bad += 1
            continue
        by_uid.setdefault(uid, []).append(comp)
    return [ical.Component("VCALENDAR", list(cal.props), [*zones, *comps]) for comps in by_uid.values()], bad


# every UID a copy brought in or found there, kept for good (A11-REL-18): an event deleted more than
# 30 days ago, or moved out of Family, is not brought back by a later copy; at most this many, the
# oldest going first
COPIED_KEEP = 50_000


def _known(store: dict[str, Any], cal_id: str) -> set[str]:
    """The UIDs in the calendar, in Recently deleted from it, and those an earlier copy brought in."""
    here = {caldav_write.uid_of(i) for _kind, i in caldav_view.items(store, cal_id)}
    gone = {
        caldav_write.uid_of(d["item"])
        for d in store.get("deleted", [])
        if isinstance(d.get("item"), dict) and d["item"].get("calendar") == cal_id
    }
    return here | gone | {str(u) for u in store.get("office_copied") or []}


def _remember(store: dict[str, Any], uids: list[str]) -> None:
    kept = [u for u in store.get("office_copied") or [] if u not in set(uids)]
    store["office_copied"] = (kept + uids)[-COPIED_KEEP:]


def _uid(part: ical.Component) -> str:
    return next(c.value("UID") for c in part.children if c.name in ical_store_in.KINDS)


def copy(cal: ical.Component, who: Who) -> Counts:
    """Copies the calendar's events and tasks into Family; those whose UID is there already stay."""
    parts, bad = groups(cal)

    def change(store: dict[str, Any]) -> Counts:
        family = cs.family_of(store)
        if not cs.can_change(family, who):
            raise CalendarError(403, "You can look at this calendar but not change it.", "calendar_look_only")
        known = _known(store, family["id"])
        most = min(MAX_ITEMS, cs.room_for(store, who.uid))  # and the person's own MAX_ITEMS
        counts = Counts(skipped=bad)
        now = time.time()
        seen: list[str] = []
        for part in parts:
            uid = _uid(part)
            if uid in known:
                counts.already += 1
                seen.append(uid)
                continue
            if counts.events + counts.tasks >= most:
                counts.skipped += 1
                continue
            try:
                parsed = ical_store_in.read_calendar(part)
            except (ValueError, OverflowError, TypeError):  # NotKept and what the reading refuses
                counts.skipped += 1
                continue
            item = {"id": cs.new_id(), "calendar": family["id"], "by": who.uid, "created_at": now}
            caldav_write.apply_fields(item, parsed.kind, parsed.fields, parsed.uid)
            item["updated_at"] = now
            store.setdefault(caldav_view.KINDS[parsed.kind], []).append(item)
            known.add(uid)
            seen.append(uid)
            if parsed.kind == "event":
                counts.events += 1
            else:
                counts.tasks += 1
        _remember(store, list(dict.fromkeys(seen)))
        return counts

    return cs.transact(change)


def import_ics(cal: ical.Component, who: Who, calendar_id: str = "") -> tuple[Counts, str]:
    """Imports events and tasks from an `.ics` calendar into `calendar_id` (or the caller's personal main calendar)."""
    parts, bad = groups(cal)

    def change(store: dict[str, Any]) -> tuple[Counts, str]:
        if calendar_id:
            target = cs.changeable_or_refuse(store, calendar_id, who)
        else:
            target = cs.personal_of(store, who.uid)
        if not cs.can_change(target, who):
            raise CalendarError(403, "You can look at this calendar but not change it.", "calendar_look_only")
        cal_id = str(target["id"])
        here = {caldav_write.uid_of(i) for _kind, i in caldav_view.items(store, cal_id)}
        most = min(MAX_ITEMS, cs.room_for(store, who.uid))
        counts = Counts(skipped=bad)
        now = time.time()
        for part in parts:
            uid = _uid(part)
            if uid in here:
                counts.already += 1
                continue
            if counts.events + counts.tasks >= most:
                counts.skipped += 1
                continue
            try:
                parsed = ical_store_in.read_calendar(part)
            except (ValueError, OverflowError, TypeError):
                counts.skipped += 1
                continue
            item = {"id": cs.new_id(), "calendar": cal_id, "by": who.uid, "created_at": now}
            caldav_write.apply_fields(item, parsed.kind, parsed.fields, parsed.uid)
            item["updated_at"] = now
            store.setdefault(caldav_view.KINDS[parsed.kind], []).append(item)
            here.add(uid)
            if parsed.kind == "event":
                counts.events += 1
            else:
                counts.tasks += 1
        return counts, cal_id

    return cs.transact(change)
