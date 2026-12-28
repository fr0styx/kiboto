"""Disc images (.iso) opened as read-only folders, with no mount and no root (ADR 0022).

The image's directory is read by disc_image_reader.py in a child process with a time, memory and
CPU limit (pycdlib, LGPL-2.1, pure Python), and kept here for ten minutes per (path, size,
modified time), sixteen images at most. At most READERS_AT_ONCE readers run at one time and one
image is read once however many ask for it; a person who has READERS_PER_PERSON requests waiting,
or a full queue, is told "busy" (each reader may use up to 768 MB). A file inside is served as
byte ranges of the .iso: the reader says where its bytes lie, nothing is extracted. Copying out
is a transfer task that copies those ranges into a folder; it writes no more than the files' sizes,
which may not add up to much more than the image itself, and stops before the pool or the
person's space is full.

Nothing here runs by itself: an image is read only when a person opens it.
"""

from __future__ import annotations

import importlib.util
import json
import os
import posixpath
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from backend.config import logger
from backend.fsutil import new_file
from backend.services import disc_image_reader as reader_rules

READER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "disc_image_reader.py")
TIME_LIMIT_S = 45.0
CACHE_TTL_S = 600.0
CACHE_MAX = 16
IMAGE_EXTS = (".iso",)
SEP = "::"  # how the File Explorer writes a place inside an image: <image>::<inner path>
_STEP = 1024 * 1024
READERS_AT_ONCE = 2  # reader processes running at one time
READERS_QUEUED_MAX = 6  # images being read or waiting for their turn; one more is "busy"
READERS_PER_PERSON = 2  # of those, started by one person
WAIT_S = TIME_LIMIT_S + 15.0  # how long a reading waits for its turn
ROOM_KEPT = 1024**3  # copying out stops before the pool has less than this free
ROOM_CHECK_EVERY = 64 * _STEP

_cache: OrderedDict[tuple[str, int, int], tuple[float, dict[str, Any]]] = OrderedDict()
_lock = threading.Lock()
_readers = threading.BoundedSemaphore(READERS_AT_ONCE)
_reading: dict[tuple[str, int, int], Future] = {}  # images being read now: later askers wait for it
_reading_by: dict[str, int] = {}


class ImageError(ValueError):
    """An image that can't be opened: `code` for the page, `status` for the answer."""

    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code, self.status, self.detail = code, status, detail


def available() -> bool:
    """Whether pycdlib is in this build."""
    return importlib.util.find_spec("pycdlib") is not None


def is_image_name(name: str) -> bool:
    return str(name or "").lower().endswith(IMAGE_EXTS)


def inner_path(inner: str | None) -> str:
    """A path inside the image, always absolute and never above its top."""
    raw = "/" + str(inner or "").replace("\\", "/").lstrip("/")
    if "\x00" in raw:
        raise ImageError("bad_path", 400, "Invalid path inside the image")
    return posixpath.normpath(raw).replace("//", "/") or "/"


_ERRORS = {
    "too_complex": ("too_complex", 422, "This disc image has too many files or folders to open here."),
    "not_an_image": ("not_an_image", 409, "This file can't be read as a disc image."),
    "no_reader": ("no_reader", 501, "This Kiboto can't open disc images (pycdlib is missing)."),
    "overclaimed": (
        "overclaimed",
        422,
        "The files in this disc image claim far more space than the image holds, so it can't be opened here.",
    ),
}
BUSY = ("busy", 429, "Kiboto is reading other disc images right now. Try again in a minute.")


def _run_reader(path: str) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [sys.executable, "-I", READER, path],
            capture_output=True,
            text=True,
            timeout=TIME_LIMIT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ImageError("too_complex", 422, "Reading this disc image took too long.") from None
    try:
        out = json.loads(proc.stdout or "{}")
    except ValueError:
        out = {}
    if proc.returncode == 0 and isinstance(out.get("dirs"), dict):
        return out
    code = str(out.get("error") or "")
    if code in _ERRORS:
        raise ImageError(*_ERRORS[code])
    logger.warning("[DiscImage] reader stopped (%s) for %s: %s", proc.returncode, path, (proc.stderr or "")[-300:])
    raise ImageError("unsupported", 422, "This kind of disc image can't be opened here.")


def _key(path: str) -> tuple[str, int, int]:
    st = os.stat(path)
    return path, st.st_size, st.st_mtime_ns


