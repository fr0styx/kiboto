"""Friends' Kiboto (ADR 0028): the household switch, pairing friends' boxes (F2) and friends on another
network through Headscale (F3: the health of their tunnels and nodes). Off by default.

Reading needs system:view; every change system:config. Making an invite, giving a friend's box
more trust and making a new box key also need a superadmin's own password (as a settings restore
does); giving less, unpairing and blocking take effect at once."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, is_person_session, require_scope
from backend.errors import ApiError
from backend.services import fed_pairing, fed_tunnel, federation, peer_link

router = APIRouter(tags=["Federation"])
VIEW = [Depends(require_scope("system:view"))]
CHANGE = [Depends(require_scope("system:config"))]
PEER = r"^[a-f0-9]{16}$"
# a refusal's HTTP status by its key; every other one is 400
STATUS = {
    "off": 409,
    "port_taken": 409,
    "no_tailnet": 409,
    "too_many": 409,
    "already": 409,
    "key_waiting": 409,
    "no_server": 409,
    "not_joined": 409,
    "policy": 409,
    "server_down": 503,
    "no_docker": 503,
    "tunnel": 502,
    "headscale": 502,
    "not_found": 404,
    "no_invite": 410,
    "expired": 410,
    "busy": 429,
    "unreachable": 502,
    "refused": 502,
}


def _refused(e: peer_link.LinkError) -> ApiError:
    return ApiError(STATUS.get(e.key, 400), str(e), f"fed_{e.key}")


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except peer_link.LinkError as e:
        raise _refused(e) from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


async def _superadmin_password(request: Request, typed: str) -> None:
    """A superadmin signed in as a person, who typed their own password (wrong ones count toward a
    lock of the account's tries, and are written to the security log)."""
    from backend.api.auth import (
        authenticated_user,
        clear_failures,
        lockout_remaining,
        recheck_signin,
        register_failure,
    )
    from backend.users_db import log_security_event

    user = authenticated_user(request)
    if not user or user.get("role_id") != "superadmin" or not is_person_session(user):
        raise ApiError(403, "Only a superadmin signed in to Kiboto can do this.", "fed_superadmin")
    key = f"federation:{user['id']}"
    wait = lockout_remaining(key)
    if wait > 0:
        raise ApiError(429, f"Too many wrong passwords. Try again in {wait}s.", "fed_busy")
    if not await recheck_signin(user, typed):
        register_failure(key, is_ip=False)
        log_security_event(
            "federation.password_refused", "failure", actor_id=user["id"], actor_username=user["username"]
        )
        raise ApiError(403, "That password isn't right.", "invalid_credentials")
    clear_failures(key)


@router.get("/federation", dependencies=VIEW)
async def get_federation() -> dict[str, Any]:
    """Whether Friends' Kiboto is on, this box's fingerprint, the listener on port 8095, each
    linked box (name, origin, what it may do here, its day key's number, the last contact), and the
    friends' boxes: open invites (id and expiry), pairings waiting for the check numbers, blocked boxes."""
    return await asyncio.to_thread(federation.status)


class SwitchIn(BaseModel):
    enabled: bool


@router.put("/federation", dependencies=CHANGE)
async def put_federation(
    req: SwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns Friends' Kiboto on or off. On: this box's key is made (once), port 8095 listens for
    the tailnet only, and boxes paired with a code move onto sealed messages when theirs is on too.
    409 fed_port_taken when another program holds port 8095."""
    return await _run(federation.set_enabled, req.enabled, _actor(principal))


class PasswordIn(BaseModel):
    current_password: str = Field(default="", max_length=256)


class InviteIn(PasswordIn):
    how: str = Field(default="", pattern=r"^(|tailnet|headscale)$")


@router.post("/federation/invites", dependencies=CHANGE)
async def post_invite(
    req: InviteIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A new invite for a friend's box (a superadmin's password): its text, to send privately or show
    as a QR code; it works once, for 24 hours. Shown this once: the page never gets it again. `how`:
    tailnet (the same tailnet), headscale (a friend on another network joins this NAS's own server as
    one tagged node), or empty for headscale where this box can host."""
    await _superadmin_password(request, req.current_password)
    return await _run(fed_pairing.make_invite, _actor(principal), req.how)


@router.get("/federation/tunnels", dependencies=VIEW)
async def get_tunnels() -> dict[str, Any]:
    """Friends on another network: whether this box can host them on its own Headscale (and why not),
    each friend's node on it, and each tunnel to a friend's network (running, signed in, friend online)."""
    return await _run(federation.health)


@router.post("/federation/friends/{peer}/tunnel/restart", dependencies=CHANGE)
async def post_tunnel_restart(peer: str = Path(pattern=PEER)) -> dict[str, Any]:
    """Starts the tunnel to that friend's network again."""
    await _run(fed_tunnel.restart, peer)
    return {"ok": True}


@router.delete("/federation/invites/{invite_id}", dependencies=CHANGE)
async def delete_invite(invite_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> Any:
    """Withdraws an open invite."""
    if not await asyncio.to_thread(fed_pairing.withdraw, invite_id, _actor(principal)):
        raise ApiError(404, "No open invite with that id.", "fed_not_found")
    return {"ok": True}


class JoinIn(BaseModel):
    invite: str = Field(min_length=10, max_length=600)


@router.post("/federation/join", dependencies=CHANGE)
async def post_join(req: JoinIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> Any:
    """Takes a friend's invite: asks their box, and answers the check numbers to read on a call."""
    return await _run(fed_pairing.join, req.invite, _actor(principal))


class ConfirmIn(BaseModel):
    match: bool


@router.post("/federation/waiting/{peer}", dependencies=CHANGE)
async def post_confirm(
    req: ConfirmIn, peer: str = Path(pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """The owner compared the check numbers on a call: they match (the boxes are paired once both
    owners said so) or they don't (the pairing is dropped)."""
    return await _run(fed_pairing.confirm, peer, req.match, _actor(principal))


class TrustIn(BaseModel):
    grants: list[str] = Field(default_factory=list, max_length=8)
    current_password: str = Field(default="", max_length=256)


@router.put("/federation/friends/{peer}/trust", dependencies=CHANGE)
async def put_trust(
    req: TrustIn,
    request: Request,
    peer: str = Path(pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """What a friend's box may do here: backups, sharing, household. Giving more needs a
    superadmin's password; giving less is immediate."""
    if await _run(fed_pairing.raises, peer, req.grants):
        await _superadmin_password(request, req.current_password)
    return {"grants": await _run(fed_pairing.set_trust, peer, req.grants, _actor(principal))}


@router.post("/federation/friends/{peer}/renew", dependencies=CHANGE)
async def post_renew(
    peer: str = Path(pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """A new link key with that friend's box, over the link it has."""
    await _run(fed_pairing.renew, peer, _actor(principal))
    return {"ok": True}


@router.post("/federation/friends/{peer}/block", dependencies=CHANGE)
async def post_block(
    peer: str = Path(pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Blocks a friend's box (stolen or misbehaving): unpaired at once, not told, and its box key can
    never pair with this box again."""
    return {"fingerprint": await _run(fed_pairing.block, peer, _actor(principal))}


@router.delete("/federation/friends/{peer}", dependencies=CHANGE)
async def delete_friend(
    peer: str = Path(pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Unpairs a friend's box; it is told when it can be reached ("told": false when it could not)."""
    return {"told": await _run(fed_pairing.unpair, peer, _actor(principal))}


@router.post("/federation/box-key", dependencies=CHANGE)
async def post_box_key(
    req: PasswordIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Makes a new box key (a superadmin's password): every linked box is told, signed by the old
    key; those away are told when they are back (the old key signs for them for 30 days)."""
    await _superadmin_password(request, req.current_password)
    fp = await _run(peer_link.new_box_key, _actor(principal))
    told = await asyncio.to_thread(peer_link.tell_new_key_due)
    return {"fingerprint": fp, "told": told}
