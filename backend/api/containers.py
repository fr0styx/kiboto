"""Light machines (LXC containers) in Virtual Machines: administrators only.

Offered where lxc_probe says they can run (Kiboto OS, or a Companion set up for them) and only when
"Light machines (containers)" is on in Virtual Machines Settings. GET /containers always answers, so
the page can tell; every other route answers 404 lxc_not_here or 409 lxc_off then. Root does each
step (the host door's lxc.* operations on Kiboto OS) and checks every choice again.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, WebSocket
from pydantic import BaseModel, ConfigDict, Field

from backend.api.elevation_auth import check_person
from backend.auth import (
    CLIENT_IP_CTX,
    CLIENT_UA_CTX,
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    require_scope,
)
from backend.errors import ApiError, error_response
from backend.services import (
    elevation_password,
    lxc_desktop,
    lxc_machines,
    lxc_probe,
    lxc_screen,
    night_machines,
    vm_household,
)
from backend.users_db import log_security_event

router = APIRouter(prefix="/containers", tags=["Virtual Machines"])
ADMIN = [Depends(require_scope("system:config"))]
NAME = r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$"


class LightMachineShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(..., min_length=2, max_length=1024, description="A shared folder this administrator may open.")
    target: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", description="Shown inside at /mnt/<target>.")
    read_only: bool = True


class LightMachineDisk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field("", pattern=r"^(d[1-8])?$", description="'' for a new disk; d1..d8 for one it has.")
    path: str = Field(..., min_length=2, max_length=256, description="Where it is mounted inside, like /srv/data.")
    size_gb: int = Field(0, ge=0, le=65536, description="Its size limit (ZFS pools only); 0 for none.")
    read_only: bool = False
    backup: bool = True


class LightMachineNic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    network: str = Field("nat", max_length=15)
    name: str = Field(..., pattern=r"^[a-z][a-z0-9]{0,14}$", description="Its name inside, like eth0.")
    mac: str = Field("", max_length=17, description="'' for one Kiboto picks (the same at every start).")
    vlan: int = Field(0, ge=0, le=4094)
    mtu: int = Field(0, ge=0, le=9000, description="0: the network's own.")
    rate_mbps: int = Field(0, ge=0, le=100000, description="0: no limit.")
    up: bool = True
    ip4: Literal["dhcp", "static", "off"] = "dhcp"
    ip4_address: str = Field("", max_length=50, description="With its /prefix, when static.")
    gw4: str = Field("", max_length=50)
    ip6: Literal["auto", "dhcp", "static", "off"] = "auto"
    ip6_address: str = Field("", max_length=50)
    gw6: str = Field("", max_length=50)


class LightMachineDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(..., max_length=160, description="A device from the choices' devices.")
    uid: int = Field(0, ge=0, le=65535, description="Its owner inside.")
    gid: int = Field(0, ge=0, le=65535, description="Its group inside.")
    mode: int = Field(0o660, ge=0, le=0o777)
    read_only: bool = False


class LightMachineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., pattern=NAME)
    distro: str = Field(..., max_length=20)
    release: str = Field(..., max_length=20)
    serial: str = Field(..., max_length=20, description="The build the signed image list names now.")
    pool: str = Field("", max_length=1024, description="A pool's folder from the choices ('' in Companion).")
    cpus: int = Field(1, ge=1, le=256)
    memory_mb: int = Field(1024, ge=128, le=1 << 20)
    network: str = Field("nat", max_length=15)
    shares: list[LightMachineShare] = Field(default_factory=list, max_length=16)
    nesting: bool = Field(False, description="Allow Docker inside (nesting): weakens the wall to the NAS.")
    autostart: bool = False
    keyctl: bool | None = Field(None, description="Allow keyctl inside; unset: on only with Docker inside.")


class LightMachineChange(BaseModel):
    """Every setting may be left out (unchanged). Privileged turned on or a device given needs the
    administrator's password (current_password, mfa_code), which root checks again."""

    model_config = ConfigDict(extra="forbid")
    cpus: int | None = Field(None, ge=1, le=256)
    memory_mb: int | None = Field(None, ge=128, le=1 << 20)
    network: str | None = Field(None, max_length=15)
    shares: list[LightMachineShare] | None = Field(None, max_length=16)
    nesting: bool | None = None
    autostart: bool | None = None
    cpu_limit: float | None = Field(None, ge=0, le=256, description="Processors at most; 0 for none.")
    cpu_weight: int | None = Field(None, ge=1, le=10000, description="Its share when processors are busy (100).")
    pids_max: int | None = Field(None, ge=128, le=65536, description="Processes and threads at most (4096).")
    swap_mb: int | None = Field(None, ge=-1, le=1 << 20, description="-1: no limit.")
    disk_gb: int | None = Field(None, ge=0, le=65536, description="Its disk's size limit (only grows); 0: none.")
    disks: list[LightMachineDisk] | None = Field(None, max_length=8)
    nics: list[LightMachineNic] | None = Field(None, max_length=8)
    hostname: str | None = Field(None, max_length=253)
    nameservers: list[str] | None = Field(None, max_length=3)
    search_domain: str | None = Field(None, max_length=253)
    start_order: int | None = Field(None, ge=0, le=1000)
    start_delay: int | None = Field(None, ge=0, le=600)
    stop_timeout: int | None = Field(None, ge=10, le=600)
    protection: bool | None = None
    timezone: str | None = Field(None, max_length=64)
    console: bool | None = None
    tty_count: int | None = Field(None, ge=-1, le=6)
    keyctl: bool | None = None
    fuse: bool | None = None
    mknod: bool | None = None
    mounts: list[Literal["nfs", "cifs"]] | None = Field(None, max_length=2)
    devices: list[LightMachineDevice] | None = Field(None, max_length=8)
    privileged: bool | None = None
    notes: str | None = Field(None, max_length=8000)
    tags: list[str] | None = Field(None, max_length=12)
    current_password: str = Field("", max_length=1024, description="Only for Privileged or a device.")
    mfa_code: str = Field("", max_length=64)


