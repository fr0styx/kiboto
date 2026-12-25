import asyncio
import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Optional, cast
from urllib.parse import parse_qs, urlparse

from fastapi import Depends, HTTPException, Request
from starlette.requests import HTTPConnection

from backend import config, helper_access, page_key
from backend.config import SESSION_TTL, SESSIONS_FILE, logger
from backend.errors import ApiError, error_response, said
from backend.fsutil import atomic_write_json
from backend.ignored_errors import ignored
from backend.signin_hours import account_allowed
from backend.users_db import (
    create_user_session,
    get_user_by_id,
    get_user_by_username,
    init_users_db,
    revoke_all_sessions_for_user,
    revoke_user_session,
    validate_scoped_api_token,
    validate_user_session,
)

# The users DB is created and migrated by main.startup_system, after the staged restore, the
# newer-version check, the snapshot and the repair have run (ARC-17), never at import time.


def purge_legacy_session_files() -> None:
    """Deletes the pre-SQLite sessions.json and api_tokens.json stores and their backups.

    Sessions now live only in the users DB. The old file held raw tokens and was
    honoured as a superadmin fallback (SEC-01), so it is removed at startup.
    """
    base = getattr(config, "SESSIONS_FILE", SESSIONS_FILE)
    # The pre-SQLite API token file granted superadmin to any token in it; scoped
    # tokens live in the users DB now.
    tokens_file = os.path.join(os.path.dirname(base), "api_tokens.json")
    for path in (base, base + ".bak", base + ".tmp", tokens_file, tokens_file + ".tmp"):
        try:
            if os.path.lexists(path):
                os.remove(path)
                logger.warning("[Auth] Removed legacy session store %s", os.path.basename(path))
        except OSError as e:
            logger.warning(f"[Auth] Could not remove legacy session store {path}: {e}")


def create_session(username: str, is_remembered: bool = False, ip: str = "", user_agent: str = "", **marks: Any) -> str:
    """Create a session for an existing user in the SQLite user store. `marks`: create_user_session's ttl,
    from_box and stepped_at (a session opened from another box, a second step finished)."""
    user = get_user_by_username(username)
    if not user:
        # Never fall back to another account (previously: admin).
        raise ValueError(f"Cannot create a session for unknown user '{username}'.")
    return create_user_session(
        user["id"], user["username"], ip=ip, user_agent=user_agent, is_remembered=is_remembered, **marks
    )


def revoke_session(token: str) -> None:
    if not token:
        return
    revoke_user_session(token)


def is_internal_token(token: str) -> bool:
    return bool(token) and hmac.compare_digest(token, config.LCD_INTERNAL_TOKEN)


def get_cached_session_fast(token: str) -> dict[str, Any] | None:
    """Zero-I/O fast path for warm session hits in `auth_middleware` before falling back to
    `asyncio.to_thread(get_current_session, token)`. Returns `None` on any cache miss or when a
    periodic file/setting recheck is due."""
    if not token:
        return None
    if is_internal_token(token):
        return {
            "user_id": "system-internal-0001",
            "username": "system",
            "role_id": "superadmin",
            "scopes": ["*"],
            "is_system": True,
        }
    if token.startswith(("zst_", "zct_", "zcs_", "zdt_", "zsp_", "zpt_", "zwt_", "zat_")):
        return None
    from backend import users_db, vm_makers

    if (time.monotonic() - float(vm_makers._CACHE["at"])) >= vm_makers.RECHECK:
        return None
    sess = users_db.get_cached_session_fast(token)
    if sess is None:
        return None
    if sess.get("signin_hours"):
        from backend.signin_hours import allowed

        if not allowed(sess["signin_hours"]):
            return None
    return vm_makers.widen(sess)


def get_current_session(token: str) -> dict[str, Any] | None:
    """Retrieve full authenticated session metadata (user_id, username, role_id, scopes)."""
    if not token:
        return None
    if is_internal_token(token):
        return {
            "user_id": "system-internal-0001",
            "username": "system",
            "role_id": "superadmin",
            "scopes": ["*"],
            "is_system": True,
        }
    if token.startswith("zst_"):
        from backend.tickets import validate_and_consume_stream_ticket

        tok = validate_and_consume_stream_ticket(token)
        if tok:
            return tok

    if token.startswith(("zct_", "zcs_", "zdt_", "zsp_")):
        # VM console tickets open that VM's console WebSocket only (vms._validate_console_ticket);
        # console share links one machine's shared screen (ADR 0016); desktop tickets one remote
        # desktop session (ADR 0017); SPICE tickets one SPICE session (spice_gate, ADR 0031)
        return None

    if token.startswith(("zpt_", "zwt_")):
        # Family portal sessions work under /portal only (ADR 0007, backend/api/portal.py); a watch
        # together link opens its one session under /watch only (backend/api/watch_together.py).
        return None

    if token.startswith("zat_"):
        tok = validate_scoped_api_token(token)
        if tok and helper_access.is_helper(tok):
            return None  # helpers never sign in with an API key (mkt-g)
        if tok and tok.get("signin_hours"):
            from backend.signin_hours import allowed

            if not allowed(tok["signin_hours"]):
                return None  # the account's sign-in hours hold for its tokens too (COMP-13, NSEC-7)
        if tok:
            from backend.users_db import note_token_use, renew_token_if_due

            note_token_use(tok.get("token_id", ""), CLIENT_IP_CTX.get())  # COMP-06; never raises for the db
            renew_token_if_due(tok)  # a token in use moves its end on: nothing that uses it breaks
            return {
                "user_id": tok["user_id"],
                "username": tok["username"],
                "role_id": tok["role_id"],
                "scopes": tok["scopes"],
                "token_id": tok.get("token_id", ""),
                "folders": list(tok.get("folders") or []),
                "is_api_token": True,
            }

    # Only the users DB decides: a revoked, expired or disabled user's session is gone.
    sess = validate_user_session(token)
    if sess and sess.get("signin_hours"):
        from backend.signin_hours import allowed

        if not allowed(sess["signin_hours"]):
            return None  # outside the account's sign-in hours (COMP-13); works again when they start
    from backend.vm_makers import widen

    return widen(sess)  # "Make new machines: Adults" in Virtual Machines Settings, not a role


def validate_session(token: str) -> bool:
    """Fast session and API token validation against SQLite store and in-memory caches."""
    if not token:
        return False
    if is_internal_token(token):
        return True

    # 0. Single-use stream or VM console ticket
    if token.startswith("zst_"):
        from backend.tickets import STREAM_TICKETS, STREAM_TICKETS_LOCK

        with STREAM_TICKETS_LOCK:
            return token in STREAM_TICKETS

    if token.startswith("zct_"):
        return False  # console WebSocket only

    # 1. Scoped API token (users DB only)
    if token.startswith("zat_"):
        return bool(validate_scoped_api_token(token))

    # 2. SQLite user session (the only session store)
    return bool(validate_user_session(token))


