"""Passkeys (RES-3): add and remove your own, and sign in with one, alone or after the password."""

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from backend import users_db
from backend.api.auth import (
    build_session_response,
    clear_failures,
    client_ip,
    lockout_remaining,
    rate_limited,
    register_failure,
    role_within,
    verify_mfa_token,
)
from backend.api.desktop_lock import end_replaced_lock
from backend.auth import AuthenticatedPrincipal, get_current_principal, is_person_session, require_scope
from backend.errors import error_response
from backend.services import passkeys
from backend.users_db import get_user_by_id, log_security_event

router = APIRouter(tags=["Authentication"])


class RegisterIn(BaseModel):
    ticket: str = Field(min_length=8, max_length=128)
    credential: dict[str, Any]
    name: str = Field(default="", max_length=60)


class LoginOptionsIn(BaseModel):
    mfa_token: str = Field(
        default="", max_length=2048, description="After the password: the passkey is the second step"
    )
    remember_me: bool = False


class LoginIn(BaseModel):
    ticket: str = Field(min_length=8, max_length=128)
    credential: dict[str, Any]


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class ReauthIn(BaseModel):
    """Adding or removing a passkey asks who you are again, like turning off two-step sign-in."""

    password: str = Field(default="", max_length=1024)
    code: str = Field(default="", max_length=64, description="The two-step code or a recovery code, when on")


def _reauth(user: dict[str, Any], req: ReauthIn | None, request: Request, what: str):
    """None when the password (and the code, when the account has one) is right, else the refusal.
    A stolen session alone must not be able to add a passkey of its own, which would sign in for
    good, or remove the owner's."""
    from backend.passwords import verify_password
    from backend.totp import verify_totp_code
    from backend.users_db import consume_user_recovery_code, get_user_mfa

    lock_key = f"passkey:{user['id']}"
    wait = lockout_remaining(lock_key)
    if wait > 0:
        return rate_limited(wait)
    req = req or ReauthIn()
    mfa = get_user_mfa(user["id"]) or {}
    code = req.code.strip()
    valid = bool(req.password) and verify_password(req.password, user.get("password_hash", ""))
    if valid and mfa.get("mfa_enabled"):
        valid = bool(code) and (
            (bool(mfa.get("mfa_secret")) and verify_totp_code(mfa["mfa_secret"], code, user_id=user["id"]))
            or consume_user_recovery_code(user["id"], code)
        )
    if not valid:
        register_failure(lock_key, is_ip=False)
        log_security_event(
            f"auth.passkey.{what}_failed",
            "failure",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=client_ip(request),
        )
        # 403, not 401: a 401 reads as "your session ended" in the app
        return error_response(
            403,
            "Enter your password, and a current code or a recovery code when two-step sign-in is on.",
            error="invalid_credentials",
            code_needed=bool(mfa.get("mfa_enabled")),
        )
    clear_failures(lock_key)
    return None


def _me(principal: Any) -> dict[str, Any] | None:
    uid = getattr(principal, "user_id", None)
    if not uid or not is_person_session(principal):
        return None  # a person signed in to Kiboto, not an API token or a ticket made from one
    return get_user_by_id(uid)


def _host(request: Request) -> str:
    return request.headers.get("host", "")


def _fail(err: Exception, status: int = 400):
    return error_response(status, str(err), error="passkey_failed")


