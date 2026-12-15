"""The host door's own record of locked (WORM) snapshots (ADR 0006).

A snapshot's compliance or governance lock was a file beside the snapshots, in the pool's
@snapshots folder, where the web process can write. Removing that file let a snapshot under a
compliance lock be deleted, its ZFS hold released first: the very case the lock is for. So in the
door the locks are kept in root's own folder (PATH, 0600, in a folder only root may open): written
when the door takes a locked snapshot, dropped only once that snapshot is deleted. A lock file found
beside the snapshots still counts (it can only add a lock, never lift one), and those files are taken
into root's record once per pool, the first time the door sees that pool mounted (at its start, or
when a pool unlocked later is first used). The file beside the snapshots is still written, for the
page.

A lock is also kept under the snapshot's own identity (the btrfs subvolume's UUID, the ZFS
snapshot's guid), which no rename changes: a locked snapshot given another name, or on a pool that
was renamed, is still refused.

Outside the door (the web process, a host without the door, the tests) root's record is not read.
There the web process keeps a record of its own (WEB_FILE, in Kiboto's data folder, which no file
feature, app or network share reaches): written from the answer of every locked snapshot taken,
dropped once that snapshot is deleted. Like a lock file, it can only add a lock, never lift one, so
removing the file beside the snapshots no longer unlocks a snapshot on a host without the door
(mkt-h, time-locked snapshots)."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import config, door
from backend.config import logger
from backend.fsutil import atomic_write_json, read_small_file

FOLDER = "/etc/kiboto/worm"
PATH = os.path.join(FOLDER, "locks.json")
MODES = ("compliance", "governance")
MAX_DAYS = 3650  # the longest lock the page offers
MAX_COMPLIANCE_DAYS = 90  # a lock nobody can lift is never longer (time-locked snapshots)
WEB_FILE = "snapshot_locks_record.json"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_lock = threading.Lock()


Runner = Callable[[list[str]], tuple[int, str, str]]


def _load_doc() -> tuple[list[dict[str, Any]] | None, list[str]]:
    """The locks recorded (well-formed ones only, None while there is no record) and the pools whose
    lock files were taken in already."""
    if not os.path.lexists(PATH):
        return None, []
    try:
        doc = json.loads(read_small_file(PATH, 4 << 20) or b"{}")
    except ValueError:
        doc = {}
    doc = doc if isinstance(doc, dict) else {}
    pools = doc.get("pools")
    return [x for x in doc.get("locks") or [] if _well_formed(x)], [
        p for p in (pools if isinstance(pools, list) else []) if isinstance(p, str)
    ]


def _load() -> list[dict[str, Any]] | None:
    return _load_doc()[0]


def _well_formed(x: Any) -> bool:
    return (
        isinstance(x, dict)
        and x.get("mode") in MODES
        and isinstance(x.get("name"), str)
        and isinstance(x.get("retention_until"), (int, float))
    )


def _save(locks: list[dict[str, Any]], pools: list[str] | None = None) -> None:
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    os.chmod(FOLDER, 0o700)
    pools = _load_doc()[1] if pools is None else pools
    atomic_write_json(PATH, {"locks": locks, **({"pools": sorted(set(pools))} if pools else {})})  # 0600
    os.chmod(PATH, 0o600)


def _same(x: dict[str, Any], pool_id: str, pool_path: str, name: str, ident: str = "") -> bool:
    """The lock is this snapshot's: the same identity, or its name on the pool by the pool's name or
    folder."""
    if ident and x.get("ident") == ident:
        return True
    return x["name"] == name and (x.get("pool_id") == pool_id or bool(pool_path) and x.get("pool_path") == pool_path)


def btrfs_ident(path: str, run: Runner | None = None) -> str:
    """A btrfs subvolume's own UUID, which a rename keeps ("" when it is none, unreadable, or no runner
    was given: this module starts no program itself, the storage platform's runner does, ADR 0006)."""
    if run is None:
        return ""
    code, out, _ = run(["btrfs", "subvolume", "show", path])
    if code != 0:
        return ""
    lines = (line.strip().split(":", 1) for line in out.splitlines())
    found = next((v.strip() for k, *rest in lines for v in rest if k == "UUID"), "")
    return found if found not in ("", "-") else ""


def zfs_guid(full_name: str, run: Runner | None = None) -> str:
    """A ZFS snapshot's guid, which a rename of the snapshot or its pool keeps ("" when unreadable or
    no runner was given)."""
    if run is None or not full_name:
        return ""
    code, out, _ = run(["zfs", "get", "-Hp", "-o", "value", "guid", full_name])
    return out.strip() if code == 0 and out.strip().isdigit() else ""


