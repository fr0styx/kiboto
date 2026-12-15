"""Files attached to a Calendar event (calcv-c): a reference to a file in Kiboto, never a copy of it
and never a share link.

    ev["files"] = [{"id", "path", "name", "by", "at"}]     at most MAX_FILES, in the order chosen

Attaching: the person picks a file in Kiboto's own picker (the places Files opens to them); the
server checks they may open it (path_access, their own rights) and that it is a file, before the
store's lock is taken (new_entry). An event changed by someone who can't open a file keeps it: the
editor sends what stays by id (merged).

Seeing: when an event is drawn, each person sees a file they may open with its folders (where) and
can open it; a file they may not open shows its name only, nothing else (owner, 15 Dec). Asked from
the words of the path and the person's grants alone (readable_by): no disk is read. Whether the file
is still there is asked only when the editor opens the event, and not on a sleeping drive (the API's
look). Opening it checks the person's rights again, on the server (the API's /files/{id}).

Phones (CalDAV): an event's files come as links to Kiboto that ask the person to sign in
(#/calendar/f<id>), in ATTACH lines and under the notes (phone_lines, with_lines); a file the phone's
person can't open is its name, no link. Never a pre-signed link. The lines under the notes are taken
off again when a phone sends the event back (without_lines), so they never become notes.

Files have no lasting id in Kiboto, so a file renamed or moved is "moved or deleted" here.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend import places
from backend.config import logger
from backend.services import path_access
from backend.services.calendar_store import CalendarError

MAX_FILES = 10
# what Files asks of a person to read a file (backend/api/files/browse.py): the same here
READ = ("shares:read", "storage:read", "system:view")
ID_RE = re.compile(r"^[0-9a-f]{16}$")
# where a link a phone shows leads: Kiboto's page, which asks to sign in, then opens the file
LINK = "/#/calendar/f"
HEADER = "alert.cal_dav_files"
HEADER_EN = "Files on Kiboto:"
NO_OPEN = "You can't open this file."
NOT_A_FILE = "Choose a file in Files."
TOO_MANY = f"At most {MAX_FILES} files on one event."


def may_read_files(principal: Any) -> bool:
    has = getattr(principal, "has_scope", None)
    return bool(has) and any(has(s) for s in READ)


def readable_by(principal: Any) -> Callable[[str], bool]:
    """Whether the person may open a path, from its words and their grants (no disk is read)."""
    if not may_read_files(principal):
        return lambda _path: False
    return path_access.indexed_path_checker(principal)


def new_entry(path: str, principal: Any) -> dict[str, Any]:
    """A file the person attaches: they may open it (their own rights) and it is a file inside Files'
    places, not one of Kiboto's own folders. Raises CalendarError. Reads the file's folder."""
    from backend.fsutil import is_protected, resolve_within

    raw = str(path or "").strip()
    if not raw.startswith("/") or "\x00" in raw:
        raise CalendarError(422, NOT_A_FILE, "calendar_bad_file")
    if not may_read_files(principal):
        raise CalendarError(403, NO_OPEN, "calendar_file_no_access")
    try:
        path_access.check_user_path_access(raw, principal)
    except HTTPException as e:
        raise CalendarError(403, NO_OPEN, "calendar_file_no_access") from e
    real = resolve_within(raw, path_access.ALLOWED_BROWSE_ROOTS)
    if not real or is_protected(real) or not os.path.isfile(real):
        raise CalendarError(422, NOT_A_FILE, "calendar_bad_file")
    name = os.path.basename(real)
    by = str(getattr(principal, "user_id", "") or "")
    return {"id": uuid.uuid4().hex[:16], "path": real, "name": name[:255], "by": by, "at": time.time()}


def merged(
    wanted: list[dict[str, Any]], had: list[dict[str, Any]] | None, made: dict[str, Any]
) -> list[dict[str, Any]]:
    """The event's files as the editor sent them: those it had, by id (a file someone else may not
    open stays when they save), and the new ones, by path (made: path -> new_entry). Each file once."""
    known = {str(f.get("id")): f for f in had or []}
    out: list[dict[str, Any]] = []
    for w in wanted:
        fid = str(w.get("id") or "")
        found = known.get(fid) if fid else made.get(str(w.get("path") or ""))
        if found is None:
            raise CalendarError(422, "That file is not on this event.", "calendar_bad_file")
        if all(f["id"] != found["id"] and f["path"] != found["path"] for f in out):
            out.append(dict(found))
    if len(out) > MAX_FILES:
        raise CalendarError(422, TOO_MANY, "calendar_too_many_files")
    return out


def where(path: str, username: str) -> dict[str, Any]:
    """The folders a file is in as Files names them: its shared folder and the folders below, or
    the person's own folder (mine). From the words and the known shared folders: no disk is read."""
    folder = os.path.dirname(path)
    for home in places.homes_roots(resolve=False):
        top = home.rstrip("/") + "/"
        if folder.startswith(top):
            parts = folder[len(top) :].split("/")
            if parts[0].casefold() == (username or "").casefold():
                return {"folders": [p for p in parts[1:] if p], "mine": True}
            return {"folders": parts, "mine": False}  # another's own folder (an administrator's look)
    try:
        from backend.services.share_access import known_shares

        shares = sorted(known_shares(), key=lambda s: -len(str(s.get("path") or "")))
    except (OSError, ValueError) as e:
        logger.debug("[Calendar] the shared folders could not be read: %s", e)
        shares = []
    for share in shares:
        top = os.path.normpath(str(share.get("path") or "")).rstrip("/")
        if top and (folder == top or folder.startswith(top + "/")):
            below = [p for p in folder[len(top) :].split("/") if p]
            return {"folders": [str(share.get("name") or ""), *below], "mine": False}
    for root in path_access.ALLOWED_BROWSE_ROOTS:
        top = os.path.normpath(str(root)).rstrip("/")
        if folder.startswith(top + "/"):
            return {"folders": folder[len(top) + 1 :].split("/"), "mine": False}
    return {"folders": [], "mine": False}


