"""Kiboto's DLNA media server, being found: SSDP (UPnP Device Architecture 1.0, section 1).

Standard library only, so it also runs on its own. In a Companion on Docker's own network the
app's container can't reach the home network's multicast, so this file runs in a small container
made from Kiboto's image on the host's network (`python3 /app/backend/services/dlna_ssdp.py`), with
dlna_relay.py beside it passing the TVs' connections on to the app. Where Kiboto shares the host's
network (Kiboto OS, or a container on the host network) the app runs the same code itself
(backend/services/dlna.py).

It announces the media server (NOTIFY ssdp:alive at the start and every ANNOUNCE_S, ssdp:byebye
when it stops) and answers searches (M-SEARCH) for the root device, its uuid, MediaServer:1,
ContentDirectory:1, ConnectionManager:1 and ssdp:all, on each home network port with that port's
own address. Only devices at home addresses get an answer; anything else is dropped unanswered.
"""

from __future__ import annotations

import argparse
import importlib
import ipaddress
import os
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from email.utils import formatdate
from typing import Any

GROUP, PORT = "239.255.255.250", 1900
HTTP_PORT = 8202  # the media server's own web port (plain HTTP, home network only)
DESCRIPTION = "/dlna/description.xml"
MAX_AGE = 1800
ANNOUNCE_S = 600.0  # alive again well within MAX_AGE
CHECK_PORTS_S = 60.0  # how often the helper looks whether the machine's ports changed
PORTS_CHANGED = 3  # the helper's exit code then: its container starts again with the new ones
SERVER = "Linux/1 UPnP/1.0 Kiboto/2"
DEVICE = "urn:schemas-upnp-org:device:MediaServer:1"
CONTENT_DIRECTORY = "urn:schemas-upnp-org:service:ContentDirectory:1"
CONNECTION_MANAGER = "urn:schemas-upnp-org:service:ConnectionManager:1"
REGISTRAR = "urn:microsoft.com:service:X_MS_MediaReceiverRegistrar:1"  # Xbox asks for it
SERVICES = (CONTENT_DIRECTORY, CONNECTION_MANAGER, REGISTRAR)
HOME_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")  # the firewall's LAN4
MAX_PACKET = 4096
RELAY_ENV = "KIBOTO_DLNA_RELAY"


def home_check(nets: tuple[str, ...] | list[str] = HOME_NETS) -> Callable[[str], bool]:
    """A test for an IPv4 address in one of `nets` (never loopback, never an address that can't be read)."""
    parsed = []
    for n in nets:
        try:
            net = ipaddress.ip_network(str(n), strict=False)
        except ValueError:
            continue
        if net.version == 4:
            parsed.append(net)

    def at_home(address: str) -> bool:
        try:
            ip = ipaddress.ip_address(str(address).split("%", 1)[0])
        except ValueError:
            return False
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.version != 4 or ip.is_loopback or ip.is_unspecified or ip.is_multicast:
            return False
        return any(ip in net for net in parsed)

    return at_home


# --- the wire format ------------------------------------------------------------------------------
def headers_of(data: bytes) -> tuple[str, dict[str, str]] | None:
    """(first line, headers with lower-case names) of an SSDP packet; None when it is not text."""
    try:
        text = data[:MAX_PACKET].decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = text.split("\r\n") if "\r\n" in text else text.split("\n")
    out: dict[str, str] = {}
    for line in lines[1:40]:
        key, sep, value = line.partition(":")
        if sep and key.strip():
            out[key.strip().lower()] = value.strip()
    return lines[0].strip(), out


def parse_search(data: bytes) -> dict[str, Any] | None:
    """{st, mx} of a search (M-SEARCH * HTTP/1.1, MAN "ssdp:discover"); None for anything else."""
    parsed = headers_of(data)
    if not parsed:
        return None
    first, h = parsed
    if first.upper().split() != ["M-SEARCH", "*", "HTTP/1.1"]:
        return None
    if h.get("man", "").strip('"').lower() != "ssdp:discover":
        return None
    st = h.get("st", "").strip()
    if not st or len(st) > 200:
        return None
    try:
        mx = max(0, min(int(h.get("mx", "1")), 5))
    except ValueError:
        mx = 1
    return {"st": st, "mx": mx}


