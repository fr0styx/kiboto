"""App Center's own settings and the household's requests for apps.

- /docker/app-center/settings: the household's defaults (backend/services/app_center_settings.py).
  Anyone who sees App Center reads them; App managers and administrators change them.
- /docker/app-center/registries: sign-ins to image registries. Written, never read back: the
  answer says which registries have one saved, not the password.
- /docker/app-center/access: who can open and who looks after every app, at once (administrators,
  as only they change it).
- /apps/requests: Ask to install (backend/services/app_requests.py). Adults who may not install ask;
  kids and guests may not (system:view, which they lack); App managers and administrators answer.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import app_center_prefs, app_center_settings, app_registries, app_requests

router = APIRouter(tags=["Docker Containers & Stacks"])
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_REQ = re.compile(r"^[a-f0-9]{16}$")
MANAGE = ("*", "containers:*", "containers:manage", "containers:admin")


class RegistryOut(BaseModel):
    registry: str
    username: str
    saved: bool = Field(description="a password or token is saved (it is never sent back)")


class AppCenterSettingsOut(BaseModel):
    default_policy: Literal["notify", "auto", "off"] = Field(
        description="what happens to a new version of an app with no choice of its own"
    )
    default_chosen: bool = Field(description="the household chose the default (else Kiboto's: notify)")
    check_hour: int | None = Field(description="the hour of the daily look for new versions; null: every 24 h")
    way_back_days: int = Field(description="days an update can be undone (keep_days)")
    data_folder: str = Field(description="where apps keep their data (chosen by Kiboto)")
    registries: list[RegistryOut]
    keep_days: Literal[1, 7, 30] = Field(description="days an updated app's old version is kept to go back to")
    tidy_on_remove: bool = Field(description="Remove app also deletes its downloaded image, ticked to begin with")
    image_cleanup: Literal["off", "daily", "weekly"] = Field(
        description="images no app uses are deleted at 04:00 (weekly: Sundays), only while their drive is awake"
    )
    others_may_ask: bool = Field(description="adults who may not install apps may ask for one")
    alerts: dict[str, bool] = Field(description="the household's news about apps: crash, updates, password, guard, git")


class AppCenterSettingsIn(BaseModel):
    default_policy: Literal["notify", "auto", "off"] | None = None
    check_hour: int | None = Field(default=None, ge=0, le=23)
    every_day: bool = Field(default=False, description="true: no hour, every 24 hours from the start")
    keep_days: Literal[1, 7, 30] | None = None
    tidy_on_remove: bool | None = None
    image_cleanup: Literal["off", "daily", "weekly"] | None = None
    others_may_ask: bool | None = None
    alerts: dict[str, bool] | None = Field(default=None, max_length=8)


class RegistryIn(BaseModel):
    registry: str = Field(min_length=1, max_length=260)
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(default="", max_length=4096, description="empty keeps the one saved before")


class RegistriesOut(BaseModel):
    registries: list[RegistryOut]


class TeamOut(BaseModel):
    people: list[str]
    groups: list[str]


class AppAccessRowOut(BaseModel):
    mode: Literal["home", "private", "public"]
    who: Literal["admins", "everyone", "some"]
    people: list[str] = Field(description="user names picked, for some")
    groups: list[str]
    look_after: TeamOut


class AccessOverviewOut(BaseModel):
    apps: dict[str, AppAccessRowOut] = Field(description="apps with a choice of their own, by name")
    default: AppAccessRowOut = Field(description="what every other app has")


class AppRequestOut(BaseModel):
    id: str
    app_id: str
    app_name: str
    who: str
    at: int
    note: str
    status: Literal["open", "approved", "declined"]
    decided_by: str = ""
    decided_at: int = 0


class AppRequestsOut(BaseModel):
    requests: list[AppRequestOut]


class AskableAppOut(BaseModel):
    id: str
    name: str
    description: str
    category: str


class MyAppRequestsOut(BaseModel):
    can_ask: bool = Field(
        description="false for someone who installs apps themself, and for everyone while asking is turned off"
    )
    requests: list[AppRequestOut]


class AskableOut(BaseModel):
    apps: list[AskableAppOut]


class AppRequestIn(BaseModel):
    app_id: str = Field(min_length=1, max_length=128)
    note: str = Field(default="", max_length=app_requests.MAX_NOTE)


class AppRequestDecisionOut(BaseModel):
    request: AppRequestOut


def _refused(e: app_requests.RequestError) -> ApiError:
    return ApiError(e.status, str(e), e.code)


def _installs(principal: AuthenticatedPrincipal) -> bool:
    return principal.has_any_scope(*MANAGE)


@router.get(
    "/docker/app-center/settings",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
    response_model=AppCenterSettingsOut,
)
async def get_app_center_settings() -> dict[str, Any]:
    """The household's App Center settings: the default for new versions, the hour of the daily
    look, the days an update can be undone, where apps keep their data, and the registries signed
    in to (never their passwords)."""
    return await asyncio.to_thread(app_center_settings.view)


@router.put(
    "/docker/app-center/settings",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppCenterSettingsOut,
)
async def put_app_center_settings(req: AppCenterSettingsIn) -> dict[str, Any]:
    """Changes the fields sent; the others stay as they are."""
    fields: dict[str, Any] = {}
    if req.default_policy is not None:
        fields["default_policy"] = req.default_policy
    if req.every_day:
        fields["check_hour"] = None
    elif req.check_hour is not None:
        fields["check_hour"] = req.check_hour
    for key in ("keep_days", "tidy_on_remove", "image_cleanup", "others_may_ask", "alerts"):
        if getattr(req, key) is not None:
            fields[key] = getattr(req, key)
    try:
        return await asyncio.to_thread(app_center_settings.change, fields)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_setting") from None


@router.put(
    "/docker/app-center/registries",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=RegistriesOut,
)
async def put_app_center_registry(req: RegistryIn) -> dict[str, Any]:
    """Saves a sign-in to an image registry, used when Kiboto looks for and fetches new versions.
    The answer lists the registries signed in to, never a password."""
    try:
        regs = await asyncio.to_thread(app_registries.save_registry, req.registry, req.username, req.password)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_registry") from None
    return {"registries": regs}


@router.delete(
    "/docker/app-center/registries/{registry}",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=RegistriesOut,
)
async def delete_app_center_registry(registry: str) -> dict[str, Any]:
    """Forgets the sign-in to a registry."""
    try:
        gone = await asyncio.to_thread(app_registries.forget_registry, registry)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_registry") from None
    if not gone:
        raise ApiError(404, "No sign-in is saved for that registry.", "app_center_no_registry")
    return {"registries": await asyncio.to_thread(app_registries.registries)}


def _access_row(rec: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    who, team = rec.get("who") or {}, rec.get("look_after") or {}
    return {
        "mode": rec.get("mode") or "home",
        "who": who.get("mode") or "admins",
        "people": [names.get(str(i), str(i)) for i in who.get("people") or []],
        "groups": list(who.get("groups") or []),
        "look_after": {
            "people": [names.get(str(i), str(i)) for i in team.get("people") or []],
            "groups": list(team.get("groups") or []),
        },
    }


def _access_overview() -> dict[str, Any]:
    from backend.services import app_access_store
    from backend.users_db import list_users

    names = {str(u.get("id")): str(u.get("username") or u.get("id")) for u in list_users()}
    recs = app_access_store.records()
    return {
        "apps": {name: _access_row(rec, names) for name, rec in recs.items()},
        "default": _access_row(app_access_store.record(""), names),
    }


@router.get(
    "/docker/app-center/access",
    dependencies=[Depends(require_scope("system:config"))],
    response_model=AccessOverviewOut,
)
async def get_app_center_access() -> dict[str, Any]:
    """Every app's reach, who may open it and who looks after it, in one answer (read from what
    each app's own access setting saved); apps not listed have the default."""
    return await asyncio.to_thread(_access_overview)


