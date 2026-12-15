"""A calendar object a phone writes (CalDAV PUT, ADR 0026 step 4) read into Calendar's store: the
reverse of ical_items.object_text, so what Kiboto wrote comes back as it was.

    read_object(body, before)   -> Parsed: "event" or "task", the UID, the store's fields

An event keeps its day and times (moved into the household's time zone), title, place and notes,
its repeat (RRULE, an UNTIL time made the household's last day), the dates taken out (EXDATE, and a
RECURRENCE-ID copy marked CANCELLED), each date changed on its own (a RECURRENCE-ID copy, kept as
only what differs from the repeat) and its alerts as reminders (VALARM). A task keeps its title,
due day, notes and whether it is done. `before` is the item as stored: a reminder that means the
same time as one it had keeps the way it had it ("1d@09:00" stays that, not 1440 minutes).

What Kiboto cannot keep is refused (NotKept, named by its CalDAV precondition): not iCalendar,
another component (VJOURNAL), events and tasks or several UIDs in one object, a copy without its
event, a repeat Kiboto does not work out, extra dates (RDATE, EXRULE), a repeating task, an
attachment over MAX_ATTACH. The organizer and attendees are read apart (Parsed.organizer, .attendees)
for invitations (calendar_invites); other properties (URL, categories, attachments, the phone's own
X- lines) are not kept; the phone reads the event again and sees what Kiboto keeps. The files Kiboto
lists under an event's notes for phones (calendar_files.with_lines) are taken off the notes again, and
the event keeps its files as they were.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from typing import Any

from backend.services import calendar_files, calendar_reminders, ical, ical_items, ical_rrule, ical_tz
from backend.services import calendar_store as cs

CALDAV = "urn:ietf:params:xml:ns:caldav"
MAX_BYTES = 1024 * 1024
MAX_ATTACH = 1024 * 1024
LIMITS = ical.Limits(max_bytes=MAX_BYTES, max_lines=20_000)
KINDS = {"VEVENT": "event", "VTODO": "task"}
TITLE, PLACE, NOTES, TASK_NOTES = 256, 256, 4096, 2048
ALL_DAY_START = calendar_reminders.ALL_DAY_HOUR * 60


class NotKept(ValueError):
    """An object Kiboto refuses; `name` is the CalDAV precondition it breaks (RFC 4791 §5.3.2.1)."""

    def __init__(self, name: str, why: str):
        super().__init__(why)
        self.name = name


@dataclass
class Parsed:
    kind: str
    uid: str
    fields: dict[str, Any] = field(default_factory=dict)
    # an event's ORGANIZER and its ATTENDEEs as (address, PARTSTAT): invitations (ADR 0026 step 8)
    organizer: str = ""
    attendees: list[tuple[str, str]] = field(default_factory=list)
    has_attendees: bool = False


MAX_ATTENDEES = 200


def _people(comp: ical.Component, parsed: Parsed) -> None:
    """The organizer and the attendees a phone wrote, each address once (the first PARTSTAT kept)."""
    parsed.organizer = comp.value("ORGANIZER").strip()
    seen = set()
    for prop in comp.all("ATTENDEE")[:MAX_ATTENDEES]:
        addr = prop.value.strip()
        if addr and addr.lower() not in seen:
            seen.add(addr.lower())
            parsed.attendees.append((addr, (prop.param("PARTSTAT") or "NEEDS-ACTION").upper()))
    parsed.has_attendees = bool(comp.all("ATTENDEE"))


def _bad(why: str) -> NotKept:
    return NotKept("valid-calendar-object-resource", why)


# --- times ---------------------------------------------------------------------------------------


class _Zones:
    """The object's VTIMEZONE blocks and the household's zone, which the store keeps times in."""

    def __init__(self, cal: ical.Component):
        self.blocks = ical_tz.zones_of(cal)
        self.home = ical_tz.household_zone()

    def local(self, prop: ical.Property) -> tuple[dt.date | dt.datetime, int]:
        """The first value as the household's wall-clock time (a date stays a date), and how many
        days the household's day is after the value's own day (-1, 0, 1)."""
        values, zone = ical_tz.parse_value(prop, self.blocks)
        if not values:
            raise _bad(f"{prop.name} has no date")
        value = values[0]
        if not isinstance(value, dt.datetime):
            return value, 0
        zone = ical_items.home_if_floating(prop, zone)
        here = value.replace(tzinfo=zone).astimezone(self.home).replace(tzinfo=None)
        return here, (here.date() - value.date()).days

    def days(self, prop: ical.Property) -> list[str]:
        """Each value of an EXDATE or RECURRENCE-ID as the household's day."""
        values, zone = ical_tz.parse_value(prop, self.blocks)
        zone = ical_items.home_if_floating(prop, zone)
        out = []
        for value in values:
            if isinstance(value, dt.datetime):
                value = value.replace(tzinfo=zone).astimezone(self.home).replace(tzinfo=None).date()
            out.append(value.isoformat())
        return out


