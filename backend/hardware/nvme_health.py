"""Read-only NVMe controller health, endurance wear, spare capacity, and PCIe link inspector.

Reads NVMe controller metadata directly from `/sys/class/nvme/nvme*` using `resolve_within`
containment (model, serial, firmware, PCIe transport/link speed & width, controller state) and
optionally enriches with `smartctl -n standby -A -j /dev/nvmeN` ONLY for discovered NVMe
controllers (never touches SATA/SAS spinning HDDs).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.fsutil import resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

_SYS_NVME_ROOT = "/sys/class/nvme"
_NVME_CTRL_RE = re.compile(r"^nvme\d+$")


def _read_sysfs_text(base_dir: str, rel: str) -> str:
    real_base = os.path.realpath(base_dir)
    full = resolve_within(os.path.join(real_base, rel), real_base)
    if not full or not full.startswith(real_base.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(256).strip()
    return ""


def parse_nvme_smart_json(raw: str) -> dict[str, Any]:
    """Parses `smartctl -n standby -A -j /dev/nvmeN` JSON into NVMe endurance & health fields."""
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    log = data.get("nvme_smart_health_information_log")
    if not isinstance(log, dict):
        return {}

    def _opt_int(key: str) -> int | None:
        v = log.get(key)
        if isinstance(v, bool) or v is None:
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    # NVMe data_units_read / written are in 512,000-byte units (1000 * 512 B)
    du_read = _opt_int("data_units_read")
    du_written = _opt_int("data_units_written")
    return {
        "temperature_c": _opt_int("temperature"),
        "available_spare_pct": _opt_int("available_spare"),
        "available_spare_threshold_pct": _opt_int("available_spare_threshold"),
        "percentage_used": _opt_int("percentage_used"),
        "media_errors": _opt_int("media_errors"),
        "error_log_entries": _opt_int("num_err_log_entries"),
        "power_on_hours": _opt_int("power_on_hours"),
        "power_cycles": _opt_int("power_cycles"),
        "unsafe_shutdowns": _opt_int("unsafe_shutdowns"),
        "critical_warning": _opt_int("critical_warning"),
        "bytes_read": du_read * 512_000 if du_read is not None else None,
        "bytes_written": du_written * 512_000 if du_written is not None else None,
    }


def _classify_nvme(ctrl: dict[str, Any]) -> tuple[str, str]:
    crit = ctrl.get("critical_warning")
    if isinstance(crit, int) and crit > 0:
        return "critical", "NVMe controller reported a critical health warning flag."
    media_err = ctrl.get("media_errors")
    if isinstance(media_err, int) and media_err > 0:
        return "critical", "Media and data integrity errors detected on this NVMe drive."
    spare = ctrl.get("available_spare_pct")
    thresh = ctrl.get("available_spare_threshold_pct")
    if isinstance(spare, int) and isinstance(thresh, int) and spare <= thresh:
        return "critical", "Available spare blocks fell to or below controller threshold."
    used = ctrl.get("percentage_used")
    if isinstance(used, int) and used >= 90:
        return "attention", "High SSD endurance wear (>= 90% rated life used)."
    temp = ctrl.get("temperature_c")
    if isinstance(temp, int) and temp >= 70:
        return "attention", "Elevated NVMe controller temperature (>= 70 °C)."
    if ctrl.get("state") and ctrl["state"] != "live":
        return "attention", f"Controller state is {ctrl['state']}."
    return "ok", ""


def collect(
    sys_nvme_root: str = _SYS_NVME_ROOT,
    do: Run | None = None,
) -> dict[str, Any]:
    """Discovers NVMe controllers from sysfs and enriches with SMART NVMe endurance logs."""
    if not os.path.isdir(sys_nvme_root):
        return {"available": False, "controller_count": 0, "attention_count": 0, "controllers": []}

    try:
        names = sorted(n for n in os.listdir(sys_nvme_root) if _NVME_CTRL_RE.match(n))
    except OSError:
        return {"available": False, "controller_count": 0, "attention_count": 0, "controllers": []}

    has_smartctl = do is not None or shutil.which("smartctl") is not None
    runner = do or machine_key.run

    controllers: list[dict[str, Any]] = []
    attention = 0

    for name in names:
        cdir = os.path.join(sys_nvme_root, name)
        if not os.path.isdir(cdir):
            continue
        model = _read_sysfs_text(cdir, "model")
        serial = _read_sysfs_text(cdir, "serial")
        firmware = _read_sysfs_text(cdir, "firmware_rev")
        state = _read_sysfs_text(cdir, "state") or "live"
        transport = _read_sysfs_text(cdir, "transport") or "pcie"
        link_speed = _read_sysfs_text(cdir, "device/current_link_speed")
        link_width = _read_sysfs_text(cdir, "device/current_link_width")

        smart: dict[str, Any] = {}
        if has_smartctl:
            code, out, _ = runner(["smartctl", "-n", "standby", "-A", "-j", f"/dev/{name}"])
            if code in (0, 4) and out:
                smart = parse_nvme_smart_json(out)

        entry: dict[str, Any] = {
            "controller": name,
            "model": model,
            "serial": serial,
            "firmware": firmware,
            "state": state,
            "transport": transport,
            "link_speed": link_speed,
            "link_width": f"x{link_width}" if link_width and not link_width.startswith("x") else link_width,
            "temperature_c": smart.get("temperature_c"),
            "available_spare_pct": smart.get("available_spare_pct"),
            "available_spare_threshold_pct": smart.get("available_spare_threshold_pct"),
            "percentage_used": smart.get("percentage_used"),
            "media_errors": smart.get("media_errors"),
            "error_log_entries": smart.get("error_log_entries"),
            "power_on_hours": smart.get("power_on_hours"),
            "power_cycles": smart.get("power_cycles"),
            "unsafe_shutdowns": smart.get("unsafe_shutdowns"),
            "critical_warning": smart.get("critical_warning"),
            "bytes_read": smart.get("bytes_read"),
            "bytes_written": smart.get("bytes_written"),
        }
        status, hint = _classify_nvme(entry)
        entry["status"] = status
        entry["hint"] = hint
        if status != "ok":
            attention += 1
        controllers.append(entry)

    return {
        "available": True,
        "controller_count": len(controllers),
        "attention_count": attention,
        "controllers": controllers,
    }
