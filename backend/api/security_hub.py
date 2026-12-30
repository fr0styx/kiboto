"""Standalone Security Hub app aggregation and action endpoints (Wave 2 + Upgrades).

Aggregates posture, advisor checks, baseline policy, score history, scheduled checks,
alerts, OS security updates, ransomware guard state, ClamAV malware scanner/quarantine,
firewall rules, IP block policy/allowlist/blocks, listening ports, active sessions,
failed sign-ins, hardware security (TPM 2.0, Secure Boot, CPU crypto), container
vulnerability scans, and share-safe audit report exports without waking sleeping disks
or importing sibling API modules.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend import state as app_state
from backend import users_db
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    counter_ip,
    extract_token,
    get_current_principal,
    has_scope,
    require_scope,
)
from backend.ignored_errors import ignored
from backend.services import (
    activity_timeline,
    app_scan,
    exposure_map,
    firewall,
    host_security_hw,
    ip_block,
    known_devices,
    listening_ports,
    malware_scan,
    mfa_policy,
    ransomware_guard,
    secure_boot,
    security_advisor,
    security_alerts,
    security_policy,
    security_posture_history,
    security_updates,
    user_spaces,
)

router = APIRouter(prefix="/security-hub", tags=["Security"])

_ADMIN_ONLY = [Depends(require_scope("system:config"))]
_FAILED_SIGNIN_EVENTS = frozenset(
    {
        "auth.login.failed",
        "auth.lockout",
        "auth.login.blocked",
        "auth.mfa.failed",
    }
)
_APP_SCAN_ISSUE_IDS = frozenset({"sec-issue-app-scan", "sec-issue-app-weaknesses"})
_GUARD_EVENT_KEYS = frozenset({"guard_frozen", "guard_lifted"})
_MAX_EVENTS = 15
_MAX_PORTS = 100
_SESSION_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_POLICY_ERROR_DETAILS: dict[str, str] = {
    "invalid_baseline": "Unsupported security baseline.",
    "invalid_check_id": "Invalid check id.",
    "unsuppressible_check": "The default administrator password check cannot be snoozed.",
    "invalid_snooze_days": "Snooze duration must be between 1 and 365 days.",
    "suppression_limit": "Snoozed check limit reached.",
    "invalid_interval": "Check interval must be between 1 and 720 hours.",
}


class PolicyUpdateIn(BaseModel):
    baseline: Literal["home", "strict"]


class SnoozeCheckIn(BaseModel):
    reason: str = Field(default="", max_length=240)
    days: int | None = Field(default=None, ge=1, le=365)


class ScheduleUpdateIn(BaseModel):
    enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=720)
    notify_on_drop: bool | None = None


def _safe(label: str, default: Any, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, LookupError, AttributeError, sqlite3.Error):
        ignored(f"backend.api.security_hub.{label}")
        return default


def _default_advisor() -> dict[str, Any]:
    return {
        "score": 100,
        "grade": "A",
        "status": "secure",
        "baseline": "home",
        "suppressed_count": 0,
        "checks": [],
        "issues": [],
        "evaluated_at": time.time(),
    }


def _default_ransomware() -> dict[str, Any]:
    return {
        "enabled": False,
        "canaries": False,
        "rename_delete_limit": 0,
        "suspicious_limit": 0,
        "frozen": False,
        "frozen_at": None,
        "reason": "",
        "source": {},
        "snapshots": [],
        "canary_count": 0,
        "watch_mode": "off",
    }


def _default_malware() -> dict[str, Any]:
    return {
        "enabled": False,
        "running": False,
        "ready": False,
        "signatures": "",
        "kinds": {"upload_link": False, "inbox": False, "upload": False},
        "scanned": 0,
        "found": 0,
        "skipped": 0,
        "limit_mb": 25,
        "quarantine": [],
    }


def _default_ports() -> dict[str, Any]:
    return {"supported": False, "total_count": 0, "exposed_count": 0, "ports": []}


def _default_hardware() -> dict[str, Any]:
    return {
        "tpm_present": False,
        "tpm_version": "",
        "tpm_devices": [],
        "secure_boot": "efi_unknown",
        "entropy_bits": 0,
        "entropy_pool_bits": 0,
        "hw_rng": "",
        "aes_ni": False,
        "crypto_flags": [],
    }


def _default_app_scan() -> dict[str, Any]:
    return {
        "on": False,
        "hour": 3,
        "java": False,
        "pinned": False,
        "job": None,
        "waiting": False,
        "db_built_at": None,
        "db_updated_at": None,
        "last_error": "",
        "apps": [],
    }


def _default_updates() -> dict[str, Any]:
    return {
        "on": False,
        "last": None,
        "kernel_without_zfs": "",
        "failed": False,
        "from_copy": False,
    }


def _default_schedule() -> dict[str, Any]:
    return {
        "enabled": False,
        "interval_hours": 24,
        "notify_on_drop": True,
        "last_run_at": None,
        "last_score": None,
    }


def _default_ip_block_policy() -> dict[str, Any]:
    return {
        "auto_block_enabled": True,
        "fail_limit": ip_block.FAIL_LIMIT,
        "fail_window_minutes": ip_block.FAIL_WINDOW_S // 60,
        "block_hours": round(ip_block.FAIL_BLOCK_S / 3600.0, 2),
    }


def _compute_posture(
    advisor: dict[str, Any],
    rg_status: dict[str, Any],
    quarantine_count: int,
    updates_status: dict[str, Any],
    sb_status: str,
    app_serious_count: int,
    firewall_trial: bool = False,
) -> dict[str, Any]:
    return security_posture_history.compute_posture(
        advisor=advisor,
        rg_status=rg_status,
        quarantine_count=quarantine_count,
        updates_status=updates_status,
        sb_status=sb_status,
        app_serious_count=app_serious_count,
        firewall_trial=firewall_trial,
    )


_GUARD_EVENT_LABELS: dict[str, tuple[str, str]] = {
    "ransomware.frozen": ("Ransomware guard froze writable shares", "critical"),
    "ransomware.unfrozen": ("Ransomware guard freeze lifted", "normal"),
    "ransomware.settings.updated": ("Ransomware guard settings updated", "normal"),
    "ransomware.test_alert": ("Ransomware guard test alert sent", "warning"),
}


def _normalize_event(row: dict[str, Any]) -> dict[str, Any]:
    ev = str(row.get("event_type") or "")
    details = dict(row.get("details") or {})
    spec = security_alerts.ALERT_EVENTS.get(ev) or _GUARD_EVENT_LABELS.get(ev)
    label = str(spec[0]) if spec else ev
    if ev == "ransomware.frozen" and details.get("reason"):
        label = f"Ransomware guard: {details['reason']}"
    level = (
        str(spec[1])
        if spec
        else (
            "critical"
            if row.get("status") == "critical"
            else ("warning" if row.get("status") in ("failure", "blocked", "warning") else "normal")
        )
    )
    return {
        "id": row.get("id"),
        "event_type": ev,
        "status": str(row.get("status") or ""),
        "actor_username": str(row.get("actor_username") or ""),
        "actor_ip": str(row.get("actor_ip") or ""),
        "timestamp": float(row.get("timestamp") or 0.0),
        "label": label,
        "level": level,
        "details": details,
    }


def _collect_guard_state_events() -> list[dict[str, Any]]:
    with app_state.Z_STATE.lock:
        snapshot = list(app_state.Z_STATE.event_log)
    out: list[dict[str, Any]] = []
    for entry in snapshot:
        raw_details = entry.get("details")
        details: dict[str, Any] = dict(raw_details) if isinstance(raw_details, dict) else {}
        raw_params = details.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        key = str(details.get("key") or "")
        title = str(entry.get("title") or "")
        if key not in _GUARD_EVENT_KEYS and not title.lower().startswith("ransomware guard"):
            continue
        lvl = str(entry.get("level") or "info").lower()
        out.append(
            {
                "id": f"state-{entry.get('id')}",
                "event_type": key or "ransomware.guard",
                "status": "critical" if lvl == "critical" else ("warning" if lvl == "warning" else "info"),
                "actor_username": str(params.get("by") or ""),
                "actor_ip": "",
                "timestamp": float(entry.get("last_ts") or entry.get("ts") or 0.0),
                "label": str(entry.get("message") or title or key),
                "level": lvl,
                "details": details,
            }
        )
    return out


def _partition_events(
    logs: list[dict[str, Any]],
    guard_state_events: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    alerts: list[dict[str, Any]] = []
    ransomware_events: list[dict[str, Any]] = []
    failed_signins: list[dict[str, Any]] = []

    for row in logs:
        ev = str(row.get("event_type") or "")
        st = str(row.get("status") or "")
        ev_low = ev.lower()

        if len(alerts) < _MAX_EVENTS and (
            ev in security_alerts.ALERT_EVENTS or st in ("failure", "blocked", "warning")
        ):
            alerts.append(_normalize_event(row))
        if len(ransomware_events) < _MAX_EVENTS and ("ransomware" in ev_low or "freeze" in ev_low):
            ransomware_events.append(_normalize_event(row))
        if len(failed_signins) < _MAX_EVENTS and (
            ev in _FAILED_SIGNIN_EVENTS or (ev.startswith("auth.") and st in ("failure", "blocked"))
        ):
            failed_signins.append(_normalize_event(row))

    if guard_state_events:
        persisted_markers = [
            (
                "guard_frozen" if e.get("event_type") == "ransomware.frozen" else "guard_lifted",
                float(e.get("timestamp") or 0.0),
            )
            for e in ransomware_events
            if e.get("event_type") in ("ransomware.frozen", "ransomware.unfrozen")
        ]
        for gev in guard_state_events:
            gkey = str(gev.get("event_type") or "")
            gts = float(gev.get("timestamp") or 0.0)
            if any(mk == gkey and abs(mts - gts) <= 5.0 for mk, mts in persisted_markers):
                continue
            ransomware_events.append(gev)
        ransomware_events.sort(key=lambda e: float(e.get("timestamp") or 0.0), reverse=True)
        ransomware_events = ransomware_events[:_MAX_EVENTS]

    return alerts, ransomware_events, failed_signins


def _collect_firewall() -> dict[str, Any]:
    st = _safe("firewall.state", {"enabled": False, "outside": {}}, firewall.state)
    possible, why_not = _safe("firewall.capability", (False, ""), firewall.capability)
    v4, v6 = _safe("firewall.home", ((), ()), firewall.home)
    rules = _safe("firewall.ruleset", "", lambda: firewall.ruleset({**st, "enabled": True}))
    trial = _safe("firewall.trial", None, firewall.trial)
    home_q = _safe("firewall.home_question", {}, firewall.home_question, st)
    return {
        **st,
        "possible": bool(possible),
        "why_not": str(why_not or ""),
        "home": [*v4, *v6],
        "rules": str(rules or ""),
        "trial": trial,
        "home_question": dict(home_q or {}),
    }


def _current_session_prefix(request: Request | None) -> str:
    if request is None:
        return ""
    raw = extract_token(request)
    if not raw:
        return ""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _role_within_scopes(caller_scopes: list[str], target_role_id: str) -> bool:
    """Scope-based role hierarchy check (never trusts role_id alone)."""
    if has_scope(caller_scopes, "*"):
        return True
    if target_role_id == "superadmin":
        return False
    role = _safe("session.get_role", None, users_db.get_role, target_role_id) if target_role_id else None
    if not role:
        return False
    try:
        role_scopes = json.loads(role.get("scopes_json") or "[]")
    except ValueError:
        return False
    return isinstance(role_scopes, list) and all(has_scope(caller_scopes, str(s)) for s in role_scopes)


def _can_revoke_session(
    principal: AuthenticatedPrincipal | None,
    target_user_id: str,
    target_role_id: str,
    is_current: bool,
) -> bool:
    if is_current or principal is None:
        return False
    if principal.user_id and target_user_id == principal.user_id:
        # Own other session: allow interactive person sessions or callers holding users:write
        if not principal.is_api_token and not principal.is_system:
            return True
        return principal.has_scope("users:write")
    # Another user's session: strictly scope-gated (never trusts principal.role_id alone)
    if not principal.has_scope("users:write"):
        return False
    return _role_within_scopes(list(principal.scopes or []), str(target_role_id or ""))


def _collect_active_sessions(request: Request | None, principal: AuthenticatedPrincipal | None) -> list[dict[str, Any]]:
    cur_prefix = _current_session_prefix(request)
    rows = users_db.list_all_active_sessions(limit=50)
    out: list[dict[str, Any]] = []
    for row in rows:
        sid = str(row.get("id") or "")[:12]
        is_current = bool(cur_prefix and sid == cur_prefix)
        out.append(
            {
                "id": sid,
                "user_id": str(row.get("user_id") or ""),
                "username": str(row.get("username") or ""),
                "role_id": str(row.get("role_id") or "share_user"),
                "device": known_devices.describe(str(row.get("user_agent") or "")),
                "ip_address": str(row.get("ip_address") or ""),
                "created_at": float(row.get("created_at") or 0.0),
                "expires_at": float(row.get("expires_at") or 0.0),
                "last_active_at": float(row.get("last_active_at") or 0.0),
                "is_remembered": bool(row.get("is_remembered")),
                "is_current": is_current,
                "can_revoke": _can_revoke_session(
                    principal,
                    str(row.get("user_id") or ""),
                    str(row.get("role_id") or ""),
                    is_current,
                ),
            }
        )
    return out


def _caller_ip_of(request: Request | None) -> str:
    if request is None:
        return ""
    ip = str(client_ip(request) or "").strip()
    return "" if ip in ("", "unknown", "testclient") else ip


BADGE_CACHE_TTL_S = 20.0
BADGE_STALE_MAX_S = 120.0
_BADGE_LOCK = threading.Lock()
_BADGE_CACHE: dict[tuple[bool, int, int], dict[str, Any]] = {}
_BADGE_INFLIGHT: dict[tuple[bool, int, int], threading.Event] = {}
_BADGE_REFRESHING: set[tuple[bool, int, int]] = set()


def invalidate_badge_cache() -> None:
    """Clears cached Security Hub badge snapshots so the next request recomputes immediately."""
    with _BADGE_LOCK:
        _BADGE_CACHE.clear()
        _BADGE_REFRESHING.clear()
    security_policy.note_badge_change()


def _badge_cache_key(request: Request | None) -> tuple[bool, int, int]:
    return (
        security_advisor.is_https_request(request),
        security_policy.policy_mtime_ns(),
        security_policy.badge_generation(),
    )


def _app_serious_count_from_advisor(advisor: dict[str, Any]) -> int | None:
    for chk in advisor.get("checks") or []:
        if isinstance(chk, dict) and chk.get("id") == "app_scan":
            params = chk.get("params")
            if isinstance(params, dict) and "count" in params:
                return int(params["count"])
    return None


def _collect_badge_uncached(request: Request | None) -> dict[str, Any]:
    advisor = _safe("badge.advisor", _default_advisor(), security_advisor.evaluate_security_posture, request)
    rg_status = _safe("badge.ransomware", _default_ransomware(), lambda: ransomware_guard.get_guard().status())
    quarantine = _safe("badge.quarantine", [], malware_scan.quarantined)
    updates_raw = _safe("badge.updates", _default_updates(), security_updates.status)
    restart_pkgs = _safe("badge.restart_needs", None, security_updates.restart_needs)
    updates_status = {**updates_raw, "restart_needed": restart_pkgs is not None}
    sb_status = str(_safe("badge.secure_boot", "off", secure_boot.status) or "off")
    serious_count = _app_serious_count_from_advisor(advisor)
    if serious_count is None:
        serious_count = len(_safe("badge.app_scan", [], app_scan.serious_apps))
    fw_trial = bool(_safe("badge.fw_trial", None, firewall.trial))
    return _compute_posture(
        advisor=advisor,
        rg_status=rg_status,
        quarantine_count=len(quarantine),
        updates_status=updates_status,
        sb_status=sb_status,
        app_serious_count=serious_count,
        firewall_trial=fw_trial,
    )


def _store_badge(key: tuple[bool, int, int], data: dict[str, Any]) -> None:
    with _BADGE_LOCK:
        if len(_BADGE_CACHE) >= 4 and key not in _BADGE_CACHE:
            _BADGE_CACHE.clear()
        _BADGE_CACHE[key] = {"at": time.monotonic(), "data": dict(data)}


def _refresh_badge_bg(key: tuple[bool, int, int], request: Request | None) -> None:
    def _worker() -> None:
        try:
            fresh = _collect_badge_uncached(request)
            _store_badge(key, fresh)
        finally:
            with _BADGE_LOCK:
                _BADGE_REFRESHING.discard(key)

    threading.Thread(target=_worker, daemon=True, name="SecurityBadgeRefresh").start()


def _collect_badge(request: Request | None) -> dict[str, Any]:
    """Short-TTL (20 s) SWR + single-flight cached badge computation keyed by HTTPS & policy state."""
    key = _badge_cache_key(request)
    now = time.monotonic()
    wait_event: threading.Event | None = None
    with _BADGE_LOCK:
        entry = _BADGE_CACHE.get(key)
        if entry is not None:
            age = now - float(entry["at"])
            if age < BADGE_CACHE_TTL_S:
                return dict(entry["data"])
            if age < BADGE_STALE_MAX_S:
                if key not in _BADGE_REFRESHING:
                    _BADGE_REFRESHING.add(key)
                    _refresh_badge_bg(key, request)
                return dict(entry["data"])
        wait_event = _BADGE_INFLIGHT.get(key)
        if wait_event is None:
            my_event = threading.Event()
            _BADGE_INFLIGHT[key] = my_event
        else:
            my_event = None
    if wait_event is not None:
        wait_event.wait(timeout=15.0)
        with _BADGE_LOCK:
            entry = _BADGE_CACHE.get(key)
            if entry is not None:
                return dict(entry["data"])
        return _collect_badge_uncached(request)
    try:
        data = _collect_badge_uncached(request)
        _store_badge(key, data)
        return dict(data)
    finally:
        with _BADGE_LOCK:
            _BADGE_INFLIGHT.pop(key, None)
        if my_event is not None:
            my_event.set()


def _collect_summary(request: Request | None, principal: AuthenticatedPrincipal | None = None) -> dict[str, Any]:
    advisor = _safe("summary.advisor", _default_advisor(), security_advisor.evaluate_security_posture, request)
    rg_status = _safe("summary.ransomware", _default_ransomware(), lambda: ransomware_guard.get_guard().status())
    mw_status = _safe("summary.malware", _default_malware(), malware_scan.status)
    fw = _collect_firewall()
    blocks = _safe("summary.ip_blocks", [], ip_block.list_blocks)
    ip_policy = _safe("summary.ip_block_policy", _default_ip_block_policy(), ip_block.get_policy)
    ip_allowlist = _safe("summary.ip_allowlist", [], ip_block.list_allowlist)
    caller_ip = _safe("summary.caller_ip", "", _caller_ip_of, request)
    active_sessions = _safe("summary.active_sessions", [], _collect_active_sessions, request, principal)
    ports_raw = _safe("summary.ports", _default_ports(), listening_ports.list_ports)
    ports = {
        "supported": bool(ports_raw.get("supported")),
        "total_count": int(ports_raw.get("total_count", 0)),
        "exposed_count": int(ports_raw.get("exposed_count", 0)),
        "ports": list(ports_raw.get("ports") or [])[:_MAX_PORTS],
    }
    exp_map = _safe(
        "summary.exposure_map",
        {
            "vpn_active": False,
            "vpn_providers": [],
            "counts": {"internet": 0, "tailnet": 0, "lan": 0},
            "zones": {"internet": [], "tailnet": [], "lan": []},
        },
        exposure_map.collect,
        ports,
    )
    hw = _safe("summary.hardware", _default_hardware(), host_security_hw.collect)
    sb_status = str(_safe("summary.secure_boot", "off", secure_boot.status) or "off")
    ascan = _safe("summary.app_scan", _default_app_scan(), app_scan.status)
    updates_raw = _safe("summary.updates", _default_updates(), security_updates.status)
    restart_pkgs = _safe("summary.restart_needs", None, security_updates.restart_needs)
    updates = {
        **updates_raw,
        "restart_needed": restart_pkgs is not None,
        "restart_packages": list(restart_pkgs or []),
    }
    mfa_roles = _safe("summary.mfa_policy", [], mfa_policy.required_roles)
    exposed_ai = _safe("summary.exposed_ai", [], security_advisor.exposed_ai_runtimes)
    logs = _safe("summary.audit_logs", [], users_db.query_security_audit_logs, 80)
    guard_state_events = _safe("summary.guard_state_events", [], _collect_guard_state_events)
    history = _safe("summary.history", [], security_posture_history.load_history, 30)
    schedule = _safe("summary.schedule", _default_schedule(), security_policy.get_schedule)

    alerts, ransomware_events, failed_signins = _partition_events(list(logs or []), guard_state_events)
    quarantine_count = len(list(mw_status.get("quarantine") or []))
    app_serious_count = sum(1 for row in (ascan.get("apps") or []) if row.get("serious"))

    posture = _compute_posture(
        advisor=advisor,
        rg_status=rg_status,
        quarantine_count=quarantine_count,
        updates_status=updates,
        sb_status=sb_status,
        app_serious_count=app_serious_count,
        firewall_trial=bool(fw.get("trial")),
    )

    return {
        "posture": posture,
        "overview": {
            "advisor": advisor,
            "alerts": alerts,
            "updates": updates,
            "mfa_required_roles": list(mfa_roles or []),
            "history": list(history or []),
            "schedule": dict(schedule or _default_schedule()),
        },
        "ransomware": {
            "guard": rg_status,
            "events": ransomware_events,
        },
        "malware": {
            "scanner": mw_status,
        },
        "network": {
            "firewall": fw,
            "ip_blocks": list(blocks or []),
            "ip_block_policy": dict(ip_policy or _default_ip_block_policy()),
            "ip_allowlist": list(ip_allowlist or []),
            "caller_ip": caller_ip,
            "listening_ports": ports,
            "exposure_map": exp_map,
            "failed_signins": failed_signins,
            "active_sessions": active_sessions,
        },
        "hardware": {
            "host": hw,
            "secure_boot_status": sb_status,
            "app_scan": ascan,
            "exposed_ai_runtimes": list(exposed_ai or []),
        },
    }


def _strip_sensitive_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        blocked_keys = {"session_id_hash", "raw_token", "password_hash", "totp_secret", "token_hash"}
        return {k: _strip_sensitive_fields(v) for k, v in obj.items() if k not in blocked_keys}
    if isinstance(obj, list):
        return [_strip_sensitive_fields(v) for v in obj]
    return obj


def _build_share_safe_report(summary: dict[str, Any], generated_at: float) -> dict[str, Any]:
    homes = _safe("report.homes_root", "", user_spaces.homes_root)
    ov = dict(summary.get("overview") or {})
    rg = dict(summary.get("ransomware") or {})
    mw = dict(summary.get("malware") or {})
    net = dict(summary.get("network") or {})
    hw = dict(summary.get("hardware") or {})

    def _mask_events(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        masked = activity_timeline.mask_security_details(rows, homes)
        return [
            {**r, "label": activity_timeline.mask_text(str(r.get("label") or ""), homes)} if isinstance(r, dict) else r
            for r in masked
        ]

    masked_alerts = _mask_events(list(ov.get("alerts") or []))
    masked_rg_events = _mask_events(list(rg.get("events") or []))
    masked_failed = _mask_events(list(net.get("failed_signins") or []))

    scanner = dict(mw.get("scanner") or {})
    quarantine_safe = [
        {
            "id": str(q.get("id") or ""),
            "name": str(q.get("name") or ""),
            "threat": str(q.get("threat") or ""),
            "at": q.get("at"),
        }
        for q in (scanner.get("quarantine") or [])
        if isinstance(q, dict)
    ]
    scanner["quarantine"] = quarantine_safe

    sessions_safe = [
        {
            "id": str(s.get("id") or "")[:12],
            "username": str(s.get("username") or ""),
            "role_id": str(s.get("role_id") or ""),
            "device": str(s.get("device") or ""),
            "ip_address": str(s.get("ip_address") or ""),
            "last_active_at": s.get("last_active_at"),
            "is_current": bool(s.get("is_current")),
        }
        for s in (net.get("active_sessions") or [])
        if isinstance(s, dict)
    ]

    advisor = dict(ov.get("advisor") or {})
    report = {
        "schema": "kiboto.security_report.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(generated_at)),
        "generated_ts": generated_at,
        "baseline": str(advisor.get("baseline") or "home"),
        "posture": dict(summary.get("posture") or {}),
        "advisor": advisor,
        "history": list(ov.get("history") or []),
        "schedule": dict(ov.get("schedule") or {}),
        "updates": dict(ov.get("updates") or {}),
        "mfa_required_roles": list(ov.get("mfa_required_roles") or []),
        "alerts": masked_alerts,
        "ransomware": {"guard": dict(rg.get("guard") or {}), "events": masked_rg_events},
        "malware": {"scanner": scanner},
        "network": {
            "firewall": {k: v for k, v in dict(net.get("firewall") or {}).items() if k != "rules"},
            "ip_block_policy": dict(net.get("ip_block_policy") or {}),
            "ip_allowlist": list(net.get("ip_allowlist") or []),
            "ip_blocks": list(net.get("ip_blocks") or []),
            "listening_ports": dict(net.get("listening_ports") or {}),
            "failed_signins": masked_failed,
            "active_sessions": sessions_safe,
        },
        "hardware": hw,
    }
    return _strip_sensitive_fields(report)


def _render_markdown_report(report: dict[str, Any]) -> str:
    posture = report.get("posture") or {}
    advisor = report.get("advisor") or {}
    checks = list(advisor.get("checks") or [])
    failed = [c for c in checks if not c.get("passed") and not c.get("suppressed")]
    suppressed = [c for c in checks if c.get("suppressed")]
    passed = [c for c in checks if c.get("passed")]
    rg = (report.get("ransomware") or {}).get("guard") or {}
    mw = (report.get("malware") or {}).get("scanner") or {}
    net = report.get("network") or {}
    fw = net.get("firewall") or {}
    hw = (report.get("hardware") or {}).get("host") or {}

    lines = [
        "# Kiboto Security Audit Report",
        "",
        f"- **Generated (UTC):** {report.get('generated_at', '')}",
        f"- **Baseline profile:** {report.get('baseline', 'home')}",
        f"- **Posture score:** {posture.get('score', 0)} ({posture.get('grade', '')}) — {posture.get('status', '')}",
        f"- **Attention items:** {posture.get('attention_count', 0)}",
        "",
        "## Security Advisor Findings",
        "",
    ]
    if failed:
        for c in failed:
            lines.append(
                f"- **[{str(c.get('severity', 'warn')).upper()}] {c.get('name', c.get('id', ''))}**: {c.get('details', '')}"
            )
            if c.get("remediation"):
                lines.append(f"  - Remediation: {c['remediation']}")
    else:
        lines.append("- No active findings.")

    if suppressed:
        lines.extend(["", "## Snoozed / Accepted Risk Checks", ""])
        for c in suppressed:
            sup = c.get("suppression") or {}
            reason = sup.get("reason") or "No reason given"
            lines.append(f"- **{c.get('name', c.get('id', ''))}**: {reason}")

    lines.extend(
        [
            "",
            f"## Passed Checks ({len(passed)})",
            "",
            *(f"- {c.get('name', c.get('id', ''))}" for c in passed),
            "",
            "## Protections Summary",
            "",
            f"- **Ransomware Guard:** {'Frozen' if rg.get('frozen') else ('Enabled' if rg.get('enabled') else 'Off')} (canaries: {rg.get('canary_count', 0)})",
            f"- **ClamAV Scanner:** {'Enabled' if mw.get('enabled') else 'Off'} (quarantined: {len(mw.get('quarantine') or [])})",
            f"- **Host Firewall:** {'Enabled' if fw.get('enabled') else 'Off'}",
            f"- **Blocked IPs:** {len(net.get('ip_blocks') or [])} | **Allowlist entries:** {len(net.get('ip_allowlist') or [])}",
            f"- **Active sessions:** {len(net.get('active_sessions') or [])}",
            f"- **TPM 2.0:** {'Present' if hw.get('tpm_present') else 'Not detected'} | **Secure Boot:** {(report.get('hardware') or {}).get('secure_boot_status', 'off')}",
            "",
        ]
    )
    return "\n".join(lines)


@router.get("/badge", dependencies=_ADMIN_ONLY)
async def get_security_hub_badge(request: Request) -> dict[str, Any]:
    """Lightweight posture summary for the admin topbar Security alert badge."""
    return await asyncio.to_thread(_collect_badge, request)


@router.get("/exposure-map", dependencies=_ADMIN_ONLY)
async def get_security_hub_exposure_map() -> dict[str, Any]:
    """Returns the 3-zone 'Who Can Reach What?' exposure map (Internet / Tailnet / Home LAN) without waking disks."""
    return await asyncio.to_thread(exposure_map.collect)


@router.get("/summary", dependencies=_ADMIN_ONLY)
async def get_security_hub_summary(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Full 5-tab Security Hub summary (Overview, Ransomware, Malware, Network, Hardware)."""
    return await asyncio.to_thread(_collect_summary, request, principal)


