"""
Corruption checks and nightly copies of the Kiboto data folder (REL-2).

At start, before anything opens them, every database in the data folder gets a
`PRAGMA quick_check`. A damaged one is moved aside (name.db.corrupt-<time>) and
replaced by the newest copy from a snapshot that passes the same check; without
one, the app recreates it empty and says so. The AI search index is skipped: it is
large and can be rebuilt.

A daily snapshot (data/backups/daily, the newest seven kept) gives those checks,
and people, something recent to go back to.
"""

import logging
import os
import shutil
import time
from typing import Any

from backend.services.data_snapshot import DAILY_SUBDIR as DAILY_SUBDIR

logger = logging.getLogger("Kiboto")

SKIP_DBS = ("rag_index.db",)
DAILY_KEEP = 7
DAILY_EVERY_SECS = 24 * 3600
CHECK_EVERY_SECS = 3600


# What SQLite says only about a damaged file; anything else (permissions, a slow or failing disk,
# a lock) means it couldn't be read, and then nothing is moved or replaced (NREL-9)
DAMAGED_WORDS = ("malformed", "not a database", "disk image")


def _db_ok(path: str) -> bool:
    """True if SQLite reads the file and quick_check finds nothing wrong."""
    return _db_state(path) == "ok"


def _db_state(path: str) -> str:
    """ "ok", "damaged" (SQLite reads it and finds it broken) or "unreadable" (it couldn't be read)."""
    from backend import db_crypto

    try:
        if db_crypto.applies_to(path) and db_crypto.is_encrypted(path) and not db_crypto.enabled():
            return "ok"  # no key here to check it with; the app reports the missing key itself
        if db_crypto.applies_to(path) and db_crypto.is_encrypted(path) and key_problem(path):
            return "ok"  # the key doesn't open it: locked, not damaged (ARC-19); startup reports it
        conn = db_crypto.connect(path, readonly=True)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
        return "ok" if row and str(row[0]).lower() == "ok" else "damaged"
    except Exception as e:
        logger.warning("[DataHealth] %s could not be checked", os.path.basename(path), exc_info=True)
        return "damaged" if any(w in str(e).lower() for w in DAMAGED_WORDS) else "unreadable"


def key_problem(path: str) -> str:
    """Why the data key doesn't open this encrypted database, or "" when it does (ARC-19)."""
    from backend import db_crypto

    try:
        db_crypto._verify(path)
        return ""
    except db_crypto.DataKeyError as e:
        logger.critical("[DataHealth] %s Nothing was moved or repaired; start with the right key.", e)
        return str(e)
    except Exception:
        return ""  # not a key problem; quick_check decides


def _snapshot_dirs(data_dir: str) -> list[str]:
    """Snapshot folders, newest first (pre-update and daily)."""
    from backend.services.data_snapshot import copy_order, snapshot_root

    roots = [snapshot_root(data_dir), os.path.join(data_dir, DAILY_SUBDIR)]
    order = {}
    dirs = []
    for root in roots:
        if os.path.isdir(root):
            order.update(copy_order(root))
            dirs.extend(item.path for item in os.scandir(root) if item.is_dir(follow_symlinks=False))
    # A complete copy from before sequence numbers has order zero. A folder without a readable
    # manifest may still have a usable file, but only try it after the complete copies.
    return sorted(dirs, key=lambda d: (order.get(d, -1), os.path.basename(d)), reverse=True)


def _restore_db(data_dir: str, name: str) -> str | None:
    """Puts the newest good copy of `name` back; returns the snapshot it came from."""
    target = os.path.join(data_dir, name)
    for snap in _snapshot_dirs(data_dir):
        copy = os.path.join(snap, name)
        if os.path.isfile(copy) and _db_ok(copy):
            tmp = target + ".restore-tmp"
            shutil.copy2(copy, tmp)
            os.replace(tmp, target)
            return snap
    return None


