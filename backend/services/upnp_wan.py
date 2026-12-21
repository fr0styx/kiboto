"""The home router's own internet address, read over UPnP (Internet Gateway Device): one check of the
router step of Kiboto's own Headscale server (its design, section 2.5).

Read only: Kiboto asks the router what its internet (WAN) address is (GetExternalIPAddress) and what
the router is called, and nothing else. It never adds, changes or removes a port mapping.

Only a router at a home-network address counts, and every address it names must be on the router
itself: its description and its control address are read from the host that answered the search,
so an answer can't send Kiboto to another host. Answers are capped in size and time; documents with
a DOCTYPE are refused (no entities are expanded), as for casting (cast_dlna).
"""

from __future__ import annotations

import select
import socket
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from backend.services import cast_dlna, cast_find, dlna_ssdp

GATEWAY = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
WAN_SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:", "urn:schemas-upnp-org:service:WANPPPConnection:")
LISTEN_S = 2.0
TIMEOUT_S = 3.0
MAX_BYTES = 64 * 1024
MAX_ANSWERS = 16
_DEV = "{urn:schemas-upnp-org:device-1-0}"

# (url) -> body; (control, service, action, args) -> out-arguments; replaced in tests
Fetch = Callable[[str], bytes]
Soap = Callable[[str, str, str, dict[str, Any]], dict[str, str]]


class UpnpError(RuntimeError):
    """The router's answer could not be used."""


def question() -> bytes:
    return (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {dlna_ssdp.GROUP}:{dlna_ssdp.PORT}\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        f"ST: {GATEWAY}\r\n"
        "USER-AGENT: Kiboto/2 UPnP/1.1\r\n\r\n"
    ).encode()


def answer(data: bytes, src: str) -> str:
    """The description address of a router that answered, on the router itself; "" for anything else."""
    if not cast_find.home_address(src):
        return ""
    parsed = dlna_ssdp.headers_of(data)
    if not parsed:
        return ""
    first, headers = parsed
    if not first.upper().startswith("HTTP/1.1 200"):
        return ""
    if "internetgatewaydevice" not in headers.get("st", "").lower():
        return ""
    location = headers.get("location", "")[:500]
    parts = urlsplit(location)
    if parts.scheme != "http" or parts.hostname != src:
        return ""
    return location


def search(listen: float = LISTEN_S, sock: Any = None) -> list[tuple[str, str]]:
    """(router address, description address) of each router that answered within `listen` seconds."""
    own = sock is None
    if own:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.bind(("", 0))
    found: list[tuple[str, str]] = []
    try:
        sock.sendto(question(), (dlna_ssdp.GROUP, dlna_ssdp.PORT))
        start = time.monotonic()
        while (left := listen - (time.monotonic() - start)) > 0 and len(found) < MAX_ANSWERS:
            ready, _, _ = select.select([sock], [], [], min(left, 0.2))
            if not ready:
                continue
            try:
                data, (src, *_rest) = sock.recvfrom(dlna_ssdp.MAX_PACKET)
            except OSError:
                continue
            location = answer(data, src)
            if location and (src, location) not in found:
                found.append((src, location))
    finally:
        if own:
            sock.close()
    return found


def _get(url: str) -> bytes:
    """The router's description, read as a stream: reading stops past MAX_BYTES, no redirects."""
    body = bytearray()
    deadline = time.monotonic() + TIMEOUT_S * 2
    with (
        httpx.Client(timeout=TIMEOUT_S, follow_redirects=False, trust_env=False) as c,
        c.stream("GET", url, headers={"User-Agent": "Kiboto/2 UPnP/1.1"}) as r,
    ):
        if r.status_code != 200:
            raise UpnpError(f"the router answered {r.status_code}")
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES or time.monotonic() > deadline:
                raise UpnpError("the router sent too much")
    return bytes(body)


def _text(el: ET.Element | None, tag: str) -> str:
    found = el.find(f"{_DEV}{tag}") if el is not None else None
    return (found.text or "").strip()[:120] if found is not None and found.text else ""


def describe(raw: bytes, location: str, ip: str) -> dict[str, str]:
    """{name, control, service} of a router's description: its WAN connection service, whose control
    address must be on the router itself ("" when it has none there)."""
    if len(raw) > MAX_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise UpnpError("the router sent a document Kiboto does not read")
    try:
        root = ET.fromstring(raw)  # noqa: S314 - no DOCTYPE, so no entities (checked above)
    except (ET.ParseError, ValueError, LookupError) as e:  # an odd encoding raises the other two
        raise UpnpError("the router sent something unreadable") from e
    device = root.find(f"{_DEV}device")
    base = _text(root, "URLBase") or location
    out = {
        "name": " ".join(x for x in (_text(device, "manufacturer"), _text(device, "modelName")) if x)
        or _text(device, "friendlyName"),
        "control": "",
        "service": "",
    }
    for svc in root.iter(f"{_DEV}service"):
        kind = _text(svc, "serviceType")
        if not kind.startswith(WAN_SERVICES):
            continue
        control = urljoin(base, _text(svc, "controlURL"))
        parts = urlsplit(control)
        if parts.scheme == "http" and parts.hostname == ip:
            out.update(control=control, service=kind)
            break
    return out


def _soap(control: str, service: str, action: str, args: dict[str, Any]) -> dict[str, str]:
    return cast_dlna.soap(control, service, action, args)


def router_wan(
    finder: Callable[[], list[tuple[str, str]]] = search, fetch: Fetch = _get, soap: Soap = _soap
) -> dict[str, Any]:
    """{found, address, name, wan_ip} of the home router: found False when no router answered (many
    have UPnP turned off), wan_ip "" when it would not say."""
    for ip, location in finder():
        try:
            info = describe(fetch(location), location, ip)
        except (UpnpError, httpx.HTTPError, OSError):  # a router that can't be read: the next one, if any
            continue
        wan = ""
        if info["control"]:
            try:
                said = soap(info["control"], info["service"], "GetExternalIPAddress", {})
                wan = str(said.get("NewExternalIPAddress") or "").strip()[:45]
            except (cast_dlna.DlnaError, httpx.HTTPError, OSError):
                wan = ""
        return {"found": True, "address": ip, "name": info["name"], "wan_ip": wan}
    return {"found": False, "address": "", "name": "", "wan_ip": ""}
