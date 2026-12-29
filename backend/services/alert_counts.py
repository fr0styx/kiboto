"""How often an alert told somebody, and how often one would have (Notification settings › Alerts, notifui-3).

Both are counted from what Kiboto has kept, never guessed. `told` reads the event log: the same entries, counted
the same way as the "42 times" on a card. `would_tell` runs the alert's own rule over the stored readings. Those
are kept every five minutes, so there is no number for a shorter time, for a reading that is not kept (a pool)
or that the stored value does not decide (a fan told to stand still), or for a NAS that has not run that long.
"""

from __future__ import annotations

import time
from typing import Any

DAY = 86400
KEPT_EVERY_S = 300  # stats_collector stores the readings this often (db.log_metrics)
GAP_S = 2 * KEPT_EVERY_S + 60  # further apart than this, two readings say nothing about the time between
MISSING_S = 3600  # the readings may begin this much later than the time asked about


def told(now: float | None = None) -> dict[str, dict[str, int]]:
    """{"alerts": {alert id: times}, "own": {own alert id: times}} in the last 24 hours."""
    from backend import event_store
    from backend.services import alert_choices

    now = time.time() if now is None else now
    out: dict[str, dict[str, int]] = {"alerts": {}, "own": {}}
    for e in event_store.since(now - DAY):
        details = e.get("details")
        if not isinstance(details, dict) or not alert_choices.is_told(details):
            continue
        n = max(1, int(e.get("count") or 1))
        if e.get("kind") == "own":
            own = str((details.get("params") or {}).get("own") or "")
            out["own"][own] = out["own"].get(own, 0) + n
        elif (alert := alert_choices.alert_of({"kind": e.get("kind"), **details})) is not None:
            out["alerts"][alert.id] = out["alerts"].get(alert.id, 0) + n
    return out


def _series(rows: list[tuple[int, Any]], reading: str, target: str) -> dict[str, list[tuple[int, float]]]:
    """The stored readings by what they are of: {"": [(ts, value)]}, or one list for each drive."""
    out: dict[str, list[tuple[int, float]]] = {}
    for ts, value in rows:
        if reading != "drive_temp":
            if isinstance(value, (int, float)) and (value > 0 or reading != "cpu_temp"):
                out.setdefault("", []).append((ts, float(value)))
            continue
        for d in value:
            if not isinstance(d, dict) or d.get("standby") or not isinstance(d.get("temp"), (int, float)):
                continue
            name = str(d.get("name") or "")
            if name and (not target or name == target):
                out.setdefault(name, []).append((ts, float(d["temp"])))
    return out


def would_tell(
    reading: str,
    warn: float | None,
    crit: float | None,
    minutes: int,
    days: int = 1,
    below: bool | None = None,
    target: str = "",
    now: float | None = None,
) -> int | None:
    """How often these levels would have told somebody in the last `days`, or None where that cannot be known.
    `target` is a drive's name; without one, each drive counts for itself."""
    from backend import db
    from backend.services import monitor_alerts, notifications

    column = {"cpu_temp": "cpu_temp", "cpu_load": "cpu_util", "memory": "mem_pct", "drive_temp": "disks_json"}.get(
        reading
    )
    if not column or minutes * 60 < KEPT_EVERY_S or (warn is None and crit is None):
        return None
    now = time.time() if now is None else now
    start = now - days * DAY
    rows = db.stored_readings(column, int(start))
    if not rows or rows[0][0] > start + MISSING_S:
        return None
    below = bool(monitor_alerts.SPEC[reading]["below"]) if below is None else below
    wait = notifications.load_notification_config().get("cooldown_seconds") or 0
    times = 0
    for series in _series(rows, reading, target).values():
        track: dict[str, dict[str, Any]] = {}
        sent: dict[str, float] = {}
        last = 0
        for ts, value in series:
            if ts - last > GAP_S and "r" in track:
                track["r"].update(seen=None)  # nothing is known about the time between
            last = ts
            level = monitor_alerts.level_of(value, warn, crit, below)
            # as the check does it: what comes within the wait between two alerts is told once that is over
            free = {k for k in ("warn", "crit", "ok") if ts - sent.get(k, -wait) >= wait}
            what = monitor_alerts.step("r", level, ts, minutes * 60, track, free.__contains__)
            if what:
                sent[what] = ts
                times += what != "ok"
    return times


def drive_name(target: str) -> str:
    """The name a drive's readings are stored under, for its lasting id ("" when it is not here now)."""
    from backend.services import monitor_alerts

    return next((d["name"] for d in monitor_alerts.page()["drives"] if d["id"] == target), "")
