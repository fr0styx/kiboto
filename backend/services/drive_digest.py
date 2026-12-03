"""A monthly note about the drives, through the notification channels people already set up:
each drive's verdict and score, whether its verdict changed, its self-tests, how warm it got
and, for SSDs, how worn it is. Off unless "drive_digest" is turned on in the notification
settings. Sent on the 1st of the month at DIGEST_HOUR (local time), once. Everything comes from
stored records: no drive is woken.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

DIGEST_DAY = 1
DIGEST_HOUR = 9
DAYS = 30
DAY = 86400


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "drive_digest.json")


def _drive_line(dev: str, serial: str, verdict: dict[str, Any], now: float, lang: str) -> str:
    """One drive's line: verdict and score, a verdict change, tests, temperatures, wear."""
    from backend import drive_health, drive_timeline, i18n
    from backend.db import get_smart_history_samples, get_smart_test_history

    since = now - DAYS * DAY
    lk = str(verdict.get("label_key") or verdict.get("verdict") or "unknown")
    if lk in ("now", "soon"):
        lk = f"{lk}_{'replace' if verdict.get('kind') == 'replace' else 'other'}"
    label = i18n.t(f"dh.label.{lk}", drive_health.LABELS.get(lk, lk), None, lang)
    score = verdict.get("score")
    line = i18n.t(
        "alert.drive_digest.drive" if score is not None else "alert.drive_digest.drive_plain",
        "- {dev}: {label}, score {score}" if score is not None else "- {dev}: {label}",
        {"dev": dev, "label": label, "score": score},
        lang,
    )
    changes = [e for e in drive_timeline.logged(serial, since) if e.get("kind") == "verdict"] if serial else []
    if changes:
        line += i18n.t(
            "alert.drive_digest.changed",
            " (changed {n, plural, one {once} other {# times}} this month)",
            {"n": len(changes)},
            lang,
        )
    tests = [t for t in get_smart_test_history(dev, 50) if float(t.get("ts") or 0) >= since]
    if tests:
        failed = sum(1 for t in tests if not t.get("passed"))
        line += i18n.t(
            "alert.drive_digest.tests",
            "; {n, plural, one {# self-test} other {# self-tests}}, {failed} failed",
            {"n": len(tests), "failed": failed},
            lang,
        )
    samples = get_smart_history_samples(dev, days=DAYS)
    temps = [float(s["temp"]) for s in samples if s.get("temp")]
    if temps:
        line += i18n.t(
            "alert.drive_digest.temp", "; {low}–{high} °C", {"low": f"{min(temps):g}", "high": f"{max(temps):g}"}, lang
        )
    worn = [int(s["nvme_pct_used"]) for s in samples if s.get("nvme_pct_used") is not None]
    if worn and worn[-1]:
        line += i18n.t(
            "alert.drive_digest.wear",
            "; {used}% of its rated writes used (+{grew} this month)",
            {"used": worn[-1], "grew": max(0, worn[-1] - worn[0])},
            lang,
        )
    return line


def report(now: float | None = None, lang: str | None = None, drives: dict[str, str] | None = None) -> tuple[str, str]:
    """(title, message) of the monthly drive note, in the household's language."""
    from backend import i18n
    from backend.state import Z_STATE

    now = time.time() if now is None else now
    if lang is None:
        from backend.services.notifications import alert_language

        lang = alert_language()
    if drives is None:
        from backend.hardware.disks import drive_serials_by_dev

        drives = drive_serials_by_dev()
    with Z_STATE.smart.lock:
        verdicts = Z_STATE.smart.snapshot("verdicts")
    devs = sorted(set(drives) | set(verdicts))
    lines = [_drive_line(dev, drives.get(dev, ""), verdicts.get(dev) or {}, now, lang) for dev in devs]
    attention = [d for d in devs if (verdicts.get(d) or {}).get("verdict") in ("soon", "now")]
    if not devs:
        head = i18n.t("alert.drive_digest.none", "No drives were read this month.", None, lang)
    elif attention:
        head = i18n.t(
            "alert.drive_digest.attention",
            "{n, plural, one {# drive needs} other {# drives need}} attention: {list}. Open Drive Health for what to do.",
            {"n": len(attention), "list": ", ".join(attention)},
            lang,
        )
    else:
        head = i18n.t("alert.drive_digest.fine", "All drives look fine.", None, lang)
    title = i18n.t("alert.drive_digest.title", "Kiboto monthly drive report", None, lang)
    return title, head + ("\n\n" + "\n".join(lines) if lines else "")


def send_monthly_if_due(now: float | None = None, send: Callable[..., Any] | None = None) -> bool:
    """From the scheduler every minute: on the 1st at DIGEST_HOUR, once a month, when turned on."""
    from backend.services.notifications import load_notification_config

    now = time.time() if now is None else now
    if not load_notification_config().get("drive_digest", False):
        return False
    t = time.localtime(now)
    if t.tm_mday != DIGEST_DAY or t.tm_hour != DIGEST_HOUR:
        return False
    month = time.strftime("%Y-%m", t)
    with locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        if state.get("month") == month:
            return False
        state["month"] = month
        atomic_write_json(_state_file(), state)
    if send is None:
        from backend.services.notifications import send_notification as send
    title, message = report(now)
    send(title=title, message=message, level="normal", event_type="health", dedup_key=f"drive_digest_{month}")
    return True
