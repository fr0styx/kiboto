"""Renaming many items at once (with a trial run and an undo) and new empty files (FM-1).

A batch rename is checked whole before anything is renamed: every name must be allowed, no two
items may get the same name, and no name may be taken by something staying. A name another item
of the batch is leaving is fine; the renames go in an order that frees each name first, and a
ring of names (a to b, b to a) is refused. Each rename then runs with every check of a single
rename (and a photo's .xmp follows it); when one still fails, those already done go back."""

import asyncio
import os
import secrets
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as Refused  # HTTPException and ApiError alike

from backend import owned
from backend.api.files.common import changed, contained, parent_of, record_activity, safe_fs_target
from backend.api.files.operations import RenameRequest, rename_item
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import resolve_within
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_system_folder,
)

router = APIRouter()
WRITE = Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))
MAX_ITEMS = 1000
UNDO_SECS = 3600.0
UNDO_KEPT = 50
_UNDO: dict[str, tuple[str, float, list[tuple[str, str]]]] = {}  # token -> (owner, until, [(new, old name)])
_UNDO_LOCK = threading.Lock()


class RenameBatchItem(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    new_name: str = Field(..., max_length=255)


class RenameBatchRequest(BaseModel):
    items: list[RenameBatchItem] = Field(..., min_length=1, max_length=MAX_ITEMS)
    dry_run: bool = False


class RenameUndoRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=64)


class NewFileRequest(BaseModel):
    dir: str = Field(..., min_length=1, max_length=4096)
    name: str = Field(..., min_length=1, max_length=255)


def _bad_name(name: str) -> bool:
    return not name or "/" in name or "\\" in name or "\x00" in name or name in (".", "..")


def _refusal(e: Refused) -> dict[str, Any]:
    error = getattr(e, "error", None) or ("not_found" if e.status_code == 404 else "refused")
    out: dict[str, Any] = {"ok": False, "error": error, "detail": e.detail}
    if getattr(e, "text", None):
        out["text"] = e.text  # type: ignore[attr-defined]  # said(...), for the reader's language
    return out


def _is_admin(principal: AuthenticatedPrincipal) -> bool:
    return (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )


