"""A folder's photos by the day they were taken, for the viewer's timeline.

The day is the photo's capture date (EXIF DateTimeOriginal, the camera's clock), else the day the
file was last changed. Two sources:

- Kib's photo index: read without touching a drive, so it answers while the disks sleep.
- A scan of the folder, made in the background when its drive is awake (never when it sleeps):
  the dates of photos the index knows come from the index, the others from the start of each file.
  The scan is kept in data/cache/photo/timeline for SCAN_TTL seconds or until the folder changes.

Times are the camera's clock read as UTC (as the index keeps them), so a day is the day on the
camera, wherever it was. Every answer is filtered by what the asking person may open.
"""

from __future__ import annotations

import calendar
import datetime
import hashlib
import io
import json
import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any

from backend import config
from backend.config import logger
from backend.services import generated_folders, photo_formats, photo_index

SCAN_TTL = 600.0
MAX_FILES = 50_000
_SCANS: dict[str, threading.Thread] = {}
_SCANS_LOCK = threading.Lock()
# the last kept scans as read, by file and its stamp: each page of a folder's timeline re-read and
# re-parsed up to 8 MB of JSON (A11-PERF-15). Only a few, so a walk through many folders keeps little.
_PARSED: OrderedDict[str, tuple[Any, Any]] = OrderedDict()
_PARSED_MAX = 2
_DATE = re.compile(r"(\d{4}):(\d\d):(\d\d)[ T](\d\d):(\d\d):(\d\d)")


def _key(folder: str, recursive: bool) -> str:
    return hashlib.sha256(f"{folder}|{int(recursive)}".encode("utf-8", "surrogateescape")).hexdigest()


def _cache_file(folder: str, recursive: bool) -> str:
    return os.path.join(config.DATA_DIR, "cache", "photo", "timeline", _key(folder, recursive) + ".json")


def camera_time(text: str) -> float | None:
    m = _DATE.match(text or "")
    if not m:
        return None
    try:
        return float(calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)))  # type: ignore[arg-type]
    except (ValueError, OverflowError):
        return None


def local_as_camera(ts: float) -> float:
    """A file time (UTC) as the wall clock here, read as UTC like a camera's date."""
    return float(calendar.timegm(time.localtime(ts)))


def exif_time(path: str) -> float | None:
    """The capture time from the start of a file (or its metadata boxes for HEIC/RAW)."""
    import exifread

    from backend.services.photo_pairs import EXIF_ERRORS

    try:
        if photo_formats.ext_of(path) in (".jpg", ".jpeg"):
            with open(path, "rb") as f:
                head = io.BytesIO(f.read(128 * 1024))
            tags = exifread.process_file(head, details=False, strict=False)
        else:
            with open(path, "rb") as f:
                tags = exifread.process_file(f, details=False, strict=False)
    except EXIF_ERRORS:
        return None
    for name in ("EXIF DateTimeOriginal", "Image DateTime"):
        if name in tags:
            return camera_time(str(tags[name]))
    return None


def _walk(folder: str, recursive: bool):
    if not recursive:
        with os.scandir(folder) as it:
            for e in it:
                if e.is_file(follow_symlinks=False) and not e.name.startswith("."):
                    yield e.path
        return
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not generated_folders.generated(d)]
        for name in files:
            if not name.startswith("."):
                yield os.path.join(root, name)


def scan(folder: str, recursive: bool, known: dict[str, float | None]) -> list[list[Any]]:
    """[path, time, source] for each photo; `known` holds the index's times (None: no date)."""
    items: list[list[Any]] = []
    for path in _walk(folder, recursive):
        if len(items) >= MAX_FILES:
            break
        if not photo_formats.is_image(path):
            continue
        ts, source = known.get(path), "index"
        if ts is None:
            ts, source = exif_time(path), "exif"
        if ts is None:
            try:
                ts, source = local_as_camera(os.path.getmtime(path)), "mtime"
            except OSError:
                continue
        items.append([path, ts, source])
    return items


