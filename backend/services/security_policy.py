"""Security baseline profile, per-check snooze/accept-risk, and scheduled check policy.

Stored in DATA_DIR/security_policy.json (0o600 via atomic_write_json).
Zero disk-waking operations; safe to read on both Companion and Kiboto OS.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

import backend.config as config
from backend.fsutil import atomic_write_json
from backend.ignored_errors import ignored

BASELINES = ("home", "strict")
UNSUPPRESSIBLE_CHECKS = frozenset({"default_password"})
MAX_SUPPRESSIONS = 100
_CHECK_ID_RE = re.compile(r"\A[a-zA-Z0-9_-]{1,64}\Z")
_MAX_REASON_LEN = 240
_MIN_INTERVAL_HOURS = 1
_MAX_INTERVAL_HOURS = 720
_MIN_SNOOZE_DAYS = 1
_MAX_SNOOZE_DAYS = 365

_lock = threading.Lock()
_badge_gen = 0
_badge_gen_lock = threading.Lock()


def badge_generation() -> int:
    """Monotonic counter bumped whenever security/policy/user/MFA/firewall state mutates."""
    with _badge_gen_lock:
        return _badge_gen


def note_badge_change() -> int:
    """Invalidates cached Security Hub badge snapshots after a security-relevant mutation."""
    global _badge_gen
    with _badge_gen_lock:
        _badge_gen += 1
        return _badge_gen


def policy_mtime_ns() -> int:
    """Modification stamp of security_policy.json (0 when absent) for badge cache keying."""
    try:
        return os.stat(_policy_path()).st_mtime_ns
    except OSError:
        return 0


class SecurityPolicyError(ValueError):
    """Domain validation error with a static error code (never embeds raw input)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _policy_path() -> str:
    return os.path.join(config.DATA_DIR, "security_policy.json")


def _default_schedule() -> dict[str, Any]:
    return {
        "enabled": False,
        "interval_hours": 24,
        "notify_on_drop": True,
        "last_run_at": None,
        "last_score": None,
    }


def _normalize_schedule(raw: Any) -> dict[str, Any]:
    base = _default_schedule()
    if not isinstance(raw, dict):
        return base
    base["enabled"] = bool(raw.get("enabled", False))
    try:
        hours = int(raw.get("interval_hours", 24))
    except (TypeError, ValueError):
        hours = 24
    base["interval_hours"] = max(_MIN_INTERVAL_HOURS, min(_MAX_INTERVAL_HOURS, hours))
    base["notify_on_drop"] = bool(raw.get("notify_on_drop", True))
    last_run = raw.get("last_run_at")
    try:
        base["last_run_at"] = float(last_run) if last_run is not None else None
    except (TypeError, ValueError):
        base["last_run_at"] = None
    last_score = raw.get("last_score")
    try:
        base["last_score"] = int(last_score) if last_score is not None else None
    except (TypeError, ValueError):
        base["last_score"] = None
    return base


def _prune_suppressions(raw: Any, now: float) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for cid, entry in raw.items():
        if len(out) >= MAX_SUPPRESSIONS:
            break
        if not isinstance(cid, str) or cid in UNSUPPRESSIBLE_CHECKS or not _CHECK_ID_RE.fullmatch(cid):
            continue
        if not isinstance(entry, dict):
            continue
        until_raw = entry.get("until")
        until: float | None = None
        if until_raw is not None:
            try:
                until = float(until_raw)
            except (TypeError, ValueError):
                continue
            if until <= now:
                continue
        at_raw = entry.get("at")
        try:
            at_val = float(at_raw) if at_raw is not None else now
        except (TypeError, ValueError):
            at_val = now
        out[cid] = {
            "reason": str(entry.get("reason") or "")[:_MAX_REASON_LEN],
            "until": until,
            "by": str(entry.get("by") or ""),
            "at": at_val,
        }
    return out


def _read_raw() -> dict[str, Any]:
    path = _policy_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        # This optional file is created on the first save. Still report a missing data
        # folder, a dangling link or any failure reading an existing policy.
        if isinstance(exc, FileNotFoundError) and os.path.isdir(config.DATA_DIR) and not os.path.lexists(path):
            return {}
        ignored("backend.services.security_policy._read_raw")
        return {}


def _write_locked(policy: dict[str, Any]) -> None:
    atomic_write_json(_policy_path(), policy, indent=2)
    note_badge_change()


def validate_check_id(check_id: str) -> str:
    """Validate and return a clean check_id, raising SecurityPolicyError on invalid input."""
    if not isinstance(check_id, str) or not _CHECK_ID_RE.fullmatch(check_id):
        raise SecurityPolicyError("invalid_check_id", "Invalid check id.")
    return check_id


def load_policy(now: float | None = None) -> dict[str, Any]:
    """Load and normalize security policy, pruning any expired suppressions."""
    ts = time.time() if now is None else float(now)
    with _lock:
        raw = _read_raw()
    baseline = str(raw.get("baseline") or "home").lower()
    if baseline not in BASELINES:
        baseline = "home"
    return {
        "baseline": baseline,
        "suppressions": _prune_suppressions(raw.get("suppressions"), ts),
        "schedule": _normalize_schedule(raw.get("schedule")),
    }


