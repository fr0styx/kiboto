"""A drive's story, newest first: verdict changes, the first error of each kind, self-tests,
firmware and device-name changes, hot days, and the owner's dates.

Verdicts, firmware and device names are written down here when they change (note()); the
rest is read when asked from what Kiboto keeps already (smart_history, smart_test_history,
drive_notes). Nothing here touches a disk.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

KEEP_DAYS = 400
MAX_EVENTS = 200  # per drive
MAX_HOT_DAYS = 10
DAY = 86400
_last: dict[str, dict[str, Any]] = {}  # serial -> what was noted last (saves reading the file)
_lock = threading.Lock()

ERRORS = {  # smart_history column -> (key, English text) of its first rise
    "reallocated_sectors": ("reallocated", "First replaced sectors ({n})"),
    "pending_sectors": ("pending", "First sectors waiting to be replaced ({n})"),
    "offline_uncorrectable": ("offline_uncorrectable", "First unreadable sectors ({n})"),
    "crc_errors": ("crc", "First cable errors ({n})"),
    "command_timeouts": ("timeouts", "First command timeouts ({n})"),
    "spin_retries": ("spin_retries", "First spin-up retries ({n})"),
    "nvme_media_errors": ("media_errors", "First media errors ({n})"),
}


def _file() -> str:
    return os.path.join(config.DATA_DIR, "drive_timeline.json")


def _key(serial: Any) -> str:
    s = str(serial or "").strip()
    return "" if not s or "standby" in s.lower() or s.lower() in ("unknown", "n/a") else s.upper()


def _event(ts: float, kind: str, key: str, text: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"ts": int(ts), "kind": kind, "text": text, "text_key": f"dh.tl.{key}", "params": params or {}}


def _changes(prev: dict[str, Any], now_: dict[str, Any], ts: float) -> list[dict[str, Any]]:
    from backend.drive_health import LABELS

    out = []
    if not prev:
        return [_event(ts, "note", "first_seen", "First seen by Kiboto", {"dev": now_.get("dev") or ""})]
    lk = now_.get("label_key")
    if lk and lk != prev.get("label_key") and now_.get("verdict") not in (None, "unknown"):
        out.append(
            _event(
                ts,
                "verdict",
                f"verdict.{lk}",
                f"Verdict: {LABELS.get(lk, lk)}",
                {"label_key": lk, "was": prev.get("label_key") or "", "summary_key": now_.get("summary_key") or ""},
            )
        )
    fw, was_fw = now_.get("firmware"), prev.get("firmware")
    if fw and was_fw and fw != was_fw:
        out.append(_event(ts, "firmware", "firmware", f"Firmware {was_fw} → {fw}", {"was": was_fw, "now": fw}))
    dev, was_dev = now_.get("dev"), prev.get("dev")
    if dev and was_dev and dev != was_dev:
        out.append(_event(ts, "bay", "bay", f"Now seen as {dev} (was {was_dev})", {"dev": dev, "was": was_dev}))
    return out


def note(serial: Any, seen: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
    """Writes down what changed for a drive since it was last seen: `seen` has its dev, verdict,
    label_key, summary_key and firmware (an empty firmware, e.g. from a sleeping drive, is kept
    as it was). Returns the new events; the file is only written when there are some."""
    key = _key(serial)
    if not key:
        return []
    now = time.time() if now is None else now
    with _lock:
        prev = _last.get(key)
        if prev is None:
            with locked_json(_file()):
                prev = ((read_json(_file(), {}) or {}).get(key) or {}).get("last") or {}
        merged = {**prev, **{k: v for k, v in seen.items() if v not in (None, "")}}
        if seen.get("verdict") == "unknown":
            merged = {**merged, **{k: prev[k] for k in ("verdict", "label_key") if k in prev}}
        events = _changes(prev, merged, now)
        _last[key] = merged
        if not events and merged == prev:
            return []
        try:
            with locked_json(_file()):
                data = read_json(_file(), {}) or {}
                entry = data.get(key) or {}
                kept = [e for e in entry.get("events") or [] if now - float(e.get("ts") or 0) < KEEP_DAYS * DAY]
                data[key] = {"last": merged, "events": (kept + events)[-MAX_EVENTS:]}
                atomic_write_json(_file(), data)
        except (OSError, ValueError):
            logger.warning("drive_timeline: %s not written", _file(), exc_info=True)
    return events


def logged(serial: Any, since: float) -> list[dict[str, Any]]:
    """The events written down for a drive since `since`."""
    entry = (read_json(_file(), {}) or {}).get(_key(serial)) or {}
    return [e for e in entry.get("events") or [] if float(e.get("ts") or 0) >= since]


def first_errors(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first time each error counter rose from zero within the stored samples."""
    out = []
    for col, (key, text) in ERRORS.items():
        prev = None
        for s in samples:
            v = int(s.get(col) or 0)
            if prev == 0 and v > 0:
                out.append(_event(s["ts"], "first_error", f"err.{key}", text.format(n=v), {"n": v}))
                break
            prev = v
    return out


