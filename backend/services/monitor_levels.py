"""The Monitor's own alert levels as an administrator saved them (later-monitor).

Read by the Monitor's alert check (monitor_alerts) and by the built-in alerts, which leave a reading
to these levels while it is switched on, so one crossing is told once. Kept apart from
monitor_alerts so the built-in alerts can ask without importing it (no import cycle).

notifui-3: the same file holds the household's own alerts (`own`) and its choices for Kiboto's alerts
(`rules`, alert_choices.py), so Notification settings › Alerts and Monitor › Alert levels are one set of data.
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
    """What was saved: {"readings": {name: {on, warn, crit, minutes}}, "drives": {id: {warn, crit}},
    "own": [own alerts], "rules": {alert: {off, history, send}}}."""
    data = read_json_cached(settings_file(), {}, max_age=SETTINGS_RECHECK_SECS)
    return data if isinstance(data, dict) else {}


def reading_of(cfg: dict[str, Any], name: str) -> dict[str, Any]:
    readings = cfg.get("readings")
    found = readings.get(name) if isinstance(readings, dict) else None
    return found if isinstance(found, dict) else {}


def rules(cfg: dict[str, Any]) -> dict[str, Any]:
    found = cfg.get("rules")
    # a file changed by hand: only a real true turns an alert off or leaves it to History, not a word like "false"
    return {
        alert: {k: v for k, v in rule.items() if k not in ("off", "history") or v is True}
        for alert, rule in (found if isinstance(found, dict) else {}).items()
        if isinstance(rule, dict)
    }


def own(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    found = cfg.get("own")
    # a file changed by hand: one entry that is no alert must not stop all the others
    return (
        [o for o in found if isinstance(o, dict) and isinstance(o.get("reading"), str)]
        if isinstance(found, list)
        else []
    )


def turned_off(cfg: dict[str, Any], name: str) -> bool:
    """Whether the household turned Kiboto's alert about this reading off (its row has the reading's name)."""
    rule = rules(cfg).get(name)
    return isinstance(rule, dict) and bool(rule.get("off"))


def owns(name: str) -> bool:
    """True while the built-in alert has to leave this reading alone: an administrator's own levels are on, or
    the alert is turned off. Every reading is Kiboto's until someone changes that."""
    cfg = saved()
    return bool(reading_of(cfg, name).get("on")) or turned_off(cfg, name)
