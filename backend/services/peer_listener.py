"""Friends' Kiboto (ADR 0028): the federation listener on port 8095.

A small app of its own, beside the web port, that answers only `/fed/v1/*`: the sealed call
(`POST /fed/v1/call`, F1), a friend's box taking an invite (`POST /fed/v1/pair`, F2), friends' backups (F4)
and the WebSocket to a shared folder (`/fed/v1/fold/<ticket>`, F6). The sign-in pages, the API and the desktop are not on it: any
other path answers 404. It answers only addresses in Tailscale's ranges that came in through the
mesh VPN's own port (firewall.came_by_mesh, as CalDAV judges them); the firewall opens the port to
the tailnet only, and only while the switch is on. It runs only while the switch is on."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import threading
import time
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from backend.config import logger
from backend.services import fed_pairing, peer_link

MAX_BODY = 1024 * 1024
MAX_PAIR_BODY = 16 * 1024  # a pairing request is a few hundred bytes
CALLS_ROOM = 32  # connections at once for calls, pairing and backups (shared folders have their own room on top)
TAILNETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
MESH_KEEP_SECS = 30.0  # how long "this address came through the mesh VPN" is kept
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
STATUS = {"busy": 429, "off": 409}  # every other refusal: 403

_mesh: dict[str, tuple[float, bool]] = {}
_lock = threading.Lock()
_running: dict[str, Any] = {}  # "server", "thread", "error"


def from_tailnet(host: str) -> bool:
    """An address in Tailscale's ranges that came in through the mesh VPN's own port."""
    try:
        ip = ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if not any(ip in net for net in TAILNETS):
        return False
    now = time.monotonic()
    kept = _mesh.get(str(ip))
    if kept and now - kept[0] < MESH_KEEP_SECS:
        return kept[1]
    from backend.services import firewall

    came = firewall.came_by_mesh(str(ip))
    if len(_mesh) > 1024:
        _mesh.clear()
    _mesh[str(ip)] = (now, came)
    return came


def from_tunnel(host: str) -> bool:
    """A friend's tunnel on this box (ADR 0028 F3): what its friend's network sends to 8095 arrives from
    the tunnel's own address on its own Docker network."""
    from backend.services import fed_tunnel

    return fed_tunnel.is_tunnel_address(str(host).split("%")[0])


def _refused(e: peer_link.LinkError) -> JSONResponse:
    status = STATUS.get(e.key, 403)
    headers = {"Retry-After": str(e.wait)} if e.key == "busy" and e.wait else None
    return JSONResponse({"error": f"fed_{e.key}", "detail": str(e)}, status_code=status, headers=headers)


async def _read(request: Request, limit: int = MAX_BODY) -> bytes | None:
    """The body, or None when it is larger than `limit`."""
    try:
        if int(request.headers.get("content-length") or 0) > limit:
            return None
    except ValueError:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return body


async def _answer(request: Request, limit: int, handler: Any) -> Response:
    """From the tailnet (or a friend's tunnel here) only, a JSON object of at most `limit` bytes,
    answered by `handler(it, address)`."""
    host = request.client.host if request.client else ""
    if not await asyncio.to_thread(lambda: from_tailnet(host) or from_tunnel(host)):
        return JSONResponse({"error": "fed_not_tailnet", "detail": "Only the tailnet."}, status_code=403)
    body = await _read(request, limit)
    if body is None:
        return JSONResponse({"error": "fed_too_large", "detail": "Too large."}, status_code=413)
    try:
        envelope = json.loads(body)
    except ValueError:
        envelope = None
    if not isinstance(envelope, dict):
        return JSONResponse({"error": "fed_bad_message", "detail": "Not a message."}, status_code=400)
    try:
        return JSONResponse(await asyncio.to_thread(handler, envelope, host))
    except peer_link.LinkError as e:
        return _refused(e)


async def _call(request: Request) -> Response:
    return await _answer(request, MAX_BODY, peer_link.answer_call)


async def _pair(request: Request) -> Response:
    return await _answer(request, MAX_PAIR_BODY, fed_pairing.answer_pair)


