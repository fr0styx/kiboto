"""Who has a machine's screen open now (the VMDetail board's "used by Ana and Sam").

The screen (VNC), the text console and the remote desktop each hold an entry here while their
websocket is open, and the machine's page reads the names with the list (vm_view.light). Only
signed-in accounts are named, by the name the household gave them: a console share link (ADR 0016)
opens no entry. Kept in memory only: a restart of Kiboto closes every such websocket anyway.
"""

from __future__ import annotations

import itertools
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from backend.config import logger

LISTED = 6  # names at most (a household's accounts; the line under the name stays one line)

_LOCK = threading.Lock()
_OPEN: dict[str, dict[int, str]] = {}  # machine id -> {entry: the account's shown name}
_NEXT = itertools.count(1)


def shown_name(user_id: Any, username: Any = "") -> str:
    """The account's display name, else its sign-in name; "" when there is no account."""
    name = str(username or "")
    if not user_id:
        return name
    try:
        from backend.users_db import get_user_by_id

        user = get_user_by_id(str(user_id)) or {}
    except (OSError, ValueError, LookupError, sqlite3.Error) as e:  # a nicety: a screen opens without it
        logger.debug("[VMs] the account of a screen was not read: %s", e)
        return name
    return str(user.get("display_name") or user.get("username") or name)


@contextmanager
def watching(vm_id: str, name: str) -> Iterator[None]:
    """Counts `name` among the machine's viewers while the block runs ("" counts no one)."""
    key = next(_NEXT)
    if name:
        with _LOCK:
            _OPEN.setdefault(vm_id, {})[key] = name
    try:
        yield
    finally:
        with _LOCK:
            held = _OPEN.get(vm_id)
            if held is not None:
                held.pop(key, None)
                if not held:
                    _OPEN.pop(vm_id, None)


def names(vm_id: str) -> list[str]:
    """The accounts that have the machine's screen open now, each once, in name order."""
    with _LOCK:
        shown = set((_OPEN.get(vm_id) or {}).values())
    return sorted(shown, key=str.casefold)[:LISTED]
