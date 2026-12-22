"""A one-tab PTY for a running, Kiboto-managed light machine.

Companion owns the attach process. On Kiboto OS the root service owns it and lends only
the terminal master to the web worker over the already authenticated door connection.
Closing that connection ends the attach, including when a web worker dies.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import WebSocket, WebSocketDisconnect

from backend import door, settings
from backend.services import host_terminal, lxc_host, lxc_rules


@dataclass
class Session:
    master: int
    owner: socket.socket | subprocess.Popen[bytes]

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.master)
        if isinstance(self.owner, socket.socket):
            self.owner.close()
        else:
            host_terminal.terminate_proc(self.owner)


def _start_here(name: str) -> Session:
    if settings.test_mode():
        raise PermissionError("Terminal disabled in tests")
    name = lxc_rules.check_name(name)
    if not lxc_host.read_record(name) or lxc_host.state_of(name) != "running":
        raise ValueError("Light machine is not running")
    # No caller-selected executable, arguments, environment, path or elevated attach.
    master, proc = host_terminal.spawn_program_pty(
        [
            "/usr/bin/lxc-attach",
            "-P",
            lxc_host.lxcpath(),
            "-n",
            name,
            "--clear-env",
            "--set-var",
            "TERM=xterm-256color",
            "--set-var",
            "HOME=/root",
            "--",
            "/bin/sh",
            "-l",
        ]
    )
    return Session(master, proc)


def serve_here(name: str, connection: socket.socket) -> None:
    """Door only. The operation's concurrency slot lasts for the entire session."""
    session = _start_here(name)
    try:
        socket.send_fds(connection, [b"T"], [session.master])
        connection.settimeout(None)
        # No commands are accepted on the control socket. Even a single byte ends the session.
        connection.recv(1)
    finally:
        session.close()


def _open(name: str) -> Session:
    if settings.test_mode():
        raise PermissionError("Terminal disabled in tests")
    if lxc_host.companion():
        return _start_here(name)
    # Never fall back to a local shell on a missing or older door.
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(20)
        conn.connect(door.SOCK)
        request = {"op": "lxc.terminal", "args": {"name": lxc_rules.check_name(name)}}
        conn.sendall(json.dumps(request).encode() + b"\n")
        marker, fds, flags, _ = socket.recv_fds(conn, 1, 1, socket.MSG_CMSG_CLOEXEC)
        if marker != b"T" or len(fds) != 1 or flags & socket.MSG_CTRUNC:
            for fd in fds:
                os.close(fd)
            raise OSError("Light machine terminal unavailable")
        # Some Python versions ignore recv_fds' flags.
        os.set_inheritable(fds[0], False)
        return Session(fds[0], conn)
    except (OSError, ValueError, RuntimeError):
        conn.close()
        raise


async def stream(
    websocket: WebSocket, name: str, timeout: int, *, on_ready: Callable[[], Awaitable[None]] | None = None
) -> None:
    """Cancellation while the worker is opening the terminal must still reclaim the PTY."""
    opening = asyncio.create_task(asyncio.to_thread(_open, name))
    try:
        session = await asyncio.shield(opening)
    except asyncio.CancelledError:
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            session = await opening
            await asyncio.to_thread(session.close)
        raise
    try:
        if on_ready is not None:
            await on_ready()
        await host_terminal.stream_pty(websocket, session.master, timeout)
    finally:
        await asyncio.to_thread(session.close)
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await websocket.close(code=1000)
