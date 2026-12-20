"""
Kiboto - WebDAV API & Streaming Reverse Proxy
Provides WebDAV daemon controls, modern WebDAV Portal UI, and transparent HTTP proxying on /webdav.
"""

import asyncio
import base64
import hashlib
import hmac
import logging
import os
import time
import urllib.parse
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

import backend.config as config
from backend import helper_access, page_key
from backend.auth import require_scope
from backend.confirmations import require_confirmation
from backend.fsutil import resolve_within
from backend.logging_config import one_line
from backend.passwords import verify_password
from backend.services import outside_page
from backend.services.webdav_engine import get_webdav_engine
from backend.services.webdav_portal import render_webdav_login, render_webdav_portal
from backend.signin_hours import account_allowed
from backend.users_db import smb_has_own_password

logger = logging.getLogger("Kiboto.WebDAVApi")

router = APIRouter(tags=["WebDAV Storage"])
proxy_router = APIRouter(tags=["WebDAV Proxy"], include_in_schema=False)


WEBDAV_COOKIE_TTL = 12 * 3600


def _login_page(request: Request, status: int, key: str = "", english: str = "", **params: Any) -> HTMLResponse:
    """The portal's sign-in page in the visitor's language (OS9-UI-7), with what went wrong."""
    lang = outside_page.language(request.headers)
    said = outside_page.say(lang, f"outside.dav_{key}", english, **params) if key else None
    return HTMLResponse(render_webdav_login(error_msg=said, lang=lang), status_code=status)


def _request_is_https(request) -> bool:
    from backend.auth import request_is_https

    return request_is_https(request)


_UNSET_FALLBACK = "kiboto-webdav-fallback"  # only while no install key exists yet


def _cookie_key(username: str) -> bytes:
    """Signing key for one user's portal cookie. It includes the account's password hash,
    so changing the password ends existing portal cookies."""
    from backend.users_db import get_user_by_username

    secret = getattr(config, "SECRET_KEY", _UNSET_FALLBACK)
    pw_hash = (get_user_by_username(username) or {}).get("password_hash") or ""
    return f"{secret}:{pw_hash}".encode()


# The page's sign-in cookie. Its name starts with "kiboto_", so the gate in front of other ports'
# programs (app_gate.strip_cookies) never passes it on to them: a cookie belongs to a host, not a
# port, and the one before (webdav_session) reached every app on the same address (OS10-SEC-6).
PORTAL_COOKIE = "kiboto_dav_portal"
OLD_PORTAL_COOKIE = "webdav_session"  # no longer read; removed at sign-out


def portal_bind(request: Request) -> str:
    """What a portal cookie is bound to: the address and the browser (user agent) it was made for
    (OS10-SEC-6). A cookie copied to another device or address means signing in again."""
    from backend.auth import client_ip

    return _bind(client_ip(request), request.headers.get("user-agent", ""))


def _bind(ip: str, agent: str) -> str:
    return hashlib.sha256(f"{ip}\n{agent}".encode()).hexdigest()[:32]


