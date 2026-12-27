"""Friends' Kiboto F6 (ADR 0028): the plumbing under shared folders.

- Small servers of this box on unix sockets in a folder only Kiboto opens (`run_dir`): the folder server
  friends' boxes reach (TLS, fed_folders_dav) and the relay this box's own mounts of friends' folders use
  (fed_folders_relay). Each runs in a thread of its own, as the federation listener does, and starts only
  when it is first needed.
- `carry`: the bytes of one connection between a WebSocket and a unix socket, both ways, until either
  ends or `close` ends it (a share stopped, a friend's box unpaired or blocked). It reads nothing it
  carries: on the sharing box the bytes are TLS to its folder server.
- `reserve`/`release`: at most MAX_PER_BOX carried connections per friend's box and MAX_ALL in all, so
  shared folders never take the federation listener's room for calls, pairing and backups.

Imports nothing else of Friends' Kiboto, so the modules above it may import it."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger

RUN_DIR = os.path.join(DATA_DIR, "federation", "run")
CHUNK = 256 * 1024
IDLE_SECS = 600.0  # a carried connection with nothing in either direction this long is closed
HEAD_SECS = 20.0  # a request's headers arrive within this (after the connection opens or the last answer)
KEEP_ALIVE_SECS = 15  # an open connection between requests
MAX_PER_BOX = 8  # carried connections of one friend's box at a time
MAX_ALL = 48  # of all friends' boxes together (the listener has this much more room than it had)

_lock = threading.Lock()
_servers: dict[str, dict[str, Any]] = {}  # name -> server, thread, socket path, mark
_carried: dict[int, dict[str, Any]] = {}  # id -> peer, share, loop, task
_held: dict[str, int] = {}  # friend's box -> connections it holds now (reserve/release)


def run_dir() -> str:
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(RUN_DIR, 0o700)
    return RUN_DIR


def socket_path(name: str) -> str:
    return os.path.join(run_dir(), f"{name}.sock")


def running(name: str) -> bool:
    found = _servers.get(name)
    return bool(found and found["thread"].is_alive() and found["server"].started)


def mark(name: str) -> Any:
    found = _servers.get(name)
    return found.get("mark") if found else None


def serve(name: str, app: Any, ssl_context: Any = None, mark_: Any = None, timeout: float = 5.0) -> str:
    """Starts the server `name` on its socket (again when it runs with another `mark_`, such as a new
    certificate); returns the socket's path once it answers."""
    import uvicorn

    from backend.quiet_server import QuietServer

    with _lock:
        if running(name) and mark(name) == mark_:
            return socket_path(name)
        _stop_locked(name)
        path = socket_path(name)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        extra: dict[str, Any] = {}
        if ssl_context is not None:  # TLS from a context made here (its key never stays on disk)
            extra["ssl_context_factory"] = lambda _config, _default: ssl_context
        config = uvicorn.Config(
            app,
            uds=path,
            lifespan="off",
            log_level="warning",
            access_log=False,
            proxy_headers=False,
            server_header=False,
            limit_concurrency=64,
            timeout_keep_alive=KEEP_ALIVE_SECS,
            http=_protocol(),  # with a deadline for each request's headers
            **extra,
        )
        server = QuietServer(config)  # wakes once a second when idle (hwidle-1)
        thread = threading.Thread(target=server.run, daemon=True, name=f"fedfold-{name}")
        thread.start()
        _servers[name] = {"server": server, "thread": thread, "path": path, "mark": mark_}
    deadline = time.monotonic() + timeout
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError(f"the {name} server did not start")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    logger.info("[Federation] Shared folders: the %s server runs", name)
    return path


