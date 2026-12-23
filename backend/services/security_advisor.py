"""
Kiboto - Security Posture Advisor Engine
Evaluates live system security posture across authentication, multi-factor,
transport encryption, network file sharing, and API credentials.
Computes a real-time security score (0-100), letter grade (A-F), and actionable remediation plan.
"""

import sqlite3
import time
from typing import Any

from fastapi import Request

import backend.config as config
from backend.config import is_using_default_password, logger
from backend.services import security_policy
from backend.users_db import users_db_session


def _check_default_password(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: the default administrator password (weight 35)."""
    def_pwd_active = is_using_default_password()
    remediation = "Change your administrator password now, under Settings → You → My account or in the Setup Wizard."
    action_url = "#action:open-setup-wizard"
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
            **({"remediation": remediation, "action_url": action_url} if def_pwd_active else {}),
        }
    )
    if def_pwd_active:
        issues.append(
            {
                "id": "sec-issue-default-password",
                "check_id": "default_password",
                "title": "Default Administrator Password Active",
                "severity": "critical",
                "description": "The default password ('admin') is still active for your administrator account. Anyone on your local network can access and control your NAS.",
                "remediation": remediation,
                "action_url": action_url,
            }
        )


def _check_admin_2fa(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: two-factor sign-in for administrators (weight 15)."""
    admin_mfa_active = False
    try:
        with users_db_session(readonly=True) as conn:
            admins = conn.execute(
                "SELECT id, username, mfa_enabled FROM users WHERE role_id IN ('superadmin', 'admin')"
            ).fetchall()
            if admins:
                from backend.services import passkeys

                with_passkey = passkeys.users_with_passkeys()  # a passkey counts too (RES-3)
                admin_mfa_active = any(bool(a["mfa_enabled"]) or a["id"] in with_passkey for a in admins)
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Failed checking admin MFA: {e}")

    remediation = "Turn on two-step sign-in under Settings → You → My account."
    action_url = "#action:open-users-mfa"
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
            **({"remediation": remediation, "action_url": action_url} if not admin_mfa_active else {}),
        }
    )
    if not admin_mfa_active:
        issues.append(
            {
                "id": "sec-issue-admin-mfa",
                "check_id": "admin_mfa",
                "title": "Two-Factor Authentication Not Configured",
                "severity": "high",
                "description": "Administrator accounts do not have multi-factor authentication (TOTP) enabled. In the event of credential leaks, accounts are vulnerable.",
                "remediation": remediation,
                "action_url": action_url,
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


def is_https_request(request: Request | None) -> bool:
    """Whether `request` (or the last seen request when `request` is None) uses HTTPS/TLS proxy."""
    if getattr(config, "ENABLE_PROXY_SSO", False):
        return True
    if request is not None:
        from backend.auth import request_is_https

        seen = request_is_https(request)  # forwarded headers only from trusted proxies
        _last_https["seen"] = seen
        return seen
    return bool(_last_https["seen"])


def _check_https(
    checks: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    request: Request | None,
    *,
    strict: bool = False,
) -> None:
    """evaluate_security_posture: encrypted transport through HTTPS or a TLS proxy (weight 15). Plain
    HTTP costs nothing on the home network in 'home' baseline and counts when reachable from outside
    or under the 'strict' baseline."""
    is_https = is_https_request(request)
    outside = False if is_https else reachable_from_outside()
    counts = not is_https and (outside or strict)
    remediation = (
        "Open Kiboto at its https:// address: it serves HTTPS on its own web port with a certificate of its own. "
        "Settings → Away from home → Trust this NAS on your devices removes the browser's warning."
    )
    action_url = "https://github.com/fr0styx/kiboto/blob/main/docs/REVERSE_PROXY.md#3b-https-at-home-without-a-proxy"

    checks.append(
        {
            "id": "https_transport",
            "params": {"outside": outside},
            **({"variant": "home"} if not is_https and not counts else {}),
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
                else (
                    "Unencrypted HTTP session in use (required under Work / Strict baseline)"
                    if strict
                    else "Plain HTTP on the home network: fine at home; use HTTPS before anything reaches this NAS from outside"
                )
            ),
            **({"remediation": remediation, "action_url": action_url} if not is_https else {}),
        }
    )
    if counts:
        issues.append(
            {
                "id": "sec-issue-https-transport",
                "check_id": "https_transport",
                "title": "Unencrypted HTTP Transport",
                "severity": "medium",
                "description": "Session traffic and login credentials travel over plain HTTP. Passwords could be intercepted over unencrypted local networks or Wi-Fi.",
                "remediation": remediation,
                "action_url": action_url,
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

    remediation = "Turn guest access off for these folders under Settings → Shared folders → Folders and access."
    action_url = "#action:open-storage-shares"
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
            **(
                {
                    "fix": "smb_guest_access",
                    "fix_label": "Make them private",
                    "remediation": remediation,
                    "action_url": action_url,
                }
                if has_guest_shares
                else {}
            ),
        }
    )
    if has_guest_shares:
        issues.append(
            {
                "id": "sec-issue-smb-guest",
                "check_id": "smb_guest_access",
                "title": "Unauthenticated SMB Guest Shares Detected",
                "severity": "high",
                "description": f"The following shares allow unauthenticated guest access: {', '.join(guest_share_names)}. Any device on your LAN can read/write data without a password.",
                "remediation": remediation,
                "action_url": action_url,
            }
        )


def _check_stale_tokens(
    checks: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    now: float,
    *,
    strict: bool = False,
) -> None:
    """evaluate_security_posture: API tokens unused for 90 days (30 days in strict mode, weight 15)."""
    stale_days = 30 if strict else 90
    stale_token_count = 0
    stale_threshold = now - (stale_days * 86400)
    try:
        with users_db_session(readonly=True) as conn:
            tok_rows = conn.execute("SELECT token_id, name, created_at, last_used_at FROM api_tokens").fetchall()
            for r in tok_rows:
                created = float(r["created_at"] or 0)
                last_used = float(r["last_used_at"]) if r["last_used_at"] else None
                if created < stale_threshold:
                    if last_used is None or last_used < stale_threshold:
                        stale_token_count += 1
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Failed checking stale API tokens: {e}")

    remediation = "Revoke unused keys under Settings → Security → Keys for apps and scripts."
    action_url = "#action:open-api-tokens"
    checks.append(
        {
            "id": "stale_api_tokens",
            "params": {"count": stale_token_count, "days": stale_days},
            "name": "API Token Hygiene",
            "category": "Credentials",
            "passed": stale_token_count == 0,
            "penalty": 15 if stale_token_count > 0 else 0,
            "severity": "low" if stale_token_count > 0 else "info",
            "details": f"{stale_token_count} stale API token(s) detected (>{stale_days} days inactive)"
            if stale_token_count > 0
            else "API access tokens are clean and active",
            **({"remediation": remediation, "action_url": action_url} if stale_token_count > 0 else {}),
        }
    )
    if stale_token_count > 0:
        issues.append(
            {
                "id": "sec-issue-stale-tokens",
                "check_id": "stale_api_tokens",
                "title": f"Stale API Tokens ({stale_token_count} Detected)",
                "severity": "low",
                "description": f"{stale_token_count} API tokens have not been used in over {stale_days} days. Dormant tokens widen the attack surface if compromised.",
                "remediation": remediation,
                "action_url": action_url,
            }
        )


def _check_ai_runtimes(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """evaluate_security_posture: AI runtimes reachable from the LAN (AI-18, weight 10)."""
    exposed = exposed_ai_runtimes()
    remediation = (
        "Remove the published ports and put the AI container on the same Docker network as Kiboto "
        "(Kiboto finds kiboto-ollama / kiboto-ovms by name), or publish to 127.0.0.1 only."
    )
    action_url = "https://github.com/fr0styx/kiboto/blob/main/docs/INSTALLATION.md#local-ai-runtimes"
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
            **({"remediation": remediation, "action_url": action_url} if exposed else {}),
        }
    )
    if exposed:
        issues.append(
            {
                "id": "sec-issue-ai-runtime-exposure",
                "check_id": "ai_runtime_exposure",
                "title": "AI runtime open to the network without a password",
                "severity": "medium",
                "description": "Ollama / OpenVINO Model Server answer anyone on your network: they can read your prompts' context, "
                "use your hardware, and pull or delete models. " + ", ".join(exposed),
                "remediation": remediation,
                "action_url": action_url,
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
    remediation = (
        "Update these apps (Apps -> Updates). If no update is offered yet, stop the app "
        "or keep it away from the internet until one is."
    )
    action_url = "#action:open-apps-updates"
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
            **({"remediation": remediation, "action_url": action_url} if found else {}),
        }
    )
    if found:
        issues.append(
            {
                "id": "sec-issue-app-weaknesses",
                "check_id": "app_weaknesses",
                "title": "An app has a weakness that is being attacked",
                "severity": "high",
                "description": "These apps run software on the public list of weaknesses that attackers use, and "
                "their copy was built before the warning: " + apps,
                "remediation": remediation,
                "action_url": action_url,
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
    remediation = (
        "Update these apps (Apps -> Updates): a newer image is the fix. Kiboto can't tell "
        "whether an app uses the weak part."
    )
    action_url = "#action:open-apps-updates"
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
            **({"remediation": remediation, "action_url": action_url} if found else {}),
        }
    )
    if found:
        issues.append(
            {
                "id": "sec-issue-app-scan",
                "check_id": "app_scan",
                "title": "Apps have serious weaknesses with a fix",
                "severity": "medium",
                "description": "The images of these apps contain software with a Critical or High weakness for "
                "which a fixed version exists: " + apps,
                "remediation": remediation,
                "action_url": action_url,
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
                "remediation": f["remediation"],
                **({"action_url": f["action_url"]} if f.get("action_url") else {}),
                **({"params": f["params"]} if "params" in f else {}),
                **({"fix": f["fix"], "fix_label": f["fix_label"]} if f.get("fix") else {}),
            }
        )
        issues.append(
            {
                "id": f"sec-issue-{f['id']}",
                "check_id": f["id"],
                "title": f["name"],
                "severity": f["severity"],
                "description": f["details"],
                "remediation": f["remediation"],
                **({"action_url": f["action_url"]} if f.get("action_url") else {}),
                **({"fix": f["fix"]} if f.get("fix") else {}),
            }
        )


