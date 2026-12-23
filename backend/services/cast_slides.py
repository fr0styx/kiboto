"""Photo slideshows on a TV (Photos' Play on TV): the photos of an album or a selection, shown one
after another on a TV that casting found (cast.py), every few seconds, in order or shuffled.

Only photos the person may open are shown: the list is read through Kib's index with their rights
(photo_library.light: no drive is read for it), and each photo is checked again just before it is
sent. Videos are not in the index's photos, so an album's videos are left out. Each photo goes as a
JPEG at most 1920 × 1080 pixels, made from the file upright (photo_screen.decode: HEIC, HEIF, AVIF,
JPEG XL and a RAW file's embedded preview alike), kept in memory only while it is on the TV.

How the TV gets it:
- Chromecast and Google TV, and DLNA renderers, fetch it themselves from an address of the show's
  own (http://<this NAS on the home network>:<port>/api/cast/media/photo/<token>/<n>.jpg), answered on
  the home network only, while the show lasts: the photo shown and the one before it.
- AirPlay receivers get the picture itself (PUT /photo) on a connection the show keeps; a receiver
  that asks to be paired is not offered (a paired session takes films only).

One thing per device: a slideshow ends a film cast to the same TV and a film ends the slideshow
(cast.DEVICE_TAKEN). A show runs in a thread of its own until it is stopped, casting is turned off,
Kiboto restarts or SHOW_MAX_S passes; it goes round again after the last photo. Next, Previous,
Pause and Play, the interval and Stop come from the person who started it or an administrator.
A photo that can't be shown (gone, no longer theirs, unreadable) is skipped and counted.
"""

from __future__ import annotations

import io
import os
import random
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.services import cast, cast_airplay, cast_chromecast, cast_dlna, cast_session

INTERVALS = (5, 10, 20, 30, 60)
MAX_PHOTOS = 1000
MAX_SHOWS = 4
SHOW_MAX_S = 8 * 3600
GONE_AFTER_S = 120  # an ended or lost show stays listed this long, so the page can say why it ended
SIZE = (1920, 1080)
QUALITY = 88
MAX_SKIPS_IN_ROW = 25  # photos in a row that can't be shown before the show ends
_CHUNK = 400
DeviceError = (cast_chromecast.CastError, cast_dlna.DlnaError, cast_airplay.AirPlayError)
_lock = threading.Lock()
_shows: dict[str, Show] = {}


@dataclass
class Show:
    id: str
    token: str
    device: dict[str, Any]
    owner: str
    principal: Any
    paths: list[str]
    order: list[int]
    interval: int
    shuffle: bool
    title: str = ""
    pos: int = -1  # the place in `order` of the photo on the TV (-1: none yet)
    paused: bool = False
    state: str = "starting"  # starting, showing, paused, ended, lost
    shown: str = ""  # the name of the photo on the TV
    n: int = 0  # photos sent so far: the number in the photo's address
    skipped: int = 0
    jump: int = 0  # asked for: +1 next, -1 previous
    deadline: float = 0.0  # when the next photo is due (monotonic)
    ended_at: float = 0.0
    expires: float = field(default_factory=lambda: time.time() + SHOW_MAX_S)
    served: dict[int, bytes] = field(default_factory=dict, repr=False)
    cond: threading.Condition = field(default_factory=threading.Condition, repr=False, compare=False)
    halt: bool = False
    airplay: Any = None
    # one talk with the device at a time: the next photo and a stop share an AirPlay connection
    talk: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)
    home_peers: set[str] = field(default_factory=set, repr=False)


# --- the photos -----------------------------------------------------------------------------------
def readable_photos(principal: Any, paths: list[str]) -> list[str]:
    """The paths, in their order and once each, that are photos in Kib's index the person may open
    (the index's rights; no drive is read)."""
    from backend.services import photo_library

    wanted = [p for p in dict.fromkeys(paths) if isinstance(p, str) and p.startswith("/")][:MAX_PHOTOS]
    ok: set[str] = set()
    for i in range(0, len(wanted), _CHUNK):
        part = wanted[i : i + _CHUNK]
        where = "f.canonical_path IN (" + ",".join("?" for _ in part) + ")"
        ok.update(r["canonical_path"] for r in photo_library.light(principal, where, part))
    return [p for p in wanted if p in ok]


def picture(path: str) -> bytes | None:
    """The photo upright as a JPEG that fits 1920 × 1080; None when it can't be read."""
    from PIL import Image

    from backend.services import photo_screen

    try:
        img = photo_screen.decode(path, 2048)
        if img is None:
            return None
        img.thumbnail(SIZE, Image.Resampling.LANCZOS)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=QUALITY, optimize=True)
        return buf.getvalue()
    except (OSError, ValueError, MemoryError) as e:  # gone, unreadable, too large (TooLarge is a ValueError)
        logger.info("[Slides] a photo could not be made for the TV: %s", type(e).__name__)
        return None


