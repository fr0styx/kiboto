"""How likely a drive is to fail this year compared with a typical drive, from the counters
that large drive fleets tie to failure.

Drive Health's verdict says what to do. This says how much more often drives with the same
counters failed in a big fleet: "about 9 times the usual rate". Nothing here touches a disk.

Where the numbers come from:
- Scrutiny's observed thresholds (AnalogJ/scrutiny, webapp/backend/pkg/thresholds/
  ata_attribute_metadata.go, read 3 Dec 2026): for each SMART attribute, buckets of raw values
  and the annualized failure rate of the drives in each bucket, worked out from Backblaze's
  published drive data (https://www.backblaze.com/cloud-storage/resources/hard-drive-test-data).
  Their "0" bucket sits near 2.5 %/year (the fleet rate of those years), so each bucket is used
  here as a ratio to its attribute's "0" bucket, not as a rate of its own.
- The typical rate today: Backblaze Drive Stats for 2025 (1 Jan to 31 Dec 2025), 1.36 % a year
  over its whole fleet (https://www.backblaze.com/blog/backblaze-drive-stats-for-2025/).

Buckets are rounded and conservative: where Scrutiny's small buckets jump up and down (few drives
in them), the lower neighbour is used. Spin retries (10) are left out: Scrutiny marks its data as
borrowed from another attribute. UDMA CRC errors (199) are left out too: they are the cable, and
Drive Health already says so. NVMe drives have no such table, so they get no band (None).
"""

from __future__ import annotations

from typing import Any

SOURCE = "Backblaze drive stats"
FLEET_AFR_PCT = 1.36  # Backblaze Drive Stats for 2025, the whole year

# attribute id -> (name for the reason, [(lowest raw value, failure rate ratio to the "0" bucket)])
# Ratios from Scrutiny's AnnualFailureRate per bucket divided by the attribute's 0 bucket:
#   5:   0 .0252 | 1-3 .0274 | 4-15 .0750 | 16-69 .236 | 70-259 .362 | 260-1099 .568 | 1100+ 1.50
#   187: 0 .0281 | 1-2 .241 | 3-10 .380 | 11-19 .535 | 20-34 .843 | 35+ 1.44
#   188: 0-99 .0249 | 100+ .100 (higher buckets are packed vendor values, not counts)
#   197: 0 .0255 | 1 .342 | 2-15 .611 | 16-39 .956 | 40-99 1.65 | 100-249 2.51 | 250+ 3.13
#   198: 0 .0287 | 1 .814 | 2-7 .733 (conservative: 6-8 bucket) | 8+ .578 (8-10, the largest one)
BUCKETS: dict[int, tuple[str, list[tuple[int, float]]]] = {
    5: ("reallocated", [(0, 1.0), (1, 1.1), (4, 3.0), (16, 9.4), (70, 14.0), (260, 22.0), (1100, 60.0)]),
    187: ("reported_uncorrectable", [(0, 1.0), (1, 8.6), (3, 13.5), (11, 19.0), (20, 30.0), (35, 51.0)]),
    188: ("command_timeouts", [(0, 1.0), (100, 4.0)]),
    197: ("pending", [(0, 1.0), (1, 13.4), (2, 24.0), (16, 37.0), (40, 65.0), (100, 98.0), (250, 120.0)]),
    198: ("offline_uncorrectable", [(0, 1.0), (1, 28.0), (2, 25.0), (8, 20.0)]),
}

# times the typical rate -> band, mildest first
BANDS = ((1.5, "typical"), (4.0, "raised"), (10.0, "high"))
VERY_HIGH = "very_high"

TEXT = {  # reason key -> English text (dh.risk.<key> in the locale files)
    "reallocated": "{n} replaced sectors",
    "reported_uncorrectable": "{n} errors it could not correct",
    "command_timeouts": "{n} command timeouts",
    "pending": "{n} sectors waiting to be replaced",
    "offline_uncorrectable": "{n} unreadable sectors",
}


def ratio(aid: int, raw: int) -> float:
    """How many times the "0" bucket's failure rate drives with this raw value had."""
    _name, steps = BUCKETS[aid]
    out = 1.0
    for low, times in steps:
        if raw >= low:
            out = times
    return out


def band(times: float) -> str:
    for limit, name in BANDS:
        if times < limit:
            return name
    return VERY_HIGH


def _times_text(times: float) -> str:
    return f"{times:.1f}" if times < 10 else f"{round(times)}"


def risk_for(readings: dict[str, Any] | None) -> dict[str, Any] | None:
    """{band, times, reasons, source} for an ATA/SATA or SCSI drive's live or stored readings;
    None when there are no counters this table knows (NVMe, nothing read)."""
    attrs = (readings or {}).get("attributes") or {}
    if not attrs or (readings or {}).get("protocol") == "nvme":
        return None
    reasons = []
    worst = 1.0
    for aid, (key, _steps) in BUCKETS.items():
        a = attrs.get(aid)
        if not a:
            continue
        raw = int(a.get("raw") or 0)
        times = ratio(aid, raw)
        if times <= 1.0:
            continue
        worst = max(worst, times)
        params = {"n": raw, "times": _times_text(times)}
        reasons.append(
            {
                "key": key,
                "points": 0,
                "text": TEXT[key].format(**params),
                "text_key": f"dh.risk.{key}",
                "params": params,
                "times": times,
            }
        )
    reasons.sort(key=lambda r: -r["times"])
    for r in reasons:
        r.pop("times")
    # counters of one failing drive move together, so the strongest one is the drive's ratio
    return {"band": band(worst), "times": round(worst, 1), "reasons": reasons, "source": SOURCE}


def rate_pct(risk: dict[str, Any] | None) -> float | None:
    """The drive's likely failure rate this year, % (the typical rate times its ratio)."""
    if not risk:
        return None
    return round(FLEET_AFR_PCT * float(risk.get("times") or 1.0), 2)
