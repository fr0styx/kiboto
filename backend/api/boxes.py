"""Several Kiboto boxes from one place (ADR 0030), batch M1: the managed box's routes.

The switch "Manage several boxes" and what each household box may do here. Giving (watch, manage, or
managing again after a pause) needs a SuperAdmin of this box, signed in as a person, with their own
password and a confirmation; taking back and Pause need only `system:config` and work at once. Turning
the switch on asks the administrator's password; turning it off does not."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, refuse_unless_person, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import boxes, peer_link

router = APIRouter(tags=["Boxes"])

PASSWORD_NEEDED = "admin_password_needed"  # the frontend asks for the password and sends again (admin-password.js)
_STATUS = {"not_linked": 404, "not_household": 403, "too_many": 409, "off": 409}


def _refused(e: peer_link.LinkError) -> ApiError:
    return ApiError(_STATUS.get(e.key, 400), str(e), f"boxes_{e.key}")


def _check_password(principal: AuthenticatedPrincipal, password: str, superadmin: bool) -> None:
    """The person's own password, asked again; a SuperAdmin of this box when `superadmin`. 409 when
    no password came (the page asks for it), 403 when it is wrong, 429 after too many wrong ones."""
    from backend.passwords import verify_password
    from backend.services import login_lockout
    from backend.users_db import get_user_by_id

    refuse_unless_person(principal)
    user = get_user_by_id(principal.user_id) if principal.user_id else None
    if not user or user.get("status", "active") != "active":
        raise ApiError(403, "Sign in again first.", "reauth_failed")
    if superadmin and user.get("role_id") != "superadmin":
        raise ApiError(403, "Only a SuperAdmin of this box can allow this.", "boxes_superadmin_only")
    if not password:
        raise ApiError(409, "Confirm with your own password.", PASSWORD_NEEDED)
    key = f"boxes:{user['id']}"
    if login_lockout.remaining(key) > 0:
        raise ApiError(429, "Too many wrong passwords: wait a few minutes.", "rate_limited")
    stored = user.get("password_hash") or ""
    if not (stored and verify_password(password, stored)):
        login_lockout.register_failure(key)
        boxes.audit("boxes.password_refused", principal.username, "")
        raise ApiError(403, "That password isn't right.", "reauth_failed")
    login_lockout.clear(key)


@router.get("/boxes/managers", dependencies=[Depends(require_scope("system:config"))])
async def get_managers(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Manage several boxes: whether it is on, this box's fingerprint, and each linked box of the
    household with what it may do here (watch, manage, paused). `can_give`: whether this person may
    give (a SuperAdmin signed in as a person). Friends' boxes are never listed."""
    out = await asyncio.to_thread(boxes.status)
    out["can_give"] = principal.role_id == "superadmin" and not principal.is_api_token
    return out


class SwitchIn(BaseModel):
    enabled: bool
    current_password: str = Field("", max_length=256)


@router.post("/boxes/switch", dependencies=[Depends(require_scope("system:config"))])
async def post_switch(
    req: SwitchIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns Manage several boxes on (with the administrator's own password: 409 until it comes) or
    off (at once: every watch and manage call is refused from then on)."""
    if req.enabled and not peer_link.boxes_enabled():
        await asyncio.to_thread(_check_password, principal, req.current_password, False)
    return await asyncio.to_thread(boxes.set_enabled, req.enabled, principal.username, client_ip(request))


class GrantsIn(BaseModel):
    watch: bool
    manage: bool
    paused: bool = False
    current_password: str = Field("", max_length=256)


@router.post("/boxes/managers/{box_id}", dependencies=[Depends(require_scope("system:config"))])
async def post_grants(
    box_id: str, req: GrantsIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """What that household box may do here. Giving watch or manage, or managing again after a pause,
    needs a SuperAdmin's own password (409 until it comes) and a confirmation (428 boxes.give_manage);
    taking back and pausing happen at once. 403 boxes_not_household for a friend's box."""
    rec = peer_link.link(box_id) if len(box_id) == 16 else None
    if rec is None:
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")
    if not peer_link.household(rec):
        raise ApiError(403, "Only the household's own boxes can watch or manage this one.", "boxes_not_household")
    if boxes.widens(rec, req.watch, req.manage, req.paused):
        if not peer_link.boxes_enabled():
            raise ApiError(409, "Turn on Manage several boxes first.", "boxes_off")
        await asyncio.to_thread(_check_password, principal, req.current_password, True)
        confirm_or_raise(request, principal, "boxes.give_manage", str(rec.get("name") or box_id))
    try:
        return await asyncio.to_thread(
            boxes.set_grants, box_id, req.watch, req.manage, req.paused, principal.username, client_ip(request)
        )
    except peer_link.LinkError as e:
        raise _refused(e) from None
