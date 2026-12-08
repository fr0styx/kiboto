"""The desktop's lock screen is a lock on the server too.

Locking the desktop (the lock button, Ctrl+Alt+L, the auto-lock timer) marks that browser's session
locked (users_db.set_session_locked; kept with the session, so a restart keeps it). While it is
locked the session reaches only what the lock screen itself needs; every other request of it is
refused with 423 "session_locked" (auth_middleware), and so are its websockets and live streams
(auth.SessionLockGuard). A new tab, or anything else holding the cookie, gets nothing either.
Unlocking takes the account's password, and its second step when it has one, again
(backend/api/desktop_lock.py). Other sessions of the same person are not touched; API tokens, the
front panel's internal token and proxy sign-in have no lock.
"""

from __future__ import annotations

from typing import Any

LOCKED_ERROR = "session_locked"
# On every locked answer, so the page can tell it from other 423s (the ransomware write freeze)
LOCKED_HEADER = "X-Session-Locked"
WS_LOCKED_CODE = 4423  # a websocket of a locked session is closed with it
WS_SIGNED_OUT_CODE = 4401  # an open websocket whose session was signed out or ended
SIGNED_OUT_ERROR = "signed_out"

# What a locked session may still reach: what the lock screen shows and does
_OPEN_WHILE_LOCKED = {
    ("GET", "/api/auth/me"),  # the name, picture and role on the lock card; it says the session is locked
    ("POST", "/api/auth/lock"),
    ("POST", "/api/auth/unlock"),
    ("POST", "/api/auth/logout"),  # sign out from the lock screen; switching account signs in anew
}


def open_while_locked(method: str, path: str) -> bool:
    norm = path.replace("/api/v1/", "/api/").rstrip("/") or "/"
    return method == "OPTIONS" or (method, norm) in _OPEN_WHILE_LOCKED


def own_picture(method: str, path: str, sess: dict[str, Any]) -> bool:
    """The session's own picture, which the lock card shows (no one else's: backend/api/avatars.py)."""
    norm = path.replace("/api/v1/", "/api/").rstrip("/")
    user_id = str(sess.get("user_id") or "")
    return method == "GET" and bool(user_id) and norm == f"/api/auth/avatar/{user_id}"


def refused(method: str, path: str, sess: dict[str, Any]) -> bool:
    """A request of a locked session that is not one the lock screen needs (auth_middleware answers 423)."""
    return bool(sess.get("locked")) and not open_while_locked(method, path) and not own_picture(method, path, sess)


def event_stream(message: dict[str, Any]) -> bool:
    """Whether an ASGI response start is a live stream (text/event-stream)."""
    for name, value in message.get("headers") or []:
        if name.lower() == b"content-type":
            return value.startswith(b"text/event-stream")
    return False