def restore_json(path: str, data_dir: str | None = None) -> bool:
    """Puts back the newest copy of a damaged settings file that parses, from the snapshots of
    the data folder (REL-21). Files outside the data folder are left alone."""
    import json

    from backend import config

    folder = os.path.realpath(data_dir or config.DATA_DIR)
    real = os.path.realpath(path)
    if not real.startswith(folder + os.sep):
        return False
    rel = os.path.relpath(real, folder)
    if rel == "shared_links.json":
        # An older copy has no knowledge of grants removed since it was taken.
        return False
    for snap in _snapshot_dirs(folder):
        copy = os.path.join(snap, rel)
        if not os.path.isfile(copy):
            continue
        try:
            with open(copy, encoding="utf-8") as f:
                json.load(f)
        except (OSError, ValueError):
            continue
        tmp = real + ".restore-tmp"
        shutil.copy2(copy, tmp)
        os.replace(tmp, real)
        logger.warning("[DataHealth] %s was damaged; restored the copy from %s", rel, os.path.basename(snap))
        try:
            from backend.state import add_event, event_text

            add_event(
                "warning",
                "Settings file restored",
                f"{rel} was damaged; the copy from {os.path.basename(snap)} is back.",
                event_text("settings_restored", file=rel, snap=os.path.basename(snap)),
            )
        except Exception:
            logger.debug("[DataHealth] could not record the restore", exc_info=True)
        return True
    return False


def install_json_restore() -> None:
    """From now on a damaged settings file is replaced by its last good snapshot copy."""
    from backend import fsutil

    if restore_json not in fsutil.RESTORERS:
        fsutil.RESTORERS.append(restore_json)


def check_json_files(data_dir: str) -> dict[str, list[str]]:
    """At start: every settings file in the data folder that is not valid JSON is set aside and
    restored from the snapshots (REL-21)."""
    import json

    from backend.fsutil import quarantine_corrupt

    result: dict[str, list[str]] = {"restored": [], "lost": []}
    try:
        names = sorted(n for n in os.listdir(data_dir) if n.endswith(".json"))
    except OSError:
        return result
    for name in names:
        path = os.path.join(data_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                json.load(f)
            continue
        except OSError:
            continue  # can't be opened: not damaged, and read_json reports it
        except ValueError:
            logger.warning("[DataHealth] %s is not valid JSON", name)
        quarantine_corrupt(path)
        (result["restored"] if restore_json(path, data_dir) else result["lost"]).append(name)
    return result


def check_and_repair(data_dir: str) -> dict[str, Any]:
    """Checks every database in the data folder; moves damaged ones aside and restores the newest
    good copy. Run at start, before the databases are opened."""
    result: dict[str, Any] = {"checked": [], "repaired": {}, "lost": [], "unreadable": []}
    try:
        names = sorted(n for n in os.listdir(data_dir) if n.endswith(".db") and n not in SKIP_DBS)
    except OSError:
        return result
    for name in names:
        path = os.path.join(data_dir, name)
        result["checked"].append(name)
        state = _db_state(path)
        if state == "ok":
            continue
        if state == "unreadable":
            # not damaged: replacing it with an older or empty copy would lose accounts (NREL-9)
            result["unreadable"].append(name)
            logger.critical(
                "[DataHealth] %s could not be opened (permissions or the disk?). Nothing was moved; "
                "fix the data folder and start Kiboto again.",
                name,
            )
            continue
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.replace(path + suffix, f"{path}{suffix}.corrupt-{stamp}")
        source = _restore_db(data_dir, name)
        if source:
            result["repaired"][name] = os.path.basename(source)
            logger.critical("[DataHealth] %s was damaged; restored the copy from %s", name, os.path.basename(source))
        else:
            result["lost"].append(name)
            logger.critical("[DataHealth] %s was damaged and no good copy exists; it starts empty", name)
    if result["repaired"] or result["lost"] or result["unreadable"]:
        _record_event(result)
    return result


def _record_event(result: dict[str, Any]) -> None:
    try:
        from backend.state import add_event, event_text

        parts = [f"{n} restored from the copy of {s}" for n, s in result["repaired"].items()]
        parts += [f"{n} could not be restored and started empty" for n in result["lost"]]
        parts += [f"{n} could not be opened and was left as it is" for n in result.get("unreadable", [])]
        add_event(
            "error",
            "Damaged data repaired",
            "Kiboto found damaged files at start: " + "; ".join(parts) + ". The damaged files were kept beside them.",
            details={**result, **event_text("data_repaired", parts="; ".join(parts))},
        )
    except Exception:
        logger.debug("[DataHealth] could not record the repair event", exc_info=True)


def take_daily_snapshot_if_due(data_dir: str, now: float | None = None) -> str | None:
    """One snapshot a day in data/backups/daily, the newest seven kept."""
    from backend.services.data_snapshot import take_snapshot

    now = now or time.time()
    root = os.path.join(data_dir, DAILY_SUBDIR)
    newest = 0.0
    if os.path.isdir(root):
        for d in os.listdir(root):
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, d)))
            except OSError:
                continue
    if now - newest < DAILY_EVERY_SECS:
        return None
    return take_snapshot(data_dir, label="daily", root=root, keep=DAILY_KEEP)


