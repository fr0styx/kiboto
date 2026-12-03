"""Live per-drive disk I/O throughput, IOPS, queue depth, and busy% from `/proc/diskstats`.

Reads only kernel in-memory `/proc/diskstats` counters — never opens block devices and
never wakes sleeping hard drives. Works across Companion and Kiboto OS.
"""

import os
import re
import time
from typing import Any

from backend.config import HOST_PROC

_WHOLE_DISK_RE = re.compile(r"^(?:sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
SECTOR_BYTES = 512


def parse_diskstats(raw: str) -> dict[str, dict[str, int]]:
    """Parses Linux `/proc/diskstats` into a dict of whole physical disk raw counters."""
    out: dict[str, dict[str, int]] = {}
    for line in (raw or "").splitlines():
        parts = line.split()
        if len(parts) < 14:
            continue
        name = parts[2]
        if not _WHOLE_DISK_RE.fullmatch(name):
            continue
        try:
            out[name] = {
                "reads_completed": int(parts[3]),
                "sectors_read": int(parts[5]),
                "read_ms": int(parts[6]),
                "writes_completed": int(parts[7]),
                "sectors_written": int(parts[9]),
                "write_ms": int(parts[10]),
                "in_flight": int(parts[11]),
                "io_ms": int(parts[12]),
            }
        except ValueError:
            continue
    return out


def _read_diskstats(proc_roots: tuple[str, ...] | None = None) -> dict[str, dict[str, int]]:
    roots = proc_roots or (HOST_PROC, "/proc")
    for root in roots:
        path = os.path.join(root, "diskstats")
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                raw = f.read()
            if raw:
                return parse_diskstats(raw)
        except OSError:
            continue
    return {}


def read_diskstats(proc_roots: tuple[str, ...] | None = None) -> dict[str, dict[str, int]]:
    """The whole disks' counters now (kernel memory only: no drive is touched)."""
    return _read_diskstats(proc_roots)


def compute_rates(
    before: dict[str, dict[str, int]],
    after: dict[str, dict[str, int]],
    elapsed_s: float,
) -> list[dict[str, Any]]:
    """Computes per-disk MB/s, IOPS, % busy, queue depth, and cumulative totals."""
    dt = max(0.05, float(elapsed_s))
    rows: list[dict[str, Any]] = []
    for name in sorted(after.keys()):
        a = after[name]
        b = before.get(name, a)
        d_reads = max(0, a["reads_completed"] - b["reads_completed"])
        d_writes = max(0, a["writes_completed"] - b["writes_completed"])
        d_rsec = max(0, a["sectors_read"] - b["sectors_read"])
        d_wsec = max(0, a["sectors_written"] - b["sectors_written"])
        d_io_ms = max(0, a["io_ms"] - b["io_ms"])
        busy_pct = round(min(100.0, (d_io_ms / (dt * 1000.0)) * 100.0), 1)
        rows.append(
            {
                "name": name,
                "read_mb_s": round((d_rsec * SECTOR_BYTES) / dt / 1_000_000.0, 2),
                "write_mb_s": round((d_wsec * SECTOR_BYTES) / dt / 1_000_000.0, 2),
                "read_iops": round(d_reads / dt, 1),
                "write_iops": round(d_writes / dt, 1),
                "busy_percent": busy_pct,
                "in_flight": max(0, a["in_flight"]),
                "total_read_bytes": a["sectors_read"] * SECTOR_BYTES,
                "total_write_bytes": a["sectors_written"] * SECTOR_BYTES,
            }
        )
    rows.sort(key=lambda r: (r["read_mb_s"] + r["write_mb_s"], r["busy_percent"], r["name"]), reverse=True)
    return rows


def sample_disk_io(interval_s: float = 0.4, proc_roots: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Takes two `/proc/diskstats` readings `interval_s` apart and returns live per-drive I/O."""
    wait = max(0.1, min(1.0, float(interval_s)))
    t0 = time.monotonic()
    before = _read_diskstats(proc_roots)
    time.sleep(wait)
    after = _read_diskstats(proc_roots)
    elapsed = time.monotonic() - t0
    disks = compute_rates(before, after, elapsed)
    return {
        "disk_count": len(disks),
        "sample_ms": round(elapsed * 1000),
        "total_read_mb_s": round(sum(d["read_mb_s"] for d in disks), 2),
        "total_write_mb_s": round(sum(d["write_mb_s"] for d in disks), 2),
        "disks": disks,
    }
