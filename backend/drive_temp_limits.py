"""The temperature limits per kind of drive (Drive Health › Settings): hard drives, SATA SSDs and
NVMe drives, each with a warning level ("warm") and a "too hot" level. One pair per kind serves the
verdict, the temperature alerts and the fans (drive_health.usual_limits).

Only what was changed is kept; a kind with nothing saved uses what Drive Health always used
(drive_health's fallbacks: the settings HDD_*/NVME_* and the hard-drive warning level set under
Notifications), and a SATA SSD the hard drives' pair, as before it had its own. A drive given its
own limit on its page still uses that, and "too hot" is never above a drive's rated maximum.

The bounds keep the fans safe: "too hot" is where they run flat out, so it cannot be set higher
than HOT_MAX for its kind. Kept in the data folder like the SSD limits (drive_wear_limits)."""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

KINDS = ("hdd", "ssd", "nvme")
WARN_MIN = 30
HOT_MAX = {"hdd": 65, "ssd": 80, "nvme": 90}
GAP = 1  # "too hot" is at least this much above the warning level

# (path, mtime, size) -> what was read: the fans ask for the limits every few seconds
_SEEN: dict[str, Any] = {"key": None, "limits": {}}


def _file() -> str:
    return os.path.join(config.DATA_DIR, "drive_temp_limits.json")


def checked(kind: str, warn: Any, hot: Any) -> tuple[int, int] | None:
    """(warn, hot) when both are whole degrees within the kind's bounds and hot is above warn."""
    if kind not in KINDS:
        return None
    ok = all(isinstance(v, int) and not isinstance(v, bool) for v in (warn, hot))
    if not ok or warn < WARN_MIN or hot > HOT_MAX[kind] or hot < warn + GAP:
        return None
    return warn, hot


def saved() -> dict[str, tuple[int, int]]:
    """The pairs changed per kind (a kind with nothing valid saved is left out)."""
    path = _file()
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime_ns, st.st_size)
    if _SEEN["key"] == key:
        return dict(_SEEN["limits"])
    try:
        data = read_json(path, {})
    except (OSError, ValueError):
        logger.warning("drive_temp_limits: %s could not be read; using the usual limits", path, exc_info=True)
        data = {}
    out: dict[str, tuple[int, int]] = {}
    for kind in KINDS:
        pair = (data or {}).get(kind) if isinstance(data, dict) else None
        if isinstance(pair, list) and len(pair) == 2 and (ok := checked(kind, pair[0], pair[1])):
            out[kind] = ok
    _SEEN.update(key=key, limits=out)
    return dict(out)


def save(kind: str, warn: Any, hot: Any) -> dict[str, tuple[int, int]]:
    """Saves one kind's pair; ValueError when it is out of bounds. Returns every saved pair."""
    pair = checked(kind, warn, hot)
    if pair is None:
        top = HOT_MAX.get(kind, 0)
        raise ValueError(f"Choose a warning from {WARN_MIN} °C and a higher “too hot” level of at most {top} °C.")
    with locked_json(_file()):
        data = read_json(_file(), {}) or {}
        data = {k: v for k, v in data.items() if k in KINDS} if isinstance(data, dict) else {}
        data[kind] = list(pair)
        atomic_write_json(_file(), data)
    return saved()


def forget(kind: str) -> dict[str, tuple[int, int]]:
    """Back to the usual pair for this kind. Returns every saved pair."""
    with locked_json(_file()):
        data = read_json(_file(), {}) or {}
        if isinstance(data, dict) and kind in data:
            data.pop(kind)
            atomic_write_json(_file(), data)
    return saved()
