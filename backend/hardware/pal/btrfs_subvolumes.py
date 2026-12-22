"""Btrfs pool subvolumes, snapshots, and optional qgroup space usage explorer.

Read-only, on-demand inspection via `btrfs subvolume list` (through the host door on Kiboto OS,
ADR 0006) across Companion, plain Linux, and Kiboto OS. Never polled on idle/page-load paths.
"""

import os
import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_SUBVOL_RE = re.compile(
    r"^ID\s+(\d+)\s+gen\s+(\d+)\s+parent\s+(\d+)\s+top level\s+(\d+)\s+"
    r"parent_uuid\s+(\S+)\s+received_uuid\s+(\S+)\s+uuid\s+(\S+)\s+path\s+(.+)$"
)
_RO_ID_RE = re.compile(r"^ID\s+(\d+)\b")
_QGROUP_RE = re.compile(r"^0/(\d+)\s+(\d+)\s+(\d+)\b")


def parse_readonly_ids(raw: str) -> set[int]:
    """Parses `btrfs subvolume list -r <mount>` to identify read-only subvolume IDs."""
    ids: set[int] = set()
    for line in (raw or "").splitlines():
        m = _RO_ID_RE.match(line.strip())
        if m:
            ids.add(int(m.group(1)))
    return ids


def parse_qgroups(raw: str) -> dict[int, tuple[int, int]]:
    """Parses `btrfs qgroup show --raw <mount>` returning {subvol_id: (referenced, exclusive)}."""
    out: dict[int, tuple[int, int]] = {}
    for line in (raw or "").splitlines():
        m = _QGROUP_RE.match(line.strip())
        if m:
            out[int(m.group(1))] = (int(m.group(2)), int(m.group(3)))
    return out


