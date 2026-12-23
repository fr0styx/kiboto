"""How fast a cloud sync run goes (later-sync): bytes per second over the run's lifetime.

rclone already counts what it moved and prints it in its stats lines ("Transferred: 1.2 GiB / 3 GiB, ...",
then "Elapsed time: 1m5s"). While a pair runs, rclone writes its log, with those lines every few seconds,
into a file of its own on the system disk (DATA_DIR, never a pool drive, so nothing wakes a drive). Sync Hub
reads only what is new in it when the Sync window asks, and keeps the run's samples in memory. When the run
ends the whole log goes back to the run's summary (as rclone's printed output did before) and its samples,
thinned out, go with the run into Sync Hub's history; the file is removed. Nothing is started for it:
rclone is the one program that runs, as it always did, with two more flags.
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from typing import Any

STATS_EVERY_S = 5
MAX_POINTS = 60
FOLDER = "bisync-speed"  # beside Sync Hub's pairs and history, on the system disk
# one read of a running log at most this much; a longer log is read from its end on (only the stats matter)
READ_LIMIT = 4 * 1024 * 1024

_PAIR_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_BYTES = re.compile(
    r"Transferred:\s+([0-9]+(?:\.[0-9]+)?)\s*(Bytes|B|KiB|MiB|GiB|TiB|PiB|kB|KB|MB|GB|TB|K|M|G|T)\b(?:\s*/)?"
)
_ELAPSED = re.compile(r"Elapsed time:\s*((?:[0-9.]+d)?(?:[0-9.]+h)?(?:[0-9.]+m(?!s))?(?:[0-9.]+s)?(?:[0-9.]+ms)?)")
_PART = re.compile(r"([0-9.]+)(ms|d|h|m|s)")
_UNIT = {
    "B": 1,
    "Bytes": 1,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
    "TiB": 1024**4,
    "PiB": 1024**5,
    "kB": 1000,
    "KB": 1000,
    "MB": 1000**2,
    "GB": 1000**3,
    "TB": 1000**4,
    "K": 1024,
    "M": 1024**2,
    "G": 1024**3,
    "T": 1024**4,
}
_PER = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")

# the runs going now: pair id -> its log file, how far it was read, its samples (seconds, bytes so far)
_LIVE: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def _path(pair_id: str, data_dir: str) -> str:
    if not _PAIR_ID.match(pair_id or ""):
        raise ValueError("Invalid sync pair ID.")
    return os.path.join(data_dir, FOLDER, f"{pair_id}.log")


def _seconds(text: str) -> float | None:
    parts = _PART.findall(text or "")
    if not parts:
        return None
    return sum(float(n) * _PER[u] for n, u in parts)


def samples_from(text: str) -> list[tuple[float, int]]:
    """(seconds since the start, bytes moved so far) for each stats block in rclone's log."""
    out: list[tuple[float, int]] = []
    pending: int | None = None
    for raw in (text or "").splitlines():
        line = _COLOUR.sub("", raw)
        m = _BYTES.search(line)
        if m:
            pending = max(0, int(round(float(m.group(1)) * _UNIT.get(m.group(2), 1))))
            continue
        e = _ELAPSED.search(line)
        if e and pending is not None:
            secs = _seconds(e.group(1))
            if secs is not None and (not out or secs > out[-1][0]):
                out.append((round(secs, 1), pending))
            pending = None
    return out


def _thin(points: list[tuple[float, int]], most: int) -> list[tuple[float, int]]:
    """At most `most` of the points, evenly spread, the last one always kept."""
    if len(points) <= most:
        return list(points)
    step = len(points) / most
    picked = [points[min(len(points) - 1, int(i * step))] for i in range(most - 1)]
    return [*picked, points[-1]]


def _rates(points: list[tuple[float, int]]) -> list[tuple[float, int]]:
    """Bytes per second between each sample and the one before it (the first from the start)."""
    out: list[tuple[float, int]] = []
    prev_t, prev_b = 0.0, 0
    for t_s, b in points:
        span = t_s - prev_t
        out.append((t_s, max(0, int(round((b - prev_b) / span))) if span > 0 else 0))
        prev_t, prev_b = t_s, b
    return out


