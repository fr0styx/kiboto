"""The System disk page (Settings, System): what is on the disk Kiboto and Debian are on, its
clean-up, and the switch for doing it by itself. Kiboto OS only; administrators only."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import machine_key
from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import apps_kept, release_floor, system_disk_care, system_disk_measure, system_disks

router = APIRouter()


def _kiboto_os() -> None:
    if not machine_key.active():
        raise HTTPException(status_code=404, detail="Not found")


def guarded_power(action: str, _anyway: bool) -> bool:
    """The restart after a move: the power menu's own steps, waiting while packages are changed or
    other work runs. Virtual machines are started again."""
    from backend.api.system import machines_first, nothing_in_the_way, trigger_power_action

    try:
        nothing_in_the_way(False)
    except StarletteHTTPException as e:  # ApiError is one of these, not of FastAPI's own
        raise RuntimeError(str(e.detail)) from e
    machines_first()
    return trigger_power_action(action)


system_disks.power = guarded_power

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


@router.get("/system/disk/pair", dependencies=ONLY)
async def get_system_disks() -> dict[str, Any]:
    """The disk or disks that hold Kiboto and how they are, the work on them that runs or was not
    finished, and every other disk: what is on it, and why it can't be used (`why`), if so. Wakes no
    drive."""
    try:
        return await asyncio.to_thread(system_disks.page)
    except ValueError as e:
        raise ApiError(409, str(e), "system_disks", text=getattr(e, "text", None)) from e


class SystemDiskToAdd(BaseModel):
    disk: str = Field(..., min_length=1, max_length=128, description="The disk's serial number")
    seen: str = Field(..., min_length=1, max_length=64, description="The picture of the disk the person saw")
    current_password: str = Field(..., min_length=1, max_length=256, description="Your own password")


@router.post("/system/disk/pair/add", dependencies=ONLY)
async def add_system_disk(
    req: SystemDiskToAdd, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Erases this disk and makes it the second system disk, or puts it in the place of one that failed.
    An administrator's own sign-in and password; root checks the password and the disk itself, and
    refuses one that belongs to a pool, holds the system, is in use, or is not as it was shown. Answers
    once the work has begun: GET /system/disk/pair says how far it is."""
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.disk_add", req.disk)
    return await _asked(system_disks.add, req.disk, req.seen, principal.user_id or "", req.current_password)


async def _asked(what: Any, *args: str) -> Any:
    """What root answers to work that needs a password: a wrong one is said as such."""
    try:
        return await asyncio.to_thread(what, *args)
    except (PermissionError, ValueError) as e:
        if (asked := release_floor.refused_by_root(e)) is not None:
            return asked
        if isinstance(e, PermissionError):
            raise
        raise ApiError(409, str(e), "system_disks", text=getattr(e, "text", None)) from e


@router.get("/system/disk/pair/measure", dependencies=ONLY)
async def measure_system_disk() -> dict[str, int]:
    """How many bytes moving Kiboto OS would copy, excluding saved versions of the system."""
    try:
        return await asyncio.to_thread(system_disk_measure.measure)
    except (ValueError, RuntimeError, OSError) as exc:
        raise ApiError(409, system_disk_measure.UNAVAILABLE, "system_disk_measure") from exc


@router.post("/system/disk/pair/move", dependencies=ONLY)
async def move_system_disk(
    req: SystemDiskToAdd, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Erases this disk, copies Kiboto to it and restarts the machine from it by itself. The disk Kiboto
    is on now stays as it is, and takes over when the new one doesn't start. An administrator's own
    sign-in and password, and the same refusals as for adding a disk."""
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.disk_move", req.disk)
    return await _asked(system_disks.move, req.disk, req.seen, principal.user_id or "", req.current_password)


class SystemDiskToRemove(BaseModel):
    disk: str = Field(..., min_length=1, max_length=128, description="The disk's serial number")
    current_password: str = Field(..., min_length=1, max_length=256, description="Your own password")


@router.post("/system/disk/pair/stop", dependencies=ONLY)
async def stop_system_disk(
    req: SystemDiskToRemove, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Stops a move before restart. Only a verified incomplete copy may be cleared, after confirmation."""
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.disk_stop", req.disk)
    return await _asked(system_disks.stop, req.disk, principal.user_id or "", req.current_password)


@router.post("/system/disk/pair/remove", dependencies=ONLY)
async def remove_system_disk(
    req: SystemDiskToRemove, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Takes one of two system disks away and empties it; Kiboto goes on with the other one. Refused
    unless both work. An administrator's own sign-in and password, as for adding one."""
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.disk_remove", req.disk)
    return await _asked(system_disks.remove, req.disk, principal.user_id or "", req.current_password)


@router.post("/system/disk/pair/leave", dependencies=ONLY)
async def leave_system_disk(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Goes on with the system disk that works, after the other one failed or adding one was not
    finished. Erases nothing, and refuses while both work. Confirmed first."""
    confirm_or_raise(request, principal, "system.disk_leave", "")
    try:
        return await asyncio.to_thread(system_disks.leave)
    except ValueError as e:
        raise ApiError(409, str(e), "system_disks", text=getattr(e, "text", None)) from e


@router.get("/system/disk/apps", dependencies=ONLY)
async def get_kept_apps() -> dict[str, Any]:
    """What apps of before a reset still keep and no app of today uses. `more`: it also has a folder on a
    storage pool, whose size is not added up."""
    try:
        return {"apps": await asyncio.to_thread(apps_kept.page)}
    except (OSError, RuntimeError) as e:
        raise ApiError(503, str(e), "docker_silent") from e
