"""Where a whole-box restore stands (ADR 0008): the small `box_restore.json` in the data folder.

Kept apart from box_restore_apps so the apps' start-up (apps_back) can ask whether a restore holds the
apps without importing the restore itself, which imports apps_back back.
"""

import os
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

FLAG_FILE = os.path.join(DATA_DIR, "box_restore.json")
STATES = ("files_pending", "apps_pending", "apps_running", "done")
HOLDING = ("files_pending", "apps_pending", "apps_running")


def read() -> dict[str, Any]:
    data = read_json(FLAG_FILE, {}) if os.path.exists(FLAG_FILE) else {}
    return data if isinstance(data, dict) and data.get("state") in STATES else {}


def write(data: dict[str, Any]) -> None:
    atomic_write_json(FLAG_FILE, data)


def remove() -> bool:
    """False when there was no restore to close."""
    try:
        os.remove(FLAG_FILE)
    except FileNotFoundError:
        return False
    return True


def holds_apps() -> bool:
    """A restore is between its settings and its apps: apps must not start on their own yet."""
    return read().get("state") in HOLDING