def _run_scan(folder: str, recursive: bool, known: dict[str, float | None], key: str) -> None:
    from backend.fsutil import atomic_write_json

    try:
        items = scan(folder, recursive, known)
        mtime = os.stat(folder).st_mtime_ns
        data = {"folder": folder, "recursive": recursive, "built_at": time.time(), "mtime_ns": mtime, "items": items}
        atomic_write_json(_cache_file(folder, recursive), data)
    except OSError:
        logger.info("[Photos] timeline scan of %s stopped", folder, exc_info=True)
    finally:
        with _SCANS_LOCK:
            _SCANS.pop(key, None)


def _cached(folder: str, recursive: bool, awake: bool) -> tuple[list[list[Any]] | None, bool]:
    """(items, fresh) of a kept scan; a stale one still answers while a new one is made."""
    data = _read_kept(_cache_file(folder, recursive))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return None, False
    fresh = time.time() - float(data.get("built_at") or 0) < SCAN_TTL
    if fresh and awake:
        try:
            fresh = os.stat(folder).st_mtime_ns == data.get("mtime_ns")
        except OSError:
            fresh = False
    return data["items"], fresh


def _read_kept(path: str) -> Any:
    """A kept scan's JSON, parsed once per state of its file (None when there is none)."""
    from backend.fsutil import file_stamp, read_json

    try:
        stamp = file_stamp(path)
    except OSError:
        return None
    with _SCANS_LOCK:
        hit = _PARSED.get(path)
        if hit is not None and hit[0] == stamp:
            _PARSED.move_to_end(path)
            return hit[1]
    data = read_json(path, None)
    with _SCANS_LOCK:
        _PARSED[path] = (stamp, data)
        _PARSED.move_to_end(path)
        while len(_PARSED) > _PARSED_MAX:
            _PARSED.popitem(last=False)
    return data


def start_scan(folder: str, recursive: bool, known: dict[str, float | None]) -> bool:
    key = _key(folder, recursive)
    with _SCANS_LOCK:
        if key in _SCANS:
            return False
        t = threading.Thread(target=_run_scan, args=(folder, recursive, known, key), name="photo-timeline", daemon=True)
        _SCANS[key] = t
    t.start()
    return True


def scanning(folder: str, recursive: bool) -> bool:
    with _SCANS_LOCK:
        return _key(folder, recursive) in _SCANS


def _day(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).date().isoformat()


def _page(items: list[list[Any]], offset: int, limit: int) -> dict[str, Any]:
    items = sorted(items, key=lambda i: (-float(i[1]), i[0]))
    totals: dict[str, int] = {}
    for it in items:
        totals[_day(it[1])] = totals.get(_day(it[1]), 0) + 1
    days: list[dict[str, Any]] = []
    for path, ts, source in items[offset : offset + limit]:
        day = _day(ts)
        if not days or days[-1]["date"] != day:
            days.append({"date": day, "count": totals[day], "items": []})
        days[-1]["items"].append(
            {"path": path, "name": os.path.basename(path), "taken_at": photo_index.iso(ts), "source": source}
        )
    nxt = offset + limit
    return {"total": len(items), "offset": offset, "next_offset": nxt if nxt < len(items) else None, "days": days}


def timeline(folder: str, recursive: bool, principal: Any, offset: int, limit: int, asleep: bool) -> dict[str, Any]:
    from backend.encrypted_places import inside_encrypted

    readable = photo_index.readable(principal)
    rows = photo_index.folder_rows(folder, recursive, principal)
    known = {r["path"]: r["taken_at"] for r in rows}
    hidden = inside_encrypted(folder)  # read now and never kept: its names stay inside it
    items, fresh = (
        (scan(folder, recursive, known), True) if hidden and not asleep else _cached(folder, recursive, not asleep)
    )
    if asleep:
        state = "asleep"
    elif fresh:
        state = "ready"
    else:
        start_scan(folder, recursive, known)
        state = "scanning"
    source = "scan" if items is not None else "index"
    if items is None:
        items = [
            [r["path"], r["taken_at"] or local_as_camera(r["mtime"]), "index" if r["taken_at"] else "mtime"]
            for r in rows
        ]
    items = [i for i in items if readable(i[0]) and not generated_folders.file_inside(i[0])]
    return {"folder": folder, "recursive": recursive, "state": state, "source": source, **_page(items, offset, limit)}
