"""What happens with new activity: a copy to a syslog server, and alerts an administrator picked.

Both are off until an administrator turns them on (Settings → Security → Activity). While one is
on, a thread reads the entries that are new in the four stores of the timeline every few seconds
(by id, on their indexes; history.db and users.db sit on the app-data disk, so no storage drive
wakes for it) and hands each to syslog and to the alert rules. The alerts that Kiboto sent before
(backend/services/security_alerts.py, e.g. a sign-in from a new device) go on as they were.
"""

from __future__ import annotations

import contextlib
import datetime
import ipaddress
import os
import socket
import sqlite3
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.ignored_errors import ignored
from backend.services import activity_timeline, change_labels
from backend.services.syslog_forward import SENDER, format_5424

STATE_FILE = os.path.join(DATA_DIR, "activity.json")
# where the copy got to in each store, so a restart goes on from there instead of leaving a gap
MARKS_FILE = os.path.join(DATA_DIR, "activity_marks.json")
# the ISO week the Monday summary went out for, so it goes once a week, also across restarts
WEEKLY_FILE = os.path.join(DATA_DIR, "activity_weekly.json")
WEEKLY_HOUR = 8  # Monday from 08:00 on the NAS's clock
POLL_EVERY = 5.0
MARKS_EVERY = 30.0
BATCH = 500
TRANSPORTS = ("udp", "tcp")
DEFAULT_CATEGORIES = ("signins", "settings")

# kind -> English title; the interface and the alert text name them by alert.activity.<kind>
ALERT_KINDS: dict[str, str] = {
    "signin_failed_outside": "A sign-in from outside the home network failed",
    # one person deleted activity_timeline.MANY_AT_ONCE files or more within one clock hour
    "many_deletes": "Many files were deleted at once",
    "settings_by_non_admin": "Settings were changed by someone who is not an administrator",
    "block_added": "An address was blocked",
    "token_change": "A change was made with an API token",
    # Monday from WEEKLY_HOUR: the last 7 days in figures (no entry starts it)
    "weekly_summary": "The week's activity",
}
# sent already by the security alerts, whatever is chosen here (shown as always on)
ALWAYS_SENT = ("new_device",)
_FAILED_SIGNINS = (
    "auth.login.failure",
    "auth.mfa.failure",
    "auth.passkey.failure",
    "smb.login.failure",
)


def _initial_state() -> dict[str, Any]:
    """The watcher's state at start: no thread, no place in the stores, nothing written yet."""
    return {"thread": None, "stop": threading.Event(), "last": {}, "polls": 0, "saved": {}, "saved_at": 0.0}


_state: dict[str, Any] = _initial_state()


def _defaults() -> dict[str, Any]:
    return {
        "syslog": {
            "enabled": False,
            "host": "",
            "port": 514,
            "transport": "udp",
            "tls": False,
            "verify": True,
            "categories": list(DEFAULT_CATEGORIES),
        },
        "alerts": {k: False for k in ALERT_KINDS},
    }


def settings() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    data = data if isinstance(data, dict) else {}
    out = _defaults()
    out["syslog"].update({k: v for k, v in (data.get("syslog") or {}).items() if k in out["syslog"]})
    out["alerts"].update({k: bool(v) for k, v in (data.get("alerts") or {}).items() if k in ALERT_KINDS})
    return out


def validate_host(host: str) -> str:
    """ "" when the syslog server may be used: a name or an address on the home network or beyond,
    but not this machine itself or a cloud's metadata service (ssrf_guard)."""
    host = str(host or "").strip()
    if not host or len(host) > 253 or any(c.isspace() for c in host) or "/" in host:
        return "Give the syslog server's name or address."
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not all(part and len(part) <= 63 for part in host.split(".")):
            return "Give the syslog server's name or address."
    from backend.services.ssrf_guard import validate_mail_host

    ok, why = validate_mail_host(host)
    return "" if ok else why


def save_syslog(values: dict[str, Any]) -> dict[str, Any]:
    """Saves the syslog settings (already checked by the API's model) and applies them."""
    with locked_json(STATE_FILE):
        cur = settings()
        cur["syslog"].update(values)
        cur["syslog"]["categories"] = [c for c in cur["syslog"]["categories"] if c in change_labels.CATEGORIES]
        atomic_write_json(STATE_FILE, cur, indent=1)
    apply()
    return cur["syslog"]


