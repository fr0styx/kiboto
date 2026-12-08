"""Time zones in calendar files (CalDAV plan step 0): reading TZID, writing VTIMEZONE.

A TZID is read, in this order, as
    1. an IANA name ("Europe/Berlin"), also inside a path ("/mozilla.org/20050126_1/Europe/Berlin");
    2. a Windows name Outlook and Exchange write ("W. Europe Standard Time"), from WINDOWS_ZONES;
    3. the offsets and change rules in the file's own VTIMEZONE block of that name;
    4. the household's time zone (General), when nothing else says where the time is.

Kiboto writes the household's zone as a VTIMEZONE built from the zone database's own changes, so a
phone that does not know the name still places every time right.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.services import ical, ical_rrule

# Windows time zone names (CLDR windowsZones, territory 001), the ones Outlook writes most
WINDOWS_ZONES = {
    "Dateline Standard Time": "Etc/GMT+12",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles",
    "US Mountain Standard Time": "America/Phoenix",
    "Mountain Standard Time": "America/Denver",
    "Central America Standard Time": "America/Guatemala",
    "Central Standard Time": "America/Chicago",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Canada Central Standard Time": "America/Regina",
    "SA Pacific Standard Time": "America/Bogota",
    "Eastern Standard Time": "America/New_York",
    "US Eastern Standard Time": "America/Indianapolis",
    "Venezuela Standard Time": "America/Caracas",
    "Atlantic Standard Time": "America/Halifax",
    "SA Western Standard Time": "America/La_Paz",
    "Pacific SA Standard Time": "America/Santiago",
    "Newfoundland Standard Time": "America/St_Johns",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Buenos_Aires",
    "SA Eastern Standard Time": "America/Cayenne",
    "Greenland Standard Time": "America/Godthab",
    "UTC": "Etc/UTC",
    "Coordinated Universal Time": "Etc/UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "Central European Standard Time": "Europe/Warsaw",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "GTB Standard Time": "Europe/Bucharest",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Kiev",
    "Israel Standard Time": "Asia/Jerusalem",
    "Egypt Standard Time": "Africa/Cairo",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Turkey Standard Time": "Europe/Istanbul",  # gitleaks:allow (a Windows time zone name, no secret)
    "Russian Standard Time": "Europe/Moscow",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "Iran Standard Time": "Asia/Tehran",
    "Pakistan Standard Time": "Asia/Karachi",
    "India Standard Time": "Asia/Calcutta",
    "Nepal Standard Time": "Asia/Katmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "SE Asia Standard Time": "Asia/Bangkok",
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "AUS Central Standard Time": "Australia/Darwin",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "W. Australia Standard Time": "Australia/Perth",
    "New Zealand Standard Time": "Pacific/Auckland",
}


@lru_cache(maxsize=256)
def _iana(name: str) -> ZoneInfo | None:
    if not name or len(name) > 128 or ".." in name or name.startswith("/"):
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def iana_zone(tzid: str) -> ZoneInfo | None:
    """The zone database's zone for a TZID (an IANA name, one inside a path, or a Windows name)."""
    tzid = str(tzid or "").strip().strip('"')
    found = _iana(tzid) or _iana(WINDOWS_ZONES.get(tzid, ""))
    if found or "/" not in tzid:
        return found
    parts = [p for p in tzid.split("/") if p]
    for n in (3, 2, 1):  # the IANA name at the end of a path ("/mozilla.org/…/America/Argentina/Salta")
        if len(parts) >= n and (zone := _iana("/".join(parts[-n:]))):
            return zone
    return None


def known_name(name: str) -> bool:
    """Whether `name` is an IANA zone this machine's zone database has."""
    return _iana(str(name or "")) is not None


def household_zone_name() -> str:
    """The household's time zone (General, else the container's TZ), "UTC" when neither is set."""
    try:
        from backend.services.identity import get_identity

        name = str(get_identity().get("timezone") or "")
    except (OSError, ValueError):
        name = ""
    return name if _iana(name) else "UTC"


def household_zone() -> ZoneInfo:
    return _iana(household_zone_name()) or ZoneInfo("UTC")


# --- a VTIMEZONE block of the file, for a TZID no database knows ---------------------------------


