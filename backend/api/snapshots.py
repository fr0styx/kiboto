"""Snapshot schedules, browsing and restoring files from snapshots (Batch 6)."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    is_person_session,
    refuse_unless_person,
    require_scope,
)
from backend.confirmations import require_confirmation
from backend.hardware.pal_storage import get_storage_platform
from backend.services import snapshot_locks
from backend.services import snapshot_service as snaps

router = APIRouter(tags=["Snapshots"])


class ScheduleIn(BaseModel):
    share: str = Field(min_length=1, max_length=128)
    every: Literal["hourly", "daily", "weekly"] = "daily"
    keep: int = Field(default=14, ge=1, le=1000)
    # left out: the schedule keeps what it has (0 for a new one)
    keep_daily: int | None = Field(default=None, ge=0, le=3650, description="Also keep one a day for this many days")
    immutable_days: int | None = Field(default=None, ge=0, le=3650, description="Days each snapshot can't be deleted")
    time_lock_days: Literal[0, 7, 30, 90] | None = Field(
        default=None,
        description="Lock new snapshots of this folder for this many days: nobody can delete them through "
        "Kiboto before then, administrators included. Replaces immutable_days. Changed by an administrator only.",
    )


class LockIn(BaseModel):
    pool_id: str = Field(min_length=1, max_length=64)
    days: Literal[0, 7, 30, 90] = Field(description="Lock new snapshots of the pool's folders for this many days")


class RestoreIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    overwrite: bool = False


@router.get("/snapshots/schedules", dependencies=[Depends(require_scope("backup:read", "storage:read"))])
def get_schedules():
    ok, why = snaps.availability()
    return {"schedules": snaps.list_schedules(), "available": ok, "reason": why, "convertible": snaps.convertible()}


@router.put("/snapshots/schedules", dependencies=[Depends(require_scope("backup:manage", "storage:admin"))])
def put_schedule(req: ScheduleIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    old = next((s for s in snaps.list_schedules() if s.get("share") == req.share), {})
    picked = req.time_lock_days
    older = int(old.get("immutable_days") or 0) and "time_lock_days" not in old
    if picked is not None and (picked != int(old.get("time_lock_days") or 0) or older):
        _may_set_locks(principal)
    try:
        return snaps.save_schedule(
            req.share, req.every, req.keep, req.immutable_days, keep_daily=req.keep_daily, time_lock_days=picked
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _may_set_locks(principal: AuthenticatedPrincipal) -> None:
    """Time locks are set by an administrator signed in: never an API key, nor someone who only
    manages backups."""
    refuse_unless_person(principal)
    if not principal.has_scope("storage:admin"):
        raise HTTPException(status_code=403, detail="Only an administrator can change how long snapshots are locked.")


@router.get("/snapshots/locks", dependencies=[Depends(require_scope("backup:read", "storage:read"))])
def get_locks(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Each pool's "Lock new snapshots for" and what its time-locked snapshots hold (as last
    measured, when the drives were awake: this reads no pool)."""
    data = snapshot_locks.overview(get_storage_platform())
    data["can_change"] = bool(principal.has_scope("storage:admin") and is_person_session(principal))
    return data


