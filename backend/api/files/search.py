"""File search below a folder.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import contextlib
import os
import time
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import places
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.fsutil import is_protected, resolve_within
from backend.services import content_search, remote_search
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    indexed_path_checker,
    user_can_access_path,
)
from backend.services.remote_guard import is_remote, under_remotes

router = APIRouter()

# File-name search (PERF-25): the AI index answers for the folders it covers, a live walk adds
# the rest without ever waking a sleeping disk, and the whole result is kept for a minute so
# the next page doesn't walk again.
MAX_SCANNED = 10000
SEARCH_CACHE_SECS = 60.0
_SEARCH_CACHE: dict[tuple, tuple[float, list[dict], str | None, dict]] = {}


def _remember(key: tuple, matched: list[dict], partial: str | None, extra: dict | None = None) -> None:
    if len(_SEARCH_CACHE) >= 32:
        _SEARCH_CACHE.pop(next(iter(_SEARCH_CACHE)))
    _SEARCH_CACHE[key] = (time.monotonic(), matched, partial, extra or {})


def _asleep(root: str) -> bool:
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(root))
    except Exception:
        return False


def _index_hits(root: str, query: str, recursive: bool, principal) -> list[dict]:
    """Names from the AI index under `root` (no disk access); [] when there is no index."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE  # only an index that is already open; never start one here
        if engine is None or not os.path.exists(engine.db_path):
            return []
        conn = engine._get_conn(readonly=True)
    except Exception:
        return []
    base = root.rstrip("/") or "/"
    try:
        if recursive:
            # everything below `base` as a range of the path index ('0' sorts right after '/'): a LIKE
            # 'base/%' read every row of the index (A11-PERF-15)
            rows = conn.execute(
                "SELECT canonical_path, file_name, size_bytes, mtime_ns FROM indexed_files "
                "WHERE canonical_path >= ? AND canonical_path < ? AND instr(lower(file_name), ?) > 0 LIMIT 5000",
                (base + "/", base + "0", query),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT canonical_path, file_name, size_bytes, mtime_ns FROM indexed_files "
                "WHERE parent_dir = ? AND instr(lower(file_name), ?) > 0 LIMIT 5000",
                (base, query),
            ).fetchall()
    except Exception:
        return []
    finally:
        conn.close()
    out = []
    readable = indexed_path_checker(principal)  # the stored paths only: the disk may sleep
    for path, name, size, mtime_ns in rows:
        rel = path[len(base) :].lstrip("/")
        if any(part.startswith(".") for part in rel.split("/")) or is_protected(path):
            continue
        if not readable(path):
            continue
        out.append(
            {"name": name, "path": path, "is_dir": False, "size": int(size or 0), "mtime": (mtime_ns or 0) / 1e9}
        )
    return out


def _mount_points() -> set[str]:
    """Where other filesystems are mounted (from the kernel's list: nothing is looked at on disk)."""
    from backend.hardware.blockdev import read_mounts

    return {m["mountpoint"].rstrip("/") for m in read_mounts()}


def _walk(
    root: str, query: str, recursive: bool, principal, budget: list[int], asleep: list[str] | None = None
) -> list[dict]:
    """Names below `root`; a folder where a sleeping disk is mounted is not entered, but put in
    `asleep` for the index to answer."""
    matched = []
    queue = [(root, 0)]
    mounts = _mount_points() if recursive else set()
    while queue and budget[0] > 0:
        curr_dir, depth = queue.pop(0)
        try:
            with os.scandir(curr_dir) as it:
                for entry in it:
                    budget[0] -= 1
                    if budget[0] <= 0:
                        break
                    if entry.name.startswith(".") or is_protected(entry.path):
                        continue
                    if under_remotes(entry.path):  # a cloud is searched only from inside it (ADR 0021)
                        continue
                    if not user_can_access_path(entry.path, principal, allow_list=True):
                        continue
                    is_dir = entry.is_dir(follow_symlinks=False)
                    if query in entry.name.lower():
                        with contextlib.suppress(OSError):
                            st = entry.stat(follow_symlinks=False)
                            matched.append(
                                {
                                    "name": entry.name,
                                    "path": entry.path,
                                    "is_dir": is_dir,
                                    "size": st.st_size if not is_dir else 0,
                                    "mtime": st.st_mtime,
                                }
                            )
                    if recursive and is_dir and depth < 8 and not entry.is_symlink():
                        if entry.path in mounts and _asleep(entry.path):
                            if asleep is not None:
                                asleep.append(entry.path)
                            continue
                        queue.append((entry.path, depth + 1))
        except OSError:
            continue
    return matched


