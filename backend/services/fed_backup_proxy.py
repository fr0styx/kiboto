"""Friends' Kiboto F4 (ADR 0028): the federation listener's way to the friends' backup servers.

`/fed/v1/backup/<account>/<path>` goes to that account's REST server (append-only) and
`/fed/v1/tidy/<account>/<path>` to its tidy server while the tidy window is open; the friend's box
uses them as `rest:http://<this box>:8095/fed/v1/backup/<account>/`. Only from the tailnet or a
friend's tunnel here (as every federation request), only an account this box gave space to, and only
its own folder: the first part of the path must be the account itself, and its server opens only
that account with its password (the Authorization header passes through, never logged).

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

from backend.services import fed_backup
from backend.services import fed_backup_server as server

BACKUP_PATH = "/fed/v1/backup/{account}/{rest:path}"
TIDY_PATH = "/fed/v1/tidy/{account}/{rest:path}"
METHODS = ["GET", "HEAD", "POST", "PUT", "DELETE"]
MAX_BODY = 512 * 1024 * 1024
TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=600.0, pool=30.0)
_PART = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
PASS_UP = ("authorization", "content-type", "content-length", "accept", "range")
PASS_DOWN = ("content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified")
_paces: dict[str, list[float]] = {}  # account short -> [bytes per second, the time the next byte may go]
_client: dict[str, httpx.AsyncClient] = {}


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
    try:
        ip, mbit, short = await asyncio.to_thread(fed_backup.route, account, request.method, tidy)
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
