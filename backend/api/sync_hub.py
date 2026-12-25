"""Unified Sync Hub REST API (Wave 3: Sync app).

Exposes a spindown-safe unified overview across Cloud Sync (rclone two-way/one-way pairs &
cloud folders), Device Sync (Syncthing paired devices & WebDAV access), pending sync
conflicts, run history, bandwidth & quiet-hours settings, remote verification, and
in-app dry-run preview/approve/delete/pause/run actions.

Access policy:
- Overview & History: Admins and Adults (`shares:manage`, `shares:user_write`, `system:config`).
- Cloud pair run / pause / preview / approve / delete / bandwidth / test-remote: Admins or
  storage/backup writers (`system:config`, `storage:admin`, `storage:write`, `backup:write`).
- Conflict resolution: Admins or share writers (`system:config`, `shares:manage`,
  `shares:user_write`) with per-path `check_user_path_access(write=True)`.
- Kids (`kid`) and Guests (`guest`) are always refused (403).
- Helpers are refused via `backend/helper_access.py:NEVER`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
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


class BandwidthPolicyOut(BaseModel):
    limit_mb_s: float = 0.0
    quiet_enabled: bool = False
    quiet_start: str = "08:00"
    quiet_end: str = "22:00"


class BandwidthPolicyIn(BaseModel):
    limit_mb_s: float = Field(default=0.0, ge=0.0, le=1000.0)
    quiet_enabled: bool = False
    quiet_start: str = Field(default="08:00", min_length=5, max_length=5)
    quiet_end: str = Field(default="22:00", min_length=5, max_length=5)


class BandwidthUpdateOut(BaseModel):
    status: str
    bandwidth: BandwidthPolicyOut
    spec: str = ""


class SyncSpeedOut(BaseModel):
    """How fast a cloud sync run goes or went: its graph as [seconds since the start, bytes per second]."""

    samples: list[list[float]] = Field(default_factory=list)
    now: int = 0
    average: int = 0
    peak: int = 0
    bytes: int = 0
    seconds: float = 0.0
    every: int = 5
    started_at: float | None = None


class CloudPairOut(BaseModel):
    id: str
    name: str
    provider: str
    remote_type: str
    local_path: str
    remote_path: str
    direction: Literal["two-way", "push", "pull"]
    conflict_policy: Literal["keep_both", "newer", "keep_nas", "keep_remote"] = "keep_both"
    every_hours: int
    max_delete: int = 25
    last_sync: float | None = None
    ignore_filters: list[str] = Field(default_factory=list)
    status: str
    state: str
    paused: bool
    running: bool
    last_result: str = ""
    # why it stopped, for Sync Hub's own words: "folder_moved" (its folder here was moved, replaced or made a link)
    last_result_code: str = ""
    preview: dict[str, Any] | None = None
    last_summary: dict[str, Any] | None = None
    can_run: bool
    # while it runs: how fast it goes so far (later-sync)
    speed: SyncSpeedOut | None = None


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


class SyncBadgeOut(BaseModel):
    is_syncing: bool
    active_count: int
    conflict_count: int


class SyncOverviewOut(BaseModel):
    active_count: int
    is_syncing: bool
    conflict_count: int
    resolved_count: int
    failed_count: int = 0
    all_paused: bool = False
    bandwidth: BandwidthPolicyOut = Field(default_factory=BandwidthPolicyOut)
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


class PauseAllOut(BaseModel):
    status: str
    paused: bool
    count: int
    pair_ids: list[str] = Field(default_factory=list)


class PreviewPairOut(BaseModel):
    pair_id: str
    ok: bool
    to_remote: int = 0
    to_local: int = 0
    delete_remote: int = 0
    delete_local: int = 0
    conflicts: int = 0
    bytes_transferred: int = 0
    too_many_deletes: bool = False
    files: dict[str, list[str]] = Field(default_factory=dict)
    at: float = 0.0
    first_run: bool = False
    error: str = ""


class ApprovePairOut(BaseModel):
    status: str
    pair_id: str
    state: str


class DeletePairOut(BaseModel):
    status: str
    pair_id: str


class RetryFailedOut(BaseModel):
    status: str
    started: int
    pair_ids: list[str] = Field(default_factory=list)
    simulated: bool


class SyncRunHistoryItemOut(BaseModel):
    id: str
    pair_id: str
    pair_name: str
    local_path: str = ""
    remote_path: str = ""
    direction: str = "two-way"
    kind: Literal["preview", "run"] = "run"
    status: str
    started_at: float
    finished_at: float
    duration_s: float = 0.0
    to_remote: int = 0
    to_local: int = 0
    delete_remote: int = 0
    delete_local: int = 0
    conflicts: int = 0
    bytes_transferred: int = 0
    error: str = ""
    files: dict[str, list[str]] = Field(default_factory=dict)
    # how fast the run went (later-sync); runs from before it have none
    speed: SyncSpeedOut | None = None


class SyncHistoryOut(BaseModel):
    runs: list[SyncRunHistoryItemOut] = Field(default_factory=list)
    total: int = 0


class TestRemoteIn(BaseModel):
    remote: str = Field(..., min_length=2, max_length=1024)


class TestRemoteOut(BaseModel):
    ok: bool
    remote_reachable: bool
    folder_exists: bool
    will_create: bool
    sample_dirs: list[str] = Field(default_factory=list)
    error: str = ""


def _ensure_allowed(principal: AuthenticatedPrincipal) -> None:
    role = str(getattr(principal, "role_id", "") or "").lower()
    if role in ("kid", "guest"):
        raise HTTPException(status_code=403, detail="Sync is only available to adults and administrators.")


def _compute_sync_badge(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    view_all_cloud = sync_hub._can_view_all_cloud_pairs(principal)
    can_read_path = sync_hub.path_access.indexed_path_checker(principal, write=False)
    active_jobs = sync_hub._active_rclone_jobs()
    active_cloud = 0
    for pair in sync_hub.two_way_sync.list_pairs():
        pid = str(pair.get("id") or "")
        if not pid:
            continue
        local_path = str(pair.get("local") or "")
        if not view_all_cloud and (not local_path or not can_read_path(local_path)):
            continue
        job = active_jobs.get(pid)
        if bool(pair.get("running")) or bool(job and job.get("status") == "running"):
            active_cloud += 1
    syncthing = sync_hub._syncthing_overview(principal, can_read_path)
    active_devices = sum(1 for d in syncthing.get("computers", []) if d.get("state") == "syncing")
    active_count = active_cloud + active_devices

    store = sync_hub._load_conflicts_store()
    conflict_count = 0
    for raw in store.get("conflicts", []):
        norm = sync_hub._normalize_conflict(raw)
        if norm["status"] == "pending" and sync_hub._conflict_visible_to(norm, can_read_path):
            conflict_count += 1
    return {
        "is_syncing": active_count > 0,
        "active_count": active_count,
        "conflict_count": conflict_count,
    }


@router.get("/badge", response_model=SyncBadgeOut, dependencies=READ)
async def get_sync_badge(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Return lightweight, spindown-safe topbar badge counts (syncing state and conflict count)."""
    _ensure_allowed(principal)
    return await asyncio.to_thread(_compute_sync_badge, principal)


