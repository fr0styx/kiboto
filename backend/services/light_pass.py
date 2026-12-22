"""A light machine's terminal and the administrator's password (Machines › Settings › Light machines).

"Ask my password before a light machine terminal" is on by default: a terminal into a light machine
(a root shell inside it, never on this Kiboto) asks the administrator's password, then remembers it in
that one browser session for the time they chose: REMEMBER_CHOICES (15 minutes, 1 hour, or until they
sign out, 0). The same session rules as Activity's and another person's private folder
(private_pass.session_of): a sign-in session only, never an API token or a sign-in proxy without a
Kiboto session; nothing is kept in the browser. Turned off (an administrator's choice, which asks
their password once and is written to the security log), administrators open light machine terminals
without it. The host shell is not covered here: it keeps asking every time (host_terminal).
"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

REMEMBER_CHOICES = (900, 3600, 0)  # seconds; 0: until this browser session signs out
DEFAULT_REMEMBER = 900
PER_PERSON = 20  # remembered sessions kept per administrator (the oldest go first)
PATH = os.path.join(DATA_DIR, "light_terminal.json")

_lock = threading.Lock()
_passes: dict[tuple[str, str], float] = {}  # (administrator's user id, session) -> until (inf: until sign-out)


def _session(principal: Any) -> str:
    from backend.services.private_pass import session_of

    return session_of(principal)


def _uid(principal: Any) -> str:
    return str(getattr(principal, "user_id", "") or "")


def grant(principal: Any, seconds: int, now: float | None = None) -> float:
    """Remembers the password in this person's session for `seconds` (0: until sign-out); when it ends (0 for
    sign-out). Nothing is remembered for an API token or a session-less sign-in."""
    if seconds not in REMEMBER_CHOICES:
        raise ValueError("Choose 15 minutes, 1 hour or until you sign out.")
    session = _session(principal)
    if not session:
        raise ValueError("Only a person signed in to Kiboto can be remembered here.")
    now = time.time() if now is None else now
    until = math.inf if seconds == 0 else now + seconds
    me = _uid(principal)
    with _lock:
        for key, end in list(_passes.items()):
            if end < now:
                _passes.pop(key, None)
        mine = sorted((end, key) for key, end in _passes.items() if key[0] == me and key[1] != session)
        for _end, key in mine[: max(0, len(mine) - PER_PERSON + 1)]:
            _passes.pop(key, None)
        _passes[(me, session)] = until
    return 0.0 if seconds == 0 else until


def has(principal: Any, now: float | None = None) -> bool:
    """The password is remembered in this person's session now."""
    session = _session(principal)
    if not session:
        return False
    now = time.time() if now is None else now
    with _lock:
        until = _passes.get((_uid(principal), session), 0.0)
    return until >= now


def forget(principal: Any) -> None:
    session = _session(principal)
    with _lock:
        _passes.pop((_uid(principal), session), None)


def clear() -> None:
    """Tests, and the switch turned on again: every session asks again."""
    with _lock:
        _passes.clear()


def ask_password() -> bool:
    """The switch (on unless an administrator turned it off)."""
    raw = read_json(PATH, {})
    return not (isinstance(raw, dict) and raw.get("ask_password") is False)


def set_ask_password(on: bool) -> bool:
    atomic_write_json(PATH, {"ask_password": bool(on)})
    if on:
        clear()  # turned on again: nothing remembered from before counts
    return bool(on)
