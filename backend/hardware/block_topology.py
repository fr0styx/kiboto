"""Read-only Linux block device, partition table, and filesystem topology tree (`lsblk -J`).

Reads pure sysfs/udev metadata via `lsblk -J -b` (never issues SMART or raw media I/O, so
sleeping HDDs remain asleep). Useful for inspecting disks, partitions, filesystems, UUIDs,
mountpoints, LVM/mdraid/LUKS layers, and leftover signatures before creating or importing pools.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key

Run = Callable[[list[str]], tuple[int, str, str]]

_LSBLK_COLS = "NAME,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINT,MODEL,SERIAL,TRAN,ROTA,PKNAME"
_SKIP_TYPES = {"loop", "ram", "zram"}


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _clean_int(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _normalize_node(node: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    raw_children = node.get("children")
    children: list[dict[str, Any]] = []
    if isinstance(raw_children, list) and depth < 6:
        for ch in raw_children:
            if isinstance(ch, dict):
                children.append(_normalize_node(ch, depth + 1))

    rota = node.get("rota")
    is_rotational = bool(rota) if isinstance(rota, bool) else str(rota or "").strip() in ("1", "true", "True")
    return {
        "name": _clean_str(node.get("name")),
        "type": _clean_str(node.get("type")),
        "size_bytes": _clean_int(node.get("size")),
        "fstype": _clean_str(node.get("fstype")),
        "label": _clean_str(node.get("label")),
        "uuid": _clean_str(node.get("uuid")),
        "mountpoint": _clean_str(node.get("mountpoint")),
        "model": _clean_str(node.get("model")),
        "serial": _clean_str(node.get("serial")),
        "transport": _clean_str(node.get("tran")),
        "rotational": is_rotational,
        "parent": _clean_str(node.get("pkname")),
        "children": children,
    }


def _count_partitions(nodes: list[dict[str, Any]]) -> int:
    total = 0
    for n in nodes:
        if n["type"] in ("part", "lvm", "crypt", "raid0", "raid1", "raid5", "raid6", "raid10"):
            total += 1
        total += _count_partitions(n.get("children") or [])
    return total


def parse_lsblk_json(raw: str, include_virtual: bool = False) -> dict[str, Any]:
    """Parses `lsblk -J -b -o ...` JSON output into a clean device/partition hierarchy."""
    text = (raw or "").strip()
    if not text:
        return {"disk_count": 0, "partition_count": 0, "devices": []}
    try:
        data = json.loads(text)
    except ValueError:
        return {"disk_count": 0, "partition_count": 0, "devices": []}
    raw_devs = data.get("blockdevices") if isinstance(data, dict) else None
    if not isinstance(raw_devs, list):
        return {"disk_count": 0, "partition_count": 0, "devices": []}

    devices: list[dict[str, Any]] = []
    for entry in raw_devs:
        if not isinstance(entry, dict):
            continue
        dtype = _clean_str(entry.get("type")).lower()
        if not include_virtual and dtype in _SKIP_TYPES:
            continue
        devices.append(_normalize_node(entry))

    disk_count = sum(1 for d in devices if d["type"] == "disk")
    partition_count = _count_partitions(devices)
    return {
        "disk_count": disk_count,
        "partition_count": partition_count,
        "devices": devices,
    }


def get_topology_here(include_virtual: bool = False, do: Run | None = None) -> dict[str, Any]:
    """Reads the local block device & partition table topology via `lsblk -J -b`."""
    if do is None and shutil.which("lsblk") is None:
        return {"available": False, "disk_count": 0, "partition_count": 0, "devices": []}

    runner = do or machine_key.run
    code, out, err = runner(["lsblk", "-J", "-b", "-o", _LSBLK_COLS])
    if code != 0:
        raise RuntimeError((err or out or "lsblk failed").strip())

    parsed = parse_lsblk_json(out, include_virtual=include_virtual)
    return {"available": True, **parsed}


def get_topology(include_virtual: bool = False) -> dict[str, Any]:
    return door.via(
        "storage.block_topology",
        get_topology_here,
        include_virtual=bool(include_virtual),
    )