def is_cached(path: str, now: float | None = None) -> bool:
    """Whether the image's directory is known, so opening it reads nothing from the disk."""
    now = time.time() if now is None else now
    try:
        key = _key(path)
    except OSError:
        return False
    with _lock:
        hit = _cache.get(key)
        return bool(hit and now - hit[0] < CACHE_TTL_S)


def directory(path: str, now: float | None = None, who: str = "") -> dict[str, Any]:
    """The image's whole directory, from the cache or read now (for the person `who`)."""
    now = time.time() if now is None else now
    key = _key(path)
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            _cache.move_to_end(key)
            return hit[1]
    return _read_once(key, path, now, (who or "").lower())


def _join_reading(key: tuple[str, int, int], who: str) -> tuple[Future, bool]:
    """The reading of this image under way, or a new one (True) when there is room for it. Each
    request waiting counts for its person, whoever started the reading."""
    with _lock:
        if who and _reading_by.get(who, 0) >= READERS_PER_PERSON:
            raise ImageError(*BUSY)
        pending = _reading.get(key)
        mine = pending is None
        if pending is None:
            if len(_reading) >= READERS_QUEUED_MAX:
                raise ImageError(*BUSY)
            pending = _reading[key] = Future()
        if who:
            _reading_by[who] = _reading_by.get(who, 0) + 1
        return pending, mine


def _leave_reading(key: tuple[str, int, int], who: str, mine: bool) -> None:
    with _lock:
        if mine:
            _reading.pop(key, None)
        if who:
            left = _reading_by.get(who, 0) - 1
            if left > 0:
                _reading_by[who] = left
            else:
                _reading_by.pop(who, None)


def _read_once(key: tuple[str, int, int], path: str, now: float, who: str) -> dict[str, Any]:
    """Reads the image once: a second request for it while it is read waits for that reading."""
    pending, mine = _join_reading(key, who)
    try:
        if not mine:
            try:
                return pending.result(timeout=WAIT_S + TIME_LIMIT_S + 5.0)
            except FutureTimeout:
                raise ImageError(*BUSY) from None
        try:
            data = _read_in_turn(path)
        except ImageError as e:
            pending.set_exception(e)
            raise
        with _lock:
            _cache[key] = (now, data)
            _cache.move_to_end(key)
            while len(_cache) > CACHE_MAX:
                _cache.popitem(last=False)
        pending.set_result(data)
        return data
    finally:
        if mine and not pending.done():  # the reading failed some other way: those waiting hear "busy"
            pending.set_exception(ImageError(*BUSY))
        _leave_reading(key, who, mine)


def _read_in_turn(path: str) -> dict[str, Any]:
    if not _readers.acquire(timeout=WAIT_S):
        raise ImageError(*BUSY)
    try:
        return _run_reader(path)
    finally:
        _readers.release()


def forget_all() -> None:
    with _lock:
        _cache.clear()


def _public(row: dict[str, Any], inner_dir: str) -> dict[str, Any]:
    return {
        "name": row["name"],
        "inner": posixpath.join(inner_dir, row["name"]),
        "is_dir": bool(row["is_dir"]),
        "size": int(row.get("size") or 0),
        "mtime": row.get("mtime"),
        "readable": bool(row["is_dir"]) or row.get("extents") is not None,
    }


def browse(path: str, inner: str | None, offset: int = 0, limit: int = 1000, who: str = "") -> dict[str, Any]:
    """One folder inside the image, folders first, then by name."""
    data = directory(path, who=who)
    where = inner_path(inner)
    rows = data["dirs"].get(where)
    if rows is None:
        raise ImageError("not_found", 404, "There is no such folder in this disc image.")
    shown = sorted((_public(r, where) for r in rows), key=lambda r: (not r["is_dir"], r["name"].lower()))
    start = max(0, int(offset))
    page = shown[start : start + max(1, min(int(limit), 5000))]
    total_bytes = sum(int(r.get("size") or 0) for rs in data["dirs"].values() for r in rs if not r["is_dir"])
    return {
        "entries": page,
        "total": len(shown),
        "offset": start,
        "inner": where,
        "label": data.get("label") or "",
        "format": data.get("format") or "iso9660",
        "hybrid": bool(data.get("hybrid")),
        "files_bytes": total_bytes,
    }


