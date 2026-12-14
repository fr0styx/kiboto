"""Each person's own notification choices (the Notification Center's Settings › For me, notifcv-a).

A person chooses, per app, whether its news shows in the bell, reaches their phone (the Kiboto phone
app's pushes, and their own ntfy topic when they set one) and their e-mail; quiet hours (off unless
turned on); and whether their phone and e-mail get each alert as it happens or one summary a day.
The choices live with the account (preferences["notif"]), so they follow the person to every device.

Someone who never saved choices keeps what Kiboto did before: their pushes about their own account,
calendar and files, the household's pushes when they are an administrator, and the kinds their own
alert route names (notifications.get_route). A failing drive, a power cut and a strange sign-in
always get through quiet hours and the daily summary.

What waits for the morning is kept in notification_held.json (at most HELD_MAX per person) and sent
by notif_held.flush from the scheduler. This module sends nothing itself.
"""

import os
import sqlite3
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json

# The rows of the For me table, and the alert kinds (notifications.ROUTABLE_EVENTS) each one covers.
# Sign-ins, Calendar and Files are about the person themself; Kib's news shows in the bell only.
APPS: dict[str, tuple[str, ...]] = {
    "signins": ("security", "signins"),
    "calendar": ("calendar",),
    "files": ("files",),
    "kib": ("kib",),
    "backup": ("backup",),
    "drives": ("smart", "storage"),
    "power": ("ups", "temp", "fan"),
    "apps": ("container",),
    "cameras": ("camera",),
    "other": ("copy", "health", "general"),
}
PERSONAL_APPS = ("signins", "calendar", "files", "kib")
BELL_ONLY = ("kib",)
CHANNELS = ("bell", "phone", "email")
URGENT_LEVELS = ("critical", "alert", "error")
# school nights: the evenings before a school day (Sunday to Thursday; Monday is 0)
SCHOOL_NIGHTS = (6, 0, 1, 2, 3)
HELD_FILE = os.path.join(DATA_DIR, "notification_held.json")
HELD_MAX = 50
SUMMARY_HOUR = 8  # the daily summary goes out at 08:00
ADMIN_ROLES = ("superadmin", "admin")
SYSTEM_VIEW = "system:view"


def app_of(kind: str) -> str:
    """The row of the For me table an alert kind belongs to ("" for none)."""
    for app, kinds in APPS.items():
        if kind == app or kind in kinds:
            return app
    return "other" if kind else ""


def defaults(app: str) -> dict[str, bool]:
    """The ticks of a row nobody changed: in the bell and on the phone, e-mail off."""
    return {"bell": True, "phone": app not in BELL_ONLY, "email": False}


def saved(user: dict[str, Any] | None) -> dict[str, Any] | None:
    """The choices a person saved (their account's preferences["notif"]), else None."""
    prefs = (user or {}).get("preferences") or {}
    notif = prefs.get("notif") if isinstance(prefs, dict) else None
    return notif if isinstance(notif, dict) else None


def user_of(username: str) -> dict[str, Any] | None:
    """The account row of a name, or None when it cannot be read."""
    try:
        from backend.users_db import get_user_by_username

        return get_user_by_username(username)
    except (sqlite3.Error, OSError):
        logger.debug("notif_prefs: account %s could not be read", username, exc_info=True)
        return None


def channel_on(prefs: dict[str, Any], app: str, channel: str) -> bool:
    """Whether a row's box is ticked; Kib's phone and e-mail never are (it sends nothing there)."""
    if app in BELL_ONLY and channel != "bell":
        return False
    row = (prefs.get("apps") or {}).get(app)
    base = defaults(app)
    if isinstance(row, dict) and isinstance(row.get(channel), bool):
        return bool(row[channel])
    return base.get(channel, False)


def _minutes(hhmm: Any, fallback: int) -> int:
    try:
        h, m = str(hhmm).split(":")
        value = int(h) * 60 + int(m)
        return value if 0 <= value < 1440 else fallback
    except (ValueError, AttributeError):
        return fallback


