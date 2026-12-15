"""OpenZFS pool-wide snapshot explorer, hold/release protection, and space reclaim.

Lists all ZFS snapshots across every dataset in an OpenZFS pool (`zfs list -Hp -t snapshot`),
reporting unique reclaimable bytes (`used`), total referenced bytes, creation timestamp, and
user hold count (`userrefs`). On managed hosts (Kiboto OS, plain Linux), lets administrators
place or release a `kiboto-keep` hold (`zfs hold` / `zfs release`) so important snapshots
cannot be accidentally pruned, or destroy unheld snapshots through the host door (ADR 0006).
"""

import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

HOLD_TAG = "kiboto-keep"
_SNAP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,200}@[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def _parse_int(val: str) -> int:
    text = (val or "").strip()
    if not text or text in ("-", "none"):
        return 0
    try:
        return max(0, int(text))
    except ValueError:
        return 0


def validate_snapshot(pool_id: str, snapshot: str) -> str:
    """Validates a full ZFS snapshot name (`<pool>[/<dataset>]@<snap>`) belonging to `pool_id`."""
    pool_rules.pool_id(pool_id)
    snap = str(snapshot or "").strip()
    if not snap or snap.startswith("-") or ".." in snap or "//" in snap:
        raise ValueError("Invalid ZFS snapshot name.")
    if not _SNAP_RE.fullmatch(snap):
        raise ValueError("Invalid ZFS snapshot name.")
    dataset, _, _ = snap.partition("@")
    if dataset != pool_id and not dataset.startswith(pool_id + "/"):
        raise ValueError(f"Snapshot must belong to pool {pool_id}.")
    return snap


def parse_snapshots(raw: str, pool_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """Parses `zfs list -Hp -t snapshot -o name,used,referenced,creation,userrefs -r <pool>`."""
    cap = max(1, min(500, int(limit)))
    rows: list[dict[str, Any]] = []
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        name = parts[0].strip()
        if "@" not in name:
            continue
        dataset, _, snap_name = name.partition("@")
        if dataset != pool_id and not dataset.startswith(pool_id + "/"):
            continue
        holds = _parse_int(parts[4])
        rows.append(
            {
                "name": name,
                "dataset": dataset,
                "snapshot": snap_name,
                "used_bytes": _parse_int(parts[1]),
                "referenced_bytes": _parse_int(parts[2]),
                "created_epoch": _parse_int(parts[3]),
                "holds": holds,
                "held": holds > 0,
            }
        )
    rows.sort(key=lambda r: (r["created_epoch"], r["name"]), reverse=True)
    return rows[:cap]


def list_snapshots_here(pool_id: str, limit: int = 200, do: Run | None = None) -> dict[str, Any]:
    """Lists ZFS snapshots across a pool with reclaimable bytes and hold status."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run

    code, pout, perr = do(["zpool", "get", "-H", "-o", "value", "readonly", pool_id])
    if code != 0:
        raise LookupError((perr or pout or f"ZFS pool {pool_id} not found.").strip())
    ro_vals = [ln.strip() for ln in pout.splitlines() if ln.strip()]
    read_only = bool(ro_vals and ro_vals[0].lower() == "on")

    cols = "name,used,referenced,creation,userrefs"
    code2, sout, serr = do(["zfs", "list", "-Hp", "-t", "snapshot", "-o", cols, "-r", pool_id])
    if code2 != 0:
        raise RuntimeError((serr or sout or f"zfs list snapshots failed for {pool_id}").strip())

    snaps = parse_snapshots(sout, pool_id, limit=limit)
    return {
        "pool_id": pool_id,
        "read_only": read_only,
        "snapshot_count": len(snaps),
        "held_count": sum(1 for s in snaps if s["held"]),
        "total_used_bytes": sum(s["used_bytes"] for s in snaps),
        "snapshots": snaps,
    }


def set_hold_here(pool_id: str, snapshot: str, hold: bool, do: Run | None = None) -> dict[str, Any]:
    """Places or releases a `kiboto-keep` ZFS hold on a verified snapshot."""
    snap = validate_snapshot(pool_id, snapshot)
    do = do or machine_key.run
    cur = list_snapshots_here(pool_id, limit=500, do=do)
    if cur["read_only"]:
        raise ValueError("Allow changes to this pool before changing snapshot holds.")
    if not any(s["name"] == snap for s in cur["snapshots"]):
        raise LookupError(f"ZFS snapshot {snap} not found.")

    action = "hold" if hold else "release"
    code, out, err = do(["zfs", action, HOLD_TAG, snap])
    if code != 0:
        msg = (err or out or f"zfs {action} failed").strip()
        # Idempotent if already held/not held
        if not ((hold and "tag already exists" in msg.lower()) or (not hold and "no such tag" in msg.lower())):
            raise RuntimeError(msg)
    return list_snapshots_here(pool_id, do=do)


def destroy_snapshot_here(pool_id: str, snapshot: str, do: Run | None = None) -> dict[str, Any]:
    """Destroys an unheld ZFS snapshot in `pool_id`."""
    snap = validate_snapshot(pool_id, snapshot)
    do = do or machine_key.run
    cur = list_snapshots_here(pool_id, limit=500, do=do)
    if cur["read_only"]:
        raise ValueError("Allow changes to this pool before deleting snapshots.")
    found = next((s for s in cur["snapshots"] if s["name"] == snap), None)
    if not found:
        raise LookupError(f"ZFS snapshot {snap} not found.")
    ends = lock_ends(pool_id, snap)
    if ends:  # a time-locked or protected snapshot: this list never deletes it, whatever its holds say
        from backend.hardware.pal import worm_locks

        raise ValueError(worm_locks.locked_text(snap, ends))
    if found["held"]:
        raise ValueError("Release the hold on this snapshot before deleting it.")

    code, out, err = do(["zfs", "destroy", snap])
    if code != 0:
        raise RuntimeError((err or out or f"zfs destroy failed for {snap}").strip())
    return list_snapshots_here(pool_id, do=do)


def lock_ends(pool_id: str, snapshot: str) -> float:
    """When the lock Kiboto keeps on this snapshot ends (0 when none runs), read as delete_snapshot
    reads it: a lock whose ZFS hold was never placed is still a lock (mkt-h)."""
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    return GenericLinuxStorageAdapter().zfs_lock_ends(pool_id, snapshot)


def list_snapshots(pool_id: str, limit: int = 200) -> dict[str, Any]:
    return list_snapshots_here(pool_id, limit=limit)


def set_hold(pool_id: str, snapshot: str, hold: bool) -> dict[str, Any]:
    snap = validate_snapshot(pool_id, snapshot)
    return door.via("storage.zfs_snapshot_hold", set_hold_here, pool_id=pool_id, snapshot=snap, hold=bool(hold))


def destroy_snapshot(pool_id: str, snapshot: str) -> dict[str, Any]:
    snap = validate_snapshot(pool_id, snapshot)
    return door.via("storage.zfs_snapshot_destroy", destroy_snapshot_here, pool_id=pool_id, snapshot=snap)
