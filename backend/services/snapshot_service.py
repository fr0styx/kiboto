"""Per-share snapshot schedules, file-level browse and restore (Batch 6).

Snapshots are taken by the storage platform (Btrfs/ZFS on generic Linux and ZettOS; the host
on Unraid/TrueNAS in observer mode). Scheduled snapshots are named
"<share>@auto-YYYYMMDD-HHMM", which is also the format Samba's shadow_copy2 reads for
Windows' Previous Versions. Restores copy out of the read-only snapshot, next to the
original by default, so nothing is overwritten unless asked.
"""

import contextlib
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import owned
from backend.config import DATA_DIR, logger
from backend.fsutil import ENCRYPTED_HIDDEN_NAMES, atomic_write_json, child_path, json_locked, read_json, resolve_within
from backend.ignored_errors import ignored
from backend.services import snapshot_held, snapshot_locks

SCHEDULES_FILE = os.path.join(DATA_DIR, "snapshot_schedules.json")
EVERY = {"hourly": 3600, "daily": 86400, "weekly": 7 * 86400}
AUTO_TAG = "@auto-"
NAME_FORMAT = "%Y%m%d-%H%M"
_LOCK = threading.Lock()


def _pal():
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def _default_pool_id(pal: Any) -> str:
    try:
        pools = pal.list_pools()
        if pools:
            return str(pools[0].id)
    except Exception:
        logger.debug("snapshot_service: pool list failed", exc_info=True)
    return "default"


def _pool_of(share_or_snapshot: str, pal: Any) -> str:
    """The pool a share (or one of its snapshots, "<share>@...") is on: the platform says where it
    can (a machine with several pools inside its main storage folder), else the first pool."""
    return _pool_said(share_or_snapshot, pal) or _default_pool_id(pal)


def _pool_said(share_or_snapshot: str, pal: Any) -> str:
    """The pool the platform says a share is on; "" when it can't tell."""
    share = share_or_snapshot.split("@", 1)[0]
    where = getattr(pal, "snapshot_pool_of", None)
    return str((where(share) if callable(where) and share else "") or "")


def _pool_holding(name: str, pal: Any) -> str:
    """The pool a snapshot is on. Where the platform can't tell (the root service knows no SMB or
    NFS shares), the pool that lists a snapshot of that name; else the first pool."""
    said = _pool_said(name, pal)
    if said or "@" not in name:
        return said or _default_pool_id(pal)
    try:
        for pool in pal.list_pools():
            pid = str(getattr(pool, "id", "") or "")
            if pid and any(s.get("name") == name for s in pal.list_snapshots(pid)):
                return pid
    except (OSError, RuntimeError, ValueError, KeyError):  # a pool that can't be read now: the first, as before
        logger.debug("snapshot_service: looking for %s on each pool failed", name, exc_info=True)
    return _default_pool_id(pal)


NO_SNAPSHOTS = ("ext4", "ext3", "ext2", "xfs", "vfat", "exfat", "ntfs", "ntfs3", "f2fs")


def _keeps_snapshots(share: str, pool_id: str | None) -> None:
    """A schedule for a share on a pool that keeps no snapshots (ext4) is refused when it is saved,
    not every time it runs."""
    pal = _pal()
    pid = pool_id or _pool_of(share, pal)
    try:
        listed = {str(getattr(s, "name", "") or "") for s in pal.list_shares()}
        pools = pal.list_pools() if share in listed else []
    except (OSError, RuntimeError, ValueError):
        return  # unreadable now: the run says why, as before
    if share not in listed:
        return  # a share this machine does not list is left to the run
    fs = next((str(getattr(p, "fs_type", "") or "") for p in pools if getattr(p, "id", None) == pid), "")
    if fs in NO_SNAPSHOTS:  # a kind not known here (a test pool, a new one) is left to the run
        raise ValueError(f"{share} is on {fs}, which keeps no snapshots.")


def availability(pal: Any = None) -> tuple[bool, str]:
    """Whether this host can take snapshots, and why not (REL-4)."""
    try:
        caps = (pal or _pal()).get_capabilities()
    except Exception:
        return True, ""
    if getattr(caps, "can_snapshot", True):
        return True, ""
    from backend.hardware.pal.base import storage_tools_problem

    why = storage_tools_problem()
    if why:
        return False, f"Snapshots aren't available on this host: {why}."
    return False, "Snapshots aren't available on this host: the btrfs and ZFS tools are missing."


def list_schedules() -> list[dict[str, Any]]:
    data = read_json(SCHEDULES_FILE, {})
    return list((data.get("schedules") or {}).values()) if isinstance(data, dict) else []


# What a new share gets (FEAT-02): a snapshot every hour, the last 24 kept, and one a day for 30 days
DEFAULT_SCHEDULE = {"every": "hourly", "keep": 24, "keep_daily": 30}


@json_locked(lambda *a, **k: SCHEDULES_FILE)
def save_schedule(
    share: str,
    every: str,
    keep: int,
    immutable_days: int | None = None,
    pool_id: str | None = None,
    keep_daily: int | None = None,
    time_lock_days: int | None = None,
) -> dict[str, Any]:
    """Saves a share's schedule. What the caller leaves out (None) stays as it was (SET-06): the
    form sent no daily number, so a save stored 0 days for a share that kept one a day for 30."""
    if not share or "/" in share or share.startswith(".") or "@" in share:
        raise ValueError("Pick a share by its name.")
    if share.lower().startswith(f"{HOMES}."):  # each person's private-folder snapshots (B8b)
        raise ValueError("Pick a share by its name.")
    if every not in EVERY:
        raise ValueError("Snapshots run hourly, daily or weekly.")
    ok, why = availability()
    if not ok:
        raise ValueError(why)
    _keeps_snapshots(share, pool_id)
    from backend.services.encrypted_share_state import refuse_snapshots

    refuse_snapshots(share)  # an encrypted shared folder on gocryptfs: a snapshot holds only its empty place
    keep = max(1, min(int(keep), 1000))
    lowered = False
    with _LOCK:
        data = read_json(SCHEDULES_FILE, {}) or {}
        sched = data.setdefault("schedules", {})
        old = sched.get(share, {})
        keep_daily = max(0, min(int(old.get("keep_daily", 0) if keep_daily is None else keep_daily), 3650))
        immutable_days = max(
            0, min(int(old.get("immutable_days", 0) if immutable_days is None else immutable_days), 3650)
        )
        # a time lock picked from Off / 7 / 30 / 90 (mkt-h) replaces an older lock of the folder
        if time_lock_days is not None:
            immutable_days = 0
        else:
            time_lock_days = old.get("time_lock_days")
        sched[share] = {
            "share": share,
            "every": every,
            "keep": keep,
            "keep_daily": keep_daily,
            "immutable_days": immutable_days,
            **({} if time_lock_days is None else {"time_lock_days": snapshot_locks.choice(time_lock_days)}),
            "pool_id": pool_id or old.get("pool_id"),
            "last_run": old.get("last_run", 0.0),
            "last_result": old.get("last_result", ""),
        }
        atomic_write_json(SCHEDULES_FILE, data)
        lowered = bool(old) and (keep < int(old.get("keep") or 0) or keep_daily < int(old.get("keep_daily") or 0))
    _set_previous_versions(share, True)
    if lowered:
        _prune_soon(share)
    return sched[share]