def pool_top(path: str) -> bool:
    """Whether a folder can be a pool's own: strictly inside the storage folder, never that folder
    itself (a lock file there would be taken in as a pool called "storage")."""
    root = os.path.realpath(config.POOL_PATH or "/")
    real = os.path.realpath(path) if path else ""
    return root != "/" and real.startswith(root.rstrip("/") + "/")


def add(pool_id: str, pool_path: str, name: str, mode: str, retention_until: float, ident: str = "") -> None:
    """Records a snapshot the door has just taken with a lock, under its identity where known."""
    if mode not in MODES:
        return
    until = min(float(retention_until), time.time() + MAX_DAYS * 86400)
    entry = {"pool_id": pool_id, "pool_path": pool_path, "name": name, "mode": mode, "retention_until": until}
    if ident:
        entry["ident"] = ident
    with _lock:
        locks = [x for x in _load() or [] if not _same(x, pool_id, pool_path, name)]
        _save([*locks, entry])


def lock_for(pool_id: str, pool_path: str, name: str, ident: str = "") -> dict[str, Any] | None:
    """This snapshot's lock in root's record that still runs (compliance before governance), or None."""
    now = time.time()
    found = [x for x in _load() or [] if _same(x, pool_id, pool_path, name, ident) and x["retention_until"] > now]
    return min(found, key=lambda x: MODES.index(x["mode"])) if found else None


def drop(pool_id: str, pool_path: str, name: str, ident: str = "") -> None:
    """The snapshot is gone: its lock goes from root's record."""
    with _lock:
        locks = _load()
        if locks is not None and any(_same(x, pool_id, pool_path, name, ident) for x in locks):
            _save([x for x in locks if not _same(x, pool_id, pool_path, name, ident)])


def rename_pool(old_id: str, new_id: str, new_path: str) -> None:
    """A pool was renamed: its locks follow it, by its new name and folder (the folder they had when
    the new one is not known)."""
    with _lock:
        locks = _load()
        if not locks or not any(x.get("pool_id") == old_id for x in locks):
            return
        for x in locks:
            if x.get("pool_id") == old_id:
                x["pool_id"] = new_id
                if new_path:
                    x["pool_path"] = new_path
        _save(locks)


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


