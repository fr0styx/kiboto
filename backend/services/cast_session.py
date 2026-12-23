"""A film playing on a TV or speaker: sending it, the address the device fetches it from, and
play, pause, seek, volume and stop from Kiboto.

The device gets an address of its own for the one film: http://<this NAS on the home network>:
<port>/api/cast/media/<token>/<name>. The token is random, works only while the cast lasts (at
most SESSION_MAX_S) and only from the home network, and is forgotten when the cast stops, when
casting is turned off, and when Kiboto restarts. What the device can play decides what that
address serves (cast_plan.py): the file as it is (with byte ranges, so the device seeks itself),
a converted copy Kiboto already keeps, or a live conversion from video_compat (copy: sound made
AAC; full: H.264 and AAC up to 1080p), which a seek starts again at the new place.

Who may control a cast: the person who started it and administrators.

The browser's own pickers (AirPlay in Safari, Remote Playback in Chrome on Android) get the same kind
of address (browser_link): the person's player plays it while the browser sends it to the device the
person picked there. Kiboto does not talk to that device, so such a link serves only what needs no
conversion (the file as it is, or a converted copy Kiboto already keeps), one per person at a time,
and is not listed among the casts.
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from backend import runtime
from backend.config import logger
from backend.errors import SaidError
from backend.services import (
    cast,
    cast_airplay,
    cast_appletv,
    cast_chromecast,
    cast_dlna,
    cast_find,
    cast_plan,
    media_info,
    video_compat,
)

SESSION_MAX_S = 8 * 3600
MAX_SESSIONS = 8
QUALITY = "1080"
_lock = threading.Lock()
_sessions: dict[str, Cast] = {}
_starting: set[str] = set()  # devices a film is being sent to now (held under _lock until it is kept)
DeviceError = (cast_chromecast.CastError, cast_dlna.DlnaError, cast_airplay.AirPlayError, cast_appletv.AppleTVError)


@dataclass
class Cast:
    id: str
    token: str
    device: dict[str, Any]
    target: str
    name: str
    owner: str
    mode: str
    duration: float | None
    kept: str | None = None  # a converted copy already on disk, served as a file
    offset: float = 0.0  # where in the film the live stream the device plays begins
    expires: float = field(default_factory=lambda: time.time() + SESSION_MAX_S)
    airplay: Any = None
    last: dict[str, Any] = field(default_factory=dict)
    path: str = ""  # the film as the person named it, so their player finds its cast again
    # one request at a time talks to the device: the player's poll every 2 s, a control and a stop
    # share one connection (the legacy AirPlay one is not thread-safe)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)
    home_peers: set[str] = field(default_factory=set, repr=False)  # addresses already let fetch the film

    @property
    def live(self) -> bool:
        return self.mode != cast_plan.DIRECT and not self.kept


# --- where the device fetches the film -----------------------------------------------------------
def _web_port() -> int:
    from backend import settings
    from backend.services import nas_name

    if runtime.native():
        return int(settings.current("port") or 8082)
    return nas_name.web_port(nas_name._self())


def base_url(device: dict[str, Any]) -> str:
    """http://<this NAS on the home network>:<port>, as the device reaches it (a film's address, a
    slideshow's photos)."""
    host = str(device.get("via") or "") or cast_find.via(str(device["ip"]))
    if not host:
        raise SaidError("Kiboto could not tell its own address on the home network.", "cast_no_address")
    return f"http://{host}:{_web_port()}"


def media_url(c: Cast, start: float = 0.0) -> str:
    ext = ".mp4" if c.mode != cast_plan.DIRECT else os.path.splitext(c.name)[1].lower()
    url = f"{base_url(c.device)}/api/cast/media/{c.token}/{quote('film' + ext)}"
    return url + (f"?start={start:.3f}" if c.live and start > 0 else "")


def mime(c: Cast) -> str:
    return "video/mp4" if c.mode != cast_plan.DIRECT else cast_plan.mime_of(c.name)


def by_token(token: str) -> Cast | None:
    """The cast a media address belongs to, while it lasts."""
    _purge()
    with _lock:
        return next((c for c in _sessions.values() if secrets.compare_digest(c.token, token)), None)


def options(c: Cast) -> video_compat.Options:
    return video_compat.options(c.mode if c.mode != cast_plan.DIRECT else video_compat.FULL, quality=QUALITY)


# --- sending and controlling ---------------------------------------------------------------------
def _title(c: Cast) -> str:
    return os.path.splitext(c.name)[0]


