"""How strict Drive Health is: one setting for the whole machine.

Home (the default) keeps the usual thresholds. Careful warns earlier, for people who would rather
replace a drive too soon than too late:
- any replaced sector says "Replace soon" (Home: "Keep an eye on it" until there are 100 or the
  count grows);
- NVMe media errors say "Replace soon", and "Replace now" when they grow;
- SSD wear past 80 % (20 % of its life left) says "Replace soon" (Home: "Keep an eye on it");
- an NVMe temperature warning, and new errors in an NVMe error log, are raised a step;
- a SAS drive's start-stop cycles count from 80 % of its rating (Home: 100 %);
- trend warnings count any rise of an error counter, also a single one, and the NVMe error log's
  own count (Home: only counters that rose more than once);
- alerts: a drive first seen with "Keep an eye on it" is alerted, and "Replace soon" is reminded
  daily like "Replace now" (drive_alerts).
Temperature limits stay as they are: the fans and the alerts share them.

Kept in the data folder like the other Drive Health details (drive_notes, drive_acks).
"""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

HOME, CAREFUL = "home", "careful"
MODES = (HOME, CAREFUL)


def _file() -> str:
    return os.path.join(config.DATA_DIR, "drive_strictness.json")


def mode() -> str:
    """The saved setting, "home" or "careful" (Home when nothing is saved or the file can't be read)."""
    try:
        data = read_json(_file(), {})
    except (OSError, ValueError):
        logger.warning("drive_strictness: %s could not be read; using Home", _file(), exc_info=True)
        return HOME
    value = data.get("mode") if isinstance(data, dict) else None
    return value if value in MODES else HOME


def careful() -> bool:
    return mode() == CAREFUL


def set_mode(value: Any) -> str:
    """Saves the setting; raises ValueError for anything but "home" or "careful"."""
    value = str(value or "").strip().lower()
    if value not in MODES:
        raise ValueError("Choose home or careful.")
    with locked_json(_file()):
        atomic_write_json(_file(), {"mode": value})
    return value