def _may_open(s: Show, path: str) -> bool:
    """Checked again for each photo: the person may still open it."""
    from fastapi import HTTPException

    from backend.services import path_access

    try:
        path_access.check_user_path_access(path, s.principal)
    except (HTTPException, OSError, ValueError):
        return False
    return True


# --- the TV ---------------------------------------------------------------------------------------
def photo_url(s: Show, n: int) -> str:
    return f"{cast_session.base_url(s.device)}/api/cast/media/photo/{s.token}/{n}.jpg"


def _send(s: Show, n: int, jpeg: bytes, title: str) -> None:
    kind = s.device["kind"]
    if kind == "chromecast":
        with cast_chromecast.Connection(s.device["ip"], s.device["port"]) as conn:
            cast_chromecast.load(conn, photo_url(s, n), "image/jpeg", title, 0.0, False)
    elif kind == "dlna":
        cast_dlna.play(s.device["services"], photo_url(s, n), title, "image/jpeg", 0.0, False)
    else:
        if s.airplay is None:
            s.airplay = cast_airplay.Session(s.device["ip"], s.device["port"])
        s.airplay.photo(jpeg)


def _tell_stop(s: Show) -> None:
    """The TV goes back to what it showed before (best effort)."""
    try:
        if s.device["kind"] == "chromecast":
            with cast_chromecast.Connection(s.device["ip"], s.device["port"]) as conn:
                cast_chromecast.quit_player(conn)
        elif s.device["kind"] == "dlna":
            cast_dlna.command(s.device["services"], "stop")
        elif s.airplay is not None:
            s.airplay.command("stop")
    except DeviceError as e:
        logger.info("[Slides] the TV did not take the stop: %s", e)
    if s.airplay is not None:
        s.airplay.close()
        s.airplay = None


def show_next(s: Show, step: int) -> bool:
    """Moves `step` photos on (0: the one at pos, the first time the next one) and sends it to the
    TV, skipping photos that can't be shown. False when the show ended (nothing more to show, or
    the TV does not answer)."""
    total = len(s.order)
    way = -1 if step < 0 else 1
    at = (s.pos + (step or 1)) % total if s.pos >= 0 else 0
    for _ in range(min(total, MAX_SKIPS_IN_ROW)):
        if s.halt:
            return False
        path = s.paths[s.order[at]]
        jpeg = picture(path) if _may_open(s, path) else None
        if jpeg is not None:
            break
        s.skipped += 1
        at = (at + way) % total
    else:
        _end(s, "ended")
        return False
    with s.talk:
        if s.halt:
            return False
        s.n += 1
        s.served[s.n] = jpeg
        for old in [k for k in s.served if k < s.n - 1]:  # the one shown and the one before it
            del s.served[old]
        try:
            _send(s, s.n, jpeg, os.path.splitext(os.path.basename(path))[0])
        except DeviceError as e:
            logger.info("[Slides] the TV did not take a photo: %s", e)
            _end(s, "lost")
            return False
        s.pos, s.shown = at, os.path.basename(path)
        s.state = "paused" if s.paused else "showing"
    return True


def _end(s: Show, state: str) -> None:
    s.state, s.ended_at = state, time.time()
    s.served.clear()


def run(s: Show) -> None:
    """The show's thread: a photo, then a wait of `interval` seconds (or until Next, Previous, Play
    or Stop), again and again."""
    step = 0
    while not s.halt and time.time() < s.expires and show_next(s, step):
        with s.cond:
            s.deadline = time.monotonic() + s.interval
            while not s.halt and not s.jump and (s.paused or time.monotonic() < s.deadline):
                s.cond.wait(None if s.paused else max(0.05, s.deadline - time.monotonic()))
            step, s.jump = s.jump or 1, 0
    if not s.halt and s.state not in ("ended", "lost"):
        _end(s, "ended")


def _start_thread(s: Show) -> None:
    threading.Thread(target=run, args=(s,), daemon=True, name=f"slides-{s.id}").start()


# --- starting, controlling, stopping --------------------------------------------------------------
def start(
    dev_id: str,
    principal: Any,
    paths: list[str],
    interval: int = 10,
    shuffle: bool = False,
    title: str = "",
) -> dict[str, Any]:
    """Starts a slideshow of the photos the person may open among `paths` on a TV."""
    cast.require_on()
    dev = cast.device(dev_id)
    if not cast.shows_photos(dev):
        raise SaidError("This TV or speaker can't show photos from Kiboto.", "cast_no_photos")
    if interval not in INTERVALS:
        interval = 10
    found = readable_photos(principal, paths)
    if not found:
        raise SaidError("None of these photos can be shown on a TV.", "cast_slides_none")
    owner = str(getattr(principal, "username", "") or "")
    order = list(range(len(found)))
    if shuffle:
        random.SystemRandom().shuffle(order)
    s = Show(secrets.token_hex(8), secrets.token_urlsafe(24), dev, owner, principal, found, order, interval, shuffle)
    s.title = str(title or "")[:200]
    _purge()
    with _lock:
        running = [x for x in _shows.values() if x.state not in ("ended", "lost") and x.device["id"] != dev_id]
        if len(running) >= MAX_SHOWS:
            raise SaidError("Too many slideshows are running right now.", "cast_slides_busy")
    for taken in cast.DEVICE_TAKEN:  # the film or the slideshow on this TV ends
        taken(dev_id, "slides")
    with _lock:
        _shows[s.id] = s
    _start_thread(s)
    logger.info("[Slides] %s started a slideshow of %d photos on a %s", owner, len(found), dev["kind"])
    return view(s, owner)