def targets(uuid: str) -> list[tuple[str, str]]:
    """(NT, USN) of everything announced: the root device, the device itself, its type, its services."""
    udn = f"uuid:{uuid}"
    return [
        ("upnp:rootdevice", f"{udn}::upnp:rootdevice"),
        (udn, udn),
        (DEVICE, f"{udn}::{DEVICE}"),
        *[(s, f"{udn}::{s}") for s in SERVICES],
    ]


def matching(st: str, uuid: str) -> list[tuple[str, str]]:
    """What a search for `st` is answered with (ssdp:all: everything)."""
    if st.lower() == "ssdp:all":
        return targets(uuid)
    return [(nt, usn) for nt, usn in targets(uuid) if nt.lower() == st.lower()]


def response(st: str, usn: str, location: str, date: str = "") -> bytes:
    return (
        "HTTP/1.1 200 OK\r\n"
        f"CACHE-CONTROL: max-age={MAX_AGE}\r\n"
        f"DATE: {date or formatdate(usegmt=True)}\r\n"
        "EXT:\r\n"
        f"LOCATION: {location}\r\n"
        f"SERVER: {SERVER}\r\n"
        f"ST: {st}\r\n"
        f"USN: {usn}\r\n"
        "Content-Length: 0\r\n\r\n"
    ).encode()


def notify(nt: str, usn: str, location: str, alive: bool = True) -> bytes:
    lines = ["NOTIFY * HTTP/1.1", f"HOST: {GROUP}:{PORT}"]
    if alive:
        lines += [f"CACHE-CONTROL: max-age={MAX_AGE}", f"LOCATION: {location}", f"SERVER: {SERVER}"]
    lines += [f"NT: {nt}", f"NTS: ssdp:{'alive' if alive else 'byebye'}", f"USN: {usn}"]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


# --- one port of the machine ----------------------------------------------------------------------
def _shared(addr: tuple[str, int]) -> socket.socket:
    """A UDP socket that shares its port with another responder on the machine (MiniDLNA, a host's own)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            print("[dlna] sharing port 1900 without SO_REUSEPORT", file=sys.stderr, flush=True)
    s.bind(addr)
    return s


class Link:
    """Two sockets for one port of the machine: searches are heard on the group's address for this
    port only, answers and announcements go out from the port's own address."""

    def __init__(self, ip: str):
        self.rx = _shared((GROUP, PORT))
        self.rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP) + socket.inet_aton(ip))
        try:  # only this port's searches, also when another port of the machine joined the group too
            self.rx.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_MULTICAST_ALL", 49), 0)
        except OSError:
            print("[dlna] hearing every port's searches on each socket", file=sys.stderr, flush=True)
        self.tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.tx.bind((ip, 0))
        self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)

    def recvfrom(self, size: int) -> tuple[bytes, Any]:
        return self.rx.recvfrom(size)

    def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
        return self.tx.sendto(data, addr)

    def settimeout(self, value: float | None) -> None:
        self.rx.settimeout(value)

    def close(self) -> None:
        self.rx.close()
        self.tx.close()


