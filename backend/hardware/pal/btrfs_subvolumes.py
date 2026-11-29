"""Btrfs pool subvolumes, snapshots, and optional qgroup space usage explorer.

Read-only, on-demand inspection via `btrfs subvolume list` (through the host door on Kiboto OS,
ADR 0006) across Companion, plain Linux, and Kiboto OS. Never polled on idle/page-load paths.
"""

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
