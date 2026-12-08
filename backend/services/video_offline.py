"""Phone-sized copies of films to watch offline (Videos P3-5).

Off until an administrator gives these copies some room (a household size cap; while it is 0 the
feature is hidden). Then "Save for offline" on a film's page makes a 720p H.264/AAC MP4 of it as a
background job, which the person downloads to their phone (its Files or gallery app keeps it).

- Copies are kept per person in Kiboto's data folder (data/cache/offline/<person>/), never in a
  media folder, each with a small record of the film it was made from (path, size and modified
  time). Addresses name the film, never where its copy is.
- One job at a time, the lowest priority there is: it waits for the slot kept copies use (behind
  the player's own conversions) and runs at the lowest CPU priority. A film whose drive sleeps
  waits, saying so, and is looked at again every minute: nothing here wakes a drive.
- The cap is for everyone's copies together: a new copy is refused while they fill it, and one
  that would pass it stops and is removed.
- A copy goes when its film changes or is deleted (by Kib's index, so no drive is read), when its
  owner may no longer play the film (folder rights, age limit), when the owner deletes it, and
  all of them when an administrator turns the feature off.

Jobs are kept in memory: a restart forgets a job that was waiting, and the person asks again.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services.jobs import job_manager

QUALITY = "720"
CAP_CHOICES_MB = (0, 2048, 5120, 10240, 25600, 51200)  # off, 2, 5, 10, 25 and 50 GB
PER_PERSON = 3  # waiting or being made at once
DISK_WAIT_S = 60.0  # a film whose drive sleeps is looked at again after this long
SIZE_CHECK_S = 2.0  # how often a copy being made is measured against the cap
KEEP_FINISHED_S = 3600.0
ACTIVE = ("queued", "running")


class Refused(Exception):
    """A copy that can't be started, with its error slug (the page words it in each language)."""

    def __init__(self, sentence: str, key: str):
        super().__init__(sentence)
        self.key = key


_lock = threading.Lock()
_jobs: dict[tuple[str, str], dict[str, Any]] = {}  # (person, film path) -> its job
_worker: dict[str, threading.Thread | None] = {"thread": None}
_wake = threading.Event()


# --- the household's cap -------------------------------------------------------------------------


def _settings_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "video_offline.json")


def cap_mb() -> int:
    data = read_json(_settings_file(), {}) or {}
    try:
        return max(0, int(data.get("cap_mb") or 0)) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        return 0


def cap_bytes() -> int:
    return cap_mb() * 1024 * 1024


def enabled() -> bool:
    return cap_mb() > 0


def set_cap(mb: int) -> int:
    """Sets the cap (one of CAP_CHOICES_MB); 0 turns the feature off, which stops every job and
    removes every copy."""
    if mb not in CAP_CHOICES_MB:
        raise ValueError("Choose one of the offered sizes.")
    with locked_json(_settings_file()):
        data = read_json(_settings_file(), {}) or {}
        data = data if isinstance(data, dict) else {}
        data["cap_mb"] = mb
        atomic_write_json(_settings_file(), data)
    if mb == 0:
        with _lock:
            for job in list(_jobs.values()):
                if job["status"] in ACTIVE:
                    job["cancel"] = True
                    if job["status"] == "queued":
                        _finish(job, "cancelled")
        _remove_all()
    return mb


# --- where copies are kept -----------------------------------------------------------------------


def root() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "offline")


def _folder(user: str) -> str:
    return os.path.join(root(), hashlib.sha256(user.lower().encode("utf-8")).hexdigest()[:16])


def _base(user: str, path: str) -> str:
    """The copy's name without its ending: one copy of a film per person."""
    digest = hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()[:24]
    return os.path.join(_folder(user), digest)


def used_bytes() -> int:
    """What everyone's copies take, those being made included."""
    total = 0
    for folder, _dirs, names in os.walk(root()):
        for name in names:
            if name.endswith((".mp4", ".part")):
                try:
                    total += os.path.getsize(os.path.join(folder, name))
                except OSError:
                    continue
    return total


def _remove_all() -> None:
    for folder, _dirs, names in os.walk(root()):
        for name in names:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                logger.debug("[Offline] could not remove a copy", exc_info=True)


def _record(user: str, path: str) -> dict[str, Any] | None:
    data = read_json(_base(user, path) + ".json", None)
    return data if isinstance(data, dict) and data.get("path") == path else None


def public_copy(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: rec.get(k) for k in ("path", "name", "bytes", "made_at")}


def copy_file(user: str, path: str) -> str | None:
    """The finished copy of this film for this person, or None; a copy whose film changed or went
    (by Kib's index) is removed here."""
    mp4 = _base(user, path) + ".mp4"
    rec = _record(user, path)
    if not rec or not os.path.exists(mp4):
        return None
    if not current(rec):
        remove(user, path)
        return None
    return mp4


