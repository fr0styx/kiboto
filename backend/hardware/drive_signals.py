"""Signs of trouble a drive's own S.M.A.R.T. values don't show: read and write errors the kernel
logged for it, blocks its storage pool found damaged on it, and requests it answered slowly.

Nothing here wakes a drive or runs anything when a page asks: signals_for() only reads what was
gathered before. refresh() runs with the SMART poller's verdict pass (every 30 minutes): one
read of the kernel log for all drives, and one of /proc/diskstats (kernel counters in memory).
The pool check (pool_alerts, every 5 minutes) hands over the per-drive error counts it read from
zpool status or Unraid anyway (note_pools).
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

from backend.config import logger

# Kernel lines that name a failed read or write on a drive, e.g.
#   "I/O error, dev sdb, sector 1234 op 0x0:(READ) ..." (and "blk_update_request: I/O error, dev sdb")
#   "critical medium error, dev sdb, sector 1234 ..."
#   "Buffer I/O error on dev sdb1, logical block 0, async page read"
#   "nvme0n1: I/O Cmd(0x2) @ LBA 1234, 8 blocks, I/O Error (sct 0x2 / sc 0x81)"
_LINE_RES = (
    re.compile(r"(?:I/O error|medium error), dev (sd[a-z]+|nvme\d+n\d+|vd[a-z]+)", re.I),
    re.compile(r"Buffer I/O error on (?:dev(?:ice)? )?(sd[a-z]+|nvme\d+n\d+|vd[a-z]+)", re.I),
    re.compile(r"\b(nvme\d+n\d+): I/O Cmd\(.*I/O Error", re.I),
)
_PART = re.compile(r"^(sd[a-z]+|vd[a-z]+)\d+$|^(nvme\d+n\d+)p\d+$")
KERNEL_LINES = 2000
SLOW_MIN_OPS = 500  # fewer requests than this in a half hour say nothing about speed
SLOW_MS = {"hdd": 200.0, "ssd": 50.0}  # average time per request that counts as slow
MIN_WINDOW_S = 600

_lock = threading.Lock()
_kernel: dict[str, Any] = {"read": False, "counts": {}}
_pools: dict[str, Any] = {"io": {}, "cksum": {}}
_io: dict[str, Any] = {"at": None, "stats": {}, "slow": {}}


def _whole(dev: str) -> str:
    m = _PART.match(dev)
    return (m.group(1) or m.group(2)) if m else dev


def count_kernel_errors(lines: list[str]) -> dict[str, int]:
    """dev -> how many kernel log lines report a failed read or write on it."""
    out: dict[str, int] = {}
    for line in lines or []:
        for rx in _LINE_RES:
            m = rx.search(line)
            if m:
                dev = _whole(m.group(1))
                out[dev] = out.get(dev, 0) + 1
                break
    return out


def note_pools(pools: list[Any]) -> None:
    """Per-drive error counts from the pools as last read: ZFS's READ/WRITE and CKSUM columns,
    Unraid's error count per disk. Other pool kinds don't keep such counts here."""
    io: dict[str, int] = {}
    cksum: dict[str, int] = {}
    for p in pools or []:
        zfs = str(getattr(p, "fs_type", "")).lower() == "zfs" or str(getattr(p, "pool_type", "")).startswith("zfs")
        unraid = str(getattr(p, "pool_type", "")) == "unraid_array"
        for m in getattr(p, "members", None) or []:
            dev = _whole(str(getattr(m, "device", "") or ""))
            if not dev:
                continue
            if zfs:
                io[dev] = io.get(dev, 0) + int(getattr(m, "num_reads", 0) or 0) + int(getattr(m, "num_writes", 0) or 0)
                cksum[dev] = cksum.get(dev, 0) + int(getattr(m, "num_errors", 0) or 0)
            elif unraid:
                io[dev] = io.get(dev, 0) + int(getattr(m, "num_errors", 0) or 0)
    with _lock:
        _pools.update(io=io, cksum=cksum)


def slow_devices(before: dict[str, dict[str, int]], after: dict[str, dict[str, int]]) -> dict[str, float]:
    """dev -> average milliseconds per request, for the drives slower than SLOW_MS between two
    /proc/diskstats readings that had at least SLOW_MIN_OPS requests."""
    out = {}
    for dev, a in after.items():
        b = before.get(dev)
        if not b:
            continue
        ops = (a["reads_completed"] - b["reads_completed"]) + (a["writes_completed"] - b["writes_completed"])
        ms = (a["read_ms"] - b["read_ms"]) + (a["write_ms"] - b["write_ms"])
        if ops < SLOW_MIN_OPS or ms <= 0:
            continue
        avg = ms / ops
        if avg >= SLOW_MS["ssd" if dev.startswith("nvme") else "hdd"]:
            out[dev] = round(avg, 1)
    return out


def _refresh_kernel() -> None:
    from backend.hardware.kernel_telemetry import get_categorized_dmesg

    got = get_categorized_dmesg(max_lines=KERNEL_LINES)
    if not got.get("available"):
        return
    counts = count_kernel_errors(list(got.get("recent_lines") or []))
    with _lock:
        _kernel.update(read=True, counts=counts)


def _refresh_io(now: float) -> None:
    from backend.hardware.disk_io import read_diskstats

    stats = read_diskstats()
    with _lock:
        prev_at, prev = _io["at"], _io["stats"]
        if prev_at is not None and now - prev_at < MIN_WINDOW_S:
            return
        _io.update(at=now, stats=stats, slow=slow_devices(prev, stats) if prev_at is not None else {})


def refresh(now: float | None = None) -> None:
    """Reads the kernel log once for every drive, and the request counters (SMART poller)."""
    now = time.time() if now is None else now
    try:
        _refresh_kernel()
    except (OSError, RuntimeError, ValueError):
        logger.debug("drive_signals: kernel log not read", exc_info=True)
    try:
        _refresh_io(now)
    except (OSError, KeyError, ValueError):
        logger.debug("drive_signals: disk counters not read", exc_info=True)


def _note(key: str, text: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "points": 0, "text": text.format(**params), "text_key": f"dh.sig.{key}", "params": params}


def signals_for(dev: str) -> dict[str, Any]:
    """{kernel_io_errors, pool_checksum_errors, slow, notes} for a drive, from what was gathered."""
    dev = _whole(str(dev or "").removeprefix("/dev/"))
    with _lock:
        kernel = int(_kernel["counts"].get(dev, 0))
        pool_io = int(_pools["io"].get(dev, 0))
        cksum = int(_pools["cksum"].get(dev, 0))
        slow_ms = _io["slow"].get(dev)
    io = max(kernel, pool_io)  # often the same errors, seen twice: not added up
    notes = []
    if io:
        notes.append(_note("io_errors", "{n} failed reads or writes were logged for this drive", {"n": io}))
    if cksum:
        notes.append(_note("checksum", "Its storage pool found {n} damaged blocks on this drive", {"n": cksum}))
    if slow_ms:
        notes.append(_note("slow", "It answered slowly: {ms} ms per request on average lately", {"ms": f"{slow_ms:g}"}))
    return {"kernel_io_errors": io, "pool_checksum_errors": cksum, "slow": bool(slow_ms), "notes": notes}


def reset() -> None:
    """Forgets everything gathered (tests)."""
    with _lock:
        _kernel.update(read=False, counts={})
        _pools.update(io={}, cksum={})
        _io.update(at=None, stats={}, slow={})
