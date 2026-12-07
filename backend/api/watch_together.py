"""Watch together: the host's routes (`router`, under /api/watch) and the guests' (`public_router`,
under /watch, beside their page). A guest's cookie is limited to /watch and its routes read only the
session's film, its subtitles and its channel (backend/services/watch_together.py)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend import rate_limit
from backend.auth import AuthenticatedPrincipal, get_current_principal, is_person_session, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import watch_page
from backend.services import watch_together as wt

router = APIRouter(prefix="/watch", tags=["Files"])
public_router = APIRouter(prefix=wt.PATH, include_in_schema=False)
READ_SCOPES = ("shares:read", "storage:read", "system:view")
# starting or running a session shares a film with whoever has the link: the same scopes as making a share link
WRITE_SCOPES = ("files:write", "shares:user_write", "storage:admin")
NO_HOST_ROLES = wt.NO_HOST_ROLES  # like album links: kids and guests don't open things to people with a link
SessionId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
PersonId = Annotated[str, Path(pattern=r"^g[0-9a-f]{8}$")]
JOIN_FAILS, JOIN_TRIES, CHATS, CONTROLS, READS = (10, 600.0), (30, 600.0), (8, 20.0), (40, 60.0), (2400, 60.0)
PAGE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


class WatchStart(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)


class WatchSettings(BaseModel):
    shared: bool | None = None  # an older page's "share control": only false is accepted (guests watch only)
    outside: bool | None = None


class WatchControl(BaseModel):
    action: str = Field(..., pattern="^(play|pause|seek|tick)$")
    position: float | None = Field(None, ge=0, le=7 * 24 * 3600)


class WatchChat(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class WatchJoin(BaseModel):
    token: str = Field(..., max_length=128)
    name: str = Field("", max_length=200)


def _refusal(e: wt.Refused) -> ApiError:
    return ApiError(e.status, str(e), e.why)


def _film(path: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """The film's name, length and subtitles (text ones only: the guests' page shows WebVTT)."""
    from backend.api.files.media_player import readable_file
    from backend.services import media_info, media_sidecars, thumbs

    target = readable_file(path, principal)
    if thumbs.kind(target) != "video":
        raise ApiError(415, "Only a video can be watched together.", "not_video")
    info = media_info.probe(target) or {}
    subs = [
        {
            "label": s.get("label") or s.get("language") or os.path.basename(s["path"]),
            "language": s.get("language", ""),
            "path": s["path"],
            "stream": None,
        }
        for s in media_sidecars.sidecar_subtitles(target)
    ]
    subs += [
        {
            "label": s.get("title") or s.get("language") or f"#{s['index']}",
            "language": s.get("language", ""),
            "path": path,
            "stream": s["index"],
        }
        for s in info.get("subtitle_streams") or []
        if s.get("kind") == "text"
    ]
    for n, s in enumerate(subs):
        s["n"] = n
    return {"name": os.path.basename(target), "duration": info.get("duration") or 0, "subs": subs}


def _mine(sid: str, principal: AuthenticatedPrincipal) -> wt.Session:
    try:
        session = wt.get(sid, principal.user_id)
    except wt.Refused as e:
        raise _refusal(e) from e
    wt.host_seen(session)
    return session


def _host_view(session: wt.Session) -> dict[str, Any]:
    base = wt.outside_base() if session.outside else ""
    return wt.host_view(session, f"{base}{wt.PATH}/#{session.token}" if base else "")


def _web_port() -> int:
    from backend import settings

    return int(settings.current("port") or 8082)


# ---- the host --------------------------------------------------------------------------------


@router.post("/sessions", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def start_watch_session(
    req: WatchStart, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts watching a film together: the answer has the link to send (`link`, `/watch/#zwt_…`)."""
    if not principal.user_id or not is_person_session(principal):  # not a token, nor a ticket (OS9-10)
        raise ApiError(403, "Watch together is started from the player.", "forbidden")
    if principal.role_id in NO_HOST_ROLES:
        raise ApiError(403, "Kids and guests can't start Watch together.", "watch_role")
    film = _film(req.path, principal)
    try:
        session = wt.start(req.path, film, principal)
    except wt.Refused as e:
        raise _refusal(e) from e
    return _host_view(session)


