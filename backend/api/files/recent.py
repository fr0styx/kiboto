"""A person's recent files in the File Explorer (FM-1): what they themselves opened, uploaded,
changed, moved or made, newest first.

The changes come from the file activity log (FEAT-12), only the person's own entries. What they
opened is kept in memory only, per person and briefly (the last 100 files): it is not written to
the activity log, which administrators can read. The list is checked against what the person may
open now by their grants alone: no disk is touched, so a sleeping one stays asleep."""

import collections
import os
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import path_access

router = APIRouter()
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))

OPENED_PER_PERSON = 100
OPENED_PEOPLE = 500
_OPENED: "collections.OrderedDict[str, collections.deque[tuple[float, str]]]" = collections.OrderedDict()
_OPENED_LOCK = threading.Lock()

# the activity log's actions as the recent list says them; None: the path is gone from there
_ACTIONS: dict[str, str | None] = {
    "upload": "uploaded",
    "rename": "moved",
    "move": "moved",
    "copy": "created",
    "mkdir": "created",
    "new_file": "created",
    "archive": "created",
    "extract": "created",
    "restore": "changed",
    "delete": None,
    "delete_permanent": None,
}
# whether the item is a folder, where the action says so; a move or copy does not
_FOLDER: dict[str, bool] = {"mkdir": True, "extract": True, "upload": False, "new_file": False, "archive": False}


class OpenedRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)


def _who(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def note_opened(username: str, path: str) -> None:
    if not username:
        return
    with _OPENED_LOCK:
        seen = _OPENED.pop(username, None) or collections.deque(maxlen=OPENED_PER_PERSON)
        seen.append((time.time(), path))
        _OPENED[username] = seen
        while len(_OPENED) > OPENED_PEOPLE:
            _OPENED.popitem(last=False)


def _where(row: dict[str, Any]) -> str:
    """Where the item is after this change: a new name, or the folder it went to."""
    action, path, target = row.get("action"), row.get("path") or "", row.get("target") or ""
    if action == "rename":
        return target or path
    if action in ("move", "copy") and target:
        return os.path.join(target, os.path.basename(path.rstrip("/")))
    if action == "extract" and target:
        return target
    return path


def _events(username: str, limit: int) -> list[tuple[float, str, str | None, str, bool | None]]:
    """(when, the item's path now, what was done, the path it left, whether it is a folder) newest
    first; None where the action does not say."""
    from backend.services import file_activity

    out: list[tuple[float, str, str | None, str, bool | None]] = []
    for row in file_activity.for_user(username, limit=limit):
        action = str(row.get("action") or "")
        if action not in _ACTIONS:
            continue
        left = (row.get("path") or "") if action in ("rename", "move") else ""
        out.append((float(row.get("ts") or 0), _where(row), _ACTIONS[action], left, _FOLDER.get(action)))
    with _OPENED_LOCK:
        opened = list(_OPENED.get(username) or [])
    out += [(ts, path, "opened", "", False) for ts, path in opened]
    out.sort(key=lambda e: e[0], reverse=True)
    return out


def _lengths(paths: list[str], username: str) -> dict[str, float]:
    """Each video's length in seconds where Kiboto already knows it (filescv-f): kept by Kib's
    indexer for this very file (video_sizes, still the size and time the index holds), else the
    length the player gave for the person's own place in it. No file is opened, no drive wakes; a
    video known neither way has no length."""
    from backend.services import video_library, video_sizes, watch_progress

    videos = [p for p in paths if video_library.is_video(p)]
    if not videos:
        return {}
    out: dict[str, float] = {}
    kept = video_sizes.kept_for(videos)
    facts = video_library.index_facts(list(kept)) if kept else {}
    for path, (size, mtime_ns, secs) in kept.items():
        if secs > 0 and facts.get(path) == (size, mtime_ns):
            out[path] = secs
    rest = {p for p in videos if p not in out}
    if rest and username:
        for place in watch_progress.places(username):
            if place["path"] in rest and float(place.get("duration") or 0) > 0:
                out.setdefault(place["path"], float(place["duration"]))
    return out


def recent_for(principal: AuthenticatedPrincipal, limit: int) -> list[dict[str, Any]]:
    readable = path_access.indexed_path_checker(principal)
    writable = path_access.indexed_path_checker(principal, write=True)
    items: list[dict[str, Any]] = []
    gone: set[str] = set()
    for ts, path, action, left, folder in _events(_who(principal), limit * 6):
        if left:
            gone.add(left)  # what it was before the move is not recent any more
        if not path or path in gone:
            continue
        gone.add(path)  # the newest entry for a path stands for it
        if action is None or not readable(path):
            continue
        item: dict[str, Any] = {"path": path, "name": os.path.basename(path.rstrip("/")), "action": action, "ts": ts}
        if folder is not None:
            item["is_dir"] = folder
        # what the selection bar may offer for it (filescv-f), by the person's grants alone
        item["can_write"] = bool(writable(path))
        items.append(item)
        if len(items) >= limit:
            break
    lengths = _lengths([i["path"] for i in items if not i.get("is_dir")], _who(principal))
    for item in items:
        if item["path"] in lengths:
            item["secs"] = round(lengths[item["path"]], 1)
    return items


@router.get("/fs/recent", dependencies=[READ])
def fs_recent(
    limit: int = Query(50, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The person's own recent files, newest first: opened, uploaded, changed, moved or created.
    Only what they may still open; a file deleted since is left out. `is_dir` is given where the
    action says whether the item is a folder (a move or copy does not); `can_write` whether the
    person may change it (their grants, no disk); `secs` a video's length where Kiboto already
    knows it (never read from the file)."""
    return {"items": recent_for(principal, limit)}


@router.post("/fs/recent", dependencies=[READ])
def fs_note_opened(req: OpenedRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The page says a file was opened (in a viewer, the player or an editor), for the recent list.
    Kept in memory for this person only."""
    path_access.check_user_path_access(req.path, principal)
    note_opened(_who(principal), os.path.normpath(req.path))
    return {"status": "ok"}
