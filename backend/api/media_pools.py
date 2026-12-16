"""Media pools (mkt-v): drives of any size, one or two keep a SnapRAID safety copy, joined by mergerfs.

For whoever manages the storage, on Kiboto OS (elsewhere the list is empty and making one is refused
with "Available on Kiboto OS"). Making a pool erases its drives: the pool's name and the person's
password are asked, as for any new pool, and it is confirmed. "Sync anyway" on a held sync asks the
password too: it lets a mass delete reach the safety copy. "Remove pool" (mkt-v2) asks the pool's name
and the password and is confirmed; it never erases a drive: each keeps its files."""

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

from backend import door
from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.errors import ApiError
from backend.hardware.pal import media_pool_rules as mr
from backend.services import snapraid_pools

router = APIRouter(prefix="/storage/media-pools", tags=["Media pools"])
ADMIN = Depends(require_scope("storage:admin"))
READ = Depends(require_scope("storage:read", "system:view"))
PoolName = Path(..., pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
Drive = Field(default_factory=list, max_length=mr.MAX_DATA)


class MediaPoolPlanIn(BaseModel):
    data: list[str] = Drive
    parity: list[str] = Field(default_factory=list, max_length=2)


class MediaPoolCreateIn(MediaPoolPlanIn):
    name: str = Field(..., max_length=32)
    confirm_name: str = Field("", max_length=32)
    current_password: str = Field("", max_length=1024)
    erase_existing_data: bool = False
    fs: str = Field("ext4", pattern=r"^(ext4|xfs)$")


class MediaPoolRemoveIn(BaseModel):
    confirm_name: str = Field("", max_length=32)
    current_password: str = Field("", max_length=1024)


class MediaPoolRunIn(BaseModel):
    action: str = Field(..., pattern=r"^(sync|diff|scrub)$")


class MediaPoolHoldIn(BaseModel):
    choice: str = Field(..., pattern=r"^(sync_anyway|look_first)$")
    current_password: str = Field("", max_length=1024)


class MediaPoolReplaceIn(BaseModel):
    slot: str = Field(..., pattern=r"^(d[1-9][0-9]?|p[12])$")
    disk: str = Field(..., pattern=r"^[a-z][a-z0-9]{1,31}$")


class MediaPoolScheduleIn(BaseModel):
    sync_at: str = Field(..., pattern=r"^\d\d:\d\d$")
    scrub_day: str = Field(..., pattern=r"^(mon|tue|wed|thu|fri|sat|sun)$")


def _refused(e: Exception) -> ApiError:
    if isinstance(e, LookupError):
        return ApiError(404, str(e), "not_found")
    if isinstance(e, snapraid_pools.NotNow) and str(e) == snapraid_pools.NOT_HERE:
        return ApiError(409, str(e), "media_pool_os_only")
    if isinstance(e, (ValueError, door.DoorError)):
        return ApiError(400, str(e), "media_pool_refused")
    return ApiError(502, f"The machine could not do it: {e}", "media_pool_failed")


def _password_ok(principal: AuthenticatedPrincipal, password: str) -> bool:
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_id

    user = get_user_by_id(principal.user_id) if principal and principal.user_id else None
    return bool(user) and verify_password(password or "", user.get("password_hash", ""))


def _note(principal: AuthenticatedPrincipal, request: Request, what: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        f"storage.media_pool_{what}",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details=details,
    )


@router.get("", dependencies=[READ])
async def media_pools_list() -> dict[str, Any]:
    """The media pools, each with its drives, when the safety copy last matched the files, how many
    files are not protected yet, the scrub's age, a run under way and a held sync."""
    from backend.services import edition_features

    pools = await asyncio.to_thread(snapraid_pools.pools)
    return {"available": snapraid_pools.available(), "edition": edition_features.state("media_pools"), "pools": pools}


@router.post("/plan", dependencies=[ADMIN])
async def media_pool_plan(req: MediaPoolPlanIn) -> dict[str, Any]:
    """What the sheet says before anything is made: the space the drives give and what is wrong."""
    if not all(mr.dev_ok(d) for d in req.data + req.parity):
        raise ApiError(400, "Drives are named as the machine lists them (sdb, nvme0n1).", "media_pool_refused")
    return await asyncio.to_thread(snapraid_pools.plan, req.data, req.parity)


@router.post("", dependencies=[ADMIN, Depends(require_confirmation("storage.pool.create"))])
async def media_pool_create(
    req: MediaPoolCreateIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Makes a media pool: erases the drives, so the name is typed again and the password asked."""
    from backend.hardware.disk_safety import check_disks

    if not snapraid_pools.available():
        raise _refused(snapraid_pools.NotNow(snapraid_pools.NOT_HERE))
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", req.name):
        raise ApiError(
            400, "Pool name: letters, digits, - and _ (max 32), starting with a letter.", "media_pool_refused"
        )
    if req.confirm_name != req.name:
        raise ApiError(400, "Type the pool name to confirm that the drives will be erased.", "media_pool_refused")
    if not await asyncio.to_thread(_password_ok, principal, req.current_password):
        raise ApiError(403, "Current password is incorrect.", "wrong_password")
    if not all(mr.dev_ok(d) for d in req.data + req.parity):
        raise ApiError(400, "Drives are named as the machine lists them (sdb, nvme0n1).", "media_pool_refused")
    problems = check_disks([f"/dev/{d}" for d in req.data + req.parity], allow_erase=req.erase_existing_data)
    if problems:
        raise ApiError(
            409,
            "These drives can't be formatted: " + "; ".join(f"{p['disk']}: {p['reason']}" for p in problems),
            "disks_not_safe",
        )
    try:
        made = await asyncio.to_thread(snapraid_pools.create, req.name, req.data, req.parity, req.fs)
    except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
        raise _refused(e) from e
    _note(principal, request, "create", pool=req.name, data=req.data, parity=req.parity, fs=req.fs)
    return made


@router.post("/{name}/run", dependencies=[ADMIN])
async def media_pool_run(
    req: MediaPoolRunIn,
    request: Request,
    name: str = PoolName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Protect now (a sync, held like the nightly one when too much would be removed), look for changed
    files (diff), or check a share of the safety copy (scrub). Returns at once; the list shows the run."""
    try:
        done = await asyncio.to_thread(snapraid_pools.run, name, req.action)
    except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
        raise _refused(e) from e
    if not done.get("started"):
        raise ApiError(409, "A run of this pool is under way: wait until it has finished.", "busy")
    _note(principal, request, "run", pool=name, action=req.action)
    return done


@router.post("/{name}/hold", dependencies=[ADMIN])
async def media_pool_hold(
    req: MediaPoolHoldIn,
    request: Request,
    name: str = PoolName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A held sync: "Look first" lists what would be removed (the sync stays held); "Sync anyway" asks the
    password and runs the sync whatever it removes."""
    try:
        if req.choice == "look_first":
            return await asyncio.to_thread(snapraid_pools.look, name)
        if not await asyncio.to_thread(_password_ok, principal, req.current_password):
            raise ApiError(403, "Current password is incorrect.", "wrong_password")
        snapraid_pools.look(name)  # only a held sync is run anyway
        done = await asyncio.to_thread(snapraid_pools.run, name, "sync", True)
    except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
        raise _refused(e) from e
    if not done.get("started"):
        raise ApiError(409, "A run of this pool is under way: wait until it has finished.", "busy")
    _note(principal, request, "sync_anyway", pool=name)
    return done


@router.post("/{name}/replace", dependencies=[ADMIN, Depends(require_confirmation("storage.drive.replace"))])
async def media_pool_replace(
    req: MediaPoolReplaceIn,
    request: Request,
    name: str = PoolName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Replace a failed drive: the new drive is erased and mounted in its place, then its files are
    rebuilt from the safety copy and checked, shown in Jobs."""
    try:
        done = await asyncio.to_thread(snapraid_pools.replace, name, req.slot, req.disk)
    except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
        raise _refused(e) from e
    if not done.get("started"):
        raise ApiError(409, "A run of this pool is under way: wait until it has finished.", "busy")
    _note(principal, request, "replace", pool=name, slot=req.slot, drive=req.disk)
    return done


@router.put("/{name}/schedule", dependencies=[ADMIN])
async def media_pool_schedule(req: MediaPoolScheduleIn, name: str = PoolName) -> dict[str, Any]:
    """When the nightly sync runs (the household's time) and on which day the weekly scrub follows it."""
    try:
        return await asyncio.to_thread(snapraid_pools.set_schedule, name, req.sync_at, req.scrub_day)
    except (ValueError, LookupError) as e:
        raise _refused(e) from e


@router.post("/{name}/remove", dependencies=[ADMIN, Depends(require_confirmation("storage.pool.delete"))])
async def media_pool_remove(
    req: MediaPoolRemoveIn,
    request: Request,
    name: str = PoolName,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Remove pool, files kept: the pool's name is typed again and the password asked. Refused while a
    run is under way or while shared folders use the pool (named). Nothing is erased: each drive keeps
    its own files and can be used alone."""
    if req.confirm_name != name:
        raise ApiError(400, "Type the pool name to confirm that the pool is taken apart.", "media_pool_refused")
    if not await asyncio.to_thread(_password_ok, principal, req.current_password):
        raise ApiError(403, "Current password is incorrect.", "wrong_password")
    try:
        done = await asyncio.to_thread(snapraid_pools.remove, name)
    except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
        raise _refused(e) from e
    _note(principal, request, "remove", pool=name)
    return done
