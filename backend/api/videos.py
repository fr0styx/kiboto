"""The Videos app: its home (Continue watching, Recently added, the person's video folders), a
folder's videos and a search by name, all read from Kib's index and the watch-progress database
without listing a folder or opening a video; posters that never wake a sleeping drive; and
captions made by Kib on request (P1).

backend/services/video_library.py and auto_captions.py do the work."""

from __future__ import annotations

import asyncio
import hashlib
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, said
from backend.services import ai_access, auto_captions, video_library, watch_progress
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))


def _user(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def _clean(path: str) -> str:
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    if not norm.startswith("/") or "\x00" in norm:
        raise HTTPException(status_code=400, detail="An absolute path is needed")
    return norm


def _continue(principal: AuthenticatedPrincipal, readable: Any) -> list[dict[str, Any]]:
    rows = watch_progress.recent_unfinished(_user(principal), readable, 20)
    return [
        {**r, "name": r["path"].rsplit("/", 1)[-1], "poster_url": video_library.poster_url(r["path"])}
        for r in rows
        if video_library.is_video(r["path"])
    ]


@router.get("/videos/home", dependencies=[READ])
def videos_home(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Continue watching, Recently added and the person's video folders ({continue, recent,
    folders, indexed}); `indexed` is false while Kib has no index of the folders yet."""
    readable = indexed_path_checker(principal)
    places = video_library.places(_user(principal))
    where = video_library.access_clause(principal)
    return {
        "continue": _continue(principal, readable),
        "recent": video_library.recent(readable, places, where=where),
        "folders": video_library.folders(readable, places, where=where),
        "indexed": video_library.indexed(),
    }


@router.get("/videos/folder", dependencies=[READ])
def videos_folder(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The videos of one folder as the index and the person's places know them ({path, name,
    items}); the folder is not listed, so its drive stays asleep."""
    folder = _clean(path)
    readable = indexed_path_checker(principal)
    if not readable(folder):
        raise HTTPException(status_code=404, detail="No such folder")
    items = video_library.folder_items(folder, readable, video_library.places(_user(principal)))
    return {"path": folder, "name": folder.rsplit("/", 1)[-1] or folder, "items": items}


@router.get("/videos/search", dependencies=[READ])
def videos_search(q: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The person's videos whose name holds the words ({items}), from the index and their places."""
    readable = indexed_path_checker(principal)
    where = video_library.access_clause(principal)
    return {"items": video_library.search(q, readable, video_library.places(_user(principal)), where)}


def _render_poster(path: str, principal: AuthenticatedPrincipal) -> bytes | None:
    from backend.api.files.media_player import readable_file
    from backend.services import media_art

    target = readable_file(path, principal)
    return media_art.render(target, "poster", video_library.POSTER_SIZE, principal.username or "")


@router.get("/videos/poster", dependencies=[READ])
async def videos_poster(
    path: str,
    request: Request,
    v: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A video's poster as WebP. While its drive sleeps only a picture already in the cache is
    given (404 otherwise, and the app shows a plain card), so the drive stays asleep."""
    norm = _clean(path)
    if not indexed_path_checker(principal)(norm):
        raise HTTPException(status_code=404, detail="No picture for this file")
    if await asyncio.to_thread(video_library.asleep, norm):
        data = await asyncio.to_thread(video_library.cached_poster, norm)
        cache = "private, max-age=300"
    else:
        data = await asyncio.to_thread(_render_poster, norm, principal)
        cache = "private, max-age=31536000, immutable" if v else "private, max-age=3600"
    if data is None:
        raise HTTPException(status_code=404, detail="No picture for this file")
    etag = '"' + hashlib.md5(data, usedforsecurity=False).hexdigest() + '"'
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
    return Response(content=data, media_type="image/webp", headers={"ETag": etag, "Cache-Control": cache})


# --- captions made by Kib (P1) ------------------------------------------------------------------


class CaptionsIn(BaseModel):
    path: str
    language: str = Field(default="", max_length=10)


def _film(path: str, principal: AuthenticatedPrincipal) -> str:
    from backend.api.files.media_player import readable_file

    target = readable_file(path, principal)
    if not video_library.is_video(target):
        raise ApiError(415, "Not a video", "not_a_video", text=said("captions_not_video"))
    return target


def _why_not(principal: AuthenticatedPrincipal) -> str:
    """Why this person may not have Kib make captions (off_for_you, no_server), or "" when they may."""
    if not ai_access.allowed(principal):
        return "off_for_you"
    if not auto_captions.available():
        return "no_server"
    return ""


@router.get("/videos/captions", dependencies=[READ])
def captions_state(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Whether Kib can make captions for this film for this person ({available, why}) and the
    film's captions job, if they asked for one ({job: {id, status, percent, language, sidecar,
    error, error_key} | null})."""
    target = _film(path, principal)
    why = _why_not(principal)
    return {"available": not why, "why": why, "job": auto_captions.state(target, _user(principal))}


def _saver(target: str, principal: AuthenticatedPrincipal) -> auto_captions.Saver:
    from backend.api.files.media_player import save_subtitle

    return lambda data, language: save_subtitle(target, data, language, principal)


@router.post("/videos/captions", dependencies=[READ], status_code=202)
def captions_start(body: CaptionsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Asks Kib to make captions for a film now, as a background job (Jobs centre); when done they
    are saved as name.<language>.srt next to it, or in the person's data folder when they can't
    write there. Only for people who may use Kib, and only when Kib has a speech model."""
    target = _film(body.path, principal)
    if not ai_access.allowed(principal):
        ai_access.log_request(principal, "captions", "", False, "refused")
        raise ApiError(403, "Kib is turned off for your account.", "ai_off_for_role", text=said("captions_kib_off"))
    try:
        job = auto_captions.start(target, _user(principal), body.language, _saver(target, principal))
    except auto_captions.Refused as e:
        raise ApiError(409, str(e), e.key, text=said(e.key)) from e
    ai_access.log_request(principal, "captions", "", False, "answered")
    return {"job": job}


@router.delete("/videos/captions", dependencies=[READ])
def captions_cancel(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Stops the person's captions job for this film."""
    target = _film(path, principal)
    if not auto_captions.cancel(target, _user(principal)):
        raise HTTPException(status_code=404, detail="No captions are being made for this film")
    return {"status": "cancelling"}
