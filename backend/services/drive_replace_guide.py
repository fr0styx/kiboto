"""What "Replace this drive" shows for one drive: which bay it is in, which pool it belongs to and
what that pool's copies mean for the files right now, whether an empty drive is there to take its
place, and the replacement under way. The steps themselves are the ones Kiboto already has: where
Kiboto runs the pools, the pool's own "Replace a drive" (drive_replace.plan, through the host door
where it runs); beside Unraid, TrueNAS and the like, that system's steps (the page's drive guide).

Only records are read (the pool list, the bay map, the last verdict): no drive is woken."""

import time
from typing import Any

from backend.config import logger
from backend.services import drive_check, drive_write_pass
from backend.state import Z_STATE

# how many drives each layout can lose and keep every file (a ZFS mirror counted as two-way: the
# pool list does not say how wide each mirror is, so this errs on the careful side)
CAN_LOSE = {
    "mirror": 1,
    "raid1": 1,
    "raid1c3": 2,
    "raid1c4": 3,
    "raid10": 1,
    "raid4": 1,
    "raid5": 1,
    "raid6": 2,
    "raidz1": 1,
    "raidz2": 2,
    "raidz3": 3,
}
FINE = {"OK", "ONLINE", "STANDBY", "HEALTHY", "ACTIVE", "ACTIVE SYNC", ""}


def can_lose(pool: Any) -> int:
    """How many of the pool's drives can fail at once with every file kept (0: no copy)."""
    profile = str(getattr(pool, "fs_profile", "") or "").lower()
    kind = str(getattr(pool, "pool_type", "") or "").lower()
    if profile.startswith("parity-"):  # an Unraid array with 1 or 2 parity drives
        return int(profile.removeprefix("parity-") or 0) if profile.removeprefix("parity-").isdigit() else 0
    if kind == "md_raid1" or (kind.startswith("md_") and profile == "raid1"):
        return max(0, len(getattr(pool, "members", None) or []) - 1)  # every member is a full copy
    parts = [p for p in profile.split("+") if p]
    if not parts:
        return 0
    return min(CAN_LOSE.get(p, 0) for p in parts)


def missing(pool: Any) -> int:
    """The pool's drives that are gone or failed now."""
    return sum(1 for m in getattr(pool, "members", None) or [] if str(getattr(m, "status", "")).upper() not in FINE)


def redundancy(pool: Any | None) -> dict[str, Any]:
    """What the pool's copies mean for the files now, as a sentence key and its numbers."""
    if pool is None:
        return {"key": "no_pool", "can_lose": 0, "params": {}}
    tolerance, gone = can_lose(pool), missing(pool)
    left = tolerance - gone
    if tolerance == 0:
        key = "no_copy"
    elif left <= 0:
        key = "none_left"
    elif left == 1:
        key = "one_left"
    else:
        key = "more_left"
    return {"key": key, "can_lose": max(0, left), "params": {"n": max(0, left), "missing": gone}}


def pool_of(dev: str, pools: list[Any]) -> Any | None:
    names = set(drive_check.parts(dev))
    for pool in pools:
        for member in getattr(pool, "members", None) or []:
            if str(getattr(member, "device", "")).removeprefix("/dev/") in names:
                return pool
    return None


def others(name: str, pool: Any | None) -> list[dict[str, Any]]:
    """The pool's other drives with their last verdict and bay ("check the others" before a swap):
    only records, a sleeping drive is not read."""
    if pool is None:
        return []
    members = {str(getattr(m, "device", "")).removeprefix("/dev/") for m in getattr(pool, "members", None) or []}
    verdicts = Z_STATE.smart.snapshot("verdicts")
    out = []
    for d in drive_check.drives():
        dev = d["dev"]
        if dev == name or not members & set(drive_check.parts(dev)):
            continue
        out.append({"dev": dev, "verdict": (verdicts.get(dev) or {}).get("verdict", "unknown"), "bay": bay_of(dev)})
    return out


def bay_of(dev: str) -> dict[str, Any] | None:
    """The bay (or M.2 slot) the drive is in, as the bay picture shows it; None when unknown."""
    from backend.hardware.chassis import ChassisEngine

    try:
        status = ChassisEngine.get_chassis_status()
    except (OSError, RuntimeError, ValueError, KeyError):
        logger.debug("[DriveGuide] the bay map could not be read", exc_info=True)
        return None
    for bay in status.get("bays") or []:
        if (bay.get("disk") or {}).get("dev") == dev:
            return {
                "kind": "bay",
                "slot": bay["slot_index"],
                "label": bay.get("custom_label") or "",
                "mapped": bool(bay.get("mapped")),
            }
    for slot in status.get("nvme_slots") or []:
        if (slot.get("disk") or {}).get("dev") == dev:
            return {"kind": "m2", "slot": slot["slot_index"], "label": "", "mapped": True}
    return None