def hot_days(samples: list[dict[str, Any]], warm: int) -> list[dict[str, Any]]:
    """The days the drive reached its warm limit (the hottest reading of each), latest first."""
    peaks: dict[str, tuple[float, float]] = {}
    for s in samples:
        t = s.get("temp")
        if t is None or float(t) < warm:
            continue
        day = time.strftime("%Y-%m-%d", time.localtime(s["ts"]))
        if day not in peaks or float(t) > peaks[day][1]:
            peaks[day] = (s["ts"], float(t))
    days = sorted(peaks.values(), reverse=True)[:MAX_HOT_DAYS]
    return [
        _event(ts, "temperature", "hot", f"Reached {t:g} °C (warm from {warm} °C)", {"temp": f"{t:g}", "limit": warm})
        for ts, t in days
    ]


def tests(rows: list[dict[str, Any]], since: float) -> list[dict[str, Any]]:
    """Self-tests from smart_test_history."""
    out = []
    for r in rows:
        if float(r.get("ts") or 0) < since:
            continue
        what = str(r.get("test_type") or "").lower()
        kind = "long" if "long" in what or "ext" in what else "short"
        word = "passed" if r.get("passed") else "failed"
        out.append(
            _event(
                r["ts"],
                "test",
                f"test_{kind}_{word}",
                f"{kind.capitalize()} self-test {word}",
                {"kind": kind, "status": str(r.get("status") or "")},
            )
        )
    return out


def owner_dates(notes: dict[str, Any], since: float, now: float) -> list[dict[str, Any]]:
    """The purchase date and a warranty that ended, from the owner's details, inside the window."""
    out = []
    for field, key, text in (("bought", "bought", "Bought"), ("warranty_until", "warranty_ended", "Warranty ended")):
        try:
            day = dt.date.fromisoformat(str(notes.get(field) or ""))
        except ValueError:
            continue
        ts = time.mktime(day.timetuple())
        if since <= ts <= now:
            out.append(_event(ts, "note", key, text, {"date": day.isoformat()}))
    return out


def build(serial: Any, dev: str | None, days: int = 90, now: float | None = None) -> list[dict[str, Any]]:
    """Every event of a drive in the last `days` days, newest first."""
    from backend import drive_health, drive_notes
    from backend.db import get_smart_history_samples, get_smart_test_history

    now = time.time() if now is None else now
    since = now - days * DAY
    events = logged(serial, since)
    notes = drive_notes.notes_for(serial) if serial else {}
    events += owner_dates(notes, since, now)
    if dev:
        samples = get_smart_history_samples(dev, days=days, bucket_secs=3600)
        nvme = dev.startswith("nvme")
        warm, _hot = drive_health.limits_for(drive_health.kind_of(dev, nvme), notes.get("temp_limit"))
        events += first_errors(samples) + hot_days(samples, warm)
        events += tests(get_smart_test_history(dev, 50), since)
    events.sort(key=lambda e: -e["ts"])
    return events
