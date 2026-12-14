"""The household's Activity choices (Activity → Settings → Household): how long each kind of entry
is kept, whether system events show in the household list when no kind is chosen, and whether the
household list asks the reader's own password first (off by default; backend/api/activity.py).

Keep times are chosen from short lists (owner's answer, 9 Dec): sign-ins and changes 90 days, a
year, two years or until deleted (0); file activity and system events 30, 90 or 180 days. Until a
choice is saved, sign-ins and changes follow KIBOTO_AUDIT_RETENTION_DAYS (a year by default) and
the rest 90 days, as before. Read at every use (the pruners run at most hourly), so nothing is held
in memory and a saved choice applies at once.
"""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

SIGNIN_CHOICES = (90, 365, 730, 0)  # 0: until deleted
FILE_CHOICES = (30, 90, 180)
DEFAULT_FILE_DAYS = 90


def _file() -> str:
    return os.path.join(config.DATA_DIR, "activity_options.json")


def _saved() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def signins_days() -> int:
    """Days the security log and the change record keep an entry; 0 keeps everything."""
    v = _saved().get("signins")
    if isinstance(v, int) and v in SIGNIN_CHOICES:
        return v
    return int(getattr(config, "AUDIT_RETENTION_DAYS", 365) or 0)


def files_days() -> int:
    """Days file activity and the event log keep an entry."""
    v = _saved().get("files")
    return v if isinstance(v, int) and v in FILE_CHOICES else DEFAULT_FILE_DAYS


def show_system() -> bool:
    """Whether system events (backups, updates, restarts) show in the household list under
    Everything; off by default, so the list stays about people (a System kind brings them)."""
    return bool(_saved().get("show_system", False))


def ask_password() -> bool:
    """Whether the household list asks each reader for their own password before it shows (a
    shared screen); off by default."""
    return bool(_saved().get("ask_password", False))


def state() -> dict[str, Any]:
    return {
        "retention": {"signins": signins_days(), "files": files_days(), "events": files_days()},
        "choices": {"signins": list(SIGNIN_CHOICES), "files": list(FILE_CHOICES)},
        "show_system": show_system(),
        "ask_password": ask_password(),
    }


def save(values: dict[str, Any]) -> dict[str, Any]:
    """Saves the keys given (signins, files, show_system, ask_password); a value outside the lists raises
    ValueError and nothing is written."""
    if "signins" in values and values["signins"] not in SIGNIN_CHOICES:
        raise ValueError("Sign-ins and changes are kept for 90 days, a year, two years or until deleted.")
    if "files" in values and values["files"] not in FILE_CHOICES:
        raise ValueError("File changes and system events are kept for 30, 90 or 180 days.")
    path = _file()
    with locked_json(path):
        cur = _saved()
        for k in ("signins", "files"):
            if k in values:
                cur[k] = int(values[k])
        for k in ("show_system", "ask_password"):
            if k in values:
                cur[k] = bool(values[k])
        atomic_write_json(path, cur, indent=1)
    return state()
