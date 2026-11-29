"""Read-only Linux thermal zones & cooling devices inspector (`/sys/class/thermal`).

Reads `/sys/class/thermal/thermal_zone*` (type, temp, trip points) and
`/sys/class/thermal/cooling_device*` (type, cur_state, max_state) directly from sysfs
without subprocesses or disk wake so NAS administrators can verify motherboard/CPU/NVMe
ACPI thermal trip points and detect active thermal throttling.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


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


def _millideg_to_c(raw: str) -> float | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        val = int(s)
    except ValueError:
        return None
    if val <= -273000 or val >= 200000:
        return None
    return round(val / 1000.0, 1)


def _read_trip_points(real_root: str, zone_name: str) -> list[dict[str, Any]]:
    trips: list[dict[str, Any]] = []
    zone_dir = os.path.join(real_root, zone_name)
    try:
        files = sorted(os.listdir(zone_dir))
    except OSError:
        return []
    for fname in files:
        if not (fname.startswith("trip_point_") and fname.endswith("_temp")):
            continue
        idx = fname[len("trip_point_") : -len("_temp")]
        if not idx.isdigit():
            continue
        temp_c = _millideg_to_c(_read_text(real_root, f"{zone_name}/{fname}"))
        ttype = _read_text(real_root, f"{zone_name}/trip_point_{idx}_type") or "unknown"
        if temp_c is not None:
            trips.append({"type": ttype[:32], "temp_c": temp_c})
    return trips[:8]


def collect(sys_thermal: str = "/sys/class/thermal") -> dict[str, Any]:
    """Reads Linux sysfs thermal zones and cooling devices without subprocesses."""
    real_root = os.path.realpath(sys_thermal)
    if not os.path.isdir(real_root):
        return {"available": False, "zones": [], "cooling_devices": [], "throttling_count": 0}

    try:
        entries = sorted(os.listdir(real_root))
    except OSError:
        entries = []

    zones: list[dict[str, Any]] = []
    cooling: list[dict[str, Any]] = []
    throttling_count = 0

    for name in entries:
        if name.startswith("thermal_zone"):
            ztype = _read_text(real_root, f"{name}/type") or name
            temp_c = _millideg_to_c(_read_text(real_root, f"{name}/temp"))
            trips = _read_trip_points(real_root, name)
            crit_c = next((t["temp_c"] for t in trips if t["type"] == "critical"), None)
            zones.append(
                {
                    "zone": name[:40],
                    "type": ztype[:64],
                    "temp_c": temp_c,
                    "critical_c": crit_c,
                    "trip_points": trips,
                }
            )
        elif name.startswith("cooling_device"):
            ctype = _read_text(real_root, f"{name}/type") or name
            cur_s = _read_text(real_root, f"{name}/cur_state")
            max_s = _read_text(real_root, f"{name}/max_state")
            cur_state = int(cur_s) if cur_s.isdigit() else 0
            max_state = int(max_s) if max_s.isdigit() else 0
            throttled = cur_state > 0 and (
                "processor" in ctype.lower() or "powerclamp" in ctype.lower() or "thermal" in ctype.lower()
            )
            if throttled:
                throttling_count += 1
            cooling.append(
                {
                    "device": name[:40],
                    "type": ctype[:64],
                    "cur_state": cur_state,
                    "max_state": max_state,
                    "throttled": throttled,
                }
            )

    zones.sort(key=lambda z: (-(z["temp_c"] if z["temp_c"] is not None else -999.0), z["zone"]))
    cooling.sort(key=lambda c: (0 if c["throttled"] else 1, -int(c["cur_state"]), c["device"]))

    return {
        "available": True,
        "zones": zones,
        "cooling_devices": cooling,
        "throttling_count": throttling_count,
    }
