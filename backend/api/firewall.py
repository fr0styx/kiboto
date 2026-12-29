"""Host firewall settings (audit A13). See backend/services/firewall.py."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.errors import ApiError
from backend.services import firewall

router = APIRouter(tags=["Security"])


class FirewallIn(BaseModel):
    enabled: bool = False
    outside: dict[str, bool] = {}  # what the outside reaches; the home network reaches everything


class HomeIn(BaseModel):
    networks: list[str] = Field(
        default_factory=list,
        max_length=firewall.MAX_HOME,
        description="IPv4 networks beyond the private ranges that are home, like 198.51.100.0/24; empty: none",
    )


class HomeOut(BaseModel):
    """GET and PUT /security/firewall/home answer alike: PUT answers what GET says afterwards."""

    ask: bool = Field(description="Ask at sign-in which network is home: a public network was seen and not taken")
    seen: list[str] = Field(description="The public networks seen at the first start and not taken as home")
    let_in: list[str] = Field(
        description="The network this page alone was opened to at the machine's own screen, until its next restart"
    )
    public_home: list[str] = Field(
        description="Public networks recorded as home before the owner chose (the Security page warns)"
    )
    chosen: bool = Field(description="Whether the owner has said which network is home")
    home: list[str] = Field(
        description="The networks beyond the private ranges that are home now: the owner's choice, else those "
        "recorded at the first start. The private ranges are always home and are not listed; "
        "GET /api/security/firewall gives the whole home network"
    )


def _out(st: dict[str, Any]) -> dict[str, Any]:
    possible, why = firewall.capability()
    v4, v6 = firewall.home()
    return {
        **st,
        "possible": possible,
        "why_not": why,
        "home": [*v4, *v6],
        "rules": firewall.ruleset({**st, "enabled": True}),
        "trial": _trial(),  # turning it on, being tried: {seconds_left, timeout_sec}
        "home_question": firewall.home_question(st),  # OSIMAGE-9: ask which network is home, or warn
    }


def _trial() -> dict[str, Any] | None:
    try:
        return firewall.trial()
    except (OSError, RuntimeError, ValueError):
        return None  # the root service did not say: shown as no trial, the timer still runs


@router.get("/security/firewall", dependencies=[Depends(require_scope("system:view"))])
def get_firewall() -> dict[str, Any]:
    return _out(firewall.state())


@router.put("/security/firewall", dependencies=[Depends(require_scope("system:config"))])
def put_firewall(req: FirewallIn, request: Request) -> dict[str, Any]:
    # the address the connection itself comes from (a reverse proxy's, not its visitor's): that is
    # what the rules will see
    peer = request.client.host if request.client else ""
    try:
        out = _out(firewall.save(req.enabled, req.outside, asked_from=peer, trial=True))
        from backend.services import security_policy

        security_policy.note_badge_change()
        return out
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_settings", text=getattr(e, "text", None)) from e
    except RuntimeError as e:
        raise ApiError(502, str(e), "firewall_not_loaded") from e


@router.post("/security/firewall/keep", dependencies=[Depends(require_scope("system:config"))])
def keep_firewall() -> dict[str, Any]:
    """Keeps the firewall on after the trial of turning it on: this page still reaches the NAS."""
    try:
        out = _out(firewall.keep())
        from backend.services import security_policy

        security_policy.note_badge_change()
        return out
    except (RuntimeError, ValueError) as e:
        raise ApiError(502, str(e), "firewall_not_loaded") from e


@router.post("/security/firewall/back", dependencies=[Depends(require_scope("system:config"))])
def back_firewall() -> dict[str, Any]:
    """Turns the firewall off again before the trial's time is up."""
    try:
        out = _out(firewall.back())
        from backend.services import security_policy

        security_policy.note_badge_change()
        return out
    except (RuntimeError, ValueError) as e:
        raise ApiError(502, str(e), "firewall_not_loaded") from e


@router.get("/security/firewall/home", response_model=HomeOut, dependencies=[Depends(require_scope("system:view"))])
def get_home_network() -> dict[str, Any]:
    """The networks beyond the private ranges that are home now (`home`; the private ranges are not listed), and whether to ask or warn about a public one.

    Asks when a public network was seen at the first start and not taken as home; warns when a public
    network was recorded as home before the owner chose."""
    return firewall.home_question()


@router.put("/security/firewall/home", response_model=HomeOut, dependencies=[Depends(require_scope("system:config"))])
def put_home_network(req: HomeIn, request: Request) -> dict[str, Any]:
    """Sets the networks beyond the private ranges that are home (empty: none); answers what GET says afterwards."""
    peer = request.client.host if request.client else ""  # what the rules will see, as for the switch
    try:
        return firewall.home_question(firewall.set_home(req.networks, asked_from=peer))
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_settings", text=getattr(e, "text", None)) from e
    except RuntimeError as e:
        raise ApiError(502, str(e), "firewall_not_loaded") from e
