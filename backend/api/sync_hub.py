"""Unified Sync Hub REST API (Wave 3: Sync app).

Exposes a spindown-safe unified overview across Cloud Sync (rclone two-way pairs &
cloud folders), Device Sync (Syncthing paired devices & WebDAV access), and pending
sync conflicts, plus conflict resolution, on-demand sync trigger, and pause/resume.

Access policy:
- Overview: Admins and Adults (`shares:manage`, `shares:user_write`, `system:config`).
- Cloud pair run / pause: Admins or storage/backup writers (`system:config`,
  `storage:admin`, `storage:write`, `backup:write`).
- Conflict resolution: Admins or share writers (`system:config`, `shares:manage`,
  `shares:user_write`) with per-path `check_user_path_access(write=True)`.
- Kids (`kid`) and Guests (`guest`) are always refused (403).
- Helpers are refused via `backend/helper_access.py:NEVER`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import sync_hub

router = APIRouter(prefix="/sync-hub", tags=["Sync"])

READ = [Depends(require_scope("shares:manage", "shares:user_write", "system:config"))]
CLOUD_WRITE = [Depends(require_scope("system:config", "storage:admin", "storage:write", "backup:write"))]
CONFLICT_WRITE = [Depends(require_scope("system:config", "shares:manage", "shares:user_write"))]


class ConflictVersionOut(BaseModel):
    path: str = ""
    size: int = 0
    mtime: float = 0.0
    label: str = ""


class SyncConflictOut(BaseModel):
    id: str
    pair_id: str
    pair_name: str
    path: str
    filename: str
    source: Literal["cloud", "device"]
    source_label: str
    nas_version: ConflictVersionOut
    other_version: ConflictVersionOut
    detected_at: float
    status: str


class CloudPairOut(BaseModel):
    id: str
    name: str
    provider: str
    remote_type: str
    local_path: str
    remote_path: str
    direction: Literal["two-way", "push", "pull"]
    every_hours: int
    last_sync: float | None = None
    ignore_filters: list[str] = Field(default_factory=list)
    status: str
    state: str
    paused: bool
    running: bool
    last_result: str = ""
    can_run: bool


class ConfiguredRemoteOut(BaseModel):
    name: str
    owner: str = ""
    kind: str = "cloud"
    type: str = ""
    provider: str = ""
    is_mounted: bool = False
    state: str = ""


class SyncthingFolderOut(BaseModel):
    id: str = ""
    path: str = ""
    label: str = ""
    state: str = "not_shared"


class SyncthingComputerOut(BaseModel):
    id: str
    name: str
    owner: str = ""
    state: str = "offline"
    folders: list[str] = Field(default_factory=list)


class SyncthingOverviewOut(BaseModel):
    installed: bool
    running: bool
    connected: bool
    device_id: str = ""
    web_port: int | None = None
    problem: str = ""
    folders: list[SyncthingFolderOut] = Field(default_factory=list)
    computers: list[SyncthingComputerOut] = Field(default_factory=list)


class WebdavOverviewOut(BaseModel):
    enabled: bool
    running: bool
    port: int
    proxy_url: str
    username: str = ""
    read_only: bool = False


class SyncDevicesOut(BaseModel):
    syncthing: SyncthingOverviewOut
    webdav: WebdavOverviewOut


class SyncCapabilitiesOut(BaseModel):
    can_manage_cloud: bool
    can_manage_devices: bool
    can_resolve_conflicts: bool
    is_admin: bool
    webdav_url: str


class SyncOverviewOut(BaseModel):
    active_count: int
    is_syncing: bool
    conflict_count: int
    resolved_count: int
    spindown_safe: bool
    cloud_pairs: list[CloudPairOut]
    configured_remotes: list[ConfiguredRemoteOut]
    devices: SyncDevicesOut
    conflicts: list[SyncConflictOut]
    capabilities: SyncCapabilitiesOut


class ResolveConflictIn(BaseModel):
    conflict_id: str = Field(..., min_length=1, max_length=80)
    resolution: Literal["keep_nas", "keep_device", "keep_both"]


class ResolveConflictOut(BaseModel):
    status: str
    conflict_id: str
    resolution: Literal["keep_nas", "keep_device", "keep_both"]
    kept_path: str
    remaining_conflicts: int


class RunPairOut(BaseModel):
    status: str
    pair_id: str
    simulated: bool


class PausePairIn(BaseModel):
    paused: bool


class PausePairOut(BaseModel):
    status: str
    pair_id: str
    paused: bool
    pair_status: str


def _ensure_allowed(principal: AuthenticatedPrincipal) -> None:
    role = str(getattr(principal, "role_id", "") or "").lower()
    if role in ("kid", "guest"):
        raise HTTPException(status_code=403, detail="Sync is only available to adults and administrators.")


@router.get("/overview", response_model=SyncOverviewOut, dependencies=READ)
async def get_sync_overview(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Return unified, spindown-safe overview across cloud sync, devices, and conflicts."""
    _ensure_allowed(principal)
    return await asyncio.to_thread(sync_hub.get_overview, principal)


@router.post("/conflicts/resolve", response_model=ResolveConflictOut, dependencies=CONFLICT_WRITE)
async def resolve_sync_conflict(
    body: ResolveConflictIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Resolve a pending sync conflict by keeping NAS, Device/Cloud, or both copies."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.resolve_conflict, body.conflict_id, body.resolution, principal)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip('\x27"')) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except sync_hub.SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pairs/{pair_id}/run", response_model=RunPairOut, dependencies=CLOUD_WRITE)
async def run_sync_pair(
    pair_id: str = Path(..., min_length=1, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Trigger an on-demand sync run for an approved, unpaused cloud sync pair."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.run_pair, pair_id, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip('\x27"')) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except sync_hub.SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.put("/pairs/{pair_id}/pause", response_model=PausePairOut, dependencies=CLOUD_WRITE)
async def pause_sync_pair(
    body: PausePairIn,
    pair_id: str = Path(..., min_length=1, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Pause or resume a sync pair."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.set_pair_paused, pair_id, body.paused, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip('\x27"')) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
