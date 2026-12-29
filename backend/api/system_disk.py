"""The System disk page (Settings, System): what is on the disk Kiboto and Debian are on, its
clean-up, and the switch for doing it by itself. Kiboto OS only; administrators only."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend import machine_key
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import system_disk_care, system_disk_measure

router = APIRouter()


def _kiboto_os() -> None:
    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")


ONLY = [Depends(require_scope("system:config")), Depends(_kiboto_os)]


@router.get("/system/disk", dependencies=ONLY)
async def get_system_disk() -> dict[str, Any]:
    """How full the system disk is, what a clean-up would remove now and how much that frees, and what
    the last one did."""
    return await asyncio.to_thread(system_disk_care.page)


@router.post("/system/disk/clean", dependencies=ONLY)
async def clean_system_disk(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Removes update packages that are installed already, old system logs and old versions. Files, apps,
    settings and the versions to go back to are never part of it. Confirmed first. `waits` says why
    nothing was removed: an update runs, or the machine was started from a copy of the system."""
    confirm_or_raise(request, principal, "system.disk_clean", "")
    try:
        return await asyncio.to_thread(system_disk_care.clean)
    except system_disk_care.Busy as e:
        raise ApiError(409, "The system disk is being cleaned up already.", "system_disk_busy") from e


class ByItself(BaseModel):
    on: bool = Field(..., description="Clean up by itself once the disk is 85 % full")


@router.put("/system/disk/by-itself", dependencies=ONLY)
async def set_system_disk_by_itself(req: ByItself) -> dict[str, Any]:
    """Turns the clean-up that runs by itself on or off."""
    await asyncio.to_thread(system_disk_care.set_by_itself, req.on)
    return {"by_itself": req.on}


@router.get("/system/disk/pair/measure", dependencies=ONLY)
async def measure_system_disk() -> dict[str, int]:
    """How many bytes moving Kiboto OS would copy, excluding saved versions of the system."""
    try:
        return await asyncio.to_thread(system_disk_measure.measure)
    except (ValueError, RuntimeError, OSError) as exc:
        raise ApiError(409, system_disk_measure.UNAVAILABLE, "system_disk_measure") from exc