@router.put("/policy", dependencies=_ADMIN_ONLY)
async def put_security_hub_policy(
    req: PolicyUpdateIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Switch the Security Advisor baseline profile ('home' vs 'strict')."""
    try:
        policy = await asyncio.to_thread(security_policy.set_baseline, req.baseline)
    except security_policy.SecurityPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_POLICY_ERROR_DETAILS.get(e.code, "Unsupported security baseline.")
        ) from None
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.policy.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"baseline": policy["baseline"]},
    )
    invalidate_badge_cache()
    return {"status": "ok", "baseline": policy["baseline"], "policy": policy}


@router.post("/checks/{check_id}/snooze", dependencies=_ADMIN_ONLY)
async def post_snooze_check(
    check_id: str,
    req: SnoozeCheckIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Snooze or accept risk for a non-critical advisor check (never allows default_password)."""
    try:
        entry = await asyncio.to_thread(
            security_policy.snooze_check,
            check_id,
            reason=req.reason,
            days=req.days,
            by=principal.username,
        )
    except security_policy.SecurityPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_POLICY_ERROR_DETAILS.get(e.code, "Cannot snooze this check.")
        ) from None
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.check.snoozed",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"check_id": check_id, "days": req.days, "reason": entry["reason"]},
    )
    invalidate_badge_cache()
    return {"status": "ok", "check_id": check_id, "suppression": entry}


