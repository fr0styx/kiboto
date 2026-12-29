"""Monitor alert levels (later-monitor): an administrator's own warning and critical levels per reading.

Every reading starts switched off with Kiboto's own levels (the ones the built-in alerts and the
Monitor's verdict use today), so nothing changes until an administrator turns one on. A reading
that stays past a level for its minutes (5 unless set) sends one notification through the usual
path, and one more once it has been back within its levels for as long. While a reading is on, the
built-in alert for the same reading (CPU temperature, drive temperature, a full pool) leaves it to
these levels (monitor_levels.owns), so one crossing is told once.

The readings are the live stats the collector already has, and the pools' fullness the pool
check's cached sizes: nothing here reads a drive or wakes one.

notifui-3: Notification settings › Alerts shows and changes the same levels (set_levels, forget_levels), and
holds the household's own alerts on these readings (`own`): one level each, over or under it, for as long as
they say, with a name of their own. They are checked here with the others and tell the administrators, or only
write in History; their own switches decide about phones and e-mail. What the household turned off
(alert_choices.py) is not checked at all, and starts afresh when it is on again.

An alert within the wait between two like it is neither written nor sent, so it does not count as told here: it is
due again at the next check, for as long as the reading is past its level. What was told about a pool is kept over
a restart, and one at its critical level is told again every day, as Kiboto's own alert about it does.
"""

from __future__ import annotations

import math
import os
import secrets
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import monitor_levels

logger = config.logger

MINUTES_DEFAULT = 5
MINUTES_MAX = 120
CHECK_EVERY_S = 15.0
MAX_DRIVES = 64
REMIND_CRITICAL_S = 86400  # a pool that stays at its critical level (pool_alerts does the same)
OWN_MAX = 20  # own alerts of the household
NAME_MAX = 60
# how long the built-in alert waits: the processor a minute (stats_collector.CPU_HOLD_S), a drive and a pool not at
# all; the others have no built-in alert, only these levels
KIBOTO_MINUTES = {"cpu_temp": 1, "drive_temp": 0, "pool_full": 0, "cpu_load": 5, "memory": 5, "fan": 5}

# what each reading is: its unit, whether low is the bad side, and the range a level may take
SPEC: dict[str, dict[str, Any]] = {
    "cpu_temp": {"unit": "°C", "below": False, "lo": 30, "hi": 110},
    "drive_temp": {"unit": "°C", "below": False, "lo": 20, "hi": 100},
    "cpu_load": {"unit": "%", "below": False, "lo": 1, "hi": 100},
    "memory": {"unit": "%", "below": False, "lo": 1, "hi": 100},
    "pool_full": {"unit": "%", "below": False, "lo": 1, "hi": 100},
    "fan": {"unit": "RPM", "below": True, "lo": 0, "hi": 20000},
}
# the Monitor's verdict says "Keep an eye on it" and "Needs attention" at these (evaluateVerdict)
CPU_LOAD_LEVELS = (65, 85)
MEMORY_LEVELS = (78, 90)

# the notification kinds, so each one's own switch under Notifications applies
_KIND = {"cpu_temp": "temp", "drive_temp": "temp", "fan": "fan", "pool_full": "storage"}

TITLES: dict[str, dict[str, str]] = {
    "cpu_temp": {
        "warn": "CPU temperature is over its warning level",
        "crit": "CPU temperature is over its critical level",
        "ok": "CPU temperature is back to normal",
    },
    "drive_temp": {
        "warn": "Drive {name} is over its warning temperature",
        "crit": "Drive {name} is over its critical temperature",
        "ok": "Drive {name} is back to a normal temperature",
    },
    "cpu_load": {
        "warn": "CPU load is over its warning level",
        "crit": "CPU load is over its critical level",
        "ok": "CPU load is back to normal",
    },
    "memory": {
        "warn": "Memory use is over its warning level",
        "crit": "Memory use is over its critical level",
        "ok": "Memory use is back to normal",
    },
    "pool_full": {
        "warn": "Pool {name} is fuller than its warning level",
        "crit": "Pool {name} is fuller than its critical level",
        "ok": "Pool {name} is back under its warning level",
    },
    "fan": {
        "warn": "Fan {name} is slower than its warning speed",
        "crit": "Fan {name} is slower than its critical speed",
        "ok": "Fan {name} is back to a normal speed",
    },
}
OWN_NOW = "It is at {value}; the level is {level}."
OWN_OK_NOW = "It is back within its level: now {value}."
MESSAGE = "It has been at {value} for {minutes} min; the level is {level}."
OK_MESSAGE = "It has been back within its levels for {minutes} min: now {value}."


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class LevelError(ValueError):
    """Levels that can't be kept; the message says why."""


