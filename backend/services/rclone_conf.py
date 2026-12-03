"""rclone.conf read and written safely: every cloud remote's settings and secrets are in it.

A read that failed (a permission, a damaged line) used to give an empty settings object, and the
next save wrote just the one remote back: every other remote was gone. Now a file that can't be read
is never written. It is written whole or not at all (temp file, fsync, rename), readable only by
its owner from the first byte (0600), and one change at a time across threads and processes (a
lock beside it), so two saves never drop each other's remote."""

from __future__ import annotations

import configparser
import contextlib
import fcntl
import io
import os
import threading
from collections.abc import Iterator

from backend.fsutil import atomic_write_text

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
        return cfg
    except (OSError, UnicodeDecodeError, configparser.Error) as e:
        raise ConfError(
            f"rclone's settings file could not be read ({e}), so it was not changed: the cloud remotes in it would have been lost."
        ) from None
    return cfg


def write(path: str, cfg: configparser.RawConfigParser) -> None:
    """rclone.conf written whole, 0600 from the start."""
    buf = io.StringIO()
    cfg.write(buf)
    atomic_write_text(path, buf.getvalue(), 0o600)
