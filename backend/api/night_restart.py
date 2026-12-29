"""A restart at 03:00 when an update needs one (Kiboto OS). See backend/services/night_restart.py."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend import runtime
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, SaidError
from backend.services import night_restart

router = APIRouter(tags=["System"])


class NightRestartIn(BaseModel):
    tonight: bool


class NightRestartSetting(BaseModel):
    auto: bool


def _kiboto_os() -> None:
    if not runtime.managed_host():
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/system/night-restart", dependencies=[Depends(require_scope("system:config")), Depends(_kiboto_os)])
def get_night_restart() -> dict[str, Any]:
    """Whether an update waits for a restart, and how it stands with doing that at 03:00: `phase` is "offer",
    "planned", "waiting", "called_off", "never" (`why`) or "power" (the power schedule finishes it)."""
    return night_restart.view()


@router.post("/system/night-restart", dependencies=[Depends(require_scope("system:power")), Depends(_kiboto_os)])
def post_night_restart(
    req: NightRestartIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Plans the restart for the next 03:00, or calls it off for that night. 409 when it cannot be planned."""
    if not req.tonight:
        return night_restart.call_off(principal.username)
    try:
        return night_restart.plan(principal.username)
    except SaidError as e:
        raise ApiError(409, str(e), "night_restart", text=e.text) from e


@router.put("/system/night-restart", dependencies=[Depends(require_scope("system:power")), Depends(_kiboto_os)])
def put_night_restart(
    req: NightRestartSetting, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """ "Restart when an update needs it": plans the next 03:00 by itself whenever an update waits for one."""
    return night_restart.set_auto(req.auto, principal.username)
