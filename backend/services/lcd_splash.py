"""The front screen's start-up and shutdown animation: off, Kiboto's logo, or one of your own.

Kiboto plays it on the 640 x 172 front screen when its screen renderer starts (before the
dashboard takes over) and when Kiboto stops. Off by default. An own animation comes from an
uploaded GIF or animated PNG: each frame is fitted onto a black 640 x 172 frame and stored as a
KBSA file (services/kbsa.py, contrib/splash/FORMAT.md), checked like any file from outside.
The browser previews it as a GIF made from the stored frames, so what it shows is what plays.

Nothing here wakes a disk: the files live in the data folder, read only when one plays."""

from __future__ import annotations

import io
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json

WIDTH, HEIGHT = 640, 172
WHICH = ("startup", "shutdown")
CHOICES = ("off", "logo", "own")
SETTINGS_FILE = os.path.join(DATA_DIR, "lcd_splash.json")
OWN_DIR = os.path.join(DATA_DIR, "lcd_splash")
MAX_UPLOAD = 12 * 1024 * 1024
MAX_SECONDS = 10.0
FPS = 15  # an own animation is resampled to this rate: smooth enough, and small
LOGO_SECONDS = 3.0
SHUTDOWN_LIMIT = 7.5  # seconds a shutdown animation may take: the stop never waits longer
LOGO = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "packaging",
    "brand",
    "lcd",
    "boot-640x172.png",
)

PLAYING = threading.Event()  # while set, the screen renderer leaves the framebuffer alone


class SplashError(ValueError):
    """Why an upload was not taken; `key` names the sentence for the page."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def settings() -> dict[str, str]:
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    out = {}
    for which in WHICH:
        choice = data.get(which) if isinstance(data, dict) else None
        out[which] = choice if choice in CHOICES else "off"
        if out[which] == "own" and not os.path.isfile(own_path(which)):
            out[which] = "off"  # its file is gone: nothing is played
    return out


def set_choice(which: str, choice: str) -> dict[str, str]:
    if which not in WHICH or choice not in CHOICES:
        raise SplashError("bad_choice", "Choose off, the logo or your own animation.")
    if choice == "own" and not os.path.isfile(own_path(which)):
        raise SplashError("no_own", "Upload your own animation first.")
    now = settings()
    now[which] = choice
    atomic_write_json(SETTINGS_FILE, now)
    return now


def own_path(which: str) -> str:
    return os.path.join(OWN_DIR, f"{which}.kbsa")


def status() -> dict[str, Any]:
    """The page's card: each choice, whether an own animation is stored and how long it is."""
    from backend.services import kbsa

    out: dict[str, Any] = {"choices": settings(), "own": {}, "logo": os.path.isfile(LOGO)}
    for which in WHICH:
        try:
            header = kbsa.parse_header(kbsa.read(own_path(which)))
            out["own"][which] = {"frames": header.frames, "seconds": round(header.frames / FPS, 1)}
        except (OSError, kbsa.KBSAError):
            out["own"][which] = None
    return out


