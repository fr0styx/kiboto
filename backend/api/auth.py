import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import sqlite3
import threading
import time
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

import backend.config as config
from backend import box_session, helper_access, legacy_names, page_key
from backend.auth import (
    NON_SESSION_FLAGS,
    SESSION_COOKIE,
    AuthenticatedPrincipal,
    create_session,
    extract_token,
    get_current_principal,
    get_current_session,
    has_scope,
    invalidate_all_sessions,
    is_person_session,
    refuse_unless_person,
    require_scope,
    revoke_session,
    validate_session,
)
from backend.config import SECURITY_FILE, is_using_default_password, logger
from backend.confirmations import require_confirmation
from backend.errors import error_response, said
from backend.fsutil import atomic_write_json, read_json
from backend.ignored_errors import ignored
from backend.models.schemas import (
    LoginRequest,
    MfaChallengeRequest,
    MfaDisableRequest,
    MfaEnableRequest,
    SecurityUpdateRequest,
    UserCreateRequest,
    UserPasswordChangeRequest,
    UserUpdateRequest,
)
from backend.paging import PageParams
from backend.password_policy import password_problem, said_of
from backend.passwords import hash_password, is_legacy_hash, needs_rehash, verify_password
from backend.services import admin_copy, mfa_policy
from backend.settings import test_mode as _testing
from backend.totp import (
    generate_qr_svg,
    generate_recovery_codes,
    generate_totp_code,
    generate_totp_secret,
    get_otpauth_uri,
    hash_recovery_code,
    verify_totp_code,
)
from backend.users_db import (
    consume_user_recovery_code,
    create_user,
    delete_user,
    disable_user_mfa,
    enable_user_mfa,
    get_user_by_id,
    get_user_by_username,
    get_user_mfa,
    list_roles,
    list_user_sessions,
    list_users,
    log_security_event,
    query_security_audit_logs,
    record_successful_login,
    revoke_all_sessions_for_user,
    revoke_user_session,
    update_user_password,
    update_user_profile,
)

router = APIRouter(tags=["Authentication & Security"])

# ---- Brute-force protection (per client IP and per username, exponential backoff) ----
_FREE_ATTEMPTS_USER = 5
_FREE_ATTEMPTS_IP = 30
_MAX_LOCKOUT_SECS = 15 * 60
_failures: dict[str, dict[str, Any]] = {}  # key -> {"count": int, "locked_until": float, "last_seen": float}
_failures_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    from backend.auth import counter_ip

    return counter_ip(request)


def _failures_file() -> str:
    return os.path.join(config.DATA_DIR, "auth_failures.json")


def _save_failures() -> None:
    """Counters survive restarts (SEC-20); caller holds _failures_lock."""
    try:
        now = time.time()
        live = {
            k: v for k, v in _failures.items() if v.get("locked_until", 0) > now or now - v.get("last_seen", 0) < 3600
        }
        atomic_write_json(_failures_file(), live)
        os.chmod(_failures_file(), 0o600)
    except OSError as e:
        logger.debug(f"[Auth] Could not persist login failure counters: {e}")


def _load_failures() -> None:
    try:
        data = read_json(_failures_file(), {}) or {}
        now = time.time()
        with _failures_lock:
            for k, v in data.items():
                if isinstance(v, dict) and (v.get("locked_until", 0) > now or now - v.get("last_seen", 0) < 3600):
                    _failures.setdefault(k, v)
    except Exception as e:
        logger.debug(f"[Auth] Could not load login failure counters: {e}")


# Guessing one account's password from many addresses: after this many failures in an hour,
# every address waits (capped short, so nobody can keep the owner out for long) (SEC-11)
_FREE_ATTEMPTS_ACCOUNT = 20
_MAX_ACCOUNT_LOCK_SECS = 5 * 60


def _ip_key(ip: str) -> str:
    """IPv6 addresses count per /64: one home or one attacker owns the whole block (SEC-11)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return ip


def _norm_key(key: str) -> str:
    """Lockout keys with their address grouped (IPv6 per /64)."""
    if "@" in key:
        who, _, ip = key.rpartition("@")
        return f"{who}@{_ip_key(ip)}"
    return _ip_key(key)


def _on_bridge(key: str) -> bool:
    """A per-address key (`ip` or `who@ip`) of a container bridge's address: every visitor behind a
    tunnel app has it, so it is never counted; the account's own lockout still holds (OS9-SECURITY-7)."""
    from backend import bridge_peers

    return bridge_peers.on_bridge(key.rpartition("@")[2])


def _lockout_remaining(key: str, from_home: bool = False) -> int:
    """Seconds `key` waits. An account's lock does not hold at a home address when every failure
    came from outside (`from_home`, OS10-SEC-10); per-address locks always hold."""
    if _on_bridge(key):
        return 0
    key = _norm_key(key)
    if not key.startswith("account:"):
        from_home = False
    shared = _shared_store().remaining(key, from_home=from_home) if key.startswith("account:") else 0
    with _failures_lock:
        entry = _failures.get(key)
        if not entry or (from_home and not entry.get("home", True)):
            return shared
        return max(shared, int(entry["locked_until"] - time.time()))


def _from_home(request: Request) -> bool:
    """A request from the home network, a VPN or the tailnet, never through a tunnel or a public
    proxy (home_address.from_home, as Watch together and console links judge it)."""
    from backend.services import home_address

    return home_address.request_from_home(request, _client_ip(request))


def _shared_store():
    """The account lockout WebDAV and SFTP count into too (services/login_lockout, a file every
    process shares): one account's guesses are one budget through every door."""
    from backend.services import login_lockout

    return login_lockout


def _register_failure(key: str, is_ip: bool = False, from_home: bool | None = None) -> None:
    """One more failure for `key`. For an account, `from_home` says whether it came from home (None:
    not known, counted as home): see _lockout_remaining."""
    if _on_bridge(key):
        return
    now = time.time()
    try:
        ipaddress.ip_address(key)
        from backend.services import ip_block

        ip_block.record_auth_failure(key, "web")  # M5
    except ValueError:
        logger.debug("auth: failure key is not an address", exc_info=False)
    key = _norm_key(key)
    threshold = _FREE_ATTEMPTS_IP if is_ip else _FREE_ATTEMPTS_USER
    cap = _MAX_LOCKOUT_SECS
    shared = 0
    if key.startswith("account:"):
        threshold, cap = _FREE_ATTEMPTS_ACCOUNT, _MAX_ACCOUNT_LOCK_SECS
        shared = _shared_store().register_failure(key, threshold, cap, from_home=from_home)  # with the other doors'
    with _failures_lock:
        if len(_failures) > 1000:
            expired = [
                k for k, v in _failures.items() if v["locked_until"] < now and now - v.get("last_seen", 0) > 3600
            ]
            for k in expired:
                _failures.pop(k, None)

        entry = _failures.setdefault(key, {"count": 0, "locked_until": 0.0, "last_seen": now, "home": False})
        entry["home"] = bool(entry.get("home", True)) or from_home is not False
        entry["count"] = max(entry["count"] + 1, shared)
        entry["last_seen"] = now
        over = entry["count"] - threshold
        if over >= 0:
            entry["locked_until"] = now + min(cap, 2**over * 5)
        _save_failures()
    if over == 0:
        try:
            log_security_event("auth.lockout", "warning", details={"key": key, "failures": entry["count"]})
        except Exception:
            ignored("backend.api.auth._register_failure")


def _clear_failures(key: str) -> None:
    key = _norm_key(key)
    with _failures_lock:
        if _failures.pop(key, None) is not None:
            _save_failures()


def _rate_limited(remaining: int):
    return error_response(
        429,
        f"Too many failed attempts. Try again in {remaining}s.",
        headers={"Retry-After": str(remaining)},
        retry_after=remaining,
    )


# shared with the other routes that ask for the password again (machine.py: SSH keys, A9)
lockout_remaining = _lockout_remaining
from_home = _from_home  # an account's lock from outside doesn't hold at home (desktop_lock.py too)
ip_key = _ip_key  # share-link passwords count IPv6 per /64 too (files/share_links.py)
register_failure = _register_failure
rate_limited = _rate_limited
clear_failures = _clear_failures


def _persist_security() -> None:
    # No password hash here any more (ARC-9): the admin account in users.db is the only copy.
    atomic_write_json(config.SECURITY_FILE, {"username": config.ADMIN_USERNAME, "email": config.ADMIN_EMAIL})


ADMIN_USER_ID = "admin-00000000-0000-0000-0000-000000000001"
NO_SUCH_ACCOUNT = "(no such account)"  # stands for a typed name that has no account


def _failure_keys(name: str, exists: bool, ip: str) -> tuple[str, str]:
    """The lockout keys of a sign-in as `name` from `ip`: (per name and address, per account). A
    name with no account may be a password typed in the wrong field, so it is never kept in a key,
    which is saved and named in the auth.lockout entry: every such name from one address shares
    NO_SUCH_ACCOUNT, and locks the same way a real name would (OS9-UI-23g)."""
    if exists:
        return f"user:{name}@{ip}", f"account:{name}"
    return f"user:{NO_SUCH_ACCOUNT}@{ip}", f"account:{NO_SUCH_ACCOUNT}@{ip}"


_NON_SESSION_FLAGS = NON_SESSION_FLAGS


def _credential_user(sess: dict[str, Any]) -> dict[str, Any] | None:
    """The signed-in account as the presenting credential sees it.

    Scopes come from the credential, not the account's role: an API token or ticket
    may carry fewer. Disabled or deleted accounts resolve to nothing.
    """
    if sess.get("is_system"):
        return {
            "id": sess["user_id"],
            "username": sess["username"],
            "display_name": "System Console",
            "role_id": "superadmin",
            "role_name": "SuperAdmin",
            "scopes": ["*"],
            "email": config.ADMIN_EMAIL,
            "status": "active",
            "is_system": True,
        }
    user = get_user_by_id(sess["user_id"])
    if not user or user.get("status") != "active":
        return None
    user = dict(user)
    user["scopes"] = list(sess.get("scopes") or [])
    user["folders"] = list(sess.get("folders") or [])  # a token's folder limit (COMP-06, NSEC-1)
    user["token_id"] = sess.get("token_id", "")
    for flag in _NON_SESSION_FLAGS:
        user[flag] = bool(sess.get(flag))
    return user


_DUMMY_HASH: list[str] = []


def _dummy_hash() -> str:
    if not _DUMMY_HASH:
        import secrets

        _DUMMY_HASH.append(hash_password(secrets.token_urlsafe(16)))
    return _DUMMY_HASH[0]


def _get_authenticated_user(request: Request) -> dict[str, Any] | None:
    sess = getattr(request.state, "session", None)
    if not (sess and sess.get("user_id")):
        token = extract_token(request)
        if not token or not validate_session(token):
            return None
        sess = get_current_session(token)
        if not sess:
            return None
    return _credential_user(sess)


def _is_person_session(user: dict[str, Any] | None) -> bool:
    """A person's sign-in session, not an API token, a ticket or the internal token."""
    return is_person_session(user)


def _is_builtin_admin(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    name = (getattr(config, "ADMIN_USERNAME", "admin") or "admin").lower()
    return user.get("id") == ADMIN_USER_ID or (user.get("username") or "").lower() == name


def _verify_current_password_sync(user: dict[str, Any], password: str) -> bool:
    """Checks the account's own password synchronously (for threadpool handlers)."""
    if not password:
        return False
    if user.get("idp_type") == "ldap":
        from backend.services import ldap_auth

        if not ldap_auth.enabled():
            return False
        try:
            return bool(ldap_auth.login(user["username"], password))
        except ldap_auth.LdapError:
            return False
    stored = user.get("password_hash") or ""
    return bool(stored) and verify_password(password, stored)


async def _verify_current_password(user: dict[str, Any], password: str) -> bool:
    """Checks the account's own password (directory accounts ask the directory)."""
    return await run_in_threadpool(_verify_current_password_sync, user, password)


# shared with the lock screen's unlock (backend/api/desktop_lock.py)
credential_user = _credential_user
recheck_signin = _verify_current_password  # the account's own password again


def retire_admin_password_copy() -> None:
    """Retires the admin password hash kept in security.json (ARC-9).

    Older versions kept a second copy of the admin hash there and fell back to it at sign-in.
    At startup it is moved into the admin account if that has none, then removed from the
    file, and unsalted SHA-256 account hashes are wrapped (users_db.retire_weak_hashes).
    config.STORED_PASSWORD_HASH stays only as an in-memory mirror of the admin account's
    hash, for the default-password warning.
    """
    from backend.users_db import retire_weak_hashes, users_db_session

    admin = get_user_by_id(ADMIN_USER_ID) or get_user_by_username(config.ADMIN_USERNAME or "admin")
    if admin and admin.get("idp_type") != "ldap":
        copy = config.STORED_PASSWORD_HASH or ""
        if not admin.get("password_hash") and copy:
            with users_db_session(None) as conn:
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (copy, admin["id"]))
            logger.info("[Auth] Moved the admin password from security.json into the admin account.")
    retire_weak_hashes()
    admin = get_user_by_id(ADMIN_USER_ID) or get_user_by_username(config.ADMIN_USERNAME or "admin")
    if admin and admin.get("password_hash"):
        config.STORED_PASSWORD_HASH = admin["password_hash"]
    try:
        with open(config.SECURITY_FILE, encoding="utf-8") as fh:
            has_copy = "password_hash" in json.load(fh)
    except (OSError, ValueError):
        has_copy = False
    if has_copy:
        _persist_security()
        logger.info("[Auth] Removed the old admin password copy from security.json.")


_MFA_FALLBACK_KEY = os.urandom(32)


def _mfa_key() -> bytes:
    """The key that signs the five-minute "password ok, now the code" token: the app's secret key,
    or without one a random key of this process, never a value written in the source."""
    secret = getattr(config, "SECRET_KEY", "")
    return secret.encode("utf-8") if secret else _MFA_FALLBACK_KEY


