"""A machine's desktop with sound (ADR 0017): Remote desktop through guacd (the service on or off,
per machine settings, a session ticket and Kiboto's tunnel), and the SPICE file for a desktop app."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request, WebSocket
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, said
from backend.rate_limit import rate_limit
from backend.services import cast_find, console_shares, spice_gate, vm_desktop, vm_spice, vm_viewers

router = APIRouter(tags=["Virtual Machines"])
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
USE_SCOPES = ("vms:write", "vms:manage", "vms:console", "system:config")
# the machine's remembered account is used only by those who look after the machine: anyone else
# who may open its desktop types the account's password
REMEMBERED_SCOPES = ("vms:manage", "system:config")
SPICE_PER_MIN = 10  # files and tickets per person per minute
_MIME = re.compile(r"^[a-z]+/[A-Za-z0-9.+-]+(;[A-Za-z0-9=.,-]+)*$")


class VmDesktopService(BaseModel):
    on: bool


class VmDesktopMachine(BaseModel):
    rdp_port: int | None = Field(None, ge=1, le=65535)
    audio: bool | None = None
    spice: bool | None = None
    spice_usb: Literal[0, 2, 4] | None = Field(
        None, description="USB devices from the viewer's computer at a time (Remote Viewer), from the next start."
    )
    spice_screens: int | None = Field(
        None, ge=1, le=4, description="Screens the machine shows in Remote Viewer, from its next start."
    )
    forget_password: bool = False


class VmDesktopTicket(BaseModel):
    username: str = Field("", max_length=256)
    password: str = Field("", max_length=1024)
    remember: bool = False
    width: int = Field(1280, ge=200, le=8192)
    height: int = Field(800, ge=200, le=8192)
    dpi: int = Field(96, ge=48, le=480)
    timezone: str = Field("", max_length=64, pattern=r"^[A-Za-z0-9_+/-]*$")
    audio: list[str] = Field(default_factory=list, max_length=8)
    image: list[str] = Field(default_factory=list, max_length=8)


def _machine(vm_id: str) -> dict[str, Any]:
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu._load_vms() if v["id"] == vm_id), None)
    if not vm:
        raise ApiError(404, "Virtual machine not found.", "not_found")
    return vm


def _running(vm: dict[str, Any]) -> bool:
    from backend.services import vm_qemu

    return vm.get("state") in vm_qemu.ALIVE_STATES and vm_qemu._is_qemu_process_alive(vm["id"])


@router.get("/vm-desktop", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_desktop_service() -> dict[str, Any]:
    """Whether Remote desktop (guacd) is on and running. `browser_client`: Kiboto's pages carry the
    browser's side (Apache Guacamole's guacamole-common-js, loaded with the Remote desktop window)."""
    return vm_desktop.status()


@router.put("/vm-desktop", dependencies=[Depends(require_scope("system:config"))])
def put_desktop_service(
    req: VmDesktopService, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts guacd (confirmed first: 428 until then) or removes its container."""
    if req.on:
        confirm_or_raise(request, principal, "vm.desktop", vm_desktop.CONTAINER)
    try:
        return vm_desktop.turn(req.on, principal.username)
    except vm_desktop.DesktopError as e:
        raise ApiError(400, str(e), "desktop_failed") from None


def _machine_view(vm_id: str, vm: dict[str, Any]) -> dict[str, Any]:
    """`fell_back`: a bridge (`chosen`) was set but the machine got the private network when it
    last started, so setting it to Bridge again would not help (the bridge isn't there for Kiboto)."""
    m = vm_desktop.machine(vm_id)
    bridged = vm.get("network_mode") == "bridge"
    return {
        **m,
        "service": vm_desktop.enabled(),
        "spice_module": vm_spice.module_present(),
        "spice_port": vm_spice.port(_display(vm_id)),
        "bridged": bridged,
        "chosen": str(vm.get("bridge") or "nat"),
        "fell_back": not bridged and bool(vm.get("network_fell_back")),
        "spice_agent": _spice_agent(vm),
        "screen_layout": _screen_layout(vm),
        "clipboard": _clipboard(vm_id, vm),
    }


