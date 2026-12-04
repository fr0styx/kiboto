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
SPARE_COPY_FILE = os.path.join(DATA_DIR, "spare_copy.json")  # services.spare_copy's record; only read here
MAX_DRIVES = 500
SAS_OPS = ("read", "verify")  # the errors that mean data could not be read back (not write ones)


def _key(serial: Any) -> str:
    s = str(serial or "").strip()
    return "" if not s or "standby" in s.lower() or s.lower() in ("unknown", "n/a") else s.upper()[:64]


def _entry(value: Any) -> dict[str, Any] | None:
    ok = isinstance(value, dict) and all(isinstance(value.get(k), int) for k in ("base", "count"))
    return dict(value) if ok else None


def copying_to_spare(serials: tuple) -> bool:
    """One of these serials is the failing drive of a copy to a spare that runs now (the copy's
    record, read only): such a drive is judged by all its errors until the copy ends."""
    data = read_json(SPARE_COPY_FILE, {})
    rows = data.get("copies") if isinstance(data, dict) else None
    keys = {_key(s) for s in serials} - {""}
    for row in (rows or {}).values() if isinstance(rows, dict) else ():
        if isinstance(row, dict) and row.get("state") == "running" and _key(row.get("failing")) in keys:
            return True
    return False


def sas_count(scsi: dict[str, Any] | None) -> int | None:
    """A SAS drive's read and verify errors it could not correct, over its life; None when its
    error counter log has neither."""
    got = [(scsi or {}).get(f"{op}_uncorrected") for op in SAS_OPS]
    got = [v for v in got if isinstance(v, int)]
    return sum(got) if got else None


def history_seed(samples: list[dict[str, Any]] | None) -> tuple[int, float | None] | None:
    """(the oldest stored total of errors the drive could not correct, when that total last rose)
    from its stored SMART history, oldest first; None without one. The history keeps only the
    total (attribute 198: read, write and verify together)."""
    rows = [
        (float(r.get("ts") or 0), int(r["offline_uncorrectable"]))
        for r in samples or []
        if isinstance(r, dict) and isinstance(r.get("offline_uncorrectable"), int)
    ]
    if not rows:
        return None
    oldest, rose, top = rows[0][1], None, rows[0][1]
    for ts, value in rows[1:]:
        if value > top:
            rose, top = ts, value
    return oldest, rose


def sas_media(
    serial: Any, count: int | None, now: float | None = None, seed: tuple[int, float | None] | None = None
) -> dict[str, Any] | None:
    """{"base": the count at Kiboto's first reading, "count": the latest, "grew_at": when it last
    rose (None before)} for this drive. `count` is the latest reading, recorded here; None (a
    sleeping drive) only reads what is kept. None when nothing is kept for it.

    A drive Kiboto watched before it kept this count (history_seed) is not "first read" now: its
    base is the smaller of the count now and the oldest stored total, and it rose when the history
    last rose. That can only count more errors as new, never fewer (R5-SECSTORE-6)."""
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
            base = min(count, max(0, int(seed[0]))) if seed else count
            rose_at = seed[1] if seed and base < count else None
            new: dict[str, Any] = {"base": base, "count": count, "grew_at": int(rose_at) if rose_at else None}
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