# what each reading did: {"sent": level told, "at": when, "seen": level now, "since": when it got there}
_track: dict[str, dict[str, Any]] = {}
_last: dict[str, Any] = {"at": 0.0, "kept": None}  # "kept": what the file has (_recall), None before it was read


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _shown(v: float | None, unit: str) -> str:
    if v is None:
        return "-"
    return f"{round(v) if abs(v - round(v)) < 0.05 else round(v, 1)} {unit}"


# --- Kiboto's own levels ----------------------------------------------------------------------
def kiboto_levels() -> dict[str, tuple[float | None, float | None]]:
    """The levels each reading has today, without any of an administrator's own: what the built-in
    alerts use (CPU: the Notifications level and 10 °C under it; pools: 85 and 95 %), the Monitor's
    verdict for CPU load and memory, and none for fans (a stopped fan is always alerted at once)."""
    from backend.fsutil import SETTINGS_RECHECK_SECS, read_json_cached
    from backend.services import pool_alerts
    from backend.services.notifications import NOTIFICATIONS_FILE

    cfg = read_json_cached(NOTIFICATIONS_FILE, {}, max_age=SETTINGS_RECHECK_SECS)
    crit = _num((cfg if isinstance(cfg, dict) else {}).get("cpu_temp_threshold", 85))
    crit = 85.0 if crit is None else crit  # what the collector's CPU check falls back to
    return {
        "cpu_temp": (max(50.0, crit - 10), crit),
        "drive_temp": (None, None),  # per drive: drive_levels
        "cpu_load": CPU_LOAD_LEVELS,
        "memory": MEMORY_LEVELS,
        "pool_full": (pool_alerts.FULL_WARN_PCT, pool_alerts.FULL_CRIT_PCT),
        "fan": (None, None),
    }


def _drive_kiboto(dev: str, nvme: Any, own_limits: dict[str, int]) -> tuple[int, int]:
    """A drive's levels as the built-in temperature alert has them (its owner's limit included)."""
    from backend import drive_health

    return drive_health.limits_for(drive_health.kind_of(dev, nvme), own_limits.get(dev), drive_health.rated_max(dev))


def _drive_ids() -> tuple[dict[str, str], dict[str, int]]:
    """dev -> serial, and the owners' own warning levels by dev (Drive Health details)."""
    try:
        from backend.hardware.disks import drive_serials_by_dev
        from backend.services.drive_notes import temp_limits_for_devs

        serials = drive_serials_by_dev()
        return serials, temp_limits_for_devs(serials)
    except (OSError, ValueError, KeyError, TypeError):
        return {}, {}


# --- the levels in force ----------------------------------------------------------------------
def _levels(r: dict[str, Any], kiboto: tuple[float | None, float | None]) -> tuple[float | None, float | None]:
    """A saved reading's levels: what was saved (None is "no level"), else Kiboto's."""
    return (
        _num(r["warn"]) if "warn" in r else kiboto[0],
        _num(r["crit"]) if "crit" in r else kiboto[1],
    )


def _in_force(cfg: dict[str, Any], name: str) -> bool:
    """Whether these levels tell anybody: the reading is on, and its alert not turned off for the household."""
    return bool(monitor_levels.reading_of(cfg, name).get("on")) and not monitor_levels.turned_off(cfg, name)


def _minutes(r: dict[str, Any]) -> int:
    m = r.get("minutes")
    return int(m) if isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= MINUTES_MAX else MINUTES_DEFAULT


def level_of(value: float, warn: float | None, crit: float | None, below: bool) -> str:
    """'crit', 'warn' or '' for a reading against its levels; fans count low speeds."""
    past = (lambda lvl: value <= lvl) if below else (lambda lvl: value >= lvl)
    if crit is not None and past(crit):
        return "crit"
    if warn is not None and past(warn):
        return "warn"
    return ""


