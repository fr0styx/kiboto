"""WebDAV through Kiboto (SEC-34).

rclone serves WebDAV on a loopback port only. Clients keep the address they know, the
WebDAV port (8084), but it is Kiboto that answers there: blocked addresses get 403, a
failed sign-in counts towards blocking the address, and writes feed the ransomware guard,
as they do on the web app's /webdav path. Both paths forward with `forward`.

This module imports nothing from the rest of Kiboto: what it checks and reports goes
through a Gate the WebDAV engine hands it (backend.services.webdav_engine.gate).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import secrets
import socket
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route

logger = logging.getLogger("Kiboto.WebDAV")

METHODS = [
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
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


def _nothing(*_a: Any, **_k: Any) -> None:
    return None


def _no_wait(_name: str, **_kw: Any) -> int:
    return 0


def _home_unknown(_request: Request) -> bool | None:
    return None


@dataclass
class Gate:
    """What the front asks Kiboto: the client's address, whether it is blocked; and what it
    tells it: a failed sign-in, a write for the ransomware guard, a change that succeeded for the
    activity log (`changed`, with what `before` found out before a DELETE was passed on). `wait` is
    how long a name's sign-ins wait (its account's lock, which every door counts into), and
    `user_failed` counts a wrong password for a name; both are told whether the request came from
    home (`home`: None when that is not known), as an account's lock from outside does not hold
    there (OS10-SEC-10)."""

    client_ip: Callable[[Request], str]
    blocked: Callable[[str], bool]
    failed: Callable[[str], Any]
    observe: Callable[..., Any]
    changed: Callable[..., Any] = field(default=_nothing)
    before: Callable[..., Any] = field(default=_nothing)
    wait: Callable[..., int] = field(default=_no_wait)
    user_failed: Callable[..., Any] = field(default=_nothing)
    home: Callable[[Request], bool | None] = field(default=_home_unknown)
    around: Callable[[Any], Any] = field(default=lambda app: app)  # what Kiboto puts around the front of this port


def internal_port(public: int) -> int:
    """The loopback port rclone listens on behind a public one."""
    return public + 10000 if public <= 55535 else public - 10000


# How rclone's WebDAV and SFTP servers keep what is uploaded: in their cache folder first, written into the
# shared folder when the client closes the file. With --vfs-write-back 0 that write is done before the close
# is answered, so a folder that refuses it (or a full disk) reaches the client as an error; after the default
# 5 s it was done in the background, and the client was told the upload had worked.
SERVE_CACHE_FLAGS = ["--vfs-cache-mode", "writes", "--vfs-write-back", "0s", "--dir-cache-time", "10s"]


def auth_proxy_command(script: str) -> str:
    """rclone's --auth-proxy, run by this Python: the image ships the script without the
    execute bit, and rclone then refused every sign-in ("permission denied")."""
    import sys

    return f"{sys.executable} {script}"


# Proof that a sign-in came through this front (OS10-SEC-17). rclone listens on loopback, where any
# local program (a host-network app) could try passwords without the front counting them. The front
# adds this process's secret to the password it passes on; rclone hands the password to the auth
# proxy (rclone_auth_proxy), which got the secret in its environment and refuses a password without
# it before checking anything, so a guess there can never be right.
FRONT_ENV = "KIBOTO_DAV_FRONT"
FRONT_SEP = "\x00"
# A sign-in the front judged to come from home carries this before the secret (OS10-SEC-10): the proxy
# then holds only a lock that holds at home, as the front did. Nobody without the secret can make either.
HOME_PROOF = "home:"
_FRONT_SECRET = secrets.token_urlsafe(24)


def front_env() -> dict[str, str]:
    """The environment rclone (and so its auth proxy) gets: the front's secret."""
    return {FRONT_ENV: _FRONT_SECRET}


def with_front_proof(authorization: str, home: bool = False) -> str:
    """A Basic Authorization header with the front's secret after the password, marked when the
    front judged the request to come from home; others as given."""
    if not authorization.lower().startswith("basic "):
        return authorization
    try:
        pair = base64.b64decode(authorization[6:].strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return authorization
    proof = f"{HOME_PROOF}{_FRONT_SECRET}" if home else _FRONT_SECRET
    return "Basic " + base64.b64encode(f"{pair}{FRONT_SEP}{proof}".encode()).decode()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=None)


