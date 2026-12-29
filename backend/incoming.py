"""Whether another device is sending files to Kiboto now: uploads, WebDAV, a friend's backup.

Every request that changes something passes `Incoming`, on each port Kiboto answers itself (the web port,
WebDAV's own, the friends' one). It keeps two numbers in memory and nothing about who or what. Big uploads
come in pieces of a few seconds each, so a piece counts for a minute after it ended.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

CHANGES = frozenset({"POST", "PUT", "PATCH", "DELETE", "COPY", "MOVE"})
FILE_BYTES = 64 * 1024  # what the pages send of themselves stays far below
QUIET_SECS = 60.0  # between two pieces of one copy
LONG_SECS = 3.0  # a change that is worked on for longer: a machine restored, a pool made

_lock = threading.Lock()
_open: dict[int, float] = {}  # changes being worked on, and since when
_files: set[int] = set()  # of these, the ones that bring a file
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
        if _files or now - _last["file"] < QUIET_SECS:
            return "file"
        return "change" if any(now - since >= LONG_SECS for since in _open.values()) else ""


class Incoming:
    """Counts the changes on their way through; it never touches one."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] not in CHANGES:
            await self.app(scope, receive, send)
            return
        me, file = next(_numbers), _brings_a_file(scope.get("headers") or [])
        with _lock:
            _open[me] = _clock()
            if file:
                _files.add(me)
        try:
            await self.app(scope, receive, send)
        finally:
            with _lock:
                _open.pop(me, None)
                if file:
                    _files.discard(me)
                    _last["file"] = _clock()
