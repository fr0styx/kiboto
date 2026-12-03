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
from backend.services import app_access, app_access_store

router = APIRouter(tags=["Docker Containers & Stacks"])
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class WhoIn(BaseModel):
    """Who may open a public app after Kiboto's sign-in; administrators always may."""

    mode: Literal["admins", "everyone", "some"]
    people: list[str] = Field(default_factory=list, max_length=200, description="user ids, for some")
    groups: list[str] = Field(default_factory=list, max_length=64, description="group names, for some")


class AppAccessIn(BaseModel):
    mode: Literal["home", "private", "public"]
    who: WhoIn | Literal["admins", "everyone"] | None = None


def _name_ok(name: str) -> None:
    if not _NAME.match(name or ""):
        raise ApiError(400, "Invalid app name", "invalid_app_name")


def _refused(e: app_access.AccessError) -> ApiError:
    return ApiError(e.status, str(e), f"app_access_{e.code}", text=said(f"app_access_{e.code}", **e.params))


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
        return await asyncio.to_thread(app_access.view, name, principal.has_scope("users:read"))
    except app_access.AccessError as e:
        raise _refused(e) from None


@router.put("/docker/apps/{name}/access", dependencies=[Depends(require_scope("system:config"))])
async def put_app_access(
    name: str, req: AppAccessIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sets who can reach the app. A public link is confirmed first (428 until then), and only ever
    puts Kiboto's sign-in on the internet, never the app's own port."""
    _name_ok(name)
    if req.mode == "public" and app_access_store.mode_of(name) != "public":
        confirm_or_raise(request, principal, "apps.access_public", name)
    actor = getattr(principal, "username", "") or ""
    try:
        who = req.who.model_dump() if isinstance(req.who, WhoIn) else req.who
        people = principal.has_scope("users:read")
        return await asyncio.to_thread(app_access.change, name, req.mode, who, actor, None, None, people)
    except app_access.AccessError as e:
        raise _refused(e) from None
