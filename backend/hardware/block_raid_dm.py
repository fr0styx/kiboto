"""Read-only Linux MDADM software RAID (`/proc/mdstat`) & Device-Mapper/LUKS inspector.

Reads `/proc/mdstat` and `/sys/block/dm-*/dm/{name,uuid}` directly without subprocesses or
waking drives so administrators on Companion Linux, Unraid, Proxmox, or Kiboto OS can inspect
MD RAID sync/degraded health and active LUKS/LVM/dm-crypt mapper volumes at a glance.
"""

from __future__ import annotations

import contextlib
import os
import re
from typing import Any

from backend.fsutil import resolve_within

_ARRAY_RE = re.compile(r"^(md\d+)\s*:\s*(\S+)\s+(\S+)\s*(.*)$")
_STATE_RE = re.compile(r"\[(\d+)/(\d+)\]\s+\[([U_]+)\]")
_SYNC_RE = re.compile(r"(recovery|resync|reshape|check)\s*=\s*([0-9.]+%)")


def _read_text(root: str, rel: str, limit: int = 16384) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit).strip()
    return ""


def parse_mdstat(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/mdstat` into structured software RAID array status rows."""
    arrays: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.startswith("Personalities") or s.startswith("unused devices"):
            continue
        m = _ARRAY_RE.match(s)
        if m:
            if cur is not None:
                arrays.append(cur)
            members = [tok.split("[")[0] for tok in m.group(4).split() if "[" in tok]
            cur = {
                "array": m.group(1),
                "state": m.group(2),
                "level": m.group(3),
                "members": members,
                "active_devices": len(members),
                "raid_devices": len(members),
                "health_map": "",
                "degraded": False,
                "sync_action": "",
                "sync_pct": "",
            }
            continue
        if cur is None:
            continue
        ms = _STATE_RE.search(s)
        if ms:
            cur["raid_devices"] = int(ms.group(1))
            cur["active_devices"] = int(ms.group(2))
            cur["health_map"] = ms.group(3)
            cur["degraded"] = "_" in ms.group(3) or cur["active_devices"] < cur["raid_devices"]
        mp = _SYNC_RE.search(s)
        if mp:
            cur["sync_action"] = mp.group(1)
            cur["sync_pct"] = mp.group(2)

    if cur is not None:
        arrays.append(cur)
    return arrays


def _scan_dm_volumes(sys_block: str) -> list[dict[str, str]]:
    real_root = os.path.realpath(sys_block)
    if not os.path.isdir(real_root):
        return []
    vols: list[dict[str, str]] = []
    try:
        names = sorted(os.listdir(real_root))
    except OSError:
        names = []
    for entry in names:
        if not entry.startswith("dm-"):
            continue
        dm_name = _read_text(real_root, f"{entry}/dm/name", limit=256)
        dm_uuid = _read_text(real_root, f"{entry}/dm/uuid", limit=256)
        if not dm_name and not dm_uuid:
            continue
        kind = "dm"
        low_u = dm_uuid.lower()
        if low_u.startswith("crypt-"):
            kind = "luks"
        elif low_u.startswith("lvm-"):
            kind = "lvm"
        elif low_u.startswith("mpath-"):
            kind = "multipath"
        vols.append({"device": entry[:24], "name": dm_name[:80], "kind": kind})
    return vols[:64]


def collect(proc_root: str = "/proc", sys_block: str = "/sys/block") -> dict[str, Any]:
    """Reads Linux MDADM RAID arrays and Device-Mapper/LUKS/LVM volumes without waking disks."""
    md_raw = _read_text(proc_root, "mdstat")
    dm_vols = _scan_dm_volumes(sys_block)
    if not md_raw and not dm_vols and not os.path.isdir(os.path.realpath(sys_block)):
        return {"available": False, "degraded_count": 0, "md_arrays": [], "dm_volumes": []}

    md_arrays = parse_mdstat(md_raw)
    degraded_count = sum(1 for a in md_arrays if a["degraded"])
    return {
        "available": True,
        "degraded_count": degraded_count,
        "md_arrays": md_arrays,
        "dm_volumes": dm_vols,
    }
