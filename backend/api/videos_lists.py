"""The Videos app's personal side (P1-5): marks (watched, not watched, off Continue watching) made
without opening a file, and lists: each person's My list and the household's family lists.

backend/services/watch_progress.py (marks) and video_lists.py (lists) do the work; what a person
sees of a list is filtered by their share rules in backend/api/videos.py."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import video_library, video_lists, watch_progress
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
_STATUS = {"no_list": 404, "not_allowed": 403, "too_many": 409, "full": 409, "bad_name": 400}


def _user(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def _person(principal: AuthenticatedPrincipal) -> str:
    user = _user(principal)
    if not user:
        raise HTTPException(status_code=403, detail="Marks and lists belong to a person: sign in as one.")
    return user


def _paths(paths: list[str], principal: AuthenticatedPrincipal) -> list[str]:
    """The videos in `paths` this person may open (checked without touching the disks)."""
    import os

    readable = indexed_path_checker(principal)
    out = []
    for p in paths:
        norm = os.path.normpath(str(p or "")).replace("\\", "/")
        if norm.startswith("/") and "\x00" not in norm and video_library.is_video(norm) and readable(norm):
            out.append(norm)
    return out


def _refused(e: video_lists.ListError) -> ApiError:
    return ApiError(_STATUS.get(e.key, 400), str(e), f"list_{e.key}")


class MarksIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=watch_progress.MAX_MARKS_AT_ONCE)
    action: Literal["watched", "unwatched", "hide", "unhide"]


@router.post("/videos/marks", dependencies=[READ])
def post_marks(body: MarksIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Marks videos watched or not watched, or takes them off Up next (hide: the place is kept, so
    Play still offers Resume; unhide puts them back, the Undo of hide). Kept by path for this person: no file is opened, so marking
    a whole season on a sleeping drive wakes nothing. Videos the person may not open are skipped."""
    user = _person(principal)
    paths = _paths(body.paths, principal)
    return {"marked": watch_progress.mark(user, paths, body.action) if paths else 0, "action": body.action}


@router.get("/videos/lists", dependencies=[READ])
def get_lists(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """My list and the family lists ({lists: [{id, name, family, count, can_edit, items}],
    can_make}); each list holds only the videos this person may open."""
    from backend.api.videos import lists_for, places_for

    _person(principal)
    readable = indexed_path_checker(principal)
    lists = lists_for(principal, readable, places_for(principal))
    return {"lists": lists, "can_make": video_lists.adult(principal.role_id)}


class ListIn(BaseModel):
    name: str = Field(min_length=1, max_length=video_lists.NAME_MAX)


@router.post("/videos/lists", dependencies=[READ], status_code=201)
def make_list(body: ListIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """A new family list everyone in the household sees (made by an adult)."""
    try:
        made = video_lists.create(_person(principal), principal.role_id, body.name)
    except video_lists.ListError as e:
        raise _refused(e) from e
    return {**made, "count": 0, "can_edit": True}


@router.patch("/videos/lists/{list_id}", dependencies=[READ])
def rename_list(
    list_id: str, body: ListIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Renames a family list (adults)."""
    try:
        return video_lists.rename(_person(principal), principal.role_id, list_id, body.name)
    except video_lists.ListError as e:
        raise _refused(e) from e


@router.delete("/videos/lists/{list_id}", dependencies=[READ])
def delete_list(list_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Deletes a family list (adults); the videos in it stay where they are."""
    try:
        video_lists.delete(_person(principal), principal.role_id, list_id)
    except video_lists.ListError as e:
        raise _refused(e) from e
    return {"deleted": list_id}


class ListItemsIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=video_lists.MAX_ITEMS)
    action: Literal["add", "remove"]


@router.post("/videos/lists/{list_id}/items", dependencies=[READ])
def change_list(
    list_id: str, body: ListItemsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Adds videos to, or removes them from, My list ("mine") or a family list (adults). Only
    videos the person may open are added; any may be removed."""
    user = _person(principal)
    paths = (
        _paths(body.paths, principal)
        if body.action == "add"
        else [str(p) for p in body.paths if str(p).startswith("/")]
    )
    try:
        n = video_lists.change(user, principal.role_id, list_id, paths, body.action) if paths else 0
    except video_lists.ListError as e:
        raise _refused(e) from e
    return {"changed": n, "action": body.action}
