"""Recording a shared folder's changes made over SMB and WebDAV (Activity, part B).

Off for every shared folder until an administrator turns it on here. Turning it on or off, the
reads tick and the people left out are written to the security log. Where Kiboto's own Samba
serves the folder its settings are reloaded (smbcontrol reload-config): nobody is disconnected,
and computers already connected are recorded from their next connection.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, require_scope
from backend.services import file_activity, share_activity

router = APIRouter(prefix="/storage", tags=["Storage"])
MANAGE = Depends(require_scope("shares:manage"))
_NAME = r"^[A-Za-z0-9_][A-Za-z0-9._@-]{0,63}$"


class ShareActivityRequest(BaseModel):
    on: bool = Field(description="Record changes made to this shared folder over SMB and WebDAV")
    reads: bool = Field(False, description="Also record opened files, at most one entry per file, person and minute")
    ignore: list[str] = Field(
        default_factory=list,
        max_length=share_activity.MAX_IGNORED,
        description="Account names whose changes are left out",
    )


def _share_path(name: str) -> str:
    """The folder of a shared folder, by its name, from the storage's own list or Kiboto's Samba."""
    from backend.hardware.pal_storage import get_storage_platform

    for share in get_storage_platform().list_shares():
        if share.name == name and share.mountpoint:
            return str(share.mountpoint)
    from backend.services.samba_engine import get_samba_engine

    found = get_samba_engine().get_share(name)
    if found is None:
        raise HTTPException(status_code=404, detail=f"There is no shared folder {name}.")
    return found.path


def _people() -> list[str]:
    from backend.users_db import list_users

    return sorted({str(u.get("username") or "").lower() for u in list_users() if u.get("username")})


def _state(name: str, path: str) -> dict[str, Any]:
    from backend.services import share_activity_loop

    saved = share_activity.get(name)
    return {
        "name": name,
        "private": share_activity.private(path),
        "on": saved["on"],
        "reads": saved["reads"],
        "ignore": saved["ignore"],
        "people": _people(),
        "coverage": share_activity_loop.coverage(),
        "retention_days": file_activity.RETENTION_DAYS,
    }


@router.get("/shares/{name}/activity", dependencies=[MANAGE])
def get_share_activity(name: str) -> dict[str, Any]:
    """Whether this shared folder's changes are recorded, and over which protocols they can be here."""
    return _state(name, _share_path(name))


def _reload_samba(name: str) -> bool:
    """Kiboto's own Samba reads the share's new settings; False where it does not serve it."""
    from backend.services import smb_audit
    from backend.services.samba_engine import get_samba_engine

    engine = get_samba_engine()
    if not smb_audit.support()[0] or engine.get_share(name) is None:
        return False
    engine.generate_and_save_conf()
    return bool(engine.reload_service())


@router.put("/shares/{name}/activity")
def put_share_activity(
    name: str, req: ShareActivityRequest, request: Request, principal: AuthenticatedPrincipal = MANAGE
) -> dict[str, Any]:
    """Turns recording on or off for this shared folder, with the reads tick and the people left out."""
    import re

    path = _share_path(name)
    if share_activity.private(path):
        raise HTTPException(status_code=409, detail="Private folders are never recorded.")
    bad = [n for n in req.ignore if not re.fullmatch(_NAME, n.strip())]
    if bad:
        raise HTTPException(status_code=400, detail=f"Not an account name: {bad[0][:64]}")
    before = share_activity.get(name)
    saved = share_activity.put(name, os.path.normpath(path), req.on, req.reads, req.ignore)
    from backend.users_db import log_security_event

    log_security_event(
        "share.activity_recording",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=request.client.host if request.client else "",
        details={"share": name, "on": saved["on"], "reads": saved["reads"], "left_out": saved["ignore"]},
    )
    reloaded = _reload_samba(name) if before["on"] != saved["on"] else False
    return {**_state(name, path), "samba_reloaded": reloaded}