PERMIT_WHY = (
    "From POST /api/terminal/light/{name}/permit for this purpose; not needed while the administrator's password"
    " is remembered in this session or the asking is off."
)


class LightDesktopIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str = Field(..., min_length=1, max_length=32, description="Signs in on Screen and over Remote Desktop.")
    password: str = Field(
        "", max_length=lxc_desktop.PASSWORD_MAX, description="A new user's password ('' keeps an existing user's)."
    )
    permit: str = Field("", max_length=128, description=PERMIT_WHY)


class LightPermitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permit: str = Field("", max_length=128, description=PERMIT_WHY)


class LightMachineStop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False


def _usable() -> None:
    try:
        lxc_machines.usable()
    except lxc_machines.Unavailable as e:
        if e.why == "off":
            raise ApiError(409, str(e), "lxc_off") from None
        raise ApiError(404, str(e), "lxc_not_here") from None


async def _do(fn: Any, *args: Any) -> Any:
    """A step in a worker thread, its refusals said as the page reads them."""
    await asyncio.to_thread(_usable)
    try:
        return await asyncio.to_thread(fn, *args)
    except lxc_machines.NameTaken as e:
        raise ApiError(409, str(e), "lxc_name_taken") from None
    except LookupError as e:
        raise ApiError(404, str(e), "lxc_not_found") from None
    except PermissionError as e:  # root did not take the administrator's password
        raise ApiError(403, str(e)[-300:] or "The password is not right.", "reauth_failed") from None
    except ValueError as e:
        raise ApiError(400, str(e), "lxc_refused", text=getattr(e, "text", None)) from None
    except (OSError, RuntimeError) as e:
        raise ApiError(502, str(e)[-300:], "lxc_failed") from None


