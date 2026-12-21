"""Install on a PC over the network (ADR 0032): administrators only, Kiboto OS only in N1.

/api/netboot/...      the page's routes (system:config): status, turn on and off, Look for PCs,
                      the named PCs, and readying one PC (the admin's password and a confirmation)
/api/netboot/pc/...   what the PCs fetch while they start (no session): plain HTTP on Kiboto's web
                      port (web_front lets this prefix stay plain), answered only to an address in
                      the home network the service runs on, from the socket's own peer (never a
                      forwarded address), never through a proxy; menus only to a readied PC asking
                      from its own address, files only with the token its menu carried. Not in the
                      OpenAPI document; tokens never reach a log."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from backend import rate_limit
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import netboot

router = APIRouter(prefix="/netboot", tags=["Install on a PC"])
ADMIN = [Depends(require_scope("system:config"))]
PASSWORD_NEEDED = "netboot_password_needed"  # gitleaks:allow (an error code)
MAC = r"^[0-9A-Fa-f]{2}([:-]?[0-9A-Fa-f]{2}){5}$"
FORWARDED = ("x-forwarded-for", "x-real-ip", "forwarded", "cf-connecting-ip", "tailscale-user-login", "via")
BAD_LIMIT, BAD_WINDOW = 20, 3600  # unknown PCs or tokens from one address: refused for the hour
PC_LIMIT, PC_WINDOW = 300, 10  # a PC's requests (its files come in ranges)
TREE_LIMIT = 2000  # a PC installing from a disc's folder asks for each package (Fedora, Alpine)


class Password(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str | None = Field(default=None, max_length=256)
    mfa_code: str | None = Field(default=None, max_length=64)


class EnableIn(Password):
    interface: str = Field(..., min_length=1, max_length=15)


class LookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool = True


class MachineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=60)
    mac: str = Field(..., pattern=MAC)
    firmware: str = Field("unknown", pattern=r"^(uefi|bios|unknown)$")


class MachineChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=60)


class ArmIn(Password):
    what: str = Field("kiboto_os", pattern=r"^[a-z_]{1,32}$")
    ref: str = Field("", pattern=r"^[a-z0-9-]{0,40}$", description="The catalog system, for what=catalog.")
    typed_name: str = Field("", max_length=60, description="The PC's name, typed, for a job that erases a disk.")


def _refused(e: Exception) -> ApiError:
    if isinstance(e, LookupError):
        return ApiError(404, str(e), "netboot_no_such_pc")
    if isinstance(e, netboot.NetbootError):
        return ApiError(409, str(e), e.code)
    if isinstance(e, RuntimeError):
        return ApiError(502, str(e), "netboot_failed")
    return ApiError(400, str(e), "netboot_refused")


async def _call(fn: Any, *args: Any, **kw: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except (LookupError, ValueError, RuntimeError) as e:
        raise _refused(e) from None


def _password(principal: AuthenticatedPrincipal, body: Password) -> None:
    """The administrator's own password (and code) again: this readies a PC to start from the
    network, or installs and starts a service as root."""
    if not netboot.edition_ok():
        raise ApiError(409, "Not available in Kiboto Companion yet.", "netboot_edition")
    if not body.current_password:
        from backend.users_db import get_user_mfa

        mfa = get_user_mfa(principal.user_id or "") or {}
        raise ApiError(
            409,
            "Confirm with your password.",
            PASSWORD_NEEDED,
            extra={"code_needed": bool(mfa.get("mfa_secret"))},
        )
    from backend.api.elevation_auth import check_person

    check_person(principal, body.current_password, body.mfa_code or "")


@router.get("", dependencies=ADMIN)
async def get_netboot(service: bool = False) -> dict[str, Any]:
    """On or off, the edition, the home ports, Debian's files, the named PCs and their jobs; with
    service=1 also what the network starter saw (Look for PCs)."""
    return await asyncio.to_thread(netboot.status, service)


@router.post("/enable", dependencies=ADMIN)
async def post_enable(body: EnableIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns it on for one home port: Debian's dnsmasq-base and ipxe are installed and Debian's
    netboot files (about 55 MB) downloaded and checked, in the background. Asks for the password."""
    await asyncio.to_thread(_password, principal, body)
    return await _call(netboot.enable, body.interface)