def replaceable(pool: Any, caps: Any) -> bool:
    """The pool's own tool rebuilds onto a new drive from the app (the Storage page's rule)."""
    return bool(
        caps.can_destroy_pools
        and not caps.is_observer_mode
        and (pool.fs_type in ("zfs", "btrfs") or str(getattr(pool, "pool_type", "") or "").startswith("md_"))
        and not pool.read_only
    )


def pool_row(pool: Any) -> dict[str, Any]:
    return {
        "id": pool.id,
        "name": pool.name,
        "fs": pool.fs_type,
        "profile": pool.fs_profile or "",
        "status": pool.status,
        "members": len(pool.members or []),
        "missing": missing(pool),
    }


def _spares(adapter: Any, pool: Any, replaceable: bool, dev: str, size: int) -> tuple[list[dict], dict, int]:
    """Empty drives that could take its place, the replacement running now, and drives that hold
    something but that nothing uses (to erase first)."""
    from backend.hardware.pal.base import PlatformCapabilityError

    if pool is not None and replaceable:
        try:
            plan = adapter.replace_plan(pool.id)
            return list(plan.get("drives") or []), dict(plan.get("progress") or {}), len(plan.get("used") or [])
        except (OSError, RuntimeError, ValueError, LookupError, PlatformCapabilityError):
            logger.debug("[DriveGuide] the replace plan of %s could not be read", pool.id, exc_info=True)
    idents = drive_write_pass.identities()
    free = [
        {**c, **{k: (idents.get(c["dev"]) or {}).get(k, "") for k in ("serial", "model")}}
        for c in drive_check.candidates()
        if c["free"] and c["dev"] != dev and c["size_bytes"] >= size
    ]
    return free, {"running": False, "percent": None}, 0


def build(dev: str) -> dict[str, Any]:
    """Everything the replacement guide shows for this drive. LookupError: no such drive."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import edition_features

    name = drive_check.kernel_name(dev)
    if name is None:
        raise LookupError("That drive is not there.")
    size = drive_check.size_bytes(name)
    ident = drive_write_pass.identity(name)
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    pool = pool_of(name, adapter.list_pools())
    can_replace = pool is not None and replaceable(pool, caps)
    spares, progress, used = _spares(adapter, pool, can_replace, name, size)
    return {
        "dev": name,
        "serial": ident.get("serial", ""),
        "model": ident.get("model", ""),
        "size_bytes": size,
        "verdict": (Z_STATE.smart.snapshot("verdicts").get(name) or {}).get("verdict", "unknown"),
        "system": drive_check.in_use(name) == "os",
        "bay": bay_of(name),
        "platform": caps.platform.value,
        "managed": bool(caps.can_destroy_pools and not caps.is_observer_mode),
        "pool": pool_row(pool) if pool is not None else None,
        "replaceable": can_replace,
        "redundancy": redundancy(pool),
        "others": others(name, pool),
        "spares": spares,
        "used_drives": used,
        "progress": progress,
        "edition": edition_features.state("drive_replace"),
        "checked_at": time.time(),  # the guide watches for drives that come in after this (arrivals)
    }


ARRIVAL_READ_MAX_AGE = 6 * 3600  # a new drive's health is read once; later looks reuse that reading


def arrivals(since: float) -> list[dict[str, Any]]:
    """The drives that came into the box after `since` (server time, the guide's checked_at): the
    guide's last step, "check the new drive", done by itself. Each comes with its identity and its
    health, read once and only while it is awake; a sleeping or unanswering drive is left alone."""
    from backend.hardware import disks
    from backend.services import drive_registry

    present = []
    for d in disks._discover_disks():
        name = str(d.get("dev") or "")
        ident = drive_write_pass.identity(name) if name else {}
        serial = str(d.get("serial") or ident.get("serial") or "").strip()
        if name and serial:
            present.append({"dev": name, "serial": serial, "model": d.get("model") or ident.get("model") or ""})
    drive_registry.note_present(present)  # a drive never seen before is first seen now
    out = []
    for d in present:
        when = drive_registry.first_seen(d["serial"])
        if when is None or when < since:
            continue
        out.append({**d, "size_bytes": drive_check.size_bytes(d["dev"]), **_arrived_health(d["dev"])})
    return out


def _arrived_health(name: str) -> dict[str, Any]:
    """{asleep, health}: the drive's Drive Health verdict, read only when the probe says it is awake
    (an unknown answer counts as asleep: it is not read)."""
    from backend.hardware import disks, power_state

    if power_state.asleep(power_state.probe(name), power_state.DEFER):
        return {"asleep": True, "health": None}
    detail = disks.read_smart_detail(name, False, ARRIVAL_READ_MAX_AGE)
    dh = detail.get("drive_health") or {}
    if detail.get("error") or detail.get("is_standby") or not dh:
        return {"asleep": bool(detail.get("is_standby")), "health": None}
    return {
        "asleep": False,
        "health": {"verdict": dh.get("verdict"), "label_key": dh.get("label_key"), "score": dh.get("score")},
    }
