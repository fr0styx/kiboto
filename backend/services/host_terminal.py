"""Admin-gated interactive host PTY terminal service (Wave 1: Terminal app).

Enforces:
- Edition-aware defaults: host shell available on Kiboto OS, opt-in OFF by default on Companion.
- Single-use 60-second permits minted only after fresh admin password (+ MFA) elevation.
- Per-user concurrency cap (MAX_SESSIONS_PER_USER) and idle timeout (60..3600s, default 900s).
- Fixed shell allowlist (/bin/bash, /bin/sh) with zero user-supplied command strings.
- Strict refusal in test_mode() so unit/CI tests never spawn real host shells.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import json
import os
import pty
import secrets
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
from collections import deque
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from backend import runtime, settings
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json
from backend.logging_config import one_line

PERMIT_SECONDS = 60
DEFAULT_IDLE_TIMEOUT = 900
MIN_IDLE_TIMEOUT = 60
MAX_IDLE_TIMEOUT = 3600
MAX_SESSIONS_PER_USER = 4
MAX_TABS = 8

_IDLE_POLL_SECONDS = 5.0
_COALESCE_WINDOW_S = 0.006
_COALESCE_MAX_BYTES = 16 * 1024
_HIGH_WATER = 128
_LOW_WATER = 64

_ALLOWED_SHELLS = ("/bin/bash", "/bin/sh")

QUICK_CHECKS: list[dict[str, str]] = [
    {"id": "uptime", "label": "Uptime & load", "cmd": "uptime", "scope": "both"},
    {"id": "disk", "label": "Disk space", "cmd": "df -h", "scope": "both"},
    {"id": "memory", "label": "Memory usage", "cmd": "free -h", "scope": "both"},
    {"id": "network", "label": "Network addresses", "cmd": "ip -br a", "scope": "host"},
    {"id": "top_cpu", "label": "Top CPU processes", "cmd": "ps aux --sort=-%cpu | head -n 15", "scope": "host"},
    {"id": "zpool", "label": "ZFS pool status", "cmd": "zpool status", "scope": "host"},
    {"id": "uname", "label": "Kernel & OS", "cmd": "uname -a", "scope": "both"},
]

_lock = threading.Lock()
_permits: dict[str, tuple[str, float]] = {}  # permit -> (user_id, expires_at)
_active_counts: dict[str, int] = {}  # user_id -> live host shell count


def settings_path() -> str:
    return os.path.join(DATA_DIR, "terminal_settings.json")


def default_host_shell_enabled() -> bool:
    """Kiboto OS enables admin host shell by default; Companion keeps it opt-in OFF."""
    return runtime.edition() == "os"


def load_settings() -> dict[str, Any]:
    path = settings_path()
    data: dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict):
                data = parsed
        except (OSError, ValueError):
            logger.warning("[Terminal] Could not read %s; using defaults", one_line(os.path.basename(path)))
    enabled = data.get("host_shell_enabled")
    if not isinstance(enabled, bool):
        enabled = default_host_shell_enabled()
    raw_idle = data.get("idle_timeout_seconds", DEFAULT_IDLE_TIMEOUT)
    try:
        idle = int(raw_idle)
    except (TypeError, ValueError):
        idle = DEFAULT_IDLE_TIMEOUT
    idle = max(MIN_IDLE_TIMEOUT, min(MAX_IDLE_TIMEOUT, idle))
    return {"host_shell_enabled": enabled, "idle_timeout_seconds": idle}


def _stored() -> dict[str, Any]:
    """The settings file as written (keys of both settings groups), {} when missing or unreadable."""
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            parsed = json.load(fh)
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def save_settings(host_shell_enabled: bool, idle_timeout_seconds: int) -> dict[str, Any]:
    clamped_idle = max(MIN_IDLE_TIMEOUT, min(MAX_IDLE_TIMEOUT, int(idle_timeout_seconds)))
    payload = {
        "host_shell_enabled": bool(host_shell_enabled),
        "idle_timeout_seconds": clamped_idle,
    }
    kept = {k: v for k, v in _stored().items() if k in _KEEP_KEYS}  # the keep settings stay as they were
    atomic_write_json(settings_path(), {**kept, **payload}, indent=2)
    return payload


# Sessions that keep running after their tab closes (backend/services/term_sessions.py): off by default on both
# editions, so nothing changes on upgrade; the background limit is one of four choices (8 hours unless chosen).
KEEP_BACKGROUND_CHOICES = (3600, 28800, 86400, 259200)
DEFAULT_KEEP_BACKGROUND = 28800
_KEEP_KEYS = ("keep_sessions", "background_limit_seconds")


def load_keep_settings() -> dict[str, Any]:
    data = _stored()
    keep = data.get("keep_sessions")
    limit = data.get("background_limit_seconds")
    return {
        "keep_sessions": keep if isinstance(keep, bool) else False,
        "background_limit_seconds": limit if limit in KEEP_BACKGROUND_CHOICES else DEFAULT_KEEP_BACKGROUND,
    }


def save_keep_settings(keep_sessions: bool, background_limit_seconds: int) -> dict[str, Any]:
    if background_limit_seconds not in KEEP_BACKGROUND_CHOICES:
        raise ValueError("background_limit_seconds must be one of the listed choices")
    payload = {"keep_sessions": bool(keep_sessions), "background_limit_seconds": int(background_limit_seconds)}
    atomic_write_json(settings_path(), {**_stored(), **payload}, indent=2)
    return payload


def issue_permit(user_id: str) -> str:
    """Mints a single-use host shell permit bound to `user_id` for PERMIT_SECONDS."""
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with _lock:
        for k, (_uid, exp) in list(_permits.items()):
            if exp < now:
                _permits.pop(k, None)
        _permits[token] = (str(user_id or ""), now + PERMIT_SECONDS)
    return token


def take_permit(permit: str, user_id: str) -> bool:
    """Consumes a single-use host shell permit; returns True only if valid and unexpired."""
    if not permit:
        return False
    now = time.monotonic()
    with _lock:
        entry = _permits.pop(permit, None)
    if entry is None:
        return False
    uid, exp = entry
    return uid == str(user_id or "") and exp >= now


def acquire_slot(user_id: str) -> bool:
    uid = str(user_id or "")
    with _lock:
        cur = _active_counts.get(uid, 0)
        if cur >= MAX_SESSIONS_PER_USER:
            return False
        _active_counts[uid] = cur + 1
        return True


def release_slot(user_id: str) -> None:
    uid = str(user_id or "")
    with _lock:
        cur = _active_counts.get(uid, 0)
        if cur <= 1:
            _active_counts.pop(uid, None)
        else:
            _active_counts[uid] = cur - 1


def _pick_shell() -> str:
    for candidate in _ALLOWED_SHELLS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return "/bin/sh"


def _resize_pty(fd: int, cols: Any, rows: Any) -> None:
    if fd < 0:
        return
    try:
        c = max(10, min(500, int(cols)))
        r = max(4, min(200, int(rows)))
    except (TypeError, ValueError):
        return
    winsize = struct.pack("HHHH", r, c, 0, 0)
    with contextlib.suppress(OSError, ValueError):
        fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def _clean_env() -> dict[str, str]:
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "LANG": "C.UTF-8",
        "HOME": os.environ.get("HOME", "/root"),
    }


# A Python preexec_fn can block on a lock held by a vanished thread after fork.
# Attach the terminal in a fresh interpreter instead. The program and its arguments
# stay separate from this fixed code. Exec keeps the session leader and closes the
# status socket on success, so the parent still learns of launch failures.
_PTY_LAUNCH = """
import fcntl, os, sys, termios
fd = int(sys.argv[1])
os.set_inheritable(fd, False)
os.write(fd, b"+")
try:
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.execv(sys.argv[2], sys.argv[2:])
except OSError as exc:
    os.write(fd, bytes([exc.errno]))
    os._exit(127)
