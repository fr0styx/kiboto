"""The home network and the home internet, for administrators, on the own server's card (ADR 0029,
batch H6), and the names devices have on the private network (MagicDNS).

- **Your home network** (a subnet router): administrators' devices away from home reach the other
  things at home (the printer, the router's page) through this NAS. The networks are the NAS's own
  home networks (headscale_routes.home_networks), never typed in.
- **Your home internet** (an exit node): administrators' devices may send all their internet traffic
  through this NAS, on hotel Wi-Fi for example.

Both are off until an administrator turns one on, and only while the server runs and the NAS is on
its network. Turning one on writes the access rules first (the grant for the admins' group, and
`tag:nas` as the only one that may offer it), then tells the NAS's Tailscale to offer it, then has the
server approve it. Turning it off takes the offer, the grant and the approval away again. Adults,
kids and guests never get either: the rules grant them to no other group. Both changes are in the
security log."""

from __future__ import annotations

import sqlite3
import threading
from typing import Any

from backend.config import logger
from backend.hardware.net import tailscale
from backend.services import (
    headscale_api,
    headscale_devices,
    headscale_policy,
    headscale_routes,
    headscale_server,
    headscale_state,
)

NAMES_SHOWN = 8  # device names on the card; the rest are counted
_lock = threading.Lock()


class OfferError(RuntimeError):
    """Why a switch did not change, in words the card shows."""

    def __init__(self, message: str, code: str, status: int = 409):
        super().__init__(message)
        self.code, self.status = code, status


def _state_of(on: bool, wanted: list[str], nas: dict[str, Any]) -> str:
    """off; waiting (on, but the NAS does not offer it yet or the server has not approved it); on."""
    if not on:
        return "off"
    offered, approved = set(nas.get("announced") or []), set(nas.get("approved") or [])
    return "on" if set(wanted) <= offered and set(wanted) <= approved else "waiting"


def _fqdn(name: str, domain: str) -> str:
    return f"{name}.{domain}" if name and domain else ""


def status() -> dict[str, Any]:
    """What the card shows: the server, whether the NAS is on its network, its name and its devices'
    names there, and the two switches with their state."""
    sw = headscale_routes.switches()
    out: dict[str, Any] = {
        "server": headscale_server.status()["state"],
        "joined": False,
        "domain": headscale_state.own_domain(),
        "nas_name": "",
        "names": [],
        "more": 0,
        "home": {"state": "on" if sw["home_routes"] else "off", "routes": sw["home_routes"]},
        "exit_node": {"state": "on" if sw["exit_node"] else "off"},
        "offered": headscale_routes.home_networks(),
        "error": "",
    }
    if out["server"] != "running":
        return out
    try:
        nodes = headscale_api.adapter(headscale_server.MINOR).nodes()
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        out["error"] = str(e)[:200]
        return out
    nas = headscale_routes.the_nas(nodes)
    domain = out["domain"]
    out["joined"] = bool(nas) and headscale_state.is_own(tailscale.login_server())
    out["nas_name"] = _fqdn(str(nas.get("name") or ""), domain)
    people = sorted(
        (n for n in nodes if headscale_policy.NAS_TAG not in n.get("tags", []) and n.get("name")),
        key=lambda n: str(n.get("name")),
    )
    out["names"] = [_fqdn(str(n["name"]), domain) for n in people[:NAMES_SHOWN] if domain]
    out["more"] = max(0, len(people) - NAMES_SHOWN) if domain else 0
    out["home"]["state"] = _state_of(bool(sw["home_routes"]), sw["home_routes"], nas)
    out["exit_node"]["state"] = _state_of(sw["exit_node"], list(headscale_routes.EXIT_ROUTES), nas)
    return out


def _audit(event: str, actor: str, ip: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, actor_ip=ip or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Headscale] could not write the security log", exc_info=True)


def _ready() -> tuple[Any, list[dict[str, Any]]]:
    if not headscale_state.is_on() or headscale_server.status()["state"] != "running":
        raise OfferError("Start the remote access server first.", "server_off")
    api = headscale_api.adapter(headscale_server.MINOR)
    try:
        nodes = api.nodes()
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        raise OfferError(str(e)[:200], "server_failed", 502) from None
    if not headscale_routes.the_nas(nodes) or not headscale_state.is_own(tailscale.login_server()):
        raise OfferError("This NAS joins its own server first: open setup, step This NAS.", "not_joined")
    return api, nodes


def _offer(url: str) -> None:
    """Tells the NAS's Tailscale to offer what the switches say (its `set`, on this server's profile)."""
    args = tailscale.own_server_args(tailscale.settings())
    if args is None:  # the NAS signs in elsewhere now
        raise OfferError("This NAS joins its own server first: open setup, step This NAS.", "not_joined")
    code, out = tailscale.run_cli(["set", *args], timeout=8.0)
    tailscale.changed()
    if code != 0:
        last = (out or "").strip().splitlines()[-1:] or [""]
        raise OfferError(
            "Tailscale on this NAS did not take the change" + (f": {last[0][:200]}" if last[0] else "."),
            "tailscale_refused",
            502,
        )


def change(home: bool | None = None, exit_node: bool | None = None, actor: str = "", ip: str = "") -> dict[str, Any]:
    """Turns the home network and/or the home internet on or off (see the module's text). Raises
    OfferError; a failed step puts the switches back as they were."""
    with _lock:
        api, nodes = _ready()
        before = headscale_routes.switches()
        routes, ex = list(before["home_routes"]), bool(before["exit_node"])
        if home is not None:
            routes = headscale_routes.home_networks() if home else []
            if home and not routes:
                raise OfferError("Kiboto found no home network on this NAS to offer.", "no_home_network")
        if exit_node is not None:
            ex = bool(exit_node)
        url = headscale_state.own_url()
        headscale_routes.keep(routes, ex, url)
        try:
            said = headscale_devices.sync(api=api)
            if said.get("rules") not in ("ok", None):
                raise OfferError(f"Headscale refused the new access rules: {said['rules']}", "rules_refused")
            _offer(url)
        except OfferError:
            headscale_routes.keep(before["home_routes"], before["exit_node"], before["url"] or url)
            headscale_devices.sync_quietly(api)
            raise
        # the approvals follow the switches (the sync above set them before Tailscale offered them)
        headscale_routes.reconcile(api, api.nodes())
    for what, was, now, extra in (
        ("home_network", bool(before["home_routes"]), bool(routes), {"networks": routes}),
        ("exit_node", before["exit_node"], ex, {}),
    ):
        if was != now:
            _audit(f"headscale.{what}_{'on' if now else 'off'}", actor, ip, **(extra if now else {}))
            logger.info("[Headscale] %s turned %s for administrators", what.replace("_", " "), "on" if now else "off")
    return status()


def after_server_off() -> None:
    """The server was turned off: both switches off (they come back only when an administrator turns
    them on again). A NAS still on the server's profile stops offering them at once."""
    if not headscale_routes.turn_both_off():
        return
    args = tailscale.own_server_args(tailscale.settings())
    if args is not None:
        code, out = tailscale.run_cli(["set", *args], timeout=8.0)
        tailscale.changed()
        if code != 0:
            logger.warning("[Headscale] Tailscale still offers the home network: %s", (out or "").strip()[-200:])
    logger.info("[Headscale] the home network and home internet were turned off with the server")
