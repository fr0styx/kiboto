"""Known weaknesses in app images (ADR 0009): the summary per app, one image's findings, the settings
and "Scan now"."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.services import app_scan
from backend.services.app_scan_trivy import TrivyError

router = APIRouter(tags=["Docker Containers & Stacks"])
READ = Depends(require_scope("containers:read", "containers:manage"))  # not system:view: ADR 0010


@router.get("/docker/scan", dependencies=[READ])
async def get_app_scan() -> dict[str, Any]:
    """Whether the scan is on, its hour, the Java switch, the database's age, and one row per app:
    counts per severity, how many have a fix, and the badge (look: red, amber or empty)."""
    return await asyncio.to_thread(app_scan.status)


@router.get("/docker/scan/{image_id}", dependencies=[READ])
async def get_app_scan_image(image_id: str) -> dict[str, Any]:
    """One image's counts and its first 50 findings, the fixable serious ones first."""
    try:
        return await asyncio.to_thread(app_scan.details, image_id)
    except (KeyError, ValueError):
        raise HTTPException(status_code=404, detail="No scan of that image.") from None


class AppScanSettings(BaseModel):
    on: bool | None = None
    hour: int | None = Field(default=None, ge=0, le=23)
    java: bool | None = None


@router.put("/docker/scan/settings", dependencies=[Depends(require_scope("system:config"))])
async def put_app_scan_settings(
    req: AppScanSettings, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the scan on (confirmed first: 428 until then; it downloads Trivy and its database, then
    reads every app's image as one job) or off, the hour of the daily update, and the Java database
    (confirmed first too: a large download)."""
    before = app_scan.config()
    if req.on and not before["on"]:
        confirm_or_raise(request, principal, "apps.weakness_scan", app_scan.trivy.IMAGE)
    if req.java and not before["java"]:
        confirm_or_raise(request, principal, "apps.weakness_java")
    try:
        return await asyncio.to_thread(app_scan.save, req.on, req.hour, req.java, principal.username or "")
    except (TrivyError, ValueError) as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post("/docker/scan/now", dependencies=[Depends(require_scope("system:config"))])
async def post_app_scan_now(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Updates the database, reads the images not read yet, and matches every app again, as a job."""
    if not app_scan.config()["on"]:
        raise HTTPException(status_code=409, detail="The scan is off.")
    job = await asyncio.to_thread(app_scan.start, "missing", principal.username or None)
    if job is None:
        raise HTTPException(status_code=409, detail="A scan is running already.")
    return {"job_id": job}
