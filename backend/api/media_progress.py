"""The player's personal side: where each person stopped (and Continue watching), the next
episode, and their switches for TMDb and OpenSubtitles (both off until they turn them on).

backend/services/watch_progress.py, media_sidecars.py, media_online.py and tmdb.py do the work."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, SaidError, said
from backend.services import media_online, media_sidecars, watch_progress
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Media player"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))


def _file(path: str, principal: AuthenticatedPrincipal) -> str:
    from backend.api.files.media_player import readable_file

    return readable_file(path, principal)


def _user(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


class ProgressIn(BaseModel):
    position: float = Field(ge=0, le=7 * 24 * 3600)
    duration: float = Field(default=0, ge=0, le=7 * 24 * 3600)
    finished: bool | None = None


@router.get("/media/progress", dependencies=[READ])
async def get_progress(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Where this person stopped in the file ({position: 0} when never played); a renamed or moved
    file keeps its place (it is known by its content)."""
    target = await asyncio.to_thread(_file, path, principal)
    found = await asyncio.to_thread(watch_progress.get, _user(principal), target)
    return found or {"path": target, "position": 0.0, "duration": 0.0, "finished": False, "updated": None}


@router.put("/media/progress", dependencies=[READ])
async def put_progress(path: str, body: ProgressIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Keeps where this person is in the file; past 92% of the length it counts as finished. For a
    person who uses Jellyfin on the TV, the place goes there a minute after the video stops."""
    from backend.services import jellyfin_watch

    target = await asyncio.to_thread(_file, path, principal)
    saved = await asyncio.to_thread(
        watch_progress.put, _user(principal), target, body.position, body.duration, body.finished
    )
    await asyncio.to_thread(jellyfin_watch.soon, _user(principal))
    return saved


@router.get("/media/progress/folder", dependencies=[READ])
def folder_progress(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """This person's places in the files directly inside a folder, for the marks on video
    thumbnails ({items: [{path, position, duration, finished}]}). Read from the progress database
    by the path each file was last played from; no file is opened, so no disk wakes."""
    from backend.api.files.common import contained
    from backend.services.path_access import check_user_path_access

    check_user_path_access(path, principal, allow_list=True)  # files in it are checked one by one below
    folder = contained(path, must_exist=False)
    readable = indexed_path_checker(principal)
    items = [i for i in watch_progress.in_folder(_user(principal), folder) if readable(i["path"])]
    return {"items": items}


def _art(path: str) -> str:
    return "/api/fs/media/art?" + urlencode({"path": path, "kind": "poster"})


@router.get("/media/continue", dependencies=[READ])
def continue_watching(limit: int = 20, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What this person started and has not finished, newest first, only files they can still open
    (checked by the share rules, without touching the disks)."""
    from backend.services import video_ratings

    readable = indexed_path_checker(principal)
    items = watch_progress.recent_unfinished(_user(principal), readable, max(1, min(limit, 50)))
    if video_ratings.gate(_user(principal)) is not None:  # an age limit (Videos P2)
        items = [i for i in items if video_ratings.allows_path(_user(principal), i["path"])]
    return {"items": [{**i, "name": i["path"].rsplit("/", 1)[-1], "poster_url": _art(i["path"])} for i in items]}


@router.get("/media/next", dependencies=[READ])
def next_media(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The next episode (SxxEyy, across season folders), else the next video in the folder;
    {"next": null} at the end."""
    target = _file(path, principal)
    found = media_sidecars.next_item(target)
    if found is None:
        return {"next": None}
    from backend.services import video_ratings

    readable = indexed_path_checker(principal)
    if not readable(found["path"]) or not video_ratings.allows_path(_user(principal), found["path"]):
        return {"next": None}
    return {
        "next": {**found, "name": found["path"].rsplit("/", 1)[-1], "details": media_sidecars.details(found["path"])}
    }


class ServiceIn(BaseModel):
    enabled: bool | None = None
    key: str | None = Field(default=None, max_length=1000)
    username: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None, max_length=200)


class OnlineIn(BaseModel):
    tmdb: ServiceIn | None = None
    opensubtitles: ServiceIn | None = None


@router.get("/media/online", dependencies=[READ])
def get_online(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """This person's TMDb and OpenSubtitles switches; keys are only said to be set."""
    return {**media_online.public(_user(principal)), "allowed": principal.role_id not in media_online.NO_OUTSIDE_ROLES}


@router.put("/media/online", dependencies=[READ])
def put_online(body: OnlineIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Turns TMDb or OpenSubtitles on or off for this person and keeps their key (sealed)."""
    if principal.role_id in media_online.NO_OUTSIDE_ROLES:
        raise ApiError(
            403,
            "Outside services are not available for this account.",
            "outside_not_allowed",
            text=said("media_online_kid"),
        )
    changes = {k: v.model_dump() for k, v in (("tmdb", body.tmdb), ("opensubtitles", body.opensubtitles)) if v}
    try:
        saved = media_online.save(_user(principal), changes)
    except SaidError as e:
        raise ApiError(400, str(e), "media_online_refused", text=e.text) from e
    return {**saved, "allowed": True}


class LookupIn(BaseModel):
    path: str = Field(max_length=4096)


@router.post("/media/online/lookup", dependencies=[READ])
def online_lookup(body: LookupIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Looks the video up on TMDb now (for a person with TMDb on) and returns what was found."""
    from backend.services import tmdb

    target = _file(body.path, principal)
    if media_online.credentials(_user(principal), "tmdb") is None:
        raise HTTPException(status_code=409, detail="TMDb is off")
    found = tmdb.lookup(target, _user(principal))
    if not found or not found.get("found"):
        return {"found": False}
    return {k: found.get(k) for k in ("found", "title", "show", "year", "plot")}
