"""Shared folders encrypted as a whole on a ZFS pool: the record, and what is locked. Read by Samba,
NFS, backups and syncs; folder_zfs_shares changes it. Imports nothing that serves files, so those
can read it without an import cycle."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from backend import door_places
from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json_cached
from backend.services import folder_zfs

RECORD_FILE = ""  # tests point it elsewhere; "" = DATA_DIR/encrypted_shares_zfs.json
ENGINE = "zfs"


def record_path() -> str:
    return RECORD_FILE or os.path.join(DATA_DIR, "encrypted_shares_zfs.json")


def folders() -> dict[str, dict[str, Any]]:
    """{path: {"pool", "name", "dataset", "id", "closing", "people"}} of every encrypted ZFS folder."""
    data = read_json_cached(record_path(), {}, max_age=1.0)
    found = data.get("folders") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        return {}
    return {os.path.normpath(str(p)): v for p, v in found.items() if isinstance(v, dict) and os.path.isabs(str(p))}


def save(found: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(record_path(), {"version": 1, "folders": found})


# --- locked or open -----------------------------------------------------------------------------
def locked_test(mountinfo: str = "") -> Callable[[str], bool]:
    """Whether a path is an encrypted ZFS folder (or inside one) that is locked or being locked now.
    The record and the kernel's mounts are read once, for a whole list of shares; touches no drive."""
    found = folders()
    if not found:
        return lambda _path: False
    mounts = {src: os.path.normpath(mp) for mp, src in door_places.sources(mountinfo or folder_zfs.MOUNTINFO)}
    shut = [p for p, v in found.items() if v.get("closing") or mounts.get(str(v.get("dataset") or "")) != p]

    def locked(path: str) -> bool:
        norm = os.path.normpath(str(path or ""))
        return any(norm == s or norm.startswith(s + os.sep) for s in shut)

    return locked


def locked(path: str) -> bool:
    return locked_test()(path)


def people_in(info: dict[str, Any]) -> list[str] | None:
    people = info.get("people")
    return [str(p) for p in people] if isinstance(people, list) else None