@router.post("/disable", dependencies=ADMIN)
async def post_disable():
    """Turns it off: every job stops and the network starter ends."""
    return await _call(netboot.disable)


@router.post("/look", dependencies=ADMIN)
async def post_look(body: LookIn):
    """Look for PCs for five minutes (on), or stop looking. Nothing is answered meanwhile."""
    return await _call(netboot.look, body.on)


@router.post("/machines", dependencies=ADMIN)
async def post_machine(body: MachineIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Names a PC by its network card address (never this box's own, at most 32 PCs)."""
    return await _call(netboot.add_machine, body.name, body.mac, body.firmware, principal.username or "")


@router.patch("/machines/{mid}", dependencies=ADMIN)
async def patch_machine(mid: str, body: MachineChange):
    """Renames a PC."""
    return await _call(netboot.rename_machine, mid, body.name)


@router.delete("/machines/{mid}", dependencies=ADMIN)
async def delete_machine(mid: str):
    """Removes a PC that has no job running."""
    await _call(netboot.remove_machine, mid)
    return {"ok": True}


@router.post("/machines/{mid}/arm", dependencies=ADMIN)
async def post_arm(
    mid: str, body: ArmIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Readies this PC for one start from the network (30 minutes). The password first, then a
    confirmation naming the PC."""
    from backend.confirmations import confirm_or_raise

    st = await asyncio.to_thread(netboot.state)
    machine = next((m for m in st["machines"] if m["id"] == mid), None)
    if machine is None:
        raise ApiError(404, "No such PC.", "netboot_no_such_pc")
    await asyncio.to_thread(_password, principal, body)
    confirm_or_raise(request, principal, "netboot.arm", machine["name"])
    return await _call(netboot.arm, mid, body.what, principal.username or "", body.typed_name, ref=body.ref)


@router.get("/systems", dependencies=ADMIN)
async def get_systems() -> dict[str, Any]:
    """The catalog systems a PC can install over the network: whether each disc is in the ISO folder
    and passed its distribution's signature check, the memory the PC needs, whether it starts with
    Secure Boot on; and the catalog's other systems (a USB stick only)."""
    return await _call(netboot.systems)


@router.post("/systems/{cid}/check", dependencies=ADMIN)
async def post_check(cid: str):
    """Checks a system's disc along its distribution's signed chain, in the background (one at a
    time): the signature by the distribution's own key, then the disc's SHA-256."""
    try:
        await asyncio.to_thread(netboot.check_system, cid[:40])
    except LookupError as e:
        raise ApiError(404, str(e), "netboot_no_such_system") from None
    except FileNotFoundError as e:
        raise ApiError(409, str(e), "netboot_no_disc") from None
    except BlockingIOError as e:
        raise ApiError(409, str(e), "netboot_check_busy") from None
    except netboot.NetbootError as e:
        raise ApiError(409, str(e), e.code) from None
    return await _call(netboot.systems)


@router.post("/machines/{mid}/stop", dependencies=ADMIN)
async def post_stop(mid: str):
    """Stops this PC's job at once."""
    return await _call(netboot.stop, mid)


# ---- the PCs' own routes (no session) -----------------------------------------------------------


def _pc_ip(request: Request, kind: str = "pc", limit: int = PC_LIMIT) -> str:
    """The PC's address: the socket's peer, in the service's home network, with nothing that says
    the request came through a proxy. 404 for anything else (the route does not exist for it)."""
    ip = request.client.host if request.client else ""
    if any(h in request.headers for h in FORWARDED) or not ip:
        raise ApiError(404, "Not found.", "not_found")
    if rate_limit.waiting(f"netboot.bad:{ip}", BAD_LIMIT, BAD_WINDOW) or rate_limit.hit(
        f"netboot.{kind}:{ip}", limit, PC_WINDOW
    ):
        raise ApiError(429, "Too many requests.", "rate_limited")
    if not netboot.pc_allowed(ip):
        raise ApiError(404, "Not found.", "not_found")
    return ip


def _missed(ip: str) -> ApiError:
    rate_limit.hit(f"netboot.bad:{ip}", BAD_LIMIT, BAD_WINDOW)
    return ApiError(404, "Not found.", "not_found")


_PLAIN = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _cased(send: Any) -> Any:
    """GRUB's http reads the length only from a line that starts exactly "Content-Length: "; without
    it GRUB waits for the connection to close and reads the file again with a byte range. Starlette
    writes the name in small letters, and uvicorn (h11) sends a name as it was given."""

    async def out(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            heads = [(b"Content-Length" if k.lower() == b"content-length" else k, v) for k, v in message["headers"]]
            message = {**message, "headers": heads}
        await send(message)

    return out


class _Plain(PlainTextResponse):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await super().__call__(scope, receive, _cased(send))


class _File(FileResponse):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await super().__call__(scope, receive, _cased(send))


class _Bare(Response):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await super().__call__(scope, receive, _cased(send))


class _Stream(StreamingResponse):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await super().__call__(scope, receive, _cased(send))


@router.get("/pc/boot.ipxe", include_in_schema=False)
def get_first_script(request: Request):
    """iPXE's first script, the same for every readied PC."""
    ip = _pc_ip(request)
    text = netboot.first_script()
    if not text:
        raise _missed(ip)
    return _Plain(text, headers=_PLAIN)


@router.get("/pc/m/{mac}/{name}", include_in_schema=False)
def get_menu(mac: str, name: str, request: Request):
    """A readied PC's menu (boot.ipxe for iPXE, grub.cfg or grub-colon.cfg for Debian's GRUB): its one
    start."""
    ip = _pc_ip(request)
    loader = {"boot.ipxe": "ipxe", "grub.cfg": "grub", "grub-colon.cfg": "grub-colon"}.get(name)
    text = netboot.menu_for(mac[:20], ip, loader) if loader else ""
    if not text:
        raise _missed(ip)
    return _Plain(text, headers=_PLAIN)


@router.api_route("/pc/t/{token}/f/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def get_file(token: str, name: str, request: Request) -> Response:
    """A started PC's file: Debian's kernel and installer, and Kiboto's extra initrd (byte ranges)."""
    ip = _pc_ip(request)
    try:
        path = netboot.file_for(token[:64], name[:32], ip)
    except (OSError, ValueError) as e:  # the release's install script could not be had
        from backend.config import logger

        logger.warning("[Netboot] A file for a started PC could not be made: %s", e)
        raise ApiError(503, "Not ready.", "netboot_not_ready") from None
    if not path:
        raise _missed(ip)
    return _File(path, media_type="application/octet-stream", headers=_PLAIN)


@router.api_route("/pc/t/{token}/iso/{inner:path}", methods=["GET", "HEAD"], include_in_schema=False)
def get_disc_file(token: str, inner: str, request: Request) -> Response:
    """A file inside a started job's disc (a system from the catalog), as byte ranges of the disc,
    which passed its distribution's signature check and has not changed since."""
    ip = _pc_ip(request, "tree", TREE_LIMIT)
    found = netboot.disc_file(token[:64], inner[:1024], ip)
    if found is None:
        raise _missed(ip)
    from backend.services import disc_image
    from backend.services.dlna_server import byte_range

    disc, row, extents = found
    size = int(row["size"])
    headers = {**_PLAIN, "Accept-Ranges": "bytes"}
    span = byte_range(request.headers.get("range"), size) if size else None
    if isinstance(span, str):
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    first, last = span if span else (0, size - 1)
    length = max(0, last - first + 1)
    headers["Content-Length"] = str(length)
    if span:
        headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    if request.method == "HEAD" or not length:
        return _Bare(status_code=206 if span else 200, headers=headers, media_type="application/octet-stream")
    return _Stream(
        disc_image.read_span(disc, extents, first, length),
        status_code=206 if span else 200,
        media_type="application/octet-stream",
        headers=headers,
    )


@router.api_route("/pc/t/{token}/disc.iso", methods=["GET", "HEAD"], include_in_schema=False)
def get_whole_disc(token: str, request: Request) -> Response:
    """The whole disc of a started job whose installer loads it into memory (Ubuntu)."""
    ip = _pc_ip(request)
    disc = netboot.whole_disc(token[:64], ip)
    if not disc:
        raise _missed(ip)
    return _File(disc, media_type="application/octet-stream", headers=_PLAIN)
