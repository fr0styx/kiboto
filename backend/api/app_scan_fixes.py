"""Suggested fixes from the app image scan (later-security): the Security app's list per app, and
setting one finding aside for 90 days with a reason (or showing it again). Administrators only;
both changes are written in the security log, so they show in Activity."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend import users_db
from backend.auth import AuthenticatedPrincipal, counter_ip, get_current_principal, require_scope
from backend.services import app_scan_fixes

router = APIRouter(prefix="/security-hub/app-fixes", tags=["Security"])
_ADMIN_ONLY = [Depends(require_scope("system:config"))]


class FindingIn(BaseModel):
    app: str = Field(min_length=1, max_length=128)
    id: str = Field(min_length=1, max_length=120)
    pkg: str = Field(default="", max_length=200)


class DismissIn(FindingIn):
    reason: str = Field(min_length=1, max_length=app_scan_fixes.MAX_REASON)


@router.get("", dependencies=_ADMIN_ONLY)
async def get_app_fixes() -> dict[str, Any]:
    """Every app with findings, worst severity first: what a newer image can fix (and whether the
    update check found one), what the scanner marks as not affecting the app, what has no fix yet and
    since when, its findings and the ones set aside."""
    return await asyncio.to_thread(app_scan_fixes.suggestions)


def _log(event: str, request: Request, principal: AuthenticatedPrincipal, details: dict[str, Any]) -> None:
    users_db.log_security_event(
        event,
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=counter_ip(request),
        details=details,
    )


@router.post("/dismiss", dependencies=_ADMIN_ONLY)
async def post_app_fix_dismiss(
    req: DismissIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sets one finding of one app aside for 90 days; the reason is required."""
    try:
        entry = await asyncio.to_thread(
            app_scan_fixes.dismiss, req.app, req.id, req.pkg, req.reason, principal.username or ""
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="That app has no such finding.") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    details = {"app": req.app, "finding": req.id, "pkg": req.pkg, "days": app_scan_fixes.DISMISS_DAYS}
    await asyncio.to_thread(
        _log, "app_scan.finding.dismissed", request, principal, {**details, "reason": entry["reason"]}
    )
    return {"status": "ok", "dismissed": entry}


@router.post("/restore", dependencies=_ADMIN_ONLY)
async def post_app_fix_restore(
    req: FindingIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Shows a dismissed finding again."""
    removed = await asyncio.to_thread(app_scan_fixes.restore, req.app, req.id, req.pkg)
    if removed:
        details = {"app": req.app, "finding": req.id, "pkg": req.pkg}
        await asyncio.to_thread(_log, "app_scan.finding.restored", request, principal, details)
    return {"status": "ok", "removed": removed}