def _prune_soon(share: str) -> None:
    """Fewer to keep: the extra old snapshots go now, in the background."""

    def run() -> None:
        try:
            prune_saved(share)
        except (OSError, RuntimeError, ValueError):
            logger.warning("[Snapshots] %s: old snapshots were not pruned after keep was lowered", share, exc_info=True)

    threading.Thread(target=run, name="snapshots-prune", daemon=True).start()


def ensure_default(share: str) -> bool:
    """A new share gets snapshots on by default, where this host can take them (FEAT-02)."""
    ok, _ = availability()
    if not ok or any(s.get("share") == share for s in list_schedules()):
        return False
    can = getattr(_pal(), "share_can_snapshot", None)
    if callable(can) and not can(share):  # a share on an ext4 pool: no schedule that fails every hour
        return False
    save_schedule(share, DEFAULT_SCHEDULE["every"], DEFAULT_SCHEDULE["keep"], keep_daily=DEFAULT_SCHEDULE["keep_daily"])
    return True


@json_locked(lambda *a, **k: SCHEDULES_FILE)
def delete_schedule(share: str) -> bool:
    with _LOCK:
        data = read_json(SCHEDULES_FILE, {}) or {}
        found = data.get("schedules", {}).pop(share, None) is not None
        if found:
            atomic_write_json(SCHEDULES_FILE, data)
    if found:
        _set_previous_versions(share, False)
    return found


def drop_gone_schedules(pal: Any = None) -> list[str]:
    """At start: the schedules of shares deleted before their schedule went with them (each run
    failed every hour). A share counts as gone only when the share list could be read, does not
    name it, and its folder is on no pool; anything unreadable keeps every schedule."""
    pal = pal or _pal()
    try:
        listed = {str(getattr(s, "name", "") or "") for s in pal.list_shares()}
    except (OSError, RuntimeError, ValueError):  # the list can't be read now: nothing is judged gone
        logger.debug("snapshot_service: share list unreadable at start", exc_info=True)
        return []
    gone = []
    for sched in list_schedules():
        share = str(sched.get("share") or "")
        if not listed or not share or share in listed or share == HOMES or share.startswith(f"{HOMES}."):
            continue
        if _folder_left(share, pal, sched.get("pool_id")):
            continue  # a share with no SMB or NFS export, or one that can't be told now
        if delete_schedule(share):
            logger.warning("[Snapshots] The schedule of %s was removed: that shared folder no longer exists", share)
            gone.append(share)
    return gone


def _folder_left(share: str, pal: Any, pool_id: str | None) -> bool:
    """Whether the share's folder is still on its pool (True also when that can't be told)."""
    try:
        share_root(share, pal, pool_id)
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError):
        logger.debug("snapshot_service: %s's folder could not be looked for", share, exc_info=True)
    return True


def snapshot_name(share: str, now: float | None = None) -> str:
    # UTC: local time repeats an hour at the autumn clock change, and the server's zone can now
    # change, either of which gave duplicate or out-of-order names (NREL-15)
    return f"{share}{AUTO_TAG}{time.strftime(NAME_FORMAT, time.gmtime(now or time.time()))}"


def free_name(pal: Any, pool_id: str, name: str, now: float) -> str:
    """`name`, or when a snapshot of that name is there already (taken in the same minute: Snapshot
    now beside the schedule, which failed with a read-only error) the same with the seconds,
    "<share>@auto-YYYYMMDD-HHMMSS": it sorts, prunes and is dated like the others."""
    try:
        taken = {str(s.get("name") or "") for s in pal.list_snapshots(pool_id)}
    except (OSError, RuntimeError, ValueError, AttributeError):
        return name
    if name not in taken:
        return name
    for sec in range(time.gmtime(now).tm_sec, 60):
        if f"{name}{sec:02d}" not in taken:
            return f"{name}{sec:02d}"
    return name


HOMES = "homes"  # the schedule of the private folders: one snapshot per person's folder (B8b)


def _own_unit(path: str) -> bool:
    """A btrfs subvolume's root, or a ZFS dataset's own folder: what a snapshot can be taken of."""
    from backend.services.homes_versions import own_unit

    return own_unit(path)


def _homes(pal: Any) -> list[str]:
    """The people whose private folder is a subvolume or dataset of its own (each home is one
    snapshot: a snapshot of the folder above holds none of them). A plain folder (one made before
    it could be its own) is left out, rather than failing every hour."""
    from backend import places

    root = places.recorded("homes")
    try:
        names = sorted(os.listdir(root)) if root else []
    except OSError:
        return []
    return [
        n for n in names if not n.startswith(".") and "@" not in n and "/" not in n and _own_unit(os.path.join(root, n))
    ]


def take_homes(schedule: dict[str, Any], pal: Any = None) -> dict[str, Any]:
    """The private folders' turn: a snapshot of each person's folder, named "homes.<name>@auto-…",
    and the old ones beyond `keep` pruned, as for a share."""
    pal = pal or _pal()
    pool_id = schedule.get("pool_id") or _pool_of(HOMES, pal)
    done, failed = [], []
    for person in _homes(pal):
        share = f"{HOMES}.{person}"
        now = time.time()
        name = free_name(pal, pool_id, snapshot_name(share, now), now)
        ok, res, _pruned = _create_and_prune(pal, pool_id, share, name, schedule, {"readonly": True})
        if ok:
            done.append(person)
        else:
            failed.append(f"{person}: {res.get('error') or res.get('output') or 'not taken'}")
    return {"share": HOMES, "name": "", "ok": not failed, "taken": done, "detail": "; ".join(failed)[:200]}


def homes_snapshots() -> bool:
    """Private folders get the shared folders' default snapshots (hourly, waiting while the drives
    sleep), once: a schedule the owner removes later stays removed. True when set now."""
    from backend import places
    from backend.hardware.pal import system_disk

    homes = places.recorded("homes")
    if not homes or os.path.exists(_homes_marker()) or system_disk.on_it(homes) or not os.path.isdir(homes):
        return False
    try:
        made = ensure_default(HOMES)
    except (OSError, ValueError) as e:
        logger.warning("[Snapshots] No snapshots for the private folders: %s", e)
        return False
    if not any(s.get("share") == HOMES for s in list_schedules()):
        return False  # not possible here yet (ext4, no tools): asked again at the next start
    with open(_homes_marker(), "w", encoding="utf-8") as f:
        f.write("1\n")
    if made:
        logger.info("[Snapshots] Each private folder is snapshotted hourly from now on")
    return made


def may_restore_into(name: str, rel: str, principal: Any) -> None:
    """A file comes back out of a person's folder snapshot only for someone who may change that
    folder today (the person, or an administrator of files; never a guest, who only reads);
    PermissionError otherwise."""
    from fastapi import HTTPException

    from backend.services.path_access import check_user_path_access

    pal = _pal()
    live = _live_root(name, pal, _pool_of(name, pal))
    target = os.path.normpath(os.path.join(live, str(rel or "").lstrip("/")))
    if not (target == live or target.startswith(live + os.sep)):
        raise PermissionError("You don't have access to this folder.")
    try:
        check_user_path_access(target, principal, write=True)
    except HTTPException as e:
        if getattr(e, "error", "") == "private_folder_password":
            raise  # the page asks for the administrator's password and tries again (FM-25a)
        raise PermissionError(str(e.detail)) from None


