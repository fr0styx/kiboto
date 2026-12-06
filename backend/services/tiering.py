"""Data tiering: files nobody opens move from the fast pool to the slow one.

Per shared folder, off until turned on. The folder keeps showing every file in one place: on Unraid
that is the system's own merged folder (/mnt/user/<share> over the SSD pool and the array).

  - "Old" means not opened for N days (90 unless changed) and not changed in that time either.
    Kiboto watches opens itself (open_watch.py); no drive's mount is changed.
  - A folder is watched for N days before anything moves: until then Kiboto cannot know.
  - One way only: a file that moved stays on the slow pool.
  - Once a night, at RUN_AT. The move itself runs in a short-lived container that sees only the
    folder's two sides (tier_mover.py), and it wakes the slow pool's drives: that is the point.

On Unraid only a share that stays on the SSD pool fits (cache "only"): Unraid's own mover empties a
"yes" share to the array every night and brings a "prefer" share's files back."""

import contextlib
import json
import os
import shutil
import socket
import sqlite3
import threading
import time
import uuid
from typing import Any

from backend import docker_proxy, legacy_names, product, runtime, timing
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import open_watch, sleep_wait, tier_merge, tier_mover

STATE_FILE = os.path.join(DATA_DIR, "tiering.json")
JOBS_DIR = os.path.join(DATA_DIR, "tiering")
CONTAINER = "kiboto-mover"
MOVER = docker_proxy.TIER_MOVER  # "/app/backend/services/tier_mover.py"
DEFAULT_DAYS = 90
MIN_DAYS, MAX_DAYS = 7, 3650
RUN_AT = "03:00"
MAX_FILES_PER_RUN = 20000
RUN_LIMIT_SECS = 6 * 3600
MAX_UNWATCHED_SECS = 3600  # longer than this without listening, and Kiboto no longer knows what was opened
RETRY_WATCH_SECS = 600
SETTLE_SECS = 2.0  # for the watcher to have read the mover's last opens
STOP_WAIT_SECS = 60  # the mover ends cleanly when asked; a file in hand stays where it was
MNT = "/mnt"
ROOM_KEPT = 64 * 1024 * 1024  # a slower drive is never filled to the last byte
# what the mover may do as root, and nothing else: read and write other people's files, keep their
# owner and mode, and ask whether a file is open (LEASE)
MOVER_MAY = list(docker_proxy.TIER_MOVER_CAPS)
ELEVATED = {"X-Kiboto-Elevated": "1"}
DOOR_BATCH_BYTES = 48 * 1024  # one request to the host door stays well under its 64 KiB (host_door.MAX_REQUEST)

_lock = threading.Lock()
_ran: dict[str, str] = {}  # folder id -> the day it last ran on its schedule
_busy: set[str] = set()
_tried = {"watch": 0.0}


class NotNow(RuntimeError):
    """Something that cannot be done; `key` names the sentence for the screen."""

    def __init__(self, key: str, message: str, **params: Any):
        super().__init__(message)
        self.key = key
        self.params = params


# --- what is kept -------------------------------------------------------------------------------
def _read() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    data = data if isinstance(data, dict) else {}
    return {"folders": [f for f in data.get("folders") or [] if isinstance(f, dict) and f.get("id") and f.get("name")]}


def folders() -> list[dict[str, Any]]:
    return _read()["folders"]


def get(name: str) -> dict[str, Any] | None:
    return next((f for f in folders() if f["name"] == name), None)


