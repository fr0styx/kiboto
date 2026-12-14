"""Which folders the File Explorer's text search covers (ADR 0020).

The text inside files comes from Kib's index of the folders it reads. Anyone may ask whether a
folder is covered; an administrator who manages Kib adds a folder from File Explorer, and turns
on "index everyone's home folder" (off until then). Both change the same list as Kib's settings,
with the same rules (content_search.change_folder), so the two never disagree."""

import asyncio
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import KIB_MANAGE, AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import content_search
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access
from backend.services.remote_guard import under_remotes

router = APIRouter()


class ContentIndexAdd(BaseModel):
    path: str = Field(min_length=1, max_length=512)


class ContentIndexSettings(BaseModel):
    index_all_homes: bool


def _may_manage(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope(KIB_MANAGE))


def _state(path: str | None, principal: AuthenticatedPrincipal) -> dict:
    from backend import places
    from backend.services.rag_engine_indexing import in_encrypted

    watched, excluded = content_search.watched_folders()
    norm = os.path.normpath(path) if path else None
    return {
        "allowed": content_search.allowed(principal),
        "covered": content_search.covered(norm, watched, excluded),
        "encrypted": bool(norm and in_encrypted(norm + os.sep)),
        "remote": bool(norm and under_remotes(norm)),  # a cloud folder or server: never indexed
        "can_add": _may_manage(principal),
        "index_all_homes": content_search.homes_in_index(watched),
        "homes": places.homes_root(),
        # Files' Settings › Search inside files › Choose folders (filescv-c): the shared folders and
        # whether each is read, for those who may change it
        "folders": _shared_folders(watched, excluded) if _may_manage(principal) else [],
    }


def _shared_folders(watched: list[str], excluded: list[str]) -> list[dict]:
    """The household's shared folders by name, each with whether the text index reads it. From the
    settings and the known shares only: no disk is looked at (on Unraid resolving a share wakes it)."""
    from backend import places
    from backend.services import share_access

    try:
        shares = share_access.known_shares()
    except (OSError, ValueError):
        return []
    homes = os.path.normpath(places.homes_root())
    out = []
    for sh in shares:
        path = os.path.normpath(str(sh.get("path") or ""))
        if not sh.get("name") or path == homes or not _in_storage(path) or under_remotes(path):
            continue
        out.append({"name": sh["name"], "path": path, "reads": content_search.covered(path, watched, excluded)})
    return sorted(out, key=lambda x: x["name"].lower())


@router.get(
    "/fs/content-index",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
def fs_content_index(path: str | None = None, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether text search covers `path` (no path: whether it covers any folder), whether this person
    may add folders, and the "index everyone's home folder" option."""
    if path:
        check_user_path_access(path, principal, allow_list=True)
    return _state(path, principal)


def _in_storage(path: str) -> bool:
    """Inside a storage folder, told from the path's words (the disk may be asleep)."""
    if not os.path.isabs(path) or ".." in path.split(os.sep):
        return False
    for root in ALLOWED_BROWSE_ROOTS:
        r = os.path.normpath(str(root or ""))
        if r and r != "." and (path == r or path.startswith(r.rstrip(os.sep) + os.sep)):
            return True
    return False


def _change(action: str, path: str, principal: AuthenticatedPrincipal) -> dict:
    if action == "add":
        check_user_path_access(path, principal, allow_list=True)
    try:
        queued = content_search.change_folder(action, path)
    except content_search.FolderRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"status": "ok", "queued": queued, **_state(path, principal)}


@router.post("/fs/content-index", dependencies=[Depends(require_scope(KIB_MANAGE))])
async def fs_content_index_add(
    req: ContentIndexAdd, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Adds a folder to the text index (Kib's folders). Encrypted folders, cloud folders and other
    servers stay out. A folder on a
    sleeping disk waits until the disk is awake anyway (`queued`)."""
    from backend.services.rag_engine_indexing import in_encrypted

    path = os.path.normpath(req.path.strip())
    if not _in_storage(path):
        raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
    if in_encrypted(path + os.sep):
        raise HTTPException(status_code=400, detail="Encrypted folders stay out of the text index.")
    if under_remotes(path):  # Kib would download the whole cloud or server to read it (ADR 0021)
        raise HTTPException(status_code=400, detail="Cloud folders and other servers stay out of the text index.")
    return await asyncio.to_thread(_change, "add", path, principal)


@router.delete("/fs/content-index", dependencies=[Depends(require_scope(KIB_MANAGE))])
async def fs_content_index_remove(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Takes a folder off the folders the text index reads (Files' Settings › Choose folders,
    filescv-c); Kib's own folder settings change the same list. Its words leave the index with it."""
    norm = os.path.normpath(path.strip())
    if not _in_storage(norm):
        raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
    return await asyncio.to_thread(_change, "remove", norm, principal)


@router.put("/fs/content-index/settings", dependencies=[Depends(require_scope(KIB_MANAGE))])
async def fs_content_index_settings(
    req: ContentIndexSettings, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The option "index everyone's home folder": adds the folder that holds every person's home to
    the text index, or takes it off. Each person still finds only their own home's files (an administrator,
    who may open every home, finds them all)."""
    from backend import places

    homes = os.path.normpath(places.homes_root())
    return await asyncio.to_thread(_change, "add" if req.index_all_homes else "remove", homes, principal)
