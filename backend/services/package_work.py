"""One at a time: a Kiboto update and Debian's package work on Kiboto OS.

A Kiboto update keeps a copy of the whole system and may install packages the new version needs;
Debian's updates, the move of the held set (kernel, ZFS, Docker) and Debian's daily security fixes
change packages for many minutes. A copy taken while dpkg is half way through starts later with
"dpkg was interrupted" and maybe no ZFS module, the moment it is needed most. So a Kiboto update is
refused while any of them runs, and they are refused while a Kiboto update or going back runs, or the
clean-up of the system disk, which holds the same lock.

Imports nothing of Kiboto's when loaded: native_update, host_set and debian_updates all ask it.
"""

from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import time
from collections.abc import Callable, Iterator
from typing import Any

logger = logging.getLogger("Kiboto")

PREFIX = "/opt/kiboto"  # native_update.PREFIX
UPDATE_LOCK = "update.lock"  # native_update.LOCK: held by the door, then by the helper
SWITCHING = "switching.json"  # native_update.SWITCHING
HANDOVER_SECS = 120  # native_update.HANDOVER_SECS
DPKG_FRONTEND = "/var/lib/dpkg/lock-frontend"  # what apt and dpkg hold while they change packages
LOCKS = "/proc/locks"
MOUNTS = "/proc/self/mountinfo"
LATER = "; try again when that has finished"
UNITS = (
    ("kiboto-debian-updates", "Debian's updates are being installed"),
    ("kiboto-host-set", "The kernel, ZFS and Docker are being brought to their tested versions"),
    ("apt-daily-upgrade", "Debian's daily security fixes are being installed"),
    ("kiboto-zfs-add", "ZFS is being added"),  # zfs_add.UNIT
)
DPKG_SAID = "Debian's package manager is changing packages"
# said for an update, going back and the clean-up of the system disk: all three hold the update's lock
UPDATE_SAID = "Kiboto is changing its own files. Try again in a few minutes."
UPDATE_KEY = "kiboto_changing"  # gitleaks:allow (a text key)
RUNNING = ("active", "activating", "deactivating", "reloading")


def debian_at_work(run: Callable[..., tuple[int, str]]) -> str:
    """What of Debian's package work runs now, said for a person, or "" when none does."""
    _code, said = run(["systemctl", "is-active", *[u for u, _ in UNITS]], timeout=30)
    states = [line.strip() for line in (said or "").splitlines()]
    for (_unit, words), state in zip(UNITS, states, strict=False):
        if state in RUNNING:
            return words + LATER
    return DPKG_SAID + LATER if _held(DPKG_FRONTEND) else ""


def _held(path: str) -> bool:
    """Whether someone holds dpkg's lock now (an fcntl lock, as dpkg and apt take it)."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False  # no dpkg here: nothing to tell
    except OSError:  # not this process's to open, or the system is read-only to it (a unit's ProtectSystem=)
        return _listed(path)
    try:
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.lockf(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _listed(path: str) -> bool:
    """The same for a process that may not open the file (Kiboto's web service is not root): the kernel's
    list of locks, which anyone may read. It names a file by its file system's device number, as the list
    of mounts does; on btrfs stat() gives another one."""
    try:
        path = os.path.realpath(path)
        inode = os.stat(path).st_ino
        device, best = "", ""
        with open(MOUNTS, encoding="utf-8") as f:
            for line in f:
                part = line.split()
                at = part[4] if len(part) > 4 else ""
                if at and len(at) >= len(best) and (path + "/").startswith(at.rstrip("/") + "/"):
                    device, best = part[2], at
        major, minor = (int(n) for n in device.split(":"))
        name = f"{major:02x}:{minor:02x}:{inode}"
        with open(LOCKS, encoding="utf-8") as f:
            return any(name in line.split() and "WRITE" in line for line in f)
    except (OSError, ValueError):
        return False


def update_at_work(prefix: str = "") -> bool:
    """Whether a Kiboto update or going back is working now, asked with or without root: its lock held, or handed
    to its helper a moment ago. Unlike update_running, a switch left unfinished by a helper that died
    does not count: a restart is what lets the root service finish it."""
    path = os.path.join(prefix or PREFIX, UPDATE_LOCK)
    try:
        note = os.stat(path)
    except OSError:
        return False
    if _listed(path):
        return True
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            handed = f.read(200).startswith("handed ")  # else a helper's own note: it held the lock and died
    except OSError:
        handed = note.st_size > 0  # only root may read it
    return handed and 0 <= time.time() - note.st_mtime < HANDOVER_SECS


def update_running(prefix: str = "", now: float | None = None) -> bool:
    """Whether a Kiboto update or going back is under way: its lock held, its helper on the way, or
    a switch not finished."""
    prefix = prefix or PREFIX
    if os.path.exists(os.path.join(prefix, SWITCHING)):
        return True
    try:
        fd = os.open(os.path.join(prefix, UPDATE_LOCK), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        word, _, when = os.read(fd, 200).decode("utf-8", "replace").strip().partition(" ")
        try:
            return word == "handed" and (time.time() if now is None else now) - float(when) < HANDOVER_SECS
        except ValueError:
            return False
    finally:
        os.close(fd)


def refuse_while_updating(prefix: str = "") -> None:
    """For Debian's package work: a refusal in plain words while Kiboto's update lock is held."""
    if update_running(prefix):
        from backend.errors import SaidError  # here: Help and repair reads this file without the rest of Kiboto

        raise SaidError(UPDATE_SAID, UPDATE_KEY)


@contextlib.contextmanager
def dpkg_quiet(wait: float = 600.0, path: str = "", sleep: Any = time.sleep) -> Iterator[bool]:
    """Holds dpkg's front lock, so no package work starts or is half way through meanwhile (a copy of
    the system is taken then). Yields False when it stayed taken for `wait` seconds."""
    try:
        fd = os.open(path or DPKG_FRONTEND, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        yield True  # no dpkg on this system
        return
    except OSError as e:
        logger.warning("[Update] dpkg's lock could not be opened: %s", e)
        yield False
        return
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    yield False
                    return
                sleep(2.0)
        yield True
    finally:
        os.close(fd)  # and with it the lock