# --- which shared folders fit ---------------------------------------------------------------------
def candidates() -> list[dict[str, Any]]:
    """Each shared folder with its two sides, or why tiering does not fit it (`why`)."""
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal_storage import get_storage_platform

    try:
        plat = get_storage_platform()
        kind, shares = plat.get_platform_type(), list(plat.list_shares())
        can = plat.get_capabilities()
        manages = kind != PlatformType.UNRAID and can.can_manage_shares and not can.is_observer_mode
        pools = list(plat.list_pools()) if manages else []
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Tiering] the shared folders could not be read", exc_info=True)
        return []
    out = []
    for s in shares:
        entry: dict[str, Any] = {"name": s.name, "why": "", "fast": "", "merged": ""}
        if kind != PlatformType.UNRAID:
            # where Kiboto manages the pools a folder can become a merged one; elsewhere there is no slower place
            entry.update(_own_pools_fit(s, pools) if manages else {"why": "no_merged_folder"})
        elif s.cache_mode == "yes":
            entry["why"] = "unraid_moves_all"
        elif s.cache_mode == "prefer":
            entry["why"] = "unraid_moves_back"
        elif s.cache_mode != "only" or not s.cache_pool:
            entry["why"] = "not_on_fast"
        else:
            fast = os.path.join(MNT, s.cache_pool, s.name)
            merged = s.mountpoint or os.path.join(MNT, "user", s.name)
            if os.path.islink(merged):
                entry["why"] = "exclusive"  # Unraid points the folder straight at the pool: the array would not show
            elif not os.path.isdir(fast):
                entry["why"] = "fast_not_visible"
            elif not plat.slow_places(s.name):
                entry["why"] = "no_slow_drive"
            else:
                entry.update(fast=fast, merged=merged)
        out.append(entry)
    return out


def _own_pools_fit(share: Any, pools: list[Any]) -> dict[str, Any]:
    """On a system whose pools Kiboto manages: a folder fits when another pool can take its old
    files and the system can show the two pools as one folder (tier_merge.py)."""
    path = (share.mountpoint or "").rstrip("/")
    mounts = [((p.mountpoint or "").rstrip("/"), p) for p in pools if p.mountpoint]
    own = max((m for m, _p in mounts if path.startswith(m + "/")), key=len, default="")
    others = [
        {"id": p.id, "name": p.name, "free_bytes": p.free_bytes}
        for m, p in mounts
        if m != own and not path.startswith(m + "/")
    ]
    merge = tier_merge.of(path) if path else None
    if merge is not None:  # merged already (tiering may be off for it: its old files still show)
        choice = {"slow_pool": merge["slow_pool"], "slow_choices": others}
        return {"why": "", "kind": "merged", "fast": merge["fast"], "merged": path, **choice}
    if not path or not own or not others:
        return {"why": "one_pool"}
    if share.export_nfs:
        return {"why": "nfs"}  # a merged folder is not offered over NFS yet
    if not tier_merge.own_kind(path):
        return {"why": "own_mount"}
    why = tier_merge.missing(path)
    if why:
        return {"why": "needs_shared_mounts" if why in ("not_shared", "smb_not_shared") else "no_merge_tool"}
    fast = tier_merge.sides(path, own)[0]
    return {"why": "", "kind": "merged", "fast": fast, "merged": path, "slow_pool": "", "slow_choices": others}


def _merge(name: str, fit: dict[str, Any], slow: str) -> dict[str, Any]:
    """Turns a folder on one of Kiboto's own pools into a merged one with the slower pool chosen."""
    from backend.hardware.pal_storage import get_storage_platform

    if slow not in {c["id"] for c in fit["slow_choices"]}:
        raise NotNow("no_slow", "Choose the slower pool this folder's old files move to.")
    mount = next((p.mountpoint for p in get_storage_platform().list_pools() if p.id == slow), None)
    try:
        made = tier_merge.add(name, fit["merged"], mount or "", slow)
    except tier_merge.MergeError as e:
        raise NotNow("merge_failed", str(e)) from e
    return {**fit, "fast": made["fast"], "slow_pool": slow}


