"""Calendar's own store: calendars, events, tasks and day notes (calcv-a; CalDAV plan step 2).

Everything lives in calendar_data.json in Kiboto's data folder (the system disk, never a pool, so
reading it never wakes a drive), next to the outside calendars (feeds) it held before:

    calendars   each person's own ("My calendar" plus any they make) and the household's shared ones:
                the Family calendar (everyone at home; kids look only, guests never) and the ones an
                administrator makes, each with its own people; and the copies of calendars friends'
                boxes share with this one (kind "friend", services/fed_calendar.py)
    events      a day (and a time, or all day), an end, where, notes, a repeat (an RRULE worked out
                by ical_rrule, owner decision 10), dates taken out of it, single dates changed on
                their own, reminders (minutes before, all day counting from 09:00; or "N days before at
                HH:MM", written "1d@09:00", in the reminded person's time zone), who asked Kiboto to
                notify them too (owner decision 8), the people at home invited with their answers,
                and the people invited by e-mail ("outside", calendar_invites; "seq" counts the
                changes they were sent; store["invite_mail"] keeps when each e-mail went)
    tasks       a title, a due day or none, done or not
    day_notes   a few lines on one day of one calendar
    deleted     what was deleted, kept 30 days (owner decision 11) so it can be put back
    prefs       each person's own look: week start, day start, holidays, week numbers, reminders
    looks       each person's own colour and order of the calendars on their phones (calendar_looks)
    sync        the change journal phones sync from (CalDAV, ADR 0026): which events and tasks
                changed, moved or went, numbered, the last SYNC_KEEP of them

Nobody reads another person's own calendars, administrators included (decision 5). An
administrator manages a shared calendar's name and people but sees its events only as one of its
people (13 Dec). The notes, reminders and tasks of the old Calendar move once into their owner's My
calendar (migrate(), safe to run twice); the old list stays in the file for one release.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import ical_rrule

DATA_FILE = os.path.join(DATA_DIR, "calendar_data.json")
# how far phones' sync has gone on this machine (A11-REL-12), beside the file: kept out of every
# backup and snapshot, so a calendar file put back from one is seen to be behind it
SYNC_MARK_NAME = "calendar_sync.mark"

KEEP_DELETED_S = 30 * 86400
COLOURS = ("teal", "slate", "amber", "violet", "green", "coral", "blue")
REMIND_CHOICES = (0, 5, 10, 15, 30, 60, 120, 1440, 2880, 10080)
# "N days before, at HH:MM" (owner 13 Dec): 1 to 7 days, so it is always before the event starts
REMIND_AT = re.compile(r"^([1-7])d@([01]\d|2[0-3]):([0-5]\d)$")
MAX_REMINDERS = 5
MAX_INVITEES = 50
# events and tasks one person may make, from Kiboto and phones together (secfix1): a phone or a script
# that keeps adding can't grow the file without end; changing and deleting are never refused
MAX_ITEMS = 20_000
FULL = "At most 20,000 events and tasks each. Delete some you no longer need first."
SCOPES = ("one", "later", "all")
ANSWERS = ("yes", "maybe", "no", "")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQS = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY", "yearly": "YEARLY"}
PREF_DEFAULTS: dict[str, Any] = {
    "week_start": "mon",
    "day_start": "08:00",
    "holidays": "auto",
    "week_numbers": True,
    "remind_default": 30,
    # Kiboto's own reminders (the bell and the person's alert ways) only for people who turn them on;
    # a person who set this keeps their choice (only keys a person changed are stored)
    "notify_kiboto": False,
    "hidden": [],
    "layer_colours": {},
    "view": "week",
}
LAYER_COLOUR_KEYS = frozenset({"holidays", "layer:birthdays", "layer:papers", "layer:tasks"})
FEED_LAYER_RE = re.compile(r"^feed:[A-Za-z0-9._-]{1,75}$")
# what one changed date of a repeating event may carry on its own ("This one")
OWN_FIELDS = ("title", "date", "time", "end_date", "end_time", "location", "notes")
# a calendar a friend's box shares with this one (Friends' Kiboto F8, services/fed_calendar.py)
FRIEND = "friend"


class CalendarError(ValueError):
    """A request the calendar refuses: (HTTP status, message, code)."""

    def __init__(self, status: int, message: str, code: str = "calendar"):
        super().__init__(message)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Who:
    """The person asking: their account id, role kind (admin, adult, kid, guest) and whether they
    manage the household's calendars."""

    uid: str
    kind: str = "adult"
    admin: bool = False


def who_of(principal: Any) -> Who:
    role = str(getattr(principal, "role_id", "") or "")
    has = getattr(principal, "has_scope", lambda _s: False)
    admin = bool(has("*") or has("system:config"))
    kind = "kid" if role == "kid" else "guest" if role == "guest" else "admin" if admin else "adult"
    return Who(str(getattr(principal, "user_id", "") or ""), kind, admin)


def new_id() -> str:
    return uuid.uuid4().hex[:16]


# --- the file -------------------------------------------------------------------------------------

