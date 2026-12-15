"""Files' own Settings, the household part (filesui-c): the one Recycle Bin rule and what new links
start with; since filescv-c also who may make links, whether search reads inside files and the upload
limits. Everyone who opens Files reads them (the share sheet offers only what the server accepts);
only those who may empty the bins change them."""

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import content_search, files_settings, public_links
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
    who: Literal["admins", "adults", "everyone"] | None = None


class UploadRules(BaseModel):
    max_file_gb: int | None = None  # 0: no limit of its own
    unfinished_days: int | None = None


class SearchRules(BaseModel):
    inside: bool | None = None


class FilesSettingsChange(BaseModel):
    bin: BinRule | None = None
    links: LinkRules | None = None
    uploads: UploadRules | None = None
    search: SearchRules | None = None


def _answer(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    now = files_settings.load()
    watched, _excluded = content_search.watched_folders()
    return {
        **now,
        "choices": {
            "keep_days": list(files_settings.KEEP_DAYS),
            "max_percent": list(files_settings.MAX_PERCENT),
            "link_days": list(files_settings.LINK_DAYS),
            "upload_mb": list(files_settings.UPLOAD_MB),
            "link_who": list(files_settings.LINK_WHO),
            "max_file_gb": list(files_settings.MAX_FILE_GB),
            "unfinished_days": list(files_settings.UNFINISHED_DAYS),
        },
        "can_change": files_admin(principal),
        # the largest single request the server takes at all (an upload in one piece), from its settings
        "uploads": {**now["uploads"], "server_gb": int(getattr(config, "MAX_UPLOAD_BYTES", 0) // 1024**3)},
        # whether Files' search reads inside files now: the household's choice, else whether Kib reads a folder
        "search": {**now["search"], "on": files_settings.search_inside(bool(watched))},
        "links_away": bool(public_links.base_url()),  # links work from away from home (Settings › Away from home)
    }


@router.get("/fs/settings", dependencies=[Depends(require_scope(*_READ))])
async def fs_settings(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Files' household settings: the bin rule, new links' rules, the upload limits."""
    return await asyncio.to_thread(_answer, principal)


@router.get("/fs/settings/bin-leaving", dependencies=[Depends(require_scope(*_CHANGE))])
async def fs_bin_leaving(keep_days: int, max_percent: int):
    """What leaves the bins for good at their next look if the bin rule were these values: Files'
    Settings asks first before a lower one is saved (A11-REL-20). Drives that sleep are not read."""
    if keep_days not in files_settings.KEEP_DAYS or max_percent not in files_settings.MAX_PERCENT:
        raise HTTPException(status_code=400, detail="That is not a choice Files' Settings offers.")
    from backend.services import recycle_bin

    return await asyncio.to_thread(recycle_bin.leaving_under, keep_days, max_percent)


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
