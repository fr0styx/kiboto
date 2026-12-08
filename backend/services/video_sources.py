"""Where the Videos app's videos come from (the Library view, P1-1): the folders Kib reads, how many
videos each holds for this person, whether a read is running, waiting for a drive or failed, when
each was last read, and why there may be nothing yet.

Videos has no folder list of its own: it shows what Kib's index holds, and Kib reads the folders an
administrator ticked under Settings → Kib (the same list feeds Photos and search). An administrator
can change that list from Videos too, through the same routes Settings uses (/api/ai/folders,
/api/ai/index/sync), so there is one list and one reader, never two that disagree.

Nothing here wakes a drive: counts and dates come from the index (video_catalog), the reading state
from Kib's own progress and waiting list, and a drive's sleep from the non-waking standby check.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import video_catalog, video_library


def _engine() -> Any:
    from backend.services import rag_engine

    return rag_engine._RAG_ENGINE


def kib_config() -> dict[str, Any]:
    """Kib's settings as far as Videos needs them, without starting Kib when it isn't running."""
    engine = _engine()
    if engine is not None:
        try:
            return engine.get_config()
        except (OSError, ValueError, AttributeError):
            logger.debug("[Videos] Kib's settings could not be read", exc_info=True)
    from backend.fsutil import read_json
    from backend.services import rag_engine

    saved = read_json(rag_engine.RAG_CONFIG_PATH, {}) or {}
    return {"enabled": True, "watched_paths": [], "excluded_paths": [], **(saved if isinstance(saved, dict) else {})}


def _progress() -> dict[str, Any]:
    engine = _engine()
    try:
        return dict(engine.get_sync_progress()) if engine is not None else {}
    except (OSError, ValueError, AttributeError):
        logger.debug("[Videos] Kib's reading progress could not be read", exc_info=True)
        return {}


def _waiting() -> list[str]:
    """Folders Kib waits to read until their drive wakes."""
    engine = _engine()
    try:
        return [str(q.get("path") or "") for q in engine.get_deferred_queue()] if engine is not None else []
    except (sqlite3.Error, OSError, ValueError, AttributeError):  # its table may not exist yet: nothing waits
        logger.debug("[Videos] Kib's waiting list could not be read", exc_info=True)
        return []


def _inside(path: str, folder: str) -> bool:
    folder = folder.rstrip("/")
    return path == folder or path.startswith(folder + "/")


def _state(path: str, progress: dict[str, Any], waiting: list[str]) -> str:
    """reading, waiting (for its drive) or ok."""
    running = str(progress.get("state") or "").lower() == "running"
    targets = [str(t) for t in progress.get("target_paths") or []]
    if running and (
        _inside(str(progress.get("current_path") or ""), path)
        or any(_inside(t, path) or _inside(path, t) for t in targets)
    ):
        return "reading"
    if any(_inside(w, path) or _inside(path, w) for w in waiting) or video_library.asleep(path):
        return "waiting"
    return "ok"


def _folder(
    path: str, vis: list[dict], everything: list[dict], progress: dict, waiting: list[str], kinds: dict
) -> dict[str, Any]:
    mine = [e for e in vis if _inside(e["path"], path)]
    read = [e for e in everything if _inside(e["path"], path)]
    parent = path.rstrip("/").rsplit("/", 1)[0]
    return {
        "path": path,
        "name": path.rstrip("/").rsplit("/", 1)[-1] or path,
        "parent": parent.rsplit("/", 1)[-1] if parent else "",
        "count": len(mine),
        "state": _state(path, progress, waiting),
        "last_read": max((e.get("read") or 0 for e in read), default=0) or None,
        "errors": sum(1 for e in mine if not e.get("ok", True)),
        "kind": kinds.get(path.rstrip("/"), "auto"),
    }


def _why(cfg: dict[str, Any], watched: list[str], reading: bool, total: int) -> str:
    """Why there are no videos yet ("" when there are): kib_off, no_folders, reading, not_read, no_videos."""
    if total:
        return ""
    if not cfg.get("enabled", True):
        return "kib_off"
    if not watched:
        return "no_folders"
    if reading:
        return "reading"
    if not video_library.indexed():
        return "not_read"
    return "no_videos"


def library(readable: Callable[[str], bool], can_manage: bool) -> dict[str, Any]:
    """The Library view: Kib's folders the person may open with their videos and state, the folders
    Kib never reads, Kib's reading progress and the empty-state reason."""
    cfg = kib_config()
    watched = [str(p).rstrip("/") for p in cfg.get("watched_paths") or [] if str(p).strip()]
    excluded = [str(p).rstrip("/") for p in cfg.get("excluded_paths") or [] if str(p).strip()]
    if not can_manage:
        watched = [p for p in watched if readable(p)]
        excluded = [p for p in excluded if readable(p)]
    everything = [e for e in video_catalog.entries() if not e["left_out"]]
    vis = everything if can_manage else [e for e in everything if readable(e["path"])]
    progress, waiting, kinds = _progress(), _waiting(), video_catalog.folder_kinds()
    folders = [_folder(p, vis, everything, progress, waiting, kinds) for p in watched]
    reading = str(progress.get("state") or "").lower() == "running"
    current = str(progress.get("current_path") or "")
    return {
        "folders": folders,
        "excluded": excluded,
        "reading": {
            "active": reading,
            "files": int(progress.get("indexed_files") or 0),
            "waiting": len(waiting),
            # the folder being read, only when the person may open it
            "folder": next((f["name"] for f in folders if current and _inside(current, f["path"])), ""),
        },
        "kib": {"enabled": bool(cfg.get("enabled", True)), "indexed": video_library.indexed()},
        "total": len(vis),
        "why": _why(cfg, watched, reading, len(vis)),
        "kinds": kinds,
        "can_manage": can_manage,
    }


def status(readable: Callable[[str], bool], can_manage: bool, total: int) -> dict[str, Any]:
    """Home's library line: how many of Kib's folders feed this person's Videos, how many videos they
    have, the folders whose drive sleeps or that wait for it (their new videos appear when it wakes)
    and what Kib reads now. Read from Kib's settings and records and the non-waking sleep check."""
    cfg = kib_config()
    watched = [str(p).rstrip("/") for p in cfg.get("watched_paths") or [] if str(p).strip()]
    if not can_manage:
        watched = [p for p in watched if readable(p)]
    progress, waiting = _progress(), _waiting()
    asleep = [p for p in watched if any(_inside(w, p) for w in waiting) or video_library.asleep(p)]
    current = str(progress.get("current_path") or "")
    return {
        "folders": len(watched),
        "videos": total,
        "asleep": [p.rsplit("/", 1)[-1] or p for p in asleep],
        "reading": {
            "active": str(progress.get("state") or "").lower() == "running",
            "files": int(progress.get("indexed_files") or 0),
            # the folder being read, only when the person may see it
            "folder": next((p.rsplit("/", 1)[-1] for p in watched if current and _inside(current, p)), ""),
        },
    }


def why(readable: Callable[[str], bool], total: int) -> str:
    """The empty-state reason for the home ("" when the person has videos)."""
    if total:
        return ""
    cfg = kib_config()
    watched = [p for p in cfg.get("watched_paths") or [] if str(p).strip()]
    return _why(cfg, watched, str(_progress().get("state") or "").lower() == "running", total)
