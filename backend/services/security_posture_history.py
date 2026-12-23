"""Security posture score history ring buffer and lightweight scheduled checker.

Persisted to DATA_DIR/security_posture_history.json (0o600 via atomic_write_json),
capped at 90 snapshots, deduplicating unchanged same-day entries unless force=True.
Scheduled checks are zero-wake and disabled in TESTING=1 / KIBOTO_TEST_MODE=1.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

import backend.config as config
from backend.fsutil import atomic_write_json
from backend.ignored_errors import ignored
from backend.settings import test_mode

MAX_ENTRIES = 90
CHECK_EVERY_SECS = 900
_APP_SCAN_ISSUE_IDS = frozenset({"sec-issue-app-scan", "sec-issue-app-weaknesses"})

_lock = threading.Lock()


def compute_posture(
    advisor: dict[str, Any],
    rg_status: dict[str, Any],
    quarantine_count: int,
    updates_status: dict[str, Any],
    sb_status: str,
    app_serious_count: int,
    firewall_trial: bool = False,
) -> dict[str, Any]:
    """Single source of truth for posture status and total attention count across topbar pill, Overview, and scheduled history."""
    score = int(advisor.get("score", 100))
    grade = str(advisor.get("grade", "A"))
    issues = list(advisor.get("issues") or [])
    issue_ids = {str(i.get("id") or "") for i in issues}
    ransomware_frozen = bool(rg_status.get("frozen"))
    update_failed = bool(updates_status.get("failed"))
    restart_needed = bool(updates_status.get("restart_needed"))
    sb_waiting = sb_status == "waiting"
    extra_app_issue = 1 if (app_serious_count > 0 and not (_APP_SCAN_ISSUE_IDS & issue_ids)) else 0
    has_quarantine = 1 if int(quarantine_count) > 0 else 0
    fw_trial = 1 if firewall_trial else 0

    attention_count = (
        len(issues)
        + (1 if ransomware_frozen else 0)
        + has_quarantine
        + (1 if update_failed else 0)
        + (1 if restart_needed else 0)
        + (1 if sb_waiting else 0)
        + extra_app_issue
        + fw_trial
    )

    has_critical = (
        ransomware_frozen
        or quarantine_count > 0
        or any(str(i.get("severity") or "").lower() == "critical" for i in issues)
        or score < 60
    )
    if has_critical:
        status = "attention"
    elif attention_count > 0 or score < 90:
        status = "warn"
    else:
        status = "ok"

    return {
        "status": status,
        "score": score,
        "grade": grade,
        "attention_count": attention_count,
        "ransomware_frozen": ransomware_frozen,
        "quarantine_count": max(0, int(quarantine_count)),
        "issues_count": len(issues),
        "evaluated_at": float(advisor.get("evaluated_at") or time.time()),
    }


def _history_path() -> str:
    return os.path.join(config.DATA_DIR, "security_posture_history.json")


def _utc_day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def _read_entries() -> list[dict[str, Any]]:
    try:
        with open(_history_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError):
        ignored("backend.services.security_posture_history._read_entries")
    return []


def load_history(limit: int = 30) -> list[dict[str, Any]]:
    """Return up to `limit` most recent snapshots in chronological order."""
    cap = max(1, min(MAX_ENTRIES, int(limit)))
    with _lock:
        entries = _read_entries()
    return entries[-cap:]


def record_snapshot(
    *,
    score: int,
    grade: str,
    status: str,
    attention_count: int,
    issues_count: int,
    baseline: str = "home",
    trigger: str = "manual",
    force: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Append a posture snapshot to the 90-entry ring buffer.

    Deduplicates unchanged same-day snapshots unless `force=True`.
    """
    ts = time.time() if now is None else float(now)
    day = _utc_day(ts)
    snap: dict[str, Any] = {
        "ts": ts,
        "day": day,
        "score": int(score),
        "grade": str(grade),
        "status": str(status),
        "attention_count": max(0, int(attention_count)),
        "issues_count": max(0, int(issues_count)),
        "baseline": str(baseline or "home"),
        "trigger": str(trigger or "manual"),
    }
    with _lock:
        entries = _read_entries()
        if not force and entries:
            last = entries[-1]
            if (
                last.get("day") == day
                and last.get("score") == snap["score"]
                and last.get("grade") == snap["grade"]
                and last.get("attention_count") == snap["attention_count"]
                and last.get("baseline") == snap["baseline"]
            ):
                return dict(last)
        entries.append(snap)
        if len(entries) > MAX_ENTRIES:
            entries = entries[-MAX_ENTRIES:]
        atomic_write_json(_history_path(), entries, indent=2)
    return snap


