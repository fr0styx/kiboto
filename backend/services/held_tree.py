"""Folders held open for a move, and two of them walked side by side (system_disk_move).

Kiboto's root service copies, compares and deletes in folders the web user owns. A path checked once
may lead elsewhere a moment later, so the folders are opened once, from the top and never through a
link, and kept open: names are looked up, renamed and removed in the folder held, and a program gets
the held folder's own path (fsutil.held_path), whatever is put at the old one meanwhile."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Iterator
from typing import NamedTuple

from backend import fsutil
from backend.services import dir_fds, held_folder

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW
_FILE = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0)  # a pipe put there is not waited for
SWAPPED = "A folder was replaced while Kiboto worked in it, so nothing more was done there."


class Swapped(ValueError):
    """What is at a name is not what was there a moment ago."""

    def __init__(self, message: str = SWAPPED):
        super().__init__(message)


class Folder:
    """A folder held open, with the path it was reached by (for messages, and for systems without
    /proc). Close it, or use it as a context."""

    def __init__(self, fd: int, where: str):
        self.fd, self.where = fd, where

    def __enter__(self) -> Folder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def path(self, name: str = "") -> str:
        """This folder (or `name` in it) for a program Kiboto starts."""
        return os.path.join(fsutil.held_path(self.fd, self.where), name)

    def at(self, name: str = "") -> str:
        """The same for a call of this process that takes no folder held open (ACLs)."""
        return os.path.join(dir_fds.fd_path(self.fd, self.where), name)

    def lstat(self, name: str) -> os.stat_result | None:
        return dir_fds.lstat_at(self.fd, name)

    def is_folder(self, name: str) -> bool:
        st = self.lstat(name)
        return st is not None and stat.S_ISDIR(st.st_mode)

    def names(self) -> list[str]:
        return sorted(dir_fds.current_entries(self.fd))

    def child(self, name: str, was: os.stat_result | None = None) -> Folder:
        """The folder `name` in this one, held open too; Swapped when it is a link, no folder, or not
        the one `was` tells of."""
        try:
            fd = os.open(fsutil.single_name(name), _FOLDER, dir_fd=self.fd)
        except FileNotFoundError:
            raise
        except OSError:
            if self.is_folder(name):  # a folder, but it can't be opened: that is the answer
                raise
            raise Swapped from None
        found = Folder(fd, os.path.join(self.where, name))
        if was is not None and not same(was, os.fstat(fd)):
            found.close()
            raise Swapped
        return found

    def open_file(self, name: str) -> int:
        """A plain file here opened for reading, never through a link; Swapped for anything else."""
        try:
            fd = os.open(name, _FILE, dir_fd=self.fd)
        except OSError:
            st = self.lstat(name)
            if st is not None and stat.S_ISREG(st.st_mode):
                raise
            raise Swapped from None
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise Swapped
        return fd

    def still(self) -> bool:
        """The path this folder was reached by leads to it now."""
        return held_folder.still(self.fd, self.where)

    def remove(self, name: str, was: os.stat_result | None = None) -> None:
        """`name` here removed, with all it holds; a link goes itself, never what it points to. With
        `was`, only the very thing it tells of: Swapped, with nothing gone, when another is there."""
        st = self.lstat(name)
        if st is None:
            return
        if was is not None and not same(was, st):
            raise Swapped
        if not stat.S_ISDIR(st.st_mode):
            os.unlink(name, dir_fd=self.fd)
            return
        with self.child(name, st) as inner:
            for entry in inner.names():
                if inner.is_folder(entry):
                    shutil.rmtree(entry, dir_fd=inner.fd)
                else:
                    os.unlink(entry, dir_fd=inner.fd)
        os.rmdir(name, dir_fd=self.fd)


def same(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def opened(path: str) -> Folder:
    """The folder at `path` (a real path) opened from / one folder at a time, never through a link."""
    return Folder(dir_fds.open_dir_nofollow(os.sep, os.path.normpath(path)), os.path.normpath(path))


class Entry(NamedTuple):
    """One thing in the first of two folders walked side by side, and what the second has there."""

    rel: str  # its name from the top
    a: Folder
    b: Folder
    name: str
    sa: os.stat_result
    sb: os.stat_result | None  # None: the second has nothing of that name


def side_by_side(a: Folder, b: Folder, only: list[str] | None = None) -> Iterator[Entry]:
    """Each file, folder and link in `a` (of its top entries those in `only`, when given), with what
    `b` has at the same name. Goes into a folder only where both have one, and only into the very two
    just told of: Swapped when one was replaced in between, never a folder skipped in silence."""
    stack: list[tuple[Folder, Folder, str, list[str]]] = [(a, b, "", a.names() if only is None else sorted(only))]
    try:
        while stack:
            x, y, rel, todo = stack[-1]
            if not todo:
                stack.pop()
                if stack:  # the two at the top are the caller's
                    x.close()
                    y.close()
                continue
            name = todo.pop(0)
            sa, sb = x.lstat(name), y.lstat(name)
            if sa is None:
                raise Swapped
            here = os.path.join(rel, name)
            yield Entry(here, x, y, name, sa, sb)
            if stat.S_ISDIR(sa.st_mode) and sb is not None and stat.S_ISDIR(sb.st_mode):
                inner = x.child(name, sa)
                try:
                    other = y.child(name, sb)
                except (OSError, ValueError):
                    inner.close()
                    raise
                stack.append((inner, other, here, inner.names()))
    finally:
        for x, y, _rel, _todo in stack[1:]:
            x.close()
            y.close()