# counts changes, so the reminder look (calendar_reminders) knows to read the file again
CHANGES: dict[str, int] = {"gen": 0}
_CHANGES_LOCK = threading.Lock()


def changed() -> None:
    with _CHANGES_LOCK:
        CHANGES["gen"] += 1


def generation() -> int:
    with _CHANGES_LOCK:
        return CHANGES["gen"]


def empty() -> dict[str, Any]:
    return {"notes": [], "feeds": [], "feed_events": []}


_READ_LOCK = threading.Lock()
_READ_CACHE: dict[str, Any] = {"path": "", "stamp": None, "data": None}


def _file_stamp(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def clear_read_cache() -> None:
    with _READ_LOCK:
        _READ_CACHE.update(path="", stamp=None, data=None)


def _read() -> dict[str, Any]:
    abs_p = os.path.abspath(DATA_FILE)
    stamp = _file_stamp(abs_p)
    if stamp is None:
        return empty()
    with _READ_LOCK:
        if _READ_CACHE["path"] == abs_p and _READ_CACHE["stamp"] == stamp and _READ_CACHE["data"] is not None:
            return copy.deepcopy(_READ_CACHE["data"])
    store = read_json(DATA_FILE, None)
    data = store if isinstance(store, dict) else empty()
    with _READ_LOCK:
        _READ_CACHE.update(path=abs_p, stamp=stamp, data=copy.deepcopy(data))
    return data


def _needs_move(store: dict[str, Any]) -> bool:
    moved = store.get("moved") or {}
    return any(n.get("id") and n.get("id") not in moved for n in store.get("notes", []) or [])


def load() -> dict[str, Any]:
    """The store, with the old Calendar's items moved over first when some are not yet, and a new
    sync start when phones' sync is behind (a restored file, another time zone)."""
    store = _read()
    if _needs_move(store) or _sync_stale(store, _sync_mark(), _zone()):
        return transact(lambda s: s)
    return store


def transact(change: Callable[[dict[str, Any]], Any]) -> Any:
    """Reads, moves old items over, changes and saves the store under the file's lock; returns
    what `change(store)` returned. The reminder look is told something changed."""
    with locked_json(DATA_FILE):
        store = _read()
        before = marks(store)
        if _needs_move(store):
            migrate(store, first_admin())
        purge_deleted(store, time.time())
        out = change(store)
        journal(store, before)
        mark = _sync_mark()
        _settle_sync(store, mark, _zone())
        os.makedirs(os.path.dirname(DATA_FILE) or ".", exist_ok=True)
        atomic_write_json(DATA_FILE, store)
        clear_read_cache()
        _keep_sync_mark(store, mark)
    changed()
    return out


def _zone() -> str:
    from backend.services import ical_tz

    return ical_tz.household_zone_name()


def _sync_mark_path() -> str:
    return os.path.join(os.path.dirname(DATA_FILE) or ".", SYNC_MARK_NAME)


def _sync_mark() -> dict[str, Any] | None:
    mark = read_json(_sync_mark_path(), None)
    return mark if isinstance(mark, dict) else None


def _sync_stale(store: dict[str, Any], mark: dict[str, Any] | None, zone: str) -> bool:
    """Phones' sync of this file can't go on from where it was (A11-REL-12, A11-REL-19): the file
    is behind what this machine told phones (put back from a backup or a snapshot), or there is no
    mark of that to compare with, or the household's time zone changed since (each event's times
    on a phone are in it)."""
    sync = store.get("sync") or {}
    if not sync.get("epoch"):
        return False  # never synced: the first change starts it
    if mark is None or mark.get("epoch") != sync.get("epoch") or int(mark.get("seq") or 0) > int(sync.get("seq") or 0):
        return True
    return bool(sync.get("zone")) and sync.get("zone") != zone


def _settle_sync(store: dict[str, Any], mark: dict[str, Any] | None, zone: str) -> None:
    """A new sync start where it is stale: every phone's token is then too old, so each reads
    the whole calendar again instead of trusting a list of changes from another timeline."""
    sync = store.get("sync")
    if not isinstance(sync, dict) or not sync.get("epoch"):
        return
    if _sync_stale(store, mark, zone):
        sync["epoch"] = uuid.uuid4().hex[:10]
        sync["floor"] = int(sync.get("seq") or 0)
        sync["log"] = []
        logger.info("[Calendar] Phones read the calendars again: the file is behind their sync, or the zone changed")
    sync["zone"] = zone


def _keep_sync_mark(store: dict[str, Any], mark: dict[str, Any] | None) -> None:
    sync = store.get("sync") or {}
    now = {"epoch": sync.get("epoch"), "seq": int(sync.get("seq") or 0)}
    if sync.get("epoch") and mark != now:
        try:
            atomic_write_json(_sync_mark_path(), now)
        except OSError as e:  # the next change writes it; until then phones may read all again once
            logger.warning("[Calendar] The sync mark was not written: %s", e)


# --- people ---------------------------------------------------------------------------------------


def people() -> list[dict[str, Any]]:
    """The household's people who may have a calendar: id, name, kind (adult, kid), never guests."""
    from backend.users_db import list_users

    out = []
    for u in list_users():
        if u.get("status") != "active" or u.get("role_id") == "guest":
            continue
        name = str(u.get("display_name") or u.get("username") or "")
        out.append({"id": str(u["id"]), "name": name, "kind": "kid" if u.get("role_id") == "kid" else "adult"})
    return out


def names() -> dict[str, str]:
    try:
        return {p["id"]: p["name"] for p in people()}
    except (OSError, KeyError, ValueError) as e:
        logger.warning("[Calendar] people could not be read: %s", e)
        return {}


def first_admin() -> str:
    """The household's first active administrator: who gets the old notes that had no owner."""
    from backend.users_db import list_users

    try:
        users = list_users()
    except (OSError, ValueError) as e:
        logger.warning("[Calendar] people could not be read: %s", e)
        return ""
    for u in users:
        if u.get("status") == "active" and u.get("role_id") == "superadmin":
            return str(u["id"])
    return ""


# --- calendars and who may use them ---------------------------------------------------------------


def calendar(store: dict[str, Any], cal_id: str) -> dict[str, Any] | None:
    return next((c for c in store.get("calendars", []) if c.get("id") == cal_id), None)


def personal_of(store: dict[str, Any], uid: str) -> dict[str, Any]:
    """The person's My calendar, made the first time it is needed."""
    cals = store.setdefault("calendars", [])
    found = next((c for c in cals if c.get("kind") == "personal" and c.get("owner") == uid and c.get("main")), None)
    if found:
        return found
    cal = {"id": new_id(), "kind": "personal", "owner": uid, "main": True, "name": "", "colour": "teal"}
    cal["created_at"] = time.time()
    cals.append(cal)
    return cal


def family_of(store: dict[str, Any]) -> dict[str, Any]:
    """The household's Family calendar (decision 2), made the first time it is needed."""
    cals = store.setdefault("calendars", [])
    found = next((c for c in cals if c.get("family")), None)
    if found:
        return found
    cal = {"id": new_id(), "kind": "shared", "family": True, "name": "", "colour": "amber", "members": []}
    cal["created_at"] = time.time()
    cals.append(cal)
    return cal


def is_member(cal: dict[str, Any], who: Who) -> bool:
    if cal.get("kind") == "personal":
        return cal.get("owner") == who.uid
    if who.kind == "guest":
        return False  # guests have no calendar (decision 4)
    if cal.get("kind") == FRIEND:  # its people are the ones this box's administrator picked (fed_calendar)
        return bool(cal.get("everyone")) or who.uid in (cal.get("members") or [])
    return bool(cal.get("family")) or who.uid in (cal.get("members") or [])


def can_read(cal: dict[str, Any], who: Who) -> bool:
    return bool(who.uid) and is_member(cal, who)


def can_change(cal: dict[str, Any], who: Who) -> bool:
    """Members change a shared calendar; kids only look at shared ones (decision 3)."""
    if not can_read(cal, who):
        return False
    if cal.get("kind") == FRIEND and cal.get("level") != "write":
        return False  # a friend's calendar: the lower of both boxes' levels (fed_calendar.level_of)
    return cal.get("kind") == "personal" or who.kind != "kid"


def readable(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    return [c for c in store.get("calendars", []) if can_read(c, who)]


def room_for(store: dict[str, Any], uid: str) -> int:
    """How many more events and tasks the person may make (MAX_ITEMS each, counted by who made them)."""
    made = sum(1 for key in ("events", "tasks") for i in store.get(key) or [] if i.get("by") == uid)
    return max(0, MAX_ITEMS - made)


def room_or_refuse(store: dict[str, Any], uid: str) -> None:
    if room_for(store, uid) <= 0:
        raise CalendarError(409, FULL, "calendar_full")


def changeable_or_refuse(store: dict[str, Any], cal_id: str, who: Who) -> dict[str, Any]:
    cal = calendar(store, cal_id)
    if not cal or not can_read(cal, who):
        raise CalendarError(404, "Calendar not found", "calendar_not_found")
    if not can_change(cal, who):
        raise CalendarError(403, "You can look at this calendar but not change it.", "calendar_look_only")
    if cal.get("kind") == FRIEND:  # its events are made on the friend's box (fed_calendar), never here
        raise CalendarError(422, "Only events go into a calendar from a friend's box.", "fedcal_events_only")
    return cal


# --- days, times and repeats ----------------------------------------------------------------------


def day_of(key: str) -> dt.date:
    return dt.date.fromisoformat(key)


def minutes_of(hhmm: str) -> int:
    m = TIME_RE.match(hhmm or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else 0


def start_of(ev: dict[str, Any]) -> dt.date | dt.datetime:
    day = day_of(ev["date"])
    if not ev.get("time"):
        return day
    return dt.datetime.combine(day, dt.time(*divmod(minutes_of(ev["time"]), 60)))


def length_of(ev: dict[str, Any]) -> dt.timedelta:
    """From the start to the end (all day: whole days, the last one included)."""
    end_day = day_of(ev.get("end_date") or ev["date"])
    if not ev.get("time"):
        return max(end_day - day_of(ev["date"]), dt.timedelta(0))
    start = start_of(ev)
    end = dt.datetime.combine(end_day, dt.time(*divmod(minutes_of(ev.get("end_time") or ev["time"]), 60)))
    return max(end - start, dt.timedelta(0))  # type: ignore[operator]


def repeat_rule(rep: dict[str, Any] | None, first_day: str) -> str:
    """An RRULE from the editor's repeat: freq (daily, weekly, monthly, yearly), every (interval),
    days (weekly: MO..SU), until (a day) or count. None or freq '' gives no repeat."""
    if not rep or not rep.get("freq"):
        return ""
    freq = FREQS.get(str(rep["freq"]))
    if not freq:
        raise CalendarError(422, "A repeat is daily, weekly, monthly or yearly.", "calendar_bad_repeat")
    parts = [f"FREQ={freq}"]
    every = int(rep.get("every") or 1)
    if not 1 <= every <= 99:
        raise CalendarError(422, "A repeat comes every 1 to 99 days, weeks, months or years.", "calendar_bad_repeat")
    if every > 1:
        parts.append(f"INTERVAL={every}")
    days = [d for d in WEEKDAYS if d in (rep.get("days") or [])]
    if freq == "WEEKLY" and days:
        parts.append("BYDAY=" + ",".join(days))
    until, count = str(rep.get("until") or ""), rep.get("count")
    if until:
        if not DAY_RE.match(until) or until < first_day:
            raise CalendarError(422, "A repeat ends on a day after it starts.", "calendar_bad_repeat")
        parts.append("UNTIL=" + until.replace("-", ""))
    elif count:
        if not 1 <= int(count) <= 999:
            raise CalendarError(422, "A repeat ends after 1 to 999 times.", "calendar_bad_repeat")
        parts.append(f"COUNT={int(count)}")
    return ";".join(parts)


def repeat_of(rrule: str) -> dict[str, Any] | None:
    """The editor's repeat from an RRULE; `custom` when the rule says more than the editor shows."""
    if not rrule:
        return None
    rule = ical_rrule.parse_rule(rrule)
    names = {v: k for k, v in FREQS.items()}
    out: dict[str, Any] = {
        "freq": names.get(rule.freq, ""),
        "every": rule.interval,
        "days": [],
        "until": "",
        "count": 0,
    }
    out["days"] = [WEEKDAYS[d] for n, d in rule.byday if n == 0]
    if rule.until:
        try:
            u = ical_rrule.parse_until(rule.until)
            out["until"] = (u.date() if isinstance(u, dt.datetime) else u).isoformat()
        except ValueError:
            out["custom"] = True
    out["count"] = rule.count or 0
    if rule.unsupported or rule.bymonthday or rule.bymonth or rule.bysetpos or any(n for n, _ in rule.byday):
        out["custom"] = True
    if rule.byday and rule.freq != "WEEKLY":  # "every weekday" on a daily rule (A11-REL-1)
        out["custom"] = True
    return out


def _core(rep: dict[str, Any] | None) -> tuple[str, int, tuple[str, ...]]:
    """What the editor's repeat says apart from its end: how often, every how many, which weekdays."""
    rep = rep or {}
    freq = str(rep.get("freq") or "")
    days = tuple(d for d in WEEKDAYS if d in (rep.get("days") or [])) if freq == "weekly" else ()
    return freq, int(rep.get("every") or 1), days


def kept_rule(rep: dict[str, Any] | None, stored: str, first_day: str) -> str:
    """The RRULE a window save keeps (A11-REL-1): a rule made on a phone that the editor can't show
    ("2nd Tuesday", "last Sunday of March") stays byte for byte while the repeat sent is the one the
    editor was shown; a new end replaces only UNTIL or COUNT. Any other repeat is the editor's own."""
    made = repeat_rule(rep, first_day)  # checks what was sent, whatever is kept
    if not stored or not made or _core(rep) != _core(repeat_of(stored)):
        return made
    shown = repeat_of(stored) or {}
    rep = rep or {}
    if (str(rep.get("until") or ""), int(rep.get("count") or 0)) == (shown.get("until", ""), shown.get("count", 0)):
        return stored
    end = [p for p in made.split(";") if p.startswith(("UNTIL=", "COUNT="))]
    return ";".join([p for p in stored.split(";") if p and not p.upper().startswith(("UNTIL=", "COUNT="))] + end)


def _with_until(rrule: str, last_day: dt.date) -> str:
    """The rule ending on `last_day` (COUNT and an older UNTIL are replaced)."""
    parts = [p for p in rrule.split(";") if p and not p.upper().startswith(("UNTIL=", "COUNT="))]
    return ";".join(parts + ["UNTIL=" + last_day.strftime("%Y%m%d")])


def starts_between(ev: dict[str, Any], lo: dt.date, hi: dt.date) -> list[str]:
    """The days (YYYY-MM-DD) the event starts on in [lo, hi): every repeat, dates taken out left out."""
    first = start_of(ev)
    if not ev.get("rrule"):
        return [ev["date"]] if lo <= day_of(ev["date"]) < hi else []
    exdates = [day_of(x) for x in ev.get("exdates") or [] if DAY_RE.match(x)]
    try:
        got = ical_rrule.expand(first, ev["rrule"], (lo, hi), exdates=exdates)
    except (ValueError, OverflowError) as e:
        logger.debug("[Calendar] repeat not worked out for %s: %s", ev.get("id"), e)
        return [ev["date"]] if lo <= day_of(ev["date"]) < hi else []
    return [(s.date() if isinstance(s, dt.datetime) else s).isoformat() for s in got.starts]


def occurrences(ev: dict[str, Any], lo: dt.date, hi: dt.date) -> list[dict[str, Any]]:
    """Each time the event happens that touches [lo, hi): its own fields (a date changed on its own
    included) with `occ`, the day it was due on, which names it for "This one" changes."""
    span = length_of(ev)
    reach = dt.timedelta(days=span.days + 1)
    out = []
    own = ev.get("overrides") or {}
    for occ in starts_between(ev, lo - reach, hi):
        fields = _at(ev, occ, span)
        fields.update(own.get(occ) or {})
        if fields.get("end_date", fields["date"]) >= lo.isoformat() and fields["date"] < hi.isoformat():
            out.append({**fields, "occ": occ})
    for occ, fields in own.items():
        if any(o["occ"] == occ for o in out) or occ in (ev.get("exdates") or []):
            continue
        moved = {**_at(ev, occ, span), **fields}
        if moved["date"] < hi.isoformat() and moved.get("end_date", moved["date"]) >= lo.isoformat():
            if starts_between(ev, day_of(occ), day_of(occ) + dt.timedelta(days=1)):
                out.append({**moved, "occ": occ})
    return out


def _at(ev: dict[str, Any], occ: str, span: dt.timedelta) -> dict[str, Any]:
    start = start_of({**ev, "date": occ})
    end = start + span
    end_day = end.date() if isinstance(end, dt.datetime) else end
    return {
        "title": ev.get("title", ""),
        "date": occ,
        "time": ev.get("time", ""),
        "end_date": end_day.isoformat(),
        "end_time": end.strftime("%H:%M") if isinstance(end, dt.datetime) else "",
        "location": ev.get("location", ""),
        "notes": ev.get("notes", ""),
    }


# --- checking what the editor sends ---------------------------------------------------------------


def checked_when(body: dict[str, Any]) -> dict[str, Any]:
    """date, time ('' all day), end_date and end_time, each checked; the end never before the start."""
    date = str(body.get("date") or "")
    if not DAY_RE.match(date):
        raise CalendarError(422, "Choose the day.", "calendar_bad_day")
    all_day = bool(body.get("all_day")) or not body.get("time")
    when = {"date": date, "time": "", "end_date": str(body.get("end_date") or date), "end_time": ""}
    if not DAY_RE.match(when["end_date"]):
        when["end_date"] = date
    try:
        day_of(date)
        day_of(when["end_date"])
    except ValueError as e:
        raise CalendarError(422, "Choose the day.", "calendar_bad_day") from e
    if not all_day:
        when["time"] = str(body.get("time") or "")
        when["end_time"] = str(body.get("end_time") or "")
        if not TIME_RE.match(when["time"]):
            raise CalendarError(422, "Choose the time it starts.", "calendar_bad_time")
        if not TIME_RE.match(when["end_time"]):
            hour = min(minutes_of(when["time"]) + 60, 23 * 60 + 59)
            when["end_time"] = f"{hour // 60:02d}:{hour % 60:02d}"
    if (when["end_date"], when["end_time"]) < (when["date"], when["time"]):
        raise CalendarError(422, "An event ends after it starts.", "calendar_ends_before")
    return when


def remind_at(value: Any) -> tuple[int, int] | None:
    """(days before, minute of the day) of an "N days before, at HH:MM" reminder ("1d@09:00"), else None."""
    m = REMIND_AT.match(value) if type(value) is str else None
    return (int(m.group(1)), int(m.group(2)) * 60 + int(m.group(3))) if m else None


def remind_order(value: int | str) -> int:
    """Earliest first: minutes before, and a day-and-time one as if the event were at noon."""
    at = remind_at(value)
    return at[0] * 1440 + 720 - at[1] if at else int(value)


def checked_reminders(values: Any) -> list[int | str]:
    out: list[int | str] = []
    for v in values or []:
        if not ((type(v) is int and v in REMIND_CHOICES) or remind_at(v)):
            raise CalendarError(
                422,
                f"A reminder is one of {list(REMIND_CHOICES)} minutes before, or 1 to 7 days before at a "
                "time (1d@09:00).",
                "calendar_bad_remind",
            )
        if v not in out:
            out.append(v)
    if len(out) > MAX_REMINDERS:
        raise CalendarError(422, f"At most {MAX_REMINDERS} reminders.", "calendar_bad_remind")
    return sorted(out, key=remind_order)


def checked_invitees(values: Any, keep: list[dict[str, Any]], known: dict[str, str], me: str) -> list[dict[str, Any]]:
    """People at home, each once, with the answer they gave kept. People outside the household are
    invited by e-mail address (calendar_invites.checked_outside), never here."""
    before = {i.get("user"): i.get("answer", "") for i in keep}
    out = []
    for v in values or []:
        uid = str(v.get("user") if isinstance(v, dict) else v or "")
        if uid not in known:
            raise CalendarError(422, "Invite people at home by name.", "calendar_bad_invitee")
        if uid == me or any(i["user"] == uid for i in out):
            continue
        out.append({"user": uid, "answer": before.get(uid, "")})
    if len(out) > MAX_INVITEES:
        raise CalendarError(422, f"At most {MAX_INVITEES} people.", "calendar_bad_invitee")
    return out


# --- changing an event of a repeat ----------------------------------------------------------------


def change_event(
    store: dict[str, Any], ev: dict[str, Any], fields: dict[str, Any], scope: str, occ: str
) -> dict[str, Any]:
    """Applies the editor's fields to the event, as "This one", "This and later ones" or "All of
    them" asks (13 Dec). Returns the event that now holds the change (a new one for "later")."""
    now = time.time()
    if not ev.get("rrule") or scope == "all" or (scope == "later" and occ == ev["date"]):
        if ev.get("rrule") and occ and "date" in fields:
            # the fields say this date's day; the series moves as far as this date moved
            first = shift(ev["date"], when_of(ev, occ)["date"], fields["date"])
            fields = {**fields, "date": first, "end_date": shift(fields["end_date"], fields["date"], first)}
        ev.update(fields)
        ev["updated_at"] = now
        return ev
    if not occ or not starts_between(ev, day_of(occ), day_of(occ) + dt.timedelta(days=1)):
        if occ not in (ev.get("overrides") or {}):
            raise CalendarError(404, "That date is not part of this event.", "calendar_no_such_date")
    if scope == "one":
        own = {k: fields[k] for k in OWN_FIELDS if k in fields}
        ev.setdefault("overrides", {})[occ] = {**(ev.get("overrides") or {}).get(occ, {}), **own}
        # reminders and the calendar belong to the whole event; the repeat stays as it is
        ev.update({k: v for k, v in fields.items() if k not in OWN_FIELDS and k != "rrule"})
        ev["updated_at"] = now
        return ev
    # "This and later ones": the series ends the day before; a new one starts at this date
    # a new series: its own UID and its own count of changes (iTIP), not the phone's or the old one's
    later = {k: v for k, v in ev.items() if k not in ("overrides", "exdates", "uid", "seq")}
    later.update({"id": new_id(), "date": occ, "created_at": now, "updated_at": now})
    span = length_of(ev)
    later["end_date"] = _at(ev, occ, span)["end_date"]
    later["exdates"] = [x for x in ev.get("exdates") or [] if x >= occ]
    later["overrides"] = {k: v for k, v in (ev.get("overrides") or {}).items() if k > occ}
    rule = ical_rrule.parse_rule(ev["rrule"])
    if rule.count:
        done = len(starts_between(ev, day_of(ev["date"]), day_of(occ)))
        later["rrule"] = re.sub(r"COUNT=\d+", f"COUNT={max(rule.count - done, 1)}", ev["rrule"])
    later.update(fields)
    ev["rrule"] = _with_until(ev["rrule"], day_of(occ) - dt.timedelta(days=1))
    ev["exdates"] = [x for x in ev.get("exdates") or [] if x < occ]
    ev["overrides"] = {k: v for k, v in (ev.get("overrides") or {}).items() if k < occ}
    ev["updated_at"] = now
    store.setdefault("events", []).append(later)
    return later


def version_of(ev: dict[str, Any]) -> str:
    """An event's version for the window's editor (A11-REL-3): every change made in Kiboto or by a
    phone sets a new updated_at, so a save made from an older copy can be told apart."""
    return repr(float(ev.get("updated_at") or 0))


def shift(day: str, before: str, after: str) -> str:
    """`day` moved as far as `before` moved to `after`."""
    return (day_of(day) + (day_of(after) - day_of(before))).isoformat()


def when_of(ev: dict[str, Any], occ: str) -> dict[str, Any]:
    """One date's own day, times and words (a date changed on its own included): what the editor showed."""
    if not occ or not ev.get("rrule"):
        return {k: ev.get(k, "") for k in OWN_FIELDS}
    return {**_at(ev, occ, length_of(ev)), **((ev.get("overrides") or {}).get(occ) or {})}


def delete_event(store: dict[str, Any], ev: dict[str, Any], scope: str, occ: str, by: str) -> str:
    """Deletes this date, this and later ones, or all of them. Returns what happened: one, later, all."""
    if ev.get("rrule") and occ and scope == "one":
        ev.setdefault("exdates", []).append(occ)
        (ev.get("overrides") or {}).pop(occ, None)
        ev["updated_at"] = time.time()
        return "one"
    if ev.get("rrule") and occ and scope == "later" and occ > ev["date"]:
        ev["rrule"] = _with_until(ev["rrule"], day_of(occ) - dt.timedelta(days=1))
        ev["updated_at"] = time.time()
        return "later"
    put_away(store, "event", ev, by)
    store["events"] = [e for e in store.get("events", []) if e.get("id") != ev.get("id")]
    return "all"


# --- Recently deleted -----------------------------------------------------------------------------


# Recently deleted keeps at most this many items each person deleted, the oldest going first
# (A11-REL-14): a phone that keeps making and deleting can't grow the one file without end
MAX_DELETED = 5_000


def put_away(store: dict[str, Any], kind: str, item: dict[str, Any], by: str) -> None:
    """Keeps a deleted item 30 days, with what its calendar was (who may see it if that goes too);
    up to MAX_DELETED of one person's, the oldest going first."""
    cal = calendar(store, str(item.get("calendar") or "")) or {}
    was = {k: cal.get(k) for k in ("kind", "owner", "family", "members") if k in cal}
    deleted = store.setdefault("deleted", [])
    deleted.append({"id": item["id"], "kind": kind, "item": item, "at": time.time(), "by": by, "cal": was})
    theirs = [d for d in deleted if d.get("by") == by]
    if len(theirs) > MAX_DELETED:
        gone = {id(d) for d in sorted(theirs, key=lambda d: float(d.get("at") or 0))[: len(theirs) - MAX_DELETED]}
        store["deleted"] = [d for d in deleted if id(d) not in gone]


def _calendar_of(store: dict[str, Any], d: dict[str, Any]) -> dict[str, Any] | None:
    return calendar(store, str(d["item"].get("calendar") or "")) or (d.get("cal") or None)


def purge_deleted(store: dict[str, Any], now: float) -> int:
    kept = [d for d in store.get("deleted", []) if now - float(d.get("at") or 0) < KEEP_DELETED_S]
    gone = len(store.get("deleted", [])) - len(kept)
    if gone:
        store["deleted"] = kept
    return gone


def deleted_for(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    """What the person may see and put back: deleted from calendars they read."""
    out = []
    for d in store.get("deleted", []):
        cal = _calendar_of(store, d)
        if cal and can_read(cal, who) and time.time() - float(d.get("at") or 0) < KEEP_DELETED_S:
            out.append(d)
    return out


KIND_LIST = {"event": "events", "task": "tasks", "note": "day_notes"}


def restore(store: dict[str, Any], item_id: str, who: Who) -> dict[str, Any]:
    found = next((d for d in deleted_for(store, who) if d["id"] == item_id), None)
    if not found:
        raise CalendarError(404, "Not in Recently deleted", "calendar_not_found")
    cal = _calendar_of(store, found)
    if not cal or not can_change(cal, who):
        raise CalendarError(403, "You can look at this calendar but not change it.", "calendar_look_only")
    if not calendar(store, str(found["item"].get("calendar") or "")):
        found["item"]["calendar"] = personal_of(store, who.uid)["id"]  # its calendar went too: My calendar
    store["deleted"] = [d for d in store.get("deleted", []) if d is not found]
    item = found["item"]
    if any(i.get("id") == item.get("id") for key in KIND_LIST.values() for i in store.get(key, [])):
        # a phone made an item of the same name since: this one comes back as a new one beside it
        item["id"] = new_id()
        item.pop("uid", None)
    store.setdefault(KIND_LIST[found["kind"]], []).append(item)
    return found


# --- phones (CalDAV, ADR 0026) --------------------------------------------------------------------

SYNC_KEEP = 4000  # changes the journal remembers; a phone that synced before them reads all again


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]


def marks(store: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Each event and task (by id) and each calendar ("cal:" + id): its calendar and a digest of it."""
    out: dict[str, tuple[str, str]] = {}
    for key in ("events", "tasks"):
        for item in store.get(key) or []:
            if item.get("id"):
                out[str(item["id"])] = (str(item.get("calendar") or ""), _digest(item))
    for cal in store.get("calendars") or []:
        if cal.get("id"):
            out["cal:" + str(cal["id"])] = (str(cal["id"]), _digest(cal))
    return out


def journal(store: dict[str, Any], before: dict[str, tuple[str, str]]) -> int:
    """Writes what changed since `before` (marks) to the store's change journal: one new number for
    the change, and for each event or task that changed, moved or went, which calendar it is (or
    was) in and whether it went. Returns how many lines it wrote."""
    after = marks(store)
    lines = []
    for key in sorted(before.keys() | after.keys()):
        was, now = before.get(key), after.get(key)
        if was == now:
            continue
        if was and (not now or now[0] != was[0]):
            lines.append((was[0], key, 1))
        if now:
            lines.append((now[0], key, 0))
    if not lines:
        return 0
    sync = store.setdefault("sync", {})
    sync.setdefault("epoch", uuid.uuid4().hex[:10])
    seq = int(sync.get("seq") or 0) + 1
    sync["seq"] = seq
    log = list(sync.get("log") or []) + [[seq, cal, key, went] for cal, key, went in lines]
    if len(log) > SYNC_KEEP:
        sync["floor"] = int(log[-SYNC_KEEP - 1][0])  # a token before this cannot be answered
        log = log[-SYNC_KEEP:]
    sync["log"] = log
    cals = sync.setdefault("cals", {})
    for cal, _key, _went in lines:
        cals[cal] = seq
    return len(lines)


def phones_on(store: dict[str, Any]) -> bool:
    """The household switch "Let phones sync calendars": off until an administrator turns it on."""
    return bool((store.get("household") or {}).get("phones"))


# --- each person's own look -----------------------------------------------------------------------


def prefs_of(store: dict[str, Any], uid: str) -> dict[str, Any]:
    out = {**PREF_DEFAULTS, **((store.get("prefs") or {}).get(uid) or {})}
    out["hidden"] = list(out.get("hidden") or [])
    out["layer_colours"] = dict(out.get("layer_colours") or {})
    return out


def _valid_layer_colour_key(key: Any) -> bool:
    return (
        isinstance(key, str) and len(key) <= 80 and (key in LAYER_COLOUR_KEYS or FEED_LAYER_RE.match(key) is not None)
    )


def _valid_layer_colours(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and len(value) <= 200
        and all(_valid_layer_colour_key(k) and isinstance(v, str) and v in COLOURS for k, v in value.items())
    )


def _valid_hidden(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= 200 and all(isinstance(v, str) and 0 < len(v) <= 80 for v in value)


def checked_prefs(body: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in body.items():
        if key not in PREF_DEFAULTS or value is None:
            continue
        ok = {
            "week_start": value in ("mon", "sun"),
            "day_start": isinstance(value, str) and TIME_RE.match(value) is not None,
            "holidays": value in ("auto", "off"),
            "week_numbers": isinstance(value, bool),
            "remind_default": value == -1 or value in REMIND_CHOICES,
            "notify_kiboto": isinstance(value, bool),
            "hidden": _valid_hidden(value),
            "layer_colours": _valid_layer_colours(value),
            "view": value in ("day", "week", "month", "list"),
        }[key]
        if not ok:
            raise CalendarError(422, f"{key} cannot be {value!r}.", "calendar_bad_setting")
        out[key] = value
    return out


# --- the old Calendar's items move over once ------------------------------------------------------


def migrate(store: dict[str, Any], admin_uid: str) -> int:
    """Moves each old note, reminder, task and event into its owner's My calendar once (13 Dec):
    reminders and events become events with their reminder (Kiboto keeps notifying, as it did),
    tasks stay tasks, notes become day notes. Old notes without an owner go to the first
    administrator, as only administrators saw them. `moved` remembers each one, so a second run
    moves nothing. Returns how many moved."""
    moved = store.setdefault("moved", {})
    count = 0
    for note in store.get("notes", []) or []:
        nid = str(note.get("id") or "")
        owner = str(note.get("owner") or admin_uid or "")
        if not nid or nid in moved or not owner or not DAY_RE.match(str(note.get("date") or "")):
            continue
        cal = personal_of(store, owner)
        kind = str(note.get("type") or "note")
        made = {"id": new_id(), "calendar": cal["id"], "by": owner, "created_at": note.get("created_at") or time.time()}
        made["updated_at"] = note.get("updated_at") or made["created_at"]
        made["title"] = str(note.get("title") or "")[:256]
        remind = note.get("remind_minutes")
        if kind == "task":
            made.update(due=note["date"], done=bool(note.get("completed")), notes=str(note.get("description") or ""))
            made["done_at"] = made["updated_at"] if made["done"] else 0
            store.setdefault("tasks", []).append(made)
        elif kind == "note" and remind is None:
            text = made.pop("title") + ("\n" + str(note["description"]) if note.get("description") else "")
            made.update(date=note["date"], text=text[:2048])
            store.setdefault("day_notes", []).append(made)
        else:
            _moved_event(store, note, made, owner)
        moved[nid] = made["id"]
        count += 1
    if count:
        logger.info("[Calendar] moved %d items of the old Calendar into My calendar", count)
    return count


def _moved_event(store: dict[str, Any], note: dict[str, Any], made: dict[str, Any], owner: str) -> None:
    clock = str(note.get("time") or "")
    when = {"date": note["date"], "time": "", "end_date": note["date"], "end_time": ""}
    if TIME_RE.match(clock):
        end = min(minutes_of(clock) + 60, 23 * 60 + 59)
        when.update(time=clock, end_time=f"{end // 60:02d}:{end % 60:02d}")
    remind = note.get("remind_minutes")
    made.update(when, location="", notes=str(note.get("description") or ""), rrule="", exdates=[], overrides={})
    made.update(reminders=[remind] if remind is not None else [], notify=[owner] if remind is not None else [])
    made.update(invitees=[], category=str(note.get("category") or ""))
    store.setdefault("events", []).append(made)
    if remind is not None and note.get("remind_state"):
        # sent (or missed) before the move: not sent again
        key = f"{made['id']}|{note['date']}|{remind}|{owner}"
        store.setdefault("sent", {})[key] = float(note.get("reminded_at") or time.time())
