"""A PTY for a running, Kiboto-managed light machine: a Terminal tab (or a kept session, LightHolder).

Companion owns the attach process. On Kiboto OS the root service owns it and lends only
the terminal master to the web worker over the already authenticated door connection.
Closing that connection ends the attach, including when a web worker dies.

Closing a terminal ends its shell inside the guest first, then lxc-attach, and reaps both: the shell
must never outlive lxc-attach. Killed first, lxc-attach would leave the shell to the nearest reaper,
which in Companion's container is Kiboto's own web process (process 1 there); it never waits for it,
the dead shell stays a zombie, and the guest's process namespace can't end, so the machine never
finishes stopping. Stopping a light machine ends its open terminals first (end_all).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import WebSocket, WebSocketDisconnect

from backend import door, settings
from backend.services import host_terminal, lxc_host, lxc_rules, term_sessions

SHELL_WAIT = 1.0  # seconds the shell gets after its hang-up before it is killed
END_WAIT = 3.0  # seconds a stop waits for the machine's terminals to close
DOOR_SLOTS = 4  # the door's lxc.terminal at_once: kept light sessions never take every one
SHELLS = frozenset({"sh", "bash", "ash", "dash", "zsh", "fish", "ksh", "lxc-attach", "login"})

_lock = threading.Lock()
_sessions: dict[int, tuple[str, Session]] = {}  # id(session) -> (machine, session): what end_all ends


@dataclass(eq=False)
class Session:
    master: int
    owner: socket.socket | subprocess.Popen[bytes]
    closed: bool = field(default=False)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with _lock:
            _sessions.pop(id(self), None)
        if isinstance(self.owner, socket.socket):
            with contextlib.suppress(OSError):
                os.close(self.master)
            self.owner.close()  # the door ends the shell and lxc-attach on its side (_end_attach)
            return
        guest = _descendants(self.owner.pid)  # read before the hang-up: they are re-parented after
        with contextlib.suppress(OSError):
            os.close(self.master)
        _end_attach(self.owner, guest)

    def end(self) -> None:
        """Ends the shell from outside (a stop): the stream sees the end and closes the session itself."""
        if isinstance(self.owner, socket.socket):
            with contextlib.suppress(OSError):
                self.owner.shutdown(socket.SHUT_RDWR)
            return
        _signal(_descendants(self.owner.pid), signal.SIGHUP)

    def kill(self) -> None:
        """A shell that did not end on its hang-up: killed with its lxc-attach, both waited for. The terminal stays
        open until its stream closes the session (closing it under a running stream would pull its fd away)."""
        if isinstance(self.owner, socket.socket):
            return
        guest = _descendants(self.owner.pid)
        _signal(guest, signal.SIGKILL)
        host_terminal.terminate_proc(self.owner)
        _reap(guest)


def _comm(pid: int) -> str:
    try:
        with open(f"/proc/{int(pid)}/comm", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()[:32]
    except (OSError, ValueError):
        return ""


def _children(pid: int) -> list[int]:
    """The processes whose parent is pid ([] without /proc)."""
    out: list[int] = []
    try:
        tasks = os.listdir(f"/proc/{int(pid)}/task")
    except OSError:
        return out
    for tid in tasks:
        try:
            with open(f"/proc/{int(pid)}/task/{tid}/children", encoding="ascii") as fh:
                out += [int(x) for x in fh.read().split() if x.isdecimal()]
        except (OSError, ValueError):
            continue
    return out


def _descendants(pid: int) -> list[int]:
    """Every process below pid (the attach's helper and the shell in the guest), deepest last."""
    seen: list[int] = []
    todo = _children(pid)
    while todo and len(seen) < 256:
        p = todo.pop(0)
        if p in seen:
            continue
        seen.append(p)
        todo += _children(p)
    return seen


def _signal(pids: list[int], sig: int) -> None:
    for p in pids:
        with contextlib.suppress(OSError):
            os.kill(p, sig)


REAP_WAIT = 1.0  # seconds a closed terminal's killed shell gets to be waited for once it is re-parented here


def _reap(pids: list[int], wait: float = REAP_WAIT) -> None:
    """Waits for those of pids that are, or become, this process's children (re-parented here after lxc-attach
    ended): each until it ended and was waited for, or it is not ours (another process waits for it)."""
    left = list(pids)
    until = time.monotonic() + wait
    while left:
        for p in list(left):
            try:
                done, _status = os.waitpid(p, os.WNOHANG)
            except (ChildProcessError, OSError):
                left.remove(p)  # not ours: its own parent waits for it
                continue
            if done:
                left.remove(p)
        if not left or time.monotonic() >= until:
            return
        time.sleep(0.02)


def _alive(pids: list[int]) -> list[int]:
    out = []
    for p in pids:
        try:
            os.kill(p, 0)
        except OSError:
            continue
        out.append(p)
    return out


def _end_attach(proc: subprocess.Popen[bytes], guest: list[int]) -> None:
    """The shell first (a hang-up, then a kill), then lxc-attach, each waited for: no zombie stays."""
    _signal(guest, signal.SIGHUP)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=SHELL_WAIT)  # lxc-attach waits for its shell and ends by itself
    left = _alive(guest)
    if left:
        _signal(left, signal.SIGKILL)
    host_terminal.terminate_proc(proc)  # waits for lxc-attach (its own escalation when it still runs)
    _reap(guest)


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
        cloexec = getattr(socket, "MSG_CMSG_CLOEXEC", 0)  # Linux only (the door is there); typeshed lacks it elsewhere
        marker, fds, flags, _ = socket.recv_fds(conn, 1, 1, cloexec)
        if marker != b"T" or len(fds) != 1 or flags & socket.MSG_CTRUNC:
            for fd in fds:
                os.close(fd)
            raise OSError("Light machine terminal unavailable")
        # Some Python versions ignore recv_fds' flags.
        os.set_inheritable(fds[0], False)
        os.set_blocking(fds[0], False)
        return Session(fds[0], conn)
    except (OSError, ValueError, RuntimeError):
        conn.close()
        raise


