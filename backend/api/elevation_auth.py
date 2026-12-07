"""The person's own password (and code) for allowing an app full control of the machine on
Kiboto OS, checked by the web process before the root service is asked (which checks it again):
the same rules as for SSH keys (backend/api/machine.py put_ssh_admin)."""

from __future__ import annotations

from typing import Any

from backend.auth import CLIENT_IP_CTX, CLIENT_UA_CTX
from backend.services.elevation_password import Reauth


def check_person(principal: Any, password: str, code: str, asker: Any = None) -> Reauth:
    """The person's password (and code) checked here before the root service is asked: the same
    rules as for SSH keys (a lockout per account, a passkey-only account is asked for an app code,
    a recovery code is used up only once the change is made). ApiError when it is not right.
    `asker`: someone else typing this administrator's password (check_for); the log names them,
    who tried, with the administrator in the detail."""
    from backend.api.auth import lockout_remaining, register_failure
    from backend.errors import ApiError, said
    from backend.passwords import verify_password
    from backend.services.passkeys import has_passkeys
    from backend.totp import verify_and_consume_recovery_code, verify_totp_code
    from backend.users_db import get_user_by_id, get_user_mfa, log_security_event

    user = get_user_by_id(principal.user_id) if principal and getattr(principal, "user_id", None) else None
    if not user:
        raise ApiError(403, "Sign in again first.", "reauth_failed", text=said("elevation_reauth"))
    lock_key = f"elevation:{user['id']}"
    wait = lockout_remaining(lock_key)
    if wait > 0:
        raise ApiError(
            429, "Too many wrong passwords: wait a few minutes.", "rate_limited", text=said("elevation_wait")
        )

    def note(status: str, why: str = "") -> None:
        details: dict[str, Any] = {"why": why} if why else {}
        if asker is not None:
            details["admin"] = user.get("username")
        log_security_event(
            "docker.elevation_allowed",
            status,
            actor_id=getattr(asker, "user_id", None) if asker is not None else user["id"],
            actor_username=getattr(asker, "username", None) if asker is not None else user.get("username"),
            actor_ip=CLIENT_IP_CTX.get(),  # the request's address, as the other rows have it
            actor_user_agent=CLIENT_UA_CTX.get(),
            details=details,
        )

    ok = bool(password) and verify_password(password, user.get("password_hash", ""))
    mfa = get_user_mfa(user["id"]) or {}
    if ok and not mfa.get("mfa_secret") and has_passkeys(user["id"]):
        note("failure", "passkey_only")
        raise ApiError(
            403,
            "Allowing full control asks for a code from an authenticator app. Set one up under Security first.",
            "reauth_needs_code",
            text=said("elevation_needs_code"),
        )
    code = (code or "").strip()
    recovery = False
    if ok and mfa.get("mfa_secret"):
        from backend.services.ssh_reauth import recovery_hashes

        if not (code and verify_totp_code(mfa["mfa_secret"], code, user_id=user["id"])):
            recovery = bool(code) and verify_and_consume_recovery_code(recovery_hashes(user["id"]), code)[0]
            ok = recovery
    if not ok:
        register_failure(lock_key, is_ip=False)
        note("failure", "reauth")
        raise ApiError(403, "The password or the code is not right.", "reauth_failed", text=said("elevation_reauth"))
    note("success")
    return Reauth(user_id=user["id"], password=password, code=code, recovery=recovery)


def check_for(principal: Any, password: str, code: str, admin_name: str = "") -> Reauth:
    """An administrator's password for this person's request: their own (check_person), or, when
    they name an administrator, that administrator's, typed by them on this person's screen. A
    name that is not an active local administrator is answered as a wrong password is."""
    from backend.api.auth import lockout_remaining, register_failure
    from backend.auth import AuthenticatedPrincipal
    from backend.errors import ApiError, said
    from backend.services import admin_verifiers
    from backend.users_db import get_user_by_username, log_security_event

    name = (admin_name or "").strip()
    if not name or name.lower() == str(getattr(principal, "username", "") or "").lower():
        return check_person(principal, password, code)
    asker = f"elevation-for:{getattr(principal, 'user_id', '')}"
    if lockout_remaining(asker) > 0:
        raise ApiError(
            429, "Too many wrong passwords: wait a few minutes.", "rate_limited", text=said("elevation_wait")
        )
    admin = get_user_by_username(name)
    if not admin or admin.get("status") != "active" or not admin_verifiers.is_admin(admin):
        register_failure(asker, is_ip=False)
        raise ApiError(403, "The password or the code is not right.", "reauth_failed", text=said("elevation_reauth"))
    stand_in = AuthenticatedPrincipal(
        {"user_id": admin["id"], "username": admin["username"], "role_id": admin.get("role_id"), "scopes": []}
    )
    reauth = check_person(stand_in, password, code, asker=principal)
    log_security_event(
        "docker.admin_password_for",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=getattr(principal, "username", None),
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"admin": admin["username"]},
    )
    return reauth


def reauth_from(principal: Any, password: str | None, code: str | None, admin_name: str = "") -> Reauth | None:
    """The person's confirmation when a password came with the request (checked here first), else
    None: the change then answers with what needs a password, when something does. With an
    administrator's name, that administrator's password (check_for)."""
    return check_for(principal, password, code or "", admin_name) if password else None
