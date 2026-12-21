"""Copying a shared folder's files into its new encrypted folder, and checking the copy (fconv-1).

Everything is reached through open folders (dir fds) and opened without following a link, in the
old folder and in the new one: a folder swapped for a link while it is copied is never followed, so
nothing outside the shared folder is ever copied into it. Links are copied as links; pipes, sockets
and devices are counted and left out. Each file keeps its rights (without set-id bits), its times
and its extended attributes where the file system has them (ACLs included); its owner is given
back after the copy, as root (owned.like_source). The old folder is only ever read.

A copy can stop at any moment and go on later: a file whose size and change time already match is
not copied again, a half-copied one is copied again, and what is no longer in the old folder goes
from the copy. The check compares every entry's kind, size, rights and times, and the contents of
a sample of the files (SHA-256)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field

from backend.services.dir_fds import unlink_in_dirfd

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
CHUNK = 1 << 20
SKIP = frozenset({".zfs", ".snapshots"})  # a pool's own snapshot folders, at the top only
MAX_DEPTH = 200
SHOWN = 20  # problems kept by name; the rest only counted
SAMPLE_EVERY = 50  # one file in this many is compared by contents, and the first ones always
SAMPLE_FIRST = 20
XATTR_PREFIXES = ("user.", "system.posix_acl_access", "system.posix_acl_default")  # gitleaks:allow (xattr names)


class Stopped(Exception):
    """Cancelled: the copy stops where it is, and goes on later from there."""


@dataclass
class Tally:
    files: int = 0
    dirs: int = 0
    links: int = 0
    other: int = 0  # pipes, sockets and devices: left out
    bytes: int = 0
    done_bytes: int = 0
    problems: list[str] = field(default_factory=list)
    problems_n: int = 0

    def problem(self, rel: str, why: str) -> None:
        self.problems_n += 1
        if len(self.problems) < SHOWN:
            self.problems.append(f"{rel or '.'}: {why}")

    def as_dict(self) -> dict[str, object]:
        return {
            "files": self.files,
            "dirs": self.dirs,
            "links": self.links,
            "other": self.other,
            "bytes": self.bytes,
            "problems": list(self.problems),
            "problems_n": self.problems_n,
        }


Stop = Callable[[], bool]
Progress = Callable[["Tally"], None]


def _join(rel: str, name: str) -> str:
    return f"{rel}/{name}" if rel else name


def _entries(fd: int, rel: str) -> list[str]:
    names = sorted(os.listdir(fd))
    return [n for n in names if not (not rel and n in SKIP)]


def _open_dir(name: str, parent: int) -> int:
    return os.open(name, DIR_FLAGS, dir_fd=parent)


# --- measuring -----------------------------------------------------------------------------------
def measure(src: str, stop: Stop = lambda: False) -> Tally:
    """How many files and folders the old folder holds, and their size."""
    tally = Tally()
    top = os.open(src, DIR_FLAGS)
    try:
        _measure_in(top, "", tally, stop, 0)
    finally:
        os.close(top)
    return tally


def _measure_in(fd: int, rel: str, tally: Tally, stop: Stop, depth: int) -> None:
    if stop():
        raise Stopped()
    for name in _entries(fd, rel):
        try:
            st = os.lstat(name, dir_fd=fd)
        except OSError as e:
            tally.problem(_join(rel, name), e.strerror or str(e))
            continue
        if stat.S_ISDIR(st.st_mode):
            tally.dirs += 1
            _measure_dir(fd, name, _join(rel, name), tally, stop, depth)
        elif stat.S_ISREG(st.st_mode):
            tally.files += 1
            tally.bytes += st.st_size
        elif stat.S_ISLNK(st.st_mode):
            tally.links += 1
        else:
            tally.other += 1


def _measure_dir(fd: int, name: str, rel: str, tally: Tally, stop: Stop, depth: int) -> None:
    if depth >= MAX_DEPTH:
        tally.problem(rel, "too deep")
        return
    try:
        sub = _open_dir(name, fd)
    except OSError as e:
        tally.problem(rel, e.strerror or str(e))
        return
    try:
        _measure_in(sub, rel, tally, stop, depth + 1)
    finally:
        os.close(sub)


# --- copying -------------------------------------------------------------------------------------
def copy_tree(src: str, dst: str, stop: Stop = lambda: False, progress: Progress | None = None) -> Tally:
    """The old folder's files copied into the new one, what is no longer there taken out of it.
    Stopped when `stop()` says so; the Tally of what is in the copy now, with what could not be
    copied."""
    tally = Tally()
    sfd = os.open(src, DIR_FLAGS)
    try:
        dfd = os.open(dst, DIR_FLAGS)
        try:
            _copy_in(sfd, dfd, "", tally, stop, progress or (lambda _t: None), 0)
        finally:
            os.close(dfd)
    finally:
        os.close(sfd)
    return tally


def _copy_in(sfd: int, dfd: int, rel: str, tally: Tally, stop: Stop, progress: Progress, depth: int) -> None:
    if stop():
        raise Stopped()
    names = _entries(sfd, rel)
    keep = set()
    for name in names:
        path = _join(rel, name)
        try:
            st = os.lstat(name, dir_fd=sfd)
        except OSError as e:
            tally.problem(path, e.strerror or str(e))
            keep.add(name)  # not taken out of the copy for a file that could not be read
            continue
        keep.add(name)
        try:
            if stat.S_ISDIR(st.st_mode):
                tally.dirs += 1
                _copy_dir(sfd, dfd, name, path, st, tally, stop, progress, depth)
            elif stat.S_ISREG(st.st_mode):
                tally.files += 1
                tally.bytes += st.st_size
                _copy_file(sfd, dfd, name, st, tally, stop)
                progress(tally)
            elif stat.S_ISLNK(st.st_mode):
                tally.links += 1
                _copy_link(sfd, dfd, name)
            else:
                tally.other += 1
                keep.discard(name)
        except Stopped:
            raise
        except OSError as e:
            tally.problem(path, e.strerror or str(e))
    for gone in sorted(set(os.listdir(dfd)) - keep):
        unlink_in_dirfd(dfd, gone)


def _copy_dir(
    sfd: int,
    dfd: int,
    name: str,
    rel: str,
    st: os.stat_result,
    tally: Tally,
    stop: Stop,
    progress: Progress,
    depth: int,
) -> None:
    if depth >= MAX_DEPTH:
        tally.problem(rel, "too deep")
        return
    there = _dst_entry(dfd, name)
    if there is not None and not stat.S_ISDIR(there.st_mode):
        unlink_in_dirfd(dfd, name)
        there = None
    if there is None:
        os.mkdir(name, 0o700, dir_fd=dfd)
    sub_s = _open_dir(name, sfd)
    try:
        sub_d = _open_dir(name, dfd)
        try:
            os.fchmod(sub_d, 0o700)  # the copy's own folder, written now; its rights come at the end
            _copy_in(sub_s, sub_d, rel, tally, stop, progress, depth + 1)
            _attrs(sub_s, sub_d)
            os.fchmod(sub_d, stat.S_IMODE(st.st_mode) & ~stat.S_ISUID)
            os.utime(sub_d, ns=(st.st_atime_ns, st.st_mtime_ns))
        finally:
            os.close(sub_d)
    finally:
        os.close(sub_s)


def _dst_entry(dfd: int, name: str) -> os.stat_result | None:
    try:
        return os.lstat(name, dir_fd=dfd)
    except FileNotFoundError:
        return None


def _copy_file(sfd: int, dfd: int, name: str, st: os.stat_result, tally: Tally, stop: Stop) -> None:
    there = _dst_entry(dfd, name)
    if (
        there is not None
        and stat.S_ISREG(there.st_mode)
        and there.st_size == st.st_size
        and there.st_mtime_ns == st.st_mtime_ns
    ):
        tally.done_bytes += st.st_size
        return  # copied before
    if there is not None:
        unlink_in_dirfd(dfd, name)
    src = os.open(name, FILE_FLAGS, dir_fd=sfd)
    try:
        now = os.fstat(src)
        if not stat.S_ISREG(now.st_mode):
            raise OSError(0, "not a file any more")
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=dfd)
        try:
            _pour(src, out, tally, stop)
            _attrs(src, out)
            os.fchmod(out, stat.S_IMODE(now.st_mode) & ~(stat.S_ISUID | stat.S_ISGID))
            os.utime(out, ns=(now.st_atime_ns, now.st_mtime_ns))
        finally:
            os.close(out)
    finally:
        os.close(src)


def _pour(src: int, out: int, tally: Tally, stop: Stop) -> None:
    n = 0
    while True:
        block = os.read(src, CHUNK)
        if not block:
            return
        view = memoryview(block)
        while view:
            wrote = os.write(out, view)
            view = view[wrote:]
        tally.done_bytes += len(block)
        n += 1
        if n % 64 == 0 and stop():
            raise Stopped()


def _copy_link(sfd: int, dfd: int, name: str) -> None:
    target = os.readlink(name, dir_fd=sfd)
    there = _dst_entry(dfd, name)
    if there is not None:
        if stat.S_ISLNK(there.st_mode) and os.readlink(name, dir_fd=dfd) == target:
            return
        unlink_in_dirfd(dfd, name)
    os.symlink(target, name, dir_fd=dfd)


def _attrs(src: int, out: int) -> None:
    """Extended attributes and ACLs, where both file systems have them; none is no problem."""
    if not hasattr(os, "listxattr"):
        return
    try:
        names = os.listxattr(src)
    except OSError:
        return
    for n in names:
        if n.startswith(XATTR_PREFIXES):
            with contextlib.suppress(OSError):
                os.setxattr(out, n, os.getxattr(src, n))


# --- checking ------------------------------------------------------------------------------------
def verify(src: str, dst: str, stop: Stop = lambda: False) -> Tally:
    """The copy compared with the old folder: every entry's kind, size, rights and change time,
    links' targets, and the contents of a sample of the files. Problems name what differs."""
    tally = Tally()
    sfd = os.open(src, DIR_FLAGS)
    try:
        dfd = os.open(dst, DIR_FLAGS)
        try:
            _verify_in(sfd, dfd, "", tally, stop, 0)
        finally:
            os.close(dfd)
    finally:
        os.close(sfd)
    return tally