def _clock(value: dt.date | dt.datetime) -> str:
    return value.strftime("%H:%M") if isinstance(value, dt.datetime) else ""


def _when(comp: ical.Component, zones: _Zones) -> tuple[dict[str, str], int]:
    """date, time ('' all day), end_date, end_time of an event or a RECURRENCE-ID copy, and how many
    days its day moved going into the household's zone."""
    start_prop = comp.get("DTSTART")
    if start_prop is None:
        raise _bad("an event has no start")
    start, moved = zones.local(start_prop)
    end: dt.date | dt.datetime | None = None
    if comp.get("DTEND") is not None:
        end = zones.local(comp.get("DTEND"))[0]  # type: ignore[arg-type]
        if isinstance(end, dt.datetime) != isinstance(start, dt.datetime):
            end = None
    elif comp.get("DURATION") is not None:
        length = ical_items._duration(comp.value("DURATION"))
        end = start + length if length is not None else None
    if not isinstance(start, dt.datetime):
        last = (end - dt.timedelta(days=1)) if isinstance(end, dt.date) else start  # an all-day end is the day after
        last = max(last, start)
        return {"date": start.isoformat(), "time": "", "end_date": last.isoformat(), "end_time": ""}, moved
    end = end if isinstance(end, dt.datetime) and end >= start else start
    when = {"date": start.date().isoformat(), "time": _clock(start)}
    return {**when, "end_date": end.date().isoformat(), "end_time": _clock(end)}, moved


# --- the repeat ----------------------------------------------------------------------------------


def _rule(comp: ical.Component, zones: _Zones, start: dt.date | dt.datetime, moved: int) -> str:
    """The RRULE as the store keeps it: as written, its UNTIL made the household's last day, and the
    weekdays moved when going into the household's zone moved the day."""
    if len(comp.all("RRULE")) > 1 or comp.get("RDATE") is not None or comp.get("EXRULE") is not None:
        raise _bad("only one repeat rule and no extra dates")
    text = comp.value("RRULE").strip()
    if not text:
        return ""
    rule = ical_rrule.parse_rule(text)
    if rule.unsupported or len(text) > 512:
        raise _bad("a repeat Kiboto does not work out")
    if moved and (rule.bymonthday or rule.bysetpos or any(n for n, _d in rule.byday)):
        raise _bad("a repeat on days of the month in another time zone")
    parts = []
    for part in filter(None, text.split(";")):
        key, _, value = part.partition("=")
        key = key.strip().upper()
        if key == "UNTIL":
            value = _last_day(value, zones, start)
        elif key == "BYDAY" and moved:
            value = ",".join(ical_rrule.DAYS[(d + moved) % 7] for _n, d in rule.byday)
        parts.append(f"{key}={value}")
    return ";".join(parts)


def _last_day(value: str, zones: _Zones, start: dt.date | dt.datetime) -> str:
    """An UNTIL as the household's last day: a UTC time is moved into the zone, and a day whose last
    start would come after UNTIL ends the day before."""
    try:
        until = ical_rrule.parse_until(value)
    except ValueError as e:
        raise _bad("a repeat ends on no date") from e
    if not isinstance(until, dt.datetime):
        return until.strftime("%Y%m%d")
    if until.tzinfo is not None:
        until = until.astimezone(zones.home).replace(tzinfo=None)
    day = until.date()
    if isinstance(start, dt.datetime) and until.time() < start.time():
        day -= dt.timedelta(days=1)
    return day.strftime("%Y%m%d")


