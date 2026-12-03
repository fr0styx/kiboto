"""The copies from before a suspected attack, kept (storage re-audit, 3 Dec).

When the ransomware guard freezes writes, the newest snapshot of each share and the newest copy of
each replication job made before that moment are the ones to restore from. Pruning already waits
while writes are frozen; these stay kept after the freeze is lifted too, for PIN_DAYS, so lifting
it to get back to work (before the damage is checked) never prunes them on the next run.

The freezes are in DATA_DIR/restore_pins.json: [{"frozen_at": epoch, "released_at": epoch|null}].
It is read each time (the root service prunes replication copies on Kiboto OS), safely as root
reads a file the web process writes, and only ever makes pruning keep more."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterable

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_small_file

PIN_DAYS = 14
_MAX = 20  # freezes remembered


def pins_file() -> str:
    return os.path.join(DATA_DIR, "restore_pins.json")


def _read() -> list[dict]:
    raw = read_small_file(pins_file())
    try:
        rows = json.loads(raw) if raw else []
    except ValueError:
        return []
    return (
        [r for r in rows if isinstance(r, dict) and isinstance(r.get("frozen_at"), (int, float))]
        if isinstance(rows, list)
        else []
    )


def record_freeze(at: float) -> None:
    """A freeze began at `at`: what was made before it is kept."""
    rows = [*_read(), {"frozen_at": float(at), "released_at": None}][-_MAX:]
    try:
        atomic_write_json(pins_file(), rows)
    except OSError:
        logger.warning("[Guard] the copies from before the freeze could not be noted", exc_info=True)


def record_release(at: float | None = None) -> None:
    """The freeze is lifted: its copies stay kept for PIN_DAYS from now."""
    now = time.time() if at is None else at
    rows = _read()
    for r in rows:
        if r.get("released_at") is None:
            r["released_at"] = now
    try:
        atomic_write_json(pins_file(), rows)
    except OSError:
        logger.warning("[Guard] the end of the freeze could not be noted", exc_info=True)


def freeze_times(now: float | None = None) -> list[float]:
    """The freezes whose copies are still kept: those not yet lifted, and those lifted less than
    PIN_DAYS ago (read at call time, so tests can change it)."""
    now = time.time() if now is None else now
    keep_s = PIN_DAYS * 86400
    out = []
    for r in _read():
        rel = r.get("released_at")
        if rel is None or (isinstance(rel, (int, float)) and now - rel < keep_s):
            out.append(float(r["frozen_at"]))
    return out


def kept_before(names: Iterable[str], when: Callable[[str], float | None], now: float | None = None) -> set[str]:
    """Of `names`, the newest made before each kept freeze (`when` says when one was made; None
    when the name doesn't say)."""
    times = freeze_times(now)
    if not times:
        return set()
    dated = [(t, n) for n in names if (t := when(n)) is not None]
    kept = set()
    for frozen_at in times:
        before = [(t, n) for t, n in dated if t < frozen_at]
        if before:
            kept.add(max(before)[1])
    return kept


_STAMP = re.compile(r"(\d{8})-(\d{4,6})$")


def stamp_time(name: str, utc: bool) -> float | None:
    """When a snapshot named …-YYYYMMDD-HHMM[SS] was made (UTC or local time, as its maker names it)."""
    m = _STAMP.search(name)
    if not m:
        return None
    day, clock = m.groups()
    try:
        t = time.strptime(day + clock.ljust(6, "0"), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    if utc:
        import calendar

        return float(calendar.timegm(t))
    return time.mktime(t)