def create_mfa_token(user_id: str, username: str, remember_me: bool, lock_screen: bool = False) -> str:
    """The signed token between the password step and the second step. lock_screen: it came from
    the lock screen's unlock (backend/api/desktop_lock.py), so a passkey second step, which makes a
    new session, ends the locked one it replaces."""
    payload = {
        "uid": user_id,
        "u": username,
        "rm": remember_me,
        "exp": time.time() + 300,
    }
    if lock_screen:
        payload["ls"] = 1
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_mfa_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"mfa_{b64}.{sig}"


def verify_mfa_token(token: str) -> dict | None:
    if not token or not token.startswith("mfa_") or "." not in token:
        return None
    try:
        body = token[4:]
        b64, sig = body.split(".", 1)
        expected_sig = hmac.new(_mfa_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        missing = len(b64) % 4
        if missing:
            b64 += "=" * (4 - missing)
        data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


def _helper_time_over(user: dict[str, Any]) -> JSONResponse | None:
    """403 for a helper whose time is over (mkt-g): the sign-in is refused, as every request is."""
    if not helper_access.is_helper(user):
        return None
    from backend.users_db import helper_ends

    if not helper_access.time_over(helper_ends(str(user.get("id") or ""))):
        return None
    log_security_event(
        "helper.signin_ended",
        "blocked",
        actor_id=user.get("id"),
        actor_username=user.get("username"),
        details={"helper": True},
    )
    return error_response(403, helper_access.ENDED_TEXT, error=helper_access.ENDED, text=said(helper_access.ENDED))


def _outside_signin_hours(user: dict[str, Any]) -> JSONResponse | None:
    """403 when the account may not be signed in now (COMP-13)."""
    from backend.signin_hours import allowed, describe, from_json, row_for

    hours = from_json(user.get("signin_hours_json"))
    if hours is None or allowed(hours):
        return None
    today = row_for(hours)  # two rows (school days, weekends): the person is told today's
    log_security_event(
        "auth.login.outside_hours", "failure", actor_id=user.get("id"), actor_username=user.get("username")
    )
    every_day = list(today["days"]) == list(range(7))
    return error_response(
        403,
        f"This account can be signed in {describe(hours)} (server time).",
        error="outside_signin_hours",
        signin_hours=hours,
        # in the person's language: a kid read an English server sentence here (SET-11)
        text=said(
            "outside_hours_daily" if every_day else "outside_hours_days",
            start=today["start"],
            end=today["end"],
            days={"weekdays": list(today["days"])},
        ),
    )


def _build_session_response(
    user: dict[str, Any],
    remember_me: bool,
    request: Request,
    method: str = "password",
    typed: str = "",
    box: dict[str, str] | None = None,
) -> JSONResponse:
    """The new session's answer and cookie. `box` {id, name, fingerprint}: opened from that box of the
    household with a pass (ADR 0030): not remembered, at most box_session.SECS, marked until the password
    here is confirmed."""
    refused = _outside_signin_hours(user)
    if refused is None:
        refused = _helper_time_over(user)
    if refused is not None:
        return refused
    from backend.services import moved_in, smb_after_move

    # moved from another install or restored: the password just typed opens this person's shares again,
    # once; the page says so, or that one with a second step makes a new shared folders password
    back = bool(typed) and moved_in.smb_at_sign_in(user["username"], typed)
    shares_note = "back" if back else smb_after_move.note_for(user)
    ip = _client_ip(request)
    ua = request.headers.get("user-agent", "")
    from backend.services import known_devices

    previous = known_devices.previous_signin(user["id"])  # before this one is logged
    marks: dict[str, Any] = {"stepped_at": time.time() if method in box_session.SECOND_STEPS else 0.0}
    if box:
        remember_me = False
        marks.update(ttl=box_session.SECS, from_box=box["id"])
    token = create_session(user["username"], is_remembered=remember_me, ip=ip, user_agent=ua, **marks)
    # after the session exists, so the record names it: "Sign out this device" ends that one session,
    # never every session of the same kind of device (a first run counts this device as known itself)
    known_devices.signed_in(user, ip, ua, method, session=hashlib.sha256(token.encode("utf-8")).hexdigest())
    record_successful_login(user["id"], ip)
    from backend.hardware.screen import note_activity

    note_activity()  # a sign-in brings the front screen back when it was off for being idle

    log_security_event(
        "auth.login.success",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=ip,
        actor_user_agent=ua,
        details={
            "method": method,
            **({"helper": True} if helper_access.is_helper(user) else {}),
            **({"from_box": box["name"], "from_fingerprint": box["fingerprint"]} if box else {}),
        },
    )
    logger.info("Successful login for '%s' from %s via %s.", user["username"], ip, method)
    if helper_access.is_helper(user):
        from backend.services import helper_accounts

        helper_accounts.tell_admins_signed_in(user, ip)  # one notice to the administrators (mkt-g)

    is_def_pwd = is_using_default_password()
    must_change = bool(user.get("must_change_password")) or is_def_pwd
    response_data = {
        "status": "ok",
        "token": token,
        # the page keeps it and sends it with every call: the cookie alone is refused (ADR 0025)
        "page_key": page_key.for_session(token),
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role_id"],
            "role_id": user["role_id"],
            "role_name": user.get("role_name", "User"),
            "scopes": user.get("scopes", []),
            "mfa_enabled": bool(user.get("mfa_enabled")),
            "idp_type": user.get("idp_type", "local"),
            "must_change_password": must_change,
            "avatar_url": user.get("avatar_url", ""),
            "home_directory": user.get("home_directory", ""),
            # the person's own settings, so their desktop is put back before it is drawn
            "preferences": user.get("preferences") or {},
        },
        "must_change_password": must_change,
        "is_default_password": is_def_pwd,
        # the person's own "choose your password" (SET-19), apart from the built-in account's default
        "choose_own_password": bool(user.get("must_change_password")),
        "mfa_setup_required": mfa_policy.account_needs_setup(user),
        # when and from what the account was last signed in: the page says it (someone else's sign-in shows)
        "previous_signin": previous,
        "shares_note": shares_note,
    }
    response = JSONResponse(content=response_data)

    ttl = box_session.SECS if box else 30 * 86400 if remember_me else config.SESSION_TTL
    from backend.auth import request_is_https

    is_https = request_is_https(request)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return response


# ==============================================================================
# Authentication Endpoints
# ==============================================================================


def _password_was_right(user: dict, password: str, ip: str, target_username: str, second_step: bool) -> None:
    """The password was right: the failures counted against this address end (with a second step
    to come, only once that step is passed too), and a network password Samba did not take is
    handed over again (not for two-step or directory accounts, nor while a first-time password
    must be changed)."""
    if not second_step:
        _clear_failures(ip)
        _clear_failures(f"user:{target_username}@{ip}")
    # a code or a passkey: SMB has a password of its own (SEC-28, OS10-SEC-5)
    if user.get("idp_type") != "ldap" and not second_step and not user.get("must_change_password"):
        _hand_password_to_samba_again(user["username"], password)


def _hand_password_to_samba_again(username: str, password: str) -> None:
    """Samba did not take this person's password when it was set, or it is the first sign-in since
    Kiboto started: the one just typed, and found right, is handed over, in the background so
    signing in does not wait for it (#71)."""
    from backend.services import samba_engine

    if not samba_engine.needs_password(username):
        return

    def again() -> None:
        if samba_engine.get_samba_engine().sync_samba_user(username=username, password=password):
            logger.info("[Samba] the network password of %s was handed over at sign-in", username)

    threading.Thread(target=again, name="SambaAgain", daemon=True).start()


def _inline_second_step(
    user: dict[str, Any], req: LoginRequest, request: Request, ip: str, target_username: str
) -> JSONResponse:
    """The code or recovery code sent with the password. A wrong one counts against the address and
    the account, as at the second step (NSEC-14); only a right one clears the address counters."""
    user_mfa = get_user_mfa(user["id"])
    mfa_ok = False
    method = "totp"
    if req.mfa_code and user_mfa and user_mfa.get("mfa_secret"):
        mfa_ok = verify_totp_code(user_mfa["mfa_secret"], req.mfa_code, user_id=user["id"])
    if not mfa_ok and req.recovery_code:
        mfa_ok = consume_user_recovery_code(user["id"], req.recovery_code)
        method = "recovery_code"
    if not mfa_ok:
        _register_failure(ip)
        _register_failure(f"user:{target_username}@{ip}")
        _register_failure(f"account:{target_username}", from_home=_from_home(request))
        log_security_event(
            "auth.mfa.failure",
            "failure",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=ip,
            details={"reason": "invalid_code"},
        )
        return error_response(401, "Invalid verification code or recovery code.", error="invalid_mfa_code")
    _clear_failures(ip)
    _clear_failures(f"user:{target_username}@{ip}")
    return _build_session_response(user, req.remember_me, request, method=method)


@router.post("/auth/login")
def login(req: LoginRequest, request: Request):
    ip = _client_ip(request)

    # 0. Handle direct MFA token challenge completion
    if req.mfa_token:
        challenge_req = MfaChallengeRequest(
            mfa_token=req.mfa_token,
            mfa_code=req.mfa_code,
            recovery_code=req.recovery_code,
        )
        return mfa_challenge(challenge_req, request)

    username = (req.username or "").strip().lower()
    target_username = username or (getattr(config, "ADMIN_USERNAME", "admin") or "admin").lower()

    # Rate limit check on both IP and targeted username
    remaining_ip = _lockout_remaining(ip)
    if remaining_ip > 0:
        return _rate_limited(remaining_ip)

    # 1. Lookup user in SQLite
    user = get_user_by_username(target_username)
    user_key, account_key = _failure_keys(target_username, bool(user), ip)

    remaining_user = _lockout_remaining(user_key)
    if remaining_user > 0:
        return _rate_limited(remaining_user)
    home = _from_home(request)
    remaining_account = _lockout_remaining(account_key, home)
    if remaining_account > 0:
        return _rate_limited(remaining_account)

    # 2. Verify password (against user's stored hash or fallback to config.STORED_PASSWORD_HASH for admin/legacy tests)
    ok = False
    is_ldap_user = bool(user and user.get("idp_type") == "ldap")
    if user and user.get("password_hash") and not is_ldap_user:
        ok = verify_password(req.password, user["password_hash"])

    # the first-time code may be typed in small letters, or without its dashes
    if not ok and user and user.get("password_hash") and user.get("must_change_password"):
        from backend import first_run

        typed = first_run.tidy(req.password)
        if typed != req.password and first_run.waiting():
            ok = verify_password(typed, user["password_hash"])

    # Directory accounts (and new names) check against LDAP / Active Directory (M6)
    if not ok and (not user or is_ldap_user):
        from backend.services import ldap_auth

        if ldap_auth.enabled():
            try:
                ldap_user = ldap_auth.login(target_username, req.password)
            except ldap_auth.LdapError as e:
                logger.warning(f"[LDAP] {e}")
                ldap_user = None
            if ldap_user:
                ok, user = True, ldap_user

    if not ok and not user:
        # Same work as a real check, so the response time doesn't tell which names exist.
        verify_password(req.password, _dummy_hash())

    if not ok or not user:
        _register_failure(ip, is_ip=True)
        _register_failure(user_key, is_ip=False)
        _register_failure(account_key, from_home=home)
        # a name with no account may be a password typed in the wrong field: not kept, nor sent to
        # syslog (OS9-UI-23g)
        named = target_username if user else NO_SUCH_ACCOUNT
        log_security_event(
            "auth.login.failure",
            "failure",
            actor_id=user["id"] if user else None,  # the person sees it in My activity (UI-11)
            actor_username=named,
            actor_ip=ip,
            actor_user_agent=request.headers.get("user-agent", ""),
            details={"reason": "invalid_credentials"},
        )
        logger.warning("Failed login attempt for '%s' from %s.", named, ip)
        return error_response(401, "Invalid username or password.", error="invalid_credentials")

    # 3. Check user active status
    if user.get("status") != "active":
        log_security_event(
            "auth.login.blocked",
            "blocked",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=ip,
            details={"status": user.get("status")},
        )
        return error_response(403, "Account is disabled or locked.", error="account_disabled")

    from backend.services import passkeys

    has_passkey = passkeys.has_passkeys(user["id"])
    _password_was_right(user, req.password, ip, target_username, bool(user.get("mfa_enabled")) or has_passkey)

    # 4. Transparent zero-downtime hash upgrade to modern Argon2id (never for directory accounts:
    # their password must not be stored here)
    admin_login = _is_builtin_admin(user)
    if user.get("idp_type") != "ldap" and needs_rehash(user.get("password_hash", "")):
        try:
            update_user_password(user["id"], req.password, same_password=True)
            if admin_login:
                refreshed = get_user_by_id(user["id"]) or {}
                config.STORED_PASSWORD_HASH = refreshed.get("password_hash") or config.STORED_PASSWORD_HASH
            logger.info("Transparently upgraded password hash for '%s' to modern Argon2id.", target_username)
        except Exception as e:
            logger.warning(f"Failed to upgrade password hash for '{target_username}': {e}")

    # 5. Check Multi-Factor Authentication (MFA / 2FA): a code, or a passkey as the second step (RES-3)
    if bool(user.get("mfa_enabled")) or has_passkey:
        # If user passed MFA code or recovery code directly with credentials
        if req.mfa_code or req.recovery_code:
            return _inline_second_step(user, req, request, ip, target_username)

        # Issue intermediate MFA token
        mfa_tok = create_mfa_token(user["id"], user["username"], req.remember_me)
        return JSONResponse(
            content={
                "status": "mfa_required",
                "mfa_token": mfa_tok,
                "code": bool(user.get("mfa_enabled")),
                "passkey": has_passkey,
                "user_id": user["id"],
                "username": user["username"],
            }
        )

    # 6. MFA not required, issue full session (moved from another install: the password opens the shares again)
    return _build_session_response(user, req.remember_me, request, method="password", typed=req.password)