def lookup(path: str, inner: str | None, who: str = "") -> dict[str, Any]:
    """The entry at `inner`, with its extents for a file."""
    data = directory(path, who=who)
    where = inner_path(inner)
    if where == "/":
        return {"name": "", "is_dir": True, "size": 0}
    folder, name = posixpath.split(where)
    for row in data["dirs"].get(folder) or []:
        if row["name"] == name:
            return row
    raise ImageError("not_found", 404, "There is no such file in this disc image.")


def readable_file(path: str, inner: str | None, who: str = "") -> tuple[dict[str, Any], list[list[int]]]:
    row = lookup(path, inner, who)
    if row["is_dir"]:
        raise ImageError("is_folder", 400, "That is a folder in the disc image.")
    extents = row.get("extents")
    if extents is None:
        raise ImageError("unreadable", 422, "This file in the disc image can't be read here.")
    return row, extents


def read_span(path: str, extents: list[list[int]], first: int, length: int) -> Iterator[bytes]:
    """Bytes first..first+length of a file made of `extents`, read from the image."""
    with open(path, "rb") as f:
        pos = 0
        for off, n in extents:
            if length <= 0:
                break
            end = pos + n
            if end <= first:
                pos = end
                continue
            skip = max(0, first - pos)
            f.seek(off + skip)
            left = min(n - skip, length)
            while left > 0:
                data = f.read(min(left, _STEP))
                if not data:
                    return
                left -= len(data)
                length -= len(data)
                first += len(data)
                yield data
            pos = end


def _tree(path: str, inner: str, who: str = "") -> list[tuple[str, dict[str, Any]]]:
    """(path relative to the copy's top, row) for an entry and, for a folder, all below it."""
    row = lookup(path, inner, who)
    top = posixpath.basename(inner_path(inner)) or os.path.splitext(os.path.basename(path))[0]
    out = [(top, row)]
    if not row["is_dir"]:
        return out
    data = directory(path, who=who)
    stack = [(inner_path(inner), top)]
    while stack:
        here, rel = stack.pop()
        for kid in data["dirs"].get(here) or []:
            kid_rel = f"{rel}/{kid['name']}"
            out.append((kid_rel, kid))
            if kid["is_dir"]:
                stack.append((posixpath.join(here, kid["name"]), kid_rel))
    return out


def plan_extract(path: str, inners: list[str], who: str = "") -> list[tuple[str, dict[str, Any]]]:
    plan: list[tuple[str, dict[str, Any]]] = []
    for inner in inners:
        plan.extend(_tree(path, inner, who))
    return plan


class Budget:
    """What copying out may still write: no more than `limit` bytes (what it planned), no more than
    `allowed` (the person's space left, None when no limit applies), and never the pool's last
    ROOM_KEPT, looked at again every ROOM_CHECK_EVERY bytes."""

    def __init__(self, dest_dir: str, limit: int, allowed: int | None) -> None:
        self.dest_dir, self.limit, self.allowed = dest_dir, limit, allowed
        self.written = self._since = 0

    def spend(self, n: int) -> None:
        self.written += n
        if self.written > self.limit:
            raise ImageError("overclaimed", 422, "The copy stopped: the disc image held more than it said.")
        if self.allowed is not None and self.written > self.allowed:
            raise ImageError("over_quota", 507, "The copy stopped: it would go over your space.")
        self._since += n
        if self._since >= ROOM_CHECK_EVERY:
            self._since = 0
            self.check_room(0)

    def check_room(self, need: int) -> None:
        if shutil.disk_usage(self.dest_dir).free < need + ROOM_KEPT:
            raise ImageError("no_room", 507, "There is not enough free space in that folder for this copy.")


