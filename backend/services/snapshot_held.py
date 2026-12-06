"""Snapshots restored and rolled back by the host door (ADR 0006).

The web process names the snapshot and the share; the pool list, the share list and the pool's
snapshot folder it reads them from are files and folders it may write. So inside the door:

- a snapshot and the share it goes back into count only inside a pool the kernel has mounted now
  in the storage root (door_places.live_pools), or the door's own homes folder; never a folder the
  web process's records name. A snapshot lies in a pool's snapshots and is never a folder the web
  user owns (one it put there);
- each is opened once, one folder at a time without following a link, and held open; what is read
  and written afterwards is reached through what is held (dir_fds.fd_path), so a folder on the way
  swapped for a link later changes nothing;
- what is copied is first made whole in a new folder only root may enter, then renamed into place
  in the held folder."""

from __future__ import annotations

import contextlib
import contextvars
import os
import pwd
import secrets
import shutil
from collections.abc import Iterator

from backend import owned
from backend.config import logger
from backend.services.dir_fds import drop_stage, fd_path

SNAPSHOT_AREAS = ("/@snapshots/", "/.zfs/snapshot/")  # where btrfs and ZFS keep a pool's snapshots
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_in_door = contextvars.ContextVar("snapshots_in_door", default=False)


@contextlib.contextmanager
def in_door() -> Iterator[None]:
    """The host door's snapshot operations run inside this."""
    token = _in_door.set(True)
    try:
        yield
    finally:
        _in_door.reset(token)


def active() -> bool:
    return _in_door.get()


def _web_uid() -> int:
    try:
        return pwd.getpwnam(owned.WEB_USER).pw_uid
    except KeyError:
        return -1


def pin(path: str, snapshot: bool = False) -> int:
    """`path`, held open (see above). A share or a pool: inside or at the top of a mounted pool, or
    in the door's homes folder; a snapshot: strictly inside a mounted pool. ValueError otherwise."""
    from backend import door_places

    real = os.path.realpath(path)
    tops = list(door_places.live_pools())
    homes = door_places.recorded("homes")
    if not snapshot and homes:
        tops.append(homes)
    if not any(real.startswith(t + os.sep) or (real == t and not snapshot) for t in tops):
        raise ValueError("Not touching that: it is not inside a pool that is mounted now.")
    if snapshot and not any(area in real for area in SNAPSHOT_AREAS):
        raise ValueError("Not reading that: it is not in a pool's snapshots.")
    try:
        fd = owned._open_folder(real)
    except OSError:
        raise ValueError("Not touching that: a link is on the way to it.") from None
    if snapshot and os.fstat(fd).st_uid == _web_uid():
        os.close(fd)
        raise ValueError("Not reading that: it is not a snapshot this machine took.")
    return fd


def at(fd: int, real: str, rel: str = "") -> str:
    """A path through the held folder `fd` (whose real path was `real`) to `rel` inside it."""
    base = fd_path(fd, real)
    return os.path.join(base, rel) if rel and rel != "." else base


def open_parents(top: int, live_root: str, parts: list[str], src_root: str) -> int:
    """The folder `parts` below the held share `top`, each step opened without following a link;
    one that is missing is made, with the owner and rights it had in the snapshot (or those of
    the folder it is made in). The last one, open."""
    fd = os.dup(top)
    here = live_root
    try:
        for part in parts:
            here = os.path.join(here, part)
            try:
                nxt = os.open(part, DIR, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(part, 0o777, dir_fd=fd)
                nxt = os.open(part, DIR, dir_fd=fd)
                was = os.path.join(src_root, os.path.relpath(here, live_root))
                if os.path.isdir(was) and not os.path.islink(was):
                    owned.like_source(was, here)
                else:
                    owned.like_folder(here)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise
    return fd


@contextlib.contextmanager
def stage(parent: int, prefix: str, keep: tuple[str, ...] = ()) -> Iterator[tuple[str, int]]:
    """A new folder in the held folder `parent` that only root may enter (0700), held open: its
    name and fd. At the end, while it still has its name (it was not swapped in) and holds none
    of `keep`, it is removed with whatever is left in it."""
    name = f"{prefix}{secrets.token_hex(4)}"
    os.mkdir(name, 0o700, dir_fd=parent)
    fd = os.open(name, DIR, dir_fd=parent)
    try:
        yield name, fd
    finally:
        try:
            ours = os.lstat(name, dir_fd=parent).st_ino == os.fstat(fd).st_ino
        except OSError:
            ours = False
        left = [n for n in keep if there(fd, n)] if ours else []
        if ours and not left:
            drop_stage(parent, name, fd)
        else:
            os.close(fd)
            if left:
                logger.error("[Snapshots] %s still holds %s: it is left in place", name, ", ".join(left))


def there(fd: int, name: str) -> bool:
    try:
        os.lstat(name, dir_fd=fd)
    except OSError:
        return False
    return True


def copy_in(src: str, fd: int, real: str, name: str) -> None:
    """`src` (a file, a folder or a link) copied as `name` into the held stage `fd` (real path
    `real`); a link is copied as a link, never followed."""
    dest = at(fd, real, name)
    if os.path.isdir(src) and not os.path.islink(src):
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)
