"""Free space of the places Files lists (its sidebar and its Home page), never at the price of a
sleeping drive.

A place on an awake drive is read now (statvfs asks the file system's own counters, which reads
nothing off the platters); a place whose drive is asleep, or that could not be read, gives the last
reading this process made, with when it was made. Cloud folders and other servers are never read:
asking a remote for its size can hang or cost a request to the provider.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

# path -> {"free": bytes, "total": bytes, "at": unix time}; reset for every test (tests/conftest.py)
_LAST: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def reading(path: str, asleep: bool) -> dict[str, Any] | None:
    """{free, total, at, asleep} for `path`, or None when it was never read. `asleep` is the caller's
    non-waking check: a sleeping place is not read, only remembered."""
    if not path:
        return None
    if not asleep:
        try:
            st = os.statvfs(path)
        except OSError:
            st = None
        if st is not None and st.f_blocks:
            now = {"free": int(st.f_bavail * st.f_frsize), "total": int(st.f_blocks * st.f_frsize), "at": time.time()}
            with _lock:
                _LAST[path] = now
    with _lock:
        last = _LAST.get(path)
    return {**last, "asleep": bool(asleep)} if last else None
