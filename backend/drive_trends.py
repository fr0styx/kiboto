"""Trend warnings: what is getting worse in a drive's stored history, said in one plain line.

"Sectors waiting to be replaced grew from 0 to 24 this week." Each trend takes points off the
drive's score, and a failure counter that keeps growing raises its risk band a step. There is no
predicted failure date: a count that grows says "worse", not "when".

The rules, over the stored samples (smart_history; nothing touches a disk):
- nothing is said until the samples span MIN_DAYS (a week);
- an error counter is "growing" when it rose more than once within the last WINDOW_DAYS; a single
  rise is a "jump" (the verdict's own rules already weigh how big it is). Home counts growing
  counters, Careful counts jumps too;
- the NVMe error log's own count only counts in Careful: many drives log harmless entries;
- temperature: the last week's average at least TEMP_DRIFT_C warmer than the weeks before it;
- NVMe wear: the rated writes used rose WEAR_POINTS or more within the window.
"""

from __future__ import annotations

import time
from typing import Any

DAY = 86400
MIN_DAYS = 7
WINDOW_DAYS = 30
WEEK_DAYS = 7
TEMP_DRIFT_C = {False: 5.0, True: 3.0}  # Home, Careful
WEAR_POINTS = {False: 3, True: 2}
TEMP_POINTS = 5  # points a warmer week or fast wear takes off
WEAR_TREND_POINTS = 5

# history column -> (reason key, points when growing, English name)
TRACKED: dict[str, tuple[str, int, str]] = {
    "reallocated_sectors": ("reallocated", 10, "Replaced sectors"),
    "pending_sectors": ("pending", 10, "Sectors waiting to be replaced"),
    "offline_uncorrectable": ("offline", 10, "Unreadable sectors"),
    "reported_uncorrectable": ("reported", 10, "Errors it could not correct"),
    "nvme_media_errors": ("media", 10, "Media errors"),
    "crc_errors": ("crc", 5, "Cable transfer errors"),
    "command_timeouts": ("timeouts", 5, "Command timeouts"),
    "nonmedium_errors": ("nonmedium", 5, "Errors outside the disk surface"),
    "nvme_err_entries": ("errlog", 3, "Entries in the SSD's error log"),
}
CAREFUL_ONLY = {"nvme_err_entries"}
# counters large fleets tie to failure: their growth raises the risk band
FAILURE = {"reallocated_sectors", "pending_sectors", "offline_uncorrectable", "reported_uncorrectable"}
FAILURE |= {"nvme_media_errors"}
BANDS = ("typical", "raised", "high", "very_high")


def _reason(key: str, points: int, text: str, params: dict[str, Any], counter: str, kind: str) -> dict[str, Any]:
    return {
        "key": f"trend_{key.split('.')[0]}",
        "points": points,
        "text": text,
        "text_key": f"dh.tr.{key}",
        "params": params,
        "counter": counter,
        "kind": kind,
    }


def _series(rows: list[dict[str, Any]], col: str) -> list[tuple[float, int]]:
    out = []
    for r in rows:
        v = r.get(col)
        if r.get("ts") and v is not None:
            out.append((float(r["ts"]), int(v)))
    return out


def _window(series: list[tuple[float, int]], now: float) -> list[tuple[float, int]]:
    """The samples of the window, starting with the last one before it (the fairest base)."""
    since = now - WINDOW_DAYS * DAY
    before = [i for i, (ts, _v) in enumerate(series) if ts < since]
    return series[before[-1] if before else 0 :]


def _value_at(series: list[tuple[float, int]], ts: float) -> int | None:
    got = [v for t, v in series if t <= ts]
    return got[-1] if got else None


