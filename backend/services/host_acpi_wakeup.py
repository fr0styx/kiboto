"""Read-only Linux ACPI wakeup sources & sleep state auditor (`/proc/acpi/wakeup` + `/sys/power`).

Reads `/proc/acpi/wakeup`, `/sys/power/state`, and `/sys/power/mem_sleep` directly without
subprocesses or disk wake so NAS administrators can verify Wake-on-LAN readiness, spot USB
or PCIe devices causing unwanted ghost wakes, and inspect supported standby/suspend modes.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 16384) -> str:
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


def parse_acpi_wakeup(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/acpi/wakeup` lines (`Device S-state Status Sysfs node`)."""
    rows: list[dict[str, Any]] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.lower().startswith("device"):
            continue
        parts = s.split()
        if len(parts) < 3:
            continue
        device = parts[0][:24]
        s_state = parts[1][:12]
        status_tok = parts[2].lstrip("*").lower()
        enabled = status_tok == "enabled"
        sysfs_node = " ".join(parts[3:])[:80] if len(parts) > 3 else ""
        rows.append(
            {
                "device": device,
                "sleep_state": s_state,
                "enabled": enabled,
                "sysfs_node": sysfs_node,
            }
        )
    rows.sort(key=lambda r: (0 if r["enabled"] else 1, r["device"]))
    return rows


def parse_mem_sleep(raw: str) -> tuple[str, list[str]]:
    """Parses `/sys/power/mem_sleep` (e.g. `s2idle [deep]`) into `(active, modes)`."""
    active = ""
    modes: list[str] = []
    for tok in (raw or "").split():
        if tok.startswith("[") and tok.endswith("]") and len(tok) > 2:
            name = tok[1:-1]
            active = name
            modes.append(name)
        else:
            modes.append(tok)
    return active, modes


def collect(proc_root: str = "/proc", sys_root: str = "/sys") -> dict[str, Any]:
    """Reads supported power sleep states and armed ACPI wakeup devices."""
    wakeup_raw = _read_text(proc_root, "acpi/wakeup")
    states_raw = _read_text(sys_root, "power/state")
    mem_sleep_raw = _read_text(sys_root, "power/mem_sleep")

    if not wakeup_raw and not states_raw:
        return {
            "available": False,
            "sleep_states": [],
            "mem_sleep_active": "",
            "mem_sleep_modes": [],
            "enabled_count": 0,
            "total_count": 0,
            "devices": [],
        }

    devices = parse_acpi_wakeup(wakeup_raw)
    enabled_count = sum(1 for d in devices if d["enabled"])
    mem_active, mem_modes = parse_mem_sleep(mem_sleep_raw)
    sleep_states = [s for s in states_raw.split() if s]

    return {
        "available": True,
        "sleep_states": sleep_states,
        "mem_sleep_active": mem_active,
        "mem_sleep_modes": mem_modes,
        "enabled_count": enabled_count,
        "total_count": len(devices),
        "devices": devices,
    }
