"""Repeating events (RFC 5545 RRULE) worked out by Kiboto's own code (CalDAV plan step 0, owner decision 10).

expand() lists the starts of a repeating event that fall in a time window:

    FREQ   DAILY, WEEKLY, MONTHLY, YEARLY, with INTERVAL, COUNT, UNTIL and WKST
    BY     BYDAY with ordinals (2MO, -1FR), BYMONTHDAY (negative counts from the month's end),
           BYMONTH, BYSETPOS ("the last weekday of the month": BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1)
    more   EXDATE removes starts, RDATE adds them; the caller replaces starts a RECURRENCE-ID changed

The arithmetic runs on wall-clock times in the event's own time zone, so 09:00 stays 09:00 across a
daylight saving change; the caller then gives each start that zone. A date that does not exist (31 June,
29 February in a common year) is skipped, as RFC 5545 says.

Hard caps keep a hostile rule cheap: at most MAX_INSTANCES starts per window, MAX_STEPS periods
looked at, COUNT at most MAX_COUNT, INTERVAL at least 1. Rules Kiboto does not work out (BYWEEKNO,
BYYEARDAY, BYHOUR/BYMINUTE/BYSECOND, HOURLY and finer) give only the first start, flagged
`unsupported`, so the event still shows once instead of on wrong days.
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass, field

MAX_INSTANCES = 1000
MAX_STEPS = 10_000
MAX_COUNT = 10_000
MAX_LIST = 400  # values in one BY part
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
UNSUPPORTED_PARTS = ("BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE", "BYSECOND")

Start = dt.date | dt.datetime


@dataclass
class Rule:
    freq: str = ""
    interval: int = 1
    count: int | None = None
    until: str = ""
    byday: list[tuple[int, int]] = field(default_factory=list)  # (ordinal, 0 = every; weekday 0 = Monday)
    bymonthday: list[int] = field(default_factory=list)
    bymonth: list[int] = field(default_factory=list)
    bysetpos: list[int] = field(default_factory=list)
    wkst: int = 0
    unsupported: bool = False


@dataclass
class Expansion:
    starts: list[Start]
    unsupported: bool = False
    truncated: bool = False  # a cap stopped it


def _ints(text: str, low: int, high: int, nonzero: bool = True) -> list[int] | None:
    out = []
    for part in text.split(",")[: MAX_LIST + 1]:
        part = part.strip()
        digits = part[1:] if part[:1] in "+-" else part
        if not digits.isdigit() or len(digits) > 4:
            return None
        v = int(part)
        if v < low or v > high or (nonzero and v == 0):
            return None
        out.append(v)
    return out if len(out) <= MAX_LIST else None


def _byday(text: str) -> list[tuple[int, int]] | None:
    out = []
    for part in text.split(",")[: MAX_LIST + 1]:
        part = part.strip().upper()
        day, num = part[-2:], part[:-2]
        if day not in DAYS:
            return None
        n = 0
        if num:
            digits = num[1:] if num[0] in "+-" else num
            if not digits.isdigit() or len(digits) > 2 or not 1 <= int(digits) <= 53:
                return None
            n = int(num)
        out.append((n, DAYS.index(day)))
    return out if len(out) <= MAX_LIST else None


def parse_rule(text: str) -> Rule:
    """The rule in an RRULE value. Anything Kiboto can't work out sets `unsupported`."""
    rule = Rule()
    for part in str(text or "").split(";"):
        key, _, val = part.partition("=")
        key = key.strip().upper()
        val = val.strip()
        parsed: object = None
        if key == "FREQ":
            rule.freq = val.upper()
            parsed = rule.freq in FREQS
        elif key == "INTERVAL":
            parsed = val.isdigit() and len(val) <= 6
            rule.interval = max(1, int(val)) if parsed else 1
        elif key == "COUNT":
            parsed = val.isdigit() and len(val) <= 12
            rule.count = min(MAX_COUNT, int(val)) if parsed else None
        elif key == "UNTIL":
            rule.until, parsed = val, bool(val)
        elif key == "WKST":
            parsed = val.upper() in DAYS
            rule.wkst = DAYS.index(val.upper()) if parsed else 0
        elif key == "BYDAY":
            parsed = _byday(val)
            rule.byday = parsed or []
        elif key == "BYMONTHDAY":
            parsed = _ints(val, -31, 31)
            rule.bymonthday = parsed or []
        elif key == "BYMONTH":
            parsed = _ints(val, 1, 12)
            rule.bymonth = parsed or []
        elif key == "BYSETPOS":
            parsed = _ints(val, -366, 366)
            rule.bysetpos = parsed or []
        elif key in UNSUPPORTED_PARTS or not key:
            parsed = False
        else:
            parsed = True  # an X- part or one that changes nothing here
        if not parsed:
            rule.unsupported = True
    if rule.freq not in FREQS:
        rule.unsupported = True
    if rule.freq == "WEEKLY":
        rule.byday = [(0, d) for _n, d in rule.byday]  # ordinals mean nothing in a week
    return rule


