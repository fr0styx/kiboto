"""Time-locked snapshots (mkt-h): snapshots nobody can delete through Kiboto before their date,
administrators included, against ransomware and slips.

What locks: "Lock new snapshots for" Off / 7 / 30 / 90 days, set per pool (here) and per shared
folder (its snapshot schedule's `time_lock_days`). A snapshot taken of a shared folder, by its
schedule or by hand, gets the longer of the two as a compliance lock (worm_locks): a ZFS hold plus
Kiboto's own record of the end date, a read-only btrfs snapshot plus that record. Every delete path
goes through the storage platform's delete_snapshot, which refuses it until the date. Shortening or
turning the setting off changes only snapshots taken later; a lock already placed is never
shortened. Private folders are not locked: removing a person must still be able to take their
folder's snapshots away.

Someone with root on the machine's shell can still remove them (the help text says so); the lock
holds against Kiboto's accounts, its API keys, apps and network shares.

An older lock (a schedule's `immutable_days`, saved before these choices) keeps its meaning: a
governance lock of that many days, which an administrator can still lift with a reason. It stays
until an administrator picks one of the new choices for that folder, which replaces it.

Space: after each scheduled run (when the drives are awake anyway) the bytes each locked snapshot
holds are measured and kept (SPACE_FILE); pages and the pool notice read that, never the pools."""

from __future__ import annotations

import os
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.hardware.pal import worm_locks

CHOICES = (0, 7, 30, 90)
SETTINGS_NAME = "snapshot_lock_settings.json"
SPACE_NAME = "snapshot_lock_space.json"
FULL_PCT = 85  # a pool this full ...
LOCKED_SHARE_PCT = 10  # ... where locked snapshots hold more than this much of it: one notice
HOMES = "homes"


def _settings_file() -> str:
    return os.path.join(config.DATA_DIR, SETTINGS_NAME)


def _space_file() -> str:
    return os.path.join(config.DATA_DIR, SPACE_NAME)


def choice(days: Any) -> int:
    """A number of days as one of the choices: Off, or the next choice up (a lock set before the
    choices existed, 14 days, locks for 30), never more than 90."""
    try:
        n = int(days or 0)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    return next((c for c in CHOICES if c >= n), CHOICES[-1])


def pool_settings() -> dict[str, int]:
    """Each pool's "Lock new snapshots for", in days (pools left out: Off)."""
    data = read_json(_settings_file(), {}) or {}
    pools = data.get("pools") if isinstance(data, dict) else None
    return {str(k): choice(v) for k, v in (pools or {}).items() if choice(v)}


def set_pool_days(pool_id: str, days: int) -> int:
    """Sets a pool's lock for new snapshots; the days it had before."""
    if int(days) not in CHOICES:
        raise ValueError("Lock new snapshots for 7, 30 or 90 days, or turn it off.")
    if not pool_id or "/" in pool_id:
        raise ValueError("Pick a pool by its name.")
    with locked_json(_settings_file()):
        data = read_json(_settings_file(), {}) or {}
        pools = dict(data.get("pools") or {}) if isinstance(data, dict) else {}
        was = choice(pools.get(pool_id))
        if int(days):
            pools[pool_id] = int(days)
        else:
            pools.pop(pool_id, None)
        atomic_write_json(_settings_file(), {"pools": pools})
    return was


def can_lock(pal: Any) -> bool:
    """Whether this storage platform keeps Kiboto's locks (a host that keeps its own snapshots does
    not). A platform that does not say is taken to keep them."""
    said = getattr(pal, "can_time_lock", None)
    return bool(said()) if callable(said) else True


def days_for(pool_id: str, share: str, schedule: dict[str, Any] | None = None) -> int:
    """How long a new snapshot of this folder is locked: the longer of its pool's setting and its
    own (`schedule`: the folder's saved snapshot schedule, if it has one). Private folders: never."""
    if not share or share == HOMES or share.startswith(f"{HOMES}."):
        return 0
    own = choice((schedule or {}).get("time_lock_days"))
    return max(pool_settings().get(str(pool_id or ""), 0), own)


def lock_args(pal: Any, pool_id: str, share: str, schedule: dict[str, Any] | None = None) -> dict[str, Any]:
    """What create_snapshot is given for a new snapshot of this folder: a compliance lock of the
    days set, or nothing."""
    days = days_for(pool_id, share, schedule) if can_lock(pal) else 0
    if days:
        return {"worm_mode": "compliance", "retention_days": days}
    older = int((schedule or {}).get("immutable_days") or 0)  # an older lock: as it always was
    return {"worm_mode": "governance", "retention_days": older} if older > 0 else {}


