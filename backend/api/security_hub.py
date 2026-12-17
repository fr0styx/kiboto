"""Standalone Security Hub app aggregation endpoints (Wave 2).

Aggregates read-only posture, advisor checks, alerts, OS security updates,
ransomware guard state, ClamAV malware scanner/quarantine, firewall rules,
blocked IPs, listening ports, failed sign-ins, hardware security (TPM 2.0,
Secure Boot, CPU crypto), and container vulnerability scan status without
waking sleeping disks or importing sibling API modules.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request

from backend import state as app_state
from backend import users_db
from backend.auth import require_scope
from backend.ignored_errors import ignored
from backend.services import (
    app_scan,
    firewall,
    host_security_hw,
    ip_block,
    listening_ports,
    malware_scan,
    mfa_policy,
    ransomware_guard,
    secure_boot,
    security_advisor,
    security_alerts,
    security_updates,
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


def _compute_posture(
    advisor: dict[str, Any],
    rg_status: dict[str, Any],
    quarantine_count: int,
    updates_status: dict[str, Any],
    sb_status: str,
    app_serious_count: int,
) -> dict[str, Any]:
    score = int(advisor.get("score", 100))
    grade = str(advisor.get("grade", "A"))
    issues = list(advisor.get("issues") or [])
    issue_ids = {str(i.get("id") or "") for i in issues}
    ransomware_frozen = bool(rg_status.get("frozen"))
    update_failed = bool(updates_status.get("failed"))
    sb_waiting = sb_status == "waiting"
    extra_app_issue = 1 if (app_serious_count > 0 and not (_APP_SCAN_ISSUE_IDS & issue_ids)) else 0

    attention_count = (
        len(issues)
        + (1 if ransomware_frozen else 0)
        + max(0, int(quarantine_count))
        + (1 if update_failed else 0)
        + (1 if sb_waiting else 0)
        + extra_app_issue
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


def _normalize_event(row: dict[str, Any]) -> dict[str, Any]:
    ev = str(row.get("event_type") or "")
    spec = security_alerts.ALERT_EVENTS.get(ev)
    label = str(spec[0]) if spec else ev
    level = (
        str(spec[1]) if spec else ("warning" if row.get("status") in ("failure", "blocked", "warning") else "normal")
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
        "details": dict(row.get("details") or {}),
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
        ransomware_events.extend(guard_state_events)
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


def _collect_badge(request: Request | None) -> dict[str, Any]:
    advisor = _safe("badge.advisor", _default_advisor(), security_advisor.evaluate_security_posture, request)
    rg_status = _safe("badge.ransomware", _default_ransomware(), lambda: ransomware_guard.get_guard().status())
    quarantine = _safe("badge.quarantine", [], malware_scan.quarantined)
    updates_status = _safe("badge.updates", _default_updates(), security_updates.status)
    sb_status = str(_safe("badge.secure_boot", "off", secure_boot.status) or "off")
    serious = _safe("badge.app_scan", [], app_scan.serious_apps)
    return _compute_posture(
        advisor=advisor,
        rg_status=rg_status,
        quarantine_count=len(quarantine),
        updates_status=updates_status,
        sb_status=sb_status,
        app_serious_count=len(serious),
    )


def _collect_summary(request: Request | None) -> dict[str, Any]:
    advisor = _safe("summary.advisor", _default_advisor(), security_advisor.evaluate_security_posture, request)
    rg_status = _safe("summary.ransomware", _default_ransomware(), lambda: ransomware_guard.get_guard().status())
    mw_status = _safe("summary.malware", _default_malware(), malware_scan.status)
    fw = _collect_firewall()
    blocks = _safe("summary.ip_blocks", [], ip_block.list_blocks)
    ports_raw = _safe("summary.ports", _default_ports(), listening_ports.list_ports)
    ports = {
        "supported": bool(ports_raw.get("supported")),
        "total_count": int(ports_raw.get("total_count", 0)),
        "exposed_count": int(ports_raw.get("exposed_count", 0)),
        "ports": list(ports_raw.get("ports") or [])[:_MAX_PORTS],
    }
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
    )

    return {
        "posture": posture,
        "overview": {
            "advisor": advisor,
            "alerts": alerts,
            "updates": updates,
            "mfa_required_roles": list(mfa_roles or []),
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
            "listening_ports": ports,
            "failed_signins": failed_signins,
        },
        "hardware": {
            "host": hw,
            "secure_boot_status": sb_status,
            "app_scan": ascan,
            "exposed_ai_runtimes": list(exposed_ai or []),
        },
    }


@router.get("/badge", dependencies=_ADMIN_ONLY)
async def get_security_hub_badge(request: Request) -> dict[str, Any]:
    """Lightweight posture summary for the admin topbar Security alert badge."""
    return await asyncio.to_thread(_collect_badge, request)


@router.get("/summary", dependencies=_ADMIN_ONLY)
async def get_security_hub_summary(request: Request) -> dict[str, Any]:
    """Full 5-tab Security Hub summary (Overview, Ransomware, Malware, Network, Hardware)."""
    return await asyncio.to_thread(_collect_summary, request)
