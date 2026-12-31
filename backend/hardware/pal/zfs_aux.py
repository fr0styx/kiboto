"""ZFS auxiliary VDEVs (Cache / L2ARC, Sync Write Log / SLOG, and Hot Spares) for managed pools.

Kiboto manages these through the host door (ADR 0006):
- Cache (L2ARC): fast SSD(s) accelerating repeated reads (`zpool add <pool> cache <drives...>`).
- Sync Write Log (SLOG): fast SSD (or 2-drive mirror) accelerating sync writes (`zpool add <pool> log [mirror] ...`).
- Hot Spare: standby drive for redundant (mirror/RAIDZ) pools (`zpool add <pool> spare <drive>`).
- Remove: safely detaches an auxiliary device (`zpool remove <pool> <target>`), strictly refusing data/special vdevs.
"""

import contextlib
import json
import os
import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.config import logger
from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import pool_rules

Run = Callable[[list[str]], tuple[int, str, str]]

VALID_ROLES = ("cache", "log", "spare")
_AUX_SECTIONS = {"cache": "cache", "logs": "log", "spares": "spare"}


def _whole_disk(path: str) -> str:
    return re.sub(r"-part\d+$", "", path)


def _disk_sizes(do: Run) -> dict[str, int]:
    code, out, _ = do(["lsblk", "-J", "-b", "-d", "-o", "PATH,SIZE"])
    if code != 0:
        return {}
    try:
        rows = json.loads(out or "{}").get("blockdevices") or []
    except ValueError:
        return {}
    sizes: dict[str, int] = {}
    for row in rows:
        path = str(row.get("path") or "")
        if path:
            sizes[os.path.realpath(path)] = int(row.get("size") or 0)
    return sizes


def _by_id_path(path: str) -> str:
    """Resolves a block device to a stable /dev/disk/by-id path when available."""
    by_id = "/dev/disk/by-id"
    if path.startswith(by_id + "/") or not os.path.isdir(by_id):
        return path
    target = os.path.realpath(path)
    candidates: list[str] = []
    with contextlib.suppress(OSError):
        for entry in os.listdir(by_id):
            if "-part" in entry:
                continue
            full = os.path.join(by_id, entry)
            if os.path.realpath(full) == target:
                candidates.append(entry)
    if not candidates:
        return path
    candidates.sort(key=lambda n: (not n.startswith("wwn-"), not n.startswith(("ata-", "nvme-", "scsi-")), n))
    return os.path.join(by_id, candidates[0])


def _zpool_status(pool_id: str, do: Run) -> str:
    pool_rules.pool_id(pool_id)
    code, out, err = do(["zpool", "status", "-P", pool_id])
    if code != 0:
        raise LookupError((err or out or f"ZFS pool {pool_id} not found.").strip())
    return out


def _is_readonly(pool_id: str, do: Run) -> bool:
    code, out, _ = do(["zpool", "get", "-H", "-o", "value", "readonly", pool_id])
    return code == 0 and out.strip().lower() == "on"


def _parse_aux_entries(status: str) -> tuple[list[dict[str, Any]], bool, list[dict[str, Any]]]:
    """Returns (aux_entries, data_is_redundant, data_leaves) from `zpool status -P`."""
    leaves, copies = dr.zfs_leaves(status)
    data_leaves = [lf for lf in leaves if lf["section"] == "data"]
    aux: list[dict[str, Any]] = []
    for lf in leaves:
        role = _AUX_SECTIONS.get(lf["section"])
        if not role:
            continue
        group = str(lf.get("group") or "")
        # Mirrored SLOG removes cleanly via its mirror group name in OpenZFS.
        remove_target = group if role == "log" and group.startswith("mirror-") else lf["name"]
        aux.append(
            {
                "role": role,
                "device": lf["name"],
                "group": group,
                "state": lf["state"],
                "remove_target": remove_target,
                "removable": True,
            }
        )
    return aux, copies, data_leaves