def own_share(principal: Any) -> str:
    """The snapshot name part of this person's private folder ("homes.<folder>"), or "" when they
    have none inside the private folders (E3). Each person sees their own folder's snapshots."""
    from backend import places
    from backend.services.user_spaces import home_of

    username = str(getattr(principal, "username", "") or "")
    root = places.recorded("homes")
    if not username or not root:
        return ""
    try:
        home = os.path.normpath(home_of(username))
    except ValueError:
        return ""
    if os.path.dirname(home) != os.path.normpath(root) or not os.path.isdir(home):
        return ""
    return f"{HOMES}.{os.path.basename(home)}"


def own_snapshots(principal: Any, pal: Any = None) -> dict[str, Any]:
    """This person's private-folder snapshots, newest first (E3), and where their folder is, which
    Start's Earlier versions opens File Explorer at (D4)."""
    from backend import places

    share = own_share(principal)
    if not share:
        return {"folder": "", "path": "", "snapshots": []}
    pal = pal or _pal()
    pool_id = _pool_of(share, pal)
    mine = [
        {"name": str(s["name"]), "created_at": s.get("created_at") or s.get("created") or 0}
        for s in pal.list_snapshots(pool_id)
        if str(s.get("name", "")).startswith(f"{share}@")
    ]
    mine.sort(key=lambda s: s["name"], reverse=True)
    folder = share[len(HOMES) + 1 :]
    return {
        "folder": folder,
        "path": os.path.join(os.path.normpath(places.recorded("homes")), folder),
        "snapshots": mine,
    }


def is_own(name: str, principal: Any) -> None:
    """PermissionError unless the snapshot is one of this person's own private folder (E3)."""
    share = own_share(principal)
    if not share or not str(name).startswith(f"{share}@") or "/" in str(name):
        raise PermissionError("That is not a snapshot of your own folder.")


def _homes_marker() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "homes_snapshots_set")


def take(share: str, schedule: dict[str, Any] | None = None, pal: Any = None) -> dict[str, Any]:
    """Takes one snapshot of a share now and prunes old scheduled ones beyond `keep`."""
    pal = pal or _pal()
    # the saved schedule, the private folders' too: "Snapshot now" on their row pruned with keep 30
    # and no dailies, which deleted about three weeks of everyone's daily snapshots
    schedule = schedule or next((s for s in list_schedules() if s["share"] == share), {"keep": 30, "immutable_days": 0})
    if share == HOMES:
        return take_homes(schedule, pal)
    pool_id = schedule.get("pool_id") or _pool_of(share, pal)
    now = time.time()
    name = free_name(pal, pool_id, snapshot_name(share, now), now)
    # the folder's time lock and its pool's, the longer: a compliance lock nobody lifts early (mkt-h);
    # without one, a lock set before those choices stays what it was (governance)
    kwargs: dict[str, Any] = {"readonly": True, **snapshot_locks.lock_args(pal, pool_id, share, schedule)}
    ok, res, pruned = _create_and_prune(pal, pool_id, share, name, schedule, kwargs)
    return {
        "share": share,
        "name": name,
        "ok": ok,
        "pruned": pruned,
        "detail": res.get("output") or res.get("error") or "",
    }


def lock_for_new(pal: Any, pool_id: str, share: str) -> dict[str, Any]:
    """The time lock a snapshot of this folder taken by hand gets (its own and its pool's setting):
    {} or {"worm_mode": "compliance", "retention_days": n}. An older lock never applied to these."""
    schedule = next((s for s in list_schedules() if s.get("share") == share), None)
    if pool_id in ("", "default", "default_pool"):  # "the pool it is on": the pool's own setting counts
        pool_id = _pool_of(share, pal)
    return snapshot_locks.lock_args(pal, pool_id, share, {**(schedule or {}), "immutable_days": 0})


NO_SPACE = ("no space left", "enospc", "out of space", "disk quota exceeded")


def _created(res: dict[str, Any]) -> bool:
    return res.get("status") in ("created", "ok") or res.get("success") is True


def _no_space(res: dict[str, Any]) -> bool:
    text = " ".join(str(res.get(k) or "") for k in ("error", "output", "message")).lower()
    return any(w in text for w in NO_SPACE)


def _create_and_prune(
    pal: Any, pool_id: str, share: str, name: str, schedule: dict[str, Any], kwargs: dict[str, Any]
) -> tuple[bool, dict[str, Any], list[str]]:
    """A snapshot, then the old ones beyond what the schedule keeps pruned. On a pool that is full
    the snapshot fails, and pruning only after a good one meant the old snapshots holding the
    deleted files never went: there the old ones are pruned first and the snapshot tried once more."""
    keep, keep_daily = int(schedule.get("keep") or 30), int(schedule.get("keep_daily") or 0)
    res = pal.create_snapshot(pool_id, share, name, **kwargs)
    pruned: list[str] = []
    if not _created(res) and _no_space(res):
        pruned = prune(share, keep, pool_id, pal, keep_daily)
        logger.warning("[Snapshots] %s: the pool is full; %d old snapshots pruned first", share, len(pruned))
        if pruned:
            res = pal.create_snapshot(pool_id, share, name, **kwargs)
    ok = _created(res)
    if ok:
        pruned += prune(share, keep, pool_id, pal, keep_daily)
    return ok, res, pruned


def prune_saved(share: str, pal: Any = None) -> list[str]:
    """The old snapshots beyond what the share's saved schedule keeps go now, not at its next
    snapshot (which never comes on a full pool). For the private folders, each person's."""
    schedule = next((s for s in list_schedules() if s["share"] == share), None)
    if schedule is None:
        return []
    pal = pal or _pal()
    keep, keep_daily = int(schedule.get("keep") or 30), int(schedule.get("keep_daily") or 0)
    pool_id = schedule.get("pool_id") or _pool_of(share, pal)
    shares = [f"{HOMES}.{p}" for p in _homes(pal)] if share == HOMES else [share]
    return [n for one in shares for n in prune(one, keep, pool_id, pal, keep_daily)]


def to_keep(names: list[str], keep: int, keep_daily: int = 0) -> set[str]:
    """The newest `keep` scheduled snapshots, plus the newest of each of the last `keep_daily`
    days that have one (names are "<share>@auto-YYYYMMDD-HHMM", so they sort by time)."""
    ordered = sorted(names, reverse=True)
    kept = set(ordered[:keep])
    days: list[str] = []
    for n in ordered:
        day = n.split(AUTO_TAG, 1)[-1][:8]
        if day not in days:
            days.append(day)
            if len(days) <= keep_daily:
                kept.add(n)
    return kept


def prune(share: str, keep: int, pool_id: str, pal: Any, keep_daily: int = 0) -> list[str]:
    """The share's oldest automatic snapshots beyond what is kept go. Not while the guard has
    frozen writes: the snapshots from before an attack are the good ones, and an hourly schedule
    keeping 24 would have pruned every one of them within a day (B3-3; off-site already waits).
    After the freeze, the newest snapshot from before it stays for a while too (restore_pins)."""
    from backend.services import restore_pins
    from backend.services.ransomware_guard import frozen_on_disk, writes_frozen

    if writes_frozen() or frozen_on_disk():  # the file too: the guard object may be another process's
        logger.warning("[Snapshots] %s: writes are frozen, old snapshots are kept", share)
        return []
    auto = sorted(
        (s for s in pal.list_snapshots(pool_id) if str(s.get("name", "")).startswith(f"{share}{AUTO_TAG}")),
        key=lambda s: s["name"],
        reverse=True,
    )
    names = [s["name"] for s in auto]
    kept = to_keep(names, keep, keep_daily) | restore_pins.kept_before(
        names, lambda n: restore_pins.stamp_time(n, utc=True)
    )
    removed = []
    for s in [x for x in auto if x["name"] not in kept]:
        if s.get("is_immutable"):
            continue
        try:
            res = pal.delete_snapshot(pool_id, s["name"])
        except Exception as e:
            logger.info(f"[Snapshots] kept {s['name']}: {e}")
            continue
        if isinstance(res, dict) and (res.get("status") == "error" or res.get("success") is False):
            logger.info("[Snapshots] kept %s: %s", s["name"], res.get("message") or res.get("error") or "not deleted")
            continue  # still there: not counted as pruned
        removed.append(s["name"])
    return removed


