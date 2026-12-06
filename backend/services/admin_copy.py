"""Kiboto OS: an administrator's password, set or changed here, is recorded with the root service
first (services/admin_verifiers), which checks the change itself: the old password, or the password
of the administrator who makes it. When it can't be recorded nothing is changed, so the root
service's copy and the accounts database never part. Off Kiboto OS nothing here applies.

Each helper answers None when the change may go ahead, else the response to send instead."""

from __future__ import annotations

from typing import Any

from backend.config import logger
from backend.services import admin_verifiers

NEEDED = "admin_password_needed"


def needed() -> Any:
    from backend.errors import error_response, said

    return error_response(
        409,
        "Type your own password to confirm: Kiboto's root service records an administrator's password only then.",
        error=NEEDED,
        text=said("admin_password_needed"),
    )


def _refused(e: Exception) -> Any:
    from backend.errors import error_response, said

    if isinstance(e, PermissionError):
        if "Too many" in str(e):  # the root service counts wrong passwords too
            return error_response(429, str(e), error="rate_limited", text=said("elevation_wait"))
        wrong = "not right" in str(e)
        return error_response(
            403, str(e), error="reauth_failed", text=said("admin_copy_wrong") if wrong else said("admin_copy_not_admin")
        )
    if isinstance(e, ValueError):
        return error_response(400, str(e), error="admin_copy_refused")
    return error_response(
        503,
        "Kiboto's root service could not record the administrator's password, so nothing was changed.",
        error="admin_copy_failed",
        text=said("admin_copy_failed"),
    )


def _record(change: str, user_id: str, **kw: str) -> Any:
    try:
        admin_verifiers.record(change, user_id, **kw)
    except (PermissionError, ValueError, RuntimeError, OSError) as e:
        logger.warning("[Users] The root service did not record %s for %s: %s", change, user_id, e)
        return _refused(e)
    return None


def password_change(target: dict[str, Any] | None, new_hash: str, actor_id: str, password: str) -> Any:
    """A new password for `target`: checked with `password`, theirs (their own change) or the
    administrator's who resets it (`actor_id`)."""
    if not admin_verifiers.applies() or not admin_verifiers.is_admin(target) or not target:
        return None
    if not password:
        return needed()
    return _record(
        "password",
        target["id"],
        username=str(target.get("username") or ""),
        verifier=new_hash,
        actor_id=actor_id,
        password=password,
    )


def role_change(target: dict[str, Any] | None, new_role: str | None, actor_id: str, password: str) -> Any:
    """Made an administrator (the actor's password, and the account's own hash as it is) or no
    longer one (taken out, with the actor's password too)."""
    if not new_role or not target or not admin_verifiers.applies():
        return None
    if str(target.get("idp_type") or "local") != "local":
        return None
    was, will = admin_verifiers.is_admin(target), admin_verifiers.admin_role(new_role)
    if was == will:
        return None
    if not password:
        return needed()
    if not will:
        return _record("remove", target["id"], actor_id=actor_id, password=password)
    return _record(
        "add",
        target["id"],
        username=str(target.get("username") or ""),
        verifier=str(target.get("password_hash") or ""),
        actor_id=actor_id,
        password=password,
    )


def new_account(user_id: str, username: str, role_id: str, verifier: str, actor_id: str, password: str) -> Any:
    """A new administrator's account: the creating administrator's password."""
    if not admin_verifiers.applies() or not admin_verifiers.admin_role(role_id):
        return None
    if not password:
        return needed()
    return _record("add", user_id, username=username, verifier=verifier, actor_id=actor_id, password=password)


def removed(target: dict[str, Any] | None, actor_id: str = "", password: str = "") -> Any:
    """An administrator's account deleted: out of the root service's copy first, with the password
    of the administrator who deletes it."""
    if not target or not admin_verifiers.applies() or not admin_verifiers.is_admin(target):
        return None
    if not password:
        return needed()
    return _record("remove", target["id"], actor_id=actor_id, password=password)
