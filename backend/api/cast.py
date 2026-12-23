"""Casting to TVs and speakers on the home network: the administrator's switch, the devices the
player lists, a cast's controls, and the address the device fetches the film from (its token
is the credential, and it answers the home network only). Photos' slideshows on a TV
(cast_slides.py) have the same kind of controls and photo addresses."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.concurrency import iterate_in_threadpool

from backend.api.files.media_player import readable_file
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, SaidError, said
from backend.services import cast, cast_appletv, cast_find, cast_session, cast_slides, video_compat

router = APIRouter(tags=["Casting"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
ADMIN = Depends(require_scope("system:config"))
# a request that came through a tunnel, a proxy or a public link carries one of these
_NOT_HOME = ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip", "true-client-ip", "cf-ray")
_NOT_HOME_ALSO = ("tailscale-funnel-request", "x-forwarded-host")


class CastSettings(BaseModel):
    enabled: bool


class CastStart(BaseModel):
    device: str = Field(min_length=1, max_length=40)
    path: str = Field(min_length=1, max_length=4096)
    start: float = Field(default=0.0, ge=0, le=7 * 24 * 3600)


class CastLink(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    picker: str = Field(pattern="^(airplay|remote)$")
    check: bool = False


class CastControl(BaseModel):
    action: str = Field(pattern="^(play|pause|seek|volume|mute)$")
    value: float | bool | None = None


class SlidesStart(BaseModel):
    device: str = Field(min_length=1, max_length=40)
    paths: list[str] = Field(min_length=1, max_length=cast_slides.MAX_PHOTOS)
    interval: int = Field(default=10, ge=1, le=600)
    shuffle: bool = False
    title: str = Field(default="", max_length=200)


class SlidesControl(BaseModel):
    action: str = Field(pattern="^(next|previous|pause|play|interval)$")
    value: int | None = None


class CastPairStart(BaseModel):
    device: str = Field(min_length=1, max_length=40)


class CastPairPin(BaseModel):
    pin: str = Field(pattern="^[0-9]{4}$")


def _refused(e: SaidError, status: int = 409) -> ApiError:
    slug = str(e.text.get("msg_key") or "srv.cast_refused").removeprefix("srv.")
    return ApiError(status, str(e), slug, text=e.text)


def _admin(principal: AuthenticatedPrincipal) -> bool:
    return principal.has_scope("system:config")


@router.get("/cast/settings", dependencies=[Depends(require_scope("system:view"))])
async def get_cast_settings() -> dict[str, Any]:
    """Whether Kiboto looks for TVs and speakers, and how (itself, or a helper on the host's network)."""
    return await asyncio.to_thread(cast.status)


@router.put("/cast/settings", dependencies=[Depends(require_scope("system:config"))])
async def put_cast_settings(
    body: CastSettings, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns casting on or off. Turning it on is confirmed first (428 until then): it opens local
    network discovery. Off stops every cast and forgets the list."""
    if body.enabled and not cast.settings()["enabled"]:
        confirm_or_raise(request, principal, "network.cast", "")
    return await asyncio.to_thread(cast.save, body.enabled)


@router.get("/cast/devices", dependencies=[READ])
async def get_cast_devices(refresh: bool = False, look: bool = True) -> dict[str, Any]:
    """{enabled, devices: [{id, name, kind, model, video, volume, password, paired, pairable}], looked_at}: the TVs
    and speakers on the home network, looked for when asked (kept a minute; refresh=true asks again;
    look=false only says whether casting is on and what is kept, without asking the network)."""
    if not cast.settings()["enabled"]:
        return {"enabled": False, "devices": [], "looked_at": 0}
    try:
        return {"enabled": True, **await asyncio.to_thread(cast.devices, refresh, look)}
    except SaidError as e:
        raise _refused(e, 503) from None


@router.post("/cast/sessions", dependencies=[READ])
async def post_cast_session(
    body: CastStart, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Sends a film or song the person may open to a device, from `start` seconds. The answer says
    whether it goes as it is or converted (mode direct, copy or full)."""
    target = await asyncio.to_thread(readable_file, body.path, principal)
    name = body.path.rsplit("/", 1)[-1]
    try:
        return await asyncio.to_thread(
            cast_session.start, body.device, target, name, principal.username, body.start, body.path
        )
    except SaidError as e:
        raise _refused(e) from None


@router.post("/cast/link", dependencies=[READ])
async def post_cast_link(
    body: CastLink, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A short-lived address of a film the person may open, for the browser's own picker (picker:
    airplay in Safari, remote for Remote Playback): {id, url, mode, mime}. The device fetches it
    from the home network only, while the link lasts; DELETE /cast/sessions/{id} ends it. With check,
    only {mode}: whether one would be given. Casting must be on, and the browser at home."""
    if not from_home(request):  # the player shows no picker button then
        raise HTTPException(status_code=409, detail="Sending from the browser works on the home network only.")
    target = await asyncio.to_thread(readable_file, body.path, principal)
    name = body.path.rsplit("/", 1)[-1]
    try:
        return await asyncio.to_thread(
            cast_session.browser_link, body.picker, target, name, principal.username, body.path, body.check
        )
    except SaidError as e:
        raise _refused(e) from None


@router.get("/cast/sessions", dependencies=[READ])
async def get_cast_sessions(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """{sessions}: the casts this person started (an administrator: every one), as last seen, so a
    player opened again on the same film shows its controls."""
    sessions = await asyncio.to_thread(cast_session.mine, principal.username, _admin(principal))
    from backend.services import private_pass

    for s in sessions:  # another person's film from their private folder: not named while it is shut (FM-19)
        if s.get("path") and private_pass.shut_to(str(s["path"]), principal, resolve=False):
            s.update(name="", path="")
    return {"sessions": sessions}


@router.get("/cast/paired", dependencies=[ADMIN])
async def get_cast_paired() -> dict[str, Any]:
    """{available, paired: [{id, name, model, paired_at}]}: the Apple TVs paired with Kiboto (never
    their credentials), and whether pairing can be offered here (its library is installed)."""
    return {"available": cast_appletv.available(), "paired": await asyncio.to_thread(cast_appletv.paired)}


@router.post("/cast/pairing", dependencies=[ADMIN])
async def post_cast_pairing(
    body: CastPairStart, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Asks an Apple TV on the list to show a PIN: {pairing, name, expires_in}. The PIN goes to
    POST /cast/pairing/{pairing} within expires_in seconds."""

    def begin() -> dict[str, Any]:
        cast.require_on()
        return cast_appletv.begin_pairing(cast.device(body.device), principal.username)

    try:
        return await asyncio.to_thread(begin)
    except SaidError as e:
        raise _refused(e) from None


@router.post("/cast/pairing/{pairing}", dependencies=[ADMIN])
async def post_cast_pairing_pin(
    pairing: str, body: CastPairPin, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The four digits the TV shows: {paired, id, name}. The credentials are kept sealed; the
    pairing ends either way (a refused PIN starts again)."""
    try:
        return await asyncio.to_thread(cast_appletv.finish_pairing, pairing[:40], body.pin, principal.username)
    except SaidError as e:
        raise _refused(e) from None


@router.delete("/cast/pairing/{pairing}", dependencies=[ADMIN])
async def delete_cast_pairing(pairing: str) -> dict[str, Any]:
    """Cancels a pairing still waiting for its PIN."""
    return {"cancelled": await asyncio.to_thread(cast_appletv.cancel_pairing, pairing[:40])}


@router.delete("/cast/paired/{device_id}", dependencies=[ADMIN])
async def delete_cast_paired(device_id: str) -> dict[str, Any]:
    """Forget this device: removes an Apple TV's pairing. Films go to it again only once it is paired again."""
    key = cast_appletv.pair_id({"deviceid": device_id})
    if not key:
        raise HTTPException(status_code=404, detail="No such device.")
    return {"forgotten": await asyncio.to_thread(cast_appletv.forget, key)}


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="No such cast.")


@router.get("/cast/sessions/{sid}", dependencies=[READ])
async def get_cast_session(sid: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Where the film is on the device: state (playing, paused, buffering, stopped, ended, lost),
    position and duration in seconds of the film, the device's volume."""
    try:
        return await asyncio.to_thread(cast_session.status, sid, principal.username, _admin(principal))
    except KeyError:
        raise _missing() from None


@router.post("/cast/sessions/{sid}/control", dependencies=[READ])
async def post_cast_control(
    sid: str, body: CastControl, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """play, pause, seek (value: seconds into the film), volume (value 0 to 1), mute (true/false)."""
    try:
        return await asyncio.to_thread(
            cast_session.control, sid, principal.username, _admin(principal), body.action, body.value
        )
    except KeyError:
        raise _missing() from None
    except SaidError as e:
        raise _refused(e) from None


@router.delete("/cast/sessions/{sid}", dependencies=[READ])
async def delete_cast_session(sid: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Stops the film on the device and ends its address; says where it was, to carry on here."""
    try:
        return await asyncio.to_thread(cast_session.stop, sid, principal.username, _admin(principal))
    except KeyError:
        raise _missing() from None


@router.post("/cast/slideshows", dependencies=[READ])
async def post_cast_slideshow(
    body: SlidesStart, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Shows photos on a TV, one every `interval` seconds (5, 10, 20, 30 or 60), in order or
    shuffled: only those of `paths` that are photos the person may open (videos are left out). The
    answer is the slideshow as GET /cast/slideshows/{id} says it."""
    try:
        return await asyncio.to_thread(
            cast_slides.start, body.device, principal, body.paths, body.interval, body.shuffle, body.title
        )
    except SaidError as e:
        raise _refused(e) from None


@router.get("/cast/slideshows", dependencies=[READ])
async def get_cast_slideshows(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """{slideshows}: the slideshows this person started (an administrator: every one), so Photos
    opened again shows their controls."""
    return {"slideshows": await asyncio.to_thread(cast_slides.mine, principal.username or "", _admin(principal))}


@router.get("/cast/slideshows/{sid}", dependencies=[READ])
async def get_cast_slideshow(sid: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """state (starting, showing, paused, ended, lost), the photo's place (position of total), the
    interval, how many photos were skipped, the device."""
    try:
        return await asyncio.to_thread(cast_slides.status, sid, principal.username or "", _admin(principal))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such slideshow.") from None


@router.post("/cast/slideshows/{sid}/control", dependencies=[READ])
async def post_cast_slideshow_control(
    sid: str, body: SlidesControl, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """next, previous, pause, play, interval (value: seconds)."""
    try:
        return await asyncio.to_thread(
            cast_slides.control, sid, principal.username or "", _admin(principal), body.action, body.value
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="No such slideshow.") from None
    except SaidError as e:
        raise _refused(e) from None


@router.delete("/cast/slideshows/{sid}", dependencies=[READ])
async def delete_cast_slideshow(sid: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Stops the slideshow; the TV goes back to what it showed before."""
    try:
        return await asyncio.to_thread(cast_slides.stop, sid, principal.username or "", _admin(principal))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such slideshow.") from None


def from_home(request: Request) -> bool:
    """A private address, and nothing says the request came through a proxy, a tunnel or a public
    link (the quick check, made first; a_device is the rest)."""
    headers = {k.lower() for k in request.headers}
    if any(h in headers for h in _NOT_HOME + _NOT_HOME_ALSO):
        return False
    return cast_find.home_address(request.client.host if request.client else "")


def a_device(ip: str) -> bool:
    """The device itself, not this machine: not one of its own addresses, and not a container or VM
    bridge of it, where a plain TCP tunnel (frp, rathole, newt) or Docker's proxy connects from for
    every visitor without a word."""
    from backend.services import console_shares, mdns_responder

    return ip not in mdns_responder.lan_ips() and not console_shares.on_app_bridge(ip)


_DLNA = {"transferMode.dlna.org": "Streaming"}


@router.api_route("/cast/media/{token}/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def get_cast_media(token: str, name: str, request: Request, start: float = 0.0):
    """The film for the device casting it (no session: the token in the address is the credential,
    home network only): the file with byte ranges, a converted copy, or a live conversion."""
    if not from_home(request):
        raise HTTPException(status_code=403, detail="This address answers the home network only.")
    c = cast_session.by_token(token[:100])
    if c is None:
        raise HTTPException(status_code=404, detail="Not found.")
    ip = request.client.host if request.client else ""
    if ip not in c.home_peers:  # checked once per address and cast: a TV asks for many ranges
        if not a_device(ip):
            raise HTTPException(status_code=403, detail="This address answers the home network only.")
        c.home_peers.add(ip)
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", **_DLNA}
    if not c.live:
        path = c.kept or c.target
        return FileResponse(path, media_type=cast_session.mime(c), headers=headers)
    if request.method == "HEAD":
        return StreamingResponse(iter(()), media_type="video/mp4", headers=headers)
    try:
        live = video_compat.open_stream(c.target, max(0.0, start), cast_session.options(c), cast_session.viewer(c))
    except video_compat.Busy as e:
        raise ApiError(
            503, "Too many videos are being converted right now.", "video_busy", text=said("media_busy")
        ) from e
    # halted also when the client went away before the body started (its generator never runs)
    return StreamingResponse(
        iterate_in_threadpool(live.chunks()),
        media_type="video/mp4",
        headers=headers,
        background=BackgroundTask(live.halt),
    )


@router.api_route("/cast/media/photo/{token}/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def get_cast_photo(token: str, name: str, request: Request):
    """A slideshow's photo for the TV showing it (no session: the token in the address is the
    credential, home network only): the photo on the TV now or the one before it, as a JPEG."""
    if not from_home(request):
        raise HTTPException(status_code=403, detail="This address answers the home network only.")
    show = cast_slides.by_token(token[:100])
    jpeg = cast_slides.served(show, name[:40]) if show is not None else None
    if show is None or jpeg is None:
        raise HTTPException(status_code=404, detail="Not found.")
    ip = request.client.host if request.client else ""
    if ip not in show.home_peers:
        if not a_device(ip):
            raise HTTPException(status_code=403, detail="This address answers the home network only.")
        show.home_peers.add(ip)
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "transferMode.dlna.org": "Interactive",
        "Content-Length": str(len(jpeg)),
    }
    return Response(jpeg if request.method == "GET" else b"", media_type="image/jpeg", headers=headers)