@router.delete("/checks/{check_id}/snooze", dependencies=_ADMIN_ONLY)
async def delete_snooze_check(
    check_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Resume a previously snoozed / risk-accepted check."""
    try:
        clean_id = security_policy.validate_check_id(check_id)
        removed = await asyncio.to_thread(security_policy.unsnooze_check, clean_id)
    except security_policy.SecurityPolicyError as e:
        raise HTTPException(status_code=400, detail=_POLICY_ERROR_DETAILS.get(e.code, "Invalid check id.")) from None
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.check.unsnoozed",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"check_id": clean_id, "removed": removed},
    )
    invalidate_badge_cache()
    return {"status": "ok", "check_id": clean_id, "removed": removed}


@router.post("/scan", dependencies=_ADMIN_ONLY)
async def post_security_hub_scan(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Run an on-demand posture check and append a snapshot to posture history."""
    summary = await asyncio.to_thread(_collect_summary, request, principal)
    posture = summary["posture"]
    advisor = summary["overview"]["advisor"]
    snap = await asyncio.to_thread(
        security_posture_history.record_snapshot,
        score=int(posture.get("score", 100)),
        grade=str(posture.get("grade", "A")),
        status=str(posture.get("status", "ok")),
        attention_count=int(posture.get("attention_count", 0)),
        issues_count=int(posture.get("issues_count", 0)),
        baseline=str(advisor.get("baseline") or "home"),
        trigger="manual",
        force=True,
    )
    summary["overview"]["history"] = await asyncio.to_thread(security_posture_history.load_history, 30)
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.posture.scanned",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"score": snap["score"], "grade": snap["grade"], "baseline": snap["baseline"]},
    )
    return {"status": "ok", "snapshot": snap, "posture": posture, "overview": summary["overview"]}


