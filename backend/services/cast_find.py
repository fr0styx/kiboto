"""Find TVs and speakers on the home network for casting: Chromecast and Google TV, AirPlay
receivers (multicast DNS, RFC 6762) and DLNA/UPnP media renderers (SSDP).

Standard library only, so it also runs on its own: where Kiboto's container has no way onto the
home network's multicast, casting starts this file in a short-lived container on the host's
network (`python3 /app/backend/services/cast_find.py`), which prints what it found as JSON and
ends. It never listens on a fixed port: each question goes out once from a port of its own and
devices answer that port directly (one-shot multicast DNS, RFC 6762 6.7; SSDP's M-SEARCH), so a
responder the host already runs on 5353 or 1900 keeps its port.

Only devices at home-network addresses count (private and link-local addresses, never the
internet, never this machine); a renderer's description address must be on the device that
answered, so an answer can't send Kiboto to another host.
"""

from __future__ import annotations

import importlib
import ipaddress
import json
import socket
import struct
import sys
import time
from typing import Any
from urllib.parse import urlsplit

MDNS_GROUP, MDNS_PORT = "224.0.0.251", 5353
SSDP_GROUP, SSDP_PORT = "239.255.255.250", 1900
CAST_SERVICE = "_googlecast._tcp.local"
AIRPLAY_SERVICE = "_airplay._tcp.local"
RENDERER = "urn:schemas-upnp-org:device:MediaRenderer:1"
PTR, TXT, SRV, A = 12, 16, 33, 1
LISTEN_S = 3.0  # how long answers are collected
RESEND_S = 1.0  # a second question after this (a device may miss the first)
MAX_DEVICES = 64
TXT_KEYS = ("fn", "md", "id", "ca", "rs", "features", "model", "pw", "flags", "deviceid", "srcvers", "pk")


def _mdns() -> Any:
    """The multicast DNS wire format from the name responder beside this file (in its container
    this file runs on its own, without the package around it)."""
    try:
        return importlib.import_module("mdns_responder")
    except ImportError:
        return importlib.import_module("backend.services.mdns_responder")


HOME_NETS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")
)


def home_address(ip: str) -> bool:
    """A device's address on the home network: a private or link-local range (never loopback,
    the tailnet's shared range or the documentation ranges Python also calls private)."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    return any(addr.version == net.version and addr in net for net in HOME_NETS)


# --- multicast DNS ----------------------------------------------------------------------------
def mdns_question(services: tuple[str, ...]) -> bytes:
    """One query asking for every service type (PTR), unicast answers preferred (the QU bit)."""
    wire = _mdns()
    head = struct.pack("!HHHHHH", 0, 0, len(services), 0, 0, 0)
    return head + b"".join(wire.encode_name(s) + struct.pack("!HH", PTR, 0x8001) for s in services)


def _records(buf: bytes) -> list[tuple[str, int, bytes, int]]:
    """(name, type, rdata, rdata offset) of every answer, authority and additional record."""
    wire = _mdns()
    _qid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", buf[:12])
    if not flags & 0x8000:
        return []
    off = 12
    for _ in range(qd):
        _name, off = wire.read_name(buf, off)
        off += 4
    out = []
    for _ in range(min(an + ns + ar, 256)):
        name, off = wire.read_name(buf, off)
        rtype, _cls, _ttl, rdlen = struct.unpack("!HHIH", buf[off : off + 10])
        off += 10
        out.append((name.lower(), rtype, buf[off : off + rdlen], off))
        off += rdlen
    return out


def parse_txt(rdata: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    i = 0
    while i < len(rdata):
        n = rdata[i]
        item = rdata[i + 1 : i + 1 + n].decode("utf-8", "replace")
        i += 1 + n
        key, _, value = item.partition("=")
        if key.lower() in TXT_KEYS:
            out[key.lower()] = value[:200]
    return out


def mdns_answer(buf: bytes, src: str) -> list[dict[str, Any]]:
    """The cast and AirPlay devices one answer names, at the address that answered."""
    wire = _mdns()
    try:
        recs = _records(buf)
    except (ValueError, struct.error):
        return []
    instances: dict[str, str] = {}
    srv: dict[str, int] = {}
    txt: dict[str, dict[str, str]] = {}
    for name, rtype, rdata, at in recs:
        if rtype == PTR and name in (CAST_SERVICE, AIRPLAY_SERVICE):
            try:
                inst, _ = wire.read_name(buf, at)
            except ValueError:
                continue
            instances[inst.lower()] = name
        elif rtype == SRV and len(rdata) >= 6:
            srv[name] = struct.unpack("!H", rdata[4:6])[0]
        elif rtype == TXT:
            txt[name] = parse_txt(rdata)
    found = []
    for inst, service in instances.items():
        port = srv.get(inst)
        if not port:
            continue
        info = txt.get(inst, {})
        label = inst[: -len(service) - 1] if inst.endswith("." + service) else inst
        found.append(
            {
                "kind": "chromecast" if service == CAST_SERVICE else "airplay",
                "ip": src,
                "port": port,
                "name": (info.get("fn") or label)[:100],
                "model": (info.get("md") or info.get("model") or "")[:100],
                "txt": info,
            }
        )
    return found


# --- SSDP ---------------------------------------------------------------------------------------
def ssdp_question() -> bytes:
    return (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_GROUP}:{SSDP_PORT}\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        f"ST: {RENDERER}\r\n"
        "USER-AGENT: Kiboto/2 UPnP/1.1\r\n\r\n"
    ).encode()


def ssdp_answer(buf: bytes, src: str) -> dict[str, Any] | None:
    """A renderer that answered: its description address, which must be on the device itself."""
    try:
        text = buf.decode("utf-8", "replace")
    except (UnicodeDecodeError, AttributeError):
        return None
    lines = text.split("\r\n")
    if not lines or not lines[0].upper().startswith("HTTP/1.1 200"):
        return None
    headers = {}
    for line in lines[1:]:
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    location = headers.get("location", "")[:500]
    parts = urlsplit(location)
    if parts.scheme != "http" or parts.hostname != src:
        return None
    if "mediarenderer" not in headers.get("st", "").lower():
        return None
    usn = headers.get("usn", "")[:200]
    return {"kind": "dlna", "ip": src, "port": parts.port or 80, "location": location, "usn": usn}


# --- asking -------------------------------------------------------------------------------------
def via(ip: str) -> str:
    """This machine's address towards a device (the one a TV can fetch the film from)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((ip, 9))
            return s.getsockname()[0]
        except OSError:
            return ""


