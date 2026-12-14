"""Calendar reminders from Kiboto (D2 step 1; calcv-a: events of Calendar's own store).

An event carries reminders (minutes before its start: calendar_store.REMIND_CHOICES) and the people
who asked Kiboto to notify them too ("Also notify me from Kiboto", owner decision 8: phones alert
on their own once they sync, calcv-b). A task may carry one reminder from the old Calendar. An item
with a time starts at that time; an all-day one counts from 09:00 of its day, so 0 is 09:00 that day
and 1440 is 09:00 the day before. The shape is an iCalendar VALARM `TRIGGER:-PT<n>M` one to one.
An event may also be reminded "N days before, at HH:MM" ("1d@09:00", calcv-b): that clock time on
that day in the reminded person's own time zone (My account), else the household's, so a
daylight-saving change in between does not move it. Event times are in the household's time zone
(General → time zone, identity.py). Every date of a repeating event has its own reminders.

The scheduler looks once a minute (tick). It keeps the next time a reminder is due in memory and
reads calendar_data.json (in DATA_DIR: never on a pool, so no drive wakes) only once one is due,
after a change (calendar_store.changed) or once an hour (the dates ahead move on). Each reminder
is marked in the store's `sent` before it is sent, so it is sent once, and only to the people who
asked for it and still see the event: their browsers and phones (web push), and their own alert
route when they set one.

Kiboto off at the time: a reminder found less than an hour late is sent and says it is late; an
older one is marked missed and not sent.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json
from backend.services import calendar_store

REMIND_CHOICES = calendar_store.REMIND_CHOICES
ALL_DAY_HOUR = 9  # an all-day item's reminder counts from 09:00 of its day
LATE_AFTER_S = 120  # later than this after its time (two looks): sent, saying it is late
MISSED_AFTER_S = 3600  # later than this: not sent, marked missed
LOOK_AGAIN_S = 3600  # the dates ahead move on: worked out again at least this often
AHEAD_DAYS = 9  # starts this far ahead are looked at (the longest reminder is a week before, or 7 days at 00:00)
KEEP_SENT_S = 12 * 86400  # how long a sent mark is kept (past every reminder it could stand for)

_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

# the next time a reminder is due (None: none armed), the change count it was worked out at, and when
_NEXT: dict[str, Any] = {"due": None, "gen": 0, "seen": -1, "at": 0.0}
_NEXT_LOCK = threading.Lock()


def reset() -> None:
    """Forgets the next due time (tests; a restored calendar file)."""
    with _NEXT_LOCK:
        _NEXT.update(due=None, gen=0, seen=-1, at=0.0)


def invalidate() -> None:
    """A calendar item changed: the next look reads the store again."""
    calendar_store.changed()


def valid_minutes(value: Any) -> bool:
    """None (no reminder) or one of REMIND_CHOICES; a bool is not a number of minutes."""
    return value is None or (type(value) is int and value in REMIND_CHOICES)


def household_zone() -> dt.tzinfo:
    """The household's time zone (identity.py), else the container's TZ, else UTC."""
    try:
        from backend.services.identity import get_identity

        name = str(get_identity().get("timezone") or "")
    except (OSError, ValueError):
        name = ""
    return _zone_named(name)


def person_zone(user_id: str, household: dt.tzinfo) -> dt.tzinfo:
    """A person's own time zone (My account → time zone), or the household's when they follow it
    (or theirs cannot be read)."""
    try:
        from backend.users_db import get_user_by_id

        name = str(((get_user_by_id(user_id) or {}).get("preferences") or {}).get("timezone") or "")
    except (OSError, ValueError, sqlite3.Error) as e:
        logger.debug("calendar reminders: time zone of %s not read: %s", user_id, e)
        name = ""
    return household if name in ("", "auto") else _zone_named(name, household)


def _zone_named(name: str, fallback: dt.tzinfo = dt.UTC) -> dt.tzinfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.debug("calendar reminders: unknown time zone %r", name)
    return fallback


def start_of(item: dict[str, Any], zone: dt.tzinfo) -> dt.datetime | None:
    """When the item starts, in the zone (09:00 for an all-day item), or None when its day or time
    cannot be read."""
    m = _DATE.match(str(item.get("date") or ""))
    if not m:
        return None
    hour, minute = ALL_DAY_HOUR, 0
    when = str(item.get("time") or "")
    if when:
        tm = _TIME.match(when)
        if not tm:
            return None
        hour, minute = int(tm.group(1)), int(tm.group(2))
    try:
        return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), hour, minute, tzinfo=zone)
    except ValueError:
        return None


def due_at(
    item: dict[str, Any], minutes: Any, zone: dt.tzinfo | None = None, own: dt.tzinfo | None = None
) -> float | None:
    """When a reminder `minutes` before the item is due (a Unix time), or None.

    With a time: that many minutes before the start, as elapsed time (an iCalendar -PT<n>M). All
    day: counted on the clock from 09:00 of the day, so "a day before" is 09:00 the day before even
    across a daylight-saving change. "N days before, at HH:MM": that clock time N days before the
    item's day, in the person's own zone `own` (else the household's)."""
    zone = zone or household_zone()
    at = calendar_store.remind_at(minutes)
    if at:
        start = start_of(item, zone)
        if start is None:
            return None
        day = start.date() - dt.timedelta(days=at[0])
        return dt.datetime(day.year, day.month, day.day, *divmod(at[1], 60), tzinfo=own or zone).timestamp()
    if not valid_minutes(minutes) or minutes is None:
        return None
    start = start_of(item, zone)
    if start is None:
        return None
    if item.get("time"):
        return start.timestamp() - minutes * 60
    wall = start.replace(tzinfo=None) - dt.timedelta(minutes=minutes)
    return wall.replace(tzinfo=zone).timestamp()


def alarms(store: dict[str, Any], zone: dt.tzinfo, now: float) -> list[tuple[float, str, dict[str, Any]]]:
    """Every reminder of the days around now still to send: (due time, its key, what to say and to
    whom). The key names the item, the date, the minutes and the person, so each is sent once."""
    today = dt.datetime.fromtimestamp(now, zone).date()
    lo, hi = today - dt.timedelta(days=1), today + dt.timedelta(days=AHEAD_DAYS)
    sent = store.get("sent") or {}
    out = []
    zones: dict[str, dt.tzinfo] = {}  # each person's own zone, read once and only for a day-and-time reminder
    for ev in store.get("events", []) or []:
        people = [u for u in ev.get("notify") or [] if u]
        if not people or not ev.get("reminders"):
            continue
        for occ in calendar_store.occurrences(ev, lo, hi):
            for minutes in ev["reminders"]:
                for uid in people:
                    if calendar_store.remind_at(minutes) and uid not in zones:
                        zones[uid] = person_zone(uid, zone)
                    own = zones.get(uid)
                    due = due_at(occ, minutes, zone, own)
                    key = f"{ev['id']}|{occ['occ']}|{minutes}|{uid}"
                    if due is not None and key not in sent:
                        out.append((due, key, {**occ, "id": ev["id"], "owner": uid, "event": ev}))
    for task in store.get("tasks", []) or []:
        minutes = task.get("remind_minutes")
        if task.get("done") or minutes is None or not task.get("due") or not task.get("by"):
            continue
        item = {"id": task["id"], "date": task["due"], "time": "", "title": task.get("title", "")}
        due = due_at(item, minutes, zone)
        key = f"{task['id']}|{task['due']}|{minutes}|{task['by']}"
        if due is not None and key not in sent and lo.isoformat() <= task["due"] < hi.isoformat():
            out.append((due, key, {**item, "notes": task.get("notes", ""), "owner": task["by"], "task": task}))
    return out


def next_due(store: dict[str, Any], zone: dt.tzinfo, now: float) -> float | None:
    """The earliest due time of the reminders still to come, or None."""
    times = [due for due, _k, _i in alarms(store, zone, now)]
    return min(times) if times else None


def state_for(armed_at: float, due: float, now: float) -> str:
    """sent, late or missed: what a due reminder becomes at this look."""
    late = now - due
    if late >= MISSED_AFTER_S:
        return "missed"
    # set after its time had passed (a reminder an hour before something in ten minutes): on time
    if late > LATE_AFTER_S and armed_at < due:
        return "late"
    return "sent"


def _still_sees(store: dict[str, Any], item: dict[str, Any]) -> bool:
    """The person may still read the event (a member of its calendar, or invited to it)."""
    ev = item.get("event")
    if ev is None:
        return True
    uid = str(item.get("owner") or "")
    if any(i.get("user") == uid for i in ev.get("invitees") or []):
        return True
    cal = calendar_store.calendar(store, str(ev.get("calendar") or ""))
    return bool(cal) and calendar_store.can_read(cal, calendar_store.Who(uid))


def _look(now: float, zone: dt.tzinfo) -> tuple[float | None, bool]:
    """(the next due time, whether it was worked out again) from the cache or the store."""
    gen = calendar_store.generation()
    with _NEXT_LOCK:
        fresh = _NEXT["seen"] == gen and now - float(_NEXT["at"]) < LOOK_AGAIN_S
        due = _NEXT["due"]
    if fresh:
        return due, False
    due = next_due(calendar_store.load(), zone, now)
    with _NEXT_LOCK:
        _NEXT.update(due=due, seen=gen, at=now)
    return due, True


def tick(now: float | None = None) -> list[str]:
    """The scheduler's look: sends the reminders that are due. Returns their keys (missed ones too).

    Cheap while nothing is due: the store is read only after a change, once an hour, or once the
    next reminder's time has come."""
    now = time.time() if now is None else now
    zone = household_zone()
    due, _ = _look(now, zone)
    if due is None or now < due:
        return []
    path = calendar_store.DATA_FILE
    with locked_json(path):
        store = calendar_store.load()
        done: list[tuple[dict[str, Any], str, str]] = []
        for when, key, item in alarms(store, zone, now):
            if when > now:
                continue
            armed = float((item.get("event") or item.get("task") or {}).get("updated_at") or 0)
            state = state_for(armed, when, now)
            store.setdefault("sent", {})[key] = now
            done.append((item, state, key))
        store["sent"] = {k: v for k, v in (store.get("sent") or {}).items() if now - float(v) < KEEP_SENT_S}
        atomic_write_json(path, store)
        gen = calendar_store.generation()
        later = next_due(store, zone, now)
        with _NEXT_LOCK:
            _NEXT.update(due=later, seen=gen, at=now)
    for item, state, _key in done:
        if state != "missed" and _still_sees(store, item):
            deliver(item, state, zone, now)
    return [key for _i, _s, key in done]


def _owner_name(user_id: str) -> str:
    """The username of an active account, or "" (a deleted or locked person gets nothing)."""
    from backend.users_db import get_user_by_id

    user = get_user_by_id(user_id) or {}
    return str(user.get("username") or "") if user.get("status") == "active" else ""


def when_text(item: dict[str, Any], zone: dt.tzinfo, now: float, lang: str) -> str:
    """The reminder's first line: when the item is, in the person's language ("Today at 14:30")."""
    from backend import i18n

    today = dt.datetime.fromtimestamp(now, zone).date()
    day = str(item.get("date") or "")
    rel = "today" if day == today.isoformat() else "tomorrow" if day == (today + dt.timedelta(1)).isoformat() else ""
    when = str(item.get("time") or "")
    if when:
        if rel == "today":
            return i18n.t("alert.cal_remind.today", "Today at {time}", {"time": when}, lang)
        if rel == "tomorrow":
            return i18n.t("alert.cal_remind.tomorrow", "Tomorrow at {time}", {"time": when}, lang)
        return i18n.t("alert.cal_remind.on", "{date} at {time}", {"date": day, "time": when}, lang)
    if rel == "today":
        return i18n.t("alert.cal_remind.all_day_today", "Today, all day", None, lang)
    if rel == "tomorrow":
        return i18n.t("alert.cal_remind.all_day_tomorrow", "Tomorrow, all day", None, lang)
    return i18n.t("alert.cal_remind.all_day_on", "{date}, all day", {"date": day}, lang)


def message_for(item: dict[str, Any], state: str, zone: dt.tzinfo, now: float, lang: str) -> tuple[str, str]:
    """(title, body): the item's own title; when it is, its description's first line, and a word
    when the reminder comes late."""
    from backend import i18n

    lines = [when_text(item, zone, now, lang)]
    first = str(item.get("notes") or item.get("description") or "").strip().splitlines()
    if first and first[0].strip():
        lines.append(first[0].strip()[:200])
    if state == "late":
        lines.append(i18n.t("alert.cal_remind.late", "Late: Kiboto was off at the reminder time.", None, lang))
    return str(item.get("title") or "")[:120], "\n".join(lines)


def deliver(item: dict[str, Any], state: str, zone: dt.tzinfo, now: float) -> bool:
    """Sends one reminder to its owner alone: their browsers and phones, and their own alert route
    (ntfy or e-mail) when they set one. True when something was sent."""
    from backend.services import notifications, web_push

    try:
        username = _owner_name(str(item.get("owner") or ""))
    except (OSError, ValueError, KeyError) as e:
        logger.warning("[Calendar] reminder owner could not be read: %s", e)
        return False
    if not username:
        return False
    lang = notifications.person_language(username)
    title, body = message_for(item, state, zone, now, lang)
    url = f"/#/calendar/{item.get('date') or ''}"
    sent = False
    try:
        results = web_push.notify(title, body, level="normal", url=url, users=[username], kind="calendar")
        sent = any(200 <= s < 300 for s in results.values())
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Calendar] reminder push failed: %s", e)
    route = notifications.get_routes().get(username) or {}
    if route.get("ntfy_topic") or route.get("email"):
        sent = notifications.notify_person(username, title, body, level="info") or sent
    return sent