def invalidate_all_sessions():
    purge_legacy_session_files()
    try:
        from backend.users_db import _SESSION_CACHE, _SESSION_CACHE_LOCK, USERS_DB_PATH, users_db_session

        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE.clear()

        with users_db_session(USERS_DB_PATH) as conn:
            conn.execute("DELETE FROM sessions")
    except Exception as e:
        logger.warning(f"Could not clear sessions table: {e}")


def query_credential_allowed(value: str) -> str:
    """A credential in a URL is accepted only if it is short-lived or internal (SEC-16).

    URLs end up in logs, browser history and Referer headers, so long-lived session
    and API tokens are never read from them: only single-use stream tickets (zst_) and VM
    console tickets. The LCD renderer's internal token comes in a header (SEC-35).
    """
    value = (value or "").strip()
    if not value:
        return ""
    if value.startswith("zst_"):
        return value
    try:
        from backend.tickets import CONSOLE_TICKETS

        if value in CONSOLE_TICKETS:
            return value
    except Exception:
        ignored("backend.auth.query_credential_allowed")
    return ""


def extract_token(request: Request) -> str:
    """Auth token from the Authorization header, the HttpOnly session cookie, or a URL ticket."""
    # 1. Authorization: Bearer <token> (API clients, the LCD renderer)
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()

    # 2. HttpOnly session cookie set at login (the web UI)
    cookie_token = session_cookie(request.cookies).strip()
    if cookie_token:
        return cookie_token

    # 3. Single-use tickets / internal token only
    return query_credential_allowed(request.query_params.get("ticket", "") or request.query_params.get("token", ""))


_STREAMING_ENDPOINTS = (
    "/api/fs/upload",
    "/api/fs/inbox",  # a file shared from a phone, sent whole (an older installed app)
    "/api/vms/isos/upload",
    "/api/system/restore",
    "/api/backup/upload",
)
# a file sent through a send-me-files link: /api/fs/shared/<token>/upload or /api/shared/<token>/upload;
# its own limits (the link's size limit, the quota, free space) apply in the route
_LINK_UPLOAD = re.compile(r"^/api/(?:fs/)?shared/[^/]+/upload/?$")


# a picture for My account: the route keeps its own 20 MB limit (services/avatars.py MAX_UPLOAD_BYTES) and
# answers too_large past it; the default body limit (16 MB) refused pictures of 16 to 20 MB first, with words
# about File Explorer that do not fit here
_AVATAR_UPLOAD = "/api/auth/me/avatar"
_AVATAR_BODY_BYTES = 20 * 1024 * 1024 + 64 * 1024


def body_limit_for(path: str) -> int:
    """Largest request body accepted on `path`."""
    norm_path = (path or "").replace("/api/v1/", "/api/")
    if any(norm_path.startswith(prefix) for prefix in _STREAMING_ENDPOINTS) or _LINK_UPLOAD.match(norm_path):
        return getattr(config, "MAX_UPLOAD_BYTES", 64 * 1024 * 1024 * 1024)
    if norm_path.rstrip("/") == _AVATAR_UPLOAD:
        return max(config.MAX_BODY_BYTES, _AVATAR_BODY_BYTES)
    return config.MAX_BODY_BYTES


API_SUNSET = "Wed, 30 Jun 2027 00:00:00 GMT"  # bare /api for API-token clients (ARCH-8)


def api_deprecation_headers(path: str, token: str) -> dict[str, str]:
    """API tokens calling the unversioned /api: point them to /api/v1. The web UI isn't affected."""
    if not (token or "").startswith("zat_") or not path.startswith("/api/") or path.startswith("/api/v1/"):
        return {}
    return {
        "Deprecation": "true",
        "Sunset": API_SUNSET,
        "Link": f'</api/v1/{path[len("/api/") :]}>; rel="successor-version"',
    }


GZIP_IN_THREAD = 32 * 1024


def accepts_gzip(accept: bytes) -> bool:
    """Whether `Accept-Encoding` permits gzip (honors `gzip;q=0` / `gzip; q=0.0`)."""
    if b"gzip" not in accept.lower():
        return False
    for part in accept.decode("latin-1", "ignore").split(","):
        tokens = [t.strip().lower() for t in part.split(";") if t.strip()]
        if not tokens or tokens[0] != "gzip":
            continue
        q = 1.0
        for param in tokens[1:]:
            if param.startswith("q="):
                try:
                    q = float(param[2:].strip())
                except ValueError:
                    q = 0.0
        if q > 0.0:
            return True
    return False


_COMPRESSIBLE_TYPES = frozenset(
    {
        b"application/json",
        b"application/problem+json",
        b"text/plain",
        b"text/html",
        b"text/xml",
        b"text/calendar",
        b"text/vcard",
        b"text/csv",
        b"application/xml",
        b"image/svg+xml",
    }
)
_ETAG_TYPES = frozenset(
    {
        b"application/json",
        b"text/plain",
        b"image/svg+xml",
    }
)
_DAV_STRONG_ETAG_TYPES = frozenset({b"text/calendar", b"text/vcard"})
_MAX_BUFFER_BYTES = 16 * 1024 * 1024


def _weak_etag(body: bytes) -> bytes:
    return f'W/"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'.encode("ascii")


def _weaken_etag(etag: bytes) -> bytes:
    val = etag.strip()
    return b"W/" + val if val.startswith(b'"') else val


def etag_matches(if_none_match: bytes, etag: bytes) -> bool:
    """RFC 9110 §8.8.3.2 weak comparison for If-None-Match."""
    target = etag.strip()
    if target.startswith(b"W/"):
        target = target[2:]
    if not target:
        return False
    for part in if_none_match.split(b","):
        cand = part.strip()
        if not cand:
            continue
        if cand == b"*":
            return True
        if cand.startswith(b"W/"):
            cand = cand[2:]
        if cand == target:
            return True
    return False


_accepts_gzip = accepts_gzip
_etag_matches = etag_matches


def _merge_vary(headers: list[tuple[bytes, bytes]], token: bytes = b"Accept-Encoding") -> list[tuple[bytes, bytes]]:
    """Ensure `token` appears once in a single merged Vary header."""
    seen: set[bytes] = set()
    tokens: list[bytes] = []
    out: list[tuple[bytes, bytes]] = []
    for k, v in headers:
        if k.lower() == b"vary":
            for raw in v.split(b","):
                item = raw.strip()
                low = item.lower()
                if item and low not in seen:
                    seen.add(low)
                    tokens.append(item)
        else:
            out.append((k, v))
    if b"*" not in seen and token.lower() not in seen:
        tokens.append(token)
    out.append((b"vary", b", ".join(tokens)))
    return out


