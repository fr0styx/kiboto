"""Cameras on Frigate (mkt-n): the catalog's Frigate app in a Cameras window of Kiboto's own, with each
camera's live picture and what Frigate saw lately (people, cars), for the people an administrator chose.

How Kiboto reaches Frigate: the container made from Frigate's image is found through Docker, and its
API (port 5000 inside the container, which the catalog never publishes) is dialled where Kiboto can
reach it: on the network of its own the install gives Frigate and Kiboto (app_networks), on its own
address when Kiboto runs on the machine, else through a port it publishes (app_wiring_write.api_base,
as for Jellyfin and Navidrome). That port answers without a sign-in, so it never leaves the machine:
the page never talks to Frigate, only to Kiboto, which checks who asks on every picture and list.
Kiboto only reads (the config's camera names, the events list, the latest picture of a camera and
an event's thumbnail); it changes nothing in Frigate. Frigate's own settings decide what it records,
where (the recordings folder chosen at install) and what it looks for (the AI chip included).

What Kiboto keeps (data/cameras.json): for each camera, the people an administrator picked to see it.
No password or key: there is none to keep, and no picture is stored, only passed through.

Who sees them (owner, 15 Dec 2026): administrators (system:config) every camera; anyone else only
the cameras an administrator picked them for, one by one (nobody by default; a kid or a guest only
when picked); helpers never. Every picture, list and event is checked on the server, per camera.
Alerts of what Frigate sees (frigate_events.py, off by default) go only to people who may see that
camera, never to the household's shared channels.
"""

from __future__ import annotations

import datetime as _dt
import re
import time
import urllib.parse
from collections.abc import Iterator
from typing import Any

import httpx

from backend.config import logger
from backend.services.camera_access import (  # noqa: F401 - the API reads them here
    CAMERA_NAME,
    allowed,
    is_admin,
    is_snoozed,
    may_get_alert,
    may_see,
    may_see_camera,
    people_rows,
    picks,
    set_picks,
    set_snooze,
    snoozes_for,
)

IMAGES = ("blakeblackshear/frigate",)  # the catalog's image (ghcr.io/blakeblackshear/frigate)
API_PORT = 5000  # Frigate's API inside its container, without a sign-in: never published
LABELS = ("person", "car", "dog", "cat", "bicycle", "motorcycle", "bird")  # the window's filter
EVENTS_MAX = 40
TIMELINE_MAX = 200
TIMEOUT_S = 8.0
CLIP_TIMEOUT_S = 30.0
MAX_PICTURE = 6_000_000
MAX_CLIP = 50_000_000
CLIP_CHUNK = 65536
MAX_ANSWER = 8_000_000
MAX_SDP = 131_072
FOUND_FOR_S = 60.0  # how long "Frigate is installed" is kept for Start's list (/api/auth/me)
BASE_TTL_S = 45.0  # cache Frigate's internal URL across thumbnail/event bursts
LIVE_CAMERA_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._\-]{1,80}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EVENT = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._\-]{1,120}$")
_RANGE_RE = re.compile(r"^bytes=\d*-\d*$")
_FOUND: dict[str, float] = {"at": -1e9, "yes": 0.0}
_BASE_CACHE: dict[str, Any] = {"at": -1e9, "url": ""}
# tests put an httpx.MockTransport here: Frigate is never reached for real in tests
TRANSPORT: httpx.BaseTransport | None = None


class CamerasError(RuntimeError):
    """Frigate could not be read; the text says why, for the person."""


class NotFound(CamerasError):
    """Frigate has no such camera or event."""


# --- finding Frigate --------------------------------------------------------------------------------


def _is_frigate(c: dict[str, Any]) -> bool:
    from backend.services.image_ref import split_ref

    image = str(c.get("Image") or "")
    repo = split_ref(image)[1] if image else ""
    return any(repo == name or repo.endswith("/" + name) for name in IMAGES)


def find_frigate() -> dict[str, Any] | None:
    """Frigate's container (the first made from its image), or None when it isn't installed."""
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError as e:
        raise CamerasError("Docker does not answer, so Frigate can't be found.") from e
    if status != 200 or not isinstance(listed, list):
        raise CamerasError("Docker does not answer, so Frigate can't be found.")
    return next((c for c in listed if isinstance(c, dict) and _is_frigate(c)), None)


def _installed_from_docker_stats() -> bool | None:
    """Check `docker_stats.read_docker_containers()` cache; returns None if Docker socket is absent."""
    from backend.hardware import docker_stats

    try:
        containers = docker_stats.read_docker_containers()
        state = docker_stats.docker_state()
    except (OSError, RuntimeError, ValueError):
        return None
    if not state.get("available"):
        return None
    return any(_is_frigate({"Image": str(c.get("image") or "")}) for c in containers if isinstance(c, dict))


