"""The Recycle Bins: list, restore, empty (one per share and one per root, REL-15).

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import contextlib
import os
import shutil
import sqlite3
import time
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend import owned, places
from backend.api.files.common import _contained, record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.confirmations import require_confirmation
from backend.services import files_settings, photo_sidecars, recycle_bin
from backend.services.path_access import (
    _is_files_admin,
    check_user_path_access,
    indexed_path_checker,
    user_can_access_path,
)
from backend.state import add_event, event_text

router = APIRouter()


class TrashRestoreRequest(BaseModel):
    item_id: str
    item_path: str | None = None  # stored path from the listing, checked against the ID
    item_version: str | None = None
    target_path: str | None = None


class TrashPurgeRequest(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=1000)
    item_paths: list[str] | None = Field(default=None, min_length=1, max_length=1000)
    item_versions: list[str] | None = Field(default=None, min_length=1, max_length=1000)


def _shown_name(item: dict, orig: str) -> str:
    name = os.path.basename(orig) if orig else item["name"]
    head = item["name"].split("_", 1)
    if not orig and len(head) == 2 and head[0].replace("-", "").isdigit():
        name = head[1]
    return name


def _names() -> Callable[[str], str]:
    """An account name's display name, each looked up once per listing ("" when unknown)."""
    seen: dict[str, str] = {}

    def name_of(user: str) -> str:
        if user and user not in seen:
            try:
                from backend.users_db import get_user_by_username

                row = get_user_by_username(user) or {}
                seen[user] = str(row.get("display_name") or row.get("username") or user)
            except (OSError, ValueError, LookupError, RuntimeError, sqlite3.Error):
                logger.debug("[FS] no display name for a bin item's deleter", exc_info=True)
                seen[user] = user
        return seen.get(user, "")

    return name_of


def _private_to_other(principal: AuthenticatedPrincipal, *paths: str) -> bool:
    """True for an item from another person's own private folder: only that person sees it, even an
    administrator, who sees only how many there are and their size (the owner's decision, bincv-a)."""
    me = (getattr(principal, "username", "") or "").lower()
    for p in paths:
        owner = places.home_owner(os.path.realpath(p)) if p else None
        if owner and owner != me:
            return True
    return False


def _entry(b: str, item: dict, orig: str, by: str, goes: dict, me: str, name_of: Callable[[str], str]) -> dict:
    is_dir = os.path.isdir(item["path"]) and not os.path.islink(item["path"])
    count = 0
    if is_dir:
        with contextlib.suppress(OSError):
            count = len(os.listdir(item["path"]))  # the drive is awake: its bin is being listed
    return {
        "id": recycle_bin.item_id(b, item["name"]),
        "version": item.get("version"),
        "name": _shown_name(item, orig),
        "original_path": orig,
        "path": item["path"],
        "is_dir": is_dir,
        "size": 0 if is_dir else item["size"],
        "count": count,
        "deleted_at": int(item["deleted_at"]),
        "leaves_at": int(goes.get(item["name"], 0)),  # when it goes for good, as far as known now
        "root_path": os.path.dirname(b),
        "deleted_by": by,  # "" when not known (deleted over the network, or replaced by a copy)
        "deleted_by_name": name_of(by),
        "mine": bool(by) and by.lower() == me,
    }


def _listing(principal: AuthenticatedPrincipal) -> dict:
    out, sleeping, meters = [], [], []
    hidden = {"items": 0, "bytes": 0}
    may_read = indexed_path_checker(principal)  # from the stored path: the disk is not asked
    me, name_of = (getattr(principal, "username", "") or "").lower(), _names()
    for b in recycle_bin.all_bins():
        if recycle_bin.asleep(b):
            if may_read(os.path.dirname(b)) and not _private_to_other(principal, b):
                # a folder this person can't open is not even named
                sleeping.append({"root_path": os.path.dirname(b), "items": recycle_bin.known_items(b)})
            continue  # opening the bin never wakes a disk (NREL-16)
        try:
            recycle_bin.auto_empty(b)  # the bin is in use: it drops what it should no longer keep
        except Exception:
            logger.debug(f"[FS] auto-empty of {b} skipped", exc_info=True)
        held = recycle_bin.items(b)
        goes = recycle_bin.leaving(b, held)
        if held:
            meters.append(
                {
                    "root_path": os.path.dirname(b),
                    "bytes": sum(i["size"] for i in held),
                    "cap": recycle_bin.share_cap(b),
                }
            )
        for item in held:
            orig, by = recycle_bin.note_of(b, item["name"])
            if _private_to_other(principal, b, orig):
                hidden["items"] += 1
                hidden["bytes"] += item["size"]
                continue
            if not user_can_access_path(orig or item["path"], principal):
                continue
            out.append(_entry(b, item, orig, by, goes, me, name_of))
    out.sort(key=lambda x: x["deleted_at"], reverse=True)
    soon = time.time() + recycle_bin.SOON_DAYS * 86400
    return {
        "items": out,
        "total": len(out),
        "asleep": sleeping,
        # the two rules, and how many items go within a week: "30 days" alone was too broad
        "leaving_soon": sum(1 for i in out if 0 < i["leaves_at"] <= soon),
        "rules": {
            "keep_days": recycle_bin.keep_secs() // 86400,  # the household rule (Files' Settings)
            "max_percent_of_disk": files_settings.load()["bin"]["max_percent"],
            "min_days": recycle_bin.MIN_KEEP_SECS // 86400,
            "soon_days": recycle_bin.SOON_DAYS,
        },
        # what Empty also removes: other people's own items, as a count and a size (admins only)
        "others_private": hidden if _is_files_admin(principal) else {"items": 0, "bytes": 0},
        "meters": meters if _is_files_admin(principal) else [],
    }


