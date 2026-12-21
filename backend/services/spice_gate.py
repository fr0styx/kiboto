"""SPICE through Kiboto (ADR 0031): tickets, sessions, and the one way in to a machine's SPICE socket.

A machine with SPICE on serves it on a unix socket only Kiboto reaches (vm_spice.spice_socket). A
person who may open the machine's screen asks for a ticket ("zsp_" + 32 hex, 60 seconds until first
use); Kiboto sets a fresh SPICE password at the same time (it expires in 60 seconds too). The first
connection with the ticket must be SPICE's main channel; the ticket then is the session, and the
machine's other channels (display, inputs, sound, USB) join it from the same address while the main
channel lives, at most MAX_SOCKETS at once. The password then stops expiring (late channels need it)
and is replaced by one nobody knows the moment the main channel closes. SPICE serves one viewer: a
new ticket closes the machine's older session ("taken over").

Remote Viewer comes in through the web port: `CONNECT kb-<ticket hex>` (web_front.DualListener hands
such a connection here), the answer 200, then TLS with Kiboto's own SPICE certificate
(local_tls.ensure_spice). The host and port in the CONNECT line are never dialled: only the ticket
is read from it, and the target is always that ticket's machine's socket. CONNECT is accepted from
the home network and the tailnet only; 20 refusals from one address in 5 minutes refuse it for 10.

The ticket travels in plain text in the CONNECT line; the password only inside TLS (or HTTPS for the
browser), so a ticket seen on the wire opens nothing. Tickets and passwords are never logged."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import re
import secrets
import socket
import ssl
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend import rate_limit
from backend.config import logger
from backend.services import vm_spice

PREFIX = "zsp_"
TICKET_SECS = 60
MAX_SOCKETS = 24  # main, inputs, playback, record, 4 displays + 4 cursors, 4 USB, port/webdav
LINK_BYTES = 22  # SpiceLinkHeader (16) + SpiceLinkMess up to channel_type and channel_id
LINK_SECS = 10.0
CHUNK = 65536
CHANNEL_MAIN = 1
HEAD_MAX = 4096
HEAD_SECS = 5.0
TLS_SECS = 15.0
CTX_SECS = 600.0  # the SPICE certificate is looked at again after this long
FAILS, FAIL_WINDOW, BLOCK_SECS = 20, 300, 600
_LINE = re.compile(rb"^CONNECT kb-([0-9a-f]{32})(?::\d{1,5})? HTTP/1\.[01]\r\n")
_TICKET = re.compile(r"^zsp_([0-9a-f]{32})$")

Qmp = Callable[..., dict[str, Any]]


class Refused(Exception):
    """A connection the gate will not pipe; `reason` is short ASCII (a WebSocket close reason)."""

    def __init__(self, reason: str, status: str = "403 Forbidden") -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


class Client(Protocol):
    """One connection from a viewer: a WebSocket (the browser) or a TLS stream (Remote Viewer)."""

    async def read(self) -> bytes: ...  # b"" at its end

    async def write(self, data: bytes) -> None: ...

    async def close(self, reason: str) -> None: ...


@dataclass
class Session:
    key: str  # the ticket's 32 hex
    vm_id: str
    user_id: str
    username: str
    kind: str  # "browser" or "app"
    ip: str
    created: float
    main_open: bool = False
    opened: float = 0.0
    ended: bool = False
    ending: str = ""  # why it was ended from outside (a newer ticket, the machine gone)
    stops: dict[asyncio.Event, asyncio.AbstractEventLoop] = field(default_factory=dict)  # one per connection


_LOCK = threading.Lock()
_SESSIONS: dict[str, Session] = {}
_NEWEST: dict[str, str] = {}  # machine id -> its newest ticket's key (only that one drops the password)
_CTX: list[Any] = [None, 0.0]  # the SPICE TLS context and when it was made


def qmp_for(vm_id: str) -> Qmp:
    from backend.services import vm_qemu

    return functools.partial(vm_qemu._qmp_command, vm_id)


def _expired(s: Session, now: float) -> bool:
    return not s.main_open and now - s.created > TICKET_SECS


def _prune(now: float) -> None:
    for key in [k for k, s in _SESSIONS.items() if _expired(s, now)]:
        _SESSIONS.pop(key, None)


def issue(vm_id: str, user_id: str, username: str, ip: str, kind: str, qmp: Qmp) -> tuple[str, str]:
    """A ticket and the SPICE password for one new session; the machine's older session ends.
    Raises RuntimeError when QEMU refuses the password."""
    password = vm_spice.one_time_password(qmp)
    key = secrets.token_hex(16)
    now = time.time()
    with _LOCK:
        _prune(now)
        older = [s for s in _SESSIONS.values() if s.vm_id == vm_id]
        _SESSIONS[key] = Session(key, vm_id, str(user_id or ""), str(username or ""), kind, ip, now)
        _NEWEST[vm_id] = key
    for s in older:
        end(s, "taken over")
    return PREFIX + key, password


def end(s: Session, reason: str) -> None:
    """Closes every connection of a session (from any thread); its main channel's close does the rest."""
    with _LOCK:
        s.ending = s.ending or reason
        if not s.main_open:
            _SESSIONS.pop(s.key, None)
        held = list(s.stops.items())
    for stop, loop in held:
        with contextlib.suppress(RuntimeError):  # its loop has closed: the connection is gone with it
            loop.call_soon_threadsafe(stop.set)