def installed_now(now: float | None = None) -> bool:
    """Frigate is installed, as Docker said within the last minute (for Start's list: cheap to ask)."""
    now = time.monotonic() if now is None else now
    if now - _FOUND["at"] >= FOUND_FOR_S:
        from_cache = _installed_from_docker_stats()
        if from_cache is not None:
            yes = from_cache
        else:
            try:
                yes = find_frigate() is not None
            except CamerasError:
                yes = False
        _FOUND.update(at=now, yes=1.0 if yes else 0.0)
    return bool(_FOUND["yes"])


def listed_for(user: dict[str, Any]) -> bool:
    """Start lists Cameras for this person (/api/auth/me): they may see them and Frigate is installed."""
    ok = may_see(
        str(user.get("username") or ""),
        str(user.get("role_id") or ""),
        user.get("scopes"),
        str(user.get("status") or "active"),
    )
    return ok and installed_now()


def clear_base_cache() -> None:
    """Forget the cached Frigate URL (e.g., on connection error or container state change)."""
    _BASE_CACHE.update(at=-1e9, url="")


def _base(now: float | None = None) -> str:
    from backend.services import app_networks
    from backend.services.app_wiring_write import api_base

    ts = time.monotonic() if now is None else now
    cached_url = str(_BASE_CACHE.get("url") or "")
    if cached_url and ts - float(_BASE_CACHE.get("at") or -1e9) < BASE_TTL_S:
        return cached_url

    c = find_frigate()
    if c is None:
        clear_base_cache()
        raise CamerasError("Frigate is not installed. Install it from App Center first.")
    if str(c.get("State") or "") != "running":
        clear_base_cache()
        raise CamerasError("Frigate is not running. Start it in App Center first.")
    base = api_base(c, API_PORT, app_networks._me())
    if not base:
        clear_base_cache()
        raise CamerasError("Kiboto can't reach Frigate: it shares no network with Kiboto.")
    _BASE_CACHE.update(at=ts, url=base)
    return base


def _get(path: str, params: dict[str, Any] | None = None, limit: int = MAX_ANSWER) -> httpx.Response:
    try:
        with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
            r = client.get(_base() + path, params=params)
    except httpx.HTTPError as e:
        clear_base_cache()
        raise CamerasError("Frigate does not answer. Is it running?") from e
    if r.status_code == 404:
        raise NotFound("Frigate has no such camera or event.")
    if r.status_code != 200 or len(r.content) > limit:
        raise CamerasError(f"Frigate answered {r.status_code}.")
    return r


def _json(path: str, params: dict[str, Any] | None = None) -> Any:
    try:
        return _get(path, params).json()
    except ValueError as e:
        raise CamerasError("Frigate's answer could not be read.") from e


# --- what the window shows --------------------------------------------------------------------------


def camera_names() -> list[str]:
    """The cameras in Frigate's config that are switched on."""
    cfg = _json("/api/config")
    cams = cfg.get("cameras") if isinstance(cfg, dict) else None
    if not isinstance(cams, dict):
        return []
    return sorted(
        str(n)
        for n, c in cams.items()
        if CAMERA_NAME.match(str(n)) and not (isinstance(c, dict) and c.get("enabled") is False)
    )


def status() -> dict[str, Any]:
    """The window's state. Never raises for Frigate's sake: `problem` says why."""
    out: dict[str, Any] = {"installed": False, "running": False, "cameras": [], "problem": ""}
    try:
        c = find_frigate()
    except CamerasError as e:
        out["problem"] = str(e)
        return out
    if c is None:
        clear_base_cache()
        return out
    out.update(installed=True, running=str(c.get("State") or "") == "running")
    if not out["running"]:
        clear_base_cache()
        return out
    try:
        out["cameras"] = camera_names()
    except CamerasError as e:
        out["problem"] = str(e)
    return out


def _score(ev: dict[str, Any]) -> float:
    raw = ev.get("data")
    data: dict[str, Any] = raw if isinstance(raw, dict) else {}
    for v in (data.get("top_score"), ev.get("top_score"), data.get("score"), ev.get("score")):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return round(float(v), 3)
    return 0.0


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def event_row(ev: dict[str, Any]) -> dict[str, Any] | None:
    eid, camera = str(ev.get("id") or ""), str(ev.get("camera") or "")
    if not _EVENT.match(eid) or not CAMERA_NAME.match(camera):
        return None
    return {
        "id": eid,
        "camera": camera,
        "label": str(ev.get("label") or "")[:32],
        "start": _num(ev.get("start_time")) or 0.0,
        "end": _num(ev.get("end_time")),
        "score": _score(ev),
        "zones": [str(z)[:64] for z in (ev.get("zones") or []) if z][:8],
    }