def _open(ttl: int, interface: str = "") -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
    if interface:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
    s.bind(("", 0))
    s.setblocking(False)
    return s


def _interfaces() -> list[str]:
    """The machine's home network addresses (one question per port), or the default one."""
    try:
        ips = [ip for ip in _mdns().lan_ips() if home_address(ip)]
    except (OSError, ImportError):
        ips = []
    return ips or [""]


def _collect(socks: list[tuple[Any, bytes, tuple[str, int], str]], listen: float) -> list[tuple[str, bytes, str]]:
    """Sends each question, again after RESEND_S, and gathers (kind, packet, sender) until `listen`."""
    import select

    got: list[tuple[str, bytes, str]] = []
    start = time.monotonic()
    sent_again = False
    for sock, question, dest, _kind in socks:
        sock.sendto(question, dest)
    while (left := listen - (time.monotonic() - start)) > 0:
        if not sent_again and time.monotonic() - start >= RESEND_S:
            sent_again = True
            for sock, question, dest, _kind in socks:
                sock.sendto(question, dest)
        ready, _, _ = select.select([s for s, *_ in socks], [], [], min(left, 0.2))
        for sock in ready:
            kind = next(k for s, _q, _d, k in socks if s is sock)
            try:
                data, (src, _port, *_rest) = sock.recvfrom(9000)
            except OSError:
                continue
            got.append((kind, data, src))
    return got


def discover(listen: float = LISTEN_S, opener: Any = None, interfaces: list[str] | None = None) -> list[dict]:
    """Every cast, AirPlay and DLNA device that answered within `listen` seconds."""
    opener = opener or _open
    socks = []
    for iface in interfaces if interfaces is not None else _interfaces():
        try:
            socks.append(
                (opener(255, iface), mdns_question((CAST_SERVICE, AIRPLAY_SERVICE)), (MDNS_GROUP, MDNS_PORT), "mdns")
            )
            socks.append((opener(2, iface), ssdp_question(), (SSDP_GROUP, SSDP_PORT), "ssdp"))
        except OSError as e:
            print(f"[cast] no question on {iface or 'the default port'}: {e}", file=sys.stderr, flush=True)
    try:
        packets = _collect(socks, listen) if socks else []
    finally:
        for sock, *_ in socks:
            sock.close()
    return merge(packets)


def merge(packets: list[tuple[str, bytes, str]]) -> list[dict]:
    """One entry per device (kind, address, port), home-network addresses only, with the address of
    this machine the device can reach it on."""
    seen: dict[tuple[str, str, int], dict] = {}
    for kind, data, src in packets:
        if not home_address(src):
            continue
        found = mdns_answer(data, src) if kind == "mdns" else [d for d in [ssdp_answer(data, src)] if d]
        for dev in found:
            seen.setdefault((dev["kind"], dev["ip"], dev["port"]), dev)
    out = list(seen.values())[:MAX_DEVICES]
    for dev in out:
        dev["via"] = via(dev["ip"])
    return out


def main() -> int:
    print(json.dumps({"devices": discover()}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
