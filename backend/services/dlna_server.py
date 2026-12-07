"""Kiboto's DLNA media server: its web side, on a port of its own (dlna_ssdp.HTTP_PORT, plain HTTP).

Serves the device description, the service descriptions, the SOAP actions of ContentDirectory
(Browse, GetSystemUpdateID, GetSearchCapabilities, GetSortCapabilities), ConnectionManager
(GetProtocolInfo and the connection queries) and the Xbox's X_MS_MediaReceiverRegistrar, accepts
event subscriptions (no events are sent: the content changes only when an administrator picks
other folders), and streams the films with byte ranges (Range, HEAD, the DLNA headers), as they
are: nothing is converted in this step. Posters come from the picture cache only.

Home network only, checked on every connection before a byte of the request is read: the device's
address must be one the firewall counts as home (dlna.allowed); anything else gets 403. On a port
of its own, never Kiboto's web port, so a reverse proxy, a tunnel or Tailscale Funnel set up for the
web page never reaches it, and there is no sign-in to get around. Where the app shares the host's
network it listens on the home network addresses only. In a Companion on Docker's own network it
listens inside its container, unpublished, and takes connections only from the relay
(dlna_relay.py), which names the device on the first line with the secret it was given.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import socket
import socketserver
import threading
import uuid as uuidlib
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from backend.config import logger
from backend.services import dlna_xml
from backend.services.dlna_content import FEATURES, Library, NoSuchObject, left_out, mime_of, source_protocols
from backend.services.dlna_relay import read_preface
from backend.services.dlna_ssdp import CONNECTION_MANAGER, CONTENT_DIRECTORY, REGISTRAR, SERVER

MAX_CONNECTIONS = 32
IDLE_S = 300.0  # a TV that paused may sit a while before it reads on
INVALID = "invalid"
XML = 'text/xml; charset="utf-8"'
REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
_MEDIA = re.compile(r"^/dlna/media/v([0-9]{1,12})(\.[a-z0-9]{1,5})?$")
_ART = re.compile(r"^/dlna/art/v([0-9]{1,12})\.jpg$")
_SERVICES = {"ContentDirectory": CONTENT_DIRECTORY, "ConnectionManager": CONNECTION_MANAGER}
_SERVICES["X_MS_MediaReceiverRegistrar"] = REGISTRAR


@dataclass
class Current:
    """What the server shows now (read for each request: a change of folders needs no restart)."""

    name: str
    uuid: str
    folders: list[str]
    update_id: int = 1


@dataclass
class Reply:
    status: int
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    file: tuple[str, int, int] | None = None  # (path, first byte, length) streamed after the headers


def byte_range(header: str | None, size: int) -> tuple[int, int] | str | None:
    """(first, last) byte of a Range header for a file of `size` bytes; None for the whole file
    (no header, or one Kiboto doesn't serve as a range, such as several ranges); INVALID (416)
    for a range outside the file."""
    if not header:
        return None
    unit, _, spec = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash:
        return INVALID
    try:
        if not first:  # the last N bytes
            n = int(last)
            if n <= 0 or size == 0:
                return INVALID
            return max(0, size - n), size - 1
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        return INVALID
    if start < 0 or start >= size or end < start:
        return INVALID
    return start, min(end, size - 1)


def resolve(path: str, folders: list[str]) -> str | None:
    """The real path of a file to stream, when it still lies inside a picked folder once symbolic
    links are followed (fsutil.resolve_within also refuses app folders and encrypted files), and
    not in a private folder."""
    from backend.fsutil import resolve_within

    real = resolve_within(path, folders)
    if real and left_out(real):  # a link from a picked folder into a private one (FM-15)
        return None
    return real if real and os.path.isfile(real) else None


_probing: set[str] = set()
_probing_lock = threading.Lock()


def probe_soon(path: str) -> None:
    """Reads a film's headers once its drive is awake for playing, so the next Browse shows its length."""
    from backend.services import media_info

    with _probing_lock:
        if path in _probing or len(_probing) >= 4:
            return
        _probing.add(path)

    def run() -> None:
        try:
            media_info.probe(path)
        except OSError as e:
            logger.info("[DLNA] the length of a film could not be read: %s", e)
        finally:
            with _probing_lock:
                _probing.discard(path)

    threading.Thread(target=run, daemon=True, name="dlna-probe").start()


def jpeg_poster(path: str, size: int, mtime_ns: int) -> bytes | None:
    """A poster already in the picture cache, as JPEG (TVs don't show WebP); the video isn't touched."""
    from PIL import Image, UnidentifiedImageError

    from backend.services import thumbs

    data = thumbs.cached_for(path, size, mtime_ns, 360) or thumbs.cached_for(path, size, mtime_ns, 256)
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as img:
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=85)
            return out.getvalue()
    except (OSError, UnidentifiedImageError, ValueError):
        return None