def _day_bounds(day: str) -> tuple[float, float]:
    if not _DAY_RE.match(day):
        raise ValueError("Use a date like YYYY-MM-DD.")
    try:
        parsed = _dt.date.fromisoformat(day)
    except ValueError as e:
        raise ValueError("Use a valid calendar date.") from e
    start_dt = _dt.datetime(parsed.year, parsed.month, parsed.day, tzinfo=_dt.UTC)
    start_ts = start_dt.timestamp()
    return start_ts, start_ts + 86400.0


def events(label: str = "", camera: str = "", cams: set[str] | None = None, day: str = "") -> list[dict[str, Any]]:
    """What Frigate saw lately (or on a specific UTC day) on `cams` (None: every camera), newest first."""
    if label and label not in LABELS:
        raise ValueError(f"Pick one of: {', '.join(LABELS)}.")
    if camera and not CAMERA_NAME.match(camera):
        raise ValueError("That is not a camera's name.")
    if camera and cams is not None and camera not in cams:
        raise NotFound("Frigate has no such camera or event.")
    day_clean = str(day or "").strip()
    bounds = _day_bounds(day_clean) if day_clean else None
    if cams is not None and not cams:
        return []
    limit = TIMELINE_MAX if bounds else EVENTS_MAX
    params = {"limit": str(limit), "labels": label or ",".join(LABELS), "include_thumbnails": "0"}
    if camera or cams is not None:
        params["cameras"] = camera or ",".join(sorted(cams or ()))
    if bounds:
        params["after"] = str(int(bounds[0]))
        params["before"] = str(int(bounds[1]))
    listed = _json("/api/events", params)
    rows = [
        event_row(ev)
        for ev in (listed if isinstance(listed, list) else [])
        if isinstance(ev, dict) and not ev.get("false_positive")
    ]
    out = [r for r in rows if r and (cams is None or r["camera"] in cams)]
    if bounds:
        out = [r for r in out if bounds[0] <= r["start"] < bounds[1]]
    return sorted(out, key=lambda r: r["start"], reverse=True)[:limit]