def quiet_window(prefs: dict[str, Any]) -> tuple[int, int, str] | None:
    """(start, end, days) in minutes of the day when quiet hours are on, else None."""
    q = prefs.get("quiet") if isinstance(prefs, dict) else None
    if not isinstance(q, dict) or not q.get("on"):
        return None
    start, end = _minutes(q.get("start"), 22 * 60), _minutes(q.get("end"), 7 * 60)
    if start == end:
        return None
    return start, end, "school" if q.get("days") == "school" else "every"


def quiet_now(prefs: dict[str, Any] | None, now: float | None = None) -> bool:
    """Whether it is the person's quiet time now (the NAS's own clock). A window over midnight
    belongs to the evening it starts on; on school nights only Sunday to Thursday evenings count."""
    now = time.time() if now is None else now
    if quiet_until(prefs) > now:
        return True  # "Quiet now" in the panel
    win = quiet_window(prefs or {})
    if not win:
        return False
    start, end, days = win
    lt = time.localtime(now)
    minute = lt.tm_hour * 60 + lt.tm_min
    started = lt.tm_wday
    if start < end:
        inside = start <= minute < end
    else:
        inside = minute >= start or minute < end
        if minute < end:
            started = (lt.tm_wday - 1) % 7  # the night began yesterday evening
    return inside and (days == "every" or started in SCHOOL_NIGHTS)