def summary(points: list[tuple[float, int]], started_at: float | None = None) -> dict[str, Any] | None:
    """The speed of a run: its graph (seconds, bytes per second), now, average and peak. None without samples."""
    if not points:
        return None
    rates = _rates(points)
    last_t, last_b = points[-1]
    out: dict[str, Any] = {
        "samples": [[t_s, r] for t_s, r in _rates(_thin(points, MAX_POINTS))],
        "now": rates[-1][1],
        "average": int(round(last_b / last_t)) if last_t > 0 else 0,
        "peak": max(r for _, r in rates),
        "bytes": last_b,
        "seconds": last_t,
        "every": STATS_EVERY_S,
    }
    if started_at:
        out["started_at"] = float(started_at)
    return out


def start(pair_id: str, data_dir: str) -> str:
    """A run of the pair begins: its log file in `data_dir` (empty, only Kiboto's) and a place for its samples."""
    path = _path(pair_id, data_dir)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    os.close(os.open(path, flags, 0o600))
    with _LOCK:
        _LIVE[pair_id] = {"path": path, "offset": 0, "carry": "", "points": [], "started_at": time.time()}
    return path


def rclone_flags(path: str) -> list[str]:
    """rclone writes its log, with its stats every few seconds, into the run's file."""
    return [f"--stats={STATS_EVERY_S}s", f"--log-file={path}"]


def _read_new(entry: dict[str, Any], limit: int | None) -> str:
    """What rclone wrote since the last look (from the end on when more than `limit` is new)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(entry["path"], flags)
    except OSError:
        return ""
    try:
        size = os.fstat(fd).st_size
        start_at = entry["offset"]
        if size < start_at:
            start_at = 0
        if limit is not None and size - start_at > limit:
            start_at = size - limit
            entry["carry"] = ""
        os.lseek(fd, start_at, os.SEEK_SET)
        chunks = []
        left = size - start_at
        while left > 0:
            chunk = os.read(fd, min(left, 1024 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        entry["offset"] = start_at + sum(len(c) for c in chunks)
    finally:
        os.close(fd)
    return b"".join(chunks).decode("utf-8", "replace")


def _take(entry: dict[str, Any], text: str) -> None:
    """Adds the samples in newly read text; a half-written last line waits for the next look."""
    whole = entry["carry"] + text
    cut = whole.rfind("\n") + 1
    entry["carry"] = whole[cut:]
    # a stats block is three lines: keep the last unfinished block for the next look as well
    body = whole[:cut]
    tail_at = body.rfind("Transferred:")
    if tail_at != -1 and "Elapsed time:" not in body[tail_at:]:
        block_start = body.rfind("\n", 0, tail_at) + 1
        entry["carry"] = body[block_start:] + entry["carry"]
        body = body[:block_start]
    for t_s, b in samples_from(body):
        if not entry["points"] or t_s > entry["points"][-1][0]:
            entry["points"].append((t_s, b))


def live(pair_id: str) -> dict[str, Any] | None:
    """The speed of the pair's run going now (None when none is, or before its first stats)."""
    with _LOCK:
        entry = _LIVE.get(pair_id)
        if entry is None:
            return None
        _take(entry, _read_new(entry, READ_LIMIT))
        return summary(entry["points"], entry["started_at"])


def finish(pair_id: str) -> tuple[str, dict[str, Any] | None]:
    """The run ended: rclone's whole log (for the run's summary) and its speed; the file is removed."""
    with _LOCK:
        entry = _LIVE.pop(pair_id, None)
    if entry is None:
        return "", None
    entry["offset"] = 0
    entry["carry"] = ""
    entry["points"] = []
    text = _read_new(entry, None)
    _take(entry, text + "\n")
    with contextlib.suppress(OSError):  # already gone: nothing to tidy
        os.unlink(entry["path"])
    return text, summary(entry["points"], entry["started_at"])


def drop(pair_id: str) -> None:
    """A run that stopped before it ended (an error before rclone ran): forget it and remove its file."""
    with _LOCK:
        entry = _LIVE.pop(pair_id, None)
    if entry is not None:
        with contextlib.suppress(OSError):  # already gone: nothing to tidy
            os.unlink(entry["path"])
