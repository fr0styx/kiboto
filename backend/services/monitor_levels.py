"""The Monitor's own alert levels as an administrator saved them (later-monitor).

Read by the Monitor's alert check (monitor_alerts) and by the built-in alerts, which leave a reading
to these levels while it is switched on, so one crossing is told once. Kept apart from
monitor_alerts so the built-in alerts can ask without importing it (no import cycle).
"""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.fsutil import SETTINGS_RECHECK_SECS, read_json_cached

# the readings, in the order the Monitor lists them
READINGS = ("cpu_temp", "drive_temp", "cpu_load", "memory", "pool_full", "fan")


def settings_file() -> str:
    return os.path.join(config.DATA_DIR, "monitor_alerts.json")


def saved() -> dict[str, Any]:
    """What was saved: {"readings": {name: {on, warn, crit, minutes}}, "drives": {id: {warn, crit}}}."""
    data = read_json_cached(settings_file(), {}, max_age=SETTINGS_RECHECK_SECS)
    return data if isinstance(data, dict) else {}


def reading_of(cfg: dict[str, Any], name: str) -> dict[str, Any]:
    readings = cfg.get("readings")
    found = readings.get(name) if isinstance(readings, dict) else None
    return found if isinstance(found, dict) else {}


def owns(name: str) -> bool:
    """True while an administrator's own levels for this reading are on: the built-in alert for the
    same reading then leaves it to them. Every reading is off until someone turns it on."""
    return bool(reading_of(saved(), name).get("on"))
