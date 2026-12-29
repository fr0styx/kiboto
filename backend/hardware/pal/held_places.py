"""A btrfs subvolume or ZFS dataset made in a folder held open, or told from one.

`zfs create` mounts by path, and `btrfs subvolume create` makes by path: in a folder the web user
owns, a link put on the way would make or mount it elsewhere. Here the new place is made in the very
folder held, and a dataset is mounted by the kernel on the very folder made for it. Linux only;
elsewhere (tests) a plain folder is made."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import NamedTuple

from backend import fd_mounts, fsutil, held_subvolume
from backend.config import logger

_Run = Callable[[list[str]], tuple[int, str, str]]
_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
# what a mount of the parent has and a dataset made in it takes over (statvfs flag -> mount flag)
_FLAGS = {1: 1, 2: 2, 4: 4, 8: 8, 1024: 1024, 2048: 2048, 4096: 1 << 21}
_STRICTATIME = 1 << 24  # said only when the parent has neither of the two above (the kernel's default differs)


class Mount(NamedTuple):
    fstype: str
    source: str
    root: str  # which folder of that file system is mounted


def _plain(raw: str) -> str:
    """A name in the kernel's list of mounts, with its \\040 and the like as they are."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), raw)


def mount_of(fd: int) -> Mount:
    """The mount the folder held by `fd` is in, as the kernel says; empty where it does not."""
    try:
        with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as f:
            mnt_id = next(line.split()[1] for line in f if line.startswith("mnt_id:"))
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            rows = [line.partition(" - ") for line in f]
    except (OSError, StopIteration):
        return Mount("", "", "")
    for left, _, right in rows:
        lf, rf = left.split(), right.split()
        if lf[0] == mnt_id and len(rf) >= 2:
            return Mount(rf[0], _plain(rf[1]), _plain(lf[3]))
    return Mount("", "", "")


def dataset_at(fd: int) -> str:
    """The ZFS dataset whose top is the folder held by `fd`; "" when it is not one."""
    if os.fstat(fd).st_dev == os.stat("..", dir_fd=fd).st_dev:
        return ""  # a folder inside a file system, not its top
    found = mount_of(fd)
    return found.source if found.fstype == "zfs" and found.root == "/" else ""


def id_of(run: _Run, fd: int, where: str) -> str:
    """What the folder held by `fd` is, by a number no other ever gets: "dataset:<guid>",
    "subvolume:<id>", or "folder". RuntimeError when a dataset's guid can't be read."""
    dataset = dataset_at(fd)
    if dataset:
        code, guid, err = run(["zfs", "get", "-Hpo", "value", "guid", dataset])
        if code != 0 or not guid.strip().isdigit():
            raise RuntimeError(f"zfs could not say which dataset {where} is: {err}")
        return f"dataset:{guid.strip()}"
    number = held_subvolume.subvolume_id(fd, where)
    return f"subvolume:{number}" if number else "folder"


def _child_name(pfd: int, name: str) -> str:
    """Validate one direct child of the held folder. Never resolve a link or reopen a parent by path."""
    # child_path rejects bad names before normalizing and checks containment. Only
    # the leaf goes to the kernel, relative to the original open directory.
    child = fsutil.child_path(f"/proc/self/fd/{pfd}", name)
    return os.path.basename(child)


def destroy(run: _Run, dataset: str, pfd: int, name: str, snapshots: bool = True) -> None:
    """`dataset`, which the caller made and which is mounted on the folder `name` in the one held by
    `pfd`, destroyed, with the `snapshots` taken of it since. One made under it by somebody else stays,
    and so does `dataset` then (RuntimeError). Its snapshots go only once it is unmounted: one still in
    use stays with all of them."""
    # Validate the recovery mount point before making any change to the dataset.
    name = _child_name(pfd, name)
    code, _, err = run(["zfs", "destroy", dataset])
    if code == 0:
        return
    listed, names, _ = run(["zfs", "list", "-H", "-o", "name", "-t", "filesystem,volume", "-r", dataset])
    if snapshots and listed == 0 and names.splitlines() == [dataset]:  # snapshots only: the pool's schedule
        code, _, err = run(["zfs", "unmount", dataset])
        if code == 0:
            code, _, err = run(["zfs", "destroy", f"{dataset}@%"])  # all of them or none (one held, or cloned)
            if code == 0:
                code, _, err = run(["zfs", "destroy", dataset])
            if code != 0:
                _back(pfd, name, dataset)
    if code != 0:
        raise RuntimeError(f"zfs could not remove {dataset}: {err}")


def _back(pfd: int, name: str, dataset: str) -> None:
    """`dataset`, unmounted a moment ago, mounted again where it was."""
    try:
        _mount(pfd, name, dataset)
    except OSError as e:
        logger.warning("[PAL] %s stays, but could not be mounted again: %s", dataset, e)


def make(run: _Run, pfd: int, parent: str, name: str) -> str:
    """A folder `name` in the folder held by `pfd`: a btrfs subvolume or ZFS dataset of its own where
    that can be, as a shared folder's (generic_linux), else a plain folder. Its kind. FileExistsError
    when something is there. `parent` is the held folder's path, for the log."""
    name = _child_name(pfd, name)
    fs = mount_of(pfd).fstype
    if fs == "btrfs":
        code, _, err = run(["btrfs", "subvolume", "create", os.path.join(fsutil.held_path(pfd, parent), name)])
        if code == 0:
            return "subvolume"
        logger.warning("[PAL] %s/%s: no btrfs subvolume (%s); a plain folder instead", parent, name, err)
    os.mkdir(name, 0o755, dir_fd=pfd)
    above = dataset_at(pfd) if fs == "zfs" else ""
    if above:
        try:
            _dataset(run, pfd, name, f"{above}/{name}")
            return "dataset"
        except OSError as e:
            logger.warning("[PAL] %s/%s: no ZFS dataset (%s); a plain folder instead", parent, name, e)
    return "folder"


def _flags_as(have: int) -> int:
    """The mount flags for a dataset whose parent's mount says `have` (statvfs)."""
    flags = sum(mount for said, mount in _FLAGS.items() if have & said)
    return flags if have & (1024 | 4096) else flags | _STRICTATIME


def _dataset(run: _Run, pfd: int, name: str, dataset: str) -> None:
    """`dataset` made and mounted on the empty folder `name` just made in the folder held by `pfd`,
    with the mount flags its parent has; OSError, with nothing left of it, when that did not work."""
    code, _, err = run(["zfs", "create", "-u", dataset])
    if code != 0:
        raise OSError(err)
    try:
        _mount(pfd, name, dataset)
    except OSError:
        run(["zfs", "destroy", dataset])
        raise


def _mount(pfd: int, name: str, dataset: str) -> None:
    """`dataset` mounted on the empty folder `name`, root's own, in the folder held by `pfd`."""
    fd = os.open(_child_name(pfd, name), _DIR, dir_fd=pfd)
    try:
        if os.fstat(fd).st_uid != os.geteuid() or os.listdir(fd):
            raise OSError("the folder made for it was replaced")
        fd_mounts.mount_on(dataset, fd, "zfs", _flags_as(os.fstatvfs(pfd).f_flag))
    finally:
        os.close(fd)
