"""The daily update check's own record (Settings decision 5): whether it runs, when it last ran,
what it found, which version was already announced, so each new version is announced once, and
the release channel the household chose in Settings (kept here so the daily check, the health
signal and every browser follow the same one). The check itself lives with the update routes
(backend/api/update_watch.py)."""

from __future__ import annotations

import contextlib
import os
import re
from datetime import datetime
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "update_watch.json")
EVERY_SECS = 86400
# stable: promoted releases; preview: once a day, main's newest commit that passed every check, the
# Kiboto OS install tests included (.github/workflows/os-nightly.yml); edge: every commit on main
CHANNELS = ("stable", "preview", "edge")
# Beta (a release before its install checks finished) became Preview on 22 Dec 2026: a stored or
# asked-for "beta" is read as Preview and kept under that name
OLD_NAMES = {"beta": "preview"}


def normal(name: Any) -> str:
    """The channel a name stands for (an old name read as its new one); "" for anything else."""
    said = str(name or "").strip().lower()
    said = OLD_NAMES.get(said, said)
    return said if said in CHANNELS else ""


def main_builds_refused() -> bool:
    """A machine that installs only releases (Kiboto OS): Preview, a build of main, is not for it."""
    from backend.services.image_signature import releases_only

    return releases_only()


def candidate(data: Any) -> dict[str, Any] | None:
    """Use a published release for Stable. Bare Git tags and pre-releases can precede the release checks."""
    row = data
    if not isinstance(row, dict) or row.get("draft") or row.get("prerelease"):
        return None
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
        # A different registry digest alone cannot qualify a release for Stable, nor a build for Preview.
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
    return {
        "daily": True,
        "last_check": 0.0,
        "available": False,
        "latest": "",
        "announced": "",
        "channel": "",
        "held_noted": "",
    }


def state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return {**_defaults(), **(data if isinstance(data, dict) else {})}


def set_daily(on: bool) -> dict[str, Any]:
    st = state()
    st["daily"] = bool(on)
    atomic_write_json(STATE_FILE, st)
    return st


def channel() -> str:
    """The channel chosen in Settings; until someone chooses, the UPDATE_CHANNEL setting (stable).
    A machine that installs only releases follows Stable where Preview was chosen (Beta, before)."""
    st = state()
    stored = str(st.get("channel") or "").strip().lower()
    said = normal(stored)
    if said and said != stored:  # Beta, kept from before Preview: kept as Preview from now on
        st["channel"] = said
        # read as Preview all the same when it cannot be written; written at the next change
        with contextlib.suppress(OSError):
            atomic_write_json(STATE_FILE, st)
    if not said:
        from backend import config

        said = normal(getattr(config.SETTINGS, "update_channel", "")) or "stable"
    return "stable" if said == "preview" and main_builds_refused() else said


def set_channel(name: str) -> dict[str, Any]:
    """Keeps the chosen channel; a change forgets what the old channel offered and makes the next
    hourly look check again."""
    asked = name
    name = normal(name)
    if not name:
        raise ValueError(f"unknown channel: {asked}")
    if name == "preview" and main_builds_refused():
        raise ValueError("This machine installs only released versions of Kiboto: Preview is not offered here.")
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


def mark_held(version: str) -> bool:
    """Whether a version held back by running light machines is new to say (it is marked said)."""
    st = state()
    if not version or st.get("held_noted") == version:
        return False
    st["held_noted"] = version
    atomic_write_json(STATE_FILE, st)
    return True
