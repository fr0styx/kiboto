"""Kiboto's own music server (mkt-s): the household switch and each person's music phone passwords.

    GET    /music/own                   whether it is on, the user name and address a player is given,
                                        the person's phone passwords; for administrators the library's
                                        counts, the Music folders, the last scan and walk, and the
                                        change watch (music-5)
    PUT    /music/own                   the household switch (administrators; off by default)
    POST   /music/own/scan              looks through the Music folders now (administrators)
    POST   /music/own/passwords         a new music phone password, shown this once
    DELETE /music/own/passwords/{id}    removes one of them
    PUT    /music/own/format            the person's own format for converted songs (music-4)
    PUT    /music/own/conversions       how much of the converted songs is kept (administrators)

Players themselves sign in at /rest/ (backend/api/subsonic.py) with a music phone password, never the
account password. Navidrome (navidrome_phone.py) is a separate, optional catalog app.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.services import music_library, music_phones, music_stream, music_watch, subsonic_view

router = APIRouter(prefix="/music/own", tags=["Music"])
READ = [Depends(require_scope("shares:read", "storage:read", "system:view"))]
ADMIN = [Depends(require_scope("system:config"))]
REST_PATH = "/rest"
OFF = "Kiboto's own music server is off. An administrator can turn it on."


class MusicOwnOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    on: bool = Field(description="Whether the household's own music server answers players")
    admin: bool = False
    may_use: bool = Field(description="Whether this person may make music phone passwords")
    user: str = Field(description="The user name a player signs in with")
    path: str = Field(description="The address on this server players are given (Subsonic)")
    passwords: list[dict[str, Any]] = []
    folders: list[str] = Field([], description="The Music folders (administrators)")
    songs: int = 0
    albums: int = 0
    scanned_at: float | None = None
    scanning: bool = False
    format: str = Field("", description="The person's own format for converted songs; empty: MP3")
    formats: list[str] = Field([], description="The formats a person may choose")
    conv_bytes: int = Field(0, description="What kept conversions use now (administrators)")
    conv_cap_mb: int = Field(0, description="How much of them is kept, in MB (administrators)")
    conv_caps_mb: list[int] = Field([], description="The caps an administrator may choose (administrators)")
    conv_slots: int = Field(0, description="Conversions at once (administrators)")
    missing_formats: list[str] = Field([], description="Formats this NAS can't convert to (administrators)")
    walked_at: float | None = Field(None, description="The last walk through the Music folders (administrators)")
    watch: dict[str, Any] = Field(
        {}, description="Whether changes are watched, how many folders, or why the walk looks instead (administrators)"
    )


class MusicOwnSwitchIn(BaseModel):
    on: bool


class MusicOwnPhoneIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="What the phone is called, as Sam's phone")


class MusicOwnPhoneMadeOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    password: str = Field(description="The music phone password, shown this once")
    item: dict[str, Any]


class MusicOwnDoneOut(BaseModel):
    status: str = "ok"


class MusicOwnFormatIn(BaseModel):
    format: str = Field("", max_length=8, description="mp3, opus, aac or m4a; empty for MP3")


class MusicOwnConversionsIn(BaseModel):
    cap_mb: int = Field(..., description="256, 512, 1024 or 2048")


def _log(event: str, principal: AuthenticatedPrincipal, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(
            event, "success", actor_id=principal.user_id, actor_username=principal.username, details=details
        )
    except (sqlite3.Error, OSError, ValueError):  # the audit log never stops the change it records
        logger.debug("[Music] not recorded in the security log", exc_info=True)


def _is_admin(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope("system:config"))


def _state(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    out: dict[str, Any] = {
        "on": music_phones.is_on(),
        "admin": _is_admin(principal),
        "may_use": music_phones.may_use(principal.role_id),
        "user": principal.username,
        "path": REST_PATH,
        "passwords": music_phones.listing(principal.user_id) if principal.user_id else [],
        "format": music_phones.preferred_format(principal.user_id),
        "formats": [f for f in music_phones.FORMATS if music_stream.usable(f)],
    }
    if out["admin"]:
        out["folders"] = [name for name, _ in music_library.music_roots()]
        out.update(music_library.summary())
        out["conv_bytes"] = music_stream.conv_bytes()
        out["conv_cap_mb"] = music_stream.conv_cap() // (1024 * 1024)
        out["conv_caps_mb"] = list(music_phones.CAP_CHOICES_MB)
        out["conv_slots"] = music_stream.MAX_CONVERSIONS
        out["missing_formats"] = music_stream.missing_formats()
        out["watch"] = music_watch.status()
    return out


def _scan_soon() -> None:
    """A full scan in its own thread, then the change watch (music-5)."""
    threading.Thread(target=music_watch.scan_and_watch, name="music-scan", daemon=True).start()


@router.get("", response_model=MusicOwnOut, dependencies=READ)
async def music_own(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Kiboto's own music server: whether it is on, what a player is given, and the person's own
    music phone passwords (names, when and from where each was last used; never the password)."""
    refuse_unless_person(principal)
    return await asyncio.to_thread(_state, principal)


