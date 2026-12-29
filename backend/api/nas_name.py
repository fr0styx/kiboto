"""Find the NAS by name on the home network (NFEAT-8)."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.confirmations import confirm_or_raise
from backend.services import nas_name, short_address

router = APIRouter(tags=["Network"])


class NasNameUpdate(BaseModel):
    enabled: bool | None = None
    name: str | None = Field(default=None, max_length=70)
    first: bool = Field(default=False, description="From the first setup: a name chosen before stays as it is")


class ShortAddressUpdate(BaseModel):
    on: bool


def _with_short(st: dict[str, Any]) -> dict[str, Any]:
    """The name's status with `short`: how the address without a number stands (Kiboto OS), or None."""
    from backend.hardware.net.topology import read_ip

    ip = str(read_ip() or "")
    here = st["address"] if st.get("enabled") and st.get("running") else ip
    short = short_address.look(ip)
    if short is None:
        return {**st, "short": None}
    from backend.tls_names import scheme

    return {**st, "short": {**short, "address": here, "scheme": scheme()}}


@router.get("/network/nas-name", dependencies=[Depends(require_scope("system:view"))])
async def get_nas_name() -> dict[str, Any]:
    """Whether the NAS answers to <name>.local, the name, the older names that still answer and the
    web address. `short`, on Kiboto OS: whether that name opens Kiboto without a number behind it, and
    the apps that use the short address instead."""
    return await asyncio.to_thread(lambda: _with_short(nas_name.status()))


@router.put("/network/short-address", dependencies=[Depends(require_scope("system:config"))])
async def put_short_address(req: ShortAddressUpdate) -> dict[str, Any]:
    """Kiboto OS: this machine's name opens Kiboto without a number behind it, on or off, from the home
    network and the tailnet only. An app that uses port 80 or 443 keeps it, and the address with the
    number always works. The answer is the one of GET /network/nas-name."""
    try:
        await asyncio.to_thread(short_address.set_on, req.on)
    except short_address.NotHere as e:
        raise HTTPException(status_code=409, detail="These settings belong to the system Kiboto runs on.") from e
    except (OSError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    await asyncio.to_thread(_tell_the_console)
    return await asyncio.to_thread(lambda: _with_short(nas_name.status()))


def _tell_the_console() -> None:
    from backend.services import console_screen

    try:
        console_screen.refresh()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[ShortAddress] the console's banner was not refreshed", exc_info=True)


@router.put("/network/nas-name", dependencies=[Depends(require_scope("system:config"))])
async def put_nas_name(
    req: NasNameUpdate, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the name on or off or changes it; the previous name keeps answering. Turning it on is
    confirmed first (428 until then): it runs a helper on the host's network."""
    cfg = nas_name.config()
    if req.enabled and not cfg["enabled"]:
        name = (req.name or cfg["name"]).strip().lower().removesuffix(".local")
        confirm_or_raise(request, principal, "network.nas_name", f"{name}.local")
    try:
        st = await asyncio.to_thread(nas_name.save, req.enabled, req.name, req.first)
        return await asyncio.to_thread(_with_short, st)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
