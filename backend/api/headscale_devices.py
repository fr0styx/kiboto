"""People's devices on this NAS's own private network (services/headscale_devices.py, ADR 0029 H4):
each person's own list in My account, an administrator's view of a person in People, Add a device
(a 15-minute window with a single-use key), a pasted web sign-in link, and Remove.

Anyone signed in reaches their own devices; another person's need system:config (checked here).
Adults and administrators add their own devices; an administrator adds a kid's; guests none. The key
comes back only in the answer that opened the window (never stored by the browser: no-store)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import rate_limit

router = APIRouter(prefix="/network/headscale/devices", tags=["Network & Switching"])
ADMIN = Depends(require_scope("system:config"))


class HeadscaleDeviceFor(BaseModel):
    user_id: str | None = Field(default=None, max_length=64)  # another person's (administrators); empty: your own


class HeadscaleDeviceCode(HeadscaleDeviceFor):
    code: str = Field(min_length=8, max_length=600)  # the link the device showed, or its code


class HeadscaleDeviceRemove(HeadscaleDeviceFor):
    device_id: str | None = Field(default=None, max_length=20)  # one device
    every: bool = False  # every device of this person (device_id empty)


def _person(principal: AuthenticatedPrincipal, user_id: str | None, adding: bool = False) -> dict[str, Any]:
    from backend import users_db
    from backend.services import headscale_devices

    own = not user_id or user_id == principal.user_id
    admin = principal.has_scope("system:config")
    if not own and not admin:
        raise ApiError(403, "Only an administrator looks after another person's devices.", "forbidden")
    user = users_db.get_user_by_id(principal.user_id if own else str(user_id))
    if not user:
        raise ApiError(404, "No such person.", "not_found")
    if adding and own and not admin and not headscale_devices.may_add_own(user):
        raise ApiError(403, "An administrator adds your devices, in People.", "ask_an_admin")
    return user


def _peer(request: Request) -> str:
    return request.client.host if request.client else ""


async def _run(fn: Any, *args: Any) -> Any:
    from backend.services import headscale_api, headscale_devices

    try:
        return await asyncio.to_thread(fn, *args)
    except headscale_devices.DeviceError as e:
        raise ApiError(e.status, str(e), e.code) from None
    except headscale_api.HeadscaleApiError as e:
        raise ApiError(502, str(e), "server_refused") from None


@router.get("")
async def get_my_headscale_devices(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Your devices on this NAS's own private network (while its server is on), each with when it was
    last seen, and whether you may add one yourself."""
    from backend.services import headscale_devices

    user = _person(principal, None)
    st = await _run(headscale_devices.view, user)
    return {
        **st,
        "can_add": bool(st["group"]) and (headscale_devices.may_add_own(user) or principal.has_scope("system:config")),
    }


@router.get("/people/{user_id}", dependencies=[ADMIN])
async def get_person_headscale_devices(
    user_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A person's devices, for an administrator (People), with why the server refused the last access
    rules Kiboto wrote, if it did."""
    from backend.services import headscale_devices, headscale_state

    st = await _run(headscale_devices.view, _person(principal, user_id))
    return {**st, "can_add": bool(st["group"]), "rules_error": headscale_state.state()["policy_error"]}


@router.post("/add", dependencies=[Depends(rate_limit("headscale.device_add", 10, 60))])
async def post_headscale_device_add(
    req: HeadscaleDeviceFor,
    request: Request,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Opens Add a device for 15 minutes: the server's address and a single-use key for one device,
    shown only in this answer. Closing the window, or its end, makes an unused key stop working."""
    from backend.services import headscale_devices

    if principal.is_api_token:
        raise ApiError(403, "Add devices from Kiboto's own page.", "session_only")
    user = _person(principal, req.user_id, adding=True)
    response.headers["Cache-Control"] = "no-store"
    return await _run(headscale_devices.open_window, user, principal.username, _peer(request))


@router.post("/close")
async def post_headscale_device_close(
    req: HeadscaleDeviceFor, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Closes Add a device: its key, if unused, stops working at once."""
    from backend.services import headscale_devices

    user = _person(principal, req.user_id)
    return {"closed": await _run(headscale_devices.close_window, str(user["id"]))}


@router.post("/register", dependencies=[Depends(rate_limit("headscale.device_register", 10, 60))])
async def post_headscale_device_register(
    req: HeadscaleDeviceCode, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A device that signs in on a web page (iPhone, Apple TV) joins as this person's: paste the link it
    showed while Add a device is open. Answers with the device that joined."""
    from backend.services import headscale_devices

    user = _person(principal, req.user_id, adding=True)
    return {"device": await _run(headscale_devices.register, user, req.code, principal.username, _peer(request))}


@router.post("/remove", dependencies=[Depends(rate_limit("headscale.device_remove", 30, 60))])
async def post_headscale_device_remove(
    req: HeadscaleDeviceRemove, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Removes one device, or every device of the person (all): it must be added again to come back."""
    from backend.services import headscale_devices

    if not req.device_id and not req.every:
        raise ApiError(400, "Say which device, or all of them.", "no_device")
    user = _person(principal, req.user_id)
    gone = await _run(
        headscale_devices.remove, user, "" if req.every else str(req.device_id), principal.username, _peer(request)
    )
    return {"removed": gone}