def live(vm_id: str) -> bool:
    with _LOCK:
        return any(s.vm_id == vm_id and s.main_open and not s.ended for s in _SESSIONS.values())


def ticket_key(ticket: str) -> str:
    m = _TICKET.match(ticket or "")
    return m.group(1) if m else ""


def machine_of(key: str, kind: str) -> str:
    """The machine a ticket's session of this kind ("app" or "browser") is for, or "" (none, ended)."""
    with _LOCK:
        s = _SESSIONS.get(key)
        return s.vm_id if s is not None and not s.ended and s.kind == kind else ""


def _find(key: str, ip: str) -> Session:
    """The session a connection names, if it may join it now."""
    now = time.time()
    with _LOCK:
        _prune(now)
        s = _SESSIONS.get(key)
        if s is None or s.ended:
            raise Refused("expired", "410 Gone")
        if s.ip != ip:
            raise Refused("refused")
        if len(s.stops) >= MAX_SOCKETS:
            raise Refused("too many", "429 Too Many Requests")
        return s


def channel_type(link: bytes) -> int:
    """The channel a SPICE link message asks for (1 = main), from its first LINK_BYTES."""
    if len(link) < LINK_BYTES or link[:4] != b"REDQ":
        raise Refused("refused")
    return link[20]


async def _first_bytes(client: Client) -> bytes:
    data = b""
    while len(data) < LINK_BYTES:
        got = await client.read()
        if not got:
            raise Refused("refused")
        data += got
    return data


def _join(s: Session, link: bytes) -> tuple[bool, asyncio.Event]:
    """Counts this connection in its session: whether it is the main channel, and what ends it."""
    main = channel_type(link) == CHANNEL_MAIN
    stop = asyncio.Event()
    with _LOCK:
        if s.ended or s.ending:
            raise Refused(s.ending or "expired", "410 Gone")
        if main == s.main_open:  # the first must be main, and main comes once
            raise Refused("refused")
        if len(s.stops) >= MAX_SOCKETS:
            raise Refused("too many")
        if main:
            s.main_open, s.opened = True, time.time()
        s.stops[stop] = asyncio.get_running_loop()
    return main, stop