def _picture(path: str, params: dict[str, Any] | None = None) -> tuple[bytes, str]:
    r = _get(path, params, MAX_PICTURE)
    kind = str(r.headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind not in ("image/jpeg", "image/webp", "image/png"):
        raise CamerasError("Frigate's answer was not a picture.")
    return r.content, kind


def latest(camera: str, height: int = 360) -> tuple[bytes, str]:
    """The camera's newest picture (Frigate's latest.jpg), at most `height` pixels high."""
    if not CAMERA_NAME.match(camera or ""):
        raise NotFound("That is not a camera's name.")
    return _picture(f"/api/{camera}/latest.jpg", {"h": str(max(120, min(int(height), 1080)))})


def _require_event_access(event_id: str, cams: set[str] | None = None) -> dict[str, Any]:
    """Verify event id format and fetch metadata from Frigate to enforce per-camera access."""
    if not _EVENT.match(event_id or ""):
        raise NotFound("That is not an event.")
    ev = _json(f"/api/events/{event_id}")
    cam = str(ev.get("camera") or "") if isinstance(ev, dict) else ""
    if not isinstance(ev, dict) or not CAMERA_NAME.match(cam):
        raise NotFound("Frigate has no such camera or event.")
    if cams is not None and cam not in cams:
        raise NotFound("Frigate has no such camera or event.")
    return ev


def thumbnail(event_id: str, cams: set[str] | None = None) -> tuple[bytes, str]:
    """An event's small picture, when its camera is one of `cams` (None: every camera)."""
    if not _EVENT.match(event_id or ""):
        raise NotFound("That is not an event.")
    if cams is not None:
        _require_event_access(event_id, cams)
    return _picture(f"/api/events/{event_id}/thumbnail.jpg")


def snapshot(event_id: str, cams: set[str] | None = None) -> tuple[bytes, str]:
    """An event's full-resolution snapshot, after verifying camera access via event metadata."""
    _require_event_access(event_id, cams)
    return _picture(f"/api/events/{event_id}/snapshot.jpg")


def open_clip(
    event_id: str, cams: set[str] | None = None, range_header: str | None = None
) -> tuple[Iterator[bytes], str, int, dict[str, str]]:
    """Stream an event's MP4 clip (bounded at MAX_CLIP, relaying single-range requests) after verifying access."""
    _require_event_access(event_id, cams)
    base = _base()
    req_headers: dict[str, str] = {}
    raw_range = str(range_header or "").strip()
    if raw_range and _RANGE_RE.match(raw_range):
        req_headers["Range"] = raw_range

    client = httpx.Client(timeout=CLIP_TIMEOUT_S, transport=TRANSPORT, follow_redirects=False)
    entered = False
    try:
        cm = client.stream("GET", base + f"/api/events/{event_id}/clip.mp4", headers=req_headers)
        r = cm.__enter__()
        entered = True
    except httpx.HTTPError as e:
        clear_base_cache()
        raise CamerasError("Frigate does not answer. Is it running?") from e
    finally:
        if not entered:
            client.close()

    if r.status_code == 404:
        cm.__exit__(None, None, None)
        client.close()
        raise NotFound("Frigate has no such camera or event.")
    if r.status_code == 416:
        relay_416: dict[str, str] = {"Accept-Ranges": "bytes"}
        if r.headers.get("content-range"):
            relay_416["Content-Range"] = str(r.headers["content-range"])
        cm.__exit__(None, None, None)
        client.close()
        return iter(()), "video/mp4", 416, relay_416

    kind = str(r.headers.get("content-type") or "").split(";")[0].strip().lower()
    clen_raw = str(r.headers.get("content-length") or "").strip()
    clen = int(clen_raw) if clen_raw.isdigit() else None
    if (
        r.status_code not in (200, 206)
        or (clen is not None and clen > MAX_CLIP)
        or kind not in ("video/mp4", "application/octet-stream")
    ):
        code = r.status_code
        cm.__exit__(None, None, None)
        client.close()
        if code not in (200, 206):
            raise CamerasError(f"Frigate answered {code}.")
        raise CamerasError("Frigate's answer was not a video clip.")

    status_code = r.status_code
    relay_headers: dict[str, str] = {"Accept-Ranges": "bytes"}
    if r.headers.get("content-range"):
        relay_headers["Content-Range"] = str(r.headers["content-range"])
    if clen is not None:
        relay_headers["Content-Length"] = str(clen)

    def _chunks() -> Iterator[bytes]:
        sent = 0
        try:
            for chunk in r.iter_bytes(CLIP_CHUNK):
                if not chunk:
                    continue
                if sent + len(chunk) > MAX_CLIP:
                    piece = chunk[: MAX_CLIP - sent]
                    if piece:
                        yield piece
                    break
                sent += len(chunk)
                yield chunk
        finally:
            cm.__exit__(None, None, None)
            client.close()

    return _chunks(), "video/mp4", status_code, relay_headers


def validate_live_camera(camera: str) -> str:
    cam = str(camera or "")
    if not LIVE_CAMERA_RE.match(cam):
        raise NotFound("That is not a camera's name.")
    return cam


def webrtc_offer(camera: str, sdp: str) -> str:
    """Proxy a WebRTC SDP offer to Frigate's internal go2rtc endpoint and return the SDP answer."""
    cam = validate_live_camera(camera)
    offer = str(sdp or "").strip()
    if not offer or len(offer.encode("utf-8")) > MAX_SDP or "v=" not in offer:
        raise ValueError("Invalid WebRTC offer.")
    try:
        with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
            r = client.post(
                _base() + "/api/go2rtc/api/webrtc",
                params={"src": cam},
                content=offer.encode("utf-8"),
                headers={"Content-Type": "application/sdp"},
            )
    except httpx.HTTPError as e:
        clear_base_cache()
        raise CamerasError("Live stream proxy could not reach Frigate.") from e
    if r.status_code == 404:
        raise NotFound("Frigate has no live stream for this camera.")
    if r.status_code != 200 or len(r.content) > MAX_SDP:
        raise CamerasError("Live stream negotiation failed.")
    answer = r.text.strip()
    if not answer or "v=" not in answer:
        raise CamerasError("Live stream returned an invalid answer.")
    return answer


def live_ws_url(camera: str) -> str:
    """Internal go2rtc MSE WebSocket URL for `camera` (never returned to clients)."""
    cam = validate_live_camera(camera)
    base = _base()
    parsed = urllib.parse.urlsplit(base)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    query = urllib.parse.urlencode({"src": cam})
    return urllib.parse.urlunsplit((ws_scheme, parsed.netloc, "/live/mse/api/ws", query, ""))
