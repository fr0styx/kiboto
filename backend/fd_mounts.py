"""Mounts the host door makes from what it holds open (ADR 0006).

A path the door checked can be changed before another root program opens it: a folder on the way
swapped for a link sends that program somewhere else. So the door opens what it checked without
following a link, and the kernel mounts the very file or folder it holds where only root may write:
/proc/self/fd/N names what that open handle refers to, never a path anyone could change since.
Linux only; the door runs on Kiboto OS."""

from __future__ import annotations

import ctypes
import errno
import os

MS_BIND = 4096
MNT_DETACH = 2
UMOUNT_NOFOLLOW = 8


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL("libc.so.6", use_errno=True)


def held(fd: int) -> str:
    """The name the kernel gives the file or folder `fd` holds open."""
    return f"/proc/self/fd/{fd}"


def _check(result: int, what: str) -> None:
    if result != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), what)


def bind_fd(fd: int, target: str) -> None:
    """`target` (a file or folder root made, in a folder only root may change) becomes the file or
    folder `fd` holds open, until it is detached."""
    _check(_libc().mount(held(fd).encode(), target.encode(), None, MS_BIND, None), target)


def mount_on(source: str, fd: int, fstype: str, flags: int) -> None:
    """`source` (a ZFS dataset) mounted on the folder `fd` holds open."""
    _check(_libc().mount(source.encode(), held(fd).encode(), fstype.encode(), flags, None), source)


def detach(target: str) -> None:
    """Takes a mount off `target` (lazily: what still has it open keeps it); none there is fine."""
    try:
        _check(_libc().umount2(target.encode(), MNT_DETACH | UMOUNT_NOFOLLOW), target)
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOENT):
            raise
