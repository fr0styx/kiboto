"""Drive alerts a family can trust (REL-7).

A drive's condition is alerted only when its Drive Health verdict changes (Healthy, Keep an eye
on it, Replace soon, Replace now), once per change, with a daily reminder while it says "Replace
now". The verdict is remembered per drive by its WWN or serial, not its kernel name, so a disk
that comes back as sdc after a reboot is not mistaken for another one. With Drive Health's
Careful setting (drive_strictness) a drive first seen with "Keep an eye on it" is alerted too, and
"Replace soon" is reminded daily like "Replace now".

Temperature is alerted once when a drive crosses its threshold and again only after it has
cooled a few degrees below it, instead of every half hour while it sits at the threshold.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

ORDER = {"ok": 0, "watch": 1, "soon": 2, "now": 3}
LEVEL = {"watch": "warning", "soon": "error", "now": "critical"}
REMIND_SECS = 24 * 3600
FIRST_ALERT = {"home": "soon", "careful": "watch"}  # the mildest verdict alerted on first sight
REMINDED = {"home": ("now",), "careful": ("soon", "now")}  # verdicts reminded daily
TEMP_REARM_C = 3
_lock = threading.Lock()
_hot: dict[str, str] = {}  # drive -> "warn" | "crit" while it is above its threshold


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "drive_alerts.json")


def _send(**kwargs: Any) -> None:
    from backend.services.notifications import send_notification

    threading.Thread(target=send_notification, kwargs=kwargs, daemon=True, name="DriveAlert").start()


def _verdict_params(dev: str, result: dict) -> dict:
    """The values of a verdict alert: the drive's label and summary as translatable references."""
    from backend import i18n

    label = str(result.get("label") or result.get("verdict") or "")
    summary = str(result.get("summary") or "")
    lk, sk = result.get("label_key"), result.get("summary_key")
    return {
        "dev": dev,
        "label": i18n.ref(f"dh.label.{lk}", label) if lk else label,
        "summary": i18n.ref(f"dh.f.{sk}.title", summary, result.get("summary_params") or {})
        if sk and summary
        else summary,
    }


def _lasting(ident: str | None) -> dict:
    """The drive by its lasting name (serial or WWN) among an alert's values, where it is known: "sdc" can be
    another drive after a restart or a swap, and a new drive's alerts are not the old one's (event_groups)."""
    name = str(ident or "").removeprefix("serial:")
    return {"serial": name} if name and not name.startswith("dev:") else {}


def _guide(dev: str, result: dict) -> dict:
    """A verdict that asks for a new drive carries the drive whose replacement guide its entry opens
    (the entry's button opens Drive Health on that drive with the guide over it)."""
    return {"guide": dev} if str(result.get("label_key") or "").endswith("_replace") else {}


def on_verdict(
    dev: str, result: dict, key: str | None = None, now: float | None = None, send: Callable[..., None] | None = None
) -> str:
    """Records a drive's verdict and alerts when it changed. `key` is the drive's lasting name
    (WWN or serial, from the hardware layer). Returns what was done:
    "alert", "reminder", "better", "first", or "" (nothing new)."""
    verdict = str(result.get("verdict") or "")
    if verdict not in ORDER:
        return ""
    now = now or time.time()
    send = send or _send
    key = key or f"dev:{dev}"
    strict = "careful" if result.get("strictness") == "careful" else "home"  # as the verdict was judged
    with _lock, locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        prev = state.get(key) or {}
        before = prev.get("verdict")
        action = ""
        if not before:
            action = "alert" if ORDER[verdict] >= ORDER[FIRST_ALERT[strict]] else "first"
        elif before != verdict:
            action = "alert" if ORDER[verdict] > ORDER[before] else "better"
        elif verdict in REMINDED[strict] and now - float(prev.get("notified") or 0) >= REMIND_SECS:
            action = "reminder"
        if not action:
            return ""
        entry = {"verdict": verdict, "dev": dev, "since": now if before != verdict else prev.get("since", now)}
        entry["notified"] = now if action in ("alert", "reminder") else prev.get("notified", 0)
        state[key] = entry
        atomic_write_json(_state_file(), state)
    from backend import i18n

    params = _verdict_params(dev, result)
    msg_id = "alert.drive_verdict.msg" if result.get("summary") else "alert.drive_verdict.msg_plain"
    title_en = i18n.text("alert.drive_verdict.title", "Drive {dev}: {label}", params)
    if action in ("alert", "reminder"):
        from backend.services.notifications import alert_language
        from backend.state import add_event

        message_en = i18n.text(msg_id, "{summary}. Open Drive Health for what to do.", params)
        # the activity log shows it in the reader's language (details), the push in the household's
        details = {
            "title_key": "alert.drive_verdict.title",
            "msg_key": msg_id,
            "params": {**params, **_lasting(key)},
            **_guide(dev, result),
        }
        # as serious as what is sent: a drive to replace now is worse than one to replace soon
        add_event(LEVEL.get(verdict, "warning"), title_en, message_en, details=details)
        lang = alert_language()
        send(
            title=i18n.text("alert.drive_verdict.title", "Drive {dev}: {label}", params, lang),
            message=i18n.text(msg_id, "{summary}. Open Drive Health for what to do.", params, lang),
            level=LEVEL.get(verdict, "warning"),
            event_type="smart",
            dedup_key=f"drive_verdict_{key}_{verdict}_{int(now // REMIND_SECS) if action == 'reminder' else 0}",
            record=False,  # the entry is written above, with its keys
            entry={"level": LEVEL.get(verdict, "warning"), "details": details},
        )
    elif action == "better":
        from backend.state import add_event

        msg_id = "alert.drive_better.summary" if result.get("summary") else "alert.drive_better.msg"
        add_event(
            "info",
            title_en,
            i18n.text(msg_id, "{summary}" if result.get("summary") else "The drive looks better than before.", params),
            details={"title_key": "alert.drive_verdict.title", "msg_key": msg_id, "params": params},
        )
    return action


