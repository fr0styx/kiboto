"""What Drive Health shows next to a drive's verdict: how its counters compare with a big
fleet (risk), how its model did there (model_note), when an SSD will be worn out (forecast)
and its warranty. All from readings and records Kiboto already has; nothing touches a disk.
"""

from __future__ import annotations

import time
from typing import Any

WEAR_ATTRS = ("231", "233", "177")  # SATA SSD "life left" values (100 new, 0 worn out)


def _ssd_wear_points(serial: str, days: int) -> list[tuple[float, float]]:
    """(ts, % used) for a SATA SSD from its stored "life left" values."""
    from backend.db import get_smart_attribute_history

    attrs = get_smart_attribute_history(serial, days) if serial else {}
    for aid in WEAR_ATTRS:
        values = (attrs.get(aid) or {}).get("values") or []
        if values:
            return [(ts, 100.0 - float(v)) for ts, v in values if v is not None]
    return []


def forecast_for(
    readings: dict[str, Any] | None,
    samples: list[dict[str, Any]],
    model: str,
    serial: str,
    now: float | None = None,
) -> dict[str, Any] | None:
    """{years_left, replace_by, basis} for an SSD: from how fast its wear figure moved, else
    from its rated terabytes written when the model's rating is known; None for hard drives
    and while there is not enough to go on."""
    from backend import drive_health, drive_models

    r = readings or {}
    nvme = r.get("protocol") == "nvme" or any(s.get("nvme_pct_used") for s in samples)
    ssd = nvme or r.get("rotation_rpm") == 0
    if not ssd:
        return None
    if nvme:
        points = [(s["ts"], float(s["nvme_pct_used"])) for s in samples if s.get("nvme_pct_used") is not None]
    else:
        points = _ssd_wear_points(serial, 90)
    got = drive_health.wear_forecast(points, now)
    if got:
        return got
    return drive_health.tbw_forecast(
        r.get("written_bytes"), r.get("power_on_hours"), drive_models.rated_tbw_tb(model), now
    )


def extras(
    readings: dict[str, Any] | None,
    samples: list[dict[str, Any]],
    model: str = "",
    serials: tuple[str, ...] = (),
    now: float | None = None,
    trends: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """{risk, model_note, forecast, warranty} for a drive's record (each None when unknown). The
    risk counts failure counters that keep growing (drive_trends.raise_risk)."""
    from backend import drive_models, drive_notes, drive_risk, drive_trends

    now = time.time() if now is None else now
    model = (readings or {}).get("model") or model or ""
    serial = next((s for s in serials if s), "")
    return {
        "risk": drive_trends.raise_risk(drive_risk.risk_for(readings), trends),
        "model_note": drive_models.model_note(model),
        "forecast": forecast_for(readings, samples, model, serial, now),
        "warranty": drive_notes.warranty_for(*serials),
    }