def copies(user: str) -> list[dict[str, Any]]:
    """The person's finished copies, newest first."""
    out = []
    try:
        names = os.listdir(_folder(user))
    except FileNotFoundError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        rec = read_json(os.path.join(_folder(user), name), None)
        if (
            isinstance(rec, dict)
            and rec.get("path")
            and os.path.exists(os.path.join(_folder(user), name[:-5] + ".mp4"))
        ):
            out.append(rec)
    return sorted(out, key=lambda r: r.get("made_at") or 0, reverse=True)


def remove(user: str, path: str) -> bool:
    base = _base(user, path)
    gone = False
    for end in (".mp4", ".json", ".part"):
        try:
            os.remove(base + end)
            gone = True
        except FileNotFoundError:
            continue
    return gone


def current(rec: dict[str, Any]) -> bool:
    """Whether the film a copy was made from is still the same file, by Kib's index (no drive is
    read). While the index has nothing at all (being rebuilt), copies are left alone."""
    from backend.services import video_catalog

    if not video_catalog.entries():
        return True
    entry = video_catalog.by_path(str(rec.get("path") or ""))
    if entry is None:
        return False
    same_size = entry.get("size") in (None, rec.get("size"))
    same_time = entry.get("mtime_ns") in (None, rec.get("mtime_ns"))
    return bool(same_size and same_time)


def sweep(user: str, may_play: Callable[[str], bool]) -> int:
    """Removes the person's copies of films that changed or went, or that they may no longer play."""
    gone = 0
    for rec in copies(user):
        if not current(rec) or not may_play(str(rec["path"])):
            gone += int(remove(user, str(rec["path"])))
    if gone:
        logger.info("[Offline] removed %d copies whose film changed, went or is no longer allowed", gone)
    return gone


# --- jobs ----------------------------------------------------------------------------------------


def _public(job: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "path", "status", "waiting", "error", "error_key", "started_at")
    return {k: job.get(k) for k in keys}


def _prune(now: float) -> None:
    for key, job in list(_jobs.items()):
        if job["status"] not in ACTIVE and now - (job.get("finished_at") or now) > KEEP_FINISHED_S:
            del _jobs[key]


def state(user: str, path: str) -> dict[str, Any]:
    """{copy, job}: the person's finished copy of the film and its job (the last one), each or None."""
    user = user.lower()
    with _lock:
        job = _jobs.get((user, path))
        public = _public(job) if job else None
    rec = _record(user, path) if copy_file(user, path) else None
    return {"copy": public_copy(rec) if rec else None, "job": public}


def jobs_of(user: str) -> list[dict[str, Any]]:
    with _lock:
        return [_public(j) for (who, _p), j in _jobs.items() if who == user.lower()]


def start(user: str, path: str) -> dict[str, Any]:
    """Queues a copy of a film the caller checked the person may play; returns state(). A copy that
    is ready, or a job already waiting or running, is returned as it is."""
    user = user.lower()
    if not enabled():
        raise Refused("Offline copies are turned off.", "offline_off")
    if copy_file(user, path):
        return state(user, path)
    if used_bytes() >= cap_bytes():
        raise Refused("The space for offline copies is full. Delete a copy first.", "offline_full")
    name = path.rsplit("/", 1)[-1]
    with _lock:
        _prune(time.time())
        job = _jobs.get((user, path))
        if not (job and job["status"] in ACTIVE):
            if sum(1 for (who, _p), j in _jobs.items() if who == user and j["status"] in ACTIVE) >= PER_PERSON:
                raise Refused("You have three copies waiting. Try again when one is done.", "offline_busy")
            reg = job_manager.register(
                "video",  # a conversion, like the kept copies
                f"Copy to watch offline: {name}",
                owner=user,
                cancel=lambda: cancel(user, path),
                title_id="jobs.t.video_offline",
                title_params={"name": name},
            )
            _jobs[(user, path)] = {
                "id": reg.id,
                "path": path,
                "owner": user,
                "status": "queued",
                "waiting": "",
                "error": None,
                "error_key": None,
                "started_at": time.time(),
                "cancel": False,
            }
            job_manager.update(reg.id, status="queued")
    _wake.set()
    _ensure_worker()
    return state(user, path)


def cancel(user: str, path: str) -> bool:
    with _lock:
        job = _jobs.get((user.lower(), path))
        if not job or job["status"] not in ACTIVE:
            return False
        job["cancel"] = True
        if job["status"] == "queued":
            _finish(job, "cancelled")
    _wake.set()
    return True


def _finish(job: dict[str, Any], status: str, error: str | None = None, key: str | None = None) -> None:
    """Ends a job (the caller holds _lock)."""
    job.update(status=status, error=error, error_key=key, waiting="", finished_at=time.time())
    job_manager.finish(job["id"], status=status, error=error)


