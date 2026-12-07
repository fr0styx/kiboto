"""A btrfs subvolume deleted by its id, from a folder held open (ADR 0006).

`btrfs subvolume delete <path>` follows a link in the path's last part: in a folder the web process
may write in (the machines' folder, a replication job's folder, the homes folder), a link put in the
place of the subvolume between root's look and the delete made root delete whatever subvolume it
pointed at (a share, a share's read-only snapshot, Docker's). Here the subvolume is opened without
following a link, its id read from that very folder, and the delete names the id; the path given is
only the filesystem to delete on, as /proc/<pid>/fd/<n> of the folder it is in."""

from __future__ import annotations

import os
import subprocess

from backend.services import dir_fds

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
    done = _btrfs(["inspect-internal", "rootid", dir_fds.child_path(fd, where)], 20)
    out = (done.stdout or "").strip() if done is not None and done.returncode == 0 else ""
    return out if out.isdigit() and out not in ("0", "5") else ""


def delete_at(dir_fd: int, name: str, where: str) -> bool:
    """Deletes the subvolume `name` in the folder held by `dir_fd` (`where` is that folder's path, for
    messages and systems without /proc). False when `name` is not a subvolume's top or the delete
    failed; OSError when it is a link or no folder."""
    fd = os.open(name, _DIR, dir_fd=dir_fd)
    try:
        sid = subvolume_id(fd, os.path.join(where, name))
    finally:
        os.close(fd)
    if not sid:
        return False
    done = _btrfs(["subvolume", "delete", "--subvolid", sid, dir_fds.child_path(dir_fd, where)])
    return done is not None and done.returncode == 0
