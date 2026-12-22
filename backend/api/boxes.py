"""Several Kiboto boxes from one place (ADR 0030): the managed box's routes (M1) and the Boxes window's (M2).

The switch "Manage several boxes" and what each household box may do here. Giving (watch, manage, or
managing again after a pause) needs a SuperAdmin of this box, signed in as a person, with their own
password and a confirmation; taking back and Pause need only `system:config` and work at once. Turning
the switch on asks the administrator's password; turning it off does not."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

import backend.api.boxes_doers  # noqa: F401  (M5: Kiboto's update, power and scrub as actions)
from backend import box_session, rate_limit
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    is_person_session,
    refuse_unless_person,
    require_scope,
)
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError
from backend.services import (
    boxes,
    boxes_act,
    boxes_ask,
    boxes_console,
    boxes_pair,
    boxes_pass,
    boxes_power,
    boxes_update_all,
    peer_link,
)

router = APIRouter(tags=["Boxes"])

PASSWORD_NEEDED = "admin_password_needed"  # the frontend asks for the password and sends again (admin-password.js)
_BOX_ID = re.compile(r"^[a-f0-9]{16}$")
_STATUS = {"not_linked": 404, "not_household": 403, "too_many": 409, "off": 409}


def _refused(e: peer_link.LinkError) -> ApiError:
    return ApiError(_STATUS.get(e.key, 400), str(e), f"boxes_{e.key}")


def _check_password(principal: AuthenticatedPrincipal, password: str, superadmin: bool) -> None:
    """The person's own password, asked again; a SuperAdmin of this box when `superadmin`. 409 when
    no password came (the page asks for it), 403 when it is wrong, 429 after too many wrong ones."""
    from backend.passwords import verify_password
    from backend.services import login_lockout
    from backend.users_db import get_user_by_id

    refuse_unless_person(principal)
    user = get_user_by_id(principal.user_id) if principal.user_id else None
    if not user or user.get("status", "active") != "active":
        raise ApiError(403, "Sign in again first.", "reauth_failed")
    if superadmin and user.get("role_id") != "superadmin":
        raise ApiError(403, "Only a SuperAdmin of this box can allow this.", "boxes_superadmin_only")
    if not password:
        raise ApiError(409, "Confirm with your own password.", PASSWORD_NEEDED)
    key = f"boxes:{user['id']}"
    if login_lockout.remaining(key) > 0:
        raise ApiError(429, "Too many wrong passwords: wait a few minutes.", "rate_limited")
    stored = user.get("password_hash") or ""
    if not (stored and verify_password(password, stored)):
        login_lockout.register_failure(key)
        boxes.audit("boxes.password_refused", principal.username, "")
        raise ApiError(403, "That password isn't right.", "reauth_failed")
    login_lockout.clear(key)


@router.get("/boxes/managers", dependencies=[Depends(require_scope("system:config"))])
async def get_managers(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Manage several boxes: whether it is on, this box's fingerprint, and each linked box of the
    household with what it may do here (watch, manage, paused). `can_give`: whether this person may
    give (a SuperAdmin signed in as a person). Friends' boxes are never listed."""
    out = await asyncio.to_thread(boxes.status)
    out["can_give"] = principal.role_id == "superadmin" and not principal.is_api_token
    return out


class SwitchIn(BaseModel):
    enabled: bool
    current_password: str = Field("", max_length=256)


