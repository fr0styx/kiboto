"""What rclone's SFTP and WebDAV servers keep of a sign-in is forgotten when a person's sign-in
changes.

Both ask Kiboto whether a sign-in is right (rclone_auth_proxy.py), then keep the answer for five
minutes, keyed on the name and renewed by every use; rclone's own documentation says a changed
password takes effect only when that runs out. Tried on Kiboto OS: a person removed and made again
under the same name was refused with the right password, because rclone still held the earlier
sign-in, so the old password would have opened it; a changed password or a person turned off
would have kept working the same way. So whichever of the two is on starts again, which forgets
all it kept; whoever is signed in over SFTP or WebDAV at that moment signs in again.

forget() is the one way in, for every change: a new password (one's own or set by an
administrator), a second step turned on, a person turned off, removed or given another role, an
SFTP account removed, and an account or SFTP name locked after wrong passwords (locked())."""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

# a burst of changes (ten lockouts in a second, twenty people turned off one after another) is one
# restart: each change moves the restart SETTLE_SECS on, but never more than MAX_WAIT_SECS after the
# first change of the burst, so a change counts within a few seconds however long a burst runs
SETTLE_SECS = 1.0
MAX_WAIT_SECS = 5.0
_lock = threading.Lock()
_waiting: threading.Timer | None = None  # the restart that waits out SETTLE_SECS
_first = 0.0  # when the first change the waiting restart is for came (time.monotonic)
_turn = 0  # which timer is the one to run: a change after it was set makes it a later one
_timer = threading.Timer  # tests run timers by hand
_clock = time.monotonic


def again() -> list[str]:
    """Starts the SFTP and WebDAV servers that are on again. Returns the ones it started again.
    Only these two servers: never the machine or any other service. A server that is off stays off,
    and one that does not start again is logged, never raised."""
    from backend.services.sftp_engine import get_sftp_engine
    from backend.services.webdav_engine import get_webdav_engine

    done = []
    for name, engine in (("sftp", get_sftp_engine), ("webdav", get_webdav_engine)):
        try:
            if engine().forget_sign_ins():
                done.append(name)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):  # logged, never raised
            logger.warning(
                "[Sign-in] %s was not started again: an old sign-in may work a few minutes", name, exc_info=True
            )
    if done:
        logger.info("[Sign-in] started %s again, so a changed sign-in counts at once", " and ".join(done))
    return done


def _run(turn: int) -> None:
    global _waiting
    with _lock:
        if turn != _turn:  # a later change moved the restart on: its own timer runs it
            return
        _waiting = None  # a change from now on asks for one more restart: this one may have begun
    again()


def forget(username: str = "") -> None:
    """A person's sign-in changed: the servers start again in the background, so the change itself
    does not wait. A change within SETTLE_SECS of the one before shares its restart, which waits
    SETTLE_SECS after the last change and at most MAX_WAIT_SECS after the first."""
    global _waiting, _first, _turn
    with _lock:
        now = _clock()
        if _waiting is None:
            _first = now
        else:
            _waiting.cancel()  # one that already fired finds a later turn and leaves it to the new one
        _turn += 1
        timer = _timer(max(0.0, min(SETTLE_SECS, _first + MAX_WAIT_SECS - now)), _run, args=(_turn,))
        timer.name = "FileSignInsForget"
        timer.daemon = True
        _waiting = timer
    timer.start()


def _can_sign_in(name: str) -> bool:
    """Whether `name` is a Kiboto account or an SFTP account: only those can have a sign-in kept."""
    from backend.services.sftp_engine import get_sftp_engine
    from backend.users_db import get_user_by_username

    wanted = name.strip().lower()
    try:
        if get_user_by_username(wanted):
            return True
        return any(str(u.get("username") or "").lower() == wanted for u in get_sftp_engine().list_users())
    except (OSError, ValueError, sqlite3.Error):  # can't tell: forgetting is the safe side
        logger.debug("[Sign-in] could not look up %s", wanted, exc_info=True)
        return True


def locked(name: str) -> None:
    """login_lockout's hook: `name` was just locked after wrong passwords. A name nobody signs in
    with is left alone, so made-up names cannot keep restarting the servers."""
    if _can_sign_in(name):
        forget(name)
