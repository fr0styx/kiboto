"""Light machines (LXC containers) in Virtual Machines: administrators only.

Offered where lxc_probe says they can run (Kiboto OS, or a Companion set up for them) and only when
"Light machines (containers)" is on in Virtual Machines Settings. GET /containers always answers, so
the page can tell; every other route answers 404 lxc_not_here or 409 lxc_off then. Root does each
step (the host door's lxc.* operations on Kiboto OS) and checks every choice again.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import lxc_machines, lxc_probe, vm_household

router = APIRouter(prefix="/containers", tags=["Virtual Machines"])
ADMIN = [Depends(require_scope("system:config"))]
NAME = r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$"


class LightMachineShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(..., min_length=2, max_length=1024, description="A shared folder this administrator may open.")
    target: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", description="Shown inside at /mnt/<target>.")
    read_only: bool = True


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


class LightMachineChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cpus: int | None = Field(None, ge=1, le=256)
    memory_mb: int | None = Field(None, ge=128, le=1 << 20)
    network: str | None = Field(None, max_length=15)
    shares: list[LightMachineShare] | None = Field(None, max_length=16)
    nesting: bool | None = None
    autostart: bool | None = None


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
    spec = await _do(lxc_machines.check_new, data, pool, serial, lxc_machines.may_use_for(principal))
    return await _do(lxc_machines.create, spec, pool, serial, principal.username)


@router.patch("/{name}", dependencies=ADMIN)
async def change_container(
    name: str, body: LightMachineChange, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """New processors, memory, network, shared folders, Docker inside or start with the NAS, used
    from the next start."""
    _name(name)
    changes = body.model_dump(exclude_none=True)
    return await _do(lxc_machines.configure, name, changes, lxc_machines.may_use_for(principal))


@router.post("/{name}/start", dependencies=ADMIN)
async def start_container(name: str) -> dict[str, Any]:
    return await _do(lxc_machines.start, _name(name))


@router.post("/{name}/stop", dependencies=ADMIN)
async def stop_container(name: str, body: LightMachineStop | None = None) -> dict[str, Any]:
    """Shuts the light machine down (a minute), or turns it off at once with force."""
    return await _do(lxc_machines.stop, _name(name), bool(body and body.force))


@router.post("/{name}/restart", dependencies=ADMIN)
async def restart_container(name: str) -> dict[str, Any]:
    return await _do(lxc_machines.restart, _name(name))


@router.delete("/{name}", dependencies=ADMIN)
async def delete_container(name: str, keep_disk: bool = Query(False)) -> dict[str, Any]:
    """Deletes a stopped light machine; with keep_disk its disk stays on the pool."""
    return await _do(lxc_machines.delete, _name(name), keep_disk)


def _name(name: str) -> str:
    import re

    if not re.fullmatch(NAME, name):
        raise ApiError(400, "A light machine's name uses small letters, digits and dashes.", "lxc_refused")
    return name
