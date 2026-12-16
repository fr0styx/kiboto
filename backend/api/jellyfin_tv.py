"""Videos Settings › TV and My account › TV (mkt-i): the catalog's Jellyfin app on Kiboto's library.
Administrators connect Kiboto to Jellyfin (and its sign-in, in its SSO plugin from Jellyfin's official
repository); adults turn "Use on the TV" on for themselves and for the household's kids; each person
sets their own Jellyfin password. See backend/services/jellyfin_tv.py and jellyfin_watch.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.services import jellyfin_tv, jellyfin_watch
from backend.services.video_lists import adult

router = APIRouter(prefix="/videos/tv", tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
ADMIN = [Depends(require_scope("system:config"))]


class TvPersonOut(BaseModel):
    username: str
    display_name: str = ""
    kid: bool
    on: bool = Field(description="Uses Jellyfin on the TV")
    linked: bool = Field(description="Has a Jellyfin account Kiboto keeps in step")


class JellyfinTvOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    installed: bool
    running: bool
    connected: bool
    version: str = ""
    address: str = Field("", description="Jellyfin's address at home, for the TV apps")
    web_port: int | None = None
    sso_plugin: bool = Field(False, description="Jellyfin's SSO plugin is installed and running")
    sso_restart: bool = Field(False, description="The SSO plugin is installed and starts when Jellyfin restarts")
    sso_offered: bool = Field(
        False, description="Jellyfin's official plugin repository offers the SSO plugin (administrators)"
    )
    signin: bool = Field(False, description="Kiboto's sign-in is set up in that plugin")
    problem: str = ""
    admin: bool = False
    people: list[TvPersonOut] = []


class TvMineOut(BaseModel):
    installed: bool
    address: str = ""
    connected: bool
    on: bool
    linked: bool
    can_turn_on: bool = Field(description="An adult turns it on for themselves; a kid's is an adult's to turn on")
    kid_waits: bool = False
    name: str = Field(description="The account's name in Jellyfin")


class TvConnectIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class TvOnIn(BaseModel):
    on: bool


class TvPasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class TvSyncOut(BaseModel):
    people: int
    to_kiboto: int
    to_jellyfin: int
    waiting: int


def _admin(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope("system:config"))


def _adult_only(principal: AuthenticatedPrincipal) -> None:
    refuse_unless_person(principal)
    if not adult(principal.role_id) or principal.role_id in jellyfin_tv.NO_TV_ROLES:
        raise HTTPException(403, "Only an adult of the household sees this.")


def _who(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def _view(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    admin = _admin(principal)
    out = jellyfin_tv.status(plugins=admin)
    if not admin:
        out = {k: out[k] for k in ("installed", "running", "connected", "address", "web_port")}
    out["admin"] = admin
    out["people"] = jellyfin_tv.people_rows(jellyfin_tv._users(), kids_only=not admin)
    return out


def _refused(e: Exception) -> HTTPException:
    if isinstance(e, (ValueError, jellyfin_tv.Refused)):
        return HTTPException(400, str(e))
    if isinstance(e, PermissionError):
        return HTTPException(403, str(e))
    return HTTPException(409, str(e))


@router.get("", response_model=JellyfinTvOut, dependencies=[READ])
async def tv_state(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Jellyfin on the TV: whether it is installed and connected, its address at home, and who uses it
    (administrators see everyone and the connection; other adults the household's kids)"""
    _adult_only(principal)
    return await asyncio.to_thread(_view, principal)


@router.post("/connect", response_model=JellyfinTvOut, dependencies=ADMIN)
async def tv_connect(body: TvConnectIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes Kiboto's own API key in Jellyfin with an administrator's one-time sign-in (the password is not kept)"""
    try:
        await asyncio.to_thread(jellyfin_tv.connect, body.name, body.password, _who(principal))
    except (ValueError, jellyfin_tv.JellyfinError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(_view, principal)


@router.post("/disconnect", response_model=JellyfinTvOut, dependencies=ADMIN)
async def tv_disconnect(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Forgets Kiboto's key for Jellyfin; Jellyfin's accounts stay as they are"""
    await asyncio.to_thread(jellyfin_tv.disconnect, _who(principal))
    return await asyncio.to_thread(_view, principal)


@router.post("/signin", response_model=JellyfinTvOut, dependencies=ADMIN)
async def tv_signin(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sets Kiboto's sign-in up in Jellyfin's SSO plugin, when that plugin is already installed"""
    try:
        await asyncio.to_thread(jellyfin_tv.wire_signin, _who(principal))
    except jellyfin_tv.JellyfinError as e:
        raise _refused(e) from e
    return await asyncio.to_thread(_view, principal)


@router.post("/signin/plugin", response_model=JellyfinTvOut, dependencies=ADMIN)
async def tv_signin_plugin(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Jellyfin installs its SSO plugin from its official plugin repository (only on this click); it
    starts when Jellyfin restarts"""
    try:
        await asyncio.to_thread(jellyfin_tv.install_sso, _who(principal))
    except jellyfin_tv.JellyfinError as e:
        raise _refused(e) from e
    return await asyncio.to_thread(_view, principal)


@router.post("/sync", response_model=TvSyncOut, dependencies=ADMIN)
async def tv_sync() -> dict[str, int]:
    """Keeps watched and where each person stopped the same in Kiboto and Jellyfin now"""
    return await asyncio.to_thread(jellyfin_watch.sync_all)


@router.put("/kids/{username}", response_model=JellyfinTvOut, dependencies=[READ])
async def tv_kid(
    body: TvOnIn,
    username: str = Path(..., min_length=1, max_length=64),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """An adult turns Jellyfin on the TV on or off for a kid of the household"""
    _adult_only(principal)
    try:
        await asyncio.to_thread(jellyfin_tv.set_kid, username, body.on, _who(principal))
    except KeyError as e:
        raise HTTPException(404, "There is no such kid.") from e
    return await asyncio.to_thread(_view, principal)


@router.get("/me", response_model=TvMineOut, dependencies=[READ])
async def tv_mine(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """My account › TV: whether you use Jellyfin on the TV, and its address at home"""
    refuse_unless_person(principal)
    return await asyncio.to_thread(jellyfin_tv.mine, _who(principal), principal.role_id)


@router.put("/me", response_model=TvMineOut, dependencies=[READ])
async def tv_set_mine(body: TvOnIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns Use on the TV on or off for yourself (adults; a kid's is turned on by an adult)"""
    refuse_unless_person(principal)
    try:
        await asyncio.to_thread(jellyfin_tv.set_own, _who(principal), principal.role_id, body.on)
    except PermissionError as e:
        raise _refused(e) from e
    return await asyncio.to_thread(jellyfin_tv.mine, _who(principal), principal.role_id)


@router.post("/me/password", response_model=TvMineOut, dependencies=[READ])
async def tv_password(body: TvPasswordIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sets your own Jellyfin password; Kiboto neither keeps nor shows it"""
    refuse_unless_person(principal)
    try:
        await asyncio.to_thread(jellyfin_tv.set_password, _who(principal), body.password)
    except (ValueError, PermissionError, jellyfin_tv.JellyfinError) as e:
        raise _refused(e) from e
    return await asyncio.to_thread(jellyfin_tv.mine, _who(principal), principal.role_id)
