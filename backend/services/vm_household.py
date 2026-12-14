"""The household's settings for every virtual machine (the Virtual Machines Settings page).

One small file holds what used to have no home: how much memory the NAS keeps for itself, the
network a new machine gets, "don't start any machines" for maintenance, how long machines get to
shut down before the NAS turns them off, and what a new machine starts with (copy and paste, a
backup plan, automatic snapshots). Every default leaves things as they were before the page had
these settings: an automatic memory reserve, the private network, machines start as each is set,
120 seconds to shut down, and nothing added to a new machine.

Nothing here restarts the NAS or reads a pool: the file lives in Kiboto's data folder.
"""

from __future__ import annotations

import os
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, locked_json, read_json

PATH = os.path.join(DATA_DIR, "vm_household.json")
NETWORKS = ("private", "home")
MEMORY_MODES = ("auto", "fixed")
WAITS = (60, 120, 180, 300, 600)  # "Then turn off after": seconds a machine gets to shut down
MEMORY_GB = (1.0, 1024.0)
SNAPSHOTS = {"cadence": "daily", "keep": 3}  # what "Automatic snapshots" gives a new machine
DEFAULTS: dict[str, Any] = {
    "memory": "auto",
    "memory_gb": 0.0,
    "network": "private",
    "start_none": False,
    "shutdown_wait_s": 120,
    "clipboard": False,
    "backup_plan": "",
    "auto_snapshots": False,
}


class Refused(ValueError):
    """A value the page may not set; the message says why."""


def read() -> dict[str, Any]:
    """The settings, each one checked: a value that can't be used reads as its default."""
    raw = read_json(PATH, {})
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for key, value in raw.items():
        if key in DEFAULTS:
            try:
                out[key] = _checked(key, value)
            except Refused:
                continue
    return out


def _checked(key: str, value: Any) -> Any:
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise Refused(f"{key} is on or off.")
        return value
    if key == "memory":
        if value not in MEMORY_MODES:
            raise Refused("Memory is automatic or a fixed amount.")
        return value
    if key == "network":
        if value not in NETWORKS:
            raise Refused("New machines join the private network or the home network.")
        return value
    if key == "memory_gb":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Refused("The memory the NAS keeps is a number of GB.")
        if not MEMORY_GB[0] <= float(value) <= MEMORY_GB[1]:
            raise Refused(f"The memory the NAS keeps is from {MEMORY_GB[0]:g} to {MEMORY_GB[1]:g} GB.")
        return round(float(value), 1)
    if key == "shutdown_wait_s":
        if value not in WAITS or isinstance(value, bool):
            raise Refused("Machines get 60, 120, 180, 300 or 600 seconds to shut down.")
        return int(value)
    # backup_plan: a plan's id, or "" for none
    if not isinstance(value, str) or (value and (len(value) != 12 or not value.isalnum())):
        raise Refused("Pick a backup plan, or none.")
    return value


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Keeps the changes given (unknown names are refused), and returns every setting."""
    unknown = sorted(set(changes) - set(DEFAULTS))
    if unknown:
        raise Refused(f"Unknown setting: {', '.join(unknown)}.")
    clean = {k: _checked(k, v) for k, v in changes.items()}
    if clean.get("memory") == "fixed" and not (clean.get("memory_gb") or read()["memory_gb"]):
        raise Refused("Say how much memory the NAS keeps.")
    with locked_json(PATH):
        stored = read_json(PATH, {})
        stored = stored if isinstance(stored, dict) else {}
        stored.update(clean)
        atomic_write_json(PATH, stored)
    return read()


def kept_gb(total_gb: float) -> float | None:
    """The memory the NAS keeps when it is a fixed amount (never all of it: 1 GB always stays for
    the machines' own overhead), or None for the automatic reserve."""
    s = read()
    if s["memory"] != "fixed" or not s["memory_gb"]:
        return None
    return round(max(MEMORY_GB[0], min(float(s["memory_gb"]), max(MEMORY_GB[0], total_gb - 1.0))), 2)


def wants_home() -> bool:
    """New machines join the home network unless the person chooses another."""
    return read()["network"] == "home"


def start_none() -> bool:
    """ "Don't start any machines": for maintenance, no machine starts with the NAS."""
    return bool(read()["start_none"])


def shutdown_wait() -> int:
    return int(read()["shutdown_wait_s"])
