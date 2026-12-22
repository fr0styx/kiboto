"""Friends' Kiboto F6 (ADR 0028): who on this box changed something in a friend's shared folder.

A friend's folder is mounted with rclone (ADR 0021), so the requests that reach the friend's box come
from rclone, not from a person. The File Explorer checks every write it makes (path_access, write=True);
for a path inside a friend's folder that check notes the person here, and the relay
(fed_folders_relay) names them to the friend's box with each change of that path or below it ("Jo",
recorded there as "Jo at Sam's Kiboto"; recorded, never trusted for access). From a path's words only:
no disk, no mount is touched."""

from __future__ import annotations

import os
import threading
import time

KEEP_SECS = 600.0  # a save through the mount reaches the friend's box when the file is closed
MAX_NOTES = 2000

_lock = threading.Lock()
_notes: dict[tuple[str, str], tuple[str, float]] = {}  # (remote, path inside) -> (person, when)


def _inside(path: str) -> tuple[str, str] | None:
    """(remote, path inside) of a path in a friend's shared folder; None for any other path."""
    from backend.services import remote_guard, remote_meta

    where = remote_guard.split(path)
    if where is None or where[0]:
        return None
    if remote_meta.friend_of(remote_meta.record(where[1])) is None:
        return None
    return where[1], where[2].strip("/")


def note(path: str, person: str, now: float | None = None) -> bool:
    """A person of this box is about to change `path` (path_access's write check). True when noted."""
    if not person or not str(path or "").startswith("/"):
        return False
    found = _inside(os.path.normpath(str(path)))
    if found is None:
        return False
    now = time.time() if now is None else now
    with _lock:
        if len(_notes) >= MAX_NOTES:
            for key, (_p, at) in list(_notes.items()):
                if now - at >= KEEP_SECS:
                    _notes.pop(key, None)
            if len(_notes) >= MAX_NOTES:
                _notes.pop(next(iter(_notes)))
        _notes[found] = (str(person), now)
    return True


def person(remote: str, rel: str, now: float | None = None) -> str:
    """Who of this box last changed `rel` in that friend's folder (or a folder above it) within KEEP_SECS."""
    now = time.time() if now is None else now
    parts = [p for p in str(rel or "").split("/") if p]
    with _lock:
        for n in range(len(parts), -1, -1):
            hit = _notes.get((remote, "/".join(parts[:n])))
            if hit and now - hit[1] < KEEP_SECS:
                return hit[0]
    return ""


def forget(remote: str = "") -> None:
    with _lock:
        for key in [k for k in _notes if not remote or k[0] == remote]:
            _notes.pop(key, None)