def _spinning(disk: str, sysbase: str, depth: int = 0) -> bool | None:
    """True/False from sysfs; RAID and LVM devices answer for their member disks."""
    block = os.path.join(sysbase, "block", disk)
    try:
        members = os.listdir(os.path.join(block, "slaves"))
    except OSError:
        members = []
    if members and depth < 4:
        answers = [
            _spinning(
                m if os.path.isdir(os.path.join(sysbase, "block", m)) else _parent(m, sysbase), sysbase, depth + 1
            )
            for m in members
        ]
        known = [a for a in answers if a is not None]
        return any(known) if known else None
    if disk.startswith(("vd", "xvd")):
        return None  # virtio and Xen disks say "rotational" whatever the host's own disk is
    try:
        with open(os.path.join(block, "queue", "rotational"), encoding="ascii") as f:
            return f.read().strip() == "1"
    except OSError:
        return None


def _parent(part: str, sysbase: str) -> str:
    """The disk a partition belongs to ("sda1" -> "sda")."""
    real = os.path.realpath(os.path.join(sysbase, "class", "block", part))
    return os.path.basename(os.path.dirname(real)) if os.path.exists(os.path.join(real, "partition")) else part


def data_disk(folder: str, sysbase: str | None = None, st_dev: int | None = None) -> tuple[str, bool | None]:
    """(disk name, spinning?) for the disk under a folder; ("", None) when it can't be told
    (network, FUSE and overlay filesystems have no block device)."""
    from backend import config

    sysbase = sysbase or str(getattr(config, "HOST_SYS", "/sys") or "/sys")
    try:
        dev = os.stat(folder).st_dev if st_dev is None else st_dev
    except OSError:
        return "", None
    if os.major(dev) == 0:
        return "", None
    real = os.path.realpath(os.path.join(sysbase, "dev", "block", f"{os.major(dev)}:{os.minor(dev)}"))
    if not os.path.isdir(real):
        return "", None
    name = os.path.basename(real)
    disk = os.path.basename(os.path.dirname(real)) if os.path.exists(os.path.join(real, "partition")) else name
    return disk, _spinning(disk, sysbase)


def warn_if_on_spinning_disk(folder: str, sysbase: str | None = None, st_dev: int | None = None) -> bool:
    """PERF-15: the data folder is written every few seconds, so a spinning disk under it never sleeps."""
    from backend import runtime

    # On a machine set up for Kiboto the data folder is on the system disk by design, which Debian
    # writes to anyway and which never holds storage: there is nothing to move (its guide asks for an SSD).
    if runtime.managed_host():
        return False
    disk, spinning = data_disk(folder, sysbase, st_dev)
    if not spinning:
        return False
    from backend.state import add_event, event_text

    logger.warning("[DataHealth] the app's data folder is on a spinning disk (%s)", disk)
    add_event(
        "warning",
        "App data on a spinning disk",
        f"Kiboto keeps its settings and databases on {disk}, a spinning disk, so that disk can never "
        "sleep. Moving the app's data folder to an SSD or cache pool saves power and noise.",
        event_text("data_on_hdd", disk=disk),
    )
    return True


def _copy_to_pools() -> None:
    """On a machine set up for Kiboto: the settings copy on every pool that is due and awake."""
    try:
        from backend.services import pool_copy

        pool_copy.copy_if_due()
    except (OSError, RuntimeError, ValueError):
        logger.warning("[DataHealth] the settings copy on the pools failed", exc_info=True)


def data_guard_daemon(data_dir: str | None = None, sleep=time.sleep) -> None:
    """Supervised: takes the daily snapshot when it is due."""
    from backend import config

    folder = data_dir or config.DATA_DIR
    try:
        warn_if_on_spinning_disk(folder)
    except Exception:
        logger.debug("[DataHealth] could not tell which disk holds the data folder", exc_info=True)
    from backend.services.supervisor import beat

    while True:
        beat("DataGuard")
        try:
            take_daily_snapshot_if_due(folder)
        except Exception:
            logger.warning("[DataHealth] daily snapshot failed", exc_info=True)
        _copy_to_pools()
        sleep(CHECK_EVERY_SECS)


DATA_DIR_WARN_BYTES = 500 * 1024 * 1024
DATA_DIR_CRITICAL_BYTES = 100 * 1024 * 1024
_WORKER_THREAD_NAMES = ("StatsCollector", "SmartPoller", "TaskScheduler", "VisionQueue", "PhotoVectorQueue")


