"""
File-backed login lockout shared across processes.

The rclone WebDAV/SFTP auth proxy runs as a fresh process for every login, so
an in-memory counter would never trip. Counters live in DATA_DIR and are
updated under an exclusive file lock.
"""

import contextlib
import fcntl
import json
import logging
import os
import time
from collections.abc import Callable
from typing import Any

from backend.fsutil import atomic_write_json

logger = logging.getLogger(__name__)

FREE_ATTEMPTS = 5
MAX_LOCK_SECS = 15 * 60
FORGET_AFTER_SECS = 3600
# one account's failures through every door (the web sign-in, WebDAV, SFTP), counted together: an
# account's guesses are one budget, however many ways in there are (api/auth.py's account lockout)
ACCOUNT_FREE_ATTEMPTS = 20
ACCOUNT_MAX_LOCK_SECS = 5 * 60


def _path() -> str:
    from backend import config

    return os.path.join(getattr(config, "DATA_DIR", "/app/data"), "auth_lockout.json")


def _with_store(fn: Callable[[dict[str, Any]], tuple[Any, bool]]) -> Any:
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
            result, changed = fn(data)
            if changed:
                now = time.time()
                data = {k: v for k, v in data.items() if now - v.get("last_seen", 0) < FORGET_AFTER_SECS}
                atomic_write_json(path, data)  # owner-only (0600)
            return result
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def remaining(key: str) -> int:
    """Seconds left on the lock for `key` (0 = not locked)."""

    def read(data):
        entry = data.get(key) or {}
        return max(0, int(entry.get("locked_until", 0) - time.time())), False

    try:
        return _with_store(read)
    except OSError:
        return 0


def register_failure(key: str, free: int = FREE_ATTEMPTS, cap: int = MAX_LOCK_SECS) -> int:
    """One more failure for `key`; its count now (0 when it could not be counted)."""

    def bump(data):
        now = time.time()
        entry = data.setdefault(key, {"count": 0, "locked_until": 0.0, "last_seen": now})
        entry["count"] = int(entry.get("count", 0)) + 1
        entry["last_seen"] = now
        over = entry["count"] - free
        newly = False
        if over >= 0:
            newly = float(entry.get("locked_until") or 0) <= now
            entry["locked_until"] = now + min(cap, 2**over * 5)
        return (entry["count"], newly), True

    try:
        count, newly = _with_store(bump) or (0, False)
    except OSError:
        return 0
    if newly and key.startswith(DOOR_PREFIXES):
        _locked(key.partition(":")[2])
    return int(count)


# the keys door_wait reads: a lock on one of them refuses that name at WebDAV and SFTP
DOOR_PREFIXES = ("account:", "webdav:")
_LOCK_HOOKS: list[Callable[[str], object]] = []


def on_lock(hook: Callable[[str], object]) -> None:
    """Registers hook(name), called when a name is newly locked at WebDAV and SFTP: for the servers
    that keep sign-ins of their own (file_sign_ins), which this module must not import. Only the
    Kiboto process registers one; the auth proxy rclone runs for each sign-in has none."""
    if hook not in _LOCK_HOOKS:
        _LOCK_HOOKS.append(hook)


def _locked(name: str) -> None:
    from backend.settings import test_mode

    if test_mode():  # as users_db's sign-in hooks: the servers of the machine running the tests are left alone
        return
    for hook in list(_LOCK_HOOKS):
        try:
            hook(name)
        except (OSError, RuntimeError, ValueError, KeyError):  # a lockout is counted whatever a hook does
            from backend.logging_config import one_line  # the name comes from a sign-in form

            logger.warning("[Lockout] a server did not forget the sign-in of %s", one_line(name), exc_info=True)


def account_key(name: str) -> str:
    """The key of an account's own lockout, the same one the web sign-in counts."""
    return f"account:{name.strip().lower()}"


def account_remaining(name: str) -> int:
    """Seconds an account waits, after failures through any door (0 = it does not)."""
    return remaining(account_key(name))


def account_failure(name: str) -> int:
    """A failed sign-in to an existing account through any door, counted in its one budget."""
    return register_failure(account_key(name), ACCOUNT_FREE_ATTEMPTS, ACCOUNT_MAX_LOCK_SECS)


def name_key(name: str) -> str:
    """The key of a name that is no account (an SFTP-only person, or nobody at all) at WebDAV/SFTP."""
    return f"webdav:{name.strip().lower()}"


def door_wait(name: str) -> int:
    """Seconds a sign-in as `name` through WebDAV or SFTP waits: its account's lock, which every door
    counts into, or for a name with no account its own. Only one of the two is ever counted for a
    name (door_failure), so both are read, without looking the account up."""
    keys = (account_key(name), name_key(name))

    def read(data):
        now = time.time()
        return max(int((data.get(k) or {}).get("locked_until", 0) - now) for k in keys), False

    try:
        return max(0, int(_with_store(read) or 0))
    except OSError:
        return 0


def door_failure(name: str, is_account: bool) -> int:
    """A wrong password for `name` at WebDAV or SFTP: an account's goes into its one budget, a name
    with no account counts on its own."""
    return account_failure(name) if is_account else register_failure(name_key(name))


def clear(key: str) -> None:
    def drop(data):
        return None, data.pop(key, None) is not None

    with contextlib.suppress(OSError):
        _with_store(drop)
