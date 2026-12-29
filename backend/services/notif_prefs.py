"""Each person's own notification choices (the Notification Center's Settings › For me, notifcv-a).

A person chooses, per app, whether its news shows in the bell, reaches their phone (the Kiboto phone
app's pushes, and their own ntfy topic when they set one) and their e-mail; quiet hours (off unless
turned on); and whether their phone and e-mail get each alert as it happens or one summary a day.
The choices live with the account (preferences["notif"]), so they follow the person to every device.

Someone who never saved choices keeps what Kiboto did before: their pushes about their own account,
calendar and files, the household's pushes when they are an administrator, and the kinds their own
alert route names (notifications.get_route). A failing drive, a power cut and a strange sign-in
always get through quiet hours and the daily summary. What a person silenced (silences.py) goes to
neither their phone nor their e-mail, quiet hours or not.

What waits for the morning is kept in notification_held.json (at most HELD_MAX per person) and sent
by notif_held.flush from the scheduler. This module sends nothing itself.

notifcv-b: Files has two kinds a person ticks on their own (a folder shared with them, files that came
in through their upload link), Backup can tell only of failures, the daily summary goes out at the
hour each person picks, and quiet hours and that hour are read in the person's own time zone. The
Sign-ins row's E-mail tick is the one switch for the e-mail about a new device (it was Activity's).

notifcv-c: each of Files' kinds has its own bell tick as well; it starts as the Files row's was.
"""

import functools
import json
import os
import sqlite3
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json

# The rows of the For me table, and the alert kinds (notifications.ROUTABLE_EVENTS) each one covers.
# Sign-ins, Calendar and Files are about the person themself; Kib's news shows in the bell only.
APPS: dict[str, tuple[str, ...]] = {
    "signins": ("security", "signins"),
    "calendar": ("calendar", "calendar_invite"),
    "files": ("files", "files_shared", "files_upload"),
    "kib": ("kib",),
    "backup": ("backup",),
    "drives": ("smart", "storage"),
    "power": ("ups", "temp", "fan"),
    "apps": ("container",),
    "cameras": ("camera",),
    "other": ("copy", "health", "general"),
}
PERSONAL_APPS = ("signins", "calendar", "files", "kib")
# the kinds a person ticks on their own rows, under their app's row
SUBKINDS = ("files_shared", "files_upload")
BELL_ONLY = ("kib",)
CHANNELS = ("bell", "phone", "email")
URGENT_LEVELS = ("critical", "alert", "error")
# school nights: the evenings before a school day (Sunday to Thursday; Monday is 0)
SCHOOL_NIGHTS = (6, 0, 1, 2, 3)
HELD_FILE = os.path.join(DATA_DIR, "notification_held.json")
HELD_MAX = 50
SUMMARY_HOUR = 8  # the daily summary goes out at 08:00 unless the person picks another hour
SIGNIN_MAIL_MARKER = os.path.join(DATA_DIR, "notif_signin_mail_moved.json")
KIND_BELL_MARKER = os.path.join(DATA_DIR, "notif_kind_bells.json")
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
    """The choices a person saved (their account's preferences["notif"]), else None. Choices that
    only hold the e-mail about a new device moved over from Activity ("seeded") are not saved ones.
    "tz" is the zone their own clock is set to, else the one their browser had when they saved."""
    prefs = (user or {}).get("preferences") or {}
    notif = prefs.get("notif") if isinstance(prefs, dict) else None
    if not isinstance(notif, dict) or notif.get("seeded"):
        return None
    own = prefs.get("timezone")
    return {**notif, "tz": own} if own and own != "auto" else notif


def user_of(username: str) -> dict[str, Any] | None:
    """The account row of a name, or None when it cannot be read."""
    try:
        from backend.users_db import get_user_by_username

        return get_user_by_username(username)
    except (sqlite3.Error, OSError):
        logger.debug("notif_prefs: account %s could not be read", username, exc_info=True)
        return None


def channel_on(prefs: dict[str, Any], app: str, channel: str, kind: str = "") -> bool:
    """Whether a row's box is ticked; Kib's phone and e-mail never are (it sends nothing there).
    A kind with its own row (SUBKINDS) follows that row, else its app's."""
    if app in BELL_ONLY and channel != "bell":
        return False
    sub = (prefs.get("kinds") or {}).get(kind) if kind in SUBKINDS else None
    if isinstance(sub, dict) and isinstance(sub.get(channel), bool):
        return bool(sub[channel])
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


@functools.lru_cache(maxsize=64)
def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def local_clock(prefs: dict[str, Any] | None, now: float) -> tuple[int, int, int]:
    """(minute of the day, second, weekday with Monday 0) in the person's zone (prefs["tz"]), else
    the NAS's own clock."""
    tz = _zone(str((prefs or {}).get("tz") or ""))
    if tz is not None:
        dt = datetime.fromtimestamp(now, tz)
        return dt.hour * 60 + dt.minute, dt.second, dt.weekday()
    lt = time.localtime(now)
    return lt.tm_hour * 60 + lt.tm_min, lt.tm_sec, lt.tm_wday


