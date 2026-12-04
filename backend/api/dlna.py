"""The DLNA media server's settings: the administrator's switch, the folders TVs at home may see,
and how it stands. The TVs themselves talk to the server on a port of its own (dlna_server), never
through this API."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import dlna

router = APIRouter(tags=["DLNA media server"])
ADMIN = Depends(require_scope("system:config"))


class DlnaSettings(BaseModel):
    enabled: bool | None = None
    folders: list[str] | None = Field(default=None, max_length=dlna.MAX_FOLDERS)


@router.get("/dlna", dependencies=[ADMIN])
async def get_dlna() -> dict[str, Any]:
    """Says whether the server is on, which folders it shows and how it stands.

    {enabled, folders: [{path, name}], name, running, how, addresses, port, devices_recent, error,
    suggested: [{path, name, videos}]}: suggested are folders worth offering (Kib's folders and others
    the index knows that hold videos; no drive is read)."""

    def read() -> dict[str, Any]:
        return {**dlna.status(), "suggested": dlna.suggested()}

    return await asyncio.to_thread(read)


@router.put("/dlna", dependencies=[ADMIN])
async def put_dlna(
    body: DlnaSettings, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the server on or off and sets the folders it shows. Turning it on, and adding a folder,
    are confirmed first (428 until then): every device on the home network sees and plays those
    folders without signing in."""
    if body.enabled and not dlna.settings()["enabled"]:
        confirm_or_raise(request, principal, "network.dlna", "")
    if body.folders is not None:
        try:
            new = await asyncio.to_thread(dlna.added, await asyncio.to_thread(dlna.checked_folders, body.folders))
        except ValueError as e:
            raise ApiError(400, str(e), "dlna_folder") from e
        if new:
            confirm_or_raise(request, principal, "network.dlna_folders", ", ".join(sorted(new))[:400])
    try:
        return await asyncio.to_thread(dlna.save, body.enabled, body.folders)
    except ValueError as e:
        raise ApiError(400, str(e), "dlna_folder") from e
