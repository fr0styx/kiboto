"""A btrfs subvolume deleted by its id, from a folder held open (ADR 0006).

`btrfs subvolume delete <path>` follows a link in the path's last part: in a folder the web process
may write in (the machines' folder, a replication job's folder, the homes folder), a link put in the
place of the subvolume between root's look and the delete made root delete whatever subvolume it
pointed at (a share, a share's read-only snapshot, Docker's). Here the subvolume is opened without
following a link, its id read from that very folder, and the delete names the id; the path given is
only the filesystem to delete on, as /proc/<pid>/fd/<n> of the top of the subvolume the folder it is
in belongs to: btrfs-progs refuses a --subvolid delete given any folder that is not a subvolume's top
("Not a Btrfs subvolume"), which a job's or the machines' folder usually is not."""

from __future__ import annotations

import os
import subprocess

from backend import fsutil

_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
BTRFS_TOP_INODE = 256  # every subvolume's top folder has this inode number


def _btrfs(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(["btrfs", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _top_inode(fd: int) -> int:
    return os.fstat(fd).st_ino


def subvolume_id(fd: int, where: str) -> str:
    """The id of the subvolume whose top is the folder held by `fd`; "" when it is not one."""
    if _top_inode(fd) != BTRFS_TOP_INODE:
        return ""
    # A name can point at a replacement by the time the child starts.
    path = fsutil.held_path(fd, "")
    if not path:
        raise OSError("Could not inspect the held subvolume")
    done = _btrfs(["inspect-internal", "rootid", path], 20)
    out = (done.stdout or "").strip() if done is not None and done.returncode == 0 else ""
    return out if out.isdigit() and out not in ("0", "5") else ""


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def held_top(dir_fd: int, where: str) -> tuple[int, str]:
    """A new fd, and its path for messages, of the top of the subvolume the folder held by `dir_fd` is
    in: that folder itself when it is one, else the nearest folder above it that is. Walked up by ".."
    from the held folder, never by a path, so it stays on that folder's own filesystem whatever is
    renamed meanwhile. OSError when there is none on the way to the root."""
    fd, path = os.open(".", _DIR, dir_fd=dir_fd), where
    try:
        for _ in range(256):
            if _top_inode(fd) == BTRFS_TOP_INODE:
                return fd, path
            up = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            if _same(os.fstat(up), os.fstat(fd)):  # the root: no subvolume's top on the way
                os.close(up)
                break
            os.close(fd)
            fd, path = up, os.path.dirname(path.rstrip(os.sep)) or os.sep
    except OSError:
        os.close(fd)
        raise
    os.close(fd)
    raise NotADirectoryError(f"{where} is not in a btrfs subvolume")


def delete_by_id(dir_fd: int, sid: str, where: str) -> bool:
    """Deletes the subvolume with id `sid` on the filesystem of the folder held by `dir_fd`; the path
    btrfs is given is the top of the subvolume that folder is in (see held_top). False on failure."""
    try:
        tfd, _ = held_top(dir_fd, where)
    except OSError:
        return False
    try:
        # IDs are filesystem-local. Never fall back to a path (including /)
        # if the held filesystem is no longer addressable through procfs.
        path = fsutil.held_path(tfd, "")
        if not path:
            raise OSError("Could not locate the held filesystem for deletion")
        done = _btrfs(["subvolume", "delete", "--subvolid", sid, path])
    finally:
        os.close(tfd)
    return done is not None and done.returncode == 0


def delete_at(dir_fd: int, name: str, where: str) -> bool:
    """Deletes the subvolume `name` in the folder held by `dir_fd` (`where` is that folder's path, for
    messages and systems without /proc). False when `name` is not a subvolume's top or the delete
    failed; OSError when it is a link or no folder."""
    safe_name = fsutil.single_name(name)
    fd = os.open(safe_name, _DIR, dir_fd=dir_fd)
    try:
        sid = subvolume_id(fd, os.path.join(where, safe_name))
    finally:
        os.close(fd)
    return bool(sid) and delete_by_id(dir_fd, sid, where)
