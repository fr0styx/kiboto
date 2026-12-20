"""Folder listings the File Explorer pages through (FM-1).

A big folder was read from the disk again for every page of 1,000 rows. Now a listing is read
once per person, folder, sort and hidden-items choice, and its pages come from memory while the
folder's own change time stays the same, for a short while at most. Memory stays bounded: a few
dozen listings and a fixed number of rows in all, the oldest going first. Kiboto's own changes
(delete, rename, copy, new file or folder) drop the listings of the folders they touched at once.
"""

import os
import threading
import time
from collections import OrderedDict
from typing import Any

TTL_SECS = 20.0
MAX_LISTINGS = 24
MAX_ROWS = 250_000  # across every kept listing

_LOCK = threading.Lock()
# key -> (stored at, the folder's st_mtime_ns, the listing); key[2] is the folder's real path
_CACHE: "OrderedDict[tuple, tuple[float, int, dict[str, Any]]]" = OrderedDict()


def _rows(listing: dict[str, Any]) -> int:
    return len(listing.get("dirs") or [])


def expire() -> None:
    """Release idle listings, even when nobody returns to the folder. No filesystem reads."""
    now = time.monotonic()
    with _LOCK:
        stale = [key for key, (at, _, _) in _CACHE.items() if now - at > TTL_SECS]
        removed = [_CACHE.pop(key) for key in stale]
    # Large listings can take time to release. Keep this outside the lock.
    removed.clear()


def get(key: tuple, mtime_ns: int) -> dict[str, Any] | None:
    """The kept listing, while it is fresh and the folder has not changed since."""
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is None:
            return None
        if hit[1] != mtime_ns or time.monotonic() - hit[0] > TTL_SECS:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return hit[2]


def put(key: tuple, mtime_ns: int, listing: dict[str, Any]) -> None:
    rows = _rows(listing)
    if rows > MAX_ROWS:
        return  # one folder bigger than the whole budget is read again for each page
    with _LOCK:
        _CACHE.pop(key, None)
        _CACHE[key] = (time.monotonic(), mtime_ns, listing)
        total = sum(_rows(v[2]) for v in _CACHE.values())
        while _CACHE and (len(_CACHE) > MAX_LISTINGS or total > MAX_ROWS):
            _old, (_at, _m, gone) = _CACHE.popitem(last=False)
            total -= _rows(gone)


def _canonical(path: str) -> str:
    return os.path.realpath(os.path.normpath(path)) if path else ""


def invalidate(dirs: list[str]) -> int:
    """Forgets every kept listing of these folders; returns how many went."""
    wanted = {_canonical(d) for d in dirs if d} | {os.path.normpath(d) for d in dirs if d}
    with _LOCK:
        keys = [k for k in _CACHE if k[2] in wanted]
        for k in keys:
            _CACHE.pop(k, None)
    return len(keys)


def clear() -> None:
    with _LOCK:
        _CACHE.clear()