# --- turning it on and off ------------------------------------------------------------------------
@json_locked(lambda *a, **k: STATE_FILE)
def set_folder(
    name: str, enabled: bool, days: int = DEFAULT_DAYS, now: float | None = None, slow: str = ""
) -> dict[str, Any] | None:
    """Turns tiering on for a shared folder (watching starts now), changes its days, or turns it off
    (its record of opens is forgotten). On one of Kiboto's own pools turning it on makes the folder
    a merged one with the pool `slow`. NotNow when the folder does not fit."""
    data = _read()
    old = next((f for f in data["folders"] if f["name"] == name), None)
    if not enabled:
        if old is not None:
            data["folders"] = [f for f in data["folders"] if f["name"] != name]
            atomic_write_json(STATE_FILE, data)
            open_watch.forget(old["fast"])
            if old.get("kind") == "merged":
                tier_merge.remove_if_empty(old["merged"])  # an ordinary folder again, unless files are on its slow side
        return None
    if not isinstance(days, int) or isinstance(days, bool) or not MIN_DAYS <= days <= MAX_DAYS:
        raise NotNow("bad_days", f"The number of days must be between {MIN_DAYS} and {MAX_DAYS}.", value=MAX_DAYS)
    fit = next((c for c in candidates() if c["name"] == name), None)
    if fit is None:
        raise NotNow("no_folder", "There is no such shared folder.")
    if fit["why"]:
        raise NotNow("no_fit", "Tiering does not fit this shared folder.")
    merged = fit.get("kind") == "merged"
    if merged and not fit.get("slow_pool"):
        fit = _merge(name, fit, slow)
    slow_branch = (tier_merge.of(fit["merged"]) or {}).get("slow", "") if merged else ""
    if old is not None:
        old.update(days=days, fast=fit["fast"], merged=fit["merged"], kind=fit.get("kind", "unraid"), slow=slow_branch)
        fresh = old
    else:
        fresh = {
            "id": uuid.uuid4().hex[:12],
            "name": name,
            "kind": fit.get("kind", "unraid"),
            "fast": fit["fast"],
            "merged": fit["merged"],
            "slow": slow_branch,  # a merged folder's slow side, as Kiboto knows it
            "slow_host": "",  # the drive its files went to last, once a run has moved some
            "days": days,
            "since": time.time() if now is None else now,  # nothing is known about opens before this
            "last_run": None,
        }
        data["folders"].append(fresh)
    atomic_write_json(STATE_FILE, data)
    return fresh


@json_locked(lambda *a, **k: STATE_FILE)
def _note_run(folder_id: str, run: dict[str, Any], slow_host: str = "") -> None:
    data = _read()
    for f in data["folders"]:
        if f["id"] == folder_id:
            f["last_run"] = run
            if slow_host and run.get("moved"):
                f["slow_host"] = slow_host
    atomic_write_json(STATE_FILE, data)


# --- which files are old --------------------------------------------------------------------------
def learning_until(folder: dict[str, Any]) -> float:
    """When Kiboto has watched this folder long enough to say a file was not opened."""
    return float(folder["since"]) + folder["days"] * 86400


def select(folder: dict[str, Any], now: float | None = None, limit: int = MAX_FILES_PER_RUN) -> dict[str, Any]:
    """The files on the fast side to move tonight: not opened and not changed for the folder's days.
    Nothing while Kiboto is still learning. Walks the fast pool only, which wakes no drive."""
    now = time.time() if now is None else now
    out: dict[str, Any] = {"files": [], "bytes": 0, "learning": now < learning_until(folder), "more": False, "why": ""}
    if out["learning"]:
        return out
    fast = folder["fast"].rstrip("/")
    watched = open_watch.status()
    if not watched["watching"] or fast not in watched["folders"]:
        out["why"] = "not_watching"  # without the record of opens every file would look unused
        return out
    opened = open_watch.last_opened(fast)
    old_before = now - folder["days"] * 86400
    old_day = open_watch.today(now) - folder["days"]
    for root, dirs, names in os.walk(fast):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(root, d)))
        for name in sorted(names):
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if not os.path.isfile(path) or os.path.islink(path) or st.st_nlink > 1 or name.startswith("."):
                continue
            if max(st.st_mtime, st.st_ctime) > old_before or opened.get(path, -1) > old_day:
                continue
            if len(out["files"]) >= limit:
                out["more"] = True
                return out
            out["files"].append(path[len(fast) + 1 :])
            out["bytes"] += st.st_size
    return out