def _search(
    roots: list[str], query: str, recursive: bool, principal, index_only: bool = False
) -> tuple[list[dict], str | None]:
    """Names below each root. index_only (a search of everywhere, filesui-a): only the index answers,
    so no folder is read and no drive wakes; partial is then "index"."""
    matched: list[dict] = []
    seen: set[str] = set()
    partial: str | None = "index" if index_only else None
    budget = [MAX_SCANNED]
    for root in roots:
        if index_only:
            found = [] if is_remote(root) else _index_hits(root, query, recursive, principal)
        elif is_remote(root):  # inside one cloud folder: rclone lists it, with a time limit
            found, part = remote_search.search(root, query, recursive)
            partial = partial or part
        elif _asleep(root):
            partial = "asleep"  # only the index answers for a sleeping disk
            found = _index_hits(root, query, recursive, principal)
        else:
            slept: list[str] = []
            found = _walk(root, query, recursive, principal, budget, slept)
            if budget[0] <= 0:
                partial = partial or "capped"
                found += _index_hits(root, query, recursive, principal)  # the index covers the rest
            for folder in slept:  # a disk asleep below: only the index answers for it
                partial = "asleep"
                found += _index_hits(folder, query, recursive, principal)
        for item in found:
            if item["path"] not in seen:
                seen.add(item["path"])
                matched.append(item)
    return matched, partial


SearchType = Literal["photo", "video", "audio", "document", "archive", "folder"]


def _when(value: str | None) -> float | None:
    """modified_after as seconds since 1970, or a date (2026-11-01) or date and time in ISO form."""
    if not value:
        return None
    if value.replace(".", "", 1).isdigit():
        return float(value)
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail="modified_after must be a date or a time in seconds") from None
    return (when if when.tzinfo else when.astimezone()).timestamp()


def _matches(item: dict, kind: str | None, after: float | None, size_min: int | None, size_max: int | None) -> bool:
    """The search filters (FM-1): a kind of file (or folders), changed after, a size range (files only)."""
    from backend.services.storage_analyzer import kind_of

    is_dir = bool(item.get("is_dir"))
    if kind == "folder" and not is_dir:
        return False
    if kind and kind != "folder" and (is_dir or kind_of(item.get("name") or "") != kind):
        return False
    if after is not None and (item.get("mtime") or 0) < after:
        return False
    if size_min is not None or size_max is not None:
        size = item.get("size") or 0
        if is_dir or (size_min is not None and size < size_min) or (size_max is not None and size > size_max):
            return False
    return True


def _roots(path: str | None, scope: str, principal) -> list[str]:
    """Where to look: the folder given (scope=here), or every storage folder (scope=everywhere)."""
    if scope == "here" and path and path.strip():
        check_user_path_access(path, principal, allow_list=True)
        if is_remote(path):  # never resolved nor looked at here: rclone answers for it
            return [os.path.normpath(path)]
        search_root = resolve_within(path, ALLOWED_BROWSE_ROOTS)
        if search_root is None or not os.path.isdir(search_root):
            raise HTTPException(status_code=400, detail="Invalid search path")
        return [search_root]
    # "everywhere" leaves cloud folders and other servers out (ADR 0021): the page says so; a root
    # that holds other roots (/mnt) is left to them, so its own disk is never the one asked
    roots = [r for r in ALLOWED_BROWSE_ROOTS if not under_remotes(r)]
    inner = [r for r in roots if not any(o.startswith(r.rstrip("/") + "/") for o in roots)]
    return [r for r in inner if os.path.isdir(r)]


def everywhere(principal) -> list[str]:
    """Every storage folder a search "everywhere" starts from; the duplicate search's too (D3)."""
    return _roots(None, "everywhere", principal)


