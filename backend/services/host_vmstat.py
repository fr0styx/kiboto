"""Read-only Linux kernel virtual memory, OOM kill & reclaim stall auditor (`/proc/vmstat`).

Reads `/proc/vmstat` (OOM kills, direct reclaim stalls, compaction stalls, major page faults,
swap page-in/page-out) and `/proc/sys/vm` tuning parameters directly without subprocesses or
disk wake so NAS administrators can diagnose memory exhaustion and swap thrashing.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_VMSTAT_FIELDS = (
    "oom_kill",
    "pgmajfault",
    "pswpin",
    "pswpout",
    "allocstall_normal",
    "allocstall_movable",
    "compact_stall",
)


def _read_text(root: str, rel: str, limit: int = 65536) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit).strip()
    return ""


def parse_vmstat(raw: str) -> dict[str, int]:
    """Extracts curated kernel VM event counters from `/proc/vmstat`."""
    counts = {field: 0 for field in _VMSTAT_FIELDS}
    for line in (raw or "").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0]
        if name in counts and parts[1].isdigit():
            counts[name] = int(parts[1])
    return counts


def _read_int(root: str, rel: str) -> int | None:
    s = _read_text(root, rel, limit=128)
    return int(s) if s.isdigit() else None


def collect(proc_root: str = "/proc") -> dict[str, Any]:
    """Reads `/proc/vmstat` counters and `/proc/sys/vm` tuning parameters."""
    raw = _read_text(proc_root, "vmstat")
    if not raw:
        return {
            "available": False,
            "oom_kills": 0,
            "alloc_stalls": 0,
            "compact_stalls": 0,
            "major_page_faults": 0,
            "swap_in_pages": 0,
            "swap_out_pages": 0,
            "swappiness": None,
            "vfs_cache_pressure": None,
            "dirty_ratio": None,
            "dirty_background_ratio": None,
            "status": "ok",
            "hint": "",
        }

    c = parse_vmstat(raw)
    alloc_stalls = c["allocstall_normal"] + c["allocstall_movable"]
    oom_kills = c["oom_kill"]

    status = "ok"
    hint = ""
    if oom_kills > 0:
        status = "attention"
        hint = f"Kernel OOM killer has terminated {oom_kills} process(es) since boot."
    elif alloc_stalls >= 1000:
        status = "attention"
        hint = f"Elevated direct memory reclaim stalls ({alloc_stalls}) indicate RAM pressure."

    return {
        "available": True,
        "oom_kills": oom_kills,
        "alloc_stalls": alloc_stalls,
        "compact_stalls": c["compact_stall"],
        "major_page_faults": c["pgmajfault"],
        "swap_in_pages": c["pswpin"],
        "swap_out_pages": c["pswpout"],
        "swappiness": _read_int(proc_root, "sys/vm/swappiness"),
        "vfs_cache_pressure": _read_int(proc_root, "sys/vm/vfs_cache_pressure"),
        "dirty_ratio": _read_int(proc_root, "sys/vm/dirty_ratio"),
        "dirty_background_ratio": _read_int(proc_root, "sys/vm/dirty_background_ratio"),
        "status": status,
        "hint": hint,
    }
