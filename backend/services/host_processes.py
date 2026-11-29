"""Read-only Linux top CPU & memory process inspector (`/proc`).

Reads `/proc/<pid>/stat`, `/proc/<pid>/status`, and `/proc/<pid>/cmdline` directly using
`resolve_within` containment (no subprocesses, never wakes disks). Returns top processes
sorted by resident memory (RSS) or cumulative CPU time so administrators can spot runaway
services, transcoders, or containers instantly.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_PROC_ROOT = "/proc"
_STATE_NAMES = {
    "R": "running",
    "S": "sleeping",
    "D": "disk_sleep",
    "Z": "zombie",
    "T": "stopped",
    "I": "idle",
}


def _read_proc_file(proc_dir: str, rel: str) -> str:
    real_root = os.path.realpath(proc_dir)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    with contextlib.suppress(OSError):
        with open(full, "rb") as fh:
            return fh.read(4096).decode("utf-8", errors="replace")
    return ""


def _parse_stat_line(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    if not s:
        return None
    lpar = s.find("(")
    rpar = s.rfind(")")
    if lpar < 0 or rpar <= lpar:
        return None
    comm = s[lpar + 1 : rpar].strip()
    rest = s[rpar + 1 :].split()
    if len(rest) < 22:
        return None
    state_code = rest[0]
    try:
        utime = int(rest[11])
        stime = int(rest[12])
        threads = int(rest[17])
        rss_pages = int(rest[21])
    except ValueError:
        return None
    return {
        "name": comm,
        "state": _STATE_NAMES.get(state_code, state_code),
        "cpu_ticks": max(0, utime + stime),
        "threads": max(1, threads),
        "rss_pages": max(0, rss_pages),
    }


def _parse_vmrss_bytes(status_raw: str) -> int | None:
    for line in (status_raw or "").splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return max(0, int(parts[1]) * 1024)
                except ValueError:
                    return None
    return None


def _clean_cmdline(raw: str, fallback: str) -> str:
    if not raw:
        return fallback
    cleaned = " ".join(tok for tok in raw.replace("\x00", " ").split() if tok)
    if not cleaned:
        return fallback
    return cleaned[:160]


def collect(
    proc_root: str = _PROC_ROOT,
    sort_by: str = "memory",
    limit: int = 30,
) -> dict[str, Any]:
    """Scans `/proc/<pid>` and returns top processes by memory or CPU time."""
    cap = max(5, min(100, int(limit)))
    mode = "cpu" if str(sort_by or "").lower() == "cpu" else "memory"

    real_root = os.path.realpath(proc_root)
    try:
        entries = os.listdir(real_root)
    except OSError:
        return {
            "available": False,
            "total_processes": 0,
            "running_count": 0,
            "zombie_count": 0,
            "sort_by": mode,
            "processes": [],
        }

    clk_tck = 100
    with contextlib.suppress(OSError, ValueError):
        clk_tck = max(1, int(os.sysconf("SC_CLK_TCK")))
    page_size = 4096
    with contextlib.suppress(OSError, ValueError):
        page_size = max(512, int(os.sysconf("SC_PAGE_SIZE")))

    rows: list[dict[str, Any]] = []
    running = 0
    zombies = 0

    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        stat_raw = _read_proc_file(real_root, f"{entry}/stat")
        parsed = _parse_stat_line(stat_raw)
        if not parsed:
            continue
        if parsed["state"] == "running":
            running += 1
        elif parsed["state"] == "zombie":
            zombies += 1

        status_raw = _read_proc_file(real_root, f"{entry}/status")
        rss_bytes = _parse_vmrss_bytes(status_raw)
        if rss_bytes is None:
            rss_bytes = parsed["rss_pages"] * page_size
        cmdline_raw = _read_proc_file(real_root, f"{entry}/cmdline")
        cpu_seconds = round(parsed["cpu_ticks"] / float(clk_tck), 1)

        rows.append(
            {
                "pid": pid,
                "name": parsed["name"],
                "command": _clean_cmdline(cmdline_raw, parsed["name"]),
                "state": parsed["state"],
                "threads": parsed["threads"],
                "rss_bytes": int(rss_bytes),
                "cpu_seconds": cpu_seconds,
            }
        )

    if mode == "cpu":
        rows.sort(key=lambda r: (-float(r["cpu_seconds"]), -int(r["rss_bytes"]), int(r["pid"])))
    else:
        rows.sort(key=lambda r: (-int(r["rss_bytes"]), -float(r["cpu_seconds"]), int(r["pid"])))

    return {
        "available": True,
        "total_processes": len(rows),
        "running_count": running,
        "zombie_count": zombies,
        "sort_by": mode,
        "processes": rows[:cap],
    }