def quiet_now(prefs: dict[str, Any] | None, now: float | None = None) -> bool:
    """Whether it is the person's quiet time now (in their own zone). A window over midnight
    belongs to the evening it starts on; on school nights only Sunday to Thursday evenings count."""
    now = time.time() if now is None else now
    if quiet_until(prefs) > now:
        return True  # "Quiet now" in the panel
    win = quiet_window(prefs or {})
    if not win:
        return False
    start, end, days = win
    minute, _sec, weekday = local_clock(prefs, now)
    started = weekday
    if start < end:
        inside = start <= minute < end
    else:
        inside = minute >= start or minute < end
        if minute < end:
            started = (weekday - 1) % 7  # the night began yesterday evening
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
    minute, sec, _day = local_clock(prefs, now)
    wait = (win[1] - minute) % 1440 or 1440
    return now - sec + wait * 60


def summary_hour(prefs: dict[str, Any] | None) -> int:
    """The hour the person's daily summary goes out (0-23, else 08:00)."""
    hour = (prefs or {}).get("summary_hour")
    return hour if isinstance(hour, int) and not isinstance(hour, bool) and 0 <= hour < 24 else SUMMARY_HOUR


def summary_due(hour: int, now: float, prefs: dict[str, Any] | None = None) -> float:
    """The next moment the daily summary goes out: today at `hour` (the person's zone), else tomorrow."""
    minute, sec, _day = local_clock(prefs, now)
    wait = (hour * 60 - minute) % 1440 or 1440
    return now - sec + wait * 60


def always_through(kind: str, level: str) -> bool:
    """A failing drive, a power cut and a strange sign-in come at once, quiet or not."""
    if kind in ("ups", "security", "signins"):
        return True
    return kind in ("smart", "storage") and level in URGENT_LEVELS


def decide(prefs: dict[str, Any], app: str, channel: str, kind: str, level: str, now: float) -> str:
    """ "send", "hold" (until the quiet time ends or the summary goes out) or "drop" (not ticked, or
    a backup that went well for someone who asked for failures only)."""
    if not channel_on(prefs, app, channel, kind):
        return "drop"
    if app == "backup" and prefs.get("backup") == "failed" and channel != "bell" and level in ("info", "normal"):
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
        return max(summary_due(summary_hour(prefs), now, prefs), quiet_ends(prefs, now))
    return quiet_ends(prefs, now)


def _scopes(user: dict[str, Any]) -> list[str]:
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
    if item.get("mark"):  # for a silence made while it waits (silences.covers)
        item = {**item, "mark": {"reported": item.get("at"), **item["mark"]}}
    items.append(
        {k: item.get(k) for k in ("title", "body", "level", "url", "via", "to", "until", "at", "kind", "mark")}
    )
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


def push_choices(
    users: list[str], kind: str, level: str, now: float, explicit: bool = False, mark: dict[str, Any] | None = None
) -> dict[str, dict[str, Any] | None]:
    """Whose phone an alert is for, by their role and their own choices: {name: None when it goes now, else the
    choices it waits for}. push_audience sends by it, and who_gets (notifications) answers by it."""
    from backend.services import silences

    app = app_of(kind)
    out: dict[str, dict[str, Any] | None] = {}
    for name in users:
        user = user_of(name)
        # The default audience is decided before checking saved preferences. A linked
        # device does not keep an administrator's access after the account is disabled.
        if user and user.get("status", "active") != "active":
            continue
        if silences.holds(user, mark, now):
            continue
        prefs = saved(user)
        if prefs is None:
            if explicit or (user or {}).get("role_id") in ADMIN_ROLES:
                out[name] = None
            continue
        if not explicit and not may_get(user, kind):
            continue
        what = decide(prefs, app, "phone", kind, level, now)
        if what != "drop":
            out[name] = prefs if what == "hold" else None
    return out


def push_audience(
    users: list[str],
    kind: str,
    level: str,
    message: dict[str, Any],
    explicit: bool,
    mark: dict[str, Any] | None = None,
) -> list[str]:
    """Who gets a push now (web_push.notify with a kind): each person's Phone tick and quiet time;
    what waits is held. `explicit`: the sender named these people (a reminder, a sign-in, their
    space); else they are everyone with a phone app, and the household's alert goes to those who
    may get it: administrators unless they chose otherwise, and others who ticked it. Nobody who
    silenced what it is about (`mark`) gets it."""
    now = time.time()
    out = []
    for name, prefs in push_choices(users, kind, level, now, explicit, mark).items():
        if prefs is None:
            out.append(name)
        else:
            hold(
                name, {**message, "via": "push", "kind": kind, "mark": mark, "at": now, "until": release_at(prefs, now)}
            )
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


