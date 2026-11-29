"""Read-only systemd boot time breakdown & slow-unit startup profiler (`systemd-analyze`).

Reads `systemd-analyze time` and `systemd-analyze blame` (routed through the host door on
Kiboto OS, ADR 0006) so administrators can diagnose slow boots, waiting network/storage mounts,
or delayed ZFS/Docker startup units. On-demand, read-only; never wakes disks.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key

Run = Callable[[list[str]], tuple[int, str, str]]

_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(min|ms|us|s)")
_SUMMARY_STAGE_RE = re.compile(r"([0-9.a-z ]+?)\s*\((firmware|loader|kernel|initrd|userspace)\)", re.IGNORECASE)
_TOTAL_RE = re.compile(r"=\s*([0-9.a-z ]+)", re.IGNORECASE)


def parse_duration_ms(text: str) -> int:
    """Converts a systemd duration token like `1min 12.345s`, `4.210s`, or `320ms` to milliseconds."""
    s = (text or "").strip().lower()
    if not s:
        return 0
    total_ms = 0.0
    for val_str, unit in _DURATION_PART_RE.findall(s):
        val = float(val_str)
        if unit == "min":
            total_ms += val * 60_000.0
        elif unit == "s":
            total_ms += val * 1_000.0
        elif unit == "ms":
            total_ms += val
        elif unit == "us":
            total_ms += val / 1_000.0
    return int(round(total_ms))


def parse_boot_time(raw: str) -> dict[str, Any]:
    """Parses `systemd-analyze time` first line into stage durations (ms) and raw summary."""
    first = ""
    for line in (raw or "").splitlines():
        s = line.strip()
        if s:
            first = s
            break
    stages: dict[str, int] = {}
    for dur_str, stage in _SUMMARY_STAGE_RE.findall(first):
        stages[stage.lower()] = parse_duration_ms(dur_str)
    m_total = _TOTAL_RE.search(first)
    total_ms = parse_duration_ms(m_total.group(1)) if m_total else sum(stages.values())
    return {
        "summary": first,
        "total_ms": total_ms,
        "firmware_ms": stages.get("firmware", 0),
        "loader_ms": stages.get("loader", 0),
        "kernel_ms": stages.get("kernel", 0),
        "initrd_ms": stages.get("initrd", 0),
        "userspace_ms": stages.get("userspace", 0),
    }


def parse_boot_blame(raw: str, limit: int = 30) -> list[dict[str, Any]]:
    """Parses `systemd-analyze blame` lines (`<duration> <unit>`) sorted slowest-first."""
    cap = max(5, min(100, int(limit)))
    units: list[dict[str, Any]] = []
    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.rsplit(None, 1)
        if len(parts) != 2:
            continue
        dur_text, unit_name = parts[0].strip(), parts[1].strip()
        if not unit_name or "." not in unit_name:
            continue
        ms = parse_duration_ms(dur_text)
        units.append({"unit": unit_name, "duration_text": dur_text, "duration_ms": ms})
    units.sort(key=lambda u: (-int(u["duration_ms"]), str(u["unit"])))
    return units[:cap]


def get_boot_profile_here(limit: int = 30, do: Run | None = None) -> dict[str, Any]:
    """Collects systemd boot timing summary and slowest startup units locally."""
    cap = max(5, min(100, int(limit)))
    if do is None and shutil.which("systemd-analyze") is None:
        return {
            "available": False,
            "summary": "",
            "total_ms": 0,
            "firmware_ms": 0,
            "loader_ms": 0,
            "kernel_ms": 0,
            "initrd_ms": 0,
            "userspace_ms": 0,
            "units": [],
        }

    runner = do or machine_key.run
    c_t, out_t, _ = runner(["systemd-analyze", "time"])
    if c_t != 0:
        return {
            "available": False,
            "summary": "",
            "total_ms": 0,
            "firmware_ms": 0,
            "loader_ms": 0,
            "kernel_ms": 0,
            "initrd_ms": 0,
            "userspace_ms": 0,
            "units": [],
        }

    timing = parse_boot_time(out_t)
    c_b, out_b, _ = runner(["systemd-analyze", "blame", "--no-pager"])
    units = parse_boot_blame(out_b, limit=cap) if c_b == 0 else []
    return {"available": True, **timing, "units": units}


def get_boot_profile(limit: int = 30) -> dict[str, Any]:
    cap = max(5, min(100, int(limit)))
    return door.via("machine.boot_profile", get_boot_profile_here, limit=cap)