@router.get(
    "/apps/requests",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppRequestsOut,
)
async def get_app_requests() -> dict[str, Any]:
    """Requests for apps that wait for an answer, oldest first."""
    return {"requests": await asyncio.to_thread(app_requests.open_requests)}


@router.get(
    "/apps/requests/mine",
    dependencies=[Depends(require_scope("system:view"))],
    response_model=MyAppRequestsOut,
)
async def get_my_app_requests(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The signed-in adult's own requests (open ones, and answered ones of the last days), and
    whether they ask at all (someone who installs apps does not)."""
    mine = await asyncio.to_thread(app_requests.mine, principal.username or "")
    may = await asyncio.to_thread(app_center_prefs.others_may_ask)
    return {"can_ask": may and not _installs(principal) and bool(principal.username), "requests": mine}


@router.get(
    "/apps/requests/catalog",
    dependencies=[Depends(require_scope("system:view"))],
    response_model=AskableOut,
)
async def get_askable_apps() -> dict[str, Any]:
    """The catalog's apps to ask for: name, a line about each and its category."""
    return {"apps": await asyncio.to_thread(app_requests.askable)}


@router.post(
    "/apps/requests",
    dependencies=[Depends(require_scope("system:view"))],
    response_model=AppRequestDecisionOut,
)
async def post_app_request(
    req: AppRequestIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Asks for an app: the household's App managers and administrators are told and approve or
    decline it. 409 when this person has asked for it already; someone who installs apps installs."""
    if not _ID.match(req.app_id):
        raise ApiError(400, "Invalid app id", "invalid_app_id")
    if _installs(principal):
        raise ApiError(409, "You can install apps yourself.", "app_request_installs")
    if principal.is_api_token or principal.is_system:
        raise ApiError(403, "Only a person signed in to Kiboto can ask for an app.", "app_request_people_only")
    try:
        r = await asyncio.to_thread(app_requests.ask, principal.username or "", req.app_id, req.note)
    except app_requests.RequestError as e:
        raise _refused(e) from None
    return {"request": r}


async def _decide(request_id: str, approve: bool, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    if not _REQ.match(request_id or ""):
        raise ApiError(400, "Invalid request id", "invalid_request_id")
    try:
        r = await asyncio.to_thread(app_requests.decide, request_id, approve, principal.username or "")
    except app_requests.RequestError as e:
        raise _refused(e) from None
    return {"request": r}


@router.post(
    "/apps/requests/{request_id}/approve",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppRequestDecisionOut,
)
async def post_app_request_approve(
    request_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Approves a request and tells the person who asked. The app is then installed by the
    approver, through the normal install and with the approver's rights."""
    return await _decide(request_id, True, principal)


@router.post(
    "/apps/requests/{request_id}/decline",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppRequestDecisionOut,
)
async def post_app_request_decline(
    request_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Declines a request and tells the person who asked."""
    return await _decide(request_id, False, principal)
