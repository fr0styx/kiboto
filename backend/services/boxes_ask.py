"""Several Kiboto boxes from one place (ADR 0030), batch M3: the console's side of actions and linking.

A person here asks another household box to do one of boxes_act.ACTIONS, as their own linked account
there. This box checks first that the person holds the action's scope here (the route) and that the
other box lets this one manage it; the other box checks everything again with its own rights. Each
action carries a fresh 16-byte `req` id; after a timeout the page sends the same id again, and the other
box answers what it answered the first time without doing it twice. Nothing is queued for later: a box
that does not answer is said so at once. Each action and its outcome goes into this box's security log
(`boxes.action`) with the person, the box and its fingerprint.

Linking: `link` asks the other box for a link request and gives back the address of the other box's own
page with it in the fragment (`#/boxes/link.<request>`): it never reaches a server log or a Referer. The
person signs in there and confirms with their password there; the other box then tells this one.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
from typing import Any

from backend.services import boxes_act, boxes_power, boxes_wake, peer_link

_REQ = re.compile(r"^[0-9a-f]{32}$")
LINK_FRAGMENT = "/#/boxes/link."
PASS_FRAGMENT = "/#kb-box-pass="  # Open Box B (M4): read by that box's page, never sent to a server

# the other box's refusal -> (status for the page, key)
REFUSALS = {
    "not_linked_account": 403,
    "account_off": 403,
    "no_right": 403,
    "not_allowed": 403,
    "not_household": 403,
    "off": 409,
    "unknown_op": 409,
    "bad_request": 400,
    "busy": 429,
    "no_job": 404,
    "no_request": 404,
}


class AskError(RuntimeError):
    """Why an action could not be asked or was refused: `key` for the page, `status` for the route."""

    def __init__(self, key: str, message: str, status: int = 409, wait: int = 0):
        super().__init__(message)
        self.key = key
        self.status = status
        self.wait = wait


def _box(peer: str) -> dict[str, Any]:
    rec = peer_link.link(peer)
    if rec is None or not peer_link.household(rec) or not peer_link.boxes_enabled():
        raise AskError("not_linked", "No linked box with that id.", 404)
    return rec


def _said(peer: str, rec: dict[str, Any], e: peer_link.LinkError, uid: str = "") -> AskError:
    """A LinkError as the page reads it. A timeout or a box that went away: not sure it ran."""
    name = str(rec.get("name") or "Kiboto")
    if e.key == "refused":
        why = e.theirs or "unknown_op"
        if why == "not_linked_account" and uid:
            boxes_act.forget_linked(peer, uid)
        return AskError(f"boxes_{why}", str(e), REFUSALS.get(why, 409), e.wait)
    if e.key in ("unreachable", "epoch"):
        return AskError("boxes_not_sure", f"{name} did not answer: it may or may not have done it.", 503)
    if e.key == "busy":
        return AskError("boxes_busy", str(e), 429, e.wait)
    return AskError(f"boxes_{e.key}", str(e), 409)


def new_req() -> str:
    return secrets.token_hex(16)


def check_req(req: str) -> str:
    """The page's id for a retry, or a fresh one."""
    if not req:
        return new_req()
    if not _REQ.match(req):
        raise AskError("boxes_bad_request", "That is not an action's id.", 400)
    return req


def act(peer: str, op: str, target: str, actor: dict[str, str], req: str, ip: str = "") -> dict[str, Any]:
    """Asks that box to do `op` on `target` as the person's linked account there: {job, state, req}.
    AskError when it cannot be asked or was refused there."""
    if op not in boxes_act.ACTIONS:
        raise AskError("boxes_unknown_op", "That is not something one box can do on another.", 400)
    rec = _box(peer)
    req = check_req(req)
    args = {"actor": {"uid": actor["uid"], "username": actor["username"]}, "target": target, "req": req}
    result = "running"
    try:
        out = peer_link.call(peer, op, args)
    except peer_link.LinkError as e:
        err = _said(peer, rec, e, actor["uid"])
        result = err.key
        raise err from None
    finally:
        _audit(peer, rec, op, target, result, actor["username"], ip)
    out = out if isinstance(out, dict) else {}
    if op in boxes_power.HOLDS:  # an update, restart or shut down: that box is expected to go away (M5)
        from backend.services import boxes_console

        boxes_console.hold_away(peer, op)
    return {"job": str(out.get("job") or "")[:32], "state": str(out.get("state") or "running")[:20], "req": req}


def job(peer: str, job_id: str) -> dict[str, Any]:
    """How an action this box asked for went there: {state, error, text, result}."""
    rec = _box(peer)
    if not re.fullmatch(r"[0-9a-f]{16}", job_id or ""):
        raise AskError("boxes_no_job", "That box knows no such action.", 404)
    try:
        out = peer_link.call(peer, "manage.job", {"job": job_id})
    except peer_link.LinkError as e:
        raise _said(peer, rec, e) from None
    out = out if isinstance(out, dict) else {}
    found = out.get("result")
    result: dict[str, Any] = found if isinstance(found, dict) else {}
    return {
        "state": str(out.get("state") or "")[:20],
        "error": str(out.get("why") or "")[:40],
        "text": str(out.get("text") or "")[: boxes_act.WHY_CHARS],
        "result": {k: v for k, v in result.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)},
    }