@router.get("/auth/passkeys")
def list_passkeys(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Your passkeys, and the name passkeys made on this address belong to."""
    user = _me(principal)
    if not user:
        return error_response(403, "Passkeys belong to a person signed in to Kiboto.", error="not_a_person")
    return {"passkeys": passkeys.list_for(user["id"])}


@router.post("/auth/passkeys/options")
def passkey_register_options(
    request: Request,
    req: ReauthIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """What the browser needs to make a passkey for you on this address, after your password (and
    code). The ticket it gives is the only way to save one."""
    user = _me(principal)
    if not user:
        return error_response(403, "Passkeys belong to a person signed in to Kiboto.", error="not_a_person")
    refused = _reauth(user, req, request, "add")
    if refused is not None:
        return refused
    try:
        return passkeys.register_options(user, _host(request))
    except passkeys.PasskeyError as e:
        return _fail(e)


@router.post("/auth/passkeys")
def passkey_register(
    req: RegisterIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Saves the passkey the browser made."""
    user = _me(principal)
    if not user:
        return error_response(403, "Passkeys belong to a person signed in to Kiboto.", error="not_a_person")
    first = not users_db.smb_has_own_password(user)
    try:
        added = passkeys.register_finish(user, req.ticket, req.credential, req.name)
    except passkeys.PasskeyError as e:
        return _fail(e)
    log_security_event(
        "auth.passkey.added",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=client_ip(request),
        details={"name": added["name"]},
    )
    out: dict[str, Any] = {"added": added, "passkeys": passkeys.list_for(user["id"])}
    if first:
        out["smb_password"] = _own_smb_password(user, client_ip(request))
    return out


def _own_smb_password(user: dict[str, Any], ip: str) -> dict[str, str] | None:
    """The first passkey closes the shared folders to the account password, which SMB would take
    without the second step (OS10-SEC-5): they get a password of their own, shown once in the answer,
    and open sessions end, so a mapped drive asks for it. When Samba can't take one, the account
    password is still shut out (a password nobody knows) and Security makes one later; None then.
    SFTP and WebDAV refuse the account password from now on too: their servers start again, which
    ends what rclone kept of a sign-in with it (users_db.second_step_added)."""
    password = users_db.set_smb_password(user["id"])
    if not password:
        users_db.seal_smb_for_two_factor(user["id"])
    from backend.services import smb_sessions

    smb_sessions.close_person(user["username"], password_replaced=True)
    users_db.second_step_added(user["username"])
    if not password:
        return None
    log_security_event(
        "auth.smb_password", "success", actor_id=user["id"], actor_username=user["username"], actor_ip=ip
    )
    return {"username": user["username"], "password": password}


@router.patch("/auth/passkeys/{pk_id}")
def passkey_rename(pk_id: str, req: RenameIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    user = _me(principal)
    if not user:
        return error_response(403, "Passkeys belong to a person signed in to Kiboto.", error="not_a_person")
    try:
        if not passkeys.rename(user["id"], pk_id, req.name):
            return error_response(404, "No such passkey.", error="not_found")
    except passkeys.PasskeyError as e:
        return _fail(e)
    return {"passkeys": passkeys.list_for(user["id"])}


@router.delete("/auth/passkeys/{pk_id}")
def passkey_delete(
    pk_id: str,
    request: Request,
    req: ReauthIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Removes one of your passkeys, after your password (and code). The last one goes only if a code
    still protects the account where your role requires two-step sign-in."""
    user = _me(principal)
    if not user:
        return error_response(403, "Passkeys belong to a person signed in to Kiboto.", error="not_a_person")
    refused = _reauth(user, req, request, "remove")
    if refused is not None:
        return refused
    from backend.services import mfa_policy

    mine = passkeys.list_for(user["id"])
    if (
        len(mine) == 1
        and mine[0]["id"] == pk_id
        and not user.get("mfa_enabled")
        and user.get("role_id") in mfa_policy.required_roles()
    ):
        return error_response(
            409,
            "Your role requires two-step sign-in: turn on the code first, or add another passkey.",
            error="last_second_step",
        )
    if not passkeys.delete(user["id"], pk_id):
        return error_response(404, "No such passkey.", error="not_found")
    log_security_event(
        "auth.passkey.removed",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=client_ip(request),
    )
    return {"passkeys": passkeys.list_for(user["id"])}


@router.post("/auth/passkey/login/options")
def passkey_login_options(req: LoginOptionsIn, request: Request):
    """A challenge to sign in with a passkey: any passkey on this address, or, with the token the
    password step gave, one of that person's own."""
    ip = client_ip(request)
    remaining = lockout_remaining(ip)
    if remaining > 0:
        return rate_limited(remaining)
    user_id = ""
    extra: dict[str, Any] = {"remember_me": req.remember_me}
    if req.mfa_token:
        token = verify_mfa_token(req.mfa_token)
        if not token:
            return error_response(
                401, "Invalid or expired MFA session. Please log in again.", error="invalid_mfa_token"
            )
        user_id = token.get("uid", "")
        extra = {"remember_me": bool(token.get("rm", False))}
        if token.get("ls"):
            extra["ends_locked"] = True  # the second step of the lock screen's unlock
    try:
        return passkeys.login_options(_host(request), user_id, extra)
    except passkeys.PasskeyError as e:
        return _fail(e)


@router.post("/auth/passkey/login")
async def passkey_login(req: LoginIn, request: Request):
    """Signs in with the signed challenge (counts as both steps: the device checked who you are)."""
    ip = client_ip(request)
    remaining = lockout_remaining(ip)
    if remaining > 0:
        return rate_limited(remaining)
    try:
        user_id, extra = await run_in_threadpool(passkeys.login_finish, req.ticket, req.credential)
    except passkeys.PasskeyError as e:
        register_failure(ip, is_ip=True)
        log_security_event("auth.passkey.failure", "failure", actor_ip=ip, details={"reason": str(e)[:120]})
        return _fail(e, 401)
    user = await run_in_threadpool(get_user_by_id, user_id)
    if not user or user.get("status") != "active":
        return error_response(403, "Account is disabled or locked.", error="account_disabled")
    # both steps passed: the failures the password step left against this address end now
    clear_failures(ip)
    clear_failures(f"user:{str(user.get('username') or '').lower()}@{ip}")
    response = build_session_response(user, bool(extra.get("remember_me")), request, method="passkey")
    if extra.get("ends_locked") and response.status_code == 200:
        await run_in_threadpool(end_replaced_lock, request, user)
    return response


@router.delete("/users/{user_id}/passkeys", dependencies=[Depends(require_scope("users:write"))])
def admin_remove_passkeys(
    user_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Removes every passkey of a person who lost their devices (an administrator, for an account whose
    role they could give)."""
    target = get_user_by_id(user_id)
    if not target:
        return error_response(404, "No such person.", error="not_found")
    if not role_within(list(getattr(principal, "scopes", None) or []), target.get("role_id")):
        return error_response(403, "That account can do more than you can.", error="forbidden")
    removed = len(passkeys.list_for(user_id))
    passkeys.forget_user(user_id)
    log_security_event(
        "auth.passkey.reset",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=getattr(principal, "username", None),
        actor_ip=client_ip(request),
        details={"user": target["username"], "removed": removed},
    )
    return {"removed": removed}