def drives_asleep(share: str, pal: Any = None) -> bool:
    """True only when the drives under a share are known to be asleep (asked without waking them).
    A snapshot writes to the pool, so it would wake them; while they sleep nothing on the share has
    changed, so the snapshot waits until they are awake. A drive that cannot be placed counts as
    awake here: the snapshot is taken rather than skipped for good."""
    try:
        from backend.hardware import power_state
        from backend.services.rag_standby import is_backing_disk_in_standby

        pal = pal or _pal()
        where = next((s.mountpoint for s in pal.list_shares() if s.name == share and s.mountpoint), "")
        if not where and (share == HOMES or share.startswith(f"{HOMES}.")):  # the private folders (B8b)
            from backend import places

            where = places.recorded("homes")
        return bool(where) and bool(is_backing_disk_in_standby(where, unknown=power_state.CHECK))
    except (ImportError, OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Snapshots] standby check for %s failed", share, exc_info=True)
        return False


@json_locked(lambda *a, **k: SCHEDULES_FILE)
def run_due(now: float | None = None, pal: Any = None) -> list[dict[str, Any]]:
    """Called by the scheduler every minute: takes the snapshots that are due. One whose drives are
    asleep waits (it stays due), so a schedule never wakes them (B6)."""
    now = now or time.time()
    done = []
    for s in list_schedules():
        if now - float(s.get("last_run") or 0) < EVERY.get(s.get("every", "daily"), 86400):
            continue
        if drives_asleep(s["share"], pal):
            continue
        try:
            res = take(s["share"], s, pal=pal)
        except Exception as e:
            res = {"share": s["share"], "ok": False, "detail": str(e)[:200]}
        _note_result(s["share"], res, now)
        done.append(res)
    if any(r.get("ok") for r in done):  # the drives are awake now: what locked snapshots hold is read
        try:
            snapshot_locks.measure(pal or _pal())
        except (OSError, RuntimeError, ValueError):
            logger.warning("[Snapshots] what the locked snapshots hold was not measured", exc_info=True)
    return done


@json_locked(lambda *a, **k: SCHEDULES_FILE)
def _note_result(share: str, res: dict[str, Any], now: float | None = None) -> None:
    """A schedule's last result (and, for a scheduled run, when it ran). The lock is re-entrant: run_due holds it already."""
    with _LOCK:
        data = read_json(SCHEDULES_FILE, {}) or {}
        cur = data.get("schedules", {}).get(share)
        if cur is not None:
            if now is not None:
                cur["last_run"] = now
            cur["last_result"] = "ok" if res.get("ok") else f"failed: {res.get('detail', '')}"[:200]
            atomic_write_json(SCHEDULES_FILE, data)


def take_now(share: str, pal: Any = None) -> dict[str, Any]:
    """Run now on a schedule's row: one snapshot now, and its result stored as the schedule's last
    one, so an error from before does not stay on the row after a good run. When the schedule runs
    next is not changed."""
    try:
        res = take(share, pal=pal)
    except (OSError, RuntimeError, ValueError) as e:
        _note_result(share, {"ok": False, "detail": str(e)[:200]})
        raise
    if share == HOMES and res.get("ok") and not res.get("taken"):  # nothing was taken: not "taken"
        res = {**res, "ok": False, "detail": NONE_OF_THE_HOMES}
    _note_result(share, res)
    return res


# "Snapshot now" on the private folders when none is a subvolume or dataset of its own (_homes)
NONE_OF_THE_HOMES = (
    "None was taken: no private folder here is a subvolume or dataset of its own, so none can have snapshots."
)


# --- browse and restore -------------------------------------------------------
def _snapshot(name: str, pal: Any, pool_id: str | None = None) -> dict[str, Any]:
    pool_id = pool_id or _pool_holding(name, pal)
    snap = next((s for s in pal.list_snapshots(pool_id) if s.get("name") == name), None)
    if not snap or not snap.get("path"):
        raise FileNotFoundError("No such snapshot.")
    readable = getattr(pal, "readable_snapshot_path", None)
    if callable(readable):  # a ZFS snapshot inside a container is read through a mount of its own
        snap = {**snap, "path": readable(snap)}
    return snap


def _live_root(name: str, pal: Any, pool_id: str) -> str:
    """Where a snapshot's files live today: the share for "<share>@...", else the pool."""
    if "@" in name:
        share = name.split("@", 1)[0]
        if share.startswith(f"{HOMES}."):  # one person's private folder (B8b)
            from backend import places

            home = child_path(places.recorded("homes") or "/nonexistent", share[len(HOMES) + 1 :])
            if os.path.isdir(home):
                return home
            raise FileNotFoundError("The private folder this snapshot belongs to no longer exists.")
        try:
            for sh in pal.list_shares():
                if sh.name == share and getattr(sh, "mountpoint", ""):
                    return str(sh.mountpoint)
        except Exception:
            logger.debug("snapshot_service: share lookup failed", exc_info=True)
        pool = pal.get_pool_path(pool_id)
        # one folder name inside the pool: a snapshot named "..@x" must not make the pool the share
        for cand in (child_path(os.path.join(pool, "@shares"), share), child_path(pool, share)):
            if os.path.isdir(cand):
                return cand
        raise FileNotFoundError("The share this snapshot belongs to no longer exists.")
    return pal.get_pool_path(pool_id)


def _through_door() -> bool:
    """On Kiboto OS a snapshot's folders are read and restored by the root service: people's private
    folders belong to their own system accounts, which Kiboto's web user cannot open."""
    from backend import door, runtime

    return runtime.without_root() and door.available()


def _door(op: str, **args: Any) -> Any:
    from backend import door

    try:
        return door.call(op, **args)
    except door.DoorError as e:
        raise e.as_error() from None


def listing_here(name: str, rel: str = "", pool_id: str = "", pal: Any = None) -> dict[str, Any]:
    """A folder of a snapshot as it is, every entry (the root service's operation "snapshots.list")."""
    pal = pal or _pal()
    snap = _snapshot(name, pal, pool_id or None)
    root = os.path.realpath(snap["path"])
    target = resolve_within(os.path.join(root, (rel or "").lstrip("/")), root)
    if target is None or not os.path.isdir(target):
        raise FileNotFoundError("No such folder in this snapshot.")
    entries = []
    with _scan(root, target) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            entries.append(
                {"name": e.name, "is_dir": e.is_dir(follow_symlinks=False), "size": st.st_size, "mtime": st.st_mtime}
            )
    entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    inside = os.path.relpath(target, root).replace(os.sep, "/")
    return {"path": "" if inside == "." else inside, "entries": entries}