@router.put("/schedule", dependencies=_ADMIN_ONLY)
async def put_security_hub_schedule(
    req: ScheduleUpdateIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Configure periodic background posture checks and score-drop notifications."""
    try:
        sched = await asyncio.to_thread(
            security_policy.update_schedule,
            enabled=req.enabled,
            interval_hours=req.interval_hours,
            notify_on_drop=req.notify_on_drop,
        )
    except security_policy.SecurityPolicyError as e:
        raise HTTPException(
            status_code=400, detail=_POLICY_ERROR_DETAILS.get(e.code, "Invalid schedule settings.")
        ) from None
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.schedule.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={
            "enabled": sched["enabled"],
            "interval_hours": sched["interval_hours"],
            "notify_on_drop": sched["notify_on_drop"],
        },
    )
    invalidate_badge_cache()
    return {"status": "ok", "schedule": sched}


@router.delete("/sessions/{session_id}", dependencies=_ADMIN_ONLY)
async def delete_security_hub_session(
    session_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Sign out another active session by its masked 12-char id prefix."""
    sid = str(session_id or "").strip().lower()
    if not _SESSION_ID_RE.fullmatch(sid):
        raise HTTPException(status_code=400, detail="Invalid session id.")
    cur_prefix = _current_session_prefix(request)
    if cur_prefix and sid == cur_prefix:
        raise HTTPException(status_code=400, detail="Cannot sign out your current session here.")

    target = await asyncio.to_thread(users_db.find_session_by_prefix, sid)
    if target is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    if not _can_revoke_session(principal, target["user_id"], target["role_id"], False):
        raise HTTPException(status_code=403, detail="You do not have permission to sign out this session.")

    await asyncio.to_thread(users_db.revoke_session_by_prefix, sid)
    await asyncio.to_thread(
        users_db.log_security_event,
        "auth.session.revoked",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={
            "target": target["username"],
            "session": sid,
            "device": known_devices.describe(str(target.get("user_agent") or "")),
        },
    )
    invalidate_badge_cache()
    return {"status": "ok", "session_id": sid}


@router.post("/sessions/revoke-others", dependencies=_ADMIN_ONLY)
async def post_revoke_other_sessions(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Sign out all other sessions belonging to the signed-in admin (interactive person session only)."""
    raw_token = extract_token(request)
    if principal.is_api_token or principal.is_system or not raw_token or not principal.user_id:
        raise HTTPException(status_code=403, detail="This action requires an interactive user session.")

    await asyncio.to_thread(users_db.revoke_all_sessions_for_user, principal.user_id, except_token=raw_token)
    await asyncio.to_thread(
        users_db.log_security_event,
        "auth.sessions.revoked_others",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"scope": "self_other_sessions"},
    )
    invalidate_badge_cache()
    return {"status": "ok"}


@router.get("/report", dependencies=_ADMIN_ONLY)
async def get_security_hub_report(
    request: Request,
    format: str = Query(default="json"),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Export a share-safe Security Audit Report in JSON or Markdown format."""
    fmt = str(format or "json").strip().lower()
    if fmt not in ("json", "md"):
        raise HTTPException(status_code=400, detail="Unsupported report format. Use 'json' or 'md'.")

    now = time.time()
    summary = await asyncio.to_thread(_collect_summary, request, principal)
    report = await asyncio.to_thread(_build_share_safe_report, summary, now)
    await asyncio.to_thread(
        users_db.log_security_event,
        "security.report.exported",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details={"format": fmt},
    )
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'attachment; filename="kiboto-security-report-{day}.{fmt}"',
    }
    if fmt == "md":
        return Response(
            content=_render_markdown_report(report),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )
    return Response(
        content=json.dumps(report, indent=2, sort_keys=True),
        media_type="application/json; charset=utf-8",
        headers=headers,
    )
