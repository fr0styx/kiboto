"""What a drive's error counts were when Kiboto first read it, kept by serial number.

A used enterprise SAS drive often arrives with a few errors it could not correct, counted over its
whole life before it was bought. Drive Health at Home weighs only the read and verify ones that
came after Kiboto first saw the drive (drive_health.sas_media); Careful keeps counting them all.
So the count at that first reading is kept here, with the latest one and when it last rose.

Written only when a count changes, in the data folder; nothing here reads a drive.
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json

BASELINE_FILE = os.path.join(DATA_DIR, "drive_baseline.json")
MAX_DRIVES = 500
SAS_OPS = ("read", "verify")  # the errors that mean data could not be read back (not write ones)


def _key(serial: Any) -> str:
    s = str(serial or "").strip()
    return "" if not s or "standby" in s.lower() or s.lower() in ("unknown", "n/a") else s.upper()[:64]


def _entry(value: Any) -> dict[str, Any] | None:
    ok = isinstance(value, dict) and all(isinstance(value.get(k), int) for k in ("base", "count"))
    return dict(value) if ok else None


def sas_count(scsi: dict[str, Any] | None) -> int | None:
    """A SAS drive's read and verify errors it could not correct, over its life; None when its
    error counter log has neither."""
    got = [(scsi or {}).get(f"{op}_uncorrected") for op in SAS_OPS]
    got = [v for v in got if isinstance(v, int)]
    return sum(got) if got else None


def sas_media(serial: Any, count: int | None, now: float | None = None) -> dict[str, Any] | None:
    """{"base": the count at Kiboto's first reading, "count": the latest, "grew_at": when it last
    rose (None before)} for this drive. `count` is the latest reading, recorded here; None (a
    sleeping drive) only reads what is kept. None when nothing is kept for it."""
    path, key = BASELINE_FILE, _key(serial)
    if not key:
        return None
    with locked_json(path):
        data = read_json(path, {})
        data = data if isinstance(data, dict) else {}
        found = data.get(key)
        mine: dict[str, Any] = found if isinstance(found, dict) else {}
        kept = _entry(mine.get("sas"))
        if count is None or (kept is not None and kept["count"] == count):
            return kept
        count = max(0, int(count))
        if kept is None:
            new: dict[str, Any] = {"base": count, "count": count, "grew_at": None}
        else:
            rose = count > kept["count"]
            new = {
                "base": min(kept["base"], count),  # a log the drive cleared starts again from its count now
                "count": count,
                "grew_at": int(time.time() if now is None else now) if rose else kept.get("grew_at"),
            }
        if key in data or len(data) < MAX_DRIVES:
            data[key] = {**mine, "sas": new}
            try:
                atomic_write_json(path, data)
            except OSError:  # judged on the count now all the same; kept at the next reading
                logger.warning("drive_baseline: could not write %s", path, exc_info=True)
    return new
