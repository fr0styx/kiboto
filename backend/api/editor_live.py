"""Editing together in Editor (later-editor): the WebSocket of a file's room.

A person turns on Edit together in Editor; each file they open that they may change then joins its
room over this socket. The first message names the file; the person must hold a write scope and be
allowed to change that file, as for a save. Edits, cursors and selections pass through the room
(backend/services/editor_rooms.py); a save writes the room's text once, through the same steps as
PUT /api/fs/editor/save. A change made to the file by anything else is noticed and everyone is told,
so they can reload it or keep their version.

Opened with a single-use stream ticket (POST /api/auth/ticket), like the terminals.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.websockets import WebSocketDisconnect

from backend import page_key
from backend.api.editor import (
    SUPPORTED_ENCODINGS,
    WRITE_SCOPES,
    EditorSaveRequest,
    disk_mark,
    live_target,
    read_for,
    save_for,
)
from backend.auth import (
    AuthenticatedPrincipal,
    get_current_session,
    query_credential_allowed,
    session_cookie,
    validate_websocket_origin,
    websocket_held_back,
)
from backend.config import logger
from backend.fast_json import dumps as fast_dumps
from backend.logging_config import one_line
from backend.services import editor_rooms as rooms

router = APIRouter(tags=["Editor"])

WATCH_S = 3.0
RECHECK_S = 15.0
JOIN_S = 15.0
MAX_MESSAGE = 16 * 1024 * 1024  # a whole 2 MB file pasted at once, JSON-escaped
CLOSE_BAD = 4400
CLOSE_REFUSED = 4403
CLOSE_GONE = 4404
CLOSE_FULL = 4429
CLOSE_SLOW = 4408


async def _principal(websocket: WebSocket) -> Any:
    """The person behind the socket when they may change files; a (code, reason) to close with; or None."""
    query = query_credential_allowed(websocket.query_params.get("ticket") or "")
    ticket = query if query.startswith("zst_") else ""
    cookie = session_cookie(websocket.cookies) or ""
    token = ticket or cookie
    if not token:
        return None
    from_cookie = not ticket
    if not validate_websocket_origin(websocket, is_cookie_auth=from_cookie):
        return None
    if page_key.websocket_refused(token, from_cookie):
        return None
    sess = await asyncio.to_thread(get_current_session, token)
    if not sess:
        return None
    principal = AuthenticatedPrincipal(sess)
    if not principal.has_any_scope(*WRITE_SCOPES):
        return None
    held = await websocket_held_back(websocket, sess)
    if held:
        return held
    recheck_token = (str(sess.get("source_token") or "") or cookie) if ticket else cookie
    if hasattr(websocket, "state"):
        websocket.state.recheck_token = recheck_token
    return principal


async def _still_allowed(
    websocket: WebSocket, principal: AuthenticatedPrincipal
) -> tuple[AuthenticatedPrincipal, None] | tuple[None, tuple[int, str]]:
    """Re-verifies the underlying session and session_hold for an open socket."""
    token = getattr(getattr(websocket, "state", None), "recheck_token", "") or ""
    if not token:
        return principal, None
    sess = await asyncio.to_thread(get_current_session, token)
    if not sess:
        return None, (1008, "Session ended")
    current = AuthenticatedPrincipal(sess)
    if current.user_id != principal.user_id or not current.has_any_scope(*WRITE_SCOPES):
        return None, (CLOSE_REFUSED, "Unauthorized")
    held = await websocket_held_back(websocket, sess)
    if held:
        return None, held
    return current, None


def _sig(target: str) -> tuple[int, int] | None:
    try:
        st = os.stat(target, follow_symlinks=False)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


async def _watch(room: rooms.Room) -> None:
    """Notices a change to the file made outside the room (another program, a save from elsewhere)."""
    while True:
        await asyncio.sleep(WATCH_S)
        if room.saving or room.disk_changed:
            continue
        sig = await asyncio.to_thread(_sig, room.path)
        if sig == room.sig or room.saving:
            continue
        mark = await asyncio.to_thread(disk_mark, room.path)
        if room.saving:
            continue
        if mark is not None and mark[1] == room.etag:
            room.sig = mark[0]  # touched, not changed
            continue
        room.disk_changed = True
        _drop_slow(room, room.send({"t": "disk"}))


def _drop(room: rooms.Room, person: rooms.Person, code: int = CLOSE_SLOW, reason: str = "Fell behind") -> None:
    """Lets a person go: their socket is closed by its writer, which this wakes."""
    person.dropped = True
    person.close_code = code
    person.close_reason = reason
    room.people.pop(person.cid, None)
    with contextlib.suppress(asyncio.QueueFull):  # a full queue: the writer is busy and sees it next
        person.out.put_nowait(None)


def _drop_slow(room: rooms.Room, slow: list[rooms.Person]) -> None:
    for person in slow:
        _drop(room, person)
    if slow and room.people:
        room.send({"t": "people", "people": room.cards()})


async def _make_room(target: str, principal: AuthenticatedPrincipal) -> rooms.Room:
    res = await asyncio.to_thread(read_for, target, principal)
    room = rooms.room_for(target)
    if room is not None:
        return room  # someone else opened it meanwhile

    def make() -> rooms.Room:
        return rooms.Room(
            path=target,
            doc=rooms.to_bytes(res.content),
            etag=res.etag,
            eol=res.eol,
            encoding=res.encoding,
            sig=(res.mtime_ns, res.size),
        )

    return rooms.open_room(target, make)


def _shown_name(principal: AuthenticatedPrincipal) -> str:
    """The name the others see by the cursor: the person's display name, else their sign-in name."""
    from backend.users_db import get_user_by_id

    try:
        user = get_user_by_id(principal.user_id) if principal.user_id else None
    except (OSError, sqlite3.Error):  # a name is a nicety; the sign-in name will do
        user = None
    return str((user or {}).get("display_name") or principal.username or "?")[:60]