class App:
    """The answers, without a socket: respond() turns a request into a Reply."""

    def __init__(
        self,
        current: Callable[[], Current],
        allowed: Callable[[str], bool],
        saw: Callable[[str], None] | None = None,
        library: Callable[[list[str]], Library] = Library,
        resolver: Callable[[str, list[str]], str | None] = resolve,
        after_play: Callable[[str], None] = probe_soon,
        poster: Callable[[str, int, int], bytes | None] = jpeg_poster,
    ):
        self.current = current
        self.allowed = allowed
        self.saw = saw or (lambda _ip: None)
        self.library = library
        self.resolver = resolver
        self.after_play = after_play
        self.poster = poster

    def respond(self, method: str, path: str, headers: dict[str, str], body: bytes, base: str) -> Reply:
        cur = self.current()
        if method in ("GET", "HEAD"):
            if path == "/dlna/description.xml":
                return Reply(200, [("Content-Type", XML)], dlna_xml.description(cur.name, cur.uuid))
            if path.startswith("/dlna/") and path.endswith(".xml"):
                doc = dlna_xml.scpd(path[len("/dlna/") : -len(".xml")])
                return Reply(200, [("Content-Type", XML)], doc) if doc else Reply(404)
            if m := _MEDIA.match(path):
                return self._media(method, int(m.group(1)), headers, cur)
            if method == "GET" and (m := _ART.match(path)):
                return self._art(int(m.group(1)), cur)
            return Reply(404)
        if method == "POST" and path.startswith("/dlna/control/"):
            return self._soap(path[len("/dlna/control/") :], body, base, cur)
        if method in ("SUBSCRIBE", "UNSUBSCRIBE") and path.startswith("/dlna/event/"):
            if path[len("/dlna/event/") :] not in _SERVICES:
                return Reply(404)
            if method == "UNSUBSCRIBE":
                return Reply(200)
            sid = headers.get("sid") or f"uuid:{uuidlib.uuid4()}"
            return Reply(200, [("SID", sid[:100]), ("TIMEOUT", "Second-1800")])
        return Reply(405, [("Allow", "GET, HEAD, POST, SUBSCRIBE, UNSUBSCRIBE")])

    # --- streaming --------------------------------------------------------------------------------------
    def _media(self, method: str, file_id: int, headers: dict[str, str], cur: Current) -> Reply:
        lib = self.library(cur.folders)
        v = lib.video(file_id)
        if not v:
            return Reply(404)
        dlna = [
            ("Content-Type", mime_of(v.path) or "video/mpeg"),
            ("Accept-Ranges", "bytes"),
            ("transferMode.dlna.org", "Streaming"),
            ("contentFeatures.dlna.org", FEATURES),
            ("Cache-Control", "no-store"),
        ]
        if method == "HEAD":  # from the index: a TV looking at the list doesn't wake the drive
            return Reply(200, [*dlna, ("Content-Length", str(v.size))])
        real = self.resolver(v.path, lib.folders)
        if not real:
            return Reply(404)
        size = os.path.getsize(real)
        r = byte_range(headers.get("range"), size)
        if isinstance(r, str):
            return Reply(416, [*dlna, ("Content-Range", f"bytes */{size}")])
        self.after_play(real)
        if r is None:
            return Reply(200, dlna, file=(real, 0, size))
        start, end = r
        return Reply(
            206, [*dlna, ("Content-Range", f"bytes {start}-{end}/{size}")], file=(real, start, end - start + 1)
        )

    def _art(self, file_id: int, cur: Current) -> Reply:
        v = self.library(cur.folders).video(file_id)
        data = self.poster(v.path, v.size, v.mtime_ns) if v else None
        if not data:
            return Reply(404)
        return Reply(200, [("Content-Type", "image/jpeg"), ("Cache-Control", "max-age=3600")], data)

    # --- SOAP -------------------------------------------------------------------------------------------
    def _soap(self, service: str, body: bytes, base: str, cur: Current) -> Reply:
        stype = _SERVICES.get(service)
        if not stype:
            return Reply(404)
        try:
            action, args = dlna_xml.read_action(body)
        except dlna_xml.SoapError:
            return self._fault(401, "Invalid Action")
        try:
            values = self._action(service, action, args, base, cur)
        except NoSuchObject:
            return self._fault(701, "No such object")
        except ValueError:
            return self._fault(402, "Invalid Args")
        if values is None:
            return self._fault(401, "Invalid Action")
        return Reply(200, [("Content-Type", XML), ("EXT", "")], dlna_xml.envelope(stype, action, values))

    @staticmethod
    def _fault(code: int, said: str) -> Reply:
        return Reply(500, [("Content-Type", XML)], dlna_xml.fault(code, said))

    def _action(
        self, service: str, action: str, args: dict[str, str], base: str, cur: Current
    ) -> list[tuple[str, object]] | None:
        if service == "ContentDirectory":
            if action == "Browse":
                start, count = int(args.get("StartingIndex") or 0), int(args.get("RequestedCount") or 0)
                lib = self.library(cur.folders)
                didl, returned, total = lib.browse(
                    args.get("ObjectID", "0"), args.get("BrowseFlag", ""), start, count, base, cur.name
                )
                return [
                    ("Result", didl),
                    ("NumberReturned", returned),
                    ("TotalMatches", total),
                    ("UpdateID", cur.update_id),
                ]
            return {
                "GetSearchCapabilities": [("SearchCaps", "")],
                "GetSortCapabilities": [("SortCaps", "")],
                "GetSystemUpdateID": [("Id", cur.update_id)],
            }.get(action)
        if service == "ConnectionManager":
            return {
                "GetProtocolInfo": [("Source", source_protocols()), ("Sink", "")],
                "GetCurrentConnectionIDs": [("ConnectionIDs", "0")],
                "GetCurrentConnectionInfo": [
                    ("RcsID", -1),
                    ("AVTransportID", -1),
                    ("ProtocolInfo", ""),
                    ("PeerConnectionManager", ""),
                    ("PeerConnectionID", -1),
                    ("Direction", "Output"),
                    ("Status", "OK"),
                ],
            }.get(action)
        return {
            "IsAuthorized": [("Result", 1)],
            "IsValidated": [("Result", 1)],
            "RegisterDevice": [("RegistrationRespMsg", "")],
        }.get(action)


