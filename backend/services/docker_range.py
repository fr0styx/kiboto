"""The address range of the networks Kiboto makes (App Center → Settings → Advanced, appcv-d).

Docker picks a network's addresses from its own pools (172.17-31.x, then 192.168.x), which can be
the household's own network or a range a VPN uses: then the app's network hides those devices from
the app. An administrator may name one private range instead (10.x, 172.16-31.x or 192.168.x, a /8
to a /24). Each network Kiboto makes from then on gets the first free /24 of it; networks already
there keep their addresses, and Docker's own pools (its daemon settings) are never changed, so
nothing is restarted. A range that overlaps the home network or Tailscale (its 100.64.0.0/10 and
the networks reached through it: routes this NAS or another device offers) is refused. Not set (""), Docker picks, as before.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import app_center_prefs

PRIVATE = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
SUBNET_PREFIX = 24

Request = Callable[..., tuple[int, Any]]


def home_subnets() -> list[str]:
    """The IPv4 networks this machine is on (its routes; Docker's and VPN interfaces left out)."""
    from backend.hardware.net.tailscale import detect_local_subnets

    return detect_local_subnets(fallback=False)


def tailscale_routes() -> list[str]:
    """The networks reached through Tailscale: the routes this NAS and the other devices offer
    (an exit node's 0.0.0.0/0 left out). Asks nothing when Tailscale is not here or not running."""
    import json

    from backend.hardware.net import tailscale

    info = tailscale.container_info()
    if (info.get("exists") and not info.get("running")) or (not info.get("exists") and not tailscale.installed()):
        return []
    code, out = tailscale.run_cli(["status", "--json"], timeout=4.0)
    try:
        doc = json.loads(out) if code == 0 else {}
    except ValueError:
        return []
    nodes = [doc.get("Self") or {}, *(doc.get("Peer") or {}).values()] if isinstance(doc, dict) else []
    return [str(r) for n in nodes for r in n.get("PrimaryRoutes") or [] if str(r) not in ("0.0.0.0/0", "::/0")]


def _overlap(net: ipaddress.IPv4Network, subs: list[str]) -> str:
    for sub in subs:
        try:
            other = ipaddress.ip_network(sub, strict=False)
        except ValueError:
            continue
        if other.version == 4 and net.overlaps(other):
            return str(other)
    return ""


def checked(text: str, home: list[str] | None = None, tailnet: list[str] | None = None) -> str:
    """The range written in its plain form ("" for automatic); raises ValueError with the reason."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise ValueError("Write the range like 10.200.0.0/16.") from None
    if not isinstance(net, ipaddress.IPv4Network) or not any(net.subnet_of(p) for p in PRIVATE):
        raise ValueError("Pick a private range: 10.x, 172.16-31.x or 192.168.x.")
    if not 8 <= net.prefixlen <= SUBNET_PREFIX:
        raise ValueError("The range is a /8 to a /24.")
    other = _overlap(net, home_subnets() if home is None else home)
    if other:
        raise ValueError(f"That range overlaps the home network ({other}).")
    other = _overlap(net, [str(TAILSCALE), *(tailscale_routes() if tailnet is None else tailnet)])
    if other:
        raise ValueError(f"That range overlaps a network reached through Tailscale ({other}).")
    return str(net)


def _used(request: Request) -> list[ipaddress.IPv4Network]:
    status, nets = request("GET", "/networks")
    out: list[ipaddress.IPv4Network] = []
    for n in nets if status == 200 and isinstance(nets, list) else []:
        for cfg in (n.get("IPAM") or {}).get("Config") or []:
            try:
                sub = ipaddress.ip_network(str(cfg.get("Subnet") or ""), strict=False)
            except ValueError:
                continue
            if isinstance(sub, ipaddress.IPv4Network):
                out.append(sub)
    return out


def free_subnet(rng: str, used: list[ipaddress.IPv4Network]) -> str | None:
    """The first /24 of the range no Docker network uses, or None when all are taken."""
    net = ipaddress.ip_network(rng)
    for sub in net.subnets(new_prefix=SUBNET_PREFIX):
        if not any(sub.overlaps(u) for u in used):
            return str(sub)
    return None


def with_range(body: dict[str, Any], request: Request) -> dict[str, Any]:
    """A /networks/create body with addresses from the chosen range; unchanged while none is
    chosen, when it names its own, or when the range is full (Docker then picks, and it is logged)."""
    rng = app_center_prefs.read()["docker_range"]
    if not rng or body.get("IPAM"):
        return body
    from backend.docker_client import DockerError

    try:
        sub = free_subnet(rng, _used(request))
    except (OSError, ValueError, RuntimeError, DockerError):
        logger.warning("[Docker range] could not read the networks there are; Docker picks", exc_info=True)
        return body
    if not sub:
        logger.warning("[Docker range] every /24 of %s is taken; Docker picks the addresses", rng)
        return body
    return {**body, "IPAM": {"Config": [{"Subnet": sub}]}}
