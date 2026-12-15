"""Photos' small pictures made again at 512 px and upright, in the background (photo_thumb).

Photos indexed before 8 Dec 2026 keep a 224 px picture in the index, and a portrait JPEG's is
sideways with its width and height swapped. This pass makes each again from the photo, gently:
- only once Kib's reading of folders is over, within Kib's reading hours, and only while the NAS
  is idle (the caption queue's rules: nobody chatting, the GPU free, low load, a cool CPU);
- a few photos a step with a pause between, each step on a low-priority thread;
- only photos whose drive is awake right now (the index's non-waking standby check): a photo on
  a sleeping drive waits for a later pass, so no drive is ever woken for it.
What is left is the photos whose thumb_edge is still NULL, so a restart carries on where it was.
A photo that turned upright also gets its width, height and look-alike hash from the upright
picture, its face boxes turned with it, and its search-by-meaning vector made again.
Rag config "photo_thumb_redo": "off" stops it.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import photo_thumb
from backend.services.job_words import Words

BATCH = 8  # photos a step
STEP_PAUSE_S = 2.0
BUSY_PAUSE_S = 120.0
PASS_PAUSE_S = 3600.0  # after a pass: photos on drives that slept are tried again
DONE_PAUSE_S = 6 * 3600.0  # nothing left to remake
HELD_LOOK_S = 5.0  # paused from Jobs: how often it looks whether it may go on
LOW_PRIORITY = 19  # the thread's nice value (Linux: per thread)

_PENDING_SQL = """SELECT p.file_id, f.canonical_path, f.backing_dev FROM photo_assets p
JOIN indexed_files f ON f.file_id = p.file_id
WHERE p.thumb_edge IS NULL AND f.parse_status = 'ok' AND p.file_id > ? ORDER BY p.file_id LIMIT ?"""
# CROSS JOIN keeps photo_assets outside, so the count reads only idx_photos_thumb_redo's few rows
_COUNT_SQL = """SELECT COUNT(*) FROM photo_assets p CROSS JOIN indexed_files f ON f.file_id = p.file_id
WHERE p.thumb_edge IS NULL AND f.parse_status = 'ok'"""


def _asleep(dev: str, path: str) -> bool:
    from backend.services import rag_standby

    return bool(rag_standby.is_backing_disk_in_standby(dev or path))


def _left_alone(path: str) -> bool:
    """Photos this pass never reads: an open encrypted folder's (its pictures are not kept
    readable) and a cloud folder's (reading one downloads it). From the path's words alone (the
    index keeps real paths): asked before the standby check, it must not touch the drive."""
    from backend.fsutil import ENCRYPTED_ROOT
    from backend.services.remote_guard import is_remote

    return os.path.normpath(path).startswith(ENCRYPTED_ROOT + os.sep) or is_remote(path)


def remake(path: str) -> dict[str, Any] | None:
    """The photo's new small picture, read from the file (a RAW file's preview): bytes, edge, the
    photo's upright width and height, the EXIF turn applied and the hash. None: it can't be read."""
    from PIL import Image

    from backend.services import photo_place
    from backend.services.rag_engine_indexing import photo_source

    photo_place.ensure_heif()
    try:
        source = photo_source(path)
        with Image.open(io.BytesIO(source) if isinstance(source, bytes) else source) as img:
            width, height = img.size
            try:
                img.draft("RGB", (photo_thumb.EDGE * 2, photo_thumb.EDGE * 2))  # JPEG: decode smaller
            except (OSError, ValueError):
                logger.debug("[Photos] no reduced decode for %s", path, exc_info=True)
            seen, turn = photo_thumb.upright(img)
            rgb = seen.convert("RGB")
            data, edge = photo_thumb.encode(rgb)
            hashed = photo_thumb.phash(rgb)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        logger.debug("[Photos] could not remake the small picture of %s", path, exc_info=True)
        return None
    if turn >= 5:  # a quarter turn: the photo stands the other way
        width, height = height, width
    return {"webp": data, "edge": edge, "width": width, "height": height, "turn": turn, "phash": hashed}


def _has_table(conn: Any, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def apply(conn: Any, file_id: int, new: dict[str, Any] | None) -> bool:
    """Stores a remade picture (None: marks the photo as one that keeps its old picture). A photo
    the indexer read again meanwhile is left alone. Returns whether the row changed."""
    if new is None:
        cur = conn.execute(
            "UPDATE photo_assets SET thumb_edge = 0 WHERE file_id = ? AND thumb_edge IS NULL", (file_id,)
        )
        return cur.rowcount > 0
    turned = new["turn"] != 1
    w, h = int(new["width"]), int(new["height"])
    cur = conn.execute(
        "UPDATE photo_assets SET thumb_webp = ?, thumb_edge = ?, width = ?, height = ?, aspect_ratio = ?, "
        "phash_hex = CASE WHEN ? THEN ? ELSE phash_hex END WHERE file_id = ? AND thumb_edge IS NULL",
        (new["webp"], new["edge"], w, h, round(w / float(max(1, h)), 3), turned, new["phash"], file_id),
    )
    if cur.rowcount <= 0:
        return False
    if turned and _has_table(conn, "photo_faces"):
        for face_id, box_json in conn.execute(
            "SELECT face_id, box_json FROM photo_faces WHERE file_id = ?", (file_id,)
        ).fetchall():
            try:
                box = json.loads(box_json or "[]")
            except ValueError:
                continue
            conn.execute(
                "UPDATE photo_faces SET box_json = ? WHERE face_id = ?",
                (json.dumps(photo_thumb.turn_box(box, new["turn"])), face_id),
            )
    if turned and _has_table(conn, "photo_semantic"):
        conn.execute("DELETE FROM photo_semantic WHERE file_id = ?", (file_id,))  # made again, upright
    return True


def pending(conn: Any) -> int:
    """How many photos still have an older small picture."""
    try:
        return int(conn.execute(_COUNT_SQL).fetchone()[0] or 0)
    except sqlite3.Error:  # an index from before thumb_edge (it is added when the index opens)
        return 0


class Redo:
    """Walks the photos with an older picture in file_id order, a few a step."""

    def __init__(
        self,
        engine: Any,
        idle: Callable[[], bool],
        asleep: Callable[[str, str], bool] = _asleep,
        read: Callable[[str], dict[str, Any] | None] = remake,
        report: Any = None,
    ):
        self.engine = engine
        self.idle = idle
        self.asleep = asleep
        self.read = read
        self.report = report
        self.cursor = 0
        self.made = 0
        self.waiting = 0  # photos left for a later pass: their drive slept or their file was not there

    def _why_not(self) -> str:
        """Why nothing runs now ('' when it may)."""
        cfg = self.engine.get_config() or {}
        if not cfg.get("enabled", True) or str(cfg.get("photo_thumb_redo", "on")).lower() == "off":
            return "disabled"
        if getattr(self.engine, "_is_indexing", False):
            return "busy"  # Kib is reading folders: it goes first
        if hasattr(self.engine, "is_within_learning_schedule") and not self.engine.is_within_learning_schedule()[0]:
            return "outside-schedule"
        return "" if self.idle() else "busy"

    def rows(self) -> list[tuple[int, str, str]]:
        conn = self.engine._get_conn(readonly=True)
        try:
            return [(int(r[0]), str(r[1]), str(r[2] or "")) for r in conn.execute(_PENDING_SQL, (self.cursor, BATCH))]
        finally:
            conn.close()

    def left(self) -> int:
        conn = self.engine._get_conn(readonly=True)
        try:
            return pending(conn)
        finally:
            conn.close()

    def _progress(self) -> tuple[str, float | None]:
        left = self.left()
        return Words(f"{left:,} photos still to make sharper", "jobs.d.photos_sharper", left=left), None

    def step(self) -> str:
        """One batch: 'done' (some remade), 'more' (none could be read now, more to look at),
        'pass' (the pass reached the end), or why it waits ('busy', 'outside-schedule', 'disabled')."""
        why = self._why_not()
        if why:
            return why
        rows = self.rows()
        if not rows:
            return self._end_pass()
        results: list[tuple[int, dict[str, Any] | None]] = []
        for file_id, path, dev in rows:
            if results and not self.idle():
                break  # the NAS got busy: store what was made, the rest waits
            self.cursor = file_id
            if _left_alone(path):  # words only: no look at the drive
                results.append((file_id, None))
            elif self.asleep(dev, path) or not os.path.isfile(path):
                # its drive sleeps (nothing on it is touched), or the file is not there now (a share
                # not mounted, a file the indexer has yet to drop): a later pass tries again
                self.waiting += 1
            else:
                results.append((file_id, self.read(path)))
        made = self._store(results)
        self.made += made
        return "done" if made else "more"

    def _store(self, results: list[tuple[int, dict[str, Any] | None]]) -> int:
        if not results:
            return 0
        import contextlib

        lock = getattr(self.engine, "_write_lock", None) or contextlib.nullcontext()
        with lock:
            conn = self.engine._get_conn(readonly=False)
            try:
                made = sum(1 for fid, new in results if apply(conn, fid, new) and new is not None)
                conn.commit()
            finally:
                conn.close()
        return made

    def _end_pass(self) -> str:
        if self.made or self.waiting:
            logger.info(
                "[Photos] Small pictures: %d made sharper this pass, %d wait for a later one (drive asleep or file not there)",
                self.made,
                self.waiting,
            )
        state = "pass" if self.waiting else "empty"
        self.cursor, self.made, self.waiting = 0, 0, 0
        return state

    def run_forever(self, sleep: Callable[[float], None] = time.sleep) -> None:
        _lower_priority()
        while True:
            held = getattr(self.report, "held", None)
            if held is not None and held.is_set():  # paused from Jobs (jobscv-b): it waits, nothing is lost
                sleep(HELD_LOOK_S)
                continue
            try:
                state = self.step()
            except (OSError, sqlite3.Error):
                logger.warning("[Photos] Making small pictures sharper paused", exc_info=True)
                state = "busy"
            if self.report is not None:
                # looked but made none, or a pass ended with photos left: they wait for their drives
                # (or their files); the row stays as paused, it is not done
                self.report.note("standby" if state in ("more", "pass") else state, self._progress)
            sleep(
                {"done": STEP_PAUSE_S, "more": STEP_PAUSE_S, "pass": PASS_PAUSE_S, "empty": DONE_PAUSE_S}.get(
                    state, BUSY_PAUSE_S
                )
            )


def _lower_priority() -> None:
    """This thread only (Linux schedules threads on their own): the pictures wait for everything else."""
    setprio = getattr(os, "setpriority", None)
    native = getattr(threading, "get_native_id", None)
    if setprio is None or native is None:
        return
    try:
        setprio(os.PRIO_PROCESS, native(), LOW_PRIORITY)
    except OSError:
        logger.debug("[Photos] could not lower the picture thread's priority", exc_info=True)


def daemon(sleep: Callable[[float], None] = time.sleep) -> None:
    """main.py's supervised thread: starts after the other photo passes."""
    from backend.services.jobs import PassReport
    from backend.services.rag_engine import get_rag_engine
    from backend.services.vision_queue import system_idle

    sleep(240)
    report = PassReport(
        "photo_thumbs", "Making the small pictures of photos sharper", "jobs.t.photo_thumbs", pausable=True
    )
    Redo(get_rag_engine(), system_idle, report=report).run_forever(sleep)