def _clipboard(vm_id: str, vm: dict[str, Any]) -> dict[str, bool | None]:
    """The console's Clipboard panel (vmclip-1): whether the machine has its clipboard channel and
    whether a guest agent has it open now. A running machine answers for itself (a channel turned on
    since its start is not there yet); `agent` is None while it is off or QEMU does not answer."""
    channel = bool(vm.get("clipboard_channel"))
    if not channel or not _running(vm):
        return {"channel": channel, "agent": None}
    from backend.services import vm_clipboard, vm_qemu

    now = vm_clipboard.running_channel(functools.partial(vm_qemu._qmp_command, vm_id))
    return {"channel": channel if now["channel"] is None else now["channel"], "agent": now["agent"]}


def _screen_layout(vm: dict[str, Any]) -> str:
    """How the machine's display shows more than one screen (vm_spice.screen_layout, ADR 0031 B4)."""
    from backend.services import vm_gpu

    return vm_spice.screen_layout(vm, bool(vm_gpu.primary_card(vm)))


def _spice_agent(vm: dict[str, Any]) -> dict[str, Any]:
    """How the SPICE agent goes into the machine (ADR 0031 B3): copy and paste, a fitting screen."""
    from backend.services import vm_guest_tools

    return vm_guest_tools.spice_agent(vm)


def _display(vm_id: str) -> int:
    from backend.services import vm_qemu

    return max(1, vm_qemu._get_qemu_vnc_port(vm_qemu._load_vms(), vm_id) - 5900)


def _may_use_remembered(principal: AuthenticatedPrincipal) -> bool:
    return principal.has_any_scope(*REMEMBERED_SCOPES)


