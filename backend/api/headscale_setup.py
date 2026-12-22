"""The router step of setting up Kiboto's own Headscale server (services/headscale_checks.py):
the checks this NAS makes by itself, letting the internet reach the server's two ports in Kiboto's
firewall, and the phone test (its page under /port-test/, its result under /api). Administrators
who may change settings only; the phone signs in like any page of Kiboto's."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import rate_limit

router = APIRouter(prefix="/network/headscale", tags=["Network & Switching"])
page_router = APIRouter(prefix="/port-test", include_in_schema=False)
ADMIN = Depends(require_scope("system:config"))


class HeadscaleOutsideIn(BaseModel):
    allow: bool  # the internet may reach TCP 443 and UDP 3478 (Kiboto's firewall), or not


class HeadscaleJoinIn(BaseModel):
    current_password: str | None = Field(default=None, max_length=1024)  # Kiboto OS: an admin's, for the container
    mfa_code: str | None = Field(default=None, max_length=64)


class HeadscaleOfferIn(BaseModel):
    home_network: bool | None = None  # administrators reach the home network through this NAS (H6)
    exit_node: bool | None = None  # administrators may use this NAS's internet connection (H6)


class HeadscalePhoneTestIn(BaseModel):
    https: bool  # https://<name>/health answered over mobile data
    stun: bool  # the relay's STUN on UDP 3478 told the phone its address


@router.get("/checks", dependencies=[ADMIN, Depends(rate_limit("headscale.checks", 12, 60))])
async def get_headscale_checks() -> dict[str, Any]:
    """Each check this NAS makes by itself for the router step, with a verdict (ok, warn, fail,
    skip): the server answers here, the firewall, other programs on its ports, a shared internet
    address (CGNAT) or a second router, Tailscale's report where it runs, and NAT loopback. Takes a
    few seconds. Reads the router over UPnP only to learn its internet address; nothing is changed."""
    from backend.services import headscale_checks

    return await asyncio.to_thread(headscale_checks.run)


@router.post("/outside", dependencies=[ADMIN])
async def post_headscale_outside(req: HeadscaleOutsideIn, request: Request) -> dict[str, Any]:
    """Lets the internet reach the server's two ports in Kiboto's firewall (or stops it). Allowing
    needs the server on; the ports count only while it is on."""
    from backend.services import firewall, headscale_state

    if req.allow and not headscale_state.is_on():
        raise ApiError(400, "Start the server first.", "headscale_off")
    peer = request.client.host if request.client else ""
    try:
        st = await asyncio.to_thread(
            firewall.save, firewall.state()["enabled"], {"headscale": req.allow}, asked_from=peer
        )
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_settings") from e
    except RuntimeError as e:
        raise ApiError(502, str(e), "firewall_not_loaded") from e
    return {"outside": bool(st["outside"].get("headscale")), "firewall_on": bool(st["enabled"])}


@router.get("/port-test", dependencies=[ADMIN])
def get_headscale_port_test() -> dict[str, Any]:
    """What the phone test needs (the server's name and ports) and its last result, kept a day. Reads a
    small file: FastAPI runs it in its thread pool."""
    from backend.services import headscale_checks, headscale_config, headscale_state

    st = headscale_state.state()
    return {
        "on": st["enabled"] is True,
        "hostname": st["hostname"],
        "ports": {"tcp": headscale_config.PORT, "udp": headscale_config.STUN_PORT},
        "result": headscale_checks.phone_result(),
    }


@router.post("/port-test", dependencies=[ADMIN, Depends(rate_limit("headscale.port_test", 20, 60))])
async def post_headscale_port_test(req: HeadscalePhoneTestIn) -> dict[str, Any]:
    """The phone test's result, sent by the phone once it is home again."""
    from backend.services import headscale_checks

    return {"result": await asyncio.to_thread(headscale_checks.record_phone, req.https, req.stun)}


@page_router.get("/", include_in_schema=False)
def port_test_page() -> Response:
    """The phone test's page. Its content policy lets it reach one more address: the server's own
    https://<name> (the test), nothing else."""
    from backend import config
    from backend.csp import policy
    from backend.services import headscale_checks, headscale_state

    try:
        with open(headscale_checks.page_file(config.STATIC_DIR), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return Response("Not found.", status_code=404, media_type="text/plain")
    csp = headscale_checks.page_policy(policy(), headscale_state.state()["hostname"])
    return HTMLResponse(
        text, headers={"Cache-Control": "no-cache", "Content-Security-Policy": csp, "Referrer-Policy": "no-referrer"}
    )


# ------------------------------------------------------------------------- this NAS joins (H3)
@router.get("/join", dependencies=[ADMIN])
async def get_headscale_join() -> dict[str, Any]:
    """Whether this NAS is on its own server's network, how Tailscale runs here, the Tailscale sign-in
    it can go back to, and what stops while it is on its own server (read live)."""
    from backend.services import headscale_join

    return await asyncio.to_thread(headscale_join.status)


async def _from_home(request: Request) -> str:
    """The caller's address; refused when it came over the private network, which the switch cuts."""
    from backend.services import peer_listener

    peer = request.client.host if request.client else ""
    if peer and await asyncio.to_thread(peer_listener.from_tailnet, peer):
        raise ApiError(409, "Switching moves this NAS to another private network: do it from home.", "from_tailnet")
    return peer


@router.post("/join", dependencies=[ADMIN, Depends(rate_limit("headscale.join", 10, 60))])
async def post_headscale_join(
    req: HeadscaleJoinIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Puts this NAS on its own server's network as a tagged device. An earlier Tailscale sign-in is
    kept as a second profile. On Kiboto OS an admin's password allows Tailscale's container when it is
    made (again)."""
    from backend.api.elevation_auth import reauth_from
    from backend.confirmations import confirm_or_raise
    from backend.errors import said
    from backend.hardware.net import tailscale
    from backend.services import elevation_password, headscale_join  # gitleaks:allow (module names, not a secret)

    peer = await _from_home(request)
    if not tailscale.installed():
        confirm_or_raise(request, principal, "network.tailscale_install", "tailscale")
    reauth = await asyncio.to_thread(reauth_from, principal, req.current_password, req.mfa_code)
    try:
        done = await asyncio.to_thread(headscale_join.join, reauth, principal.username, peer)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer("Tailscale", e.reasons, getattr(principal, "user_id", "") or "")
    except elevation_password.PasswordRefused as e:
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except headscale_join.JoinError as e:
        raise ApiError(409 if e.code in ("server_off", "by_hand") else 400, str(e), e.code) from None
    elevation_password.used(reauth)
    return done


@router.post("/back", dependencies=[ADMIN, Depends(rate_limit("headscale.back", 10, 60))])
async def post_headscale_back(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Back to the Tailscale sign-in kept when this NAS joined its own server (one tap, seconds)."""
    from backend.services import headscale_join

    peer = await _from_home(request)
    try:
        return await asyncio.to_thread(headscale_join.go_back, principal.username, peer)
    except headscale_join.JoinError as e:
        raise ApiError(409, str(e), e.code) from None


# ------------------------------------------------------------------- the pinned upgrade (H5)
@router.post("/upgrade", dependencies=[ADMIN, Depends(rate_limit("headscale.upgrade", 6, 300))])
async def post_headscale_upgrade(
    req: HeadscaleJoinIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Moves the server to the Headscale version this Kiboto pins. The new version is checked first,
    the old container and a copy of the server's state are kept, and a new version that does not
    answer goes back by itself (the answer says why). On Kiboto OS an admin's password allows the new
    container. Asked from home only: the server is stopped for a moment."""
    from backend.api.elevation_auth import reauth_from
    from backend.errors import said
    from backend.services import elevation_password, headscale_server, headscale_upgrade

    peer = await _from_home(request)
    reauth = await asyncio.to_thread(reauth_from, principal, req.current_password, req.mfa_code)
    try:
        done = await asyncio.to_thread(headscale_upgrade.upgrade, reauth, None, principal.username, peer)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer("Headscale", e.reasons, getattr(principal, "user_id", "") or "")
    except elevation_password.PasswordRefused as e:
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except headscale_server.HeadscaleError as e:
        raise ApiError(409 if e.code in ("headscale_off", "up_to_date", "busy") else 400, str(e), e.code) from None
    elevation_password.used(reauth)
    return done


# ------------------------------------------------- the home network and the home internet (H6)
@router.get("/offer", dependencies=[ADMIN])
async def get_headscale_offer() -> dict[str, Any]:
    """The names devices have on the private network (MagicDNS), and the two switches for
    administrators: the home network through this NAS and its internet connection, each off, waiting
    for the server, or on."""
    from backend.services import headscale_offer

    return await asyncio.to_thread(headscale_offer.status)


@router.post("/offer", dependencies=[ADMIN, Depends(rate_limit("headscale.offer", 20, 60))])
async def post_headscale_offer(
    req: HeadscaleOfferIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the home network and/or the home internet on or off, for administrators' devices only.
    Needs the server running and this NAS on its network; turning one off takes the offer and the
    server's approval away again."""
    from backend.services import headscale_offer

    peer = request.client.host if request.client else ""
    try:
        return await asyncio.to_thread(
            headscale_offer.change, req.home_network, req.exit_node, principal.username, peer
        )
    except headscale_offer.OfferError as e:
        raise ApiError(e.status, str(e), e.code) from None