def _check_admin_accounts(
    checks: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    *,
    strict: bool = False,
) -> None:
    """evaluate_security_posture: the default 'admin' account and a second administrator.
    Zero penalty in 'home' baseline; tightened to -10 / -5 in 'strict' baseline."""
    from backend.users_db import list_users

    try:
        users = list_users()
    except (sqlite3.Error, OSError) as e:
        logger.debug("[SecurityAdvisor] Failed reading accounts: %s", e)
        return
    admin = next((u for u in users if u["username"].lower() == "admin"), None)
    admin_off = bool(admin and admin.get("status") != "active")
    default_admin_ok = admin is None or admin_off
    owners = [u for u in users if u.get("role_id") == "superadmin" and u.get("status") == "active"]
    redundancy_ok = len(owners) >= 2

    def_admin_remediation = (
        "Create a personal administrator account, then disable the default 'admin' account under Settings → Security."
    )
    redundancy_remediation = "Add a second administrator account under Settings → People so you cannot lose access."

    checks.append(
        {
            "id": "sec_default_admin",
            "name": "Default 'admin' account",
            "category": "Authentication",
            "passed": default_admin_ok,
            "penalty": 0 if default_admin_ok else (10 if strict else 0),
            "severity": "info" if default_admin_ok else ("medium" if strict else "low"),
            "details": "The default 'admin' account is off"
            if default_admin_ok
            else "The default 'admin' account is still on: turn it off once another administrator exists",
            "params": {},
            **(
                {"remediation": def_admin_remediation, "action_url": "#action:open-setup-wizard"}
                if not default_admin_ok
                else {}
            ),
        }
    )
    if not default_admin_ok and strict:
        issues.append(
            {
                "id": "sec-issue-default-admin",
                "check_id": "sec_default_admin",
                "title": "Default 'admin' account is still active",
                "severity": "medium",
                "description": "The default 'admin' username is still active. Disable it after creating a named administrator.",
                "remediation": def_admin_remediation,
                "action_url": "#action:open-setup-wizard",
            }
        )

    checks.append(
        {
            "id": "sec_superadmin_redundancy",
            "name": "A second administrator",
            "category": "Authentication",
            "passed": redundancy_ok,
            "penalty": 0 if redundancy_ok else (5 if strict else 0),
            "severity": "info" if redundancy_ok else ("low" if strict else "info"),
            "details": f"{len(owners)} administrator account(s) can manage this NAS",
            "params": {"count": len(owners)},
            **(
                {"remediation": redundancy_remediation, "action_url": "#action:open-people"}
                if not redundancy_ok
                else {}
            ),
        }
    )
    if not redundancy_ok and strict:
        issues.append(
            {
                "id": "sec-issue-superadmin-redundancy",
                "check_id": "sec_superadmin_redundancy",
                "title": "Only one administrator account exists",
                "severity": "low",
                "description": "Adding a second administrator prevents accidental lockout under the Work / Strict baseline.",
                "remediation": redundancy_remediation,
                "action_url": "#action:open-people",
            }
        )


