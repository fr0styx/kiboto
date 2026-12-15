"""Skip intro (vidcv-f): anyone who may watch a video marks where its intro starts and ends, or
removes the mark; administrators turn on finding intros by comparing a season's episodes.

backend/services/video_intros.py does the work. The player reads the intro with the file's details
(/api/fs/media/info) and the detail page with /api/videos/item; the setting is in /api/videos/library."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.videos import READ, allowed, clean_path
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import video_intros, video_library, video_sections
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Videos"])
CONFIG = Depends(require_scope("system:config"))


class IntroRange(BaseModel):
    start: float
    end: float
    source: str = Field(description='"marked" (by hand) or "found" (by comparing the season\'s episodes)')


class IntroOut(BaseModel):
    intro: IntroRange | None


class IntroIn(BaseModel):
    path: str = Field(max_length=4096)
    start: float = Field(ge=0, le=7200)
    end: float = Field(gt=0, le=7800)


class IntrosOut(BaseModel):
    on: bool
    ready: bool = Field(
        description="fpcalc is on this machine; without it nothing is compared and the setting is not offered"
    )
    found: int
    marked: int


class IntrosIn(BaseModel):
    on: bool


def _watchable(path: str, principal: AuthenticatedPrincipal) -> str:
    """The video's clean path when this person may watch it (their folders, their age limit), else 404."""
    target = clean_path(path)
    readable = indexed_path_checker(principal)
    if not video_library.is_video(target) or video_library._left_out(target) or not readable(target):
        raise HTTPException(status_code=404, detail="No such video")
    if not allowed(principal, video_sections.entry_for(target)):
        raise HTTPException(status_code=404, detail="No such video")
    return target


@router.put("/videos/intro", dependencies=[READ])
def put_intro(body: IntroIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> IntroOut:
    """Marks where the video's intro starts and ends (seconds), for everyone who may watch it; a mark
    wins over an intro that was found. At most ten minutes long."""
    target = _watchable(body.path, principal)
    try:
        return IntroOut.model_validate({"intro": video_intros.mark(target, body.start, body.end)})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.delete("/videos/intro", dependencies=[READ])
def delete_intro(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> IntroOut:
    """Removes the video's mark; `intro` is what is left (one found by comparing episodes) or null."""
    target = _watchable(path, principal)
    return IntroOut.model_validate({"intro": video_intros.unmark(target)})


@router.put("/videos/intros", dependencies=[CONFIG])
def put_intros(body: IntrosIn) -> IntrosOut:
    """Turns finding intros on or off for the household: each season's episodes are compared at
    night (01:00 to 06:00) while their drives are awake, one season at a time. Off by default."""
    return IntrosOut.model_validate(video_intros.set_on(body.on))
