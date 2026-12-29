"""Whether another device is sending files to Kiboto now: uploads, WebDAV, a friend's backup.

Every request that changes something passes `Incoming` on the web port, on WebDAV's own and on the friends'
one. What goes to an app through its sign-in gate is not counted: some apps send small requests without a
size all day. It keeps a few numbers in memory and nothing about who or what. Big uploads come in pieces of
a few seconds each, so a piece counts for a minute after it ended, unless it was refused: a program with an
old password tries again and again. A sender that disappears (a phone out of reach) never says so, and
Kiboto would wait for its next piece without end: after five minutes of silence it does not count.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

CHANGES = frozenset({"POST", "PUT", "PATCH", "DELETE", "COPY", "MOVE"})
REFUSED = frozenset({401, 403, 429})
FILE_BYTES = 64 * 1024  # what the pages send of themselves stays far below
QUIET_SECS = 60.0  # between two pieces of one copy
LONG_SECS = 3.0  # a change that is worked on for longer: a machine restored, a pool made
SILENT_SECS = 300.0  # nothing came for so long: the sender is gone


@dataclass
class _Change:
    since: float
    file: bool
    waits: float | None = None  # since when it waits for the next piece of what is sent
    refused: bool = False


_lock = threading.Lock()
_open: dict[int, _Change] = {}  # changes being worked on
_numbers = itertools.count()
_last = {"file": -QUIET_SECS}


def _clock() -> float:
    return time.monotonic()


def _brings_a_file(headers: list[tuple[bytes, bytes]]) -> bool:
    said = {k.lower(): v for k, v in headers}
    if b"transfer-encoding" in said:  # sent without its size, as some WebDAV programs do
        return True
    size = said.get(b"content-length", b"")
    return size.isdigit() and int(size) >= FILE_BYTES


def at_work() -> str:
    """ "file" while one comes in or did a moment ago, "change" when one takes longer than a few seconds, else ""."""
    now = _clock()
    with _lock:
        live = [c for c in _open.values() if c.waits is None or now - c.waits < SILENT_SECS]
        if any(c.file for c in live) or now - _last["file"] < QUIET_SECS:
            return "file"
        return "change" if any(now - c.since >= LONG_SECS for c in live) else ""


def _watched(change: _Change, receive: Callable[[], Awaitable[Any]]) -> Callable[[], Awaitable[Any]]:
    """`receive`, noting since when it waits. Not after the last piece: from then on whoever asks waits for
    the sender to hang up, and the work on what came goes on."""
    whole = False

    async def piece() -> Any:
        nonlocal whole
        if whole:
            return await receive()
        change.waits = _clock()
        try:
            said = await receive()
        finally:
            change.waits = None
        whole = not said.get("more_body", False)
        return said

    return piece


def _heard(change: _Change, send: Callable[[Any], Awaitable[None]]) -> Callable[[Any], Awaitable[None]]:
    async def answer(said: Any) -> None:
        if said.get("type") == "http.response.start":
            change.refused = said.get("status") in REFUSED
        await send(said)

    return answer


class Incoming:
    """Counts the changes on their way through; it never touches one."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] not in CHANGES:
            await self.app(scope, receive, send)
            return
        me, change = next(_numbers), _Change(_clock(), _brings_a_file(scope.get("headers") or []))
        with _lock:
            _open[me] = change
        try:
            await self.app(scope, _watched(change, receive), _heard(change, send))
        finally:
            with _lock:
                _open.pop(me, None)
                if change.file and not change.refused:
                    _last["file"] = _clock()
