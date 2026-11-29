"""OpenZFS per-vdev and per-drive live I/O statistics (`zpool iostat -vHp <pool> 1 2`).

Read-only, on-demand inspection for any unlocked OpenZFS pool across Companion, plain Linux,
and Kiboto OS. Samples a 1-second live window alongside since-boot cumulative averages so
administrators can pinpoint hot vdevs, busy member drives, or SLOG/L2ARC activity.
Never polled on idle/page-load paths.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

_VDEV_GROUP_RE = re.compile(r"^(mirror|raidz\d*|draid\d*|replacing|spare)-\d+$")
_SECTION_MARKERS = {"logs": "logs", "cache": "cache", "spares": "spares", "special": "special", "dedup": "dedup"}


def _parse_int(tok: str) -> int:
    s = (tok or "").strip()
    if not s or s == "-":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _classify_row(name: str, pool_id: str, section: str) -> str:
    if name == pool_id:
        return "pool"
    if name in _SECTION_MARKERS:
        return _SECTION_MARKERS[name]
    if _VDEV_GROUP_RE.match(name):
        return "vdev"
    return section if section else "device"


def _parse_block(lines: list[str], pool_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    section = ""
    for line in lines:
        parts = line.split("\t")
        if len(parts) < 7:
            parts = line.split()
        if len(parts) < 7:
            continue
        name = parts[0].strip()
        if not name:
            continue
        if name in _SECTION_MARKERS:
            section = _SECTION_MARKERS[name]
            rows.append(
                {
                    "name": name,
                    "kind": section,
                    "alloc_bytes": _parse_int(parts[1]),
                    "free_bytes": _parse_int(parts[2]),
                    "read_iops": _parse_int(parts[3]),
                    "write_iops": _parse_int(parts[4]),
                    "read_bytes_per_sec": _parse_int(parts[5]),
                    "write_bytes_per_sec": _parse_int(parts[6]),
                }
            )
            continue
        kind = _classify_row(name, pool_id, section)
        if kind in ("pool", "vdev"):
            section = ""
        rows.append(
            {
                "name": name,
                "kind": kind,
                "alloc_bytes": _parse_int(parts[1]),
                "free_bytes": _parse_int(parts[2]),
                "read_iops": _parse_int(parts[3]),
                "write_iops": _parse_int(parts[4]),
                "read_bytes_per_sec": _parse_int(parts[5]),
                "write_bytes_per_sec": _parse_int(parts[6]),
            }
        )
    return rows


def parse_zpool_iostat(raw: str, pool_id: str) -> list[dict[str, Any]]:
    """Parses `zpool iostat -vHp <pool> 1 2` output, merging boot averages with live 1s sample."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        first = line.split("\t", 1)[0].split(None, 1)[0].strip()
        if first == pool_id and current:
            blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)

    if not blocks:
        return []

    boot_rows = _parse_block(blocks[0], pool_id)
    live_rows = _parse_block(blocks[-1], pool_id) if len(blocks) > 1 else boot_rows
    boot_by_name = {r["name"]: r for r in boot_rows}

    merged: list[dict[str, Any]] = []
    for row in live_rows:
        avg = boot_by_name.get(row["name"], {})
        merged.append(
            {
                **row,
                "avg_read_bytes_per_sec": int(avg.get("read_bytes_per_sec", 0)),
                "avg_write_bytes_per_sec": int(avg.get("write_bytes_per_sec", 0)),
            }
        )
    return merged


def get_iostat_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Samples 1-second live per-vdev and per-drive IOPS & bandwidth for an OpenZFS pool."""
    pool_rules.pool_id(pool_id)
    runner = do or machine_key.run

    code, out, err = runner(["zpool", "iostat", "-vHp", pool_id, "1", "2"])
    if code != 0:
        msg = (err or out or f"ZFS pool {pool_id} not found.").strip()
        if "no such pool" in msg.lower() or "cannot open" in msg.lower():
            raise LookupError(msg)
        raise RuntimeError(msg)

    vdevs = parse_zpool_iostat(out, pool_id)
    return {
        "pool_id": pool_id,
        "sample_seconds": 1,
        "vdev_count": len(vdevs),
        "vdevs": vdevs,
    }


def get_iostat(pool_id: str) -> dict[str, Any]:
    return get_iostat_here(pool_id)
