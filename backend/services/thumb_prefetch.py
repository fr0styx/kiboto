"""Thumbnails made ahead of time (NPERF-8), so a folder of photos and videos shows its pictures at once.

Two ways in, each one file at a time on a background thread, into the cache the explorer reads
(thumbs.py):
- queue_folder(): opening a folder queues its photos and videos, the newest folder first.
- Backfill: while the system is idle it walks the AI index's photos and videos and makes the
  thumbnails that are missing, only for files whose disk is already awake (it never wakes one),
  so the library fills in over time and a folder nobody has opened yet is ready too. A few
  workers share each batch, so a disk's awake time goes further (NPERF-10).

The folder queue is kept in the data folder, so what was still waiting at a restart is made by
the background pass once its disk is awake (NPERF-10).
"""

import collections
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json
from backend.services import thumbs

logger = logging.getLogger("kiboto.thumb_prefetch")

MAX_QUEUE = 5000
BATCH = 200
IDLE_CHECK_EVERY = 20
PASS_PAUSE_S = 6 * 3600
BUSY_PAUSE_S = 60.0
STEP_PAUSE_S = 0.05
# The background pass fills the cache to this part of its limit and no further: trims go down to 80%,
# so the pass never pushes out what it made itself and makes it again 6 hours later (A11-PERF-4)
FILL_TO = 0.7

_lock = threading.Lock()
_queue: collections.deque[str] = collections.deque()
_queued: set[str] = set()
_workers: list[threading.Thread] = []
WORKERS = 2  # a folder's queue is worked by two threads; each yields to thumbnails on screen
# the background pass while a disk is awake: a few readers on one hard disk, not one per core
BACKFILL_WORKERS = 3
QUEUE_FILE = os.path.join(DATA_DIR, "thumb_queue.json")
SAVE_EVERY_S = 30.0
_restored: collections.deque[str] = collections.deque()  # queued before a restart (NPERF-10)
_saved_at = 0.0


def _encrypted(path: str) -> bool:
    from backend.fsutil import ENCRYPTED_ROOT

    return os.path.realpath(path).startswith(ENCRYPTED_ROOT + os.sep)


def folder_media(folder: str) -> list[str]:
    """The photos and videos directly in `folder`, by name; none in an open encrypted folder,
    whose previews are never cached (NSEC-3), and none in a cloud folder or server (ADR 0021: made
    for the rows on screen only)."""
    from backend.services.remote_guard import is_remote

    if _encrypted(folder) or is_remote(folder):
        return []
    try:
        with os.scandir(folder) as entries:
            names = sorted(
                e.name
                for e in entries
                if not e.name.startswith(".") and thumbs.kind(e.name) and e.is_file(follow_symlinks=False)
            )
    except OSError:
        logger.debug("Could not list %s", folder, exc_info=True)
        return []
    return [os.path.join(folder, n) for n in names]


def queue_folder(folder: str) -> int:
    """Queues the folder's photos and videos ahead of what was queued before; returns how many."""
    paths = folder_media(folder)
    with _lock:
        fresh = [p for p in paths if p not in _queued][:MAX_QUEUE]
        for p in reversed(fresh):
            _queue.appendleft(p)
            _queued.add(p)
        while len(_queue) > MAX_QUEUE:
            _queued.discard(_queue.pop())
    if fresh:
        _save_queue(force=True)
        _ensure_worker()
    return len(fresh)


def _save_queue(force: bool = False) -> None:
    """Keeps what is still waiting in the data folder, at most every SAVE_EVERY_S unless forced."""
    global _saved_at
    now = time.time()
    if not force and now - _saved_at < SAVE_EVERY_S:
        return
    _saved_at = now
    with _lock:
        items = (list(_queue) + list(_restored))[:MAX_QUEUE]
    try:
        atomic_write_json(QUEUE_FILE, items)
    except OSError:
        logger.debug("Could not save the thumbnail queue", exc_info=True)


def restore_queue() -> int:
    """After a restart, what the folder queue still had: the background pass makes it first, each
    file once its disk is awake. Returns how many."""
    data = read_json(QUEUE_FILE, [])
    paths = [p for p in data if isinstance(p, str)] if isinstance(data, list) else []
    with _lock:
        known = set(_restored)
        for p in paths[:MAX_QUEUE]:
            if p not in _queued and p not in known:
                _restored.append(p)
                known.add(p)
        return len(_restored)


def waiting() -> int:
    """How many thumbnails the folder queue still has to make (for the Jobs centre)."""
    with _lock:
        return len(_queue)


