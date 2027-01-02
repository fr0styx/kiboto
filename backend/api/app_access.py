"""Who can reach an app: home only, the private network, or a public link behind Kiboto's sign-in.
See backend/services/app_access.py."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, said
from backend.services import app_access, app_access_store, app_gate_sso, app_names, family_signin

router = APIRouter(tags=["Docker Containers & Stacks"])
_ = app_gate_sso.SOURCE  # header sign-in hands its functions to app_access when it loads (sso-7)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class WhoIn(BaseModel):
    """Who may open a public app after Kiboto's sign-in; administrators always may."""

    mode: Literal["admins", "everyone", "some"]
    people: list[str] = Field(default_factory=list, max_length=200, description="user ids, for some")
    groups: list[str] = Field(default_factory=list, max_length=64, description="group names, for some")


class AppTeamIn(BaseModel):
    """Who may look after an app (restart it, read its logs, update it): people and groups picked."""

    people: list[str] = Field(default_factory=list, max_length=200, description="user ids")
    groups: list[str] = Field(default_factory=list, max_length=64, description="group names")


class AppStartIn(BaseModel):
    show: bool = Field(description="list the app in the household's Start menus")


class AppStartGroupIn(BaseModel):
    group: Literal["files", "installed", "vms", "tools", "storage", "system"] = Field(
        description="the group of the Start menu the app is listed in"
    )


class AppAccessIn(BaseModel):
    mode: Literal["home", "private", "public"]
    who: WhoIn | Literal["admins", "everyone"] | None = Field(
        default=None, description="who may open it: in their Apps list, and past Kiboto's sign-in"
    )
    look_after: AppTeamIn | None = None
    sign_in_only: bool | None = Field(
        default=None, description="only Kiboto's sign-in lets people in, from every network (ADR 0010)"
    )
    headers: bool | None = Field(
        default=None,
        description="header sign-in (sso-7): the app is told who signed in; only with sign_in_only",
    )


def _name_ok(name: str) -> None:
    if not _NAME.match(name or ""):
        raise ApiError(400, "Invalid app name", "invalid_app_name")


def _refused(e: app_access.AccessError) -> ApiError:
    return ApiError(e.status, str(e), f"app_access_{e.code}", text=said(f"app_access_{e.code}", **e.params))


async def _with_signin_status(view: dict[str, Any]) -> dict[str, Any]:
    pending = await asyncio.to_thread(family_signin.app_pending, str(view["name"]))
    view["pocket_id_pending"] = pending
    if pending:
        view["problems"].append({"code": "pocket_id_pending"})
    return view


@router.get(
    "/docker/apps/{name}/access",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
)
async def get_app_access(
    name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Who can reach the app now (home, private, public), its address for that, whether Kiboto's
    sign-in stands in front of it, who may open it then, and what is wrong or missing (problems).
    For someone who may read the people list, also the people and groups to pick from."""
    _name_ok(name)
    try:
        view = await asyncio.to_thread(app_access.view, name, principal.has_scope("users:read"))
        return await _with_signin_status(view)
    except app_access.AccessError as e:
        raise _refused(e) from None


@router.put("/docker/apps/{name}/access", dependencies=[Depends(require_scope("system:config"))])
async def put_app_access(
    name: str, req: AppAccessIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sets who can reach the app, who may open it and look after it, and whether only Kiboto's
    sign-in lets people in. A public link is confirmed first (428 until then), and only ever puts
    Kiboto's sign-in on the internet, never the app's own port."""
    _name_ok(name)
    if req.mode == "public" and app_access_store.mode_of(name) != "public":
        confirm_or_raise(request, principal, "apps.access_public", name)
    actor = getattr(principal, "username", "") or ""
    try:
        who = req.who.model_dump() if isinstance(req.who, WhoIn) else req.who
        people = principal.has_scope("users:read")
        team = req.look_after.model_dump() if req.look_after else None
        view = await asyncio.to_thread(
            app_access.change, name, req.mode, who, actor, None, None, people, team, req.sign_in_only, req.headers
        )
    except app_access.AccessError as e:
        raise _refused(e) from None
    if who is not None or team is not None:
        # family sign-in lets into a connected app exactly whom it is shared with (ADR 0010)
        await asyncio.to_thread(family_signin.follow_shared_app, str(view["name"]))
    return await _with_signin_status(view)


@router.put("/docker/apps/{name}/start", dependencies=[Depends(require_scope("system:config"))])
async def put_app_in_start(
    name: str, req: AppStartIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Shows or hides the app in the household's Start menus. Presentation only: it stays in each
    person's Apps list, and who may open or reach it does not change."""
    _name_ok(name)
    actor = getattr(principal, "username", "") or ""
    await asyncio.to_thread(app_access_store.set_in_start, name, req.show, actor)
    return {"name": name, "in_start": req.show}


@router.put("/docker/apps/{name}/start/group", dependencies=[Depends(require_scope("system:config"))])
async def put_app_start_group(
    name: str, req: AppStartGroupIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Moves the app to another group of the household's Start menus (Installed apps unless moved).
    Presentation only: who may open or reach it does not change."""
    _name_ok(name)
    actor = getattr(principal, "username", "") or ""
    await asyncio.to_thread(app_access_store.set_start_group, name, req.group, actor)
    return {"name": name, "group": req.group}


class AppAddressIn(BaseModel):
    on: bool = Field(description="the app answers at its own name (off until turned on)")
    label: str = Field(max_length=32, description="the name: 1 to 32 small letters, digits or dashes")


class AppAddressOut(BaseModel):
    name: str
    on: bool
    label: str
    addresses: list[str] = Field(description="where the app answers by its name (or would, when on)")


def _address_refused(e: app_names.AddressError) -> ApiError:
    return ApiError(e.status, str(e), f"app_name_{e.code}")


@router.get(
    "/docker/apps/{name}/address",
    response_model=AppAddressOut,
    dependencies=[Depends(require_scope("system:config"))],
)
async def get_app_address(name: str) -> dict[str, Any]:
    """The app's own name (per-app HTTPS names): whether it is on and the addresses it answers at,
    always behind Kiboto's sign-in and reachable as the app's own reach allows."""
    _name_ok(name)
    return await asyncio.to_thread(app_names.view, name)


@router.put(
    "/docker/apps/{name}/address",
    response_model=AppAddressOut,
    dependencies=[Depends(require_scope("system:config"))],
)
async def put_app_address(
    name: str, req: AppAddressIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the app's own name on or off, or changes it. Refused for names another app holds, the
    NAS's own names, names kept for Kiboto, Kiboto's own parts and apps without a web page."""
    _name_ok(name)
    actor = getattr(principal, "username", "") or ""
    try:
        view = await asyncio.to_thread(app_names.change, name, req.on, req.label, actor)
    except app_names.AddressError as e:
        raise _address_refused(e) from None
    from backend.api.https import check_local

    await check_local()  # the machine's own certificate covers the name at once
    return view
