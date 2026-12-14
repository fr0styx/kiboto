"""App Center's household choices that other parts of Kiboto follow (App Center → Settings, appcv-b).

Kept apart from app_center_settings (which reads the update policies, the catalog and the registry
sign-ins) so that the modules following these choices (the way back, the image cleanup, the app
alerts, Ask to install) can read them without importing their own callers. Each choice not saved
keeps what Kiboto did before:

- keep_days: the days an updated app's old version stays so it can go back (1, 7 or 30; 7).
- tidy_on_remove: "Remove app" also deletes the app's downloaded image, ticked to begin with (off).
- image_cleanup: images no app uses are deleted on a schedule ("off", "daily", "weekly" on Sunday;
  off), at CLEANUP_HOUR, and only while the drive Docker keeps them on is awake.
- others_may_ask: adults who may not install apps may ask for one (on).
- alerts: which news about apps reaches the household ("crash", "updates", "password", "guard",
  "git"; all on).
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json

PREFS_FILE = os.path.join(DATA_DIR, "app_center_prefs.json")
KEEP_DAYS = (1, 7, 30)
DEFAULT_KEEP_DAYS = 7
CLEANUPS = ("off", "daily", "weekly")
CLEANUP_HOUR = 4
ALERTS = ("crash", "updates", "password", "guard", "git")
DEFAULTS: dict[str, Any] = {
    "keep_days": DEFAULT_KEEP_DAYS,
    "tidy_on_remove": False,
    "image_cleanup": "off",
    "others_may_ask": True,
}


def _path() -> str:
    return PREFS_FILE  # read at call time: tests point it elsewhere


def read() -> dict[str, Any]:
    """Every choice, each one saved or its default; a damaged value counts as not saved."""
    data = read_json(_path(), {})
    data = data if isinstance(data, dict) else {}
    keep = data.get("keep_days")
    cleanup = data.get("image_cleanup")
    raw = data.get("alerts")
    alerts: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return {
        "keep_days": keep if keep in KEEP_DAYS and not isinstance(keep, bool) else DEFAULT_KEEP_DAYS,
        "tidy_on_remove": data.get("tidy_on_remove") is True,
        "image_cleanup": cleanup if cleanup in CLEANUPS else "off",
        "others_may_ask": data.get("others_may_ask") is not False,
        "alerts": {k: alerts.get(k) is not False for k in ALERTS},
    }


def checked(fields: dict[str, Any]) -> dict[str, Any]:
    """The fields sent, each checked; raises ValueError for one that can't be saved."""
    out: dict[str, Any] = {}
    if "keep_days" in fields:
        if fields["keep_days"] not in KEEP_DAYS or isinstance(fields["keep_days"], bool):
            raise ValueError("The old version is kept 1, 7 or 30 days.")
        out["keep_days"] = int(fields["keep_days"])
    for key in ("tidy_on_remove", "others_may_ask"):
        if key in fields:
            if not isinstance(fields[key], bool):
                raise ValueError(f"{key} is on or off.")
            out[key] = fields[key]
    if "image_cleanup" in fields:
        if fields["image_cleanup"] not in CLEANUPS:
            raise ValueError("The cleanup of unused images is off, daily or weekly.")
        out["image_cleanup"] = fields["image_cleanup"]
    alerts = fields.get("alerts")
    if alerts is not None:
        if not isinstance(alerts, dict) or any(k not in ALERTS or not isinstance(v, bool) for k, v in alerts.items()):
            raise ValueError(f"The alerts are {', '.join(ALERTS)}, each on or off.")
        out["alerts"] = dict(alerts)
    return out


@json_locked(lambda *a, **k: _path())
def save(fields: dict[str, Any]) -> dict[str, Any]:
    """Saves the fields sent (a field not sent stays as it is); returns every choice."""
    new = checked(fields)
    data = read_json(_path(), {})
    data = data if isinstance(data, dict) else {}
    if "alerts" in new:
        was = data.get("alerts")
        old: dict[str, Any] = was if isinstance(was, dict) else {}
        new["alerts"] = {**old, **new["alerts"]}
    data.update(new)
    atomic_write_json(_path(), data)
    return read()


def keep_days() -> int:
    return int(read()["keep_days"])


def others_may_ask() -> bool:
    return bool(read()["others_may_ask"])


def alert_on(kind: str) -> bool:
    """Whether the household hears this kind of news about apps (an unknown kind always does)."""
    return bool(read()["alerts"].get(kind, True))


def cleanup_due(now: float, last: float) -> bool:
    """Whether the scheduled cleanup of unused images is due: in CLEANUP_HOUR (local time), every
    day or on Sundays, and not again within the same day."""
    every = read()["image_cleanup"]
    if every == "off" or now - last < 20 * 3600:
        return False
    t = time.localtime(now)
    return t.tm_hour == CLEANUP_HOUR and (every == "daily" or t.tm_wday == 6)
