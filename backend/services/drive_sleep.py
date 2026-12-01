"""The "let hard drives sleep" setting (owner decision 23 Nov 2026: build it, off by default).

Kept in drive_sleep.json; the timer itself lives in each drive (hardware/drive_sleep.py) and is set
when the setting changes and each time Kiboto starts. Only where Kiboto is the machine's system:
elsewhere the host has its own spin-down setting and Kiboto leaves it to that."""

from __future__ import annotations

import os
from typing import Any

from backend import runtime
from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.hardware import drive_sleep

STATE_FILE = os.path.join(DATA_DIR, "drive_sleep.json")


def state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    data = data if isinstance(data, dict) else {}
    minutes = data.get("minutes", 0)
    return {
        "minutes": minutes if minutes in drive_sleep.CHOICES else 0,
        "last": data.get("last") or [],
        "seen": data.get("seen") or [],
    }


def public_state() -> dict[str, Any]:
    st = state()
    here = runtime.managed_host()
    return {"minutes": st["minutes"], "last": st["last"], "choices": list(drive_sleep.CHOICES), "applies": here}


@json_locked(lambda *a, **k: STATE_FILE)
def save(minutes: int) -> dict[str, Any]:
    from backend.errors import SaidError

    if not runtime.managed_host():
        raise SaidError("On this machine its own system decides when drives sleep.", "drive_sleep_not_here")
    if minutes not in drive_sleep.CHOICES:
        raise SaidError("Choose one of the times in the list.", "drive_sleep_choice")
    last = drive_sleep.apply(minutes)
    atomic_write_json(STATE_FILE, {"minutes": minutes, "last": last, "seen": state()["seen"]})
    return public_state()


@json_locked(lambda *a, **k: STATE_FILE)
def at_start() -> list[dict[str, Any]]:
    """Sets the timers again after a restart (a drive forgets its timer when it loses power).
    Nothing while the setting is off: a drive's own timer, if it had one, is left as it was."""
    st = state()
    if not runtime.managed_host() or not st["minutes"]:
        return []
    last = drive_sleep.apply(st["minutes"])
    atomic_write_json(STATE_FILE, {"minutes": st["minutes"], "last": last, "seen": st["seen"]})
    return last


def cover_new(drives: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """A drive that was not there when the timers were set (a replacement, a drive added to a pool,
    one plugged in) gets the timer too (B15): the timers were set only when the setting changed
    and at start. Drives are told apart by serial number, so a replacement that takes the old one's
    name counts as new. Then every awake drive's timer is set again (as at start); that happens only
    when such a drive turns up."""
    st = state()
    if not runtime.managed_host() or not st["minutes"]:
        return []
    have = drive_sleep.spinning_drive_ids() if drives is None else drives
    seen = set(st.get("seen") or [str(r.get("drive") or "") for r in st["last"]])
    if not set(have.values()) - seen:
        return []
    last = at_start()
    _remember_seen(set(have.values()) | seen)
    return last


@json_locked(lambda *a, **k: STATE_FILE)
def _remember_seen(ids: set[str]) -> None:
    data = read_json(STATE_FILE, {})
    data = data if isinstance(data, dict) else {}
    data["seen"] = sorted(ids)
    atomic_write_json(STATE_FILE, data)