def _verify_in(sfd: int, dfd: int, rel: str, tally: Tally, stop: Stop, depth: int) -> None:
    if stop():
        raise Stopped()
    names = [n for n in _entries(sfd, rel)]
    extra = set(os.listdir(dfd)) - set(names)
    for name in sorted(extra):
        tally.problem(_join(rel, name), "only in the copy")
    for name in names:
        path = _join(rel, name)
        try:
            a = os.lstat(name, dir_fd=sfd)
        except OSError as e:
            tally.problem(path, e.strerror or str(e))
            continue
        if not (stat.S_ISDIR(a.st_mode) or stat.S_ISREG(a.st_mode) or stat.S_ISLNK(a.st_mode)):
            tally.other += 1
            continue
        b = _dst_entry(dfd, name)
        if b is None:
            tally.problem(path, "missing in the copy")
            continue
        why = _differs(sfd, dfd, name, a, b, tally)
        if why:
            tally.problem(path, why)
        elif stat.S_ISDIR(a.st_mode) and depth < MAX_DEPTH:
            tally.dirs += 1
            sub_s, sub_d = _open_dir(name, sfd), None
            try:
                sub_d = _open_dir(name, dfd)
                _verify_in(sub_s, sub_d, path, tally, stop, depth + 1)
            finally:
                os.close(sub_s)
                if sub_d is not None:
                    os.close(sub_d)