def in_door(
    pool_id: str,
    pool_path: str,
    name: str,
    meta_path: str,
    ident: str = "",
    run: Runner | None = None,
    zfs: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """In the host door, the snapshot's lock that still runs: root's own record first (by name or by
    identity), else the file beside the snapshots (it can only add a lock); in the metadata file's
    own form. None outside the door, where the file alone is read as before. `zfs`: the pool's ZFS
    snapshots now (Kiboto's name -> ZFS name), whose guids its locks without one are given."""
    if not door.inside():
        return None
    if pool_top(pool_path):  # a pool unlocked after the door started: its lock files are taken in now
        adopt_at_start([pool_path], run=run, known=False, zfs={pool_path: zfs} if zfs else None)
    held = lock_for(pool_id, pool_path, name, ident) or from_file(meta_path)
    return {"worm_mode": held["mode"], "retention_until": held["retention_until"]} if held else None


def _lock_files(top: str, cap: float) -> list[dict[str, Any]]:
    snaps = os.path.join(top, "@snapshots")
    try:
        names = [n for n in os.listdir(snaps) if n.startswith(".") and n.endswith(".worm.json")]
    except OSError:
        return []
    found_all = []
    for n in sorted(names):
        found = from_file(os.path.join(snaps, n))
        if found and found["name"] == n[1 : -len(".worm.json")]:
            until = min(float(found["retention_until"]), cap)
            found_all.append({"pool_id": os.path.basename(top), "pool_path": top, **found, "retention_until": until})
    return found_all


def _known(
    locks: list[dict[str, Any]], top: str, run: Runner | None, zfs: dict[str, str] | None = None, btrfs: bool = True
) -> int:
    """Gives the locks of this pool's snapshots that have no identity yet (recorded before the
    identity was kept, or taken in from a lock file) the identity of the snapshot under that name
    now: a btrfs subvolume's UUID (`btrfs`), or the guid of the ZFS snapshot that has that name in
    `zfs` (Kiboto's name -> ZFS name). How many were given one."""
    given = 0
    for x in locks:
        if x.get("ident") or x.get("pool_path") != top:
            continue
        path = os.path.join(top, "@snapshots", x["name"])
        ident = btrfs_ident(path, run) if btrfs and os.path.isdir(path) and not os.path.islink(path) else ""
        ident = ident or zfs_guid((zfs or {}).get(x["name"], ""), run)
        if ident:
            x["ident"], given = ident, given + 1
    return given


def adopt_at_start(
    pool_tops: list[str],
    run: Runner | None = None,
    known: bool = True,
    zfs: dict[str, dict[str, str]] | None = None,
) -> int:
    """The lock files beside the snapshots of each pool mounted now that the door has not seen yet
    become part of root's record (no lock longer than MAX_DAYS from now): once per pool, so a pool
    still locked at the door's first start is taken in when it first appears. Only a pool's own
    folder (pool_top), never the storage folder itself. At the door's start (`known`) locks without
    an identity get one; a btrfs one never at a delete, where a snapshot's folder may have been given
    another name just before. A ZFS snapshot's name is a property only root sets, so its guid
    (`zfs`: per pool folder, Kiboto's name -> ZFS name) is given at a delete too. How many locks
    were taken in now."""
    with _lock:
        locks, pools = _load_doc()
        fresh, taken, cap = locks is None, 0, time.time() + MAX_DAYS * 86400
        locks = locks or []
        pool_tops = [top for top in pool_tops if pool_top(top)]
        for top in pool_tops:
            if top not in pools and os.path.isdir(os.path.join(top, "@snapshots")):
                new = [
                    y for y in _lock_files(top, cap) if not any(_same(x, y["pool_id"], top, y["name"]) for x in locks)
                ]
                locks, taken = locks + new, taken + len(new)
                pools = [*pools, top]
                fresh = True
        given = sum(_known(locks, top, run, (zfs or {}).get(top), btrfs=known) for top in pool_tops)
        if given or fresh:
            _save(locks, pools)
        if taken:
            logger.warning("[Door] Took %d snapshot lock(s) into the door's own record", taken)
        return taken


def day_of(until: float) -> str:
    """ "12 Jan 2027": the day a lock ends, on this machine's clock."""
    t = time.localtime(until)
    return f"{t.tm_mday} {_MONTHS[t.tm_mon - 1]} {t.tm_year}"


def locked_text(name: str, until: float) -> str:
    """Why a time-locked snapshot is not deleted, in plain words."""
    return (
        f"{name} is locked until {day_of(until)}. Nobody can delete it before then through Kiboto, "
        "administrators included."
    )


def strongest(*found: dict[str, Any] | None) -> dict[str, Any] | None:
    """Of several readings of one snapshot's lock (each in the lock file's form), the one that
    holds most: a compliance lock before a governance one, then the later end. None when none."""
    good = [
        x
        for x in found
        if isinstance(x, dict)
        and str(x.get("worm_mode") or "").lower() in MODES
        and isinstance(x.get("retention_until"), (int, float))
    ]
    if not good:
        return None
    return min(good, key=lambda x: (MODES.index(str(x["worm_mode"]).lower()), -float(x["retention_until"])))


def _web_path() -> str:
    return os.path.join(config.DATA_DIR, WEB_FILE)


def _web_load() -> list[dict[str, Any]]:
    try:
        doc = json.loads(read_small_file(_web_path(), 4 << 20) or b"{}")
    except (OSError, ValueError):
        return []
    locks = doc.get("locks") if isinstance(doc, dict) else None
    return [x for x in locks or [] if _well_formed(x)]


def web_add(pool_id: str, pool_path: str, name: str, mode: str, retention_until: float) -> None:
    """The web process's record of a locked snapshot just taken (from the answer it was given)."""
    if mode not in MODES or not name:
        return
    entry: dict[str, Any] = {"pool_id": pool_id, "pool_path": pool_path, "name": name, "mode": mode}
    entry["retention_until"] = float(retention_until)
    with _lock:
        locks = [x for x in _web_load() if not _same(x, pool_id, pool_path, name)]
        atomic_write_json(_web_path(), {"locks": [*locks, entry]})


def web_lock_for(pool_id: str, pool_path: str, name: str) -> dict[str, Any] | None:
    """The web process's record of this snapshot's lock that still runs, in the lock file's form."""
    now = time.time()
    found = [x for x in _web_load() if _same(x, pool_id, pool_path, name) and x["retention_until"] > now]
    best = strongest(*({"worm_mode": x["mode"], "retention_until": x["retention_until"]} for x in found))
    return best


def web_drop(pool_id: str, pool_path: str, name: str) -> None:
    """The snapshot was deleted: its lock leaves the web process's record."""
    with _lock:
        locks = _web_load()
        if any(_same(x, pool_id, pool_path, name) for x in locks):
            atomic_write_json(_web_path(), {"locks": [x for x in locks if not _same(x, pool_id, pool_path, name)]})


def web_rename_pool(old_id: str, new_id: str, new_path: str) -> None:
    """A pool was renamed: the web process's record follows it, as root's does (rename_pool)."""
    with _lock:
        locks = _web_load()
        if not any(x.get("pool_id") == old_id for x in locks):
            return
        for x in locks:
            if x.get("pool_id") == old_id:
                x["pool_id"] = new_id
                if new_path:
                    x["pool_path"] = new_path
        atomic_write_json(_web_path(), {"locks": locks})
