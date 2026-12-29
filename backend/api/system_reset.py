"""Reset or give away (Settings, System): "Settings to new". Kiboto OS only; administrators only."""

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.api.system import nothing_in_the_way
from backend.api.system_disk import ONLY
from backend.api.system_disk import guarded_power as _power
from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import release_floor, system_resets

router = APIRouter()


async def _asked(what: Any, *args: Any) -> Any:
    """What root answers: a wrong password is said as such, a refusal in its own words."""
    try:
        return await asyncio.to_thread(what, *args)
    except (PermissionError, ValueError) as e:
        if (asked := release_floor.refused_by_root(e)) is not None:
            return asked
        if isinstance(e, PermissionError):
            raise
        raise ApiError(409, str(e), "system_reset", text=getattr(e, "text", None)) from e


@router.get("/system/reset", dependencies=ONLY)
async def get_system_reset() -> dict[str, Any]:
    """What "Settings to new" would remove, what stays, what is kept closed for root only, names nobody
    knows, and what earlier resets kept. Changes nothing."""
    return await _asked(system_resets.page)


@router.post("/system/reset/copy", dependencies=ONLY)
async def copy_settings_before_reset() -> dict[str, Any]:
    """Copies the settings to every storage pool that is awake and reads each copy back. `failed` names
    the pools without a good one."""
    return await _asked(system_resets.copy_now)


class ResetIn(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256, description="Your own password")
    seen: str = Field(..., pattern=r"^[0-9a-f]{128}$", description="The `mark` of the list the person was shown")
    copied: list[str] = Field(
        ..., min_length=1, max_length=64, description="The pools the list named a fresh copy of the settings on"
    )
    without_copy: Literal[False] = Field(False, description="A fresh verified copy is required")


@router.post("/system/reset", dependencies=ONLY)
async def reset_settings(
    req: ResetIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Sets the settings to new and restarts the machine. People, the list of apps, settings and history
    go; files, pools, virtual machines and what apps keep stay. An administrator's own sign-in and
    password, checked by root. Refused while other work runs (409 busy_jobs), when something is no longer
    as the list showed it (409), or without a fresh verified copy of the settings."""
    refuse_unless_person(principal)
    confirm_or_raise(request, principal, "system.reset", "")
    await asyncio.to_thread(nothing_in_the_way)
    done = await _asked(
        system_resets.ask, principal.user_id or "", req.current_password, req.seen, req.copied, req.without_copy
    )
    if not isinstance(done, dict):
        return done
    try:
        restarts = await asyncio.to_thread(_power, "reboot", False)
    except (OSError, RuntimeError):  # it happens at the next restart, and can be taken back until then
        restarts = False
    return {**done, "restarts": bool(restarts)}


@router.post("/system/reset/cancel", dependencies=ONLY)
async def cancel_reset() -> dict[str, Any]:
    """Takes back a reset that waits for the restart: everything stays as it is."""
    return await _asked(system_resets.cancel)
