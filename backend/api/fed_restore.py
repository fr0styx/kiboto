"""The friend backup code and restoring from a friend's box (Friends' Kiboto F5, ADR 0028), on Away from
home. The rules are services/fed_code.py (the code), fed_restore_host.py (the box that keeps a friend's
backup) and fed_restore.py (a new box bringing its backup back).

Reading needs system:view; every change system:config. Making a code and a restore invite also need a
superadmin's own password. The code is in one answer only, the one that makes it; nothing else ever
gives it back. Bringing back the settings is Backup's own step (restore-settings), with its password."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

from backend.api.federation import PasswordIn, superadmin_password  # gitleaks:allow (a function name)
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import fed_code, fed_restore, fed_restore_host, offsite_backup, peer_link
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/federation", tags=["Federation"])
VIEW = [Depends(require_scope("system:view"))]
CHANGE = [Depends(require_scope("system:config"))]
PEER = r"^[a-f0-9]{16}$"
STATUS = {
    "off": 409,
    "no_backup": 409,
    "no_code": 409,
    "not_given": 404,
    "not_found": 404,
    "not_both": 409,
    "exists": 409,
    "too_many": 409,
    "no_tailnet": 409,
    "expired": 410,
    "no_invite": 410,
    "busy": 429,
    "unreachable": 502,
    "refused": 502,
}


def _refused(e: LinkError) -> ApiError:
    return ApiError(STATUS.get(e.key, 400), str(e), f"fed_{e.key}")


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except LinkError as e:
        raise _refused(e) from None
    except offsite_backup.BusyError as e:
        raise ApiError(409, str(e), "fed_busy") from None
    except offsite_backup.ResticError as e:
        raise ApiError(502, str(e), "fed_restic") from None
    except (ValueError, KeyError) as e:
        raise ApiError(400, str(e).strip("'"), "fed_bad_restore") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


def _status() -> dict[str, Any]:
    if not peer_link.friends_enabled():
        return {"on": False}
    return {
        "on": True,
        "code": fed_code.status(),
        "given": fed_restore_host.status(),
        **fed_restore.status(),
    }


@router.get("/restore", dependencies=VIEW)
async def friends_restore():
    """The friend backup code (made, written down, set up at which friends' boxes: never the code itself),
    whether each friend's box given space here set its code up, restores waiting for the code, and the
    backups on friends' boxes that can be brought back."""
    return await _run(_status)


@router.post("/code", dependencies=CHANGE)
async def make_code(
    req: PasswordIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Makes this box's friend backup code (a superadmin's password), or a new one that replaces it: the
    code is in this answer only, to print or write down. 409 fed_no_backup until this box backs up to a
    friend's box."""
    await superadmin_password(request, req.current_password)
    return await _run(fed_code.make, _actor(principal))


@router.post("/code/written", dependencies=CHANGE)
async def code_written(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The code was written down or printed: no more reminders."""
    await _run(fed_code.written, _actor(principal))
    return {"ok": True}


@router.post("/restore/invites/{peer}", dependencies=CHANGE)
async def restore_invite(
    req: PasswordIn,
    request: Request,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A restore invite for the new box of a friend whose backup is kept here (a superadmin's password):
    like any invite it works once, for 24 hours. 409 fed_no_code when that box never set its code up here."""
    await superadmin_password(request, req.current_password)
    return await _run(fed_restore_host.restore_invite, peer, _actor(principal))


class RestoreJoinIn(BaseModel):
    invite: str = Field(min_length=10, max_length=600)


@router.post("/restore/join", dependencies=CHANGE)
async def restore_join(req: RestoreJoinIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Takes a friend's restore invite: the check numbers to read on a call, then the code."""
    return await _run(fed_restore.take, req.invite, _actor(principal))


class ClaimIn(BaseModel):
    code: str = Field(min_length=36, max_length=80, description="The friend backup code, as printed")


@router.post("/restore/{peer}/claim", dependencies=CHANGE)
async def restore_claim(
    req: ClaimIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Proves the friend backup code to that friend's box and connects the backup it keeps: its versions,
    settings copies and the shared folders here to restore into. 400 fed_bad_code when it does not fit."""
    return await _run(fed_restore.claim, peer, req.code, _actor(principal))


@router.get("/restore/{peer}", dependencies=VIEW)
async def restore_contents(peer: str = Path(..., pattern=PEER)):
    """What the backup on that friend's box holds: versions with their folders, and settings copies."""
    return await _run(fed_restore.contents, peer)


class BringBackIn(BaseModel):
    snapshot: str = Field(min_length=6, max_length=64)
    folders: list[str] = Field(min_length=1, max_length=200)
    place: str = Field(
        default="new", pattern=r"^(new|back)$", description="new: into a new folder; back: where they were"
    )
    into: str = Field(default="", max_length=4096, description="For new: the shared folder the new folder goes in")


@router.post("/restore/{peer}/files", dependencies=CHANGE)
async def restore_files(
    req: BringBackIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Brings back folders of a version as one job: into a new folder (by default), or back where they were
    (only folders that are there; files already there are kept)."""
    args = (peer, req.snapshot, req.folders, req.place, req.into, _actor(principal) or None)
    return await _run(fed_restore.bring_back, *args)
