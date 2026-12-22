"""What a restore wrote never keeps a set-user-ID or set-group-ID bit, nor a file's sticky bit.

A restore that keeps owners runs as root: a crafted backup holding a root-owned program marked
set-user-ID would otherwise leave a way to root in a shared folder (and a set-group-ID one a way
into a group). So after each off-site restore, whatever the backup said, those bits are cleared on
everything it wrote; the rest of each mode and every owner stay as restored.

Each folder is opened without following a link and looked into through that handle, and each entry
is changed through a handle of its own, never by a name that could be swapped meanwhile. A link is
never followed or changed. Imports nothing from Kiboto: the host door uses it too."""

from __future__ import annotations

import errno
import os
import stat

SPECIAL = stat.S_ISUID | stat.S_ISGID
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
_DIR = os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW
# A file (or a pipe or device) is held without being opened for reading where Linux allows it
# (O_PATH: no device is opened, no right to read is needed) and changed through /proc/self/fd;
# elsewhere (the tests on other systems) it is opened, never waiting on a pipe.
_O_PATH = getattr(os, "O_PATH", 0)
_BY_PATH = bool(_O_PATH) and os.path.isdir("/proc/self/fd")
_ENTRY = (_O_PATH if _BY_PATH else os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0)) | _NOFOLLOW
_PATTERN = set("*?[\\")  # restic reads --include as a pattern: below such a part, every entry is looked at
_NOT_A_FOLDER = (errno.ENOTDIR, errno.ELOOP)  # a file, or a link (never followed)
_NOTHING_TO_RUN = (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP)  # a link or a socket


def plain_mode(mode: int) -> int | None:
    """`mode`'s permission bits without set-user-ID and set-group-ID (and, on anything but a folder,
    without the sticky bit); None when it has none of them, and for a link."""
    drop = SPECIAL if stat.S_ISDIR(mode) else SPECIAL | stat.S_ISVTX
    if stat.S_ISLNK(mode) or not mode & drop:
        return None
    return stat.S_IMODE(mode) & ~drop


def _clear(fd: int, by_path: bool) -> int:
    """1 when what `fd` holds had the bits (now cleared), else 0."""
    new = plain_mode(os.fstat(fd).st_mode)
    if new is None:
        return 0
    if by_path:
        os.chmod(f"/proc/self/fd/{fd}", new)  # the very file held, whatever its name is now
    else:
        os.fchmod(fd, new)
    return 1


def _entry(dir_fd: int, name: str) -> int:
    """Clears the bits of one entry that is not a folder (or a folder that may not be read)."""
    try:
        fd = os.open(name, _ENTRY, dir_fd=dir_fd)
    except FileNotFoundError:
        return 0
    except OSError as e:
        if e.errno in _NOTHING_TO_RUN:
            return 0
        raise
    try:
        return _clear(fd, _BY_PATH)
    finally:
        os.close(fd)


def _open_folder(dir_fd: int, name: str) -> int | None:
    """`name` in the folder held by `dir_fd` opened as a folder, never through a link; None when it is
    not one (or is gone)."""
    try:
        return os.open(name, _DIR, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in _NOT_A_FOLDER:
            return None
        raise


def _listing(fd: int) -> list[tuple[str, bool, int]]:
    """(name, is a folder, mode) of each entry of the folder held by `fd`, links not followed."""
    out = []
    with os.scandir(fd) as entries:
        for entry in entries:
            try:
                out.append((entry.name, entry.is_dir(follow_symlinks=False), entry.stat(follow_symlinks=False).st_mode))
            except FileNotFoundError:
                continue  # gone since the folder was read
    return out


def _below(top: int) -> int:
    """Clears the bits on every entry below the folder held by `top` (not on `top` itself), depth
    first, each folder held open while its entries are looked at."""
    cleared = 0
    stack = [(os.dup(top), iter(_listing(top)))]
    try:
        while stack:
            fd, entries = stack[-1]
            item = next(entries, None)
            if item is None:
                os.close(fd)
                stack.pop()
                continue
            name, folder, mode = item
            if not folder:
                cleared += _entry(fd, name) if plain_mode(mode) is not None else 0
                continue
            try:
                sub = _open_folder(fd, name)
            except PermissionError:  # a folder this user may not read (never so for root): itself only
                cleared += _entry(fd, name)
                continue
            if sub is None:
                continue
            stack.append((sub, iter(())))  # closed by the finally below should what follows fail
            cleared += _clear(sub, False)
            stack[-1] = (sub, iter(_listing(sub)))
    finally:
        for fd, _entries in stack:
            os.close(fd)
    return cleared


def _literal(inside: str) -> tuple[list[str], bool]:
    """The parts of restic's --include up to the first pattern (or `..`), and whether that is all of
    it (the path names one entry)."""
    parts = [p for p in inside.split("/") if p and p != "."]
    out: list[str] = []
    for p in parts:
        if p == ".." or set(p) & _PATTERN:
            return out, False
        out.append(p)
    return out, True


def clear_restored(top: int, inside: str | None = None) -> int:
    """Clears the bits on what a restore into the folder held by `top` wrote, and says on how many
    entries there were some. With `inside` (the path in the backup, which restic puts below the
    folder): each folder on the way to it and everything from it down, never `top` itself or what
    else it held. With None (the backup's folder put straight into `top`): `top` and all in it."""
    parts, exact = _literal(inside or "")
    cur = os.dup(top)
    try:
        cleared = _clear(cur, False) if inside is None else 0
        for n, part in enumerate(parts):
            nxt = _open_folder(cur, part)
            if nxt is None:  # the restored path is a file (or a link), or nothing was restored
                last = exact and n == len(parts) - 1
                return cleared + (_entry(cur, part) if last else 0)
            os.close(cur)
            cur = nxt
            cleared += _clear(cur, False)
        return cleared + _below(cur)
    finally:
        os.close(cur)


def clear_restored_at(target: str, inside: str | None = None) -> int:
    """clear_restored for a restore Kiboto ran itself into `target`, opened from / without following
    a link (on the way there too); nothing when the folder is not there."""
    fd = os.open("/", _DIR)
    try:
        for part in [p for p in os.path.realpath(target).split("/") if p]:
            nxt = _open_folder(fd, part)
            if nxt is None:
                return 0
            os.close(fd)
            fd = nxt
        return clear_restored(fd, inside)
    finally:
        os.close(fd)
