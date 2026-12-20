"""The daily update check's own record (Settings decision 5): whether it runs, when it last ran,
what it found, which version was already announced, so each new version is announced once, and
the release channel the household chose in Settings (kept here so the daily check, the health
signal and every browser follow the same one). The check itself lives with the update routes
(backend/api/update_watch.py)."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "update_watch.json")
EVERY_SECS = 86400
CHANNELS = ("stable", "beta", "edge")


def candidate(data: Any, channel: str) -> dict[str, Any] | None:
    """Use a published release for this channel. Bare Git tags can precede the release checks."""
    rows = data if channel == "beta" else [data]
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict) or row.get("draft") or (channel == "stable" and row.get("prerelease")):
            continue
        if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", str(row.get("tag_name"))):
            return row
    return None


def delay_hours() -> int:
    hours = os.environ.get("KIBOTO_STABLE_DELAY_HOURS", "0").strip()
    return int(hours) if re.fullmatch("[0-9]{1,3}", hours) and 1 <= int(hours) <= 168 else 0


def offer(result: dict[str, Any], now: float) -> dict[str, Any]:
    """Apply the machine's optional Stable delay to a copy, leaving the cached release intact."""
    if result.get("channel") == "edge":
        return result
    if result.get("error"):
        # A different registry digest alone cannot qualify a release for Stable or Beta.
        return {**result, "update_available": False}
    if result.get("channel") != "stable" or not result.get("update_available"):
        return result
    # Only the release editor's first heading opts out. Notes never trigger installation.
    notes = str(result.get("release_notes") or "").lstrip()
    if re.match(r"### Urgent security update\b", notes, re.IGNORECASE):
        return result
    hours = delay_hours()
    if not hours:
        return result
    try:
        published = datetime.fromisoformat(str(result.get("published_at")))
        if published.tzinfo is None:
            raise ValueError("missing time zone")
        ready = published.timestamp() + int(hours) * 3600
    except (ValueError, OverflowError, OSError):
        return {**result, "update_available": False, "error": "release_unavailable"}
    if now < ready:
        return {**result, "update_available": False, "update_basis": "staged", "rollout_at": ready}
    return result


def _defaults() -> dict[str, Any]:
    return {"daily": True, "last_check": 0.0, "available": False, "latest": "", "announced": "", "channel": ""}


def state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return {**_defaults(), **(data if isinstance(data, dict) else {})}


def set_daily(on: bool) -> dict[str, Any]:
    st = state()
    st["daily"] = bool(on)
    atomic_write_json(STATE_FILE, st)
    return st


def channel() -> str:
    """The channel chosen in Settings; until someone chooses, the UPDATE_CHANNEL setting (stable)."""
    said = str(state().get("channel") or "").lower()
    if said in CHANNELS:
        return said
    from backend import config

    env = str(getattr(config.SETTINGS, "update_channel", "") or "").lower()
    return env if env in CHANNELS else "stable"


def set_channel(name: str) -> dict[str, Any]:
    """Keeps the chosen channel; a change forgets what the old channel offered and makes the next
    hourly look check again."""
    name = str(name or "").lower()
    if name not in CHANNELS:
        raise ValueError(f"unknown channel: {name}")
    st = state()
    if name != channel():
        st.update(last_check=0.0, available=False, latest="", rollout_at=0.0)
    st["channel"] = name
    atomic_write_json(STATE_FILE, st)
    return st


def due(now: float) -> bool:
    st = state()
    offer_at = st.get("rollout_at")
    ready = isinstance(offer_at, (float, int)) and 0 < offer_at <= now
    return bool(st["daily"]) and (ready or now - float(st["last_check"] or 0) >= EVERY_SECS)


def record(result: dict[str, Any], now: float) -> str:
    """Keeps what a check found; returns the version to announce now, or "" when it was announced
    already, there is none, or the check failed."""
    st = state()
    # Re-check the live channel after the delay. A withdrawn or superseded offer never fires from disk.
    st["last_check"] = now
    st["rollout_at"] = result.get("rollout_at", 0.0)
    if result.get("error"):
        if result["error"] == "release_unavailable":
            st.update(available=False, latest="")
        atomic_write_json(STATE_FILE, st)
        return ""
    available = bool(result.get("update_available"))
    latest = str(result.get("latest_version") or result.get("latest_tag") or "")
    st["available"] = available
    st["latest"] = latest if available else ""
    announce = latest if available and latest and latest != st["announced"] else ""
    if announce:
        st["announced"] = announce
    atomic_write_json(STATE_FILE, st)
    return announce
