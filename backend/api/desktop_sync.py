"""Sync with your computer (mkt-k): folders on this NAS kept the same on people's computers by the
catalog's Syncthing app. Administrators connect Kiboto to Syncthing; each person adds their own
computers with folders they may change. See backend/services/desktop_sync.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import desktop_sync

router = APIRouter(prefix="/desktop-sync", tags=["Files"])
READ = [Depends(require_scope("shares:read", "storage:read", "system:view"))]
WRITE = [Depends(require_scope("shares:user_write", "files:write", "storage:admin"))]
ADMIN = [Depends(require_scope("system:config"))]


class SyncFolderOut(BaseModel):
    path: str = Field(description="The folder on this NAS")
    label: str
    state: str = Field(description="up_to_date, syncing, error or not_shared (no computer has it yet)")


class SyncComputerOut(BaseModel):
    id: str = Field(description="The computer's Syncthing ID")
    name: str
    owner: str = Field("", description="Who added it (empty for one added in Syncthing's own page)")
    state: str = Field(description="up_to_date, syncing, error or offline")
    folders: list[str] = Field(description="The names of the person's folders it syncs")


class DesktopSyncOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    installed: bool
    running: bool
    connected: bool
    admin: bool = Field(description="The reader may connect Kiboto and sees everyone's computers")
    web_port: int | None = None
    device_id: str = Field("", description="This NAS's Syncthing ID, for the computer's Add Remote Device")
    folders: list[SyncFolderOut] = Field(description="The folders the reader may sync")
    computers: list[SyncComputerOut]
    problem: str = ""


class AddComputerIn(BaseModel):
    device_id: str = Field(min_length=52, max_length=80)
    name: str = Field("", max_length=64)
    folders: list[str] = Field(min_length=1, max_length=desktop_sync.MAX_FOLDERS)


def _who(principal: AuthenticatedPrincipal) -> str:
    return str(getattr(principal, "username", "") or "")


def _refused(e: Exception) -> HTTPException:
    if isinstance(e, (ValueError, desktop_sync.Refused)):
        return HTTPException(400, str(e))
    if isinstance(e, PermissionError):
        return HTTPException(403, str(e))
    return HTTPException(409, str(e))


@router.get("", response_model=DesktopSyncOut, dependencies=READ)
async def sync_state(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Syncthing on this NAS: whether it is installed and connected, the reader's folders and computers"""
    return await asyncio.to_thread(desktop_sync.status, principal)


@router.post("/connect", response_model=DesktopSyncOut, dependencies=ADMIN)
async def sync_connect(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Reads Syncthing's API key from its own settings and keeps it sealed"""
    try:
        await asyncio.to_thread(desktop_sync.connect, _who(principal))
    except desktop_sync.SyncError as e:
        raise _refused(e) from e
    return await asyncio.to_thread(desktop_sync.status, principal)


@router.post("/disconnect", response_model=DesktopSyncOut, dependencies=ADMIN)
async def sync_disconnect(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Forgets Syncthing's key; its computers and folders stay"""
    await asyncio.to_thread(desktop_sync.disconnect, _who(principal))
    return await asyncio.to_thread(desktop_sync.status, principal)


@router.post("/computers", response_model=DesktopSyncOut, dependencies=WRITE)
async def sync_add(
    body: AddComputerIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Adds the reader's computer and shares the folders they picked (only folders they may change)"""
    try:
        await asyncio.to_thread(desktop_sync.add_computer, principal, body.device_id, body.name, body.folders)
    except (ValueError, PermissionError, desktop_sync.SyncError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(desktop_sync.status, principal)


@router.delete("/computers/{device_id}", response_model=DesktopSyncOut, dependencies=WRITE)
async def sync_remove(
    device_id: str = Path(..., min_length=52, max_length=80),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Takes the reader's computer out of Syncthing; the files on both sides stay"""
    try:
        await asyncio.to_thread(desktop_sync.remove_computer, principal, device_id)
    except (ValueError, PermissionError, desktop_sync.SyncError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(desktop_sync.status, principal)