class JsonGzip:
    """Gzips compressible text/JSON/SVG/HTML answers >= 256 B and provides global weak ETag +
    304 Not Modified for GET/HEAD 200 responses. Streams, downloads, 206 ranges, DAV, and
    already-encoded responses pass through untouched."""

    def __init__(self, app: Any, minimum_size: int = 256, level: int = 4) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.level = level

    def _classify_start(
        self, message: dict[str, Any], *, method: str, is_dav_path: bool, accepts_gzip: bool
    ) -> dict[str, Any] | None:
        status = int(message.get("status", 200))
        hmap = {k.lower(): v for k, v in message.get("headers") or []}
        ctype = hmap.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        already_encoded = b"content-encoding" in hmap
        has_etag = b"etag" in hmap
        no_store = b"no-store" in hmap.get(b"cache-control", b"").lower()
        has_set_cookie = b"set-cookie" in hmap
        orig_cl: int | None = None
        if b"content-length" in hmap:
            try:
                orig_cl = int(hmap[b"content-length"].strip())
            except ValueError:
                orig_cl = None
        too_large = orig_cl is not None and orig_cl > _MAX_BUFFER_BYTES
        accept_ranges = hmap.get(b"accept-ranges", b"").strip().lower()
        has_byte_ranges = bool(accept_ranges) and accept_ranges != b"none"
        is_attachment = b"attachment" in hmap.get(b"content-disposition", b"").lower()
        # Pass WebDAV/CalDAV/CardDAV, byte-rangeable files, and file downloads through untouched.
        passthrough = too_large or is_dav_path or has_byte_ranges or is_attachment
        # CalDAV/CardDAV rely on strong ETags for If-Match preconditions (RFC 9110 §13.1.1).
        dav_strong = has_etag and ctype in _DAV_STRONG_ETAG_TYPES
        should_compress = (
            (not passthrough)
            and accepts_gzip
            and status >= 200
            and status not in (204, 206, 304)
            and not already_encoded
            and not dav_strong
            and ctype in _COMPRESSIBLE_TYPES
        )
        should_etag = (
            (not passthrough)
            and method in ("GET", "HEAD")
            and status == 200
            and not already_encoded
            and not no_store
            and not has_set_cookie
            and (ctype in _ETAG_TYPES or (has_etag and ctype in _COMPRESSIBLE_TYPES and not dav_strong))
        )
        if not (should_compress or should_etag):
            return None
        return {
            "start": message,
            "compress": should_compress,
            "etag": should_etag,
            "ctype": ctype,
            "hmap": hmap,
            "orig_cl": orig_cl,
            "dav_strong": dav_strong,
        }

    async def _send_finished(
        self, held: dict[str, Any], body: bytes, *, method: str, if_none_match: bytes, send: Any
    ) -> None:
        start = held["start"]
        hmap: dict[bytes, bytes] = held["hmap"]
        orig_etag = hmap.get(b"etag")
        orig_cl = held["orig_cl"]
        etag = orig_etag
        added_etag = False
        if held["etag"] and not orig_etag and not (method == "HEAD" and not body and orig_cl != 0):
            etag = _weak_etag(body)
            added_etag = True

        will_compress = held["compress"] and len(body) >= self.minimum_size

        if held["etag"] and etag and if_none_match and _etag_matches(if_none_match, etag):
            headers_304 = [
                (k, v)
                for k, v in start.get("headers") or []
                if k.lower() not in (b"content-length", b"content-type", b"content-encoding")
            ]
            if added_etag:
                headers_304.append((b"etag", etag))
                if b"cache-control" not in hmap and b"pragma" not in hmap:
                    headers_304.append((b"cache-control", b"private, no-cache"))
            elif orig_etag and will_compress and orig_etag.strip().startswith(b'"'):
                headers_304 = [(k, _weaken_etag(v) if k.lower() == b"etag" else v) for k, v in headers_304]
            if held["ctype"] in _COMPRESSIBLE_TYPES and not held["dav_strong"]:
                headers_304 = _merge_vary(headers_304)
            await send({"type": "http.response.start", "status": 304, "headers": headers_304})
            await send({"type": "http.response.body", "body": b""})
            return

        headers = [(k, v) for k, v in start.get("headers") or [] if k.lower() != b"content-length"]
        if added_etag and etag:
            headers.append((b"etag", etag))
            if b"cache-control" not in hmap and b"pragma" not in hmap:
                headers.append((b"cache-control", b"private, no-cache"))
        if will_compress:
            import gzip

            if len(body) >= GZIP_IN_THREAD:  # tens of ms on a small CPU: not on the event loop (NPERF-3)
                body = await asyncio.to_thread(gzip.compress, body, self.level)
            else:
                body = gzip.compress(body, compresslevel=self.level)
            headers.append((b"content-encoding", b"gzip"))
            headers = _merge_vary(headers)
            if orig_etag and orig_etag.strip().startswith(b'"'):
                headers = [(k, _weaken_etag(v) if k.lower() == b"etag" else v) for k, v in headers]
        content_len = orig_cl if (method == "HEAD" and not body and orig_cl is not None) else len(body)
        headers.append((b"content-length", str(content_len).encode()))
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method") or "GET").upper()
        is_dav_path = str(scope.get("path") or "").startswith(("/webdav", "/dav"))
        req_headers = scope.get("headers") or []
        accept = b",".join(v for k, v in req_headers if k == b"accept-encoding")
        if_none_match = b",".join(v for k, v in req_headers if k == b"if-none-match")
        accepts_gzip = method != "HEAD" and _accepts_gzip(accept)
        held: dict[str, Any] = {"active": False, "body": [], "size": 0}

        async def gz_send(message: dict) -> None:
            if message["type"] == "http.response.start":
                meta = self._classify_start(message, method=method, is_dav_path=is_dav_path, accepts_gzip=accepts_gzip)
                if meta is None:
                    await send(message)
                    return
                held.update(meta, active=True)
                return

            if message["type"] != "http.response.body" or not held["active"]:
                await send(message)
                return

            chunk = message.get("body", b"")
            held["body"].append(chunk)
            held["size"] += len(chunk)
            if held["size"] > _MAX_BUFFER_BYTES:
                # Overflowed buffer limit mid-stream: flush uncompressed and pass remaining chunks through.
                held["active"] = False
                await send(held["start"])
                await send(
                    {
                        "type": "http.response.body",
                        "body": b"".join(held["body"]),
                        "more_body": bool(message.get("more_body")),
                    }
                )
                held["body"].clear()
                return
            if message.get("more_body"):
                return

            await self._send_finished(
                held, b"".join(held["body"]), method=method, if_none_match=if_none_match, send=send
            )

        await self.app(scope, receive, gz_send)