def parse_subvolumes(
    raw: str,
    readonly_ids: set[int] | None = None,
    qgroups: dict[int, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Parses `btrfs subvolume list -p -u -q -R <mount>` into structured subvolume/snapshot rows."""
    ro = readonly_ids or set()
    qg = qgroups or {}
    items: list[dict[str, Any]] = []
    snap_count = 0
    ro_count = 0

    for line in (raw or "").splitlines():
        m = _SUBVOL_RE.match(line.strip())
        if not m:
            continue
        subvol_id = int(m.group(1))
        gen = int(m.group(2))
        parent_id = int(m.group(3))
        top_level = int(m.group(4))
        parent_uuid = "" if m.group(5) == "-" else m.group(5)
        received_uuid = "" if m.group(6) == "-" else m.group(6)
        uuid = "" if m.group(7) == "-" else m.group(7)
        path = m.group(8).strip()

        is_snapshot = bool(parent_uuid) or path.startswith("@snapshots/")
        is_ro = subvol_id in ro
        if is_snapshot:
            snap_count += 1
        if is_ro:
            ro_count += 1

        ref_bytes, excl_bytes = qg.get(subvol_id, (None, None))
        items.append(
            {
                "id": subvol_id,
                "gen": gen,
                "parent_id": parent_id,
                "top_level": top_level,
                "path": path,
                "uuid": uuid,
                "parent_uuid": parent_uuid,
                "received_uuid": received_uuid,
                "is_snapshot": is_snapshot,
                "read_only": is_ro,
                "referenced_bytes": ref_bytes,
                "exclusive_bytes": excl_bytes,
            }
        )

    items.sort(key=lambda item: (1 if item["is_snapshot"] else 0, item["path"]))
    total = len(items)
    return {
        "total_count": total,
        "subvolume_count": total - snap_count,
        "snapshot_count": snap_count,
        "readonly_count": ro_count,
        "quotas_enabled": bool(qg),
        "subvolumes": items,
    }


def _resolve_btrfs_mount(pool_id: str) -> str:
    """Resolves a mounted Btrfs pool's mountpoint."""
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    pool_rules.pool_id(pool_id)
    pool = GenericLinuxStorageAdapter().resolve_pool(pool_id)
    if str(getattr(pool, "fs_type", "") or "").lower() != "btrfs":
        raise ValueError(f"Pool {pool_id} is not a Btrfs pool.")
    mount = str(getattr(pool, "mountpoint", "") or "")
    if not mount or not mount.startswith("/"):
        raise ValueError(f"Pool {pool_id} is not mounted.")
    return mount


def list_subvolumes_here(
    pool_id: str,
    do: Run | None = None,
    resolver: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Reads live Btrfs subvolumes, snapshots, and optional qgroup space for a mounted pool."""
    mount = (resolver or _resolve_btrfs_mount)(pool_id)
    do = do or machine_key.run

    code, out, err = do(["btrfs", "subvolume", "list", "-p", "-u", "-q", "-R", mount])
    if code != 0:
        raise RuntimeError((err or out or "btrfs subvolume list failed").strip())

    c_ro, ro_out, _ = do(["btrfs", "subvolume", "list", "-r", mount])
    ro_ids = parse_readonly_ids(ro_out if c_ro == 0 else "")

    c_q, q_out, _ = do(["btrfs", "qgroup", "show", "--raw", mount])
    qgroups = parse_qgroups(q_out if c_q == 0 else "")

    parsed = parse_subvolumes(out, readonly_ids=ro_ids, qgroups=qgroups)
    return {"pool_id": pool_id, "mountpoint": mount, **parsed}


def list_subvolumes(pool_id: str) -> dict[str, Any]:
    pool_rules.pool_id(pool_id)
    return door.via(
        "storage.btrfs_subvolumes",
        list_subvolumes_here,
        pool_id=pool_id,
    )


TOP_LEVEL = 5  # the pool's own top subvolume: its files sit right below the mountpoint
FIRST_INODE = 256  # btrfs numbers a subvolume's files from here (256 is its top folder)
LAST_ID = 2**63 - 1
MAX_PATHS = 20  # a file with more hard links than this is named by its first ones


def _checked_numbers(root: int, inode: int) -> tuple[int, int]:
    """A subvolume id and an inode number as a kernel read error gives them, or ValueError."""
    if type(root) is not int or type(inode) is not int:
        raise ValueError("root and inode must be whole numbers")
    if root != TOP_LEVEL and not FIRST_INODE <= root <= LAST_ID:
        raise ValueError("root must be a subvolume's id")
    if not FIRST_INODE <= inode <= LAST_ID:
        raise ValueError("inode must be a file's number")
    return root, inode


def inode_paths_here(
    pool_id: str,
    root: int,
    inode: int,
    do: Run | None = None,
    resolver: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """The paths of one file of a mounted Btrfs pool, named by its subvolume id and inode number: all
    a read error outside a check (or a check that could not name it) gives (feat-btrfs-path). Asking
    btrfs for the names (`inspect-internal inode-resolve`, its INO_PATHS ioctl) needs root; nothing is
    changed. The mountpoint is the live pool's and the subvolume's place the pool's own list (never
    a path the caller sends); only paths inside the pool come back, at most MAX_PATHS. {"paths": []}
    when the subvolume or the file is not there (deleted since)."""
    pool_rules.pool_id(pool_id)
    root, inode = _checked_numbers(root, inode)
    mount = os.path.normpath((resolver or _resolve_btrfs_mount)(pool_id))
    do = do or machine_key.run
    base = mount
    if root != TOP_LEVEL:
        code, out, err = do(["btrfs", "subvolume", "list", "-p", "-u", "-q", "-R", mount])
        if code != 0:
            raise RuntimeError((err or out or "btrfs subvolume list failed").strip())
        rel = next((r["path"] for r in parse_subvolumes(out)["subvolumes"] if r["id"] == root), None)
        if rel is None:
            return {"pool_id": pool_id, "paths": []}
        base = os.path.normpath(os.path.join(mount, rel))
        if not base.startswith(mount + os.sep) or ".." in rel.split("/"):
            return {"pool_id": pool_id, "paths": []}
    code, out, _err = do(["btrfs", "inspect-internal", "inode-resolve", str(inode), base])
    if code != 0:  # the file is gone (ENOENT), or the subvolume is not reachable from the mountpoint
        return {"pool_id": pool_id, "paths": []}
    paths: list[str] = []
    for line in (out or "").splitlines():
        path = os.path.normpath(line.strip()) if line.strip().startswith("/") else ""
        if path.startswith(mount + os.sep) and path not in paths and "\0" not in path:
            paths.append(path)
    return {"pool_id": pool_id, "paths": paths[:MAX_PATHS]}


def inode_paths(pool_id: str, root: int, inode: int) -> dict[str, Any]:
    """inode_paths_here, through the host door where Kiboto has no root (Kiboto OS)."""
    pool_rules.pool_id(pool_id)
    root, inode = _checked_numbers(root, inode)
    return door.via("storage.btrfs_inode_paths", inode_paths_here, pool_id=pool_id, root=root, inode=inode)
