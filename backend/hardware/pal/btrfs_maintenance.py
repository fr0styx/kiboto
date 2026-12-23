"""Btrfs pool maintenance: space allocation breakdown, per-device I/O error stats, and safe balance.

Reads `btrfs filesystem usage -b`, `btrfs device stats`, and `btrfs balance status` through the
host door (ADR 0006), and starts or cancels background filtered balances (`-dusage=X -musage=X`
or `--full-balance`) to reclaim fragmented unallocated space and prevent Btrfs metadata ENOSPC.
"""

import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_CHUNK_RE = re.compile(
    r"^(Data|Metadata|System),([^:]+):\s*Size:(\d+),\s*Used:(\d+)\s*\(([\d.]+)%\)",
    re.MULTILINE,
)
_DEV_STAT_RE = re.compile(r"^\[([^\]]+)\]\.([a-z0-9_]+)\s+(\d+)\s*$", re.MULTILINE)


def _overall_bytes(raw: str, label: str) -> int:
    m = re.search(rf"^\s*{re.escape(label)}:\s+(\d+)", raw, re.MULTILINE)
    return int(m.group(1)) if m else 0


def _overall_float(raw: str, label: str) -> float:
    m = re.search(rf"^\s*{re.escape(label)}:\s+([\d.]+)", raw, re.MULTILINE)
    return float(m.group(1)) if m else 1.0


def parse_usage(raw: str) -> dict[str, Any]:
    """Parses `btrfs filesystem usage -b <mount>` into structured allocation metrics."""
    dev_size = _overall_bytes(raw, "Device size")
    allocated = _overall_bytes(raw, "Device allocated")
    unallocated = _overall_bytes(raw, "Device unallocated")
    used = _overall_bytes(raw, "Used")
    free_est = _overall_bytes(raw, "Free (estimated)")
    data_ratio = _overall_float(raw, "Data ratio")
    meta_ratio = _overall_float(raw, "Metadata ratio")

    chunks = [
        {
            "kind": m.group(1),
            "profile": m.group(2).strip(),
            "size_bytes": int(m.group(3)),
            "used_bytes": int(m.group(4)),
            "used_pct": float(m.group(5)),
        }
        for m in _CHUNK_RE.finditer(raw)
    ]

    unalloc_pct = round(unallocated * 100.0 / dev_size, 1) if dev_size > 0 else 0.0
    recommended = bool(dev_size > 0 and unalloc_pct < 15.0 and allocated > int(used * 1.5))
    return {
        "device_size_bytes": dev_size,
        "allocated_bytes": allocated,
        "unallocated_bytes": unallocated,
        "unallocated_pct": unalloc_pct,
        "used_bytes": used,
        "free_estimated_bytes": free_est,
        "data_ratio": data_ratio,
        "metadata_ratio": meta_ratio,
        "chunks": chunks,
        "balance_recommended": recommended,
    }


def parse_device_stats(raw: str) -> tuple[list[dict[str, Any]], int]:
    """Parses `btrfs device stats <mount>` into per-device I/O & corruption counters."""
    by_dev: dict[str, dict[str, Any]] = {}
    for m in _DEV_STAT_RE.finditer(raw):
        dev, key, val = m.group(1), m.group(2), int(m.group(3))
        row = by_dev.setdefault(
            dev,
            {
                "device": dev,
                "write_io_errs": 0,
                "read_io_errs": 0,
                "flush_io_errs": 0,
                "corruption_errs": 0,
                "generation_errs": 0,
                "total_errs": 0,
            },
        )
        if key in row:
            row[key] = val
            row["total_errs"] += val
    devices = list(by_dev.values())
    total_errors = sum(d["total_errs"] for d in devices)
    return devices, total_errors


def parse_balance_status(raw: str) -> dict[str, Any]:
    """Parses `btrfs balance status <mount>` output."""
    running = "is running" in raw
    paused = "is paused" in raw
    m = re.search(r"(\d+(?:\.\d+)?)% left", raw)
    pct = round(100.0 - float(m.group(1)), 1) if m else None
    return {"running": running, "paused": paused, "percent": pct}


