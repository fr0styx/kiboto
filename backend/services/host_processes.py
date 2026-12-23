"""Read-only Linux top CPU & memory process inspector (`/proc`).

Reads `/proc/<pid>/stat`, `/proc/<pid>/status`, `/proc/<pid>/cmdline`, and `/proc/<pid>/cgroup`
directly using `resolve_within` containment (no subprocesses, never wakes disks). Computes live
per-process CPU % deltas across polls and returns top processes sorted by resident memory (RSS)
or live CPU % (falling back to cumulative CPU time on the initial cold sample).
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from typing import Any

from backend.fsutil import resolve_within

_PROC_ROOT = "/proc"
_MIN_DELTA_SECS = 0.2
_STATE_NAMES = {
    "R": "running",
    "S": "sleeping",
    "D": "disk_sleep",
    "Z": "zombie",
    "T": "stopped",
    "I": "idle",
}

_PREV_LOCK = threading.Lock()
_PREV_TICKS: dict[tuple[int, int], tuple[float, int]] = {}

_CGROUP_CID_RE = re.compile(
    r"(?:docker[-/]|containerd[-/]|cri-containerd[-/]|libpod[-/]|podman[-/]|kubepods[^/\n]*/(?:[^/\n]*/)*)([0-9a-f]{64})(?:\.scope)?",
    re.IGNORECASE,
)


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
        ppid = int(rest[1])
        utime = int(rest[11])
        stime = int(rest[12])
        threads = int(rest[17])
        starttime = int(rest[19])
        rss_pages = int(rest[21])
    except ValueError:
        return None
    return {
        "name": comm,
        "state": _STATE_NAMES.get(state_code, state_code),
        "ppid": max(0, ppid),
        "cpu_ticks": max(0, utime + stime),
        "threads": max(1, threads),
        "starttime": max(0, starttime),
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


def _parse_status_extras(status_raw: str) -> tuple[int, int | None]:
    """Extracts `(vm_swap_bytes, uid)` from `/proc/<pid>/status`."""
    vm_swap = 0
    uid: int | None = None
    for line in (status_raw or "").splitlines():
        if line.startswith("VmSwap:"):
            parts = line.split()
            if len(parts) >= 2:
                with contextlib.suppress(ValueError):
                    vm_swap = max(0, int(parts[1]) * 1024)
        elif line.startswith("Uid:"):
            parts = line.split()
            if len(parts) >= 2:
                with contextlib.suppress(ValueError):
                    uid = max(0, int(parts[1]))
    return vm_swap, uid


def _parse_container_id(cgroup_raw: str) -> str | None:
    """Extracts a 12-char short container ID from `/proc/<pid>/cgroup`, or None."""
    if not cgroup_raw:
        return None
    match = _CGROUP_CID_RE.search(cgroup_raw)
    if match:
        return match.group(1)[:12].lower()
    return None


def _parse_vm_name(name: str, cmdline_raw: str) -> str | None:
    """Extracts the guest VM name from a `qemu-system*` command line (`-name guest=<vm>` or `-name <vm>`)."""
    low_name = (name or "").lower()
    raw = cmdline_raw or ""
    if not (low_name.startswith("qemu") or "qemu-system" in raw[:160].lower()):
        return None
    tokens = [t for t in raw.split("\x00") if t] if "\x00" in raw else raw.split()
    val = ""
    for idx, tok in enumerate(tokens):
        if tok == "-name" and idx + 1 < len(tokens):
            val = tokens[idx + 1]
            break
        if tok.startswith("-name="):
            val = tok.split("=", 1)[1]
            break
    if not val:
        return None
    parts = [part.strip() for part in val.split(",") if part.strip()]
    guest = ""
    for part in parts:
        if part.startswith("guest="):
            guest = part.split("=", 1)[1].strip()
            break
    if not guest and parts and "=" not in parts[0]:
        guest = parts[0]
    cleaned = "".join(ch for ch in guest if ch.isprintable() and ch not in "\r\n\t").strip()
    return cleaned[:64] if cleaned else None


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
    """Scans `/proc/<pid>` and returns top processes by memory or live CPU %."""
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

    now = time.monotonic()
    rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, int]] = set()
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
        vm_swap_bytes, uid = _parse_status_extras(status_raw)
        cmdline_raw = _read_proc_file(real_root, f"{entry}/cmdline")
        cgroup_raw = _read_proc_file(real_root, f"{entry}/cgroup")
        container_id = _parse_container_id(cgroup_raw)
        cpu_ticks = int(parsed["cpu_ticks"])
        cpu_seconds = round(cpu_ticks / float(clk_tck), 1)
        key = (pid, int(parsed["starttime"]))
        seen_keys.add(key)

        rows.append(
            {
                "pid": pid,
                "ppid": int(parsed["ppid"]),
                "name": parsed["name"],
                "command": _clean_cmdline(cmdline_raw, parsed["name"]),
                "state": parsed["state"],
                "threads": parsed["threads"],
                "rss_bytes": int(rss_bytes),
                "vm_swap_bytes": int(vm_swap_bytes),
                "uid": uid,
                "cpu_seconds": cpu_seconds,
                "cpu_percent": None,
                "container_id": container_id,
                "vm_name": _parse_vm_name(parsed["name"], cmdline_raw),
                "_key": key,
                "_ticks": cpu_ticks,
            }
        )

    max_cpu_pct = max(1, os.cpu_count() or 1) * 100.0
    with _PREV_LOCK:
        for row in rows:
            key = row.pop("_key")
            ticks = row.pop("_ticks")
            prev = _PREV_TICKS.get(key)
            if prev is None:
                _PREV_TICKS[key] = (now, ticks)
                row["cpu_percent"] = None
            else:
                prev_ts, prev_ticks = prev
                dt = now - prev_ts
                if dt >= _MIN_DELTA_SECS:
                    d_ticks = max(0, ticks - prev_ticks)
                    raw_pct = (d_ticks / float(clk_tck)) / dt * 100.0
                    row["cpu_percent"] = round(min(max_cpu_pct, max(0.0, raw_pct)), 1)
                    _PREV_TICKS[key] = (now, ticks)
                else:
                    row["cpu_percent"] = None
        for gone in set(_PREV_TICKS) - seen_keys:
            _PREV_TICKS.pop(gone, None)

    if mode == "cpu":
        rows.sort(
            key=lambda r: (
                -(float(r["cpu_percent"]) if r["cpu_percent"] is not None else -1.0),
                -float(r["cpu_seconds"]),
                -int(r["rss_bytes"]),
                int(r["pid"]),
            )
        )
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
