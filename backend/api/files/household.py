"""Files' own Settings, the household part (filesui-c): the one Recycle Bin rule and what new links
start with. Everyone who opens Files reads them (the share sheet offers only what the server
accepts); only those who may empty the bins change them."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import files_settings, public_links, upload_sessions
from backend.services.path_access import files_admin

router = APIRouter()

_READ = ("shares:read", "storage:read", "system:view")  # whoever opens Files (browse.py fs_roots)
_CHANGE = ("shares:manage", "storage:admin")  # who may empty the bins (trash.py)


class BinRule(BaseModel):
    keep_days: int | None = None
    max_percent: int | None = None


class LinkRules(BaseModel):
    default_days: int | None = None
    allow_no_end: bool | None = None
    always_password: bool | None = None
    upload_mb: int | None = None


class FilesSettingsChange(BaseModel):
    bin: BinRule | None = None
    links: LinkRules | None = None


def _answer(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    return {
        **files_settings.load(),
        "choices": {
            "keep_days": list(files_settings.KEEP_DAYS),
            "max_percent": list(files_settings.MAX_PERCENT),
            "link_days": list(files_settings.LINK_DAYS),
            "upload_mb": list(files_settings.UPLOAD_MB),
        },
        "can_change": files_admin(principal),
        # what the uploads page says before a file is sent (read only here: set in the server's settings)
        "uploads": {
            "max_file_gb": int(getattr(config, "MAX_UPLOAD_BYTES", 0) // 1024**3),
            "unfinished_days": round(upload_sessions.TTL_S / 86400),
        },
        "links_away": bool(public_links.base_url()),  # links work from away from home (Settings › Away from home)
    }


@router.get("/fs/settings", dependencies=[Depends(require_scope(*_READ))])
async def fs_settings(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Files' household settings: the bin rule, new links' rules, the upload limits."""
    return await asyncio.to_thread(_answer, principal)


@router.put("/fs/settings", dependencies=[Depends(require_scope(*_CHANGE))])
async def fs_settings_change(
    req: FilesSettingsChange, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Changes the values named; the others stay. Only the values the page offers are taken."""
    changes = {k: {kk: vv for kk, vv in v.items() if vv is not None} for k, v in req.model_dump().items() if v}
    try:
        await asyncio.to_thread(files_settings.save, changes)
    except files_settings.Refused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return await asyncio.to_thread(_answer, principal)
