"""Kiboto's DLNA media server in a Companion on Docker's own network: the TVs' connections passed on.

Standard library only; runs beside dlna_ssdp.py in the helper container on the host's network.
It listens on the media server's port on each home network address of the machine and passes
each connection from a home address on to the app's own server inside its container, which is
not published on any port. The first line it sends there names the secret the app gave the helper,
the device's address and the address the device asked for:

    KIBOTO-DLNA <secret> <device address> <address the device used>

so the app checks the device itself (it only answers home addresses) and writes that address into
the links it gives out. A connection from anywhere else gets 403 here and goes no further.
"""

from __future__ import annotations

import contextlib
import hmac
import socket
import sys
import threading
from collections.abc import Callable
from typing import Any

PREFACE = "KIBOTO-DLNA"
MAX_CONNECTIONS = 32
CONNECT_S = 10.0
IDLE_S = 300.0  # a TV that paused may sit a while before it reads on
CHUNK = 256 * 1024
REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


def preface(secret: str, client: str, local: str) -> bytes:
    return f"{PREFACE} {secret} {client} {local}\r\n".encode()


def read_preface(line: bytes, secret: str) -> tuple[str, str] | None:
    """(device address, address it used) from the relay's first line; None unless it is the relay's."""
    parts = line.decode("ascii", "replace").strip().split(" ")
    if len(parts) != 4 or parts[0] != PREFACE or not secret:
        return None
    if not hmac.compare_digest(parts[1].encode(), secret.encode()):
        return None
    return parts[2][:64], parts[3][:64]


def _pipe(src: Any, dst: Any) -> None:
    """Copies one direction until the end, then tells the other side no more comes."""
    with contextlib.suppress(OSError):  # either side went away: both ends close in _pass_on
        while True:
            data = src.recv(CHUNK)
            if not data:
                break
            dst.sendall(data)
    with contextlib.suppress(OSError):  # already closed
        dst.shutdown(socket.SHUT_WR)


class Relay:
    """One listening address of the machine, passing connections on to `to`."""

    def __init__(
        self,
        ip: str,
        port: int,
        to: tuple[str, int],
        secret: str,
        allowed: Callable[[str], bool],
        listener: Any = None,
        connect: Callable[..., Any] = socket.create_connection,
    ):
        self.ip = ip
        self.to = to
        self.secret = secret
        self.allowed = allowed
        self.connect = connect
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        if listener is None:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((ip, port))
            listener.listen(16)
        self.listener = listener

    def take(self, conn: Any, addr: tuple[str, int]) -> bool:
        """One accepted connection: refused (403) unless from home, else passed on on a thread."""
        src = str(addr[0])
        if not self.allowed(src):
            with contextlib.suppress(OSError):  # it left already
                conn.sendall(REFUSED)
            conn.close()
            return False
        if not self.slots.acquire(blocking=False):
            conn.close()
            return False
        threading.Thread(target=self._pass_on, args=(conn, src), daemon=True, name="dlna-relay-conn").start()
        return True

    def _pass_on(self, conn: Any, src: str) -> None:
        upstream = None
        try:
            conn.settimeout(IDLE_S)
            upstream = self.connect(self.to, timeout=CONNECT_S)
            upstream.settimeout(IDLE_S)
            upstream.sendall(preface(self.secret, src, self.ip))
            back = threading.Thread(target=_pipe, args=(upstream, conn), daemon=True, name="dlna-relay-back")
            back.start()
            _pipe(conn, upstream)
            back.join(IDLE_S)
        except OSError as e:
            print(f"[dlna] could not reach the app for {src}: {e}", file=sys.stderr, flush=True)
        finally:
            for s in (conn, upstream):
                if s is not None:
                    s.close()
            self.slots.release()

    def serve(self, stop: threading.Event) -> None:
        self.listener.settimeout(1.0)
        while not stop.is_set():
            try:
                conn, addr = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            self.take(conn, addr)
        self.listener.close()
