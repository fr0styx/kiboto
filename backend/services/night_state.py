"""What a restart at night (Kiboto OS) keeps on disk, and which night is meant.

One small file in the data folder, so a plan outlives a restart or an update of Kiboto. It is changed
field by field under its lock: the look at night runs for minutes, and a person may call the night off
meanwhile. Imports none of the parts that act, so security_updates can ask it as well.

Times are the machine's own: 03:00 is worked out again at every look, never kept as a moment, so a
changed zone or clock moves it.
"""

from __future__ import annotations

import datetime as dt
import os
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

START = 3  # o'clock: from here on, once the machine is free
END = 5  # and not after this
EMPTY: dict[str, Any] = {
    "auto": False,  # "Restart when an update needs it"
    "plan": None,  # {"night", "by": "person" | "kiboto", "boot", "needs"}, and during the night why it waits
    "skip": "",  # the night a person called off
    "stopped": None,  # the machines shut down for it, written before the first one is asked
    "late": None,  # machines that were asked and did not stop in time
    "acting": None,  # the restart was asked for
    "last": None,  # how the last night ended: {"night", "at", "result": "restarted" | "not", "why"}
}


def path() -> str:
    return os.path.join(config.DATA_DIR, "night_restart.json")


def state() -> dict[str, Any]:
    raw = read_json(path(), {})
    raw = raw if isinstance(raw, dict) else {}
    out = {key: raw.get(key, value) for key, value in EMPTY.items()}
    for key in ("plan", "stopped", "late", "acting", "last"):
        if not isinstance(out[key], dict):
            out[key] = None
    out["auto"], out["skip"] = out["auto"] is True, str(out["skip"] or "")
    return out


def change(**fields: Any) -> dict[str, Any]:
    """Writes these fields into the state as it is now, and returns it."""
    with locked_json(path()):
        new = {**state(), **fields}
        atomic_write_json(path(), new)
    return new


def change_plan(night: str, **fields: Any) -> bool:
    """Notes something on the plan for this night. False when it was called off meanwhile."""
    with locked_json(path()):
        now = state()
        if not now["plan"] or now["plan"].get("night") != night:
            return False
        now["plan"] = {**now["plan"], **fields}
        atomic_write_json(path(), now)
    return True


def drop_late(kind: str, key: str, who: str) -> bool:
    """Takes one machine (by its "id" or "name") off those that did not stop in time. False when it is
    not among them, which costs one read: most nights there is no such note."""
    if not state()["late"]:
        return False
    with locked_json(path()):
        now = state()
        late = now["late"] or {}
        left = [m for m in late.get(kind) or [] if m.get(key) != who]
        if len(left) == len(late.get(kind) or []):
            return False
        now["late"] = {**late, kind: left}
        atomic_write_json(path(), now)
    return True


def starts(night: str) -> dt.datetime:
    return dt.datetime.combine(dt.date.fromisoformat(night), dt.time(START))


def ends(night: str) -> dt.datetime:
    return dt.datetime.combine(dt.date.fromisoformat(night), dt.time(END))


def next_night(now: dt.datetime) -> str:
    """The date of the next 03:00. After midnight that is the same night."""
    return (now.date() + dt.timedelta(days=0 if now.hour < START else 1)).isoformat()


def says_it_itself() -> bool:
    """Kiboto planned the restart itself and told so: no second note that a restart is needed."""
    plan = state()["plan"]
    return bool(plan and plan.get("by") == "kiboto")
