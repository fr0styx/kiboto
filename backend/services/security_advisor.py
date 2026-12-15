"""
Kiboto - Security Posture Advisor Engine
Evaluates live system security posture across authentication, multi-factor,
transport encryption, network file sharing, and API credentials.
Computes a real-time security score (0-100), letter grade (A-F), and actionable remediation plan.
"""

import sqlite3
import time
from typing import Any, Optional

from fastapi import Request

import backend.config as config
from backend.config import is_using_default_password, logger
from backend.users_db import users_db_session


def _check_default_password(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: the default administrator password (weight 35)."""
    def_pwd_active = is_using_default_password()
    checks.append(
        {
            "id": "default_password",
            "params": {},
            "name": "Default Administrator Password",
            "category": "Authentication",
            "passed": not def_pwd_active,
            "penalty": 35 if def_pwd_active else 0,
            "severity": "critical" if def_pwd_active else "info",
            "details": "Default 'admin' password detected" if def_pwd_active else "Custom administrator password set",
        }
    )
    if def_pwd_active:
        issues.append(
            {
                "id": "sec-issue-default-password",
                "title": "Default Administrator Password Active",
                "severity": "critical",
                "description": "The default password ('admin') is still active for your administrator account. Anyone on your local network can access and control your NAS.",
                "remediation": "Change your administrator password now, under Settings → You → My account or in the Setup Wizard.",
                "action_url": "#action:open-setup-wizard",
            }
        )


def _check_admin_2fa(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: two-factor sign-in for administrators (weight 15)."""
    admin_mfa_active = False
    try:
        with users_db_session() as conn:
            admins = conn.execute(
                "SELECT id, username, mfa_enabled FROM users WHERE role_id IN ('superadmin', 'admin')"
            ).fetchall()
            if admins:
                from backend.services import passkeys

                with_passkey = passkeys.users_with_passkeys()  # a passkey counts too (RES-3)
                admin_mfa_active = any(bool(a["mfa_enabled"]) or a["id"] in with_passkey for a in admins)
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Failed checking admin MFA: {e}")

    checks.append(
        {
            "id": "admin_mfa",
            "params": {},
            "name": "Administrator Two-Factor Authentication (2FA)",
            "category": "Authentication",
            "passed": admin_mfa_active,
            "penalty": 0 if admin_mfa_active else 15,
            "severity": "high" if not admin_mfa_active else "info",
            "details": "Admin two-step sign-in (code or passkey) is on"
            if admin_mfa_active
            else "Admin accounts lack two-factor protection",
        }
    )
    if not admin_mfa_active:
        issues.append(
            {
                "id": "sec-issue-admin-mfa",
                "title": "Two-Factor Authentication Not Configured",
                "severity": "high",
                "description": "Administrator accounts do not have multi-factor authentication (TOTP) enabled. In the event of credential leaks, accounts are vulnerable.",
                "remediation": "Turn on two-step sign-in under Settings → You → My account.",
                "action_url": "#action:open-users-mfa",
            }
        )


# How the last page view connected: the Overview asks without a request, and should say what the
# Security page said (SET-23)
_last_https = {"seen": False}
_OUTSIDE_TTL = 60.0
_outside = {"at": 0.0, "public": False}


def reachable_from_outside(now: float | None = None) -> bool:
    """Something on this NAS is on the internet (share links, an app, Funnel): exposure's "public".
    Read at most once a minute; a reading that fails counts as not reachable."""
    now = time.time() if now is None else now
    if now - _outside["at"] < _OUTSIDE_TTL:
        return _outside["public"]
    try:
        from backend.services import exposure

        public = exposure.summary().get("level") == "public"
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as e:
        logger.debug("[SecurityAdvisor] exposure unreadable: %s", e)
        public = False
    _outside.update(at=now, public=public)
    return public


def _check_https(checks: list[dict[str, Any]], issues: list[dict[str, Any]], request: Request | None) -> None:
    """evaluate_security_posture: encrypted transport through HTTPS or a TLS proxy (weight 15). Plain
    HTTP costs nothing on the home network and counts only when the NAS is reachable from outside
    (Settings decision 4)."""
    is_https = False
    if getattr(config, "ENABLE_PROXY_SSO", False):
        is_https = True
    elif request:
        from backend.auth import request_is_https

        is_https = request_is_https(request)  # forwarded headers only from trusted proxies
        _last_https["seen"] = is_https
    else:
        is_https = _last_https["seen"]
    outside = False if is_https else reachable_from_outside()
    counts = not is_https and outside

    checks.append(
        {
            "id": "https_transport",
            "params": {"outside": outside},
            **({"variant": "home"} if not is_https and not outside else {}),
            "name": "HTTPS Transport Encryption",
            "category": "Network",
            "passed": is_https,
            "penalty": 15 if counts else 0,
            "severity": "info" if is_https else ("medium" if counts else "low"),
            "details": "Encrypted HTTPS / Reverse Proxy connection active"
            if is_https
            else (
                "Unencrypted HTTP session in use while this NAS is reachable from outside"
                if outside
                else "Plain HTTP on the home network: fine at home; use HTTPS before anything reaches this NAS from outside"
            ),
        }
    )
    if counts:
        issues.append(
            {
                "id": "sec-issue-https-transport",
                "title": "Unencrypted HTTP Transport",
                "severity": "medium",
                "description": "Session traffic and login credentials travel over plain HTTP. Passwords could be intercepted over unencrypted local networks or Wi-Fi.",
                "remediation": "Open Kiboto at its https:// address: it serves HTTPS on its own web port with a certificate of its own. "
                "Settings → Away from home → Trust this NAS on your devices removes the browser's warning.",
                "action_url": "https://github.com/fr0styx/kiboto/blob/main/docs/REVERSE_PROXY.md#3b-https-at-home-without-a-proxy",
            }
        )


def _check_guest_shares(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: guest access to SMB shares (weight 20)."""
    has_guest_shares = False
    guest_share_names: list[str] = []
    try:
        from backend.services.samba_engine import get_samba_engine

        engine = get_samba_engine()
        for share in engine.list_shares():
            if getattr(share, "guest_ok", False):
                has_guest_shares = True
                guest_share_names.append(share.name)
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Failed checking SMB guest shares: {e}")

    checks.append(
        {
            "id": "smb_guest_access",
            "params": {"shares": ", ".join(guest_share_names)},
            "name": "SMB Network Share Guest Access",
            "category": "Storage & Shares",
            "passed": not has_guest_shares,
            "penalty": 20 if has_guest_shares else 0,
            "severity": "high" if has_guest_shares else "info",
            "details": f"Guest shares detected: {', '.join(guest_share_names)}"
            if has_guest_shares
            else "All SMB shares require authenticated credentials",
            **({"fix": "smb_guest_access", "fix_label": "Make them private"} if has_guest_shares else {}),
        }
    )
    if has_guest_shares:
        issues.append(
            {
                "id": "sec-issue-smb-guest",
                "title": "Unauthenticated SMB Guest Shares Detected",
                "severity": "high",
                "description": f"The following shares allow unauthenticated guest access: {', '.join(guest_share_names)}. Any device on your LAN can read/write data without a password.",
                "remediation": "Turn guest access off for these folders under Settings → Shared folders → Folders and access.",
                "action_url": "#action:open-storage-shares",
            }
        )


def _check_stale_tokens(checks: list[dict[str, Any]], issues: list[dict[str, Any]], now: float) -> None:
    """evaluate_security_posture: API tokens unused for 90 days (weight 15)."""
    stale_token_count = 0
    stale_threshold = now - (90 * 86400)
    try:
        with users_db_session() as conn:
            tok_rows = conn.execute("SELECT token_id, name, created_at, last_used_at FROM api_tokens").fetchall()
            for r in tok_rows:
                created = float(r["created_at"] or 0)
                last_used = float(r["last_used_at"]) if r["last_used_at"] else None
                # Token created > 90 days ago and never used, or not used in > 90 days
                if created < stale_threshold:
                    if last_used is None or last_used < stale_threshold:
                        stale_token_count += 1
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Failed checking stale API tokens: {e}")

    checks.append(
        {
            "id": "stale_api_tokens",
            "params": {"count": stale_token_count},
            "name": "API Token Hygiene",
            "category": "Credentials",
            "passed": stale_token_count == 0,
            "penalty": 15 if stale_token_count > 0 else 0,
            "severity": "low" if stale_token_count > 0 else "info",
            "details": f"{stale_token_count} stale API token(s) detected (>90 days inactive)"
            if stale_token_count > 0
            else "API access tokens are clean and active",
        }
    )
    if stale_token_count > 0:
        issues.append(
            {
                "id": "sec-issue-stale-tokens",
                "title": f"Stale API Tokens ({stale_token_count} Detected)",
                "severity": "low",
                "description": f"{stale_token_count} API tokens have not been used in over 90 days. Dormant tokens widen the attack surface if compromised.",
                "remediation": "Revoke unused keys under Settings → Security → Keys for apps and scripts.",
                "action_url": "#action:open-api-tokens",
            }
        )


def _check_ai_runtimes(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: AI runtimes reachable from the LAN (AI-18, weight 10)."""
    exposed = exposed_ai_runtimes()
    checks.append(
        {
            "id": "ai_runtime_exposure",
            "params": {"names": ", ".join(exposed)},
            "name": "AI Runtime Network Exposure",
            "category": "AI",
            "passed": not exposed,
            "penalty": 10 if exposed else 0,
            "severity": "medium" if exposed else "info",
            "details": "AI runtimes are not published on the network"
            if not exposed
            else "Published to the network: " + ", ".join(exposed),
        }
    )
    if exposed:
        issues.append(
            {
                "id": "sec-issue-ai-runtime-exposure",
                "title": "AI runtime open to the network without a password",
                "severity": "medium",
                "description": "Ollama / OpenVINO Model Server answer anyone on your network: they can read your prompts' context, "
                "use your hardware, and pull or delete models. " + ", ".join(exposed),
                "remediation": "Remove the published ports and put the AI container on the same Docker network as Kiboto "
                "(Kiboto finds kiboto-ollama / kiboto-ovms by name), or publish to 127.0.0.1 only.",
                "action_url": "https://github.com/fr0styx/kiboto/blob/main/docs/INSTALLATION.md#local-ai-runtimes",
            }
        )


def _check_app_weaknesses(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: apps whose software is on the list of weaknesses under attack and
    whose copy predates the warning (weight 15). Only when the administrator turned the check on."""
    from backend import outside_checks
    from backend.services import weakness_feed

    if not outside_checks.enabled("weakness_feed"):
        return
    found = weakness_feed.findings()
    apps = ", ".join(f"{f['app']} ({f['cve']})" for f in found)
    checks.append(
        {
            "id": "app_weaknesses",
            "params": {"apps": apps, "count": len(found)},
            "name": "Apps with a weakness under attack",
            "category": "Apps",
            "passed": not found,
            "penalty": 15 if found else 0,
            "severity": "high" if found else "info",
            "details": "No installed app is on the list of weaknesses under attack"
            if not found
            else "May be affected, update them: " + apps,
        }
    )
    if found:
        issues.append(
            {
                "id": "sec-issue-app-weaknesses",
                "title": "An app has a weakness that is being attacked",
                "severity": "high",
                "description": "These apps run software on the public list of weaknesses that attackers use, and "
                "their copy was built before the warning: " + apps,
                "remediation": "Update these apps (Apps -> Updates). If no update is offered yet, stop the app "
                "or keep it away from the internet until one is.",
            }
        )


def _check_app_scan(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: apps whose image has a Critical or High weakness with a fixed
    version (weight 5: Kiboto can't tell whether the app uses the weak part). Only while the app
    image scan is on (ADR 0009)."""
    from backend.services import app_scan

    if not app_scan.config()["on"]:
        return
    found = app_scan.serious_apps()
    apps = ", ".join(found)
    has = "app has" if len(found) == 1 else "apps have"
    checks.append(
        {
            "id": "app_scan",
            "params": {"apps": apps, "count": len(found)},
            "name": "Known weaknesses in app images",
            "category": "Apps",
            "passed": not found,
            "penalty": 5 if found else 0,
            "severity": "medium" if found else "info",
            "details": "No app has a serious weakness with a fix"
            if not found
            else f"{len(found)} {has} serious weaknesses with a fix: {apps}",
        }
    )
    if found:
        issues.append(
            {
                "id": "sec-issue-app-scan",
                "title": "Apps have serious weaknesses with a fix",
                "severity": "medium",
                "description": "The images of these apps contain software with a Critical or High weakness for "
                "which a fixed version exists: " + apps,
                "remediation": "Update these apps (Apps -> Updates): a newer image is the fix. Kiboto can't tell "
                "whether an app uses the weak part.",
            }
        )


def _check_safe_defaults(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: settings looser than the B11 defaults, each with a one-click fix."""
    from backend.services.safe_defaults_advisor import findings

    for f in findings():
        checks.append(
            {
                "id": f["id"],
                "name": f["name"],
                "category": f.get("category", "Safe defaults"),
                "passed": False,
                "penalty": f["penalty"],
                "severity": f["severity"],
                "details": f["details"],
                **({"params": f["params"]} if "params" in f else {}),
                **({"fix": f["fix"], "fix_label": f["fix_label"]} if f.get("fix") else {}),
            }
        )
        issues.append(
            {
                "id": f"sec-issue-{f['id']}",
                "title": f["name"],
                "severity": f["severity"],
                "description": f["details"],
                "remediation": f["remediation"],
                **({"fix": f["fix"]} if f.get("fix") else {}),
            }
        )


def _check_admin_accounts(checks: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: the default 'admin' account and a second administrator. These
    two rows were drawn by a second script from a second address (SET-14); they cost no points
    until the score itself is decided (Settings decision 4)."""
    from backend.users_db import list_users

    try:
        users = list_users()
    except (sqlite3.Error, OSError) as e:
        logger.debug("[SecurityAdvisor] Failed reading accounts: %s", e)
        return
    admin = next((u for u in users if u["username"].lower() == "admin"), None)
    admin_off = bool(admin and admin.get("status") != "active")
    owners = [u for u in users if u.get("role_id") == "superadmin" and u.get("status") == "active"]
    checks.append(
        {
            "id": "sec_default_admin",
            "name": "Default 'admin' account",
            "category": "Authentication",
            "passed": admin is None or admin_off,
            "penalty": 0,
            "severity": "info" if admin is None or admin_off else "low",
            "details": "The default 'admin' account is off"
            if admin is None or admin_off
            else "The default 'admin' account is still on: turn it off once another administrator exists",
            "params": {},
        }
    )
    checks.append(
        {
            "id": "sec_superadmin_redundancy",
            "name": "A second administrator",
            "category": "Authentication",
            "passed": len(owners) >= 2,
            "penalty": 0,
            "severity": "info",
            "details": f"{len(owners)} administrator account(s) can manage this NAS",
            "params": {"count": len(owners)},
        }
    )


def evaluate_security_posture(request: Request | None = None) -> dict[str, Any]:
    """
    Evaluates the current security posture of the Kiboto instance.
    Returns:
        score: int (0-100)
        grade: str ('A', 'B', 'C', 'D', 'F')
        status: str ('secure', 'good', 'warning', 'critical')
        checks: list[dict] with pass/fail status and weights
        issues: list[dict] of actionable security findings
        evaluated_at: float (unix timestamp)
    """
    now = time.time()
    checks: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    _check_default_password(checks, issues)
    _check_admin_2fa(checks, issues)
    _check_https(checks, issues, request)
    _check_guest_shares(checks, issues)
    _check_stale_tokens(checks, issues, now)
    _check_ai_runtimes(checks, issues)
    _check_app_weaknesses(checks, issues)
    _check_app_scan(checks, issues)
    _check_safe_defaults(checks, issues)
    _check_admin_accounts(checks)

    # Total Score Calculation
    total_penalty = sum(c["penalty"] for c in checks)
    score = max(0, min(100, 100 - total_penalty))

    if score >= 90:
        grade = "A"
        status = "secure"
    elif score >= 75:
        grade = "B"
        status = "good"
    elif score >= 60:
        grade = "C"
        status = "warning"
    elif score >= 40:
        grade = "D"
        status = "warning"
    else:
        grade = "F"
        status = "critical"

    return {
        "score": score,
        "grade": grade,
        "status": status,
        "checks": checks,
        "issues": issues,
        "evaluated_at": now,
    }


_AI_IMAGE_HINTS = (
    "ollama",
    "openvino/model_server",
    "ovms",
    "vllm",
    "localai",
    "llama.cpp",
    "llama-cpp",
    "text-generation",
)


def exposed_ai_runtimes() -> list[str]:
    """Containers that look like AI runtimes and publish a port on all interfaces."""
    try:
        from backend.services.container_mutator import _docker_request

        st, containers = _docker_request("GET", "/containers/json")
    except Exception:
        return []
    if st != 200 or not isinstance(containers, list):
        return []
    out: list[str] = []
    for c in containers:
        name = ((c.get("Names") or ["?"])[0] or "?").lstrip("/")
        image = str(c.get("Image") or "").lower()
        if not any(h in image or h in name.lower() for h in _AI_IMAGE_HINTS):
            continue
        for port in c.get("Ports") or []:
            if port.get("PublicPort") and port.get("IP") in ("0.0.0.0", "::", "", None):
                out.append(f"{name}:{port['PublicPort']}")
                break
    return out