def _plan_one(path: str, new_name: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """One item's checks, as the single rename makes them; nothing is changed."""
    name = (new_name or "").strip()
    row: dict[str, Any] = {"path": path, "new_name": name}
    try:
        check_user_path_access(path, principal, write=True)
        refuse_encrypted_mount(path)
        refuse_system_folder(path)
        src, parent, _base = safe_fs_target(path)
        if _bad_name(name):
            raise ApiError(400, "Invalid new name", "bad_name", text=said("fm_bad_name"))
        if os.path.basename(parent.rstrip("/")) == "homes" and not _is_admin(principal):
            raise HTTPException(status_code=403, detail="Cannot rename user home directory root.")
        dst = os.path.join(parent, name)
        check_user_path_access(dst, principal, write=True)
    except Refused as e:
        return {**row, **_refusal(e)}
    return {**row, "ok": True, "src": os.path.normpath(src), "dst": os.path.normpath(dst)}


def _clash(row: dict[str, Any], key: str, name: str) -> None:
    row.update(ok=False, error=key, detail=f"The name {name} can't be used here.")
    row["text"] = said(
        {"name_taken": "fm_name_taken", "clash": "fm_batch_clash", "loop": "fm_batch_loop"}[key], name=name
    )
    if key == "name_taken":
        row["detail"] = "Destination already exists"


def _check_names(rows: list[dict[str, Any]]) -> None:
    """Refuses two items given one name, the same item twice, and a name taken by something that stays."""
    sources: dict[str, dict[str, Any]] = {}
    for r in [r for r in rows if r["ok"]]:
        if r["src"] in sources:
            _clash(r, "clash", r["new_name"])
        sources.setdefault(r["src"], r)
    moving = [r for r in rows if r["ok"] and r["src"] != r["dst"]]
    leaving = {r["src"] for r in moving}
    seen: dict[str, dict[str, Any]] = {}
    for r in moving:
        if r["dst"] in seen:
            _clash(r, "clash", r["new_name"])
            _clash(seen[r["dst"]], "clash", r["new_name"])
            continue
        seen[r["dst"]] = r
        if os.path.lexists(r["dst"]) and r["dst"] not in leaving:
            _clash(r, "name_taken", r["new_name"])


def _order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The renames in an order where each new name is free when its turn comes; items in a ring
    of names are refused (and left out)."""
    todo = [r for r in rows if r["ok"] and r["src"] != r["dst"]]
    by_src = {r["src"]: r for r in todo}
    done: list[dict[str, Any]] = []
    placed: set[str] = set()
    while todo:
        ready = [r for r in todo if r["dst"] not in by_src or by_src[r["dst"]]["src"] in placed]
        if not ready:
            for r in todo:
                _clash(r, "loop", r["new_name"])
            return done
        for r in ready:
            done.append(r)
            placed.add(r["src"])
        todo = [r for r in todo if r["src"] not in placed]
    return done


def _plan(req: RenameBatchRequest, principal: AuthenticatedPrincipal) -> tuple[list[dict], list[dict]]:
    rows = [_plan_one(i.path, i.new_name, principal) for i in req.items]
    _check_names(rows)
    return rows, _order(rows)


def _keep_undo(owner: str, renamed: list[tuple[str, str]]) -> str:
    token = secrets.token_urlsafe(18)
    now = time.monotonic()
    with _UNDO_LOCK:
        for t in [t for t, v in _UNDO.items() if v[1] < now]:
            _UNDO.pop(t, None)
        while len(_UNDO) >= UNDO_KEPT:
            _UNDO.pop(next(iter(_UNDO)), None)
        _UNDO[token] = (owner, now + UNDO_SECS, renamed)
    return token


async def _run(order: list[dict[str, Any]], principal: AuthenticatedPrincipal) -> tuple[list[tuple[str, str]], bool]:
    """Renames in order; on a failure the ones already done go back. Returns ([(new path, old name)], ok).
    A photo's sidecar follows its photo unless the batch renames that sidecar itself."""
    renamed: list[tuple[str, str]] = []
    listed = [r["src"] for r in order]
    for r in order:
        try:
            await rename_item(RenameRequest(path=r["src"], new_name=r["new_name"]), principal, listed)
        except Refused as e:
            r.update(_refusal(e))
            back = [new for new, _ in renamed]
            for new, old_name in reversed(renamed):
                try:
                    await rename_item(RenameRequest(path=new, new_name=old_name), principal, back)
                except Refused as back:
                    logger.warning("[Files] %s could not get its name back: %s", new, back.detail)
            return [], False
        renamed.append((r["dst"], os.path.basename(r["src"])))
    return renamed, True


def _answer(rows: list[dict[str, Any]], ok: bool, **extra: Any) -> dict[str, Any]:
    results = [
        {k: v for k, v in r.items() if k not in ("src", "dst")} | ({"new_path": r["dst"]} if "dst" in r else {})
        for r in rows
    ]
    return {"ok": ok, "results": results, **extra}


@router.post("/fs/rename-batch", dependencies=[WRITE])
async def fs_rename_batch(req: RenameBatchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Renames up to 1,000 items at once, all or none (FM-1). `dry_run` checks only. Each result
    says ok, or why not (error, detail, text); with every item fine the renames run, and the
    answer carries an `undo_token` for POST /fs/rename-batch/undo (an hour, by the same person)."""
    rows, order = await asyncio.to_thread(_plan, req, principal)
    if not all(r["ok"] for r in rows) or req.dry_run:
        return _answer(rows, all(r["ok"] for r in rows), dry_run=req.dry_run)
    renamed, ok = await _run(order, principal)
    if not ok:
        return _answer(rows, False, rolled_back=True)
    dirs = await asyncio.to_thread(changed, [parent_of(r["src"]) for r in order], principal)
    token = _keep_undo((principal.username or "").lower(), renamed) if renamed else None
    return _answer(rows, True, renamed=len(renamed), undo_token=token, dirs=dirs)


@router.post("/fs/rename-batch/undo", dependencies=[WRITE])
async def fs_rename_batch_undo(
    req: RenameUndoRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Gives a batch rename's items their names back, last first (FM-1). One use per token."""
    with _UNDO_LOCK:
        kept = _UNDO.get(req.token)
        if kept is None or kept[0] != (principal.username or "").lower() or kept[1] < time.monotonic():
            raise HTTPException(status_code=404, detail="That rename can't be undone any more.")
        _UNDO.pop(req.token, None)
    results = []
    listed = [new for new, _ in kept[2]]
    for new, old_name in reversed(kept[2]):
        try:
            await rename_item(RenameRequest(path=new, new_name=old_name), principal, listed)
            results.append({"path": new, "new_name": old_name, "ok": True})
        except Refused as e:
            results.append({"path": new, "new_name": old_name, **_refusal(e)})
    dirs = await asyncio.to_thread(changed, [parent_of(new) for new, _ in kept[2]], principal)
    return {"ok": all(r["ok"] for r in results), "results": results, "dirs": dirs}


def _make_empty(folder: str, name: str) -> str:
    if not os.path.isdir(folder):
        raise HTTPException(status_code=400, detail="Not a directory.")
    target = os.path.join(folder, name)
    if resolve_within(target, ALLOWED_BROWSE_ROOTS) is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        raise ApiError(409, "Destination already exists", "name_taken", text=said("fm_name_taken", name=name)) from None
    except OSError as e:
        logger.warning("[Files] Could not make %s: %s", target, e)
        raise HTTPException(status_code=500, detail="Unable to create the file.") from e
    os.close(fd)
    owned.like_folder(target)  # the folder's people can change it over the network too
    return target


@router.post("/fs/new-file", dependencies=[WRITE])
async def fs_new_file(req: NewFileRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """An empty file in a folder (FM-1), refused when the name is taken."""
    name = req.name.strip()
    if _bad_name(name):
        raise ApiError(400, "Invalid new name", "bad_name", text=said("fm_bad_name"))
    await asyncio.to_thread(check_user_path_access, req.dir, principal, write=True)
    folder = await asyncio.to_thread(contained, req.dir)
    await asyncio.to_thread(check_user_path_access, os.path.join(folder, name), principal, write=True)
    target = await asyncio.to_thread(_make_empty, folder, name)
    await asyncio.to_thread(record_activity, "new_file", target, principal)
    dirs = await asyncio.to_thread(changed, [os.path.normpath(req.dir)], principal)
    return {"status": "ok", "path": target, "name": name, "dirs": dirs}