def check_temperatures(
    drives: list[dict],
    hdd_warn: int,
    send: Callable[..., None],
    limits: dict[str, int] | None = None,
    serials: dict[str, str] | None = None,
) -> list[str]:
    """Alerts each drive once when it crosses its warning or critical temperature; re-arms after it
    has cooled TEMP_REARM_C below the warning level. Returns the drives alerted now. `hdd_warn` is
    the hard-drive warning level set under Notifications; `limits` are the owners' own warning
    levels by dev (Drive Health details), `serials` the serial numbers by dev. The levels are the ones the verdict and the fans use
    (drive_health.limits_for): critical is HDD_CRITICAL_TEMP / NVME_CRITICAL_TEMP, or 10 °C above
    an owner's level, and never above the drive's rated maximum. It was 60 °C here before, while
    the fans and the verdict said "too hot" at 55."""
    from backend import drive_health

    if hdd_warn is not None:
        drive_health.set_hdd_warn(hdd_warn)
    alerted = []
    for d in drives or []:
        dev = d.get("dev") or d.get("name")
        temp = d.get("temp")
        if not dev or temp is None or d.get("standby"):
            continue
        nvme = bool(d.get("is_nvme"))
        kind = drive_health.kind_of(str(dev), nvme)
        warn, crit = drive_health.limits_for(kind, (limits or {}).get(dev), drive_health.rated_max(dev))
        level = "crit" if temp >= crit else "warn" if temp >= warn else ""
        prev = _hot.get(dev, "")
        if level and (not prev or (level == "crit" and prev == "warn")):
            _hot[dev] = level
            alerted.append(dev)
            send(
                title=f"Drive {dev} is {'too hot' if level == 'crit' else 'running hot'} ({temp}°C)",
                message=f"Drive {dev} reached {temp}°C. Check that the fans run and the vents are free.",
                # by its keys, not translated here: the entry is then a kind of its own about this drive
                text={
                    "title_key": f"alert.drive_temp.{level}.title",
                    "msg_key": "alert.drive_temp.msg",  # gitleaks:allow (a text key)
                    "params": {"dev": dev, "temp": temp, **_lasting((serials or {}).get(dev))},
                },
                level="critical" if level == "crit" else "warning",
                event_type="temp",
                dedup_key=f"drive_temp_{dev}_{level}",
            )
        elif not level and prev and temp <= warn - TEMP_REARM_C:
            _hot.pop(dev, None)
    return alerted


def forget_temperatures() -> None:
    """Which drives were told as hot: forgotten while Kiboto's own alert leaves the drives' heat to the household's
    levels or is turned off, so that it tells anew when it is on again."""
    _hot.clear()


WARRANTY_DAYS = 30
WARRANTY_EVERY_S = 3600
_warranty_check = {"at": 0.0}