@router.put("", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_switch(body: MusicOwnSwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns the household's own music server on (it then looks through the Music folders) or off
    (/rest/ answers 404; the phone passwords stay and work again once it is on)."""
    refuse_unless_person(principal)
    await asyncio.to_thread(music_phones.set_on, body.on, principal.username)
    _log("music.server.on" if body.on else "music.server.off", principal, {})
    if body.on:
        _scan_soon()
    else:  # what it kept of people's music (covers, the library in memory) goes, and the watch stops
        await asyncio.to_thread(music_stream.drop_caches)
        await asyncio.to_thread(music_watch.stop)
        subsonic_view.forget()
    return await asyncio.to_thread(_state, principal)


@router.post("/scan", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_scan(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Looks through the Music folders now (those on sleeping drives wait for a later scan)."""
    refuse_unless_person(principal)
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    _scan_soon()
    return await asyncio.to_thread(_state, principal)


@router.post("/passwords", response_model=MusicOwnPhoneMadeOut, dependencies=READ)
async def music_own_password(body: MusicOwnPhoneIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A music phone password for one player: it opens the songs of the Music folders the person may
    open, at /rest/ and nothing else. Shown this once; made only from a person's own sign-in, while
    the server is on."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    if not body.name.strip():
        raise ApiError(422, "Give the phone a name.", "bad_request")
    try:
        password, item = await asyncio.to_thread(music_phones.make, principal.user_id, body.name)
    except ValueError as e:
        raise ApiError(409, str(e), "music_phones_full") from e
    _log("api_token.created", principal, {"name": item["name"], "scopes": [music_phones.SCOPE]})
    return {"password": password, "item": item}


@router.delete("/passwords/{token_id}", response_model=MusicOwnDoneOut, dependencies=READ)
async def music_own_password_remove(token_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Removes one of the person's music phone passwords: that player stops at its next try. The
    security log records it, as it records making one."""
    refuse_unless_person(principal)
    mine = await asyncio.to_thread(music_phones.listing, principal.user_id)
    name = next((str(p["name"]) for p in mine if p["token_id"] == token_id), "")
    if not await asyncio.to_thread(music_phones.remove, principal.user_id, token_id):
        raise ApiError(404, "No such phone password.", "not_found")
    _log("api_token.removed", principal, {"name": name, "scopes": [music_phones.SCOPE]})
    return {"status": "ok"}


@router.put("/format", response_model=MusicOwnOut, dependencies=READ)
async def music_own_format(body: MusicOwnFormatIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own format for converted songs, used when a player asks for a lower bit rate but
    names no format: MP3 (empty, every player plays it), Opus (smaller; Android and computer players),
    AAC or M4A (iPhone players)."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    fmt = body.format.strip().lower()
    if fmt and not music_stream.usable(fmt):
        raise ApiError(422, "This NAS can't convert songs to that format.", "bad_request")
    try:
        await asyncio.to_thread(music_phones.set_preferred_format, principal.user_id, fmt)
    except ValueError as e:
        raise ApiError(422, str(e), "bad_request") from e
    return await asyncio.to_thread(_state, principal)


@router.put("/conversions", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_conversions(
    body: MusicOwnConversionsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """How much of the converted songs Kiboto keeps on the system disk (2 GB unless an administrator
    chooses less); the least recently played go first."""
    refuse_unless_person(principal)
    try:
        await asyncio.to_thread(music_phones.set_conv_cap_mb, body.cap_mb)
    except ValueError as e:
        raise ApiError(422, str(e), "bad_request") from e
    await asyncio.to_thread(music_stream.trim_conversions)
    return await asyncio.to_thread(_state, principal)


# --- Hide explicit, per kid (Settings › People › Kids' rules) -------------------------------------

PEOPLE = [Depends(require_scope("users:write"))]


class MusicKidsOut(BaseModel):
    hide_explicit: list[str] = Field(description="The kids' account ids whose music leaves out explicit songs")


class MusicKidIn(BaseModel):
    hide_explicit: bool


class MusicKidOut(BaseModel):
    user_id: str
    hide_explicit: bool


@router.get("/kids", response_model=MusicKidsOut, dependencies=PEOPLE)
async def music_own_kids(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Which kids hear no song tagged explicit (off for each kid until an adult turns it on)."""
    refuse_unless_person(principal)
    return {"hide_explicit": await asyncio.to_thread(music_phones.hiding_explicit)}


@router.put("/kids/{user_id}", response_model=MusicKidOut, dependencies=PEOPLE)
async def music_own_kid(
    user_id: str, body: MusicKidIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Turns a kid's Hide explicit on or off: on, their library, search, lists and players' answers
    leave out every song tagged explicit, and such a song can't be played or downloaded."""
    from backend.users_db import get_user_by_id

    refuse_unless_person(principal)
    user = await asyncio.to_thread(get_user_by_id, user_id)
    if not user:
        raise ApiError(404, "No such person.", "not_found")
    if str(user.get("role_id") or "") != music_phones.KID:
        raise ApiError(409, "Only a kid's music can leave out explicit songs.", "music_not_a_kid")
    await asyncio.to_thread(music_phones.set_hide_explicit, str(user["id"]), body.hide_explicit)
    _log(
        "music.explicit.hidden" if body.hide_explicit else "music.explicit.shown",
        principal,
        {"person": str(user.get("username") or "")},
    )
    return {"user_id": str(user["id"]), "hide_explicit": body.hide_explicit}
