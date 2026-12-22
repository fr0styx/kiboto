"""A light machine's Screen: its desktop's VNC server (lxc_desktop) in the same viewer as full machines' screens.

Kiboto connects to the screen's socket itself, through the machine's disk on this side (open_socket:
the screen takes no connection from the network, lxc_desktop), and answers the server's VNC password
there (VNC authentication: the challenge encrypted with DES keyed by the password), so the password
stays sealed in Kiboto and the browser never has it. To the browser it then speaks as a VNC server that
asks no password (RFB 3.8, security type None) and passes everything after that both ways unchanged.
No port of this Kiboto opens for it: the browser reaches the screen only through this WebSocket, opened
with a single-use ticket for that one administrator and that one machine (issue, take).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import stat
import struct
import threading
import time

from cryptography.hazmat.primitives.ciphers import Cipher, modes
from fastapi import WebSocket, WebSocketDisconnect

from backend.services.dir_fds import open_dir_nofollow

TICKET_SECONDS = 60
VERSION = b"RFB 003.008\n"
NONE, VNC_AUTH = 1, 2

_lock = threading.Lock()
_tickets: dict[str, tuple[str, str, float]] = {}  # ticket -> (user id, machine, until)


class ScreenError(RuntimeError):
    """The machine's screen refused or did not answer as a VNC server does."""


def issue(user_id: str, machine: str) -> str:
    ticket = "zls_" + secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for key, (_u, _m, until) in list(_tickets.items()):
            if until < now:
                _tickets.pop(key, None)
        _tickets[ticket] = (str(user_id or ""), machine, now + TICKET_SECONDS)
    return ticket


def take(ticket: str, user_id: str, machine: str) -> bool:
    """Used up: True when it was this person's, for this machine, and still live. Another machine's never opens."""
    if not ticket:
        return False
    with _lock:
        entry = _tickets.pop(ticket, None)
    if not entry:
        return False
    who, which, until = entry
    return who == str(user_id or "") and which == machine and until >= time.time()


def _des_key(password: str) -> bytes:
    """VNC's key: the password's first 8 bytes, zero-padded, each byte's bits mirrored."""
    raw = password.encode("latin-1", "replace")[:8].ljust(8, b"\0")
    return bytes(int(f"{b:08b}"[::-1], 2) for b in raw)


def vnc_response(password: str, challenge: bytes) -> bytes:
    """The answer to a VNC authentication challenge (16 bytes)."""
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES

    key = _des_key(password)
    enc = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()  # three equal keys: single DES
    return enc.update(challenge) + enc.finalize()


async def _exact(reader: asyncio.StreamReader, n: int) -> bytes:
    try:
        return await asyncio.wait_for(reader.readexactly(n), 10)
    except (asyncio.IncompleteReadError, TimeoutError) as e:
        raise ScreenError("The machine's screen stopped answering.") from e


async def server_login(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, password: str) -> None:
    """Speaks to the machine's VNC server up to a passed authentication (RFB 3.8)."""
    version = await _exact(reader, 12)
    if not version.startswith(b"RFB 003."):
        raise ScreenError("That is not a VNC screen.")
    writer.write(VERSION)
    await writer.drain()
    count = (await _exact(reader, 1))[0]
    if not count:
        size = struct.unpack(">I", await _exact(reader, 4))[0]
        await _exact(reader, min(size, 1024))
        raise ScreenError("The machine's screen refused the connection.")
    kinds = await _exact(reader, count)
    if VNC_AUTH not in kinds:
        raise ScreenError("The machine's screen does not ask for its password.")
    writer.write(bytes([VNC_AUTH]))
    await writer.drain()
    challenge = await _exact(reader, 16)
    writer.write(vnc_response(password, challenge))
    await writer.drain()
    result = struct.unpack(">I", await _exact(reader, 4))[0]
    if result != 0:
        raise ScreenError("The machine's screen did not take its password.")


class _Browser:
    """The browser's side, read as a byte stream across WebSocket messages."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.buf = b""

    async def read(self, n: int) -> bytes:
        while len(self.buf) < n:
            message = await asyncio.wait_for(self.ws.receive(), 30)
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            self.buf += message.get("bytes") or (message.get("text") or "").encode("latin-1", "replace")
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


async def browser_login(ws: WebSocket) -> bytes:
    """Speaks to the browser as a VNC server that asks no password; what the browser sent beyond it."""
    browser = _Browser(ws)
    await ws.send_bytes(VERSION)
    if not (await browser.read(12)).startswith(b"RFB 003."):
        raise ScreenError("The browser did not speak VNC.")
    await ws.send_bytes(bytes([1, NONE]))
    if (await browser.read(1))[0] != NONE:
        raise ScreenError("The browser chose another kind of sign-in.")
    await ws.send_bytes(struct.pack(">I", 0))
    return browser.buf


async def relay(ws: WebSocket, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, first: bytes) -> None:
    """Both ways, unchanged, until either side ends."""
    if first:
        writer.write(first)
        await writer.drain()

    async def to_browser() -> None:
        while True:
            data = await reader.read(65536)
            if not data:
                return
            await ws.send_bytes(data)

    async def to_screen() -> None:
        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                return
            data = message.get("bytes") or (message.get("text") or "").encode("latin-1", "replace")
            if data:
                writer.write(data)
                await writer.drain()

    tasks = [asyncio.create_task(to_browser()), asyncio.create_task(to_screen())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in pending:
            with contextlib.suppress(asyncio.CancelledError, OSError, WebSocketDisconnect, RuntimeError):
                await t
        for t in done:
            with contextlib.suppress(OSError, WebSocketDisconnect, RuntimeError):
                t.result()
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


def socket_fd(rootfs: str, socket_path: str) -> int:
    """The screen's socket inside the machine's disk, held by a descriptor that names only that socket. The guest's
    root owns every folder below rootfs, so each step is taken without following a link (open_dir_nofollow) and the
    socket itself is opened as a path only: a link or anything but a socket there is refused."""
    folder, _, name = socket_path.strip("/").rpartition("/")
    if not name or ".." in socket_path.split("/"):
        raise ScreenError("That is not the screen's socket.")
    held = open_dir_nofollow(rootfs, folder)
    try:
        fd = os.open(name, getattr(os, "O_PATH", 0) | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=held)
    finally:
        os.close(held)
    if not stat.S_ISSOCK(os.fstat(fd).st_mode):
        os.close(fd)
        raise ScreenError("The screen of this machine does not answer")
    return fd


async def open_socket(rootfs: str, socket_path: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """A connection to the screen's socket, through the descriptor socket_fd holds (Linux: /proc/self/fd/N names
    that very socket; no path the guest could change is looked up again)."""
    fd = socket_fd(rootfs, socket_path)
    try:
        return await asyncio.open_unix_connection(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)


async def serve(ws: WebSocket, rootfs: str, socket_path: str, password: str) -> None:
    """An accepted WebSocket to the machine's screen (its socket in the machine's disk), signed in with its password."""
    try:
        reader, writer = await asyncio.wait_for(open_socket(rootfs, socket_path), 5)
    except (OSError, TimeoutError, ScreenError):
        await _close(ws, 1011, "The screen of this machine does not answer")
        return
    try:
        await server_login(reader, writer, password)
        first = await browser_login(ws)
    except ScreenError as e:
        writer.close()
        await _close(ws, 1011, str(e))
        return
    except (OSError, WebSocketDisconnect, TimeoutError):
        writer.close()
        return
    await relay(ws, reader, writer, first)


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
        await ws.close(code=code, reason=reason)
