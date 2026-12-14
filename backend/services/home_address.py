"""Whether a connection came from home: the home network, a VPN or the tailnet, never the internet.

Console share links, Watch together and the account lockout (a lock caused only from outside does
not keep the household out at home, OS10-SEC-10) judge it the same way. Kept here, below them, so
the sign-in code can ask without importing the console links' module."""

from __future__ import annotations

import ipaddress
from typing import Any

# a request that came through a proxy or a tunnel carries one of these (as casting's check, cast.py)
PROXIED = ("x-forwarded-for", "forwarded", "x-real-ip", "true-client-ip", "x-forwarded-host")
# ...and one of these came from the internet, whoever passed it on (Funnel, Cloudflare)
FROM_INTERNET = ("tailscale-funnel-request", "cf-ray", "cf-connecting-ip")


def on_app_bridge(address: str) -> bool:
    """`address` is on one of this machine's container or VM bridges (Docker's networks, libvirt's)."""
    try:
        ip = ipaddress.ip_address(str(address or "").split("%")[0])
    except ValueError:
        return False
    if ip.is_global or ip.is_loopback:
        return False
    from backend.services import ssrf_guard

    return any(ip.version == n.version and ip in n for n in ssrf_guard.container_networks())


def straight(ip: str, headers: Any, peer: str = "") -> bool:
    """Whether a request came the way one from home does: never through Tailscale Funnel or
    Cloudflare, through a proxy only when it is a trusted one, and never as a plain tunnel from a
    container bridge (see from_home). Says nothing about the address itself."""
    from backend.auth import is_ip_in_trusted_proxies

    names = {str(k).lower() for k in headers.keys()}
    if any(h in names for h in FROM_INTERNET):
        return False
    if any(h in names for h in PROXIED):
        return is_ip_in_trusted_proxies(str(peer or ""))
    came_from = str(peer or ip or "")
    return not on_app_bridge(came_from) or is_ip_in_trusted_proxies(came_from)


def from_home(ip: str, headers: Any, peer: str = "") -> bool:
    """Home network, a VPN or the tailnet; never the internet: never through Tailscale Funnel or
    Cloudflare, and never through a proxy that is not a trusted one (`peer`, the address that
    connected, must be in TRUSTED_PROXIES, as Tailscale Serve on loopback is). A tunnel in a
    container connects from a private address for every internet visitor, so a forwarded request
    from any other peer is taken as outside; so is one with no proxy header at all from an address
    on a container bridge (a plain TCP tunnel such as frp, rathole, newt or ngrok's tcp mode says
    nothing), unless that address is a trusted proxy. `ip` is the visitor (client_ip)."""
    if not straight(ip, headers, peer):
        return False
    try:
        return not ipaddress.ip_address(str(ip or "").split("%")[0]).is_global
    except ValueError:
        return False


def request_from_home(request: Any, ip: str = "") -> bool:
    """from_home for a request: its visitor (client_ip, or `ip` when the caller knows better) and
    the address that connected."""
    from backend.auth import client_ip

    peer = request.client.host if getattr(request, "client", None) else ""
    return from_home(ip or client_ip(request), request.headers, peer)
