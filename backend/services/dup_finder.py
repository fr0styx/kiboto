"""Identical files in the folders one person may read: File Explorer's Free up space (D3).

It runs only when the person asks, as a job in Jobs they can cancel, never on a timer: it reads
the listing of every folder they may read, which wakes sleeping disks, and then the contents of
the files that have the same size as another one (a piece of each first, all of those that still
match after that). Files under MIN_SIZE are left out unless the person asks for smaller ones,
links are never followed, snapshots, Recycle Bins and the system's own folders are skipped, and
no other person's private folder is entered, not even by an administrator. The same file seen
twice (a hard link, a folder mounted in two places) is one file, never a copy of itself.

The result is kept per person until their next run, the sets that free the most space first,
at most MAX_SETS of them. It does not depend on Kib's index, so every kind of file is in it,
videos included, in every folder the person may read.
"""

from __future__ import annotations

import contextlib
import hashlib
import heapq
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from backend.config import DATA_DIR, logger
from backend.encrypted_places import inside_encrypted
from backend.fsutil import atomic_write_json, is_protected, locked_json, read_json
from backend.services.storage_analyzer import SKIP_DIRS, kind_of

RESULT_DIR = os.path.join(DATA_DIR, "duplicate_files")
MIN_SIZE = 1 << 20  # smaller files free little space and cost a read each
SMALLEST = 4096  # the least a person may ask for
PIECE = 64 * 1024  # read from each end of a file before reading it all
CHUNK = 1 << 20
MAX_SETS = 1000  # kept per person, the largest waste first
MAX_FILES = 1_000_000  # files considered in one run; past it the result says it is partial
# the folders of /mnt on Unraid that are not one drive's view of the shared folders (browse.py)
UNRAID_OWN = frozenset({"user", "remotes", "disks", "addons", "rootshare", "storage"})


@dataclass
class _File:
    path: str
    size: int
    mtime_ns: int
    dev: int
    ino: int


@dataclass
class _Walked:
    by_size: dict[int, list[_File]] = field(default_factory=dict)
    files: int = 0
    errors: int = 0
    capped: bool = False


def on_unraid() -> bool:
    """Whether the shared folders are Unraid's /mnt/user, where every drive and pool shows the
    same files again as /mnt/<drive>/<share>."""
    try:
        from backend.hardware.pal.base import PlatformType
        from backend.hardware.pal_storage import get_storage_platform

        return get_storage_platform().get_platform_type() == PlatformType.UNRAID
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def skipped_name(name: str) -> bool:
    """Snapshots, Recycle Bins, hidden and system folders: never looked into."""
    return name.startswith((".", "@", "#")) or name in SKIP_DIRS


def drive_view(path: str) -> bool:
    """On Unraid, /mnt/<drive or pool> holds a part of the same files /mnt/user shows whole: a
    copy found there would be the file itself."""
    parts = path.strip("/").split("/")
    return len(parts) == 2 and parts[0] == "mnt" and parts[1] not in UNRAID_OWN


def walk(
    roots: Iterable[str],
    may_enter: Callable[[str], bool],
    may_read: Callable[[str], bool],
    cancel: threading.Event,
    min_size: int = MIN_SIZE,
    progress: Callable[[int], object] | None = None,
    unraid: bool = False,
) -> _Walked:
    """Every file of at least `min_size` bytes in a folder `may_read` allows, below folders
    `may_enter` allows; without following links. `progress(files)` now and then."""
    out = _Walked()
    seen: set[tuple[int, int]] = set()
    stack = [os.path.realpath(r) for r in roots]
    last = time.monotonic()
    while stack and not cancel.is_set():
        folder = stack.pop()
        readable = may_read(folder)
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            out.errors += 1
            continue
        for e in entries:
            # an encrypted folder's names and fingerprints would be kept in the result outside it
            if skipped_name(e.name) or is_protected(e.path) or inside_encrypted(e.path, resolve=False):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if not (unraid and drive_view(e.path)) and may_enter(e.path):
                        stack.append(e.path)
                    continue
                if not readable or not e.is_file(follow_symlinks=False):
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                out.errors += 1
                continue
            if st.st_size < min_size or (st.st_dev, st.st_ino) in seen:
                continue
            seen.add((st.st_dev, st.st_ino))
            out.by_size.setdefault(st.st_size, []).append(
                _File(e.path, st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino)
            )
            out.files += 1
            if out.files >= MAX_FILES:
                out.capped = True
                return out
        if progress and time.monotonic() - last > 2:
            progress(out.files)
            last = time.monotonic()
    return out


