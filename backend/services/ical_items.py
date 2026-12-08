"""Calendar files to and from the items the Calendar shows (CalDAV plan step 0).

feed_items()   a subscribed feed (Google, school, holidays) as the items /api/calendar/events serves:
               repeating events on every start from PAST_DAYS ago to AHEAD_DAYS ahead, a RECURRENCE-ID
               replacing the start it changed, each time moved from its own zone into the household's.
export_text()  a person's notes and reminders as one .ics file: escaped text, folded lines, timed items
               with TZID and the household zone's VTIMEZONE, all-day items as VALUE=DATE.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from backend.services import calendar_reminders, ical, ical_rrule, ical_tz

PAST_DAYS = 92
AHEAD_DAYS = 366
MAX_ITEMS = 20_000  # one feed, every start in the window together
PRODID = "-//Kiboto//Desktop Calendar 1.0//EN"
CALNAME = "Kiboto Reminders & Notes"
_HHMM = re.compile(r"\A([01]\d|2[0-3]):([0-5]\d)\Z")


def _duration(text: str) -> dt.timedelta | None:
    """An RFC 5545 DURATION (P1W, PT1H30M, -P1D) read in one pass; None when it is not one."""
    text = text.strip().upper()
    sign = -1 if text.startswith("-") else 1
    text = text.lstrip("+-")
    if not text.startswith("P") or len(text) > 32:
        return None
    total, num, in_time = 0, "", False
    units = {"W": 604800, "D": 86400, "H": 3600, "M": 60, "S": 1}
    for ch in text[1:]:
        if ch.isdigit():
            num += ch
        elif ch == "T":
            in_time = True
        elif ch in units and num and (in_time or ch in "WD"):
            total += int(num) * units[ch]
            num = ""
        else:
            return None
    return None if num else dt.timedelta(seconds=sign * total)


def _in_zone(values: list, frm: dt.tzinfo, to: dt.tzinfo) -> list:
    """Wall-clock times read in one zone, as wall-clock times in another (dates stay dates)."""
    if frm is to:
        return values
    return [
        v.replace(tzinfo=frm).astimezone(to).replace(tzinfo=None) if isinstance(v, dt.datetime) else v for v in values
    ]


def _values(ev: ical.Component, name: str, blocks: dict, zone: dt.tzinfo) -> list:
    out: list = []
    for prop in ev.all(name)[:50]:
        vals, vzone = ical_tz.parse_value(prop, blocks)
        out += _in_zone(vals, home_if_floating(prop, vzone), zone)
    return out


def home_if_floating(prop: ical.Property, zone: dt.tzinfo) -> dt.tzinfo:
    return ical_tz.household_zone() if ical_tz.floating(prop) else zone


class _Feed:
    """One feed being read: its zones, the window and the item fields every item shares."""

    def __init__(self, cal: ical.Component, base: dict[str, Any], now: dt.datetime):
        self.blocks = ical_tz.zones_of(cal)
        self.home = ical_tz.household_zone()
        self.base = base
        self.lo = now - dt.timedelta(days=PAST_DAYS)
        self.hi = now + dt.timedelta(days=AHEAD_DAYS)

    def start_of(self, ev: ical.Component) -> tuple[dt.date | dt.datetime, dt.tzinfo] | None:
        prop = ev.get("DTSTART")
        if prop is None:
            return None
        vals, zone = ical_tz.parse_value(prop, self.blocks)
        return (vals[0], home_if_floating(prop, zone)) if vals else None

    def length(self, ev: ical.Component, start: dt.date | dt.datetime, zone: dt.tzinfo) -> dt.timedelta | None:
        end = ev.get("DTEND")
        if end is not None:
            vals, ezone = ical_tz.parse_value(end, self.blocks)
            vals = _in_zone(vals, home_if_floating(end, ezone), zone)
            if vals and isinstance(vals[0], dt.datetime) == isinstance(start, dt.datetime):
                return vals[0] - start
            return None
        return _duration(ev.value("DURATION")) if ev.get("DURATION") else None

    def item(self, ev: ical.Component, start, zone: dt.tzinfo, length, unsupported: bool) -> dict[str, Any]:
        out = {**self.base, "id": str(uuid.uuid4())}
        out["title"] = ev.text("SUMMARY").replace("\n", " ").strip()
        if ev.get("DESCRIPTION"):
            out["description"] = ev.text("DESCRIPTION")
        if isinstance(start, dt.datetime):
            local = start.replace(tzinfo=zone).astimezone(self.home)
            out["date"], out["time"] = local.date().isoformat(), local.strftime("%H:%M")
            if length is not None:
                out["end_time"] = (local + length).astimezone(self.home).strftime("%H:%M")
        else:
            out["date"], out["time"] = start.isoformat(), ""
        if ev.get("LOCATION"):
            out["location"] = ev.text("LOCATION")
        if ev.get("UID"):
            out["uid"] = ev.value("UID")
        if unsupported:
            out["unsupported_repeat"] = True
        return out

    def window(self, start, zone: dt.tzinfo) -> tuple:
        if isinstance(start, dt.datetime):
            return tuple(t.astimezone(zone).replace(tzinfo=None) for t in (self.lo, self.hi))
        return (self.lo.astimezone(self.home).date(), self.hi.astimezone(self.home).date())

    def instances(self, ev: ical.Component, overrides: list[ical.Component]) -> list[dict[str, Any]]:
        found = self.start_of(ev)
        if found is None or not ev.text("SUMMARY").strip():
            return []
        start, zone = found
        length = self.length(ev, start, zone)
        rrule, rdates = ev.value("RRULE"), _values(ev, "RDATE", self.blocks, zone)
        if not rrule and not rdates:
            return [self.item(ev, start, zone, length, False)]  # a single event shows whenever it is
        exp = ical_rrule.expand(
            start,
            rrule or None,
            self.window(start, zone),
            exdates=_values(ev, "EXDATE", self.blocks, zone),
            rdates=rdates,
            zone=zone,
        )
        changed = set()
        for ov in overrides:
            changed.update(_values(ov, "RECURRENCE-ID", self.blocks, zone))
        out = [self.item(ev, s, zone, length, exp.unsupported) for s in exp.starts if s not in changed]
        for ov in overrides:
            out += self.moved(ov)
        return out

    def moved(self, ov: ical.Component) -> list[dict[str, Any]]:
        """An override (RECURRENCE-ID) at its own time, when that is in the window."""
        found = self.start_of(ov)
        if found is None or not ov.text("SUMMARY").strip() or ov.value("STATUS").upper() == "CANCELLED":
            return []
        start, zone = found
        lo, hi = self.window(start, zone)
        if not lo <= start < hi:
            return []
        return [self.item(ov, start, zone, self.length(ov, start, zone), False)]


def feed_items(text: str, feed_id: str, feed_name: str, feed_color: str, now: dt.datetime | None = None):
    """The items of a subscribed feed. Raises ical.ICalError when it is not a calendar or over a limit."""
    cal = ical.parse(text, ical.FEED_LIMITS, lenient=True)
    base = {
        "feed_id": feed_id,
        "feed_name": feed_name,
        "feed_color": feed_color,
        "type": "event",
        "source": "synced",
        "completed": False,
    }
    feed = _Feed(cal, base, now or dt.datetime.now(dt.UTC))
    masters: list[ical.Component] = []
    overrides: dict[str, list[ical.Component]] = {}
    for ev in cal.subs("VEVENT"):
        uid = ev.value("UID")
        if uid and not ical.valid_uid(uid):
            continue
        if ev.get("RECURRENCE-ID") is not None and uid:
            overrides.setdefault(uid, []).append(ev)
        else:
            masters.append(ev)
    items: list[dict[str, Any]] = []
    seen = set()
    for ev in masters:
        uid = ev.value("UID")
        seen.add(uid)
        items += feed.instances(ev, overrides.get(uid, []) if uid else [])
        if len(items) >= MAX_ITEMS:
            return items[:MAX_ITEMS]
    for uid, ovs in overrides.items():
        if uid not in seen:  # a changed start whose series isn't in the feed still shows
            for ov in ovs:
                items += feed.moved(ov)
    return items[:MAX_ITEMS]


# --- export ----------------------------------------------------------------------------------------


def _uid(note_id: str) -> str:
    uid = f"{note_id}@kiboto.local"
    return uid if note_id and ical.valid_uid(uid) else f"{uuid.uuid4()}@kiboto.local"


def _alarm(n: dict[str, Any], summary: str, timed: bool) -> ical.Component | None:
    """The note's reminder as a VALARM: -PT<n>M before a timed start; an all-day note's counts from
    09:00 of its day, which is 540 minutes after the day's start."""
    minutes = n.get("remind_minutes")
    if minutes is None or not calendar_reminders.valid_minutes(minutes):
        return None
    offset = -minutes if timed else calendar_reminders.ALL_DAY_HOUR * 60 - minutes
    alarm = ical.Component("VALARM")
    alarm.add("ACTION", "DISPLAY")
    alarm.add("TRIGGER", f"-PT{-offset}M" if offset < 0 else f"PT{offset}M")
    alarm.add_text("DESCRIPTION", summary)
    return alarm