def save_alerts(values: dict[str, bool]) -> dict[str, bool]:
    with locked_json(STATE_FILE):
        cur = settings()
        cur["alerts"].update({k: bool(v) for k, v in values.items() if k in ALERT_KINDS})
        atomic_write_json(STATE_FILE, cur, indent=1)
    apply()
    return cur["alerts"]


def public_state() -> dict[str, Any]:
    from backend.services import change_record, file_activity, share_activity

    cfg = settings()
    return {
        "syslog": {**cfg["syslog"], "status": SENDER.status()},
        "alerts": cfg["alerts"],
        "alert_kinds": list(ALERT_KINDS),
        "always_sent": list(ALWAYS_SENT),
        "categories": list(change_labels.CATEGORIES),
        "record": change_record.status(),
        "files": {**file_activity.status(), "not_recorded": share_activity.dropped()},
        "watching": bool(_state["thread"] and _state["thread"].is_alive()),
    }


def hostname() -> str:
    try:
        return socket.gethostname().split(".")[0] or "kiboto"
    except OSError:
        return "kiboto"


def test_message(cfg: dict[str, Any], by: str = "") -> tuple[bool, str, str]:
    row = {
        "source": "change",
        "ts": time.time(),
        "category": "settings",
        "kind": "syslog_test",
        "person": by,
        "result": "ok",
        "trigger": "person",
        "text": "Kiboto test entry: the syslog server receives the activity log.",
    }
    return SENDER.test(cfg, format_5424(row, hostname()))


# ---- the alerts


def _outside(ip: str) -> bool:
    from backend.services.known_devices import outside_home

    return outside_home(ip)


def alert_kind(row: dict[str, Any]) -> str:
    """Which of the alert kinds an entry is ("" for none)."""
    source, kind = row.get("source"), str(row.get("kind") or "")
    if source == "security" and kind in _FAILED_SIGNINS and _outside(str(row.get("address") or "")):
        return "signin_failed_outside"
    if source == "event" and kind == "ip_blocked":
        return "block_added"
    if source == "change" and row.get("result") == "ok":
        if row.get("trigger") == "app":
            return "token_change"
        role = str((row.get("fields") or {}).get("role") or "")
        if (
            row.get("trigger") == "person"
            and role != "admin"
            and row.get("category") in ("settings", "system", "storage", "kib")
        ):
            return "settings_by_non_admin"
    return ""


def _alert(kind: str, row: dict[str, Any]) -> None:
    from backend.services.notifications import send_notification
    from backend.state import events_snapshot

    # an entry of the event log is a card in the bell: this alert is about that one
    entry = next((e for e in events_snapshot() if row.get("source") == "event" and e.get("id") == row.get("id")), None)
    who = str(row.get("person") or "")
    where = str(row.get("address") or "")
    what = str(row.get("text") or "")
    message = ", ".join(x for x in (what, f"by {who}" if who else "", f"from {where}" if where else "") if x)
    send_notification(
        f"Kiboto activity: {ALERT_KINDS[kind]}",
        message,
        text={
            "title_key": f"alert.activity.{kind}",
            "msg_key": "alert.activity.msg",  # gitleaks:allow (a text key)
            "params": {"what": what, "who": who or "-", "where": where or "-"},
        },
        level="warning",
        event_type="security",
        dedup_key=f"activity:{kind}:{who}:{where}",
        record=False,  # the entry is in the timeline already
        entry=entry,
    )


# ---- the Monday summary


def weekly_week(now: float, sent: str) -> str:
    """The ISO week ("2026-W51") whose summary is due at `now` on the NAS's clock: on a Monday from
    WEEKLY_HOUR, once; "" otherwise."""
    lt = time.localtime(now)
    if lt.tm_wday != 0 or lt.tm_hour < WEEKLY_HOUR:
        return ""
    year, week, _day = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday).isocalendar()
    due = f"{year}-W{week:02d}"
    return "" if due == sent else due