def _copy_one(path: str, row: dict[str, Any], dest: str, progress: Any, budget: Budget | None = None) -> None:
    part = f"{dest}.kiboto-part"
    try:
        with open(part, "wb", opener=new_file) as out:
            for data in read_span(path, row["extents"], 0, int(row["size"])):
                progress.checkpoint()
                if budget is not None:
                    budget.spend(len(data))
                out.write(data)
                progress.add_bytes(len(data))
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _place(dest_dir: str, rel: str, on_conflict: str) -> str | None:
    """Where an entry lands; None to skip it. A name that is taken gets "name (2)" with
    keep_both, and is left alone with skip."""
    target = os.path.join(dest_dir, *rel.split("/"))
    if not os.path.lexists(target):
        return target
    if on_conflict == "skip":
        return None
    stem, ext = os.path.splitext(target)
    n = 2
    while os.path.lexists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def copy_out(
    path: str,
    plan: list[tuple[str, dict[str, Any]]],
    dest_dir: str,
    on_conflict: str,
    progress: Any,
    budget: Budget | None = None,
) -> dict[str, int]:
    """Copies the planned entries into dest_dir. Folders are made as they come; a top entry whose
    name is taken lands under its free name, with everything below it. With a budget, the copy
    stops (ImageError) when it would write more than the budget allows."""
    from backend import owned

    real_dest = os.path.realpath(dest_dir)
    renamed: dict[str, str] = {}
    done = {"files": 0, "skipped": 0}
    for rel, row in plan:
        progress.checkpoint()
        top, _, rest = rel.partition("/")
        if not rest:
            spot = _place(dest_dir, top, on_conflict)
            if spot is None:
                renamed[top] = ""
                done["skipped"] += 1
                continue
            renamed[top] = os.path.basename(spot)
        if renamed.get(top) == "":
            continue
        target = os.path.join(dest_dir, renamed[top], *(rest.split("/") if rest else []))
        if os.path.commonpath([real_dest, os.path.realpath(os.path.dirname(target))]) != real_dest:
            raise ImageError("bad_path", 400, "A name in the disc image leads out of the folder.")
        progress.current(rel)
        if row["is_dir"]:
            owned.make_dirs(target)
            continue
        if row.get("extents") is None:
            done["skipped"] += 1
            continue
        owned.make_dirs(os.path.dirname(target))
        _copy_one(path, row, target, progress, budget)
        owned.like_folder(target)
        progress.file_done()
        done["files"] += 1
    return done


def planned_bytes(plan: list[tuple[str, dict[str, Any]]]) -> int:
    return sum(int(row.get("size") or 0) for _, row in plan if not row["is_dir"] and row.get("extents") is not None)


def size_cap(path: str) -> int:
    """The most the files of an image may add up to: files that share their bytes (allowed in ISO
    9660 and UDF, used by installers for files that are the same) can't multiply it beyond this."""
    return os.path.getsize(path) * reader_rules.SHARED_MAX + reader_rules.SHARED_SLACK


def _budget_for(path: str, plan: list[tuple[str, dict[str, Any]]], dest_dir: str, owner: str, hold: str) -> Budget:
    """Refuses a copy that is larger than the image allows, than the folder's free space or than the
    person's space (which then holds the planned bytes until release_upload(owner, hold))."""
    from backend.services.user_spaces import QuotaExceeded, check_upload

    total = planned_bytes(plan)
    if total > size_cap(path):
        raise ImageError(*_ERRORS["overclaimed"])
    budget = Budget(dest_dir, total, None)
    budget.check_room(total)
    try:
        budget.allowed = check_upload(owner, dest_dir, total, key=hold)
    except QuotaExceeded as e:
        raise ImageError("over_quota", 507, str(e)) from None
    return budget


def start_copy_out(path: str, inners: list[str], dest_dir: str, on_conflict: str, owner: str) -> Any:
    """Starts copying entries out of an image as a background transfer; returns the task."""
    from backend.services.fs_transfer import transfer_manager
    from backend.services.user_spaces import release_upload

    plan = plan_extract(path, inners, owner)
    files = [row for _, row in plan if not row["is_dir"]]
    hold = f"disc-image-{uuid.uuid4().hex[:12]}"
    budget = _budget_for(path, plan, dest_dir, owner, hold)

    def work(task: Any, progress: Any) -> None:
        try:
            _run_copy(path, plan, dest_dir, on_conflict, progress, budget)
        finally:
            release_upload(owner, hold)

    try:
        return transfer_manager.submit_work(
            action="archive_extract",
            sources=[path],
            destination=dest_dir,
            owner=owner,
            totals=(len(files), sum(int(r.get("size") or 0) for r in files)),
            work=work,
            name=f"image-extract-{uuid.uuid4().hex[:8]}",
        )
    except (OSError, RuntimeError):
        release_upload(owner, hold)
        raise


def _run_copy(
    path: str,
    plan: list[tuple[str, dict[str, Any]]],
    dest_dir: str,
    on_conflict: str,
    progress: Any,
    budget: Budget | None = None,
) -> None:
    result = copy_out(path, plan, dest_dir, on_conflict, progress, budget)
    logger.info("[DiscImage] copied %d file(s) out of %s (%d skipped)", result["files"], path, result["skipped"])