def _protocol() -> type:
    """uvicorn's HTTP protocol, closing a connection whose next request's headers have not all come within
    HEAD_SECS (a byte now and then keeps uvicorn's own keep-alive timer from ever firing)."""
    from uvicorn.protocols.http.h11_impl import H11Protocol

    class Deadline(H11Protocol):
        _head: asyncio.TimerHandle | None = None

        def _arm(self) -> None:
            self._disarm()
            self._head = self.loop.call_later(HEAD_SECS, self._late)

        def _disarm(self) -> None:
            if self._head is not None:
                self._head.cancel()
                self._head = None

        def _late(self) -> None:
            self._head = None
            waiting = self.cycle is None or self.cycle.response_complete  # no request under way: its headers are late
            if waiting and not self.transport.is_closing():
                self.transport.close()

        def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
            super().connection_made(transport)
            self._arm()

        def handle_events(self) -> None:
            before = self.cycle
            super().handle_events()
            if self.cycle is not before:  # a request's headers are in
                self._disarm()

        def on_response_complete(self) -> None:
            super().on_response_complete()
            if not self.transport.is_closing():
                self._arm()

        def connection_lost(self, exc: Exception | None) -> None:
            self._disarm()
            super().connection_lost(exc)

    return Deadline


def _stop_locked(name: str) -> None:
    found = _servers.pop(name, None)
    if not found:
        return
    found["server"].should_exit = True
    found["thread"].join(timeout=5)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(found["path"])


def stop(name: str) -> None:
    with _lock:
        _stop_locked(name)


# --- carrying one connection --------------------------------------------------------------------------------
async def _ws_to_sock(receive: Callable[[], Any], writer: asyncio.StreamWriter, seen: list[float]) -> None:
    while True:
        data = await receive()
        if data is None:
            return
        seen[0] = time.monotonic()
        writer.write(data)
        await writer.drain()


async def _sock_to_ws(reader: asyncio.StreamReader, send: Callable[[bytes], Any], seen: list[float]) -> None:
    while True:
        data = await reader.read(CHUNK)
        if not data:
            return
        seen[0] = time.monotonic()
        await send(data)


async def _idle(seen: list[float], idle: float) -> None:
    while True:
        await asyncio.sleep(min(idle, 30.0))
        if time.monotonic() - seen[0] >= idle:
            return


async def carry(
    receive: Callable[[], Any],
    send: Callable[[bytes], Any],
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    peer: str = "",
    share: str = "",
    idle: float = IDLE_SECS,
) -> None:
    """Bytes from `receive()` (None at its end) to `writer`, and from `reader` to `send(bytes)`, until one
    side ends, nothing moved for `idle` seconds, or `close` names this peer or share."""
    seen = [time.monotonic()]
    jobs = [
        asyncio.ensure_future(_ws_to_sock(receive, writer, seen)),
        asyncio.ensure_future(_sock_to_ws(reader, send, seen)),
        asyncio.ensure_future(_idle(seen, idle)),
    ]
    key = id(jobs[0])
    with _lock:
        _carried[key] = {"peer": peer, "share": share, "loop": asyncio.get_running_loop(), "jobs": jobs}
    try:
        await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for job in jobs:
            job.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(*jobs, return_exceptions=True)
        with _lock:
            _carried.pop(key, None)
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


def reserve(peer: str) -> bool:
    """Room for one more carried connection of this friend's box (False: it or all boxes have their most)."""
    with _lock:
        if _held.get(peer, 0) >= MAX_PER_BOX or sum(_held.values()) >= MAX_ALL:
            return False
        _held[peer] = _held.get(peer, 0) + 1
        return True


def release(peer: str) -> None:
    with _lock:
        left = _held.get(peer, 0) - 1
        if left > 0:
            _held[peer] = left
        else:
            _held.pop(peer, None)


def open_count(peer: str = "", share: str = "") -> int:
    with _lock:
        return sum(
            1 for c in _carried.values() if (not peer or c["peer"] == peer) and (not share or c["share"] == share)
        )


def close(peer: str = "", share: str = "") -> int:
    """Ends the carried connections of that friend's box or share (from any thread); how many."""
    if not peer and not share:
        return 0
    with _lock:
        found = [c for c in _carried.values() if (peer and c["peer"] == peer) or (share and c["share"] == share)]
    for c in found:
        for job in c["jobs"]:
            with contextlib.suppress(RuntimeError):  # its loop has ended already
                c["loop"].call_soon_threadsafe(job.cancel)
    return len(found)
