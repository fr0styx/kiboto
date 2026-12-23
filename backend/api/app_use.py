"""Each person's own apps (ADR 0010): their list, and for an app they look after: restart, logs and
update. Open to every signed-in person; each route checks the person's level for that app itself
(backend/services/app_use.py), and an app that is not theirs answers 404 like one that is not there."""

from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any

from fastapi import APIRouter, Depends, Request, Response

from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.errors import ApiError, said
from backend.services import app_use

router = APIRouter(tags=["Docker Containers & Stacks"])
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_JOB = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _person(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """A person signed in to Kiboto. An API token or a system call counts only when it may manage
    every app anyway: per-person sharing is for people."""
    if (principal.is_api_token or principal.is_system) and not principal.has_any_scope(
        "containers:manage", "system:config"
    ):
        raise ApiError(403, "Only a person signed in to Kiboto has apps of their own.", "app_use_people_only")
    return app_use.person(principal.user_id, principal.username, principal.scopes)


def _not_yours() -> ApiError:
    return ApiError(404, "There is no app of that name for you.", "app_use_not_found", text=said("app_use_not_found"))


def _name_ok(name: str) -> None:
    if not _NAME.match(name or ""):
        raise ApiError(400, "Invalid app name", "invalid_app_name")


@router.get("/apps/mine")
async def get_my_apps(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The apps shared with the signed-in person (every app for an administrator): name, state,
    the address to open, their level ("open", "look_after", "admin") and what they may do; the
    address of its logo ("" without one), and the catalog's category and tags when its image is
    in the catalog."""
    user = _person(principal)
    return {"apps": await asyncio.to_thread(app_use.mine, user)}


@router.get("/apps/{name}/logo", response_class=Response, responses={200: {"content": {"image/png": {}}}})
async def get_my_app_logo(
    name: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Response:
    """The logo of an app in the person's list (the "logo" address /apps/mine gives). Only for an
    app that list holds; any other answers 404 like an app that is not there. Kiboto fetches the
    logo once from the catalog's logo hosts and serves its copy."""
    _name_ok(name)
    try:
        data, ctype = await asyncio.to_thread(app_use.logo, _person(principal), name)
    except app_use.NotYours:
        raise _not_yours() from None
    etag = f'"{hashlib.blake2b(data, digest_size=12).hexdigest()}"'
    headers = {"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff", "ETag": etag}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=ctype, headers=headers)


@router.post("/apps/{name}/restart")
async def post_my_app_restart(
    name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Restarts an app the person looks after (all its containers)."""
    _name_ok(name)
    try:
        return await asyncio.to_thread(app_use.restart, _person(principal), name)
    except app_use.NotYours:
        raise _not_yours() from None


@router.get("/apps/{name}/logs")
async def get_my_app_logs(
    name: str, tail: int = 200, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The last log lines of an app the person looks after."""
    _name_ok(name)
    try:
        return await asyncio.to_thread(app_use.logs, _person(principal), name, tail)
    except app_use.NotYours:
        raise _not_yours() from None


@router.post("/apps/{name}/update")
async def post_my_app_update(
    name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts the safe update of an app the person looks after: {"status": "started" | "up_to_date"
    | "already_updating", "job_id"}."""
    _name_ok(name)
    try:
        return await asyncio.to_thread(app_use.update, _person(principal), name)
    except app_use.NotYours:
        raise _not_yours() from None


@router.get("/apps/{name}/update/{job_id}")
async def get_my_app_update(
    name: str, job_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """How that update goes: the job's line for this app."""
    _name_ok(name)
    if not _JOB.match(job_id or ""):
        raise ApiError(400, "Invalid job id", "invalid_job_id")
    try:
        return await asyncio.to_thread(app_use.update_report, _person(principal), name, job_id)
    except app_use.NotYours:
        raise _not_yours() from None
