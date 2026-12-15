"""App Center's own settings and the household's requests for apps.

- /docker/app-center/settings: the household's defaults (backend/services/app_center_settings.py).
  Anyone who sees App Center reads them; App managers and administrators change them.
- /docker/app-center/registries: sign-ins to image registries. Written, never read back: the
  answer says which registries have one saved, not the password.
- /docker/app-center/places, /new-place, /offered: the pool apps installed from now on keep their
  data on and the shared folders an install offers (administrators only; apps_new_place.py).
- /docker/app-center/access: who can open and who looks after every app, at once (administrators,
  as only they change it).
- /apps/requests: Ask to install (backend/services/app_requests.py). Adults who may not install ask;
  kids and guests may not (system:view, which they lack); App managers and administrators answer.
- /apps/install: an adult installs a plain app of Kiboto's catalog themself, only while an
  administrator lets adults install (backend/services/app_self_install.py).
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.api.pool_first import pool_first
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import app_center_prefs, app_center_settings, app_registries, app_requests, app_self_install

router = APIRouter(tags=["Docker Containers & Stacks"])
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_REQ = re.compile(r"^[a-f0-9]{16}$")
MANAGE = ("*", "containers:*", "containers:manage", "containers:admin")


class RegistryOut(BaseModel):
    registry: str
    username: str
    saved: bool = Field(description="a password or token is saved (it is never sent back)")


class OfferedFolder(BaseModel):
    name: str = Field(min_length=1, max_length=64, description="a shared folder's name")
    read_only: bool = Field(default=True, description="the app may read it only")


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
    install_by: Literal["admins", "adults"] = Field(
        description="who installs apps: administrators and app managers, or also every adult (Kiboto's catalog)"
    )
    new_open: Literal["admins", "everyone"] = Field(description="who may open an app installed from now on")
    new_reach: Literal["home", "private"] = Field(
        description="where an app installed from now on can be reached from: home, or also the private network"
    )
    new_sign_in: bool = Field(description="Kiboto's sign-in stands in front of an app installed from now on")
    power_grace: Literal[0, 30, 60, 120, 300, 600] = Field(
        default=0, description="seconds on the UPS battery before Kiboto stops its apps; 0: when the battery runs low"
    )
    docker_range: str = Field(
        default="", description="the private range the networks Kiboto makes take addresses from; empty: Docker picks"
    )
    new_data_folder: str = Field(default="", description="where an app installed now keeps its data")
    new_data_picked: bool = Field(default=False, description="an administrator picked a pool for new apps")
    new_data_away: bool = Field(
        default=False, description="the pool picked is not here now: new apps use Kiboto's own place until it is"
    )
    new_data_name: str = Field(default="", description="the name of the pool new apps go to ('' when not known)")
    new_data_free: int | None = Field(default=None, description="free bytes there; null while its drive sleeps")
    offered: list[OfferedFolder] = Field(
        default_factory=list, description="the shared folders an install offers, each ticked unless unticked"
    )
    gpu: bool = Field(default=False, description="this NAS has a graphics chip apps can use (a render device)")


class AppCenterSettingsIn(BaseModel):
    default_policy: Literal["notify", "auto", "off"] | None = None
    check_hour: int | None = Field(default=None, ge=0, le=23)
    every_day: bool = Field(default=False, description="true: no hour, every 24 hours from the start")
    keep_days: Literal[1, 7, 30] | None = None
    tidy_on_remove: bool | None = None
    image_cleanup: Literal["off", "daily", "weekly"] | None = None
    others_may_ask: bool | None = None
    alerts: dict[str, bool] | None = Field(default=None, max_length=8)
    install_by: Literal["admins", "adults"] | None = None
    new_open: Literal["admins", "everyone"] | None = None
    new_reach: Literal["home", "private"] | None = None
    new_sign_in: bool | None = None
    power_grace: Literal[0, 30, 60, 120, 300, 600] | None = None
    docker_range: str | None = Field(default=None, max_length=18)


class DataPlaceOut(BaseModel):
    id: str
    name: str
    folder: str = Field(description="the pool's appdata folder, where new apps would keep their data")
    free_bytes: int


class PlacesOut(BaseModel):
    pools: list[DataPlaceOut] = Field(description="the pools new apps may keep their data on")
    kiboto_folder: str = Field(description="Kiboto's own place, used while no pool is picked")
    picked: str = Field(description="the folder picked for new apps ('' for Kiboto's own place)")
    shares: list[str] = Field(description="the shared folders here that an install can offer")


class NewPlaceIn(BaseModel):
    folder: str = Field(default="", max_length=4096, description="one of the pools' folders; empty: Kiboto's own")


class OfferedIn(BaseModel):
    folders: list[OfferedFolder] = Field(max_length=12)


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


class AppsSpaceOut(BaseModel):
    asleep: bool = Field(description="the apps' drive sleeps: nothing was asked, so it stays asleep")
    freeable_bytes: int | None = Field(
        description="what Free up space could give back now: unused images and build cache (Docker's own records)"
    )


class BackupStopOut(BaseModel):
    names: list[str] = Field(description="the apps there are")
    stop: list[str] = Field(description="the apps stopped while they are backed up")


class BackupStopIn(BaseModel):
    stop: bool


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
    self_install: bool = Field(default=False, description="an adult may install it themself (when adults install)")


class MyAppRequestsOut(BaseModel):
    can_ask: bool = Field(
        description="false for someone who installs apps themself, and for everyone while asking is turned off"
    )
    can_install: bool = Field(
        default=False, description="an adult who installs plain catalog apps themself (Who may install: Adults)"
    )
    requests: list[AppRequestOut]


class AskableOut(BaseModel):
    apps: list[AskableAppOut]


class AppRequestIn(BaseModel):
    app_id: str = Field(min_length=1, max_length=128)
    note: str = Field(default="", max_length=app_requests.MAX_NOTE)


class AppRequestDecisionOut(BaseModel):
    request: AppRequestOut


class SelfInstallIn(BaseModel):
    app_id: str = Field(min_length=1, max_length=128)


class SelfInstallOut(BaseModel):
    app_id: str
    app_name: str
    started: bool = Field(description="the install runs as the person's job (Jobs shows it)")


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
async def put_app_center_settings(
    req: AppCenterSettingsIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    """Changes the fields sent; the others stay as they are. Who installs apps and what a new app
    is open to are for administrators only."""
    fields: dict[str, Any] = {}
    if req.default_policy is not None:
        fields["default_policy"] = req.default_policy
    if req.every_day:
        fields["check_hour"] = None
    elif req.check_hour is not None:
        fields["check_hour"] = req.check_hour
    keys = ("keep_days", "tidy_on_remove", "image_cleanup", "others_may_ask", "alerts", "power_grace", "docker_range")
    for key in (*keys, *app_center_prefs.ACCESS):
        if getattr(req, key) is not None:
            fields[key] = getattr(req, key)
    if any(k in fields for k in app_center_prefs.ACCESS) and not principal.has_scope("system:config"):
        raise ApiError(
            403, "Only administrators change who installs apps and who a new app is for.", "app_center_admins_only"
        )
    if "docker_range" in fields and not principal.has_scope("system:config"):
        raise ApiError(
            403, "Only administrators change the address range of Kiboto's networks.", "app_center_admins_only"
        )
    try:
        return await asyncio.to_thread(app_center_settings.change, fields)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_setting") from None


def _admin(principal: AuthenticatedPrincipal) -> None:
    if not principal.has_scope("system:config"):
        raise ApiError(403, "Only administrators change where new apps keep their data.", "app_center_admins_only")


@router.get(
    "/docker/app-center/places",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=PlacesOut,
)
async def get_app_center_places(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    """What an administrator picks from: the pools new apps may keep their data on (as the storage
    lists them), Kiboto's own place, the folder picked now and the shared folders here."""
    from backend.services import apps_new_place

    _admin(principal)

    def read() -> dict[str, Any]:
        return {
            "pools": apps_new_place.choices(),
            "kiboto_folder": apps_new_place.kibotos_place(),
            "picked": apps_new_place.picked_folder(),
            "shares": sorted(apps_new_place.shares()),
        }

    return await asyncio.to_thread(read)