@contextlib.contextmanager
def _scan(root: str, target: str) -> Any:
    """The entries of `target` in the snapshot `root`; in the host door through the held snapshot."""
    if not snapshot_held.active():
        with os.scandir(target) as it:
            yield it
        return
    from backend.services.dir_fds import open_dir_nofollow

    held = snapshot_held.pin(root, snapshot=True)
    try:
        fd = open_dir_nofollow(held, os.path.relpath(target, root))  # from the held fd, not its link
    finally:
        os.close(held)
    try:
        with os.scandir(fd) as it:
            yield it
    finally:
        os.close(fd)


def browse(
    name: str, rel: str = "", pal: Any = None, pool_id: str | None = None, principal: Any = None
) -> dict[str, Any]:
    """A folder of a snapshot. With a principal, only what that person may open today is listed
    (REL-23): a snapshot is no back door to someone else's folder."""
    if pal is None and _through_door():
        listing = _door("snapshots.list", name=name, rel=rel or "", pool_id=pool_id or _pool_said(name, _pal()))
    else:
        listing = listing_here(name, rel, pool_id or "", pal=pal)
    entries = listing["entries"]
    if principal is not None:
        from fastapi import HTTPException

        from backend.services.path_access import check_user_path_access, user_can_access_path

        pal = pal or _pal()
        here = os.path.join(_live_root(name, pal, pool_id or _pool_of(name, pal)), listing["path"])
        try:
            check_user_path_access(here, principal, allow_list=True)
        except HTTPException as e:
            if getattr(e, "error", "") == "private_folder_password":
                raise  # the page asks for the administrator's password and tries again (FM-25a)
            raise PermissionError("You don't have access to this folder.") from None
        entries = [
            e for e in entries if user_can_access_path(os.path.join(here, e["name"]), principal, allow_list=e["is_dir"])
        ]
    return {"snapshot": name, "path": listing["path"], "entries": entries[:5000]}


def restore(
    name: str, rel: str, overwrite: bool = False, pal: Any = None, pool_id: str | None = None
) -> dict[str, Any]:
    """Copies a file or folder out of a snapshot. By default it lands beside the original as
    "<name> (restored YYYY-MM-DD HHMM)"; overwrite=True replaces the current version."""
    if pal is None and _through_door():
        pool_id = pool_id or _pool_said(name, _pal())  # the root service knows no SMB or NFS shares
        return _door("snapshots.restore", name=name, rel=rel, overwrite=bool(overwrite), pool_id=pool_id)
    return restore_here(name, rel, overwrite, pool_id or "", pal=pal)


def restore_here(name: str, rel: str, overwrite: bool = False, pool_id: str = "", pal: Any = None) -> dict[str, Any]:
    """restore's own work (the root service's operation "snapshots.restore" on Kiboto OS)."""
    pal = pal or _pal()
    pool_id = pool_id or _pool_holding(name, pal)
    snap = _snapshot(name, pal, pool_id)
    src_root = os.path.realpath(snap["path"])
    src = resolve_within(os.path.join(src_root, rel.lstrip("/")), src_root)
    if not rel.strip("/") or src is None or not os.path.lexists(src):
        raise FileNotFoundError("No such file in this snapshot.")
    live_root = os.path.realpath(_live_root(name, pal, pool_id))
    dest = resolve_within(os.path.join(live_root, rel.lstrip("/")), live_root)
    if dest is None:
        raise PermissionError("That path is outside the share.")
    if os.path.lexists(dest) and not overwrite:
        stem, ext = os.path.splitext(dest) if os.path.isfile(src) else (dest, "")
        dest = f"{stem} (restored {time.strftime('%Y-%m-%d %H%M')}){ext}"
    if snapshot_held.active():
        _restore_held(src_root, src, live_root, dest, overwrite)
        return {"restored": os.path.relpath(dest, live_root).replace(os.sep, "/"), "overwrote": overwrite}
    _parents_as_they_were(os.path.dirname(dest), live_root, src_root)
    if overwrite and os.path.lexists(dest):
        from backend.services.fs_transfer import replace_with_copy

        replace_with_copy(src, dest)  # the current version goes to the Recycle Bin (REL-14)
    elif os.path.isdir(src) and not os.path.islink(src):
        shutil.copytree(src, dest, symlinks=True)
        owned.like_source(src, dest)  # as it was in the snapshot: its owners too, not root's
    else:
        shutil.copy2(src, dest, follow_symlinks=False)
        owned.like_source(src, dest)
    return {"restored": os.path.relpath(dest, live_root).replace(os.sep, "/"), "overwrote": overwrite}


def _restore_held(src_root: str, src: str, live_root: str, dest: str, overwrite: bool) -> None:
    """restore's work in the host door (snapshot_held): read through the held snapshot, made whole
    in a folder only root may enter, then renamed into place in the held folder it goes in."""
    sfd, lfd = snapshot_held.pin(src_root, snapshot=True), -1
    try:
        lfd = snapshot_held.pin(live_root)
        *parents, leaf = os.path.relpath(dest, live_root).split(os.sep)
        pfd = snapshot_held.open_parents(lfd, live_root, parents, src_root)
        try:
            with snapshot_held.stage(pfd, ".kiboto-restore-") as (stage, stfd):
                was = snapshot_held.at(sfd, src_root, os.path.relpath(src, src_root))
                snapshot_held.copy_in(was, stfd, os.path.join(os.path.dirname(dest), stage), leaf)
                if overwrite and snapshot_held.there(pfd, leaf):
                    from backend.services.fs_transfer import set_aside

                    set_aside(dest)  # the current version goes to the Recycle Bin (REL-14)
                os.rename(leaf, leaf, src_dir_fd=stfd, dst_dir_fd=pfd)
        finally:
            os.close(pfd)
    finally:
        os.close(sfd)
        if lfd >= 0:
            os.close(lfd)
    owned.like_source(src, dest)  # as it was in the snapshot: its owners too, not root's


def _parents_as_they_were(folder: str, live_root: str, src_root: str) -> None:
    """Makes the folders a restored file goes into; one that is gone gets the owner and rights it
    had in the snapshot (a person's deleted private folder comes back private, not open to all)."""
    missing = []
    here = folder
    while here.startswith(live_root + os.sep) and not os.path.isdir(here):
        missing.append(here)
        here = os.path.dirname(here)
    owned.make_dirs(folder)
    for made in reversed(missing):  # from the top down: a folder's owner first, then what is in it
        was = os.path.join(src_root, os.path.relpath(made, live_root))
        if os.path.isdir(was) and not os.path.islink(was):
            owned.like_source(was, made)


# Never deleted or replaced by a rollback (NREL-7): the Recycle Bin, and the encrypted folders'
# store, whose files only make sense with the key they were written with
KEEP_ON_ROLLBACK = (".RecycleBin", *ENCRYPTED_HIDDEN_NAMES)


def _tree_size(path: str) -> int:
    if not os.path.isdir(path) or os.path.islink(path):
        return os.lstat(path).st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                continue
    return total


def _gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB"


def _refuse_open_encrypted(share: str) -> None:
    """An encrypted folder of this share that is open now: its files sit under a live mount."""
    from backend.services import encrypted_folders

    open_now = [f["name"] for f in encrypted_folders.listing() if f.get("share") == share and f.get("unlocked")]
    if open_now:
        raise RuntimeError(
            f"Lock the encrypted folders in this share first ({', '.join(open_now)}); nothing was changed."
        )