# --- the move, in a container of its own ----------------------------------------------------------
def _docker(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    try:
        return docker_request(method, path, body=body, headers=headers)
    except (OSError, RuntimeError):
        logger.debug("[Tiering] Docker did not answer %s %s", method, path, exc_info=True)
        return 0, None


def _self() -> dict[str, Any]:
    for ref in runtime.own_container_refs():
        code, info = _docker("GET", f"/containers/{ref}/json")
        if code == 200 and isinstance(info, dict):
            return info
    return {}


def slow_side(folder: dict[str, Any], need: int) -> tuple[str, int] | None:
    """Where tonight's files go, as the host knows it, and the free space to leave there: the drive
    used last while it has room (a folder's files stay together, and fewer drives wake up),
    otherwise the one with the most free space. None when no drive may be used or all are full."""
    from backend.hardware.pal_storage import get_storage_platform

    if folder.get("kind") == "merged":
        return _merged_slow_side(folder)
    try:
        places = get_storage_platform().slow_places(folder["name"])
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Tiering] the slower drives could not be read", exc_info=True)
        return None
    for p in places:
        p["keep"] = max(int(p.get("keep_free_bytes") or 0), ROOM_KEPT)
        p["host"] = os.path.join(p["path"], folder["name"])
    whole = [p for p in places if p["free_bytes"] - p["keep"] > need]
    some = whole or [p for p in places if p["free_bytes"] > p["keep"]]  # the run ends when that drive is full
    best = next((p for p in some if p["host"] == folder.get("slow_host")), some[0] if some else None)
    return (best["host"], best["keep"]) if best else None


def _merged_slow_side(folder: dict[str, Any]) -> tuple[str, int] | None:
    """A merged folder's slow side as the host knows it; None when it is full or cannot be found."""
    from backend.services.iscsi_target import host_path

    slow = folder.get("slow") or ""
    try:
        free = shutil.disk_usage(slow).free
    except OSError:
        return None
    host = slow if runtime.managed_host() else host_path(_self(), slow)  # no container there
    return (host, ROOM_KEPT) if host and free > ROOM_KEPT else None


def desired(me: dict[str, Any], folder: dict[str, Any], job_dir: str, slow_host: str) -> dict[str, Any] | None:
    """The mover's container: Kiboto's image, the folder's two sides and the job, no network."""
    from backend.services.iscsi_target import host_path

    fast, job = host_path(me, folder["fast"]), host_path(me, job_dir)
    if fast is None or job is None:
        return None
    return {
        "Image": (me.get("Config") or {}).get("Image") or product.IMAGE + ":latest",
        "Entrypoint": ["python3"],
        "Cmd": [MOVER, "/job/job.json"],
        "Healthcheck": {"Test": ["NONE"]},
        "Labels": {"app": CONTAINER, "managed-by": product.CONTAINER},
        "HostConfig": {
            "NetworkMode": "none",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "CapAdd": MOVER_MAY,
            "Binds": [f"{fast}:/fast", f"{slow_host}:/slow", f"{job}:/job"],
        },
    }


def _wait(seconds: float) -> bool:
    """True when the mover's container has ended within the time."""
    end = time.time() + seconds
    while time.time() < end:
        code, info = _docker("GET", f"/containers/{CONTAINER}/json")
        if code != 200 or not ((info or {}).get("State") or {}).get("Running"):
            return True
        time.sleep(2)
    return False


def _mover_at_work() -> bool:
    """A mover started before Kiboto restarted may still be moving files."""
    code, info = _docker("GET", f"/containers/{CONTAINER}/json")
    return code == 200 and bool(((info or {}).get("State") or {}).get("Running"))


def _claim(name: str) -> dict[str, Any]:
    folder = get(name)
    if folder is None:
        raise NotNow("no_folder", "Tiering is not on for this shared folder.")
    with _lock:
        if _busy:
            raise NotNow("busy", "Files are being moved already. Try again when that has finished.")
        _busy.add(folder["id"])
    if _mover_at_work():
        with _lock:
            _busy.discard(folder["id"])
        raise NotNow("busy", "Files are being moved already. Try again when that has finished.")
    return folder


def run(name: str, how: str = "schedule", now: float | None = None) -> dict[str, Any]:
    """One run for a folder: choose, move, record. Returns the run. NotNow when it cannot start."""
    folder = _claim(name)
    try:
        return _run(folder, how, now)
    finally:
        with _lock:
            _busy.discard(folder["id"])


def run_soon(name: str, how: str = "hand") -> None:
    """Starts a run and returns at once (the screen's button). NotNow when it cannot start."""
    folder = _claim(name)

    def work() -> None:
        try:
            _run(folder, how, None)
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("[Tiering] the run for %s failed", folder["name"], exc_info=True)
        finally:
            with _lock:
                _busy.discard(folder["id"])

    threading.Thread(target=work, name="tiering-run", daemon=True).start()


