"""The old "failure prediction" answer, now worked out from Drive Health.

Kiboto had a second judge of drives: a straight line fitted through the reallocated-sector
counts ("velocity"), with its own probabilities and its own alert. It disagreed with Drive
Health's verdict and its numbers had no source. It is retired: this keeps the same answer
shape for /api/storage/smart/failure-predictions, the S.M.A.R.T. detail and the diagnostics
bundle, filled from the drive's verdict (status, recommendation) and its fleet risk
(probability: Backblaze's typical yearly rate times the drive's ratio, backend/drive_risk.py).
Nothing here touches a disk.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from backend.config import logger

STATUS = {"now": "critical", "soon": "warning", "watch": "monitor", "ok": "healthy"}
BAND_RISK = {"typical": "low", "raised": "moderate", "high": "high", "very_high": "critical"}
FLOOR = {"now": "critical", "soon": "high", "watch": "moderate"}  # the verdict sets a lowest risk
RISK_ORDER = ("low", "moderate", "high", "critical")
SPARK_BUCKET_SECS = 7200  # 30 days -> at most 360 points


def _risk_word(verdict: str, band: str | None) -> str:
    word = BAND_RISK.get(band or "", "low")
    floor = FLOOR.get(verdict, "low")
    return max(word, floor, key=RISK_ORDER.index)


def _history(c: sqlite3.Connection, dev: str, since: int) -> list[dict[str, Any]]:
    c.row_factory = sqlite3.Row
    rows = c.execute(
        """SELECT MAX(ts) AS ts, ROUND(AVG(temp), 1) AS temp, MAX(reallocated_sectors) AS reallocated_sectors,
                  MAX(pending_sectors) AS pending_sectors, MAX(offline_uncorrectable) AS offline_uncorrectable,
                  MAX(crc_errors) AS crc_errors, MAX(nvme_pct_used) AS nvme_pct_used,
                  MAX(nvme_media_errors) AS nvme_media_errors, MAX(power_on_hours) AS power_on_hours
           FROM smart_history WHERE dev = ? AND ts >= ? GROUP BY ts / ? ORDER BY ts ASC""",
        (dev, since, SPARK_BUCKET_SECS),
    ).fetchall()
    return [dict(r) for r in rows]


def _counts(samples: list[dict[str, Any]], now: float) -> dict[str, Any]:
    from backend.drive_health import growth

    last = samples[-1] if samples else {}
    realloc = int(last.get("reallocated_sectors") or 0)
    return {
        "realloc_current": realloc,
        "realloc_7d_delta": growth(samples, now, 7).get("reallocated_sectors", 0),
        "realloc_30d_delta": growth(samples, now, 30).get("reallocated_sectors", 0),
        "nvme_pct_used": last.get("nvme_pct_used"),
        "nvme_media_errors": last.get("nvme_media_errors"),
        "key_attributes": {
            "05_reallocated_sectors": realloc,
            "c5_pending_sectors": int(last.get("pending_sectors") or 0),
            "c6_offline_uncorrectable": int(last.get("offline_uncorrectable") or 0),
            "c7_crc_errors": int(last.get("crc_errors") or 0),
            "nvme_pct_used": last.get("nvme_pct_used"),
            "power_on_hours": int(last.get("power_on_hours") or 0),
        },
        "sparkline_points": [
            {
                "ts": s["ts"],
                "temp": s.get("temp"),
                "realloc": s.get("reallocated_sectors") or 0,
                "pending": s.get("pending_sectors") or 0,
                "wear": s.get("nvme_pct_used") or 0,
            }
            for s in samples
        ],
    }


def prediction(dev: str, conn: sqlite3.Connection | None = None, now: float | None = None) -> dict[str, Any]:
    """The failure-prediction answer for one drive, from its Drive Health verdict and risk."""
    from backend.db import db_read_session
    from backend.drive_risk import FLEET_AFR_PCT
    from backend.state import Z_STATE

    now = time.time() if now is None else now
    with Z_STATE.smart.lock:
        v = dict(Z_STATE.smart.verdicts.get(dev) or {})
    verdict = str(v.get("verdict") or "unknown")
    times = v.get("risk_times") or 1.0
    try:
        if conn is not None:
            samples = _history(conn, dev, int(now) - 30 * 86400)
        else:
            with db_read_session() as c:
                samples = _history(c, dev, int(now) - 30 * 86400)
    except sqlite3.Error:
        logger.debug("drive_prediction: no history for %s", dev, exc_info=True)
        samples = []
    counts = _counts(samples, now)
    return {
        "dev": dev,
        "status": STATUS.get(verdict, "insufficient_data"),
        "failure_probability": round(min(0.99, FLEET_AFR_PCT * float(times) / 100), 4),
        "failure_risk": _risk_word(verdict, v.get("risk_band")),
        "shedding_sectors": counts["realloc_7d_delta"] >= 2,
        "stuck_pending": False,
        **counts,
        "predictive_velocity": {
            "sample_points": len(samples),
            "realloc_slope_per_1000h": 0.0,
            "realloc_r2": 0.0,
            "wear_slope_per_1000h": 0.0,
            "wear_r2": 0.0,
            "is_accelerating": False,
        },
        "recommendation": str(v.get("summary") or "Not judged yet."),
        "score": v.get("score"),
        "verdict": verdict,
    }
