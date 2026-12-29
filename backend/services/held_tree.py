"""Folders held open for a move, and two of them walked side by side (system_disk_move).

Kiboto's root service copies, compares and deletes in folders the web user owns. A path checked once
may lead elsewhere a moment later, so the folders are opened once, from the top and never through a
link, and kept open: names are looked up, renamed and removed in the folder held, and a program gets
the held folder's own path (fsutil.held_path), whatever is put at the old one meanwhile.

A folder is told from another by its number (inode), and a file system gives the number of a folder
that is gone to the next one made. So two are compared only while the first is still held open: every
function here that needs "the very one" takes the held folder, never what a look at it said before."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
from collections.abc import Callable, Generator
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

    def child(self, name: str) -> Folder:
        """The folder `name` in this one, held open too; Swapped when it is a link or no folder."""
        try:
            fd = os.open(fsutil.single_name(name), _FOLDER, dir_fd=self.fd)
        except FileNotFoundError:
            raise
        except OSError:
            if self.is_folder(name):  # a folder, but it can't be opened: that is the answer
                raise
            raise Swapped from None
        return Folder(fd, os.path.join(self.where, name))

    def leads_to(self, name: str, held: Folder) -> bool:
        """`name` here is the very folder `held` (which is open, so its number is no other's)."""
        st = self.lstat(name)
        return st is not None and same(st, os.fstat(held.fd))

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

    def give(self, name: str, to: Folder) -> None:
        """`name` here moved into the folder `to`, never over what is there (dir_fds.move_new)."""
        dir_fds.move_new(name, self.fd, to.fd)

    def still(self) -> bool:
        """The path this folder was reached by leads to it now."""
        return held_folder.still(self.fd, self.where)

    def remove(self, name: str, held: Folder | None = None) -> None:
        """`name` here removed, with all it holds; a link goes itself, never what it points to. With
        `held`, only that very folder: Swapped, with nothing gone, when another is there."""
        if held is None and not self.is_folder(name):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=self.fd)
            return
        with contextlib.nullcontext(held) if held else self.child(name) as inner:
            if not self.leads_to(name, inner):
                raise Swapped
            for entry in inner.names():
                if inner.is_folder(entry):
                    shutil.rmtree(entry, dir_fd=inner.fd)
                else:
                    os.unlink(entry, dir_fd=inner.fd)
            os.rmdir(name, dir_fd=self.fd)  # an empty folder at most, whatever is there now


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


def another_place(folder: Folder, st: os.stat_result) -> bool:
    """What `st` tells of, in `folder`, is the top of a file system of its own: a subvolume, a dataset
    or anything mounted there."""
    return stat.S_ISDIR(st.st_mode) and st.st_dev != os.fstat(folder.fd).st_dev


def side_by_side(
    a: Folder, b: Folder, only: list[str] | None = None, extra: Callable[[str], None] | None = None
) -> Generator[Entry]:
    """Each file, folder and link in `a` (of its top entries those in `only`, when given), with what
    `b` has at the same name. Goes into a folder only where both have one. Both are held open before
    the caller hears of them, and gone into only while their names still lead to them: Swapped when one
    was replaced, never a folder skipped in silence. `extra` is told each name only `b` has, once its
    folder has been gone through. Close it when leaving it early: it holds folders open."""
    stack: list[tuple[Folder, Folder, str, list[str]]] = [(a, b, "", a.names() if only is None else sorted(only))]
    try:
        while stack:
            x, y, rel, todo = stack[-1]
            if not todo:
                if extra is not None and (rel or only is None):
                    for name in y.names():
                        if x.lstat(name) is None:
                            extra(os.path.join(rel, name))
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
            if sb is None or not (stat.S_ISDIR(sa.st_mode) and stat.S_ISDIR(sb.st_mode)):
                yield Entry(here, x, y, name, sa, sb)
                continue
            inner = x.child(name)
            try:
                other = y.child(name)
            except (OSError, ValueError):
                inner.close()
                raise
            inside: list[str] = []
            stack.append((inner, other, here, inside))
            yield Entry(here, x, y, name, os.fstat(inner.fd), os.fstat(other.fd))
            if not (x.leads_to(name, inner) and y.leads_to(name, other)):
                raise Swapped
            inside.extend(inner.names())
    finally:
        for x, y, _rel, _todo in stack[1:]:
            x.close()
            y.close()
