"""Several Kiboto boxes from one place (ADR 0030), batch M6: pairing two of the household's own boxes.

The ceremony is Friends' Kiboto's (fed_pairing, ADR 0028) with the kind "household": an invite as text
or a QR code, single use, 24 hours; X25519 with the HMAC proof keyed from the invite's secret; check
numbers read from both screens, and both owners confirm. What differs is said there: the invite names
this box's web port at a home network or tailnet address (never a name, never port 8095), both boxes
need Manage several boxes on (never Friends' Kiboto), the request comes to the web port
(`POST /api/boxes/pairing/answer`, from the home network or the tailnet only), and the link lands with
origin `household` and the grant `household`, with neither watch nor manage: what the other box may do
here is given afterwards by this box's SuperAdmin (boxes.set_grants). Boxes paired with a pairing code
(RES-9) need no new pairing; a friend's box never becomes a household box (an invite of one kind is
refused by the other, and a box already linked is refused).

This module says where this box is reached, offers the ceremony to the routes, and drops the people
linked from or to a household box when it is unpaired. Making an invite and taking one need a SuperAdmin
with their password on each box (the routes check it)."""

from __future__ import annotations

import ipaddress
from typing import Any

from backend.config import logger
from backend.services import boxes_act, fed_pairing, peer_link
from backend.services.fed_pairing import HOME_BOX, household_address
from backend.services.peer_link import LinkError

WHERE = ("home", "tailnet")


def _on_tailnet(ip: str) -> bool:
    try:
        return any(ipaddress.ip_address(ip) in net for net in fed_pairing.TAILNETS)
    except ValueError:
        return False


def _web_port() -> int:
    """The port Kiboto's own page answers on (the one Tailscale's addresses lead to)."""
    from backend.hardware.net import tailscale
    from backend.services import remote_access

    try:
        port = int(tailscale.settings().get("app_port") or remote_access.DEFAULT_APP_PORT)
    except (OSError, TypeError, ValueError):
        port = remote_access.DEFAULT_APP_PORT
    return port if 0 < port < 65536 else remote_access.DEFAULT_APP_PORT


def _home_ips() -> list[str]:
    """This box's own home network addresses (none from a container on Docker's own network)."""
    from backend.services import headscale_checks

    try:
        return [ip for ip in headscale_checks.lan_ips() if household_address(ip) and not _on_tailnet(ip)]
    except (OSError, RuntimeError, ValueError) as e:
        logger.info("[Boxes] this box's home network addresses could not be read: %s", e)
        return []


def _need_on() -> None:
    if not peer_link.boxes_enabled():
        raise LinkError("off", "Turn on Manage several boxes first.")


def reach_here(where: str, host: str = "", port: int | None = None) -> tuple[str, int]:
    """Where another box of the household reaches this one: (address, web port). `where`: "home" or
    "tailnet". At home, the address this page was opened at counts first when it is a home network
    address (it reaches this box from the home network also through a container's port mapping), with
    its port; else this box's own home address and web port. LinkError when there is none."""
    if where == "tailnet":
        ip = fed_pairing.my_address()
        if not ip or not _on_tailnet(ip):
            raise LinkError("no_tailnet", "Connect this box to your tailnet first, or pair on the home network.")
        return str(ipaddress.ip_address(ip)), _web_port()
    if where != "home":
        raise LinkError("bad_where", "Pair on the home network or over the tailnet.")
    literal = str(host or "").strip("[]")
    if literal and household_address(literal) and not _on_tailnet(literal):
        good = port if isinstance(port, int) and 0 < port < 65536 else _web_port()
        return str(ipaddress.ip_address(literal)), good
    ips = _home_ips()
    if not ips:
        raise LinkError(
            "no_home",
            "This box has no home network address another box can reach. Open this page at the box's home "
            "network address, or pair over the tailnet.",
        )
    return ips[0], _web_port()


def make_invite(where: str, actor: str = "", host: str = "", port: int | None = None) -> dict[str, Any]:
    """An invite for another box of the household: its text (Copy, or a QR code), id, expiry, where."""
    _need_on()
    return fed_pairing.make_invite(actor, kind=HOME_BOX, reach=reach_here(where, host, port))


def join(text: str, actor: str = "", host: str = "", port: int | None = None) -> dict[str, Any]:
    """Takes another box's invite: asks it, and answers the check numbers to read from both screens.
    This box says where the other box reaches it, the same way (home network or tailnet) as the invite."""
    _need_on()
    try:
        inv = fed_pairing.decode(text)
    except LinkError:
        inv = None  # fed_pairing.join says what is wrong with it (and writes the refusal)
    reach = None
    if inv is not None:
        reach = reach_here("tailnet" if _on_tailnet(inv["ip"]) else "home", host, port)
    return fed_pairing.join(text, actor, kind=HOME_BOX, reach=reach)


def answer(said: Any, address: str) -> dict[str, Any]:
    """The other box's pairing request, on the web port (the route checks home network or tailnet)."""
    return fed_pairing.answer_pair(said, address, kind=HOME_BOX)


def confirm(peer: str, match: bool, actor: str = "") -> dict[str, Any]:
    """The check numbers matched (the link is kept, with neither watch nor manage) or did not."""
    return fed_pairing.confirm(peer, match, actor, kind=HOME_BOX)


def withdraw(iid: str, actor: str = "") -> bool:
    return fed_pairing.withdraw(iid, actor, kind=HOME_BOX)


def unpair(peer: str, actor: str = "") -> bool:
    """Unpairs a box paired here as a box of the household; it is told when it can be reached."""
    return fed_pairing.unpair(peer, actor, kind=HOME_BOX)


def status() -> dict[str, Any]:
    """For the Boxes window: whether Manage several boxes is on, this box's fingerprint (when on), the
    open household invites (id, expiry, where), the pairings waiting for their check numbers, and the
    boxes paired here whose owner has not yet confirmed the numbers there (`unconfirmed`: id, name).
    No invite text, key or address."""
    on = peer_link.boxes_enabled()
    unconfirmed = [
        {"id": peer, "name": str(rec.get("name") or "")}
        for peer, rec in peer_link.household_links().items()
        if rec.get("origin") == HOME_BOX and rec.get("both") is False
    ]
    return {
        **fed_pairing.status(HOME_BOX),
        "enabled": on,
        "fingerprint": peer_link.fingerprint() if on else "",
        "unconfirmed": unconfirmed if on else [],
    }


def on_unpair(peer: str) -> None:
    """fed_pairing.ON_UNPAIR: a box unpaired here (a household box or a friend's): the people linked from
    it and to it are dropped here (it was told, or is gone)."""
    boxes_act.forget_box(peer)


if on_unpair not in fed_pairing.ON_UNPAIR:
    fed_pairing.ON_UNPAIR.append(on_unpair)
