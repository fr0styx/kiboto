"""The front screen's start-up and shutdown animation: off, Kiboto's logo, Kib, or one of your own.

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
from backend.services.lcd_splash_scenes import SCENE_CHOICES, SCENE_FPS, scene_frames

WIDTH, HEIGHT = 640, 172
WHICH = ("startup", "shutdown")
CHOICES = ("off", "logo", "kib", *SCENE_CHOICES, "own")
SETTINGS_FILE = os.path.join(DATA_DIR, "lcd_splash.json")
OWN_DIR = os.path.join(DATA_DIR, "lcd_splash")
MAX_UPLOAD = 12 * 1024 * 1024
MAX_SECONDS = 10.0
FPS = 15  # an own animation is resampled to this rate: smooth enough, and small
LOGO_SECONDS = 3.0
LOGO_FPS = 30  # the logo is drawn moving (the eyes blink, the bar fills), smoothly
SHUTDOWN_LIMIT = 7.5  # seconds a shutdown animation may take: the stop never waits longer
LOGO = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "packaging",
    "brand",
    "lcd",
    "boot-640x172.png",
)

# Kib (contrib/splash, PR #74): start-up is the intro, the waiting loop until Kiboto is ready, then
# the finale; shutdown is its own animation. The files are copies of contrib/splash/assets.
KIB_DIR = os.path.join(os.path.dirname(LOGO), "kib")
KIB_SEGMENTS = {"startup": ("startup-intro", "startup-waiting", "startup-finale"), "shutdown": ("shutdown",)}
KIB_WAIT_LIMIT = 30.0  # seconds the waiting loop repeats at most before the finale plays anyway

PLAYING = threading.Event()  # while set, the screen renderer leaves the framebuffer alone
READY = threading.Event()  # set when Kiboto has started (main.lifespan): Kib's waiting loop ends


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
        raise SplashError("bad_choice", "Choose off, a built-in animation, or your own animation.")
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

    out: dict[str, Any] = {
        "choices": settings(),
        "own": {},
        "logo": os.path.isfile(LOGO),
        "kib": all(os.path.isfile(kib_path(n)) for seg in KIB_SEGMENTS.values() for n in seg),
        "scenes": list(SCENE_CHOICES),
    }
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
    _PREVIEWS.pop(f"{which}:own", None)
    return {"frames": len(frames), "seconds": round(len(frames) / FPS, 1)}


def remove_own(which: str) -> dict[str, str]:
    if which not in WHICH:
        raise SplashError("bad_choice", "Choose the start-up or the shutdown animation.")
    try:
        os.remove(own_path(which))
    except FileNotFoundError:
        logger.debug("[LCD] no own %s animation to remove", which)
    _PREVIEWS.pop(which, None)
    _PREVIEWS.pop(f"{which}:own", None)
    now = settings()  # an own choice whose file is gone reads as off
    atomic_write_json(SETTINGS_FILE, now)
    return now


# --- what plays --------------------------------------------------------------------------------------
def kib_path(name: str) -> str:
    return os.path.join(KIB_DIR, f"{name}.kbsa")


def rate(which: str, choice: str | None = None) -> int:
    """Frames a second for a choice: Kib plays at its own rate, the logo at LOGO_FPS, an own one at FPS."""
    from backend.services import kbsa

    choice = choice or settings()[which]
    if choice == "kib":
        header = kbsa.parse_header(kbsa.read(kib_path(KIB_SEGMENTS[which][0])))
        return max(1, round(header.fps_num / header.fps_den))
    if choice in SCENE_CHOICES:
        return SCENE_FPS
    return LOGO_FPS if choice == "logo" else FPS


def _pill(draw: Any, box: tuple[int, int, int, int], open_frac: float) -> None:
    """One of the logo's eyes, open by `open_frac` (1 open, 0 shut), squeezed about its middle."""
    x0, y0, x1, y1 = box
    mid, half = (y0 + y1) / 2, max(1.5, (y1 - y0) / 2 * open_frac)
    draw.rounded_rectangle((x0, mid - half, x1, mid + half), radius=min((x1 - x0) / 2, half), fill=EYE_COLOUR)


# Where the logo frame (packaging/brand/lcd/boot-640x172.png) has its eyes and its bar
EYES = ((64, 46, 97, 109), (122, 46, 155, 109))
BAR = (216, 132, 570, 137)
DOT = (255, 42, 267, 54)  # the orange dot over the i
EYE_COLOUR, BAR_COLOUR, TRACK_COLOUR, DOT_COLOUR = (79, 216, 196), (51, 205, 184), (26, 38, 41), (246, 180, 76)


def _dot_lift(t: float, which: str, total: float) -> float:
    """Pixels the orange dot is lifted at `t`: one small hop when the bar has filled at start-up."""
    import math

    if which != "startup":
        return 0.0
    at, width = total * 0.8, 0.45
    if abs(t - at) >= width / 2:
        return 0.0
    return 7.0 * math.sin(math.pi * (t - at + width / 2) / width)


