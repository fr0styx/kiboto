"""A shared folder being encrypted by copying (folder_convert): its record, and the hold that keeps
Samba and NFS off its old folder while it is switched over. Imports nothing that serves files, so
Samba and NFS can read the hold without an import cycle.

The record (DATA_DIR/folder_conversions.json, the web process's) is {share name: {"state", ...}}:
measuring → measured (or no_room) → copying → copied → switching → done; a stop or a failure in
between is "stopped" or "failed", and goes on from where it was. It never holds a secret."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json

RECORD_FILE = ""  # tests point it elsewhere; "" = DATA_DIR/folder_conversions.json
STATES = ("measuring", "measured", "no_room", "copying", "copied", "switching", "done", "stopped", "failed")
RUNNING = ("measuring", "copying", "switching")
_held: set[str] = set()
_lock = threading.Lock()


def record_path() -> str:
    return RECORD_FILE or os.path.join(DATA_DIR, "folder_conversions.json")


def record() -> dict[str, dict[str, Any]]:
    data = read_json(record_path(), {}) or {}
    shares = data.get("shares") if isinstance(data, dict) else None
    return {str(k): v for k, v in (shares or {}).items() if isinstance(v, dict) and v.get("state") in STATES}


def get(share: str) -> dict[str, Any] | None:
    return record().get(share)


@json_locked(lambda *a, **k: record_path())
def put(share: str, **fields: Any) -> dict[str, Any]:
    """Fields of a share's record set (None takes one out); the record as it is now."""
    found = record()
    now = {**found.get(share, {}), **{k: v for k, v in fields.items() if v is not None}, "updated": time.time()}
    for k in [k for k, v in fields.items() if v is None]:
        now.pop(k, None)
    found[share] = now
    atomic_write_json(record_path(), {"version": 1, "shares": found})
    return now


@json_locked(lambda *a, **k: record_path())
def drop(share: str) -> bool:
    found = record()
    if found.pop(share, None) is None:
        return False
    atomic_write_json(record_path(), {"version": 1, "shares": found})
    return True


# --- the hold while a folder is switched over -------------------------------------------------------
def hold(path: str) -> None:
    with _lock:
        _held.add(os.path.normpath(path))


def release(path: str) -> None:
    with _lock:
        _held.discard(os.path.normpath(path))


def held_test() -> Callable[[str], bool]:
    """Whether a share's folder is held (being switched over): Samba and NFS leave it unserved."""
    with _lock:
        held = set(_held)
    if not held:
        return lambda _path: False

    def is_held(path: str) -> bool:
        norm = os.path.normpath(str(path or ""))
        return any(norm == h or norm.startswith(h + os.sep) for h in held)

    return is_held
