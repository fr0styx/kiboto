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
import math
import os
import time
from collections.abc import Callable, Iterator
from typing import Any

from backend.fsutil import atomic_write_json

logger = logging.getLogger(__name__)

FREE_ATTEMPTS = 5
MAX_LOCK_SECS = 15 * 60
FORGET_AFTER_SECS = 3600
# one account's failures through every door (the web sign-in, WebDAV, SFTP, SMB), counted together: an
# account's guesses are one budget, however many ways in there are (api/auth.py's account lockout)
ACCOUNT_FREE_ATTEMPTS = 20
ACCOUNT_MAX_LOCK_SECS = 5 * 60


def _path() -> str:
    from backend import config

    return os.path.join(getattr(config, "DATA_DIR", "/app/data"), "auth_lockout.json")


@contextlib.contextmanager
def _held() -> Iterator[str]:
    """The store's file lock, held: every process that counts or reads takes it. Yields the store's path."""
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield path
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _with_store(fn: Callable[[dict[str, Any]], tuple[Any, bool]]) -> Any:
    with _held() as path:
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


def _waits(entry: dict[str, Any], from_home: bool, now: float) -> int:
    """Seconds a sign-in waits on this entry. From a home address it waits only when a failure came
    from home too: an account locked by guesses from the internet alone keeps the household signing
    in at home (OS10-SEC-10). An entry from before that, or a failure whose address is not known (an
    SFTP sign-in), counts as from home."""
    if from_home and not entry.get("home", True):
        return 0
    return max(0, math.ceil(float(entry.get("locked_until", 0) or 0) - now))  # up: 0.4 s left is still locked


def remaining(key: str, from_home: bool = False) -> int:
    """Seconds left on the lock for `key` (0 = not locked) for a sign-in from home or not."""

    def read(data):
        return _waits(data.get(key) or {}, from_home, time.time()), False

    try:
        return _with_store(read)
    except OSError:
        return 0


def register_failure(
    key: str, free: int = FREE_ATTEMPTS, cap: int = MAX_LOCK_SECS, from_home: bool | None = None
) -> int:
    """One more failure for `key`; its count now (0 when it could not be counted). `from_home`: whether
    it came from a home address (None: not known, counted as home; see _waits)."""

    def bump(data):
        now = time.time()
        entry = data.setdefault(key, {"count": 0, "locked_until": 0.0, "last_seen": now, "home": False})
        entry["home"] = bool(entry.get("home", True)) or from_home is not False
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


# names locked in a process with no hook (the auth proxy rclone runs for each SFTP sign-in), for the
# Kiboto process to take (take_locked); kept small: a name is written once, when it is newly locked
QUEUE_MAX_BYTES = 64 * 1024
_NAME_MAX = 256


def on_lock(hook: Callable[[str], object]) -> None:
    """Registers hook(name), called when a name is newly locked at WebDAV and SFTP: for the servers
    that keep sign-ins of their own (file_sign_ins), which this module must not import. Only the
    Kiboto process registers one; the auth proxy rclone runs for each sign-in has none, so a lock
    counted there is left in a small file next to the store for Kiboto to take (take_locked)."""
    if hook not in _LOCK_HOOKS:
        _LOCK_HOOKS.append(hook)


def _queue_path() -> str:
    return os.path.join(os.path.dirname(_path()), "auth_lockout_locked.jsonl")


def _queue(name: str) -> None:
    """Leaves `name` for the Kiboto process: one line, written under the store's lock, so take_locked
    never misses a line written while it reads."""
    try:
        with _held():
            fd = os.open(_queue_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                if os.fstat(fd).st_size < QUEUE_MAX_BYTES:  # never taken (Kiboto stopped): it stops growing
                    os.write(fd, (json.dumps(name[:_NAME_MAX]) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
    except OSError:
        from backend.logging_config import one_line  # the name comes from a sign-in form

        logger.warning("[Lockout] the lock of %s was not passed on to Kiboto", one_line(name), exc_info=True)


def take_locked() -> list[str]:
    """The names other processes locked since the last call, each once, in the order they came. The
    file is gone once read; while nothing was locked this is a single look for a file in the data folder."""
    path = _queue_path()
    if not os.path.exists(path):
        return []
    names: list[str] = []
    try:
        with _held():
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    lines = fh.read(QUEUE_MAX_BYTES * 2).splitlines()
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(path)
    except OSError:
        logger.warning("[Lockout] the names other processes locked could not be read", exc_info=True)
        return []
    for line in lines:
        try:
            name = json.loads(line)
        except ValueError:
            continue
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def _locked(name: str) -> None:
    from backend.settings import test_mode

    if test_mode():  # as users_db's sign-in hooks: the servers of the machine running the tests are left alone
        return
    if not _LOCK_HOOKS:  # not the Kiboto process: it takes the name from the file (file_sign_ins.watch_locks)
        _queue(name)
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


def account_remaining(name: str, from_home: bool = False) -> int:
    """Seconds an account waits, after failures through any door (0 = it does not)."""
    return remaining(account_key(name), from_home=from_home)


def account_failure(name: str, from_home: bool | None = None) -> int:
    """A failed sign-in to an existing account through any door, counted in its one budget."""
    return register_failure(account_key(name), ACCOUNT_FREE_ATTEMPTS, ACCOUNT_MAX_LOCK_SECS, from_home=from_home)


def name_key(name: str) -> str:
    """The key of a name that is no account (an SFTP-only person, or nobody at all) at WebDAV/SFTP."""
    return f"webdav:{name.strip().lower()}"


def door_wait(name: str, from_home: bool = False) -> int:
    """Seconds a sign-in as `name` through WebDAV or SFTP waits: its account's lock, which every door
    counts into, or for a name with no account its own. Only one of the two is ever counted for a
    name (door_failure), so both are read, without looking the account up."""
    keys = (account_key(name), name_key(name))

    def read(data):
        now = time.time()
        return max(_waits(data.get(k) or {}, from_home, now) for k in keys), False

    try:
        return max(0, int(_with_store(read) or 0))
    except OSError:
        return 0


def door_failure(name: str, is_account: bool, from_home: bool | None = None) -> int:
    """A wrong password for `name` at WebDAV, SFTP or SMB: an account's goes into its one budget, a
    name with no account counts on its own."""
    if is_account:
        return account_failure(name, from_home)
    return register_failure(name_key(name), from_home=from_home)


def clear(key: str) -> None:
    def drop(data):
        return None, data.pop(key, None) is not None

    with contextlib.suppress(OSError):
        _with_store(drop)