class BodySizeLimit:
    """ASGI middleware that applies body_limit_for() to bodies sent without a Content-Length."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or any(k == b"content-length" for k, _ in scope.get("headers") or []):
            await self.app(scope, receive, send)
            return
        limit = body_limit_for(scope.get("path", ""))
        state = {"received": 0, "over": False, "started": False}

        async def counted_receive() -> dict:
            if state["over"]:
                return {"type": "http.disconnect"}
            message = await receive()
            if message.get("type") == "http.request":
                state["received"] += len(message.get("body", b""))
                if state["received"] > limit:
                    state["over"] = True
                    return {"type": "http.disconnect"}
            return message

        async def checked_send(message: dict) -> None:
            if state["over"] and not state["started"]:
                return
            if message.get("type") == "http.response.start":
                state["started"] = True
            await send(message)

        try:
            await self.app(scope, counted_receive, checked_send)
        except Exception:
            if not state["over"]:
                raise
        if state["over"] and not state["started"]:
            body = json.dumps({"error": "payload_too_large", "detail": "Request body too large.", "code": 413}).encode()
            headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
            await send({"type": "http.response.start", "status": 413, "headers": headers})
            await send({"type": "http.response.body", "body": body})


class SessionLockGuard:
    """Websockets and live streams of a locked session (backend/session_lock.py); auth_middleware
    refuses its other requests.

    A websocket opened with a locked session's cookie is refused before it is accepted; one already
    open is closed at its next frame once the session is locked or signed out (_SocketWatch). A live
    stream (text/event-stream) that was open when its session was locked ends at its next event:
    the browser reconnects, and that request gets the 423 that shows the lock screen."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            token = _websocket_token(scope)
            if token and await _websocket_locked(token):
                from backend.session_lock import LOCKED_ERROR, WS_LOCKED_CODE

                await send({"type": "websocket.close", "code": WS_LOCKED_CODE, "reason": LOCKED_ERROR})
                return
            if not token:
                await self.app(scope, receive, send)
                return
            frames = _SocketWatch(token, send)
            await self.app(scope, frames.receive(receive), frames.send)
            return
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        from backend.session_lock import event_stream
        from backend.users_db import session_locked

        watch: dict[str, Any] = {"token": "", "ended": False}

        async def guarded_send(message: dict) -> None:
            if watch["ended"]:
                return  # the stream was ended for the lock: what the route still sends is dropped
            if message["type"] == "http.response.start" and event_stream(message):
                watch["token"] = (scope.get("state") or {}).get("token") or ""  # set by auth_middleware
            elif message.get("more_body") and watch["token"] and session_locked(watch["token"]):
                watch["ended"] = True
                await send({"type": "http.response.body", "body": b"", "more_body": False})
                return
            await send(message)

        await self.app(scope, receive, guarded_send)


def _websocket_token(scope: dict) -> str:
    conn = HTTPConnection(scope)
    return session_cookie(conn.cookies) or conn.cookies.get("session_token") or ""


async def _websocket_locked(token: str) -> bool:
    sess = await asyncio.to_thread(validate_user_session, token)  # a database read: off the event loop
    return bool(sess and sess.get("locked"))


class _SocketWatch:
    """An open websocket of a signed-in session (a terminal, a console, a remote desktop): every frame
    either way first asks whether the session is still open, from memory; it is read again at most
    every few seconds when memory doesn't hold it. Once the session is locked or signed out, the
    socket is closed and nothing more passes (OS9-UI-2)."""

    RECHECK_S = 2.0

    def __init__(self, token: str, send: Any) -> None:
        self.token = token
        self._send = send
        self.closed = False
        self._read_at = time.monotonic()

    async def _why_end(self) -> tuple[int, str] | None:
        from backend import session_lock
        from backend.users_db import cached_session_state

        state = cached_session_state(self.token)
        if state == "":
            if time.monotonic() - self._read_at < self.RECHECK_S:
                return None
            self._read_at = time.monotonic()
            sess = await asyncio.to_thread(validate_user_session, self.token)
            state = "" if not sess else ("locked" if sess.get("locked") else "open")
        if state == "locked":
            return session_lock.WS_LOCKED_CODE, session_lock.LOCKED_ERROR
        if state == "":
            return session_lock.WS_SIGNED_OUT_CODE, session_lock.SIGNED_OUT_ERROR
        return None

    async def _close_if_ended(self) -> bool:
        if self.closed:
            return True
        why = await self._why_end()
        if why is None:
            return False
        self.closed = True
        await self._send({"type": "websocket.close", "code": why[0], "reason": why[1]})
        return True

    def receive(self, receive: Any) -> Any:
        async def guarded() -> dict:
            message = await receive()
            if message["type"] == "websocket.receive" and await self._close_if_ended():
                return {"type": "websocket.disconnect", "code": 1000}  # the frame never reaches the route
            return message

        return guarded

    async def send(self, message: dict) -> None:
        if self.closed:
            return  # closed for the lock or the sign-out: what the route still sends is dropped
        if message["type"] == "websocket.send" and await self._close_if_ended():
            return
        await self._send(message)


def client_ip(request: HTTPConnection) -> str:
    """Address of the real client (SEC-20).

    X-Forwarded-For is only read when the connection comes from a trusted proxy, and
    then from the right: the first address that is not itself a trusted proxy. The
    leftmost entry is whatever the client wrote and can't be trusted.
    """
    peer = request.client.host if request.client else "unknown"
    if not is_ip_in_trusted_proxies(peer):
        return peer
    hops = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not is_ip_in_trusted_proxies(hop):
            return hop
    return hops[0] if hops else peer


def counter_ip(request: HTTPConnection) -> str:
    """The address per-address counters and blocks key on: client_ip, except that behind the
    catalog's tunnel container its visitor header names the visitor (OS9-SECURITY-7)."""
    from backend import bridge_peers

    peer = request.client.host if request.client else ""
    return bridge_peers.tunnel_visitor(peer, request.headers) or client_ip(request)


def request_is_https(request: Request) -> bool:
    """True for HTTPS, trusting X-Forwarded-Proto only from configured reverse proxies (SEC-17)."""
    if request.url.scheme == "https":
        return True
    client = request.client.host if request.client else ""
    return request.headers.get("x-forwarded-proto", "").lower() == "https" and is_ip_in_trusted_proxies(client)


def request_base_url(request: Request) -> str:
    """This server's address as the browser used it, without the trailing slash: https when the
    request came over HTTPS, also through a trusted reverse proxy (request_is_https)."""
    base = str(request.base_url).rstrip("/")
    if request_is_https(request) and base.startswith("http://"):
        return "https://" + base[len("http://") :]
    return base


def _allowed_origins(conn: Any) -> set[str]:
    """This server's own host[:port] plus configured trusted origins (HTTP request or WebSocket)."""
    host = (conn.headers.get("host") or "").lower()
    allowed = {host} | {o.lower().rstrip("/") for o in getattr(config, "CSRF_TRUSTED_ORIGINS", []) or []}
    # Behind a reverse proxy that rewrites Host, trust X-Forwarded-Host from that proxy only.
    client = getattr(getattr(conn, "client", None), "host", "")
    client = client if isinstance(client, str) else ""
    fwd_host = (conn.headers.get("x-forwarded-host") or "").split(",")[0].strip().lower()
    if fwd_host and client and is_ip_in_trusted_proxies(client):
        allowed.add(fwd_host)
    allowed.discard("")
    return allowed


def _origin_in(value: str, allowed: set[str]) -> bool:
    """Full match on host:port (or scheme://host:port), never on the hostname alone."""
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return bool(parsed.netloc) and (
        parsed.netloc.lower() in allowed or f"{parsed.scheme}://{parsed.netloc}".lower() in allowed
    )


def _origin_matches_host(request: Request) -> bool:
    """CSRF check for cookie-authenticated writes: Origin (or Referer) must be this server."""
    allowed = _allowed_origins(request)
    for header in ("origin", "referer"):
        value = request.headers.get(header)
        if value:
            return _origin_in(value, allowed)
    return False


