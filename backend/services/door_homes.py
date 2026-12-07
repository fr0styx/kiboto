"""People's private folders made, kept, given or deleted by the host door (files.home,
files.retire_home), through folders held open (ADR 0006).

The homes folder is the door's own record (door_places), but it stands in a pool's top folder, where
the web process may rename what it finds, and the folders in it are the web process's to write in
too. Had root made or deleted `<homes>/<name>` by its path, a link put in the place of the homes
folder (or of a person's folder) would have had root make, open up or delete a folder wherever the
link pointed. So here the homes folder is opened from / one folder at a time without following a
link (door_places.held), and everything is done by name inside the folder held open; programs that
take a path (btrfs, zfs, cp) get the held folder as /proc/<pid>/fd/<n>, which no rename moves.

user_spaces calls this inside the door; it imports nothing from user_spaces."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Iterator
from typing import Any

from backend import door_places, owned, places
from backend.hardware import fs_quota
from backend.services import dir_fds

_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _root() -> str:
    return os.path.normpath(places.homes_root())


def _name(username: str) -> str:
    name = (username or "").lower()
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("Not a folder inside the homes folder")
    return name


def _run(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ok(args: list[str], timeout: int = 60) -> bool:
    done = _run(args, timeout)
    return done is not None and done.returncode == 0


def _open_root(create: bool) -> int:
    """The homes folder held open; made first (a ZFS dataset of its own where its pool is one) when
    `create` and it is not there. A link in its place is refused (OSError), never followed."""
    root = _root()
    parent, base = os.path.split(root)
    pfd = door_places.held(parent)
    try:
        dataset = False
        if create and dir_fds.lstat_at(pfd, base) is None:
            dataset = bool(fs_quota.zfs_child_dataset(dir_fds.child_path(pfd, parent), base))
            if not dataset:
                os.mkdir(base, 0o755, dir_fd=pfd)
        fd = os.open(base, _DIR, dir_fd=pfd)
    finally:
        os.close(pfd)
    if dataset:
        owned.grant_web_user(fd)  # a new dataset takes no access list from the pool's folder
    return fd


def _is_dir(st: os.stat_result | None, where: str) -> bool:
    """Whether a folder is there; a link or anything else in its place is refused."""
    if st is None:
        return False
    if not stat.S_ISDIR(st.st_mode):
        raise PermissionError(f"{where} is not a folder")
    return True


def make(username: str) -> tuple[str, bool]:
    """The person's folder, made in the homes folder when it is not there (a btrfs subvolume or ZFS
    dataset where the homes folder allows one, else a plain folder), mode 770; (where, whether a
    subvolume or dataset was made)."""
    root, name = _root(), _name(username)
    home = os.path.join(root, name)
    hfd = _open_root(create=True)
    try:
        if _is_dir(dir_fds.lstat_at(hfd, name), home):
            return home, False
        at = dir_fds.child_path(hfd, root)
        created = _ok(["btrfs", "subvolume", "create", f"{at}/{name}"], 20)
        if not created:  # a ZFS dataset of its own when the homes folder is one (FEAT-10)
            created = bool(fs_quota.zfs_child_dataset(at, name))
        if not created:
            os.mkdir(name, 0o770, dir_fd=hfd)
        fd = os.open(name, _DIR, dir_fd=hfd)
    finally:
        os.close(hfd)
    try:
        if created:
            owned.grant_web_user(fd)  # a dataset or subvolume of its own: nothing inherited from homes
        os.fchmod(fd, 0o770)
    finally:
        os.close(fd)
    return home, created


@contextlib.contextmanager
def held_home(username: str) -> Iterator[str]:
    """A path to the person's folder that no rename moves, while the block runs (for the quota
    tools); the plain path of a folder that is not there (they find nothing)."""
    root, name = _root(), _name(username)
    try:
        hfd = _open_root(create=False)
    except FileNotFoundError:
        yield os.path.join(root, name)
        return
    try:
        if not _is_dir(dir_fds.lstat_at(hfd, name), os.path.join(root, name)):
            yield os.path.join(dir_fds.child_path(hfd, root), name)
            return
        fd = os.open(name, _DIR, dir_fd=hfd)
    finally:
        os.close(hfd)
    try:
        yield dir_fds.child_path(fd, os.path.join(root, name))
    finally:
        os.close(fd)


def exists(username: str) -> bool:
    try:
        hfd = _open_root(create=False)
    except FileNotFoundError:
        return False
    try:
        return _is_dir(dir_fds.lstat_at(hfd, _name(username)), os.path.join(_root(), username))
    finally:
        os.close(hfd)


def _dataset_of(fd: int, fallback: str) -> str | None:
    """The ZFS dataset mounted exactly at the held folder, else None."""
    at = dir_fds.child_path(fd, fallback)
    m = fs_quota.mount_for(at)
    if m and m.get("fstype") == "zfs" and os.path.realpath(at).rstrip("/") == (m.get("mountpoint") or "").rstrip("/"):
        return m["device"]
    return None


def _ids(fd: int) -> tuple[int, int]:
    st = os.fstat(fd)
    return st.st_dev, st.st_ino


def _subvolume_id(fd: int, fallback: str) -> str:
    """The btrfs subvolume id of the held folder when it is a subvolume's top (inode 256), else ""."""
    if _ids(fd)[1] != 256:
        return ""
    done = _run(["btrfs", "inspect-internal", "rootid", dir_fds.child_path(fd, fallback)], 20)
    out = (done.stdout or "").strip() if done is not None and done.returncode == 0 else ""
    return out if out.isdigit() and out not in ("0", "5") else ""