@router.get("", dependencies=ADMIN)
async def list_containers(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The light machines, and whether they can run here (here, why) and are turned on (on). One
    being made says how far it is (stage: "download" while the image is fetched and its signature
    checked, then "unpack"); one whose making failed says why (error, root's own words)."""
    st = await asyncio.to_thread(lxc_probe.status)
    on = bool((await asyncio.to_thread(vm_household.read))["containers"])
    found: list[dict[str, Any]] = []
    if st["here"] and on:
        try:
            found = await asyncio.to_thread(lxc_machines.containers)
            from backend.api.terminal import is_terminal_admin

            if not is_terminal_admin(principal):
                for row in found:
                    row["terminal"] = False
        except (OSError, RuntimeError, ValueError) as e:
            raise ApiError(502, str(e)[-300:], "lxc_failed") from None
    return {"here": st["here"], "on": on, "why": st["why"], "edition": st["edition"], "containers": found}


@router.get("/choices", dependencies=ADMIN)
async def container_choices(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """What a new light machine may get: the signed list's images, pools (each with its free space
    from the last reading, or null; a sleeping pool is not woken), networks, limits and the shared
    folders this administrator may give."""
    return await _do(lxc_machines.choices, lxc_machines.may_use_for(principal))


@router.post("", dependencies=ADMIN, status_code=202)
async def create_container(
    body: LightMachineIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts making a light machine from the signed image list; the list says "creating" until done."""
    data = body.model_dump()
    pool, serial = data.pop("pool"), data.pop("serial")
    if data["keyctl"] is None:
        data["keyctl"] = data["nesting"]  # Docker inside needs it; otherwise off
    spec = await _do(lxc_machines.check_new, data, pool, serial, lxc_machines.may_use_for(principal))
    return await _do(lxc_machines.create, spec, pool, serial, principal.username)


@router.patch("/{name}", dependencies=ADMIN)
async def change_container(
    name: str, body: LightMachineChange, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """New settings, used from the next start (a disk's size and new extra disks at once). Turning
    Privileged on or giving a device answers 409 elevation_needs_password until the body has the
    administrator's password; the change is then logged in Activity."""
    _name(name)
    changes = body.model_dump(exclude_none=True, exclude={"current_password", "mfa_code"})
    risky = await _do(lxc_machines.risky_changes, name, changes)
    if not risky:
        return await _do(lxc_machines.configure, name, changes, lxc_machines.may_use_for(principal))
    if not body.current_password:
        return error_response(
            409,
            RISKY_WHY,
            error="elevation_needs_password",
            app=name,
            reasons=risky,
            code_needed=elevation_password.has_code(principal.user_id),
        )
    confirmation = await asyncio.to_thread(check_person, principal, body.current_password, body.mfa_code)
    admin = (principal.user_id, body.current_password)
    try:
        got = await _do(lxc_machines.configure, name, changes, lxc_machines.may_use_for(principal), admin)
    except ApiError:
        await asyncio.to_thread(_log_risky, principal, name, risky, "failure")
        raise
    await asyncio.to_thread(elevation_password.used, confirmation)
    await asyncio.to_thread(_log_risky, principal, name, risky, "success")
    return got


RISKY_WHY = "Privileged and devices give the light machine part of this Kiboto: your password is needed."


def _log_risky(principal: AuthenticatedPrincipal, name: str, risky: list[str], status: str) -> None:
    """Activity's line for Privileged or a device: who, which machine, what (never the password)."""
    log_security_event(
        "lxc.settings.risky",
        status,
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"name": name, "what": risky},
    )


@router.post("/{name}/start", dependencies=ADMIN)
async def start_container(name: str) -> dict[str, Any]:
    out = await _do(lxc_machines.start, _name(name))
    await asyncio.to_thread(lxc_desktop.renew_later, name)  # an older desktop's screen moves to its socket
    return out


@router.post("/{name}/stop", dependencies=ADMIN)
async def stop_container(name: str, body: LightMachineStop | None = None) -> dict[str, Any]:
    """Shuts the light machine down (a minute), or turns it off at once with force."""
    await asyncio.to_thread(night_machines.in_a_persons_hands, light=_name(name))
    return await _do(lxc_machines.stop, _name(name), bool(body and body.force))


@router.post("/{name}/restart", dependencies=ADMIN)
async def restart_container(name: str) -> dict[str, Any]:
    out = await _do(lxc_machines.restart, _name(name))
    await asyncio.to_thread(lxc_desktop.renew_later, name)
    return out


@router.delete("/{name}", dependencies=ADMIN)
async def delete_container(name: str, keep_disk: bool = Query(False)) -> dict[str, Any]:
    """Deletes a stopped light machine; with keep_disk its disk stays on the pool."""
    return await _do(lxc_machines.delete, _name(name), keep_disk)


@router.post("/{name}/desktop", dependencies=ADMIN, status_code=202)
async def add_desktop(
    name: str, body: LightDesktopIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Add a desktop: Xfce, a screen (TigerVNC) and Remote Desktop (xrdp) installed inside the running Debian or
    Ubuntu machine from its own package servers, as a job. The password never comes back or goes to a log. Asks the
    administrator's password as a light machine's terminal does (409 elevation_needs_password without a permit)."""
    if refused := await _light_refused(principal, _name(name), "desktop", body.permit):
        return refused
    job = await _do(lxc_desktop.start_add, name, body.user, body.password, principal.username)
    await _logged(principal, "lxc.desktop.add", name, body.user)
    return {"job_id": job}


@router.delete("/{name}/desktop", dependencies=ADMIN, status_code=202)
async def remove_desktop(
    name: str,
    body: LightPermitIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Remove the desktop: its services stopped and its packages uninstalled inside the machine (the user stays).
    Asks the administrator's password as Add a desktop does."""
    if refused := await _light_refused(principal, _name(name), "desktop", body.permit if body else ""):
        return refused
    job = await _do(lxc_desktop.start_remove, name, principal.username)
    await _logged(principal, "lxc.desktop.remove", name, "")
    return {"job_id": job}


async def _light_refused(principal: AuthenticatedPrincipal, name: str, purpose: str, permit: str) -> Any:
    """None when this administrator may go on (light_pass.allowed: their permit for this, or the password remembered
    in this session, or the asking off); else the 409 that asks for the password, as a terminal's permit does."""
    from backend.api.terminal import light_password_needed
    from backend.services import light_pass

    if await asyncio.to_thread(light_pass.allowed, principal, name, purpose, permit):
        return None
    return light_password_needed(principal, name, purpose)


async def _logged(principal: AuthenticatedPrincipal, event: str, name: str, user: str) -> None:
    details = {"name": name, **({"user": user} if user else {})}
    await asyncio.to_thread(
        log_security_event,
        event,
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        details=details,
    )


@router.post("/{name}/screen/token", dependencies=ADMIN)
async def screen_token(
    name: str, body: LightPermitIn | None = None, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """A single-use ticket (a minute) that opens this machine's Screen for this administrator, and only this one.
    Asks the administrator's password as a light machine's terminal does (409 elevation_needs_password)."""
    from backend.api.terminal import is_terminal_admin

    if not is_terminal_admin(principal):
        raise ApiError(403, "Only administrators can open a light machine's screen.", "lxc_refused")
    row = await _do(lxc_machines.one, _name(name))
    if (row.get("desktop") or {}).get("state") != "on":
        raise ApiError(409, f"{name} has no desktop. Add one first.", "lxc_no_desktop")
    if refused := await _light_refused(principal, name, "screen", body.permit if body else ""):
        return refused
    ticket = lxc_screen.issue(principal.user_id, name)
    return {"ticket": ticket, "ws_url": f"/api/containers/{name}/screen/ws?screen={ticket}", "expires_in": 60}


@router.websocket("/{name}/screen/ws")
async def screen_ws(websocket: WebSocket, name: str) -> None:
    """The machine's screen for the console viewer (noVNC): Kiboto connects to the screen's socket in the machine's
    disk (never over the network) and gives its password there; the browser never has it. Another machine's ticket
    never opens this one."""
    from backend.api.terminal import admin_websocket

    who = await admin_websocket(websocket)
    if isinstance(who, tuple):
        await websocket.close(code=who[0], reason=who[1])
        return
    import re

    ticket = websocket.query_params.get("screen") or ""
    if not who or not re.fullmatch(NAME, name) or not lxc_screen.take(ticket, who.user_id, name):
        await websocket.close(code=1008, reason="Unauthorized or expired screen ticket")
        return
    asked = [p.strip() for p in websocket.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    await websocket.accept(subprotocol="binary" if "binary" in asked else None)
    try:
        await asyncio.to_thread(lxc_machines.usable)
        row = await asyncio.to_thread(lxc_machines.one, name)
        password = await asyncio.to_thread(lxc_desktop.screen_password, name)
        disk = await asyncio.to_thread(lxc_machines.disk_of, name) if row.get("state") == "running" else ""
    except (lxc_machines.Unavailable, LookupError, OSError, RuntimeError, ValueError):
        await websocket.close(code=1011, reason="The light machine is not there")
        return
    if row.get("state") != "running" or not disk or not password:
        await websocket.close(code=1011, reason="The light machine is not running, or has no desktop")
        return
    await asyncio.to_thread(
        log_security_event,
        "lxc.screen.opened",
        "success",
        actor_id=who.user_id,
        actor_username=who.username,
        actor_ip=client_ip(websocket),
        details={"name": name},
    )
    await asyncio.to_thread(lxc_desktop.renew_later, name)  # an older desktop's screen moves to its socket
    await lxc_screen.serve(websocket, disk, lxc_desktop.SCREEN_SOCKET, password)


def _name(name: str) -> str:
    import re

    if not re.fullmatch(NAME, name):
        raise ApiError(400, "A light machine's name uses small letters, digits and dashes.", "lxc_refused")
    return name
