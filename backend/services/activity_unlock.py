"""The household's activity behind the reader's own password (Activity → Settings → Household → Ask
for my password first; off by default). One password entry shows the household list in that one
browser session for GRACE_SECONDS; then it asks again. The same session rules as another person's
private folder (private_pass.session_of): a sign-in session only, never an API token or a sign-in
proxy without a Kiboto session. Every entry is written to the security log (backend/api/activity.py).
"""

from __future__ import annotations

import threading
import time
from typing import Any

GRACE_SECONDS = 15 * 60
ERROR = "activity_password"

_lock = threading.Lock()
_passes: dict[tuple[str, str], float] = {}  # (reader's user id, session) -> until


def _session(principal: Any) -> str:
    from backend.services.private_pass import session_of

    return session_of(principal)


def grant(principal: Any, now: float | None = None) -> float:
    """Shows the household list in this person's session until the time returned."""
    session = _session(principal)
    if not session:
        raise ValueError("Only a person signed in to Kiboto can give a password here.")
    now = time.time() if now is None else now
    until = now + GRACE_SECONDS
    with _lock:
        for key, end in list(_passes.items()):
            if end < now:
                _passes.pop(key, None)
        _passes[(str(getattr(principal, "user_id", "") or ""), session)] = until
    return until


def has(principal: Any, now: float | None = None) -> bool:
    """The household list is open in this person's session now."""
    session = _session(principal)
    if not session:
        return False
    now = time.time() if now is None else now
    with _lock:
        until = _passes.get((str(getattr(principal, "user_id", "") or ""), session), 0.0)
    return until >= now


def clear() -> None:
    """Tests: every session asks again."""
    with _lock:
        _passes.clear()
