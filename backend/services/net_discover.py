""" "Look for computers on the network" (ADR 0021, F13): only when an admin presses the button, and
only on the home network.

One mDNS question for file servers (`_smb._tcp`, `_nfs._tcp`) and one WS-Discovery search for
Windows computers go out on each home network interface, with a hop limit of 1 so they never leave
it; answers are read for a couple of seconds, and only answers from home addresses (private and
link-local) count. Nothing is sent at any other time, and nothing is kept."""

from __future__ import annotations

import ipaddress
import socket
import struct
import time
from typing import Any

from backend.services import mdns_responder as mdns
from backend.services import wsd_responder as wsd

MDNS_GROUP, MDNS_PORT = "224.0.0.251", 5353
SERVICES = {"_smb._tcp.local": "smb", "_nfs._tcp.local": "nfs"}
WAIT_SECS = 2.0
MAX_MACHINES = 64
QU = 0x8000  # "answer me directly": the answers come back to the asking socket's port


def from_home(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return (ip.is_private or ip.is_link_local) and not ip.is_loopback and not ip.is_multicast


def question() -> bytes:
    """One mDNS query for every kind of file server, asking for direct answers."""
    head = struct.pack("!HHHHHH", 0, 0, len(SERVICES), 0, 0, 0)
    return head + b"".join(mdns.encode_name(n) + struct.pack("!HH", mdns.PTR, mdns.IN | QU) for n in SERVICES)


def records(buf: bytes) -> list[tuple[str, int, int, int]]:
    """(name, type, offset of the data, data length) of every record in a response."""
    try:
        _qid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", buf[:12])
        if not flags & 0x8000:
            return []
        off = 12
        for _ in range(min(qd, 64)):
            _name, off = mdns.read_name(buf, off)
            off += 4
        out = []
        for _ in range(min(an + ns + ar, 128)):
            name, off = mdns.read_name(buf, off)
            rtype, _cls, _ttl, rdlen = struct.unpack("!HHIH", buf[off : off + 10])
            off += 10
            if off + rdlen > len(buf):
                break
            out.append((name.lower(), rtype, off, rdlen))
            off += rdlen
        return out
    except (ValueError, struct.error):
        return []


def read_answer(buf: bytes, sender: str) -> list[dict[str, Any]]:
    """The file servers one mDNS response names: their name, address and kinds of share."""
    instances: dict[str, str] = {}  # instance name -> smb / nfs
    targets: dict[str, str] = {}  # instance name -> host name
    addresses: dict[str, str] = {}  # host name -> IPv4 address
    for name, rtype, off, length in records(buf):
        try:
            if rtype == mdns.PTR and name in SERVICES:
                instances[mdns.read_name(buf, off)[0].lower()] = SERVICES[name]
            elif rtype == mdns.SRV and length > 6:
                targets[name] = mdns.read_name(buf, off + 6)[0].lower()
            elif rtype == mdns.A and length == 4:
                addresses[name] = socket.inet_ntoa(buf[off : off + 4])
        except ValueError:
            continue
    out = []
    for inst, kind in instances.items():
        host = targets.get(inst, "")
        address = addresses.get(host, sender)
        label = inst.split("._", 1)[0] if "._" in inst else (host.split(".")[0] if host else address)
        out.append(
            {"name": label, "host": host.removesuffix(".local") if host else "", "address": address, "kind": kind}
        )
    return out


def read_wsd(data: bytes, sender: str) -> dict[str, Any] | None:
    """A Windows computer that answered the search (a ProbeMatch naming a computer)."""
    root = wsd.parse(data)
    if root is None:
        return None
    types = wsd._text(root, ".//wsd:ProbeMatch/wsd:Types")
    if "Computer" not in types and "Device" not in types:
        return None
    return {"name": sender, "host": "", "address": sender, "kind": "smb"}


def _socket(ip: str) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.bind((ip, 0))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # never past the first router
    except OSError:
        s.close()
        raise
    return s


def _merge(found: dict[str, dict[str, Any]], item: dict[str, Any], own: set[str]) -> None:
    address = str(item.get("address") or "")
    if not from_home(address) or address in own or len(found) >= MAX_MACHINES and address not in found:
        return
    seen = found.setdefault(address, {"name": "", "host": "", "address": address, "services": []})
    if item.get("name") and (not seen["name"] or seen["name"] == address):
        seen["name"] = item["name"]
    if item.get("host") and not seen["host"]:
        seen["host"] = item["host"]
    if item["kind"] not in seen["services"]:
        seen["services"].append(item["kind"])


def _listen(s: Any, until: float, found: dict[str, dict[str, Any]], own: set[str]) -> None:
    while (left := until - time.monotonic()) > 0:
        s.settimeout(left)
        try:
            data, sender = s.recvfrom(mdns.MAX_PACKET)
        except OSError:  # nothing more in time (TimeoutError is one)
            return
        if not from_home(sender[0]):
            continue
        if sender[1] == MDNS_PORT:
            for item in read_answer(data, sender[0]):
                _merge(found, item, own)
        else:
            item = read_wsd(data, sender[0])
            if item:
                _merge(found, item, own)


def discover(wait: float = WAIT_SECS, ips: list[str] | None = None, open_socket: Any = _socket) -> list[dict[str, Any]]:
    """The computers on the home network that offer files, by address: [{name, host, address,
    services: ["smb", "nfs"]}], sorted by name."""
    own = set(ips if ips is not None else mdns.lan_ips())
    found: dict[str, dict[str, Any]] = {}
    search = wsd._envelope(
        wsd.DISCOVERY + "/Probe", wsd.TO_ALL, "<wsd:Probe><wsd:Types>wsdp:Device</wsd:Types></wsd:Probe>"
    )
    for ip in sorted(own):
        if not from_home(ip):
            continue
        try:
            s = open_socket(ip)
        except OSError:
            continue
        try:
            s.sendto(question(), (MDNS_GROUP, MDNS_PORT))
            s.sendto(search, (wsd.GROUP, wsd.PORT))
            _listen(s, time.monotonic() + wait, found, own)
        except OSError:
            continue
        finally:
            s.close()
    return sorted(found.values(), key=lambda m: (m["name"] or m["address"]).lower())
