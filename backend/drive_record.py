"""What Drive Health shows next to a drive's verdict: how its counters compare with a big
fleet (risk), how its model did there (model_note), when an SSD will be worn out (forecast),
HDD spin-cycle churn advisor (spin_churn), NVMe PCIe link negotiation check (pcie_link),
and its warranty. All from readings and records Kiboto already has; nothing touches a disk.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from typing import Any

from backend.fsutil import resolve_within

WEAR_ATTRS = ("231", "233", "177")  # SATA SSD "life left" values (100 new, 0 worn out)
SPIN_CHURN_START_STOP_WARN_PER_DAY = 10.0
SPIN_CHURN_LOAD_CYCLE_WARN_PER_DAY = 60.0
SPIN_CHURN_MIN_SPAN_SECS = 12 * 3600  # 12 hours of cached history before estimating daily rate
NVME_MIN_POH_FOR_RATE = 24 * 7  # 1 week of power-on hours before extrapolating percentage_used rate
_NVME_DEV_RE = re.compile(r"^(nvme\d+)n\d+$")


def _ssd_wear_points(serial: str, days: int) -> list[tuple[float, float]]:
    """(ts, % used) for a SATA SSD from its stored "life left" values."""
    from backend.db import get_smart_attribute_history

    attrs = get_smart_attribute_history(serial, days) if serial else {}
    for aid in WEAR_ATTRS:
        values = (attrs.get(aid) or {}).get("values") or []
        if values:
            return [(ts, 100.0 - float(v)) for ts, v in values if v is not None]
    return []


def _latest_nvme_pct_used(readings: dict[str, Any], samples: list[dict[str, Any]]) -> int | None:
    nv_raw = readings.get("nvme")
    nv: dict[str, Any] = nv_raw if isinstance(nv_raw, dict) else {}
    used = nv.get("percentage_used")
    if isinstance(used, (int, float)):
        return max(0, min(100, int(used)))
    for s in reversed(samples or []):
        v = s.get("nvme_pct_used")
        if v is not None:
            try:
                return max(0, min(100, int(v)))
            except (TypeError, ValueError):
                continue
    return None


def _nvme_poh(readings: dict[str, Any], samples: list[dict[str, Any]]) -> int | None:
    poh = readings.get("power_on_hours")
    if isinstance(poh, (int, float)) and poh > 0:
        return int(poh)
    for s in reversed(samples or []):
        v = s.get("power_on_hours")
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
    return None


def _nvme_data_units_forecast(serial: str, used_pct: int | None, now: float) -> dict[str, Any] | None:
    """Fallback NVMe forecast when percentage_used is flat but data_units_written history exists."""
    if not serial or used_pct is None or used_pct <= 0:
        return None
    from backend.db import get_smart_attribute_history

    attrs = get_smart_attribute_history(serial, 90)
    pts = (attrs.get("nvme.data_units_written") or {}).get("points") or []
    pts = sorted((float(t), float(v)) for t, v in pts if t and v is not None)
    if len(pts) < 2:
        return None
    (t0, v0), (t1, v1) = pts[0], pts[-1]
    span_secs = t1 - t0
    if span_secs < 7 * 86400 or v1 <= v0 or v1 <= 0:
        return None
    # Estimate total rated data units from current cumulative units / current percentage_used
    total_rated_units = v1 / (used_pct / 100.0)
    remaining_units = max(0.0, total_rated_units - v1)
    units_per_year = (v1 - v0) / (span_secs / (365.25 * 86400.0))
    if units_per_year <= 0:
        return None
    years_left = round(min(20.0, remaining_units / units_per_year), 1)
    replace_by = int(now + years_left * 365.25 * 86400.0)
    return {
        "years_left": years_left,
        "replace_by": replace_by,
        "basis": "writes",
        "percentage_used": used_pct,
        "life_remaining_pct": max(0, 100 - used_pct),
    }


def forecast_for(
    readings: dict[str, Any] | None,
    samples: list[dict[str, Any]],
    model: str,
    serial: str,
    now: float | None = None,
) -> dict[str, Any] | None:
    """{years_left, replace_by, basis, life_remaining_pct?, percentage_used?} for an SSD:
    from how fast its wear figure moved, else from data_units_written / power-on wear rate,
    else from its rated terabytes written when the model's rating is known; None for hard drives
    and while there is not enough to go on."""
    from backend import drive_health, drive_models

    ts_now = time.time() if now is None else float(now)
    r = readings or {}
    nvme = r.get("protocol") == "nvme" or any(s.get("nvme_pct_used") for s in samples)
    ssd = nvme or r.get("rotation_rpm") == 0
    if not ssd:
        return None
    used_pct = _latest_nvme_pct_used(r, samples) if nvme else None
    life_meta = (
        {"percentage_used": used_pct, "life_remaining_pct": max(0, 100 - used_pct)} if used_pct is not None else {}
    )
    if nvme:
        points = [(s["ts"], float(s["nvme_pct_used"])) for s in samples if s.get("nvme_pct_used") is not None]
    else:
        points = _ssd_wear_points(serial, 90)
    got = drive_health.wear_forecast(points, ts_now)
    if got:
        return {**got, **life_meta}
    if nvme:
        du_got = _nvme_data_units_forecast(serial, used_pct, ts_now)
        if du_got:
            return du_got
    tbw = drive_health.tbw_forecast(
        r.get("written_bytes"), r.get("power_on_hours"), drive_models.rated_tbw_tb(model), ts_now
    )
    if tbw:
        return {**tbw, **life_meta}
    if nvme and used_pct is not None:
        poh = _nvme_poh(r, samples)
        if used_pct > 0 and poh is not None and poh >= NVME_MIN_POH_FOR_RATE:
            years_running = poh / drive_health.HOURS_PER_YEAR
            per_year = used_pct / years_running
            if per_year > 0:
                years_left = round(min(20.0, max(0.0, 100.0 - used_pct) / per_year), 1)
                return {
                    "years_left": years_left,
                    "replace_by": int(ts_now + years_left * 365.25 * 86400.0),
                    "basis": "wear_rate",
                    **life_meta,
                }
        return {"years_left": None, "replace_by": None, "basis": "remaining", **life_meta}
    return None


def _attr_daily_rate(points: list[tuple[Any, Any]]) -> tuple[float | None, int, float]:
    """Returns `(per_day, delta, span_days)` for monotonically growing SMART counters."""
    pts = sorted((float(t), int(v)) for t, v in points if t and v is not None)
    if len(pts) < 2:
        return None, 0, 0.0
    (t0, v0), (t1, v1) = pts[0], pts[-1]
    span_secs = t1 - t0
    if span_secs < SPIN_CHURN_MIN_SPAN_SECS or v1 < v0:
        return None, 0, 0.0
    delta = v1 - v0
    span_days = round(span_secs / 86400.0, 1)
    per_day = round(delta / (span_secs / 86400.0), 1)
    return per_day, delta, span_days


def spin_churn_for(
    readings: dict[str, Any] | None,
    serial: str,
    now: float | None = None,
    days: int = 30,
) -> dict[str, Any] | None:
    """Computes HDD Start_Stop_Count (ID 4) and Load_Cycle_Count (ID 193) daily churn purely
    from cached SMART attribute history (zero disk wakes). Flags drives waking >10 times/day."""
    _ = now
    if not serial:
        return None
    r = readings or {}
    if r.get("protocol") == "nvme" or r.get("rotation_rpm") == 0:
        return None

    from backend.db import get_smart_attribute_history

    attrs = get_smart_attribute_history(serial, days)
    ss_pts = (attrs.get("4") or {}).get("points") or []
    lc_pts = (attrs.get("193") or {}).get("points") or []
    ss_rate, ss_delta, ss_span = _attr_daily_rate(ss_pts)
    lc_rate, lc_delta, lc_span = _attr_daily_rate(lc_pts)
    if ss_rate is None and lc_rate is None:
        return None

    span_days = max(ss_span, lc_span)
    high_wake = ss_rate is not None and ss_rate > SPIN_CHURN_START_STOP_WARN_PER_DAY
    high_load = lc_rate is not None and lc_rate > SPIN_CHURN_LOAD_CYCLE_WARN_PER_DAY
    high_churn = bool(high_wake or high_load)

    if high_wake and ss_rate is not None:
        hint = (
            f"Spinning up about {ss_rate:g} times/day — check Monitor's Drive Wake Log "
            "to see what keeps waking this drive."
        )
    elif high_load and lc_rate is not None:
        hint = f"Head load cycles averaging {lc_rate:g}/day — check spindown/APM settings and Monitor's Drive Wake Log."
    else:
        hint = ""

    return {
        "start_stop_per_day": ss_rate,
        "load_cycle_per_day": lc_rate,
        "start_stop_delta": ss_delta,
        "load_cycle_delta": lc_delta,
        "span_days": span_days,
        "high_churn": high_churn,
        "level": "warn" if high_churn else "ok",
        "hint": hint,
    }


def _read_sysfs_text(root: str, rel: str) -> str:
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


_SPEED_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)")


def _parse_gts(raw: str) -> float:
    m = _SPEED_RE.search(raw or "")
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
        return 0.0


def _parse_width(raw: str) -> int:
    s = (raw or "").strip().lower().lstrip("x")
    return int(s) if s.isdigit() else 0


def pcie_link_for(dev: str, sys_root: str = "/sys") -> dict[str, Any] | None:
    """Reads NVMe PCIe current/max link speed and lane width from kernel sysfs without waking any disk."""
    m = _NVME_DEV_RE.match(str(dev or "").strip())
    if not m:
        return None
    ctrl = m.group(1)
    parse_gts, parse_width = _parse_gts, _parse_width

    real_sys = os.path.realpath(sys_root)
    candidates = [
        os.path.join(real_sys, "class", "nvme", ctrl, "device"),
        os.path.join(real_sys, "block", str(dev).strip(), "device", "device"),
    ]
    pci_dir = ""
    for cand in candidates:
        resolved = os.path.realpath(cand)
        if resolved.startswith(real_sys.rstrip(os.sep) + os.sep) and os.path.isdir(resolved):
            if os.path.isfile(os.path.join(resolved, "current_link_speed")) or os.path.isfile(
                os.path.join(resolved, "max_link_speed")
            ):
                pci_dir = resolved
                break
    if not pci_dir:
        return None

    cur_speed = _read_sysfs_text(pci_dir, "current_link_speed")
    max_speed = _read_sysfs_text(pci_dir, "max_link_speed")
    cur_width = parse_width(_read_sysfs_text(pci_dir, "current_link_width"))
    max_width = parse_width(_read_sysfs_text(pci_dir, "max_link_width"))
    if not cur_speed and not max_speed and not cur_width and not max_width:
        return None

    cur_gts = parse_gts(cur_speed)
    max_gts = parse_gts(max_speed)
    downgraded = False
    hint = ""
    if cur_width > 0 and max_width > 0 and cur_width < max_width:
        downgraded = True
        hint = f"PCIe link running at x{cur_width} instead of rated x{max_width}."
    elif cur_gts > 0.0 and max_gts > 0.0 and cur_gts < max_gts:
        downgraded = True
        hint = f"PCIe link negotiated {cur_speed} below rated {max_speed}."

    return {
        "current_speed": cur_speed,
        "max_speed": max_speed,
        "current_width": cur_width,
        "max_width": max_width,
        "downgraded": downgraded,
        "hint": hint,
    }


def extras(
    readings: dict[str, Any] | None,
    samples: list[dict[str, Any]],
    model: str = "",
    serials: tuple[str, ...] = (),
    now: float | None = None,
    trends: list[dict[str, Any]] | None = None,
    dev: str = "",
) -> dict[str, Any]:
    """{risk, model_note, forecast, spin_churn, pcie_link, warranty} for a drive's record
    (each None when unknown). All strictly zero-wake."""
    from backend import drive_models, drive_notes, drive_risk, drive_trends

    now = time.time() if now is None else now
    model = (readings or {}).get("model") or model or ""
    serial = next((s for s in serials if s), "")
    return {
        "risk": drive_trends.raise_risk(drive_risk.risk_for(readings), trends),
        "model_note": drive_models.model_note(model),
        "forecast": forecast_for(readings, samples, model, serial, now),
        "spin_churn": spin_churn_for(readings, serial, now),
        "pcie_link": pcie_link_for(dev) if dev else None,
        "warranty": drive_notes.warranty_for(*serials),
    }