def bin_listing(principal: AuthenticatedPrincipal) -> dict:
    """Every bin's items this person may open, newest first (the File Explorer's bin view)."""
    return _listing(principal)


@router.get("/fs/trash", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def fs_trash_list(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What the Recycle Bins hold, newest first; each person sees what they may open."""
    return await asyncio.to_thread(_listing, principal)


def _restore(req: TrashRestoreRequest, principal: AuthenticatedPrincipal) -> dict:
    found = recycle_bin.locate(req.item_id.strip(), req.item_path)
    if not found:
        raise FileNotFoundError(req.item_id)
    b, name = found
    source = os.path.join(b, "files", name)
    if not os.path.lexists(source):
        source = os.path.join(b, name)
    if req.item_path is not None and source != req.item_path:
        raise FileNotFoundError(req.item_id)
    if req.item_version is not None and recycle_bin.item_version(os.lstat(source)) != req.item_version:
        raise FileNotFoundError(req.item_id)
    orig = recycle_bin.original_path(b, name)
    # the .trashinfo is in the share and anyone who can write there can change it: a restore only
    # goes back inside the share (or root) this bin belongs to (NSEC-8)
    scope = os.path.realpath(os.path.dirname(b))
    if orig and not (os.path.realpath(orig) == scope or os.path.realpath(orig).startswith(scope + os.sep)):
        orig = ""
    head = name.split("_", 1)
    orig_name = (
        os.path.basename(orig) if orig else (head[1] if len(head) == 2 and head[0].replace("-", "").isdigit() else name)
    )
    # where it was: another person's private folder asks first, an administrator too (FM-19). One
    # deleted over the network has no note: it goes back into its share, for anyone who may change
    # that share (the write check on `dest` below), not only for administrators (A11-QA-13)
    if orig:
        check_user_path_access(orig, principal, write=True)
    if req.target_path and os.path.isdir(req.target_path):
        dest = os.path.join(req.target_path, orig_name)
    elif orig:
        dest = orig
    else:
        dest = os.path.join(os.path.dirname(b), orig_name)  # deleted over SMB: back into its share
    dest_dir = _contained(os.path.dirname(dest), must_exist=False)
    dest = _contained(dest, must_exist=False)
    check_user_path_access(dest, principal, write=True)
    owned.make_dirs(dest_dir)  # a folder made again is like the one it is in, not Kiboto's own (FM-18)
    if os.path.lexists(dest):
        dest = os.path.join(dest_dir, f"restored_{int(time.time())}_{orig_name}")
    shutil.move(source, dest)
    if orig:
        photo_sidecars.from_bin(b, name, orig, dest)  # a photo's .xmp that went with it comes back too
        from backend.api.files import labels

        labels.restored(orig, dest)  # its coloured labels come back with it
    info = os.path.join(b, "info", f"{name}.trashinfo")
    if os.path.exists(info):
        os.remove(info)
    return {"status": "ok", "message": f"Restored {orig_name}", "path": dest}


@router.post(
    "/fs/trash/restore",
    dependencies=[Depends(require_scope("shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_trash_restore(
    req: TrashRestoreRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Restores an item where it was (or into target_path), never over an existing one."""
    if not req.item_id.strip() or "/" in req.item_id:
        raise HTTPException(status_code=400, detail="Invalid item ID")
    try:
        res = await asyncio.to_thread(_restore, req, principal)
    except HTTPException:
        raise
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Item not found in Recycle Bin") from None
    except Exception as e:
        logger.error(f"[FS] Restore failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to restore item") from e
    name = os.path.basename(str(res.get("path") or req.item_id))
    await asyncio.to_thread(
        record_activity, "restore", str(res.get("path") or req.item_id), principal, detail="from the Recycle Bin"
    )
    return res


def _purge_one(
    ident: str, principal: AuthenticatedPrincipal, expected_path: str | None = None, version: str | None = None
) -> str:
    """Deletes one bin item for good; returns where it was. Raises FileNotFoundError for an item no
    bin holds, or one this person may not see (another's own file, a folder they can't open)."""
    found = recycle_bin.locate(ident.strip(), expected_path) if ident.strip() and "/" not in ident else None
    if not found:
        raise FileNotFoundError(ident)
    b, name = found
    orig = recycle_bin.note_of(b, name)[0]
    in_files = os.path.join(b, "files", name)
    path = in_files if os.path.lexists(in_files) else os.path.join(b, name)
    if expected_path is not None and path != expected_path:
        raise FileNotFoundError(ident)
    if version is not None and recycle_bin.item_version(os.lstat(path)) != version:
        raise FileNotFoundError(ident)
    if _private_to_other(principal, b, orig) or not user_can_access_path(orig or path, principal):
        raise FileNotFoundError(ident)  # not told apart from a missing one: its name stays private
    st = os.lstat(os.path.dirname(path))
    recycle_bin._remove(b, {"name": name, "path": path, "folder_id": (st.st_dev, st.st_ino)})
    return orig or path


def _purge(
    ids: list[str], principal: AuthenticatedPrincipal, paths: list[str] | None = None, versions: list[str] | None = None
) -> dict:
    results, gone = [], []
    targets = [
        (ident, paths[i] if paths is not None else None, versions[i] if versions is not None else None)
        for i, ident in enumerate(ids)
    ]
    for ident, expected_path, version in dict.fromkeys(targets):
        try:
            gone.append(_purge_one(ident, principal, expected_path, version))
            results.append({"id": ident, "ok": True})
        except FileNotFoundError:
            results.append({"id": ident, "ok": False, "error": "not_found"})
        except OSError as e:
            logger.warning("[FS] Could not delete a bin item for good: %s", e)
            results.append({"id": ident, "ok": False, "error": "failed"})
    return {
        "status": "ok" if len(gone) == len(results) else "partial",
        "purged_count": len(gone),
        "results": results,
        "paths": gone,
    }


@router.post("/fs/trash/purge", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
async def fs_trash_purge(req: TrashPurgeRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes chosen bin items for good (administrators only; the page always asks first). A bin on
    a sleeping drive is not looked in, so its items answer not_found and the drive sleeps on."""
    if req.item_paths is not None and len(req.item_ids) != len(req.item_paths):
        raise HTTPException(status_code=400, detail="Each item ID needs its stored path")
    if req.item_versions is not None and len(req.item_versions) != len(req.item_ids):
        raise HTTPException(status_code=400, detail="Each item ID needs its stored version")
    res = await asyncio.to_thread(_purge, req.item_ids, principal, req.item_paths, req.item_versions)
    for path in res.pop("paths"):
        await asyncio.to_thread(record_activity, "delete_permanent", path, principal, detail="from the Recycle Bin")
    return res


def _empty() -> dict:
    """Empties every bin whose drive is awake. A sleeping drive's bin is left as it is and counted:
    emptying never wakes a drive (filesui-b). Kiboto remembers the Empty and carries it out the first
    time the drive is up, for what the bin held now (A11-QA-3, recycle_bin.ask_empty)."""
    purged, asleep = 0, []
    now = time.time()
    for b in recycle_bin.all_bins():
        if recycle_bin.asleep(b):
            asleep.append(os.path.dirname(b))
            recycle_bin.ask_empty(b, now)
            continue
        for item in recycle_bin.items(b):
            try:
                recycle_bin._remove(b, item)
                purged += 1
            except OSError as e:
                logger.warning(f"[FS] Could not purge {item['path']}: {e}")
        recycle_bin.clear_notes(b)  # notes of items that were already gone
        recycle_bin.auto_empty(b, force=True)  # records the bin as empty
    return {"status": "ok", "purged_count": purged, "skipped_asleep": len(asleep)}


@router.delete(
    "/fs/trash/empty",
    dependencies=[
        Depends(require_scope("shares:manage", "storage:admin")),
        Depends(require_confirmation("fs.trash.empty")),
    ],
)
async def fs_trash_empty(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Permanently deletes everything in every Recycle Bin."""
    res = await asyncio.to_thread(_empty)
    add_event(
        "info",
        "File Explorer",
        f"Recycle Bin emptied ({res['purged_count']} items permanently deleted)",
        event_text("fm_bin_emptied", n=res["purged_count"]),
    )
    await asyncio.to_thread(record_activity, "empty_bin", "", principal, detail=f"{res['purged_count']} items")
    return res
