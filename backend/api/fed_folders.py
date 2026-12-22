"""Shared folders with friends' boxes (Friends' Kiboto F6, ADR 0028), on Away from home: the folders this
box shares with friends' boxes, and the folders friends' boxes share with this one. The rules are
services/fed_folders.py (sharing), fed_folders_dav.py (the folder server friends' boxes reach),
fed_folders_in.py (the folders from friends' boxes) and fed_folders_sync.py (a friend's folder kept in step
with a folder here, F7: a dry run first, then a two-way sync, or a one-way pull for a folder given to read).

Reading needs system:view; every change system:config. Nothing is shared until an administrator shares
it here, and a friend's folder opens to nobody here until an administrator picks its people (the cloud
folder's access dialog, /cloud/folders/{name}/access). Nothing runs while Friends' Kiboto is off."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import (  # noqa: F401 (dav: its link ops)
    fed_folders,
    fed_folders_dav,
    fed_folders_in,
    fed_folders_sync,
    peer_link,
)
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/federation/folders", tags=["Federation"])
VIEW = [Depends(require_scope("system:view"))]
CHANGE = [Depends(require_scope("system:config"))]
ID = r"^[a-f0-9]{16}$"
STATUS = {
    "off": 409,
    "no_sharing": 409,
    "folder_taken": 409,
    "not_found": 404,
    "too_many": 409,
    "unreachable": 502,
    "refused": 502,
}


class FolderShareIn(BaseModel):
    folder: str = Field(..., min_length=1, max_length=128, description="One of this box's shared folders")
    peer: str = Field(..., pattern=ID, description="The friend's box")
    level: Literal["read", "write"] = Field(default="read", description="To read, or to read and change")


class FolderLevelIn(BaseModel):
    level: Literal["read", "write"]


class FolderSyncIn(BaseModel):
    target: str = Field(..., min_length=1, max_length=128, description="The shared folder here to keep it in")
    sub: str = Field(default="", max_length=512, description="A folder inside it (made when not there)")
    every_hours: int = Field(default=6, ge=1, le=168, description="How often it runs")
    max_delete: int = Field(default=25, ge=1, le=100, description="The most a run may delete, in per cent")
    limit_mb_s: float = Field(default=0, ge=0, le=1000, description="Its own speed limit in MB/s (0: none)")


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except LinkError as e:
        status = STATUS.get(e.key, 422 if e.key.startswith("folder_") or e.key == "bad_level" else 400)
        if e.key.startswith("sync_"):
            status = 409
        raise ApiError(status, str(e), f"fed_{e.key}") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


def _status() -> dict[str, Any]:
    if not peer_link.friends_enabled():
        return {"on": False, "friends": [], "shareable": [], "shares": [], "incoming": [], "syncs": []}
    friends = []
    for row in peer_link.status()["links"]:
        if row.get("origin") == "friend":
            friends.append(
                {"id": row["id"], "name": row.get("name") or "", "sharing": fed_folders.sharing_allowed(row["id"])}
            )
    return {
        "on": True,
        "friends": sorted(friends, key=lambda f: str(f["name"]).lower()),
        "shareable": fed_folders.shareable(),
        "shares": fed_folders.shares(),
        "incoming": fed_folders_in.shown(),
        "syncs": fed_folders_sync.shown(),
    }


@router.get("", dependencies=VIEW)
async def friends_folders():
    """The friends' boxes (and whether this box allows them Sharing), the shared folders that may be
    shared, how they are shared (with the last change a friend's box made), and the folders friends'
    boxes share with this one with who here may open them."""
    return await _run(_status)


@router.post("/shares", dependencies=CHANGE)
async def friends_folders_share(
    body: FolderShareIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Shares a shared folder with a friend's box, to read or to read and change (the same folder and box
    again changes its level). 409 fed_no_sharing when this box does not allow that box Sharing; 422 for
    a folder that is never shared (private, encrypted, the system's or Kiboto's own)."""
    return {"share": await _run(fed_folders.share, body.folder, body.peer, body.level, _actor(principal))}


@router.patch("/shares/{share_id}", dependencies=CHANGE)
async def friends_folders_change(
    body: FolderLevelIn,
    share_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Changes how a folder is shared; to read only closes the friend's open connections at once."""
    return {"share": await _run(fed_folders.change, share_id, body.level, _actor(principal))}


@router.delete("/shares/{share_id}", dependencies=CHANGE)
async def friends_folders_stop(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Stops sharing a folder: refused from the next request, its connections closed; the friend's box
    lets go of it."""
    await _run(fed_folders.stop, share_id, _actor(principal))
    return {"status": "ok"}


@router.post("/sync", dependencies=CHANGE)
async def friends_folders_sync():
    """Reads what friends' boxes share with this one again now (otherwise every 15 minutes, and soon after
    they change it)."""
    return {"changed": await _run(fed_folders_in.pull_due, float("inf"))}


# --- keeping a friend's folder in step here (F7) ---------------------------------------------------------------
@router.put("/in/{share_id}/sync", dependencies=CHANGE)
async def friends_folder_keep(
    body: FolderSyncIn,
    share_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Keeps a friend's folder in step with a folder here (made when not there): two-way when the friend's box
    lets this one change it, else a one-way pull. Nothing runs before its dry run was seen and started.
    The same folder again changes how; a new place means a new dry run. 422 for a folder here that can't be
    used (private, encrypted, the system's or Kiboto's own, a link), 409 fed_folder_taken when another
    friend's folder is kept in step there."""
    args = (share_id, body.target, body.sub, body.every_hours, body.max_delete, body.limit_mb_s, _actor(principal))
    return {"sync": await _run(fed_folders_sync.setup, *args)}


@router.post("/in/{share_id}/sync/preview", dependencies=CHANGE)
async def friends_folder_keep_preview(share_id: str = Path(..., pattern=ID)):
    """The dry run: what the next run would copy each way, delete here and there, and keep twice (each file
    changed on both boxes, with the name the friend's version will be kept under). 409 when it can't run now
    (stopped, Friends' Kiboto off, the friend's box away, the folder no longer shared like this)."""
    return {"preview": await _run(fed_folders_sync.preview, share_id)}


@router.post("/in/{share_id}/sync/start", dependencies=CHANGE)
async def friends_folder_keep_start(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Starts keeping it in step after its dry run (of the last day) was seen."""
    return {"sync": await _run(fed_folders_sync.approve, share_id, _actor(principal))}


@router.post("/in/{share_id}/sync/run", dependencies=CHANGE)
async def friends_folder_keep_run(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Runs it now, as a job in Jobs (otherwise every few hours)."""
    return await _run(fed_folders_sync.run_now, share_id, _actor(principal))


@router.delete("/in/{share_id}/sync", dependencies=CHANGE)
async def friends_folder_keep_stop(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """No longer keeps it in step (a run in progress ends); the copy here stays."""
    await _run(fed_folders_sync.stop, share_id, _actor(principal))
    return {"status": "ok"}