def counter_trend(rows: list[dict[str, Any]], col: str, now: float, careful: bool) -> dict[str, Any] | None:
    """The trend reason for one counter, or None when it is steady (or too little is stored)."""
    key, points, name = TRACKED[col]
    if col in CAREFUL_ONLY and not careful:
        return None
    s = _series(rows, col)
    if len(s) < 2 or s[-1][0] - s[0][0] < MIN_DAYS * DAY:
        return None
    win = _window(s, now)
    rises = sum(1 for (_t0, a), (_t1, b) in zip(win, win[1:], strict=False) if b > a)
    if not rises or (rises == 1 and not careful):
        return None
    kind = "growing" if rises > 1 else "jump"
    pts = points if kind == "growing" else max(1, points // 2)
    last = s[-1][1]
    week = _value_at(s, now - WEEK_DAYS * DAY)
    if week is not None and last > week:
        params = {"from": week, "to": last}
        return _reason(f"{key}.week", pts, f"{name} grew from {week} to {last} this week", params, col, kind)
    start = win[0][1]
    params = {"from": start, "to": last, "days": WINDOW_DAYS}
    text = f"{name} grew from {start} to {last} in the last {WINDOW_DAYS} days"
    return _reason(f"{key}.days", pts, text, params, col, kind)


def temp_trend(rows: list[dict[str, Any]], now: float, careful: bool) -> dict[str, Any] | None:
    """A warmer week ("It runs 6 °C warmer this week"): its average clearly above the weeks before."""
    pts = [(float(r["ts"]), float(r["temp"])) for r in rows if r.get("ts") and r.get("temp") not in (None, 0)]
    cut = now - WEEK_DAYS * DAY
    recent = [t for ts, t in pts if ts >= cut]
    before = [(ts, t) for ts, t in pts if ts < cut]
    if len(recent) < 3 or not before or cut - before[0][0] < WEEK_DAYS * DAY:
        return None
    was = round(sum(t for _ts, t in before) / len(before), 1)
    now_avg = round(sum(recent) / len(recent), 1)
    drift = round(now_avg - was, 1)
    if drift < TEMP_DRIFT_C[careful]:
        return None
    params = {"d": f"{drift:g}", "from": f"{was:g}", "to": f"{now_avg:g}"}
    text = f"It runs {drift:g} °C warmer this week than before ({was:g} → {now_avg:g} °C on average)"
    return _reason("temp", TEMP_POINTS, text, params, "temp", "drift")


def wear_trend(rows: list[dict[str, Any]], now: float, careful: bool) -> dict[str, Any] | None:
    """An SSD whose rated writes used rose quickly within the window."""
    s = [(ts, v) for ts, v in _series(rows, "nvme_pct_used") if v > 0]
    if len(s) < 2:
        return None
    win = _window(s, now)
    (t0, v0), (t1, v1) = win[0], win[-1]
    if t1 - t0 < MIN_DAYS * DAY or v1 - v0 < WEAR_POINTS[careful]:
        return None
    days = round((t1 - t0) / DAY)
    params = {"from": v0, "to": v1, "days": days}
    text = f"Rated writes used rose from {v0}% to {v1}% in {days} days"
    return _reason("wear", WEAR_TREND_POINTS, text, params, "nvme_pct_used", "growing")


def trends(history: list[dict[str, Any]] | None, now: float | None = None, careful: bool = False) -> list[dict]:
    """Every trend reason for a drive's stored samples, the heaviest first."""
    now = time.time() if now is None else now
    rows = sorted((h for h in history or [] if h.get("ts")), key=lambda h: h["ts"])
    if len(rows) < 2 or rows[-1]["ts"] - rows[0]["ts"] < MIN_DAYS * DAY:
        return []
    out = [counter_trend(rows, col, now, careful) for col in TRACKED]
    out += [temp_trend(rows, now, careful), wear_trend(rows, now, careful)]
    found = [r for r in out if r]
    found.sort(key=lambda r: -r["points"])
    return found


def public(reason: dict[str, Any]) -> dict[str, Any]:
    """A trend as a plain reason (what score_reasons and risk reasons carry)."""
    return {k: reason[k] for k in ("key", "points", "text", "text_key", "params")}


def raise_risk(risk: dict[str, Any] | None, found: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The fleet risk with growing failure counters added: their lines first and the band one step
    higher. `times` stays the fleet figure for the counts as they stand."""
    growing = [r for r in found or [] if r.get("counter") in FAILURE and r.get("kind") == "growing"]
    if not risk or not growing:
        return risk
    band = risk.get("band")
    step = BANDS.index(band) + 1 if band in BANDS else len(BANDS) - 1
    return {
        **risk,
        "band": BANDS[min(step, len(BANDS) - 1)],
        "reasons": [{**public(r), "points": 0} for r in growing] + list(risk.get("reasons") or []),
        "growing": True,
    }