@router.get("/sessions", dependencies=[Depends(require_scope(*READ_SCOPES))])
def list_watch_sessions(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The sessions this person hosts."""
    wt.sweep()
    return {"sessions": [_host_view(s) for s in wt.hosted_by(principal.user_id)], "max_hours": wt.MAX_SECS // 3600}


@router.get("/sessions/{sid}", dependencies=[Depends(require_scope(*READ_SCOPES))])
def get_watch_session(sid: SessionId, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict:
    """One session the person hosts: people, chat, play state, the link and the outside switch."""
    return _host_view(_mine(sid, principal))


@router.put("/sessions/{sid}", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def put_watch_session(
    sid: SessionId,
    req: WatchSettings,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lets people outside join, through Tailscale Funnel (admins only, confirmed first: 428 until
    then). Funnel's missing steps come back in `funnel`. Guests watch only: control is never shared
    (`shared: true` from an older page is refused with 400 control_not_shared)."""
    session = _mine(sid, principal)
    out: dict[str, Any] = {}
    if req.shared:
        raise ApiError(400, "Guests watch only: only the host pauses and seeks.", "control_not_shared")
    if req.outside is not None and req.outside != session.outside:
        if req.outside:
            if not principal.has_scope("system:config"):
                raise ApiError(403, "Only an admin can let people outside join.", "forbidden")
            confirm_or_raise(request, principal, "watch.outside", session.name)
        out = wt.set_outside(session, req.outside, _web_port(), principal.username)
    return {**_host_view(session), "result": out}


@router.post("/sessions/{sid}/control", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def watch_control(
    sid: SessionId, req: WatchControl, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The host's play, pause and seek, and `tick` (where the host's player is) every few seconds."""
    session = _mine(sid, principal)
    return {"state": wt.control(session, session.people["host"], req.action, req.position)}


@router.post("/sessions/{sid}/chat", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def watch_host_chat(
    sid: SessionId, req: WatchChat, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Says something in the session's chat (kept in memory while the session runs)."""
    session = _mine(sid, principal)
    try:
        return {"message": wt.chat(session, session.people["host"], req.text)}
    except wt.Refused as e:
        raise _refusal(e) from e


@router.post("/sessions/{sid}/link", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def watch_new_link(sid: SessionId, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict:
    """A new link: the old one stops working; people already watching stay."""
    session = _mine(sid, principal)
    wt.new_link(session, principal.username)
    return _host_view(session)


@router.delete("/sessions/{sid}/people/{pid}", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def watch_remove_person(
    sid: SessionId, pid: PersonId, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Removes someone: their page stops at once and their browser can't join again with the link."""
    if not wt.remove(_mine(sid, principal), pid, principal.username):
        raise ApiError(404, "That person has already left.", "not_found")
    return {"status": "ok"}


@router.delete("/sessions/{sid}", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def end_watch_session(sid: SessionId, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict:
    """Ends the session for everyone; its link stops working."""
    _mine(sid, principal)
    wt.end(sid, "host", principal.username)
    return {"status": "ok"}


@router.get("/sessions/{sid}/events", dependencies=[Depends(require_scope(*READ_SCOPES))])
async def watch_host_events(
    sid: SessionId, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> StreamingResponse:
    """The session's channel (Server-Sent Events): play state, people, chat, settings, the end."""
    session = await asyncio.to_thread(_mine, sid, principal)
    return _events(request, session, session.people["host"])


# ---- the channel -----------------------------------------------------------------------------


def _events(request: Request, session: wt.Session, person: wt.Person) -> StreamingResponse:
    async def stream():
        queue = wt.listen(session, person)
        try:
            yield f"event: hello\ndata: {json.dumps(wt.view(session, person))}\n\n"
            while not await request.is_disconnected():
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    person.seen = time.time()
                    if person.host:
                        wt.host_seen(session)
                    yield f"event: ping\ndata: {json.dumps({'now': time.time()})}\n\n"
                    continue
                yield f"event: {msg['type']}\ndata: {json.dumps(msg)}\n\n"
                if msg["type"] in ("ended", "removed"):
                    return
        finally:
            wt.stop_listening(session, person, queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


# ---- the guests ------------------------------------------------------------------------------


def _ip(request: Request) -> str:
    """The visitor: through Funnel, the address Funnel says it came from."""
    from backend.auth import client_ip
    from backend.services import app_gate

    peer = request.client.host if request.client else ""
    if request.headers.get("tailscale-funnel-request") and peer in ("127.0.0.1", "::1"):
        return app_gate.client_ip(request.headers, peer)
    return client_ip(request)


def _home(request: Request) -> bool:
    from backend.services.console_shares import request_from_home

    return request_from_home(request, _ip(request))


def _refuse(e: wt.Refused) -> JSONResponse:
    return JSONResponse({"detail": str(e), "why": e.why}, status_code=e.status, headers={"Cache-Control": "no-store"})


def _slow_down(key: str, limit: tuple[int, float]) -> None:
    wait = rate_limit.hit(key, *limit)
    if wait:
        raise wt.Refused("wait", f"Too many requests. Try again in {wait} seconds.", 429)


def _guest(request: Request, write: bool = False) -> tuple[wt.Session, wt.Person]:
    from backend.auth import same_origin

    if write and not same_origin(request):
        raise wt.Refused("cross_site", "Cross-site request blocked.")
    _slow_down(f"watch-read:{_ip(request)}", READS)
    return wt.guest(request.cookies.get(wt.COOKIE, ""), _home(request))


@public_router.get("/", include_in_schema=False)
def watch_page_html() -> Response:
    """The guests' page (its own small page, not the desktop)."""
    text = watch_page.page()
    if text is None:
        return Response("Not found.", status_code=404, media_type="text/plain")
    return HTMLResponse(
        text,
        headers={"Cache-Control": "no-cache", "Content-Security-Policy": PAGE_CSP, "Referrer-Policy": "no-referrer"},
    )


@public_router.get("/assets/{name}", include_in_schema=False)
def watch_page_asset(name: str, request: Request) -> Response:
    """Only the scripts the guests' page loads."""
    try:
        _slow_down(f"watch-read:{_ip(request)}", READS)
    except wt.Refused as e:
        return _refuse(e)
    path = watch_page.asset(name)
    if path is None:
        return Response("Not found.", status_code=404, media_type="text/plain")
    media = "text/css" if name.endswith(".css") else "text/javascript"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@public_router.post("/api/join")
def watch_join(req: WatchJoin, request: Request) -> JSONResponse:
    """Joins with the link's token and a name; the answer sets a cookie limited to /watch."""
    from backend.auth import request_is_https, same_origin

    ip = _ip(request)
    try:
        if not same_origin(request):
            raise wt.Refused("cross_site", "Cross-site request blocked.")
        if rate_limit.waiting(f"watch-fail:{ip}", *JOIN_FAILS):
            raise wt.Refused("wait", "Too many tries. Try again in a few minutes.", 429)
        _slow_down(f"watch-join:{ip}", JOIN_TRIES)
        where = {"ip": ip, "agent": request.headers.get("user-agent", ""), "home": _home(request)}
        session, person, cookie = wt.join(req.token, req.name, request.cookies.get(wt.COOKIE, ""), where)
    except wt.Refused as e:
        if e.why == "unknown":
            rate_limit.hit(f"watch-fail:{ip}", *JOIN_FAILS)
        return _refuse(e)
    resp = JSONResponse(wt.view(session, person), headers={"Cache-Control": "no-store"})
    resp.set_cookie(
        wt.COOKIE,
        cookie,
        max_age=max(1, int(session.expires - time.time())),
        path=wt.PATH,
        httponly=True,
        secure=request_is_https(request) or bool(request.headers.get("tailscale-funnel-request")),
        samesite="strict",
    )
    return resp


@public_router.get("/api/state")
def watch_guest_state(request: Request) -> JSONResponse:
    try:
        session, person = _guest(request)
    except wt.Refused as e:
        return _refuse(e)
    return JSONResponse(wt.view(session, person), headers={"Cache-Control": "no-store"})


@public_router.post("/api/ping")
def watch_ping(request: Request) -> JSONResponse:
    """The server's clock, for the page to work out how far its own clock is off."""
    try:
        _guest(request, write=True)
    except wt.Refused as e:
        return _refuse(e)
    return JSONResponse({"now": time.time()}, headers={"Cache-Control": "no-store"})


@public_router.get("/api/events")
async def watch_guest_events(request: Request) -> Response:
    try:
        session, person = await asyncio.to_thread(_guest, request)
    except wt.Refused as e:
        return _refuse(e)
    return _events(request, session, person)


@public_router.post("/api/control")
def watch_guest_control(req: WatchControl, request: Request) -> JSONResponse:
    """Always refused (403 not_allowed): guests watch only. Kept so an older page hears why."""
    try:
        session, person = _guest(request, write=True)
        _slow_down(f"watch-control:{person.id}", CONTROLS)
        return JSONResponse({"state": wt.control(session, person, req.action, req.position)})
    except wt.Refused as e:
        return _refuse(e)


@public_router.post("/api/chat")
def watch_guest_chat(req: WatchChat, request: Request) -> JSONResponse:
    try:
        session, person = _guest(request, write=True)
        _slow_down(f"watch-chat:{person.id}", CHATS)
        return JSONResponse({"message": wt.chat(session, person, req.text)})
    except wt.Refused as e:
        return _refuse(e)


@public_router.post("/api/leave")
def watch_leave(request: Request) -> JSONResponse:
    try:
        session, person = _guest(request, write=True)
    except wt.Refused as e:
        return _refuse(e)
    wt.leave(session, person)
    resp = JSONResponse({"status": "ok"})
    resp.delete_cookie(wt.COOKIE, path=wt.PATH)
    return resp


@public_router.get("/api/stream")
def watch_stream(request: Request) -> Response:
    """The film as it is, in byte ranges (the same answer as /api/fs/stream, for this one file)."""
    from backend.api.files.preview import fs_stream

    try:
        session, _person = _guest(request)
    except wt.Refused as e:
        return _refuse(e)
    return fs_stream(session.path, request, principal=session.principal)


@public_router.get("/api/compat")
def watch_compat(request: Request, start: float = 0.0) -> Response:
    """The film converted while it plays (H.264 and AAC), from `start`, for a browser that can't play it.
    The host and guests of a session share one conversion slot: while one of them has it, a guest is
    told (409 convert_taken), so a session never holds both of the machine's slots."""
    from backend.api.files.preview import compat_response, video_target
    from backend.services import video_compat

    try:
        session, person = _guest(request)
        target = video_target(session.path, session.principal)
        viewer = f"{(session.principal.username or '').lower()}|watch-{session.id}-{person.id}"
        try:
            opts = video_compat.options(video_compat.FULL)
            return compat_response(target, start, opts, viewer, f"watch-{session.id}")
        except video_compat.Taken:
            raise wt.Refused("convert_taken", "Someone else in this session is using its conversion.", 409) from None
    except wt.Refused as e:
        return _refuse(e)


@public_router.get("/api/subs/{n}")
def watch_subtitles(request: Request, n: int, offset: float = 0.0) -> Response:
    """One of the film's subtitles as WebVTT (by its number in the session's list)."""
    from backend.api.files.media_player import fs_subtitles

    try:
        session, _person = _guest(request)
    except wt.Refused as e:
        return _refuse(e)
    sub = next((s for s in session.subs if s["n"] == n), None)
    if sub is None:
        return Response("Not found.", status_code=404, media_type="text/plain")
    return fs_subtitles(
        sub["path"], stream=sub["stream"], offset=offset, raw=0, saved=None, principal=session.principal
    )
