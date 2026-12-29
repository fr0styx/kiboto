"""Read-only estimate for a move of Kiboto OS. The host door chooses the source.

Count subvolumes a whole-system move copies. Do not count the old boot copies,
a pending replacement root, or temporary migration snapshots. A partial result
must never be mistaken for a disk size.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from collections.abc import Iterator

from backend import door, machine_key, runtime
from backend.fsutil import child_path
from backend.services import boot_environments

UNAVAILABLE = "Kiboto could not measure the system disk."
UNSUPPORTED = "This needs one unencrypted Kiboto OS system disk."


def _read(*args: str, timeout: int = 60) -> str:
    code, out, err = machine_key.run(list(args), timeout=timeout)
    if code or err:
        raise ValueError(UNAVAILABLE)
    return out


def _source() -> str:
    layout = boot_environments.detect_root_layout()
    source = str(layout.get("root_source") or "")
    if (
        layout.get("root_fs") != "btrfs"
        or layout.get("root_subvol") != "@rootfs"
        or layout.get("encrypted_root")
        or layout.get("mirrored")
        or not layout.get("menu_entries")
        or not re.fullmatch(r"/dev/(?:(?:[shv]d|xvd)[a-z]+[0-9]+|nvme[0-9]+n[0-9]+p[0-9]+|mmcblk[0-9]+p[0-9]+)", source)
    ):
        raise ValueError(UNSUPPORTED)
    output = _read("btrfs", "filesystem", "show", "--raw", "/")
    if not re.search(r"\bTotal devices 1\s", output) or re.findall(r"\bpath (\S+)", output) != [source]:
        raise ValueError(UNSUPPORTED)
    return source


@contextlib.contextmanager
def _top(source: str) -> Iterator[str]:
    # No recursive cleanup. Even when unmount fails, nothing in the mounted
    # filesystem can be removed by the cleanup path.
    at = tempfile.mkdtemp(prefix="kiboto-size-", dir="/run")
    try:
        _read("mount", "-t", "btrfs", "-o", "ro,subvolid=5,noatime,nodev,nosuid,noexec", source, at)
        try:
            yield at
        finally:
            _read("umount", at)
    finally:
        if not os.path.ismount(at):
            os.rmdir(at)


def _roots(text: str) -> list[str]:
    """A top-level subvolume's total already includes its descendants."""
    roots = set()
    parents = set()
    for line in text.splitlines():
        marker, sep, tail = line.partition(" path ")
        parts = tail.removeprefix("<FS_TREE>/").split("/")
        if not sep or not marker.startswith("ID ") or any(p in ("", ".", "..") for p in parts):
            raise ValueError(UNAVAILABLE)
        top = parts[0]
        if top in (".kiboto-move", boot_environments.STAGED) or top.startswith("@" + boot_environments.BOOT_ENV_PREFIX):
            continue
        if len(parts) != 1:
            parents.add(top)
        else:
            roots.add(top)
    if "@rootfs" not in roots or not parents <= roots:
        raise ValueError(UNAVAILABLE)
    return sorted(roots)


def _size(folder: str) -> int:
    roots = _roots(_read("btrfs", "subvolume", "list", folder))
    paths = [child_path(folder, name) for name in roots]
    if any(os.path.islink(path) or not os.path.isdir(path) for path in paths):
        raise ValueError(UNAVAILABLE)
    result = _read("btrfs", "filesystem", "du", "-s", "--raw", *paths, timeout=900)
    totals = re.findall(r"^[ \t]*(\d+)[ \t]+\d+[ \t]+\S+[ \t]+(.+)$", result, re.M)
    if sorted(path for _, path in totals) != sorted(paths):
        raise ValueError(UNAVAILABLE)
    total = sum(int(value) for value, _ in totals)
    if not total:
        raise ValueError(UNAVAILABLE)
    return total


def measure_here() -> dict[str, int]:
    if not runtime.is_root() or not runtime.managed_host():
        raise PermissionError(UNSUPPORTED)
    with _top(_source()) as folder:
        return {"bytes": _size(folder)}


def measure() -> dict[str, int]:
    return door.via("sysdisks.measure", measure_here)
