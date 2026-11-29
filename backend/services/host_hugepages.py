"""Read-only Linux NUMA topology & HugePages / THP auditor.

Reads `/proc/meminfo` HugePages counters, `/sys/kernel/mm/transparent_hugepage/{enabled,defrag}`,
and `/sys/devices/system/node/node*` directly without subprocesses or disk wake so NAS admins
running KVM VMs, PostgreSQL, Redis, or Valkey can inspect HugePages and THP policy cleanly.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 32768) -> str:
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


def _parse_bracketed(raw: str) -> str:
    for tok in (raw or "").split():
        if tok.startswith("[") and tok.endswith("]") and len(tok) > 2:
            return tok[1:-1]
    return (raw or "").strip()[:32]


def parse_meminfo_hugepages(raw: str) -> dict[str, int]:
    """Extracts static HugePages and AnonHugePages fields from `/proc/meminfo`."""
    wanted = {
        "HugePages_Total": "hugepages_total",
        "HugePages_Free": "hugepages_free",
        "HugePages_Rsvd": "hugepages_rsvd",
        "Hugepagesize": "hugepage_size_kb",
        "AnonHugePages": "anon_hugepages_kb",
    }
    out = {v: 0 for v in wanted.values()}
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        k, _, rest = line.partition(":")
        dest = wanted.get(k.strip())
        if not dest:
            continue
        tok = rest.split()[0] if rest.split() else ""
        if tok.isdigit():
            out[dest] = int(tok)
    return out


def _scan_numa_nodes(sys_root: str) -> list[dict[str, Any]]:
    node_dir = os.path.join(os.path.realpath(sys_root), "devices", "system", "node")
    if not os.path.isdir(node_dir):
        return []
    nodes: list[dict[str, Any]] = []
    try:
        entries = sorted(os.listdir(node_dir))
    except OSError:
        entries = []
    for entry in entries:
        if not entry.startswith("node") or not entry[4:].isdigit():
            continue
        cpulist = _read_text(node_dir, f"{entry}/cpulist", limit=256)
        mem_raw = _read_text(node_dir, f"{entry}/meminfo", limit=16384)
        mem_total_kb = 0
        mem_free_kb = 0
        for ln in mem_raw.splitlines():
            parts = ln.split()
            if len(parts) >= 4 and parts[2].rstrip(":") == "MemTotal" and parts[3].isdigit():
                mem_total_kb = int(parts[3])
            elif len(parts) >= 4 and parts[2].rstrip(":") == "MemFree" and parts[3].isdigit():
                mem_free_kb = int(parts[3])
        nodes.append(
            {
                "node": int(entry[4:]),
                "cpus": cpulist[:64],
                "mem_total_bytes": mem_total_kb * 1024,
                "mem_free_bytes": mem_free_kb * 1024,
            }
        )
    return nodes[:16]


def collect(proc_root: str = "/proc", sys_root: str = "/sys") -> dict[str, Any]:
    """Collects Transparent HugePages policy, static HugePages counts, and NUMA topology."""
    mem_raw = _read_text(proc_root, "meminfo")
    thp_enabled = _parse_bracketed(_read_text(sys_root, "kernel/mm/transparent_hugepage/enabled", limit=256))
    thp_defrag = _parse_bracketed(_read_text(sys_root, "kernel/mm/transparent_hugepage/defrag", limit=256))
    nodes = _scan_numa_nodes(sys_root)

    if not mem_raw and not thp_enabled:
        return {
            "available": False,
            "thp_enabled": "",
            "thp_defrag": "",
            "hugepages_total": 0,
            "hugepages_free": 0,
            "hugepages_rsvd": 0,
            "hugepage_size_kb": 0,
            "anon_hugepages_bytes": 0,
            "numa_node_count": 0,
            "numa_nodes": [],
            "hint": "",
        }

    hp = parse_meminfo_hugepages(mem_raw)
    hint = ""
    if thp_enabled == "always":
        hint = "THP is set to always; madvise is often preferred for Redis/PostgreSQL latency."

    return {
        "available": True,
        "thp_enabled": thp_enabled,
        "thp_defrag": thp_defrag,
        "hugepages_total": hp["hugepages_total"],
        "hugepages_free": hp["hugepages_free"],
        "hugepages_rsvd": hp["hugepages_rsvd"],
        "hugepage_size_kb": hp["hugepage_size_kb"],
        "anon_hugepages_bytes": hp["anon_hugepages_kb"] * 1024,
        "numa_node_count": len(nodes),
        "numa_nodes": nodes,
        "hint": hint,
    }