@router.post("/auth/mfa/challenge")
def mfa_challenge(req: MfaChallengeRequest, request: Request):
    ip = _client_ip(request)
    remaining_ip = _lockout_remaining(ip)
    if remaining_ip > 0:
        return _rate_limited(remaining_ip)

    token_data = verify_mfa_token(req.mfa_token)
    if not token_data:
        return error_response(401, "Invalid or expired MFA session. Please log in again.", error="invalid_mfa_token")

    target_username = token_data.get("u", "")
    remaining_user = _lockout_remaining(f"user:{target_username}@{ip}")
    if remaining_user > 0:
        return _rate_limited(remaining_user)
    # codes guessed from many addresses count against the account too, as passwords do (NSEC-14)
    home = _from_home(request)
    remaining_account = _lockout_remaining(f"account:{target_username}", home)
    if remaining_account > 0:
        return _rate_limited(remaining_account)

    user = get_user_by_id(token_data.get("uid", ""))
    if not user or user.get("status") != "active":
        return error_response(403, "Account is disabled or locked.", error="account_disabled")

    user_mfa = get_user_mfa(user["id"])
    mfa_ok = False
    method = "totp"
    code = req.mfa_code or req.code
    if code and user_mfa and user_mfa.get("mfa_secret"):
        mfa_ok = verify_totp_code(user_mfa["mfa_secret"], code, user_id=user["id"])
    if not mfa_ok and req.recovery_code:
        mfa_ok = consume_user_recovery_code(user["id"], req.recovery_code)
        method = "recovery_code"
    if not mfa_ok and code and not req.recovery_code and not code.strip().isdigit():
        # UX-20: a recovery code typed into the code field still works, in any language
        mfa_ok = consume_user_recovery_code(user["id"], code.strip())
        method = "recovery_code"

    if not mfa_ok:
        _register_failure(ip)
        _register_failure(f"user:{target_username}@{ip}")
        _register_failure(f"account:{target_username}", from_home=home)
        log_security_event(
            "auth.mfa.failure",
            "failure",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=ip,
            details={"reason": "invalid_code"},
        )
        return error_response(401, "Invalid verification code or recovery code.", error="invalid_mfa_code")

    _clear_failures(ip)
    _clear_failures(f"user:{target_username}@{ip}")
    return _build_session_response(user, token_data.get("rm", False), request, method=method)


_MFA_SESSION_ONLY = "Two-factor settings can only be changed while signed in to Kiboto."


