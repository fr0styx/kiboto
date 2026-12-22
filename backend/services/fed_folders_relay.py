"""Friends' Kiboto F6 (ADR 0028): the relay between this box's mounts of friends' folders and their boxes.

rclone mounts a friend's folder as a WebDAV remote whose only way out is this relay's unix socket (in a
folder only Kiboto opens), with a password of that folder's own. For each request the relay:

- finds the folder by its share id and checks that password;
- has a ticket from the friend's box (`fold.open` over the sealed link: a ticket id, a secret, and the
  box's TLS certificate with its box key's signature, checked against the key pinned at pairing), asked
  again before it runs out and after the friend's box restarted;
- sends the request over TLS that trusts that certificate alone, inside a WebSocket to the friend's
  federation listener (`/fed/v1/fold/<ticket>`), through the friend's tunnel when the friend is on another
  network (F3). A local socket per folder (`b-<share>`) turns each TLS connection into one WebSocket;
- names the person of this box who changed the path (fed_folders_who) with each change: the friend's box
  records it, never trusts it;
- refuses at once the requests of a sync keeping the folder in step (F7, fed_folders_sync) once that sync
  was stopped, by the X-Kiboto-Sync its rclone sends (never passed on), and passes the file times such a
  sync sends (X-OC-Mtime) both ways.

When the friend's box can't be reached the request fails at once (502), and rclone says so.

A file changed on the friend's box while rclone still holds its old size (its folder listing is kept a
few seconds): rclone refuses a range whose Content-Range names another complete length and asks again
and again (about 40 s), then says Input/output error. So the relay sends the range without the complete
length (`bytes a-b/*`, as HTTP allows): a file that grew or changed in place reads at once, as far as
rclone knows it, and in full once its listing is fresh. A file that shrank sends fewer bytes than
asked: the range goes without a Content-Range, so rclone sees the short read at once instead of
retrying for 40 s (`_range_down`). Only a PUT's body goes on, so no other request says it has one."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import os
import re
import ssl
import time
import urllib.parse
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from backend.config import logger
from backend.services import fed_folders, fed_folders_in, fed_folders_pipe, fed_folders_who, peer_link
from backend.services.peer_link import LinkError

METHODS = [
    "OPTIONS",
    "PROPFIND",
    "GET",
    "HEAD",
    "PUT",
    "DELETE",
    "MKCOL",
    "MOVE",
    "COPY",
    "PROPPATCH",
    "LOCK",
    "UNLOCK",
]
CHANGES = frozenset({"PUT", "DELETE", "MKCOL", "MOVE"})
# x-oc-mtime: a sync keeping a friend's folder in step (F7) sends each file's time with it
PASS_UP = (
    "depth",
    "overwrite",
    "content-type",
    "content-length",
    "range",
    "accept",
    "if-match",
    "if-none-match",
    "x-oc-mtime",
)
PASS_DOWN = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "etag",
    "last-modified",
    "dav",
    "allow",
    "x-oc-mtime",
)
_RANGE = re.compile(r"^bytes=(\d+)-(\d+)$")
_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
RENEW_SECS = 300  # a ticket with less than this left is asked for again
OPEN_SECS = 8.0
TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=600.0, pool=30.0)
WS_MAX = 1024 * 1024

_tickets: dict[str, dict[str, Any]] = {}  # share id -> ticket, secret, cert, sha, until, peer
_clients: dict[str, tuple[str, httpx.AsyncClient]] = {}  # share id -> (certificate's sha, client)
_bridges: dict[str, Any] = {}  # share id -> its local socket's server (in the relay's own loop)
_slots: dict[str, tuple[Any, asyncio.Semaphore]] = {}  # friend's box -> (the relay's loop, its connections at once)


def ensure() -> str:
    """The relay runs (started when a friend's folder is first mounted)."""
    return fed_folders_pipe.serve(fed_folders_in.RELAY, app(), None, "relay")


def _password(header: str) -> str:
    kind, _, value = str(header or "").partition(" ")
    if kind.lower() != "basic":
        return ""
    try:
        return base64.b64decode(value.strip()).decode().partition(":")[2]
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""


def _ticket(folder: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """A ticket of the friend's box for this folder (kept until RENEW_SECS before it runs out)."""
    now = time.time() if now is None else now
    sid, peer = str(folder["id"]), str(folder.get("peer") or "")
    kept = _tickets.get(sid)
    if kept and kept["peer"] == peer and kept["until"] - now > RENEW_SECS:
        return kept
    rec = peer_link.link(peer)
    if rec is None:
        raise LinkError("not_linked", "That box is not linked.")
    said = peer_link.call(peer, "fold.open", {"share": sid})
    if not isinstance(said, dict) or said.get("gone"):
        raise LinkError("gone", "That folder is no longer shared with this box.")
    cert = fed_folders.checked_cert(
        str(rec.get("box_pub") or ""), str(said.get("cert") or ""), str(said.get("sig") or "")
    )
    if not cert or not str(said.get("ticket") or "") or not str(said.get("secret") or ""):
        raise LinkError("bad_link", "The other box's folder server could not be trusted.")
    until = min(float(said.get("until") or 0), now + fed_folders.TICKET_SECS)
    kept = {
        "ticket": str(said["ticket"]),
        "secret": str(said["secret"]),
        "cert": cert,
        "sha": hashlib.sha256(cert.encode()).hexdigest(),
        "until": until,
        "peer": peer,
    }
    _tickets[sid] = kept
    return kept


def drop(sid: str) -> None:
    """Forget the ticket (the next request asks again): the friend's box restarted, or refused it."""
    _tickets.pop(sid, None)


def _ws_url(rec: dict[str, Any], ticket: str) -> str:
    base = str(rec.get("url") or "")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "http" or not parsed.netloc:
        raise LinkError("bad_link", "That box has no address for its listener.")
    return f"ws://{parsed.netloc}{fed_folders.FOLD_PATH.format(ticket=ticket)}"


def _proxy(rec: dict[str, Any]) -> str | None:
    """A friend on another network: its tunnel's proxy (F3), the only way out for that friend."""
    if rec.get("transport") != "headscale" or not rec.get("fed_tunnel"):
        return None
    from backend.services import fed_tunnel

    return fed_tunnel.proxy(str(rec["fed_tunnel"]))


async def _connect(kept: dict[str, Any]) -> Any:
    """The WebSocket to the friend's listener for that ticket (through its tunnel when it has one)."""
    from websockets.asyncio.client import connect

    rec = peer_link.link(str(kept.get("peer") or ""))
    if rec is None:
        raise LinkError("not_linked", "That box is not linked.")
    url, proxy = _ws_url(rec, kept["ticket"]), await asyncio.to_thread(_proxy, rec)
    return await connect(url, proxy=proxy, open_timeout=OPEN_SECS, max_size=WS_MAX, compression=None, ping_interval=20)


async def _bridge(sid: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One TLS connection of the relay's client, carried in one WebSocket to the friend's listener."""
    kept = _tickets.get(sid)
    if not kept:
        writer.close()
        return
    # never more at once than the friend's listener lets one box have: a connection waits for room
    loop = asyncio.get_running_loop()
    have = _slots.get(kept["peer"])
    if have is None or have[0] is not loop:  # a relay started again has a loop of its own
        have = _slots[kept["peer"]] = (loop, asyncio.Semaphore(fed_folders_pipe.MAX_PER_BOX))
    async with have[1]:
        await _bridge_open(sid, kept, writer, reader)


async def _bridge_open(
    sid: str, kept: dict[str, Any], writer: asyncio.StreamWriter, reader: asyncio.StreamReader
) -> None:
    from websockets.exceptions import ConnectionClosed, WebSocketException

    try:
        ws = await _connect(kept)
    except (OSError, LinkError, WebSocketException, TimeoutError) as e:
        logger.info("[Federation] A friend's folder could not be reached: %s", type(e).__name__)
        drop(sid)
        writer.close()
        return

    async def receive() -> bytes | None:
        try:
            got = await ws.recv(decode=False)
        except ConnectionClosed:
            return None
        return got if isinstance(got, bytes) else bytes(got)

    try:
        await fed_folders_pipe.carry(receive, ws.send, reader, writer, peer=kept["peer"], share=sid)
    finally:
        with contextlib.suppress(Exception):
            await ws.close()


async def _client(sid: str, kept: dict[str, Any]) -> httpx.AsyncClient:
    """The client for that folder: TLS that trusts the friend's certificate alone, over the folder's socket."""
    if sid not in _bridges:
        path = fed_folders_pipe.socket_path(f"b-{sid}")
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        _bridges[sid] = await asyncio.start_unix_server(lambda r, w: _bridge(sid, r, w), path=path)
        os.chmod(path, 0o600)
    have = _clients.get(sid)
    if have and have[0] == kept["sha"]:
        return have[1]
    if have:
        await have[1].aclose()
    ctx = ssl.create_default_context(cadata=kept["cert"])
    ctx.check_hostname = False  # the one certificate the box key signed is the only one trusted
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    transport = httpx.AsyncHTTPTransport(uds=fed_folders_pipe.socket_path(f"b-{sid}"), verify=ctx, retries=0)
    client = httpx.AsyncClient(transport=transport, timeout=TIMEOUT, trust_env=False, follow_redirects=False)
    _clients[sid] = (kept["sha"], client)
    return client


def person_name(username: str) -> str:
    """A person's name as the friend's box shows it ("Jo"); their account name when it has none."""
    import sqlite3

    from backend.users_db import get_user_by_username

    if not username:
        return ""
    try:
        user = get_user_by_username(username) or {}
    except (OSError, sqlite3.Error):
        user = {}
    return str(user.get("display_name") or username)[:64]


def _person(folder: dict[str, Any], method: str, rest: str, destination: str) -> str:
    if method not in CHANGES:
        return ""
    remote = str(folder.get("remote") or "")
    found = fed_folders_who.person(remote, rest)
    if not found and destination:
        found = fed_folders_who.person(remote, destination)
    return person_name(found)


def _range_down(asked: str, status: int, down: dict[str, str]) -> dict[str, str]:
    """The headers of a range as rclone is sent it: the complete length left out (the file may have
    changed since rclone listed it), and no Content-Range at all when the friend's box sent less than a
    range that rclone asked up to its own idea of the end (the file shrank)."""
    key = next((k for k in down if k.lower() == "content-range"), "")
    got = _CONTENT_RANGE.match(down.get(key, "").strip()) if key else None
    if status != 206 or got is None:
        return down
    out = dict(down)
    want = _RANGE.match(str(asked or "").strip())
    if want and int(got.group(2)) < int(want.group(2)):
        out.pop(key)
        return out
    out[key] = f"bytes {got.group(1)}-{got.group(2)}/*"
    return out


def _refused(status: int, reason: str) -> Response:
    return Response(status_code=status, headers={"X-Kiboto-Refused": reason})


def _destination(header: str, sid: str) -> tuple[str, str]:
    """A MOVE's Destination for the friend's box, and the path inside the folder ('', '' when none)."""
    if not header:
        return "", ""
    path = urllib.parse.urlsplit(header).path
    head = f"/{sid}/"
    if not (path + "/").startswith(head):
        raise ValueError("another folder")
    return f"https://{fed_folders.TLS_NAME}{path}", urllib.parse.unquote(path[len(head) :])


async def handle(request: Request) -> Response:
    sid = str(request.path_params.get("share") or "")
    rest = str(request.path_params.get("rest") or "")
    folder = await asyncio.to_thread(fed_folders_in.by_share, sid)
    if folder is None or not fed_folders_in.password_ok(folder, _password(request.headers.get("authorization", ""))):
        return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="kiboto"'})
    if not peer_link.friends_enabled():
        return _refused(503, "off")
    if fed_folders_in.halted(request.headers.get("x-kiboto-sync", "").strip()):
        return _refused(409, "sync_stopped")  # a sync of this folder (F7) was stopped: its run ends here
    method = request.method.upper()
    try:
        dest, dest_rel = _destination(request.headers.get("destination", ""), sid)
    except ValueError:
        return _refused(403, "other_share")
    try:
        kept = await asyncio.to_thread(_ticket, folder)
    except LinkError as e:
        return _refused(404 if e.key == "gone" else 502, e.key)
    headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_UP}
    headers["authorization"] = f"Bearer {kept['secret']}"
    if dest:
        headers["destination"] = dest
    who = await asyncio.to_thread(_person, folder, method, rest, dest_rel)
    if who:
        headers["x-kiboto-person"] = who
    url = f"https://{fed_folders.TLS_NAME}/{sid}/" + urllib.parse.quote(rest, safe="/")
    body = request.stream() if method in ("PUT",) else None
    if body is None:  # a PROPFIND's own body is not sent on (the folder server answers the same props to all)
        headers.pop("content-length", None)
    for attempt in (1, 2):
        client = await _client(sid, kept)
        try:
            built = client.build_request(method, url, headers=headers, content=body)
            upstream = await client.send(built, stream=True)
        except httpx.HTTPError as e:
            drop(sid)  # a restarted friend's box has a new certificate and forgot its tickets
            if attempt == 2 or body is not None:
                logger.info("[Federation] A friend's folder did not answer: %s", type(e).__name__)
                return _refused(502, "away")
            try:
                kept = await asyncio.to_thread(_ticket, folder)
            except LinkError as e2:
                return _refused(502, e2.key)
            headers["authorization"] = f"Bearer {kept['secret']}"
            continue
        if upstream.status_code == 401 and attempt == 1 and body is None:
            await upstream.aclose()
            drop(sid)
            try:
                kept = await asyncio.to_thread(_ticket, folder)
            except LinkError as e:
                return _refused(404 if e.key == "gone" else 502, e.key)
            headers["authorization"] = f"Bearer {kept['secret']}"
            continue
        down = {k: v for k, v in upstream.headers.items() if k.lower() in PASS_DOWN}
        down = _range_down(request.headers.get("range", ""), upstream.status_code, down)
        return StreamingResponse(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            headers=down,
            background=BackgroundTask(upstream.aclose),
        )
    return _refused(502, "away")


def app() -> Starlette:
    return Starlette(
        routes=[
            Route("/{share:str}", handle, methods=METHODS),
            Route("/{share:str}/{rest:path}", handle, methods=METHODS),
        ]
    )