def _check_strict_protections(checks: list[dict[str, Any]], issues: list[dict[str, Any]]) -> None:
    """Additional checks enforced under the 'strict' baseline (zero disk wake)."""
    from backend.services import mfa_policy, ransomware_guard

    rg_enabled = False
    try:
        rg_enabled = bool(ransomware_guard.get_guard().status().get("enabled"))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as e:
        logger.debug("[SecurityAdvisor] Failed reading ransomware guard status: %s", e)

    rg_rem = "Enable Ransomware Guard in the Ransomware Guard tab to detect rapid file encryption and freeze shares."
    checks.append(
        {
            "id": "ransomware_guard_off",
            "name": "Ransomware Guard Protection",
            "category": "Ransomware",
            "passed": rg_enabled,
            "penalty": 0 if rg_enabled else 15,
            "severity": "info" if rg_enabled else "high",
            "details": "Ransomware Guard is actively watching shares"
            if rg_enabled
            else "Ransomware Guard is turned off",
            "params": {},
            **({"remediation": rg_rem, "action_url": "#tab:ransomware"} if not rg_enabled else {}),
        }
    )
    if not rg_enabled:
        issues.append(
            {
                "id": "sec-issue-ransomware-guard-off",
                "check_id": "ransomware_guard_off",
                "title": "Ransomware Guard Is Turned Off",
                "severity": "high",
                "description": "Ransomware Guard is disabled under the Work / Strict baseline.",
                "remediation": rg_rem,
                "action_url": "#tab:ransomware",
            }
        )

    from backend.services.safe_defaults_advisor import admin_mfa_roles

    req_roles: set[str] = set()
    try:
        req_roles = set(mfa_policy.required_roles())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as e:
        logger.debug("[SecurityAdvisor] Failed reading MFA policy: %s", e)
    expected_roles = set(admin_mfa_roles())
    mfa_req_ok = expected_roles <= req_roles
    mfa_rem = "Require two-factor sign-in for administrator roles."
    checks.append(
        {
            "id": "mfa_policy_unrequired",
            "name": "Two-Factor Policy for Administrators",
            "category": "Authentication",
            "passed": mfa_req_ok,
            "penalty": 0 if mfa_req_ok else 10,
            "severity": "info" if mfa_req_ok else "medium",
            "details": "Two-factor sign-in is required for admin and superadmin roles"
            if mfa_req_ok
            else "Two-factor sign-in is not required by policy for all administrator roles",
            "params": {},
            **(
                {
                    "fix": "mfa_policy_admins",
                    "fix_label": "Require 2FA for admins",
                    "remediation": mfa_rem,
                    "action_url": "#action:open-users-mfa",
                }
                if not mfa_req_ok
                else {}
            ),
        }
    )
    if not mfa_req_ok:
        issues.append(
            {
                "id": "sec-issue-mfa-policy-unrequired",
                "check_id": "mfa_policy_unrequired",
                "title": "Two-Factor Policy Not Enforced for Administrators",
                "severity": "medium",
                "description": "Administrator roles are not required by policy to use two-factor sign-in.",
                "remediation": mfa_rem,
                "action_url": "#action:open-users-mfa",
                "fix": "mfa_policy_admins",
            }
        )