def _address(peer: str, rec: dict[str, Any], said: dict[str, Any]) -> str:
    """The other box's page for the person's browser: its own browser address, else the link's."""
    for a in [*(said.get("addresses") or []), str(rec.get("url") or "")]:
        if isinstance(a, str) and re.fullmatch(r"https?://[A-Za-z0-9.\-:\[\]]{1,200}/?", a):
            return a.rstrip("/")
    raise AskError("boxes_no_address", "That box gave no address to open.", 409)


def link(peer: str, actor: dict[str, str], ip: str = "") -> dict[str, Any]:
    """Starts linking the person's account to an account there: {url} of that box's page with the
    request in the fragment, or {linked_as} when they are linked already."""
    rec = _box(peer)
    try:
        said = peer_link.call(peer, "manage.link_request", {"actor": actor})
    except peer_link.LinkError as e:
        raise _said(peer, rec, e) from None
    said = said if isinstance(said, dict) else {}
    if said.get("linked_as"):
        boxes_act.note_linked(peer, actor["uid"], str(said["linked_as"]))
        return {"linked_as": str(said["linked_as"])[:64]}
    request = str(said.get("request") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", request):
        raise AskError("boxes_refused", "That box gave no link request.", 409)
    boxes_act.audit("boxes.link_started", actor["username"], ip, box=str(rec.get("name") or ""))
    return {"url": _address(peer, rec, said) + LINK_FRAGMENT + request}


def open_box(peer: str, actor: dict[str, str], stepped: bool, ip: str = "") -> dict[str, Any]:
    """Open Box B (ADR 0030, M4): asks that box for a single-use pass for the person's linked account
    there and gives back {url} of that box's own page with it in the fragment. `stepped`: the person
    finished a second sign-in step on this box in the last 12 hours (only then does the pass count as
    that box's second step). Logged here as boxes.opened; the pass itself is never logged."""
    rec = _box(peer)
    result = "opened"
    try:
        said = peer_link.call(peer, "manage.pass", {"actor": actor, "stepped": bool(stepped)})
    except peer_link.LinkError as e:
        err = _said(peer, rec, e, actor["uid"])
        result = err.key
        raise err from None
    finally:
        pub = str(rec.get("box_pub") or "")
        boxes_act.audit(
            "boxes.opened",
            actor["username"],
            ip,
            box=str(rec.get("name") or ""),
            fingerprint=peer_link.fingerprint(pub) if pub else "",
            second_step=bool(stepped),
            result=result,
        )
    said = said if isinstance(said, dict) else {}
    value = str(said.get("pass") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,64}", value):
        raise AskError("boxes_refused", "That box gave no pass.", 409)
    return {"url": _address(peer, rec, said) + PASS_FRAGMENT + value}


def unlink(peer: str, actor: dict[str, str], ip: str = "") -> dict[str, Any]:
    """Unlinks the person's account there; this box forgets it even when that box does not answer."""
    rec = _box(peer)
    told = True
    try:
        peer_link.call(peer, "manage.unlink", {"uid": actor["uid"], "of": "asker"})
    except peer_link.LinkError:
        told = False
    boxes_act.forget_linked(peer, actor["uid"])
    boxes_act.audit("boxes.unlinked", actor["username"], ip, box=str(rec.get("name") or ""), told=told)
    return {"ok": True, "told": told}


def _audit(peer: str, rec: dict[str, Any], op: str, target: str, result: str, actor: str, ip: str) -> None:
    pub = str(rec.get("box_pub") or "")
    boxes_act.audit(
        "boxes.action",
        actor,
        ip,
        box=str(rec.get("name") or ""),
        fingerprint=peer_link.fingerprint(pub) if pub else "",
        op=op,
        target=target[:140],
        result=result,
    )


def wake(peer: str, actor: dict[str, str], ip: str = "") -> dict[str, Any]:
    """Wakes that box (M5): the magic packet on the home network both share, to the address it gave while
    it was on. {sent, box}. AskError when that box may not be woken from here: not the household's, no
    managing given or paused when it last answered, the person not linked there, no address, or this box
    not on its home network."""
    from backend.services import boxes_console

    rec = _box(peer)
    name = str(rec.get("name") or "Kiboto")[:80]
    caps = boxes_console.kept_caps(peer)
    said = caps.get("given")
    given: dict[str, Any] = said if isinstance(said, dict) else {}
    if not (given.get("manage") and not given.get("paused")):
        raise AskError("boxes_not_allowed", f"{name} does not let this box manage it.", 403)
    if not boxes_act.linked_as(peer, actor["uid"]):
        raise AskError("boxes_not_linked_account", f"Link your account on {name} first.", 403)
    found = boxes_wake.what_wakes(caps)
    if found is None:
        raise AskError("boxes_no_wake", f"{name} gave no Wake-on-LAN address while it was on.")
    net = ipaddress.IPv4Network(found["net"])
    if net not in boxes_wake.home_nets().values():
        raise AskError("boxes_not_same_network", f"This box is not on {name}'s home network, so it can't wake it.")
    result = "sent"
    try:
        boxes_wake.send(found["mac"], str(net.broadcast_address))
    except OSError as e:
        result = "failed"
        raise AskError("boxes_wake_failed", "The wake message could not be sent.", 502) from e
    finally:
        _audit(peer, rec, "manage.wake", "", result, actor["username"], ip)
    return {"sent": True, "box": name}