def plan_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Lists current ZFS auxiliary drives (cache, log, spare) and eligible empty drives."""
    do = do or machine_key.run
    status = _zpool_status(pool_id, do)
    aux, copies, data_leaves = _parse_aux_entries(status)
    sizes = _disk_sizes(do)
    min_spare_bytes = max((sizes.get(os.path.realpath(_whole_disk(lf["name"])), 0) for lf in data_leaves), default=0)
    readonly = _is_readonly(pool_id, do)
    free = [] if readonly else dr.free_drives(do)
    return {
        "pool_id": pool_id,
        "read_only": readonly,
        "can_add_spare": bool(copies) and not readonly,
        "min_spare_bytes": min_spare_bytes,
        "aux_vdevs": aux,
        "drives": free,
    }


def _friendly_zpool_aux_error(action: str, raw: str) -> str:
    """Maps raw `zpool add`/`zpool remove` stderr to a plain-English error message."""
    low = (raw or "").lower()
    if any(k in low for k in ("part of active pool", "potentially active", "in use", "busy")):
        return "That drive is busy or already in use by another pool."
    if "no such pool" in low:
        return "That storage pool could not be found."
    if any(k in low for k in ("no such device", "cannot open", "does not exist", "no such file")):
        return "That drive could not be found. Check that it is connected."
    if any(k in low for k in ("permission denied", "not permitted")):
        return "Permission was denied while updating the pool."
    if action == "remove" and any(k in low for k in ("cannot remove", "not supported", "out of space", "not enough")):
        return "That auxiliary drive cannot be removed right now (insufficient free space or unsupported layout)."
    verb = "add the auxiliary drive to" if action == "add" else "remove the auxiliary drive from"
    return f"Could not {verb} the pool. Check the system logs for details."


def add_here(pool_id: str, role: str, drives: list[str], do: Run | None = None) -> dict[str, Any]:
    """Adds one or more empty drives as a ZFS cache (L2ARC), log (SLOG), or hot spare."""
    do = do or machine_key.run
    role_l = str(role or "").strip().lower()
    if role_l not in VALID_ROLES:
        raise ValueError("Auxiliary drive role must be cache, log, or spare.")
    if not drives or len(set(drives)) != len(drives):
        raise ValueError("Choose one or more distinct empty drives.")
    if role_l == "spare" and len(drives) != 1:
        raise ValueError("Add one hot spare drive at a time.")
    if role_l == "log" and len(drives) not in (1, 2):
        raise ValueError("A write log (SLOG) takes one drive, or two drives for a mirrored log.")

    info = plan_here(pool_id, do=do)
    if info["read_only"]:
        raise ValueError("Allow changes to this pool before adding drives.")
    if role_l == "spare" and not info["can_add_spare"]:
        raise ValueError("Hot spares require a redundant pool (mirror or RAIDZ).")

    free_by_path = {d["path"]: d for d in info["drives"]}
    min_bytes = int(info["min_spare_bytes"]) if role_l == "spare" else 1
    chosen: list[str] = []
    for path in drives:
        entry = free_by_path.get(path)
        if not entry:
            raise ValueError(f"Drive {path} is not an empty unused drive.")
        if int(entry.get("size_bytes") or 0) < min_bytes:
            raise ValueError("A hot spare drive must be at least as large as the pool's largest data drive.")
        chosen.append(_by_id_path(path))

    cmd = ["zpool", "add", pool_id, role_l]
    if role_l == "log" and len(chosen) == 2:
        cmd.append("mirror")
    cmd.extend(chosen)
    code, out, err = do(cmd)
    if code != 0:
        raw = (err or out or "").strip()
        logger.warning("[ZFS] zpool add %s %s failed (rc=%d): %s", pool_id, role_l, code, raw)
        raise RuntimeError(_friendly_zpool_aux_error("add", raw))
    return {"status": "added", "pool_id": pool_id, "role": role_l, "drives": chosen}


def remove_here(pool_id: str, device: str, do: Run | None = None) -> dict[str, Any]:
    """Removes a cache, log, or hot spare device from a ZFS pool. Refuses data/special vdevs."""
    do = do or machine_key.run
    target = str(device or "").strip()
    if not target or target.startswith("-"):
        raise ValueError("Choose a valid auxiliary drive to remove.")
    status = _zpool_status(pool_id, do)
    if _is_readonly(pool_id, do):
        raise ValueError("Allow changes to this pool before removing drives.")
    aux, _, _ = _parse_aux_entries(status)
    match = next((a for a in aux if a["device"] == target or a["remove_target"] == target), None)
    if not match:
        raise ValueError("Only cache, log, and hot spare drives can be removed here.")
    rm_arg = match["remove_target"]
    code, out, err = do(["zpool", "remove", pool_id, rm_arg])
    if code != 0:
        raw = (err or out or "").strip()
        logger.warning("[ZFS] zpool remove %s %s failed (rc=%d): %s", pool_id, rm_arg, code, raw)
        raise RuntimeError(_friendly_zpool_aux_error("remove", raw))
    return {"status": "removed", "pool_id": pool_id, "role": match["role"], "device": rm_arg}


# --- door-routed client functions --------------------------------------------------------------
def plan(pool_id: str) -> dict[str, Any]:
    return door.via("storage.aux_plan", plan_here, pool_id=pool_id)


def add(pool_id: str, role: str, drives: list[str]) -> dict[str, Any]:
    return door.via("storage.aux_add", add_here, pool_id=pool_id, role=role, drives=list(drives))


def remove(pool_id: str, device: str) -> dict[str, Any]:
    return door.via("storage.aux_remove", remove_here, pool_id=pool_id, device=device)
