"""Rename, delete, conflict checks, copy and move (now or as a task) and archives.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import os
import shutil
import sqlite3
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.api.files.common import _observe, _safe_fs_target, changed, parent_of, record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import resolve_within, root_for
from backend.rate_limit import rate_limit
from backend.services import photo_sidecars, recycle_bin, remote_guard
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    files_admin,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)
from backend.state import add_event, event_text

router = APIRouter()
MAX_BATCH = 1000  # items in one delete request (FM-1)
# a policy for one item, by its name in the destination folder (FM-1); "replace" is "overwrite"
ItemPolicies = dict[str, Literal["skip", "replace", "overwrite", "keep_both", "merge"]]


class RenameRequest(BaseModel):
    path: str
    new_name: str


class DeleteRequest(BaseModel):
    path: str = ""
    # the person was told the item is larger than the Recycle Bin keeps, and said yes (SET-05)
    large_ok: bool = False
    # several items in one request, one answer per item and one refresh (FM-1); `path` stays for one
    paths: list[str] | None = Field(default=None, max_length=MAX_BATCH)


class FsConflictCheckRequest(BaseModel):
    sources: list[str]
    destination_dir: str


class FsTransferRequest(BaseModel):
    sources: list[str]
    destination_dir: str
    action: str = Field("copy", pattern="^(copy|move)$")
    collision_policy: str = Field("merge", pattern="^(merge|overwrite|skip|keep_both)$")
    policies: ItemPolicies | None = None
    # the person was told the files leave an encrypted folder for a cloud that doesn't encrypt them
    leave_encryption_ok: bool = False


@router.post(
    "/fs/rename",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_rename(req: RenameRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    res = await rename_item(req, principal)
    folder = parent_of(req.path)
    dirs = await asyncio.to_thread(changed, [folder], principal)
    return {**res, "path": os.path.join(folder, str(req.new_name or "").strip()), "dirs": dirs}


async def rename_item(req: RenameRequest, principal: AuthenticatedPrincipal, listed: Sequence[str] = ()):
    """Renames one item with every check, its photo sidecars and labels following; the batch
    rename and its undo use it too (FM-1). A sidecar that is one of the batch's `listed` items
    is renamed on its own turn."""
    await asyncio.to_thread(check_user_path_access, req.path, principal, write=True)
    refuse_encrypted_mount(req.path)
    await asyncio.to_thread(refuse_system_folder, req.path)
    target_unresolved, parent_canonical, _ = _safe_fs_target(req.path)
    new_name = str(req.new_name or "").strip()
    if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
        raise ApiError(400, "Invalid new name", "bad_name", text=said("fm_bad_name"))

    is_admin = (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )
    if not is_admin and os.path.basename(parent_canonical.rstrip("/")) == "homes":
        raise HTTPException(status_code=403, detail="Cannot rename user home directory root.")

    dst = os.path.normpath(os.path.join(parent_canonical, new_name))
    if not dst.startswith(os.path.normpath(parent_canonical).rstrip(os.sep) + os.sep):
        raise ApiError(400, "Invalid new name", "bad_name", text=said("fm_bad_name"))  # never out of its folder
    await asyncio.to_thread(check_user_path_access, dst, principal, write=True)
    await asyncio.to_thread(_refuse_rated, [target_unresolved], principal)
    if os.path.lexists(dst):
        raise ApiError(400, "Destination already exists", "name_taken", text=said("fm_name_taken", name=new_name))
    await asyncio.to_thread(_observe, "rename", target_unresolved, principal, new_path=dst)
    try:
        sidecars = await asyncio.to_thread(photo_sidecars.sidecars_of, target_unresolved, listed)
        deleter = principal.username or ""  # the bin says who deleted it (bincv-a)
        await asyncio.to_thread(os.rename, target_unresolved, dst)
        await asyncio.to_thread(photo_sidecars.carry, sidecars, dst)  # a photo's .xmp takes the new name too
        await asyncio.to_thread(record_activity, "rename", target_unresolved, principal, target=dst)
        from backend.api.files import labels

        # the person's coloured label follows the new name (and those of what is inside a folder)
        await asyncio.to_thread(
            labels.moved, req.path, os.path.join(os.path.dirname(req.path.rstrip("/")), new_name), principal.username
        )
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"[FS] Rename failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to rename item") from e


@router.post(
    "/fs/delete",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_delete(req: DeleteRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    if req.paths:
        return await _delete_many(req, principal)
    res = await delete_item(req, principal)
    return {**res, "dirs": await asyncio.to_thread(changed, [parent_of(req.path)], principal)}


async def _delete_many(req: DeleteRequest, principal: AuthenticatedPrincipal) -> dict:
    """Each item on its own (one refusal stops none of the others), then one refresh."""
    results = []
    for path in dict.fromkeys(req.paths or []):
        try:
            res = await delete_item(DeleteRequest(path=path, large_ok=req.large_ok), principal, req.paths or ())
            results.append({"path": path, "ok": True, **res})
        except StarletteHTTPException as e:  # HTTPException and ApiError alike
            error = getattr(e, "error", None) or ("not_found" if e.status_code == 404 else "refused")
            item = {"path": path, "ok": False, "code": e.status_code, "error": error, "detail": e.detail}
            said = getattr(e, "text", None)
            if said:  # how the refusal was said, for the reader's language (OS9-UI-18)
                item["text"] = said
            results.append(item)
    done = [r for r in results if r["ok"]]
    dirs = await asyncio.to_thread(changed, [parent_of(r["path"]) for r in done], principal) if done else []
    status = "ok" if len(done) == len(results) else "partial" if done else "failed"
    return {"status": status, "deleted": len(done), "results": results, "dirs": dirs}


async def delete_item(req: DeleteRequest, principal: AuthenticatedPrincipal, listed: Sequence[str] = ()):
    """Deletes one item (a photo's sidecars with it): to its Recycle Bin, or for good when it is
    in one already. A sidecar that is one of the batch's `listed` items goes on its own turn."""
    await asyncio.to_thread(check_user_path_access, req.path, principal, write=True)
    refuse_encrypted_mount(req.path)
    await asyncio.to_thread(refuse_system_folder, req.path)
    target_unresolved, parent_canonical, _ = _safe_fs_target(req.path)
    is_admin = (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )
    if not is_admin and os.path.basename(parent_canonical.rstrip("/")) == "homes":
        raise HTTPException(status_code=403, detail="Cannot delete user home directory root.")
    if remote_guard.is_remote(target_unresolved):  # the provider's own bin, or for good (F14)
        return await _delete_in_remote(target_unresolved, principal)

    in_bin = "/.RecycleBin/" in target_unresolved.replace("\\", "/") or target_unresolved.endswith(".RecycleBin")
    if in_bin:
        await asyncio.to_thread(_refuse_bin_delete, target_unresolved, principal)
    try:
        if in_bin:
            # Hard delete if already in recycle bin
            await asyncio.to_thread(
                _observe, "delete", target_unresolved, principal
            )  # only permanent deletes count (M4)
            if os.path.islink(target_unresolved):
                await asyncio.to_thread(os.unlink, target_unresolved)
            elif os.path.isdir(target_unresolved):
                await asyncio.to_thread(shutil.rmtree, target_unresolved)
            else:
                await asyncio.to_thread(os.remove, target_unresolved)
            await asyncio.to_thread(record_activity, "delete_permanent", target_unresolved, principal)
            await asyncio.to_thread(forget_in_index, [target_unresolved])
            return {"status": "ok", "message": "Item permanently deleted"}

        # Recycle Bin logic instead of hard delete
        real_root = root_for(target_unresolved, ALLOWED_BROWSE_ROOTS)
        if not real_root:
            real_root = ALLOWED_BROWSE_ROOTS[0]  # Fallback

        # its share's bin, or the root's for an item at the top (REL-15)
        recycle_dir = recycle_bin.bin_for(target_unresolved) or os.path.join(real_root, recycle_bin.BIN)
        if not req.large_ok and await asyncio.to_thread(recycle_bin.too_large_for_bin, target_unresolved, recycle_dir):
            exc = HTTPException(
                status_code=409,
                detail="This is larger than the Recycle Bin keeps. It would stay there for a day and then go for good.",
            )
            exc.error = "too_large_for_bin"  # type: ignore[attr-defined]  # read by the error handler
            raise exc
        sidecars = await asyncio.to_thread(photo_sidecars.sidecars_of, target_unresolved, listed)
        deleter = principal.username or ""  # the bin says who deleted it (bincv-a)
        # a rename, never a copy: deleting a big folder must not first copy it to another disk (NREL-13)
        dest_name = await asyncio.to_thread(
            recycle_bin.move_to_bin, target_unresolved, recycle_dir, target_unresolved, True, None, deleter
        )
        if dest_name is None:
            recycle_dir = recycle_bin.same_disk_bin(target_unresolved) or ""
            dest_name = (
                await asyncio.to_thread(
                    recycle_bin.move_to_bin, target_unresolved, recycle_dir, target_unresolved, True, None, deleter
                )
                if recycle_dir
                else None
            )
        if dest_name is None:
            raise HTTPException(
                status_code=409,
                detail="This disk has no Recycle Bin of its own, so this can only be deleted permanently.",
            )
        await asyncio.to_thread(photo_sidecars.to_bin, sidecars, recycle_dir, dest_name)  # a photo's .xmp goes too
        await asyncio.to_thread(record_activity, "delete", target_unresolved, principal, detail="to the Recycle Bin")
        await asyncio.to_thread(forget_in_index, [target_unresolved])
        from backend.api.files import labels

        await asyncio.to_thread(labels.deleted, req.path, target_unresolved)  # the labels wait in the bin too

        return {
            "status": "ok",
            "message": "Item moved to Recycle Bin",
            "trash_id": recycle_bin.item_id(recycle_dir, dest_name or ""),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[FS] Delete/Recycle failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to process delete request") from e


def _refuse_bin_delete(target: str, principal: AuthenticatedPrincipal) -> None:
    """Deleting an item for good from a Recycle Bin takes the right that empties the bin: an
    administrator's (the owner's decision, bincv-a: everyone else puts items back, and the bin lets
    them go after its days)."""
    if not files_admin(principal):  # the scopes that may empty the bins (DELETE /fs/trash/empty)
        raise ApiError(
            403,
            "Only an administrator can delete items in the Recycle Bin for good. You can still restore them.",
            "bin_admin_only",
        )


def forget_in_index(paths: list[str]) -> None:
    """What Kib's index knows of deleted items goes now (Photos, look-alikes, search), not at the
    folder's next reading. Only an index that is open or on disk: none is made for it. A failure
    leaves them to that next reading."""
    from backend.services import rag_engine

    try:
        if rag_engine._RAG_ENGINE is None and not os.path.exists(rag_engine.RAG_DB_PATH):
            return
        rag_engine.get_rag_engine().forget_paths(paths)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        logger.warning("[FS] Kib's index still lists %d deleted item(s) until it reads the folder: %s", len(paths), e)


def follow_moves_in_index(sources: list[str], carried: list[tuple[str, str]]) -> None:
    """What Kib's index knows of moved items follows them now (Paperwork, Photos, search), not at the
    folders' next reading: an item carried whole to a free name keeps its entries at the new place
    when Kib reads it there; one merged or kept under another name lets them go. Only an index that
    is open or on disk; a failure leaves them to that next reading."""
    from backend.services import rag_engine

    pairs = [(old, new) for old, new in carried if old and new]
    gone = [s for s in sources if s not in {old for old, _ in pairs} and not os.path.lexists(s)]
    if not pairs and not gone:
        return
    try:
        if rag_engine._RAG_ENGINE is None and not os.path.exists(rag_engine.RAG_DB_PATH):
            return
        engine = rag_engine.get_rag_engine()
        if pairs:
            engine.follow_moves(pairs)
        if gone:
            engine.forget_paths(gone)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        logger.warning("[FS] Kib's index still lists %d moved item(s) until it reads the folder: %s", len(sources), e)


def _index_follows_move(old: str, new: str, _owner: str) -> None:
    """A background move (fs_transfer.MOVED_HOOKS): one item carried whole to a free name."""
    follow_moves_in_index([old], [(old, new)])


async def _delete_in_remote(target: str, principal: AuthenticatedPrincipal) -> dict:
    """An item in a cloud folder or server: never copied down to Kiboto's Recycle Bin. Deleted
    there, where Google Drive, OneDrive, Dropbox and Box keep it in their own bin (ADR 0021)."""
    info = remote_guard.describe(target) or {}
    if os.path.normpath(target) == os.path.normpath(info.get("path") or ""):
        raise HTTPException(status_code=400, detail="Disconnect a cloud folder in Storage, not by deleting it.")
    try:
        await asyncio.to_thread(remote_guard.delete, target)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    in_bin = info.get("bin") == "provider"
    detail = f"to {info.get('provider')}'s bin" if in_bin else "for good (no bin there)"
    await asyncio.to_thread(record_activity, "delete_permanent", target, principal, detail=detail)
    return {
        "status": "ok",
        "message": f"Moved to {info.get('provider')}'s bin" if in_bin else "Deleted for good",
        "bin": "provider" if in_bin else "none",
        "provider": info.get("provider") or "",
    }


def _refuse_rated(paths: list[str], principal: AuthenticatedPrincipal) -> None:
    """A video over the person's age limit is not copied, moved or renamed (FM-9)."""
    from backend.api.files.media_player import refuse_rated_copies

    refuse_rated_copies(paths, principal)


def _refuse_rated_archive(path: str, principal: AuthenticatedPrincipal) -> None:
    """An archive named like a film the person's age limit hides is not extracted (FM-8)."""
    from backend.api.files.media_player import check_rating

    check_rating(path, principal)


def ask_before_leaving_encryption(sources: list[str], destination_dir: str, confirmed: bool) -> None:
    """Files from an open encrypted folder into a cloud folder that doesn't encrypt them: the page
    asks first (409 leaves_encryption), then sends the request again with leave_encryption_ok."""
    if confirmed or not remote_guard.leaves_encryption(sources, destination_dir):
        return
    info = remote_guard.describe(destination_dir) or {}
    name = info.get("provider") or info.get("name") or "the cloud"
    raise ApiError(
        409,
        f"These files will be stored in {name} without Kiboto's encryption.",
        "leaves_encryption",
        said("cloudf_leaves_encryption", name=name),
    )


@router.post(
    "/fs/conflict-check",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_conflict_check(
    req: FsConflictCheckRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    from backend.services.fs_transfer import check_transfer_conflicts

    dest_canonical = resolve_within(req.destination_dir, ALLOWED_BROWSE_ROOTS)
    if dest_canonical is None:
        raise HTTPException(status_code=403, detail="Destination directory is outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.destination_dir, principal)

    for src in req.sources:
        src_canonical = resolve_within(src, ALLOWED_BROWSE_ROOTS)
        refuse_encrypted_mount(src_canonical or "")
        if src_canonical is None:
            raise HTTPException(status_code=403, detail=f"Source path {src} is outside allowed folders.")
        await asyncio.to_thread(check_user_path_access, src, principal)

    return await asyncio.to_thread(check_transfer_conflicts, req.sources, dest_canonical)


@router.post(
    "/fs/transfer",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_transfer(req: FsTransferRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.fs_transfer import execute_transfer

    dest_canonical = resolve_within(req.destination_dir, ALLOWED_BROWSE_ROOTS)
    if dest_canonical is None:
        raise HTTPException(status_code=403, detail="Destination directory is outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.destination_dir, principal, write=True)

    is_admin = (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )

    for src in req.sources:
        src_canonical = resolve_within(src, ALLOWED_BROWSE_ROOTS)
        refuse_encrypted_mount(src_canonical or "")
        if req.action == "move":
            await asyncio.to_thread(refuse_system_folder, src)
        if src_canonical is None:
            raise HTTPException(status_code=403, detail=f"Source path {src} is outside allowed folders.")
        await asyncio.to_thread(check_user_path_access, src, principal, write=req.action == "move")
        await asyncio.to_thread(refuse_private_inside, src, principal)

        if req.action == "move" and not is_admin and os.path.basename(src.rstrip("/")) == "homes":
            raise HTTPException(status_code=403, detail="Cannot move root homes directory.")
    await asyncio.to_thread(
        _refuse_rated, [resolve_within(s, ALLOWED_BROWSE_ROOTS) or s for s in req.sources], principal
    )
    ask_before_leaving_encryption(req.sources, dest_canonical, req.leave_encryption_ok)

    carried: list[tuple[str, str]] = []
    res = await asyncio.to_thread(
        execute_transfer,
        req.sources,
        dest_canonical,
        req.action,
        req.collision_policy,
        None,
        None,
        carried,
        dict(req.policies or {}),
    )
    for src in req.sources:
        await asyncio.to_thread(record_activity, req.action, src, principal, target=dest_canonical)
    from backend.api.files import labels

    for old, new in carried:  # a moved file keeps its coloured label
        await asyncio.to_thread(labels.moved, old, new, principal.username)
    if req.action == "move":  # and Kib's index shows it at its new place at once
        await asyncio.to_thread(follow_moves_in_index, list(req.sources), carried)
    moved_from = [parent_of(s) for s in req.sources] if req.action == "move" else []
    return {**res, "dirs": await asyncio.to_thread(changed, [dest_canonical, *moved_from], principal)}


class FsAsyncTransferRequest(BaseModel):
    sources: list[str]
    destination_dir: str
    action: str = Field("copy", pattern="^(copy|move)$")
    collision_policy: str = Field("merge", pattern="^(merge|overwrite|skip|keep_both)$")
    # New names for the items, one per source (e.g. "Report copy.pdf" for a duplicate)
    target_names: list[str] | None = None
    kind: str = Field("", pattern="^(|copy|move|duplicate)$")
    policies: ItemPolicies | None = None
    leave_encryption_ok: bool = False


class ArchiveCreateRequest(BaseModel):
    sources: list[str]
    destination_dir: str
    archive_name: str
    format: str = Field("zip", pattern=r"^(zip|tar\.gz|tar)$")
    # the person was told the files leave an encrypted folder for a cloud that doesn't encrypt them
    leave_encryption_ok: bool = False


class ArchiveExtractRequest(BaseModel):
    archive_path: str
    destination_dir: str
    leave_encryption_ok: bool = False  # as for an archive made


@router.post(
    "/fs/transfer/async",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_transfer_async(
    req: FsAsyncTransferRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.fs_transfer import transfer_manager

    dest_canonical = resolve_within(req.destination_dir, ALLOWED_BROWSE_ROOTS)
    if dest_canonical is None:
        raise HTTPException(status_code=403, detail="Destination directory is outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.destination_dir, principal, write=True)

    is_admin = (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )

    clean_sources = []
    for src in req.sources:
        src_canonical = resolve_within(src, ALLOWED_BROWSE_ROOTS)
        refuse_encrypted_mount(src_canonical or "")
        if req.action == "move":
            await asyncio.to_thread(refuse_system_folder, src)
        if src_canonical is None:
            raise HTTPException(status_code=403, detail=f"Source path {src} is outside allowed folders.")
        await asyncio.to_thread(check_user_path_access, src, principal, write=req.action == "move")
        await asyncio.to_thread(refuse_private_inside, src, principal)
        if req.action == "move" and not is_admin and os.path.basename(src.rstrip("/")) == "homes":
            raise HTTPException(status_code=403, detail="Cannot move root homes directory.")
        clean_sources.append(src_canonical)
    await asyncio.to_thread(_refuse_rated, clean_sources, principal)
    ask_before_leaving_encryption(clean_sources, dest_canonical, req.leave_encryption_ok)

    names = req.target_names
    if names is not None:
        if len(names) != len(req.sources):
            raise HTTPException(status_code=400, detail="target_names must give one name per source")
        for name in names:
            if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name or len(name) > 255:
                raise HTTPException(status_code=400, detail="Invalid target name")

    task = transfer_manager.submit_transfer(
        owner=principal.username or "",
        sources=clean_sources,
        destination_dir=dest_canonical,
        action=req.action,
        collision_policy=req.collision_policy,
        target_names=names,
        kind=req.kind,
        policies=dict(req.policies or {}),
    )
    for src in clean_sources:
        await asyncio.to_thread(
            record_activity, req.action, src, principal, target=dest_canonical, detail="in the background"
        )
    return {"status": "ok", "task_id": task.id, "task": task.to_dict()}


@router.post(
    "/fs/archive/create",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_archive_create(
    req: ArchiveCreateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.fs_transfer import transfer_manager

    dest_canonical = resolve_within(req.destination_dir, ALLOWED_BROWSE_ROOTS)
    if dest_canonical is None:
        raise HTTPException(status_code=403, detail="Destination directory is outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.destination_dir, principal, write=True)

    archive_name = os.path.basename(req.archive_name.strip())
    if not archive_name or "/" in archive_name or "\\" in archive_name or archive_name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid archive name")

    clean_sources = []
    for src in req.sources:
        src_canonical = resolve_within(src, ALLOWED_BROWSE_ROOTS)
        refuse_encrypted_mount(src_canonical or "")
        if src_canonical is None:
            raise HTTPException(status_code=403, detail=f"Source path {src} is outside allowed folders.")
        await asyncio.to_thread(check_user_path_access, src, principal)
        await asyncio.to_thread(refuse_private_inside, src, principal)
        clean_sources.append(src_canonical)
    await asyncio.to_thread(_refuse_rated, clean_sources, principal)  # an archive is a copy too
    ask_before_leaving_encryption(clean_sources, dest_canonical, req.leave_encryption_ok)

    task = transfer_manager.submit_archive_create(
        owner=principal.username or "",
        sources=clean_sources,
        destination_dir=dest_canonical,
        archive_name=archive_name,
        fmt=req.format,
    )
    await asyncio.to_thread(
        record_activity,
        "archive",
        os.path.join(dest_canonical, archive_name),
        principal,
        detail=f"{len(clean_sources)} items",
    )
    return {"status": "ok", "task_id": task.id, "task": task.to_dict()}


@router.post(
    "/fs/archive/extract",
    dependencies=[
        Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin")),
        Depends(rate_limit("fs.extract", 10, 60)),
    ],
)
async def fs_archive_extract(
    req: ArchiveExtractRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.fs_transfer import transfer_manager

    dest_canonical = resolve_within(req.destination_dir, ALLOWED_BROWSE_ROOTS)
    if dest_canonical is None:
        raise HTTPException(status_code=403, detail="Destination directory is outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.destination_dir, principal, write=True)

    arc_canonical = resolve_within(req.archive_path, ALLOWED_BROWSE_ROOTS)
    if arc_canonical is None or not os.path.isfile(arc_canonical):
        raise HTTPException(status_code=404, detail="Archive file not found or outside allowed folders.")
    await asyncio.to_thread(check_user_path_access, req.archive_path, principal)
    await asyncio.to_thread(_refuse_rated_archive, arc_canonical, principal)
    ask_before_leaving_encryption([arc_canonical], dest_canonical, req.leave_encryption_ok)

    task = transfer_manager.submit_archive_extract(
        owner=principal.username or "",
        archive_path=arc_canonical,
        destination_dir=dest_canonical,
    )
    await asyncio.to_thread(record_activity, "extract", arc_canonical, principal, target=dest_canonical)
    return {"status": "ok", "task_id": task.id, "task": task.to_dict()}


def _register_index_hook() -> None:
    """A move made in the background (Files → Move to, cut and paste, drag) updates Kib's index too."""
    from backend.services import fs_transfer

    if _index_follows_move not in fs_transfer.MOVED_HOOKS:
        fs_transfer.MOVED_HOOKS.append(_index_follows_move)


_register_index_hook()
