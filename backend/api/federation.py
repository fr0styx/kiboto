"""Friends' Kiboto (ADR 0028): the household switch. Off by default; administrators only."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import federation, peer_link

router = APIRouter(tags=["Federation"])


@router.get("/federation", dependencies=[Depends(require_scope("system:view"))])
async def get_federation() -> dict[str, Any]:
    """Whether Friends' Kiboto is on, this box's fingerprint, the listener on port 8095 and each
    linked box (name, origin, what it may do here, its day key's number, the last contact)."""
    return await asyncio.to_thread(federation.status)


class SwitchIn(BaseModel):
    enabled: bool


@router.put("/federation", dependencies=[Depends(require_scope("system:config"))])
async def put_federation(
    req: SwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns Friends' Kiboto on or off. On: this box's key is made (once), port 8095 listens for
    the tailnet only, and boxes paired with a code move onto sealed messages when theirs is on too.
    409 fed_port_taken when another program holds port 8095."""
    actor = getattr(principal, "username", "") or ""
    try:
        return await asyncio.to_thread(federation.set_enabled, req.enabled, actor)
    except peer_link.LinkError as e:  # port 8095 is held by another program: it stays off
        raise ApiError(409, str(e), f"fed_{e.key}") from None
