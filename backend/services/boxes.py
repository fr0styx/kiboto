"""Several Kiboto boxes from one place (ADR 0030), batch M1: the managed box's side.

The household switch "Manage several boxes", off by default and on upgrade, and, for each linked box of
the household's own (RES-9 pairs on the sealed link; later the household pairing and HA), what this box
lets it do here: `watch` (see this box's health there) and `manage` (act here as the people linked from
there), and Pause, which refuses managing at once and keeps watching. The grants live on the link
(peer_link.set_box_grants); this module keeps the switch, says what is given, and writes the security
log. Who may give what is checked by the route (a SuperAdmin with their password gives; taking back
and Pause are immediate).

Nothing here opens a port: household boxes call the web port (/api/fleet/peer/call), and a link that
was given watch or manage is answered only from the home network or the tailnet (from_home_or_tailnet).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import (
    boxes_act,  # M3: registers what a managing box may ask; its linked accounts
    boxes_watch,  # noqa: F401  (M2: registers what a watching box may ask)
    peer_link,
)


def _settings() -> dict[str, Any]:
    data = read_json(peer_link.BOXES_FILE, {})
    return data if isinstance(data, dict) else {}


def _box(peer: str, rec: dict[str, Any]) -> dict[str, Any]:
    pub = str(rec.get("box_pub") or "")
    held = peer_link.box_grants(rec)
    grants = rec.get("grants") or []
    return {
        "id": peer,
        "name": str(rec.get("name") or ""),
        "origin": str(rec.get("origin") or ""),
        "fingerprint": peer_link.fingerprint(pub) if pub else "",
        "watch": "watch" in grants,
        "manage": "manage" in grants,
        "paused": held["paused"],
        "linked_at": rec.get("linked_at"),
        "accounts": boxes_act.accounts(peer),  # people linked from there (M3)
        "done": boxes_act.done_from(peer),  # the last actions done here from there (M3)
    }


def status() -> dict[str, Any]:
    """The switch, this box's fingerprint, and each linked household box with what it is given here.
    Friends' boxes are not listed: they can never be given either. No key or address."""
    boxes = [_box(p, rec) for p, rec in peer_link.household_links().items()]
    boxes.sort(key=lambda b: (b["name"].lower(), b["id"]))
    return {
        "enabled": peer_link.boxes_enabled(),
        "fingerprint": peer_link.fingerprint(),
        "limit": peer_link.MAX_MANAGERS,
        "boxes": boxes,
    }


def set_enabled(on: bool, actor: str = "", ip: str = "") -> dict[str, Any]:
    """Turns Manage several boxes on or off. On makes this box's key (once). Off refuses every watch
    and manage call at once; what was given stays on the links for when it is turned on again."""
    was = peer_link.boxes_enabled()
    data = _settings()
    data["enabled"] = bool(on)
    atomic_write_json(peer_link.BOXES_FILE, data)
    if on:
        peer_link.box_public()  # the box key, made the first time either switch is turned on
    if on != was:
        audit("boxes.on" if on else "boxes.off", actor, ip, fingerprint=peer_link.fingerprint())
    return status()


def widens(rec: dict[str, Any], watch: bool, manage: bool, paused: bool) -> bool:
    """Whether a change gives that box more than it has now (needs a SuperAdmin and their password):
    watch or manage turned on, or managing resumed after a pause."""
    grants = rec.get("grants") or []
    resumed = manage and not paused and rec.get("paused") is True and "manage" in grants
    return (watch and "watch" not in grants) or (manage and "manage" not in grants) or resumed


def set_grants(peer: str, watch: bool, manage: bool, paused: bool, actor: str = "", ip: str = "") -> dict[str, Any]:
    """What that box may do here. LinkError from peer_link.set_box_grants. Each change goes into the
    security log with the box's name and fingerprint; giving manage or watch also alerts the
    administrators (security_alerts)."""
    before = peer_link.link(peer) or {}
    old = (before.get("grants") or [], before.get("paused") is True)
    rec = peer_link.set_box_grants(peer, watch, manage, paused)
    grants, now_paused = rec.get("grants") or [], rec.get("paused") is True
    pub = str(rec.get("box_pub") or "")
    who = {"name": str(rec.get("name") or ""), "fingerprint": peer_link.fingerprint(pub) if pub else ""}
    for grant in peer_link.BOX_GRANTS:
        if (grant in grants) != (grant in old[0]):
            event = "boxes.manage_given" if grant in grants else "boxes.manage_taken"
            audit(event, actor, ip, grant=grant, **who)
    if now_paused != old[1] and ("manage" in grants or "manage" in old[0]):
        audit("boxes.paused" if now_paused else "boxes.resumed", actor, ip, **who)
    return status()


def from_home_or_tailnet(address: str) -> bool:
    """A message's source address is on the home network (as the firewall judges it) or the tailnet."""
    from backend.services import firewall, peer_listener

    try:
        return peer_listener.from_tailnet(address) or firewall.is_home(address)
    except (OSError, RuntimeError, ValueError):
        return False


def audit(event: str, actor: str, ip: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, actor_ip=ip or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Boxes] could not write the security log", exc_info=True)