def _hand_to_mover(folder: dict[str, Any], job_dir: str, files: list[str], slow: tuple[str, int]) -> str:
    """Writes the job and runs the mover's container until it ends. Returns why it could not, or ""."""
    os.makedirs(job_dir, mode=0o700, exist_ok=True)
    for leftover in ("job.json", "result.json"):
        if os.path.exists(os.path.join(job_dir, leftover)):
            os.remove(os.path.join(job_dir, leftover))
    if runtime.without_root():  # Kiboto OS: the host door runs the mover, for a folder it merged itself
        done = _through_door(folder, files, slow)
        atomic_write_json(os.path.join(job_dir, "result.json"), done)
        return str(done.get("why") or "")
    job = {"fast": "/fast", "slow": "/slow", "keep_free": slow[1], "files": files}
    atomic_write_json(os.path.join(job_dir, "job.json"), job)
    me = _self()
    want = desired(me, folder, job_dir, slow[0]) if me else None
    if want is None:
        return "no_engine" if not me else "no_path"
    why = ""
    _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    created, _resp = _docker("POST", f"/containers/create?name={CONTAINER}", want, ELEVATED)
    started, said = _docker("POST", f"/containers/{CONTAINER}/start") if created in (200, 201) else (0, _resp)
    if started not in (200, 204, 304):
        why = "no_start"
        logger.warning("[Tiering] the mover for %s did not start: %s %s", folder["name"], created, said)
    elif not _wait(RUN_LIMIT_SECS):
        why = "too_long"
        _docker("POST", f"/containers/{CONTAINER}/stop?t={STOP_WAIT_SECS}")
    _docker("DELETE", f"/containers/{CONTAINER}?force=true")
    return why


def batches(files: list[str], room: int) -> list[list[str]]:
    """The night's files in groups whose names, written as the door's request writes them, take at
    most `room` bytes each (a single name always gets a group of its own)."""
    out: list[list[str]] = []
    group: list[str] = []
    used = 0
    for rel in files:
        size = len(json.dumps(rel)) + 2
        if group and used + size > room:
            out.append(group)
            group, used = [], 0
        group.append(rel)
        used += size
    return [*out, group] if group else out


def _through_door(folder: dict[str, Any], files: list[str], slow: tuple[str, int]) -> dict[str, Any]:
    """The run through the host door, in requests small enough for it, added up into one result.
    A group that stops (the slow side is full, the mover was stopped, the door failed) ends the run,
    and what moved before it still counts."""
    from backend import door

    total: dict[str, Any] = {"moved": [], "bytes": 0, "counts": {}, "errors": [], "stopped": "", "why": ""}
    end = time.time() + RUN_LIMIT_SECS
    for group in batches(files, DOOR_BATCH_BYTES - len(json.dumps([folder["fast"], slow[0]]))):
        if time.time() > end:
            total["why"] = "too_long"
            break
        try:
            said = door.via("tier.move", move_here, fast=folder["fast"], slow=slow[0], keep_free=slow[1], files=group)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Tiering] the host door did not move the files of %s: %s", folder["name"], e)
            total["why"] = "no_start"
            break
        done: dict[str, Any] = said if isinstance(said, dict) else {"why": "no_result"}
        total["moved"] += [str(m) for m in done.get("moved") or []]
        total["bytes"] += int(done.get("bytes") or 0)
        for how, n in (done.get("counts") or {}).items():
            total["counts"][how] = total["counts"].get(how, 0) + int(n)
        total["errors"] = (total["errors"] + list(done.get("errors") or []))[: tier_mover.ERRORS_LISTED]
        if done.get("stopped") or done.get("why"):
            total.update(stopped=str(done.get("stopped") or ""), why=str(done.get("why") or ""))
            break
    return total


