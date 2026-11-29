"""Systemd timers & scheduled host maintenance inspector.

Reads `systemctl list-timers --all --output=json` (through the host door on Kiboto OS, ADR 0006)
so administrators can see when scheduled maintenance tasks (fstrim, e2scrub, zfs-scrub, apt-daily,
logrotate, Kiboto timers) last ran and will next run. Read-only, on-demand; never wakes disks.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from backend import door, machine_key

Run = Callable[[list[str]], tuple[int, str, str]]

_STORAGE_HINTS = ("zfs", "btrfs", "scrub", "fstrim", "smart", "mdadm", "e2scrub")
_UPDATE_HINTS = ("apt", "unattended", "dpkg", "fwupd")
_KIBOTO_HINTS = ("kiboto",)


def _usec_to_iso(value: Any) -> tuple[int | None, str]:
    """Converts a systemd microsecond timestamp (or null/0) to (epoch_sec, iso_utc)."""
    if not isinstance(value, int | float) or value <= 0:
        return None, ""
    sec = int(value // 1_000_000)
    if sec <= 0:
        return None, ""
    return sec, datetime.fromtimestamp(sec, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _categorize(unit: str, activates: str) -> str:
    low = f"{unit} {activates}".lower()
    if any(tok in low for tok in _KIBOTO_HINTS):
        return "kiboto"
    if any(tok in low for tok in _STORAGE_HINTS):
        return "storage"
    if any(tok in low for tok in _UPDATE_HINTS):
        return "updates"
    return "system"


def parse_timers_json(raw: str) -> list[dict[str, Any]]:
    """Parses `systemctl list-timers --all --output=json` output into normalized timer rows."""
    text = (raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    rows: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        unit = str(entry.get("unit") or "").strip()
        if not unit:
            continue
        activates = str(entry.get("activates") or "").strip()
        next_epoch, next_iso = _usec_to_iso(entry.get("next"))
        last_epoch, last_iso = _usec_to_iso(entry.get("last"))
        rows.append(
            {
                "unit": unit,
                "activates": activates,
                "category": _categorize(unit, activates),
                "scheduled": next_epoch is not None,
                "next_epoch": next_epoch,
                "next_iso": next_iso,
                "last_epoch": last_epoch,
                "last_iso": last_iso,
            }
        )

    rows.sort(key=lambda r: (0 if r["scheduled"] else 1, r["next_epoch"] or 0, r["unit"]))
    return rows


def list_timers_here(do: Run | None = None) -> dict[str, Any]:
    """Reads all systemd timers on the local host (returns available=False without systemd)."""
    if do is None and shutil.which("systemctl") is None:
        return {"available": False, "total_count": 0, "scheduled_count": 0, "timers": []}

    runner = do or machine_key.run
    code, out, _ = runner(["systemctl", "list-timers", "--all", "--output=json", "--no-pager"])
    if code != 0:
        return {"available": False, "total_count": 0, "scheduled_count": 0, "timers": []}

    timers = parse_timers_json(out)
    scheduled = sum(1 for item in timers if item["scheduled"])
    return {
        "available": True,
        "total_count": len(timers),
        "scheduled_count": scheduled,
        "timers": timers,
    }


def list_timers() -> dict[str, Any]:
    return door.via("machine.timers", list_timers_here)