def _next() -> str | None:
    with _lock:
        if not _queue:
            return None
        path = _queue.popleft()
        _queued.discard(path)
        return path


def make(path: str) -> bool:
    """Makes the thumbnail when it is missing; True when one was made."""
    try:
        if thumbs.cached(path):
            return False
        return thumbs.get(path, background=True) is not None
    except OSError:
        logger.debug("No thumbnail for %s", path, exc_info=True)
        return False


def drain() -> int:
    """Works through the folder queue; returns how many thumbnails it made."""
    made = 0
    while (path := _next()) is not None:
        made += make(path)
        _save_queue()
    _save_queue(force=True)
    return made


def _ensure_worker() -> None:
    with _lock:
        _workers[:] = [w for w in _workers if w.is_alive()]
        while len(_workers) < WORKERS:
            w = threading.Thread(target=drain, name="thumb-prefetch", daemon=True)
            _workers.append(w)
            w.start()


def _disk_asleep(dev: str) -> bool:
    from backend.services import rag_standby

    return rag_standby.is_backing_disk_in_standby(dev)


# Jobs' Pause of the background pass (jobscv-b): it finishes the batch it is in and waits, its place kept
HELD = threading.Event()


class Backfill:
    """Walks the indexed photos and videos in file_id order and fills in missing thumbnails."""

    def __init__(
        self,
        engine: Any,
        idle: Callable[[], bool],
        asleep: Callable[[str], bool] = _disk_asleep,
        workers: int = BACKFILL_WORKERS,
    ):
        self.engine = engine
        self.idle = idle
        self.asleep = asleep
        self.workers = max(1, workers)
        self.cursor = 0
        self.made = 0
        self.deferred = 0
        self.job_id: str | None = None  # this pass in the Jobs centre, once it makes something (NJOB-1)
        self.last_id = 0

    def rows(self) -> list[tuple[int, str, str, int, int, int]]:
        """(file id, path, disk, size, time, whether the index keeps its own picture of the photo)."""
        conn = self.engine._get_conn()
        try:
            return conn.execute(
                """SELECT f.file_id, f.canonical_path, f.backing_dev, f.size_bytes, f.mtime_ns,
                          f.modality = 'image' AND EXISTS (SELECT 1 FROM photo_assets p
                              WHERE p.file_id = f.file_id AND length(p.thumb_webp) > 0)
                   FROM indexed_files f
                   WHERE f.modality IN ('image', 'video') AND f.parse_status = 'ok' AND f.file_id > ?
                   ORDER BY f.file_id LIMIT ?""",
                (self.cursor, BATCH),
            ).fetchall()
        finally:
            conn.close()

    @staticmethod
    def _wanted(path: str, size: Any, mtime_ns: Any, pictured: Any) -> bool:
        """Whether the pass makes this file's thumbnail (A11-PERF-4): not for a photo the index
        already keeps a picture of (Photos shows that one; a folder opened in Files still makes it),
        and not when the cache has it for the size and time the index knows, which needs no look at
        the original (a sleeping disk's file is never looked at, a waking one not for every file)."""
        if pictured:
            return False
        try:
            return not thumbs.cached_as(path, int(size or 0), int(mtime_ns or 0))
        except (OSError, ValueError):
            return True

    def _detail(self) -> str:
        return f"{self.made} made, {self.deferred} waiting for sleeping disks"

    def _report(self) -> None:
        """Shows the pass in the Jobs centre once it has made a thumbnail; a pass that only checks
        (everything already there) stays out of it."""
        from backend.services.jobs import job_manager

        if self.job_id is None and self.made:
            conn = self.engine._get_conn()
            try:
                row = conn.execute(
                    "SELECT MAX(file_id) FROM indexed_files WHERE modality IN ('image', 'video')"
                ).fetchone()
            finally:
                conn.close()
            self.last_id = int((row or [0])[0] or 0)
            job = job_manager.register(
                "thumbnails", "Making photo and video thumbnails", title_id="jobs.t.thumbs", pause=self.hold
            )
            self.job_id = job.id
        if self.job_id is not None:
            percent = min(99.0, 100.0 * self.cursor / self.last_id) if self.last_id else None
            status = "paused" if HELD.is_set() else "running"
            job_manager.update(self.job_id, status=status, detail=self._detail(), percent=percent, wait="")

    def hold(self, on: bool) -> bool:
        """Pause (`on`) or Resume from Jobs (jobscv-b): the pass ends the batch it is in and waits."""
        from backend.services.jobs import job_manager

        if on:
            HELD.set()
        else:
            HELD.clear()
        if self.job_id is not None:
            job_manager.update(self.job_id, status="paused" if on else "running", wait="")
        return True

    def _paused(self) -> str:
        """A busy NAS stops the pass for a while; its Jobs row stays and says why (NJOB-1): under
        Waiting, with that reason. Paused from Jobs, it stays paused where it was (jobscv-b)."""
        if self.job_id is not None:
            from backend.services.jobs import job_manager

            held = HELD.is_set()
            job_manager.update(
                self.job_id,
                status="paused",
                detail=self._detail() if held else f"{self._detail()}; waiting until the NAS is idle",
                wait="" if held else "busy",
            )
        return "busy"

    def _finish_pass(self) -> str:
        logger.info(
            "[Thumbnails] Background pass done: %d made, %d left for when their disk is awake",
            self.made,
            self.deferred,
        )
        if self.job_id is not None:
            from backend.services.jobs import job_manager

            job_manager.update(self.job_id, detail=self._detail())
            job_manager.finish(self.job_id)
            self.job_id = None
        self.cursor, self.made, self.deferred = 0, 0, 0
        return "done"

    def step(self) -> str:
        """One batch: 'busy' (try again later), 'more' or 'done' (a whole pass finished)."""
        if HELD.is_set() or not self.idle():
            return self._paused()
        self._restored_step()
        if thumbs.cache_bytes() >= FILL_TO * thumbs.cache_limit_bytes():
            return self._finish_pass()  # full enough: what is opened is made then (A11-PERF-4)
        rows = self.rows()
        if not rows:
            return self._finish_pass()
        for start in range(0, len(rows), IDLE_CHECK_EVERY):
            if start and not self.idle():
                return self._paused()
            chunk = rows[start : start + IDLE_CHECK_EVERY]
            todo = []
            for _file_id, path, dev, size, mtime_ns, pictured in chunk:
                if _encrypted(path) or not self._wanted(path, size, mtime_ns, pictured):
                    continue
                if self.asleep(dev or ""):
                    self.deferred += 1
                    continue
                todo.append(path)
            self._make_all(todo)
            self.cursor = int(chunk[-1][0])
        self._report()
        return "more"

    def _make_all(self, paths: list[str]) -> None:
        """Makes the missing thumbnails, on a few workers when there is more than one file; the
        Jobs centre hears of each as it is made."""
        if self.workers == 1 or len(paths) < 2:
            results: Any = (make(p) for p in paths)
            for made in results:
                self._count(made)
            return
        with ThreadPoolExecutor(self.workers, thread_name_prefix="thumb-backfill") as pool:
            for made in pool.map(make, paths):
                self._count(made)

    def _count(self, made: bool) -> None:
        if made:
            self.made += 1
            self._report()  # in the Jobs centre from the first thumbnail, not after a whole batch

    def _restored_step(self) -> None:
        """Folders queued before a restart go first; files on a sleeping disk wait for a later step."""
        with _lock:
            batch = [_restored.popleft() for _ in range(min(BATCH, len(_restored)))]
        if not batch:
            return
        later = [p for p in batch if self.asleep(p)]  # a path: the standby check finds its disk
        waiting = set(later)
        self._make_all([p for p in batch if p not in waiting and not _encrypted(p)])
        with _lock:
            _restored.extend(later)
        _save_queue(force=True)

    def run_forever(self, sleep: Callable[[float], None] = time.sleep) -> None:
        while True:
            try:
                state = self.step()
            except (OSError, sqlite3.Error):
                logger.warning("[Thumbnails] Background pass paused", exc_info=True)
                state = "busy"
            sleep(PASS_PAUSE_S if state == "done" else BUSY_PAUSE_S if state == "busy" else STEP_PAUSE_S)


def folder_jobs() -> list[Any]:
    """A folder's waiting thumbnails, for the Jobs centre (NJOB-1)."""
    from backend.services.jobs import Job

    left = waiting()
    if not left:
        return []
    return [
        Job(
            id="thumbs:folder",
            kind="thumbnails",
            title="Making thumbnails for an opened folder",
            title_id="jobs.t.thumbs_folder",
            detail=f"{left} waiting",
            detail_id="jobs.d.thumbs_waiting",
            detail_params={"left": left},
        )
    ]


def _register_jobs_source() -> None:
    from backend.services import jobs

    jobs.SOURCES["thumbs"] = (folder_jobs, None)


_register_jobs_source()