def _remove(hfd: int, root: str, name: str) -> None:
    """The folder `name` in the held homes folder deleted: its own ZFS dataset, its btrfs subvolume
    (by id, so no link is followed), or the folder and what is in it."""
    where = os.path.join(root, name)
    fd = os.open(name, _DIR, dir_fd=hfd)
    try:
        dataset = _dataset_of(fd, where)
        subvolume = "" if dataset else _subvolume_id(fd, where)
    finally:
        os.close(fd)
    if dataset:
        if not _ok(["zfs", "destroy", "-r", "--", dataset]):
            raise OSError(f"Could not delete {where}")
        return
    at = dir_fds.child_path(hfd, root)
    if subvolume and _ok(["btrfs", "subvolume", "delete", "--subvolid", subvolume, at], 60):
        return
    shutil.rmtree(name, dir_fd=hfd)  # refuses a link in the folder's place


def _free_name(hfd: int, base: str) -> str:
    name, n = base, 2
    while dir_fds.lstat_at(hfd, name) is not None:
        name, n = f"{base}-{n}", n + 1
    return name


def _rename(hfd: int, root: str, name: str, new: str) -> None:
    fd = os.open(name, _DIR, dir_fd=hfd)
    try:
        dataset = _dataset_of(fd, os.path.join(root, name))
    finally:
        os.close(fd)
    if dataset:  # renaming the dataset keeps it mounted, under the new name
        if not _ok(["zfs", "rename", "--", dataset, f"{dataset.rsplit('/', 1)[0]}/{new}"]):
            raise OSError(f"Could not rename {os.path.join(root, name)}")
        return
    os.rename(name, new, src_dir_fd=hfd, dst_dir_fd=hfd)


def _give(hfd: int, root: str, name: str, username: str, give_to: str) -> str:
    """What is in the folder moved into a new folder "From <name>" in `give_to`'s folder; where."""
    dest_home, _ = make(give_to)
    gfd = _open_root(create=False)
    try:
        dfd = os.open(_name(give_to), _DIR, dir_fd=gfd)
    finally:
        os.close(gfd)
    try:
        into = _free_name(dfd, f"From {os.path.basename(username)}")
        os.mkdir(into, 0o770, dir_fd=dfd)
        tfd = os.open(into, _DIR, dir_fd=dfd)
        sfd = os.open(name, _DIR, dir_fd=hfd)
        try:
            if _ids(sfd)[0] == _ids(tfd)[0]:
                for entry in os.listdir(sfd):
                    os.rename(entry, entry, src_dir_fd=sfd, dst_dir_fd=tfd)
            else:  # another subvolume or dataset: copied (links stay links, nothing is followed), then deleted
                src = dir_fds.child_path(sfd, os.path.join(root, name))
                dst = dir_fds.child_path(tfd, os.path.join(dest_home, into))
                if not _ok(["cp", "-a", "--", f"{src}/.", f"{dst}/"], 6 * 3600):
                    raise OSError(f"Could not copy {os.path.join(root, name)}")
        finally:
            os.close(sfd)
            os.close(tfd)
    finally:
        os.close(dfd)
    _remove(hfd, root, name)
    return os.path.join(dest_home, into)


def retire(username: str, files: str, give_to: str = "") -> tuple[dict[str, Any], str]:
    """A removed person's folder kept (renamed <name>-former-<date>), given or deleted, by name in
    the held homes folder; (what was done, the kept folder's new name or "")."""
    root, name = _root(), _name(username)
    try:
        hfd = _open_root(create=False)
    except FileNotFoundError:
        return {"files": "none"}, ""
    try:
        if not _is_dir(dir_fds.lstat_at(hfd, name), os.path.join(root, name)):
            return {"files": "none"}, ""
        if files == "delete":
            _remove(hfd, root, name)
            return {"files": "deleted"}, ""
        if files == "give":
            return {"files": "given", "to": give_to, "where": _give(hfd, root, name, username, give_to)}, ""
        new = _free_name(hfd, f"{os.path.basename(username).lower()}-former-{time.strftime('%Y-%m-%d')}")
        _rename(hfd, root, name, new)
        return {"files": "kept", "where": os.path.join(root, new)}, new
    finally:
        os.close(hfd)
