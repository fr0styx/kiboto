"""What this NAS offers administrators on its own private network (ADR 0029, batch H6): the home
network (a subnet router) and the home internet (an exit node). Both are off until an administrator
turns one on, on the server's card; both are for the admins' group only (headscale_policy grants them
to no one else, and only `tag:nas` may offer them: autoApprovers).

The two switches are kept beside the profiles the NAS switches between (Tailscale's settings,
`own_server`), with the server's address they belong to, so Tailscale's start-up step
(tailscale.reapply_kept) gives this server's profile these switches and never the ones kept for
Tailscale's own account. Turning the server off turns both off.

Kiboto is the only writer of what the server lets the NAS serve: after every sync of the access rules
the NAS's device has exactly the approved routes the switches say (an empty list once both are off),
and an older NAS device none. This module reads and writes; headscale_offer turns the switches."""

from __future__ import annotations

import ipaddress
from typing import Any

from backend.config import logger
from backend.hardware.net import tailscale
from backend.services import headscale_api, headscale_policy

KEPT = "own_server"  # headscale_join keeps the profiles there too
EXIT_ROUTES = ("0.0.0.0/0", "::/0")  # what approving an exit node is, on the server
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def _own() -> dict[str, Any]:
    data = tailscale.settings().get(KEPT)
    return data if isinstance(data, dict) else {}


def switches() -> dict[str, Any]:
    """{home_routes, exit_node, url}: what an administrator turned on, for the server at url."""
    own = _own()
    try:
        home = headscale_api.routes(own.get("home_routes") or [])
    except (ValueError, TypeError):
        home = []
    return {"home_routes": home, "exit_node": own.get("exit_node") is True, "url": str(own.get("url") or "")}


def keep(home_routes: list[str], exit_node: bool, url: str) -> None:
    """Keeps the switches (the profiles headscale_join keeps there stay as they are)."""
    own = {**_own(), "home_routes": headscale_api.routes(home_routes), "exit_node": bool(exit_node), "url": url}
    tailscale.update_settings(**{KEPT: own})


def turn_both_off() -> bool:
    """The server was turned off: both switches off. True when one was on."""
    st = switches()
    if not st["home_routes"] and not st["exit_node"]:
        return False
    keep([], False, st["url"])
    return True


def wanted() -> tuple[list[str], bool]:
    """(home network prefixes, exit node) for the access rules."""
    st = switches()
    return st["home_routes"], st["exit_node"]


def approved_routes() -> list[str]:
    """What the server should let the NAS serve: the home network's prefixes, and 0.0.0.0/0 and ::/0
    for the exit node."""
    home, exit_node = wanted()
    return sorted({*home, *(EXIT_ROUTES if exit_node else ())})


def home_networks() -> list[str]:
    """The home networks this NAS is on, as it could offer them: private IPv4 networks of its own
    network cards (not Docker's, not the private network's own 100.64.0.0/10)."""
    out = []
    for s in tailscale.detect_local_subnets(fallback=False):
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError:
            continue
        if net.version == 4 and net.is_private and not net.overlaps(_TAILNET) and 8 <= net.prefixlen <= 30:
            out.append(str(net))
    return sorted(set(out))


def the_nas(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """The NAS's own device on the server: the tagged one online, else the one seen last ({} if none)."""
    mine = [n for n in nodes if headscale_policy.NAS_TAG in n.get("tags", [])]
    mine.sort(key=lambda n: (bool(n.get("online")), float(n.get("last_seen") or 0)), reverse=True)
    return mine[0] if mine else {}


def reconcile(api: Any, nodes: list[dict[str, Any]]) -> int:
    """The NAS's device gets exactly the approved routes the switches say, an older NAS device none.
    Returns how many devices changed; a server that refuses is logged and asked again next time."""
    approve = getattr(api, "approve_routes", None)
    if approve is None:
        return 0
    current = the_nas(nodes)
    want = approved_routes()
    changed = 0
    for n in nodes:
        if headscale_policy.NAS_TAG not in n.get("tags", []):
            continue
        target = want if n is current else []
        if sorted(n.get("approved") or []) == target:
            continue
        try:
            approve(str(n.get("id") or ""), target)
            changed += 1
        except (headscale_api.HeadscaleApiError, ValueError) as e:
            logger.warning("[Headscale] the NAS's routes were not set: %s", e)
    return changed
