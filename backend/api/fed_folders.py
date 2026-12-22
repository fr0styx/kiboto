"""Shared folders with friends' boxes (Friends' Kiboto F6, ADR 0028), on Away from home: the folders this
box shares with friends' boxes, and the folders friends' boxes share with this one. The rules are
services/fed_folders.py (sharing), fed_folders_dav.py (the folder server friends' boxes reach) and
fed_folders_in.py (the folders from friends' boxes).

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
from backend.services import fed_folders, fed_folders_dav, fed_folders_in, peer_link  # noqa: F401 (dav: its link ops)
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/federation/folders", tags=["Federation"])
VIEW = [Depends(require_scope("system:view"))]
CHANGE = [Depends(require_scope("system:config"))]
ID = r"^[a-f0-9]{16}$"
STATUS = {"off": 409, "no_sharing": 409, "not_found": 404, "too_many": 409, "unreachable": 502, "refused": 502}


class FolderShareIn(BaseModel):
    folder: str = Field(..., min_length=1, max_length=128, description="One of this box's shared folders")
    peer: str = Field(..., pattern=ID, description="The friend's box")
    level: Literal["read", "write"] = Field(default="read", description="To read, or to read and change")


class FolderLevelIn(BaseModel):
    level: Literal["read", "write"]


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except LinkError as e:
        status = STATUS.get(e.key, 422 if e.key.startswith("folder_") or e.key == "bad_level" else 400)
        raise ApiError(status, str(e), f"fed_{e.key}") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


def _status() -> dict[str, Any]:
    if not peer_link.friends_enabled():
        return {"on": False, "friends": [], "shareable": [], "shares": [], "incoming": []}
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