def _basic_user(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("basic "):
        return ""
    try:
        return base64.b64decode(auth[6:]).decode("utf-8", "replace").split(":", 1)[0]
    except ValueError:
        return ""


def _new_path(request: Request, prefix: str) -> str:
    """Where a MOVE or COPY goes, as a path below the served root."""
    dest = request.headers.get("destination", "")
    if prefix:
        return urllib.parse.unquote(dest.split(f"{prefix}/", 1)[1]) if f"{prefix}/" in dest else ""
    return urllib.parse.unquote(urllib.parse.urlsplit(dest).path).lstrip("/") if dest else ""


def observe_write(request: Request, path: str, prefix: str, gate: Gate) -> None:
    """Feeds WebDAV renames, deletes and writes to the ransomware guard (M4)."""
    kind = {"MOVE": "rename", "DELETE": "delete", "PUT": "write"}.get(request.method)
    if not kind:
        return
    gate.observe(kind, path, user=_basic_user(request), ip=gate.client_ip(request), new_path=_new_path(request, prefix))


ACTIVITY_METHODS = {"PUT", "DELETE", "MKCOL", "MOVE", "COPY", "GET"}
# what recording a change may run into (a database, a file, a lookup): never the request's problem
_LOG_ERRORS = (OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError, sqlite3.Error)


def tell_changed(request: Request, path: str, prefix: str, gate: Gate, status: int, info: Any) -> None:
    """A change that succeeded, for the activity log; never fails the request."""
    if request.method not in ACTIVITY_METHODS or not 200 <= status < 300:
        return
    try:
        gate.changed(
            method=request.method,
            user=_basic_user(request),
            ip=gate.client_ip(request),
            path=path,
            new_path=_new_path(request, prefix),
            status=status,
            agent=request.headers.get("user-agent", ""),
            info=info,
        )
    except _LOG_ERRORS:  # the change happened; the log must never turn it into an error
        from backend.ignored_errors import ignored

        ignored("backend.services.webdav_front.tell_changed")


def _too_many(wait: int) -> Response:
    return PlainTextResponse(
        "Too many failed sign-ins for this account. Try again later.",
        status_code=429,
        headers={"Retry-After": str(wait)},
    )


async def forward(request: Request, path: str, port: int, gate: Gate, prefix: str = "") -> Response:
    """Sends a request on to rclone at 127.0.0.1:port and streams its answer back.

    prefix is "/webdav" on the web app's port, where the path and the Destination of COPY and
    MOVE are moved to the root rclone serves; on the WebDAV port they reach rclone as sent,
    with the client's Host, which rclone compares the Destination with.

    A name whose sign-ins wait (too many wrong passwords, through any door) is answered here and
    never reaches rclone, which would let a password it has seen before in from its own cache. Such
    a try checks no password, so nothing is counted for it. Every wrong password rclone answers is
    counted here, the ones it answers from its cache without asking Kiboto included."""
    user = _basic_user(request).strip()
    home = gate.home(request) if user else None
    if user:
        wait = await asyncio.to_thread(gate.wait, user, from_home=bool(home))
        if wait > 0:
            return _too_many(wait)
    observe_write(request, path, prefix, gate)
    info = None
    if request.method == "DELETE":  # what a folder held, before it is gone
        try:
            info = await asyncio.to_thread(gate.before, request.method, _basic_user(request), path)
        except _LOG_ERRORS:  # only a count for the activity log: the delete goes on
            from backend.ignored_errors import ignored

            ignored("backend.services.webdav_front.forward")
    target = f"http://127.0.0.1:{port}/{path.lstrip('/')}"
    if request.url.query:
        target = f"{target}?{request.url.query}"
    headers = dict(request.headers)
    # httpx would ask rclone for gzip by itself, and the answer is passed on as it comes: a client
    # that asked for no encoding must get none (PK-2)
    headers.setdefault("accept-encoding", "identity")
    if headers.get("authorization"):  # the proxy holds the lock as this front did: at home or not
        headers["authorization"] = with_front_proof(headers["authorization"], home=bool(home))
    if prefix:
        headers["host"] = f"127.0.0.1:{port}"
        dest = headers.get("destination", "")
        if f"{prefix}/" in dest:
            headers["destination"] = f"http://127.0.0.1:{port}/{dest.split(f'{prefix}/', 1)[1]}"
    client = _client()
    try:
        resp = await client.send(
            client.build_request(request.method, target, headers=headers, content=request.stream()), stream=True
        )
    except httpx.ConnectError:
        await client.aclose()
        return PlainTextResponse("The WebDAV server is not running.", status_code=502)
    if resp.status_code == 401 and user:
        locked = await asyncio.to_thread(gate.wait, user, from_home=bool(home))
        if locked > 0:  # refused for a lock set meanwhile, before any password was checked: no guess
            await resp.aclose()
            await client.aclose()
            return _too_many(locked)
        gate.failed(gate.client_ip(request))
        await asyncio.to_thread(gate.user_failed, user, from_home=home)
    tell_changed(request, path, prefix, gate, resp.status_code, info)

    async def body():
        try:
            if resp.is_stream_consumed:  # an answer the transport read already
                yield resp.content
                return
            async for chunk in resp.aiter_raw():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    out = {k: v for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP}
    return StreamingResponse(body(), status_code=resp.status_code, headers=out)


def front_app(port: int, gate: Gate) -> Starlette:
    """The app that answers on the WebDAV port and forwards to rclone on `port`."""

    async def endpoint(request: Request) -> Response:
        if gate.blocked(gate.client_ip(request)):
            return PlainTextResponse("This address is blocked.", status_code=403)
        return await forward(request, request.path_params.get("path", ""), port, gate)

    return Starlette(routes=[Route("/{path:path}", endpoint, methods=METHODS)])


class Front:
    """Runs front_app on the public WebDAV port in its own thread."""

    def __init__(self) -> None:
        self._server: Any = None
        self._thread: threading.Thread | None = None

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, public: int, internal: int, gate: Gate, host: str = "127.0.0.1") -> None:
        """Binds the port first, so a port in use is an error here, not in the thread."""
        import uvicorn

        from backend.quiet_server import QuietServer

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, public))
        except OSError:
            sock.close()
            raise
        sock.listen(128)
        config = uvicorn.Config(
            gate.around(front_app(internal, gate)),
            log_level="warning",
            access_log=False,
            lifespan="off",
            proxy_headers=False,
        )
        self._server = QuietServer(config)  # wakes once a second when idle (hwidle-1)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [sock]}, daemon=True, name="webdav-front"
        )
        self._thread.start()
        deadline = time.time() + 5
        while not self._server.started and self._thread.is_alive() and time.time() < deadline:
            time.sleep(0.02)
        logger.info("[WEBDAV] Front on port %s forwards to 127.0.0.1:%s", public, internal)

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None