def get_baseline() -> str:
    return str(load_policy()["baseline"])


def set_baseline(baseline: str) -> dict[str, Any]:
    norm = str(baseline or "").strip().lower()
    if norm not in BASELINES:
        raise SecurityPolicyError("invalid_baseline", "Unsupported security baseline.")
    now = time.time()
    with _lock:
        raw = _read_raw()
        policy = {
            "baseline": norm,
            "suppressions": _prune_suppressions(raw.get("suppressions"), now),
            "schedule": _normalize_schedule(raw.get("schedule")),
        }
        _write_locked(policy)
        return policy


def active_suppressions(now: float | None = None) -> dict[str, dict[str, Any]]:
    return dict(load_policy(now=now)["suppressions"])


def snooze_check(
    check_id: str,
    *,
    reason: str = "",
    days: int | None = None,
    by: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Suppress a failed check temporarily (days) or permanently (days=None).

    Refuses to suppress default_password with SecurityPolicyError.
    """
    cid = validate_check_id(check_id)
    if cid in UNSUPPRESSIBLE_CHECKS:
        raise SecurityPolicyError("unsuppressible_check", "The default administrator password check cannot be snoozed.")
    ts = time.time() if now is None else float(now)
    until: float | None = None
    if days is not None:
        if not (_MIN_SNOOZE_DAYS <= int(days) <= _MAX_SNOOZE_DAYS):
            raise SecurityPolicyError("invalid_snooze_days", "Snooze duration must be between 1 and 365 days.")
        until = ts + int(days) * 86400.0
    entry = {
        "reason": str(reason or "").strip()[:_MAX_REASON_LEN],
        "until": until,
        "by": str(by or ""),
        "at": ts,
    }
    with _lock:
        raw = _read_raw()
        baseline = str(raw.get("baseline") or "home").lower()
        if baseline not in BASELINES:
            baseline = "home"
        suppressions = _prune_suppressions(raw.get("suppressions"), ts)
        if cid not in suppressions and len(suppressions) >= MAX_SUPPRESSIONS:
            raise SecurityPolicyError("suppression_limit", "Snoozed check limit reached.")
        suppressions[cid] = entry
        policy = {
            "baseline": baseline,
            "suppressions": suppressions,
            "schedule": _normalize_schedule(raw.get("schedule")),
        }
        _write_locked(policy)
    return dict(entry)


def unsnooze_check(check_id: str) -> bool:
    cid = validate_check_id(check_id)
    now = time.time()
    with _lock:
        raw = _read_raw()
        baseline = str(raw.get("baseline") or "home").lower()
        if baseline not in BASELINES:
            baseline = "home"
        suppressions = _prune_suppressions(raw.get("suppressions"), now)
        removed = suppressions.pop(cid, None) is not None
        if removed:
            policy = {
                "baseline": baseline,
                "suppressions": suppressions,
                "schedule": _normalize_schedule(raw.get("schedule")),
            }
            _write_locked(policy)
        return removed


def get_schedule() -> dict[str, Any]:
    return dict(load_policy()["schedule"])


def update_schedule(
    *,
    enabled: bool | None = None,
    interval_hours: int | None = None,
    notify_on_drop: bool | None = None,
) -> dict[str, Any]:
    if interval_hours is not None and not (_MIN_INTERVAL_HOURS <= int(interval_hours) <= _MAX_INTERVAL_HOURS):
        raise SecurityPolicyError("invalid_interval", "Check interval must be between 1 and 720 hours.")
    now = time.time()
    with _lock:
        raw = _read_raw()
        baseline = str(raw.get("baseline") or "home").lower()
        if baseline not in BASELINES:
            baseline = "home"
        sched = _normalize_schedule(raw.get("schedule"))
        if enabled is not None:
            sched["enabled"] = bool(enabled)
        if interval_hours is not None:
            sched["interval_hours"] = int(interval_hours)
        if notify_on_drop is not None:
            sched["notify_on_drop"] = bool(notify_on_drop)
        policy = {
            "baseline": baseline,
            "suppressions": _prune_suppressions(raw.get("suppressions"), now),
            "schedule": sched,
        }
        _write_locked(policy)
        return dict(sched)


def record_schedule_run(score: int, ran_at: float | None = None) -> dict[str, Any]:
    ts = time.time() if ran_at is None else float(ran_at)
    with _lock:
        raw = _read_raw()
        baseline = str(raw.get("baseline") or "home").lower()
        if baseline not in BASELINES:
            baseline = "home"
        sched = _normalize_schedule(raw.get("schedule"))
        sched["last_run_at"] = ts
        sched["last_score"] = int(score)
        policy = {
            "baseline": baseline,
            "suppressions": _prune_suppressions(raw.get("suppressions"), ts),
            "schedule": sched,
        }
        _write_locked(policy)
        return dict(sched)