same_origin = _origin_matches_host  # the portal checks its own writes the same way (ADR 0007)

_PUBLIC_API_PATHS = {
    "/api/auth/login",
    "/api/v1/auth/login",
    "/api/auth/mfa/challenge",
    "/api/v1/auth/mfa/challenge",
    "/api/auth/passkey/login/options",  # RES-3: a passkey is its own credential
    "/api/v1/auth/passkey/login/options",
    "/api/auth/passkey/login",
    "/api/v1/auth/passkey/login",
    "/api/auth/users-list",
    "/api/v1/auth/users-list",
    "/api/auth/first-run",
    "/api/v1/auth/first-run",
    # a trial of new network settings: the trial's own key is the credential (hardware/net/managed.py)
    "/api/network/host/keep",
    "/api/v1/network/host/keep",
    "/api/health",
    "/api/v1/health",
    "/api/auth/oidc/config",
    "/api/auth/oidc/login",
    "/api/auth/oidc/callback",
    "/api/csp-report",
    # paired Kiboto boxes: the pairing code or their peer token is the credential (RES-9)
    "/api/fleet/peer/pair",
    "/api/v1/fleet/peer/pair",
    "/api/fleet/peer/summary",
    "/api/v1/fleet/peer/summary",
    "/api/fleet/peer/buddy",
    "/api/v1/fleet/peer/buddy",
    "/api/fleet/peer/unpair",
    "/api/v1/fleet/peer/unpair",
    # the sealed link (ADR 0028): the pairing token, then the key the two boxes share, is the credential
    "/api/fleet/peer/link",
    "/api/v1/fleet/peer/link",
    "/api/fleet/peer/call",
    "/api/v1/fleet/peer/call",
    # the paired NAS of high availability: the pairing key, then the key the two boxes share, is the credential
    "/api/ha/peer/pair",
    "/api/v1/ha/peer/pair",
    "/api/ha/peer/call",
    "/api/v1/ha/peer/call",
    "/api/remotes/oauth/mobile-page",
    "/api/remotes/oauth/mobile-exchange",
    # opened from another box of the household (ADR 0030): the single-use pass is the credential, home and
    # tailnet only (backend/api/boxes.py)
    "/api/auth/box-pass",
    "/api/v1/auth/box-pass",
    # another box of the household taking this box's invite (ADR 0030 M6): the invite's proof is the
    # credential, home network and tailnet only (backend/api/boxes.py)
    "/api/boxes/pairing/answer",
    "/api/v1/boxes/pairing/answer",
}


def is_public_path(path: str) -> bool:
    """API paths that need no session or token. The OpenAPI document marks the same ones (ARC-25)."""
    return (
        path in _PUBLIC_API_PATHS
        or path.startswith(("/api/wallpapers/download/", "/api/v1/wallpapers/download/"))
        # Public share links authenticate with their own token (+ password) (SEC-21)
        or path.startswith(("/api/fs/shared/", "/api/shared/", "/api/v1/fs/shared/", "/api/v1/shared/"))
        # Invite links: the token is the credential; accepting creates the invited account (Batch 6)
        or path.startswith(("/api/invite/", "/api/v1/invite/"))
        or (path.startswith("/api/vms/") and path.endswith(("/console/ws", "/serial/ws", "/desktop/ws")))
        # a Git push's webhook (ADR 0011): the secret in the address is the credential, home network only
        or path.startswith(("/api/docker/git-hook/", "/api/v1/docker/git-hook/"))
        # a film a TV or speaker fetches while it is cast: the token in the address, home network only
        or path.startswith(("/api/cast/media/", "/api/v1/cast/media/"))
        # a PC starting from the network (ADR 0032): a readied PC's address, then its token; home network only
        or path.startswith(("/api/netboot/pc/", "/api/v1/netboot/pc/"))
        # a desktop widget's sandboxed frame (mkt-o): the signed token in the address is the credential
        or path.startswith(("/api/app-widgets/f/", "/api/v1/app-widgets/f/"))
    )


_DOCS_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


def is_ip_in_trusted_proxies(client_ip: str, trusted_list: list[str] | None = None) -> bool:
    """Check if client IP matches configured trusted proxies or CIDR subnets."""
    if not client_ip or client_ip == "unknown":
        return False
    import ipaddress

    proxies = trusted_list if trusted_list is not None else getattr(config, "TRUSTED_PROXIES", ["127.0.0.1", "::1"])
    if client_ip in proxies:
        return True

    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError:
        return False

    for trusted in proxies:
        try:
            if "/" in trusted:
                net = ipaddress.ip_network(trusted, strict=False)
                if ip_obj in net:
                    return True
            else:
                if ip_obj == ipaddress.ip_address(trusted):
                    return True
        except ValueError:
            continue
    return False


# What a session that must change its password may still reach (SEC-23).
_PASSWORD_CHANGE_ALLOWED = {
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/lock"),  # the lock screen works before the password is changed too
    ("POST", "/api/auth/unlock"),
    ("POST", "/api/auth/ticket"),
    ("GET", "/api/security"),
    ("POST", "/api/security"),
    ("GET", "/api/stats"),
    ("GET", "/api/stats/stream"),
    ("GET", "/api/system/identity"),
    ("GET", "/api/system/machine"),
}


# What a session whose role requires two-step sign-in, not yet set up, may still reach.
_MFA_SETUP_ALLOWED = _PASSWORD_CHANGE_ALLOWED | {
    ("GET", "/api/auth/mfa/status"),
    ("POST", "/api/auth/mfa/setup"),
    ("POST", "/api/auth/mfa/enable"),
    # a passkey counts as the second step too (RES-3)
    ("GET", "/api/auth/passkeys"),
    ("POST", "/api/auth/passkeys/options"),
    ("POST", "/api/auth/passkeys"),
}


def _allowed_while_mfa_setup_pending(method: str, path: str) -> bool:
    norm = path.replace("/api/v1/", "/api/").rstrip("/") or "/"
    return method == "OPTIONS" or (method, norm) in _MFA_SETUP_ALLOWED


def password_change_pending(sess: dict[str, Any]) -> bool:
    if not sess or sess.get("is_system") or sess.get("is_proxy_sso"):
        return False
    if sess.get("must_change_password"):
        return True
    return sess.get("role_id") == "superadmin" and config.is_using_default_password()


def _allowed_while_password_change_pending(method: str, path: str, sess: dict[str, Any]) -> bool:
    norm = path.replace("/api/v1/", "/api/").rstrip("/") or "/"
    if (method, norm) in _PASSWORD_CHANGE_ALLOWED or method == "OPTIONS":
        return True
    return method == "POST" and norm == f"/api/users/{sess.get('user_id')}/password"


_WEBDAV_WRITE_METHODS = {"PUT", "DELETE", "MOVE", "COPY", "MKCOL", "PROPPATCH"}
_FS_READONLY_POSTS = ("/api/fs/conflict-check", "/api/fs/checksum", "/api/fs/folder-size")
SESSION_COOKIE = "kiboto_session"