def _lowest_priority() -> None:
    """The worker thread (and the encoder threads it starts) at the lowest CPU priority. Linux only:
    there a thread's id names the thread alone; elsewhere it could name another process."""
    if not sys.platform.startswith("linux"):
        return
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except OSError:
        logger.debug("[Offline] could not lower the worker's priority", exc_info=True)


def _ensure_worker() -> None:
    with _lock:
        thread = _worker["thread"]
        if thread is not None and thread.is_alive():
            return
        thread = threading.Thread(target=_run, name="kiboto-offline", daemon=True)
        _worker["thread"] = thread
    thread.start()


def _run() -> None:
    _lowest_priority()
    while True:
        if run_next():
            continue
        with _lock:
            if not any(j["status"] == "queued" for j in _jobs.values()):
                _worker["thread"] = None
                return
        _wake.wait(DISK_WAIT_S)
        _wake.clear()


def _awake(path: str) -> bool:
    from backend.services import video_library

    return not video_library.asleep(path)


def run_next() -> bool:
    """Makes the first waiting copy whose film's drive is awake; False when there was none (the
    ones whose drive sleeps say so and wait)."""
    with _lock:
        queued = [j for j in _jobs.values() if j["status"] == "queued"]
    for job in sorted(queued, key=lambda j: j["started_at"]):
        if not _awake(job["path"]):
            if not job["waiting"]:
                with _lock:
                    job["waiting"] = "disk"
                job_manager.update(job["id"], detail="Waiting for the disk to wake up", detail_id="jobs.d.offline_disk")
            continue
        with _lock:
            if job["status"] != "queued":
                continue
            job.update(status="running", waiting="")
        job_manager.update(job["id"], status="running", detail="", detail_id="")
        try:
            make(job)
        except (OSError, ValueError, RuntimeError, LookupError, TypeError):  # one film never stops the rest
            logger.warning("[Offline] making a copy failed", exc_info=True)
            remove_part(job)
            with _lock:
                _finish(job, "error", "The copy could not be made.", "offline_failed")
        return True
    return False


def remove_part(job: dict[str, Any]) -> None:
    try:
        os.remove(_base(job["owner"], job["path"]) + ".part")
    except FileNotFoundError:
        return


class _Guard:
    """What the conversion asks between packets (is_set): stop for a cancel, or when the copy
    would pass the room the cap leaves."""

    def __init__(self, job: dict[str, Any], part: str, room: int):
        self.job, self.part, self.room = job, part, room
        self.over = False
        self._checked = 0.0

    def is_set(self) -> bool:
        if self.job.get("cancel"):
            return True
        now = time.monotonic()
        if now - self._checked >= SIZE_CHECK_S:
            self._checked = now
            try:
                self.over = os.path.getsize(self.part) > self.room
            except OSError:
                self.over = False
        return self.over


def make(job: dict[str, Any]) -> None:
    """Converts one film into the person's folder: 720p H.264/AAC, with its index at the front."""
    from backend.services import video_compat, video_pipeline

    user, path = job["owner"], job["path"]
    if not video_compat.keeps(path):  # nothing of an encrypted folder is kept on the system disk
        with _lock:
            _finish(job, "error", "Videos in an encrypted folder can't be copied.", "offline_encrypted")
        return
    st = os.stat(path)
    room = cap_bytes() - used_bytes()
    if room <= 0:
        with _lock:
            _finish(job, "error", "The space for offline copies is full. Delete a copy first.", "offline_full")
        return
    base = _base(user, path)
    os.makedirs(os.path.dirname(base), exist_ok=True)
    guard = _Guard(job, base + ".part", room)
    opts = video_pipeline.options("full", quality=QUALITY)
    video_compat.convert_offline(path, base + ".part", opts, guard)
    if not job.get("cancel") and not guard.over and os.path.exists(base + ".part"):
        guard.over = os.path.getsize(base + ".part") > room  # the last part was written on closing
    if job.get("cancel") or guard.over:
        remove_part(job)
        with _lock:
            if guard.over and not job.get("cancel"):
                _finish(
                    job, "error", "This copy would not fit in the space left for offline copies.", "offline_too_big"
                )
            else:
                _finish(job, "cancelled")
        return
    os.replace(base + ".part", base + ".mp4")
    record = {
        "path": path,
        "name": path.rsplit("/", 1)[-1],
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "bytes": os.path.getsize(base + ".mp4"),
        "made_at": time.time(),
    }
    atomic_write_json(base + ".json", record)
    with _lock:
        _finish(job, "done")
    logger.info("[Offline] a copy of %d MB is ready", record["bytes"] // (1024 * 1024))
