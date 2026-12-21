"""The router step of setting up Kiboto's own Headscale server (services/headscale_checks.py):
the checks this NAS makes by itself, letting the internet reach the server's two ports in Kiboto's
firewall, and the phone test (its page under /port-test/, its result under /api). Administrators
who may change settings only; the phone signs in like any page of Kiboto's."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from backend.auth import require_scope
from backend.errors import ApiError
from backend.rate_limit import rate_limit

router = APIRouter(prefix="/network/headscale", tags=["Network & Switching"])
page_router = APIRouter(prefix="/port-test", include_in_schema=False)
ADMIN = Depends(require_scope("system:config"))


class HeadscaleOutsideIn(BaseModel):
    allow: bool  # the internet may reach TCP 443 and UDP 3478 (Kiboto's firewall), or not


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