def session_cookie(cookies) -> str:
    """The web session's token from a request's or websocket's cookies: kiboto_session, or the
    the session cookie of before the rebrand a browser still sends (legacy_names)."""
    from backend import legacy_names

    return cookies.get(SESSION_COOKIE) or cookies.get(legacy_names.OLD_SESSION_COOKIE) or ""


CLIENT_IP_CTX: contextvars.ContextVar[str] = contextvars.ContextVar("kiboto_client_ip", default="")
# the request's User-Agent, for the device a file change came from (services/file_activity.py)
CLIENT_UA_CTX: contextvars.ContextVar[str] = contextvars.ContextVar("kiboto_client_ua", default="")


def _is_file_write(path: str, method: str) -> bool:
    """Requests that change files: refused while the ransomware guard has frozen writes (M4)."""
    norm = path.replace("/api/v1/", "/api/")
    if norm.startswith("/webdav"):
        return method in _WEBDAV_WRITE_METHODS
    if norm.startswith("/api/fs/") and method in ("POST", "PUT", "DELETE", "PATCH"):
        return not norm.startswith(_FS_READONLY_POSTS) and "/share-links" not in norm
    return False


_PROXY_WARNED: dict[str, float] = {}


def _refuse_proxy_local_account(user: dict[str, Any]) -> None:
    """Proxy SSO named an account it did not create (B11, SEC-29): warned in 1.11, refused since
    1.12 (D11), so a header can't reach an admin who signs in with a password and two-factor.
    Logged once a day per account."""
    name = str(user.get("username") or "")
    now = time.time()
    if now - _PROXY_WARNED.get(name, 0.0) < 86400:
        return
    _PROXY_WARNED[name] = now
    logger.warning("[Auth] Proxy SSO refused for %s account '%s'", user.get("idp_type") or "local", name)
    try:
        from backend.users_db import log_security_event

        log_security_event(
            "auth.proxy_sso_local_account",
            "warning",
            actor_username=name,
            details={"idp_type": user.get("idp_type") or "local", "refused": True},
        )
    except Exception:
        logger.debug("[Auth] could not log the proxy SSO refusal", exc_info=True)


APP_KEY_SCOPE = "ai:apps"  # the same word as backend.services.ai_apps.SCOPE; a test holds the two together
_APP_ADDRESS = ("/api/ai/openai/", "/api/v1/ai/openai/")


def app_key_off_its_address(sess: dict[str, Any] | None, path: str) -> bool:
    """A key made for an app ("AI for apps") is an API token with that one scope. It works on the
    address for apps and nowhere else (SET-04): every route that only asks for a sign-in used to
    take it, among them its owner's data export, MCP and their Immich connection."""
    return bool(
        sess
        and sess.get("is_api_token")
        and list(sess.get("scopes") or []) == [APP_KEY_SCOPE]
        and not path.startswith(_APP_ADDRESS)
    )


_APP_KEY_ONLY = "This key is for apps: it works on the address for apps only."


_WRITE_FREEZE_CHECK: Any = None


def register_write_freeze_check(fn: Any) -> None:
    """Register a zero-arg callable returning True when file writes are frozen."""
    global _WRITE_FREEZE_CHECK
    _WRITE_FREEZE_CHECK = fn


def _writes_frozen() -> bool:
    check = _WRITE_FREEZE_CHECK
    if check is None:
        return False
    return bool(check())


async def session_hold(
    method: str, path: str, sess: dict[str, Any], is_api: bool = True
) -> tuple[int, str, str] | None:
    """(status, message, error code) for a signed-in request the session may not make yet: a key for
    apps off its address, a locked desktop (session_lock), a password to change or two-step sign-in
    to set up. None when it may. auth_middleware asks for /api; the WebDAV portal and websockets,
    which it does not see, ask the same (OS9-4, OS9-9)."""
    if app_key_off_its_address(sess, path):
        return 403, _APP_KEY_ONLY, "app_key_only"
    from backend import session_lock

    if session_lock.refused(method, path, sess):
        return (
            423,
            "The desktop is locked. Unlock it with your password.",
            session_lock.LOCKED_ERROR,
        )
    from backend import box_session

    if box_session.refused(method, path, sess):  # opened from another box: this box's password first (ADR 0030)
        return 403, box_session.CONFIRM_TEXT, box_session.CONFIRM

    if (
        getattr(config, "ENFORCE_PASSWORD_CHANGE", True)
        and is_api
        and password_change_pending(sess)
        and not _allowed_while_password_change_pending(method, path, sess)
    ):
        return (
            403,
            "Change your password before continuing.",
            "password_change_required",
        )

    from backend import mfa_policy

    if (
        is_api
        and sess.get("role_id") in mfa_policy.required_roles()
        and not _allowed_while_mfa_setup_pending(method, path)
        and await asyncio.to_thread(mfa_policy.setup_pending, sess, get_user_by_id)
    ):
        return 403, "Turn on two-step sign-in before continuing: your role requires it.", "mfa_setup_required"
    return await _helper_hold(method, path, sess)


async def _helper_hold(method: str, path: str, sess: dict[str, Any]) -> tuple[int, str, str] | None:
    """A helper's request outside what helpers may do (helper_access.refusal): 403, and a refused
    change goes into the security log, so Activity shows what the helper tried (mkt-g)."""
    if not helper_access.is_helper(sess):
        return None
    why = helper_access.refusal(method, path)
    if why is None:
        return None
    if method.upper() not in helper_access.READS:
        from backend.users_db import log_security_event

        await asyncio.to_thread(
            log_security_event,
            "helper.refused",
            "blocked",
            actor_id=sess.get("user_id"),
            actor_username=sess.get("username"),
            actor_ip=CLIENT_IP_CTX.get(),
            details={"helper": True, "method": method.upper(), "area": helper_access.area(path), "why": why},
        )
    return 403, helper_access.REFUSED_TEXT, helper_access.REFUSED  # gitleaks:allow (an error slug, not a secret)


async def session_held_back(method: str, path: str, sess: dict[str, Any], is_api: bool = True) -> Any:
    """session_hold as the answer /api gives (423 with the lock header, or 403); None when it may."""
    hold = await session_hold(method, path, sess, is_api)
    if hold is None:
        return None
    from backend import session_lock

    status, message, code = hold
    headers = {session_lock.LOCKED_HEADER: "1"} if status == 423 else None
    if code == helper_access.REFUSED:  # in the reader's language (mkt-g)
        return error_response(status, message, error=code, headers=headers, text=said(code))
    return error_response(status, message, error=code, headers=headers)


WS_HELD_CODE = 4403  # a websocket's close code for "not yet": a password to change, two-step sign-in


async def websocket_held_back(websocket: Any, sess: dict[str, Any] | None) -> tuple[int, str] | None:
    """(close code, reason) for a websocket whose session may not open it yet, as session_hold
    says for the same address over HTTP (OS9-9); None when it may."""
    if not sess:
        return None
    hold = await session_hold("GET", str(getattr(getattr(websocket, "url", None), "path", "") or ""), sess)
    if hold is None:
        return None
    from backend import session_lock

    status, _message, code = hold
    return (session_lock.WS_LOCKED_CODE if status == 423 else WS_HELD_CODE), code