async def _pipe(client: Client, path: str, first: bytes, stop: asyncio.Event) -> None:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(path), 3.0)
    except (OSError, TimeoutError):
        raise Refused("not running", "502 Bad Gateway") from None
    writer.write(first)

    async def up() -> None:
        while data := await client.read():
            writer.write(data)
            await writer.drain()

    async def down() -> None:
        while data := await reader.read(CHUNK):
            await client.write(data)

    tasks = [asyncio.ensure_future(up()), asyncio.ensure_future(down()), asyncio.ensure_future(stop.wait())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        with contextlib.suppress(OSError, ConnectionError):
            await writer.wait_closed()


async def attach(key: str, client: Client, ip: str) -> None:
    """Pipes one viewer connection to its session's machine; returns when either side ends."""
    s = _find(key, ip)
    first = await asyncio.wait_for(_first_bytes(client), LINK_SECS)
    main, stop = _join(s, first)
    reason = "closed"
    try:
        if main:
            await asyncio.to_thread(vm_spice.keep_password, qmp_for(s.vm_id))
            await _main(s, client, first, stop)
        else:
            await _pipe(client, vm_spice.spice_socket(s.vm_id), first, stop)
        reason = s.ending or "closed"
    except Refused as e:
        reason = e.reason
    finally:
        with _LOCK:
            s.stops.pop(stop, None)
        with contextlib.suppress(OSError, RuntimeError, ConnectionError):
            await client.close(reason)
        if main:
            await _finish(s)


async def _main(s: Session, client: Client, first: bytes, stop: asyncio.Event) -> None:
    from backend.services import vm_viewers

    name = await asyncio.to_thread(vm_viewers.shown_name, s.user_id, s.username)
    with vm_viewers.watching(s.vm_id, name):  # the machine's page says who has it open
        await _pipe(client, vm_spice.spice_socket(s.vm_id), first, stop)


async def _finish(s: Session) -> None:
    """The main channel closed: every other channel goes, the password with it, and it is noted."""
    with _LOCK:
        s.ended = True
        _SESSIONS.pop(s.key, None)
        newest = _NEWEST.get(s.vm_id) == s.key
        if newest:
            _NEWEST.pop(s.vm_id, None)
    end(s, s.ending or "closed")
    if newest:  # a newer session's password stays
        try:
            await asyncio.to_thread(vm_spice.drop_password, qmp_for(s.vm_id))
        except (OSError, RuntimeError, ValueError) as e:  # the machine is gone: its password with it
            logger.debug("[SPICE] the password of %s was not replaced: %s", s.vm_id, e)
    from backend.services import console_shares

    secs = int(time.time() - s.opened) if s.opened else 0
    await asyncio.to_thread(
        console_shares.audit, "vm_desktop.spice_session", actor=s.username, ip=s.ip, vm=s.vm_id, kind=s.kind, secs=secs
    )


# --- Remote Viewer through the web port --------------------------------------------------------


class _Tls:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader, self.writer = reader, writer

    async def read(self) -> bytes:
        return await self.reader.read(CHUNK)

    async def write(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def close(self, reason: str) -> None:
        self.writer.close()
        with contextlib.suppress(OSError, ConnectionError, ssl.SSLError):
            await asyncio.wait_for(self.writer.wait_closed(), 2.0)


def tls_context() -> ssl.SSLContext | None:
    """Kiboto's SPICE side of TLS (its own certificate from the local authority), or None."""
    now = time.monotonic()
    ctx = _CTX[0]
    if ctx is not None and now - _CTX[1] < CTX_SECS:
        return ctx
    from backend.services import local_tls

    made = local_tls.ensure_spice()
    if made.get("error"):
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ctx.load_cert_chain(made["cert"], made["key"])
    except (OSError, ssl.SSLError) as e:
        logger.warning("[SPICE] the SPICE certificate could not be loaded: %s", e)
        return None
    _CTX[0], _CTX[1] = ctx, now
    return ctx


def _from_home(peer: str) -> bool:
    from backend.services import home_address

    return home_address.from_home(peer, {}, peer)


async def _head(conn: socket.socket) -> bytes:
    loop = asyncio.get_running_loop()
    data = b""
    while b"\r\n\r\n" not in data:
        got = await loop.sock_recv(conn, HEAD_MAX + 1 - len(data))
        if not got or len(data) + len(got) > HEAD_MAX:
            raise Refused("refused", "400 Bad Request")
        data += got
    if not data.endswith(b"\r\n\r\n"):  # nothing may follow before the answer
        raise Refused("refused", "400 Bad Request")
    return data


def _blocked(peer: str) -> bool:
    return bool(rate_limit.waiting(f"spice.block:{peer}", 1, BLOCK_SECS))


def _failed(peer: str) -> None:
    if rate_limit.hit(f"spice.fail:{peer}", FAILS, FAIL_WINDOW) and not rate_limit.hit(
        f"spice.block:{peer}", 1, BLOCK_SECS
    ):
        logger.warning("[SPICE] %s refused for %d minutes after %d failed connections", peer, BLOCK_SECS // 60, FAILS)


async def connect_handler(conn: socket.socket) -> None:
    """A `CONNECT kb-<ticket>` on the web port: answered, then TLS, then the ticket's machine."""
    loop = asyncio.get_running_loop()
    try:
        peer = str(conn.getpeername()[0]).split("%", 1)[0]
    except (OSError, IndexError):
        conn.close()
        return
    if _blocked(peer):
        conn.close()
        return
    try:
        if not _from_home(peer):
            raise Refused("refused")
        m = _LINE.match(await asyncio.wait_for(_head(conn), HEAD_SECS))
        if not m:
            raise Refused("refused", "400 Bad Request")
        key = m.group(1).decode("ascii")
        if _find(key, peer).kind != "app":  # a browser view's ticket opens only its WebSocket
            raise Refused("expired", "410 Gone")
        ctx = await asyncio.to_thread(tls_context)
        if ctx is None:
            raise Refused("unavailable", "503 Service Unavailable")
        await loop.sock_sendall(conn, b"HTTP/1.0 200 Connection established\r\n\r\n")
    except (Refused, TimeoutError, OSError) as e:
        _failed(peer)
        status = e.status if isinstance(e, Refused) else "400 Bad Request"
        with contextlib.suppress(OSError):
            await loop.sock_sendall(conn, f"HTTP/1.0 {status}\r\nContent-Length: 0\r\n\r\n".encode("ascii"))
        conn.close()
        return
    await _serve_tls(conn, ctx, key, peer)


async def _serve_tls(conn: socket.socket, ctx: ssl.SSLContext, key: str, peer: str) -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=CHUNK)
    protocol = asyncio.StreamReaderProtocol(reader)
    try:
        transport, _ = await loop.connect_accepted_socket(
            lambda: protocol, conn, ssl=ctx, ssl_handshake_timeout=TLS_SECS
        )
    except (OSError, ssl.SSLError, TimeoutError, ConnectionError) as e:
        logger.debug("[SPICE] TLS with %s did not start: %s", peer, e)
        with contextlib.suppress(OSError):
            conn.close()
        return
    writer = asyncio.StreamWriter(transport, protocol, reader, loop)
    try:
        await attach(key, _Tls(reader, writer), peer)
    except (Refused, TimeoutError, OSError, ConnectionError, ssl.SSLError) as e:
        logger.debug("[SPICE] a Remote Viewer connection from %s ended: %s", peer, type(e).__name__)
        writer.close()


def link_header(channel: int, connection_id: int = 0) -> bytes:
    """A SPICE link message's first bytes (tests and the trial tools)."""
    return b"REDQ" + struct.pack("<III", 2, 2, 18) + struct.pack("<IBB", connection_id, channel, 0)
