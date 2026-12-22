"""Friends' Kiboto F4 (ADR 0028): the federation listener's way to the friends' backup servers.

`/fed/v1/backup/<account>/<path>` goes to that account's REST server (append-only) and
`/fed/v1/tidy/<account>/<path>` to its tidy server while the tidy window is open; the friend's box
uses them as `rest:http://<this box>:8095/fed/v1/backup/<account>/`. Only from the tailnet or a
friend's tunnel here (as every federation request), only an account this box gave space to, only from
the friend's box it was given to (from_friend; any other address is answered as if there were no such
account, and recorded in the security log), and only its own folder: the first part of the path must be
the account itself, and its server opens only that account with its password (the Authorization header
passes through, never logged).

What the listener holds to besides the server (fed_backup.route): nothing while Friends' Kiboto is
off; nothing for a locked (blocked) or paused account; reading only after the space ended or the
trust was taken back; writing only inside the hours this box accepts; at most the speed this box set
(each account paced on its own); at most MAX_BODY in one request (restic's packs are far smaller)."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from backend.config import logger
from backend.services import fed_backup, fed_tunnel, peer_link
from backend.services import fed_backup_server as server
from backend.services.peer_link import LinkError

BACKUP_PATH = "/fed/v1/backup/{account}/{rest:path}"
TIDY_PATH = "/fed/v1/tidy/{account}/{rest:path}"
METHODS = ["GET", "HEAD", "POST", "PUT", "DELETE"]
MAX_BODY = 512 * 1024 * 1024
TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=600.0, pool=30.0)
_PART = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
PASS_UP = ("authorization", "content-type", "content-length", "accept", "range")
PASS_DOWN = ("content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified")
TUNNELS_KEEP_SECS = 30.0  # how long the tunnels' addresses here are kept (a miss looks again after 2 s)
REFUSED_LOG_SECS = 600.0  # one security-log line per account and address in this time
_paces: dict[str, list[float]] = {}  # account short -> [bytes per second, the time the next byte may go]
_client: dict[str, httpx.AsyncClient] = {}
_tunnels: dict[str, Any] = {"at": -1e9, "by": {}}  # friend's tunnel short -> its address here
_logged: dict[tuple[str, str], float] = {}  # (account, address) -> when its refusal was last logged


def clean(account: str, rest: str) -> str:
    """The path on the account's server, or "" when it is not one: the account first, then restic's
    own names (config, keys/, data/, snapshots/, index/, locks/), never a way out of the account."""
    parts = [p for p in str(rest or "").split("/") if p != ""]
    if not re.fullmatch(r"kbf[a-f0-9]{8}", account or ""):
        return ""
    if any(p in (".", "..") or not _PART.match(p) for p in parts):
        return ""
    tail = "/".join(parts) + ("/" if str(rest).endswith("/") and parts else "")
    return f"/{account}/{tail}"


async def pace(short: str, size: int, mbit: int) -> None:
    """Waits so the account's data goes at most `mbit` Mbit/s (0: no limit)."""
    if mbit <= 0 or size <= 0:
        return
    rate = mbit * 125_000.0
    now = time.monotonic()
    slot = _paces.setdefault(short, [rate, now])
    slot[0] = rate
    start = max(slot[1], now)
    slot[1] = start + size / rate
    if start > now:
        await asyncio.sleep(start - now)


async def _body(request: Request, short: str, mbit: int, seen: list[int]) -> AsyncIterator[bytes]:
    async for chunk in request.stream():
        seen[0] += len(chunk)
        if seen[0] > MAX_BODY:
            raise ValueError("too large")
        await pace(short, len(chunk), mbit)
        yield chunk


async def _paced(upstream: httpx.Response, short: str, mbit: int) -> AsyncIterator[bytes]:
    async for chunk in upstream.aiter_raw():
        await pace(short, len(chunk), mbit)
        yield chunk


def _tunnel_address(short: str, again: bool = False) -> str:
    """The address of this box's tunnel to that friend (F3: what the friend's box sends arrives from it)."""
    now = time.monotonic()
    age = now - float(_tunnels["at"])
    if age > TUNNELS_KEEP_SECS or (again and age > 2.0):
        try:
            _tunnels["by"] = {t["short"]: t["ip"] for t in fed_tunnel.tunnels() if t["ip"] and t["running"]}
        except LinkError:
            _tunnels["by"] = {}
        _tunnels["at"] = now
    return str(_tunnels["by"].get(short) or "")