def _run(folder: dict[str, Any], how: str, now: float | None) -> dict[str, Any]:
    started = time.time()
    chosen = select(folder, now)
    result: dict[str, Any] = {"started": started, "how": how, "learning": chosen["learning"], "more": chosen["more"]}
    result.update(chosen=len(chosen["files"]), moved=0, bytes=0, counts={}, errors=[], why=chosen["why"])
    # a file moved while the merge is down would be gone from the folder until it is back
    unmounted = folder.get("kind") == "merged" and not tier_merge.mounted(folder["merged"])
    slow = slow_side(folder, chosen["bytes"]) if chosen["files"] and not unmounted else None
    if chosen["files"] and unmounted:
        result["why"] = "not_mounted"
    elif chosen["files"] and slow is None:
        result["why"] = "no_slow_drive"  # none may be used, or all are full: nothing is woken for it
    elif chosen["files"] and slow is not None:
        job_dir = os.path.join(JOBS_DIR, folder["id"])
        result["why"] = _hand_to_mover(folder, job_dir, chosen["files"], slow)
        if result["why"] not in ("no_engine", "no_path"):
            done = read_json(os.path.join(job_dir, "result.json"), None)
            if isinstance(done, dict):
                moved = [str(m) for m in done.get("moved") or []]
                result.update(moved=len(moved), bytes=int(done.get("bytes") or 0), counts=done.get("counts") or {})
                result["errors"] = list(done.get("errors") or [])[:20]
                if done.get("stopped") == "full" and not result["why"]:
                    result["why"] = "full"
            elif not result["why"]:
                result["why"] = "no_result"
            # the mover looked at each file, which the watcher saw as an open: that is not a person
            # using it, and a file that stayed must not count as opened today
            time.sleep(SETTLE_SECS)
            open_watch.forget_files([os.path.join(folder["fast"], rel) for rel in chosen["files"]])
        shutil.rmtree(job_dir, ignore_errors=True)
    result["ended"] = time.time()
    _note_run(folder["id"], result, slow[0] if slow else "")
    _tell(folder, result)
    return result


def _tell(folder: dict[str, Any], run_: dict[str, Any]) -> None:
    """A run that moved something, or could not, goes to the activity log."""
    from backend.state import add_event, event_text

    if run_["why"] == "asleep":
        return  # the fast side's drives slept: nothing was tried, and the run comes when they are awake
    if run_["why"] or run_["errors"]:
        add_event(
            "warning",
            "Data tiering",
            f"Old files of {folder['name']} could not all be moved ({run_['why'] or 'errors'}).",
            event_text("tiering_problem", name=folder["name"], moved=run_["moved"]),
        )
    elif run_["moved"]:
        add_event(
            "info",
            "Data tiering",
            f"{run_['moved']} old files of {folder['name']} moved to the slower drives ({run_['bytes']} bytes).",
            event_text("tiering_done", name=folder["name"], count=run_["moved"]),
        )


# --- the timer and the watcher --------------------------------------------------------------------
def run_due(now: float | None = None) -> list[str]:
    """Called every minute by the scheduler: at RUN_AT, once a day, each folder that is on."""
    now = time.time() if now is None else now
    if now - _tried["watch"] >= RETRY_WATCH_SECS and folders() and not open_watch.status()["watching"]:
        _tried["watch"] = now
        watch_soon()  # the listener ended, or could not start: try again
    day = timing.day_of(RUN_AT, now)
    left = _left_merged() if day else []
    if left and _ran.get("unmerge") != day:
        _ran["unmerge"] = day
        threading.Thread(target=_unmerge, args=(left,), name="tiering-unmerge", daemon=True).start()
    due = []
    for folder in folders():
        key = f"tiering:{folder['id']}"
        if day and _ran.get(folder["id"]) != day:
            _ran[folder["id"]] = day
        elif not sleep_wait.waiting(key):
            continue
        if not _fast_asleep(folder, key, now):
            due.append(folder["name"])
    if due:
        threading.Thread(target=_run_all, args=(due, now), name="tiering-night", daemon=True).start()
    return due


def _fast_asleep(folder: dict[str, Any], key: str, now: float) -> bool:
    """Choosing the night's files walks the fast side, which can be a pool of spinning drives: while
    they sleep the run waits and starts once they are awake (sleep_wait), unless it is overdue."""
    last = folder.get("last_run") or {}
    return sleep_wait.hold(key, [folder["fast"]], last.get("ended"), folder.get("since"), 86400, now)