@router.put(
    "/docker/app-center/new-place",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppCenterSettingsOut,
)
async def put_app_center_new_place(
    req: NewPlaceIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    """Apps installed from now on keep their data on the pool picked (empty: Kiboto's own place).
    Apps already installed stay where they are. Written to the security log."""
    from backend.services import apps_new_place

    _admin(principal)
    try:
        await asyncio.to_thread(apps_new_place.pick, req.folder, principal)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_place") from None
    return await asyncio.to_thread(app_center_settings.view)


@router.put(
    "/docker/app-center/offered",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=AppCenterSettingsOut,
)
async def put_app_center_offered(
    req: OfferedIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    """The shared folders an install offers new apps, each read only or read and write. Apps already
    installed keep what they have. Written to the security log."""
    from backend.services import apps_new_place

    _admin(principal)
    items = [f.model_dump() for f in req.folders]
    try:
        await asyncio.to_thread(apps_new_place.set_offered, items, principal)
    except ValueError as e:
        raise ApiError(400, str(e), "app_center_bad_offered") from None
    return await asyncio.to_thread(app_center_settings.view)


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


@router.get(
    "/docker/app-center/space",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
    response_model=AppsSpaceOut,
)
async def get_app_center_space() -> dict[str, Any]:
    """What Free up space could give back now, from Docker's own records of its images and build
    cache (no folder is read); nothing is asked while the apps' drive sleeps."""
    from backend.services import apps_disk

    got = await asyncio.to_thread(apps_disk.freeable)
    return {"asleep": got["asleep"], "freeable_bytes": got["bytes"]}


@router.get(
    "/docker/app-center/backup-stop",
    dependencies=[Depends(require_scope("containers:read", "containers:manage"))],
    response_model=BackupStopOut,
)
async def get_app_center_backup_stop() -> dict[str, Any]:
    """The apps there are and those stopped while they are backed up (off for every app until set)."""
    from backend.services import backup_apps

    got = await asyncio.to_thread(backup_apps.summary)
    return {"names": got["names"], "stop": got["stop"]}


@router.put(
    "/docker/app-center/backup-stop/{name}",
    dependencies=[Depends(require_scope("containers:manage"))],
    response_model=BackupStopOut,
)
async def put_app_center_backup_stop(name: str, req: BackupStopIn) -> dict[str, Any]:
    """Whether an app is stopped before its data is backed up and started after (as on the Backup page)."""
    from backend.services import backup_apps

    if not _ID.match(name):
        raise ApiError(400, "Pick an app.", "invalid_app_id")
    stop = await asyncio.to_thread(backup_apps.set_stop, name, req.stop)
    got = await asyncio.to_thread(backup_apps.summary)
    return {"names": got["names"], "stop": stop}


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
    can_install = await asyncio.to_thread(app_self_install.may_install, principal)
    return {
        "can_ask": may and not _installs(principal) and bool(principal.username),
        "can_install": can_install and not principal.is_api_token,
        "requests": mine,
    }


@router.get(
    "/apps/requests/catalog",
    dependencies=[Depends(require_scope("system:view"))],
    response_model=AskableOut,
)
async def get_askable_apps() -> dict[str, Any]:
    """The catalog's apps to ask for: name, a line about each and its category, and whether an
    adult may install it themself while adults install apps."""
    apps = await asyncio.to_thread(app_requests.askable)
    plain = await asyncio.to_thread(app_self_install.installable_ids)
    return {"apps": [{**a, "self_install": a["id"] in plain} for a in apps]}


@router.post(
    "/apps/install",
    dependencies=[Depends(require_scope("system:view")), Depends(pool_first)],
    response_model=SelfInstallOut,
    status_code=202,
)
async def post_self_install(
    req: SelfInstallIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """An adult installs an app of Kiboto's catalog themself, while the household lets adults
    install (App Center → Settings → Who may install). Only apps that ask for nothing an
    administrator must allow, with the install's defaults; 403 otherwise, and for everyone while
    administrators install."""
    if not _ID.match(req.app_id):
        raise ApiError(400, "Invalid app id", "invalid_app_id")
    if principal.is_api_token or principal.is_system:
        raise ApiError(403, "Only a person signed in to Kiboto can install an app here.", "app_request_people_only")
    try:
        return await asyncio.to_thread(app_self_install.start, principal, req.app_id)
    except app_self_install.InstallRefused as e:
        raise ApiError(e.status, str(e), e.code) from None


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
