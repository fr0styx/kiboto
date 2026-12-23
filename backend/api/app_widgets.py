"""Desktop widgets that apps offer (mkt-o): the person's list, an administrator's choice of apps,
and the sandboxed frame's files. See backend/services/app_widgets.py."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, request_is_https, require_scope
from backend.errors import ApiError, said
from backend.services import app_use, app_widgets

router = APIRouter(tags=["Docker Containers & Stacks"])
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class AllowIn(BaseModel):
    allowed: bool = Field(description="whether the app's widgets may be added to desktops")


def _person(principal: AuthenticatedPrincipal) -> dict[str, Any] | None:
    """A person signed in to Kiboto; an API key or a system call has no desktop."""
    if principal.is_api_token or principal.is_system:
        return None
    return app_use.person(principal.user_id, principal.username, principal.scopes)


def _collect_app_widgets(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    user = _person(principal)
    widgets = app_widgets.available(user) if user else []
    admin = principal.has_any_scope("system:config")
    offered = app_widgets.offered() if admin else []
    return {"widgets": widgets, "offered": offered, "sizes": app_widgets.SIZES}


@router.get("/app-widgets")
async def get_app_widgets(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The widgets the signed-in person may add to the desktop (each with its frame's address, good
    for some hours), and for administrators every installed app that offers widgets, with whether
    it is allowed."""
    return await asyncio.to_thread(_collect_app_widgets, principal)


def _set_app_widget_allowed(name: str, allowed: bool) -> dict[str, Any]:
    if allowed and name not in {o["app"] for o in app_widgets.offered()}:
        raise ApiError(
            404, "There is no app of that name for you.", "app_use_not_found", text=said("app_use_not_found")
        )
    return {"app": name, "allowed": app_widgets.set_allowed(name, allowed)}


@router.put("/app-widgets/allowed/{name}", dependencies=[Depends(require_scope("system:config"))])
async def put_app_widgets_allowed(name: str, body: AllowIn) -> dict[str, Any]:
    """Allows an app's widgets on the household's desktops, or takes them away (off for every app
    until allowed)."""
    if not _NAME.match(name or ""):
        raise ApiError(400, "Invalid app name", "invalid_app_name")
    return await asyncio.to_thread(_set_app_widget_allowed, name, body.allowed)


def _plain(status: int) -> Response:
    return Response(status_code=status, media_type="text/plain", headers={"Cache-Control": "no-store"})


def _resolve_widget_upstream(grant: dict[str, Any], sub: str, query: str) -> tuple[int, str]:
    if not app_widgets.may_see(grant):
        return 403, ""
    url = app_widgets.upstream(grant, sub, query)
    return (200, url) if url else (503, "")


@router.get("/app-widgets/f/{token}/{sub:path}", include_in_schema=False)
async def get_app_widget_file(token: str, sub: str, request: Request) -> Response:
    """A file of a widget's frame, fetched from the app. The token in the address is the credential;
    the answer is sandboxed whoever opens it."""
    grant = app_widgets.opened(token)
    if not grant or not app_widgets.sub_ok(sub):
        return _plain(404)
    query = request.scope.get("query_string", b"").decode("latin-1")[:1024]
    code, url = await asyncio.to_thread(_resolve_widget_upstream, grant, sub, query)
    if code != 200:
        return _plain(code)
    status, body, kind = await app_widgets.fetch(url)
    origin = f"{'https' if request_is_https(request) else 'http'}://{request.headers.get('host', '')}"
    return Response(
        content=body,
        status_code=status,
        media_type=kind,
        headers={
            "Content-Security-Policy": app_widgets.frame_policy(origin, token),
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            # the frame's own page reads its data from an origin of its own (an opaque one)
            "Access-Control-Allow-Origin": "*",
        },
    )