async def _guarded(request: Request, handler: Any) -> Response:
    """A friend's backup (F4, fed_backup_proxy): from the tailnet or a friend's tunnel here only."""
    host = request.client.host if request.client else ""
    if not await asyncio.to_thread(lambda: from_tailnet(host) or from_tunnel(host)):
        return JSONResponse({"error": "fed_not_tailnet", "detail": "Only the tailnet."}, status_code=403)
    return await handler(request)


async def _nothing(_request: Request) -> Response:
    return PlainTextResponse("Not found.", status_code=404)


def app() -> Starlette:
    """Only POST /fed/v1/call and /fed/v1/pair, friends' backups (/fed/v1/backup/..., F4) and shared
    folders (the WebSocket /fed/v1/fold/<ticket>, F6); everything else is 404 (or 405 for those paths
    with another method)."""
    from backend.incoming import Incoming
    from backend.services import fed_backup_proxy, fed_folders_dav

    return Starlette(
        middleware=[Middleware(Incoming)],
        routes=[
            Route(peer_link.CALL_PATH, _call, methods=["POST"]),
            Route(fed_pairing.PAIR_PATH, _pair, methods=["POST"]),
            *fed_backup_proxy.routes(_guarded),
            *fed_folders_dav.routes(lambda host: from_tailnet(host) or from_tunnel(host)),  # shared folders (F6)
            Route("/{rest:path}", _nothing, methods=ALL_METHODS),
        ],
    )


def _socket(port: int) -> socket.socket:
    """Both address families where the machine has IPv6, else IPv4 only."""
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("::", port))
        except OSError:
            sock.close()
            raise
    except OSError:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", port))  # noqa: S104 (the tailnet check above, and the firewall)
        except OSError:
            sock.close()
            raise
    sock.listen(64)
    return sock


def running() -> bool:
    thread = _running.get("thread")
    return bool(thread and thread.is_alive())


def start(port: int = peer_link.PORT) -> bool:
    """Starts the listener (the port is bound here, so a port in use is said at once). True when it runs."""
    import uvicorn

    from backend.quiet_server import QuietServer
    from backend.services import fed_folders_dav, fed_folders_pipe

    with _lock:
        if running():
            return True
        try:
            sock = _socket(port)
        except OSError as e:
            _running["error"] = str(e)[:200]
            logger.warning("[Federation] Port %s could not be opened: %s", port, e)
            return False
        config = uvicorn.Config(
            app(),
            lifespan="off",
            log_level="warning",
            access_log=False,
            proxy_headers=False,
            server_header=False,
            limit_concurrency=CALLS_ROOM + fed_folders_pipe.MAX_ALL,  # shared folders never take the calls' room
            timeout_keep_alive=5,
            ws_max_size=fed_folders_dav.WS_MAX,  # a shared folder's connection (F6): its frames stay small
            ws_per_message_deflate=False,
        )
        server = QuietServer(config)  # wakes once a second when idle (hwidle-1)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True, name="federation")
        thread.start()
        _running.update(server=server, thread=thread, sock=sock, error="")
    deadline = time.time() + 5
    while not server.started and thread.is_alive() and time.time() < deadline:
        time.sleep(0.02)
    logger.info("[Federation] Listening on port %s for linked boxes", port)
    return running()


def stop() -> None:
    with _lock:
        server, thread, sock = _running.get("server"), _running.get("thread"), _running.get("sock")
        _running.clear()
    if server is not None:
        server.should_exit = True
    if thread is not None:
        thread.join(timeout=5)
    if sock is not None:
        sock.close()


def start_if_enabled() -> bool:
    """At Kiboto's start and when the switch changes: runs while Friends' Kiboto is on, else stopped
    (Manage several boxes alone never opens port 8095: household boxes call the web port)."""
    if peer_link.friends_enabled():
        return start()
    stop()
    return False


def status() -> dict[str, Any]:
    return {"listening": running(), "error": "" if running() else str(_running.get("error") or "")}