async def _join(websocket: WebSocket, principal: AuthenticatedPrincipal) -> tuple[rooms.Room, rooms.Person, list]:
    msg = json.loads(await asyncio.wait_for(websocket.receive_text(), JOIN_S))
    if not isinstance(msg, dict) or msg.get("t") != "join" or not isinstance(msg.get("path"), str):
        raise rooms.OpError("join first")
    ck = msg.get("ck")
    if not isinstance(ck, str) or not 8 <= len(ck) <= 64:
        raise rooms.OpError("bad client key")
    target = await asyncio.to_thread(live_target, msg["path"], principal)
    name = await asyncio.to_thread(_shown_name, principal)
    room = rooms.room_for(target) or await _make_room(target, principal)
    joined = False
    try:
        for old in [p for p in room.people.values() if p.user_id == principal.user_id and p.ck == ck]:
            _drop(room, old)  # the same tab again: its last socket is gone
        person = room.add(secrets.token_urlsafe(6), ck, principal.user_id, name)
        joined = True
    finally:
        if not joined:
            rooms.close_if_empty(room)
    if room.watcher is None:
        room.watcher = asyncio.create_task(_watch(room))
    first: list[dict[str, Any]] = []
    since = msg.get("rev")
    resumed = room.replay(person, since) if msg.get("room") == room.id and isinstance(since, int) else None
    if resumed is None:
        first.append(room.hello(person))
    else:
        first.extend(resumed)
        first.append(_resumed(room, person, msg.get("saved_rev")))
    return room, person, first


def _resumed(room: rooms.Room, person: rooms.Person, saved_rev: Any) -> dict[str, Any]:
    out = {"t": "resumed", "rev": room.rev, "me": person.cid, "people": room.cards(), "disk": room.disk_changed}
    if saved_rev != room.saved_rev:
        out.update(saved=rooms.to_text(room.saved), saved_rev=room.saved_rev, etag=room.etag)
    return out


async def _writer(websocket: WebSocket, person: rooms.Person) -> None:
    while True:
        msg = await person.out.get()
        if person.dropped or msg is None:
            break
        await websocket.send_text(fast_dumps(msg))
    if person.dropped:
        with contextlib.suppress(RuntimeError, OSError):  # already closed by the browser
            await websocket.close(code=person.close_code, reason=person.close_reason)


async def _recheck_loop(
    websocket: WebSocket, room: rooms.Room, person: rooms.Person, principal: AuthenticatedPrincipal
) -> None:
    while not person.dropped:
        await asyncio.sleep(RECHECK_S)
        if person.dropped:
            return
        _current, close_why = await _still_allowed(websocket, principal)
        if close_why is not None:
            _drop(room, person, code=close_why[0], reason=close_why[1])
            return


async def _save(room: rooms.Room, person: rooms.Person, principal: AuthenticatedPrincipal, msg: dict) -> None:
    if room.saving:
        rooms.tell(person, {"t": "err", "code": "busy"})
        return
    doc, rev = room.doc, room.rev
    force = msg.get("force") is True
    req = EditorSaveRequest.model_validate(
        {
            "path": room.path,
            "content": rooms.to_text(doc),
            "expected_etag": None if force else room.etag,
            "force": force,
            "eol": msg.get("eol") if msg.get("eol") in ("lf", "crlf") else room.eol,
            "encoding": msg.get("encoding") if msg.get("encoding") in SUPPORTED_ENCODINGS else room.encoding,
        }
    )
    room.saving = True
    try:
        res = await asyncio.to_thread(save_for, req, principal)
    except StarletteHTTPException as exc:
        code = getattr(exc, "error", "") or "save_failed"
        rooms.tell(person, {"t": "err", "code": code, "msg": str(exc.detail)})
        return
    finally:
        room.saving = False
    room.mark_saved(doc, rev, res.etag, (res.mtime_ns, res.size), res.eol, res.encoding)
    msg = {
        "t": "saved",
        "rev": rev,
        "etag": res.etag,
        "eol": res.eol,
        "encoding": res.encoding,
        "size": res.size,
        "mtime_ns": res.mtime_ns,
        "by": person.cid,
        "dirs": res.dirs,
    }
    if room.rev != rev:  # edits came in while it was written: say what was saved
        msg["saved"] = rooms.to_text(doc)
    _drop_slow(room, room.send(msg))


