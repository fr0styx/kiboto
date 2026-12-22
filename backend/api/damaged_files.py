"""The files a pool error damaged, each with "Put back an earlier version" (mkt-b).

Who sees what is decided here, never by the page: an administrator of files sees every damaged
file and what has no file (pool metadata); anyone else the files they may open today, a person's
private folder staying theirs; a kid or a guest sees none. Put back follows the rules of a file's
earlier versions (file_versions): a copy beside the file for anyone who may write there, "Replace"
for administrators and for each person in their own private folder."""

import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.file_versions import restore_refusal, restore_room
from backend.api.files.common import record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import damaged_files

router = APIRouter(prefix="/storage/damaged-files", tags=["Storage Subsystem & PAL"])
READ_SCOPES = ("shares:read", "shares:user_write", "storage:read", "storage:write", "storage:admin")
WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
NOT_SHOWN = ("kid", "guest")  # a kid never; a guest changes nothing, their own folder included
PRIVATE_PASS = "private_folder_password"  # another person's private folder: the page asks the admin's password


class DamagedList(BaseModel):
    checks: list[dict[str, Any]]
    checked_at: float | None = None
    items: list[dict[str, Any]]
    handled: int = 0
    more: int = 0
    asleep: bool = False
    can_mark: bool = False  # may mark files as handled (a read-only account only reads the list)


class HandledIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    handled: bool = True


class HandledOut(BaseModel):
    id: str
    handled: bool


class PutBackIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    how: Literal["beside", "replace"] = "beside"


class PutBackOut(BaseModel):
    job: str


def _shown_to(principal: AuthenticatedPrincipal) -> None:
    if principal.role_id in NOT_SHOWN:
        raise HTTPException(status_code=403, detail="Damaged files are shown to adults and administrators.")


def _rights(principal: AuthenticatedPrincipal):
    """(may put back a copy beside it, may replace it) for a file: the earlier versions' own rules."""

    def rights(path: str) -> tuple[bool, bool]:
        if not principal.has_any_scope(*WRITE_SCOPES):
            return False, False
        out = []
        for overwrite in (False, True):
            refused = restore_refusal(path, False, principal, overwrite=overwrite)
            out.append(refused is None or getattr(refused, "error", "") == PRIVATE_PASS)
        return out[0], out[1]

    return rights


def _entry(entry_id: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    from backend.services.path_access import files_admin

    entry = damaged_files.find(entry_id, look_up=files_admin(principal))
    if entry is None or not damaged_files.sees(principal, entry):
        raise HTTPException(status_code=404, detail="That damaged file is not in the list any more.")
    return entry


@router.get("/list", response_model=DamagedList, dependencies=[Depends(require_scope(*READ_SCOPES))])
def damaged_list(handled: bool = False, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The damaged files the last checks found that this person may see, each with what they may
    do; `handled` also lists those marked as handled. No drive is woken."""
    _shown_to(principal)
    out = damaged_files.listing(principal, _rights(principal), include_handled=handled)
    return {**out, "can_mark": principal.has_any_scope(*WRITE_SCOPES)}


@router.post("/handled", response_model=HandledOut, dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def mark_handled(req: HandledIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Marks a damaged file as handled (or not). An administrator's mark hides it for everyone,
    anyone else's for them alone; a later check that finds it again shows it again."""
    from backend.services.path_access import files_admin

    _shown_to(principal)
    entry = _entry(req.id, principal)
    damaged_files.mark_handled(entry, str(principal.username or ""), files_admin(principal), req.handled)
    return {"id": req.id, "handled": req.handled}


@router.post("/put-back", response_model=PutBackOut, dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def put_back(req: PutBackIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Puts the newest good copy back, as a job: beside the file as "<name> (restored)", or over
    it (`how` "replace"; the damaged file goes to the Recycle Bin). Refused like an earlier
    version's restore (403) for someone who may not write there or replace it."""
    _shown_to(principal)
    entry = _entry(req.id, principal)
    path = entry["path"]
    if entry["kind"] != "file" or not path:
        raise HTTPException(status_code=409, detail="This damaged item has no file to put back.")
    overwrite = req.how == "replace" and os.path.lexists(path)
    refused = restore_refusal(path, False, principal, overwrite=overwrite)
    if refused is not None:
        raise refused
    try:
        need = os.lstat(path).st_size
    except OSError:
        need = 0
    with restore_room(principal, os.path.dirname(path), need):
        pass  # room for it now: the pool's last free gigabyte and the person's space

    def done(result: dict[str, Any]) -> None:
        if result.get("state") == "done":
            how = "in its place; the damaged file is in the Recycle Bin" if result.get("in_bin") else "beside it"
            record_activity(
                "restore", str(result.get("to") or path), principal, detail=f"a good copy of a damaged file, {how}"
            )

    job = damaged_files.start_put_back(entry, overwrite, str(principal.username or ""), done)
    return {"job": job}
