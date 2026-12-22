"""Albums shared with friends' boxes (Friends' Kiboto F9, ADR 0028), as Photos shows them. The rules are
services/fed_albums.py (the sharing box), fed_albums_add.py (photos a friend's box adds) and
fed_albums_in.py (the albums friends' boxes share with this one).

An album's maker shares it with a friend's box this box allows Sharing, to view or to view and add.
An administrator picks who here sees each friend's album and whether they may add; each person gets the
lower of both boxes' levels (kids look, guests only when named, to look)."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import fed_albums, fed_albums_add, fed_albums_in, peer_link  # noqa: F401 (add: its link ops)
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/photos/friends", tags=["Photos"])

READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
WRITE = Depends(require_scope("shares:user_write", "files:write", "storage:admin"))
MANAGE = Depends(require_scope("system:config"))
ID = r"^[a-f0-9]{16}$"
ITEM = r"^[a-f0-9]{20}$"
LINK_STATUS = {"off": 409, "not_found": 404, "no_sharing": 409, "unreachable": 502}
PICTURE_HEADERS = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}


class FriendAlbumShareIn(BaseModel):
    album: str = Field(..., pattern=ID)
    peer: str = Field(..., pattern=ID, description="The friend's box")
    level: Literal["view", "add"] = "view"
    folder: str = Field(default="", max_length=4096, description="With view and add: where added photos go")
    room: Literal["small", "medium", "large"] = "medium"


class FriendAlbumSharePatch(BaseModel):
    level: Literal["view", "add"] | None = None
    folder: str | None = Field(default=None, max_length=4096)
    room: Literal["small", "medium", "large"] | None = None


class FriendAlbumPeopleIn(BaseModel):
    members: list[str] | None = Field(default=None, max_length=200)
    everyone: bool | None = None
    level: Literal["view", "add"] | None = Field(default=None, description="This box's level for its people")


class FriendAlbumPathsIn(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=fed_albums_in.MAX_ADD)


class FriendAlbumItemsIn(BaseModel):
    items: list[str] = Field(..., min_length=1, max_length=fed_albums_add.MAX_REMOVE)


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except fed_albums.Refused as e:
        raise ApiError(e.status, str(e), e.code) from None
    except LinkError as e:
        raise ApiError(LINK_STATUS.get(e.key, 400), str(e), f"fed_{e.key}") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


@router.get("", dependencies=[READ])
async def photos_friends(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether Friends' Kiboto is on and whether this person may share albums with a friend's box."""
    on = await _run(peer_link.friends_enabled)
    return {"on": on, "can_share": await _run(fed_albums.can_share_any, principal) if on else False}


@router.get("/shares", dependencies=[READ])
async def photos_friends_shares(
    album: str = Query(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """How one album is shared with friends' boxes, for its maker: the boxes, the shares, the rooms."""
    return await _run(fed_albums.shares_of, album, principal)


@router.post("/shares", dependencies=[WRITE])
async def photos_friends_share(
    body: FriendAlbumShareIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Shares an album with a friend's box: to view, or to view and add (into `folder`, within `room`).
    Only its maker; the same album and box again changes how it is shared. 409 fed_no_sharing when this
    box does not allow that box Sharing."""
    args = (principal, body.album, body.peer, body.level, body.folder, body.room, _actor(principal))
    return {"share": await _run(fed_albums.share, *args)}


@router.patch("/shares/{share_id}", dependencies=[WRITE])
async def photos_friends_change(
    body: FriendAlbumSharePatch,
    share_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Changes how an album is shared; the friend's box takes it at its next look."""
    args = (principal, share_id, body.level, body.folder, body.room, _actor(principal))
    return {"share": await _run(fed_albums.change, *args)}


@router.delete("/shares/{share_id}", dependencies=[WRITE])
async def photos_friends_stop(
    share_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Stops sharing an album; the friend's box drops its copy. Photos it added stay here."""
    await _run(fed_albums.stop, principal, share_id, _actor(principal))
    return {"status": "ok"}


@router.get("/albums", dependencies=[READ])
async def photos_friends_albums(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The albums friends' boxes share with this one that this person sees; administrators every one
    (its name and people; its photos only when they are among them)."""
    return {"albums": await _run(fed_albums_in.albums_for, principal)}


@router.get("/albums/{album_id}", dependencies=[READ])
async def photos_friends_album(
    album_id: str = Path(..., pattern=ID), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """One friend's album: its photos by opaque id, newest added first, and what this person may do."""
    return await _run(fed_albums_in.album_for, album_id, principal)


@router.get("/albums/{album_id}/thumb/{item}", dependencies=[READ])
async def photos_friends_thumb(
    album_id: str = Path(..., pattern=ID),
    item: str = Path(..., pattern=ITEM),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A photo's small picture, kept on this box (asks nothing of the friend's box)."""
    data = await _run(fed_albums_in.thumb, album_id, item, principal)
    if data is None:
        raise ApiError(404, "No small picture yet.", "fedalb_no_thumb")
    return Response(content=data, media_type="image/webp", headers=PICTURE_HEADERS)


@router.get("/albums/{album_id}/photo/{item}", dependencies=[READ])
async def photos_friends_photo(
    album_id: str = Path(..., pattern=ID),
    item: str = Path(..., pattern=ITEM),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A screen-size copy without metadata, asked for over the link now."""
    data = await _run(fed_albums_in.photo, album_id, item, principal)
    return Response(content=data, media_type="image/webp", headers=PICTURE_HEADERS)


@router.post("/albums/{album_id}/add", dependencies=[WRITE])
async def photos_friends_add(
    body: FriendAlbumPathsIn,
    album_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Sends photos of this box to a friend's album shared to view and add: a job in Tasks."""
    return {"job": await _run(fed_albums_in.start_add, album_id, body.paths, principal)}


@router.post("/albums/{album_id}/remove", dependencies=[WRITE])
async def photos_friends_remove(
    body: FriendAlbumItemsIn,
    album_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Takes out photos this box added (they go to the friend's box's Recycle Bin)."""
    return {"removed": await _run(fed_albums_in.remove, album_id, body.items, principal)}


@router.patch("/albums/{album_id}", dependencies=[MANAGE])
async def photos_friends_people(
    body: FriendAlbumPeopleIn,
    album_id: str = Path(..., pattern=ID),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Who here sees a friend's album (people, or everyone at home; guests only when named) and whether
    they may add (the lower of both boxes' levels counts)."""
    return {"album": await _run(fed_albums_in.set_people, album_id, body.members, body.everyone, body.level)}


@router.post("/sync", dependencies=[MANAGE])
async def photos_friends_sync(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Reads the friends' albums again now (otherwise every 15 minutes, and soon after they change)."""
    return {"changed": await _run(fed_albums_in.pull_due, float("inf"))}