def _rollback_checks(share: str, src_root: str, live_root: str, wanted: list[str], need_room: bool = True) -> None:
    """Refuses a rollback that would do harm (NREL-7): with an encrypted folder of this share open
    (its files would be deleted under the open folder), or, when it copies, with less free space
    than the copy needs (the snapshot of the current state keeps the old data)."""
    _refuse_open_encrypted(share)
    if not need_room:
        return
    need = sum(_tree_size(os.path.join(src_root, e)) for e in wanted)
    free = shutil.disk_usage(live_root).free
    if need > free:
        raise RuntimeError(
            f"Not enough free space: the rollback copies {_gb(need)} back and {_gb(free)} is free; nothing was changed."
        )


ROLLBACK_STAGE = ".rollback-"  # the hidden copy of the snapshot, made before it takes the share's place
BEFORE_ROLLBACK = ".before-rollback-"  # the share's files as they were, kept after a rollback by copy


def _make_stage(live_root: str) -> tuple[str, bool]:
    """A new hidden folder for the copy of the snapshot, on the share's filesystem: beside the share
    when the share is not mounted on its own (then one rename swaps it in), else inside it (a ZFS
    dataset: its entries are swapped in by renames). Returns it and whether it is beside."""
    from backend.hardware.pal.generic_linux import is_mount_point

    parent, base = os.path.split(live_root.rstrip(os.sep))
    beside = not is_mount_point(live_root) and os.access(parent, os.W_OK)
    where = os.path.join(parent, f".{base}") if beside else os.path.join(live_root, ".kiboto")
    stage = f"{where}{ROLLBACK_STAGE}{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"
    os.mkdir(stage, 0o700)
    return stage, beside


def _copy_into(stage: str, src_root: str, wanted: list[str], progress: Callable[[int, int], Any]) -> None:
    for i, entry in enumerate(wanted, start=1):
        src, dest = os.path.join(src_root, entry), os.path.join(stage, entry)
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dest, symlinks=True)
        else:
            shutil.copy2(src, dest, follow_symlinks=False)
        owned.like_source(src, dest)
        progress(i, len(wanted))


def _like_the_share(stage: str, live_root: str) -> None:
    """The copy's own folder gets the share folder's rights and owner (it takes its place)."""
    shutil.copystat(live_root, stage, follow_symlinks=False)
    st = os.lstat(live_root)
    if os.geteuid() == 0:
        os.lchown(stage, st.st_uid, st.st_gid)


def _swap_beside(stage: str, live_root: str) -> str:
    """The copy takes the share's place in one rename, once the share's folder is renamed aside
    (kept). The Recycle Bin and the encrypted folders' store move into the copy first. On a
    failure everything goes back. Returns the kept folder."""
    _like_the_share(stage, live_root)
    old = f"{live_root}{BEFORE_ROLLBACK}{time.strftime('%Y%m%d-%H%M%S')}"
    while os.path.lexists(old):
        old += "-1"
    moved: list[str] = []
    try:
        for name in KEEP_ON_ROLLBACK:
            if os.path.lexists(os.path.join(live_root, name)):
                os.rename(os.path.join(live_root, name), os.path.join(stage, name))
                moved.append(name)
        os.rename(live_root, old)
        try:
            os.rename(stage, live_root)
        except OSError:
            os.rename(old, live_root)
            raise
    except OSError:
        for name in moved:
            with contextlib.suppress(OSError):
                os.rename(os.path.join(stage, name), os.path.join(live_root, name))
        raise
    return old


def _drop_stage(stage: str) -> None:
    """The copy that was not swapped in goes, unless something kept (the Recycle Bin) is still in it."""
    if not os.path.lexists(stage):
        return  # swapped in
    left = [n for n in KEEP_ON_ROLLBACK if os.path.lexists(os.path.join(stage, n))]
    if left:
        logger.error("[Snapshots] %s still holds %s: it is left in place", stage, ", ".join(left))
        return
    shutil.rmtree(stage, ignore_errors=True)


def _rollback_copy(
    share: str, src_root: str, live_root: str, wanted: list[str], run: Any, progress: Callable[[int, int], Any]
) -> dict:
    """The snapshot is copied whole into a hidden folder on the share's filesystem first; only then,
    with the share's apps stopped and Samba and NFS closed (share_quiet), is it swapped in by
    renames. A stop half-way (no room, a read error) leaves the share as it was. The share's files
    as they were are kept beside it (or hidden inside it), never deleted here."""
    from backend.services import folder_swap, share_quiet

    if snapshot_held.active():
        return _rollback_held(share, src_root, live_root, wanted, run, progress)
    stage, beside = _make_stage(live_root)
    try:
        _copy_into(stage, src_root, wanted, progress)
        with share_quiet.quiet_share(share, live_root, run):
            if beside:
                kept = _swap_beside(stage, live_root)
            else:
                kept = folder_swap.swap_entries(stage, live_root, BEFORE_ROLLBACK, skip=(*KEEP_ON_ROLLBACK, ".zfs"))
    finally:
        _drop_stage(stage)
    _note_kept(share, kept)
    return {"restored": len(wanted), "kept": kept, "detail": _rollback_note(share, kept)}


def _rollback_held(
    share: str, src_root: str, live_root: str, wanted: list[str], run: Any, progress: Callable[[int, int], Any]
) -> dict:
    """_rollback_copy in the host door (snapshot_held): the snapshot read through its held folder,
    copied into a folder only root may enter, swapped in by renames in held folders."""
    from backend.hardware.pal.generic_linux import is_mount_point
    from backend.services import folder_swap, share_quiet

    sfd, lfd, pfd = snapshot_held.pin(src_root, snapshot=True), -1, -1
    try:
        lfd = snapshot_held.pin(live_root)
        parent, base = os.path.split(live_root.rstrip(os.sep))
        beside = not is_mount_point(live_root) and os.access(parent, os.W_OK)
        pfd = owned._open_folder(parent) if beside else os.dup(lfd)
        where, prefix = (parent, f".{base}{ROLLBACK_STAGE}") if beside else (live_root, f".kiboto{ROLLBACK_STAGE}")
        with snapshot_held.stage(pfd, prefix, keep=KEEP_ON_ROLLBACK) as (stage, stfd):
            real = os.path.join(where, stage)
            for i, entry in enumerate(wanted, start=1):
                snapshot_held.copy_in(snapshot_held.at(sfd, src_root, entry), stfd, real, entry)
                owned.like_source(os.path.join(src_root, entry), os.path.join(real, entry))
                progress(i, len(wanted))
            with share_quiet.quiet_share(share, live_root, run):
                if beside:
                    kept = os.path.join(parent, _swap_held(pfd, base, lfd, live_root, stage, stfd))
                else:
                    held_kept = folder_swap.swap_entries(
                        snapshot_held.at(stfd, real),
                        snapshot_held.at(lfd, live_root),
                        BEFORE_ROLLBACK,
                        skip=(stage, *KEEP_ON_ROLLBACK, ".zfs"),
                        inside=True,
                    )
                    kept = os.path.join(live_root, os.path.basename(held_kept)) if held_kept else ""
    finally:
        for fd in (sfd, lfd, pfd):
            if fd >= 0:
                os.close(fd)
    _note_kept(share, kept)
    return {"restored": len(wanted), "kept": kept, "detail": _rollback_note(share, kept)}