def _sign_webdav_cookie(username: str, role_label: str, issued_at: int | None = None, bind: str = "") -> str:
    """Creates an HMAC-SHA256 signed, expiring session cookie: user:role:issued_at:bind:sig."""
    iat = int(issued_at if issued_at is not None else time.time())
    payload = f"{username}:{role_label}:{iat}:{bind}"
    sig = hmac.new(_cookie_key(username), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def _verify_webdav_cookie(cookie_val: str, bind: str = "") -> tuple[str, str] | None:
    """Verifies signature, age and binding (portal_bind) of a WebDAV session cookie.
    Rejects legacy (non-expiring or unbound), unsigned, expired, corrupt or moved cookies without raising.
    """
    if not cookie_val or cookie_val.count(":") != 4:
        return None
    try:
        username, role_label, iat_raw, bound, sig = cookie_val.split(":", 4)
        if not username or not role_label or not sig or not iat_raw.isdigit():
            return None
        if not hmac.compare_digest(bound, bind):
            return None  # another address or browser: sign in again
        age = time.time() - int(iat_raw)
        if age < -60 or age > WEBDAV_COOKIE_TTL:
            return None
        payload = f"{username}:{role_label}:{iat_raw}:{bound}"
        expected_sig = hmac.new(_cookie_key(username), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected_sig):
            return username, role_label
    except Exception as e:
        logger.debug(f"[WebDAV] Cookie signature verification failed: {e}")
    return None


class WebdavConfigRequest(BaseModel):
    enabled: bool | None = None
    port: int | None = Field(None, ge=1024, le=65535)
    root_path: str | None = None
    read_only: bool | None = None
    username: str | None = None
    password: str | None = None
    auth_enabled: bool | None = None  # older clients send it; only True is accepted (SEC-1)


class WebdavToggleRequest(BaseModel):
    enabled: bool


@router.get("/webdav/status", dependencies=[Depends(require_scope("shares:manage", "storage:read", "system:view"))])
def get_webdav_status():
    """Returns WebDAV daemon operational status, port, URLs, and quick-connect commands."""
    engine = get_webdav_engine()
    return engine.get_status()


@router.post("/webdav/toggle", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
async def toggle_webdav(req: WebdavToggleRequest):
    """Enables or disables the WebDAV service."""
    engine = get_webdav_engine()
    engine.save_config({"enabled": req.enabled})
    if req.enabled:
        return await asyncio.to_thread(engine.start)
    else:
        return await asyncio.to_thread(engine.stop)


@router.post(
    "/webdav/config",
    dependencies=[Depends(require_scope("*")), Depends(require_confirmation("webdav.config"))],
)
async def update_webdav_config(req: WebdavConfigRequest):
    """Updates WebDAV configuration and restarts the daemon if running.

    Who can reach which files over the network: superadmins only, with a confirmation (SEC-1)."""
    engine = get_webdav_engine()
    updates = req.model_dump(exclude_unset=True)
    if updates.pop("auth_enabled", True) is False:
        raise HTTPException(
            status_code=400, detail="WebDAV always asks for a Kiboto account; sign-in can't be turned off."
        )
    try:
        engine.save_config(updates)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if engine.is_running():
        return await asyncio.to_thread(engine.restart)
    return engine.get_status()


@router.post("/webdav/restart", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
async def restart_webdav():
    """Restarts the WebDAV daemon."""
    engine = get_webdav_engine()
    return await asyncio.to_thread(engine.restart)


# WebDAV Portal Authentication Routes
@proxy_router.api_route("/webdav/auth/login", methods=["GET", "POST"])
async def webdav_portal_login(request: Request):
    if request.method == "GET":
        return RedirectResponse(url="/webdav/", status_code=303)
    if not get_webdav_engine().load_config().get("enabled", False):
        raise HTTPException(status_code=404, detail="Not Found")

    try:
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            payload = await request.json()
            username = str(payload.get("username", "")).strip()
            password = str(payload.get("password", "")).strip()
        else:
            raw_body = await request.body()
            parsed = urllib.parse.parse_qs(raw_body.decode("utf-8", errors="ignore"))
            username = parsed.get("username", [""])[0].strip()
            password = parsed.get("password", [""])[0].strip()
    except Exception as parse_err:
        logger.warning(f"[WebDAV Login] Body parse error: {parse_err}")
        username = ""
        password = ""

    from backend.services import login_lockout
    from backend.users_db import get_user_by_username

    lock_key = login_lockout.name_key(username)
    user = get_user_by_username(username) if username else None
    # an account's guesses are one budget, whichever door they come through (the web sign-in, WebDAV,
    # SFTP); checked first, and a try refused here checks no password, so nothing is counted for it
    from backend.services.home_address import request_from_home

    home = request_from_home(request)  # an account's lock from outside doesn't hold at home (OS10-SEC-10)
    wait = login_lockout.door_wait(username, from_home=home) if username else 0
    if wait > 0:
        return _login_page(
            request,
            429,
            "wait",
            "Too many failed attempts. Try again in {n, plural, one {# second} other {# seconds}}.",
            n=wait,
        )

    # Only real Kiboto accounts; no default, legacy or copied master password (SEC-02).
    authenticated = False
    is_admin = False
    # helpers never open files (mkt-g): refused as an unknown account is
    if user and user.get("status") == "active" and password and not helper_access.is_helper(user):
        if await asyncio.to_thread(verify_password, password, user.get("password_hash", "")):
            if user.get("must_change_password"):
                return _login_page(request, 403, "change_pw", "Change your Kiboto password before using WebDAV.")
            if smb_has_own_password(user):
                # The portal has no second-factor step (a code or a passkey, OS10-SEC-5); a password
                # alone must not open the files.
                return _login_page(
                    request, 403, "two_step", "Accounts with two-step sign-in open WebDAV files from inside Kiboto."
                )
            if not account_allowed(user):
                # outside the account's sign-in hours (COMP-13): refused, but the right password
                # isn't a failed sign-in, so nothing is counted against the account
                return _login_page(
                    request, 403, "hours", "It's outside this account's sign-in hours. Try again when they start."
                )
            authenticated = True
            is_admin = user.get("role_id") in ("superadmin", "storage_admin")

    if authenticated and user:
        login_lockout.clear(lock_key)
        role_label = "admin" if is_admin else "user"
        resp = RedirectResponse(url="/webdav/", status_code=303)
        resp.set_cookie(
            key=PORTAL_COOKIE,
            value=_sign_webdav_cookie(user["username"], role_label, bind=portal_bind(request)),
            max_age=WEBDAV_COOKIE_TTL,
            httponly=True,
            samesite="lax",
            secure=_request_is_https(request),
        )
        return resp
    else:
        from backend.auth import client_ip
        from backend.services import ip_block

        ip_block.record_auth_failure(client_ip(request), "WebDAV")  # M5
        # and per account (SEC-34): the same counter direct WebDAV and SFTP sign-ins use
        if username:
            login_lockout.door_failure(username, bool(user), from_home=home)
        return _login_page(request, 200, "wrong", "Wrong user name or password.")


@proxy_router.get("/webdav/auth/logout")
async def webdav_portal_logout():
    resp = RedirectResponse(url="/webdav/", status_code=303)
    resp.delete_cookie(PORTAL_COOKIE)
    resp.delete_cookie(OLD_PORTAL_COOKIE)
    return resp


# Transparent Reverse Proxy for /webdav
WEBDAV_METHODS = [
    "GET",
    "POST",
    "PUT",
    "DELETE",
    "HEAD",
    "OPTIONS",
    "PROPFIND",
    "PROPPATCH",
    "MKCOL",
    "COPY",
    "MOVE",
    "LOCK",
    "UNLOCK",
]


def _is_webdav_client(request: Request) -> bool:
    """Detects whether a request originates from a native WebDAV client or CLI tool,
    as opposed to an interactive web browser session.
    """
    # 1. Non-GET/HEAD WebDAV protocol methods (PROPFIND, MKCOL, PUT, etc.)
    if request.method not in ("GET", "HEAD"):
        return True

    # 2. Presence of HTTP Basic Authorization header (Finder, Cyberduck, etc.)
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("basic "):
        return True

    # 3. WebDAV-specific protocol headers
    if any(h in request.headers for h in ("depth", "destination", "translate", "if", "lock-token", "overwrite")):
        return True

    # 4. Known WebDAV client / CLI user-agents
    ua = request.headers.get("user-agent", "").lower()
    dav_clients = (
        "webdav",
        "davfs",
        "cyberduck",
        "rclone",
        "curl",
        "wget",
        "python",
        "git",
        "transmit",
        "winhttp",
        "microsoft-webdav",
        "gvfs",
        "mountainduck",
        "filezilla",
    )
    return bool(any(client in ua for client in dav_clients))


def _get_webdav_portal_user(request: Request, cfg: dict[str, Any]) -> dict[str, Any] | None:
    # Nobody is let in without a sign-in, whatever the settings file says (SEC-1).
    # 1. Check the page's own cookie, made for this address and browser (OS10-SEC-6)
    session_cookie = request.cookies.get(PORTAL_COOKIE)
    if session_cookie:
        verified = _verify_webdav_cookie(session_cookie, portal_bind(request))
        if verified:
            username, _ = verified
            from backend.users_db import get_user_by_username

            user = get_user_by_username(username)
            if (
                user
                and user.get("status") == "active"
                and not helper_access.is_helper(user)  # helpers never open files (mkt-g)
                and not smb_has_own_password(user)  # a second step since the cookie was made
                and account_allowed(user)  # the cookie works only within the sign-in hours (COMP-13)
            ):
                is_admin = user.get("role_id") in ("superadmin", "storage_admin")
                return {
                    "username": user["username"],
                    "role_id": user.get("role_id", "share_user"),
                    "is_admin": is_admin,
                    "home_directory": user.get("home_directory"),
                }
            # Unknown, disabled or deleted users get nothing (no admin-name fallback).

    # 2. Check active Kiboto desktop session (session cookie, bearer token, or state)
    try:
        sess = getattr(request.state, "session", None)
        if not sess:
            from backend.auth import extract_token, get_current_session

            tok = extract_token(request)
            # a keyed session's cookie alone doesn't open the portal (ADR 0025): the browser opens
            # these pages by itself, without the page key, so they ask for the portal's own sign-in
            if tok and not page_key.read_refused(request.method, request.url.path, "", tok, request.headers):
                sess = get_current_session(tok)
        # Only a person's sign-in session; API tokens and tickets do not open the portal.
        if (
            sess
            and not helper_access.is_helper(sess)  # helpers never open files (mkt-g)
            and not any(sess.get(f) for f in ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system"))
        ):
            from backend.auth import has_scope

            u_name = sess.get("username", "admin")
            role_id = sess.get("role_id", "share_user")
            is_admin = has_scope(list(sess.get("scopes") or []), "storage:admin")
            from backend.users_db import get_user_by_username

            u_rec = get_user_by_username(u_name)
            home_dir = u_rec.get("home_directory") if u_rec else None
            return {
                "username": u_name,
                "role_id": role_id,
                "is_admin": is_admin,
                "home_directory": home_dir,
                "session": sess,  # held back like under /api when locked or not set up (OS9-4)
            }
    except Exception as e:
        logger.debug("[WebDAV Auth] Desktop session lookup fallback failed: %s", e)

    return None


async def _proxy_webdav(request: Request, path: str = ""):
    engine = get_webdav_engine()
    if not engine.is_running():
        cfg = engine.load_config()
        if cfg.get("enabled", False):
            await asyncio.to_thread(engine.start)
        if not engine.is_running():
            raise HTTPException(
                status_code=503,
                detail="WebDAV server is currently stopped or unavailable.",
            )

    from backend.services.webdav_engine import gate
    from backend.services.webdav_front import forward

    return await forward(request, path, engine.internal_port(), gate(), prefix="/webdav")


def _others_private_for(user_info: dict[str, Any], pool_path: str = "") -> Any:
    """For an administrator, who is served all of the storage: whether a path is in another person's
    private folder, which the page neither lists nor opens (OS10-SEC-2), or in a homes folder left on
    Kiboto OS's system disk while the homes are on a pool. None for everyone else, who is served
    their own folder only."""
    if not user_info.get("is_admin"):
        return None
    from backend.services import share_homes

    name = str(user_info.get("username") or "")
    return lambda path: share_homes.others_private(path, name) or share_homes.left_on_system_disk(path, pool_path)


def _home_made(username: str) -> str:
    """The person's home, made through the one way homes are made (user_spaces.ensure_home); "" when
    it could not be (said in the log)."""
    from backend.services import user_spaces
    from backend.users_db import get_user_by_username

    person = get_user_by_username(username) or {}
    try:
        return str(user_spaces.ensure_home(username, int(person.get("storage_quota_bytes") or 0))["home"])
    except (OSError, RuntimeError, ValueError, KeyError) as e:  # RuntimeError: the host door refused it
        logger.warning("[WEBDAV] The home folder of %s could not be made: %s", one_line(username), e)
        return ""


@proxy_router.api_route("/webdav", methods=WEBDAV_METHODS)
async def webdav_proxy_root(request: Request):
    if request.method in ("GET", "HEAD"):
        return RedirectResponse(url="/webdav/", status_code=307)
    return await _proxy_webdav(request, "")


@proxy_router.api_route("/webdav/{path:path}", methods=WEBDAV_METHODS)
async def webdav_proxy_subpath(request: Request, path: str):
    # Exclude internal auth routes
    if path.startswith("auth/"):
        raise HTTPException(status_code=404, detail="Not Found")

    engine = get_webdav_engine()
    cfg = engine.load_config()
    if not cfg.get("enabled", False):
        raise HTTPException(status_code=404, detail="Not Found")

    # Native WebDAV clients (Finder, Cyberduck, rclone, curl, etc.) or Basic Auth -> proxy to daemon
    if _is_webdav_client(request):
        return await _proxy_webdav(request, path)

    # Web browser requests: verify portal authentication
    user_info = _get_webdav_portal_user(request, cfg)
    if not user_info:
        return _login_page(request, 200)
    if user_info.get("session"):
        # a locked desktop, a password to change or two-step sign-in to set up: the answer /api gives
        from backend.auth import session_held_back

        held = await session_held_back(request.method, request.url.path, user_info["session"])
        if held is not None:
            return held

    configured_root = cfg.get("root_path")
    if configured_root and os.path.exists(str(configured_root)):
        base_pool = str(configured_root)
    else:
        base_pool = str(config.POOL_PATH)

    if user_info.get("is_admin"):
        root_path = os.path.abspath(base_pool)
    else:
        home = user_info.get("home_directory")
        if not home or not os.path.isdir(home):
            # made as every home is (its own dataset or subvolume, owner and limit; the door on Kiboto
            # OS), never a plain folder at a home_directory that may be stale (OS9-FILESMEDIA-16)
            home = await asyncio.to_thread(_home_made, user_info["username"])
            if not home:
                raise HTTPException(status_code=503, detail="Your home folder could not be made. Try again later.")
        root_path = os.path.abspath(home)

    clean_path = urllib.parse.unquote(path).strip("/")
    target = os.path.join(root_path, clean_path) if clean_path else root_path
    abs_target = os.path.realpath(target)

    # Security: Canonical path traversal & symlink escape protection
    if resolve_within(abs_target, [root_path]) is None:
        logger.warning(f"[WEBDAV] Directory traversal attempt rejected: {one_line(path)} -> {one_line(abs_target)}")
        raise HTTPException(status_code=403, detail="Access denied: path traversal detected.")

    hide = _others_private_for(user_info, base_pool)
    if hide is not None and hide(abs_target):
        # an administrator opens other people's private folders only in Files, after their password
        raise HTTPException(status_code=404, detail="The requested file or directory does not exist.")
    from backend.services.encrypted_access import may_browse

    if not may_browse(str(user_info.get("username") or ""), abs_target):
        # an open encrypted folder: only the people on its list, administrators too
        raise HTTPException(status_code=404, detail="The requested file or directory does not exist.")

    # Target directory -> Render Kiboto WebDAV Cloud Portal UI
    if os.path.isdir(abs_target):
        # the browser's language; when it asks for none of Kiboto's, the one this person chose for Kiboto
        lang = await asyncio.to_thread(outside_page.language, request.headers, user_info["username"])
        page = render_webdav_portal(clean_path, root_path, user_info["username"], lang, hide)
        return HTMLResponse(page, status_code=200)

    # Target file -> Direct line-rate serving with FileResponse (inline preview or raw attachment download)
    if os.path.isfile(abs_target):
        is_raw_download = request.query_params.get("raw") == "1"
        disposition = "attachment" if is_raw_download else "inline"
        filename = os.path.basename(abs_target)
        ext = os.path.splitext(filename)[1].lower()
        if ext in (".html", ".htm", ".svg", ".xhtml", ".xml", ".js"):
            disposition = "attachment"
        headers = {
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "X-Content-Type-Options": "nosniff",
        }
        return FileResponse(
            path=abs_target,
            filename=filename,
            content_disposition_type=disposition,
            headers=headers,
        )

    # Path does not exist
    raise HTTPException(status_code=404, detail="The requested file or directory does not exist.")