def weekly_if_due(cfg: dict[str, Any], now: float | None = None) -> bool:
    """Sends the last 7 days in figures to the admins when the Monday summary is on and due; the
    week is written down first, so a send that fails is not tried again every few seconds."""
    if not cfg["alerts"].get("weekly_summary"):
        return False
    now = time.time() if now is None else now
    with locked_json(WEEKLY_FILE):
        saved = read_json(WEEKLY_FILE, {})
        week = weekly_week(now, str(saved.get("sent") or "") if isinstance(saved, dict) else "")
        if not week:
            return False
        atomic_write_json(WEEKLY_FILE, {"sent": week})
    c = activity_timeline.summary(
        activity_timeline.Filters(since=now - 7 * 86400, until=now, sources=("change", "security", "file"))
    )
    params = {
        "signins": c.get("signins", 0),
        "new_devices": c.get("new_devices", 0),
        "wrong": c.get("failed_signins", 0),
        "many": c.get("many_at_once", 0),
        "files": c.get("files", 0),
        "settings": c.get("settings", 0),
    }
    from backend.services.notifications import send_notification

    try:
        send_notification(
            f"Kiboto activity: {ALERT_KINDS['weekly_summary']}",
            "Last 7 days: {signins} sign-ins, {new_devices} new devices, {wrong} wrong passwords, "
            "{many} times many files at once, {files} files changed, {settings} settings changed".format(**params),
            text={
                "title_key": "alert.activity.weekly_summary",  # gitleaks:allow (a text key)
                "msg_key": "alert.activity.weekly_msg",  # gitleaks:allow (a text key)
                "params": params,
            },
            level="info",
            event_type="security",
            dedup_key=f"activity:weekly:{week}",
        )
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        logger.warning("[Activity] The weekly activity summary could not be sent", exc_info=True)
        return False
    return True


# ---- the watcher


# Kinds split off later (actui-b): a copy set up for Files still gets sharing, one for Settings Kib
_SPLIT_FROM = {"sharing": "files", "kib": "settings"}


def syslog_wants(categories: list[str], category: Any) -> bool:
    """Whether the syslog copy takes an entry of this category: chosen, or split off a chosen one."""
    cat = str(category or "")
    return cat in categories or _SPLIT_FROM.get(cat, "") in categories


def _wanted(cfg: dict[str, Any]) -> bool:
    return bool((cfg["syslog"]["enabled"] and cfg["syslog"]["host"]) or any(cfg["alerts"].values()))


def handle(rows: list[dict[str, Any]], cfg: dict[str, Any]) -> int:
    """Hands new entries to syslog and the alerts; returns how many alerts went out."""
    sys_cfg = cfg["syslog"]
    host = hostname()
    sent = 0
    for row in rows:
        if sys_cfg["enabled"] and sys_cfg["host"] and syslog_wants(sys_cfg["categories"], row.get("category")):
            SENDER.put(format_5424(row, host))
        kind = alert_kind(row)
        if kind and cfg["alerts"].get(kind):
            sent += _send(kind, row)
    if cfg["alerts"].get("many_deletes"):
        sent += sum(_send("many_deletes", row) for row in many_deleted(rows))
    return sent


def _send(kind: str, row: dict[str, Any]) -> int:
    try:
        _alert(kind, row)
        return 1
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        logger.warning("[Activity] An activity alert could not be sent", exc_info=True)
        return 0


