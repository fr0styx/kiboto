"""Videos online details (P2): the household's TMDb key and OpenSubtitles account (administrators
only; a secret is never sent back, only whether it is set), how fetching details goes, the cached
posters and backdrops, the age limit of each person, and subtitle search and download from a
film's page.

backend/services/video_online.py, video_meta.py, video_ratings.py and opensubtitles.py do the work.
Setting or removing a key and changing a person's limit are written to the security log.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.ignored_errors import ignored
from backend.services import video_library, video_meta, video_online, video_ratings
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
CONFIG = Depends(require_scope("system:config"))
PEOPLE = Depends(require_scope("users:write"))


def _audit(event: str, principal: AuthenticatedPrincipal, details: dict[str, Any]) -> None:
    import sqlite3

    from backend.users_db import log_security_event

    try:
        log_security_event(
            event, "success", actor_id=principal.user_id, actor_username=principal.username, details=details
        )
    except (sqlite3.Error, OSError):  # the change is made; a log that fails must not undo it
        ignored("videos_online.audit")


# --- the household's services ---------------------------------------------------------------------


@router.get("/videos/online", dependencies=[CONFIG])
def get_online() -> dict[str, Any]:
    """The household's TMDb and OpenSubtitles settings ({tmdb: {key_set, fetch, tvmaze, country},
    opensubtitles: {key_set, username, password_set}}), how fetching goes (status) and the
    countries whose ratings Kiboto knows. Keys and passwords are never sent back."""
    return {**video_online.public(), "status": video_meta.status(), "countries": list(video_ratings.COUNTRIES)}


class TmdbIn(BaseModel):
    key: str | None = Field(default=None, max_length=1000)
    fetch: bool | None = None
    tvmaze: bool | None = None
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class SubsIn(BaseModel):
    key: str | None = Field(default=None, max_length=1000)
    username: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None, max_length=200)


class OnlineIn(BaseModel):
    tmdb: TmdbIn | None = None
    opensubtitles: SubsIn | None = None


@router.put("/videos/online", dependencies=[CONFIG])
def put_online(body: OnlineIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Sets the household's TMDb key, its switches (fetch in the background, episode names from
    TVmaze, the ratings' country) and the OpenSubtitles account. A key or password left out stays;
    "" removes it. Fetching starts soon after a key is set."""
    if body.tmdb and body.tmdb.country and body.tmdb.country not in video_ratings.COUNTRIES:
        raise HTTPException(status_code=422, detail="Kiboto doesn't know that country's ratings")
    changes = {k: v.model_dump() for k, v in (("tmdb", body.tmdb), ("opensubtitles", body.opensubtitles)) if v}
    done = video_online.save(changes)
    for service, what in done.items():
        for change in what:
            if change != "switches":
                _audit(f"videos.{service}.{change}", principal, {"service": service})
    if "tmdb" in done and video_online.any_fetch_on():
        video_meta.kick()
    return get_online()


@router.post("/videos/online/fetch", dependencies=[CONFIG])
def fetch_now() -> dict[str, Any]:
    """Fetches details soon instead of at the next turn (every few hours)."""
    if not video_online.any_fetch_on():
        raise HTTPException(status_code=409, detail="Turn on TVmaze or set a TMDb key first")
    video_meta.kick()
    return {"status": "queued"}