async def _reload(room: rooms.Room, person: rooms.Person, principal: AuthenticatedPrincipal) -> None:
    if room.saving:
        rooms.tell(person, {"t": "err", "code": "busy"})
        return
    room.saving = True
    try:
        res = await asyncio.to_thread(read_for, room.path, principal)
    except StarletteHTTPException as exc:
        rooms.tell(person, {"t": "err", "code": getattr(exc, "error", "") or "load_failed", "msg": str(exc.detail)})
        return
    finally:
        room.saving = False
    room.reset(rooms.to_bytes(res.content), res.etag, res.eol, res.encoding, (res.mtime_ns, res.size))
    slow: list[rooms.Person] = []
    for p in list(room.people.values()):
        msg = room.hello(p)
        msg.update(t="reset", by=person.cid)
        if not rooms.tell(p, msg):
            slow.append(p)
    _drop_slow(room, slow)


async def _handle(room: rooms.Room, person: rooms.Person, principal: AuthenticatedPrincipal, msg: Any) -> None:
    if not isinstance(msg, dict):
        raise rooms.OpError("bad message")
    kind = msg.get("t")
    if kind == "op":
        done = room.edit(person, msg.get("rev"), msg.get("op"), msg.get("seq"), msg.get("sel"))
        if done is None:
            return
        op, rev = done
        _drop_slow(room, [] if rooms.tell(person, {"t": "ack", "rev": rev}) else [person])
        _drop_slow(
            room, room.send({"t": "op", "rev": rev, "op": op, "cid": person.cid, "sel": list(person.sel)}, but=person)
        )
    elif kind == "sel":
        room.select(person, msg.get("rev"), msg.get("sel"))
        _drop_slow(room, room.send({"t": "sel", "cid": person.cid, "sel": list(person.sel)}, but=person))
    elif kind == "save":
        await _save(room, person, principal, msg)
    elif kind == "reload":
        await _reload(room, person, principal)
    else:
        raise rooms.OpError("unknown message")


@router.websocket("/fs/editor/live/ws")
async def editor_live_socket(websocket: WebSocket) -> None:
    """A file's room for editing together: edits, cursors, saves and changes made on disk."""
    principal = await _principal(websocket)
    if isinstance(principal, tuple):
        await websocket.accept()
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if not principal:
        await websocket.accept()
        await websocket.close(code=1008, reason="Unauthorized")
        return
    await websocket.accept()
    try:
        room, person, first = await _join(websocket, principal)
    except (rooms.OpError, ValueError, TimeoutError) as exc:
        full = str(exc) in ("room full", "too many rooms")
        await websocket.close(code=CLOSE_FULL if full else CLOSE_BAD, reason=one_line(exc)[:100])
        return
    except (HTTPException, StarletteHTTPException) as exc:
        refused = exc.status_code in (401, 403)
        await websocket.close(code=CLOSE_REFUSED if refused else CLOSE_GONE, reason=str(exc.detail)[:100])
        return
    except WebSocketDisconnect:
        return
    for msg in first:
        rooms.tell(person, msg)
    room.send({"t": "people", "people": room.cards()}, but=person)
    writer = asyncio.create_task(_writer(websocket, person))
    checker = asyncio.create_task(_recheck_loop(websocket, room, person, principal))
    try:
        while not person.dropped:
            text = await websocket.receive_text()
            if len(text) > MAX_MESSAGE:
                raise rooms.OpError("message too long")
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("t") in ("op", "save", "reload"):
                current, close_why = await _still_allowed(websocket, principal)
                if close_why is not None or current is None:
                    code, reason = close_why or (1008, "Session ended")
                    with contextlib.suppress(RuntimeError, OSError):
                        await websocket.close(code=code, reason=reason)
                    break
                principal = current
            await _handle(room, person, principal, parsed)
    except (rooms.OpError, ValueError) as exc:
        logger.info("[Editor] Live edit refused for %s: %s", one_line(principal.username), one_line(exc))
        with contextlib.suppress(RuntimeError, OSError):  # already closed by the browser
            await websocket.close(code=CLOSE_BAD, reason="resync")
    except (WebSocketDisconnect, RuntimeError) as exc:
        logger.debug("[Editor] Live edit socket of %s closed: %s", one_line(principal.username), type(exc).__name__)
    finally:
        checker.cancel()
        writer.cancel()
        if not rooms.leave(room, person):
            room.send({"t": "people", "people": room.cards()})
