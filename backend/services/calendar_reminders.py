"""Calendar reminders that really notify (D2, step 1).

A note, task or event in Calendar may carry `remind_minutes`: how many minutes before its start the
person wants a reminder (0, 5, 15, 30, 60 or 1440), or None for none. An item with a time starts at
that time; an all-day item counts from 09:00 of its day, so 0 is 09:00 that day and 1440 is 09:00 the
day before. The shape is an iCalendar VALARM `TRIGGER:-PT<n>M` one to one, for the CalDAV plan.
Times are in the household's time zone (General → time zone, identity.py).

The scheduler looks once a minute (tick). It keeps the next time a reminder is due in memory and
reads calendar_data.json (in DATA_DIR: never on a pool, so no drive wakes) only once one is due, or
after a change (invalidate). Each reminder is marked before it is sent, so it is sent once, and
only to the item's owner: their browsers and phones (web push), and their own alert route when
they set one. Changing the item's day, time or reminder arms it again.

Kiboto off at the time: a reminder found less than an hour late is sent and says it is late; an
older one is marked missed (Calendar shows it) and not sent.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json

CALENDAR_DATA_FILE = os.path.join(DATA_DIR, "calendar_data.json")

REMIND_CHOICES = (0, 5, 15, 30, 60, 1440)
ALL_DAY_HOUR = 9  # an all-day item's reminder counts from 09:00 of its day
LATE_AFTER_S = 120  # later than this after its time (two looks): sent, saying it is late
MISSED_AFTER_S = 3600  # later than this: not sent, marked missed
# what a sent (or missed) reminder leaves on its item; taken off again when the item is armed anew
DONE_KEYS = ("remind_state", "reminded_at")

_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

# the next time a reminder is due (None: none armed), and whether it was worked out after the
# last change: `gen` counts changes, so a look that read the store before one does not keep its answer
_NEXT: dict[str, Any] = {"due": None, "gen": 0, "seen": -1}
_NEXT_LOCK = threading.Lock()


def reset() -> None:
    """Forgets the next due time (tests; a restored calendar file)."""
    with _NEXT_LOCK:
        _NEXT.update(due=None, gen=0, seen=-1)


def invalidate() -> None:
    """A calendar item changed: the next look reads the store again."""
    with _NEXT_LOCK:
        _NEXT["gen"] += 1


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
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.debug("calendar reminders: unknown time zone %r, using UTC", name)
    return dt.UTC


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


def due_at(item: dict[str, Any], zone: dt.tzinfo | None = None) -> float | None:
    """When the item's reminder is due (a Unix time), or None without one.

    With a time: that many minutes before the start, as elapsed time (an iCalendar -PT<n>M). All
    day: counted on the clock from 09:00 of the day, so "a day before" is 09:00 the day before even
    across a daylight-saving change."""
    minutes = item.get("remind_minutes")
    if not valid_minutes(minutes) or minutes is None:
        return None
    zone = zone or household_zone()
    start = start_of(item, zone)
    if start is None:
        return None
    if item.get("time"):
        return start.timestamp() - minutes * 60
    wall = start.replace(tzinfo=None) - dt.timedelta(minutes=minutes)
    return wall.replace(tzinfo=zone).timestamp()


def armed(item: dict[str, Any]) -> bool:
    """A reminder still to come: set, not sent or missed yet, on an owned item not done."""
    return (
        item.get("remind_minutes") is not None
        and not item.get("remind_state")
        and bool(item.get("owner"))
        and not item.get("completed")
    )


def rearm(item: dict[str, Any]) -> None:
    """The item's day, time or reminder changed: its reminder comes again."""
    for key in DONE_KEYS:
        item.pop(key, None)


def next_due(store: dict[str, Any], zone: dt.tzinfo) -> float | None:
    """The earliest due time of the reminders still to come, or None."""
    times = [d for it in store.get("notes", []) if armed(it) and (d := due_at(it, zone)) is not None]
    return min(times) if times else None


def state_for(item: dict[str, Any], due: float, now: float) -> str:
    """sent, late or missed: what a due reminder becomes at this look."""
    late = now - due
    if late >= MISSED_AFTER_S:
        return "missed"
    # set after its time had passed (a reminder an hour before something in ten minutes): on time
    armed_at = float(item.get("updated_at") or 0)
    if late > LATE_AFTER_S and armed_at < due:
        return "late"
    return "sent"


def _empty_store() -> dict[str, Any]:
    return {"notes": [], "feeds": [], "feed_events": []}


def tick(now: float | None = None, path: str | None = None) -> list[str]:
    """The scheduler's look: sends the reminders that are due. Returns their ids (missed ones too).

    Cheap while nothing is due: the store is read only after a change or once the next reminder's
    time has come."""
    now = time.time() if now is None else now
    path = path or CALENDAR_DATA_FILE
    zone = household_zone()
    with _NEXT_LOCK:
        gen, fresh, due = _NEXT["gen"], _NEXT["seen"] == _NEXT["gen"], _NEXT["due"]
    if not fresh:
        due = next_due(read_json(path, _empty_store()) or _empty_store(), zone)
        with _NEXT_LOCK:
            if _NEXT["gen"] == gen:
                _NEXT.update(due=due, seen=gen)
    if due is None or now < due:
        return []
    with locked_json(path):
        store = read_json(path, _empty_store()) or _empty_store()
        done: list[tuple[dict[str, Any], str]] = []
        for item in store.get("notes", []):
            when = due_at(item, zone) if armed(item) else None
            if when is None or when > now:
                continue
            state = state_for(item, when, now)
            item["remind_state"], item["reminded_at"] = state, now
            done.append((dict(item), state))
        if done:
            atomic_write_json(path, store)
        later = next_due(store, zone)
        with _NEXT_LOCK:
            if _NEXT["gen"] == gen:
                _NEXT.update(due=later, seen=gen)
    for item, state in done:
        if state != "missed":
            deliver(item, state, zone, now)
    return [str(it.get("id")) for it, _ in done]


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
    first = str(item.get("description") or "").strip().splitlines()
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
