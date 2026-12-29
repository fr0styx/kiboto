"""Monitor alert levels (later-monitor): an administrator's own warning and critical levels per reading.

Every reading starts switched off with Kiboto's own levels (the ones the built-in alerts and the
Monitor's verdict use today), so nothing changes until an administrator turns one on. A reading
that stays past a level for its minutes (5 unless set) sends one notification through the usual
path, and one more once it has been back within its levels for as long. While a reading is on, the
built-in alert for the same reading (CPU temperature, drive temperature, a full pool) leaves it to
these levels (monitor_levels.owns), so one crossing is told once.

The readings are the live stats the collector already has, and the pools' fullness the pool
check's cached sizes: nothing here reads a drive or wakes one.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import monitor_levels

MINUTES_DEFAULT = 5
MINUTES_MAX = 120
CHECK_EVERY_S = 15.0
MAX_DRIVES = 64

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
MESSAGE = "It has been at {value} for {minutes} min; the level is {level}."
OK_MESSAGE = "It has been back within its levels for {minutes} min: now {value}."


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class LevelError(ValueError):
    """Levels that can't be kept; the message says why."""


# what each reading did: {"sent": level told, "seen": level now, "since": when it got there}
_track: dict[str, dict[str, Any]] = {}
_last = {"at": 0.0}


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


def _step(key: str, level: str, now: float, hold_s: float) -> str:
    """'warn', 'crit' or 'ok' when a reading has held a new level for hold_s, else ''. Each level is
    told once; going from critical down to warning is not told, back within the levels is."""
    t = _track.setdefault(key, {"sent": "", "seen": "", "since": now})
    if level != t["seen"]:
        t["seen"], t["since"] = level, now
    if level == t["sent"] or now - t["since"] < hold_s:
        return ""
    before, t["sent"] = t["sent"], level
    if not level:
        return "ok"
    return level if level == "crit" or not before else ""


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
    if not force and now - _last["at"] < CHECK_EVERY_S:
        return []
    _last["at"] = now
    cfg = monitor_levels.saved()
    on = {n for n in SPEC if monitor_levels.reading_of(cfg, n).get("on")}
    for key in [k for k in _track if k.split(":", 1)[0] not in on]:
        _track.pop(key)  # a reading switched off starts afresh when it is on again
    if not on:
        return []
    if send is None:
        from backend.services.notifications import send_notification as send
    kiboto = kiboto_levels()
    drives_saved = _dict(cfg.get("drives"))
    serials, own_limits = _drive_ids() if "drive_temp" in on else ({}, {})
    told = []
    for key, name, subject, value, dev in readings(stats, on, pools):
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
        what = _step(key, level_of(value, warn, crit, SPEC[name]["below"]), now, minutes * 60)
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
                "on": bool(r.get("on")),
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


def save(body: dict[str, Any]) -> None:
    """Keeps an administrator's levels: {"readings": {name: {on, warn, crit, minutes}}, "drives":
    {id: {warn, crit}}, "reset": bool}. Reset forgets them all: every reading off, Kiboto's levels."""
    path = monitor_levels.settings_file()
    with locked_json(path):
        if body.get("reset"):
            atomic_write_json(path, {})
            return
        cur = read_json(path, {}) or {}
        readings_now = dict(cur.get("readings") or {}) if isinstance(cur.get("readings"), dict) else {}
        drives_now = dict(cur.get("drives") or {}) if isinstance(cur.get("drives"), dict) else {}
        for name, r in (body.get("readings") or {}).items():
            if name not in SPEC or not isinstance(r, dict):
                raise LevelError(f"There is no reading called {str(name)[:40]}")
            minutes = r.get("minutes", MINUTES_DEFAULT)
            if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= MINUTES_MAX:
                raise LevelError(f"Minutes must be between 1 and {MINUTES_MAX}")
            warn, crit = _checked_pair(name, r.get("warn"), r.get("crit"))
            if r.get("on") and name != "drive_temp" and warn is None and crit is None:
                raise LevelError(f"Give {name} a warning or critical level before turning it on")
            readings_now[name] = {"on": bool(r.get("on")), "warn": warn, "crit": crit, "minutes": minutes}
        for ident, d in (body.get("drives") or {}).items():
            ident = str(ident)
            if not ident or len(ident) > 64 or not ident.isprintable():
                raise LevelError("A drive's name is not valid")
            if d is None:
                drives_now.pop(ident, None)  # back to Kiboto's levels for it
                continue
            if not isinstance(d, dict):
                raise LevelError("A drive's levels are not valid")
            warn, crit = _checked_pair("drive_temp", d.get("warn"), d.get("crit"))
            drives_now[ident] = {"warn": warn, "crit": crit}
        if len(drives_now) > MAX_DRIVES:
            raise LevelError(f"Levels can be kept for {MAX_DRIVES} drives at most")
        atomic_write_json(path, {"readings": readings_now, "drives": drives_now})


def reset_state() -> None:
    """For tests: forget what was told."""
    _track.clear()
    _last["at"] = 0.0