@router.post("/auth/mfa/setup")
def setup_mfa(request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if not _is_person_session(user):
        return error_response(403, _MFA_SESSION_ONLY, error="session_required")

    secret = generate_totp_secret()
    recovery_codes = generate_recovery_codes()
    issuer_name = getattr(config, "NAS_NAME", "Kiboto") or "Kiboto"
    otpauth_uri = get_otpauth_uri(user["username"], secret, issuer=issuer_name)
    qr_svg = generate_qr_svg(otpauth_uri)

    return {
        "status": "ok",
        "secret": secret,
        "totp_secret": secret,
        "otpauth_uri": otpauth_uri,
        "qr_svg": qr_svg,
        "recovery_codes": recovery_codes,
    }


def _end_open_drives(username: str) -> None:
    """Two-factor on: the account password no longer opens the shared folders, but Samba only refuses
    new sessions, so an open mapped drive kept using it. Its open sessions end, as at the first
    passkey (api/passkeys._own_smb_password), and the drive asks for the shared folders' own
    password. Not while tests run: the test machine's own Samba is left alone, as users_db's
    sign-in hook leaves its SFTP and WebDAV."""
    if _testing():
        return
    from backend.services import smb_sessions

    smb_sessions.close_person(username, password_replaced=True)


@router.post("/auth/mfa/enable")
async def enable_mfa(data: MfaEnableRequest, request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if not _is_person_session(user):
        return error_response(403, _MFA_SESSION_ONLY, error="session_required")

    # Re-authenticate: a stolen session alone must not be able to enrol or replace the second factor.
    lock_key = f"mfa:{user['id']}"
    wait = _lockout_remaining(lock_key)
    if wait > 0:
        return _rate_limited(wait)
    if user.get("idp_type") == "oidc" and not user.get("password_hash"):
        return error_response(
            403, "This account signs in through your identity provider; set up two-factor there.", error="idp_account"
        )
    if not await _verify_current_password(user, data.current_password):
        _register_failure(lock_key, is_ip=False)
        return error_response(403, "Enter your current password to set up two-factor.", error="invalid_credentials")
    existing = get_user_mfa(user["id"])
    if existing and existing.get("mfa_enabled"):
        replaced_ok = bool(
            data.current_code
            and existing.get("mfa_secret")
            and verify_totp_code(existing["mfa_secret"], data.current_code, user_id=user["id"])
        )
        if not replaced_ok:
            _register_failure(lock_key, is_ip=False)
            return error_response(
                403, "Enter a code from your current authenticator app to replace it.", error="invalid_credentials"
            )
    _clear_failures(lock_key)

    if not verify_totp_code(data.secret, data.code):
        return error_response(400, "Invalid verification code. Please check your authenticator app and try again.")

    rec_codes = data.recovery_codes or generate_recovery_codes()
    hashed_codes = [hash_recovery_code(c) for c in rec_codes]
    refused = await run_in_threadpool(
        _root_copy_of_second_step,
        "on",
        user["id"],
        secret=data.secret,
        codes=hashed_codes,
        code=data.code,
        current_code=data.current_code,
        password=data.current_password,
    )
    if refused is not None:
        return refused

    ok = enable_user_mfa(user["id"], data.secret, hashed_codes)
    mfa_policy.forget(user["id"])
    if not ok:
        return error_response(500, "Failed to enable two-factor authentication.")
    from backend.users_db import seal_smb_for_two_factor

    seal_smb_for_two_factor(user["id"])  # SMB needs its own password from now on (SEC-28)
    await run_in_threadpool(_end_open_drives, user["username"])

    log_security_event(
        "auth.mfa.enabled",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=_client_ip(request),
    )
    return {
        "status": "ok",
        "message": "Two-factor authentication enabled successfully.",
        "recovery_codes": rec_codes,
    }


class PrivateFolderPass(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    current_password: str = Field(default="", max_length=256)


@router.post(
    "/auth/private-folder-pass", dependencies=[Depends(require_scope("superadmin", "storage:admin", "shares:manage"))]
)
async def open_private_folder(data: PrivateFolderPass, request: Request):
    """An administrator opens another person's private folder with their own password (FM-25a): it
    stays open for that person's folder in this browser session for private_pass.GRACE_SECONDS.
    Every entry is written to the security log: who, whose folder, when; a wrong one too."""
    from backend.services import private_pass

    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if not _is_person_session(user):
        return error_response(403, "Only a person signed in to Kiboto can do this.", error="session_required")
    principal = get_current_principal(request)
    owner = private_pass.others_owner(data.path, principal)
    if not owner:
        return error_response(400, "That is not another person's private folder.", error="not_private")
    if private_pass.proxy_signed_in(principal):  # no Kiboto session to keep it open in (FM-6)
        raise private_pass.refusal(owner, data.path, principal)
    lock_key = f"private-pass:{user['id']}"
    wait = _lockout_remaining(lock_key)
    if wait > 0:
        return _rate_limited(wait)
    ip = _client_ip(request)
    if not await _verify_current_password(user, data.current_password):
        _register_failure(lock_key, is_ip=False)
        log_security_event(
            "files.private_folder.refused",
            "failure",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=ip,
            details={"owner": owner},
        )
        return error_response(403, "Enter your own password to open it.", error="invalid_credentials")
    _clear_failures(lock_key)
    until = private_pass.grant(principal, owner)
    log_security_event(
        "files.private_folder.opened",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=ip,
        details={"owner": owner, "minutes": private_pass.GRACE_SECONDS // 60},
    )
    return {"status": "ok", "owner": owner, "until": until, "minutes": private_pass.GRACE_SECONDS // 60}


class SmbPasswordRequest(BaseModel):
    current_password: str = ""


@router.post("/auth/me/smb-password")
async def new_smb_password(data: SmbPasswordRequest, request: Request):
    """A password for the network shares only, shown once (B11, SEC-28): with two-factor sign-in
    on, the account password no longer opens SMB, which can't ask for a code."""
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if not _is_person_session(user):
        return error_response(403, "Make a network share password while signed in to Kiboto.", error="session_required")
    lock_key = f"smbpw:{user['id']}"
    wait = _lockout_remaining(lock_key)
    if wait > 0:
        return _rate_limited(wait)
    if not await _verify_current_password(user, data.current_password):
        _register_failure(lock_key, is_ip=False)
        return error_response(403, "Enter your current password.", error="invalid_credentials")
    _clear_failures(lock_key)
    from backend.users_db import smb_has_own_password

    if not smb_has_own_password({**user, "mfa_enabled": (get_user_mfa(user["id"]) or {}).get("mfa_enabled")}):
        return error_response(400, "Your account password already opens the network shares.", error="not_needed")
    from backend.users_db import set_smb_password

    password = await run_in_threadpool(set_smb_password, user["id"])
    if not password:
        return error_response(
            503, "The network share service didn't take the password. Try again later.", error="smb_unavailable"
        )
    log_security_event(
        "auth.smb_password",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=_client_ip(request),
    )
    return {"username": user["username"], "password": password}


def _root_copy_of_second_step(change: str, user_id: str, **kw: Any):
    """The change in the root service's own copy first, on Kiboto OS (OS9-DOOR-25): an error
    response when it was not taken (nothing changes then), else None."""
    from backend.services import admin_second_steps

    try:
        admin_second_steps.record(change, user_id, **kw)
    except PermissionError as e:
        return error_response(403, str(e), error="invalid_credentials")
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Auth] The root service did not record a two-factor change: %s", e)
        return error_response(
            503, "The root service did not take the change, so nothing changed. Try again.", error="door_refused"
        )
    return None


@router.post("/auth/mfa/disable")
def disable_mfa(data: MfaDisableRequest, request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if not _is_person_session(user):
        return error_response(403, _MFA_SESSION_ONLY, error="session_required")

    user_mfa = get_user_mfa(user["id"])
    if not user_mfa or not user_mfa.get("mfa_enabled"):
        return {"status": "ok", "message": "Two-factor authentication is already disabled."}

    # SEC-27: the password AND a current code (or a recovery code), with a lockout, so a
    # stolen session can neither guess its way to removing two-factor nor test passwords here
    lock_key = f"mfa-off:{user['id']}"
    wait = _lockout_remaining(lock_key)
    if wait > 0:
        return _rate_limited(wait)
    code = (data.code or "").strip()
    valid = bool(data.password) and verify_password(data.password or "", user.get("password_hash", ""))
    if valid:
        valid = bool(code) and (
            (bool(user_mfa.get("mfa_secret")) and verify_totp_code(user_mfa["mfa_secret"], code, user_id=user["id"]))
            or consume_user_recovery_code(user["id"], code)
        )

    if not valid:
        _register_failure(lock_key, is_ip=False)
        log_security_event(
            "auth.mfa.disable_failed",
            "failure",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=_client_ip(request),
        )
        # 403, not 401: the app reads a 401 as "your session ended", showed the sign-in screen and
        # sent the same wrong request again after signing in (SET-10)
        return error_response(
            403,
            "To turn off two-factor sign-in, enter your password and a current code or a recovery code.",
            error="invalid_credentials",
        )
    _clear_failures(lock_key)
    refused = _root_copy_of_second_step("off", user["id"], code=code, password=data.password or "")
    if refused is not None:
        return refused

    ok = disable_user_mfa(user["id"])
    mfa_policy.forget(user["id"])
    if not ok:
        return error_response(500, "Failed to disable two-factor authentication.")

    log_security_event(
        "auth.mfa.disabled",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=_client_ip(request),
    )
    try:  # visible to the admins in the event log
        from backend.state import add_event, event_text

        add_event(
            "warning",
            "Two-factor sign-in turned off",
            f"{user['username']} turned off two-factor sign-in.",
            event_text("two_factor_off", user=user["username"]),
        )
    except Exception:
        logger.debug("backend.api.auth.disable_mfa: event not recorded", exc_info=True)
    return {"status": "ok", "message": "Two-factor authentication disabled successfully."}


@router.get("/auth/mfa/status")
def get_mfa_status(request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    user_mfa = get_user_mfa(user["id"])
    from backend.users_db import smb_has_own_password

    mfa_on = bool(user_mfa.get("mfa_enabled")) if user_mfa else False
    return {
        "mfa_enabled": mfa_on,
        "recovery_codes_count": user_mfa.get("recovery_codes_count", 0) if user_mfa else 0,
        # a code or a passkey: the shared folders have a password of their own (SEC-28, OS10-SEC-5)
        "smb_own_password": smb_has_own_password({**user, "mfa_enabled": mfa_on}),
    }


@router.post("/auth/logout")
def logout(request: Request):
    token = extract_token(request)
    if token:
        sess = get_current_session(token)
        if sess:
            log_security_event(
                "auth.logout",
                "success",
                actor_id=sess.get("user_id"),
                actor_username=sess.get("username"),
                actor_ip=_client_ip(request),
            )
        revoke_session(token)

    response = JSONResponse(content={"status": "ok"})
    response.delete_cookie(key=SESSION_COOKIE, path="/")
    response.delete_cookie(key=legacy_names.OLD_SESSION_COOKIE, path="/")
    return response


# Stream Tickets (Single-Use, Short-Lived SSE/WebSocket tickets to prevent token leakage in query strings)
from backend.tickets import (  # noqa: E402,F401  (moved out of the API layer, ARCH-2)
    STREAM_TICKETS as _STREAM_TICKETS,
)
from backend.tickets import (
    STREAM_TICKETS_LOCK as _STREAM_TICKETS_LOCK,
)
from backend.tickets import (
    create_stream_ticket,
    validate_and_consume_stream_ticket,
)


def _session_created(request: Request) -> float | None:
    """When this request's sign-in session began: names the browser session (private_pass)."""
    sess = getattr(request.state, "session", None)
    if not sess:
        token = extract_token(request)
        sess = get_current_session(token) if token else None
    return (sess or {}).get("created_at") or None


@router.post("/auth/ticket")
def request_stream_ticket(request: Request):
    """Generate a single-use, 60-second ticket for SSE or WebSocket connections."""
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    if user.get("is_stream_ticket") or user.get("is_console_ticket"):
        return error_response(403, "A ticket cannot be used to get another ticket.", error="forbidden")

    ticket = create_stream_ticket(
        user_id=user["id"],
        username=user["username"],
        scopes=user.get("scopes", []),
        role_id=user.get("role_id", "share_user"),
        folders=user.get("folders") or [],
        token_id=user.get("token_id", ""),
        api_token=bool(user.get("is_api_token")),  # still an API token's ticket (OS9-10)
        session_created=None if user.get("is_api_token") else _session_created(request),
        source_token=extract_token(request) or "",
    )
    return {"status": "ok", "ticket": ticket, "expires_in": 60}


class ConfirmationTokenRequest(BaseModel):
    action: str
    target: str = ""


@router.post("/confirmations")
def create_confirmation_token(
    req: ConfirmationTokenRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Issues a single-use token for one destructive action (see backend/confirmations.py)."""
    from backend.confirmations import ACTIONS, PERSON_ONLY, TOKEN_TTL_SECS, issue

    if req.action in PERSON_ONLY:
        refuse_unless_person(principal)
    try:
        token = issue(principal, req.action, req.target)
    except ValueError as e:
        return error_response(400, str(e), error="bad_action")
    summary = ACTIONS[req.action].format(target=req.target or "").strip()
    return {"token": token, "expires_in": TOKEN_TTL_SECS, "summary": summary}


FAMILY_ROLES = ("kid", "guest", "share_user")


def advanced_for(user: dict[str, Any]) -> bool:
    """Whether Advanced is on for this person (B11, UX-23): their own choice once made; else off
    for family roles and for accounts made since B11, on for accounts that already had it all."""
    prefs = user.get("preferences") or {}
    if isinstance(prefs.get("advanced"), bool):
        return prefs["advanced"]
    if user.get("role_id") in FAMILY_ROLES:
        return False
    from backend.services.install_defaults import upgraded_at

    since = upgraded_at()
    return bool(since and float(user.get("created_at") or 0) < since)


class LookPreference(BaseModel):
    """The person's look (APP-B): it follows their account to every device."""

    mode: Literal["dark", "light", "auto", "sun"] = "dark"  # sun: light from sunrise to sunset (APP-D)
    theme: Literal[
        "lagoon",
        "fjord",
        "moss",
        "heather",
        "canyon",
        "coral",
        "dune",
        "indigo",
        "slate",
        "classic",
        "paper",
        "alloy",
        "snow",
        "bloom",
        "tide",
        "ember",
        "iris",
        "grove",
        "eclipse",
        "terracotta",
        "fern",
        "flax",
    ] = "lagoon"
    tint: float = Field(default=0, ge=0, le=1)  # 0 = Subtle, 1 = Strong
    trueBlack: bool = False  # noqa: N815 (the browser's own name for it)
    accent: str = Field(default="", pattern=r"^(#[0-9a-fA-F]{6})?$")  # '' = the theme's own colour
    wallpaperAccent: bool = False  # noqa: N815 (APP-D: the accent follows the wallpaper)


class FilesView(BaseModel):
    """How the person sees the File Explorer (SET-28 Files 4): it follows them to every device."""

    view: Literal["list", "compact", "icon", "column"] = "list"  # column: desktops only (ADR 0022)
    sort: Literal["name", "size", "type", "mtime"] = "name"
    sort_dir: Literal["asc", "desc"] = "asc"
    hidden: bool = False  # show hidden files (names starting with a dot)
    # filesui-b: one click opens an item (a mouse; touch always opens on a tap); off = click selects
    one_click: bool = False
    # ask before an item goes to the bin; off = it goes at once, with Undo in the toast
    ask_bin: bool = False
    # the icon view's picture size in pixels (the View menu's slider)
    icon_size: int = Field(default=110, ge=72, le=200)
    # filesui-c, Files' Settings › For me: where a new window starts, whether its tabs come back,
    # pictures of files (only from awake drives, or none), and what a copy, move or upload does when
    # a name is taken (ask, or the same answer each time)
    start: Literal["home", "last"] = "home"
    reopen_tabs: bool = True
    thumbs: Literal["awake", "always", "never"] = "awake"  # always: may wake a sleeping drive (filescv-c)
    conflict: Literal["ask", "keep_both", "skip"] = "ask"
    # filescv-c: a folder of mostly pictures opens in icons (on unless the person turned it off); name endings shown (.jpg); dates as
    # "Today 14:03" or "9 Dec 2026"; no picture for files over thumb_max_mb (0: any size); folder
    # sizes as a size (from awake drives), a number of items, or none; ask before a rename changes an
    # ending (on unless turned off); what a drag onto another drive does
    photo_grid: bool = True
    endings: bool = True
    dates: Literal["relative", "date"] = "relative"
    thumb_max_mb: Literal[0, 20, 100, 500] = 0
    folder_sizes: Literal["size", "items", "off"] = "size"
    warn_ending: bool = True
    drag_other: Literal["copy", "move", "ask"] = "copy"
    # ftree-1: a tree of folders under the places in Files' sidebar (never on a phone); off until turned on
    folder_tree: bool = False
    # fmside-1: the sidebar's sections the person folded (System starts folded) and the folders of the tree
    # they opened, opened again on their next visit (paths only; each is listed with the usual checks)
    side_folded: list[Literal["pinned", "shared", "views", "drives", "cloud", "system"]] = Field(
        default_factory=lambda: ["system"], max_length=6
    )
    tree_open: list[str] = Field(default_factory=list, max_length=60)

    @field_validator("side_folded")
    @classmethod
    def _each_section_once(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("tree_open")
    @classmethod
    def _folder_paths(cls, v: list[str]) -> list[str]:
        out = []
        for p in v:
            clean = str(p or "")
            if not clean.startswith("/") or len(clean) > 1024 or ".." in clean.split("/") or "\x00" in clean:
                raise ValueError("Each open folder is a full path.")
            clean = clean.rstrip("/") or "/"
            if clean not in out:
                out.append(clean)
        return out


SIGNINS_OK_MAX = 40


class ActivityPrefs(BaseModel):
    """Activity's "For me" settings (Activity → Settings), on every device."""

    open: Literal["mine", "household"] = Field(default="mine", description="The view Activity opens on.")
    times: Literal["friendly", "exact"] = Field(
        default="friendly", description='Times as "2 hours ago" today, or exact.'
    )
    # what the person marked "This was me" in Needs a look (keys from GET /api/activity/mine/attention)
    ok: list[str] = Field(default_factory=list, max_length=SIGNINS_OK_MAX)

    @field_validator("ok")
    @classmethod
    def _short_keys(cls, v: list[str]) -> list[str]:
        return [str(k)[:40] for k in v]


class DrivePrefs(BaseModel):
    """Drive Health's "For me" settings (Drive Health → Settings, drivecv-b), on every device."""

    unit: Literal["c", "f"] = Field(default="c", description="Temperatures in °C or °F.")
    technical: bool = Field(default=False, description="A drive's Technical details open by themselves.")
    range: Literal[1, 30, 90, 365] = Field(default=1, description="The days a drive's charts start with.")


class KibPrefs(BaseModel):
    """Kib's "For me" settings (Kib → Settings, kibcv-a), on every device."""

    web_new_chats: bool = Field(default=False, description="Web on in every new chat (kids and guests never).")
    sources: bool = Field(default=True, description="Show the sources under Kib's answers.")
    keep_days: Literal[7, 30, 90, 180, 365] = Field(
        default=90, description="Delete chats not used for this many days (never past the household's limit)."
    )
    buddy: bool = Field(default=True, description="Kib's little helper in a corner of the desktop.")
    start_search: bool = Field(default=True, description="A question typed in Start's search goes to Kib.")
    own_files: bool = Field(default=True, description="Kib reads the person's own files for their answers.")
    skip: list[str] = Field(default_factory=list, max_length=40, description="Own folders Kib leaves out.")
    immich_search: bool = Field(
        default=True, description="Photo searches in Kib also show the person's own Immich photos when connected."
    )
    paperwork: bool = Field(
        default=False, description="Kib's Paperwork view: bills, receipts, contracts and statements it found."
    )
    style: Literal[
        "neo-flat",
        "monoline-cad",
        "pure-visor",
        "swiss-flat",
        "pixel-oled",
        "ink-paper",
        "anodized-glass",
        "liquid-glass",
        "matte-ceramic",
        "obsidian-carbon",
        "soft-vinyl",
        "holo-prism",
    ] = Field(default="neo-flat", description="Visual style of Kib on the desktop.")
    season: Literal[
        "auto",
        "off",
        "winter",
        "newyear",
        "valentine",
        "spring",
        "summer",
        "halloween",
        "autumn",
    ] = Field(default="auto", description="Seasonal outfit mode for Kib on the desktop.")

    @field_validator("skip")
    @classmethod
    def _plain_folders(cls, v: list[str]) -> list[str]:
        out = []
        for name in v:
            clean = str(name or "").strip().strip("/")[:200]
            if clean and ".." not in clean.split("/") and clean not in out:
                out.append(clean)
        return out


class UploadPrefs(BaseModel):
    """Uploads from the phone (ADR 0023): sort photos into year/month folders by the date taken."""

    sort_by_date: bool = False


_LANG = r"^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?$"


class PlayerPrefs(BaseModel):
    """The video player's settings (Videos P1-9): they follow the person to every device. Each
    file's subtitle timing stays in the browser."""

    subSize: Literal["s", "m", "l", "xl"] | None = None  # noqa: N815 (the player's own names)
    subBg: Literal["shadow", "box", "none"] | None = None  # noqa: N815
    subPos: Literal["bottom", "raised", "top"] | None = None  # noqa: N815
    # audio language -> subtitle language or "off"
    subsByAudio: dict[str, str] | None = Field(default=None, max_length=40)  # noqa: N815
    subsLang: str | None = Field(default=None, max_length=16)  # noqa: N815
    audioLang: str | None = Field(default=None, pattern=_LANG)  # noqa: N815
    quality: Literal["original", "1080", "720", "phone"] | None = None
    surround: bool | None = None
    night: bool | None = None  # night mode: loud scenes quieter, voices clearer
    # styled (ASS/SSA) tracks drawn as the film made them, or as plain words in the person's own look
    subStyle: Literal["made", "mine"] | None = None  # noqa: N815
    autoSkip: bool | None = None  # noqa: N815 (skip a known intro without pressing Skip intro)
    allAudio: bool | None = None  # noqa: N815 (all audio tracks in one stream: the sound switches at once)
    volume: float | None = Field(default=None, ge=0, le=1)
    speed: float | None = Field(default=None, ge=0.25, le=4)

    @field_validator("subsByAudio")
    @classmethod
    def _short_names(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v and any(len(k) > 16 or len(x) > 16 for k, x in v.items()):
            raise ValueError("A language name is too long.")
        return v


class VideosView(BaseModel):
    """How the person sorts and filters the Videos sections (P1-4), how big their tiles are, and
    whether unwatched episodes hide their pictures and plots (Hide spoilers, off unless turned on)."""

    sort: Literal["added", "name", "year", "rating", "watched"] = "added"
    show: Literal["all", "unwatched", "started", "watched"] = "all"
    density: Literal["comfortable", "compact"] = "comfortable"
    spoilers: bool = False


_HHMM = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


class NotifRow(BaseModel):
    """One row of the Notification Center's For me table: where an app's news reaches the person."""

    bell: bool = True
    phone: bool = True
    email: bool = False


class NotifQuiet(BaseModel):
    """Quiet hours (off unless turned on): phone and e-mail wait; urgent alerts still come."""

    on: bool = False
    start: str = Field(default="22:00", pattern=_HHMM)
    end: str = Field(default="07:00", pattern=_HHMM)
    days: Literal["every", "school"] = "every"
    # "Quiet now" in the panel: quiet until this moment (seconds), whether or not quiet hours are on
    until: float = Field(default=0, ge=0, le=4e10)


class NotifPrefs(BaseModel):
    """The person's own notification choices (Notification Center › Settings › For me, notifcv-a)."""

    apps: dict[str, NotifRow] = Field(default_factory=dict, max_length=16)
    quiet: NotifQuiet = Field(default_factory=NotifQuiet)
    summary: Literal["each", "daily"] = Field(default="each", description="Each alert as it happens, or one a day.")
    lang: Literal["", "en", "de", "es", "fr", "zh"] = Field(default="", description='"" writes in their own language.')
    summary_hour: int = Field(default=8, ge=0, le=23, description="The hour the daily summary goes out (their zone).")
    tz: str = Field(default="", max_length=64, description="Their browser's time zone when they saved (or none).")
    # Files' own kinds ("files_shared", "files_upload"), each with its own ticks under the Files row
    kinds: dict[str, NotifRow] = Field(default_factory=dict, max_length=4)
    backup: Literal["all", "failed"] = Field(default="all", description="Backups that went well too, or failures only.")
    # bell entries put off by an older page ("Snooze"): taken and no longer read, silences.py has replaced it
    snooze: dict[str, float] = Field(default_factory=dict, max_length=60)

    @field_validator("apps")
    @classmethod
    def _known_apps(cls, v: dict[str, NotifRow]) -> dict[str, NotifRow]:
        from backend.services.notif_prefs import APPS

        unknown = [k for k in v if k not in APPS]
        if unknown:
            raise ValueError(f"Not an app of the Notification Center: {', '.join(unknown[:3])}")
        return v

    @field_validator("kinds")
    @classmethod
    def _known_kinds(cls, v: dict[str, NotifRow]) -> dict[str, NotifRow]:
        from backend.services.notif_prefs import SUBKINDS

        unknown = [k for k in v if k not in SUBKINDS]
        if unknown:
            raise ValueError(f"Not a kind of the Notification Center: {', '.join(unknown[:3])}")
        return v

    @field_validator("tz")
    @classmethod
    def _a_zone(cls, v: str) -> str:
        from backend.services.identity import known_timezone

        return v if not v or known_timezone(v) else ""

    @field_validator("snooze")
    @classmethod
    def _short_snooze_keys(cls, v: dict[str, float]) -> dict[str, float]:
        return {str(k)[:80]: float(x) for k, x in v.items()}


class MyPreferences(BaseModel):
    advanced: bool | None = None
    player: PlayerPrefs | None = None
    videos: VideosView | None = None
    files: FilesView | None = None
    uploads: UploadPrefs | None = None
    # File Explorer windows follow the folder they show (live folders, ADR 0019); on unless turned off
    files_live: bool | None = None
    # the Apps window's "Show Docker details" (SET-25, Apps decision 1)
    apps_details: bool | None = None
    # App Center's List or Cards, on every device the person signs in to (App Center → Settings)
    apps_view: Literal["table", "cards"] | None = None
    # which readings Performance's Over time chart opens on: the person's last choice, on every device
    perf_group: Literal["system", "disks", "network", "fans"] | None = None
    activity: ActivityPrefs | None = None
    drives: DrivePrefs | None = None
    kib: KibPrefs | None = None
    notif: NotifPrefs | None = None
    look: LookPreference | None = None
    # the person's own clock, on every device: "auto" (their browser's zone) or a zone name
    timezone: str | None = Field(default=None, max_length=64)
    clock_format: Literal["12", "24"] | None = None
    # the colour of the initial shown while the person has no picture ("" the theme's own; services/avatars.py)
    avatar_color: Literal["", "teal", "amber", "green", "blue", "coral", "gold", "violet", "slate"] | None = None
    # when the newest event-log entry the person has seen was reported: read marks follow the
    # account, not the browser (SET-13)
    events_seen: float | None = Field(default=None, ge=0, le=4e10)
    # read marks of single cards in the bell: what the entries are about (their `group`) -> the newest report
    # read. Merged into the saved ones, the later mark wins
    events_read: (
        dict[Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")], Annotated[float, Field(ge=0, le=4e10)]] | None
    ) = Field(
        default=None,
        max_length=100,
        description="Cards of the bell marked read: an entry's group to when its newest read report came in.",
    )
    # the person's desktop (dock, widgets and the weather place, glass, screen saver, icons...): each
    # setting as the browser stores it, so every browser and address shows the same desktop. Only the
    # names sent change; a name sent as null is forgotten. Names: backend/services/desktop_prefs.py
    desktop: dict[str, str | None] | None = Field(
        default=None,
        max_length=64,
        description="The person's desktop settings by their browser storage name; only the names sent change, null forgets one.",
    )

    @field_validator("desktop")
    @classmethod
    def _desktop_names(cls, v: dict[str, str | None] | None) -> dict[str, str | None] | None:
        from backend.services import desktop_prefs

        if v is None:
            return v
        unknown = desktop_prefs.unknown_keys(v)
        if unknown:
            raise ValueError(f"Not a desktop setting: {', '.join(unknown[:5])}")
        if desktop_prefs.size_of({k: x or "" for k, x in v.items()}) > desktop_prefs.DESKTOP_MAX_BYTES:
            raise ValueError("The desktop settings are too large.")
        return v


def _merge_desktop(prefs: dict[str, Any], changes: dict[str, Any]) -> JSONResponse | None:
    """Merges the desktop settings sent into the account's (only the names sent change)."""
    from backend.services import desktop_prefs

    if "desktop" not in changes:
        return None
    merged = desktop_prefs.merge(prefs.get("desktop"), changes["desktop"])
    if desktop_prefs.size_of(merged) > desktop_prefs.DESKTOP_MAX_BYTES:
        return error_response(400, "The desktop settings are too large to keep.", error="desktop_too_large")
    changes["desktop"] = merged
    return None


EVENTS_READ_MAX = 200


def _merge_events_read(prefs: dict[str, Any], changes: dict[str, Any]) -> None:
    """The bell's read marks, merged: two devices that each mark a card read do not undo each other, and
    "Mark all read" on one whose list is older takes nothing back.
    What "Mark all read" covers since is dropped, and at most the EVENTS_READ_MAX newest are kept."""
    if "events_read" not in changes and "events_seen" not in changes:
        return
    saved = prefs.get("events_read")
    marks: dict[str, float] = dict(saved) if isinstance(saved, dict) else {}
    now = time.time()  # a mark in the future would hide what is still to come
    for group, at in (changes.get("events_read") or {}).items():
        marks[group] = max(float(marks.get(group) or 0), min(float(at), now))
    seen = max(min(float(at or 0), now) for at in (prefs.get("events_seen"), changes.get("events_seen")))
    if "events_seen" in changes:
        changes["events_seen"] = seen
    newest = sorted(((at, group) for group, at in marks.items() if at > seen), reverse=True)[:EVENTS_READ_MAX]
    changes["events_read"] = {group: at for at, group in newest}


class MyPreferencesMinimalOut(BaseModel):
    ok: bool = True


class MyPreferencesOut(BaseModel):
    preferences: dict[str, Any]
    advanced: bool


@router.put("/auth/me/preferences", response_model=MyPreferencesOut | MyPreferencesMinimalOut)
def put_my_preferences(
    req: MyPreferences,
    request: Request,
    minimal: bool = Query(default=False),
) -> dict[str, Any] | JSONResponse:
    """The signed-in person's own settings (B11, UX-23); only the keys sent change."""
    from backend.users_db import edit_user_preferences

    user = _get_authenticated_user(request)
    if not user or not _is_person_session(user):
        return error_response(401, "Sign in as a person to change your settings.", error="unauthorized")
    changes = {k: v for k, v in req.model_dump().items() if v is not None}
    if "avatar_color" in changes and user.get("role_id") == "guest":  # a guest keeps the profile it was given
        return error_response(403, "A guest account can't change its profile.", error="guest")
    if "timezone" in changes:
        from backend.services.identity import known_timezone

        if changes["timezone"] != "auto" and not known_timezone(changes["timezone"]):
            return error_response(400, f"Unknown time zone: {changes['timezone']}", error="bad_timezone")
    # The theme, wallpaper and Kib save separately. The sign-in snapshot can predate another PUT.
    with edit_user_preferences(user["id"]) as prefs:
        if prefs is None:
            return error_response(401, "Sign in as a person to change your settings.", error="unauthorized")
        refused = _merge_desktop(prefs, changes)
        if refused is not None:
            return refused
        _merge_events_read(prefs, changes)
        if "activity" in changes:  # "This was me" on two devices: neither takes back what the other put away
            before = (prefs.get("activity") or {}).get("ok") or []
            mine = changes["activity"]["ok"]
            changes["activity"]["ok"] = [*mine, *(k for k in before if k not in mine)][:SIGNINS_OK_MAX]
        if req.kib is not None:
            raw_kib = prefs.get("kib")
            cur_kib: dict[str, Any] = raw_kib if isinstance(raw_kib, dict) else {}
            merged_kib = {**cur_kib, **req.kib.model_dump(exclude_unset=True)}
            validated = KibPrefs.model_validate(merged_kib).model_dump()
            # No explicit skin means follow the desktop collection. Preserve an explicit Neo-Flat.
            if "style" not in merged_kib:
                validated.pop("style", None)
            changes["kib"] = validated
        prefs.update(changes)
    if "events_seen" in changes:  # every entry marked read: a warning the front screen held lets go
        from backend.services.front_screen import mark_seen

        mark_seen(float(changes["events_seen"]))
    if "look" in changes:  # the front screen may show the first administrator's look
        from backend.services.front_screen import forget_look

        forget_look()
    prefer = (request.headers.get("prefer") or "").lower()
    if minimal or "return=minimal" in prefer:
        return {"ok": True}
    return {"preferences": prefs, "advanced": advanced_for({**user, "preferences": prefs})}


@router.get("/auth/me")
def get_current_user_profile(request: Request):
    user = _get_authenticated_user(request)
    is_def_pwd = is_using_default_password()
    if not user:
        # Fallback for internal LCD token or legacy session
        return {
            "id": "admin-00000000-0000-0000-0000-000000000001",
            "username": config.ADMIN_USERNAME or "admin",
            "display_name": "Administrator",
            "role": "superadmin",
            "role_id": "superadmin",
            "role_name": "SuperAdmin",
            "scopes": ["*"],
            "email": config.ADMIN_EMAIL,
            "status": "active",
            "mfa_enabled": False,
            "idp_type": "local",
            "must_change_password": is_def_pwd,
            "is_default_password": is_def_pwd,
            "preferences": {},
            "advanced": True,
            "ai": {"chat": True, "search": True},
        }
    if (getattr(request.state, "session", None) or {}).get("locked"):
        return _locked_profile(user, is_def_pwd)
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "email": user.get("email", ""),
        "role": user["role_id"],
        "role_id": user["role_id"],  # the same name as the sign-in answer's; the page reads this one
        "role_name": user.get("role_name", "User"),
        "scopes": user.get("scopes", []),
        "status": user.get("status", "active"),
        "mfa_enabled": bool(user.get("mfa_enabled")),
        "idp_type": user.get("idp_type", "local"),
        "must_change_password": bool(user.get("must_change_password")) or is_def_pwd,
        # the person's own "choose a password" step, as the sign-in answer gives it: a page load on a kept
        # session opens the dialog again (must_change_password above also counts the default password)
        "choose_own_password": bool(user.get("must_change_password")),
        "avatar_url": user.get("avatar_url", ""),
        "avatar_color": (user.get("preferences") or {}).get("avatar_color") or "",
        "created_at": user.get("created_at") or 0,  # "member since" on My account
        "password_changed_at": user.get("password_changed_at") or 0,  # 0: not since the account was made
        "home_directory": user.get("home_directory", ""),
        "storage_quota_bytes": user.get("storage_quota_bytes", 0),
        "quota_enforcement": _quota_enforcement(user),
        "preferences": user.get("preferences", {}),
        "advanced": advanced_for(user),
        "is_default_password": is_def_pwd,
        "mfa_setup_required": mfa_policy.account_needs_setup(user),
        "session_locked": False,
        "ai": _ai_for(user),
        "helper_ends": _helper_ends(user),
        "cameras": _cameras_for(user),
        # opened from another box of the household, not yet confirmed with the password here (ADR 0030)
        "opened_from": _opened_from(request),
    }


def _opened_from(request: Request) -> str:
    """The name of the box this session was opened from, while its sensitive pages ask the password here."""
    box = box_session.opened_from(getattr(request.state, "session", None))
    if not box:
        return ""
    from backend.services import peer_link

    return str((peer_link.link(box) or {}).get("name") or "Kiboto")[:80]


def _cameras_for(user: dict[str, Any]) -> bool:
    """Start lists Cameras (mkt-n): Frigate is installed and the person may see it. The camera routes
    check it themselves."""
    from backend.services import cameras

    return cameras.listed_for(user)


def _helper_ends(user: dict[str, Any]) -> float | None:
    """A helper's end time (mkt-g), for the note at the top of their desktop; None for everyone else."""
    if not helper_access.is_helper(user):
        return None
    from backend.users_db import helper_ends

    return helper_ends(str(user["id"]))


def _ai_for(user: dict[str, Any]) -> dict[str, bool]:
    """Whether this person may ask Kib ("chat") and use AI search ("search"), by the per-role AI
    switches; the page hides Kib from someone it is off for. The AI routes check it themselves."""
    from backend.services import ai_access

    return ai_access.for_role(str(user.get("role_id") or ""), str(user.get("id") or ""))


@router.get("/auth/me/ways-in")
def my_ways_in(request: Request):
    """What else signs in as this person besides the password, for "This wasn't me": their
    passkeys, their access tokens, and whether the shared folders (SMB) take a password of
    their own or the account password. Names and dates only, never a secret."""
    user = _get_authenticated_user(request)
    if not user or not _is_person_session(user):
        return error_response(403, "Only a person signed in to Kiboto can see this.", error="session_required")
    from backend.services import passkeys
    from backend.users_db import list_user_api_tokens

    keys = [{k: p.get(k) for k in ("id", "name", "created_at", "last_used_at")} for p in passkeys.list_for(user["id"])]
    tokens = [
        {
            "id": str(t.get("token_id")),
            "name": t.get("name") or "",
            "created_at": t.get("created_at"),
            "last_used_at": t.get("last_used_at"),
        }
        for t in list_user_api_tokens(user["id"])
    ]
    own_smb = bool((get_user_mfa(user["id"]) or {}).get("mfa_enabled"))
    return {"passkeys": keys, "tokens": tokens, "smb": "own" if own_smb else "account"}


def _locked_profile(user: dict[str, Any], is_def_pwd: bool) -> dict[str, Any]:
    """The desktop is locked on this session (backend/session_lock.py): only what the lock screen
    shows (name, picture, role); the rest of the account is read again once it is unlocked. A new
    tab opened on the session opens on the lock screen from session_locked."""
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "email": "",
        "role": user["role_id"],
        "role_id": user["role_id"],
        "role_name": user.get("role_name", "User"),
        "scopes": [],
        "status": user.get("status", "active"),
        "mfa_enabled": bool(user.get("mfa_enabled")),
        "idp_type": user.get("idp_type", "local"),
        "must_change_password": False,
        "avatar_url": user.get("avatar_url", ""),
        "avatar_color": (user.get("preferences") or {}).get("avatar_color") or "",
        "home_directory": "",
        "storage_quota_bytes": 0,
        "quota_enforcement": None,
        "preferences": {},
        "advanced": False,
        "is_default_password": is_def_pwd,
        "mfa_setup_required": False,
        "session_locked": True,
        "ai": {"chat": False, "search": False},
        "cameras": False,
    }


def _quota_enforcement(user: dict[str, Any]) -> dict[str, Any] | None:
    """Whether the person's limit is held by the filesystem or checked on uploads (FEAT-10)."""
    if not user.get("storage_quota_bytes"):
        return None
    from backend.services.user_spaces import enforcement, home_of

    return enforcement(user.get("home_directory") or home_of(user.get("username") or ""))


def _quota_link_refusal(before: dict[str, Any], quota_bytes: int | None) -> str:
    """A changed limit goes to the person's folder through the root service: the link it would refuse,
    found before the account is changed (see user_spaces.homes_link_refusal), or ""."""
    if quota_bytes is None or quota_bytes == before.get("storage_quota_bytes") or not before.get("username"):
        return ""
    from backend.services.user_spaces import homes_link_refusal

    return homes_link_refusal(before["username"])


def _apply_quota(username: str, quota_bytes: int) -> None:
    from backend.door import DoorError
    from backend.services.user_spaces import set_quota

    try:
        set_quota(username, quota_bytes)
    except (OSError, DoorError) as e:
        logger.warning("[Users] %s: the new limit didn't reach the filesystem: %s", username, e)


_DOCKER_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def _login_hostname() -> str:
    """Public display hostname for the sign-in screen, skipping random container IDs."""
    from backend.services import host_basics, identity, nas_name

    try:
        server_name = str(identity.get_identity().get("server_name") or "").strip()
        if server_name:
            return server_name
    except (OSError, ValueError, TypeError):
        ignored("auth.first_run.identity")
    try:
        host = str(host_basics.host_name() or "").strip()
        if host and not _DOCKER_ID_RE.fullmatch(host.lower()) and host.lower() != "localhost":
            return host
    except (OSError, ValueError, TypeError):
        ignored("auth.first_run.host_name")
    try:
        cfg = nas_name.config()
        if cfg.get("enabled"):
            name = str(cfg.get("name") or "").strip()
            if name:
                return f"{name}.local"
    except (OSError, ValueError, TypeError):
        ignored("auth.first_run.nas_name")
    return ""


def _login_bg_url() -> str:
    """Built-in wallpaper URL for the sign-in screen when a built-in preset is active."""
    from backend.services import wallpaper_choice

    try:
        cfg = read_json(config.WALLPAPER_CONFIG_FILE, {})
        active = cfg.get("active") if isinstance(cfg, dict) else None
        kind, preset_id = wallpaper_choice.parse(active)
        if kind == "preset":
            return wallpaper_choice.preset_url(preset_id) or ""
    except (OSError, ValueError, TypeError):
        ignored("auth.first_run.login_bg")
    return ""


@router.get("/auth/first-run")
def first_run_state() -> dict[str, Any]:
    """Whether the first sign-in is still waiting, and where its password is found: so the sign-in
    page can say it. Tells nothing an attempt to sign in would not."""
    from backend import first_run

    return {
        "waiting": first_run.waiting(),
        "where": first_run.where(),
        "hostname": _login_hostname(),
        "login_bg": _login_bg_url(),
    }


@router.get("/auth/users-list")
def list_public_users():
    """User tiles for the login screen, only when the admin turned them on (SEC-19).

    Off by default: anyone who can reach the login page could otherwise list every
    account name. Even when on, roles and 2FA status are not disclosed.
    """
    from backend.services import login_chooser

    if not login_chooser.on():
        return []
    try:
        users = list_users()
        return [
            {
                "username": u["username"],
                "display_name": u.get("display_name") or u["username"],
                # the sign-in page shows no pictures (My account): only a signed-in page can load one
                "avatar_url": "",
            }
            for u in users
            if u.get("status") == "active"
        ]
    except Exception as e:
        logger.warning(f"Could not list public users for chooser: {e}")
        return [
            {
                "username": "admin",
                "display_name": "Administrator",
                "avatar_url": "",
            }
        ]


# ==============================================================================
# Multi-User Management Endpoints
# ==============================================================================


class GroupMembers(BaseModel):
    members: list[str] = Field(default_factory=list, max_length=500)


def _smb_follows() -> None:
    """The network shares' lists come from share access, which counts groups (E6)."""
    try:
        from backend.services.samba_engine import refresh_access

        refresh_access()
    except (ImportError, OSError, RuntimeError, ValueError) as e:
        logger.warning("[Groups] the network shares could not follow: %s", e)


@router.get("/groups", dependencies=[Depends(require_scope("users:read"))])
def get_groups() -> dict[str, Any]:
    """Groups of people (E6), with their members."""
    from backend.services.people_groups import summary

    return {"groups": summary()}


@router.put("/groups/{name}", dependencies=[Depends(require_scope("users:write"))])
def put_group(name: str, req: GroupMembers) -> dict[str, Any]:
    """Makes or changes a group: its members, by sign-in name."""
    from backend.services.people_groups import save_group, summary

    known = {str(u.get("username") or "") for u in list_users()}
    try:
        save_group(name, req.members, known)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    _smb_follows()
    return {"groups": summary()}


@router.delete("/groups/{name}", dependencies=[Depends(require_scope("users:write"))])
def remove_group(name: str) -> dict[str, Any]:
    """Removes a group; the shared folders it had a level on no longer list it."""
    from backend.services.people_groups import summary
    from backend.services.share_access import remove_group

    if not remove_group(name):
        raise HTTPException(status_code=404, detail="No such group.")
    _smb_follows()
    return {"groups": summary()}


@router.get("/users", dependencies=[Depends(require_scope("users:read"))])
def get_users_list(request: Request):
    users = list_users()
    for u in users:
        u["home_place"] = _home_place(u)
    return {"users": users, "total": len(users)}


@router.get("/roles", dependencies=[Depends(require_scope("users:read"))])
def get_roles_list() -> dict[str, Any]:
    """Kiboto's own roles, then the household's custom ones (id, name, description, scopes)."""
    roles = list_roles()
    return {"roles": roles, "total": len(roles)}


def _home_place(user: dict[str, Any]) -> str:
    """On a managed host: whether the person's private folder waits for the first pool, or is on
    the system disk (system_disk.home_place); "" otherwise. Reads no pool's drives."""
    from backend import places
    from backend.hardware.pal import system_disk

    name = str(user.get("username") or "").lower()
    home = str(user.get("home_directory") or "") or (os.path.join(places.homes_root(), name) if name else "")
    return system_disk.home_place(home)


@router.post("/users", dependencies=[Depends(require_scope("users:write"))])
def create_new_user(
    data: UserCreateRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
):
    existing = get_user_by_username(data.username)
    if existing:
        return error_response(409, f"User '{data.username}' already exists.", error="user_exists")
    from backend.services import change_record

    change_record.detail(name=data.username)  # Activity: "Added jo"
    problem = password_problem(data.password)
    if problem:
        return error_response(400, problem, error="weak_password", **said_of(problem))
    from backend.users_db import get_role

    if not get_role(data.role_id):  # never a quiet fallback to another role
        return error_response(400, f"There is no role called '{data.role_id}'.", error="unknown_role")
    if data.role_id == helper_access.ROLE:
        return _helpers_elsewhere()
    if not _role_within(principal.scopes, data.role_id):
        return error_response(403, "You can't give someone more permissions than you have.", error="forbidden")
    from backend.services.user_spaces import homes_link_refusal

    link = homes_link_refusal(data.username)  # the root service would refuse its folder: no account then
    if link:
        return _not_a_folder(link)
    from backend.users_db import EMAIL_TAKEN, email_taken

    if email_taken(data.email):  # one address names one person (A11-SEC-9)
        return error_response(409, EMAIL_TAKEN, error="email_taken")

    import uuid

    new_id, new_hash = str(uuid.uuid4()), hash_password(data.password)
    refused = admin_copy.new_account(
        new_id, data.username, data.role_id, new_hash, principal.user_id or "", data.current_password or ""
    )
    if refused is not None:
        return refused
    try:
        new_user = create_user(
            username=data.username,
            display_name=data.display_name or data.username,
            password=data.password,
            email=data.email or "",
            role_id=data.role_id,
            storage_quota_bytes=data.storage_quota_bytes,
            must_change_password=data.must_change_password,
            user_id=new_id,
            prehashed=new_hash,
        )
        from backend.services import user_spaces

        try:
            user_spaces.ensure_home(new_user["username"], int(data.storage_quota_bytes or 0))
        except user_spaces.HomeWaits:
            logger.info("[Users] %s's private folder is made with the first storage pool", new_user["username"])
        except Exception:
            logger.warning("[Users] could not create the private folder", exc_info=True)
        log_security_event(
            "user.created",
            "success",
            actor_id=principal.user_id,
            actor_username=principal.username,
            actor_ip=_client_ip(request),
            details={"created_user": data.username, "role": data.role_id},
        )
        from backend.services import sso_provider

        sso_provider.admin_entered_email(new_user["id"], data.email)  # apps may be told it (sso-1)
        # the same clean-up as the read and update routes: the stored password record, the two-step
        # secret and its recovery codes never leave the server (SET-03)
        return {"status": "ok", "user": _sanitize_user_dict(new_user)}
    except ValueError as e:
        return error_response(400, str(e), error="invalid_request")


def _helpers_elsewhere() -> JSONResponse:
    """No account becomes a helper, nor stops being one, through the people routes: a helper is
    added with an end time (/api/helpers), and ended or removed (mkt-g)."""
    return error_response(400, helper_access.KEPT_TEXT, error=helper_access.KEPT, text=said(helper_access.KEPT))


def _keep_desktop(before: dict[str, Any], prefs: dict[str, Any] | None) -> dict[str, Any] | None:
    """Settings replaced through the account form keep the person's desktop, which that form
    never shows."""
    desktop = (before.get("preferences") or {}).get("desktop")
    if prefs is None or not desktop or "desktop" in prefs:
        return prefs
    return {**prefs, "desktop": desktop}


def _sanitize_user_dict(u: dict[str, Any] | None) -> dict[str, Any] | None:
    if not u:
        return None
    res = dict(u)
    res.pop("password_hash", None)
    res.pop("mfa_secret", None)
    res.pop("mfa_recovery_codes_json", None)
    res.pop("token_hash", None)
    from backend.signin_hours import from_json

    res["signin_hours"] = from_json(res.pop("signin_hours_json", None))
    if isinstance(res.get("preferences"), dict):  # the person's own desktop (weather place...) is theirs
        res["preferences"] = {k: v for k, v in res["preferences"].items() if k != "desktop"}
    return res


@router.get("/users/{user_id}")
def get_user_detail(user_id: str, request: Request):
    current = _get_authenticated_user(request)
    if not current:
        return error_response(401, "Authentication required.", error="unauthorized")
    if current["id"] != user_id and not has_scope(current.get("scopes") or [], "users:read"):
        return error_response(403, "Permission denied.", error="forbidden")
    target = get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    return _sanitize_user_dict(target)


def _role_scopes(role_id: str | None) -> list[str]:
    from backend.users_db import get_role

    role = get_role(role_id) if role_id else None
    return json.loads(role.get("scopes_json") or "[]") if role else []


def _role_within(caller_scopes: list[str], role_id: str | None) -> bool:
    """A caller may give a role only if they hold everything that role can do (SEC-4)."""
    if not role_id:
        return True
    from backend.users_db import get_role

    role = get_role(role_id)
    if not role:
        return True  # unknown roles are refused by create_user / update_user_profile
    role_scopes = json.loads(role.get("scopes_json") or "[]")
    return all(has_scope(caller_scopes or [], s) for s in role_scopes)


def _own_details_changed(current: dict[str, Any], data: UserUpdateRequest) -> bool:
    """A person's own display name or e-mail address sent with a new value (PUT /auth/me/profile does that)."""
    name, email = data.display_name, data.email
    return (name is not None and name.strip() != (current.get("display_name") or "")) or (
        email is not None and email.strip() != (current.get("email") or "")
    )


@router.put("/users/{user_id}")
def update_user_endpoint(user_id: str, data: UserUpdateRequest, request: Request):
    current = _get_authenticated_user(request)
    if not current:
        return error_response(401, "Authentication required.", error="unauthorized")
    is_user_admin = has_scope(current.get("scopes") or [], "users:write")
    is_self = current["id"] == user_id
    if not is_self and not is_user_admin:
        return error_response(403, "Permission denied.", error="forbidden")
    if is_self:
        refuse_unless_person(current)  # the person's own account, as passkeys and two-step are

    # Non-admins cannot alter their own role, status, or storage quota
    role_to_set = (data.role_id or "").strip() or None  # an empty role is "not sent", not a role
    status_to_set = data.status
    quota_to_set = data.storage_quota_bytes
    from backend.users_db import get_role

    if role_to_set and not get_role(role_to_set):
        return error_response(400, f"There is no role called '{role_to_set}'.", error="unknown_role")
    was = (get_user_by_id(user_id) or {}).get("role_id")
    if role_to_set and role_to_set != was and helper_access.ROLE in (role_to_set, was):
        return _helpers_elsewhere()  # a helper stays a helper, with an end (mkt-g)
    if not is_user_admin:
        role_to_set = None
        status_to_set = None
        quota_to_set = None
        if is_self and _own_details_changed(current, data):  # kids and guests have rules there
            return error_response(403, "Change your name and e-mail address in My account.", error="use_my_account")

    before = get_user_by_id(user_id) or {}
    caller_scopes = current.get("scopes") or []
    hours_to_set: dict[str, Any] | None | bool = False
    if data.signin_hours is not None:
        if not is_user_admin:
            return error_response(403, "Only an administrator can set sign-in hours.", error="forbidden")
        from backend.signin_hours import normalize

        try:
            hours_to_set = normalize(data.signin_hours)
        except ValueError as e:
            return error_response(400, str(e), error="bad_signin_hours")
        role_after = role_to_set or before.get("role_id")
        if hours_to_set and has_scope(_role_scopes(role_after), "users:write"):
            return error_response(
                400,
                "Sign-in hours are for family accounts, not for people who manage accounts.",
                error="bad_signin_hours",
            )
    if role_to_set and not _role_within(caller_scopes, role_to_set):
        return error_response(403, "You can't give someone more permissions than you have.", error="forbidden")
    # nobody edits an account that can do more than they can (SEC-26): not its role or status, nor
    # its e-mail address or settings
    if (role_to_set or status_to_set or not is_self) and not _role_within(caller_scopes, before.get("role_id")):
        return error_response(403, "Only someone with the same permissions can change this account.", error="forbidden")
    refused = admin_copy.role_change(before, role_to_set, current["id"], data.current_password or "")
    if refused is not None:  # Kiboto OS: the root service's copy follows who is an administrator
        return refused
    link = _quota_link_refusal(before, quota_to_set)
    if link:
        return _not_a_folder(link)
    if data.email is not None and data.email.strip().lower() != str(before.get("email") or "").strip().lower():
        from backend.users_db import EMAIL_TAKEN, email_taken

        if email_taken(data.email, user_id):  # one address names one person (A11-SEC-9)
            return error_response(409, EMAIL_TAKEN, error="email_taken")
    ok = update_user_profile(
        user_id=user_id,
        display_name=data.display_name,
        email=data.email,
        role_id=role_to_set,
        status=status_to_set,
        storage_quota_bytes=quota_to_set,
        preferences=_keep_desktop(before, data.preferences),
        signin_hours=hours_to_set,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="User not found.")
    from backend.services import sso_provider

    if is_user_admin and data.email is not None:  # an address an administrator typed (sso-1)
        sso_provider.admin_entered_email(user_id, data.email)
    sso_provider.person_turned_off(user_id, status_to_set)  # apps can't renew a turned-off person's sign-in
    if quota_to_set is not None and quota_to_set != before.get("storage_quota_bytes"):
        _apply_quota(before.get("username") or "", int(quota_to_set or 0))
    if hours_to_set is not False:
        from backend.users_db import forget_cached_sessions

        forget_cached_sessions(user_id)
        log_security_event(
            "user.signin_hours.changed",
            "success",
            actor_id=current["id"],
            actor_username=current["username"],
            actor_ip=_client_ip(request),
            details={"username": before.get("username"), "signin_hours": hours_to_set},
        )
    if role_to_set and role_to_set != before.get("role_id"):
        log_security_event(
            "user.role.changed",
            "success",
            actor_id=current["id"],
            actor_username=current["username"],
            actor_ip=_client_ip(request),
            details={"username": before.get("username"), "role": before.get("role_id"), "new_role": role_to_set},
        )
    if status_to_set and status_to_set != before.get("status"):
        log_security_event(
            "user.status.changed",
            "success",
            actor_id=current["id"],
            actor_username=current["username"],
            actor_ip=_client_ip(request),
            details={"username": before.get("username"), "status": status_to_set},
        )
    return {"status": "ok", "user": _sanitize_user_dict(get_user_by_id(user_id))}


@router.post("/users/{user_id}/password")
def change_user_password(user_id: str, data: UserPasswordChangeRequest, request: Request):
    sess_role = (getattr(request.state, "session", None) or {}).get("role_id")
    if sess_role == "auditor":
        return error_response(403, "Auditors are read-only and cannot change passwords.")
    current = _get_authenticated_user(request)
    if not current:
        return error_response(401, "Authentication required.")
    if current.get("role_id") == "auditor":
        return error_response(403, "Auditors are read-only and cannot change passwords.")
    is_self = current["id"] == user_id
    if not is_self:
        # Resetting someone else's password is an admin action, done by a person signed in:
        # an API token or a ticket can't take over another account (SEC-26).
        if not _is_person_session(current):
            return error_response(
                403,
                "Another person's password can only be changed while signed in to Kiboto.",
                error="person_session_required",
            )
        sess = getattr(request.state, "session", None) or {}
        scopes = sess.get("scopes") or current.get("scopes") or []
        if current.get("role_id") not in ("superadmin", "admin") or not any(
            has_scope(scopes, s) for s in ("users:write", "users:manage")
        ):
            return error_response(403, "Permission denied.")
        target = get_user_by_id(user_id)
        if target and not _role_within(scopes, target.get("role_id")):
            # SEC-26: no taking over an account that can do more than you can
            return error_response(
                403, "You can't change the password of someone with more rights than you.", error="role_too_high"
            )

    problem = password_problem(data.new_password)
    if problem:
        return error_response(400, problem, error="weak_password", **said_of(problem))

    if is_self:
        # Re-authenticate: a stolen session alone must not be able to take over the account (SEC-13).
        lock_key = f"pwchange:{user_id}"
        wait = _lockout_remaining(lock_key)
        if wait > 0:
            return _rate_limited(wait)
        target_user = get_user_by_id(user_id)
        stored = (target_user or {}).get("password_hash", "")
        if not data.current_password or not verify_password(data.current_password, stored):
            _register_failure(lock_key, is_ip=False)
            return error_response(403, "Current password is incorrect.", error="invalid_credentials")
        _clear_failures(lock_key)

    # Kiboto OS: an administrator's new password goes to the root service's copy first (decision 14)
    new_hash = hash_password(data.new_password)
    refused = admin_copy.password_change(get_user_by_id(user_id), new_hash, current["id"], data.current_password or "")
    if refused is not None:
        return refused
    # Ends every other session of the target user; keeps the caller's own when changing their own.
    ok = update_user_password(
        user_id,
        data.new_password,
        keep_token=getattr(request.state, "token", None) if is_self else None,
        revoke_tokens=(not is_self) or data.revoke_tokens,
        prehashed=new_hash,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="User not found.")
    if not is_self:
        # an administrator's reset takes the account back: a passkey someone else added while they
        # held it would still sign in without the new password
        from backend.services import passkeys

        passkeys.forget_user(user_id)

    target = get_user_by_id(user_id)
    if target and _is_builtin_admin(target) and target.get("password_hash"):
        config.STORED_PASSWORD_HASH = target["password_hash"]
        _persist_security()

    log_security_event(
        "user.password.changed",
        "success",
        actor_id=current["id"] if current else user_id,
        actor_username=current["username"] if current else "user",
        actor_ip=_client_ip(request),
        details={"target_user_id": user_id},
    )
    from backend.services import security_policy

    security_policy.note_badge_change()
    return {"status": "ok", "message": "Password updated successfully."}


async def _confirm_person_delete(
    request: Request,
    user_id: str,
    files: str = "keep",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> None:
    """Deleting someone is confirmed; deleting their files with them asks the sharper question."""
    from backend.confirmations import confirm_or_raise

    confirm_or_raise(request, principal, "users.delete_files" if files == "delete" else "users.delete", user_id)


def _not_a_folder(path: str) -> JSONResponse:
    """The homes folder (or a person's folder in it) is a link the root service refuses: said before
    anything is changed."""
    from backend.errors import said

    return error_response(
        409, f"{path} is a link, not a folder: nothing was changed.", error="place_not_a_folder",
        text=said("place_not_a_folder", path=path),
    )  # fmt: skip


def _retire_files(target: dict[str, Any], files: str, give_to: str, home: str) -> dict[str, Any]:
    from backend.door import DoorError
    from backend.services.person_sessions import let_go
    from backend.services.user_spaces import retire_home

    try:
        return retire_home(target["username"], files, give_to, home, let_go=let_go)
    except (OSError, DoorError):  # the account is gone already: never a 500 for its folder
        logger.warning("[Users] the files of %s could not be handled", target.get("username"), exc_info=True)
        return {"files": "error", "error": "The folder could not be moved or deleted. The server log says why."}


def _let_go_of_clouds(username: str) -> None:
    """Before an account goes: its own cloud accounts unmounted (ADR 0021) and its sign-ins dropped."""
    from backend.api.remotes import drop_sign_ins_of
    from backend.services.remote_mounts import let_go_of_person

    drop_sign_ins_of(username)
    let_go_of_person(username)


def _forget_clouds(username: str, user_id: str) -> None:
    """After: their settings, cache and place on every list removed, so a new account with the same
    name finds none of them (SE-1)."""
    from backend.services.remote_mounts import forget_person

    forget_person(username, user_id)


def _forget_name_grants(username: str) -> None:
    """What was given to the account by its name goes with it, so a new account with the same name
    gets none of it: share levels, encrypted folders' people lists, alert addresses, its own bell lines and the
    browsers that get its alerts, its places in videos, watched marks, My list and age limit, its
    Photos albums (deleted with their links), smart albums and photo rules, album invitations and the names on photos
    it added, and its Immich key and iCloud session. (Its share links stay, stopped: share_links knows their maker;
    family lists it made stay with the household.)"""
    from backend.services import (
        encrypted_folders,
        encrypted_share_people,
        folder_zfs_shares,
        my_news,
        photo_albums,
        photo_edits_beside,
        photo_rule_store,
        photo_settings,
        photo_smart_albums,
        share_access,
        share_link_owners,
        video_lists,
        video_ratings,
        watch_progress,
        web_push,
    )
    from backend.services.notifications import forget_route

    share_access.forget_person(username)
    encrypted_folders.forget_person(username)
    folder_zfs_shares.forget_person(username)
    encrypted_share_people.forget_account(username)  # gocryptfs lists and own passwords
    forget_route(username)
    my_news.forget_person(username)
    web_push.forget_person(username)
    watch_progress.forget_user(username)
    video_lists.forget_user(username)
    video_ratings.forget_person(username)
    share_link_owners.delete_album_links(photo_albums.forget_person(username))
    photo_smart_albums.forget_person(username)
    photo_settings.forget_person(username)
    photo_rule_store.forget_person(username)
    photo_edits_beside.forget_person(username)  # photo edits it kept in Kiboto
    _forget_photo_sign_ins(username)


def _forget_photo_sign_ins(username: str) -> None:
    """Their Immich key and Apple iCloud session go too (FM-13), so a new account with the same name
    can't use them. A failure is logged; the account is gone either way."""
    from backend.services import icloud_photos, immich_photos

    for forget in (immich_photos.forget_person, icloud_photos.forget_person):
        try:
            forget(username)
        except OSError:
            logger.warning("[Users] a photo sign-in of %s could not be removed", username, exc_info=True)


def _forget_settings(username: str, home: str) -> None:
    """Their entries in the settings that name them go too: how their folder's limit was held, their
    file-server account number (never given again, so a new person with the same name gets none of
    their files), and their folder in Kib's folder lists. A failure is logged; the account is gone
    either way."""
    from backend.services import content_search, smb_accounts, user_spaces

    steps = [lambda: smb_accounts.forget(username)]
    if home:
        steps += [lambda: user_spaces.forget_enforcement(home), lambda: content_search.forget_home(home)]
    for step in steps:
        try:
            step()
        except (OSError, ValueError, sqlite3.Error):
            logger.warning("[Users] a setting of %s could not be cleared", username, exc_info=True)


class DeletePersonRequest(BaseModel):
    current_password: str = Field(default="", max_length=256)


@router.delete(
    "/users/{user_id}",
    dependencies=[Depends(require_scope("users:delete")), Depends(_confirm_person_delete)],
)
def delete_user_endpoint(
    user_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:delete")),  # noqa: B008
    files: Literal["keep", "give", "delete"] = "keep",
    give_to: str = "",
    data: DeletePersonRequest | None = None,
):
    """Deletes the account; their files are kept in a renamed folder, given to someone or deleted
    (Users decision 7). Confirmed first (_confirm_person_delete): deleting the files with them asks
    the sharper question. Kiboto OS: an administrator's account also takes your own password."""
    if principal.user_id == user_id:
        return error_response(400, "Cannot delete your own active account.")
    from backend.services import change_record

    gone = get_user_by_id(user_id)
    change_record.detail(name=(gone or {}).get("username") or "")

    target = get_user_by_id(user_id)
    if target and not _role_within(list(principal.scopes or []), target.get("role_id")):
        # SEC-26: nobody deletes an account that can do more than they can
        return error_response(403, "You can't delete someone with more rights than you.", error="role_too_high")
    recipient = get_user_by_username(give_to) if files == "give" and give_to else None
    if files == "give" and (not recipient or recipient["id"] == user_id):
        return error_response(400, "Choose who gets the files.", error="no_recipient")
    from backend.services.user_spaces import home_of

    home = home_of(target["username"]) if target else ""
    if target:
        from backend.services.user_spaces import homes_link_refusal

        link = homes_link_refusal(target["username"], home)
        if link:
            return _not_a_folder(link)
    files_done: dict[str, Any] = {"files": "none"}
    links_gone = 0
    left: list[str] = []
    password = data.current_password if data else ""  # gitleaks:allow (the typed password field)
    from backend.services import person_delete

    refused = person_delete.refused() if target else None  # Kiboto OS: never half a deletion without root
    if refused is not None:
        return refused
    refused = admin_copy.removed(target, principal.user_id or "", password)  # Kiboto OS: the root service's copy first
    if refused is not None:
        return refused
    if target:
        _let_go_of_clouds(target["username"])
    try:
        ok = delete_user(user_id)
        if not ok:
            raise HTTPException(status_code=404, detail="User not found.")
        if target:
            from backend.services.user_data import erase_user_data

            erased = erase_user_data(target)
            from backend.services.people_groups import without_person

            without_person(target["username"])  # E6: and out of their groups
            from backend.services.app_access_store import without

            without(person=str(user_id))  # and off every app's lists (ADR 0010)
            from backend.services.wallpaper_choice import forget_person

            forget_person(str(user_id))  # and their own wallpapers
            from backend.services import avatars

            avatars.remove(str(user_id))  # and their picture
            from backend.services import boxes_act

            boxes_act.forget_person(str(user_id))  # and their accounts linked with other boxes (ADR 0030)
            from backend.services.share_link_owners import delete_links_of

            try:
                links_gone = delete_links_of(target["username"])  # their share links go with them
            except OSError:
                logger.warning("[Users] the share links of %s could not be deleted", target["username"], exc_info=True)
            _forget_clouds(target["username"], str(user_id))
            _forget_name_grants(target["username"])
            _forget_settings(target["username"], home)
            files_done = _retire_files(target, files, recipient["username"] if recipient else "", home)
            person_delete.finish_account(target["username"])  # a session of theirs kept it
            left = person_delete.unfinished(target["username"], erased)
        extra = {"unfinished": left} if left else {}
        if left:
            logger.error("[Users] The deletion of %s left this unfinished: %s", user_id, ", ".join(left))
        log_security_event(
            "user.deleted",
            "success",
            actor_id=principal.user_id,
            actor_username=principal.username,
            actor_ip=_client_ip(request),
            details={"deleted_user_id": user_id, **files_done, "share_links": links_gone, **extra},
        )
        return {"status": "ok", "files": files_done, "share_links": links_gone, **extra}
    except ValueError as e:
        return error_response(400, str(e))


class LostDeviceRequest(BaseModel):
    current_password: str = Field(default="", max_length=256)
    sign_out: bool = True
    turn_off_two_step: bool = False
    remove_passkeys: bool = False  # the page ticks it by default


def _person_below(user_id: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """The person an administrator acts for: they exist and can't do more than the caller (SEC-26)."""
    target = get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if not _role_within(list(principal.scopes or []), target.get("role_id")):
        raise HTTPException(status_code=403, detail="You can't do this for someone with more rights than you.")
    return target


@router.get("/users/{user_id}/sessions")
def person_sessions(user_id: str, principal: AuthenticatedPrincipal = Depends(require_scope("users:write"))):  # noqa: B008
    """Where someone is signed in (Users decision 8): a short id per session, never its hash."""
    from backend.services import lost_device

    _person_below(user_id, principal)
    return {"sessions": lost_device.sessions_of(user_id)}


@router.post("/users/{user_id}/lost-device")
async def person_lost_device(
    user_id: str,
    data: LostDeviceRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
):
    """A lost phone or tablet (Users decision 8): sign the person out everywhere and, if asked,
    turn off their two-step code. The administrator's own password; logged; the person is told."""
    from backend.services import lost_device

    if principal.user_id == user_id:
        return error_response(400, "For your own account, use My account.", error="own_account")
    target = _person_below(user_id, principal)
    if not (data.sign_out or data.turn_off_two_step or data.remove_passkeys):
        return error_response(
            400, "Choose what to do: sign out, turn off two-step sign-in or remove passkeys.", error="nothing_chosen"
        )
    caller = _get_authenticated_user(request)
    if not caller or not _is_person_session(caller):
        return error_response(403, "Only a person signed in to Kiboto can do this.", error="session_required")
    key = f"lost-device:{principal.user_id}"
    wait = _lockout_remaining(key)
    if wait > 0:
        return _rate_limited(wait)
    if not await _verify_current_password(caller, data.current_password):
        _register_failure(key, is_ip=False)
        # 403, not 401: a 401 reads as "your own session ended" (SET-10)
        return error_response(403, "Enter your own password to do this.", error="invalid_credentials")
    _clear_failures(key)
    if data.turn_off_two_step:
        admins_word = data.current_password
        refused = await run_in_threadpool(
            _root_copy_of_second_step, "off", user_id, actor_id=principal.user_id, password=admins_word
        )
        if refused is not None:
            return refused
    by = (principal.user_id or "", principal.username or "")
    done = lost_device.carry_out(target, data.sign_out, data.turn_off_two_step, data.remove_passkeys, by=by)
    told = lost_device.record(target, principal.user_id, principal.username, _client_ip(request), done)
    return {"status": "ok", **done, "told": told}


@router.post("/users/admin/disable", dependencies=[Depends(require_scope("users:manage", "users:write"))])
def disable_default_admin_endpoint(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """
    1-click action to disable the default admin account.
    Enforces the inviolable last-active-superadmin guardrail.
    """
    if principal.role_id != "superadmin":
        raise HTTPException(status_code=403, detail="Only an active SuperAdmin can disable the default admin account.")

    from backend.users_db import disable_admin_user

    try:
        res = disable_admin_user("admin")
        is_self = principal.username.lower() == "admin"
        return {
            "status": "ok",
            "message": "Default admin account has been disabled.",
            "is_self": is_self,
            "result": res,
        }
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/security/advisor", dependencies=[Depends(require_scope("system:config"))])
def get_security_advisor_checklist():
    """
    Runs automated zero-wake security checks across identity, passwords, and sessions.
    """
    from backend.config import is_using_default_password
    from backend.users_db import list_users

    users = list_users()
    admin_user = next((u for u in users if u["username"].lower() == "admin"), None)
    active_superadmins = [u for u in users if u.get("role_id") == "superadmin" and u.get("status") == "active"]

    admin_is_disabled = bool(admin_user and admin_user.get("status") != "active")
    admin_disabled_check = {
        "id": "sec_default_admin",
        "title": "Default 'admin' Account Status",
        "status": "pass" if admin_is_disabled else "warn",
        "severity": "high",
        "message": (
            "Default 'admin' account is disabled."
            if admin_is_disabled
            else "Default 'admin' account is still active. Recommendation: Disable it once an alternative SuperAdmin is created."
        ),
        "can_disable": len(active_superadmins) >= (2 if not admin_is_disabled else 1),
        "action_type": "disable_admin",
    }

    default_pwd = is_using_default_password()
    password_check = {
        "id": "sec_default_password",
        "title": "Master / Default Password",
        "status": "fail" if default_pwd else "pass",
        "severity": "critical",
        "message": (
            "System is currently using default credentials!"
            if default_pwd
            else "Custom secure password has been configured."
        ),
    }

    mfa_admins = [u for u in active_superadmins if u.get("mfa_enabled")]
    mfa_check = {
        "id": "sec_superadmin_mfa",
        "title": "SuperAdmin Multi-Factor Authentication",
        "status": "pass" if len(mfa_admins) == len(active_superadmins) else "warn",
        "severity": "medium",
        "message": f"{len(mfa_admins)} of {len(active_superadmins)} active SuperAdmin(s) have TOTP 2FA enabled.",
    }

    redundancy_check = {
        "id": "sec_superadmin_redundancy",
        "title": "SuperAdmin Redundancy",
        "status": "pass" if len(active_superadmins) >= 2 else "info",
        "severity": "low",
        "message": f"{len(active_superadmins)} active SuperAdmin account(s) configured.",
    }

    checks = [password_check, admin_disabled_check, mfa_check, redundancy_check]
    score = 100
    if default_pwd:
        score -= 40
    if not admin_is_disabled:
        score -= 20
    if len(mfa_admins) < len(active_superadmins):
        score -= 15

    return {
        "score": max(10, score),
        "verdict": "critical" if default_pwd else ("warning" if not admin_is_disabled else "healthy"),
        "active_superadmins_count": len(active_superadmins),
        "admin_is_disabled": admin_is_disabled,
        "checks": checks,
    }


# ==============================================================================
# Active Sessions & Device Management
# ==============================================================================


@router.get("/auth/sessions")
def get_my_active_sessions(request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return {"sessions": []}
    refuse_unless_person(user)  # where the person is signed in is theirs to see, not an API token's
    current_token = extract_token(request)
    from hashlib import sha256

    current_hash = sha256(current_token.encode("utf-8")).hexdigest() if current_token else ""

    sessions = list_user_sessions(user["id"])
    for s in sessions:
        s["is_current"] = s["session_id_hash"] == current_hash
        # Mask session hash for safety
        s["id"] = s["session_id_hash"][:12]

    return {"sessions": sessions}


SESSION_ID = re.compile(r"[0-9a-f]{12,64}")


@router.delete("/auth/sessions/{session_id_hash}")
def revoke_specific_session(session_id_hash: str, request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    refuse_unless_person(user)

    # one session by its id: at least 12 hex characters, so a short or wildcard id can never match
    # several sessions (the store matches the start of the id)
    if not SESSION_ID.fullmatch(session_id_hash):
        return error_response(400, "That is not a session id.")
    from backend.services.known_devices import describe
    from backend.users_db import list_user_sessions, revoke_session_by_hash

    target = next((s for s in list_user_sessions(user["id"]) if s["session_id_hash"].startswith(session_id_hash)), None)
    if revoke_session_by_hash(session_id_hash, user["id"]) and target is not None:
        # the record names the device that was signed out, not the one that did it
        log_security_event(
            "auth.session.revoked",
            "success",
            actor_id=user["id"],
            actor_username=user["username"],
            actor_ip=_client_ip(request),
            actor_user_agent=request.headers.get("user-agent", ""),
            details={"device": describe(str(target.get("user_agent") or ""))},
        )
    return {"status": "ok"}


@router.delete("/auth/sessions")
def revoke_all_other_sessions(request: Request):
    user = _get_authenticated_user(request)
    if not user:
        return error_response(401, "Not authenticated.")
    refuse_unless_person(user)
    current_token = extract_token(request)
    revoke_all_sessions_for_user(user["id"], except_token=current_token)
    return {"status": "ok", "message": "All other sessions have been revoked."}


def _audit_rows(limit: int, offset: int) -> list[dict[str, Any]]:
    """The security log with paths inside home folders masked, as Activity shows it (OS9-UI-13)."""
    from backend.services.activity_timeline import mask_security_details
    from backend.services.user_spaces import homes_root

    return mask_security_details(query_security_audit_logs(limit=limit, offset=offset), homes_root())


@router.get("/auth/audit", dependencies=[Depends(require_scope("audit:read"))])
def get_security_audit_logs(request: Request, page: PageParams = Depends()):
    rows = _audit_rows(page.limit + 1, page.offset)
    logs = rows[: page.limit]
    return {"audit_logs": logs, "count": len(logs), **page.meta(page.offset + len(rows))}


@router.get("/auth/audit/export", dependencies=[Depends(require_scope("audit:read"))])
def export_security_audit_logs(request: Request) -> Response:
    """The security log as a CSV file, to keep a record outside the NAS. The export itself is logged."""
    from backend.services import audit_export

    rows = _audit_rows(audit_export.MAX_ROWS, 0)
    user = _get_authenticated_user(request) or {}
    log_security_event(
        "audit.exported",
        "success",
        actor_id=user.get("id"),
        actor_username=user.get("username"),
        actor_ip=_client_ip(request),
        details={"rows": len(rows)},
    )
    name = f"kiboto-security-log-{time.strftime('%Y-%m-%d', time.gmtime())}.csv"
    return Response(
        content=audit_export.csv_of(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


# ==============================================================================
# Legacy Security Compatibility
# ==============================================================================


@router.get(
    "/security",
    dependencies=[Depends(require_scope("system:view", "users:read", "system:config"))],
)
def get_security():
    return {
        "username": config.ADMIN_USERNAME,
        "email": config.ADMIN_EMAIL,
        "is_default_password": is_using_default_password(),
        "min_password_length": config.MIN_PASSWORD_LENGTH,
    }


@router.post(
    "/security",
    dependencies=[Depends(require_scope("users:manage", "system:config"))],
)
def post_security(data: SecurityUpdateRequest, request: Request):
    ip = _client_ip(request)
    remaining = _lockout_remaining(ip)
    if remaining > 0:
        return _rate_limited(remaining)

    caller = _get_authenticated_user(request)
    if caller and caller.get("is_system"):
        admin_row = get_user_by_id(ADMIN_USER_ID) or get_user_by_username(config.ADMIN_USERNAME) or {}
        current_ok = verify_password(data.current_password or "", admin_row.get("password_hash") or "")
    else:
        current_ok = bool(caller) and _verify_current_password_sync(caller, data.current_password or "")
    if not current_ok:
        _register_failure(ip)
        return error_response(403, "Invalid current password.", error="invalid_credentials")
    _clear_failures(ip)

    new_pwd = data.new_password
    if new_pwd:
        problem = password_problem(new_pwd)
        if problem:
            return error_response(400, problem, error="weak_password", **said_of(problem))
        new_hash = hash_password(new_pwd)
        own = caller and not caller.get("is_system") and not _is_builtin_admin(caller)
        whose = caller if own else (get_user_by_id(ADMIN_USER_ID) or get_user_by_username(config.ADMIN_USERNAME))
        refused = admin_copy.password_change(whose, new_hash, (whose or {}).get("id", ""), data.current_password or "")
        if refused is not None:  # Kiboto OS: the root service's copy first (decision 14)
            return refused
        if caller and own:
            # another administrator: their own password. It was the built-in account's that
            # changed, with everyone signed out, while their own stayed as it was (SET-10)
            update_user_password(
                caller["id"], new_pwd, keep_token=getattr(request.state, "token", None), prehashed=new_hash
            )
            log_security_event(
                "user.password.changed",
                "success",
                actor_id=caller["id"],
                actor_username=caller["username"],
                actor_ip=ip,
                details={"target_user_id": caller["id"]},
            )
            return {"status": "ok", "own_account": True}
        config.STORED_PASSWORD_HASH = new_hash
        invalidate_all_sessions()

        # Also update in users.db for the admin user
        admin = whose
        if admin:
            update_user_password(admin["id"], new_pwd, prehashed=new_hash)
            config.STORED_PASSWORD_HASH = (get_user_by_id(admin["id"]) or {}).get(
                "password_hash"
            ) or config.STORED_PASSWORD_HASH

    if data.username:
        config.ADMIN_USERNAME = data.username.strip()[:64]
    if data.email is not None:
        config.ADMIN_EMAIL = data.email.strip()[:254]

    try:
        _persist_security()
    except OSError as e:
        logger.error(f"Failed to write security.json: {e}")

    from backend.services import security_policy

    security_policy.note_badge_change()
    return {"status": "ok", "is_default_password": is_using_default_password()}


_load_failures()


# shared with the passkey routes (backend/api/passkeys.py)
build_session_response = _build_session_response
client_ip = _client_ip
lockout_remaining = _lockout_remaining
rate_limited = _rate_limited
register_failure = _register_failure
role_within = _role_within
# shared with the pictures' routes (backend/api/avatars.py)
authenticated_user = _get_authenticated_user
