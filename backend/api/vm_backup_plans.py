"""Scheduled machine backups (ADR 0015): plans, their runs, test starts, copies and restores, and
a machine's own dataset.

Included before backend/api/vms.py, so /vms/backup-plans is matched before /vms/{vm_id}.
"""

from __future__ import annotations

import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.services import vm_backup_plans as plans
from backend.services import vm_places

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
READ = [Depends(require_scope("vms:read", "system:config"))]
MANAGE = [Depends(require_scope("vms:manage", "system:config"))]
PlanId = Annotated[str, Path(pattern=r"^[a-f0-9]{12}$")]
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
SNAPSHOT = r"^[A-Za-z0-9_.:-]{1,200}$"


class PlanTarget(BaseModel):
    type: str = Field("local", pattern="^(local|remote_ssh)$")
    pool: str = Field(..., min_length=1, max_length=256)
    host: str | None = Field(None, max_length=256)
    port: int = Field(22, ge=1, le=65535)
    user: str | None = Field(None, max_length=32)


class PlanKeep(BaseModel):
    daily: int = Field(7, ge=0, le=400)
    weekly: int = Field(4, ge=0, le=400)
    monthly: int = Field(3, ge=0, le=400)


class PlanRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    vms: list[str] = Field(..., min_length=1, max_length=64)
    target: PlanTarget
    schedule: str = Field("daily", pattern="^(daily|weekly)$")
    hour: int = Field(1, ge=0, le=23)
    keep: PlanKeep | None = None  # 7 daily, 4 weekly, 3 monthly
    test: str = Field("monthly", pattern="^(monthly|off)$")
    enabled: bool = True


class PlanRestoreRequest(BaseModel):
    vm_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")
    snapshot: str = Field(..., pattern=SNAPSHOT)
    as_new: bool = False
    name: str | None = Field(None, max_length=64)
    # Kiboto OS: another NAS the root service holds no record of yet is confirmed with your password (OS10-DOOR-5)
    current_password: str = Field(default="", max_length=256)


def _available() -> None:
    ok, why = plans.availability()
    if not ok:
        raise HTTPException(status_code=409, detail=why)


def _plan(plan_id: str) -> dict[str, Any]:
    plan = plans.get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="No such backup plan.")
    return plan


def _refused(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


@router.get("/backup-plans", dependencies=READ)
def list_backup_plans():
    """Every plan with its machines' last copies and test, where plans can copy to, and whether
    they can run here."""
    ok, why = plans.availability()
    rows = plans.list_plans()
    vms = {str(v.get("id")): v for v in plans.all_machines()}
    pools = plans.pool_flags() if rows else {}
    return {
        "plans": [plans.view(p, vms, pools) for p in rows],
        "available": ok,
        "why_not": why,
        "targets": plans.targets() if ok else {"pools": [], "remotes": [], "machines_pool": ""},
    }


@router.post("/backup-plans", dependencies=MANAGE)
def create_backup_plan(req: PlanRequest):
    """A new plan: machines, target, schedule, copies kept (7 daily, 4 weekly, 3 monthly by default)
    and monthly test starts (on by default)."""
    _available()
    try:
        return {"plan": plans.view(plans.create(req.model_dump()))}
    except plans.PlanRefused as e:
        raise _refused(e) from e


@router.put("/backup-plans/{plan_id}", dependencies=MANAGE)
def update_backup_plan(plan_id: PlanId, req: PlanRequest):
    """Changes a plan; a new target starts new copies there (the old ones stay where they are)."""
    _plan(plan_id)
    try:
        return {"plan": plans.view(plans.update(plan_id, req.model_dump()))}
    except plans.PlanRefused as e:
        raise _refused(e) from e


@router.delete("/backup-plans/{plan_id}", dependencies=MANAGE)
def delete_backup_plan(plan_id: PlanId):
    """The plan goes; the copies it made stay on the target."""
    if not plans.delete(plan_id):
        raise HTTPException(status_code=404, detail="No such backup plan.")
    return {"status": "deleted", "plan_id": plan_id}


@router.post("/backup-plans/{plan_id}/run", dependencies=MANAGE)
def run_backup_plan(plan_id: PlanId, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Backs up the plan's machines now, as a job."""
    _available()
    _plan(plan_id)
    try:
        return plans.run_async(plan_id, owner=principal.username)
    except plans.PlanRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.post("/backup-plans/{plan_id}/test", dependencies=MANAGE)
def test_backup_plan(plan_id: PlanId, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Tests one machine's newest copy now (a hidden start here, a check on another NAS), as a job."""
    _available()
    _plan(plan_id)
    try:
        return plans.test_async(plan_id, owner=principal.username)
    except plans.PlanRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/backup-plans/{plan_id}/test-shot", dependencies=READ)
def backup_plan_test_shot(plan_id: PlanId):
    """The screen of the last test start that passed, as proof."""
    _plan(plan_id)
    path = plans.shot_path(plan_id)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="No picture of a test start.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/backup-plans/{plan_id}/copies", dependencies=MANAGE)
def backup_plan_copies(plan_id: PlanId, vm_id: str = Query(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")):
    """A machine's copies on the plan's target, newest first, to restore one."""
    _available()
    try:
        return {"copies": plans.copies(_plan(plan_id)["id"], vm_id)}
    except plans.PlanRefused as e:
        raise _refused(e) from e
    except (RuntimeError, OSError, ValueError) as e:
        raise HTTPException(status_code=502, detail=f"The copies could not be read: {e}") from e


@router.post(
    "/backup-plans/{plan_id}/restore", dependencies=[*MANAGE, Depends(require_confirmation("vm.plan_restore"))]
)
def restore_from_backup_plan(
    plan_id: PlanId, req: PlanRestoreRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """A copy back as a new machine, or over its machine while it is off (its disks kept until the
    next good backup); as a job."""
    from backend.services import replication_remotes

    _available()
    plan = _plan(plan_id)
    try:
        job = plans.job_for(plan, req.vm_id)
    except plans.PlanRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    asked = replication_remotes.confirmed(job, principal.user_id or "", req.current_password)
    if asked is not None:
        return asked
    try:
        return plans.restore_async(plan_id, req.vm_id, req.snapshot, req.as_new, req.name, owner=principal.username)
    except plans.PlanRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/{vm_id}/place", dependencies=READ)
def vm_place(vm_id: VmId):
    """Whether the machine has a dataset or subvolume of its own, and whether it can be moved into one."""
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), None)
    if vm is None:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return {**vm_places.state(vm), "problems": plans.machine_problems(vm)}


@router.post("/machines-folder/dataset", dependencies=[*MANAGE, Depends(require_confirmation("vm.place_top"))])
def move_machines_folder(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """On ZFS: the machines' folder, a plain folder, moved into a dataset of its own while every
    machine is off (a person's confirmed yes), as a job; its old folder is kept, listed in Kept copies."""
    try:
        return vm_places.move_top(owner=principal.username)
    except vm_places.PlaceRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.post("/{vm_id}/place/move", dependencies=MANAGE)
def move_vm_place(vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Moves a machine that is off into a dataset or subvolume of its own (a person's yes), as a job."""
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), None)
    if vm is None:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    try:
        return vm_places.convert(vm, owner=principal.username)
    except vm_places.PlaceRefused as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