def _airplay_for(dev: dict[str, Any]) -> Any:
    """A paired Apple TV over AirPlay 2 (cast_appletv.py), any other receiver the legacy way."""
    key = str(dev.get("pair_id") or "")
    creds = cast_appletv.credentials(key) if key and cast_appletv.available() else ""
    return cast_appletv.Session(dev, creds) if creds else cast_airplay.Session(dev["ip"], dev["port"])


def _send(c: Cast, start: float) -> None:
    """Tells the device to play the film from `start` seconds."""
    kind, url = c.device["kind"], media_url(c, start)
    at = 0.0 if c.live else start
    if kind == "chromecast":
        with cast_chromecast.Connection(c.device["ip"], c.device["port"]) as conn:
            cast_chromecast.load(conn, url, mime(c), _title(c), at, c.live)
    elif kind == "dlna":
        cast_dlna.play(c.device["services"], url, _title(c), mime(c), at, c.live)
    else:
        if c.airplay is None:
            c.airplay = _airplay_for(c.device)
        if isinstance(c.airplay, cast_appletv.Session):
            c.airplay.play(url, at)
            return
        frac = at / c.duration if c.duration and at else 0.0
        c.airplay.play(url, frac)


def _pair_first(dev: dict[str, Any]) -> SaidError:
    if cast_appletv.available():
        if str(dev.get("model") or "").startswith("AppleTV"):
            return SaidError(
                "This Apple TV needs to be paired once. An administrator can pair it in Settings, Network.",
                "cast_pair_first",
            )
        return SaidError(
            "This AirPlay receiver needs to be paired once. An administrator can pair it in Settings, Network.",
            "cast_pair_first_receiver",
        )
    return SaidError("This AirPlay receiver asks to be paired, which Kiboto can't do yet.", "cast_pairing")


def _said(e: Exception, dev: dict[str, Any]) -> SaidError:
    if isinstance(e, cast_appletv.AppleTVError) and e.pairing:
        return SaidError(
            "This Apple TV no longer takes Kiboto's pairing. An administrator can forget it and pair it"
            " again in Settings, Network.",
            "cast_pair_again",
        )
    if isinstance(e, cast_appletv.AppleTVError) and e.only_stop:
        return SaidError("This Apple TV takes only Stop from Kiboto.", "cast_only_stop")
    if isinstance(e, cast_airplay.AirPlayError) and e.pairing:
        cast.remember_pairing_asked(dev["id"])  # the list says "pair first" from now on
        return _pair_first(dev)
    logger.info("[Cast] the device refused: %s", e)
    return SaidError("The TV or speaker did not take the film.", "cast_device_failed")


def start(dev_id: str, target: str, name: str, owner: str, at: float = 0.0, path: str = "") -> dict[str, Any]:
    cast.require_on()
    dev = cast.device(dev_id)
    if cast.asks_pairing(dev) and not cast.pairing(dev)["paired"]:
        raise _pair_first(dev)
    info = media_info.probe(target) or {}
    mode = cast_plan.choose(dev, info, name) if info else None
    if not mode:
        raise SaidError("This TV or speaker can't play this file.", "cast_cant_play")
    length = float(info.get("duration") or 0) or None
    c = Cast(secrets.token_hex(8), secrets.token_urlsafe(24), dev, target, name, owner, mode, length, path=path)
    if mode != cast_plan.DIRECT:
        c.kept = video_compat.cached(target, options(c))
    at = max(0.0, min(float(at or 0), float(c.duration or at or 0)))
    c.offset = at if c.live else 0.0
    old = _make_room(dev_id)
    kept = False
    try:
        for o in old:
            _forget(o)
        for taken in cast.DEVICE_TAKEN:  # a photo slideshow on the device ends
            taken(dev_id, "film")
        _send(c, at)
        with _lock:
            _sessions[c.id] = c
        kept = True
    except DeviceError as e:
        raise _said(e, dev) from e
    finally:
        with _lock:
            _starting.discard(dev_id)
        if not kept:
            _close(c)
    c.last = {"state": "buffering", "position": at}
    logger.info("[Cast] %s sent a film to a %s (%s)", owner, dev["kind"], mode)
    return view(c)


BROWSER = "browser"
PICKERS = ("airplay", "remote")


