"""
Kiboto - Replication API Router
Exposes endpoints for managing automated snapshot replication pipelines.
"""

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.paging import PageParams
from backend.services.replication_engine import availability, get_replication_engine, public_key, validate

router = APIRouter(prefix="/storage/replication", tags=["Storage Replication"])


class ReplicationJobCreateRequest(BaseModel):
    name: str = Field(..., max_length=128)
    source_pool: str = Field(..., max_length=128)
    source_dataset: str = Field(default="", max_length=256)
    target_type: str = Field(default="local", pattern=r"^(local|remote_ssh|remote_wireguard)$")
    target_host: str | None = Field(default=None, max_length=256)
    target_port: int = Field(default=22, ge=1, le=65535)
    target_user: str = Field(default="root", max_length=64)
    target_pool: str = Field(..., max_length=128)
    target_dataset: str = Field(default="", max_length=256)
    bandwidth_limit_kbps: int | None = Field(default=None, ge=100)
    incremental: bool = Field(default=True)
    retention_count: int = Field(default=14, ge=1, le=365)
    schedule: str = Field(default="daily", pattern=r"^(manual|hourly|daily|weekly)$")
    hour: int = Field(default=1, ge=0, le=23)


@router.get("/jobs", dependencies=[Depends(require_scope("storage:read"))])
def list_replication_jobs() -> dict[str, Any]:
    engine = get_replication_engine()
    ok, reason = availability()
    return {"jobs": engine.list_jobs(), "available": ok, "reason": reason, "text": None}


@router.get("/key", dependencies=[Depends(require_scope("storage:admin"))])
def replication_key() -> dict[str, Any]:
    """The public key a copy to another machine signs in with: added to that machine's user."""
    try:
        return {"public_key": public_key()}
    except (OSError, RuntimeError) as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


def _available() -> None:
    """REL-5: replication runs where Kiboto manages the pools and has their tools."""
    ok, reason = availability()
    if not ok:
        raise HTTPException(status_code=409, detail=reason)


@router.post("/jobs", dependencies=[Depends(require_scope("storage:admin"))])
def create_replication_job(req: ReplicationJobCreateRequest) -> dict[str, Any]:
    _available()
    data = req.model_dump()
    try:
        validate(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    job = get_replication_engine().create_job(data)
    return {"status": "created", "job": job}


@router.get("/jobs/{job_id}", dependencies=[Depends(require_scope("storage:read"))])
def get_replication_job(job_id: str) -> dict[str, Any]:
    engine = get_replication_engine()
    job = engine.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Replication job not found")
    return {"job": job}


@router.delete("/jobs/{job_id}", dependencies=[Depends(require_scope("storage:admin"))])
def delete_replication_job(job_id: str) -> dict[str, Any]:
    engine = get_replication_engine()
    success = engine.delete_job(job_id)
    if not success:
        raise HTTPException(status_code=404, detail="Replication job not found")
    return {"status": "deleted", "job_id": job_id}


@router.post("/jobs/{job_id}/run", dependencies=[Depends(require_scope("storage:admin"))])
def run_replication_job(job_id: str) -> dict[str, Any]:
    _available()
    try:
        return get_replication_engine().run_job_async(job_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


class BringBackRequest(BaseModel):
    snapshot: str = Field(..., min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_.:@-]+$")
    # Kiboto OS: a machine the root service holds no record of yet is confirmed with your password (OS10-DOOR-5)
    current_password: str = Field(default="", max_length=256)


@router.get("/jobs/{job_id}/copies", dependencies=[Depends(require_scope("storage:admin"))])
def list_replica_copies(job_id: str) -> dict[str, Any]:
    """The job's copies on its replica, newest first, to bring one back (B11)."""
    _available()
    try:
        return {"copies": get_replication_engine().list_copies(job_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Replication job not found") from None
    except (ValueError, RuntimeError, OSError) as e:
        raise HTTPException(status_code=502, detail=f"The replica could not be read: {e}") from e


@router.post("/jobs/{job_id}/bring-back", dependencies=[Depends(require_scope("storage:admin"))])
def bring_back_replica_copy(
    job_id: str, req: BringBackRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """One copy back on this machine, as a new folder beside the source: the source and the
    replica stay as they are (B11). Runs in the background; the Jobs centre follows it. Kiboto OS:
    from another machine only one the root service holds a record of, made the first time with your
    password (409 admin_password_needed until then), checked by the root service (OS10-DOOR-5)."""
    from backend.services import replication_remotes

    _available()
    engine = get_replication_engine()
    job = engine.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Replication job not found")
    asked = replication_remotes.confirmed(job, principal.user_id or "", req.current_password)
    if asked is not None:
        return asked
    try:
        return engine.bring_back_async(job_id, req.snapshot)
    except KeyError:
        raise HTTPException(status_code=404, detail="Replication job not found") from None


@router.post(
    "/jobs/{job_id}/forget-host-key",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("replication.forget_host"))],
)
def forget_job_host_key(job_id: str) -> dict[str, Any]:
    """The other machine was reinstalled: the identity Kiboto remembered for it is forgotten, and the
    next run trusts the one it shows then."""
    from backend.services.replication_engine import forget_host

    job = get_replication_engine().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Replication job not found")
    if job.get("target_type", "local") == "local" or not job.get("target_host"):
        raise HTTPException(status_code=400, detail="A copy on this machine signs in to no other machine.")
    try:
        forgotten = forget_host(str(job["target_host"]), int(job.get("target_port") or 22))
    except (ValueError, OSError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"forgotten": forgotten, "job_id": job_id}


@router.get("/history", dependencies=[Depends(require_scope("storage:read"))])
def get_replication_history(page: PageParams = Depends()) -> dict[str, Any]:
    engine = get_replication_engine()
    rows = engine.get_history(limit=page.fetch)
    return {"history": page.slice(rows), **page.meta(len(rows))}