def page_key_refusal(request: Request, path: str, token: str, client_host: str) -> Any:
    """The 403 for a keyed session's token without its page key (ADR 0025), None when it may go on:
    a change needs the key in the header; a read takes a signed address instead (what the browser
    loads by itself: pictures, films, downloads, live streams)."""
    wrote = page_key.write_refused(request.method, path, token, request.headers)
    if not wrote and not page_key.read_refused(
        request.method,
        request.scope.get("path") or path,
        request.scope.get("query_string", b"").decode("latin-1"),
        token,
        request.headers,
    ):
        return None
    logger.log(
        logging.WARNING if wrote else logging.INFO,  # an address kept open past its time is no attack
        "[Auth] Refused %s %s from %s: a session token came without its page key",
        request.method,
        path,
        client_host,
    )
    return error_response(
        403,
        "This page's sign-in has run out. Sign in again.",
        error=page_key.REFUSED,
        headers={page_key.REFUSED_HEADER: "missing"},  # read by the service worker, which has no body parser
    )


async def auth_middleware(request: Request, call_next):
    path = request.url.path

    # Blocked addresses (M5) and the ransomware write freeze (M4) come first
    ip = counter_ip(request)
    CLIENT_IP_CTX.set(ip)
    CLIENT_UA_CTX.set(request.headers.get("user-agent", "")[:400])
    from backend import ip_block

    if ip_block.is_blocked(ip):
        return error_response(403, "This address is blocked. An admin can unblock it under Security.")
    if _is_file_write(path, request.method) and _writes_frozen():
        return error_response(
            423, "Writes are frozen by the ransomware guard. An admin can lift the freeze under Security."
        )

    # Reject oversized bodies early (before the route reads them into memory). Bodies sent
    # without a Content-Length are counted as they arrive by BodySizeLimit.
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit():
        if int(content_length) > body_limit_for(path):
            return error_response(413, "Request body too large.")

    is_api = path.startswith("/api/") or path.startswith("/redfish")
    is_docs = path in _DOCS_PATHS
    is_exempt = is_public_path(path)

    if is_docs and not config.ENABLE_API_DOCS:
        return error_response(404, "Not found.")

    if (is_api and not is_exempt) or is_docs:
        client_host = request.client.host if request.client else "unknown"

        # Reverse Proxy Header SSO (Authelia, Authentik, Traefik, Cloudflare Access)
        if getattr(config, "ENABLE_PROXY_SSO", False) and is_ip_in_trusted_proxies(client_host):
            proxy_user = (
                request.headers.get("Remote-User")
                or request.headers.get("X-Forwarded-User")
                or request.headers.get("X-Forwarded-Preferred-Username")
            )
            # A Kiboto API token sent through the proxy authenticates as that token.
            if proxy_user and not request.headers.get("Authorization", "").startswith("Bearer "):
                proxy_user = proxy_user.strip()
                user = await asyncio.to_thread(get_user_by_username, proxy_user)
                if not user:
                    try:
                        from backend.users_db import create_user

                        email = request.headers.get("Remote-Email") or request.headers.get("X-Forwarded-Email") or ""
                        display_name = request.headers.get("Remote-Name") or proxy_user
                        user = await asyncio.to_thread(
                            create_user,
                            username=proxy_user,
                            display_name=display_name,
                            password=secrets.token_urlsafe(32),
                            email=email,
                            role_id="share_user",
                            idp_type="proxy_sso",
                            idp_sub=proxy_user,
                        )
                    except Exception as e:
                        logger.warning(f"Failed to auto-provision proxy user '{proxy_user}': {e}")
                        user = await asyncio.to_thread(get_user_by_username, proxy_user)

                if user and user.get("idp_type") != "proxy_sso":
                    _refuse_proxy_local_account(user)
                    user = None  # the request goes on unauthenticated: a session or token still works
                if user and user.get("status") == "active" and not account_allowed(user):
                    # the account's sign-in hours hold for proxy sign-in too (COMP-13)
                    return error_response(
                        403, "This account can't be signed in at this time.", error="outside_signin_hours"
                    )
                if user and user.get("status") == "active":
                    # The proxy adds the identity header to every request it lets through, so a
                    # write must come from this server's own pages (same rule as cookie sessions).
                    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _origin_matches_host(request):
                        logger.warning(
                            "[Auth] Blocked cross-site proxy-SSO %s %s from %s", request.method, path, client_host
                        )
                        return error_response(403, "Cross-site request blocked.", error="csrf_blocked")
                    sso_sess = {
                        "user_id": user["id"],
                        "username": user["username"],
                        "role_id": user["role_id"],
                        "scopes": user.get("scopes", []),
                        "is_proxy_sso": True,
                    }
                    from backend.vm_makers import widen

                    sso_sess = widen(sso_sess)
                    request.state.session = sso_sess
                    request.state.user = sso_sess
                    request.state.token = f"sso_{user['username']}"
                    return await call_next(request)

        token = extract_token(request)

        # Warm in-memory hit avoids threadpool hop; cold/due checks run off the event loop (ARC-21)
        sess = get_cached_session_fast(token)
        if sess is None:
            sess = await asyncio.to_thread(get_current_session, token)
        if not sess:
            if path in ("/api/stats", "/api/stats/stream", "/api/metrics"):
                logger.debug("Auth failed for client %s accessing polling route %s", client_host, path)
            else:
                logger.warning("Auth failed for client %s accessing %s", client_host, path)
            return error_response(401, "Unauthorized. Please log in.")
        held = await session_held_back(request.method, path, sess, is_api)
        if held is not None:
            return held

        # CSRF (SEC-17): a write that authenticates only with the browser's cookie must
        # come from this server's own pages. Bearer-token clients are not affected.
        if (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and not request.headers.get("Authorization", "").startswith("Bearer ")
            and session_cookie(request.cookies)
            and not _origin_matches_host(request)
        ):
            logger.warning("[Auth] Blocked cross-site %s %s from %s", request.method, path, client_host)
            return error_response(403, "Cross-site request blocked.", error="csrf_blocked")
        # The page key (APPSVM-1, ADR 0025): a session token alone, as the cookie a program at
        # another port of this address also receives or copied into a Bearer header, does nothing.
        refused = page_key_refusal(request, path, token, client_host)
        if refused is not None:
            return refused

        request.state.session = sess
        request.state.user = sess
        request.state.token = token
        response = await _pass_on(request, call_next, path, token)
        if helper_access.is_helper(sess) and hasattr(response, "body_iterator"):
            response.body_iterator = _until_helper_ends(response.body_iterator, str(sess.get("user_id") or ""))
        return response

    return await call_next(request)


HELPER_STREAM_CHECK_SECS = 10.0


async def _until_helper_ends(body: Any, user_id: str) -> Any:
    """A helper's answer as it goes, stopped once the helper's time is over or was ended: a live
    stream (stats, an app's log) opened before the end does not run past it (mkt-g)."""
    from backend.users_db import helper_ends

    look_at = 0.0
    try:
        async for chunk in body:
            now = time.time()
            if now >= look_at:
                if helper_access.time_over(await asyncio.to_thread(helper_ends, user_id), now):
                    return
                look_at = now + HELPER_STREAM_CHECK_SECS
            yield chunk
    finally:
        closing = getattr(body, "aclose", None)
        if closing is not None:
            await closing()