def _picker_mode(picker: str, info: dict[str, Any], name: str) -> str | None:
    """What the device behind a browser's picker plays: AirPlay as an Apple TV, Remote Playback (a
    Chromecast or Google TV picked in Chrome) as the plainest Chromecast."""
    if picker == "airplay":
        return cast_plan.airplay(info, name)
    return cast_plan.chromecast("", True, info, name)


def browser_link(picker: str, target: str, name: str, owner: str, path: str = "", check: bool = False):
    """A short-lived address of the film for the browser's own picker ({id, url, mode, mime}); with
    `check`, only whether there would be one ({mode}). The person's earlier link ends."""
    cast.require_on()
    if picker not in PICKERS:
        raise SaidError("Unknown picker.", "cast_bad_action")
    info = media_info.probe(target) or {}
    mode = _picker_mode(picker, info, name) if info else None
    if not mode:
        raise SaidError("This TV or speaker can't play this file.", "cast_cant_play")
    dev = {"id": f"{BROWSER}:{owner}", "name": "", "kind": BROWSER, "picker": picker}
    length = float(info.get("duration") or 0) or None
    c = Cast(secrets.token_hex(8), secrets.token_urlsafe(24), dev, target, name, owner, mode, length, path=path)
    if mode != cast_plan.DIRECT:
        c.kept = video_compat.cached(target, options(c))
    if c.live:  # a live conversion needs Kiboto to restart it at each seek: Play on a TV or speaker does that
        raise SaidError("This TV or speaker can't play this file.", "cast_cant_play")
    if check:
        return {"mode": mode}
    old = _make_room(dev["id"])
    try:
        for o in old:
            _forget(o)
        with _lock:
            _sessions[c.id] = c
    finally:
        with _lock:
            _starting.discard(dev["id"])
    c.last = {"state": "playing", "position": 0.0}
    logger.info("[Cast] %s made a link for the browser's %s picker (%s)", owner, picker, mode)
    ext = ".mp4" if c.mode != cast_plan.DIRECT else os.path.splitext(c.name)[1].lower()
    return {"id": c.id, "url": f"/api/cast/media/{c.token}/{quote('film' + ext)}", "mode": mode, "mime": mime(c)}


def _make_room(dev_id: str) -> list[Cast]:
    """One cast per device (a new film replaces the old), and at most MAX_SESSIONS. The device is
    reserved until start() keeps the cast or gives up, so two films sent at once can't both stay.
    Returns the casts on the device, for start() to end."""
    with _lock:
        if dev_id in _starting:
            raise SaidError("A film is being sent to this device right now. Try again in a moment.", "cast_sending")
        old = [c for c in _sessions.values() if c.device["id"] == dev_id]
        if len(_sessions) - len(old) + len(_starting) >= MAX_SESSIONS:
            raise SaidError("Too many films are being cast right now.", "cast_busy")
        _starting.add(dev_id)
    return old


def _owned(sid: str, user: str, admin: bool) -> Cast:
    _purge()
    with _lock:
        c = _sessions.get(sid)
    if c is None or (c.owner != user and not admin):
        raise KeyError(sid)
    return c


def _read(c: Cast) -> dict[str, Any]:
    kind = c.device["kind"]
    vol = None
    if kind == "chromecast":
        with cast_chromecast.Connection(c.device["ip"], c.device["port"]) as conn:
            _t, st = cast_chromecast.media_status(conn)
            vol = cast_chromecast.volume(conn)
        if st.get("idle_reason") == "FINISHED":
            st["state"] = "ended"
    elif kind == "dlna":
        st = cast_dlna.status(c.device["services"])
        vol = cast_dlna.volume(c.device["services"])
    else:
        airplay = c.airplay  # read once: a stop may clear it meanwhile
        st = airplay.status() if airplay else {"state": "stopped", "position": 0.0}
    st = {**st, "volume": vol}
    if c.live:
        st["position"] = c.offset + float(st.get("position") or 0.0)
    return st


def view(c: Cast) -> dict[str, Any]:
    st = c.last
    return {
        "id": c.id,
        "device": cast.public(c.device),
        "mode": c.mode,
        "converted": c.mode != cast_plan.DIRECT,
        "state": st.get("state", "buffering"),
        "position": round(float(st.get("position") or 0.0), 1),
        "duration": c.duration or st.get("duration"),
        "volume": st.get("volume"),
        "name": c.name,
        "path": c.path,
    }


def mine(user: str, admin: bool) -> list[dict[str, Any]]:
    """The casts this person may control (an administrator: every one), as last seen."""
    _purge()
    with _lock:
        every = list(_sessions.values())
    return [view(c) for c in every if (c.owner == user or admin) and c.device["kind"] != BROWSER]


