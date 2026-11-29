"""Linux Pressure Stall Information (PSI), detailed RAM breakdown, and swap/ZRAM usage.

Reads `/proc/pressure/{cpu,memory,io}`, `/proc/meminfo`, and `/proc/swaps` (pure kernel
memory files; never wakes sleeping drives). Works across Companion and Kiboto OS.
"""

import os
import re
from typing import Any

from backend.config import HOST_PROC

_PSI_KV_RE = re.compile(r"(avg10|avg60|avg300)=([0-9.]+)")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _proc_file(rel: str, proc_roots: tuple[str, ...]) -> str:
    for root in proc_roots:
        p = os.path.join(root, rel)
        txt = _read_text(p)
        if txt:
            return txt
    return ""


def parse_psi(raw: str) -> dict[str, dict[str, float]]:
    """Parses Linux `/proc/pressure/*` lines into `some` and `full` stall percentages."""
    out: dict[str, dict[str, float]] = {}
    for line in (raw or "").splitlines():
        parts = line.strip().split()
        if not parts or parts[0] not in ("some", "full"):
            continue
        vals = {m.group(1): round(float(m.group(2)), 2) for m in _PSI_KV_RE.finditer(line)}
        out[parts[0]] = {
            "avg10": vals.get("avg10", 0.0),
            "avg60": vals.get("avg60", 0.0),
            "avg300": vals.get("avg300", 0.0),
        }
    return out


def parse_meminfo(raw: str) -> dict[str, int]:
    """Parses `/proc/meminfo` kB entries into byte counts for key RAM categories."""
    kb: dict[str, int] = {}
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            kb[k.strip()] = int(parts[0]) * 1024

    total = kb.get("MemTotal", 0)
    avail = kb.get("MemAvailable", kb.get("MemFree", 0))
    free = kb.get("MemFree", 0)
    buffers = kb.get("Buffers", 0)
    cached = kb.get("Cached", 0)
    slab = kb.get("Slab", 0)
    sreclaim = kb.get("SReclaimable", 0)
    dirty = kb.get("Dirty", 0)
    writeback = kb.get("Writeback", 0)
    swap_total = kb.get("SwapTotal", 0)
    swap_free = kb.get("SwapFree", 0)
    return {
        "total_bytes": total,
        "available_bytes": avail,
        "used_bytes": max(0, total - avail),
        "free_bytes": free,
        "buffers_bytes": buffers,
        "cached_bytes": cached,
        "slab_bytes": slab,
        "reclaimable_bytes": sreclaim,
        "dirty_bytes": dirty,
        "writeback_bytes": writeback,
        "swap_total_bytes": swap_total,
        "swap_used_bytes": max(0, swap_total - swap_free),
    }


def parse_swaps(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/swaps` table into structured swap/ZRAM device rows."""
    rows: list[dict[str, Any]] = []
    lines = (raw or "").splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        size_kb = int(parts[2]) if parts[2].isdigit() else 0
        used_kb = int(parts[3]) if parts[3].isdigit() else 0
        try:
            prio = int(parts[4])
        except ValueError:
            prio = 0
        name = parts[0]
        rows.append(
            {
                "filename": name,
                "kind": "zram" if "zram" in name else parts[1],
                "size_bytes": size_kb * 1024,
                "used_bytes": used_kb * 1024,
                "priority": prio,
            }
        )
    return rows


def collect(proc_roots: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Collects PSI stall pressure (CPU/memory/IO), RAM breakdown, and swap/ZRAM devices."""
    roots = proc_roots or (HOST_PROC, "/proc")
    psi_cpu = parse_psi(_proc_file("pressure/cpu", roots))
    psi_mem = parse_psi(_proc_file("pressure/memory", roots))
    psi_io = parse_psi(_proc_file("pressure/io", roots))
    psi_supported = bool(psi_cpu or psi_mem or psi_io)
    memory = parse_meminfo(_proc_file("meminfo", roots))
    swaps = parse_swaps(_proc_file("swaps", roots))
    return {
        "psi_supported": psi_supported,
        "psi": {"cpu": psi_cpu, "memory": psi_mem, "io": psi_io},
        "memory": memory,
        "swap_count": len(swaps),
        "swaps": swaps,
    }