def run_scheduled_check_once(now: float | None = None) -> dict[str, Any] | None:
    """Evaluate posture and record a snapshot if a scheduled check is due (zero-wake)."""
    from backend import users_db
    from backend.services import security_advisor, security_policy

    ts = time.time() if now is None else float(now)
    sched = security_policy.get_schedule()
    if not sched.get("enabled"):
        return None
    last_run = sched.get("last_run_at")
    interval_s = int(sched.get("interval_hours") or 24) * 3600.0
    if last_run is not None and (ts - float(last_run)) < interval_s:
        return None

    from backend.services import (
        app_scan,
        firewall,
        malware_scan,
        ransomware_guard,
        secure_boot,
        security_updates,
    )

    def _safe_eval(label: str, default: Any, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, LookupError, AttributeError, sqlite3.Error):
            ignored(f"backend.services.security_posture_history.run_scheduled_check_once.{label}")
            return default

    advisor = security_advisor.evaluate_security_posture(None)
    rg_status = _safe_eval("ransomware", {}, lambda: ransomware_guard.get_guard().status())
    quarantine = _safe_eval("quarantine", [], malware_scan.quarantined)
    updates_raw = _safe_eval("updates", {}, security_updates.status)
    restart_pkgs = _safe_eval("restart_needs", None, security_updates.restart_needs)
    updates_status = {
        **(updates_raw if isinstance(updates_raw, dict) else {}),
        "restart_needed": restart_pkgs is not None,
    }
    sb_status = str(_safe_eval("secure_boot", "off", secure_boot.status) or "off")
    serious = _safe_eval("app_scan", [], app_scan.serious_apps)
    fw_trial = bool(_safe_eval("fw_trial", None, firewall.trial))

    posture = compute_posture(
        advisor=advisor,
        rg_status=rg_status if isinstance(rg_status, dict) else {},
        quarantine_count=len(quarantine) if isinstance(quarantine, list) else 0,
        updates_status=updates_status,
        sb_status=sb_status,
        app_serious_count=len(serious) if isinstance(serious, list) else 0,
        firewall_trial=fw_trial,
    )
    score = int(posture["score"])
    grade = str(posture["grade"])
    snap = record_snapshot(
        score=score,
        grade=grade,
        status=str(posture["status"]),
        attention_count=int(posture["attention_count"]),
        issues_count=int(posture["issues_count"]),
        baseline=str(advisor.get("baseline") or "home"),
        trigger="scheduled",
        force=False,
        now=ts,
    )

    prev_score = sched.get("last_score")
    if sched.get("notify_on_drop", True) and prev_score is not None and score < int(prev_score):
        try:
            users_db.log_security_event(
                "security.posture.degraded",
                "warning",
                actor_username="system",
                details={
                    "previous_score": int(prev_score),
                    "score": score,
                    "grade": grade,
                    "delta": score - int(prev_score),
                    "baseline": str(advisor.get("baseline") or "home"),
                },
            )
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, sqlite3.Error):
            ignored("backend.services.security_posture_history.run_scheduled_check_once.log")

    security_policy.record_schedule_run(score, ran_at=ts)
    return snap


def posture_schedule_daemon(
    *,
    sleep: Callable[[float], None] = time.sleep,
    stop_event: threading.Event | None = None,
) -> None:
    """Supervised lightweight daemon: checks if a scheduled posture check is due."""
    if test_mode():
        return
    from backend.services.supervisor import beat
    from backend.state import Z_STATE

    while not Z_STATE.shutting_down:
        if stop_event is not None and stop_event.is_set():
            break
        beat("SecurityPostureSchedule")
        try:
            run_scheduled_check_once()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, sqlite3.Error):
            ignored("backend.services.security_posture_history.posture_schedule_daemon")
        if stop_event is not None:
            if stop_event.wait(CHECK_EVERY_SECS):
                break
        else:
            sleep(CHECK_EVERY_SECS)