@router.get("/overview", response_model=SyncOverviewOut, dependencies=READ)
async def get_sync_overview(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Return unified, spindown-safe overview across cloud sync, devices, and conflicts."""
    _ensure_allowed(principal)
    return await asyncio.to_thread(sync_hub.get_overview, principal)


@router.get("/history", response_model=SyncHistoryOut, dependencies=READ)
async def get_sync_history(
    pair_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=150),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Return bounded sync run history filtered by readable share paths (zero pool disk touches)."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.get_history, principal, pair_id=pair_id, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.put("/settings/bandwidth", response_model=BandwidthUpdateOut, dependencies=CLOUD_WRITE)
async def update_sync_bandwidth(
    body: BandwidthPolicyIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Save global cloud sync speed limit and quiet-hours schedule."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.set_bandwidth, body.model_dump(), principal)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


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


@router.put("/pairs/pause-all", response_model=PauseAllOut, dependencies=CLOUD_WRITE)
async def pause_all_sync_pairs(
    body: PausePairIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Pause or resume all configured cloud sync pairs."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.set_all_pairs_paused, body.paused, principal)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pairs/retry-failed", response_model=RetryFailedOut, dependencies=CLOUD_WRITE)
async def retry_failed_sync_pairs(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Trigger an on-demand retry for all active, unpaused pairs whose last run failed."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.retry_failed_pairs, principal)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


@router.post("/pairs/test-remote", response_model=TestRemoteOut, dependencies=CLOUD_WRITE)
async def test_sync_remote(
    body: TestRemoteIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Verify a configured cloud remote and target folder before saving a sync pair."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.test_remote, body.remote, principal)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pairs/{pair_id}/preview", response_model=PreviewPairOut, dependencies=CLOUD_WRITE)
async def preview_sync_pair(
    pair_id: str = Path(..., min_length=1, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Run an in-app dry-run preview for a cloud sync pair."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.preview_pair, pair_id, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip('\x27"')) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except sync_hub.SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pairs/{pair_id}/approve", response_model=ApprovePairOut, dependencies=CLOUD_WRITE)
async def approve_sync_pair(
    pair_id: str = Path(..., min_length=1, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Approve a previewed cloud sync pair so scheduled and manual runs are enabled."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.approve_pair, pair_id, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip('\x27"')) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.delete("/pairs/{pair_id}", response_model=DeletePairOut, dependencies=CLOUD_WRITE)
async def delete_sync_pair(
    pair_id: str = Path(..., min_length=1, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Forget a cloud sync pair and clean its Sync Hub metadata (files on both sides stay)."""
    _ensure_allowed(principal)
    try:
        return await asyncio.to_thread(sync_hub.delete_pair, pair_id, principal)
    except KeyError as exc:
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
