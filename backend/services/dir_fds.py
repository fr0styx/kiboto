"""Folders reached through open file descriptors, never through a path that could be swapped.

Opening walks every segment with O_NOFOLLOW, so a link anywhere on the way is refused, and the
caller keeps the fd: renames, unpacking and clean-up then act on the folder that was checked.
Used by app folders' restore (app_folders_root) and app backups' restore (app_backup); it imports
nothing from Kiboto so both can use it without importing each other."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import stat


def open_dir_nofollow(root: str | int, rel: str, *, create: bool = False) -> int:
    """Opens `root/rel` component-by-component using O_DIRECTORY | O_NOFOLLOW on every segment.
    `root` may be a folder already held open (an fd): the walk starts from that very folder. Never
    give its fd_path instead, which on Linux is a link (/proc/self/fd/N) that O_NOFOLLOW refuses."""
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    cur = os.dup(root) if isinstance(root, int) else os.open(root, flags)
    try:
        for seg in rel.split(os.sep):
            if not seg or seg == ".":
                continue
            if seg == "..":
                raise PermissionError("Parent traversal is not allowed.")
            try:
                nxt = os.open(seg, flags, dir_fd=cur)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(seg, mode=0o755, dir_fd=cur)
                nxt = os.open(seg, flags, dir_fd=cur)
            os.close(cur)
            cur = nxt
        return cur
    except (OSError, PermissionError):
        os.close(cur)
        raise


def unlink_in_dirfd(dir_fd: int, name: str) -> None:
    """Removes an existing entry inside `dir_fd` without following symlinks."""
    try:
        st = os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
        try:
            for sub in os.listdir(child_fd):
                unlink_in_dirfd(child_fd, sub)
        finally:
            os.close(child_fd)
        os.rmdir(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)


def fd_path(fd: int, fallback: str) -> str:
    """A path that reaches the folder pinned by `fd` whatever is renamed meanwhile (Linux's
    /proc/self/fd); `fallback` where there is no /proc (tests on other systems)."""
    proc = f"/proc/self/fd/{fd}"
    return proc if os.path.isdir(proc) else fallback


def current_entries(dir_fd: int) -> list[str]:
    """Read a fresh listing of the pinned folder. Some filesystems cache the entries at open,
    before the backup was unpacked. A dup would share the original directory stream."""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
    try:
        return os.listdir(fd)
    finally:
        os.close(fd)


def drop_stage(dir_fd: int, name: str, fd: int) -> None:
    """Empties the staging folder through its fd and removes it, if the name is still that folder."""
    with contextlib.suppress(OSError):
        for sub in current_entries(fd):
            unlink_in_dirfd(fd, sub)
    try:
        same = os.lstat(name, dir_fd=dir_fd).st_ino == os.fstat(fd).st_ino
    except OSError:
        same = False
    os.close(fd)
    if same:
        with contextlib.suppress(OSError):
            os.rmdir(name, dir_fd=dir_fd)


_NOREPLACE = 1  # renameat2's flag
_NOT_HERE = {errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EPERM, errno.EMLINK}


def _rename_noreplace(name: str, sfd: int, dfd: int) -> None:
    """The kernel's own rename that never replaces; ENOSYS where there is none."""
    call = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if call is None:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), name)
    if call(sfd, os.fsencode(name), dfd, os.fsencode(name), _NOREPLACE) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), name)


def move_new(name: str, sfd: int, dfd: int) -> None:
    """`name` in the folder `sfd` moved into the folder `dfd` of the same file system, never over what is
    there: FileExistsError then (a folder may take the place of an empty one). Where neither the kernel
    nor the file system can do that in one step (no such rename, no hard links: exFAT, some network and
    merged mounts), an empty file made for it alone keeps the name until the file takes its place."""
    try:
        return _rename_noreplace(name, sfd, dfd)
    except OSError as e:
        if e.errno not in _NOT_HERE:
            raise
    if stat.S_ISDIR(os.stat(name, dir_fd=sfd, follow_symlinks=False).st_mode):
        return os.rename(name, name, src_dir_fd=sfd, dst_dir_fd=dfd)  # never over a file or a full folder
    try:
        os.link(name, name, src_dir_fd=sfd, dst_dir_fd=dfd, follow_symlinks=False)
        return os.unlink(name, dir_fd=sfd)
    except OSError as e:
        if e.errno not in _NOT_HERE:
            raise
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=dfd)
    try:
        if not _is(name, dfd, fd):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), name)
        try:
            os.rename(name, name, src_dir_fd=sfd, dst_dir_fd=dfd)
        except OSError:
            if _is(name, dfd, fd):
                os.unlink(name, dir_fd=dfd)
            raise
    finally:
        os.close(fd)


def _is(name: str, dir_fd: int, fd: int) -> bool:
    """`name` there is the very file `fd` holds open."""
    there, held = lstat_at(dir_fd, name), os.fstat(fd)
    return there is not None and (there.st_dev, there.st_ino) == (held.st_dev, held.st_ino)


def lstat_at(dir_fd: int, name: str) -> os.stat_result | None:
    """What `name` is inside `dir_fd`, not following a link; None when there is nothing."""
    try:
        return os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        return None


def child_path(fd: int, fallback: str) -> str:
    """A path to the folder held by `fd` for a program this process starts (fsutil.held_path)."""
    from backend.fsutil import held_path

    return held_path(fd, fallback)