def _left_merged() -> list[str]:
    """Merged folders whose tiering was turned off while files were on their slow side: they stay
    merged so those files keep showing. Before, nothing ever made them ordinary folders again."""
    on = {f.get("merged") for f in folders()}
    return [m["path"] for m in tier_merge.merges() if m["path"] not in on]


def _unmerge(paths: list[str]) -> None:
    """Each one becomes an ordinary folder again once nothing is left on its slow side."""
    for path in paths:
        slow = (tier_merge.of(path) or {}).get("slow") or ""
        if slow and sleep_wait.path_asleep(slow):
            continue  # looking for files left there would wake its drives: another night
        try:
            if tier_merge.remove_if_empty(path):
                logger.info("[Tiering] %s is an ordinary folder again: nothing was left on the slower pool", path)
        except (OSError, ValueError, tier_merge.MergeError):
            logger.warning("[Tiering] %s could not be made an ordinary folder again", path, exc_info=True)


def _run_all(names: list[str], now: float) -> None:
    """The night's runs, one folder after the other (a run can take hours)."""
    for name in names:
        try:
            run(name, "schedule", now if len(names) == 1 else None)
        except NotNow as e:
            logger.warning("[Tiering] %s was due and did not run: %s", name, e)
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("[Tiering] the run for %s failed", name, exc_info=True)


def _booted() -> float:
    """When the system started (0 when it cannot be read): while it was off, nobody opened a file."""
    with contextlib.suppress(OSError, ValueError, IndexError):
        with open("/proc/stat", encoding="ascii") as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    return 0.0


def unwatched_secs(now: float | None = None) -> float:
    """How long the system ran without Kiboto listening for opens, up to now."""
    now = time.time() if now is None else now
    alive = open_watch.last_alive()
    return 0.0 if alive is None else max(0.0, now - max(alive, _booted()))


@json_locked(lambda *a, **k: STATE_FILE)
def _learn_again(now: float) -> list[str]:
    data = _read()
    for f in data["folders"]:
        f["since"] = now
    atomic_write_json(STATE_FILE, data)
    return [f["name"] for f in data["folders"]]


