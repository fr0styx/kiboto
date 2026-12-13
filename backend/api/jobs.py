"""Jobs: one list of long-running work and its history, with cancel (ARCH-4)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import (
    jobs_more,  # noqa: F401  (adds its sources to the list, NJOB-2)
    jobs_schedule,
    jobs_waits,
)
from backend.services.jobs import job_manager

router = APIRouter(tags=["Jobs"])


class JobOut(BaseModel):
    id: str
    kind: str
    title: str
    status: str
    owner: str | None = None
    percent: float | None = None
    detail: str = ""
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    can_cancel: bool = False
    # the title in the reader's language (NUX-3); without these the page only had the English
    title_id: str = ""
    title_params: dict[str, Any] = {}
    detail_id: str = ""
    detail_params: dict[str, Any] = {}
    error_id: str = ""
    error_params: dict[str, Any] = {}
    # why it waits ("drive_asleep", "busy", ...) and whether "Start now (wakes it)" may start it (jobscv-a)
    wait: str = ""
    can_start_now: bool = False


class JobList(BaseModel):
    active: list[JobOut]
    history: list[JobOut]


class JobsCleared(BaseModel):
    cleared: int


class JobCancelled(BaseModel):
    status: str
    id: str


class JobStarted(BaseModel):
    status: str
    id: str


class ScheduledJob(BaseModel):
    id: str
    kind: str
    title: str
    title_id: str = ""
    title_params: dict[str, Any] = {}
    at: float | None = None  # its next run (server clock); None: when the NAS is idle
    every: str = ""  # hourly, daily, weekly, monthly, window (in set hours), idle
    app: str = ""  # the app whose settings hold it (Start's app id)
    note_id: str = ""
    note: str = ""
    note_params: dict[str, Any] = {}


class ComingUp(BaseModel):
    items: list[ScheduledJob]
    can_change: bool  # administrators get each item's "Change ›" link


def _everyone(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal and (principal.has_scope("*") or principal.has_scope("system:manage")))


@router.get("/jobs", response_model=JobList)
def list_jobs(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Your running jobs and recent history; administrators see everyone's and system jobs."""
    return job_manager.list(owner=principal.username if principal else None, everyone=_everyone(principal))


@router.get("/jobs/coming-up", response_model=ComingUp)
def jobs_coming_up(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The household's scheduled work with its next run: backups, snapshots, drive tests, the storage
    check and Kib's reading. Everyone signed in sees it; only administrators may change it."""
    return {"items": jobs_schedule.coming_up(), "can_change": _everyone(principal)}


@router.post("/jobs/history/clear", response_model=JobsCleared)
def clear_job_history(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Clears your finished jobs from the Recent list; administrators clear everyone's."""
    return {
        "cleared": job_manager.clear_history(
            owner=principal.username if principal else None, everyone=_everyone(principal)
        )
    }


@router.post("/jobs/{job_id}/cancel", response_model=JobCancelled)
def cancel_job(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    if not job_manager.cancel(job_id, owner=principal.username if principal else None, everyone=_everyone(principal)):
        raise HTTPException(status_code=404, detail="No running job with that id that you can cancel.")
    return {"status": "cancelling", "id": job_id}


@router.post("/jobs/{job_id}/dismiss", response_model=JobsCleared)
def dismiss_job(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Removes one finished job (a failed one after a look) from your list; administrators any."""
    gone = job_manager.dismiss(job_id, owner=principal.username if principal else None, everyone=_everyone(principal))
    if not gone:
        raise HTTPException(status_code=404, detail="No finished job with that id that you can remove.")
    return {"cleared": 1}


@router.post("/jobs/{job_id}/start-now", response_model=JobStarted)
def start_job_now(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts a run that waits for sleeping drives at once: its drives wake for it. The page asks
    first. Only for those who may run it from its own app (a backup: backup managers)."""
    key = job_id.removeprefix("wait:")
    scopes = jobs_waits.scopes_for(key) if job_id.startswith("wait:") else ()
    if not scopes:
        raise HTTPException(status_code=404, detail="That job can't be started from here.")
    if not (principal and any(principal.has_scope(s) for s in scopes)):
        raise HTTPException(status_code=403, detail="You may not start this job.")
    if not jobs_waits.start_now(key):
        raise HTTPException(status_code=409, detail="That job no longer waits, or it is already running.")
    return {"status": "started", "id": job_id}