class Announcer:
    """Announces the server on one port of the machine and answers the searches heard there."""

    def __init__(
        self,
        ip: str,
        uuid: str,
        link: Any,
        allowed: Callable[[str], bool],
        port: int = HTTP_PORT,
        on_ask: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ip = ip
        self.uuid = uuid
        self.link = link
        self.allowed = allowed
        self.location = f"http://{ip}:{port}{DESCRIPTION}"
        self.on_ask = on_ask
        self.clock = clock

    def announce(self, alive: bool = True) -> None:
        for nt, usn in targets(self.uuid):
            try:
                self.link.sendto(notify(nt, usn, self.location, alive), (GROUP, PORT))
            except OSError as e:  # the port went away; the next round or a restart takes it up again
                print(f"[dlna] could not announce on {self.ip}: {e}", file=sys.stderr, flush=True)
                return

    def handle(self, data: bytes, addr: tuple[str, int]) -> int:
        """Answers one packet (a search from a home address); returns how many answers went out."""
        src = str(addr[0])
        if not self.allowed(src):
            return 0
        search = parse_search(data)
        if not search:
            return 0
        found = matching(search["st"], self.uuid)
        if found and self.on_ask:
            self.on_ask(src)
        sent = 0
        for nt, usn in found:
            try:
                self.link.sendto(response(nt, usn, self.location), (src, int(addr[1])))
                sent += 1
            except OSError:
                break
        return sent

    def serve(self, stop: threading.Event) -> None:
        """Until `stop`: announces (twice at the start, a packet may be lost), answers, announces
        again every ANNOUNCE_S; then says goodbye."""
        self.announce()
        self.announce()
        next_round = self.clock() + ANNOUNCE_S
        self.link.settimeout(1.0)
        while not stop.is_set():
            try:
                data, addr = self.link.recvfrom(MAX_PACKET)
            except TimeoutError:
                data, addr = b"", None
            except OSError:
                break
            if data and addr:
                self.handle(data, addr)
            if self.clock() >= next_round:
                next_round = self.clock() + ANNOUNCE_S
                self.announce()
        self.announce(alive=False)


# --- on its own, in a helper container on the host's network --------------------------------------
def _beside(name: str) -> Any:
    """A module beside this file (in its container this script runs without the package around it)."""
    try:
        return importlib.import_module(name)
    except ImportError:
        return importlib.import_module(f"backend.services.{name}")


def lan_ips() -> list[str]:
    """The machine's addresses on its home network ports (not containers, VMs or VPNs)."""
    return [ip for ip in _beside("mdns_responder").lan_ips() if ":" not in ip]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Announces Kiboto's media server on the home network.")
    ap.add_argument("--uuid", required=True)
    ap.add_argument("--http-port", type=int, default=HTTP_PORT)
    ap.add_argument("--relay-to", required=True, help="host:port of the app's media server")
    ap.add_argument("--home", action="append", default=[], help="a home network (repeat for more)")
    args = ap.parse_args(argv)
    secret = os.environ.get(RELAY_ENV, "")
    if len(secret) < 16:
        print("[dlna] no relay secret given", file=sys.stderr, flush=True)
        return 2
    host, _, port = args.relay_to.rpartition(":")
    allowed = home_check(tuple(args.home) or HOME_NETS)
    relay = _beside("dlna_relay")
    stop = threading.Event()
    ports = sorted(lan_ips())
    announcers = []
    for ip in ports:
        try:
            link = Link(ip)
            listener = relay.Relay(ip, args.http_port, (host, int(port)), secret, allowed)
        except OSError as e:
            print(f"[dlna] not serving on {ip}: {e}", file=sys.stderr, flush=True)
            continue
        a = Announcer(ip, args.uuid, link, allowed, args.http_port)
        announcers.append(a)
        threading.Thread(target=a.serve, args=(stop,), daemon=True, name=f"dlna-ssdp-{ip}").start()
        threading.Thread(target=listener.serve, args=(stop,), daemon=True, name=f"dlna-relay-{ip}").start()
    print(f"[dlna] announced on {', '.join(a.ip for a in announcers) or 'no port'}", flush=True)

    def bye(*_a: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    while not stop.wait(CHECK_PORTS_S):
        if sorted(lan_ips()) != ports:
            print("[dlna] the machine's ports changed; starting again", flush=True)
            stop.set()
            time.sleep(1.5)  # the announcers say goodbye
            return PORTS_CHANGED
    time.sleep(1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
