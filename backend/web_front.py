"""HTTPS and plain HTTP on the same port (built-in HTTPS, 2 Dec 2026).

The web port (8082) takes both: each new connection's first byte is looked at without reading it
(MSG_PEEK). 0x16 starts a TLS handshake, and the connection is handed to uvicorn's own protocol with
the TLS context; anything else is plain HTTP, handed over as it is. The socket is the client's own,
so the app sees the real client address and uvicorn's scheme ("https" or "http") from the transport;
nothing is proxied and no header is added.

The TLS context serves this machine's own certificate (backend/services/local_tls.py) and, for the
Let's Encrypt name when one is set up (backend/services/acme_dns.py), that certificate instead (SNI).

Plain requests from another machine are sent on to https:// on the same port (307, never cached), so
the address people already use becomes secure; the machine's own calls (the front panel, health
checks), API calls with a bearer token, requests through a proxy and the health and ACME paths stay
plain. The redirect can be switched off in Settings; HTTPS itself stays on.

On Kiboto OS the port also gets what came to 80 and 443 of this machine (services/short_address.py).
Nothing of Kiboto is served there: every request is sent on to the address with the web port, so the
page, its sign-in and what the browser keeps for it stay at that one address. An app may take 80 or
443 at any time, and its pages could then read what the browser kept for the address without a
number (the page key, ADR 0025). While an app uses only 80, what came to 443 is closed, so a browser
that tries https first goes on to the app. So on Kiboto OS this listener takes the port also without a
certificate (built-in HTTPS switched off, or none could be made): uvicorn's own would not know which
address a visitor asked for, and would serve the page at 80.

A connection that starts with "CONNECT " goes to `on_connect` instead (Remote Viewer reaching a
machine's SPICE, ADR 0031: services/spice_gate.py); uvicorn refused CONNECT before."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import socket
import ssl
import struct
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from backend.config import logger
from backend.ignored_errors import ignored

PEEK_SECS = 30.0  # a browser may open a connection ahead of time and send nothing for a while
# connections waiting for their first byte: past MAX_WAITING the port stops accepting (the kernel's
# queue holds the rest) until one speaks or times out, and past BUSY_WAITING a new one gets only
# PEEK_BUSY_SECS, so connections that never speak can't hold the page from everyone for long
MAX_WAITING = 256
BUSY_WAITING = 64
PEEK_BUSY_SECS = 5.0
HANDSHAKE_SECS = 15.0
CONNECT = b"CONNECT "
CONNECT_PEEK_SECS = 2.0
SHORT_PORTS = (80, 443)  # where a browser goes without a number (services/short_address.PORTS)
SO_ORIGINAL_DST = 80  # linux/netfilter_ipv4.h: where a connection the machine's own rule moved was going
SHORT = "kiboto_short"  # in the ASGI scope's state: the visitor came to 80 or 443 of this address
_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62})(\.[a-z0-9]([a-z0-9-]{0,62}))*\.?$", re.I)
# a TV fetching a cast film can't trust the machine's own certificate, so its address stays plain
EXEMPT_PREFIXES = (
    "/api/health",
    "/health",
    "/healthz",
    "/.well-known/acme-challenge/",
    "/api/csp-report",
    "/api/cast/media/",
    "/api/v1/cast/media/",
    # a PC starting from the network (ADR 0032): iPXE and GRUB can't check the box's own certificate
    "/api/netboot/pc/",
    "/api/v1/netboot/pc/",
)
_HOST = re.compile(r"^(\[[0-9A-Fa-f:.%]+\]|[A-Za-z0-9.\-]+)(:[0-9]{1,5})?$")


class Contexts:
    """The current TLS context; new connections take whichever is current (a renewal is picked up
    without a restart, open connections keep theirs)."""

    def __init__(self) -> None:
        self._ctx: ssl.SSLContext | None = None
        self.acme_host = ""

    def get(self) -> ssl.SSLContext | None:
        return self._ctx

    def load(self, cert: str, key: str, acme: tuple[str, str, str] | None = None, wild: bool = False) -> bool:
        """Builds the context from the local certificate (and the ACME one for its name, and with
        `wild` for one label under it: the apps' own names). False, and the old context kept, when
        the files can't be loaded."""
        try:
            ctx = _server_context(cert, key)
            self.acme_host = ""
            if acme and acme[0] and acme[1] and acme[2]:
                acme_cert, acme_key, host = acme
                try:
                    acme_ctx = _server_context(acme_cert, acme_key)
                except (OSError, ssl.SSLError) as e:
                    logger.warning("[HTTPS] the Let's Encrypt certificate could not be loaded: %s", e)
                else:
                    want = host.lower().rstrip(".")
                    self.acme_host = want

                    def pick(sslobj: ssl.SSLObject, name: str | None, _ctx: ssl.SSLContext) -> None:
                        asked = (name or "").lower().rstrip(".")
                        if asked == want or (
                            wild and asked.endswith("." + want) and "." not in asked[: -len(want) - 1]
                        ):
                            sslobj.context = acme_ctx

                    ctx.sni_callback = pick  # type: ignore[assignment]
        except (OSError, ssl.SSLError) as e:
            logger.warning("[HTTPS] the certificate could not be loaded: %s", e)
            return False
        self._ctx = ctx
        return True


def _server_context(cert: str, key: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    ctx.set_alpn_protocols(["http/1.1"])
    return ctx


CONTEXTS = Contexts()
_redirect = [True]
_serving = [False]


def set_redirect(on: bool) -> None:
    _redirect[0] = bool(on)


def serving_tls() -> bool:
    """Whether the web port answers TLS now."""
    return _serving[0] and CONTEXTS.get() is not None


_app_at: list[Callable[[int, str], bool] | None] = [None]


def set_short_address(app_at: Callable[[int, str], bool] | None) -> None:
    """Kiboto OS: `app_at(port, address)` says whether an app uses 80 or 443 of an address. Without it
    nothing here looks at the port a visitor asked for."""
    _app_at[0] = app_at


def asked_for(conn: socket.socket) -> tuple[int, str]:
    """(80 or 443, this machine's address) for a connection that came to the short address, as the
    kernel remembers it; (0, "") for one to the web port itself."""
    with contextlib.suppress(OSError, struct.error):  # not moved by a rule, or not Linux
        port, raw = struct.unpack("!2xH4s8x", conn.getsockopt(0, SO_ORIGINAL_DST, 16))  # 0: SOL_IP
        if port in SHORT_PORTS and port != conn.getsockname()[1]:
            return port, socket.inet_ntoa(raw)
    return 0, ""


def _marked(make: Callable[..., asyncio.Protocol], address: str) -> Callable[..., asyncio.Protocol]:
    """uvicorn's protocol, whose requests carry in their state that they came to the short address
    (as the kernel says, never as a header does) and which address of this machine that was."""

    def made() -> asyncio.Protocol:
        protocol: Any = make()
        protocol.app_state = {**protocol.app_state, SHORT: address}
        return protocol

    return made


def _app_has_it(app_at: Callable[[int, str], bool], port: int, address: str) -> bool:
    """Whether an app has this port. Whatever goes wrong while looking counts as "no app": the visitor
    is then sent on to the address with the number, which opens Kiboto whoever has the port."""
    try:
        return app_at(port, address)
    except (ArithmeticError, AttributeError, ImportError, LookupError, OSError, RuntimeError, TypeError, ValueError):
        ignored("backend.web_front._app_has_it")
        return False


class DualListener:
    """The web port: accepts, looks at the first byte, hands the connection to uvicorn's protocol
    with or without TLS. Has close() and wait_closed() as uvicorn expects of its servers."""

    def __init__(
        self,
        sock: socket.socket,
        create_protocol: Callable[..., asyncio.Protocol],
        contexts: Contexts,
        on_connect: Callable[[socket.socket], Awaitable[None]] | None = None,
    ):
        self.sock = sock
        self.create_protocol = create_protocol
        self.contexts = contexts
        self.on_connect = on_connect  # an HTTP CONNECT (Remote Viewer's SPICE, ADR 0031) goes here
        self._task: asyncio.Task[None] | None = None
        self._pending: set[asyncio.Task[None]] = set()
        self._closed = asyncio.Event()
        self._slots: asyncio.Semaphore | None = None
        self._waiting = 0

    @property
    def sockets(self) -> list[socket.socket]:
        return [self.sock]

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._accept_loop())

    async def _accept_loop(self) -> None:
        loop = asyncio.get_running_loop()
        self._slots = asyncio.Semaphore(MAX_WAITING)
        try:
            while True:
                await self._slots.acquire()  # given back once the connection's first byte is seen
                try:
                    conn, _addr = await loop.sock_accept(self.sock)
                except OSError as e:
                    self._slots.release()
                    if self.sock.fileno() < 0:
                        break
                    logger.debug("[HTTPS] accept failed: %s", e)
                    await asyncio.sleep(0.05)
                    continue
                task = loop.create_task(self._hand_over(conn))
                self._pending.add(task)
                task.add_done_callback(self._pending.discard)
        finally:
            self._closed.set()

    async def _peek(self, conn: socket.socket) -> bytes:
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[None] = loop.create_future()
        loop.add_reader(conn.fileno(), lambda: ready.done() or ready.set_result(None))
        try:
            await ready
        finally:
            loop.remove_reader(conn.fileno())
        return conn.recv(1, socket.MSG_PEEK)

    async def _says_connect(self, conn: socket.socket) -> bool:
        """Whether the connection starts with "CONNECT " (looked at without reading it, up to
        CONNECT_PEEK_SECS for the rest of the word to arrive)."""
        loop = asyncio.get_running_loop()
        until = loop.time() + CONNECT_PEEK_SECS
        while True:
            try:
                got = conn.recv(len(CONNECT), socket.MSG_PEEK)
            except BlockingIOError:
                got = b"C"
            except OSError:
                return False
            if got == CONNECT:
                return True
            if not got or not CONNECT.startswith(got) or loop.time() > until:
                return False
            await asyncio.sleep(0.02)

    async def _hand_over(self, conn: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        conn.setblocking(False)
        app_at = _app_at[0]
        wait = PEEK_SECS if self._waiting < BUSY_WAITING else PEEK_BUSY_SECS
        self._waiting += 1
        try:
            asked, address = asked_for(conn) if app_at is not None else (0, "")
            if app_at is not None and asked == 443 and _app_has_it(app_at, 80, address):
                conn.close()  # the app has the short address: a browser that tried https first goes on to it
                return
            first = await asyncio.wait_for(self._peek(conn), wait)
        except (TimeoutError, OSError):
            conn.close()
            return
        finally:  # whatever went wrong: 256 places never given back, and the port takes nobody
            self._waiting -= 1
            if self._slots is not None:
                self._slots.release()
        if not first:
            conn.close()
            return
        make = _marked(self.create_protocol, address) if asked else self.create_protocol
        there = None if asked else self.on_connect  # not at the short address: no viewer is ever sent to it
        if first == CONNECT[:1] and there is not None and await self._says_connect(conn):
            await there(conn)  # never a general proxy: it reads its ticket and nothing else
            return
        ctx = self.contexts.get() if first[0] == 0x16 else None
        if first[0] == 0x16 and ctx is None:
            conn.close()  # TLS asked for, none to give: closed rather than answered in plain text
            return
        try:
            if ctx is None:
                await loop.connect_accepted_socket(make, conn)
            else:
                await loop.connect_accepted_socket(make, conn, ssl=ctx, ssl_handshake_timeout=HANDSHAKE_SECS)
        except (OSError, ssl.SSLError, TimeoutError, ConnectionError) as e:
            logger.debug("[HTTPS] a connection ended before it began: %s", e)
            with contextlib.suppress(OSError):
                conn.close()

    def close(self) -> None:
        _serving[0] = False
        with contextlib.suppress(OSError):
            self.sock.close()
        if self._task is not None:
            self._task.cancel()
        for t in list(self._pending):
            t.cancel()

    async def wait_closed(self) -> None:
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task


def bind(host: str, port: int, backlog: int = 2048) -> socket.socket:
    sock = socket.create_server((host or "0.0.0.0", port), backlog=backlog, reuse_port=False)
    sock.setblocking(False)
    return sock


def listen(
    sock: socket.socket,
    create_protocol: Callable[..., asyncio.Protocol],
    on_connect: Callable[[socket.socket], Awaitable[None]] | None = None,
) -> DualListener:
    listener = DualListener(sock, create_protocol, CONTEXTS, on_connect)
    listener.start()
    _serving[0] = True
    return listener


# --- the redirect ---------------------------------------------------------------------------------


def _loopback(client: Any) -> bool:
    if not client:
        return True  # a unix socket or a test client: the machine itself
    try:
        return ipaddress.ip_address(str(client[0]).split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def redirect_target(scope: dict[str, Any]) -> str:
    """Where a plain request should go instead, or "" when it is served as it is."""
    if scope.get("type") != "http" or scope.get("scheme") != "http" or not _redirect[0] or not serving_tls():
        return ""
    path = str(scope.get("path") or "/")
    if path.startswith(EXEMPT_PREFIXES) or _loopback(scope.get("client")):
        return ""
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    # only a browser opening a page: a GET for HTML (or a navigation, Sec-Fetch-Mode). curl, scripts,
    # apps and integrations ask for */* or JSON and keep working over plain HTTP; a page opened over
    # https makes its own calls over https anyway
    if str(scope.get("method") or "GET").upper() not in ("GET", "HEAD"):
        return ""
    if headers.get("sec-fetch-mode", "") != "navigate" and "text/html" not in headers.get("accept", ""):
        return ""
    if headers.get("authorization", "").lower().startswith("bearer "):
        return ""  # a script with a token: it keeps working over plain HTTP
    if "x-forwarded-for" in headers or "x-forwarded-proto" in headers or "forwarded" in headers:
        return ""  # through a proxy: the proxy decides
    host = headers.get("host", "")
    if not _HOST.match(host):
        return ""
    if not host.startswith("[") and "." not in host.rsplit(":", 1)[0]:
        return ""  # the bare machine name: the certificate can't cover it (local_tls), so it stays plain
    query = scope.get("query_string") or b""
    return f"https://{host}{path}" + (f"?{query.decode('latin-1')}" if query else "")


def came_short(scope: dict[str, Any]) -> str:
    """This machine's address, for a request that came to 80 or 443 of it; "" for every other."""
    return str((scope.get("state") or {}).get(SHORT) or "")


def _said_name(scope: dict[str, Any]) -> str:
    """The name or address the visitor typed (its Host header, without a number), "" when it is none."""
    host = next((v.decode("latin-1") for k, v in scope.get("headers") or [] if k.lower() == b"host"), "")
    name = re.sub(r":[0-9]{0,5}$", "", host) if host.count(":") == 1 or host.startswith("[") else host
    if name.startswith("[") and name.endswith("]"):
        with contextlib.suppress(ValueError):
            return f"[{ipaddress.IPv6Address(name[1:-1])}]"
        return ""
    return name if len(name) <= 253 and _NAME.match(name) else ""


def with_number(scope: dict[str, Any]) -> str:
    """Where a request that came to the short address goes: the same name, path and question, with the
    web port. https:// where it was, or where a page goes there anyway. A Host header that is no name
    is not repeated: this machine's own address stands in for it."""
    scheme = "https" if scope.get("scheme") == "https" or redirect_target(scope) else "http"
    raw = scope.get("raw_path") or quote(str(scope.get("path") or "/")).encode()
    path = raw.decode("latin-1") if raw.startswith(b"/") else "/"
    query = (scope.get("query_string") or b"").decode("latin-1")
    where = _said_name(scope) or came_short(scope)
    return f"{scheme}://{where}:{scope['server'][1]}{path}" + (f"?{query}" if query else "")


class RedirectToHttps:
    """Plain ASGI (streams untouched): a plain request from another machine goes to https://, and
    everything that came to the short address goes to the one with the web port."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        short = came_short(scope)
        if short and scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        target = with_number(scope) if short else redirect_target(scope)
        if not target:
            await self.app(scope, receive, send)
            return
        await send(
            {
                "type": "http.response.start",
                "status": 307,  # temporary: never cached, so switching the redirect off works at once
                "headers": [
                    (b"location", target.encode("latin-1")),
                    (b"content-length", b"0"),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})


def local_name(host: str) -> bool:
    """Whether a Host header names this machine the way its own certificate covers it (an address,
    or a home-network name): no HSTS for those, since a browser that hasn't trusted the machine's
    certificate authority could then not get past the warning at all."""
    name = (host or "").strip().lower()
    if name.startswith("["):
        return True
    name = name.rsplit(":", 1)[0] if name.count(":") == 1 else name
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(name)
        return True
    if CONTEXTS.acme_host and name == CONTEXTS.acme_host:
        return False
    from backend.tls_names import allowed_name

    return "." not in name or allowed_name(name, name.split(".", 1)[0])
