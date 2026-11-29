"""Read-only PCIe link speed/width negotiation & bottleneck auditor (`/sys/bus/pci/devices`).

Reads `current_link_speed`, `max_link_speed`, `current_link_width`, `max_link_width`,
`power_state`, `vendor`, `device`, and bound kernel `driver` directly from sysfs without
subprocesses or waking drives. Flags PCIe endpoints (NVMe SSDs, HBAs, 10G NICs, GPUs)
operating below their rated speed or lane width so admins catch slot/riser bottlenecks.
"""

from __future__ import annotations

import contextlib
import os
import re
from typing import Any

from backend.fsutil import resolve_within

_SPEED_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)")
_PCI_ADDR_RE = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")


def _read_text(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(256).strip()
    return ""


def parse_gts(raw: str) -> float:
    """Extracts GT/s float from sysfs link speed strings like `16.0 GT/s PCIe`."""
    m = _SPEED_RE.search(raw or "")
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
        return 0.0


def parse_width(raw: str) -> int:
    """Extracts lane width integer from sysfs link width strings like `4` or `x4`."""
    s = (raw or "").strip().lower().lstrip("x")
    return int(s) if s.isdigit() else 0


def collect(sys_pci: str = "/sys/bus/pci/devices") -> dict[str, Any]:
    """Scans PCIe devices in sysfs and flags endpoints running below rated link speed or width."""
    real_root = os.path.realpath(sys_pci)
    if not os.path.isdir(real_root):
        return {"available": False, "device_count": 0, "downgraded_count": 0, "devices": []}

    devices: list[dict[str, Any]] = []
    downgraded_count = 0

    try:
        entries = sorted(os.listdir(real_root))
    except OSError:
        entries = []

    for addr in entries:
        if not _PCI_ADDR_RE.match(addr):
            continue
        cur_speed = _read_text(real_root, f"{addr}/current_link_speed")
        max_speed = _read_text(real_root, f"{addr}/max_link_speed")
        cur_width_s = _read_text(real_root, f"{addr}/current_link_width")
        max_width_s = _read_text(real_root, f"{addr}/max_link_width")
        if not cur_speed and not max_speed:
            continue

        cur_gts = parse_gts(cur_speed)
        max_gts = parse_gts(max_speed)
        cur_w = parse_width(cur_width_s)
        max_w = parse_width(max_width_s)

        driver = ""
        drv_link = os.path.join(real_root, addr, "driver")
        if os.path.islink(drv_link):
            with contextlib.suppress(OSError):
                driver = os.path.basename(os.readlink(drv_link))

        vendor = _read_text(real_root, f"{addr}/vendor")
        device_id = _read_text(real_root, f"{addr}/device")
        power_state = _read_text(real_root, f"{addr}/power_state")

        downgraded = False
        hint = ""
        if cur_w > 0 and max_w > 0 and cur_w < max_w:
            downgraded = True
            hint = f"Running at x{cur_w} width instead of rated x{max_w}."
        elif cur_gts > 0.0 and max_gts > 0.0 and cur_gts < max_gts:
            downgraded = True
            hint = f"Negotiated {cur_speed} below rated {max_speed}."

        if downgraded:
            downgraded_count += 1

        devices.append(
            {
                "address": addr,
                "driver": driver,
                "vendor": vendor,
                "device_id": device_id,
                "current_speed": cur_speed,
                "max_speed": max_speed,
                "current_width": cur_w,
                "max_width": max_w,
                "power_state": power_state,
                "downgraded": downgraded,
                "hint": hint,
            }
        )

    devices.sort(key=lambda d: (0 if d["downgraded"] else 1, -int(d["max_width"]), d["address"]))
    return {
        "available": True,
        "device_count": len(devices),
        "downgraded_count": downgraded_count,
        "devices": devices,
    }