async def _pass_on(request: Request, call_next, path: str, token: str) -> Any:
    """The rest of the app for a signed-in call, with what its answer carries extra: the
    deprecation headers for API tokens on bare /api, and for a signed address (kv=) a cache
    lifetime no longer than the signature's (PK-1)."""
    deprecation = api_deprecation_headers(path, token)
    left = (
        page_key.signed_secs_left(
            token, request.scope.get("path") or path, request.scope.get("query_string", b"").decode("latin-1")
        )
        if request.method in ("GET", "HEAD")
        else None
    )
    if not deprecation and left is None:
        return await call_next(request)
    response = await call_next(request)
    response.headers.update(deprecation)
    if left is not None:
        response.cache_secs = left
    return response


# ==============================================================================
# RBAC Scope Evaluation & FastAPI Dependencies
# ==============================================================================


def has_scope(user_scopes: list[str], required_scope: str) -> bool:
    """Evaluates whether granted user_scopes satisfy the required_scope.

    Supports:
    - Global wildcard: '*' matches all scopes
    - Global read wildcard: '*:read' matches any ':read' or ':view' scope
    - Domain wildcard: 'storage:*' matches 'storage:read', 'storage:write', 'storage:admin'
    - Permission hierarchy: ':admin' or ':manage' matches ':write' and ':read'; ':write' matches ':read'
    """
    if not user_scopes:
        return False
    if "*" in user_scopes:
        return True
    if required_scope in user_scopes:
        return True

    # Global read wildcard (*:read)
    if "*:read" in user_scopes and (required_scope.endswith(":read") or required_scope.endswith(":view")):
        return True

    # Check domain-level hierarchy (e.g. storage:* matches storage:read)
    if ":" in required_scope:
        domain, action = required_scope.split(":", 1)
        if f"{domain}:*" in user_scopes:
            return True
        # Hierarchy: admin / manage > write > read / view
        if action in ("read", "view"):
            if any(f"{domain}:{act}" in user_scopes for act in ("write", "admin", "manage", "power")):
                return True
        elif action == "write":
            if any(f"{domain}:{act}" in user_scopes for act in ("admin", "manage")):
                return True

    return False


class AuthenticatedPrincipal:
    """Represents an active, authenticated user or service token principal with scopes."""

    def __init__(self, data: dict[str, Any] | None = None, **kwargs):
        payload = dict(data) if isinstance(data, dict) else {}
        payload.update(kwargs)
        self.user_id: str = payload.get("user_id", "")
        self.username: str = payload.get("username", "")
        self.role_id: str = payload.get("role_id", "share_user")
        self.scopes: list[str] = payload.get("scopes", [])
        self.is_api_token: bool = payload.get("is_api_token", False)
        self.is_system: bool = payload.get("is_system", False)
        # COMP-06: an API token limited to these folders reaches nothing outside them, whatever its scopes
        self.folders: list[str] = list(payload.get("folders") or [])
        self.token_id: str = payload.get("token_id", "")
        self.raw_data: dict[str, Any] = payload

    def has_scope(self, scope: str) -> bool:
        return has_scope(self.scopes, scope)

    def has_any_scope(self, *scopes: str) -> bool:
        return any(self.has_scope(s) for s in scopes)

    def __repr__(self) -> str:
        return f"<AuthenticatedPrincipal username={self.username} role={self.role_id} scopes={self.scopes}>"


def get_current_principal(request: Request) -> AuthenticatedPrincipal:
    """FastAPI dependency that returns the AuthenticatedPrincipal from request context."""
    sess = getattr(request.state, "session", None)
    if not sess:
        token = extract_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication credentials required.")
        sess = get_current_session(token)
        if not sess:
            raise HTTPException(status_code=401, detail="Invalid or expired session.")
    if app_key_off_its_address(sess, request.url.path):  # also where the middleware did not run
        raise HTTPException(status_code=403, detail=_APP_KEY_ONLY)

    return AuthenticatedPrincipal(sess)


# what marks a credential that is not a person's own sign-in: an API token, a ticket, the internal token
NON_SESSION_FLAGS = ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system")
SESSION_ONLY = "Only a person signed in to Kiboto can do this, not an API token."


def is_person_session(sess: Any) -> bool:
    """A person's sign-in session (a session dict, or a principal made from one), not an API token,
    a ticket or the internal token: what the person's own settings, sessions and data ask for."""
    data = sess.raw_data if isinstance(sess, AuthenticatedPrincipal) else sess
    return bool(data) and not any(data.get(f) for f in NON_SESSION_FLAGS)


def refuse_unless_person(principal: Any) -> None:
    """403 session_required unless the request comes from a person's own sign-in session."""
    if not is_person_session(principal):
        raise ApiError(403, SESSION_ONLY, "session_required")


# AI decision 10 (owner, 16 Nov 2026): Kib's settings are for administrators only, behind this one
# right on every route; the built-in administrator holds it through "*", other roles only when given it
KIB_MANAGE = "ai:manage"


_NO_CONNECTION = cast(HTTPConnection, None)  # require_scope's dependency called directly, outside a request


def require_scope(*required_scopes: str):
    """FastAPI dependency factory enforcing that the authenticated principal possesses

    at least one of the specified scopes (with wildcard and role resolution).
    """

    def _dependency(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
        conn: HTTPConnection = _NO_CONNECTION,  # FastAPI always passes it; a direct call lends nothing
    ) -> AuthenticatedPrincipal:
        if not required_scopes:
            return principal

        satisfied = any(principal.has_scope(scope) for scope in required_scopes) or (
            conn is not None
            and helper_access.lends(principal, required_scopes, str(conn.scope.get("method") or "GET"), conn.url.path)
        )  # a helper's settings pages and the few changes helpers may make (mkt-g)
        if not satisfied:
            required_str = ", ".join(required_scopes)
            raise HTTPException(
                status_code=403,
                detail=f"Permission denied. Required scope: '{required_str}'. Current role: '{principal.role_id}'.",
            )
        return principal

    _dependency.required_scopes = required_scopes  # type: ignore[attr-defined]  # read by the OpenAPI document (ARC-25)
    return _dependency


def validate_websocket_origin(websocket: Any, is_cookie_auth: bool = False) -> bool:
    """Guards against Cross-Site WebSocket Hijacking (CSWSH).

    If connection was authenticated via Cookie, Origin header is strictly verified against
    the Host header, X-Forwarded-Host, and configured trusted domains/proxies.
    If ticket/token auth is used (which an attacker cannot forge via CSWSH), absence of Origin is permitted.
    """
    origin = websocket.headers.get("origin")
    if not origin:
        return not is_cookie_auth
    # Same rule as the HTTP CSRF check: another port or scheme on this hostname is another site.
    return _origin_in(origin, _allowed_origins(websocket))
