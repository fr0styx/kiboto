"""Locking and unlocking the desktop on the server (backend/session_lock.py).

POST /auth/lock marks the calling session locked; until POST /auth/unlock takes the account's
password (and its second step, when the account has one, as signing in does) the session reaches
only the lock screen's own requests. A wrong password counts against the same limits as a wrong
sign-in. Only the calling session is locked or unlocked: the person's other sessions are not touched.
"""

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.api.auth import (
    clear_failures,
    create_mfa_token,
    credential_user,
    from_home,
    lockout_remaining,
    rate_limited,
    recheck_signin,
    register_failure,
    verify_mfa_token,
)
from backend.auth import client_ip, extract_token, is_person_session
from backend.errors import error_response
from backend.totp import verify_totp_code
from backend.users_db import (
    consume_user_recovery_code,
    end_locked_session,
    get_user_mfa,
    log_security_event,
    set_session_locked,
)

router = APIRouter(tags=["Authentication & Security"])


class UnlockRequest(BaseModel):
    password: str = Field("", max_length=1024)
    # the second step: the token the password step answered with, and a code or a recovery code
    mfa_token: str | None = Field(None, max_length=4096)
    code: str | None = Field(None, max_length=64)
    recovery_code: str | None = Field(None, max_length=64)


def _person(request: Request) -> tuple[dict[str, Any] | None, str]:
    """The signed-in person and their session's token; None for API tokens, the internal token and
    proxy sign-in, which have no lock."""
    sess = getattr(request.state, "session", None) or {}
    token = getattr(request.state, "token", "") or ""
    if not sess.get("user_id") or sess.get("is_proxy_sso"):
        return None, token
    user = credential_user(sess)
    return (user if is_person_session(user) else None), token


@router.post("/auth/lock")
def lock_desktop(request: Request) -> dict[str, Any]:
    """Locks the calling session: everything but the lock screen's own requests is refused until it
    is unlocked. A session that has no lock (an API token, proxy sign-in) answers locked: false."""
    user, token = _person(request)
    locked = bool(user) and set_session_locked(token, True)
    if user and locked:
        log_security_event(
            "auth.session.locked",
            "success",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=client_ip(request),
        )
    return {"status": "ok", "locked": locked}


def _attempt_keys(username: str, ip: str) -> tuple[str, str, str]:
    """The keys sign-in counts failures under (backend/api/auth.py login)."""
    return ip, f"user:{username}@{ip}", f"account:{username}"


def _second_step_ok(user: dict[str, Any], code: str, recovery: str) -> bool:
    mfa = get_user_mfa(user["id"]) or {}
    if code and mfa.get("mfa_secret") and verify_totp_code(mfa["mfa_secret"], code, user_id=user["id"]):
        return True
    # a recovery code typed into the code field works too, as at sign-in (UX-20)
    recovery = recovery or (code.strip() if code and not code.strip().isdigit() else "")
    return bool(recovery) and consume_user_recovery_code(user["id"], recovery)


def _failed(user: dict[str, Any], ip: str, request: Request, reason: str) -> None:
    home = from_home(request)
    for key in _attempt_keys(user["username"].lower(), ip):
        register_failure(key, is_ip=key == ip, from_home=home)
    log_security_event(
        "auth.login.failure",
        "failure",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=ip,
        actor_user_agent=request.headers.get("user-agent", ""),
        details={"reason": reason, "via": "lock_screen"},
    )


def _unlocked(user: dict[str, Any], token: str, ip: str, method: str) -> dict[str, Any]:
    set_session_locked(token, False)
    for key in _attempt_keys(user["username"].lower(), ip)[:2]:
        clear_failures(key)
    log_security_event(
        "auth.session.unlocked",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=ip,
        details={"method": method},
    )
    return {"status": "ok", "locked": False}


def end_replaced_lock(request: Request, user: dict[str, Any]) -> bool:
    """A passkey as the unlock's second step signs in anew (backend/api/passkeys.py): the locked
    session of this browser, which the new one replaces, ends now instead of waiting in the database
    until it expires. Only that session, and only when it is this person's and still locked."""
    token = extract_token(request)
    if not token or not end_locked_session(token, user["id"]):
        return False
    log_security_event(
        "auth.session.unlocked",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=client_ip(request),
        details={"method": "passkey", "new_session": True},
    )
    return True


@router.post("/auth/unlock")
async def unlock_desktop(req: UnlockRequest, request: Request) -> Any:
    """Unlocks the calling session with the person's password and, if the account has one, second step.

    An account with a second step is answered status mfa_required and a token; the second call
    sends that token with the code."""
    user, token = _person(request)
    if not user:
        return error_response(400, "Only a person's own sign-in can be unlocked.", error="no_lock")
    ip = client_ip(request)
    home = from_home(request)
    for key in _attempt_keys(user["username"].lower(), ip):
        remaining = lockout_remaining(key, home)
        if remaining > 0:
            return rate_limited(remaining)

    if req.mfa_token:
        step = verify_mfa_token(req.mfa_token)
        if not step or step.get("uid") != user["id"]:
            return error_response(401, "The unlock took too long. Type your password again.", error="invalid_mfa_token")
        if not await run_in_threadpool(_second_step_ok, user, req.code or "", req.recovery_code or ""):
            _failed(user, ip, request, "invalid_code")
            return error_response(401, "Invalid verification code or recovery code.", error="invalid_mfa_code")
        return _unlocked(user, token, ip, "totp")

    if not await recheck_signin(user, req.password):
        _failed(user, ip, request, "invalid_credentials")
        return error_response(401, "Wrong password.", error="invalid_credentials")

    from backend.services import passkeys

    has_passkey = await run_in_threadpool(passkeys.has_passkeys, user["id"])
    if user.get("mfa_enabled") or has_passkey:
        return {
            "status": "mfa_required",
            "mfa_token": create_mfa_token(user["id"], user["username"], True, lock_screen=True),
            "code": bool(user.get("mfa_enabled")),
            "passkey": has_passkey,
        }
    return _unlocked(user, token, ip, "password")
