"""Photos' Folders view: the folders Photos reads as a tree, from Kib's index alone.

The top level is the household's photo folders (the folders Kib reads that are ticked for Photos)
that the person may open. Inside one: the folders below it that hold photos the person may open,
each with how many and its newest photo, and the photos right in it, a page at a time by day.
Nothing is listed from a drive, so a sleeping drive stays asleep: its photos show the small copies
Kib keeps (or a plain tile), and the answer says the drive sleeps. While Kib is still reading the
folder the answer says so, with how many photos it found so far. Read-only: nothing is moved.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from backend.config import logger
from backend.services import photo_index, photo_library

_EXTRA = ", f.parent_dir, (p.thumb_webp IS NOT NULL) AS has_thumb"


class NotAPhotoFolder(ValueError):
    """The folder is not one Photos reads, or the person may not open it."""


def _engine() -> Any:
    return photo_index._engine()


def roots(principal: Any) -> list[str]:
    """The folders Photos reads that the person may open, in the list's order."""
    from backend.services import media_folders

    try:
        watched = _engine().get_config().get("watched_paths") or []
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Photos] Kib's folder list could not be read", exc_info=True)
        return []
    tab = media_folders.table()
    readable = photo_index.readable(principal)
    out: list[str] = []
    for p in watched:
        norm = os.path.normpath(str(p or "").strip())
        if norm and norm != "." and media_folders.shows_in(norm, "photos", tab) and readable(norm) and norm not in out:
            out.append(norm)
    return out


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _crumbs(root: str, path: str) -> list[dict[str, str]]:
    out = [{"name": os.path.basename(root) or root, "path": root}]
    rel = path[len(root) :].strip("/")
    at = root
    for part in rel.split("/") if rel else []:
        at = f"{at.rstrip('/')}/{part}"
        out.append({"name": part, "path": at})
    return out


def _card(path: str, members: list[Any]) -> dict[str, Any]:
    newest = max(members, key=photo_library._time)
    return {
        "path": path,
        "name": os.path.basename(path) or path,
        "count": len(members),
        "cover": {"file_id": int(newest["file_id"]), "thumb": bool(newest["has_thumb"])},
    }


def _reading(path: str) -> dict[str, Any]:
    """Whether Kib is reading the folder now, or waits for its drive (never starts Kib)."""
    from backend.services import rag_engine

    engine = rag_engine._RAG_ENGINE
    if engine is None:
        return {"reading": False, "waiting": False}
    try:
        progress = dict(engine.get_sync_progress())
        queue = [str(q.get("path") or "") for q in engine.get_deferred_queue()]
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Photos] Kib's reading state could not be read", exc_info=True)
        return {"reading": False, "waiting": False}
    running = str(progress.get("state") or "").lower() == "running"
    targets = [str(t) for t in progress.get("target_paths") or []] + [str(progress.get("current_path") or "")]
    reading = running and any(t and (_inside(t, path) or _inside(path, t)) for t in targets)
    waiting = any(q and (_inside(q, path) or _inside(path, q)) for q in queue)
    return {"reading": reading, "waiting": waiting}


def _asleep(path: str) -> bool:
    from backend.services import sleep_wait

    try:
        return bool(sleep_wait.path_asleep(path))
    except (OSError, ValueError, RuntimeError):
        return False


def _placed(principal: Any, path: str, tops: list[str]) -> tuple[str, str]:
    """(the folder, the photo folder it is in), or NotAPhotoFolder for a folder that is not inside one
    of Photos' folders `tops` or that the person may not open."""
    norm = os.path.normpath(path)
    top = next((t for t in tops if _inside(norm, t)), "")
    if not top or not photo_index.readable(principal)(norm):
        raise NotAPhotoFolder("This folder is not one Photos reads.")
    return norm, top


def checked(principal: Any, path: str) -> str:
    """The folder `path` as the Folders view knows it (a map of one folder takes the same rights),
    or NotAPhotoFolder."""
    return _placed(principal, path, roots(principal))[0]


def folder(
    principal: Any, path: str = "", offset: int = 0, limit: int = 200, group: str = "day", oldest: bool = False
) -> dict[str, Any]:
    """One level of the tree: the top (no path) or a folder inside one of Photos' folders."""
    tops = roots(principal)
    rows = photo_library.mine(principal, extra=_EXTRA) if tops else []
    if not path:
        cards = []
        for top in tops:
            members = [r for r in rows if _inside(r["canonical_path"], top)]
            cards.append(_card(top, members) if members else _empty_card(top))
        cards = photo_library.with_edges(cards)
        return {"path": "", "crumbs": [], "folders": cards, "state": "ready", "found": 0, **_no_photos()}
    norm, top = _placed(principal, path, tops)
    below = [r for r in rows if _inside(r["canonical_path"], norm)]
    children: dict[str, list[Any]] = {}
    here: list[Any] = []
    for r in below:
        parent = os.path.normpath(r["parent_dir"] or os.path.dirname(r["canonical_path"]))
        if parent == norm:
            here.append(r)
            continue
        first = parent[len(norm) :].strip("/").split("/", 1)[0]
        children.setdefault(f"{norm.rstrip('/')}/{first}", []).append(r)
    cards = photo_library.with_edges([_card(p, m) for p, m in sorted(children.items(), key=lambda kv: kv[0].lower())])
    seen = _reading(norm)
    state = "asleep" if _asleep(norm) else "scanning" if seen["reading"] else "waiting" if seen["waiting"] else "ready"
    shown = photo_library.page(photo_library._lights(here), principal, offset, limit, group, oldest)
    if state == "asleep":  # its photos show the small copies Kib keeps; opening one asks first
        for day in shown["days"]:
            for it in day["items"]:
                it["asleep"] = True
    return {
        "path": norm,
        "crumbs": _crumbs(top, norm),
        "folders": cards,
        "state": state,
        "found": len(below),
        **shown,
    }


