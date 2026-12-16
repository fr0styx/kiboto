"""Video settings › Music on your phone and My account › Music (mkt-l): the catalog's Navidrome app on
the household's Music folder, for phone players that speak Subsonic. Administrators connect Kiboto to
Navidrome once; adults turn it on for themselves and set their own Navidrome password. See
backend/services/navidrome_phone.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.services import navidrome_phone as nd

router = APIRouter(prefix="/music/phone", tags=["Music"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
ADMIN = [Depends(require_scope("system:config"))]


class MusicPersonOut(BaseModel):
    username: str
    display_name: str = ""
    on: bool = Field(description="Uses Music on your phone")


class MusicPhoneOut(BaseModel):
    installed: bool
    running: bool
    connected: bool
    address: str = Field("", description="Navidrome's address at home, typed into phone players")
    problem: str = ""
    admin: bool = False
    people: list[MusicPersonOut] = []


class MusicMineOut(BaseModel):
    installed: bool
    address: str = ""
    connected: bool
    on: bool
    linked: bool
    own_admin: bool = Field(False, description="The person's Navidrome account is an administrator's")
    can_turn_on: bool
    name: str = Field(description="The account's name in Navidrome")


class MusicConnectIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class MusicOnIn(BaseModel):
    on: bool


class MusicPasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


def _who(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def _adult_only(principal: AuthenticatedPrincipal) -> None:
    refuse_unless_person(principal)
    if principal.role_id in nd.NOT_ADULT:
        raise HTTPException(403, "Only an adult of the household sees this.")


def _view(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    admin = bool(principal.is_system or principal.has_any_scope("system:config"))
    out = nd.status()
    if not admin:
        out["problem"] = ""
    out["admin"] = admin
    out["people"] = nd.people_rows(nd._users()) if admin else []
    return out


def _refused(e: Exception) -> HTTPException:
    if isinstance(e, (ValueError, nd.Refused)):
        return HTTPException(400, str(e))
    if isinstance(e, PermissionError):
        return HTTPException(403, str(e))
    return HTTPException(409, str(e))


@router.get("", response_model=MusicPhoneOut, dependencies=[READ])
async def music_state(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Music on your phone: whether Navidrome is installed and connected, its address at home, and
    (for administrators) which adults use it"""
    _adult_only(principal)
    return await asyncio.to_thread(_view, principal)


@router.post("/connect", response_model=MusicPhoneOut, dependencies=ADMIN)
async def music_connect(body: MusicConnectIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes Kiboto's own Navidrome account with an administrator's one-time sign-in (that administrator
    is made first while Navidrome has none); the password is not kept"""
    try:
        await asyncio.to_thread(nd.connect, body.name, body.password, _who(principal))
    except (ValueError, nd.NavidromeError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(_view, principal)


@router.post("/disconnect", response_model=MusicPhoneOut, dependencies=ADMIN)
async def music_disconnect(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Forgets Kiboto's Navidrome account; people's Navidrome accounts stay as they are"""
    await asyncio.to_thread(nd.disconnect, _who(principal))
    return await asyncio.to_thread(_view, principal)


@router.get("/me", response_model=MusicMineOut, dependencies=[READ])
async def music_mine(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """My account › Music: whether you use Music on your phone, your name there and its address at home"""
    refuse_unless_person(principal)
    return await asyncio.to_thread(nd.mine, _who(principal), principal.role_id)


@router.put("/me", response_model=MusicMineOut, dependencies=[READ])
async def music_set_mine(body: MusicOnIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns Music on your phone on or off for yourself (adults)"""
    refuse_unless_person(principal)
    try:
        return await asyncio.to_thread(nd.set_own, _who(principal), principal.role_id, body.on)
    except PermissionError as e:
        raise _refused(e) from e


@router.post("/me/password", response_model=MusicMineOut, dependencies=[READ])
async def music_password(body: MusicPasswordIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sets your own Navidrome password for phone players; Kiboto neither keeps nor shows it"""
    refuse_unless_person(principal)
    try:
        await asyncio.to_thread(nd.set_password, _who(principal), body.password)
    except (ValueError, PermissionError, nd.NavidromeError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(nd.mine, _who(principal), principal.role_id)
