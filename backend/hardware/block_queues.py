"""Read-only Linux block device I/O scheduler, read-ahead & TRIM queue auditor.

Reads `/sys/block/<dev>/queue/*` directly via sysfs without subprocesses or issuing
any disk I/O (safe for sleeping HDDs). Surfaces active I/O scheduler (`none`, `mq-deadline`,
`kyber`, `bfq`), read-ahead KB, queue depth (`nr_requests`), sector sizes (512e vs 4Kn),
write cache mode, and hardware TRIM/discard capability with NAS tuning advisories.
"""

from __future__ import annotations

import contextlib
import os
import re
from typing import Any

from backend.fsutil import resolve_within

_BLOCK_NAME_RE = re.compile(r"^(?:sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")


def _read_text(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(512).strip()
    return ""


def parse_active_scheduler(raw: str) -> tuple[str, list[str]]:
    """Parses `/sys/block/<dev>/queue/scheduler` (e.g. `none [mq-deadline] kyber bfq`)."""
    active = ""
    available: list[str] = []
    for tok in (raw or "").split():
        if tok.startswith("[") and tok.endswith("]") and len(tok) > 2:
            name = tok[1:-1]
            active = name
            available.append(name)
        else:
            available.append(tok)
    return active, available


def _safe_int(val: str) -> int:
    s = (val or "").strip()
    return int(s) if s.isdigit() else 0


def collect(sys_block: str = "/sys/block") -> dict[str, Any]:
    """Reads I/O scheduler, read-ahead, sector size, write cache, and TRIM support from sysfs."""
    real_root = os.path.realpath(sys_block)
    if not os.path.isdir(real_root):
        return {"available": False, "device_count": 0, "devices": []}

    try:
        names = sorted(os.listdir(real_root))
    except OSError:
        names = []

    devices: list[dict[str, Any]] = []
    for dev in names:
        if not _BLOCK_NAME_RE.match(dev):
            continue
        sched_raw = _read_text(real_root, f"{dev}/queue/scheduler")
        read_ahead_kb = _safe_int(_read_text(real_root, f"{dev}/queue/read_ahead_kb"))
        nr_requests = _safe_int(_read_text(real_root, f"{dev}/queue/nr_requests"))
        rotational = _safe_int(_read_text(real_root, f"{dev}/queue/rotational")) == 1
        logical_bs = _safe_int(_read_text(real_root, f"{dev}/queue/logical_block_size"))
        physical_bs = _safe_int(_read_text(real_root, f"{dev}/queue/physical_block_size"))
        discard_max = _safe_int(_read_text(real_root, f"{dev}/queue/discard_max_bytes"))
        write_cache = _read_text(real_root, f"{dev}/queue/write_cache")
        model = _read_text(real_root, f"{dev}/device/model")
        active_sched, avail_scheds = parse_active_scheduler(sched_raw)

        hint = ""
        if not rotational and discard_max == 0:
            hint = "Non-rotational drive reports discard_max_bytes=0 (hardware TRIM/UNMAP unavailable)."
        elif not rotational and active_sched == "bfq":
            hint = "BFQ scheduler on SSD/NVMe can add CPU overhead; none or kyber/mq-deadline is usually faster."
        elif rotational and read_ahead_kb > 0 and read_ahead_kb < 128:
            hint = f"Low read-ahead ({read_ahead_kb} KiB) on spinning HDD may limit sequential throughput."

        devices.append(
            {
                "device": dev,
                "model": model[:80],
                "rotational": rotational,
                "scheduler": active_sched,
                "available_schedulers": avail_scheds,
                "read_ahead_kb": read_ahead_kb,
                "nr_requests": nr_requests,
                "logical_block_size": logical_bs,
                "physical_block_size": physical_bs,
                "trim_supported": discard_max > 0,
                "write_cache": write_cache[:40],
                "hint": hint,
            }
        )

    return {
        "available": True,
        "device_count": len(devices),
        "devices": devices,
    }
