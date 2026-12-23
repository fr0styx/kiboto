"""DLNA/UPnP media renderers (smart TVs, AV receivers, speakers): plain HTTP and SOAP.

A renderer found by SSDP (cast_find.py) has a description document naming its services. Kiboto
uses three: AVTransport (SetAVTransportURI with the film's address, Play, Pause, Seek, Stop, where
it is), RenderingControl (the volume) and ConnectionManager (GetProtocolInfo: the formats the
renderer says it plays, which decide whether the film goes as it is or converted).

Every address comes from the device itself and must stay on it: the description is read from the
host that answered the search, and a service whose control address points at another host is not
used. Answers are read as a stream, capped in size and in time; documents with a DOCTYPE are refused
(no entities are expanded).
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from html import escape
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

TIMEOUT_S = 5.0  # each read
DEADLINE_S = 10.0  # the whole answer
MAX_BYTES = 256 * 1024
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
CM = "urn:schemas-upnp-org:service:ConnectionManager:1"
_DEV = "{urn:schemas-upnp-org:device-1-0}"
_STATES = {
    "PLAYING": "playing",
    "PAUSED_PLAYBACK": "paused",
    "STOPPED": "stopped",
    "TRANSITIONING": "buffering",
    "NO_MEDIA_PRESENT": "stopped",
}


class DlnaError(RuntimeError):
    """The renderer refused (with its UPnP error) or did not answer."""


def _parse(raw: bytes) -> ET.Element:
    if len(raw) > MAX_BYTES:
        raise DlnaError("the device sent too much")
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise DlnaError("the device sent a document Kiboto does not read")
    try:
        return ET.fromstring(raw)  # noqa: S314 - no DOCTYPE, so no entities (checked above)
    except ET.ParseError as e:
        raise DlnaError("the device sent something unreadable") from e


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_S, follow_redirects=False, trust_env=False)


def _now() -> float:
    return time.monotonic()


def _fetch(method: str, url: str, **kw: Any) -> tuple[int, bytes]:
    """(status, body) read as a stream: reading stops past MAX_BYTES (the rest is never fetched)
    and the whole answer must come within DEADLINE_S, however slowly the device sends it."""
    deadline = _now() + DEADLINE_S
    body = bytearray()
    try:
        with _client() as c, c.stream(method, url, **kw) as r:
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    break
                if _now() > deadline:
                    raise DlnaError("the device took too long to answer")
            return r.status_code, bytes(body[: MAX_BYTES + 1])
    except httpx.HTTPError as e:
        raise DlnaError(f"the device did not answer: {e}") from e


def _get(url: str) -> bytes:
    status, body = _fetch("GET", url, headers={"User-Agent": "Kiboto/2 UPnP/1.1"})
    if status != 200:
        raise DlnaError(f"the device answered {status}")
    return body


def _text(el: ET.Element | None, tag: str) -> str:
    found = el.find(f"{_DEV}{tag}") if el is not None else None
    return (found.text or "").strip()[:200] if found is not None else ""


def describe(location: str, ip: str, fetch: Any = None) -> dict[str, Any]:
    """{name, model, maker, udn, services: {AVT|RC|CM: control url}} of a renderer, its
    control addresses on the device itself (others are dropped)."""
    root = _parse((fetch or _get)(location))
    device = root.find(f"{_DEV}device")
    base = _text(root, "URLBase") or location
    services: dict[str, str] = {}
    for svc in root.iter(f"{_DEV}service"):
        kind = _text(svc, "serviceType")
        control = urljoin(base, _text(svc, "controlURL"))
        parts = urlsplit(control)
        if parts.scheme != "http" or parts.hostname != ip:
            continue
        for want in (AVT, RC, CM):
            if kind.startswith(want[:-1]) and want not in services:
                services[want] = control
    return {
        "name": _text(device, "friendlyName"),
        "model": " ".join(x for x in (_text(device, "manufacturer"), _text(device, "modelName")) if x),
        "udn": _text(device, "UDN"),
        "services": services,
    }


def envelope(service: str, action: str, args: dict[str, Any]) -> bytes:
    body = "".join(f"<{k}>{escape(str(v), quote=False)}</{k}>" for k, v in args.items())
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service}">{body}</u:{action}>'
        "</s:Body></s:Envelope>"
    ).encode()


def _fault(root: ET.Element) -> str:
    code = desc = ""
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "errorCode":
            code = (el.text or "").strip()
        elif tag == "errorDescription":
            desc = (el.text or "").strip()
    return f"UPnP error {code} {desc}".strip()[:200]


def soap(control: str, service: str, action: str, args: dict[str, Any], post: Any = None) -> dict[str, str]:
    """Calls one action; returns the answer's out-arguments by name. DlnaError on a fault."""
    headers = {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{service}#{action}"',
        "User-Agent": "Kiboto/2 UPnP/1.1",
    }
    status, raw = (post or _post)(control, envelope(service, action, args), headers)
    root = _parse(raw) if raw else None
    if status != 200:
        raise DlnaError(_fault(root) if root is not None else f"the device answered {status}")
    out: dict[str, str] = {}
    if root is not None:
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == f"{action}Response":
                out = {child.tag.rsplit("}", 1)[-1]: (child.text or "") for child in el}
    return out


