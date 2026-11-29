"""Read-only Linux hardware IRQ interrupt & CPU balance inspector (`/proc/interrupts`).

Reads `/proc/interrupts` directly without subprocesses or disk wake to summarize top hardware
interrupt sources (NVMe, SATA/HBA, NICs, USB, GPU) and detect single-CPU IRQ hotspots where
an un-balanced 2.5G/10G NIC or storage controller bottlenecks CPU0.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 131072) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    return ""


def parse_interrupts(raw: str, limit: int = 25) -> dict[str, Any]:
    """Parses `/proc/interrupts` into CPU count and top hardware IRQ consumers."""
    lines = [ln for ln in (raw or "").splitlines() if ln.strip()]
    if not lines:
        return {"cpu_count": 0, "total_irqs": 0, "imbalanced_count": 0, "irqs": []}

    header_tokens = lines[0].split()
    cpu_count = sum(1 for tok in header_tokens if tok.upper().startswith("CPU") and tok[3:].isdigit())
    if cpu_count <= 0:
        return {"cpu_count": 0, "total_irqs": 0, "imbalanced_count": 0, "irqs": []}

    rows: list[dict[str, Any]] = []
    total_all = 0
    imbalanced_count = 0

    for line in lines[1:]:
        if ":" not in line:
            continue
        irq_id, _, rest = line.partition(":")
        irq_key = irq_id.strip()
        parts = rest.split()
        if len(parts) < cpu_count:
            continue
        counts: list[int] = []
        valid = True
        for tok in parts[:cpu_count]:
            if tok.isdigit():
                counts.append(int(tok))
            else:
                valid = False
                break
        if not valid:
            continue
        total = sum(counts)
        if total <= 0:
            continue
        desc = " ".join(parts[cpu_count:]).strip()[:120] or irq_key
        max_cpu_val = max(counts)
        top_cpu = counts.index(max_cpu_val)
        skew_pct = round((max_cpu_val / float(total)) * 100.0, 1) if total > 0 else 0.0
        imbalanced = cpu_count >= 2 and total >= 100_000 and skew_pct >= 90.0 and irq_key.isdigit()
        if imbalanced:
            imbalanced_count += 1
        total_all += total
        rows.append(
            {
                "irq": irq_key[:16],
                "description": desc,
                "total": total,
                "top_cpu": top_cpu,
                "top_cpu_pct": skew_pct,
                "imbalanced": imbalanced,
            }
        )

    rows.sort(key=lambda r: (-int(r["total"]), r["irq"]))
    cap = max(5, min(60, int(limit)))
    return {
        "cpu_count": cpu_count,
        "total_irqs": total_all,
        "imbalanced_count": imbalanced_count,
        "irqs": rows[:cap],
    }


def collect(proc_root: str = "/proc", limit: int = 25) -> dict[str, Any]:
    """Reads `/proc/interrupts` and returns top IRQ consumers with CPU-affinity balance flags."""
    raw = _read_text(proc_root, "interrupts")
    if not raw:
        return {
            "available": False,
            "cpu_count": 0,
            "total_irqs": 0,
            "imbalanced_count": 0,
            "irqs": [],
        }
    parsed = parse_interrupts(raw, limit=limit)
    return {
        "available": parsed["cpu_count"] > 0,
        **parsed,
    }
