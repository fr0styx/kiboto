"""Backup › Computers (mkt-f): the computers the catalog's UrBackup app backs up, connecting Kiboto to
it, and when a computer counts as late. Administrators only. See backend/services/pc_backup.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import require_scope
from backend.services import pc_backup

router = APIRouter(prefix="/backup/computers", tags=["Backup"])
ADMIN = [Depends(require_scope("system:config"))]


class ComputerOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    name: str
    os: str = Field(description="windows, mac, linux or empty when UrBackup does not say")
    os_version: str = ""
    last_file: int = Field(description="Last file backup, seconds since 1970; 0 = never")
    last_image: int = Field(description="Last disk image backup, seconds since 1970; 0 = never")
    online: bool
    issues: int = 0
    status: str = Field(description="ok, late, failed or never")


class ComputersOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    installed: bool
    running: bool
    connected: bool
    open: bool = Field(description="UrBackup has no account yet: its page is open to anyone at home")
    web_port: int | None = None
    client_port: int | None = None
    address: str = ""
    late_days: int
    suggested_share: str = ""
    computers: list[ComputerOut]
    problem: str = ""


class ConnectIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class LateIn(BaseModel):
    late_days: int = Field(ge=pc_backup.LATE_RANGE[0], le=pc_backup.LATE_RANGE[1])


@router.get("", response_model=ComputersOut, dependencies=ADMIN)
async def list_computers() -> dict[str, Any]:
    """Lists the computers the UrBackup app backs up, with their last backups and state"""
    return await asyncio.to_thread(pc_backup.status)


@router.post("/connect", response_model=ComputersOut, dependencies=ADMIN)
async def connect(body: ConnectIn) -> dict[str, Any]:
    """Makes Kiboto's own read-only account in UrBackup (and UrBackup's first administrator while it has none)"""
    try:
        return await asyncio.to_thread(pc_backup.connect, body.name, body.password)
    except (ValueError, pc_backup.Refused) as e:
        raise HTTPException(400, str(e)) from e
    except pc_backup.UrBackupError as e:
        raise HTTPException(409, str(e)) from e


@router.put("/settings", response_model=ComputersOut, dependencies=ADMIN)
async def settings(body: LateIn) -> dict[str, Any]:
    """Sets the days without a backup after which a computer is late"""
    await asyncio.to_thread(pc_backup.set_late_days, body.late_days)
    return await asyncio.to_thread(pc_backup.status)
