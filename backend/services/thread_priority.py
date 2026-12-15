"""Background work that runs in a thread of the web process gives way to everything else: a lower
processor priority and the lowest best-effort disk priority, for that one thread (Linux schedules
the threads of a process on their own). Elsewhere (macOS, a kernel that refuses) it stays as it is."""

from __future__ import annotations

import ctypes
import os
import platform
import sys
import threading

from backend.config import logger

# ioprio_set(2): its number per processor, who = one thread, the best-effort class at its lowest level
_IOPRIO_SET = {"x86_64": 251, "amd64": 251, "aarch64": 30, "arm64": 30}
_IOPRIO_WHO_PROCESS = 1
_IOPRIO_LOWEST_BEST_EFFORT = (2 << 13) | 7


def lower_this_thread(nice: int) -> None:
    """This thread's processor priority to `nice` and its disk priority to the lowest of the normal
    class (not the idle class: work that waits for a disk nobody leaves idle would never end)."""
    native = getattr(threading, "get_native_id", None)
    setprio = getattr(os, "setpriority", None)
    if native is None or setprio is None:
        return
    tid = native()
    try:
        setprio(os.PRIO_PROCESS, tid, nice)
    except OSError:
        logger.debug("thread_priority: the processor priority stays as it was", exc_info=True)
    number = _IOPRIO_SET.get(platform.machine().lower())
    if number is None or not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.syscall(number, _IOPRIO_WHO_PROCESS, tid, _IOPRIO_LOWEST_BEST_EFFORT) != 0:
            logger.debug("thread_priority: the disk priority stays as it was (errno %s)", ctypes.get_errno())
    except (OSError, AttributeError):
        logger.debug("thread_priority: no ioprio_set here", exc_info=True)