def _offset(text: str) -> dt.timedelta | None:
    text = text.strip()
    if len(text) not in (5, 7) or text[0] not in "+-" or not text[1:].isdigit():
        return None
    secs = int(text[1:3]) * 3600 + int(text[3:5]) * 60 + (int(text[5:7]) if len(text) == 7 else 0)
    if secs >= 86400:
        return None
    return dt.timedelta(seconds=-secs if text[0] == "-" else secs)


class VTimezoneInfo(dt.tzinfo):
    """A tzinfo made from a VTIMEZONE: its STANDARD and DAYLIGHT onsets, worked out per year."""

    def __init__(self, comp: ical.Component):
        self.tzid = comp.value("TZID")
        self._rules: list[tuple[dt.datetime, str, dt.timedelta, dt.timedelta, str, bool]] = []
        for sub in comp.children[:20]:
            if sub.name not in ("STANDARD", "DAYLIGHT"):
                continue
            start = _naive(sub.value("DTSTART"))
            frm, to = _offset(sub.value("TZOFFSETFROM")), _offset(sub.value("TZOFFSETTO"))
            if start is None or frm is None or to is None:
                continue
            self._rules.append((start, sub.value("RRULE"), frm, to, sub.text("TZNAME"), sub.name == "DAYLIGHT"))
        self._rules.sort(key=lambda r: r[0])
        self._years: dict[int, list[tuple[dt.datetime, dt.timedelta, str, bool, dt.timedelta]]] = {}

    def usable(self) -> bool:
        return bool(self._rules)

    def _onsets(self, year: int) -> list[tuple[dt.datetime, dt.timedelta, str, bool, dt.timedelta]]:
        if year not in self._years:
            if len(self._years) > 64:
                self._years.clear()
            lo, hi = dt.datetime(max(1, year - 1), 1, 1), dt.datetime(min(dt.MAXYEAR, year + 1), 1, 1)
            found = []
            for start, rrule, frm, to, name, dst in self._rules:
                starts = ical_rrule.expand(start, rrule or None, (lo, hi)).starts if rrule else [start]
                found += [(s, to, name, dst, frm) for s in starts if isinstance(s, dt.datetime) and s < hi]
            self._years[year] = sorted(found, key=lambda f: f[0])
        return self._years[year]

    def _at(self, when: dt.datetime | None) -> tuple[dt.timedelta, str, bool, dt.timedelta]:
        when = (when or dt.datetime(2000, 1, 1)).replace(tzinfo=None)
        last = None
        for onset in self._onsets(when.year):
            if onset[0] <= when:
                last = onset
        if last is None:
            earlier = [r for r in self._rules if r[0] <= when] or self._rules[:1]
            start, _rule, frm, to, name, dst = earlier[-1]
            return (to, name, dst, frm) if start <= when else (frm, name, False, frm)
        return last[1], last[2], last[3], last[4]

    def utcoffset(self, when: dt.datetime | None) -> dt.timedelta:
        return self._at(when)[0]

    def dst(self, when: dt.datetime | None) -> dt.timedelta:
        to, _name, is_dst, frm = self._at(when)
        return to - frm if is_dst else dt.timedelta(0)

    def tzname(self, when: dt.datetime | None) -> str:
        return self._at(when)[1] or self.tzid


def zones_of(cal: ical.Component) -> dict[str, ical.Component]:
    """The calendar's VTIMEZONE blocks by TZID."""
    return {c.value("TZID"): c for c in cal.subs("VTIMEZONE") if c.value("TZID")}


def resolve(tzid: str, blocks: dict[str, ical.Component] | None = None) -> dt.tzinfo:
    """Where a TZID's times are: the database zone, else its VTIMEZONE block, else the household's zone."""
    found = iana_zone(tzid)
    if found:
        return found
    block = (blocks or {}).get(str(tzid or "").strip().strip('"'))
    if block is not None:
        info = VTimezoneInfo(block)
        if info.usable():
            return info
    return household_zone()


# --- date and time values -------------------------------------------------------------------------


def _naive(value: str) -> dt.datetime | None:
    value = value.strip().upper().rstrip("Z")
    try:
        if len(value) == 15 and value[8] == "T":
            return dt.datetime.strptime(value, "%Y%m%dT%H%M%S")
        if len(value) == 13 and value[8] == "T":
            return dt.datetime.strptime(value, "%Y%m%dT%H%M")
    except ValueError:
        return None
    return None