def check_data_dir_space(
    data_dir: str,
    *,
    warn_bytes: int = DATA_DIR_WARN_BYTES,
    critical_bytes: int = DATA_DIR_CRITICAL_BYTES,
) -> dict[str, Any]:
    """Monitors free space on the DATA_DIR filesystem to surface ENOSPC risk early."""
    try:
        usage = shutil.disk_usage(data_dir)
    except OSError as e:
        logger.warning("[DataHealth] Could not read DATA_DIR disk usage for %s: %s", data_dir, e)
        return {"status": "unknown", "free_bytes": 0, "total_bytes": 0}
    free_b = int(usage.free)
    total_b = int(usage.total)
    if free_b < critical_bytes:
        status = "critical"
        logger.error("[DataHealth] DATA_DIR critically low on space (%d MiB free)", free_b // (1024 * 1024))
    elif free_b < warn_bytes:
        status = "low"
        logger.warning("[DataHealth] DATA_DIR low on space (%d MiB free)", free_b // (1024 * 1024))
    else:
        status = "ok"
    return {"status": status, "free_bytes": free_b, "total_bytes": total_b}


_SPACE = {"state": "ok"}  # what the last look said, so each change is told once


def watch_data_dir_space(data_dir: str | None = None, send: Any = None) -> str:
    """Looks at the disk that holds Kiboto's data folder and tells the change: low (under 5% or
    500 MB free), critical (under 100 MB) and back to ok. Returns the state."""
    from backend.config import DATA_DIR

    folder = data_dir or DATA_DIR
    try:
        total = shutil.disk_usage(folder).total
    except OSError:
        return _SPACE["state"]
    res = check_data_dir_space(folder, warn_bytes=max(DATA_DIR_WARN_BYTES, total // 20))
    state = res["status"]
    if state == "unknown" or state == _SPACE["state"]:
        return state
    was, _SPACE["state"] = _SPACE["state"], state
    if send is None:
        from backend.services.notifications import send_notification as send
    from backend.services.notifications import alert_text

    free_gb = f"{res['free_bytes'] / 1e9:.1f}"
    if state == "ok":
        if was in ("low", "critical"):
            text = alert_text("data_disk_ok", free=free_gb)
            send(
                "Room again on Kiboto's disk",
                f"{free_gb} GB free again.",
                level="info",
                event_type="storage",
                dedup_key="data_disk_space_ok",
                text=text,
            )
        return state
    level = "critical" if state == "critical" else "warning"
    text = alert_text("data_disk_low", free=free_gb)
    send(
        "Kiboto's disk is almost full",
        f"Only {free_gb} GB free on the disk with Kiboto's data. Remove old app images or copies, or move data.",
        level=level,
        event_type="storage",
        dedup_key=f"data_disk_space_{state}",
        text=text,
    )
    return state


def checkpoint_all_dbs(data_dir: str) -> list[str]:
    """Runs non-truncating PRAGMA wal_checkpoint(PASSIVE) on SQLite/SQLCipher DBs with active WAL files."""
    import sqlite3

    from backend import db_crypto

    checkpointed: list[str] = []
    if not data_dir or not os.path.isdir(data_dir):
        return checkpointed
    for name in sorted(os.listdir(data_dir)):
        if not name.endswith(".db"):
            continue
        db_path = os.path.join(data_dir, name)
        if not os.path.exists(db_path + "-wal"):
            continue
        use_crypto = bool(db_crypto.applies_to(db_path))
        if use_crypto and db_crypto.is_encrypted(db_path) and not db_crypto.enabled():
            continue
        try:
            conn = (
                db_crypto.connect(db_path, readonly=False, timeout=1.0)
                if use_crypto
                else sqlite3.connect(db_path, timeout=1.0)
            )
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                checkpointed.append(name)
            finally:
                conn.close()
        except (OSError, ValueError, RuntimeError, sqlite3.Error, db_crypto.sqlite3.Error) as e:
            logger.debug("[DataHealth] WAL checkpoint skipped for %s: %s", name, e)
    return checkpointed


def shutdown_drain_and_checkpoint(data_dir: str, *, join_budget_secs: float = 2.0) -> list[str]:
    """Joins core background daemon threads briefly and checkpoints open WAL files on shutdown."""
    import threading

    deadline = time.monotonic() + max(0.1, join_budget_secs)
    current = threading.current_thread()
    for th in threading.enumerate():
        if th is current or not th.is_alive():
            continue
        if th.name in _WORKER_THREAD_NAMES:
            remaining = max(0.05, deadline - time.monotonic())
            if remaining <= 0:
                break
            th.join(timeout=min(0.5, remaining))
    return checkpoint_all_dbs(data_dir)