def step(
    key: str,
    level: str,
    now: float,
    hold_s: float,
    track: dict[str, dict[str, Any]] | None = None,
    may_tell: Callable[[str], bool] = lambda what: True,
    remind_s: float = 0,
) -> str:
    """'warn', 'crit' or 'ok' when a reading has held a new level for hold_s, else ''. Each level is
    told once; going from critical down to warning is not told, back within the levels is. A reading at its
    critical level is past its warning level too: one that goes to and fro between the two is told as a
    warning once it was past that for hold_s. What `may_tell` holds back is not told, and is due again the next
    time. With `remind_s`, a critical level that stays is told again that long after the last time."""
    t = (_track if track is None else track).setdefault(key, {"sent": "", "seen": "", "since": now, "past": now})
    if now < t["since"]:  # the clock was set back: how long it lasted is not known
        t["since"] = t["past"] = now
    if level != t["seen"]:
        if not t["seen"] or not level:
            t["past"] = now
        t["seen"], t["since"] = level, now
    since = t["past"] if level == "warn" and not t["sent"] else t["since"]
    if level == t["sent"]:
        if level != "crit" or not remind_s or 0 <= now - t.get("at", now) < remind_s or not may_tell(level):
            return ""
        t["at"] = now
        return level
    if now - since < hold_s:
        return ""
    what = "ok" if not level else level if level == "crit" or not t["sent"] else ""
    if what and not may_tell(what):
        return ""
    t["sent"], t["at"] = level, now
    return what


# --- what was told about a pool, over a restart ------------------------------------------------
def _told_file() -> str:
    return os.path.join(config.DATA_DIR, "monitor_told.json")


def _recall() -> None:
    """Once, at the first check: a pool that was told as full is not told again because Kiboto restarted."""
    if _last["kept"] is not None:
        return
    kept = {}
    for key, t in _dict(read_json(_told_file(), {})).items():
        at = _num(_dict(t).get("at"))
        if at is not None and t.get("sent") in ("warn", "crit"):
            kept[key] = {"sent": t["sent"], "at": at}
            _track.setdefault(key, {**kept[key], "seen": t["sent"], "since": at, "past": at})
    _last["kept"] = kept


def _remember() -> None:
    """Writes what was told about the pools when it changed, not at every check."""
    kept = {k: {"sent": t["sent"], "at": t["at"]} for k, t in list(_track.items()) if "pool_full:" in k and t["sent"]}
    if kept == _last["kept"]:
        return
    try:
        atomic_write_json(_told_file(), kept)
    except OSError:  # a full or read-only system disk: the next change tries again
        logger.debug("monitor_alerts: what was told could not be kept", exc_info=True)
    _last["kept"] = kept


def tell_again(name: str, own_id: str = "") -> None:
    """What was only written in History and still stands is told at the next check: for a reading's alert, or for
    one of the household's own."""
    from backend.services import notifications

    start = f"own/{own_id}/" if own_id else name
    for key, t in list(_track.items()):
        if key.startswith(start) if own_id else key.split(":", 1)[0] == name:
            t["sent"] = ""
    notifications.forget_written(f"own:{own_id}:" if own_id else f"monlevel:{name}")


# --- the check, from the stats loop -----------------------------------------------------------
def _fans_running(fans: list[Any]) -> list[tuple[int, float]]:
    """The fans that should be turning: known to spin and not set to stand still (Zero RPM)."""
    from backend.state import Z_STATE

    known = set(Z_STATE.known_active_fans or ())
    tracker = Z_STATE.fan_state_tracker or {}
    out = []
    for i, rpm in enumerate(fans or []):
        v = _num(rpm)
        if v is None or i not in known:
            continue
        if (tracker.get(f"pwm{i + 1}") or {}).get("current", 67) == 0:
            continue  # commanded to stop: not slow
        out.append((i, v))
    return out


