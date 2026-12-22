"""A folder held open for a job that sends it away or writes into it (a sync, a backup to the cloud).

A job recorded with a folder's path must not follow that path wherever it points on the day it runs: a
person who may write in a shared folder (over the network, or from an app's container) can put a link
where the folder was, or where a folder above it was, and the job would then send Kiboto's own data or
someone's private folder to the cloud, or write the cloud's files into it. So before a run the folder is
opened from a trusted top (a shared folder's own top, a pool's top) one folder at a time without
following a link, and checked by what is held: the very folder at the path recorded, which that path
still reaches. The run is handed only that path, and the caller may look again afterwards (`still`)."""

from __future__ import annotations

import os
import stat

from backend.services import dir_fds


class NotHeld(ValueError):
    """The folder is a link, has a link above it, is not a folder, is not there, or is not where it was."""


class NotShared(NotHeld):
    """The folder is not one of the household's shared folders or inside one."""


def where(fd: int, asked: str) -> str:
    """Where the folder held by `fd` is now, as the kernel says (Linux); `asked` elsewhere (tests)."""
    proc = f"/proc/self/fd/{fd}"
    return os.readlink(proc) if os.path.islink(proc) else asked


def hold(root: str, parts: list[str], *, create: bool = False, shared: bool = True) -> tuple[int, str]:
    """`root/parts` held open (the caller closes it) with its path: `root` is a trusted top (its real
    path is taken), each of `parts` is opened from it without following a link (what is missing made,
    when `create`), then the held folder is checked: inside a shared folder (when `shared`), at the
    very place asked, which that path still reaches."""
    if any(p in ("", ".", "..") or os.sep in p for p in parts):
        raise NotHeld("A folder name can't be empty, '.', '..' or hold a slash.")
    top_path = os.path.realpath(root)
    want = os.path.join(top_path, *parts)
    try:
        top = os.open(top_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fd = dir_fds.open_dir_nofollow(top, os.sep.join(parts), create=create)
        finally:
            os.close(top)
    except OSError:
        raise NotHeld(want) from None
    if shared:
        from backend.services.shared_folders import in_a_shared_folder

        if not in_a_shared_folder(want):
            os.close(fd)
            raise NotShared(want)
    try:  # last: the path still reaches the very folder held
        held, now = os.fstat(fd), os.stat(want)
        same = (held.st_dev, held.st_ino) == (now.st_dev, now.st_ino)
    except OSError:
        same = False
    if not same or where(fd, want) != want:
        os.close(fd)
        raise NotHeld(want)
    return fd, want


def _in_share(path: str) -> tuple[str, list[str]]:
    """(the real top a folder is walked from, the names below it): the shortest beginning of `path`
    whose real path is a shared folder's top or inside one. A link above that is the system's own (a
    renamed pool's old name); below it none is followed. NotShared when no shared folder holds it."""
    from backend.services.shared_folders import tops

    if not path.startswith(os.sep):
        raise NotHeld(path)
    roots = [t for t in tops() if t]
    parts = [p for p in os.path.normpath(path).split(os.sep) if p]
    for i in range(len(parts) + 1):
        real = os.path.realpath(os.sep + os.sep.join(parts[:i]))
        if any(real == r or real.startswith(r + os.sep) for r in roots):
            return real, parts[i:]
    raise NotShared(path)


def hold_shared(path: str) -> tuple[int, str]:
    """A folder in a shared folder, recorded by its full path, held as `hold` holds it from that
    shared folder down (the caller closes it). Raises NotShared when no shared folder holds it."""
    return hold(*_in_share(path))


def checked_shared(path: str, *, missing_ok: bool = False) -> str:
    """The path of a folder (or a file) in a shared folder, checked as `hold_shared` checks a folder
    (a file: its folder, and the file itself no link), for a job that starts at once. With
    `missing_ok`, folders at its end that are not there yet are left for the job to make: the deepest
    one that is there is checked."""
    top, parts = _in_share(path)
    tail: list[str] = []
    while True:
        try:
            fd, want = hold(top, parts)
        except NotShared:
            raise
        except NotHeld:
            if parts and not tail and _a_file(top, parts):
                tail.insert(0, parts.pop())
                continue
            if not (missing_ok and parts) or os.path.lexists(os.path.join(top, *parts)):
                raise
            tail.insert(0, parts.pop())
            continue
        try:
            if tail and os.path.lexists(os.path.join(want, tail[0])) and not _a_file_in(fd, tail[0]):
                raise NotHeld(path)
        finally:
            os.close(fd)
        return os.path.join(want, *tail)


def _a_file(top: str, parts: list[str]) -> bool:
    try:
        return stat.S_ISREG(os.lstat(os.path.join(top, *parts)).st_mode)
    except OSError:
        return False


def _a_file_in(fd: int, name: str) -> bool:
    """`name` in the folder held by `fd` is a plain file (not a link, not a folder)."""
    try:
        return stat.S_ISREG(os.lstat(name, dir_fd=fd).st_mode)
    except OSError:
        return False


def still(fd: int, path: str) -> bool:
    """The folder a run held is still the one at its path (else it was swapped while it ran)."""
    try:
        a, b = os.fstat(fd), os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(b.st_mode) and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