# --- an own animation from a GIF or animated PNG ----------------------------------------------------
def _fit(frame: Any) -> Any:
    """One frame on a black 640 x 172 frame, kept in proportion and centred."""
    from PIL import Image

    img = frame.convert("RGBA")
    scale = min(WIDTH / img.width, HEIGHT / img.height)
    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    img = img.resize(size, Image.Resampling.LANCZOS)
    out = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    out.paste(img, ((WIDTH - size[0]) // 2, (HEIGHT - size[1]) // 2), img)
    return out


def frames_from_upload(data: bytes) -> list[bytes]:
    """The upload's frames, resampled to FPS, as 640 x 172 BGRX. At most MAX_SECONDS."""
    from PIL import Image, ImageSequence, UnidentifiedImageError

    if not data or len(data) > MAX_UPLOAD:
        raise SplashError("too_big", "Choose a GIF or animated PNG of at most 12 MB.")
    try:
        src = Image.open(io.BytesIO(data))
        if src.format not in ("GIF", "PNG", "WEBP"):
            raise SplashError("not_animation", "Choose a GIF, an animated PNG or a WebP.")
        if src.width * src.height > 4096 * 4096:
            raise SplashError("too_big", "That picture is larger than any screen needs.")
        timeline: list[tuple[float, Any]] = []  # (start second, fitted frame)
        t = 0.0
        for frame in ImageSequence.Iterator(src):
            if t >= MAX_SECONDS or len(timeline) >= 2000:
                break
            timeline.append((t, _fit(frame)))
            t += max(0.02, float(frame.info.get("duration") or 100) / 1000.0)
    except (UnidentifiedImageError, OSError, ValueError) as e:
        if isinstance(e, SplashError):
            raise
        raise SplashError("not_animation", "That file is not a picture Kiboto can read.") from None
    if not timeline:
        raise SplashError("not_animation", "That file holds no frames.")
    length = min(MAX_SECONDS, t if len(timeline) > 1 else LOGO_SECONDS)
    out, i = [], 0
    for n in range(max(1, round(length * FPS))):
        at = n / FPS
        while i + 1 < len(timeline) and timeline[i + 1][0] <= at:
            i += 1
        out.append(timeline[i][1].tobytes("raw", "BGRX"))
    return out


def save_upload(which: str, data: bytes) -> dict[str, Any]:
    """Converts and stores an own animation for `which`; it is not chosen until the page says so."""
    from backend.services import kbsa

    if which not in WHICH:
        raise SplashError("bad_choice", "Choose the start-up or the shutdown animation.")
    frames = frames_from_upload(data)
    blob = kbsa.encode(frames, WIDTH, HEIGHT, FPS, kbsa.FLAG_HOLD_LAST)
    kbsa.validate(blob)  # what is stored decodes, as any file read back later must
    os.makedirs(OWN_DIR, exist_ok=True)
    part = own_path(which) + ".part"
    with open(part, "wb") as f:
        f.write(blob)
    os.replace(part, own_path(which))
    _PREVIEWS.pop(which, None)
    return {"frames": len(frames), "seconds": round(len(frames) / FPS, 1)}


def remove_own(which: str) -> dict[str, str]:
    if which not in WHICH:
        raise SplashError("bad_choice", "Choose the start-up or the shutdown animation.")
    try:
        os.remove(own_path(which))
    except FileNotFoundError:
        logger.debug("[LCD] no own %s animation to remove", which)
    _PREVIEWS.pop(which, None)
    now = settings()  # an own choice whose file is gone reads as off
    atomic_write_json(SETTINGS_FILE, now)
    return now


# --- what plays --------------------------------------------------------------------------------------
def frames(which: str, choice: str | None = None) -> Iterator[bytes]:
    """The frames to play for `which` (640 x 172 BGRX, FPS a second); none when it is off."""
    from backend.services import kbsa

    choice = choice or settings()[which]
    if choice == "own":
        yield from kbsa.decode(kbsa.read(own_path(which)))
    elif choice == "logo":
        from PIL import Image

        with Image.open(LOGO) as img:
            raw = _fit(img).tobytes("raw", "BGRX")
        for _ in range(round(LOGO_SECONDS * FPS)):
            yield raw


_PREVIEWS: dict[str, bytes] = {}


def preview_gif(which: str, choice: str) -> bytes:
    """A GIF of what plays, for the browser (made from the same frames)."""
    from PIL import Image

    key = f"{which}:{choice}"
    if key in _PREVIEWS:
        return _PREVIEWS[key]
    pics = [Image.frombytes("RGB", (WIDTH, HEIGHT), raw, "raw", "BGRX") for raw in frames(which, choice)]
    if not pics:
        raise SplashError("off", "Nothing plays: it is off.")
    buf = io.BytesIO()
    pics[0].save(buf, "GIF", save_all=True, append_images=pics[1:], duration=round(1000 / FPS), loop=0, optimize=True)
    _PREVIEWS[key] = buf.getvalue()
    return _PREVIEWS[key]


def play(
    write: Callable[[Any], None],
    which: str,
    choice: str | None = None,
    limit: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Plays `which` through `write` (a landscape 640 x 172 image to the panel) at FPS, at most
    `limit` seconds. The screen renderer leaves the framebuffer alone meanwhile. Frames played."""
    from PIL import Image

    played, start = 0, time.monotonic()
    PLAYING.set()
    try:
        for raw in frames(which, choice):
            if limit is not None and time.monotonic() - start >= limit:
                break
            write(Image.frombytes("RGB", (WIDTH, HEIGHT), raw, "raw", "BGRX"))
            played += 1
            sleep(max(0.0, start + played / FPS - time.monotonic()))
    finally:
        PLAYING.clear()
    return played