def check_warranties(
    now: float | None = None, send: Callable[..., None] | None = None, drives: dict[str, str] | None = None
) -> list[str]:
    """Once per drive and warranty end: an alert when a drive in the box has WARRANTY_DAYS or
    fewer days of warranty left (from the owner's details). Hourly from the scheduler. `drives` is
    dev -> serial (discovery's, by default). Returns the serials alerted now."""
    import datetime as dt

    from backend import drive_notes, i18n

    now = time.time() if now is None else now
    if send is None and drives is None:
        if now - _warranty_check["at"] < WARRANTY_EVERY_S:
            return []
        _warranty_check["at"] = now
    if drives is None:
        from backend.hardware.disks import drive_serials_by_dev

        drives = drive_serials_by_dev()
    send = send or _send
    today = dt.date.fromtimestamp(now)
    due = []
    for dev, serial in sorted(drives.items()):
        w = drive_notes.warranty_for(serial, today=today)
        if w and 0 <= w["days_left"] <= WARRANTY_DAYS:
            due.append((dev, serial, w))
    if not due:
        return []
    alerted = []
    from backend.services.notifications import alert_language

    lang = alert_language()
    with _lock, locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        told = state.setdefault("_warranty", {})
        for dev, serial, w in due:
            if told.get(serial.upper()) == w["ends"]:
                continue
            told[serial.upper()] = w["ends"]
            p = {"dev": dev, "serial": serial, "days": w["days_left"], "date": w["ends"]}
            send(
                title=i18n.t(
                    "alert.drive_warranty.title",
                    "The warranty of drive {dev} ends in {days, plural, one {# day} other {# days}}",
                    p,
                    lang,
                ),
                message=i18n.t(
                    "alert.drive_warranty.msg",
                    "Drive {dev} ({serial}) is under warranty until {date}. If it shows any problem in Drive "
                    "Health, claim it before then.",
                    p,
                    lang,
                ),
                level="warning",
                event_type="smart",
                dedup_key=f"drive_warranty_{serial.upper()}_{w['ends']}",
            )
            alerted.append(serial)
        if alerted:
            atomic_write_json(_state_file(), state)
    return alerted


LIFE_LOW_PCT = 10  # "An SSD has less than 10 % life left"
LIFE_REARM_PCT = 2  # told again only after a reading at least this far above the line


def life_left(result: dict) -> int | None:
    """An SSD's life left in percent, from the wear its verdict's findings already carry (an NVMe
    drive's percentage used, a SATA SSD's life-left value); None when they say nothing of it (a
    hard drive, an SSD not worn far enough for a finding, or a reading without its wear)."""
    for f in result.get("findings") or []:
        ev = f.get("evidence") or {}
        if f.get("code") == "nvme_wear" and isinstance(ev.get("percentage_used"), int):
            return max(0, 100 - ev["percentage_used"])
        if f.get("code") == "ssd_wear" and isinstance(ev.get("life_left"), int):
            return max(0, ev["life_left"])
    return None


def on_wear(
    dev: str, result: dict, key: str | None = None, now: float | None = None, send: Callable[..., None] | None = None
) -> str:
    """Alerts once when an SSD's life left falls under LIFE_LOW_PCT, from the verdict just judged
    (no drive is read for it). Told again only after a reading back at the line plus LIFE_REARM_PCT
    (a new figure, not every check). Returns "alert", "rearmed" or ""."""
    left = life_left(result)
    if left is None:
        return ""
    now = time.time() if now is None else now
    key = key or f"dev:{dev}"
    with _lock, locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        told = state.setdefault("_life", {})
        if left < LIFE_LOW_PCT and key not in told:
            told[key] = {"left": left, "at": now}
            action = "alert"
        elif left >= LIFE_LOW_PCT + LIFE_REARM_PCT and key in told:
            told.pop(key)
            action = "rearmed"
        else:
            return ""
        atomic_write_json(_state_file(), state)
    if action == "alert":
        p = {"dev": dev, "left": left, **_lasting(key)}
        (send or _send)(
            title=f"Drive {dev} has {left} % of its life left",
            message="Open Drive Health for what to do.",
            level="warning",
            event_type="smart",
            dedup_key=f"drive_life_{key}",
            text=_keys("drive_life.title", "drive_verdict.msg_plain", p),
        )
    return action


def _keys(title: str, msg: str, params: dict) -> dict:
    """An alert's message keys (alert.<title>, alert.<msg>) with their values, for send_notification's `text`."""
    return {"title_key": f"alert.{title}", "msg_key": f"alert.{msg}", "params": params}


GONE_AFTER_S = 90  # a drive missing at two looks of the scheduler (a link reset is back by then)


def _ident(serial: str, dev: str) -> str:
    return f"serial:{serial.upper()}" if serial else f"dev:{dev}"


def _pool_telling(info: dict, pool_items: list[dict] | None) -> str:
    """The pool whose own alert already says this drive is out (pool_alerts' disk_disabled, or drive_out_of_use
    for one taken out of use on purpose), or ""."""
    serial = str(info.get("serial") or "").upper()
    dev = str(info.get("dev") or "")
    for i in pool_items or []:
        if i.get("kind") not in ("disk_disabled", "drive_out_of_use"):
            continue
        if (serial and serial == str(i.get("serial") or "").upper()) or (
            dev and dev == os.path.basename(str(i.get("device") or ""))
        ):
            return str(i.get("pool") or i.get("subject") or "")
    return ""