def _eyes_open(t: float, which: str, total: float) -> float:
    """How open the eyes are at `t` seconds: two quick blinks at start-up; at shutdown one blink,
    then they close slowly over the last second, as if falling asleep."""

    def blink(at: float, width: float = 0.24) -> float:
        d = abs(t - at) / (width / 2)
        return min(1.0, d) if d < 1 else 1.0

    if which == "startup":
        return min(blink(total * 0.3), blink(total * 0.72))
    fall = max(0.0, min(1.0, (total - t) / 1.0))
    return min(blink(total * 0.25), fall)


def _logo_frames(which: str) -> Iterator[bytes]:
    """Kiboto's logo, moving: the bar fills as Kiboto starts (or empties as it stops), the eyes blink,
    and at start-up the orange dot hops once the bar is full."""
    from PIL import Image, ImageDraw

    with Image.open(LOGO) as img:
        base = _fit(img).convert("RGB")
    draw = ImageDraw.Draw(base)
    for box in EYES:  # the eyes and the bar are drawn fresh on every frame
        draw.rectangle((box[0], box[1] - 2, box[2] + 1, box[3] + 2), fill=(0, 0, 0))
    draw.rectangle(BAR, fill=TRACK_COLOUR)
    draw.ellipse((DOT[0] - 1, DOT[1] - 1, DOT[2] + 1, DOT[3] + 1), fill=(0, 0, 0))
    n = round(LOGO_SECONDS * LOGO_FPS)
    for i in range(n):
        t = i / LOGO_FPS
        p = i / (n - 1)
        eased = 1 - (1 - p) ** 3  # quick at first, gentle at the end
        filled = eased if which == "startup" else 1 - eased
        frame = base.copy()
        d = ImageDraw.Draw(frame)
        if filled > 0:
            d.rectangle((BAR[0], BAR[1], BAR[0] + round((BAR[2] - BAR[0]) * filled), BAR[3]), fill=BAR_COLOUR)
        for box in EYES:
            _pill(d, box, _eyes_open(t, which, LOGO_SECONDS))
        lift = _dot_lift(t, which, LOGO_SECONDS)
        d.ellipse((DOT[0], DOT[1] - lift, DOT[2], DOT[3] - lift), fill=DOT_COLOUR)
        yield frame.tobytes("raw", "BGRX")


def _kib_frames(which: str, preview: bool = False) -> Iterator[bytes]:
    """Kib: at start-up the intro, the waiting loop until Kiboto is READY (once in a preview, at most
    KIB_WAIT_LIMIT seconds), then the finale; at shutdown its own animation."""
    from backend.services import kbsa

    names = KIB_SEGMENTS[which]
    yield from kbsa.decode(kbsa.read(kib_path(names[0])))
    if len(names) == 1:
        return
    waiting = list(kbsa.decode(kbsa.read(kib_path(names[1]))))
    started = time.monotonic()
    while True:
        yield from waiting
        if preview or READY.is_set() or time.monotonic() - started >= KIB_WAIT_LIMIT:
            break
    yield from kbsa.decode(kbsa.read(kib_path(names[2])))


def frames(which: str, choice: str | None = None, preview: bool = False) -> Iterator[bytes]:
    """The frames to play for `which` (640 x 172 BGRX, rate(which, choice) a second); none when off."""
    from backend.services import kbsa

    choice = choice or settings()[which]
    if choice == "own":
        yield from kbsa.decode(kbsa.read(own_path(which)))
    elif choice == "logo":
        yield from _logo_frames(which)
    elif choice == "kib":
        yield from _kib_frames(which, preview)
    elif choice in SCENE_CHOICES:
        yield from scene_frames(choice, which, seconds=LOGO_SECONDS)


frames_for = frames


_PREVIEWS: dict[str, bytes] = {}


def preview_gif(which: str, choice: str) -> bytes:
    """A GIF of what plays, for the browser (made from the same frames; a 30-a-second animation is
    shown at 15 a second so the file stays small)."""
    from PIL import Image

    key = f"{which}:{choice}"
    if key in _PREVIEWS:
        return _PREVIEWS[key]
    fps = rate(which, choice)
    step = max(1, round(fps / FPS))
    pics = [
        Image.frombytes("RGB", (WIDTH, HEIGHT), raw, "raw", "BGRX")
        for i, raw in enumerate(frames(which, choice, preview=True))
        if i % step == 0
    ]
    if not pics:
        raise SplashError("off", "Nothing plays: it is off.")
    buf = io.BytesIO()
    pics[0].save(
        buf, "GIF", save_all=True, append_images=pics[1:], duration=round(1000 * step / fps), loop=0, optimize=True
    )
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

    fps = rate(which, choice)
    played, start = 0, time.monotonic()
    PLAYING.set()
    try:
        for raw in frames(which, choice):
            if limit is not None and time.monotonic() - start >= limit:
                break
            write(Image.frombytes("RGB", (WIDTH, HEIGHT), raw, "raw", "BGRX"))
            played += 1
            sleep(max(0.0, start + played / fps - time.monotonic()))
    finally:
        PLAYING.clear()
    return played