def _resolve_btrfs_pool(pool_id: str) -> tuple[str, bool]:
    """Resolves a btrfs pool's mountpoint and read_only state."""
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    pool_rules.pool_id(pool_id)
    pool = GenericLinuxStorageAdapter().resolve_pool(pool_id)
    if str(getattr(pool, "fs_type", "") or "").lower() != "btrfs":
        raise ValueError(f"Pool {pool_id} is not a Btrfs pool.")
    mount = str(getattr(pool, "mountpoint", "") or "")
    if not mount or not mount.startswith("/"):
        raise ValueError(f"Pool {pool_id} is not mounted.")
    return mount, bool(getattr(pool, "read_only", False))


def mount_of(pool_id: str) -> str:
    """A Btrfs pool's mount point, looked up from its id (compression savings, later-compression)."""
    return _resolve_btrfs_pool(pool_id)[0]


def status_here(
    pool_id: str, do: Run | None = None, resolver: Callable[[str], tuple[str, bool]] | None = None
) -> dict[str, Any]:
    """Reads live Btrfs space allocation, device I/O error stats, and balance progress."""
    mount, read_only = (resolver or _resolve_btrfs_pool)(pool_id)
    do = do or machine_key.run

    c_u, u_out, u_err = do(["btrfs", "filesystem", "usage", "-b", mount])
    if c_u != 0:
        raise RuntimeError((u_err or u_out or "btrfs filesystem usage failed").strip())

    c_s, s_out, _ = do(["btrfs", "device", "stats", mount])
    devices, total_errors = parse_device_stats(s_out if c_s == 0 else "")

    _, b_out, _ = do(["btrfs", "balance", "status", mount])
    balance = parse_balance_status(b_out)

    return {
        "pool_id": pool_id,
        "mountpoint": mount,
        "read_only": read_only,
        **parse_usage(u_out),
        "devices": devices,
        "total_errors": total_errors,
        "balance": balance,
    }


def start_balance_here(
    pool_id: str,
    dusage: int = 50,
    musage: int = 50,
    full: bool = False,
    do: Run | None = None,
    resolver: Callable[[str], tuple[str, bool]] | None = None,
) -> dict[str, Any]:
    """Starts a background Btrfs balance (filtered by chunk usage % or full) on a mounted pool."""
    if not (0 <= int(dusage) <= 100 and 0 <= int(musage) <= 100):
        raise ValueError("Balance usage filters must be between 0 and 100%.")
    do = do or machine_key.run
    cur = status_here(pool_id, do=do, resolver=resolver)
    if cur["read_only"]:
        raise ValueError("Allow changes to this pool before running a Btrfs balance.")
    if cur["balance"]["running"]:
        raise ValueError("A Btrfs balance is already running on this pool.")

    mount = cur["mountpoint"]
    cmd = (
        ["btrfs", "balance", "start", "--bg", "--full-balance", mount]
        if full
        else ["btrfs", "balance", "start", "--bg", f"-dusage={int(dusage)}", f"-musage={int(musage)}", mount]
    )
    code, out, err = do(cmd)
    if code != 0:
        raise RuntimeError((err or out or "btrfs balance start failed").strip())
    updated = status_here(pool_id, do=do, resolver=resolver)
    return {"status": "started", **updated}


def cancel_balance_here(
    pool_id: str,
    do: Run | None = None,
    resolver: Callable[[str], tuple[str, bool]] | None = None,
) -> dict[str, Any]:
    """Cancels an active Btrfs balance on a mounted pool."""
    do = do or machine_key.run
    mount, read_only = (resolver or _resolve_btrfs_pool)(pool_id)
    if read_only:
        raise ValueError("Allow changes to this pool before cancelling a Btrfs balance.")
    code, out, err = do(["btrfs", "balance", "cancel", mount])
    if code != 0 and "not in progress" not in (err + out).lower():
        raise RuntimeError((err or out or "btrfs balance cancel failed").strip())
    updated = status_here(pool_id, do=do, resolver=resolver)
    return {"status": "cancelled", **updated}


# --- door-routed client functions --------------------------------------------------------------
def status(pool_id: str) -> dict[str, Any]:
    return door.via("storage.btrfs_status", status_here, pool_id=pool_id)


def start_balance(pool_id: str, dusage: int = 50, musage: int = 50, full: bool = False) -> dict[str, Any]:
    return door.via(
        "storage.btrfs_balance_start",
        start_balance_here,
        pool_id=pool_id,
        dusage=int(dusage),
        musage=int(musage),
        full=bool(full),
    )


def cancel_balance(pool_id: str) -> dict[str, Any]:
    return door.via("storage.btrfs_balance_cancel", cancel_balance_here, pool_id=pool_id)
