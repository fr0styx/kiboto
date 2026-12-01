"""A shared folder's size limit, kept by its name (B14): set when the share is made, changed later
from its card. The limit itself lives in the filesystem where it can (fs_quota: btrfs, ZFS, XFS,
ext4 with project quotas); this file remembers what was chosen, for the page."""

from __future__ import annotations

import os

from backend import config
from backend.fsutil import atomic_write_json, json_locked, read_json

GB = 1024**3
MAX_GB = 1 << 20  # a million GB: anything above is a typing mistake


def _file() -> str:
    return os.path.join(config.DATA_DIR, "share_limits.json")


def limits() -> dict[str, int]:
    data = read_json(_file(), {}) or {}
    raw = data.get("limits") if isinstance(data, dict) else None
    return {str(k): int(v) for k, v in (raw or {}).items() if isinstance(v, int) and v > 0}


def limit_gb(name: str) -> int:
    return limits().get(name, 0)


@json_locked(lambda *a, **k: _file())
def remember(name: str, gb: int) -> int:
    """Keeps the limit chosen for a share (0: none). Returns it."""
    if not 0 <= int(gb) <= MAX_GB:
        raise ValueError(f"A limit is between 0 (none) and {MAX_GB} GB.")
    data = limits()
    if gb:
        data[name] = int(gb)
    else:
        data.pop(name, None)
    atomic_write_json(_file(), {"limits": data})
    return int(gb)


@json_locked(lambda *a, **k: _file())
def forget(name: str) -> None:
    data = limits()
    if data.pop(name, None) is not None:
        atomic_write_json(_file(), {"limits": data})
