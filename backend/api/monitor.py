"""System Monitor API: unified zero-wake live telemetry snapshot for the built-in Monitor app.

Admits adults and admins (`system:view`); excludes kids and guests. Never wakes sleeping
drives: all disk I/O, ZFS ARC, and PSI pressure readings come strictly from kernel in-memory
`/proc` files.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import runtime
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.hardware import disk_io
from backend.hardware.pal import zfs_arc
from backend.hardware.pal_storage import get_storage_platform
from backend.services import resource_pressure
from backend.services.stats_collector import collect
from backend.state import Z_STATE

router = APIRouter(prefix="/monitor", tags=["Monitor"])

_EXCLUDED_ROLES = frozenset({"kid", "guest"})


def _ensure_monitor_role(principal: AuthenticatedPrincipal) -> None:
    if not principal.is_system and str(principal.role_id or "").strip().lower() in _EXCLUDED_ROLES:
        raise HTTPException(status_code=403, detail="Monitor is available to household adults and administrators.")


def _sees_apps(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope("containers:read", "containers:manage"))


def _filtered_stats(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    with Z_STATE.lock:
        raw = Z_STATE.cached_stats
        data = dict(raw) if isinstance(raw, dict) and raw else {}
    if not data:
        data = dict(collect() or {})
    if not _sees_apps(principal):
        data.pop("docker", None)
    return data


def _capabilities(principal: AuthenticatedPrincipal) -> tuple[bool, dict[str, bool]]:
    pal = get_storage_platform()
    caps = pal.get_capabilities()
    is_observer = bool(caps.is_observer_mode)
    is_admin = bool(principal.is_system or principal.has_scope("system:config"))
    can_view_apps = _sees_apps(principal)
    can_view_connections = bool(principal.is_system or principal.has_any_scope("shares:manage", "storage:read"))
    can_disconnect_smb = bool(
        not is_observer and caps.can_manage_shares and (principal.is_system or principal.has_scope("shares:manage"))
    )
    return is_observer, {
        "is_admin": is_admin,
        "can_view_apps": can_view_apps,
        "can_view_connections": can_view_connections,
        "can_disconnect_smb": can_disconnect_smb,
    }


def _read_storage_io(interval_s: float = 0.25) -> tuple[dict[str, Any], dict[str, Any]]:
    res = disk_io.sample_disk_io(interval_s=interval_s)
    disks_io = {
        "disk_count": int(res.get("disk_count", 0)),
        "sample_ms": int(res.get("sample_ms", 0)),
        "total_read_mb_s": float(res.get("total_read_mb_s", 0.0)),
        "total_write_mb_s": float(res.get("total_write_mb_s", 0.0)),
        "disks": list(res.get("disks") or []),
    }
    arc = zfs_arc.read_arc_stats()
    return disks_io, arc


@router.get("/summary", dependencies=[Depends(require_scope("system:view"))])
async def get_monitor_summary(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    sample_io: bool = Query(default=True, description="Include live /proc/diskstats I/O sample"),
) -> dict[str, Any]:
    """Returns live Monitor summary: capabilities, stats snapshot, PSI pressure, disk I/O, and ZFS ARC."""
    _ensure_monitor_role(principal)
    is_observer, capabilities = _capabilities(principal)
    stats = _filtered_stats(principal)
    pressure = await asyncio.to_thread(resource_pressure.collect)
    if sample_io:
        disks_io, arc = await asyncio.to_thread(_read_storage_io, 0.25)
    else:
        disks_io = {
            "disk_count": 0,
            "sample_ms": 0,
            "total_read_mb_s": 0.0,
            "total_write_mb_s": 0.0,
            "disks": [],
        }
        arc = await asyncio.to_thread(zfs_arc.read_arc_stats)

    return {
        "edition": runtime.edition(),
        "is_observer_mode": is_observer,
        "capabilities": capabilities,
        "stats": stats,
        "pressure": pressure,
        "disks_io": disks_io,
        "zfs_arc": arc,
    }


@router.get("/storage-io", dependencies=[Depends(require_scope("system:view"))])
async def get_monitor_storage_io(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Samples `/proc/diskstats` and ZFS ARC without waking sleeping drives."""
    _ensure_monitor_role(principal)
    disks_io, arc = await asyncio.to_thread(_read_storage_io, 0.25)
    return {"disks_io": disks_io, "zfs_arc": arc}
