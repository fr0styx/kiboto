"""The host door's own record of locked (WORM) snapshots (ADR 0006).

A snapshot's compliance or governance lock was a file beside the snapshots, in the pool's
@snapshots folder, where the web process can write. Removing that file let a snapshot under a
compliance lock be deleted, its ZFS hold released first: the very case the lock is for. So in the
door the locks are kept in root's own folder (PATH, 0600, in a folder only root may open): written
when the door takes a locked snapshot, dropped only once that snapshot is deleted. A lock file found
beside the snapshots still counts (it can only add a lock, never lift one), and those files are taken
into root's record once, at the door's first start with no record. The file beside the snapshots is
still written, for the page.

Outside the door (the web process, a host without the door, the tests) nothing here is read."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

from backend import door
from backend.config import logger
from backend.fsutil import atomic_write_json, read_small_file

FOLDER = "/etc/kiboto/worm"
PATH = os.path.join(FOLDER, "locks.json")
MODES = ("compliance", "governance")
MAX_DAYS = 3650  # the longest lock the page offers
_lock = threading.Lock()


def _load() -> list[dict[str, Any]] | None:
    """The locks recorded (well-formed ones only), or None while there is no record."""
    if not os.path.lexists(PATH):
        return None
    try:
        doc = json.loads(read_small_file(PATH, 4 << 20) or b"{}")
    except ValueError:
        doc = {}
    locks = doc.get("locks") if isinstance(doc, dict) else None
    return [x for x in locks or [] if _well_formed(x)]


def _well_formed(x: Any) -> bool:
    return (
        isinstance(x, dict)
        and x.get("mode") in MODES
        and isinstance(x.get("name"), str)
        and isinstance(x.get("retention_until"), (int, float))
    )


def _save(locks: list[dict[str, Any]]) -> None:
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    os.chmod(FOLDER, 0o700)
    atomic_write_json(PATH, {"locks": locks})  # 0600
    os.chmod(PATH, 0o600)


def _same(x: dict[str, Any], pool_id: str, pool_path: str, name: str) -> bool:
    """The lock is this snapshot's: its name, on the pool by its name or by its folder."""
    return x["name"] == name and (x.get("pool_id") == pool_id or bool(pool_path) and x.get("pool_path") == pool_path)


def add(pool_id: str, pool_path: str, name: str, mode: str, retention_until: float) -> None:
    """Records a snapshot the door has just taken with a lock."""
    if mode not in MODES:
        return
    until = min(float(retention_until), time.time() + MAX_DAYS * 86400)
    entry = {"pool_id": pool_id, "pool_path": pool_path, "name": name, "mode": mode, "retention_until": until}
    with _lock:
        locks = [x for x in _load() or [] if not _same(x, pool_id, pool_path, name)]
        _save([*locks, entry])


def lock_for(pool_id: str, pool_path: str, name: str) -> dict[str, Any] | None:
    """This snapshot's lock in root's record that still runs (compliance before governance), or None."""
    now = time.time()
    found = [x for x in _load() or [] if _same(x, pool_id, pool_path, name) and x["retention_until"] > now]
    return min(found, key=lambda x: MODES.index(x["mode"])) if found else None


def drop(pool_id: str, pool_path: str, name: str) -> None:
    """The snapshot is gone: its lock goes from root's record."""
    with _lock:
        locks = _load()
        if locks is not None and any(_same(x, pool_id, pool_path, name) for x in locks):
            _save([x for x in locks if not _same(x, pool_id, pool_path, name)])


def from_file(meta_path: str) -> dict[str, Any] | None:
    """A lock file beside the snapshots (the web process's folder), read the way root reads such a
    file: never through a link, never a pipe, a small one only. None when there is none."""
    try:
        meta = json.loads(read_small_file(meta_path, 64 * 1024) or b"null")
    except ValueError:
        return None
    if not isinstance(meta, dict):
        return None
    entry = {"name": meta.get("snapshot_name"), "mode": str(meta.get("worm_mode") or "").lower()}
    entry["retention_until"] = meta.get("retention_until") or 0
    return entry if _well_formed(entry) else None


def in_door(pool_id: str, pool_path: str, name: str, meta_path: str) -> dict[str, Any] | None:
    """In the host door, the snapshot's lock that still runs: root's own record first, else the
    file beside the snapshots (it can only add a lock); in the metadata file's own form. None
    outside the door, where the file alone is read as before."""
    if not door.inside():
        return None
    held = lock_for(pool_id, pool_path, name) or from_file(meta_path)
    return {"worm_mode": held["mode"], "retention_until": held["retention_until"]} if held else None


def adopt_at_start(pool_tops: list[str]) -> int | None:
    """At the door's start with no record yet: the lock files beside the snapshots of the pools
    mounted now become root's record (no lock longer than MAX_DAYS from now). How many were taken;
    None when there was a record already."""
    with _lock:
        if _load() is not None:
            return None
        cap, locks = time.time() + MAX_DAYS * 86400, []
        for top in pool_tops:
            snaps = os.path.join(top, "@snapshots")
            try:
                names = [n for n in os.listdir(snaps) if n.startswith(".") and n.endswith(".worm.json")]
            except OSError:
                continue
            for n in sorted(names):
                found = from_file(os.path.join(snaps, n))
                if found and found["name"] == n[1 : -len(".worm.json")]:
                    pool_id = os.path.basename(top)
                    until = min(float(found["retention_until"]), cap)
                    locks.append({"pool_id": pool_id, "pool_path": top, **found, "retention_until": until})
        _save(locks)
        if locks:
            logger.warning("[Door] Took %d snapshot lock(s) into the door's own record", len(locks))
        return len(locks)