def _empty_card(top: str) -> dict[str, Any]:
    return {"path": top, "name": os.path.basename(top) or top, "count": 0, "cover": None}


def _no_photos() -> dict[str, Any]:
    return {"total": 0, "offset": 0, "next_offset": None, "group": "day", "days": []}


def _progress() -> tuple[dict[str, Any], list[Any]]:
    """Kib's reading state and the folders waiting for their drive, as Kib keeps them in memory."""
    from backend.services import rag_engine

    engine = rag_engine._RAG_ENGINE
    if engine is None:
        return {}, []
    try:
        return dict(engine.get_sync_progress()), list(engine.get_deferred_queue())
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Photos] Kib's reading state could not be read", exc_info=True)
        return {}, []


def reading(admin: bool, state: tuple[dict[str, Any], list[Any]] | None = None) -> dict[str, Any]:
    """The Library's status line: whether Kib reads now, how many files it read in this run and how
    many folders wait for their drive. The folder it reads is named to administrators only: a
    folder's name can tell whose it is (never starts Kib, never reads a drive)."""
    progress, queue = state or _progress()
    running = str(progress.get("state") or "").lower() == "running"
    out: dict[str, Any] = {
        "state": "reading" if running else "waiting" if queue else "idle",
        "files": int(progress.get("indexed_files") or 0),
        "waiting": len(queue),
    }
    where = str(progress.get("current_path") or "").rstrip("/")
    if admin and running and where:
        out["folder"] = os.path.basename(os.path.dirname(where) if os.path.splitext(where)[1] else where)
    return out


def indexing(principal: Any) -> dict[str, Any]:
    """Household → Indexing: whether Kib reads now, how many files it read in this run, how many
    folders wait for their drive to wake, and how many photos it knows (never starts Kib)."""
    from backend.services import rag_engine

    state = _progress()
    progress = state[0]
    return {
        **reading(False, state),
        "photos": photo_library.overview(principal)["photos"],
        "finished_at": progress.get("finished_at") or progress.get("updated_at") or None,
        "sharper": _sharper_left(rag_engine._RAG_ENGINE),
    }


def folder_states(principal: Any, paths: list[str]) -> dict[str, dict[str, Any]]:
    """Household → Folders Photos reads, one row each: how many photos the index has in the folder,
    when Kib last read one of them, and whether Kib reads it now or waits for its drive (as Videos
    says it for its folders). All from the index and Kib's state: no drive wakes."""
    from backend.services import video_sources

    rows = photo_library.mine(principal, extra=", f.last_verified_at")
    progress, queue = _progress()
    waiting = [str(q.get("path") or "") for q in queue if isinstance(q, dict)]
    out: dict[str, dict[str, Any]] = {}
    for path in paths:
        top = path.rstrip("/")
        inside = [r for r in rows if str(r["canonical_path"]).startswith(top + "/")]
        out[path] = {
            "count": len(inside),
            "last_read": max((float(r["last_verified_at"] or 0) for r in inside), default=0.0) or None,
            "state": video_sources._state(top, progress, waiting),
        }
    return out


def _sharper_left(engine: Any) -> int:
    """How many photos still have an older small picture to be made again (photo_thumb_redo)."""
    from backend.services import photo_thumb_redo

    if engine is None:
        return 0
    try:
        conn = engine._get_conn(readonly=True)
    except (OSError, ValueError, RuntimeError, AttributeError, sqlite3.Error):
        logger.debug("[Photos] the index could not be opened for the picture count", exc_info=True)
        return 0
    try:
        return photo_thumb_redo.pending(conn)
    finally:
        conn.close()


def scan_now(principal: Any) -> dict[str, Any]:
    """Scan now: Kib reads Photos' folders whose drives are awake, the way it always reads (it
    skips a drive that sleeps), and the others wait in its queue until their drive wakes anyway."""
    from backend.services.rag_engine import get_rag_engine
    from backend.services.rag_standby import is_backing_disk_in_standby
    from backend.settings import test_mode

    tops = roots(principal)
    rag = get_rag_engine()
    awake: list[str] = []
    asleep: list[str] = []
    for top in tops:
        (asleep if is_backing_disk_in_standby(top) else awake).append(top)
    for top in asleep:
        rag.enqueue_deferred_path(top, reason="disk_standby", priority=1)
    started = False
    if awake and not test_mode() and rag.get_config().get("enabled", True):
        res = rag.start_background_sync(paths=awake, respect_standby=True, force_wake=False)
        started = str(res.get("status") or "") != "already_running"
    return {"reading": awake, "waiting": asleep, "started": started}


def auto_add(path: str) -> bool:
    """Adds a folder photos arrive in (Phone uploads, an import's destination) to the folders
    Photos reads, once, when the household has that on. True when it was added now; a folder Kib
    was told to forget is never added, and one that could not be added is tried again later."""
    from backend.services import content_search, photo_settings

    norm = os.path.normpath(path)
    if content_search.excluded(norm):  # an administrator told Kib to forget it: never put back (FM-22)
        return False
    if not photo_settings.mark_added(norm):
        return False
    if _add(norm):
        return True
    photo_settings.unmark_added(norm)  # tried again on the next visit
    return False


def _add(path: str) -> bool:
    """Puts the folder on Kib's list as Kib's own settings do (a sleeping drive waits)."""
    from backend.services import content_search

    try:
        content_search.change_folder("add", path)
    except (content_search.FolderRefused, OSError, ValueError, RuntimeError):
        logger.info("[Photos] %s could not be added to the folders Photos reads", path, exc_info=True)
        return False
    return True