def watch(now: float | None = None) -> None:
    """Listens for opens in the folders that have tiering on (at start, and after a change). After
    a long stretch without listening, what was opened meanwhile is unknown: the folders are watched
    for their full time again before anything moves."""
    from backend.services.iscsi_target import host_path
    from backend.state import add_event, event_text

    now = time.time() if now is None else now
    if not folders():
        open_watch.watch([], [])  # tiering is off everywhere: nothing listens, no record is kept
        return
    missed = unwatched_secs(now)
    if missed > MAX_UNWATCHED_SECS:
        names = _learn_again(now)
        add_event(
            "warning",
            "Data tiering",
            f"Kiboto did not see which files were opened for {int(missed // 3600)} hours, so it watches "
            f"{', '.join(names)} for the full time again before it moves anything.",
            event_text("tiering_relearn", hours=int(missed // 3600)),
        )
    kept = folders()
    if runtime.without_root():  # Kiboto OS: a listener of the machine's own, started by the host door
        from backend import door

        door.via("opens.watch", open_watch.watch_here, folders=[f["fast"] for f in kept if os.path.isdir(f["fast"])])
        return
    me = _self() if kept else {}
    fast = [f["fast"] for f in kept if os.path.isdir(f["fast"])]
    on_host = {p: h for p in fast if (h := host_path(me, p)) and h != p}
    open_watch.watch(fast, fast, on_host)


def watch_soon() -> None:
    def start() -> None:
        try:
            watch()
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            logger.warning("[Tiering] Could not start watching file opens", exc_info=True)

    threading.Thread(target=start, name="tiering-watch", daemon=True).start()


def view(now: float | None = None) -> dict[str, Any]:
    """What the screen shows: each shared folder, whether tiering fits or is on, and how it stands."""
    now = time.time() if now is None else now
    kept = {f["name"]: f for f in folders()}
    out = []
    for c in candidates():
        on = kept.get(c["name"])
        entry: dict[str, Any] = {"name": c["name"], "why": c["why"], "enabled": on is not None}
        if c.get("kind") == "merged":  # on one of Kiboto's own pools: which pool is the slower one
            entry.update(kind="merged", slow_pool=c["slow_pool"], slow_choices=c["slow_choices"])
            if c["slow_pool"]:
                entry["mounted"] = tier_merge.mounted(c["merged"])
        if on is not None:
            entry.update(
                days=on["days"], since=on["since"], learning_until=learning_until(on), last_run=on.get("last_run")
            )
            entry["learning"] = now < entry["learning_until"]
        out.append(entry)
    with _lock:
        busy = bool(_busy)
    watched = open_watch.status()
    for entry in out:
        if entry["enabled"]:
            entry["watching"] = watched["watching"] and kept[entry["name"]]["fast"].rstrip("/") in watched["folders"]
    return {
        "folders": out,
        "run_at": RUN_AT,
        "default_days": DEFAULT_DAYS,
        "min_days": MIN_DAYS,
        "max_days": MAX_DAYS,
        "moving": busy,
        "watch_error": watched["error"],
    }


MOVE_DIR = "/var/lib/kiboto-door/tier-move"
MOVE_LOCK = ".lock"  # held by the mover while it runs, even when the door that started it has gone


def move_here(fast: str, slow: str, keep_free: int, files: list[Any]) -> dict[str, Any]:
    """The host door's operation (ADR 0006): moves one run's files from a merged folder's fast side
    to its slow side with the mover (tier_mover.py), as root. Only a pair the door merged itself,
    and only file names inside it."""
    import subprocess
    import sys

    from backend.services import tier_mover

    if not any(m["fast"] == fast and m["slow"] == slow for m in tier_merge.door_merges()):
        raise ValueError("Not moving: that is not a merged folder this machine keeps.")
    _on_live_pools(fast, slow)
    if not isinstance(files, list) or len(files) > MAX_FILES_PER_RUN:
        raise ValueError("Not moving: too many files for one run.")
    for rel in files:
        norm = os.path.normpath(rel) if isinstance(rel, str) else ""
        if not norm or norm != rel or norm.startswith(("/", "..")) or "\0" in norm:
            raise ValueError("Not moving: a file name points outside the folder.")
    if isinstance(keep_free, bool) or not isinstance(keep_free, int) or keep_free < 0:
        raise ValueError("Not moving: that is not an amount of free space.")
    os.makedirs(MOVE_DIR, mode=0o700, exist_ok=True)
    lock = _move_lock()
    if lock is None:
        return {"why": "busy"}  # a mover started earlier (before the door or Kiboto restarted) still runs
    try:
        for leftover in ("job.json", "result.json"):
            if os.path.lexists(os.path.join(MOVE_DIR, leftover)):
                os.remove(os.path.join(MOVE_DIR, leftover))
        _write_job({"fast": fast, "slow": slow, "keep_free": keep_free, "files": files})
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, tier_mover.__file__, os.path.join(MOVE_DIR, "job.json")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(lock,),
        )
        if _ended(proc, RUN_LIMIT_SECS):
            return _move_result()
        proc.terminate()  # asked to stop, the mover leaves the file in hand and writes what it did
        if not _ended(proc, STOP_WAIT_SECS):
            proc.kill()
            proc.wait()
        return {**_move_result(), "why": "too_long"}
    finally:
        os.close(lock)


def _on_live_pools(*sides: str) -> None:
    """Each side of the merged folder lies inside a pool the kernel has mounted now (never one the
    web process's pool list names), and its path is its real path: no link on the way."""
    from backend import door_places

    tops = door_places.live_pools()
    for side in sides:
        if os.path.realpath(side) != os.path.normpath(side) or not any(side.startswith(t + os.sep) for t in tops):
            raise ValueError("Not moving: a side of the merged folder is not on a pool that is mounted now.")


def _ended(proc: Any, seconds: float) -> bool:
    import subprocess

    try:
        proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


def _move_lock() -> int | None:
    """The mover's lock, taken (an open file the mover inherits), or None when another holds it."""
    import fcntl

    fd = os.open(os.path.join(MOVE_DIR, MOVE_LOCK), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _write_job(job: dict[str, Any]) -> None:
    atomic_write_json(os.path.join(MOVE_DIR, "job.json"), job)


def _move_result() -> dict[str, Any]:
    done = read_json(os.path.join(MOVE_DIR, "result.json"), None)
    return done if isinstance(done, dict) else {"why": "no_result"}