def _event(n: dict[str, Any], zone_name: str, stamp: str) -> tuple[ical.Component, int] | None:
    try:
        day = dt.date.fromisoformat(str(n.get("date") or ""))
    except ValueError:
        return None
    ev = ical.Component("VEVENT")
    ev.add("UID", _uid(str(n.get("id") or "")))
    ev.add("DTSTAMP", stamp)
    clock = _HHMM.match(str(n.get("time") or "").strip())
    if clock:
        when = dt.datetime.combine(day, dt.time(int(clock.group(1)), int(clock.group(2))))
        ev.add("DTSTART", when.strftime("%Y%m%dT%H%M%S"), [("TZID", [zone_name])])
    else:
        ev.add("DTSTART", day.strftime("%Y%m%d"), [("VALUE", ["DATE"])])
    summary = str(n.get("title") or "Note")
    ev.add_text("SUMMARY", summary)
    if n.get("description"):
        ev.add_text("DESCRIPTION", str(n["description"]))
    ev.add_text("CATEGORIES", str(n.get("category") or "Personal"))
    ev.add("STATUS", "COMPLETED" if n.get("completed") else "CONFIRMED")
    alarm = _alarm(n, summary, bool(clock))
    if alarm:
        ev.children.append(alarm)
    return ev, (day.year if clock else 0)


def export_text(notes: list[dict[str, Any]], zone_name: str | None = None, now: dt.datetime | None = None) -> str:
    """The notes as an .ics file (CRLF line ends, lines folded at 75 octets)."""
    zone_name = zone_name if zone_name and ical_tz.known_name(zone_name) else ical_tz.household_zone_name()
    stamp = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    cal = ical.Component("VCALENDAR")
    cal.add("VERSION", "2.0")
    cal.add("PRODID", PRODID)
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")
    cal.add_text("X-WR-CALNAME", CALNAME)
    cal.add_text("X-WR-TIMEZONE", zone_name)
    events, years = [], []
    for n in notes:
        made = _event(n, zone_name, stamp)
        if made:
            events.append(made[0])
            if made[1]:
                years.append(made[1])
    if years:
        cal.children.append(ical_tz.vtimezone(zone_name, min(years), max(years)))
    cal.children += events
    return ical.serialize(cal)