def _differs(sfd: int, dfd: int, name: str, a: os.stat_result, b: os.stat_result, tally: Tally) -> str:
    if stat.S_IFMT(a.st_mode) != stat.S_IFMT(b.st_mode):
        return "a different kind of entry in the copy"
    if stat.S_ISLNK(a.st_mode):
        tally.links += 1
        return "" if os.readlink(name, dir_fd=sfd) == os.readlink(name, dir_fd=dfd) else "the link differs"
    want = stat.S_IMODE(a.st_mode) & ~(stat.S_ISUID | (0 if stat.S_ISDIR(a.st_mode) else stat.S_ISGID))
    if stat.S_IMODE(b.st_mode) != want:
        return "different rights"
    if stat.S_ISDIR(a.st_mode):
        return ""
    tally.files += 1
    tally.bytes += a.st_size
    if a.st_size != b.st_size or a.st_mtime_ns != b.st_mtime_ns:
        return "a different size or time"
    if tally.files <= SAMPLE_FIRST or tally.files % SAMPLE_EVERY == 0:
        return "" if _digest(name, sfd) == _digest(name, dfd) else "different contents"
    return ""


def _digest(name: str, fd: int) -> str:
    h = hashlib.sha256()
    f = os.open(name, FILE_FLAGS, dir_fd=fd)
    try:
        while block := os.read(f, CHUNK):
            h.update(block)
    finally:
        os.close(f)
    return h.hexdigest()


def owners_differ(src: str, dst: str, sample: int = 200) -> list[str]:
    """After the owners were given back: the first `sample` entries whose owner or group is not the
    old folder's (root's owner is the folder's, as owned.like_source gives it)."""
    out: list[str] = []
    seen = 0
    for at, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not (at == src and d in SKIP))
        for name in sorted(dirs + files):
            seen += 1
            if seen > sample:
                return out
            a = os.lstat(os.path.join(at, name))
            rel = os.path.relpath(os.path.join(at, name), src)
            try:
                b = os.lstat(os.path.join(dst, rel))
            except OSError:
                continue
            if (a.st_uid and a.st_uid != b.st_uid) or (a.st_gid and a.st_gid != b.st_gid):
                out.append(rel)
    return out
