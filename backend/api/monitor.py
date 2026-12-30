"""System Monitor API: unified zero-wake live telemetry snapshot for the built-in Monitor app.

Admits adults and admins (`system:view`); excludes kids and guests. Never wakes sleeping
drives: all disk I/O, ZFS ARC, CPU breakdown, network counters, socket states, and PSI
pressure readings come strictly from kernel in-memory `/proc` and `/sys` files.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend import runtime
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.hardware import cpu as hw_cpu
from backend.hardware import disk_io, docker_stats
from backend.hardware import network as hw_network
from backend.hardware.pal import zfs_arc
from backend.hardware.pal_storage import get_storage_platform
from backend.ignored_errors import ignored
from backend.services import monitor_alerts, net_sockets, resource_pressure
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
    """Returns live Monitor summary: capabilities, stats snapshot, CPU breakdown, PSI pressure, disk I/O, and ZFS ARC."""
    _ensure_monitor_role(principal)
    is_observer, capabilities = _capabilities(principal)
    if _sees_apps(principal):
        docker_stats.note_container_demand()
    stats = _filtered_stats(principal)
    pressure, cpu_breakdown = await asyncio.gather(
        asyncio.to_thread(resource_pressure.collect),
        asyncio.to_thread(hw_cpu.read_cpu_breakdown),
    )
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
        "cpu_breakdown": cpu_breakdown,
        "pressure": pressure,
        "disks_io": disks_io,
        "zfs_arc": arc,
    }


@router.get("/drive-wakes", dependencies=[Depends(require_scope("system:view"))])
async def get_monitor_drive_wakes(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    limit: int = Query(default=50, ge=1, le=100, description="Maximum number of recent wake events"),
    dev: str | None = Query(default=None, max_length=64, description="Optional block device filter (e.g. sda)"),
) -> dict[str, Any]:
    """Returns passively observed drive standby-to-active wake history without waking any drive."""
    _ensure_monitor_role(principal)
    from backend.services import drive_wake_log

    return await asyncio.to_thread(
        drive_wake_log.get_wake_log,
        limit=limit,
        dev=dev,
        include_app_names=_sees_apps(principal),
    )


@router.get("/storage-io", dependencies=[Depends(require_scope("system:view"))])
async def get_monitor_storage_io(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Samples `/proc/diskstats` and ZFS ARC without waking sleeping drives."""
    _ensure_monitor_role(principal)
    disks_io, arc = await asyncio.to_thread(_read_storage_io, 0.25)
    return {"disks_io": disks_io, "zfs_arc": arc}


def _cached_net_rates() -> dict[str, Any] | None:
    with Z_STATE.lock:
        raw = Z_STATE.cached_stats
        net = raw.get("net") if isinstance(raw, dict) else None
        if isinstance(net, dict) and isinstance(net.get("interfaces"), dict) and net["interfaces"]:
            return {
                **net,
                "interfaces": {k: dict(v) for k, v in net["interfaces"].items() if isinstance(v, dict)},
            }
    return None


@router.get("/network", dependencies=[Depends(require_scope("system:view"))])
async def get_monitor_network(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns zero-wake per-interface network rates/link states and kernel TCP/UDP socket health."""
    _ensure_monitor_role(principal)
    cached_net = _cached_net_rates()
    if cached_net is not None:
        net_rates = cached_net
        sockets = await asyncio.to_thread(net_sockets.collect)
    else:
        net_rates, sockets = await asyncio.gather(
            asyncio.to_thread(hw_network.read_network_rates),
            asyncio.to_thread(net_sockets.collect),
        )
    raw_ifaces = net_rates.get("interfaces") if isinstance(net_rates, dict) else {}
    interfaces = [{"name": name, **info} for name, info in sorted((raw_ifaces or {}).items()) if isinstance(info, dict)]
    return {
        "iface": net_rates.get("iface", "combined") if isinstance(net_rates, dict) else "combined",
        "link_speed_mbps": net_rates.get("link_speed_mbps") if isinstance(net_rates, dict) else None,
        "rx_rate": float(net_rates.get("rx_rate", 0.0) or 0.0) if isinstance(net_rates, dict) else 0.0,
        "tx_rate": float(net_rates.get("tx_rate", 0.0) or 0.0) if isinstance(net_rates, dict) else 0.0,
        "interfaces": interfaces,
        "sockets": sockets,
    }


class ReadingLevels(BaseModel):
    on: bool = False
    warn: float | None = None
    crit: float | None = None
    minutes: int = Field(default=monitor_alerts.MINUTES_DEFAULT, ge=1, le=monitor_alerts.MINUTES_MAX)


class DriveLevels(BaseModel):
    warn: float | None = None
    crit: float | None = None


class AlertLevelsRequest(BaseModel):
    readings: dict[str, ReadingLevels] = Field(default_factory=dict, max_length=len(monitor_alerts.SPEC))
    # a drive's id (its serial number, else its name) -> its levels; null puts it back to Kiboto's
    drives: dict[str, DriveLevels | None] = Field(default_factory=dict, max_length=monitor_alerts.MAX_DRIVES)
    reset: bool = False


def _alert_levels(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    out = monitor_alerts.page()
    can_change = bool(principal.is_system or principal.has_scope("system:config"))
    out["can_change"] = can_change
    if can_change:
        try:
            from backend.services import notifications

            out["channels"] = notifications.active_channel_names(notifications.load_notification_config())
        except (OSError, ValueError, RuntimeError, TypeError):
            ignored("backend.api.monitor._alert_levels.channels")
            out["channels"] = []
    return out


@router.get("/alert-levels", dependencies=[Depends(require_scope("system:view"))])
async def get_alert_levels(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Each reading's own alert levels (later-monitor): its switch, warning and critical levels, the
    minutes it must stay past one, and Kiboto's own levels; the drives with theirs. The charts draw
    the levels of the readings that are on; only an administrator changes them."""
    _ensure_monitor_role(principal)
    return await asyncio.to_thread(_alert_levels, principal)


@router.put("/alert-levels", dependencies=[Depends(require_scope("system:config"))])
async def put_alert_levels(
    req: AlertLevelsRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Keeps an administrator's alert levels; `reset` turns every reading off with Kiboto's levels."""
    body = {
        "readings": {k: v.model_dump() for k, v in req.readings.items()},
        "drives": {k: (v.model_dump() if v is not None else None) for k, v in req.drives.items()},
        "reset": req.reset,
    }
    try:
        await asyncio.to_thread(monitor_alerts.save, body)
    except monitor_alerts.LevelError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return await asyncio.to_thread(_alert_levels, principal)