def quiet_until(prefs: dict[str, Any] | None) -> float:
    """Until when "Quiet now" holds (0 when it was not turned on)."""
    q = (prefs or {}).get("quiet")
    try:
        return float(q.get("until") or 0) if isinstance(q, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


def quiet_ends(prefs: dict[str, Any], now: float) -> float:
    """When the quiet time that holds now ends (now itself when it is not quiet)."""
    until = quiet_until(prefs)
    if until > now:
        return max(until, quiet_ends({**prefs, "quiet": {**prefs["quiet"], "until": 0}}, now))
    win = quiet_window(prefs)
    if not win or not quiet_now(prefs, now):
        return now
    lt = time.localtime(now)
    minute = lt.tm_hour * 60 + lt.tm_min
    wait = (win[1] - minute) % 1440 or 1440
    return now - lt.tm_sec + wait * 60


def summary_due(hour: int, now: float) -> float:
    """The next moment the daily summary goes out: today at `hour`, else tomorrow."""
    lt = time.localtime(now)
    minute = lt.tm_hour * 60 + lt.tm_min
    wait = (hour * 60 - minute) % 1440 or 1440
    return now - lt.tm_sec + wait * 60


def always_through(kind: str, level: str) -> bool:
    """A failing drive, a power cut and a strange sign-in come at once, quiet or not."""
    if kind in ("ups", "security", "signins"):
        return True
    return kind in ("smart", "storage") and level in URGENT_LEVELS


def decide(prefs: dict[str, Any], app: str, channel: str, kind: str, level: str, now: float) -> str:
    """ "send", "hold" (until the quiet time ends or the summary goes out) or "drop" (not ticked)."""
    if not channel_on(prefs, app, channel):
        return "drop"
    if always_through(kind, level):
        return "send"
    if quiet_now(prefs, now):
        return "hold"
    if prefs.get("summary") == "daily" and level not in URGENT_LEVELS:
        return "hold"
    return "send"


def release_at(prefs: dict[str, Any], now: float) -> float:
    """When something held for a person goes out."""
    if prefs.get("summary") == "daily":
        return max(summary_due(SUMMARY_HOUR, now), quiet_ends(prefs, now))
    return quiet_ends(prefs, now)


def _scopes(user: dict[str, Any]) -> list[str]:
    import json

    from backend.users_db import get_role

    role = get_role(str(user.get("role_id") or "")) or {}
    try:
        return list(json.loads(role.get("scopes_json") or "[]"))
    except ValueError:
        return []


def may_get(user: dict[str, Any] | None, kind: str) -> bool:
    """Whether an account may be told about a kind of alert: news about themself always; security
    alerts only administrators and those who read the household's activity; the rest people who can
    see the system (notifications.may_receive's rule)."""
    if not user or user.get("status") != "active":
        return False
    if app_of(kind) in PERSONAL_APPS and kind != "security":
        return True
    from backend.auth import has_scope

    scopes = _scopes(user)
    if kind == "security":
        return has_scope(scopes, "*") or has_scope(scopes, "audit:read")
    return has_scope(scopes, SYSTEM_VIEW)


@json_locked(lambda *a, **k: HELD_FILE)
def hold(username: str, item: dict[str, Any]) -> int:
    """Keeps a message for a person until item["until"]; the oldest go first past HELD_MAX.
    Returns how many wait for them."""
    data = read_json(HELD_FILE, {}) or {}
    people = data.setdefault("people", {})
    items = [i for i in people.get(username) or [] if isinstance(i, dict)]
    items.append({k: item.get(k) for k in ("title", "body", "level", "url", "via", "to", "until", "at")})
    people[username] = items[-HELD_MAX:]
    atomic_write_json(HELD_FILE, data)
    return len(people[username])


@json_locked(lambda *a, **k: HELD_FILE)
def take_due(now: float) -> dict[str, list[dict[str, Any]]]:
    """Takes out what may go now: past its time, and the person is not in their quiet time."""
    data = read_json(HELD_FILE, {}) or {}
    people = data.get("people") or {}
    out: dict[str, list[dict[str, Any]]] = {}
    changed = False
    for username, items in list(people.items()):
        due = [i for i in items or [] if float(i.get("until") or 0) <= now]
        if not due:
            continue
        if quiet_now(saved(user_of(username)), now):
            continue
        out[username] = due
        rest = [i for i in items if i not in due]
        if rest:
            people[username] = rest
        else:
            people.pop(username)
        changed = True
    if changed:
        atomic_write_json(HELD_FILE, data)
    return out


def waiting(username: str) -> int:
    """How many messages wait for a person's quiet time or summary."""
    data = read_json(HELD_FILE, {}) or {}
    return len((data.get("people") or {}).get(username) or [])


def push_audience(users: list[str], kind: str, level: str, message: dict[str, Any], explicit: bool) -> list[str]:
    """Who gets a push now (web_push.notify with a kind): each person's Phone tick and quiet time;
    what waits is held. `explicit`: the sender named these people (a reminder, a sign-in, their
    space); else they are everyone with a phone app, and the household's alert goes to those who
    may get it: administrators unless they chose otherwise, and others who ticked it."""
    now = time.time()
    app = app_of(kind)
    out = []
    for name in users:
        user = user_of(name)
        prefs = saved(user)
        if prefs is None:
            if explicit or (user or {}).get("role_id") in ADMIN_ROLES:
                out.append(name)
            continue
        if not explicit and not may_get(user, kind):
            continue
        what = decide(prefs, app, "phone", kind, level, now)
        if what == "send":
            out.append(name)
        elif what == "hold":
            hold(name, {**message, "via": "push", "at": now, "until": release_at(prefs, now)})
    return out


def people_with_choices() -> list[str]:
    """The active accounts that saved their own choices."""
    try:
        from backend.users_db import list_users

        names = [str(u.get("username") or "") for u in list_users() if u.get("status", "active") == "active"]
    except (sqlite3.Error, OSError):
        logger.debug("notif_prefs: the accounts could not be listed", exc_info=True)
        return []
    return [n for n in names if n and saved(user_of(n)) is not None]


def ways(username: str, route: dict[str, Any], kind: str, level: str) -> dict[str, Any] | None:
    """A household alert on a person's own ntfy topic and e-mail, by their choices: {via: (to, what)},
    what being "send", "drop" or {"at", "until"} (held). None when they saved no choices. The e-mail
    goes to the address of their own alert route, else their account's."""
    user = user_of(username)
    prefs = saved(user)
    if prefs is None:
        return None
    now = time.time()
    app = app_of(kind)
    out: dict[str, Any] = {}
    for via, channel, to in (
        ("ntfy", "phone", route.get("ntfy_topic") or ""),
        ("email", "email", route.get("email") or (user or {}).get("email") or ""),
    ):
        what = decide(prefs, app, channel, kind, level, now)
        out[via] = (to, {"at": now, "until": release_at(prefs, now)} if what == "hold" else what)
    return out


def language_of(username: str) -> str:
    """The language a person chose for their notifications ("" for their Kiboto language)."""
    prefs = saved(user_of(username)) or {}
    lang = prefs.get("lang")
    return lang if lang in ("en", "de", "es", "fr", "zh") else ""
