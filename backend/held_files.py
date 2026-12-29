"""Files that root reads and writes in a folder another user owns, reached through folders held open.

Kiboto's data folder belongs to its web process. Whatever root does there by path, that user can turn
elsewhere: a folder on the way, looked at a moment before, may be a link by now. So the way is walked
from the data folder one folder at a time, never through a link, and the file is made, handed over,
renamed or read in the very folder that was opened. The data folder itself is root's setting and may be
reached through a link.

It imports nothing from Kiboto: fsutil stands on it."""

from __future__ import annotations

import contextlib
import os
import secrets
import stat
from collections.abc import Callable

_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_FOLDER = _DIR | os.O_NOFOLLOW
Hand = Callable[[int, str], None]  # (what is open, its way from the top): gives it to its owner


def rest_of(path: str, top: str) -> str | None:
    """The way from `top` to `path` by their names alone (no link on it is looked up); None when
    `path` is not inside `top`."""
    here = os.path.abspath(path)
    for folder in (os.path.abspath(top), os.path.realpath(top)):
        if here.startswith(folder.rstrip(os.sep) + os.sep):
            return here[len(folder.rstrip(os.sep)) + 1 :]
    return None


def open_folder(top: str, rel: str, hand: Hand | None = None, mode_in: Callable[[int], int] | None = None) -> int:
    """The folder `rel` in `top`, open. OSError for a link on the way. With `hand` a missing one is made
    (with the mode `mode_in` names for the folder it is made in) and handed over. The caller closes it."""
    fd, way = os.open(top, _DIR), ""
    try:
        for part in [p for p in rel.split(os.sep) if p and p != os.curdir]:
            if part == os.pardir:
                raise PermissionError("no way up from the data folder")
            way = os.path.join(way, part)
            made = False
            if hand is not None:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, mode_in(fd) if mode_in else 0o755, dir_fd=fd)
                    made = True
            nxt = os.open(part, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = nxt
            if made and hand is not None:
                hand(fd, way)
    except OSError:
        os.close(fd)
        raise
    return fd


def write(folder: int, name: str, raw: bytes, mode: int, hand: Callable[[int], None]) -> os.stat_result:
    """`raw` as the file `name` in the folder held open, whole or not at all: a new file under a name
    nobody can guess, handed over and synced before it takes the name. Returns the new file's stat."""
    tmp = f".tmp-{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd, done = os.open(tmp, flags, 0o600, dir_fd=folder), False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            if mode != 0o600:
                os.fchmod(f.fileno(), mode)
            hand(f.fileno())
            os.fsync(f.fileno())
            st = os.fstat(f.fileno())
        os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        done = True
    finally:
        if not done:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=folder)
    with contextlib.suppress(OSError):
        os.fsync(folder)  # the rename itself survives a power cut
    return st


def read(folder: int, name: str, limit: int) -> bytes:
    """The bytes of the plain file `name` in the folder held open: never through a link, never waiting on
    a pipe. FileNotFoundError when there is none, ValueError when it is no plain file or over `limit`."""
    return read_open(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=folder), limit)


def read_open(fd: int, limit: int) -> bytes:
    """As read(), for a file open already; closes it."""
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("not a plain file")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("too large")
    return raw
