"""Friends' Kiboto (ADR 0028): the household switch and what follows it.

Off by default. Turning it on makes this box's key (once), starts the listener on port 8095 and
loads the firewall's rules again, which then let the tailnet (and only the tailnet) reach that port.
Turning it off stops the listener and closes the port again; links already made are kept, and pairs
made with a pairing code (fleet) go back to their pairing tokens until it is on again. Friends on another
network (F3): the tunnels to them stop while it is off and start again when it is on (fed_tunnel); the
tags of friends on this box's own Headscale stay (fed_headscale)."""

from __future__ import annotations

from typing import Any

from backend.config import logger
from backend.services import (
    fed_backup,
    fed_backup_guest,
    fed_code,
    fed_headscale,
    fed_pairing,
    fed_restore,
    fed_restore_host,  # noqa: F401 (registers the friend backup code's operations, F5)
    fed_tunnel,
    peer_link,
    peer_listener,
)


def status() -> dict[str, Any]:
    """The switch, this box's key, the listener, every link, and the friends' boxes with their
    invites, pairings waiting for the check numbers and blocked boxes (fed_pairing, F2)."""
    return {**peer_link.status(), **peer_listener.status(), **fed_pairing.status()}


def set_enabled(on: bool, actor: str = "") -> dict[str, Any]:
    """Turns it on or off. Refused (LinkError "port_taken") when it is turned on while another
    program holds port 8095 (an app such as Music Assistant on the host network): it stays off."""
    was = peer_link.friends_enabled()
    peer_link.set_switch(on)
    if on and not peer_listener.start_if_enabled():
        peer_link.set_switch(was)
        raise peer_link.LinkError("port_taken", f"Port {peer_link.PORT} is used by another program on this box.")
    if on != was:
        detail = f"this box's key: {peer_link.fingerprint()}" if on else ""
        peer_link.audit("federation.on" if on else "federation.off", detail, actor)
    peer_listener.start_if_enabled()
    _firewall_follows()
    if on != was:
        fed_tunnel.follow_switch(on)
        fed_backup.follow_switch(on)
    return status()


def _firewall_follows() -> None:
    """The firewall's rules name the port only while the switch is on (firewall.tailnet_only)."""
    from backend.services import firewall

    try:
        firewall.keep_current()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Federation] The firewall's rules could not be loaded again: %s", e)


def start_at_boot() -> None:
    """Kiboto's start: the listener runs when the switch was left on (off by default)."""
    try:
        peer_listener.start_if_enabled()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Federation] The listener could not start: %s", e)
    if peer_link.friends_enabled():
        fed_tunnel.follow_switch(True)  # Kiboto's container may be new: it joins the tunnels' networks again
        fed_backup.follow_switch(True)


def tidy() -> int:
    """The hourly look (scheduler): tunnels and friends' Headscale tags nothing holds any more go. Nothing
    while Friends' Kiboto is off. How many went."""
    if not peer_link.friends_enabled():
        return 0
    return fed_tunnel.tidy() + fed_headscale.tidy()


def backups_hourly(now: float) -> int:
    """The hourly look at friends' backups (F4): the space this box gives, then its backups on friends'
    boxes, then the friend backup code set up at them and a restored backup's sign-in (F5). Nothing while Friends' Kiboto is off. How many
    were looked at."""
    if not peer_link.friends_enabled():
        return 0
    return fed_backup.hourly(now) + fed_backup_guest.hourly(now) + fed_code.hourly(now) + fed_restore.hourly(now)


def health() -> dict[str, Any]:
    """The card's health of friends on another network: whether this box can host them (its own
    Headscale), each friend's node there, and each tunnel to a friend's network."""
    if not peer_link.friends_enabled():
        raise peer_link.LinkError("off", "Turn on Friends' Kiboto first.")
    hosted = fed_headscale.health()
    return {"host": hosted["host"], "friends": hosted["friends"] + fed_tunnel.health()}