def open_session(name: str) -> Session:
    """A terminal into the machine, counted for end_all until it closes."""
    session = _open(name)
    with _lock:
        _sessions[id(session)] = (name, session)
    return session


def open_count(name: str = "") -> int:
    with _lock:
        return sum(1 for machine, _s in _sessions.values() if not name or machine == name)


def end_all(name: str, wait: float = END_WAIT) -> int:
    """Ends every terminal open into this machine (before it stops); how many there were. Waits up to
    `wait` seconds for them to close."""
    with _lock:
        mine = [s for machine, s in _sessions.values() if machine == name]
    for session in mine:
        session.end()
    end = time.monotonic() + wait
    while mine and time.monotonic() < end and any(not s.closed for s in mine):
        time.sleep(0.05)
    for session in mine:
        if not session.closed:
            session.kill()
    return len(mine)


async def stream(
    websocket: WebSocket, name: str, timeout: int, *, on_ready: Callable[[], Awaitable[None]] | None = None
) -> None:
    """Cancellation while the worker is opening the terminal must still reclaim the PTY."""
    opening = asyncio.create_task(asyncio.to_thread(open_session, name))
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


class LightHolder(term_sessions.PtyHolder):
    """A kept session's shell in a light machine (term_sessions): the same attach as a tab's, held by the broker
    instead of one WebSocket. It ends with Kiboto, with the machine, or when the session ends."""

    name = "light"
    survives_restart = False

    def __init__(self, machine: str) -> None:
        super().__init__(spawn=self._attach)
        self.machine = lxc_rules.check_name(machine)
        self.session: Session | None = None

    def _attach(self) -> tuple[int, None]:
        try:
            self.session = open_session(self.machine)
        except (ValueError, RuntimeError) as exc:  # the broker drops a session whose start raised OSError
            raise OSError(str(exc)) from exc
        return self.session.master, None

    def foreground(self) -> tuple[bool, str]:
        """At its prompt when the program in front is a shell (or can't be read)."""
        try:
            front = os.tcgetpgrp(self.fd)
        except OSError:
            return True, ""
        word = _comm(front) if front > 0 else ""
        return (True, "") if not word or word in SHELLS else (False, word)

    async def close(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if self._loop is not None and self.fd >= 0:
            with contextlib.suppress(ValueError, OSError):
                self._loop.remove_reader(self.fd)
            with contextlib.suppress(ValueError, OSError):
                self._loop.remove_writer(self.fd)
        session, self.session, self.fd = self.session, None, -1
        if session is not None:
            await asyncio.to_thread(session.close)  # the shell, lxc-attach and the terminal itself