def parse_value(prop: ical.Property, blocks: dict[str, ical.Component] | None = None):
    """A DTSTART, DTEND, EXDATE, RDATE or RECURRENCE-ID value as (values, zone).

    Each value is a date (VALUE=DATE, or eight digits) or a naive wall-clock datetime in `zone`;
    a UTC value ("…Z") is moved into the zone of the TZID when there is one, else zone is UTC.
    Values that are not dates are left out; a PERIOD gives its start.
    """
    tzid = prop.param("TZID")
    zone: dt.tzinfo = resolve(tzid, blocks) if tzid else household_zone()
    values: list[dt.date | dt.datetime] = []
    utc_seen = False
    for part in prop.value.split(",")[: ical_rrule.MAX_INSTANCES]:
        part = part.split("/", 1)[0].strip()
        if len(part) == 8 and part.isdigit():
            try:
                values.append(dt.date(int(part[:4]), int(part[4:6]), int(part[6:])))
            except ValueError:
                continue
            continue
        naive = _naive(part)
        if naive is None:
            continue
        if part.upper().endswith("Z"):
            utc_seen = True
            naive = naive.replace(tzinfo=dt.UTC).astimezone(zone if tzid else dt.UTC).replace(tzinfo=None)
        values.append(naive)
    if utc_seen and not tzid:
        zone = dt.UTC
    return values, zone


def floating(prop: ical.Property) -> bool:
    """A time with neither TZID nor Z: the same wall-clock time wherever one is (it stays in the home zone)."""
    return not prop.param("TZID") and not prop.value.strip().upper().endswith("Z")


# --- writing the household's zone ----------------------------------------------------------------


def _fmt_offset(delta: dt.timedelta) -> str:
    secs = int(delta.total_seconds())
    sign = "-" if secs < 0 else "+"
    secs = abs(secs)
    hh, mm, ss = secs // 3600, secs % 3600 // 60, secs % 60
    return f"{sign}{hh:02d}{mm:02d}" + (f"{ss:02d}" if ss else "")


def _changes(zone: ZoneInfo, first: dt.datetime, last: dt.datetime) -> list[dt.datetime]:
    """The UTC instants in [first, last) at which the zone's offset changes, to the minute."""
    out = []
    step = dt.timedelta(days=1)
    t = first
    before = t.astimezone(zone).utcoffset()
    while t < last:
        nxt = t + step
        after = nxt.astimezone(zone).utcoffset()
        if after != before:
            lo, hi = t, nxt
            while hi - lo > dt.timedelta(minutes=1):
                mid = lo + (hi - lo) / 2
                if mid.astimezone(zone).utcoffset() == before:
                    lo = mid
                else:
                    hi = mid
            out.append(hi.replace(second=0, microsecond=0))
            before = after
        t = nxt
    return out


def vtimezone(name: str, first_year: int, last_year: int) -> ical.Component:
    """A VTIMEZONE for an IANA zone covering first_year..last_year (at most 30 years), one onset per change."""
    zone = _iana(name) or ZoneInfo("UTC")
    first_year = max(1971, min(first_year, 9000))
    last_year = max(first_year, min(last_year, first_year + 29))
    comp = ical.Component("VTIMEZONE")
    comp.add("TZID", name if _iana(name) else "UTC")
    start = dt.datetime(first_year, 1, 1, tzinfo=dt.UTC)
    end = dt.datetime(last_year + 1, 1, 1, tzinfo=dt.UTC)

    def onset(when_utc: dt.datetime, frm: dt.timedelta) -> None:
        local = when_utc.astimezone(zone)
        sub = ical.Component("DAYLIGHT" if local.dst() else "STANDARD")
        sub.add("DTSTART", (when_utc + frm).strftime("%Y%m%dT%H%M%S"))
        sub.add("TZOFFSETFROM", _fmt_offset(frm))
        sub.add("TZOFFSETTO", _fmt_offset(local.utcoffset() or dt.timedelta(0)))
        if local.tzname():
            sub.add_text("TZNAME", str(local.tzname()))
        comp.children.append(sub)

    onset(start, start.astimezone(zone).utcoffset() or dt.timedelta(0))
    for change in _changes(zone, start, end):
        onset(change, (change - dt.timedelta(seconds=1)).astimezone(zone).utcoffset() or dt.timedelta(0))
    return comp