# --- the days each period holds ------------------------------------------------------------------


def _month_len(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _monthdays(year: int, month: int, days: list[int]) -> list[dt.date]:
    size = _month_len(year, month)
    out = []
    for d in days:
        day = d if d > 0 else size + 1 + d
        if 1 <= day <= size:
            out.append(dt.date(year, month, day))
    return out


def _nth_weekdays(first: dt.date, last: dt.date, byday: list[tuple[int, int]]) -> list[dt.date]:
    """The days between first and last (inclusive) that BYDAY names, ordinals counted in that span."""
    out = []
    for n, wd in byday:
        start = first + dt.timedelta(days=(wd - first.weekday()) % 7)
        if start > last:
            continue
        total = (last - start).days // 7 + 1
        if n == 0:
            out.extend(start + dt.timedelta(weeks=k) for k in range(total))
        else:
            k = n - 1 if n > 0 else total + n
            if 0 <= k < total:
                out.append(start + dt.timedelta(weeks=k))
    return out


def _month_candidates(year: int, month: int, rule: Rule, first: dt.date) -> list[dt.date]:
    if rule.bymonthday:
        days = _monthdays(year, month, rule.bymonthday)
        if rule.byday:
            wanted = {wd for _n, wd in rule.byday}
            days = [d for d in days if d.weekday() in wanted]
        return days
    if rule.byday:
        return _nth_weekdays(dt.date(year, month, 1), dt.date(year, month, _month_len(year, month)), rule.byday)
    return _monthdays(year, month, [first.day])


def _period_days(rule: Rule, first: dt.date, k: int) -> list[dt.date]:
    """The candidate days of the k-th period after the first one (not yet checked against DTSTART)."""
    step = k * rule.interval
    if rule.freq == "DAILY":
        day = first + dt.timedelta(days=step)
        ok = (not rule.bymonth or day.month in rule.bymonth) and (
            not rule.bymonthday or day in _monthdays(day.year, day.month, rule.bymonthday)
        )
        return [day] if ok and (not rule.byday or day.weekday() in {wd for _n, wd in rule.byday}) else []
    if rule.freq == "WEEKLY":
        week = first - dt.timedelta(days=(first.weekday() - rule.wkst) % 7) + dt.timedelta(weeks=step)
        wds = [wd for _n, wd in rule.byday] or [first.weekday()]
        days = [week + dt.timedelta(days=(wd - rule.wkst) % 7) for wd in wds]
        return [d for d in days if not rule.bymonth or d.month in rule.bymonth]
    if rule.freq == "MONTHLY":
        months = first.year * 12 + first.month - 1 + step
        year, month = divmod(months, 12)
        if year > dt.MAXYEAR or (rule.bymonth and month + 1 not in rule.bymonth):
            return []
        return _month_candidates(year, month + 1, rule, first)
    year = first.year + step
    if year > dt.MAXYEAR:
        return []
    if rule.byday and not rule.bymonth and not rule.bymonthday:
        return _nth_weekdays(dt.date(year, 1, 1), dt.date(year, 12, 31), rule.byday)
    if rule.bymonth or rule.bymonthday or rule.byday:
        days = []
        for month in rule.bymonth or range(1, 13):
            days += _month_candidates(year, month, rule, first)
        return days
    return _monthdays(year, first.month, [first.day])


def _setpos(days: list[dt.date], positions: list[int]) -> list[dt.date]:
    days = sorted(set(days))
    if not positions:
        return days
    picked = set()
    for p in positions:
        i = p - 1 if p > 0 else len(days) + p
        if 0 <= i < len(days):
            picked.add(days[i])
    return sorted(picked)


def _first_period(rule: Rule, first: dt.date, hint: dt.date | None) -> int:
    """The period to start from: one or two before `hint` when nothing has to be counted from DTSTART."""
    if hint is None or rule.count is not None or hint <= first:
        return 0
    if rule.freq == "DAILY":
        units = (hint - first).days
    elif rule.freq == "WEEKLY":
        units = (hint - first).days // 7
    elif rule.freq == "MONTHLY":
        units = (hint.year - first.year) * 12 + hint.month - first.month
    else:
        units = hint.year - first.year
    return max(0, units // rule.interval - 1)


def _until(rule: Rule, convert) -> Start | None:
    if not rule.until:
        return None
    try:
        return convert(rule.until)
    except ValueError:
        return None


# --- expansion -----------------------------------------------------------------------------------


def _as_naive(value: Start) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    return dt.datetime.combine(value, dt.time())


def expand(
    dtstart: Start,
    rrule: str | None,
    window: tuple[Start, Start],
    *,
    until: Start | None = None,
    exdates: list[Start] | tuple[Start, ...] = (),
    rdates: list[Start] | tuple[Start, ...] = (),
    zone: dt.tzinfo | None = None,
) -> Expansion:
    """The starts in [window[0], window[1]) of an event starting at `dtstart`.

    Everything is in the event's wall-clock time: `dtstart` is a date (all-day) or a naive datetime,
    and so are the window ends, `until` (the rule's own UNTIL is read when this is None; a UTC one is
    moved into `zone`), EXDATE and RDATE. An EXDATE that is a date removes every start on that day.
    DTSTART is always the first start, as RFC 5545 says.
    """
    all_day = not isinstance(dtstart, dt.datetime)
    first = _as_naive(dtstart)
    lo, hi = _as_naive(window[0]), _as_naive(window[1])
    rule = parse_rule(rrule) if rrule else None
    if rule is not None and until is None:
        until = _until(rule, parse_until)
    if isinstance(until, dt.datetime) and until.tzinfo is not None:
        until = until.astimezone(zone or dt.UTC).replace(tzinfo=None)
    stop = _as_naive(until) if until is not None else None
    if stop is not None and not isinstance(until, dt.datetime):
        stop = stop + dt.timedelta(days=1) - dt.timedelta(microseconds=1)  # a date UNTIL takes in the whole day
    ex_times = {_as_naive(x) for x in exdates if isinstance(x, dt.datetime)}
    ex_days = {x for x in exdates if not isinstance(x, dt.datetime)}

    def kept(when: dt.datetime) -> bool:
        return when not in ex_times and when.date() not in ex_days

    found: set[dt.datetime] = set()
    truncated = False
    unsupported = bool(rule and rule.unsupported)
    if rule is None or rule.unsupported:
        if lo <= first < hi and kept(first):
            found.add(first)
    else:
        found, truncated = _walk(rule, first, lo, hi, stop, kept)
    for extra in rdates:
        when = _as_naive(extra)
        if lo <= when < hi and kept(when):
            found.add(when)
    starts = sorted(found)
    if len(starts) > MAX_INSTANCES:
        starts, truncated = starts[:MAX_INSTANCES], True
    out: list[Start] = [s.date() for s in starts] if all_day else list(starts)
    return Expansion(out, unsupported=unsupported, truncated=truncated)


def _walk(rule: Rule, first: dt.datetime, lo: dt.datetime, hi: dt.datetime, stop, kept) -> tuple[set, bool]:
    found: set[dt.datetime] = set()
    counted = 0
    if lo <= first < hi and kept(first):
        found.add(first)
    if rule.count is not None:
        counted = 1  # DTSTART is the first of COUNT
    k = _first_period(rule, first.date(), (lo - dt.timedelta(days=1)).date())
    for steps in range(MAX_STEPS):
        try:
            days = _setpos(_period_days(rule, first.date(), k + steps), rule.bysetpos)
        except (OverflowError, ValueError):
            return found, False  # past the last representable year
        if not days and _past(rule, first, k + steps, hi, stop):
            return found, False
        for day in days:
            when = dt.datetime.combine(day, first.time())
            if when <= first:
                continue
            if (stop is not None and when > stop) or when >= hi:
                return found, False
            if rule.count is not None:
                if counted >= rule.count:
                    return found, False
                counted += 1
            if when >= lo and kept(when):
                found.add(when)
                if len(found) >= MAX_INSTANCES:
                    return found, True
    return found, True


def _past(rule: Rule, first: dt.datetime, k: int, hi: dt.datetime, stop) -> bool:
    """Whether the k-th period starts after the window or UNTIL (an empty period must still end the walk)."""
    step = k * rule.interval
    try:
        if rule.freq == "DAILY":
            begin = first.date() + dt.timedelta(days=step)
        elif rule.freq == "WEEKLY":
            begin = first.date() + dt.timedelta(weeks=step) - dt.timedelta(days=6)
        elif rule.freq == "MONTHLY":
            year, month = divmod(first.year * 12 + first.month - 1 + step, 12)
            begin = dt.date(year, month + 1, 1)
        else:
            begin = dt.date(first.year + step, 1, 1)
    except (OverflowError, ValueError):
        return True
    when = dt.datetime.combine(begin, dt.time())
    return when >= hi or (stop is not None and when > stop)


def parse_until(value: str) -> Start:
    """UNTIL as written (a date, a floating time or a UTC time); the caller moves a UTC one into the zone."""
    value = value.strip().upper()
    if len(value) == 8 and value.isdigit():
        return dt.date(int(value[:4]), int(value[4:6]), int(value[6:]))
    if len(value) >= 15 and value[8] == "T":
        base = dt.datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
        return base.replace(tzinfo=dt.UTC) if value.endswith("Z") else base
    raise ValueError("UNTIL is not a date or a time")
