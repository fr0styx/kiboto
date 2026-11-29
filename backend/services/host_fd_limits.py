"""Read-only Linux open file descriptors & kernel resource limits inspector (`/proc/sys/fs/file-nr`).

Reads `/proc/sys/fs/file-nr`, `/proc/sys/fs/inode-nr`, and `/proc/sys/kernel/threads-max`
plus scans `/proc/<pid>/fd` counts directly without subprocesses or disk wake so administrators
can spot FD leaks before services hit `EMFILE` / "Too many open files".
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_PROC_ROOT = "/proc"


def _read_text(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(1024).strip()
    return ""


def parse_file_nr(raw: str) -> tuple[int, int, int]:
    """Parses `/proc/sys/fs/file-nr` (`allocated free max`)."""
    parts = (raw or "").split()
    if len(parts) < 3:
        return 0, 0, 0
    try:
        return max(0, int(parts[0])), max(0, int(parts[1])), max(0, int(parts[2]))
    except ValueError:
        return 0, 0, 0


def _scan_top_fd_holders(proc_root: str, limit: int = 15) -> list[dict[str, Any]]:
    real_root = os.path.realpath(proc_root)
    holders: list[dict[str, Any]] = []
    try:
        entries = os.listdir(real_root)
    except OSError:
        return []

    for entry in entries:
        if not entry.isdigit():
            continue
        fd_dir = os.path.join(real_root, entry, "fd")
        try:
            fd_count = len(os.listdir(fd_dir))
        except OSError:
            continue
        if fd_count <= 0:
            continue
        comm = _read_text(real_root, f"{entry}/comm") or f"pid-{entry}"
        holders.append({"pid": int(entry), "name": comm[:64], "fd_count": fd_count})

    holders.sort(key=lambda h: (-int(h["fd_count"]), int(h["pid"])))
    return holders[: max(1, min(50, int(limit)))]


def collect(proc_root: str = _PROC_ROOT, limit: int = 15) -> dict[str, Any]:
    """Reads kernel file descriptor totals and top per-process FD holders."""
    file_nr_raw = _read_text(proc_root, "sys/fs/file-nr")
    if not file_nr_raw:
        return {
            "available": False,
            "allocated_fds": 0,
            "max_fds": 0,
            "usage_pct": 0.0,
            "threads_max": 0,
            "status": "ok",
            "hint": "",
            "top_holders": [],
        }

    allocated, _free, max_fds = parse_file_nr(file_nr_raw)
    usage_pct = round((allocated / float(max_fds)) * 100.0, 2) if max_fds > 0 else 0.0
    threads_raw = _read_text(proc_root, "sys/kernel/threads-max")
    threads_max = 0
    with contextlib.suppress(ValueError):
        threads_max = max(0, int(threads_raw))

    holders = _scan_top_fd_holders(proc_root, limit=limit)

    status = "ok"
    hint = ""
    if usage_pct >= 80.0:
        status = "attention"
        hint = "System-wide open file descriptors are above 80% of kernel fs.file-max."
    elif holders and int(holders[0]["fd_count"]) >= 4096:
        status = "attention"
        hint = f"Process {holders[0]['name']} (PID {holders[0]['pid']}) holds {holders[0]['fd_count']} open file descriptors."

    return {
        "available": True,
        "allocated_fds": allocated,
        "max_fds": max_fds,
        "usage_pct": usage_pct,
        "threads_max": threads_max,
        "status": status,
        "hint": hint,
        "top_holders": holders,
    }