def _open(f: _File) -> int | None:
    """The file opened for reading, only when it is still the file the walk saw."""
    try:
        fd = os.open(f.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    st = os.fstat(fd)
    if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != (f.dev, f.ino, f.size, f.mtime_ns):
        os.close(fd)
        return None
    return fd


def _digest(f: _File, whole: bool, cancel: threading.Event, read: list[int]) -> bytes | None:
    """Its first and last PIECE (or all of it); None when it changed, went or can't be read."""
    fd = _open(f)
    if fd is None:
        return None
    h = hashlib.blake2b(digest_size=20)
    try:
        if not whole:
            h.update(os.pread(fd, PIECE, 0))
            if f.size > PIECE:
                h.update(os.pread(fd, PIECE, max(PIECE, f.size - PIECE)))
            read[0] += min(f.size, 2 * PIECE)
            return h.digest()
        offset = 0
        while offset < f.size:
            if cancel.is_set():
                return None
            block = os.pread(fd, CHUNK, offset)
            if not block:
                break
            h.update(block)
            offset += len(block)
            read[0] += len(block)
        return h.digest() if offset == f.size else None
    except OSError:
        return None
    finally:
        os.close(fd)


def _split(
    files: list[_File],
    whole: bool,
    cancel: threading.Event,
    read: list[int],
    errors: list[int],
    tick: Callable[[], object] | None = None,
) -> list[list[_File]]:
    groups: dict[bytes, list[_File]] = {}
    for f in files:
        if cancel.is_set():
            return []
        d = _digest(f, whole, cancel, read)
        if tick:  # after every file: a folder of same-size videos still shows how far it got
            tick()
        if d is None:
            errors[0] += 1
            continue
        groups.setdefault(d, []).append(f)
    return [g for g in groups.values() if len(g) > 1]


def compare(
    walked: _Walked, cancel: threading.Event, progress: Callable[[int, float], object] | None = None
) -> tuple[list[list[_File]], int, int]:
    """Same size, then the same ends, then the same content. Returns the sets, the bytes read and
    the files that changed or could not be read on the way."""
    candidates = sorted((s for s, fs in walked.by_size.items() if len(fs) > 1), reverse=True)
    total = sum(s * len(walked.by_size[s]) for s in candidates) or 1
    read, errors, done = [0], [0], 0
    sets: list[list[_File]] = []
    last = [time.monotonic()]

    def tick() -> None:
        if progress and time.monotonic() - last[0] > 2:
            progress(read[0], min(99.0, 100.0 * done / total))
            last[0] = time.monotonic()

    for size in candidates:
        if cancel.is_set():
            break
        for ends in _split(walked.by_size[size], False, cancel, read, errors, tick):
            # a file no longer than its two ends was read whole already
            sets += [ends] if size <= 2 * PIECE else _split(ends, True, cancel, read, errors, tick)
        done += size * len(walked.by_size[size])
        tick()
    return sets, read[0], errors[0]


def _set_of(files: list[_File]) -> dict[str, Any]:
    files = sorted(files, key=lambda f: f.path)
    size = files[0].size
    return {
        "id": hashlib.blake2b("\0".join(f.path for f in files).encode(), digest_size=8).hexdigest(),
        "size": size,
        "kind": kind_of(os.path.basename(files[0].path)),
        "wasted": size * (len(files) - 1),
        "files": [{"path": f.path, "mtime_ns": f.mtime_ns, "dev": f.dev, "ino": f.ino} for f in files],
    }


def summary(sets: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    """The kept result: the MAX_SETS largest sets, and the totals of all of them."""
    top = heapq.nlargest(MAX_SETS, sets, key=lambda s: s["wasted"])
    return {**extra, "total_sets": len(sets), "wasted_bytes": sum(s["wasted"] for s in sets), "sets": top}


def find(
    roots: Iterable[str],
    may_enter: Callable[[str], bool],
    may_read: Callable[[str], bool],
    cancel: threading.Event | None = None,
    min_size: int = MIN_SIZE,
    report: Callable[..., object] | None = None,
) -> dict[str, Any]:
    """The whole search: the walk, then the comparing; `report(files=, read=, percent=)`."""
    cancel = cancel or threading.Event()
    say = report or (lambda **_kw: None)
    walked = walk(
        roots, may_enter, may_read, cancel, min_size, lambda n: say(files=n, read=0, percent=None), on_unraid()
    )
    sets, read, errors = compare(walked, cancel, lambda r, p: say(files=walked.files, read=r, percent=p))
    return summary(
        [_set_of(s) for s in sets],
        scanned_at=time.time(),
        complete=not cancel.is_set() and not walked.capped,
        capped=walked.capped,
        min_size=min_size,
        files=walked.files,
        read_bytes=read,
        errors=walked.errors + errors,
    )


def _result_path(username: str) -> str:
    name = re.sub(r"[^a-z0-9_.-]", "_", username.lower())[:100] or "_"
    base = os.path.normpath(RESULT_DIR)
    path = os.path.normpath(os.path.join(base, name + ".json"))
    if not path.startswith(base + os.sep):
        raise ValueError("unusable name")
    return path


def last_result(username: str) -> dict[str, Any] | None:
    """The person's last result, or None; one kept for another name (two names made the same file
    name) is not theirs."""
    data = read_json(_result_path(username), default=None)
    if not isinstance(data, dict) or data.get("owner") != username.lower():
        return None
    return data


def forget(username: str, paths: Iterable[str]) -> None:
    """Files moved to the Recycle Bin leave the kept result; a set left with one file goes."""
    gone = set(paths)
    path = _result_path(username)
    with locked_json(path):
        data = last_result(username)
        if not data or not gone:
            return
        sets, dropped = [], 0
        for s in data.get("sets") or []:
            files = [f for f in s["files"] if f["path"] not in gone]
            if len(files) > 1:
                sets.append({**s, "files": files, "wasted": s["size"] * (len(files) - 1)})
            else:
                dropped += 1
        freed = sum(s["wasted"] for s in data.get("sets") or []) - sum(s["wasted"] for s in sets)
        data.update(
            sets=sets,
            total_sets=max(0, int(data.get("total_sets") or 0) - dropped),
            wasted_bytes=max(0, int(data.get("wasted_bytes") or 0) - freed),
        )
        atomic_write_json(path, data)


_RUNNING: dict[str, tuple[str, threading.Event]] = {}  # person -> (job id, its cancel)
_LOCK = threading.Lock()


def running(username: str) -> str | None:
    """The job id of the person's search while one runs."""
    with _LOCK:
        got = _RUNNING.get(username.lower())
    return got[0] if got else None


def _spawn(work: Callable[[], None], name: str) -> None:
    threading.Thread(target=work, name=name, daemon=True).start()


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def start(
    username: str,
    roots: list[str],
    may_enter: Callable[[str], bool],
    may_read: Callable[[str], bool],
    min_size: int = MIN_SIZE,
) -> str:
    """Starts the person's search in the background; returns its job id. One at a time each."""
    from backend.services.jobs import job_manager

    who = username.lower()
    path = _result_path(who)
    with _LOCK:
        if who in _RUNNING:
            raise RuntimeError("already_running")
        cancel = threading.Event()
        job = job_manager.register(
            "dup_files", "Looking for duplicate files", owner=username, cancel=cancel.set, title_id="jobs.dup_files"
        )
        _RUNNING[who] = (job.id, cancel)

    def report(files: int, read: int, percent: float | None) -> None:
        job_manager.update(
            job.id,
            percent=percent,
            detail=f"{files} files, {_human(read)} read",
            detail_id="jobs.dup_files_detail",
            detail_params={"files": files, "read_bytes": read},
        )

    def run() -> None:
        status, error = "done", None
        try:
            result = find(roots, may_enter, may_read, cancel, min_size, report)
            if cancel.is_set():  # stopped: the last whole search stays, not this part of one
                status = "cancelled"
            else:
                os.makedirs(RESULT_DIR, mode=0o700, exist_ok=True)
                with locked_json(path):
                    atomic_write_json(path, {**result, "owner": who})
        except (OSError, ValueError) as e:
            status, error = "error", str(e)
            logger.warning("dup_finder: the search for %s failed: %s", who, e)
        finally:
            with _LOCK:
                _RUNNING.pop(who, None)
            job_manager.finish(job.id, status=status, error=error)

    _spawn(run, f"dup-files-{who}")
    return job.id


def public(data: dict[str, Any], readable: Callable[[str], bool], offset: int, limit: int) -> dict[str, Any]:
    """One page of a kept result as the page reads it: only files the person may still read
    (their access may have changed since), each set with its places, newest and oldest."""
    sets = []
    for s in data.get("sets") or []:
        files = [f for f in s["files"] if readable(f["path"])]
        if len(files) > 1:
            sets.append({**s, "files": files, "wasted": s["size"] * (len(files) - 1)})
    page = []
    for s in sets[offset : offset + limit]:
        times = [f["mtime_ns"] for f in s["files"]]
        page.append(
            {
                "id": s["id"],
                "size": s["size"],
                "kind": s["kind"],
                "wasted": s["wasted"],
                "files": [
                    {
                        "path": f["path"],
                        "name": os.path.basename(f["path"]),
                        "dir": os.path.dirname(f["path"]),
                        "mtime": f["mtime_ns"] / 1e9,
                        "newest": f["mtime_ns"] == max(times),
                        "oldest": f["mtime_ns"] == min(times),
                    }
                    for f in s["files"]
                ],
            }
        )
    hidden = len(data.get("sets") or []) - len(sets)
    keys = ("scanned_at", "complete", "capped", "min_size", "files", "read_bytes", "errors")
    return {
        **{k: data.get(k) for k in keys},
        "total_sets": max(0, int(data.get("total_sets") or 0) - hidden),
        "wasted_bytes": sum(s["wasted"] for s in sets) if hidden else int(data.get("wasted_bytes") or 0),
        "shown_sets": len(sets),
        "offset": offset,
        "sets": page,
    }


def recorded(data: dict[str, Any] | None) -> dict[str, tuple[str, dict[str, Any]]]:
    """Each file of a kept result: (its set's id, what the search saw of it)."""
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for s in (data or {}).get("sets") or []:
        for f in s["files"]:
            out[f["path"]] = (s["id"], {**f, "size": s["size"]})
    return out


def still_as_seen(path: str, seen: dict[str, Any]) -> bool:
    """The file is still the one the search saw: a plain file, same size and time (and the same
    file, when the search kept which one)."""
    with contextlib.suppress(OSError):  # gone or unreadable: not as seen
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size != seen.get("size"):
            return False
        if seen.get("mtime_ns") is not None and st.st_mtime_ns != seen["mtime_ns"]:
            return False
        return seen.get("ino") is None or (st.st_dev, st.st_ino) == (seen.get("dev"), seen["ino"])
    return False
