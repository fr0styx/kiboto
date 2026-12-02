"""What the machine's own certificate authority may vouch for, and how the machine's page is
addressed (built-in HTTPS; the authority itself is backend/services/local_tls.py).

The authority is limited by name constraints to names and addresses of a home network, so a device
that trusts it trusts it for this NAS and nothing on the internet."""

from __future__ import annotations

import ipaddress

PERMITTED_DNS = ("local", "lan", "internal", "home.arpa", "localhost")
PERMITTED_NETS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "100.64.0.0/10",
    "169.254.0.0/16",
    "127.0.0.0/8",
    "fc00::/7",
    "fe80::/10",
    "::1/128",
)


def enabled() -> bool:
    """Built-in HTTPS is on unless KIBOTO_BUILTIN_HTTPS is switched off (a TLS proxy in front)."""
    from backend.config import SETTINGS

    return bool(getattr(SETTINGS, "builtin_https", True))


def scheme() -> str:
    """How this machine's page is addressed for people: https:// while built-in HTTPS is on."""
    return "https" if enabled() else "http"


def allowed_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(n) for n in PERMITTED_NETS)


def allowed_name(name: str, single: str) -> bool:
    """A home-network name (or the machine's own one-label name `single`)."""
    name = name.lower().rstrip(".")
    if not name or len(name) > 253 or any(not part or len(part) > 63 for part in name.split(".")):
        return False
    if name == single:
        return True
    return any(name == d or name.endswith("." + d) for d in PERMITTED_DNS)
