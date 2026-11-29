"""OpenZFS dataset space breakdown and per-dataset quota management.

Reads per-dataset space usage (live data vs. snapshots, available space, compression
ratio, compression algorithm, quota, mountpoint) on any ZFS host, and updates dataset
quotas through the host door (ADR 0006) on managed hosts (Kiboto OS, plain Linux).
"""

import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_DATASET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,254}$")
MIN_QUOTA_BYTES = 100 * 1024 * 1024  # 100 MiB floor when enabling a quota
MAX_QUOTA_BYTES = 1 << 60  # 1 EiB sanity ceiling


def _parse_int(val: str) -> int:
    text = (val or "").strip()
    if not text or text in ("-", "none"):
        return 0
    try:
        return max(0, int(text))
    except ValueError:
        return 0


def _parse_ratio(val: str) -> float:
    text = (val or "").strip().rstrip("xX")
    if not text or text == "-":
        return 1.0
    try:
        return round(max(0.0, float(text)), 2)
    except ValueError:
        return 1.0


def validate_dataset(pool_id: str, dataset: str) -> str:
    """Validates a ZFS dataset name belonging to `pool_id`."""
    pool_rules.pool_id(pool_id)
    ds = str(dataset or "").strip()
    if not ds or ds.startswith("-") or ds.endswith("/") or ".." in ds or "//" in ds:
        raise ValueError("Invalid ZFS dataset name.")
    if not _DATASET_RE.match(ds):
        raise ValueError("Invalid ZFS dataset name.")
    if ds != pool_id and not ds.startswith(pool_id + "/"):
        raise ValueError(f"Dataset must belong to pool {pool_id}.")
    return ds


def parse_datasets(raw: str, pool_id: str) -> list[dict[str, Any]]:
    """Parses `zfs list -Hp -o ... -r <pool>` output into structured dataset rows."""
    rows: list[dict[str, Any]] = []
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 9:
            continue
        name = parts[0].strip()
        if not name or (name != pool_id and not name.startswith(pool_id + "/")):
            continue
        mp = parts[8].strip()
        if mp in ("-", "none"):
            mp = ""
        rows.append(
            {
                "name": name,
                "short_name": name if name == pool_id else name[len(pool_id) + 1 :],
                "is_root": name == pool_id,
                "used_bytes": _parse_int(parts[1]),
                "avail_bytes": _parse_int(parts[2]),
                "data_bytes": _parse_int(parts[3]),
                "snapshot_bytes": _parse_int(parts[4]),
                "compress_ratio": _parse_ratio(parts[5]),
                "quota_bytes": _parse_int(parts[6]),
                "compression": parts[7].strip() or "off",
                "mountpoint": mp,
            }
        )
    return rows


def list_datasets_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Lists all datasets in a ZFS pool with space breakdown and quota settings."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run

    code, pout, perr = do(["zpool", "get", "-H", "-o", "value", "readonly", pool_id])
    if code != 0:
        raise LookupError((perr or pout or f"ZFS pool {pool_id} not found.").strip())
    ro_vals = [ln.strip() for ln in pout.splitlines() if ln.strip()]
    read_only = bool(ro_vals and ro_vals[0].lower() == "on")

    cols = "name,used,avail,usedbydataset,usedbysnapshots,compressratio,quota,compression,mountpoint"
    code2, dout, derr = do(["zfs", "list", "-Hp", "-o", cols, "-r", pool_id])
    if code2 != 0:
        raise RuntimeError((derr or dout or f"zfs list failed for {pool_id}").strip())

    datasets = parse_datasets(dout, pool_id)
    total_data = sum(d["data_bytes"] for d in datasets)
    total_snaps = sum(d["snapshot_bytes"] for d in datasets)
    root = next((d for d in datasets if d["is_root"]), datasets[0] if datasets else None)

    return {
        "pool_id": pool_id,
        "read_only": read_only,
        "dataset_count": len(datasets),
        "total_used_bytes": root["used_bytes"] if root else total_data + total_snaps,
        "total_avail_bytes": root["avail_bytes"] if root else 0,
        "total_data_bytes": total_data,
        "total_snapshot_bytes": total_snaps,
        "datasets": datasets,
    }


def set_quota_here(pool_id: str, dataset: str, quota_bytes: int, do: Run | None = None) -> dict[str, Any]:
    """Sets or clears (0 = unlimited) the ZFS quota on a dataset in `pool_id`."""
    ds = validate_dataset(pool_id, dataset)
    if isinstance(quota_bytes, bool) or not isinstance(quota_bytes, int):
        raise ValueError("Quota must be an integer byte count.")
    if quota_bytes < 0 or (0 < quota_bytes < MIN_QUOTA_BYTES) or quota_bytes > MAX_QUOTA_BYTES:
        raise ValueError("Quota must be 0 (unlimited) or at least 100 MiB.")

    do = do or machine_key.run
    current = list_datasets_here(pool_id, do=do)
    if current["read_only"]:
        raise ValueError("Allow changes to this pool before changing dataset quotas.")
    if not any(d["name"] == ds for d in current["datasets"]):
        raise LookupError(f"ZFS dataset {ds} not found.")

    qval = "none" if quota_bytes == 0 else str(quota_bytes)
    code, out, err = do(["zfs", "set", f"quota={qval}", ds])
    if code != 0:
        raise RuntimeError((err or out or f"zfs set quota failed for {ds}").strip())

    return list_datasets_here(pool_id, do=do)


# --- door-routed client functions --------------------------------------------------------------
def list_datasets(pool_id: str) -> dict[str, Any]:
    return list_datasets_here(pool_id)


def set_quota(pool_id: str, dataset: str, quota_bytes: int) -> dict[str, Any]:
    return door.via(
        "storage.zfs_dataset_quota",
        set_quota_here,
        pool_id=pool_id,
        dataset=dataset,
        quota_bytes=int(quota_bytes),
    )