@router.get("/fs/kinds", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def fs_kind_counts(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """How many photos, videos and documents the person may open (filescv-f: the kind tiles of
    Files' Home on a phone), from Kib's index only, with a search's rights: no folder is read and
    no drive wakes. A kind is null (not 0) while there is no index or Kib has not read every folder
    it reads through once. Kept a minute per person."""
    from backend.services import kind_counts

    roots = await asyncio.to_thread(everywhere, principal)
    return await asyncio.to_thread(kind_counts.for_person, principal, roots)


@router.get("/fs/search", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def fs_search(
    q: str = "",
    path: str | None = None,
    limit: int = 50,
    offset: int = 0,
    recursive: bool = True,
    type: SearchType | None = None,  # noqa: A002  (the query parameter's name)
    modified_after: str | None = None,
    size_min: int | None = Query(None, ge=0),
    size_max: int | None = Query(None, ge=0),
    scope: Literal["here", "everywhere"] = "here",
    match: Literal["names", "content"] = "names",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """
    Streaming bounded filesystem search using os.scandir with path containment.

    FM-1: pages with `offset` (`more` says whether there is another), each result with its folder
    (`dir`); filters `type`, `modified_after`, `size_min`/`size_max` (bytes, files only) and
    `scope` (here: below `path`; everywhere: every storage folder, from the index only, so no
    folder is read and no drive wakes: `partial` is "index"). With a filter, `q` may be empty. The
    results are under `results`, and under `items` as before.

    ADR 0020: `match=content` ("Names and text inside") puts files whose text holds every word
    first, from Kib's index (no disk read), each with `snippet` and `snippet_parts` (the words
    marked), then the name matches; `text_index` says whether the index covers the folder and
    whether an encrypted folder (never indexed) was left out. Guests search names only.
    """
    query = (q or "").strip().lower()
    if match == "content" and not content_search.allowed(principal):
        raise HTTPException(status_code=403, detail="Guests can search names only.")
    after = _when(modified_after)
    filtered = bool(type or after is not None or size_min is not None or size_max is not None)
    if not query and not filtered:
        return {"items": [], "results": [], "total": 0, "more": False, "query": q, "limit": limit, "offset": offset}

    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    search_roots = await asyncio.to_thread(_roots, path, scope, principal)
    cloud_skipped = (scope == "everywhere" and any(under_remotes(r) for r in ALLOWED_BROWSE_ROOTS)) or any(
        under_remotes(r) and not is_remote(r) for r in search_roots
    )

    def _execute_search():
        key = (principal.username if principal else "", tuple(search_roots), query, recursive, match)
        hit = _SEARCH_CACHE.get(key) if offset > 0 else None  # a first page is always fresh
        if hit and time.monotonic() - hit[0] < SEARCH_CACHE_SECS:
            matched, partial, extra = hit[1], hit[2], hit[3]  # a later page of the same search: no new walk
        else:
            matched, partial = _search(search_roots, query, recursive, principal, scope == "everywhere")
            extra = {}
            if match == "content":
                matched, extra = _with_text(search_roots, query, matched, principal, path if scope == "here" else None)
            _remember(key, matched, partial, extra)
        if filtered:
            matched = [m for m in matched if _matches(m, type, after, size_min, size_max)]
        page = [{**m, "dir": os.path.dirname(m["path"])} for m in matched[offset : offset + limit]]
        return {
            "items": page,
            "results": page,
            "total": len(matched),
            "more": offset + limit < len(matched),
            "query": q,
            "limit": limit,
            "offset": offset,
            # "asleep": a folder's disk was in standby, so only what the index knows of it is
            # here; "capped": the walk stopped at its entry limit (PERF-25); "index": everywhere
            # was searched in the index only (filesui-a)
            "partial": partial,
            "match": match,
            **extra,
            # cloud folders were not searched (open one and search there): ADR 0021
            "cloud_skipped": cloud_skipped,
        }

    return await asyncio.to_thread(_execute_search)


def _with_text(roots: list[str], query: str, by_name: list[dict], principal, here: str | None) -> tuple[list, dict]:
    """Text hits first (ADR 0020), then the name matches not already among them."""
    from backend.services import files_settings

    indexed = [r for r in roots if not under_remotes(r)]  # clouds and servers are never indexed (ADR 0021)
    watched, excluded = content_search.watched_folders()
    # the household may turn text search off in Files' Settings (filescv-c): names only then
    inside = files_settings.search_inside(bool(watched))
    hits, state = content_search.search(indexed, query, principal) if inside and query and indexed else ([], "none")
    seen = {h["path"] for h in hits}
    merged = hits + [{**m, "found_by": "name"} for m in by_name if m["path"] not in seen]
    info = {
        "state": state,
        "covered": inside and content_search.covered(roots[0] if here and roots else None, watched, excluded),
        "encrypted_skipped": content_search.encrypted_in(roots, principal),
        "remote": bool(roots) and not indexed,  # searched inside a cloud folder or server: names only
        "text_hits": len(hits),
        "index_all_homes": content_search.homes_in_index(watched),
        "homes": places.homes_root(),
    }
    return merged, {"text_index": info}