def _post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
    return _fetch("POST", url, content=body, headers=headers)


# --- what Kiboto asks ---------------------------------------------------------------------------
def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def seconds(text: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})(?:\.\d+)?\s*$", text or "")
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def sink_types(cm_control: str, post: Any = None) -> list[str]:
    """The MIME types the renderer says it plays ("http-get:*:video/mp4:..."), lower case."""
    sink = soap(cm_control, CM, "GetProtocolInfo", {}, post).get("Sink", "")
    out = []
    for entry in sink.split(","):
        parts = entry.strip().split(":")
        if len(parts) >= 3 and parts[0] in ("http-get", "*") and parts[2] and parts[2] not in out:
            out.append(parts[2].lower())
    return out[:200]


def didl(url: str, title: str, mime: str, live: bool) -> str:
    """The DIDL-Lite description a renderer shows (title) and plays (one resource)."""
    flags = (
        "DLNA.ORG_OP=00;DLNA.ORG_CI=1;DLNA.ORG_FLAGS=01700000000000000000000000000000"
        if live
        else ("DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
    )
    kind = "object.item.audioItem.musicTrack" if mime.startswith("audio/") else "object.item.videoItem"
    if mime.startswith("image/"):  # a photo of a slideshow: shown, not played (no ranges, no seeking)
        kind = "object.item.imageItem.photo"
        flags = "DLNA.ORG_PN=JPEG_LRG;DLNA.ORG_OP=00;DLNA.ORG_FLAGS=00900000000000000000000000000000"
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        f'<item id="kiboto-cast" parentID="0" restricted="1"><dc:title>{escape(title[:200])}</dc:title>'
        f"<upnp:class>{kind}</upnp:class>"
        f'<res protocolInfo="http-get:*:{escape(mime)}:{flags}">{escape(url)}</res></item></DIDL-Lite>'
    )


def play(services: dict[str, str], url: str, title: str, mime: str, start: float, live: bool, post: Any = None):
    avt = services[AVT]
    meta = didl(url, title, mime, live)
    soap(avt, AVT, "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": url, "CurrentURIMetaData": meta}, post)
    soap(avt, AVT, "Play", {"InstanceID": 0, "Speed": 1}, post)
    if start > 1 and not live:
        try:
            soap(avt, AVT, "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": clock(start)}, post)
        except DlnaError:  # some renderers seek only once playing; the film then starts at the top
            return False
    return True


def command(services: dict[str, str], action: str, value: float | None = None, post: Any = None) -> None:
    avt = services[AVT]
    if action == "play":
        soap(avt, AVT, "Play", {"InstanceID": 0, "Speed": 1}, post)
    elif action == "pause":
        soap(avt, AVT, "Pause", {"InstanceID": 0}, post)
    elif action == "stop":
        soap(avt, AVT, "Stop", {"InstanceID": 0}, post)
    elif action == "seek":
        soap(avt, AVT, "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": clock(value or 0)}, post)
    else:
        raise DlnaError(f"unknown action {action}")


def status(services: dict[str, str], post: Any = None) -> dict[str, Any]:
    avt = services[AVT]
    info = soap(avt, AVT, "GetTransportInfo", {"InstanceID": 0}, post)
    pos = soap(avt, AVT, "GetPositionInfo", {"InstanceID": 0}, post)
    return {
        "state": _STATES.get(info.get("CurrentTransportState", ""), "buffering"),
        "position": seconds(pos.get("RelTime", "")) or 0.0,
        "duration": seconds(pos.get("TrackDuration", "")),
    }


def volume(services: dict[str, str], level: float | None = None, muted: bool | None = None, post: Any = None):
    """{level 0..1, muted}; sets it first when asked. None when the renderer has no volume."""
    rc = services.get(RC)
    if not rc:
        return None
    if level is not None:
        target = round(max(0.0, min(1.0, level)) * 100)
        soap(rc, RC, "SetVolume", {"InstanceID": 0, "Channel": "Master", "DesiredVolume": target}, post)
    if muted is not None:
        soap(rc, RC, "SetMute", {"InstanceID": 0, "Channel": "Master", "DesiredMute": int(muted)}, post)
    got = soap(rc, RC, "GetVolume", {"InstanceID": 0, "Channel": "Master"}, post).get("CurrentVolume", "")
    try:  # what the renderer says now, not what was asked
        said_mute = soap(rc, RC, "GetMute", {"InstanceID": 0, "Channel": "Master"}, post).get("CurrentMute", "")
        is_muted = said_mute.strip().lower() in ("1", "true", "yes")
    except DlnaError:  # a renderer without GetMute: what was just asked, else not muted
        is_muted = bool(muted)
    return {"level": int(got) / 100 if got.isdigit() else None, "muted": is_muted}