def view(s: Show, user: str = "") -> dict[str, Any]:
    """The show as the page draws it; the photo's name only for the person who started it."""
    return {
        "id": s.id,
        "device": cast.public(s.device),
        "state": "paused" if s.paused and s.state == "showing" else s.state,
        "paused": s.paused,
        "position": s.pos + 1 if s.pos >= 0 else 0,
        "total": len(s.order),
        "interval": s.interval,
        "shuffle": s.shuffle,
        "skipped": s.skipped,
        "title": s.title if user == s.owner else "",
        "name": s.shown if user == s.owner else "",
        "mine": user == s.owner,
    }


def _owned(sid: str, user: str, admin: bool) -> Show:
    _purge()
    with _lock:
        s = _shows.get(sid)
    if s is None or (s.owner != user and not admin):
        raise KeyError(sid)
    return s


def mine(user: str, admin: bool) -> list[dict[str, Any]]:
    """The slideshows this person may control (an administrator: every one)."""
    _purge()
    with _lock:
        every = list(_shows.values())
    return [view(s, user) for s in every if s.owner == user or admin]


def status(sid: str, user: str, admin: bool) -> dict[str, Any]:
    return view(_owned(sid, user, admin), user)


def control(sid: str, user: str, admin: bool, action: str, value: Any = None) -> dict[str, Any]:
    """next, previous, pause, play, or interval (value: seconds, one of INTERVALS)."""
    s = _owned(sid, user, admin)
    if s.state in ("ended", "lost"):
        raise SaidError("This slideshow has ended.", "cast_slides_ended")
    with s.cond:
        if action in ("next", "previous"):
            s.jump = 1 if action == "next" else -1
        elif action == "pause":
            s.paused = True
        elif action == "play":
            s.paused = False
            s.deadline = time.monotonic() + s.interval
        elif action == "interval":
            if value not in INTERVALS or isinstance(value, bool):
                raise SaidError("Unknown control.", "cast_bad_action")
            s.interval = int(value)
        else:
            raise SaidError("Unknown control.", "cast_bad_action")
        if s.state in ("showing", "paused"):
            s.state = "paused" if s.paused else "showing"
        s.cond.notify_all()
    return view(s, user)


def _forget(s: Show, tell_device: bool = True) -> None:
    with s.cond:
        s.halt = True
        s.cond.notify_all()
    with _lock:
        _shows.pop(s.id, None)
    with s.talk:
        if tell_device and s.state not in ("ended", "lost"):
            _tell_stop(s)
        elif s.airplay is not None:
            s.airplay.close()
            s.airplay = None
    s.served.clear()


def stop(sid: str, user: str, admin: bool) -> dict[str, Any]:
    """Stops the show and the picture on the TV; says where it was."""
    s = _owned(sid, user, admin)
    _forget(s)
    return {"stopped": True, "position": s.pos + 1 if s.pos >= 0 else 0, "total": len(s.order)}


def stop_all() -> None:
    with _lock:
        every = list(_shows.values())
    for s in every:
        _forget(s)


def leave(dev_id: str, by: str) -> None:
    """A film, or another slideshow, takes the TV: the slideshow on it ends (cast.DEVICE_TAKEN)."""
    with _lock:
        on_it = [s for s in _shows.values() if s.device["id"] == dev_id]
    for s in on_it:
        _forget(s, tell_device=by == "film")  # a new slideshow replaces the picture itself


def by_token(token: str) -> Show | None:
    """The show a photo address belongs to, while it runs."""
    _purge()
    with _lock:
        return next((s for s in _shows.values() if secrets.compare_digest(s.token, token)), None)


def served(s: Show, name: str) -> bytes | None:
    """The JPEG at <n>.jpg while it is the photo on the TV or the one before it."""
    stem, dot, ext = name.partition(".")
    if dot != "." or ext.lower() != "jpg" or not stem.isdigit():
        return None
    return s.served.get(int(stem))


def _purge() -> None:
    now = time.time()
    with _lock:
        old = [s for s in _shows.values() if s.expires < now or (s.ended_at and now - s.ended_at > GONE_AFTER_S)]
    for s in old:
        _forget(s, tell_device=s.expires < now)


if stop_all not in cast.TURNED_OFF:
    cast.TURNED_OFF.append(stop_all)
if leave not in cast.DEVICE_TAKEN:
    cast.DEVICE_TAKEN.append(leave)
