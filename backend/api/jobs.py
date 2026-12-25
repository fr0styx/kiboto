"""Jobs: one list of long-running work and its history, with cancel (ARCH-4)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import (
    jobs_more,  # noqa: F401  (adds its sources to the list, NJOB-2)
    jobs_schedule,
    jobs_waits,
    script_jobs,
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
    # jobscv-b: a partly done job's skipped items and how Retry skipped redoes them; why a backup
    # failed (a reason code the page gives advice for); whether Pause and Resume keep its place
    skipped: list[dict[str, Any]] = []
    skipped_n: int = 0
    retry: str = ""
    retry_with: dict[str, Any] = {}
    reason: str = ""
    can_pause: bool = False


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
    every: str = ""  # hourly, 6h, daily, weekly, monthly, window (in set hours), idle
    app: str = ""  # the app whose settings hold it (Start's app id)
    note_id: str = ""
    note: str = ""
    note_params: dict[str, Any] = {}


class ComingUp(BaseModel):
    items: list[ScheduledJob]
    can_change: bool  # administrators get each item's "Change ›" link


def _everyone(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal and (principal.has_scope("*") or principal.has_scope("system:manage")))


def _hidden(principal: AuthenticatedPrincipal) -> tuple[str, ...]:
    """The kinds of job this person does not see: the main administrator's own scripts, but to them."""
    return () if script_jobs.visible(principal) else (script_jobs.KIND,)


@router.get("/jobs", response_model=JobList, response_model_exclude_defaults=True)
def list_jobs(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Your running jobs and recent history; administrators see everyone's and system jobs (the
    main administrator's own scripts only they see)."""
    found = job_manager.list(owner=principal.username if principal else None, everyone=_everyone(principal))
    hidden = _hidden(principal)
    return {part: [j for j in jobs if j.get("kind") not in hidden] for part, jobs in found.items()}


@router.get("/jobs/coming-up", response_model=ComingUp)
def jobs_coming_up(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The household's scheduled work with its next run: backups, snapshots, drive tests, the storage
    check and Kib's reading, and the main administrator's own scripts for them. Everyone signed in
    sees it; only administrators may change it."""
    items = jobs_schedule.coming_up(with_scripts=script_jobs.visible(principal))
    return {"items": items, "can_change": _everyone(principal)}


@router.post("/jobs/history/clear", response_model=JobsCleared)
def clear_job_history(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Clears your finished jobs from the Recent list; administrators clear everyone's."""
    return {
        "cleared": job_manager.clear_history(
            owner=principal.username if principal else None, everyone=_everyone(principal), unseen=_hidden(principal)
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
    hidden = (job_manager.finished(job_id) or {}).get("kind") in _hidden(principal)
    gone = not hidden and job_manager.dismiss(
        job_id, owner=principal.username if principal else None, everyone=_everyone(principal)
    )
    if not gone:
        raise HTTPException(status_code=404, detail="No finished job with that id that you can remove.")
    return {"cleared": 1}


def _may(principal: AuthenticatedPrincipal):
    return lambda scopes: bool(principal and any(principal.has_scope(s) for s in scopes))


def _pause(job_id: str, on: bool, principal: AuthenticatedPrincipal) -> dict[str, str]:
    owner = None if _everyone(principal) else (principal.username if principal else "")
    if not job_manager.pause(job_id, on, owner=owner, may=_may(principal)):
        raise HTTPException(status_code=404, detail="No job with that id that you can pause or resume.")
    return {"status": "paused" if on else "running", "id": job_id}


@router.post("/jobs/{job_id}/pause", response_model=JobCancelled)
def pause_job(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Holds a running job where it is: backups, the thumbnail and face passes, and a scrub where its
    file system keeps the place. Nothing is stopped or starts over. Your own jobs; administrators any."""
    return _pause(job_id, True, principal)


@router.post("/jobs/{job_id}/resume", response_model=JobCancelled)
def resume_job(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Lets a paused job go on from where it was."""
    return _pause(job_id, False, principal)


# a partly done job's kind -> the scopes its own "run again" asks for
RETRY_SCOPES = {
    "backup": ("backup:write", "backup:manage", "system:config"),
    "apps": ("containers:manage",),
}


@router.post("/jobs/{job_id}/retry-skipped", response_model=JobStarted)
def retry_skipped(job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts a job for only what a partly done backup or app update left out (Files' copies and
    moves are sent again through Files' own transfer, with its checks). Answers the new job's id."""
    job = job_manager.finished(job_id)
    if not job or job.get("status") != "partial" or job.get("retry") not in RETRY_SCOPES:
        raise HTTPException(status_code=404, detail="That job has nothing to retry from here.")
    if not _may(principal)(RETRY_SCOPES[job["retry"]]):
        raise HTTPException(status_code=403, detail="You may not run this again.")
    owner = principal.username if principal else None
    if job["retry"] == "backup":
        from backend.services import backup_engine

        try:
            new_id = backup_engine.retry_skipped(job_id.split(":")[1], job_manager, owner)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"status": "started", "id": new_id}
    from backend.services import update_runs

    apps = [str(s.get("path") or "") for s in job.get("skipped") or [] if s.get("path")]
    res = update_runs.start_update_all(owner, only=apps)
    if res.get("status") != "started":
        raise HTTPException(status_code=409, detail="Those apps have no new version now, or apps are being updated.")
    return {"status": "started", "id": str(res.get("job_id") or "")}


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
