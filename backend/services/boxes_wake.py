"""Several Kiboto boxes from one place (ADR 0030), batch M5: Wake-on-LAN for a household box that is off.

The managed box says, while it is up, the hardware address of the port its home network reaches it on and
that network (`manage.caps`, only to a box it lets manage it): read from /proc/net/route and
/sys/class/net, no command is run. The console keeps it with the rest of what that box said. Waking sends
the magic packet (six 0xFF bytes and the address sixteen times) as a UDP broadcast on that network from the
web process: no root, no host door. It is sent only when this box has a port on the same home network,
only by a person here who may restart or shut down this box (system:power), linked to their account
there, while that box let this one manage it when it last answered. That box has to have Wake-on-LAN on
in its firmware and its network settings; nothing here can check that while it is off.

This module reads and sends only; boxes_ask.wake checks who may wake which box and logs it.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import struct
from typing import Any

ROUTES = "/proc/net/route"
NET_DIR = "/sys/class/net"
_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
_IFACE = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")
PORTS = (9, 7)
TIMES = 3


def _hex4(value: str) -> ipaddress.IPv4Address:
    """An address of /proc/net/route (little-endian hex)."""
    return ipaddress.IPv4Address(struct.pack("<I", int(value, 16)))


def routes(path: str = "") -> list[dict[str, Any]]:
    """The IPv4 routes: {iface, net (None for the default), gateway}."""
    try:
        with open(path or ROUTES, encoding="ascii") as f:
            lines = f.read().splitlines()[1:]
    except OSError:
        return []
    out = []
    for line in lines:
        parts = line.split()
        if len(parts) < 8 or not _IFACE.match(parts[0]):
            continue
        try:
            dest, gateway, mask = _hex4(parts[1]), _hex4(parts[2]), _hex4(parts[7])
            net = None if int(mask) == 0 else ipaddress.IPv4Network(f"{dest}/{mask}", strict=False)
        except ValueError:
            continue
        out.append({"iface": parts[0], "net": net, "gateway": str(gateway)})
    return out


def home_nets(found: list[dict[str, Any]] | None = None) -> dict[str, ipaddress.IPv4Network]:
    """This box's own home networks on its own ports: iface -> network (private, /16 to /30, on-link)."""
    from backend.services.firewall import NOT_LAN  # loopback, containers, machines and VPNs

    out = {}
    for r in routes() if found is None else found:
        net = r["net"]
        if (
            net is not None
            and r["gateway"] == "0.0.0.0"
            and not r["iface"].startswith(NOT_LAN)
            and net.is_private
            and 16 <= net.prefixlen <= 30
        ):
            out.setdefault(r["iface"], net)
    return out


def _mac(iface: str) -> str:
    """A port's hardware address, only for a real port (or a bridge or bond over real ports)."""
    base = os.path.join(NET_DIR, iface)
    if not any(os.path.exists(os.path.join(base, x)) for x in ("device", "bridge", "bonding")):
        return ""
    try:
        with open(os.path.join(base, "address"), encoding="ascii") as f:
            mac = f.read().strip().lower()
    except OSError:
        return ""
    return mac if _MAC.match(mac) and mac not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff") else ""


def my_wake() -> dict[str, str] | None:
    """{mac, net} of the port this box's default route leaves by, on its home network; None when there is
    none (a container's own network, no default route, no real port)."""
    found = routes()
    nets = home_nets(found)
    for r in found:
        if r["net"] is None and r["iface"] in nets:
            mac = _mac(r["iface"])
            if mac:
                return {"mac": mac, "net": str(nets[r["iface"]])}
    return None


def packet(mac: str) -> bytes:
    """The magic packet: six 0xFF bytes, then the hardware address sixteen times."""
    raw = bytes.fromhex(mac.replace(":", ""))
    return b"\xff" * 6 + raw * 16


def send(mac: str, broadcast: str) -> None:
    """Sends the magic packet for `mac` to a network's broadcast address (OSError when it can't)."""
    _send(packet(mac), broadcast)


def _send(data: bytes, broadcast: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(TIMES):
            for port in PORTS:
                s.sendto(data, (broadcast, port))


def what_wakes(card: dict[str, Any]) -> dict[str, str] | None:
    """What that box said it can be woken by when it last answered (its kept `manage.caps`)."""
    wake = card.get("wake")
    if not isinstance(wake, dict):
        return None
    mac, net = str(wake.get("mac") or "").lower(), str(wake.get("net") or "")
    try:
        parsed = ipaddress.IPv4Network(net, strict=False)
    except ValueError:
        return None
    if not _MAC.match(mac) or not parsed.is_private or not 16 <= parsed.prefixlen <= 30:
        return None
    return {"mac": mac, "net": str(parsed)}