@router.get("/vms/{vm_id}/desktop", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_machine_desktop(
    vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The machine's desktop settings: RDP port, sound, the SPICE app with its USB slots and screens
    (`screen_layout` says how its display shows more than one), how the SPICE agent goes in
    (`spice_agent`), whether an account is remembered, and whether this person may use it
    (`remembered_usable`)."""
    return {**_machine_view(vm_id, _machine(vm_id)), "remembered_usable": _may_use_remembered(principal)}


@router.put("/vms/{vm_id}/desktop", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
def put_machine_desktop(
    req: VmDesktopMachine, vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Changes them; SPICE, its USB slots (0, 2 or 4) and its screens (1 to 4) are used from the
    machine's next start. forget_password drops the sealed one."""
    vm = _machine(vm_id)
    vm_desktop.set_machine(
        vm_id,
        rdp_port=req.rdp_port,
        audio=req.audio,
        spice=req.spice,
        spice_usb=req.spice_usb,
        spice_screens=req.spice_screens,
    )
    if req.forget_password:
        vm_desktop.forget(vm_id)
    if req.spice is not None:
        console_shares.audit("vm_desktop.spice", actor=principal.username, vm=vm_id, on=req.spice)
    if req.spice_usb is not None or req.spice_screens is not None:  # the viewer's USB devices reach the machine
        console_shares.audit(
            "vm_desktop.spice_options", actor=principal.username, vm=vm_id, usb=req.spice_usb, screens=req.spice_screens
        )
    return _machine_view(vm_id, vm)


def _credentials(vm_id: str, req: VmDesktopTicket, principal: AuthenticatedPrincipal) -> tuple[str, str]:
    """The guest account for this session: typed now, else remembered (for those who look after the
    machine only). A typed one is kept sealed (when asked) only after the session has opened: see
    desktop_tunnel."""
    if req.password:
        return req.username, req.password
    user, password = vm_desktop.remembered(vm_id) if _may_use_remembered(principal) else ("", "")
    if not password:
        raise ApiError(400, "Type the machine's account name and password.", "bad_request", text=said("vmdesk_creds"))
    return user, password


@router.post("/vms/{vm_id}/desktop/ticket", dependencies=[Depends(require_scope(*USE_SCOPES))])
def create_desktop_ticket(
    req: VmDesktopTicket, vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A single-use ticket (60 seconds) for one remote desktop session with this machine."""
    from backend.services import vm_view

    vm = _machine(vm_id)
    # a machine on the private network can't use it whatever else is done: that is said first
    if vm.get("network_mode") != "bridge":
        raise ApiError(
            409, "Remote desktop needs the machine on the home network.", "conflict", text=said("vmdesk_nat")
        )
    if not vm_desktop.enabled():
        raise ApiError(409, "Remote desktop is off. An admin can turn it on.", "conflict", text=said("vmdesk_off"))
    if not _running(vm):
        raise ApiError(409, "Start the machine first.", "conflict", text=said("vmdesk_stopped"))
    ip = vm_view.light(vm, True)["ip"]
    if not ip:
        raise ApiError(409, "The machine's address isn't known yet.", "conflict", text=said("vmdesk_noip"))
    # the address comes from the guest's own agent: guacd connects only to one on the home network,
    # never to a name or an internet address the guest chose (it would get the password)
    if not cast_find.home_address(str(ip)):
        raise ApiError(
            409, "The machine reports an address Kiboto won't connect to.", "conflict", text=said("vmdesk_badip")
        )
    user, password = _credentials(vm_id, req, principal)
    m = vm_desktop.machine(vm_id)
    # only those who may use the kept account may replace it
    remember = bool(req.password and req.remember and _may_use_remembered(principal))
    params = {
        "hostname": ip,
        "port": str(m["rdp_port"]),
        "username": user,
        "password": password,
        "disable-audio": "false" if m["audio"] else "true",
    }
    if remember:  # the machine checks the password before it draws anything, so a wrong one is never kept
        params["security"] = "nla"
    screen = {
        "width": req.width,
        "height": req.height,
        "dpi": req.dpi,
        "timezone": req.timezone,
        "audio": [a for a in req.audio if _MIME.match(a)],
        "image": [i for i in req.image if _MIME.match(i)] or ["image/png", "image/jpeg", "image/webp"],
    }
    ticket = vm_desktop.issue_ticket(vm_id, principal.user_id, params, screen, remember=remember)
    return {
        "ticket": ticket,
        "ws_path": f"/api/vms/{vm_id}/desktop/ws?ticket={ticket}",
        "expires_in": vm_desktop.TICKET_SECS,
        "remembered": vm_desktop.machine(vm_id)["remembered"],
        "security": params.get("security", "any"),
    }


@router.websocket("/vms/{vm_id}/desktop/ws")
async def desktop_tunnel(websocket: WebSocket, vm_id: VmId):
    """Kiboto's tunnel between guacamole-common-js and guacd for one session (single-use ticket)."""
    from backend.auth import validate_websocket_origin
    from backend.services import guac_tunnel

    entry = vm_desktop.take_ticket(websocket.query_params.get("ticket"), vm_id)
    if entry is None:
        await websocket.close(code=1008, reason="Unauthorized or expired desktop ticket")
        return
    if not validate_websocket_origin(websocket, is_cookie_auth=False):
        await websocket.close(code=1008, reason="Forbidden origin")
        return
    asked = [s.strip() for s in websocket.headers.get("sec-websocket-protocol", "").split(",") if s.strip()]
    await websocket.accept(subprotocol="guacamole" if "guacamole" in asked else None)
    address = await asyncio.to_thread(vm_desktop.address)

    async def opened() -> None:  # guacd drew the first frame: the machine took the account
        await asyncio.to_thread(vm_desktop.remember_session, entry)

    on_open = opened if entry.get("remember") else None
    name = await asyncio.to_thread(vm_viewers.shown_name, entry.get("user_id"))
    with vm_viewers.watching(vm_id, name):  # the machine's page says who uses it
        await guac_tunnel.run(websocket, address, entry["params"], entry["screen"], on_open=on_open)


@router.post(
    "/vms/{vm_id}/spice/file",
    dependencies=[Depends(require_scope(*USE_SCOPES)), Depends(rate_limit("vm.spice", SPICE_PER_MIN, 60))],
)
def spice_file(vm_id: VmId, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A .vv file for Remote Viewer with a password that works for one minute (home network only).
    A machine started since ADR 0031 is reached through Kiboto's web port (`proxy=`, TLS, a ticket
    in the host name); one still running from before gets the old file with its own port."""
    from backend.auth import client_ip
    from backend.services import vm_qemu

    vm = _machine(vm_id)
    if not console_shares.request_from_home(request):
        raise ApiError(
            403,
            "The desktop app works on the home network or the tailnet only.",
            "forbidden",
            text=said("vmdesk_outside"),
        )
    if not _running(vm):
        raise ApiError(409, "Start the machine first.", "conflict", text=said("vmdesk_stopped"))
    qmp = functools.partial(vm_qemu._qmp_command, vm_id)
    served = vm_spice.running_spice(qmp)
    if not served["mode"]:
        raise ApiError(
            409, "Turn on the desktop app for this machine and restart it.", "conflict", text=said("vmdesk_nospice")
        )
    host = vm_spice.safe_host(request.headers.get("host", ""))
    if not host:
        raise ApiError(
            400, "Open Kiboto by its name or address and try again.", "bad_request", text=said("vmdesk_host")
        )
    if served["mode"] == "unix":
        body = _vv_through_kiboto(request, vm, principal, host, qmp)
    else:
        try:
            password = vm_spice.one_time_password(qmp)
        except RuntimeError:
            raise _no_password() from None
        body = vm_spice.vv_file(vm.get("name", vm_id), host, served["port"], password)
    console_shares.audit("vm_desktop.spice_file", actor=principal.username, ip=client_ip(request), vm=vm_id)
    return Response(
        content=body,
        media_type="application/x-virt-viewer",
        headers={"Content-Disposition": f'attachment; filename="{vm_id}.vv"', "Cache-Control": "no-store"},
    )


def _no_password() -> ApiError:
    return ApiError(409, "The machine didn't take a password for the desktop app.", "conflict", text=said("vmdesk_qmp"))


def _via_proxy(request: Request) -> bool:
    """The page came through someone's own reverse proxy: a CONNECT would not get through it."""
    from backend.auth import client_ip
    from backend.services import home_address

    peer = request.client.host if request.client else ""
    names = {k.lower() for k in request.headers.keys()}
    return any(h in names for h in home_address.PROXIED) or client_ip(request) != peer


def _vv_through_kiboto(
    request: Request, vm: dict[str, Any], principal: AuthenticatedPrincipal, host: str, qmp: Any
) -> str:
    """The file for a machine on its SPICE socket: Remote Viewer comes back to this web port."""
    from backend import web_front
    from backend.auth import client_ip
    from backend.services import local_tls

    if not web_front.serving_tls():
        raise ApiError(409, "The desktop app needs Kiboto's built-in HTTPS.", "conflict", text=said("vmdesk_notls"))
    if _via_proxy(request):
        raise ApiError(
            409,
            "Open Kiboto by its own address on the home network to use the desktop app.",
            "conflict",
            text=said("vmdesk_via_proxy"),
        )
    if host.startswith("["):  # Remote Viewer can't read an IPv6 address in proxy=: the home IPv4
        host = _home_ipv4()
        if not host:
            raise ApiError(
                400, "Open Kiboto by its name or address and try again.", "bad_request", text=said("vmdesk_host")
            )
    port = vm_spice.host_port(request.headers.get("host", "")) or int((request.scope.get("server") or ("", 0))[1])
    try:
        ticket, password = spice_gate.issue(
            vm["id"], principal.user_id, principal.username, client_ip(request), "app", qmp
        )
    except RuntimeError:
        raise _no_password() from None
    return vm_spice.vv_through_kiboto(
        vm.get("name", vm["id"]),
        spice_gate.ticket_key(ticket),
        password,
        f"http://{host}:{port}",
        local_tls.ca_pem().decode("ascii"),
        vm_spice.port(_display(vm["id"])),
        usb=vm_spice.running_usb_slots(qmp) > 0,
    )


def _home_ipv4() -> str:
    from backend.hardware.net.topology import read_ip

    ip = str(read_ip() or "")
    return ip if ip.count(".") == 3 else ""


@router.post(
    "/vms/{vm_id}/spice/ticket",
    dependencies=[Depends(require_scope(*USE_SCOPES)), Depends(rate_limit("vm.spice", SPICE_PER_MIN, 60))],
)
def spice_ticket(
    vm_id: VmId, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A ticket for one "Screen with sound" session in the browser (ADR 0031): its channels open
    within 60 seconds, from this address only, and the machine's newest viewer takes it over. With
    the machine's SPICE password for this one session (in this answer only, never in an address), and
    `agent`: how the SPICE guest agent goes into the machine, for the window's hint when none answers."""
    from backend.auth import client_ip
    from backend.services import vm_qemu

    vm = _machine(vm_id)
    if not _running(vm):
        raise ApiError(409, "Start the machine first.", "conflict", text=said("vmdesk_stopped"))
    qmp = functools.partial(vm_qemu._qmp_command, vm_id)
    mode = vm_spice.running_spice(qmp)["mode"]
    if mode == "tcp":
        raise ApiError(409, "Restart the machine once to use this.", "conflict", text=said("vmdesk_spice_restart"))
    if mode != "unix":
        raise ApiError(
            409, "Turn on the desktop app for this machine and restart it.", "conflict", text=said("vmdesk_nospice")
        )
    try:
        ticket, password = spice_gate.issue(
            vm_id, principal.user_id, principal.username, client_ip(request), "browser", qmp
        )
    except RuntimeError:
        raise _no_password() from None
    return {
        "ticket": ticket,
        "ws_path": f"/api/vms/{vm_id}/spice/ws?ticket={ticket}",
        "password": password,
        "expires_in": spice_gate.TICKET_SECS,
        "agent": _spice_agent(vm),
    }


class _SpiceWs:
    """A browser's SPICE channel: binary WebSocket messages both ways."""

    def __init__(self, websocket: WebSocket) -> None:
        self.ws = websocket

    async def read(self) -> bytes:
        message = await self.ws.receive()
        if message.get("type") == "websocket.disconnect":
            return b""
        return message.get("bytes") or b""

    async def write(self, data: bytes) -> None:
        await self.ws.send_bytes(data)

    async def close(self, reason: str) -> None:
        await self.ws.close(code=1000 if reason == "closed" else 1008, reason=reason)


@router.websocket("/vms/{vm_id}/spice/ws")
async def spice_tunnel(websocket: WebSocket, vm_id: VmId):
    """One SPICE channel of "Screen with sound" (spice_gate): a ticket in the address, nothing else."""
    from backend import auth

    session = spice_gate.ticket_key(websocket.query_params.get("ticket") or "")
    if not session or spice_gate.machine_of(session, "browser") != vm_id:
        await websocket.close(code=1008, reason="expired")
        return
    if not auth.validate_websocket_origin(websocket, is_cookie_auth=False):
        await websocket.close(code=1008, reason="Forbidden origin")
        return
    asked = [s.strip() for s in websocket.headers.get("sec-websocket-protocol", "").split(",") if s.strip()]
    await websocket.accept(subprotocol="binary" if "binary" in asked else None)
    try:
        await spice_gate.attach(session, _SpiceWs(websocket), auth.client_ip(websocket))
    except (spice_gate.Refused, TimeoutError) as e:
        reason = e.reason if isinstance(e, spice_gate.Refused) else "refused"
        with contextlib.suppress(RuntimeError, OSError):
            await websocket.close(code=1008, reason=reason)
