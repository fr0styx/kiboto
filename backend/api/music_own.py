"""Kiboto's own music server (mkt-s): the household switch and each person's music phone passwords.

    GET    /music/own                   whether it is on, the user name and address a player is given,
                                        the person's phone passwords; for administrators the library's
                                        counts, the Music folders and the last scan
    PUT    /music/own                   the household switch (administrators; off by default)
    POST   /music/own/scan              looks through the Music folders now (administrators)
    POST   /music/own/passwords         a new music phone password, shown this once
    DELETE /music/own/passwords/{id}    removes one of them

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
from backend.services import music_library, music_phones, music_stream, subsonic_view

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
    }
    if out["admin"]:
        out["folders"] = [name for name, _ in music_library.music_roots()]
        out.update(music_library.summary())
    return out


def _scan_soon() -> None:
    threading.Thread(target=music_library.scan, name="music-scan", daemon=True).start()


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
    else:  # what it kept of people's music (covers, the library in memory) goes
        await asyncio.to_thread(music_stream.drop_caches)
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