def _drive_list_changes(known: dict, drives: list[dict], now: float) -> tuple[list[str], list[str], bool]:
    """check_drive_list's bookkeeping: (gone now, new now, changed) against the drives `known`
    ({id: {dev, serial, gone_since, told}}), updated in place. A drive listed at a known drive's
    name without a serial (or a drive first seen without one) is that drive."""
    cur = {_ident(d["serial"], d["dev"]): d for d in drives}
    by_dev = {d["dev"]: d for d in drives}
    gone, new, changed = [], [], False
    for ident in list(known):
        info = known[ident]
        here = cur.get(ident)
        at = by_dev.get(str(info.get("dev") or ""))
        if here is None and at is not None and (not at["serial"] or ident.startswith("dev:")):
            here = at
        if here is None:
            if not info.get("gone_since"):
                info["gone_since"], changed = now, True
            elif not info.get("told") and now - float(info["gone_since"]) >= GONE_AFTER_S:
                info["told"], changed = True, True
                gone.append(ident)
            continue
        fresh = {"dev": here["dev"], "serial": here["serial"] or str(info.get("serial") or "")}
        key = _ident(fresh["serial"], fresh["dev"]) if ident.startswith("dev:") else ident
        if key != ident or info != fresh:
            known.pop(ident)
            known[key] = fresh
            changed = True
    devs = {str(i.get("dev")) for i in known.values()}
    for ident, d in cur.items():
        if ident in known or (not d["serial"] and d["dev"] in devs):
            continue
        known[ident] = {"dev": d["dev"], "serial": d["serial"]}
        new.append(ident)
        changed = True
    return gone, new, changed


def check_drive_list(
    now: float | None = None,
    send: Callable[..., None] | None = None,
    drives: list[dict] | None = None,
    pool_items: list[dict] | None = None,
) -> dict[str, list[str]]:
    """Once a minute from the scheduler: an alert when a drive is no longer listed (for
    GONE_AFTER_S) or a new one is, once each. `drives` is [{dev, serial}] (disks.drive_list by
    default: the list the health loop keeps; a sleeping drive is in it, so asleep is never
    missing). The first look only learns the drives. A drive whose pool already alerts that it
    is out says so instead of repeating the storage alert. Returns {"gone": ids, "new": ids}."""
    now = time.time() if now is None else now
    if drives is None:
        from backend.hardware.disks import drive_list

        drives = drive_list()
    if not drives:
        return {"gone": [], "new": []}  # a list that could not be read says nothing
    with _lock, locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        first = "_drives" not in state
        known = state.setdefault("_drives", {})
        gone, new, changed = _drive_list_changes(known, drives, now)
        if changed or first:
            atomic_write_json(_state_file(), state)
        told = {i: dict(known[i]) for i in gone}
        added = {i: str(known[i]["dev"]) for i in new}
    if first:
        return {"gone": [], "new": []}
    send = send or _send
    if gone and pool_items is None:
        try:
            from backend.services import pool_alerts

            pool_items = pool_alerts.current(max_age=0, now=now)
        except (OSError, RuntimeError, ValueError):
            logger.debug("drive_alerts: the pools could not be read for a missing drive", exc_info=True)
    for ident in gone:
        info = told[ident]
        p = {"dev": info["dev"], "pool": _pool_telling(info, pool_items), **_lasting(info.get("serial"))}
        msg = (
            ("drive_gone.pool", "It is no longer listed. Storage pool {pool} has its own alert about it.")
            if p["pool"]
            else ("drive_gone.msg", "It is no longer listed. Check its cable and power.")
        )
        send(
            title=f"Drive {info['dev']} is missing",
            message=msg[1].format(**p),
            level="warning",
            event_type="smart",
            dedup_key=f"drive_list_{ident}_gone_{int(float(info.get('gone_since') or now))}",
            text=_keys("drive_gone.title", msg[0], p),
        )
    for ident in new:
        p = {"dev": added[ident], **_lasting(ident)}
        send(
            title=f"A new drive appeared: {p['dev']}",
            message="Drive Health watches it from now on.",
            level="info",
            event_type="smart",
            dedup_key=f"drive_list_{ident}_new",
            text=_keys("drive_new.title", "drive_new.msg", p),
        )
    return {"gone": gone, "new": new}


def _dispatch_drive_verdict(dev_name: str, result: dict, *, key: str = "") -> Any:
    action = on_verdict(dev_name, result, key=key)
    try:
        on_wear(dev_name, result, key=key)
    except (OSError, ValueError, TypeError):
        logger.debug("drive_alerts: the wear alert of %s was not checked", dev_name, exc_info=True)
    return action


from backend.hardware import disks as _disks_for_verdict  # noqa: E402

_disks_for_verdict.register_verdict_alert_hook(_dispatch_drive_verdict)
