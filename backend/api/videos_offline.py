"""Copies of films to watch offline (Videos P3-5): the household's cap (administrators; 0 is off and
hides the feature), a film's copy and its job, the person's copies, and the copy's download.

Every route checks that the person may play the film by Kib's index and their age limit, without
touching its drive. Addresses and answers name the film, never where its copy is kept.
backend/services/video_offline.py does the work.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.fsutil import ENCRYPTED_ROOT
from backend.services import video_catalog, video_offline

router = APIRouter(tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
CONFIG = Depends(require_scope("system:config"))


def _user(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def _film(path: str, principal: AuthenticatedPrincipal) -> str:
    """A film of Kib's index the person may open and watch (404 otherwise), checked without its drive."""
    from backend.api.videos_online import video_checked

    target = video_checked(path, principal)
    if video_catalog.by_path(target) is None:
        raise HTTPException(status_code=404, detail="No such video")
    return target


def _may_play(principal: AuthenticatedPrincipal) -> Any:
    def check(path: str) -> bool:
        try:
            _film(path, principal)
        except HTTPException:
            return False
        return True

    return check


def _on() -> None:
    if not video_offline.enabled():
        raise ApiError(404, "Offline copies are turned off.", "offline_off")


def _refused(e: video_offline.Refused) -> ApiError:
    status = {"offline_off": 404, "offline_full": 507}.get(e.key, 409)
    return ApiError(status, str(e), e.key)


def _overview(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    on = video_offline.enabled()
    if on:
        video_offline.sweep(_user(principal), _may_play(principal))
    return {
        "enabled": on,
        "cap_bytes": video_offline.cap_bytes(),
        "used_bytes": video_offline.used_bytes() if on else 0,
        "can_set": principal.is_system or principal.has_any_scope("system:config"),
        "choices_mb": list(video_offline.CAP_CHOICES_MB),
        "copies": [video_offline.public_copy(r) for r in video_offline.copies(_user(principal))] if on else [],
        "jobs": video_offline.jobs_of(_user(principal)) if on else [],
    }


@router.get("/videos/offline", dependencies=[READ])
def offline_overview(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Whether offline copies are on, the household's cap and what all copies use, and the
    person's own copies and jobs ({enabled, cap_bytes, used_bytes, can_set, choices_mb, copies,
    jobs}). Copies whose film changed or went, or that the person may no longer play, are removed."""
    return _overview(principal)


class CapIn(BaseModel):
    cap_mb: int = Field(ge=0)


@router.put("/videos/offline/settings", dependencies=[CONFIG])
def offline_settings(body: CapIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sets the household's room for offline copies (one of choices_mb, in MB); 0 turns them off,
    which stops every job and removes every copy."""
    try:
        video_offline.set_cap(body.cap_mb)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _overview(principal)


@router.get("/videos/offline/item", dependencies=[READ])
def offline_item(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The person's copy of a film and its job ({copy, job}, each or null); a copy whose film changed
    or went is removed first."""
    _on()
    target = _film(path, principal)
    return video_offline.state(_user(principal), target)


class OfflineIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


@router.post("/videos/offline", dependencies=[READ], status_code=202)
def offline_start(body: OfflineIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes a phone-sized copy (720p H.264/AAC MP4) of a film as a background job in the Jobs
    centre; it waits while the film's drive sleeps. 507 while everyone's copies fill the cap."""
    _on()
    target = _film(body.path, principal)
    if os.path.normpath(target).startswith(ENCRYPTED_ROOT + os.sep):  # by name: the drive may sleep
        raise ApiError(409, "Videos in an encrypted folder can't be copied.", "offline_encrypted")
    video_offline.sweep(_user(principal), _may_play(principal))
    try:
        return video_offline.start(_user(principal), target)
    except video_offline.Refused as e:
        raise _refused(e) from e


@router.delete("/videos/offline", dependencies=[READ])
def offline_delete(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Stops the film's copy job, or deletes the person's finished copy."""
    _on()
    target = os.path.normpath(str(path))
    user = _user(principal)
    if not video_offline.cancel(user, target) and not video_offline.remove(user, target):
        raise HTTPException(status_code=404, detail="No copy of this film")
    return video_offline.state(user, target)


@router.get("/videos/offline/file", dependencies=[READ])
def offline_file(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's copy of a film, as a download named after it ("Film (phone).mp4")."""
    _on()
    target = _film(path, principal)
    user = _user(principal)
    found = video_offline.copy_file(user, target)
    if found is None:
        raise HTTPException(status_code=404, detail="No copy of this film")
    stem = os.path.splitext(target.rsplit("/", 1)[-1])[0] or "video"
    return FileResponse(
        found, media_type="video/mp4", filename=f"{stem} (phone).mp4", headers={"Cache-Control": "private, no-store"}
    )