def _swap_held(parent: int, base: str, live: int, live_root: str, stage: str, held_stage: int) -> str:
    """_swap_beside by names in the held parent folder, never by a path. Returns the kept name."""
    shutil.copystat(
        snapshot_held.at(live, live_root), snapshot_held.at(held_stage, os.path.join(os.path.dirname(live_root), stage))
    )
    st = os.fstat(live)
    if os.geteuid() == 0:
        os.fchown(held_stage, st.st_uid, st.st_gid)
    old = f"{base}{BEFORE_ROLLBACK}{time.strftime('%Y%m%d-%H%M%S')}"
    while snapshot_held.there(parent, old):
        old += "-1"
    moved: list[str] = []
    try:
        for name in KEEP_ON_ROLLBACK:
            if snapshot_held.there(live, name):
                os.rename(name, name, src_dir_fd=live, dst_dir_fd=held_stage)
                moved.append(name)
        os.rename(base, old, src_dir_fd=parent, dst_dir_fd=parent)
        try:
            os.rename(stage, base, src_dir_fd=parent, dst_dir_fd=parent)
        except OSError:
            os.rename(old, base, src_dir_fd=parent, dst_dir_fd=parent)
            raise
    except OSError:
        for name in moved:
            with contextlib.suppress(OSError):
                os.rename(name, name, src_dir_fd=held_stage, dst_dir_fd=live)
        raise
    return old


def _rollback_note(share: str, kept: str) -> str:
    if not kept:
        return f"{share} is rolled back."
    return (
        f"{share} is rolled back. Its files as they were just before are kept in {kept}; "
        "delete that folder once you have checked the share."
    )


def _note_kept(share: str, kept: str) -> None:
    if not kept:
        return
    logger.warning("[Snapshots] %s: the files from before the rollback are kept in %s", share, kept)
    try:
        from backend.state import add_event

        add_event("info", "Snapshots", _rollback_note(share, kept))
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        ignored("snapshots.rollback_kept_event")  # the job and the log still say where it is


def _rollback_job(
    job_id: str, share: str, name: str, src_root: str, live_root: str, wanted: list[str], run: Any
) -> None:
    from backend.services.jobs import job_manager

    def progress(done: int, total: int) -> None:
        job_manager.update(job_id, percent=round(95.0 * done / max(1, total), 1), detail=f"{done} of {total}")

    try:
        res = _rollback_copy(share, src_root, live_root, wanted, run, progress)
    except (OSError, RuntimeError) as e:  # shutil.Error is an OSError, NotQuiet a RuntimeError
        logger.error("[Snapshots] rolling %s back to %s stopped: %s", share, name, e)
        job_manager.finish(job_id, "error", str(e))
        return
    logger.warning("[Snapshots] %s rolled back to %s", share, name)
    _list_kept(res.get("kept"), "rollback", share)
    job_manager.update(job_id, percent=100.0, detail=res["detail"])
    job_manager.finish(job_id)


def _list_kept(kept: Any, origin: str, share: str) -> None:
    """A folder kept by a rollback or a conversion, listed in Storage's kept copies (ST-11). Done by
    the web process, also for the root service's work (from its answer): root never writes the list."""
    if kept and isinstance(kept, str):
        from backend.services import kept_copies

        kept_copies.note(kept, origin, share)


def _take_safety(pal: Any, pool_id: str, share: str, safety: str) -> None:
    """The snapshot of how the share is now, taken before a rollback changes anything."""
    res = pal.create_snapshot(pool_id, share, safety, readonly=True)
    if not (res.get("status") in ("created", "ok") or res.get("success") is True):
        raise RuntimeError("The snapshot of the current state could not be taken, so nothing was changed.")


def _safety_name(share: str) -> str:
    """The snapshot of how a share is just before a rollback."""
    return f"{share}@before-rollback-{time.strftime(NAME_FORMAT, time.gmtime())}"


def rollback(
    name: str,
    pal: Any = None,
    pool_id: str | None = None,
    owner: str | None = None,
    background: bool = False,
    safety: str = "",
) -> dict[str, Any]:
    """Puts a whole share back as it was in one of its snapshots (FEAT-02). A snapshot of how the
    share is now ("<share>@before-rollback-<time>") is taken first, so the rollback can itself be
    undone; without it nothing is changed. The Recycle Bin and encrypted folders stay as they are,
    and it refuses with an encrypted folder open or too little free space for one whole copy
    (NREL-7). A share that can't take the snapshot by a swap gets a copy made aside first, then
    swapped in (_rollback_copy); its files from before are kept. background=True copies in a job (the Jobs centre shows its progress) and returns its id. On Kiboto OS the root
    service does the work (snapshots.rollback): the share's folders belong to people's accounts."""
    if "@" not in name:
        raise ValueError("Only one of a share's own snapshots can roll that share back.")
    if name.split("@", 1)[0] == HOMES or name.startswith(f"{HOMES}."):
        # a person's whole folder is not put back in one go: files and folders come back by Restore
        raise ValueError("A private folder is not rolled back as a whole; restore its files and folders instead.")
    if pal is None and _through_door():
        safety = _safety_name(name.split("@", 1)[0])
        args = {"name": name, "pool_id": pool_id or _pool_said(name, _pal()), "safety": safety}
        if not background:
            return dict(_door("snapshots.rollback", **args))
        return {
            **_in_a_job("rollback", name, owner, lambda: _door("snapshots.rollback", **args)),
            "safety_snapshot": safety,
        }
    pal = pal or _pal()
    pool_id = pool_id or _pool_holding(name, pal)
    snap = _snapshot(name, pal, pool_id)
    share = name.split("@", 1)[0]
    src_root = os.path.realpath(snap["path"])
    live_root = os.path.realpath(_live_root(name, pal, pool_id))
    if snapshot_held.active():  # both inside a pool mounted now, never where a record says
        os.close(snapshot_held.pin(src_root, snapshot=True))
        os.close(snapshot_held.pin(live_root))
    wanted = sorted(e for e in os.listdir(src_root) if e not in KEEP_ON_ROLLBACK)
    if not wanted and any(e not in KEEP_ON_ROLLBACK for e in os.listdir(live_root)):
        # a snapshot that can't be read looks empty: never take that for "the share was empty"
        raise RuntimeError(
            "This snapshot reads as empty while the share has files, so nothing was changed. "
            "Restore files from it one by one, or delete the files yourself if the share really was empty then."
        )
    # a share that is a btrfs subvolume gets the snapshot swapped in: no copy, no room needed
    swap = bool(getattr(pal, "can_swap_in", None) and pal.can_swap_in(live_root, src_root))
    safety = safety or _safety_name(share)
    out = {"share": share, "snapshot": name, "safety_snapshot": safety}
    if swap:
        # the swap renames the share's subvolume away and removes it, so nothing may still write
        # into it: its apps stop and Samba and NFS close before the snapshot of the current state,
        # which then holds every write. An app that can't be stopped: the copy below instead.
        # (a copy would need them stopped for its own swap too: an app that can't be stopped
        # refuses the rollback, NotQuiet, with nothing changed)
        from backend.services import share_quiet

        with share_quiet.quiet_share(share, live_root, share_quiet.runner_of(pal)):
            _rollback_checks(share, src_root, live_root, wanted, need_room=False)
            _take_safety(pal, pool_id, share, safety)
            pal.swap_in_snapshot(live_root, src_root, KEEP_ON_ROLLBACK)
        logger.warning("[Snapshots] %s rolled back to %s by a swap; the state before is %s", share, name, safety)
        return {**out, "method": "swap"}
    from backend.services.share_quiet import runner_of

    _rollback_checks(share, src_root, live_root, wanted, need_room=True)  # room for one whole copy
    _take_safety(pal, pool_id, share, safety)
    if background:
        from backend.services.jobs import job_manager

        job = job_manager.register(
            "rollback",
            f"Roll {share} back to {name}",
            owner=owner,
            title_id="jobs.t.rollback",
            title_params={"share": share},
        )
        args = (job.id, share, name, src_root, live_root, wanted, runner_of(pal))
        threading.Thread(target=_rollback_job, args=args, daemon=True, name="snapshot-rollback").start()
        return {**out, "job_id": job.id}
    res = _rollback_copy(share, src_root, live_root, wanted, runner_of(pal), lambda done, total: None)
    logger.warning("[Snapshots] %s rolled back to %s; the state before is %s", share, name, safety)
    return {**out, **res}


