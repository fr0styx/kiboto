"""Free up space (D3): identical files in every folder the person may read, found when they ask.

POST /fs/duplicates/scan starts the search (a job in Jobs, with Cancel); GET /fs/duplicates
pages through the person's last result, the sets that free the most space first. POST
/fs/duplicates/bin moves the extra copies of chosen sets to the Recycle Bin, those of this search
or of Photos' photos that look the same (Kib's index), each one checked just before it moves."""

import asyncio
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import dup_finder, private_pass
from backend.services.path_access import indexed_path_checker, user_can_access_path
from backend.services.remote_guard import under_remotes

router = APIRouter(tags=["File System & Shares"])
READ = ("shares:read", "storage:read", "system:view")
WRITE = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
MAX_MOVES = 1000  # copies in one request
# one move of copies at a time: two requests that each keep the copy the other moves would leave
# none (the server's single event loop; asyncio's lock binds to it on first wait)
_BIN_LOCK = asyncio.Lock()


class ScanRequest(BaseModel):
    # bytes; smaller files are left out (they free little and cost a read each)
    min_size: int = Field(default=dup_finder.MIN_SIZE, ge=dup_finder.SMALLEST, le=1 << 40)


def _walk_rules(principal: AuthenticatedPrincipal) -> tuple[list[str], Any, Any]:
    """Where this person's search starts, which folders it enters (those they may open, never
    another person's private folder, never a cloud folder) and in which it reads files (those they
    may read: a folder they may only pass through to reach a shared folder has none for them)."""
    from backend.api.files.search import everywhere

    readable = indexed_path_checker(principal)

    def may_enter(path: str) -> bool:
        if under_remotes(path) or private_pass.others_owner(path, principal):
            return False
        return user_can_access_path(path, principal, allow_list=True)

    def may_read(path: str) -> bool:
        return may_enter(path) and readable(path)

    return everywhere(principal), may_enter, may_read