# --- the space they hold ---------------------------------------------------------------------
def measure(pal: Any, now: float | None = None) -> dict[str, list[dict[str, Any]]]:
    """Reads each pool's time-locked snapshots and the bytes each holds (None where the pool can't
    tell: btrfs without quotas) and keeps them. Run when the drives are awake (after a scheduled
    snapshot); a pool that can't be read keeps what was known of it."""
    now = time.time() if now is None else now
    known = read_json(_space_file(), {}) or {}
    out: dict[str, list[dict[str, Any]]] = {}
    if not hasattr(pal, "locked_snapshots"):  # a platform that keeps no locks of Kiboto's: nothing to measure
        return {}
    try:
        pools = {str(getattr(p, "id", "") or ""): str(getattr(p, "fs_type", "") or "") for p in pal.list_pools()}
    except (OSError, RuntimeError, ValueError):
        logger.debug("[SnapshotLocks] the pools can't be listed now", exc_info=True)
        return known if isinstance(known, dict) else {}
    for pid in [p for p in pools if p]:
        try:
            locked = [x for x in pal.locked_snapshots(pid) if x.get("mode") == "compliance"]
            names = [str(x["name"]) for x in locked]
            said = pal.snapshot_sizes(pid, names) if hasattr(pal, "snapshot_sizes") and locked else {}
            sizes: dict[str, Any] = dict(said) if isinstance(said, dict) else {}
            if locked and pools[pid].lower() == "btrfs":
                sizes = {**sizes, **_btrfs_sizes(pid, [n for n in names if sizes.get(n) is None])}
        except (OSError, RuntimeError, ValueError, LookupError):
            logger.debug("[SnapshotLocks] %s: its locked snapshots can't be read now", pid, exc_info=True)
            out[pid] = list((known or {}).get(pid) or []) if isinstance(known, dict) else []
            continue
        out[pid] = [{"name": x["name"], "until": float(x["until"]), "bytes": sizes.get(x["name"])} for x in locked]
    with locked_json(_space_file()):
        atomic_write_json(_space_file(), out)
    return out


def _btrfs_sizes(pool_id: str, names: list[str]) -> dict[str, int]:
    """A btrfs snapshot's exclusive bytes, from the pool's subvolume list (the door's existing
    read); known only where quotas are on."""
    from backend.hardware.pal import btrfs_subvolumes

    if not names:
        return {}
    try:
        found = btrfs_subvolumes.list_subvolumes(pool_id).get("subvolumes") or []
    except (OSError, RuntimeError, ValueError, LookupError):
        logger.debug("[SnapshotLocks] %s: its subvolumes can't be read now", pool_id, exc_info=True)
        return {}
    excl = {str(x.get("path")): x.get("exclusive_bytes") for x in found}
    sizes = {n: excl.get(f"@snapshots/{n}") for n in names}
    return {n: int(b) for n, b in sizes.items() if isinstance(b, int)}


def held(pool_id: str, now: float | None = None) -> dict[str, Any]:
    """What the pool's time-locked snapshots hold, as last measured, without those that ended
    since: how many, their bytes (None when some could not be measured), and the last end date."""
    now = time.time() if now is None else now
    data = read_json(_space_file(), {}) or {}
    rows = [r for r in (data.get(pool_id) or [] if isinstance(data, dict) else []) if float(r.get("until") or 0) > now]
    sizes = [r.get("bytes") for r in rows]
    return {
        "count": len(rows),
        "bytes": sum(int(b) for b in sizes if isinstance(b, (int, float))),
        "known": all(isinstance(b, (int, float)) for b in sizes),
        "until": max((float(r["until"]) for r in rows), default=0.0),
    }


def notice(pool_id: str, name: str, total_bytes: int, used_pct: float, now: float | None = None) -> dict | None:
    """One Storage notice for a pool over 85 % full where its time-locked snapshots hold more than a
    tenth of it: "Locked snapshots hold N GB until <date>". None otherwise."""
    if used_pct < FULL_PCT or total_bytes <= 0:
        return None
    h = held(pool_id, now)
    if not h["count"] or h["bytes"] * 100 <= total_bytes * LOCKED_SHARE_PCT:
        return None
    return {
        "id": f"pool:{pool_id}:locked",
        "level": "warning",
        "kind": "locked_snapshots",
        "subject": name,
        "detail": f"{h['bytes'] / 1024**3:.0f} GB",  # as the page counts bytes (formatBytes)
        "until": worm_locks.day_of(h["until"]),
    }


def overview(pal: Any, now: float | None = None) -> dict[str, Any]:
    """Each pool's setting and what its locked snapshots hold, for Storage's card."""
    settings = pool_settings()
    try:
        pools = list(pal.list_pools())
    except (OSError, RuntimeError, ValueError):
        logger.debug("[SnapshotLocks] the pools can't be listed now", exc_info=True)
        pools = []
    rows = []
    for p in pools:
        pid = str(getattr(p, "id", "") or "")
        if not pid:
            continue
        rows.append(
            {
                "id": pid,
                "name": str(getattr(p, "name", "") or pid),
                "fs_type": str(getattr(p, "fs_type", "") or ""),
                "days": settings.get(pid, 0),
                **held(pid, now),
            }
        )
    return {"available": can_lock(pal), "choices": list(CHOICES), "pools": rows}