def many_deleted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For each person whose deletes in these new rows took their count for a clock hour to
    activity_timeline.MANY_AT_ONCE or past it, one row to alert with: told once per person and hour,
    when the count crosses (counted in the store up to the last row read, so a long batch splits
    nothing)."""
    many = activity_timeline.MANY_AT_ONCE
    seen: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        who = str(row.get("person") or "")
        if row.get("source") != "file" or row.get("kind") not in activity_timeline.DELETES or not who:
            continue
        items = (row.get("fields") or {}).get("items")
        n = max(items, 1) if isinstance(items, int) and not isinstance(items, bool) else 1
        got = seen.setdefault((who.lower(), int(float(row["ts"]) // 3600)), {"row": row, "n": 0, "last": 0})
        got["n"] += n
        got["last"] = max(got["last"], int(row.get("id") or 0))
        got["row"] = row
    out = []
    for (_who, hour), got in seen.items():
        total = activity_timeline.deleted_in_hour(got["row"]["person"], hour * 3600.0, got["last"])
        if total >= many > total - got["n"]:
            out.append({**got["row"], "text": f"{total} files deleted within an hour"})
    return out


def poll_once() -> int:
    """Reads what is new since the last look; returns how many entries were handled."""
    from backend.services.user_spaces import homes_root

    cfg = settings()
    last = _state["last"]
    if not last:
        last.update(activity_timeline.newest_ids())  # what was there before is not sent again
        return 0
    rows, newest = activity_timeline.newer(last, BATCH, homes_root())
    last.update(newest)
    handle(rows, cfg)
    weekly_if_due(cfg)
    _state["polls"] += 1
    _save_marks()
    return len(rows)


def _save_marks(now: float | None = None, force: bool = False) -> None:
    """Writes where the copy got to when that moved, at most every MARKS_EVERY seconds (forced at
    shutdown); nothing is written while nothing new comes."""
    now = time.time() if now is None else now
    last = dict(_state["last"])
    if not last or last == _state["saved"] or (not force and now - _state["saved_at"] < MARKS_EVERY):
        return
    try:
        atomic_write_json(MARKS_FILE, last)
        _state.update(saved=last, saved_at=now)
    except OSError:
        ignored("backend.services.activity_watch._save_marks")


def _resume_marks() -> dict[str, int]:
    """Where the copy got to before a restart, never past what the stores hold now (a store made
    again starts its ids over); {} when there is none."""
    saved = read_json(MARKS_FILE, {}) if os.path.exists(MARKS_FILE) else {}
    if not isinstance(saved, dict) or not saved:
        return {}
    newest = activity_timeline.newest_ids()  # a store the file does not name starts from now
    return {s: min(v, n) if isinstance(v := saved.get(s, n), int) else n for s, n in newest.items()}


def _loop(stop: threading.Event) -> None:
    while not stop.wait(POLL_EVERY):
        try:
            poll_once()
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, RuntimeError):
            ignored("backend.services.activity_watch._loop")


def _spawn(stop_event: threading.Event) -> threading.Thread:
    t = threading.Thread(target=_loop, args=(stop_event,), name="activity-watch", daemon=True)
    t.start()
    return t


def apply() -> bool:
    """Starts or stops the watcher and points the syslog sender at the saved server."""
    try:
        cfg = settings()
    except (OSError, ValueError):
        logger.warning("[Activity] The activity settings could not be read", exc_info=True)
        return False
    SENDER.configure(cfg["syslog"])
    running = bool(_state["thread"] and _state["thread"].is_alive())
    if _wanted(cfg) and not running:
        _state["stop"] = threading.Event()
        _state["last"] = {}
        try:
            _state["last"] = _resume_marks()  # on again after a restart: from where the copy got to
            poll_once()  # else the starting point: entries from before are not sent
        except (sqlite3.Error, OSError, ValueError, TypeError):
            logger.warning("[Activity] The activity watcher starts without a starting point", exc_info=True)
        _state["thread"] = _spawn(_state["stop"])
    elif not _wanted(cfg) and running:
        stop(forget=True)
    elif not _wanted(cfg):
        _forget_marks()  # off: a later start begins from then
    return _wanted(cfg)


def _forget_marks() -> None:
    with contextlib.suppress(OSError):  # never written: nothing to forget
        os.remove(MARKS_FILE)
    _state.update(saved={}, saved_at=0.0)


def stop(forget: bool = False) -> None:
    """Stops the watcher. At shutdown (forget False) what was written last is sent first and where
    the copy got to is kept for the next start; turned off (forget True) that place is forgotten,
    so turning it on later starts from then, not from what happened while it was off."""
    running = bool(_state["thread"] and _state["thread"].is_alive())
    _state["stop"].set()
    _state["thread"] = None
    if running and not forget:
        try:
            poll_once()
            SENDER.drain()
            _save_marks(force=True)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, RuntimeError):
            ignored("backend.services.activity_watch.stop")
    if forget:
        _forget_marks()
    SENDER.stop()