@router.post("/fs/duplicates/scan", dependencies=[Depends(require_scope(*READ))])
async def scan_duplicates(req: ScanRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts looking for identical files in every folder the person may read. It reads every one
    of those folders, so their disks wake; it never runs by itself."""
    username = principal.username or ""
    if not username:
        raise HTTPException(status_code=403, detail="Sign in as a person to look for duplicates.")
    roots, may_enter, may_read = await asyncio.to_thread(_walk_rules, principal)
    try:
        job_id = dup_finder.start(username, roots, may_enter, may_read, req.min_size)
    except RuntimeError:
        raise HTTPException(status_code=409, detail="Kiboto is looking for your duplicates already.") from None
    return {"job_id": job_id}


@router.get("/fs/duplicates", dependencies=[Depends(require_scope(*READ))])
async def get_duplicates(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """The person's last search (result null before the first), a page of its sets, and the job
    while one runs. Reads Kiboto's own record only: no disk of the pool is touched."""
    username = principal.username or ""

    def _page() -> dict[str, Any] | None:
        data = dup_finder.last_result(username) if username else None
        return dup_finder.public(data, indexed_path_checker(principal), offset, limit) if data else None

    page = await asyncio.to_thread(_page)
    job = dup_finder.running(username) if username else None
    return {"running": bool(job), "job_id": job, "result": page, "smallest": dup_finder.SMALLEST}


# --- moving the extra copies to the Recycle Bin -----------------------------------------------


class BinSet(BaseModel):
    keep: str = Field(..., min_length=1, max_length=4096)  # the copy that stays
    move: list[str] = Field(..., min_length=1, max_length=200)  # the copies that go to the Recycle Bin


class BinRequest(BaseModel):
    # "files": the person's last search here; "photos": Photos' photos that look the same
    source: Literal["files", "photos"] = "files"
    sets: list[BinSet] = Field(..., min_length=1, max_length=200)


REFUSED = {
    "not_in_set": "This isn't a copy in your last search, so it stays. Search again.",
    "kept": "You chose to keep this copy, so it stays.",
    "in_bin": "This is in a Recycle Bin already.",
    "keep_changed": "The copy you keep changed or is gone since the search, so the others stay. Search again.",
    "same_file": "This is the copy you keep, seen from another folder, so it stays.",
    "changed": "This changed since the search, so it stays. Search again before moving it.",
}


def _seen(source: str, principal: AuthenticatedPrincipal) -> dict[str, tuple[str, dict[str, Any]]]:
    """Each copy the person was shown: its set, and the size and time it had then."""
    if source == "files":
        return dup_finder.recorded(dup_finder.last_result(principal.username or ""))
    from backend.services.rag_engine import get_rag_engine

    groups = get_rag_engine().duplicates(principal, 100_000, kind="photo")["groups"]
    return {f["path"]: (g["id"], f) for g in groups for f in g["files"]}


def _refusal(path: str, code: str) -> dict[str, Any]:
    return {"path": path, "ok": False, "error": code, "detail": REFUSED[code]}


def _check(path: str, s: BinSet, seen: dict, keeps: set[str], moved: set[str]) -> str | None:
    """Why this copy must stay (a REFUSED code), or None. Read just before it moves."""
    norm = path.replace("\\", "/")
    if "/.RecycleBin/" in norm or norm.endswith("/.RecycleBin"):
        return "in_bin"
    got, keep = seen.get(path), seen.get(s.keep)
    if not got or not keep or got[0] != keep[0]:
        return "not_in_set"
    if path in keeps:
        return "kept"
    # never the last copy: the one kept is still there, as it was, and was not moved just now
    if s.keep in moved or not dup_finder.still_as_seen(s.keep, keep[1]):
        return "keep_changed"
    try:
        a, b = os.lstat(path), os.lstat(s.keep)
    except OSError:
        return "changed"
    if (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino):
        return "same_file"
    return None if dup_finder.still_as_seen(path, got[1]) else "changed"


async def _move_one(path: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """To its Recycle Bin, with every check File Explorer's delete makes (write access, system
    folders, encrypted folders); its refusal as File Explorer says it."""
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from backend.api.files.operations import DeleteRequest, delete_item

    try:
        res = await delete_item(DeleteRequest(path=path), principal)
    except StarletteHTTPException as e:
        error = getattr(e, "error", None) or ("not_found" if e.status_code == 404 else "refused")
        item = {"path": path, "ok": False, "code": e.status_code, "error": error, "detail": e.detail}
        said = getattr(e, "text", None)
        return {**item, "text": said} if said else item
    return {"path": path, "ok": True, "trash_id": res.get("trash_id")}


def _pair_raws(path: str, principal: AuthenticatedPrincipal) -> list[tuple[str, int]]:
    """The RAW files (and their sizes) of the RAW + JPEG pair whose JPEG or HEIC `path` is, from
    the index's names (photo_library.pair_of): a pair is one photo, so they go to the Recycle Bin
    with it, never half of it (A11-QA-12). [] for a photo on its own."""
    from backend.services import photo_library

    pair = photo_library.pair_of(principal, path)
    if not pair or pair.get("lead") != path:
        return []
    out = []
    for raw in pair.get("raws") or []:
        try:
            out.append((raw, os.lstat(raw).st_size))  # the lead's folder, read for the move anyway
        except OSError:
            continue
    return out


async def _move_pair(path: str, principal: AuthenticatedPrincipal, raws: list[tuple[str, int]]) -> list[dict]:
    """The pair's RAW files, after its JPEG went to the Recycle Bin."""
    out = []
    for raw, size in raws:
        item = await _move_one(raw, principal)
        if item["ok"]:
            item["size"] = size
        out.append(item)
    return out


@router.post("/fs/duplicates/bin", dependencies=[Depends(require_scope(*WRITE))])
async def bin_copies(req: BinRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Moves the chosen extra copies to the Recycle Bin, never the copy kept, so a set always keeps
    one. Each copy must be one the person was shown, unchanged since (size and time), and the copy
    kept must be there as it was; anything else stays, with the reason, as does a copy where the
    person may not write. A pair's JPEG takes its RAW file with it (Photos' look-alikes). Never
    deleted for good."""
    from backend.api.files.common import changed, parent_of

    if sum(len(s.move) for s in req.sets) > MAX_MOVES:
        raise HTTPException(status_code=422, detail=f"At most {MAX_MOVES} copies at a time.")
    keeps = {s.keep for s in req.sets}
    results: list[dict[str, Any]] = []
    moved: set[str] = set()
    async with _BIN_LOCK:
        seen = await asyncio.to_thread(_seen, req.source, principal)
        for s in req.sets:
            for path in dict.fromkeys(s.move):
                why = await asyncio.to_thread(_check, path, s, seen, keeps, moved)
                photos = req.source == "photos" and not why
                raws = await asyncio.to_thread(_pair_raws, path, principal) if photos else []
                item = _refusal(path, why) if why else await _move_one(path, principal)
                if item["ok"]:
                    moved.add(path)
                    item["size"] = int(seen[path][1].get("size") or 0)
                results.append(item)
                if item["ok"] and raws:
                    pair = await _move_pair(path, principal, raws)
                    moved.update(r["path"] for r in pair if r["ok"])
                    results.extend(pair)
    if moved and req.source == "files":
        await asyncio.to_thread(dup_finder.forget, principal.username or "", moved)
    dirs = await asyncio.to_thread(changed, [parent_of(p) for p in moved], principal) if moved else []
    status = "ok" if len(moved) == len(results) else "partial" if moved else "failed"
    freed = sum(r.get("size", 0) for r in results if r["ok"])
    return {"status": status, "moved": len(moved), "freed_bytes": freed, "results": results, "dirs": dirs}
