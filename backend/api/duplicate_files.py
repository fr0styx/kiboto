"""Free up space (D3): identical files in every folder the person may read, found when they ask.

POST /fs/duplicates/scan starts the search (a job in Jobs, with Cancel); GET /fs/duplicates
pages through the person's last result, the sets that free the most space first."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import dup_finder, private_pass
from backend.services.path_access import indexed_path_checker, user_can_access_path
from backend.services.remote_guard import under_remotes

router = APIRouter(tags=["File System & Shares"])
READ = ("shares:read", "storage:read", "system:view")


class ScanRequest(BaseModel):
    # bytes; smaller files are left out (they free little and cost a read each)
    min_size: int = Field(default=dup_finder.MIN_SIZE, ge=dup_finder.SMALLEST, le=1 << 40)


def _walk_rules(principal: AuthenticatedPrincipal) -> tuple[list[str], Any, Any]:
    """Where this person's search starts, which folders it enters (those they may open, never
    another person's private folder, never a cloud folder) and in which it reads files (those they
    may read: a folder they may only pass through to reach a shared folder has none for them)."""
    from backend.api.files.search import everywhere

    readable = indexed_path_checker(principal)

    def may_enter(path: str) -> bool:
        if under_remotes(path) or private_pass.others_owner(path, principal):
            return False
        return user_can_access_path(path, principal, allow_list=True)

    def may_read(path: str) -> bool:
        return may_enter(path) and readable(path)

    return everywhere(principal), may_enter, may_read


@router.post("/fs/duplicates/scan", dependencies=[Depends(require_scope(*READ))])
async def scan_duplicates(req: ScanRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts looking for identical files in every folder the person may read. It reads every one
    of those folders, so their disks wake; it never runs by itself."""
    username = principal.username or ""
    if not username:
        raise HTTPException(status_code=403, detail="Sign in as a person to look for duplicates.")
    roots, may_enter, may_read = await asyncio.to_thread(_walk_rules, principal)
    try:
        job_id = dup_finder.start(username, roots, may_enter, may_read, req.min_size)
    except RuntimeError:
        raise HTTPException(status_code=409, detail="Kiboto is looking for your duplicates already.") from None
    return {"job_id": job_id}


@router.get("/fs/duplicates", dependencies=[Depends(require_scope(*READ))])
async def get_duplicates(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """The person's last search (result null before the first), a page of its sets, and the job
    while one runs. Reads Kiboto's own record only: no disk of the pool is touched."""
    username = principal.username or ""

    def _page() -> dict[str, Any] | None:
        data = dup_finder.last_result(username) if username else None
        return dup_finder.public(data, indexed_path_checker(principal), offset, limit) if data else None

    page = await asyncio.to_thread(_page)
    job = dup_finder.running(username) if username else None
    return {"running": bool(job), "job_id": job, "result": page, "smallest": dup_finder.SMALLEST}
