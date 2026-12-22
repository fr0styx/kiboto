"""Keep a Companion replacement and its rollback separate from light machine writes."""

from __future__ import annotations

import fcntl
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from backend.services import lxc_host
from backend.services.lxc_rules import DiskSafety

_lock = threading.Lock()
_active = 0
_replacing = False
_pending: Callable[[], bool] | None = None


def _busy() -> bool:
    """Called under _lock. If a launched helper died before stopping this process,
    allow another attempt once Docker confirms that it is gone."""
    global _pending
    if _pending is not None and not _pending():
        _pending = None
    return _replacing or _pending is not None


@contextmanager
def disk_lock(data: str, *, exclusive: bool, wait: bool = False) -> Iterator[None]:
    """The detached updater owns this lock until the new container passes health checks
    or rollback finishes. A new process must not boot a guest in the trial container."""
    fd = os.open(data, os.O_RDONLY | os.O_DIRECTORY)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode if wait else mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DiskSafety(
                "Kiboto is updating. Wait for it to finish before changing light machines.", "lxc_wait"
            ) from None
        yield
    finally:
        os.close(fd)


@contextmanager
def changing(*, wait: bool = False) -> Iterator[None]:
    """Cover the entire disk operation, including the first create before a record exists."""
    global _active
    with _lock:
        if _busy():
            raise DiskSafety("Kiboto is updating. Wait for it to finish before changing light machines.", "lxc_wait")
        _active += 1
    try:
        with disk_lock(lxc_host.DATA_DIR, exclusive=False, wait=wait):
            yield
    finally:
        with _lock:
            _active -= 1


def handoff(
    launch: Callable[[str | None], bool], persistent: Callable[[], str | None], helper_active: Callable[[], bool]
) -> bool:
    """Leave running guests alone. Never let an update cut one off, even with 'anyway'."""
    global _replacing, _pending
    with _lock:
        if _active or _busy():
            raise DiskSafety("Wait for the current light machine operation or Kiboto update to finish.", "lxc_wait")
        _replacing = True
    handed_off = False
    try:
        saved = lxc_host.companion_records()
        data = persistent() if saved else None
        if saved:
            if not data:
                raise DiskSafety(
                    "Check the persistent /app/data mount before updating. Light machine disks live there.", "lxc_mount"
                )
            with disk_lock(lxc_host.DATA_DIR, exclusive=True):
                for rec in saved:
                    name = rec["spec"]["name"]
                    if lxc_host.state_of(name) != "stopped":
                        raise DiskSafety(
                            f"Shut down {name} in Machines and check that it is off before updating Kiboto.",
                            "lxc_off_first",
                            name=name,
                        )
        started = launch(data)
        # Keep the old process closed to writes until Docker stops it. If the launch
        # fails, immediately reopen it. No guest has been stopped or restarted here.
        handed_off = bool(started and (saved or os.path.isdir(lxc_host.lxcpath())))
        return started
    finally:
        with _lock:
            _pending = helper_active if handed_off else None
            _replacing = False