def signin_mail(username: str) -> bool:
    """Whether the person gets an e-mail when their account signs in on a new device: the Sign-ins
    row's E-mail tick in the Notification Center, the one switch for it (off unless ticked)."""
    prefs = (user_of(username) or {}).get("preferences") or {}
    notif = prefs.get("notif") if isinstance(prefs, dict) else None
    row = ((notif or {}).get("apps") or {}).get("signins") if isinstance(notif, dict) else None
    return isinstance(row, dict) and row.get("email") is True


def _moved(prefs: dict[str, Any]) -> bool:
    """Moves Activity's old "Email me too" into the Sign-ins row's E-mail tick; True when it changed."""
    activity = prefs.get("activity")
    if not isinstance(activity, dict) or "mail_new_device" not in activity:
        return False
    wanted = activity.pop("mail_new_device") is True
    notif = prefs.get("notif")
    if wanted and not isinstance(notif, dict):
        # not the person's saved choices: everything else stays as it was before they save any
        prefs["notif"] = {"apps": {"signins": {"email": True}}, "seeded": True}
    elif wanted and isinstance(notif, dict):
        apps = notif.setdefault("apps", {})
        row = apps.setdefault("signins", {}) if isinstance(apps, dict) else None
        if isinstance(row, dict):
            row.setdefault("email", True)  # a tick the person set in the Center stays theirs
    return True


def migrate_signin_mail(db_path: str | None = None) -> int:
    """Once (and safe to run again): each account's Activity "Email me too" becomes its Sign-ins
    E-mail tick, and the old setting goes. How many accounts changed."""
    from backend.users_db import update_user_profile, users_db_session

    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT id, preferences_json FROM users WHERE preferences_json LIKE '%mail_new_device%'"
        ).fetchall()
    changed = 0
    for row in rows:
        try:
            prefs = json.loads(row["preferences_json"] or "{}")
        except ValueError:
            continue
        if isinstance(prefs, dict) and _moved(prefs):
            update_user_profile(row["id"], preferences=prefs, db_path=db_path)
            changed += 1
    return changed


def migrate_signin_mail_once(db_path: str | None = None) -> int:
    """At start: the move above, unless it ran on this install already."""
    if os.path.exists(SIGNIN_MAIL_MARKER):
        return 0
    changed = migrate_signin_mail(db_path)
    atomic_write_json(SIGNIN_MAIL_MARKER, {"at": time.time(), "changed": changed})
    logger.info("[Notify] the new-device e-mail of %s accounts moved to the Notification Center", changed)
    return changed


def _kind_bells(prefs: dict[str, Any]) -> bool:
    """Gives each of Files' kinds the ticks it had from the Files row, the bell's included, wherever
    it has none of its own; True when it changed (a tick the person set on a kind stays theirs)."""
    notif = prefs.get("notif")
    apps = notif.get("apps") if isinstance(notif, dict) and not notif.get("seeded") else None
    if not isinstance(notif, dict) or not isinstance(apps, dict) or not isinstance(apps.get("files"), dict):
        return False
    held = notif.get("kinds")
    kinds: dict[str, Any] = held if isinstance(held, dict) else {}
    changed = False
    for kind in SUBKINDS:
        row = kinds.get(kind)
        own: dict[str, Any] = row if isinstance(row, dict) else {}
        if all(isinstance(own.get(way), bool) for way in CHANNELS):
            continue
        kinds[kind] = {way: channel_on(notif, "files", way, kind) for way in CHANNELS}
        changed = True
    if changed:
        notif["kinds"] = kinds
    return changed


def migrate_kind_bells(db_path: str | None = None) -> int:
    """Each of Files' kinds starts with the person's Files row's ticks, its bell tick included (safe
    to run again). How many accounts changed."""
    from backend.users_db import update_user_profile, users_db_session

    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT id, preferences_json FROM users WHERE preferences_json LIKE '%\"files\"%'"
        ).fetchall()
    changed = 0
    for row in rows:
        try:
            prefs = json.loads(row["preferences_json"] or "{}")
        except ValueError:
            continue
        if isinstance(prefs, dict) and _kind_bells(prefs):
            update_user_profile(row["id"], preferences=prefs, db_path=db_path)
            changed += 1
    return changed


def migrate_kind_bells_once(db_path: str | None = None) -> int:
    """At start: the step above, unless it ran on this install already."""
    if os.path.exists(KIND_BELL_MARKER):
        return 0
    changed = migrate_kind_bells(db_path)
    atomic_write_json(KIND_BELL_MARKER, {"at": time.time(), "changed": changed})
    logger.info("[Notify] Files' kinds of %s accounts got their own bell tick", changed)
    return changed
