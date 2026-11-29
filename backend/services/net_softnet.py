"""Read-only Linux Netfilter Conntrack & SoftIRQ packet drop monitor (`/proc/net/softnet_stat`).

Reads `/proc/net/softnet_stat` (per-CPU processed packets, `dropped`, and `time_squeeze`
budget overflows) alongside `/proc/sys/net/netfilter/nf_conntrack_count` and `nf_conntrack_max`
directly via `/proc` without subprocesses or disk wake. Helps NAS administrators spot SoftIRQ
packet drops and conntrack table exhaustion under heavy Docker, WireGuard, or 10G SMB loads.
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


def parse_softnet_stat(raw: str) -> list[dict[str, int]]:
    """Parses hex columns in `/proc/net/softnet_stat` into per-CPU packet/drop/squeeze counters."""
    cpus: list[dict[str, int]] = []
    for idx, line in enumerate((raw or "").splitlines()):
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            processed = int(parts[0], 16)
            dropped = int(parts[1], 16)
            time_squeeze = int(parts[2], 16)
        except ValueError:
            continue
        cpus.append(
            {
                "cpu": idx,
                "processed": processed,
                "dropped": dropped,
                "time_squeeze": time_squeeze,
            }
        )
    return cpus


def _read_int(root: str, rel: str) -> int | None:
    s = _read_text(root, rel, limit=128)
    return int(s) if s.isdigit() else None


def collect(proc_root: str = "/proc") -> dict[str, Any]:
    """Collects per-CPU SoftIRQ network drop stats and Netfilter conntrack table utilization."""
    softnet_raw = _read_text(proc_root, "net/softnet_stat")
    ct_count = _read_int(proc_root, "sys/net/netfilter/nf_conntrack_count")
    ct_max = _read_int(proc_root, "sys/net/netfilter/nf_conntrack_max")

    if not softnet_raw and ct_count is None:
        return {
            "available": False,
            "conntrack_count": None,
            "conntrack_max": None,
            "conntrack_pct": None,
            "total_dropped": 0,
            "total_time_squeeze": 0,
            "cpu_count": 0,
            "cpus": [],
            "status": "ok",
            "hint": "",
        }

    cpus = parse_softnet_stat(softnet_raw)
    total_dropped = sum(c["dropped"] for c in cpus)
    total_squeeze = sum(c["time_squeeze"] for c in cpus)
    ct_pct = round((ct_count / float(ct_max)) * 100.0, 2) if (ct_count is not None and ct_max and ct_max > 0) else None

    status = "ok"
    hint = ""
    if ct_pct is not None and ct_pct >= 80.0:
        status = "attention"
        hint = f"Conntrack table is at {ct_pct}% ({ct_count}/{ct_max}); raising nf_conntrack_max prevents dropped connections."
    elif total_dropped > 0:
        status = "attention"
        hint = f"Detected {total_dropped} SoftIRQ RX packet drops across CPUs; check net.core.netdev_max_backlog."

    # Keep top 32 CPUs (prioritizing any CPU with drops/squeezes)
    cpus.sort(key=lambda c: (-c["dropped"], -c["time_squeeze"], c["cpu"]))

    return {
        "available": True,
        "conntrack_count": ct_count,
        "conntrack_max": ct_max,
        "conntrack_pct": ct_pct,
        "total_dropped": total_dropped,
        "total_time_squeeze": total_squeeze,
        "cpu_count": len(cpus),
        "cpus": cpus[:32],
        "status": status,
        "hint": hint,
    }
