"""The household's settings for the Start menu: the default pins per role (stage 6b).

Each person reads the default pins of their own role; an administrator (system:config) also reads
every role's, and changes them. See backend/services/start_defaults.py. Moving an installed app to
another group of Start is per app: PUT /docker/apps/{name}/start/group (api/app_access.py).
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.services import start_defaults

router = APIRouter(tags=["Start menu"])
ADMIN = "system:config"


class StartPinsIn(BaseModel):
    pins: list[str] = Field(
        max_length=start_defaults.MAX_PINS,
        description="Start entry ids in order: Kiboto's own (fm), docker:<app> or vm:<id>",
    )


def _kib_roles() -> dict[str, bool]:
    """Which roles may ask Kib (the editor's preview leaves Kib out for the others)."""
    from backend.services import ai_access

    try:
        access = ai_access.role_access()
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.warning("[Start] Could not read who may use Kib", exc_info=True)
        return {}
    return {**access, **{r: True for r in ai_access.ALWAYS_ON}}


def _admin_view() -> list[dict[str, Any]]:
    kept = start_defaults.all_pins()
    kib = _kib_roles()
    return [{**r, "pins": kept.get(r["id"]), "kib": kib.get(r["id"], True)} for r in start_defaults.roles()]


async def _role_ok(role_id: str) -> None:
    if not start_defaults.ROLE.match(role_id or ""):
        raise ApiError(400, "That is not a role.", "start_role_invalid")
    from backend.users_db import get_role

    if not await asyncio.to_thread(get_role, role_id):
        raise ApiError(404, "There is no role of that name.", "start_role_not_found")


@router.get("/start/defaults")
async def get_start_defaults(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The default Start pins of the signed-in person's role ("pins": null while the household keeps
    Kiboto's own). For an administrator also every role, with its name, scopes, whether it may ask
    Kib, and its pins."""
    out: dict[str, Any] = {
        "role": principal.role_id,
        "pins": await asyncio.to_thread(start_defaults.pins_for, principal.role_id),
        "max": start_defaults.MAX_PINS,
    }
    if principal.has_scope(ADMIN):
        out["roles"] = await asyncio.to_thread(_admin_view)
    return out


@router.put("/start/defaults/{role_id}", dependencies=[Depends(require_scope(ADMIN))])
async def put_start_defaults(
    role_id: str, req: StartPinsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sets the apps Start pins for people of this role who have not changed their own pins.
    Presentation only: each person still sees only what they may open."""
    await _role_ok(role_id)
    try:
        pins = await asyncio.to_thread(start_defaults.set_pins, role_id, req.pins, principal.username or "")
    except ValueError as e:
        raise ApiError(400, str(e), "start_pins_invalid") from None
    return {"role": role_id, "pins": pins}


@router.delete("/start/defaults/{role_id}", dependencies=[Depends(require_scope(ADMIN))])
async def reset_start_defaults(
    role_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The role gets Kiboto's own default pins again."""
    await _role_ok(role_id)
    await asyncio.to_thread(start_defaults.reset, role_id, principal.username or "")
    return {"role": role_id, "pins": None}
