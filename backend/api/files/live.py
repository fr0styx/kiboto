"""Live folders (ADR 0019): a window follows the folder it shows, and gives it back.

The window asks after it listed the folder; Kiboto watches it only on an awake disk. Changes
arrive as `dir_changed` on /api/fs/transfers/stream."""

import asyncio
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.fsutil import resolve_within
from backend.services import live_folders
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access
from backend.services.remote_guard import under_remotes

router = APIRouter()
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
WINDOW = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")


class LiveWatchRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    window: str = WINDOW


class LiveUnwatchRequest(BaseModel):
    window: str = WINDOW


def _who(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower() or "-"


def _follow(path: str, window: str, principal: AuthenticatedPrincipal) -> dict:
    if not os.path.isabs(path) or live_folders.disk_asleep(os.path.normpath(path)):
        # asked from the path's words first: a sleeping disk is never looked at for this
        return {"live": False, "reason": "asleep" if os.path.isabs(path) else "failed", "note": None}
    check_user_path_access(path, principal, allow_list=True)
    if under_remotes(path):  # a cloud or server: never resolved or watched here (ADR 0021)
        return {"live": False, "reason": "remote", "note": None}
    folder = resolve_within(path, ALLOWED_BROWSE_ROOTS)
    if folder is None:
        raise HTTPException(status_code=400, detail="Invalid folder")
    if folder != os.path.normpath(path) and live_folders.disk_asleep(folder):
        return {"live": False, "reason": "asleep", "note": None}
    if not os.path.isdir(folder):
        raise HTTPException(status_code=404, detail="Folder not found")
    return live_folders.LIVE.watch(_who(principal), window, folder)


@router.post("/fs/live/watch", dependencies=[READ])
async def fs_live_watch(req: LiveWatchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Follows a folder for one window, in place of the one it followed; ask again within `lease`
    seconds to keep it. `live` false says why: `asleep` (its disk sleeps), `remote` (a cloud folder
    or another server, never followed), `person_cap`, `machine_cap`, `unsupported` (no inotify
    here) or `failed`. `note` `unraid_mover`: on Unraid's
    shared folders, what the mover moves is not seen."""
    return await asyncio.to_thread(_follow, req.path, req.window, principal)


@router.post("/fs/live/unwatch", dependencies=[READ])
def fs_live_unwatch(req: LiveUnwatchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The window closed, or the person turned live folders off."""
    return {"status": "ok", "stopped": live_folders.LIVE.unwatch(_who(principal), req.window)}


@router.get("/fs/live", dependencies=[READ])
def fs_live_status(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether this machine can follow folders, how many it follows and the caps."""
    return live_folders.LIVE.status(_who(principal))