def view(
    files: list[dict[str, Any]] | None, principal: Any, look: Callable[[str], str] | None = None
) -> list[dict[str, Any]]:
    """An event's files as this person sees them: a file they may open with its folders and state
    (look(path): ok, gone or asleep; ok without one), one they may not with its name only."""
    can = readable_by(principal)
    username = str(getattr(principal, "username", "") or "")
    out = []
    for f in files or []:
        item: dict[str, Any] = {"id": f.get("id"), "name": f.get("name", "")}
        if not can(str(f.get("path") or "")):
            out.append({**item, "can_open": False})
            continue
        item.update(where(str(f["path"]), username), can_open=True)
        item["state"] = look(str(f["path"])) if look else "ok"
        out.append(item)
    return out


def find(store: dict[str, Any], file_id: str, sees: Callable[[dict[str, Any]], bool]) -> dict[str, Any] | None:
    """The file of an event the person sees, by its id; None when there is none."""
    if not ID_RE.match(file_id or ""):
        return None
    for ev in store.get("events", []):
        for f in ev.get("files") or []:
            if f.get("id") == file_id and sees(ev):
                return f
    return None


# --- phones (CalDAV) ------------------------------------------------------------------------------


def phone_lines(files: list[dict[str, Any]] | None, can: Callable[[str], bool], base: str) -> list[tuple[str, str]]:
    """(name, link) of each file for a phone: the link asks the person to sign in to Kiboto; a file
    they may not open has no link."""
    out = []
    for f in files or []:
        ok = can(str(f.get("path") or ""))
        out.append((str(f.get("name") or ""), f"{base.rstrip('/')}{LINK}{f.get('id')}" if ok else ""))
    return out


def with_lines(notes: str, lines: list[tuple[str, str]], header: str) -> str:
    """The notes with the files under them, as a phone shows them."""
    if not lines:
        return notes
    block = "\n".join([header, *(f"{name}: {link}" if link else name for name, link in lines)])
    return f"{notes}\n\n{block}" if notes else block


def _headers() -> set[str]:
    from backend import i18n

    return {i18n.t(HEADER, HEADER_EN, lang=lang).strip() for lang in i18n.LANGS} | {HEADER_EN}


def without_lines(text: str, before: dict[str, Any] | None) -> str:
    """A phone's notes without the files Kiboto put under them (with_lines), when every line under
    the heading is one of them; else as they came (the person wrote there)."""
    files = (before or {}).get("files") or []
    if not files or not text:
        return text
    names = {str(f.get("name") or "") for f in files}
    lines = text.split("\n")
    heads = _headers()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip() in heads:
            rest = [line.strip() for line in lines[i + 1 :] if line.strip()]
            if all(LINK in line or line in names for line in rest):
                return "\n".join(lines[:i]).rstrip()
            break
    return text