# --- the socket side ----------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = SERVER
    sys_version = ""
    timeout = IDLE_S
    server: Server
    base = ""

    def handle(self) -> None:
        srv = self.server
        if srv.secret:  # behind the relay: its first line names the device
            got = read_preface(self.rfile.readline(256), srv.secret)
            if not got:
                return
            client, local = got
        else:
            client, local = str(self.client_address[0]), str(srv.server_address[0])
        if not srv.app.allowed(client):
            with contextlib.suppress(OSError):
                self.wfile.write(REFUSED)
            return
        srv.app.saw(client)
        self.base = f"http://{local}:{srv.server_address[1] if not srv.secret else srv.public_port}"
        super().handle()

    def _do(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > dlna_xml.MAX_REQUEST:
            self.send_error(413)
            return
        body = self.rfile.read(length) if length else b""
        headers = {k.lower(): v for k, v in self.headers.items()}
        reply = self.server.app.respond(self.command, urlsplit(self.path).path, headers, body, self.base)
        self._send(reply)

    do_GET = do_HEAD = do_POST = do_SUBSCRIBE = do_UNSUBSCRIBE = _do

    def _send(self, reply: Reply) -> None:
        self.send_response(reply.status)
        given = ""
        for k, v in reply.headers:
            if k.lower() == "content-length":
                given = v  # HEAD of a film: its size, with no body
            else:
                self.send_header(k, v)
        length = reply.file[2] if reply.file else (int(given) if given and not reply.body else len(reply.body))
        self.send_header("Content-Length", str(length))
        self.end_headers()
        if self.command == "HEAD":
            return
        if reply.file is None:
            self.wfile.write(reply.body)
            return
        path, start, count = reply.file
        try:
            with open(path, "rb") as f:
                self.connection.sendfile(f, start, count)
        except OSError as e:  # the TV stopped or went away mid-film
            logger.debug("[DLNA] a stream ended early: %s", e)
            self.close_connection = True

    def version_string(self) -> str:
        return SERVER

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (the base class's name)
        logger.debug("[DLNA] " + format, *args)


class Server(ThreadingHTTPServer):
    """One listening address; at most MAX_CONNECTIONS at a time, the rest are closed at once."""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], app: App, secret: str = "", public_port: int = 0):
        self.app = app
        self.secret = secret
        self.public_port = public_port or address[1]
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, Handler)

    def server_bind(self) -> None:  # without HTTPServer's name lookup, which can hang on a home network
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def serve(server: Server) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
    t.name = f"dlna-http-{server.server_address[0]}"
    t.start()
    return t


def close(server: Server) -> None:
    with contextlib.suppress(OSError):
        server.shutdown()
        server.server_close()