def friend_addresses(peer: str, rec: dict[str, Any], again: bool = False) -> set[str]:
    """Where the friend's box a space was given to sends from: the tailnet address it is linked at, or
    across two Headscale servers this box's tunnel to it; once unpaired, the address its space kept
    (same tailnet only, fed_backup.reached_from)."""
    link = peer_link.link(peer)
    if link is None:
        return {str(a) for a in rec.get("reached_from") or []}
    if link.get("fed_tunnel"):
        found = _tunnel_address(str(link["fed_tunnel"]), again)
    else:
        found = fed_backup.paired_from(link)
    return {found} if found else set()


def _log_refused(account: str, rec: dict[str, Any], address: str) -> None:
    """Into the security log, once per account and address in REFUSED_LOG_SECS: the box's name and the
    address, never the request's header or path."""
    now = time.monotonic()
    key = (account, address)
    if now - _logged.get(key, -1e9) < REFUSED_LOG_SECS:
        return
    if len(_logged) > 256:
        _logged.clear()
    _logged[key] = now
    logger.warning("[Federation] a request for %s's backup came from another address and was refused", rec.get("name"))
    import sqlite3

    from backend.users_db import log_security_event

    try:
        details = {"box": str(rec.get("name") or "")[:64], "account": account, "reason": "another_address"}
        log_security_event("federation.backup_refused", "failure", actor_ip=address[:64], details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Federation] could not write the security log", exc_info=True)


def from_friend(account: str, host: str) -> bool:
    """Whether a request for this account came from the friend's box it was given to (defence in depth
    beside the account's own password and the server's private repositories). An account this box does
    not keep is left to fed_backup.route to refuse."""
    try:
        peer, rec = fed_backup.by_user(account)
    except KeyError:
        return True
    address = fed_backup.plain_address(host)
    found = friend_addresses(peer, rec)
    if address and address not in found:
        found = friend_addresses(peer, rec, again=True)  # a tunnel made anew has a new address
    if address and address in found:
        return True
    _log_refused(account, rec, address or str(host or "")[:64])
    return False


def _route(account: str, method: str, tidy: bool, host: str) -> tuple[str, int, str]:
    """fed_backup.route for the friend's box the account was given to; any other box is told there is no
    such account (it learns nothing about it: paused, locked, ended)."""
    if not from_friend(account, host):
        raise fed_backup.Refused(404, "no_account")
    return fed_backup.route(account, method, tidy)


def _refused(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"error": f"fed_backup_{reason}", "detail": reason.replace("_", " ")}, status_code=status)


def client() -> httpx.AsyncClient:
    """One client for the listener's own loop (no proxy from the environment: the servers are local)."""
    if "c" not in _client:
        _client["c"] = httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, follow_redirects=False)
    return _client["c"]


async def forward(request: Request, tidy: bool) -> Response:
    """One request of a friend's box to its backup server here (the listener has checked it came from
    the tailnet or a friend's tunnel)."""
    account = str(request.path_params.get("account") or "")
    path = clean(account, str(request.path_params.get("rest") or ""))
    if not path:
        return _refused(404, "no_account")
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _refused(413, "too_large")
    except ValueError:
        return _refused(400, "bad_length")
    host = request.client.host if request.client else ""
    try:
        ip, mbit, short = await asyncio.to_thread(_route, account, request.method, tidy, host)
    except fed_backup.Refused as e:
        return _refused(e.status, e.reason)
    headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_UP}
    seen = [0]
    body = _body(request, short, mbit, seen) if request.method in ("POST", "PUT") else None
    url = f"http://{ip}:{server.PORT}{path}"
    try:
        built = client().build_request(request.method, url, headers=headers, content=body)
        upstream = await client().send(built, stream=True)
    except ValueError:
        return _refused(413, "too_large")
    except httpx.HTTPError:
        return _refused(502, "server_away")
    if request.method in ("POST", "PUT", "DELETE") and upstream.status_code < 300:
        fed_backup.count(short, max(seen[0], 1))
    down = {k: v for k, v in upstream.headers.items() if k.lower() in PASS_DOWN}
    return StreamingResponse(
        _paced(upstream, short, mbit),
        status_code=upstream.status_code,
        headers=down,
        background=BackgroundTask(upstream.aclose),
    )


async def backup(request: Request) -> Response:
    return await forward(request, tidy=False)


async def tidy(request: Request) -> Response:
    return await forward(request, tidy=True)


def routes(guard: Any) -> list[Any]:
    """The listener's routes for friends' backups; `guard(request, handler)` checks where it came from."""
    from starlette.routing import Route

    async def backup_route(request: Request) -> Response:
        return await guard(request, backup)

    async def tidy_route(request: Request) -> Response:
        return await guard(request, tidy)

    return [Route(BACKUP_PATH, backup_route, methods=METHODS), Route(TIDY_PATH, tidy_route, methods=METHODS)]