def evaluate_security_posture(request: Request | None = None) -> dict[str, Any]:
    """
    Evaluates the current security posture of the Kiboto instance.
    Returns:
        score: int (0-100)
        grade: str ('A', 'B', 'C', 'D', 'F')
        status: str ('secure', 'good', 'warning', 'critical')
        baseline: str ('home' | 'strict')
        suppressed_count: int
        checks: list[dict] with pass/fail status, remediation, action_url, suppression info, and weights
        issues: list[dict] of active (unsuppressed) actionable security findings
        evaluated_at: float (unix timestamp)
    """
    now = time.time()
    policy = security_policy.load_policy(now=now)
    baseline = str(policy.get("baseline") or "home")
    strict = baseline == "strict"
    suppressions = dict(policy.get("suppressions") or {})

    checks: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    _check_default_password(checks, issues)
    _check_admin_2fa(checks, issues)
    _check_https(checks, issues, request, strict=strict)
    _check_guest_shares(checks, issues)
    _check_stale_tokens(checks, issues, now, strict=strict)
    _check_ai_runtimes(checks, issues)
    _check_app_weaknesses(checks, issues)
    _check_app_scan(checks, issues)
    _check_safe_defaults(checks, issues)
    _check_admin_accounts(checks, issues, strict=strict)
    if strict:
        _check_strict_protections(checks, issues)

    suppressed_ids: set[str] = set()
    for c in checks:
        cid = str(c.get("id") or "")
        if c.get("passed") or cid in security_policy.UNSUPPRESSIBLE_CHECKS:
            continue
        sup = suppressions.get(cid)
        if sup:
            c["suppressed"] = True
            c["suppression"] = dict(sup)
            c["original_penalty"] = int(c.get("penalty", 0))
            c["penalty"] = 0
            suppressed_ids.add(cid)

    if suppressed_ids:
        issues = [i for i in issues if str(i.get("check_id") or "") not in suppressed_ids]

    total_penalty = sum(int(c["penalty"]) for c in checks)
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
        "baseline": baseline,
        "suppressed_count": len(suppressed_ids),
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
    """Containers that look like AI runtimes and publish a port on all interfaces.

    Reuses `docker_stats.read_docker_containers()` cache to avoid redundant Docker socket polls.
    """
    from backend.hardware import docker_stats

    try:
        cached = docker_stats.read_docker_containers()
        state = docker_stats.docker_state()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        cached, state = [], {"available": False}
    if state.get("available"):
        out: list[str] = []
        for c in cached:
            if str(c.get("state") or "").lower() != "running":
                continue
            name = str(c.get("name") or "?").lstrip("/")
            image = str(c.get("image") or "").lower()
            if not any(h in image or h in name.lower() for h in _AI_IMAGE_HINTS):
                continue
            for port in c.get("ports") or []:
                pub = port.get("public_port")
                if pub and port.get("ip") in ("0.0.0.0", "::", "", None):
                    out.append(f"{name}:{pub}")
                    break
        return out
    try:
        from backend.services.container_mutator import _docker_request

        st, containers = _docker_request("GET", "/containers/json")
    except Exception:
        return []
    if st != 200 or not isinstance(containers, list):
        return []
    out = []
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
