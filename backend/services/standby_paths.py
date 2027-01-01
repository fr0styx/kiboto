"""Pre-resolution sleeping-disk path checks (no filesystem stat/open before checking standby).

Extracted from backend/api/files/browse.py so both service modules (e.g. docs_suite) and API
routes (browse, editor, preview) can guard sleeping drives without upward imports or cycles.
"""

import os
from typing import NoReturn

from backend.errors import ApiError
from backend.fsutil import resolve_within
from backend.services.path_access import ALLOWED_BROWSE_ROOTS
from backend.services.rag_standby import UNKNOWN_BACKING_DEV, is_backing_disk_in_standby, resolve_path_backing_dev


def _disk_standby(path: str) -> bool:
    try:
        dev = resolve_path_backing_dev(path)
        return bool(dev) and dev != UNKNOWN_BACKING_DEV and bool(is_backing_disk_in_standby(dev))
    except (OSError, ValueError):
        return False


disk_standby = _disk_standby


def asleep_by_words(path: str) -> bool:
    """Whether a path inside the browsable folders is on a sleeping disk, told from its words alone
    (Unraid's shares and disks, the pools' records): nothing on any disk is looked at. Resolving
    the path first (links, does it exist) reads every folder on the way, and on Unraid's shared
    folders that alone spins the disk up."""
    raw = str(path or "").strip()
    if not raw.startswith("/") or "\x00" in raw:
        return False
    norm = os.path.normpath(raw)
    if os.path.basename(norm) == ".RecycleBin":
        return False  # the bin view skips sleeping bins itself (NREL-16)
    for root in ALLOWED_BROWSE_ROOTS:
        top = os.path.normpath(str(root))
        if norm == top or norm.startswith(top.rstrip("/") + "/"):
            return _disk_standby(norm)
    return False


def folder_asleep(path: str) -> bool:
    """Whether listing this folder would wake a sleeping disk: its disk is known and reports
    standby (Unraid's spin state or the SMART cache; no disk is touched to find out). A folder
    whose disk can't be told (a remote, a USB stick) isn't held up. The path's words are asked
    first: a link is resolved, and the folder looked for, only where its disk is awake."""
    target = str(path or "").strip() or ALLOWED_BROWSE_ROOTS[0]
    if asleep_by_words(target):
        return True
    if "\x00" in target:
        return False
    real = resolve_within(target, ALLOWED_BROWSE_ROOTS)
    if real is None:
        return False
    if os.path.basename(real.rstrip("/")) == ".RecycleBin":
        return False  # the bin view skips sleeping bins itself (NREL-16)
    if not os.path.exists(real):
        return False  # the listing answers "does not exist"; nothing to wake
    return _disk_standby(real)  # a link may lead to another disk


def raise_drive_asleep(path: str) -> NoReturn:
    """Raise HTTP 409 with structured drive_asleep payload (bypasses 428 confirmation modal)."""
    raise ApiError(
        409,
        "The drive is asleep.",
        "drive_asleep",
        extra={"asleep": True, "path": path},
    )


def guard_bin_read(path: str) -> None:
    """A drive can go to sleep after Trash was listed. Check before any path resolution."""
    if "/.RecycleBin/" in path and asleep_by_words(path):
        raise_drive_asleep(path)