@router.get("/videos/art", dependencies=[READ])
def videos_art(
    id: str,  # noqa: A002 (the address's own word)
    kind: str = "poster",
    v: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A poster (342 px wide) or backdrop (780 px) TMDb gave for a film or show, from Kiboto's
    cache; nothing is fetched now. A title over the person's age limit has no picture for them."""
    if not principal.is_system and not video_ratings.allows_title(principal.username or "", id):
        raise HTTPException(status_code=404, detail="No picture")
    found = video_meta.art_file(id, kind)
    if found is None:
        raise HTTPException(status_code=404, detail="No picture")
    cache = "private, max-age=31536000, immutable" if v else "private, max-age=86400"
    return FileResponse(found, media_type=video_meta.art_media_type(found), headers={"Cache-Control": cache})


# --- age limits ------------------------------------------------------------------------------------


@router.get("/videos/ratings", dependencies=[PEOPLE])
def get_ratings() -> dict[str, Any]:
    """Each person's age limit ({people: [{username, display_name, role, color, limit}], choices:
    {country: [{rating, age}]}, details_on}); `limit` is null for no limit, which is everyone's start,
    and `color` the colour the person picked for their initial ("" for the theme's own)."""
    from backend.users_db import list_users

    limits = video_ratings.limits()
    people = [
        {
            "username": u["username"],
            "display_name": u.get("display_name") or u["username"],
            "role": u.get("role_id") or "",
            "color": u.get("avatar_color") or "",
            "limit": limits.get(str(u["username"]).lower()),
        }
        for u in list_users()
        if u.get("username")
    ]
    return {
        "people": people,
        "choices": video_ratings.choices(),
        "details_on": video_online.public()["tmdb"]["key_set"],
    }


class LimitIn(BaseModel):
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    max_age: int | None = Field(default=None, ge=0, le=21)
    unrated: bool = False


@router.put("/videos/ratings/{username}", dependencies=[PEOPLE])
def put_rating(
    username: str, body: LimitIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sets a person's age limit (a country's rating system and the highest age, and whether
    videos without a rating are allowed); country or max_age null removes it."""
    from backend.users_db import get_user_by_username

    user = get_user_by_username(username)
    if not user:
        raise HTTPException(status_code=404, detail="No such person")
    try:
        limit = video_ratings.set_limit(user["username"], body.country, body.max_age, body.unrated)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    _audit("videos.rating_limit.changed", principal, {"person": user["username"], "limit": limit})
    return {"username": user["username"], "limit": limit}


# --- subtitles from a film's page ------------------------------------------------------------------


class SubSearchIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    language: str = Field(default="en", max_length=20)


class SubGetIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    file_id: int
    language: str = Field(default="", max_length=10)


def _video(path: str, principal: AuthenticatedPrincipal) -> str:
    """A video the person may open and watch, checked from the index's records (no disk is touched)."""
    from backend.api.videos import allowed, clean_path
    from backend.services import video_sections

    target = clean_path(path)
    if not video_library.is_video(target) or video_library._left_out(target):
        raise HTTPException(status_code=404, detail="No such video")
    if not indexed_path_checker(principal)(target) or not allowed(principal, video_sections.entry_for(target)):
        raise HTTPException(status_code=404, detail="No such video")
    return target


video_checked = _video  # also for copies to watch offline (videos_offline.py)


@router.post("/videos/subtitles/search", dependencies=[READ])
def subtitles_search(body: SubSearchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Subtitles OpenSubtitles has for a video in a language ({results, by_name}), with the person's
    own account or the household's. While the video's drive sleeps the search goes by its name only
    (by_name: true), so the drive stays asleep; awake, the file's hash finds exact matches."""
    from backend.api.files.media_player import os_creds, os_error
    from backend.services import opensubtitles

    target = _video(body.path, principal)
    creds = os_creds(principal)
    by_name = video_library.asleep(target)
    try:
        results = opensubtitles.search(target, body.language, creds, use_hash=not by_name)
    except (opensubtitles.RateLimited, opensubtitles.Refused, OSError) as e:
        raise os_error(e) from e
    return {"results": results, "by_name": by_name}


@router.post("/videos/subtitles/download", dependencies=[READ])
def subtitles_download(body: SubGetIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Keeps a found subtitle in Kiboto's data folder by the video's path (never next to it), for
    everyone who may open the video; the player lists it from then on."""
    from backend.api.files.media_player import download_shared

    target = _video(body.path, principal)
    return download_shared(target, body.file_id, body.language, principal)