@router.post("/boxes/switch", dependencies=[Depends(require_scope("system:config"))])
async def post_switch(
    req: SwitchIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns Manage several boxes on (with the administrator's own password: 409 until it comes) or
    off (at once: every watch and manage call is refused from then on)."""
    if req.enabled and not peer_link.boxes_enabled():
        await asyncio.to_thread(_check_password, principal, req.current_password, False)
    return await asyncio.to_thread(boxes.set_enabled, req.enabled, principal.username, client_ip(request))


class GrantsIn(BaseModel):
    watch: bool
    manage: bool
    paused: bool = False
    current_password: str = Field("", max_length=256)


@router.post("/boxes/managers/{box_id}", dependencies=[Depends(require_scope("system:config"))])
async def post_grants(
    box_id: str, req: GrantsIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """What that household box may do here. Giving watch or manage, or managing again after a pause,
    needs a SuperAdmin's own password (409 until it comes) and a confirmation (428 boxes.give_manage);
    taking back and pausing happen at once. 403 boxes_not_household for a friend's box."""
    rec = peer_link.link(box_id) if len(box_id) == 16 else None
    if rec is None:
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")
    if not peer_link.household(rec):
        raise ApiError(403, "Only the household's own boxes can watch or manage this one.", "boxes_not_household")
    if boxes.widens(rec, req.watch, req.manage, req.paused):
        if not peer_link.boxes_enabled():
            raise ApiError(409, "Turn on Manage several boxes first.", "boxes_off")
        await asyncio.to_thread(_check_password, principal, req.current_password, True)
        confirm_or_raise(request, principal, "boxes.give_manage", str(rec.get("name") or box_id))
    try:
        return await asyncio.to_thread(
            boxes.set_grants, box_id, req.watch, req.manage, req.paused, principal.username, client_ip(request)
        )
    except peer_link.LinkError as e:
        raise _refused(e) from None


# --- M6: pairing two of the household's own boxes (the ceremony of ADR 0028, kind "household") ---------
_PAIR_STATUS = {
    "off": 409,
    "no_home": 409,
    "no_tailnet": 409,
    "no_address": 409,
    "too_many": 409,
    "already": 409,
    "already_friend": 409,
    "not_found": 404,
    "no_invite": 410,
    "expired": 410,
    "busy": 429,
    "outside": 403,
    "unreachable": 502,
    "refused": 502,
    "old": 502,
}
_PEER = r"^[a-f0-9]{16}$"


def _pair_refused(e: peer_link.LinkError) -> ApiError:
    return ApiError(_PAIR_STATUS.get(e.key, 400), str(e), f"boxes_pair_{e.key}")


def _superadmin(principal: AuthenticatedPrincipal) -> None:
    refuse_unless_person(principal)
    if principal.role_id != "superadmin":
        raise ApiError(403, "Only a SuperAdmin of this box can pair boxes.", "boxes_superadmin_only")


def _page_at(request: Request) -> tuple[str, int]:
    """The address and port this page was opened at (a home network one is put in an invite)."""
    url = request.url
    return url.hostname or "", url.port or (443 if url.scheme == "https" else 80)


async def _pairing(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except peer_link.LinkError as e:
        raise _pair_refused(e) from None


@router.get("/boxes/pairing", dependencies=[Depends(require_scope("system:config"))])
async def get_pairing(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Pairing another box of the household: whether Manage several boxes is on, this box's fingerprint,
    the open invites (id, expiry, home or tailnet; never their text) and the pairings waiting for their
    check numbers (the other box's name, fingerprint and the numbers). `can_pair`: a SuperAdmin signed
    in as a person."""
    out = await asyncio.to_thread(boxes_pair.status)
    out["can_pair"] = principal.role_id == "superadmin" and not principal.is_api_token
    return out


class PairInviteIn(BaseModel):
    where: str = Field("home", pattern=r"^(home|tailnet)$")
    current_password: str = Field("", max_length=256)


@router.post("/boxes/pairing/invites", dependencies=[Depends(require_scope("system:config"))])
async def post_pair_invite(
    req: PairInviteIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """An invite for another box of the household (a SuperAdmin's own password: 409 until it comes):
    its text, to copy or show as a QR code; it works once, for 24 hours, and is never shown again. It
    names this box's web port at its home network address (`where` home: the address this page was
    opened at when it is one) or its tailnet address."""
    await asyncio.to_thread(_check_password, principal, req.current_password, True)
    host, port = _page_at(request)
    return await _pairing(boxes_pair.make_invite, req.where, principal.username, host, port)


@router.delete("/boxes/pairing/invites/{invite_id}", dependencies=[Depends(require_scope("system:config"))])
async def delete_pair_invite(
    invite_id: str = Path(pattern=_PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Withdraws an open household invite."""
    if not await asyncio.to_thread(boxes_pair.withdraw, invite_id, principal.username):
        raise ApiError(404, "No open invite with that id.", "boxes_pair_not_found")
    return {"ok": True}


class PairJoinIn(BaseModel):
    invite: str = Field(min_length=10, max_length=600)
    current_password: str = Field("", max_length=256)


@router.post("/boxes/pairing/join", dependencies=[Depends(require_scope("system:config"))])
async def post_pair_join(
    req: PairJoinIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Takes another box's household invite (a SuperAdmin's own password: 409 until it comes): asks that
    box, and answers its name, fingerprint and the check numbers to read from both screens. A friend's
    invite is refused (boxes_pair_friend_invite)."""
    await asyncio.to_thread(_check_password, principal, req.current_password, True)
    host, port = _page_at(request)
    return await _pairing(boxes_pair.join, req.invite, principal.username, host, port)


class PairMatchIn(BaseModel):
    match: bool


@router.post("/boxes/pairing/waiting/{peer}", dependencies=[Depends(require_scope("system:config"))])
async def post_pair_match(
    req: PairMatchIn,
    peer: str = Path(pattern=_PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A SuperAdmin compared the check numbers on both screens: they match (paired once both boxes said
    so; the other box may neither watch nor manage this one until a SuperAdmin here gives it) or they
    don't (the pairing is dropped)."""
    _superadmin(principal)
    return await _pairing(boxes_pair.confirm, peer, req.match, principal.username)


@router.delete("/boxes/pairing/boxes/{peer}", dependencies=[Depends(require_scope("system:config"))])
async def delete_paired_box(
    peer: str = Path(pattern=_PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Unpairs a box paired here as a box of the household; it is told when it can be reached ("told")."""
    return {"told": await _pairing(boxes_pair.unpair, peer, principal.username)}


class PairAnswerIn(BaseModel):
    v: int = Field(ge=1, le=1)
    i: str = Field(pattern=_PEER)
    box_id: str = Field(pattern=_PEER)
    box_pub: str = Field(min_length=40, max_length=64)
    x_pub: str = Field(min_length=40, max_length=64)
    sig: str = Field(min_length=80, max_length=100)
    proof: str = Field(min_length=64, max_length=64)
    name: str = Field("", max_length=200)
    ip: str = Field(min_length=2, max_length=64)
    port: int = Field(ge=1, le=65535)


@router.post("/boxes/pairing/answer", dependencies=[Depends(rate_limit.rate_limit("boxes.pair", 20, 600, per="ip"))])
async def post_pair_answer(req: PairAnswerIn, request: Request) -> dict[str, Any]:
    """Another box of the household takes this box's invite (no sign-in: the invite's proof is the
    credential). Home network and tailnet only; this box's half of the handshake, or the refusal
    (fed_<reason>, as the other box reads it)."""
    address = client_ip(request)
    if not await asyncio.to_thread(boxes.from_home_or_tailnet, address):
        boxes.audit("boxes.pair_refused", "", address, reason="outside")
        raise ApiError(403, "Not from the home network or the tailnet.", "fed_outside")
    try:
        return await asyncio.to_thread(boxes_pair.answer, req.model_dump(), address)
    except peer_link.LinkError as e:
        raise ApiError(_PAIR_STATUS.get(e.key, 403), str(e), f"fed_{e.key}") from None


# --- M2: the Boxes window (the console's side, read-only) ------------------------------------------------
def _for_viewer(card: dict[str, Any], principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """A box as this person may see it: the list of apps only for those who may see apps here (ADR 0010),
    machines only for those who may see machines here."""
    overview = card.get("overview")
    if not isinstance(overview, dict):
        return card
    hidden = {
        "apps": not principal.has_any_scope("containers:read", "containers:manage"),
        "machines": not principal.has_any_scope("vms:read", "system:config"),
    }
    if not any(hidden.values()):
        return card
    return {**card, "overview": {k: v for k, v in overview.items() if not hidden.get(k)}}


@router.get("/boxes", dependencies=[Depends(require_scope("system:view"))])
async def get_boxes(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The Boxes window: whether Manage several boxes is on here, this box's own card, and each linked
    box of the household's own as last seen (no box is asked): its state (ok, away, not_watched, off,
    old, clock, busy, refused, new), what each box gave the other, its overview and alerts."""
    out = await asyncio.to_thread(boxes_console.listing)
    if out.get("this"):
        out["this"] = _for_viewer(out["this"], principal)
    out["boxes"] = [_with_me(_for_viewer(c, principal), principal) for c in out.get("boxes") or []]
    return out


@router.get("/boxes/{box_id}", dependencies=[Depends(require_scope("system:view"))])
async def get_box(box_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """One box, asked again when its answer is older than 30 seconds (read-only: nothing changes there).
    404 for a box that is not a linked box of the household's own, or while Manage several boxes is off."""
    found = await asyncio.to_thread(boxes_console.detail, box_id) if _BOX_ID.match(box_id) else None
    if found is None:
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")
    return _with_me(_for_viewer(found, principal), principal)


# --- M3: actions, jobs and linked accounts ----------------------------------------------------------------
def _ask_refused(e: boxes_ask.AskError) -> ApiError:
    extra = {"wait": e.wait} if e.wait else None
    return ApiError(e.status, str(e), e.key, extra=extra)


def _actor(principal: AuthenticatedPrincipal) -> dict[str, str]:
    return {"uid": principal.user_id or "", "username": principal.username or ""}


def _can_link(principal: AuthenticatedPrincipal) -> bool:
    """A person signed in here who may link their account to one on another box (not a kid, guest or
    helper, never an API token)."""
    return is_person_session(principal) and principal.role_id not in boxes_act.NOT_LINKABLE


def _with_me(card: dict[str, Any], principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """What this person has with that box: the account they are linked to there, and whether they may link."""
    me = {"linked_as": boxes_act.linked_as(card["id"], principal.user_id or ""), "can_link": _can_link(principal)}
    return {**card, "me": me}


class ActionIn(BaseModel):
    op: str = Field(..., max_length=40)
    target: str = Field("", max_length=140)
    req: str = Field("", max_length=32)  # the same id again after a timeout: never done twice there
    typed: str = Field("", max_length=80)  # shut down (M5): that box's name, typed by the person


def _confirm_target(box: str, target: str) -> str:
    return f"{box} › {target}" if target else box


@router.post("/boxes/{box_id}/actions", dependencies=[Depends(require_scope("system:view"))])
async def post_action(
    box_id: str, body: ActionIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Asks that box to do one action (start, stop, restart or update an app; check for app updates;
    start, shut down, restart or turn off a machine; mark a drive finding as seen) as the person's own
    linked account there: {job, state, req}. 403 without the action's scope here (the other box checks
    its own again), 428 before an action that asks a confirmation, 503 boxes_not_sure when the box did
    not answer (send the same `req` again: it is never done twice)."""
    refuse_unless_person(principal)
    found = boxes_act.ACTIONS.get(body.op)
    if found is None or not _BOX_ID.match(box_id):
        raise ApiError(400, "That is not something one box can do on another.", "boxes_unknown_op")
    if not principal.has_any_scope(*found[0]):
        raise ApiError(403, "You may not do this on this box, so not on another one either.", "boxes_no_right_here")
    rec = peer_link.link(box_id) or {}
    if body.op == "manage.power.shutdown" and body.typed.strip() != str(rec.get("name") or box_id):
        raise ApiError(400, "Type that box's name to shut it down.", "boxes_name_mismatch")
    if found[1]:
        confirm_or_raise(request, principal, found[1], _confirm_target(str(rec.get("name") or box_id), body.target))
    try:
        return await asyncio.to_thread(
            boxes_ask.act, box_id, body.op, body.target, _actor(principal), body.req, client_ip(request)
        )
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


# --- M5: Wake-on-LAN and Update all boxes ----------------------------------------------------------------
UPDATE_SCOPES = boxes_power.ACTIONS["manage.update.apply"][0]


@router.post("/boxes/{box_id}/wake", dependencies=[Depends(require_scope("system:view"))])
async def post_wake(
    box_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Wakes that box with Wake-on-LAN: a UDP broadcast on the home network both boxes share, to the
    address that box gave while it was on. For a person who may restart this box (system:power), linked
    on that box, while it let this box manage it. 409 boxes_no_wake or boxes_not_same_network when it
    can't be woken from here."""
    refuse_unless_person(principal)
    if not principal.has_any_scope(*boxes_power.ACTIONS["manage.power.restart"][0]):
        raise ApiError(403, "You may not do this on this box, so not on another one either.", "boxes_no_right_here")
    if not _BOX_ID.match(box_id):
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")
    wait = rate_limit.hit(f"boxes-wake:{principal.user_id}", 6, 60.0)
    if wait:
        raise ApiError(429, "Asked too often: wait a minute.", "boxes_busy", extra={"wait": wait})
    try:
        return await asyncio.to_thread(boxes_ask.wake, box_id, _actor(principal), client_ip(request))
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


@router.get("/boxes/all/update", dependencies=[Depends(require_scope("system:view"))])
async def get_update_all(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Update all boxes: the last run (running, each box's step and why one stopped it) and the boxes a run
    would take now for this person (`ready`), and whether they may start one (`can`)."""
    out = boxes_update_all.state()
    ready = await asyncio.to_thread(boxes_update_all.candidates, principal.user_id or "")
    can = is_person_session(principal) and principal.has_any_scope(*UPDATE_SCOPES)
    return {**out, "ready": [{"id": s["id"], "name": s["name"], "to": s["to"]} for s in ready], "can": can}


@router.post("/boxes/all/update", dependencies=[Depends(require_scope("system:view"))])
async def post_update_all(
    request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Updates Kiboto on every box this one may manage that waits for an update, one at a time: the next
    only after the one before is back on its new version and passed its checks; it stops at the first
    that does not and says why. People only, with the right to update Kiboto here (each box checks its
    own again). 428 before it starts (boxes.update_all)."""
    refuse_unless_person(principal)
    if not principal.has_any_scope(*UPDATE_SCOPES):
        raise ApiError(403, "You may not update Kiboto here, so not on other boxes either.", "boxes_no_right_here")
    ready = await asyncio.to_thread(boxes_update_all.candidates, principal.user_id or "")
    if ready:
        confirm_or_raise(request, principal, "boxes.update_all", ", ".join(s["name"] for s in ready))
    try:
        return await asyncio.to_thread(boxes_update_all.start, _actor(principal), client_ip(request))
    except boxes_update_all.UpdateAllError as e:
        raise ApiError(e.status, str(e), e.key) from None


@router.get("/boxes/{box_id}/jobs/{job_id}", dependencies=[Depends(require_scope("system:view"))])
async def get_job(box_id: str, job_id: str) -> dict[str, Any]:
    """How an action asked of that box went: {state (running, done, failed), error, text, result}."""
    if not _BOX_ID.match(box_id):
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")
    try:
        return await asyncio.to_thread(boxes_ask.job, box_id, job_id)
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


def _link_person(principal: AuthenticatedPrincipal, box_id: str) -> None:
    if not _can_link(principal):
        raise ApiError(403, "Kids, guests and helpers can't link an account to another box.", "boxes_not_linkable")
    if not _BOX_ID.match(box_id):
        raise ApiError(404, "No linked box with that id.", "boxes_not_linked")


@router.post("/boxes/{box_id}/link", dependencies=[Depends(require_scope("system:view"))])
async def post_link(
    box_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts linking the person's own account to their account on that box: {url} of that box's own
    page with a single-use request in the fragment (open it, sign in there and confirm with the password
    there), or {linked_as} when they are linked already."""
    _link_person(principal, box_id)
    try:
        return await asyncio.to_thread(boxes_ask.link, box_id, _actor(principal), client_ip(request))
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


@router.delete("/boxes/{box_id}/link", dependencies=[Depends(require_scope("system:view"))])
async def delete_link(
    box_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Unlinks the person's own account on that box (forgotten here even when that box does not answer)."""
    _link_person(principal, box_id)
    try:
        return await asyncio.to_thread(boxes_ask.unlink, box_id, _actor(principal), client_ip(request))
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


class LinkRequestIn(BaseModel):
    request: str = Field(..., min_length=20, max_length=64)
    current_password: str = Field("", max_length=256)


@router.post("/boxes/link-info", dependencies=[Depends(require_scope("system:view"))])
async def post_link_info(
    body: LinkRequestIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Who asks to act as the signed-in person here: that box's name and fingerprint, the person's name
    there and this account's. 404 for a request used or older than 10 minutes. Changes nothing."""
    refuse_unless_person(principal)
    found = await asyncio.to_thread(boxes_act.request_info, body.request)
    if found is None:
        raise ApiError(404, "That link request is used or too old: start again there.", "boxes_no_request")
    return {**found, "as": principal.username, "can_link": _can_link(principal)}


@router.post("/boxes/link-accept", dependencies=[Depends(require_scope("system:view"))])
async def post_link_accept(
    body: LinkRequestIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Lets that person on that box act here as the signed-in person (with this box's own rights, checked
    at every action). Needs this person's own password here (409 until it comes). Kids, guests and
    helpers are refused."""
    if not _can_link(principal):
        raise ApiError(403, "Kids, guests and helpers can't link an account to another box.", "boxes_not_linkable")
    await asyncio.to_thread(_check_password, principal, body.current_password, False)
    try:
        return await asyncio.to_thread(boxes_act.accept, body.request, principal.user_id, client_ip(request))
    except peer_link.LinkError as e:
        status = {"no_request": 404, "not_linkable": 403, "not_linked": 404}.get(e.key, 409)
        raise ApiError(status, str(e), f"boxes_{e.key}") from None


@router.delete("/boxes/managers/{box_id}/accounts/{uid}", dependencies=[Depends(require_scope("system:view"))])
async def delete_account(
    box_id: str, uid: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Unlinks a person of that box from their account here: an administrator (system:config) any, a
    person their own. That box is told."""
    found = boxes_act.mapping(box_id, uid) if _BOX_ID.match(box_id) else None
    if found is None:
        raise ApiError(404, "No such linked account.", "boxes_no_account")
    if not (principal.has_scope("system:config") or found.get("local") == principal.user_id):
        raise ApiError(403, "Only an administrator or that person can unlink it.", "boxes_not_yours")
    gone = await asyncio.to_thread(boxes_act.drop_mapping, box_id, uid, principal.username)
    return {"ok": gone}


# --- M4: Open Box B ----------------------------------------------------------------------------------------
@router.post("/boxes/{box_id}/open", dependencies=[Depends(require_scope("system:view"))])
async def post_open(
    box_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Open that box: {url} of that box's own page with a single-use pass (a minute) in the fragment,
    which signs the person in there as their linked account (not remembered, at most 8 hours). It counts
    as that box's second sign-in step only when this session finished one in the last 12 hours.
    Refused for kids, guests, helpers and API tokens, and by that box when the person is not linked there
    or it does not let this box manage it."""
    _link_person(principal, box_id)
    stepped = box_session.stepped(getattr(request.state, "session", None), time.time())
    try:
        return await asyncio.to_thread(boxes_ask.open_box, box_id, _actor(principal), stepped, client_ip(request))
    except boxes_ask.AskError as e:
        raise _ask_refused(e) from None


class PassIn(BaseModel):
    box_pass: str = Field(..., min_length=20, max_length=64, alias="pass")


_PASS_WORDS = {
    "second_step": "Sign in here as usual: no second sign-in step was finished on the other box in the last 12 hours.",
    "outside": "A box can be opened from another one only on the home network or the tailnet.",
}


@router.post("/auth/box-pass", response_model=None)
async def post_box_pass(body: PassIn, request: Request) -> Any:
    """Signs in with a pass another box of the household got for the person's linked account here
    (ADR 0030, Open Box B): the same answer and cookie as a sign-in, for a session that is not remembered,
    ends within 8 hours and asks this box's password before its sensitive pages. Home network and tailnet
    only, 10 a minute per address. 401 box_pass_second_step when the account has a second step here and
    the person did not finish one on the other box in the last 12 hours: sign in here as usual."""
    from backend.api.auth import build_session_response
    from backend.auth import same_origin

    ip = client_ip(request)
    wait = rate_limit.hit(f"box-pass:{ip}", 10, 60.0)
    if wait:
        raise ApiError(429, "Too many tries: wait a minute.", "rate_limited", extra={"wait": wait})
    if not same_origin(request):
        raise ApiError(403, "Cross-site request blocked.", "csrf_blocked")
    if not boxes.from_home_or_tailnet(ip):
        boxes_act.audit("boxes.pass_refused", "", ip, reason="outside")
        raise ApiError(403, _PASS_WORDS["outside"], "box_pass_outside")
    try:
        found = await asyncio.to_thread(boxes_pass.use, body.box_pass)
    except boxes_pass.PassRefused as e:
        boxes_act.audit("boxes.pass_refused", "", ip, reason=e.key)
        raise ApiError(401, str(e), f"box_pass_{e.key}") from None
    user, box = found["user"], found["box"]
    if not found["stepped"] and await asyncio.to_thread(boxes_pass.has_second_step, user):
        boxes_act.audit("boxes.pass_refused", user["username"], ip, str(user["id"]), reason="second_step")
        raise ApiError(401, _PASS_WORDS["second_step"], "box_pass_second_step", extra={"box": box["name"]})
    return await asyncio.to_thread(build_session_response, user, False, request, "box_pass", "", box)


class ConfirmIn(BaseModel):
    current_password: str = Field("", max_length=256)


@router.post("/auth/box-session/confirm")
async def post_box_session_confirm(
    body: ConfirmIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A session opened from another box: the person's own password here, once, opens this box's
    sensitive pages for the rest of the session (409 until it comes, 403 when it is wrong)."""
    sess = getattr(request.state, "session", None)
    if not box_session.opened_from(sess):
        return {"ok": True, "confirmed": False}
    await asyncio.to_thread(_check_password, principal, body.current_password, False)
    from backend.users_db import confirm_box_session

    done = await asyncio.to_thread(confirm_box_session, str(getattr(request.state, "token", "") or ""))
    boxes_act.audit("boxes.session_confirmed", principal.username, client_ip(request), principal.user_id or "")
    return {"ok": True, "confirmed": done}


def _vm_power(action: str) -> boxes_act.Doer:
    """A machine's power action asked from another box, run through the machine routes' own code (in a
    loop of its own: the action runs in the background, off the web process's loop)."""

    def do(target: str, person: dict[str, Any]) -> dict[str, Any]:
        from starlette.exceptions import HTTPException as StarletteHTTPException

        from backend.api.vms import VmActionRequest, execute_vm_action

        principal = AuthenticatedPrincipal(user_id=person["user_id"], username=person["username"])
        try:
            out = asyncio.run(execute_vm_action(target, VmActionRequest(action=action), principal))
        except StarletteHTTPException as e:
            raise boxes_act.Refused("failed", str(e.detail)[:200]) from None
        return {"state": str((out or {}).get("state") or "")[:20]}

    return do


boxes_act.DOERS.update(
    {
        "manage.vm.start": _vm_power("start"),
        "manage.vm.shutdown": _vm_power("stop"),  # the power button or the guest tools: never ends it
        "manage.vm.restart": _vm_power("restart"),  # the reset button
        "manage.vm.force_off": _vm_power("force_off"),
    }
)