def status(sid: str, user: str, admin: bool) -> dict[str, Any]:
    c = _owned(sid, user, admin)
    with c.lock:
        try:
            c.last = _read(c)
        except DeviceError as e:
            logger.info("[Cast] no status from the device: %s", e)
            c.last = {**c.last, "state": "lost"}
    return view(c)


def control(sid: str, user: str, admin: bool, action: str, value: Any = None) -> dict[str, Any]:
    c = _owned(sid, user, admin)
    with c.lock:
        try:
            _act(c, action, value)
        except DeviceError as e:
            raise _said(e, c.device) from e
    return status(sid, user, admin)


def _act(c: Cast, action: str, value: Any) -> None:
    kind = c.device["kind"]
    if action == "seek":
        at = max(0.0, min(float(value or 0), float(c.duration or value or 0)))
        if c.live:  # a live conversion starts again at the new place
            c.offset = at
            _send(c, at)
            return
        value = at
    if action in ("volume", "mute"):
        if action == "volume" and (isinstance(value, bool) or not isinstance(value, int | float)):
            raise SaidError("Choose a volume from 0 to 100 %.", "cast_bad_value")
        level = float(value) if action == "volume" else None
        muted = bool(value) if action == "mute" else None
        if kind == "chromecast":
            with cast_chromecast.Connection(c.device["ip"], c.device["port"]) as conn:
                cast_chromecast.volume(conn, level, muted)
        elif kind == "dlna":
            cast_dlna.volume(c.device["services"], level, muted)
        else:
            raise SaidError("This receiver keeps its own volume.", "cast_no_volume")
        return
    if action not in ("play", "pause", "seek"):
        raise SaidError("Unknown control.", "cast_bad_action")
    if kind == "chromecast":
        with cast_chromecast.Connection(c.device["ip"], c.device["port"]) as conn:
            cast_chromecast.command(conn, action, value)
    elif kind == "dlna":
        cast_dlna.command(c.device["services"], action, value)
    elif c.airplay is not None:
        c.airplay.command(action, value)


def _close(c: Cast) -> None:
    if c.airplay is not None:
        c.airplay.close()
        c.airplay = None


def viewer(c: Cast) -> str:
    """The cast's live conversion, as video_compat knows it."""
    return f"cast|{c.id}"


def _forget(c: Cast, tell_device: bool = True) -> None:
    """Stops the film on the device (best effort), stops its live conversion and forgets the cast and
    its address."""
    with _lock:
        _sessions.pop(c.id, None)
    video_compat.halt_viewer(viewer(c))  # its slot is free even when the device ignores the stop (FM-14)
    with c.lock:
        if tell_device:
            try:
                if c.device["kind"] == "chromecast":
                    with cast_chromecast.Connection(c.device["ip"], c.device["port"]) as conn:
                        cast_chromecast.quit_player(conn)
                elif c.device["kind"] == "dlna":
                    cast_dlna.command(c.device["services"], "stop")
                elif c.airplay is not None:
                    c.airplay.command("stop")
            except DeviceError as e:
                logger.info("[Cast] the device did not take the stop: %s", e)
        _close(c)


def stop(sid: str, user: str, admin: bool) -> dict[str, Any]:
    c = _owned(sid, user, admin)
    with c.lock:
        try:
            c.last = _read(c)
        except DeviceError:
            logger.info("[Cast] no last position from the device", exc_info=True)
        _forget(c)
    return {"stopped": True, "position": round(float(c.last.get("position") or 0.0), 1)}


def stop_all() -> None:
    with _lock:
        every = list(_sessions.values())
    for c in every:
        _forget(c)


def leave(dev_id: str, by: str) -> None:
    """A photo slideshow takes the device: the film on it stops (cast.DEVICE_TAKEN)."""
    if by == "film":
        return
    with _lock:
        on_it = [c for c in _sessions.values() if c.device["id"] == dev_id]
    for c in on_it:
        _forget(c)


def _purge() -> None:
    now = time.time()
    with _lock:
        old = [c for c in _sessions.values() if c.expires < now]
    for c in old:
        _forget(c, tell_device=False)


for _off in (stop_all, cast_appletv.cancel_pairings):
    if _off not in cast.TURNED_OFF:
        cast.TURNED_OFF.append(_off)
if leave not in cast.DEVICE_TAKEN:
    cast.DEVICE_TAKEN.append(leave)