def rollback_here(name: str, pool_id: str = "", safety: str = "") -> dict[str, Any]:
    """rollback's own work, all of it now (the root service's operation "snapshots.rollback"). The
    web process names the snapshot taken first, so it can say so before the work ends; the name is
    only ever "<share>@before-rollback-<time>"."""
    share = name.split("@", 1)[0]
    if safety and not re.fullmatch(re.escape(share) + r"@before-rollback-\d{8}-\d{4}", safety):
        raise ValueError("The snapshot taken before a rollback is named after the share and the time.")
    return rollback(name, pal=_pal(), pool_id=pool_id or None, safety=safety)


def _in_a_job(kind: str, name: str, owner: str | None, work: Callable[[], Any]) -> dict[str, Any]:
    """A rollback or a conversion the root service does, followed in the Jobs centre."""
    from backend.services.jobs import job_manager

    share = name.split("@", 1)[0]
    title = f"Roll {share} back to {name}" if kind == "rollback" else f"Make {share} snapshot-ready"
    job = job_manager.register(kind, title, owner=owner, title_id=f"jobs.t.{kind}", title_params={"share": share})

    def run() -> None:
        try:
            res = work()
        except (OSError, RuntimeError, ValueError) as e:  # a DoorError is a RuntimeError
            logger.error("[Snapshots] %s of %s stopped: %s", kind, name, e)
            job_manager.finish(job.id, "error", str(e))
            return
        if isinstance(res, dict) and res.get("detail"):
            job_manager.update(job.id, detail=str(res["detail"]))  # where the old folder is kept
        if isinstance(res, dict):
            _list_kept(res.get("kept"), "rollback" if kind == "rollback" else "subvolume", share)
        logger.warning("[Snapshots] %s of %s done by the root service", kind, name)
        job_manager.finish(job.id)

    threading.Thread(target=run, daemon=True, name=f"snapshot-{kind}").start()
    out: dict[str, Any] = {"share": share, "job_id": job.id}
    if kind == "rollback":
        out["snapshot"] = name
    return out


def share_root(share: str, pal: Any = None, pool_id: str | None = None) -> str:
    """Where a share's files are."""
    pal = pal or _pal()
    return os.path.realpath(_live_root(f"{share}@", pal, pool_id or _pool_of(share, pal)))


def convertible(pal: Any = None) -> list[str]:
    """Scheduled shares whose snapshots can't work yet: plain folders on a btrfs or ZFS pool, which
    can be made subvolumes or datasets (NREL-5)."""
    pal = pal or _pal()
    if not hasattr(pal, "can_convert"):
        return []
    out = []
    for s in list_schedules():
        try:
            if pal.can_convert(share_root(s["share"], pal)):
                out.append(s["share"])
        except (FileNotFoundError, OSError):
            continue
    return out


def _kept_note(share: str, old: str) -> str:
    return (
        f"{share} is snapshot-ready. Its files as they were before are kept in {old}; "
        "delete that folder once you have checked the share."
    )


def _convert_quietly(share: str, root: str, pal: Any) -> str:
    """The conversion with nobody writing to the share (share_quiet: its apps stopped, Samba and NFS
    closed, the folder held read-only while it is copied). The old folder is kept, never removed
    here: whatever reached it after all is in it. Returns where it is."""
    from backend.services import share_quiet

    with share_quiet.quiet_share(share, root, share_quiet.runner_of(pal), freeze=True) as q:
        old = pal.convert_to_subvolume(root, before_swap=q.thaw)
    made = "dataset" if ".before-dataset-" in os.path.basename(old) else "subvolume"  # ZFS keeps it so named
    logger.warning("[Snapshots] %s is a %s now; its old folder is kept as %s", share, made, old)
    try:
        from backend.state import add_event

        add_event("info", "Snapshots", _kept_note(share, old))
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        ignored("snapshots.kept_folder_event")  # the job and the log still say where it is
    return old


def _convert_job(job_id: str, share: str, root: str, pal: Any) -> None:
    from backend.services.jobs import job_manager

    try:
        job_manager.update(job_id, detail="Moving the files into a subvolume or dataset")
        old = _convert_quietly(share, root, pal)
    except (OSError, RuntimeError) as e:
        logger.error("[Snapshots] making %s a subvolume stopped: %s", share, e)
        job_manager.finish(job_id, "error", str(e))
        return
    _list_kept(old, "subvolume", share)
    job_manager.update(job_id, percent=100.0, detail=_kept_note(share, old))
    job_manager.finish(job_id)


def convert(share: str, pal: Any = None, owner: str | None = None) -> dict[str, Any]:
    """Makes a share that is a plain folder a btrfs subvolume or a ZFS dataset, so its snapshots
    work (NREL-5); the work runs as a job, by the root service on Kiboto OS (snapshots.convert)."""
    through_door = pal is None and _through_door()
    pal = pal or _pal()
    root = share_root(share, pal)
    if not (hasattr(pal, "convert_to_subvolume") and pal.can_convert(root)):
        raise ValueError(
            "This share can't be made snapshot-ready here: it is ready already, or the pool is neither btrfs nor ZFS."
        )
    _refuse_open_encrypted(share)
    if through_door:
        return _in_a_job("convert", share, owner, lambda: _door("snapshots.convert", share=share))
    from backend.services.jobs import job_manager

    job = job_manager.register(
        "convert", f"Make {share} snapshot-ready", owner=owner, title_id="jobs.t.convert", title_params={"share": share}
    )
    threading.Thread(target=_convert_job, args=(job.id, share, root, pal), daemon=True, name="share-convert").start()
    return {"share": share, "job_id": job.id}


def convert_here(share: str) -> dict[str, Any]:
    """convert's own work, now (the root service's operation "snapshots.convert"): the share is
    looked up and checked again here, then made a subvolume or dataset; the old folder is kept."""
    pal: Any = _pal()  # can_convert and convert_to_subvolume exist on the adapters that convert
    root = share_root(share, pal)
    if snapshot_held.active():
        os.close(snapshot_held.pin(root))  # inside a pool mounted now, never a system folder
    if not (hasattr(pal, "convert_to_subvolume") and pal.can_convert(root)):
        raise ValueError("This share can't be made snapshot-ready here.")
    old = _convert_quietly(share, root, pal)
    return {"share": share, "kept": old, "detail": _kept_note(share, old)}


def _set_previous_versions(share: str, on: bool) -> None:
    """Windows' Previous Versions for this share, when Kiboto manages its Samba config."""
    try:
        from backend.services.samba_engine import get_samba_engine

        eng = get_samba_engine()
        cfg = eng.get_share(share)
        if cfg is None or cfg.previous_versions == on:
            return
        cfg.previous_versions = on
        eng.add_or_update_share(cfg)
    except Exception:
        logger.debug("snapshot_service: Samba previous versions not updated", exc_info=True)
