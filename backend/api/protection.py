"""Protection jobs (B12a, REL-12): backups, snapshots and scrubs with their state, the
monthly scrub switch per pool, and when the monthly checks run (setcv-b)."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.storage import PoolId
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.services import protection_jobs

router = APIRouter(tags=["backup"])


class ScrubSwitch(BaseModel):
    enabled: bool


class ScrubWhen(BaseModel):
    """rolling: 30 days after a pool's last check (as before); first-sat / first-sun: the first
    Saturday or Sunday of the month; 1-28: that day of the month. The hour is the NAS's local time."""

    day: str = Field(pattern=r"^(rolling|first-sat|first-sun|[1-9]|1[0-9]|2[0-8])$")
    hour: int = Field(ge=0, le=23)


@router.get("/protection/jobs", dependencies=[Depends(require_scope("backup:read", "storage:read", "system:view"))])
async def list_protection_jobs() -> dict[str, Any]:
    return {
        "jobs": await asyncio.to_thread(protection_jobs.jobs),
        "scrub_when": await asyncio.to_thread(protection_jobs.scrub_when),
    }


@router.put(
    "/protection/scrub-schedule",
    dependencies=[Depends(require_scope("storage:admin"))],
    response_model=ScrubWhen,
)
async def set_scrub_schedule(req: ScrubWhen) -> dict[str, Any]:
    """When every pool's monthly check runs: no drive is touched until then."""
    return await asyncio.to_thread(protection_jobs.set_scrub_when, req.day, req.hour)


@router.put("/protection/scrub/{pool_id}", dependencies=[Depends(require_scope("storage:admin"))])
async def set_monthly_scrub(
    pool_id: PoolId,
    req: ScrubSwitch,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    from backend.hardware.pal_storage import get_storage_platform

    pools = {p.id: p for p in await asyncio.to_thread(get_storage_platform().list_pools)}
    pool = pools.get(pool_id)
    if pool is None:
        raise HTTPException(status_code=404, detail="No such pool")
    if req.enabled and protection_jobs.needs_wake_confirmation(pool):
        # a scrub reads every disk: spinning disks wake up for it once a month
        confirm_or_raise(request, principal, "pool.scrub_schedule", pool_id)
    return {"pool": pool_id, **protection_jobs.set_scrub(pool_id, req.enabled)}