@router.put("/snapshots/locks", dependencies=[Depends(require_scope("storage:admin"))])
def put_lock(req: LockIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sets how long new snapshots of a pool's folders are locked. Shorter or off applies to
    snapshots taken from now on: a lock already placed runs to its date."""
    _may_set_locks(principal)
    pal = get_storage_platform()
    if not snapshot_locks.can_lock(pal):
        raise HTTPException(
            status_code=409, detail="This machine's snapshots are kept by its host: Kiboto can't lock them."
        )
    if req.pool_id not in {str(getattr(p, "id", "")) for p in pal.list_pools()}:
        raise HTTPException(status_code=404, detail="No pool of that name.")
    was = snapshot_locks.set_pool_days(req.pool_id, req.days)
    return {"pool_id": req.pool_id, "days": req.days, "was": was}


@router.delete("/snapshots/schedules/{share}", dependencies=[Depends(require_scope("backup:manage", "storage:admin"))])
def remove_schedule(share: str):
    if not snaps.delete_schedule(share):
        raise HTTPException(status_code=404, detail="No schedule for that share.")
    return {"status": "deleted", "share": share}


@router.post(
    "/snapshots/schedules/{share}/run", dependencies=[Depends(require_scope("backup:manage", "storage:admin"))]
)
def run_now(share: str):
    res = snaps.take_now(share)
    if not res.get("ok"):  # not taken (or, for the private folders, not for everyone): not a 200
        raise HTTPException(status_code=409, detail=str(res.get("detail") or "The snapshot was not taken.")[:300])
    return res


@router.get("/snapshots/{name}/browse", dependencies=[Depends(require_scope("backup:read", "storage:read"))])
def browse(name: str, path: str = "", principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    try:
        return snaps.browse(name, path, principal=principal)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


@router.post(
    "/snapshots/{name}/rollback",
    dependencies=[
        Depends(require_scope("backup:manage", "storage:admin")),
        Depends(require_confirmation("snapshot.rollback")),
    ],
)
def rollback(name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Puts the whole share back as it was in this snapshot; the current state is kept as a
    snapshot first. The copy runs as a job (NREL-7): the answer carries its id."""
    try:
        return snaps.rollback(name, owner=principal.username or None, background=True)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post(
    "/snapshots/shares/{share}/convert",
    dependencies=[
        Depends(require_scope("backup:manage", "storage:admin")),
        Depends(require_confirmation("share.make_subvolume")),
    ],
)
def convert_share(share: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes a share that is a plain folder a btrfs subvolume so its snapshots work (NREL-5);
    the answer carries the job's id."""
    try:
        return snaps.convert(share, owner=principal.username or None)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post("/snapshots/{name}/restore", dependencies=[Depends(require_scope("backup:manage", "storage:admin"))])
def restore(name: str, req: RestoreIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    try:
        if name.startswith(f"{snaps.HOMES}."):
            # a person's private folder (B8b): the backup scope alone does not open someone's files
            snaps.may_restore_into(name, req.path, principal)
        return snaps.restore(name, req.path, overwrite=req.overwrite)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


# E3: each person browses and restores their own private folder's snapshots, without the backup
# scope: only "homes.<their folder>@…", and a restore goes only into their own folder
@router.get("/snapshots/mine")
def mine(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    return snaps.own_snapshots(principal)


@router.get("/snapshots/mine/{name}/browse")
def mine_browse(name: str, path: str = "", principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    try:
        snaps.is_own(name, principal)
        return snaps.browse(name, path, principal=principal)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


@router.post("/snapshots/mine/{name}/restore")
def mine_restore(name: str, req: RestoreIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    try:
        snaps.is_own(name, principal)
        snaps.may_restore_into(name, req.path, principal)
        return snaps.restore(name, req.path, overwrite=req.overwrite)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


# ST-11: what restores, rollbacks and conversions kept aside, listed in Storage; deleted only by a
# person, after a confirmation (backend/services/kept_copies.py)
@router.get("/kept-copies", dependencies=[Depends(require_scope("backup:read", "storage:read"))])
def kept_copies_list():
    """Lists the folders restores, rollbacks and conversions kept aside, with their size and age."""
    from backend.services import kept_copies

    return kept_copies.listing()


@router.delete(
    "/kept-copies/{copy_id}",
    dependencies=[
        Depends(require_scope("backup:manage", "storage:admin")),
        Depends(require_confirmation("storage.kept_copy.delete")),
    ],
)
def kept_copy_delete(copy_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes one kept copy for good, as a job; only a folder with a kept copy's name on the storage."""
    from backend.services import kept_copies

    try:
        return kept_copies.delete(copy_id, owner=principal.username or None)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\"")) from None
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
