"""Earlier versions of a file or folder in File Explorer (missing feature 7; folders since D6).

Who may do what is decided here, never by the page: anyone who may write where the copy lands
restores a copy of it; "Replace current" is for administrators, and in a person's own private folder
for that person. The listing says which of the two this person may do (`can_copy`, `can_replace`)."""

import contextlib
import mimetypes
import os
import secrets
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.api.files.common import record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.fsutil import child_path, resolve_within
from backend.services import file_versions
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access, files_admin

router = APIRouter(tags=["Files"])
READ = Depends(require_scope("shares:read", "shares:user_write", "storage:read", "storage:write", "storage:admin"))
WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
WRITE = Depends(require_scope(*WRITE_SCOPES))
# "Replace current" in a shared folder: the administrators who restore whole shares (snapshots.py)
REPLACE_SCOPES = ("storage:admin", "backup:manage")


class RestoreVersionIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    version: str = Field(min_length=1, max_length=512)
    overwrite: bool = False


def _inside(path: str) -> str:
    """The path within the folders File Explorer may show (the file itself may be gone)."""
    raw = str(path or "").strip()
    if not raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="Invalid path")
    norm = os.path.normpath(raw)
    parent = resolve_within(os.path.dirname(norm), ALLOWED_BROWSE_ROOTS)
    if parent is None:
        raise HTTPException(status_code=403, detail="Path is outside allowed folders.")
    try:
        return child_path(parent, os.path.basename(norm))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid path") from None


def _own_folder(target: str, principal: AuthenticatedPrincipal) -> bool:
    """Whether the item is in the person's own private folder (the folder itself is never restored
    here: _lands_well)."""
    from backend import places

    owner = places.home_owner(os.path.realpath(target))
    me = str(principal.username or "").lower()
    return bool(owner and me and owner == me)


def _lands_well(target: str) -> bool:
    """A folder comes back only inside a shared folder or inside a private folder: never a whole
    shared folder, a private folder itself or the homes folder, whose copy would land beside them,
    where no one keeps files (or among everyone's private folders)."""
    from backend import places
    from backend.services.private_pass import holds_homes
    from backend.services.shared_folders import in_a_shared_folder

    real = os.path.realpath(target)
    parent = os.path.dirname(real)
    if holds_homes(real) or holds_homes(parent):
        return False
    return in_a_shared_folder(parent) or bool(places.home_owner(parent))


def restore_refusal(
    target: str, folder: bool, principal: AuthenticatedPrincipal, overwrite: bool
) -> HTTPException | None:
    """Why this person may not restore this version here (copy, or replace with `overwrite`), or None."""
    if not principal.has_any_scope(*WRITE_SCOPES):
        return HTTPException(status_code=403, detail="Your account can't restore files.")
    if folder and not _lands_well(target):
        return HTTPException(status_code=403, detail="A whole shared or private folder is restored from Backup.")
    try:
        check_user_path_access(target, principal, write=True)
        if not overwrite:
            check_user_path_access(os.path.dirname(target), principal, write=True)  # where the copy lands
    except HTTPException as e:
        return e
    if overwrite and not (principal.has_any_scope(*REPLACE_SCOPES) or _own_folder(target, principal)):
        return HTTPException(
            status_code=403,
            detail="Only an administrator can replace what is in a shared folder. Restore a copy instead.",
        )
    return None


@router.get("/fs/versions", dependencies=[READ])
def get_versions(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The item's earlier versions, and what this person may do with them. Someone who is not an
    administrator of files gets each version's time, never the snapshot's name."""
    target = _inside(path)
    check_user_path_access(target, principal)
    folder = file_versions.is_folder(target)
    versions = file_versions.list_versions(target)
    if not files_admin(principal):
        versions = [{**v, "id": file_versions.public_id(v["id"]), "label": ""} for v in versions]
    return {
        "path": target,
        "folder": folder,
        "versions": versions,
        "can_copy": restore_refusal(target, folder, principal, overwrite=False) is None,
        "can_replace": restore_refusal(target, folder, principal, overwrite=True) is None,
    }


@router.get("/fs/versions/available", dependencies=[READ])
def versions_available(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether the file or folder has earlier versions, and how many (FM-1), for "Earlier versions" in
    the menu; a folder's only for someone who may restore it there. Never wakes a disk: an item on a
    sleeping one answers available false, state "asleep"."""
    from backend.api.files.browse import folder_asleep

    target = _inside(path)
    check_user_path_access(target, principal)
    if folder_asleep(os.path.dirname(target)):
        return {"available": False, "count": 0, "state": "asleep"}
    count = file_versions.count_versions(target)
    if (
        count
        and file_versions.is_folder(target)
        and restore_refusal(target, True, principal, overwrite=False) is not None
    ):
        return {"available": False, "count": 0, "state": "ok"}  # a folder's versions are only restored
    return {"available": count > 0, "count": count, "state": "ok"}


@router.get("/fs/versions/download", dependencies=[READ])
def download_version(path: str, version: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    target = _inside(path)
    check_user_path_access(target, principal)
    if file_versions.is_folder(target):
        raise HTTPException(status_code=400, detail="A folder's earlier version is restored, not downloaded.")
    try:
        src = file_versions.version_path(target, version)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    return FileResponse(
        src,
        filename=os.path.basename(target),
        media_type=mimetypes.guess_type(target)[0] or "application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


@router.post("/fs/versions/restore", dependencies=[WRITE])
def restore_version(req: RestoreVersionIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Restores a copy beside the item (anyone who may write there), or replaces it (administrators,
    and each person in their own private folder: 403 otherwise). What it writes counts against the
    person's space and the pool's last free gigabyte, as an upload does."""
    target = _inside(req.path)
    check_user_path_access(target, principal, write=True)
    folder = file_versions.is_folder(target)
    refused = restore_refusal(target, folder, principal, overwrite=req.overwrite)
    if refused is not None:
        raise refused
    binned: list[str] = []
    try:
        src = file_versions.version_path(target, req.version, folder=folder)
        with restore_room(principal, os.path.dirname(target), file_versions.version_size(src)):
            dest = file_versions.restore_version(target, req.version, overwrite=req.overwrite, binned=binned)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    detail = "an earlier version" + ("; as it was is in the Recycle Bin" if binned else "")
    record_activity("restore", target, principal, detail=detail)
    return {"status": "ok", "path": dest, "overwrote": req.overwrite, "old_in_bin": bool(binned)}


@contextlib.contextmanager
def restore_room(principal: AuthenticatedPrincipal, folder: str, need: int) -> Iterator[None]:
    """Holds `need` bytes against the person's space while the restore writes (507 when it would go
    over it), and refuses one that would leave less than the pool's last free gigabyte."""
    from backend.api.files.uploads import room_for
    from backend.services.user_spaces import QuotaExceeded, check_upload, release_upload

    room_for(folder, need)
    who, hold = str(principal.username or ""), f"restore-{secrets.token_hex(6)}"
    try:
        check_upload(who, os.path.join(folder, ".kb-restore"), need, key=hold)
    except QuotaExceeded as e:
        raise ApiError(507, str(e), error="over_quota") from None
    try:
        yield
    finally:
        release_upload(who, hold)