"""


def _start_program(argv: list[str], slave_fd: int, *, cwd: str = "") -> subprocess.Popen[bytes]:
    parent, child = socket.socketpair()
    with parent, child:
        fd = child.fileno()
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _PTY_LAUNCH, str(fd), *argv],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
            pass_fds=(fd,),
            env=_clean_env(),
            cwd=cwd or None,
        )
        child.close()
        try:
            parent.settimeout(5)
            if parent.recv(1) != b"+":
                raise OSError(errno.EIO, "Terminal launcher did not start")
            error = parent.recv(1)
            if error:
                raise OSError(error[0], os.strerror(error[0]), argv[0])
        except OSError:
            _terminate_proc(proc)
            raise
        return proc


def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    for sig, wait_s in ((signal.SIGHUP, 0.4), (signal.SIGTERM, 0.8), (signal.SIGKILL, 0.5)):
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, sig)
        try:
            proc.wait(timeout=wait_s)
            return
        except subprocess.TimeoutExpired:
            continue


def _spawn_shell_pty(cwd: str = "") -> tuple[int, subprocess.Popen[bytes]]:
    return _spawn_pty([_pick_shell()], cwd=cwd)


def _spawn_pty(argv: list[str], *, cwd: str = "") -> tuple[int, subprocess.Popen[bytes]]:
    """A program on a new pseudo-terminal with the clean environment: the shell, or on Kiboto OS the tmux client of
    a kept session (term_tmux)."""
    master_fd, slave_fd = pty.openpty()
    proc = None
    try:
        _resize_pty(master_fd, 100, 30)
        os.set_blocking(master_fd, False)
        proc = _start_program(argv, slave_fd, cwd=cwd)
        return master_fd, proc
    finally:
        os.close(slave_fd)
        if proc is None:
            os.close(master_fd)


async def _write_pty(
    loop: asyncio.AbstractEventLoop,
    master_fd: int,
    data: bytes,
    stop_event: asyncio.Event,
) -> bool:
    """Writes all bytes to a non-blocking PTY FD, awaiting writability on EAGAIN."""
    view = memoryview(data)
    sent = 0
    total = len(view)
    while sent < total and not stop_event.is_set():
        try:
            written = os.write(master_fd, view[sent:])
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                return False
            waiter: asyncio.Future[None] = loop.create_future()

            def _on_writable(fut: asyncio.Future[None] = waiter) -> None:
                if not fut.done():
                    fut.set_result(None)

            loop.add_writer(master_fd, _on_writable)
            try:
                await waiter
            finally:
                with contextlib.suppress(ValueError, OSError):
                    loop.remove_writer(master_fd)
            continue
        if written <= 0:
            return False
        sent += written
    return True


# The session broker (term_sessions.py) holds a host shell longer than one WebSocket; it starts and ends it with the
# same code, so the shell, its clean environment and its one counted program start stay in this module (ADR 0006).
spawn_shell_pty = _spawn_shell_pty
spawn_program_pty = _spawn_pty
pick_shell = _pick_shell
clean_env = _clean_env
resize_pty = _resize_pty
terminate_proc = _terminate_proc
write_pty = _write_pty


async def stream_host_terminal(
    websocket: WebSocket,
    *,
    idle_timeout_seconds: int = DEFAULT_IDLE_TIMEOUT,
    cwd: str = "",
) -> float:
    """Runs an interactive host PTY shell over `websocket`. Returns session duration in seconds."""
    started = time.monotonic()
    if settings.test_mode():
        await websocket.send_bytes(b"\r\n[Host shell is disabled in test mode.]\r\n")
        await websocket.close(code=1008, reason="Host shell disabled in test mode")
        return 0.0

    try:
        master_fd, proc = await (
            asyncio.to_thread(_spawn_shell_pty, cwd) if cwd else asyncio.to_thread(_spawn_shell_pty)
        )
    except OSError as exc:
        logger.warning("[Terminal] Failed to start host shell: %s", one_line(exc))
        await websocket.send_bytes(b"\r\n[Could not start host shell.]\r\n")
        await websocket.close(code=1011, reason="Could not start host shell")
        return time.monotonic() - started

    try:
        await stream_pty(websocket, master_fd, idle_timeout_seconds)
    finally:
        if proc is not None:
            await asyncio.to_thread(_terminate_proc, proc)
        with contextlib.suppress(OSError):
            os.close(master_fd)
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close(code=1000)
    return round(time.monotonic() - started, 2)


async def stream_pty(websocket: WebSocket, master_fd: int, idle_timeout_seconds: int) -> None:
    """Relay a PTY with backpressure, resize and idle timeout. The caller owns its lifetime."""
    loop = asyncio.get_running_loop()
    buf: deque[bytes] = deque()
    reader_paused = [False]
    eof = [False]
    data_ready = asyncio.Event()
    last_activity = [time.monotonic()]
    stop_event = asyncio.Event()

    def _on_pty_readable() -> None:
        try:
            chunk = os.read(master_fd, 4096)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return
            chunk = b""
        if not chunk:
            eof[0] = True
            reader_paused[0] = False
            with contextlib.suppress(ValueError, OSError):
                loop.remove_reader(master_fd)
            data_ready.set()
            return
        last_activity[0] = time.monotonic()
        buf.append(chunk)
        data_ready.set()
        if len(buf) >= _HIGH_WATER and not reader_paused[0]:
            reader_paused[0] = True
            with contextlib.suppress(ValueError, OSError):
                loop.remove_reader(master_fd)

    loop.add_reader(master_fd, _on_pty_readable)

    def _drain_batch(batch: bytearray) -> None:
        while buf and (not batch or len(batch) + len(buf[0]) <= _COALESCE_MAX_BYTES):
            batch.extend(buf.popleft())
            if reader_paused[0] and len(buf) <= _LOW_WATER and not eof[0] and not stop_event.is_set():
                reader_paused[0] = False
                with contextlib.suppress(ValueError, OSError):
                    loop.add_reader(master_fd, _on_pty_readable)

    async def _pty_to_ws() -> None:
        while not stop_event.is_set():
            while not buf and not eof[0] and not stop_event.is_set():
                data_ready.clear()
                if buf or eof[0] or stop_event.is_set():
                    break
                await data_ready.wait()
            if stop_event.is_set():
                break
            if buf:
                batch = bytearray()
                _drain_batch(batch)
                if len(batch) < _COALESCE_MAX_BYTES and not eof[0] and not stop_event.is_set():
                    deadline = time.monotonic() + _COALESCE_WINDOW_S
                    while len(batch) < _COALESCE_MAX_BYTES and not eof[0] and not stop_event.is_set():
                        if buf:
                            if len(batch) + len(buf[0]) > _COALESCE_MAX_BYTES:
                                break
                            _drain_batch(batch)
                            continue
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        data_ready.clear()
                        if buf or eof[0] or stop_event.is_set():
                            continue
                        try:
                            await asyncio.wait_for(data_ready.wait(), timeout=remaining)
                        except TimeoutError:
                            break
                if not stop_event.is_set():
                    await websocket.send_bytes(bytes(batch))
            elif eof[0]:
                break

    async def _ws_to_pty() -> None:
        while not stop_event.is_set():
            msg = await websocket.receive()
            mtype = msg.get("type")
            if mtype == "websocket.disconnect":
                break
            last_activity[0] = time.monotonic()
            raw_bytes = msg.get("bytes")
            if raw_bytes:
                ok = await _write_pty(loop, master_fd, raw_bytes, stop_event)
                if not ok:
                    break
                continue
            text = msg.get("text")
            if text:
                try:
                    ctrl = json.loads(text)
                except ValueError:
                    ctrl = None
                if isinstance(ctrl, dict) and ctrl.get("type") == "resize":
                    _resize_pty(master_fd, ctrl.get("cols", 100), ctrl.get("rows", 30))

    async def _idle_watchdog() -> None:
        limit = max(MIN_IDLE_TIMEOUT, min(MAX_IDLE_TIMEOUT, int(idle_timeout_seconds)))
        while not stop_event.is_set():
            await asyncio.sleep(_IDLE_POLL_SECONDS)
            if time.monotonic() - last_activity[0] >= limit:
                with contextlib.suppress(OSError, RuntimeError, WebSocketDisconnect):
                    await websocket.send_bytes(b"\r\n\x1b[33m[Session closed after inactivity timeout.]\x1b[0m\r\n")
                    await websocket.close(code=1000, reason="Idle timeout")
                break

    tasks = [
        asyncio.create_task(_pty_to_ws()),
        asyncio.create_task(_ws_to_pty()),
        asyncio.create_task(_idle_watchdog()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop_event.set()
        data_ready.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with contextlib.suppress(ValueError, OSError):
            loop.remove_reader(master_fd)
        with contextlib.suppress(ValueError, OSError):
            loop.remove_writer(master_fd)