# --- alerts --------------------------------------------------------------------------------------


def alarm_offset(reminder: int | str, timed: bool, start: int) -> int:
    """Minutes from the event's start that ical_items writes for a stored reminder."""
    at = cs.remind_at(reminder)
    if at:
        return at[1] - at[0] * 1440 - start
    return -int(reminder) if timed else ALL_DAY_START - int(reminder)


def _reminder(offset: int, timed: bool, start: int, before: dict[int, int | str]) -> int | str:
    """The stored reminder an alert `offset` minutes from the start stands for: the item's own way of
    saying that time, else minutes before, else "N days before at HH:MM", else the nearest earlier
    choice (a phone's 7 minutes before becomes 10)."""
    if offset in before:
        return before[offset]
    minutes = -offset if timed else ALL_DAY_START - offset
    if minutes in cs.REMIND_CHOICES:
        return minutes
    total = offset + (start if timed else 0)  # minutes from midnight of the start's day
    days = -(total // 1440)
    if 1 <= days <= 7:
        at = total + days * 1440
        return f"{days}d@{at // 60:02d}:{at % 60:02d}"
    if minutes <= 0:
        return 0
    return next((c for c in cs.REMIND_CHOICES if c >= minutes), cs.REMIND_CHOICES[-1])


def _reminders(comp: ical.Component, when: dict[str, str], before: dict[str, Any]) -> list[int | str]:
    timed = bool(when["time"])
    start = cs.minutes_of(when["time"]) if timed else 0
    length = int(cs.length_of(when).total_seconds() // 60)
    # an alert the phone left as it was (Kiboto wrote it from the old start) or one meaning the same
    # time from the new start keeps the way the item said it
    old_start = cs.minutes_of(str(before.get("time") or ""))
    had = {alarm_offset(r, bool(before.get("time")), old_start): r for r in before.get("reminders") or []}
    had.update({alarm_offset(r, timed, start): r for r in before.get("reminders") or []})
    out: list[int | str] = []
    for alarm in comp.subs("VALARM"):
        trigger = alarm.get("TRIGGER")
        if alarm.value("ACTION").upper() == "NONE" or trigger is None:
            continue  # a phone's placeholder for "no alert"
        if (trigger.param("VALUE") or "").upper() == "DATE-TIME":
            continue  # a fixed time: Kiboto's reminders are before the start
        offset = ical_items._duration(trigger.value)
        if offset is None:
            continue
        minutes = int(offset.total_seconds() // 60)
        if (trigger.param("RELATED") or "").upper() == "END":
            minutes += length
        value = _reminder(minutes, timed, start, had)
        if value not in out:
            out.append(value)
    return sorted(out, key=cs.remind_order)[: cs.MAX_REMINDERS]


# --- one object ----------------------------------------------------------------------------------


def _text(comp: ical.Component, name: str, limit: int, one_line: bool = False) -> str:
    value = comp.text(name)
    return (value.replace("\r", "").replace("\n", " ") if one_line else value.replace("\r", "")).strip()[:limit]


def _components(cal: ical.Component) -> tuple[str, str, list[ical.Component]]:
    comps = []
    for comp in cal.children:
        if comp.name in KINDS:
            comps.append(comp)
        elif comp.name != "VTIMEZONE":
            raise NotKept("supported-calendar-component", f"{comp.name} is not kept")
    if not comps:
        raise _bad("no event or task")
    kinds = {c.name for c in comps}
    uids = {c.value("UID") for c in comps}
    if len(kinds) > 1 or len(uids) > 1 or not next(iter(uids)):
        raise _bad("one event or task, with one UID")
    for comp in comps:
        for attach in comp.all("ATTACH"):
            if len(attach.value) > MAX_ATTACH:
                raise NotKept("max-resource-size", "an attachment is too large")
    return KINDS[comps[0].name], next(iter(uids)), comps


def _task(comp: ical.Component, zones: _Zones, before: dict[str, Any]) -> dict[str, Any]:
    if comp.get("RRULE") is not None or comp.get("RECURRENCE-ID") is not None:
        raise _bad("a task does not repeat")
    due = ""
    if comp.get("DUE") is not None:
        value = zones.local(comp.get("DUE"))[0]  # type: ignore[arg-type]
        due = (value.date() if isinstance(value, dt.datetime) else value).isoformat()
    done = comp.value("STATUS").upper() == "COMPLETED" or comp.get("COMPLETED") is not None
    out: dict[str, Any] = {"title": _text(comp, "SUMMARY", TITLE, True), "due": due}
    out["notes"] = _text(comp, "DESCRIPTION", TASK_NOTES)
    out["done"] = done
    out["done_at"] = (
        (before.get("done_at") or time.time()) if done and before.get("done") else time.time() if done else 0
    )
    return out


def _notes(comp: ical.Component, before: dict[str, Any]) -> str:
    """An event's notes as the phone sent them, without the files Kiboto listed under them."""
    text = calendar_files.without_lines(comp.text("DESCRIPTION").replace("\r", ""), before)
    return text.strip()[:NOTES]


def _own(
    copy: ical.Component, zones: _Zones, master: dict[str, Any], occ: str, had: dict[str, Any], notes: str
) -> dict[str, Any]:
    """What one date changed on its own differs from the repeat; the stored copy when it means the same."""
    fields = {**_when(copy, zones)[0], "title": _text(copy, "SUMMARY", TITLE, True)}
    fields["location"] = _text(copy, "LOCATION", PLACE)
    fields["notes"] = notes
    plain = cs.when_of({**master, "overrides": {}}, occ)
    if had and {**plain, **had} == {**plain, **fields}:
        return had
    return {k: v for k, v in fields.items() if plain.get(k) != v}


def _event(comps: list[ical.Component], zones: _Zones, before: dict[str, Any]) -> dict[str, Any]:
    masters = [c for c in comps if c.get("RECURRENCE-ID") is None]
    if len(masters) != 1:
        raise _bad("one event, with its changed dates as copies")
    master = masters[0]
    when, moved = _when(master, zones)
    out: dict[str, Any] = {**when, "title": _text(master, "SUMMARY", TITLE, True)}
    out["location"] = _text(master, "LOCATION", PLACE)
    out["notes"] = _notes(master, before)
    start = cs.start_of(when)
    out["rrule"] = _rule(master, zones, start, moved)
    exdates: list[str] = []
    for prop in master.all("EXDATE"):
        exdates += [d for d in zones.days(prop) if d not in exdates]
    overrides: dict[str, Any] = {}
    for copy in comps:
        rid = copy.get("RECURRENCE-ID")
        if rid is None or not out["rrule"]:
            continue
        occ = zones.days(rid)[:1]
        if not occ or occ[0] in exdates:
            continue
        if copy.value("STATUS").upper() == "CANCELLED":
            exdates.append(occ[0])
            continue
        had = (before.get("overrides") or {}).get(occ[0]) or {}
        overrides[occ[0]] = _own(copy, zones, out, occ[0], had, _notes(copy, before))
    out["exdates"], out["overrides"] = exdates, {k: v for k, v in overrides.items() if k not in exdates}
    out["reminders"] = _reminders(master, when, before)
    return out


def read_object(body: bytes, before: dict[str, Any] | None = None) -> Parsed:
    """The event or task in a phone's PUT body, as the store's fields. Raises NotKept."""
    try:
        cal = ical.parse(body, LIMITS)
    except ical.ICalError as e:
        raise NotKept("valid-calendar-data", str(e)) from e
    return read_calendar(cal, before)


def read_calendar(cal: ical.Component, before: dict[str, Any] | None = None) -> Parsed:
    """The one event or task (with its changed dates) in a calendar already read. Raises NotKept."""
    kind, uid, comps = _components(cal)
    zones = _Zones(cal)
    try:
        if kind == "task":
            if len(comps) > 1:
                raise _bad("a task does not repeat")
            return Parsed(kind, uid, _task(comps[0], zones, before or {}))
        parsed = Parsed(kind, uid, _event(comps, zones, before or {}))
        _people(next(c for c in comps if c.get("RECURRENCE-ID") is None), parsed)
        return parsed
    except (ValueError, OverflowError) as e:
        if isinstance(e, NotKept):
            raise
        raise _bad(f"a date Kiboto cannot read: {e}") from e
