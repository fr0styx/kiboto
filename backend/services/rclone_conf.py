"""rclone.conf read and written safely: every cloud remote's settings and secrets are in it.

A read that failed (a permission, a damaged line) used to give an empty settings object, and the
next save wrote just the one remote back: every other remote was gone. Now a file that can't be read
is never written. It is written whole or not at all (temp file, fsync, rename), readable only by
its owner from the first byte (0600), and one change at a time across threads and processes (a
lock beside it), so two saves never drop each other's remote.

Sealed too (FM-25b): beside each settings file Kiboto keeps the same text sealed with the data key
(<file>.sealed), and a settings backup carries that one instead of the plain file. rclone itself
still reads the plain file, which stays as the fallback until running rclone from the sealed copy is
proven; both are read: a plain file that is missing is made again from the sealed one."""

from __future__ import annotations

import configparser
import contextlib
import fcntl
import io
import os
import threading
from collections.abc import Iterator

from backend import secret_box
from backend.config import logger
from backend.fsutil import atomic_write_text

SEALED = ".sealed"  # <rclone.conf>.sealed: the same settings sealed with the data key

_THREADS = threading.Lock()


class ConfError(RuntimeError):
    """rclone.conf could not be read, so it was left as it is."""


@contextlib.contextmanager
def locked(path: str) -> Iterator[None]:
    """One change to rclone.conf at a time (not re-entrant: never nest it)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with _THREADS:
        fd = os.open(f"{path}.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing releases the lock


def read(path: str) -> configparser.RawConfigParser:
    """The settings in rclone.conf (empty when there is no file yet). ConfError when it is there but
    can't be read: then it must not be written either."""
    cfg = configparser.RawConfigParser()
    try:
        with open(path, encoding="utf-8") as f:
            cfg.read_file(f)
    except FileNotFoundError:
        try:
            cfg.read_string(_plain_again(path))
        except configparser.Error as e:
            raise ConfError(f"rclone's sealed settings could not be read ({e}), so they were not changed.") from None
        return cfg
    except (OSError, UnicodeDecodeError, configparser.Error) as e:
        raise ConfError(
            f"rclone's settings file could not be read ({e}), so it was not changed: the cloud remotes in it would have been lost."
        ) from None
    return cfg


def write(path: str, cfg: configparser.RawConfigParser) -> None:
    """rclone.conf written whole, 0600 from the start, and its sealed copy beside it."""
    buf = io.StringIO()
    cfg.write(buf)
    atomic_write_text(path, buf.getvalue(), 0o600)
    _seal_beside(path, buf.getvalue())


def _seal_beside(path: str, text: str) -> bool:
    try:
        atomic_write_text(path + SEALED, secret_box.seal(text) if text else "", 0o600)
        return True
    except (OSError, secret_box.SecretBoxError):
        logger.warning("[Cloud] the sealed copy of %s was not written", os.path.basename(path), exc_info=True)
        return False


def opened(path: str) -> str | None:
    """The text of a settings file's sealed copy (None when there is none). Raises ConfError when it
    is there but can't be opened (another install's key, or damaged)."""
    try:
        with open(path + SEALED, encoding="utf-8") as f:
            raw = f.read().strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfError(f"rclone's sealed settings could not be read ({e}).") from None
    try:
        return secret_box.unseal(raw) if raw else ""
    except secret_box.SecretBoxError as e:
        raise ConfError(f"rclone's sealed settings could not be opened ({e}).") from None


def _plain_again(path: str) -> str:
    """No plain file, a sealed one: the plain one is made from it (rclone reads only that)."""
    text = opened(path)
    if not text:
        return ""
    try:
        atomic_write_text(path, text, 0o600)
    except OSError:
        logger.warning("[Cloud] %s could not be made again from its sealed copy", os.path.basename(path), exc_info=True)
    return text


def _files(root: str, pattern: str = "*.conf") -> list[str]:
    """The settings files in rclone's folder and in the people's folder below it."""
    import glob

    return sorted(glob.glob(os.path.join(root, pattern)) + glob.glob(os.path.join(root, "*", pattern)))


def _text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def _newer(a: str, b: str) -> bool:
    try:
        return os.stat(a).st_mtime_ns > os.stat(b).st_mtime_ns
    except OSError:
        return not os.path.exists(b)


def settle(root: str) -> dict[str, int]:
    """At start and after a settings restore: a sealed copy newer than its plain file (brought back
    by a restore) becomes the plain file; a plain file newer than its sealed copy (rclone renewed a
    sign-in in it, or it was saved before sealing) is sealed again. {"opened": n, "sealed": n}."""
    done = {"opened": 0, "sealed": 0}
    for sealed in _files(root, "*.conf" + SEALED):
        path = sealed[: -len(SEALED)]
        try:
            text = opened(path)
        except ConfError:
            logger.warning("[Cloud] the sealed copy of %s can't be opened here", os.path.basename(path))
            continue
        if text and text != _text(path) and _newer(sealed, path):
            atomic_write_text(path, text, 0o600)
            done["opened"] += 1
    for path in _files(root):
        text = _text(path)
        if text is None or not _newer(path, path + SEALED):
            continue
        try:
            same = opened(path) == text
        except ConfError:
            same = False
        if not same and _seal_beside(path, text):
            done["sealed"] += 1
    return done


def reseal(root: str) -> int:
    """After the data key changed: every sealed copy sealed again with the new key (the plain file
    is the source when the old copy can't be opened). How many."""
    count = 0
    for path in _files(root):
        text = _text(path)
        if text is not None and os.path.exists(path + SEALED) and _seal_beside(path, text):
            count += 1
    return count


def plain_with_sealed(path: str) -> bool:
    """A plain settings file that has an up-to-date sealed copy: a backup takes the sealed one."""
    text = _text(path) if path.endswith(".conf") else None
    try:
        return text is not None and opened(path) == text
    except ConfError:
        return False