def _pools(pools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if pools is not None:
        return pools
    from backend.services import pool_alerts

    # what the pool check read last (every few minutes from the scheduler): nothing more is read here
    return pool_alerts.sizes(max_age=math.inf)


def readings(stats: dict[str, Any], on: set[str], pools: list[dict[str, Any]] | None = None):
    """(track key, reading, subject, value, dev) for each reading that is on and has a value now."""
    cpu = _dict(stats.get("cpu"))
    mem = _dict(stats.get("mem"))
    if "cpu_temp" in on and (v := _num(cpu.get("temp"))) is not None and v > 0:
        yield "cpu_temp", "cpu_temp", "", v, ""
    if "cpu_load" in on and (v := _num(cpu.get("util"))) is not None:
        yield "cpu_load", "cpu_load", "", v, ""
    if "memory" in on and (v := _num(mem.get("pct"))) is not None:
        yield "memory", "memory", "", v, ""
    if "drive_temp" in on:
        for d in stats.get("disks") or []:
            dev = str(d.get("dev") or d.get("name") or "")
            v = _num(d.get("temp"))
            if dev and v is not None and not d.get("standby"):
                yield f"drive_temp:{dev}", "drive_temp", str(d.get("name") or dev), v, dev
    if "pool_full" in on:
        for p in _pools(pools):
            size, used = _num(p.get("size")), _num(p.get("used"))
            if size and used is not None:
                yield f"pool_full:{p.get('name')}", "pool_full", str(p.get("name") or ""), used / size * 100, ""
    if "fan" in on:
        for i, rpm in _fans_running(stats.get("fans") or []):
            yield f"fan:{i + 1}", "fan", str(i + 1), rpm, ""


def check(
    stats: dict[str, Any],
    now: float | None = None,
    send: Callable[..., Any] | None = None,
    pools: list[dict[str, Any]] | None = None,
    force: bool = False,
) -> list[tuple[str, str]]:
    """Every CHECK_EVERY_S from the stats loop: each reading that is on against its levels; returns
    (track key, what was told) for each notification sent now. `send` is the collector's own
    notifier, which hands the sending to a worker so the fan loop never waits for it."""
    now = time.time() if now is None else now
    if not force and 0 <= now - _last["at"] < CHECK_EVERY_S:  # below 0: the clock was set back
        return []
    _last["at"] = now
    cfg = monitor_levels.saved()
    on = {n for n in SPEC if _in_force(cfg, n)}
    own = [o for o in monitor_levels.own(cfg) if o.get("on") and o.get("reading") in SPEC]
    kept = on | {_own_key(o) for o in own}
    _recall()
    for key in [k for k in list(_track) if k.split(":", 1)[0] not in kept]:
        _track.pop(key, None)  # a reading switched off starts afresh when it is on again
    told = _check_all(stats, now, send, pools, cfg, on, own) if on or own else []
    _remember()
    return told


def _not_held(dedup_key: str, now: float) -> Callable[[str], bool]:
    """Whether an alert under this key would be written and sent now. The settings are only read when one is due."""

    def may_tell(what: str) -> bool:
        from backend.services import notifications

        wait = notifications.load_notification_config().get("cooldown_seconds", notifications.COOLDOWN_S)
        level = {"ok": "info", "crit": "critical"}.get(what, "warning")
        return not notifications.held_back(f"{dedup_key}:{what}", level, wait, now)

    return may_tell


def _check_all(
    stats: dict[str, Any],
    now: float,
    send: Callable[..., Any] | None,
    pools: list[dict[str, Any]] | None,
    cfg: dict[str, Any],
    on: set[str],
    own: list[dict[str, Any]],
) -> list[tuple[str, str]]:
    if send is None:
        from backend.services.notifications import send_notification as send
    kiboto = kiboto_levels()
    drives_saved = _dict(cfg.get("drives"))
    wanted = on | {str(o["reading"]) for o in own}
    serials, own_limits = _drive_ids() if "drive_temp" in wanted else ({}, {})
    told = []
    for key, name, subject, value, dev in readings(stats, wanted, pools):
        for o in own:
            if o["reading"] == name and o.get("target") in (None, "", _target_of(name, subject, dev, serials)):
                told += _check_own(send, o, key, subject, value, now, serials.get(dev, ""))
        if name not in on:
            continue
        r = monitor_levels.reading_of(cfg, name)
        if name == "drive_temp":
            saved_drive = drives_saved.get(serials.get(dev) or dev) or drives_saved.get(dev)
            nvme = next((d.get("is_nvme") for d in stats.get("disks") or [] if d.get("dev") == dev), False)
            warn, crit = _levels(
                saved_drive if isinstance(saved_drive, dict) else {}, _drive_kiboto(dev, nvme, own_limits)
            )
        else:
            warn, crit = _levels(r, kiboto[name])
        minutes = _minutes(r)
        what = step(
            key,
            level_of(value, warn, crit, SPEC[name]["below"]),
            now,
            minutes * 60,
            may_tell=_not_held(f"monlevel:{key}", now),
            remind_s=REMIND_CRITICAL_S if name == "pool_full" else 0,
        )
        if what:
            _tell(
                send, key, name, what, subject, value, crit if what == "crit" else warn, minutes, serials.get(dev, "")
            )
            told.append((key, what))
    return told


def _tell(
    send: Callable[..., Any],
    key: str,
    name: str,
    what: str,
    subject: str,
    value: float,
    level: float | None,
    minutes: int,
    serial: str = "",
) -> None:
    unit = SPEC[name]["unit"]
    params = {"name": subject, "value": _shown(value, unit), "level": _shown(level, unit), "minutes": minutes}
    if serial:  # a new drive at this name is another drive
        params["serial"] = serial
    ok = what == "ok"
    text_of = "alert.monlevel." + ("ok_msg" if ok else "msg")
    send(
        title=TITLES[name][what].format(**params),
        message=(OK_MESSAGE if ok else MESSAGE).format(**params),
        level="info" if ok else "critical" if what == "crit" else "warning",
        event_type=_KIND.get(name, "system"),
        dedup_key=f"monlevel:{key}:{what}",
        text={
            "title_key": f"alert.monlevel.{name}.{what}",
            "msg_key": text_of,
            "params": params,
        },
    )


# --- the household's own alerts ---------------------------------------------------------------
def _own_key(o: dict[str, Any]) -> str:
    """Where an own alert's state is kept: another level or time is another alert, which starts afresh."""
    return f"own/{o.get('id')}/{o.get('reading')}/{bool(o.get('below'))}/{o.get('level')}/{o.get('minutes')}"


def _target_of(name: str, subject: str, dev: str, serials: dict[str, str]) -> str:
    """What an own alert about one drive, pool or fan names it by (a drive: its serial number)."""
    return (serials.get(dev) or dev) if name == "drive_temp" else subject


def _check_own(
    send: Callable[..., Any], o: dict[str, Any], key: str, subject: str, value: float, now: float, serial: str
) -> list[tuple[str, str]]:
    level = _num(o.get("level"))
    minutes = o.get("minutes")
    minutes = minutes if isinstance(minutes, int) and 0 <= minutes <= MINUTES_MAX else MINUTES_DEFAULT
    here = level_of(value, level, None, bool(o.get("below")))
    dedup_key = f"own:{o.get('id')}:{key}"
    what = step(f"{_own_key(o)}:{key}", here, now, minutes * 60, may_tell=_not_held(dedup_key, now))
    if not what:
        return []
    _tell_own(send, o, key, what, subject, value, level, minutes, serial)
    return [(f"own:{o.get('id')}:{key}", what)]


def _tell_own(
    send: Callable[..., Any],
    o: dict[str, Any],
    key: str,
    what: str,
    subject: str,
    value: float,
    level: float | None,
    minutes: int,
    serial: str,
) -> None:
    """An own alert, in the person's words: its name, and the drive, pool or fan where it is about any of them.
    Nothing but its own switches keeps it from phones and e-mail."""
    name = str(o.get("name") or "")
    unit = SPEC[o["reading"]]["unit"]
    params = {
        "name": f"{name}: {subject}" if subject and not o.get("target") else name,
        "own": str(o.get("id")),
        "value": _shown(value, unit),
        "level": _shown(level, unit),
        "minutes": minutes,
    }
    if serial:  # a new drive at this name is another drive
        params["serial"] = serial
    ok = what == "ok"
    if minutes:
        msg_key, msg = ("alert.monlevel.ok_msg", OK_MESSAGE) if ok else ("alert.monlevel.msg", MESSAGE)
    else:
        msg_key, msg = ("alert.own.ok_msg", OWN_OK_NOW) if ok else ("alert.own.msg", OWN_NOW)
    history = o.get("where") == "history"
    send(
        title=("{name}: back to normal" if ok else "{name}").format(name=params["name"]),
        message=msg.format(**params),
        level="info" if ok or history else "warning",
        event_type=_KIND.get(o["reading"], "system"),
        dedup_key=f"own:{o.get('id')}:{key}:{what}",
        deliver=not history,
        ways={"phone": o.get("push") is not False, "email": bool(o.get("email"))},
        text={"title_key": "alert.own.ok" if ok else "alert.own.title", "msg_key": msg_key, "params": params},
    )


def own_page(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """The own alerts as the page shows them; one with a reading this version does not know is left out."""
    return [
        {
            "id": str(o.get("id")),
            "on": bool(o.get("on")),
            "name": str(o.get("name") or ""),
            "reading": o["reading"],
            "target": str(o.get("target") or ""),
            "target_name": str(o.get("target_name") or ""),
            "below": bool(o.get("below")),
            "level": _num(o.get("level")),
            "minutes": o.get("minutes") if isinstance(o.get("minutes"), int) else MINUTES_DEFAULT,
            "where": "history" if o.get("where") == "history" else "tell",
            "push": o.get("push") is not False,
            "email": bool(o.get("email")),
        }
        for o in monitor_levels.own(cfg)
        if o.get("reading") in SPEC
    ]


def targets(drives: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """What an own alert can be about where there are several: the drives, the pools and the fans there are."""
    from backend.state import Z_STATE

    fans = sorted(set(Z_STATE.known_active_fans or ()))
    pools = [str(p.get("name") or "") for p in _pools(None)]
    return {
        "drive_temp": [{"id": d["id"], "name": d["name"]} for d in drives],
        "pool_full": [{"id": n, "name": n} for n in pools if n],
        "fan": [{"id": str(i + 1), "name": str(i + 1)} for i in fans],
    }


def _own_checked(body: dict[str, Any], was: dict[str, Any]) -> dict[str, Any]:
    """An own alert as it is kept, or LevelError."""
    o = {**was, **{k: v for k, v in body.items() if v is not None}}
    name = " ".join(str(o.get("name") or "").split())
    if not name or len(name) > NAME_MAX or not name.isprintable():
        raise LevelError(f"Give the alert a name of at most {NAME_MAX} characters")
    reading = o.get("reading")
    if reading not in SPEC:
        raise LevelError("There is no such reading")
    level, _ = _checked_pair(reading, o.get("level"), None)
    if level is None:
        raise LevelError("Give the alert a level")
    minutes = o.get("minutes", MINUTES_DEFAULT)
    least = 0 if KIBOTO_MINUTES[reading] == 0 else 1  # a pool and a drive change slowly: at once is fine
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not least <= minutes <= MINUTES_MAX:
        raise LevelError(f"Minutes must be between {least} and {MINUTES_MAX}")
    target = str(o.get("target") or "") if reading in ("drive_temp", "pool_full", "fan") else ""
    target_name = str(o.get("target_name") or "") if target else ""
    if any(len(v) > 128 or not v.isprintable() for v in (target, target_name) if v):
        raise LevelError("What the alert is about is not valid")
    return {
        "id": o["id"],
        "on": o.get("on") is not False,
        "name": name,
        "reading": reading,
        "target": target,
        "target_name": target_name or target,
        "below": bool(o["below"]) if isinstance(o.get("below"), bool) else bool(SPEC[reading]["below"]),
        "level": level,
        "minutes": minutes,
        "where": "history" if o.get("where") == "history" else "tell",
        "push": o.get("push") is not False,
        "email": bool(o.get("email")),
    }


def save_own(own_id: str, body: dict[str, Any]) -> str:
    """Makes an own alert ("" as its id) or changes one; what is not sent stays. Returns its id."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = _dict(read_json(path, {}))
        all_own = monitor_levels.own(cur)
        at = next((i for i, o in enumerate(all_own) if own_id and o.get("id") == own_id), None)
        if own_id and at is None:
            raise LevelError("This alert is not there any more")
        if at is None and len(all_own) >= OWN_MAX:
            raise LevelError(f"There can be {OWN_MAX} alerts of your own at most")
        made = _own_checked(body, all_own[at] if at is not None else {"id": secrets.token_hex(4)})
        was = all_own[at] if at is not None else {}
        all_own = [made if i == at else o for i, o in enumerate(all_own)] if at is not None else [*all_own, made]
        atomic_write_json(path, {**cur, "own": all_own})
    if was.get("where") == "history" and made["where"] == "tell":
        tell_again("", str(made["id"]))
    return str(made["id"])


def delete_own(own_id: str) -> None:
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = _dict(read_json(path, {}))
        left = [o for o in monitor_levels.own(cur) if o.get("id") != own_id]
        cur.pop("own", None)
        atomic_write_json(path, {**cur, "own": left} if left else cur)


# --- what the Monitor shows, and saving ---------------------------------------------------------
def page(stats: dict[str, Any] | None = None) -> dict[str, Any]:
    """Each reading with its switch, levels, minutes and Kiboto's own levels, and each drive the live
    stats know with its own levels (asleep ones too: nothing is woken)."""
    if stats is None:
        from backend.state import Z_STATE

        with Z_STATE.lock:
            raw = Z_STATE.cached_stats
            stats = dict(raw) if isinstance(raw, dict) else {}
    cfg = monitor_levels.saved()
    kiboto = kiboto_levels()
    rows = []
    for name in monitor_levels.READINGS:
        r = monitor_levels.reading_of(cfg, name)
        warn, crit = _levels(r, kiboto[name])
        spec = SPEC[name]
        rows.append(
            {
                "id": name,
                "on": _in_force(cfg, name),
                # what the household chose for this alert in Notification settings › Alerts
                "off": monitor_levels.turned_off(cfg, name),
                "history": _history_only(cfg, name),
                "warn": warn,
                "crit": crit,
                "minutes": _minutes(r),
                "kiboto": {"warn": kiboto[name][0], "crit": kiboto[name][1]},
                "unit": spec["unit"],
                "below": spec["below"],
                "lo": spec["lo"],
                "hi": spec["hi"],
            }
        )
    serials, own_limits = _drive_ids()
    drives_saved = _dict(cfg.get("drives"))
    drives = []
    for d in (stats.get("disks") or [])[:MAX_DRIVES]:
        dev = str(d.get("dev") or d.get("name") or "")
        if not dev:
            continue
        ident = serials.get(dev) or dev
        own = drives_saved.get(ident) or drives_saved.get(dev)
        k_warn, k_crit = _drive_kiboto(dev, d.get("is_nvme"), own_limits)
        warn, crit = _levels(own if isinstance(own, dict) else {}, (k_warn, k_crit))
        drives.append(
            {
                "id": ident,
                "dev": dev,
                "name": str(d.get("name") or dev),
                "asleep": bool(d.get("standby")),
                "warn": warn,
                "crit": crit,
                "kiboto": {"warn": k_warn, "crit": k_crit},
            }
        )
    return {"readings": rows, "drives": drives, "minutes_default": MINUTES_DEFAULT, "minutes_max": MINUTES_MAX}


def _history_only(cfg: dict[str, Any], name: str) -> bool:
    rule = monitor_levels.rules(cfg).get("fan_slow" if name == "fan" else name)
    return isinstance(rule, dict) and bool(rule.get("history"))


def _checked_pair(name: str, warn: Any, crit: Any) -> tuple[float | None, float | None]:
    spec = SPEC[name]
    pair = []
    for v in (warn, crit):
        n = None if v is None else _num(v)
        if v is not None and (n is None or not spec["lo"] <= n <= spec["hi"]):
            raise LevelError(f"A level for {name} must be between {spec['lo']} and {spec['hi']} {spec['unit']}")
        pair.append(n)
    w, c = pair
    if w is not None and c is not None and (w < c if spec["below"] else w > c):
        raise LevelError(
            f"For {name} the warning level must be {'over' if spec['below'] else 'under'} the critical level"
        )
    return w, c


def _checked_reading(name: str, r: dict[str, Any]) -> dict[str, Any]:
    minutes = r.get("minutes", MINUTES_DEFAULT)
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= MINUTES_MAX:
        raise LevelError(f"Minutes must be between 1 and {MINUTES_MAX}")
    warn, crit = _checked_pair(name, r.get("warn"), r.get("crit"))
    if r.get("on") and name != "drive_temp" and warn is None and crit is None:
        raise LevelError(f"Give {name} a warning or critical level before turning it on")
    return {"on": bool(r.get("on")), "warn": warn, "crit": crit, "minutes": minutes}


def _with_drives(drives_now: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    out = dict(drives_now)
    for ident, d in changes.items():
        ident = str(ident)
        if not ident or len(ident) > 64 or not ident.isprintable():
            raise LevelError("A drive's name is not valid")
        if d is None:
            out.pop(ident, None)  # back to Kiboto's levels for it
            continue
        if not isinstance(d, dict):
            raise LevelError("A drive's levels are not valid")
        warn, crit = _checked_pair("drive_temp", d.get("warn"), d.get("crit"))
        out[ident] = {"warn": warn, "crit": crit}
    if len(out) > MAX_DRIVES:
        raise LevelError(f"Levels can be kept for {MAX_DRIVES} drives at most")
    return out


def save(body: dict[str, Any]) -> None:
    """Keeps an administrator's levels: {"readings": {name: {on, warn, crit, minutes}}, "drives":
    {id: {warn, crit}}, "reset": bool}. Reset forgets the levels: every reading off, Kiboto's levels.

    This is what Monitor › Alert levels sends, an older copy of that page and an API token too. None of them
    needs to know of the own alerts and the choices in the same file: those stay as they are. A reading
    whose alert is turned off is shown as off; sent back as off, it changes nothing about that, and turned on it
    is on again, there and in Notification settings › Alerts."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = _dict(read_json(path, {}))
        others = {k: v for k, v in cur.items() if k not in ("readings", "drives")}
        if body.get("reset"):
            atomic_write_json(path, others)
            return
        readings_now = dict(_dict(cur.get("readings")))
        rules = dict(monitor_levels.rules(cur))
        for name, r in (body.get("readings") or {}).items():
            if name not in SPEC or not isinstance(r, dict):
                raise LevelError(f"There is no reading called {str(name)[:40]}")
            new = _checked_reading(name, r)
            if monitor_levels.turned_off(cur, name):
                if new["on"]:
                    rules[name] = {k: v for k, v in rules[name].items() if k != "off"}
                else:
                    new["on"] = bool(monitor_levels.reading_of(cur, name).get("on"))
            readings_now[name] = new
        drives_now = _with_drives(_dict(cur.get("drives")), body.get("drives") or {})
        rules = {k: v for k, v in rules.items() if v}
        others = {k: v for k, v in others.items() if k != "rules"} | ({"rules": rules} if rules else {})
        atomic_write_json(path, {**others, "readings": readings_now, "drives": drives_now})


def set_levels(
    name: str,
    levels: dict[str, Any] | None = None,
    drives: dict[str, Any] | None = None,
    own: bool = False,
    on: bool | None = None,
) -> None:
    """One reading's change from Notification settings › Alerts. `own`: the reading leaves the built-in alert and
    goes by these levels from now on; `on`: its switch, for a reading that has no built-in alert."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = _dict(read_json(path, {}))
        r = dict(monitor_levels.reading_of(cur, name))
        kiboto = kiboto_levels()[name]
        if levels is not None or drives is not None:
            if own and not r.get("on"):  # from Kiboto's own levels, not from ones left here long ago
                r = {"on": True, "minutes": max(1, KIBOTO_MINUTES[name])}
            warn, crit = _levels(r, kiboto)
            r = {"warn": warn, "crit": crit, "minutes": _minutes(r), **r, **(levels or {})}
        if on is not None:
            r["on"] = on
        warn, crit = _levels(r, kiboto)
        checked = _checked_reading(name, {"on": bool(r.get("on")), "warn": warn, "crit": crit, "minutes": _minutes(r)})
        if levels is not None and "minutes" in levels:
            checked = _checked_reading(name, {**checked, "minutes": levels["minutes"]})
        new = {
            **_dict(cur),
            "readings": {**_dict(cur.get("readings")), name: {k: checked[k] for k in ("on", *r) if k in checked}},
        }
        if drives is not None:
            new["drives"] = _with_drives(_dict(cur.get("drives")), drives)
        atomic_write_json(path, new)


def forget_levels(name: str) -> None:
    """Use Kiboto's own: the reading's levels and minutes go (a drive's own too); a reading that has no built-in
    alert keeps its switch."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        cur = _dict(read_json(path, {}))
        readings_now = dict(_dict(cur.get("readings")))
        was = readings_now.pop(name, None)
        if name in ("cpu_load", "memory") and isinstance(was, dict) and was.get("on"):
            readings_now[name] = {"on": True}
        new = {**cur, "readings": readings_now}
        if name == "drive_temp":
            new["drives"] = {}
        atomic_write_json(path, new)


def reset_state() -> None:
    """For tests: forget what was told."""
    _track.clear()
    _last.update(at=0.0, kept={})
