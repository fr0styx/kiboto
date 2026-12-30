"""The Cameras window (mkt-n): the catalog's Frigate app's cameras, live, and what it saw lately.
Administrators see every camera; anyone else only the cameras an administrator picked them for.
Every picture, list and event checks who asks, camera by camera; Frigate itself is never reached
from the page. See backend/services/cameras.py."""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import io
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import iterate_in_threadpool
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import WebSocketException

from backend import page_key
from backend.auth import (
    AuthenticatedPrincipal,
    get_current_principal,
    get_current_session,
    query_credential_allowed,
    refuse_unless_person,
    require_scope,
    session_cookie,
    validate_websocket_origin,
    websocket_held_back,
)
from backend.services import cameras as cams

READ_SCOPES = ("shares:read", "storage:read", "system:view")
WS_OPEN_TIMEOUT_S = 8.0
WS_MAX_SIZE = 4 * 1024 * 1024
WS_CLIENT_MAX_BYTES = 64 * 1024  # go2rtc control frames from browser stay well under 64 KiB
# Test hook: tests may replace this with an async context manager factory to avoid real network sockets.
WS_CONNECT: Callable[..., Any] | None = None

router = APIRouter(prefix="/cameras", tags=["Cameras"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
ADMIN = [Depends(require_scope("system:config"))]
NO_KEEP = {"Cache-Control": "private, no-store"}  # a camera's picture is never kept by a browser or proxy


class CamerasOut(BaseModel):
    installed: bool
    running: bool
    cameras: list[str] = Field([], description="Frigate's cameras that are switched on")
    problem: str = ""
    admin: bool = False


class CameraEventOut(BaseModel):
    id: str
    camera: str
    label: str
    start: float
    end: float | None = None
    score: float = Field(description="How sure Frigate was, 0 to 1")
    zones: list[str] = []


class CameraEventsOut(BaseModel):
    events: list[CameraEventOut]


class CameraViewerOut(BaseModel):
    username: str
    display_name: str = ""
    admin: bool = Field(description="An administrator, who always sees every camera")
    kid_or_guest: bool = False
    cameras: list[str] = Field(description="The cameras an administrator picked this person for")


class CameraViewersOut(BaseModel):
    cameras: list[str] = Field(description="Frigate's cameras, and any camera someone was picked for")
    people: list[CameraViewerOut]


class CameraViewersIn(BaseModel):
    picks: dict[str, list[str]] = Field(
        max_length=200, description="Per camera, the people who see it besides the administrators"
    )


class CameraWebRtcIn(BaseModel):
    sdp: str = Field(..., min_length=1, max_length=65536, description="WebRTC SDP offer")


class CameraWebRtcOut(BaseModel):
    sdp: str = Field(..., description="WebRTC SDP answer")


class CameraSnoozeIn(BaseModel):
    camera: str = Field(..., min_length=1, max_length=64)
    duration: Literal["off", "30m", "2h", "tomorrow"]


class CameraSnoozeOut(BaseModel):
    snooze: dict[str, float] = Field(
        default_factory=dict, description="Active per-camera alert snooze expiry timestamps"
    )


def _seer(principal: AuthenticatedPrincipal) -> set[str] | None:
    """403 unless this person sees a camera; the cameras they see (None: every one, administrators)."""
    refuse_unless_person(principal)
    seen = cams.allowed(principal.username or "", principal.role_id or "", principal.scopes)
    if seen is not None and not seen:
        raise HTTPException(403, "An administrator chooses who sees each camera.")
    return seen


def _refused(e: Exception) -> HTTPException:
    if isinstance(e, ValueError):
        return HTTPException(400, str(e))
    if isinstance(e, cams.NotFound):
        return HTTPException(404, str(e))
    return HTTPException(502, str(e))


@router.get("", response_model=CamerasOut, dependencies=[READ])
async def cameras_state(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Whether Frigate is installed and running, and its cameras"""
    seen = _seer(principal)
    out = await asyncio.to_thread(cams.status)
    if seen is not None:
        out["cameras"] = [c for c in out["cameras"] if c in seen]
        out["problem"] = ""  # Docker's or Frigate's words are for administrators
    return {**out, "admin": seen is None}


@router.get("/events", response_model=CameraEventsOut, dependencies=[READ])
async def cameras_events(
    label: Literal["", "person", "car", "dog", "cat", "bicycle", "motorcycle", "bird"] = "",
    camera: str = Query("", max_length=64),
    day: str = Query("", max_length=10),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """What Frigate saw lately (or on a selected UTC day YYYY-MM-DD), newest first."""
    seen = _seer(principal)
    try:
        return {"events": await asyncio.to_thread(cams.events, label, camera, seen, day)}
    except (ValueError, cams.CamerasError) as e:
        raise _refused(e) from e


EVENT_THUMB_CACHE = "private, max-age=86400"
EVENT_MEDIA_CACHE = "private, max-age=300"


def _to_webp_if_smaller(body: bytes, kind: str) -> tuple[bytes, str]:
    """Re-encodes a live camera JPEG frame as WebP (q=78) when the browser accepts image/webp."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(body)) as img:
            out = io.BytesIO()
            img.convert("RGB").save(out, format="WEBP", quality=78, method=4)
            webp = out.getvalue()
            if webp and len(webp) < len(body):
                return webp, "image/webp"
    except (OSError, ValueError, ImportError):
        return body, kind
    return body, kind


def _picture(got: tuple[bytes, str], headers: dict[str, str] | None = None) -> Response:
    body, kind = got
    return Response(content=body, media_type=kind, headers=headers or NO_KEEP)


@router.get(
    "/live/{camera}", dependencies=[READ], response_class=Response, responses={200: {"content": {"image/jpeg": {}}}}
)
async def camera_live(
    camera: str,
    request: Request,
    h: int = Query(360, ge=120, le=1080),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """The camera's newest picture, for the live view (the window asks again every few seconds).
    Transcodes to WebP when the browser advertises `Accept: image/webp`."""
    seen = _seer(principal)
    if seen is not None and camera not in seen:
        raise HTTPException(403, "An administrator chooses who sees each camera.")
    want_webp = "image/webp" in (request.headers.get("accept") or "").lower()
    try:
        body, kind = await asyncio.to_thread(cams.latest, camera, h)
        if want_webp and kind in ("image/jpeg", "image/png"):
            body, kind = await asyncio.to_thread(_to_webp_if_smaller, body, kind)
        return _picture((body, kind), headers={**NO_KEEP, "Vary": "Accept"})
    except cams.CamerasError as e:
        raise _refused(e) from e


@router.get(
    "/events/{event_id}/thumbnail",
    dependencies=[READ],
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def camera_event_thumbnail(
    event_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """An event's immutable small picture, cached privately for 24h with ETag / 304 support."""
    seen = _seer(principal)
    try:
        body, kind = await asyncio.to_thread(cams.thumbnail, event_id, seen)
    except cams.CamerasError as e:
        raise _refused(e) from e
    etag = f'"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'
    headers = {"Cache-Control": EVENT_THUMB_CACHE, "ETag": etag, "X-Content-Type-Options": "nosniff"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return _picture((body, kind), headers=headers)


@router.get(
    "/events/{event_id}/snapshot.jpg",
    dependencies=[READ],
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def camera_event_snapshot(
    event_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """An event's HD snapshot, verified against per-camera access rules."""
    seen = _seer(principal)
    try:
        body, kind = await asyncio.to_thread(cams.snapshot, event_id, seen)
    except cams.CamerasError as e:
        raise _refused(e) from e
    return _picture((body, kind), headers={"Cache-Control": EVENT_MEDIA_CACHE, "X-Content-Type-Options": "nosniff"})


@router.get(
    "/events/{event_id}/clip.mp4",
    dependencies=[READ],
    response_class=StreamingResponse,
    responses={200: {"content": {"video/mp4": {}}}, 206: {"content": {"video/mp4": {}}}},
)
async def camera_event_clip(
    event_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> StreamingResponse:
    """Stream an event's MP4 clip (with byte-range support), verified against per-camera access rules."""
    seen = _seer(principal)
    try:
        chunks, kind, status_code, relay_headers = await asyncio.to_thread(
            cams.open_clip, event_id, seen, request.headers.get("range")
        )
    except cams.CamerasError as e:
        raise _refused(e) from e
    return StreamingResponse(
        iterate_in_threadpool(chunks),
        status_code=status_code,
        media_type=kind,
        headers={**relay_headers, "Cache-Control": EVENT_MEDIA_CACHE, "X-Content-Type-Options": "nosniff"},
    )


def _viewers() -> dict[str, Any]:
    names = set(cams.status()["cameras"]) | set(cams.picks())
    return {"cameras": sorted(names), "people": cams.people_rows()}


@router.get("/viewers", response_model=CameraViewersOut, dependencies=ADMIN)
async def cameras_viewers() -> dict[str, Any]:
    """Who sees each camera: the household's accounts and the cameras each was picked for (administrators see all)"""
    return await asyncio.to_thread(_viewers)


@router.put("/viewers", response_model=CameraViewersOut, dependencies=ADMIN)
async def cameras_set_viewers(
    body: CameraViewersIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Picks, camera by camera, who sees it besides the administrators (nobody by default)"""
    try:
        await asyncio.to_thread(cams.set_picks, body.picks, (principal.username or "").lower())
    except ValueError as e:
        raise _refused(e) from e
    return await asyncio.to_thread(_viewers)


def _snooze_seconds(duration: Literal["off", "30m", "2h", "tomorrow"]) -> int:
    if duration == "off":
        return 0
    if duration == "30m":
        return 1800
    if duration == "2h":
        return 7200
    now = _dt.datetime.now().astimezone()
    tomorrow = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(3600, int((tomorrow - now).total_seconds()))


@router.get("/snooze", response_model=CameraSnoozeOut, dependencies=[READ])
async def cameras_snooze_list(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Active per-camera alert snoozes for the signed-in person."""
    seen = _seer(principal)
    active = await asyncio.to_thread(cams.snoozes_for, principal.username or "")
    if seen is not None:
        active = {cam: ts for cam, ts in active.items() if cam in seen}
    return {"snooze": active}


@router.put("/snooze", response_model=CameraSnoozeOut, dependencies=[READ])
async def cameras_set_snooze(
    body: CameraSnoozeIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Snooze or resume camera alerts for one authorized camera for the signed-in person."""
    seen = _seer(principal)
    if not cams.CAMERA_NAME.match(body.camera):
        raise HTTPException(400, "That is not a camera's name.")
    if seen is not None and body.camera not in seen:
        raise HTTPException(403, "An administrator chooses who sees each camera.")
    try:
        active = await asyncio.to_thread(
            cams.set_snooze, principal.username or "", body.camera, _snooze_seconds(body.duration)
        )
    except ValueError as e:
        raise _refused(e) from e
    if seen is not None:
        active = {cam: ts for cam, ts in active.items() if cam in seen}
    return {"snooze": active}


@router.post("/live/{camera}/webrtc", response_model=CameraWebRtcOut, dependencies=[READ])
async def camera_live_webrtc(
    camera: str,
    body: CameraWebRtcIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """RBAC-checked WebRTC SDP offer/answer exchange proxied to Frigate's internal go2rtc."""
    seen = _seer(principal)
    try:
        cam = cams.validate_live_camera(camera)
    except cams.CamerasError as e:
        raise _refused(e) from e
    if seen is not None and cam not in seen:
        raise HTTPException(403, "An administrator chooses who sees each camera.")
    try:
        answer = await asyncio.to_thread(cams.webrtc_offer, cam, body.sdp)
    except (ValueError, cams.CamerasError) as e:
        raise _refused(e) from e
    return {"sdp": answer}


async def _ws_principal(websocket: WebSocket) -> Any:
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
    if not principal.has_any_scope(*READ_SCOPES):
        return None
    try:
        refuse_unless_person(principal)
    except HTTPException:
        return None
    held = await websocket_held_back(websocket, sess)
    if held:
        return held
    return principal


def _default_ws_connect(url: str) -> Any:
    import websockets

    return websockets.connect(url, open_timeout=WS_OPEN_TIMEOUT_S, max_size=WS_MAX_SIZE)


@router.websocket("/live/{camera}/ws")
async def camera_live_ws(websocket: WebSocket, camera: str) -> None:
    """RBAC-checked bidirectional WebSocket proxy to Frigate's internal go2rtc MSE stream."""
    principal = await _ws_principal(websocket)
    if isinstance(principal, tuple):
        await websocket.accept()
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if principal is None:
        await websocket.accept()
        await websocket.close(code=1008, reason="Unauthorized")
        return
    try:
        cam = cams.validate_live_camera(camera)
    except cams.CamerasError:
        await websocket.accept()
        await websocket.close(code=1008, reason="Invalid camera")
        return
    seen = await asyncio.to_thread(cams.allowed, principal.username or "", principal.role_id or "", principal.scopes)
    if seen is not None and cam not in seen:
        await websocket.accept()
        await websocket.close(code=1008, reason="Forbidden")
        return
    try:
        upstream_url = await asyncio.to_thread(cams.live_ws_url, cam)
    except cams.CamerasError:
        await websocket.accept()
        await websocket.close(code=1011, reason="Live stream unavailable")
        return

    class _ClientFrameTooLarge(Exception):
        pass

    await websocket.accept()
    connector = WS_CONNECT or _default_ws_connect
    try:
        async with connector(upstream_url) as upstream:

            async def _client_to_upstream() -> None:
                while True:
                    msg = await websocket.receive()
                    mtype = msg.get("type")
                    if mtype == "websocket.disconnect":
                        break
                    if msg.get("bytes") is not None:
                        raw = msg["bytes"]
                        if len(raw) > WS_CLIENT_MAX_BYTES:
                            raise _ClientFrameTooLarge()
                        await upstream.send(raw)
                    elif msg.get("text") is not None:
                        txt = msg["text"]
                        if len(txt.encode("utf-8")) > WS_CLIENT_MAX_BYTES:
                            raise _ClientFrameTooLarge()
                        await upstream.send(txt)

            async def _upstream_to_client() -> None:
                async for payload in upstream:
                    if isinstance(payload, (bytes, bytearray)):
                        await websocket.send_bytes(bytes(payload))
                    else:
                        await websocket.send_text(str(payload))

            t_in = asyncio.create_task(_client_to_upstream())
            t_out = asyncio.create_task(_upstream_to_client())
            try:
                done, pending = await asyncio.wait({t_in, t_out}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (t_in, t_out):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(t_in, t_out, return_exceptions=True)
            for task in done:
                if task.cancelled():
                    continue
                exc = task.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                    raise exc
    except _ClientFrameTooLarge:
        try:
            await websocket.close(code=1009, reason="Message too large")
        except (RuntimeError, WebSocketDisconnect):
            return
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except (WebSocketException, OSError, RuntimeError, TimeoutError, ValueError):
        try:
            await websocket.close(code=1011, reason="Live stream ended")
        except (RuntimeError, WebSocketDisconnect):
            return
