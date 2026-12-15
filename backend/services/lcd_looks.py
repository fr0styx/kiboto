"""
The front screen's whole-screen looks beyond Cards and Big and clear (fpstyle-a).

Seven looks, each a drawing of the same readings (lcd_pil builds them as ``Item`` rows):

- ``splitflap``: a station departures board, white mono letters on dark tiles cut by a hairline;
- ``retro``: one colour, seven-segment digits for the time (polygons, no font) and short mono lines;
- ``paper``: a morning paper on paper-coloured ground, a serif masthead and headline, short columns;
- ``pet``: a pixel-art creature whose face follows the NAS, with pixel text bars (a 5x7 bitmap font);
- ``scope``: the last ten minutes of the readings that have a history, as lines on a scope grid;
- ``horizon``: a sea that rises as storage fills, each drive a star, the sky left and the time;
- ``swiss``: bold grid type, one solid block holding the biggest number, hairline rules.

Every look draws exactly the rows it is given, in their order; a look that cannot hold them all shows
them a part at a time (``split``; front_screen turns the parts on the page speed). Colours come from the
screen's palette: the theme, "Your own colour" (brand/ok) and warning and alert colours, which keep their
meaning in every look; the two light looks keep their own paper and ink and take the accent as their one
colour. Only fonts the image has are used (fonts-liberation: Sans, Serif, Mono).

The oscilloscope's ten minutes live in memory only (``SCOPE``): nothing is written, no drive is read.
"""

from __future__ import annotations

import math
import os
import threading
import time
import zlib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import ImageDraw, ImageFont

WIDTH, HEIGHT = 640, 172

_FONT_DIRS = (
    "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/truetype/liberation2",
    "/usr/share/fonts/liberation",
)
_FONT_FILES = {
    "regular": "LiberationSans-Regular.ttf",
    "bold": "LiberationSans-Bold.ttf",
    "mono": "LiberationMono-Regular.ttf",
    "mono_bold": "LiberationMono-Bold.ttf",
    "serif": "LiberationSerif-Regular.ttf",
    "serif_bold": "LiberationSerif-Bold.ttf",
}


@lru_cache(maxsize=96)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """A Liberation font, or Pillow's built-in font when Liberation is not installed."""
    name = _FONT_FILES.get(kind, _FONT_FILES["regular"])
    for d in _FONT_DIRS:
        path = os.path.join(d, name)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def mix(a: str, b: str, share: float) -> str:
    """`share` of colour a, the rest of colour b (both #rrggbb)."""
    pa = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(pa, pb, strict=True))


def ink(color: str, c: dict) -> str:
    """The colour for text drawn in `color`: with "Crisp white text" the theme's own colours become the
    text colour; warning and alert colours keep their meaning."""
    if c.get("clear") and color in (c["ok"], c["ok2"], c["brand"]):
        return c["fg"]
    return color


def _luma(color: str) -> float:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _on(color: str, light: str, dark: str) -> str:
    """Text on a block of `color`: whichever of the two reads better."""
    return dark if _luma(color) > 0.45 else light


# ---------------------------------------------------------------------------
# What a look draws
# ---------------------------------------------------------------------------


@dataclass
class Item:
    """One reading as a row: "STORAGE | 65% | 8TB FREE"."""

    key: str  # storage, cpu, mem, fans, net, disks, drive, rx, tx, array, copy, time, alert
    label: str
    value: str
    detail: str = ""
    pct: float | None = None  # for bars
    tone: str = "ok"  # ok, warn, crit, muted
    unit: float = 1.0  # a compact card is narrower where a look has columns
    series: str = ""  # its line on the oscilloscope
    free: str = ""  # storage: what is left ("8 TB")
    stars: tuple[tuple[str, str, bool], ...] = ()  # drives: (name, tone, asleep)


@dataclass
class Scene:
    """Everything a look needs for one frame."""

    c: dict[str, str]
    items: list[Item]
    name: str = "Kiboto"
    status: str = "OK"
    status_tone: str = "ok"
    warning: str = ""
    time: str = "00:00"
    date: str = ""  # "TUE 15 DEC"
    long_date: str = ""  # "Tuesday 15 December"
    hour: int = 12
    page: str = "overview"
    part: int = 0
    parts: int = 1
    hero: bool = False  # the clock page: the time, big
    night: bool = False
    idle: bool = False  # every drive asleep
    all_items: list[Item] = field(default_factory=list)


def tone_color(tone: str, c: dict[str, str]) -> str:
    return {"warn": c["warn"], "crit": c["crit"], "muted": c["muted"]}.get(tone, c["ok"])


def _fit(draw: ImageDraw.ImageDraw, text: str, f, max_w: float) -> str:
    text = str(text)
    if draw.textlength(text, font=f) <= max_w:
        return text
    while text and draw.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text + "…" if text else ""


def _text(draw, xy, text, f, fill, max_w=None, anchor="la"):
    if max_w is not None:
        text = _fit(draw, text, f, max_w)
    draw.text(xy, text, font=f, fill=fill, anchor=anchor)


def _backed(draw, xy, text, f, fill, bg, max_w, anchor="la"):
    """Text on a small patch of the background, so lines under it do not cross the letters."""
    text = _fit(draw, text, f, max_w)
    if text:
        x0, y0, x1, y1 = draw.textbbox(xy, text, font=f, anchor=anchor)
        draw.rectangle((x0 - 3, y0 - 2, x1 + 3, y1 + 2), fill=bg)
        draw.text(xy, text, font=f, fill=fill, anchor=anchor)


def _sized(draw, text: str, kind: str, size: int, smallest: int, max_w: float):
    """The largest font of `kind` from `size` down to `smallest` that fits the text in max_w."""
    while size > smallest and draw.textlength(text, font=font(kind, size)) > max_w:
        size -= 2
    return font(kind, size)


# ---------------------------------------------------------------------------
# Parts: a look that cannot hold every row shows them a part at a time
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Look:
    id: str
    draw: Callable[[ImageDraw.ImageDraw, Scene], None]
    rows: int  # rows a part holds
    units: float = 99.0  # card widths a part holds (Compact 0.6, Full 1)
    scenery: frozenset[str] = frozenset()  # rows drawn as scenery, in every part


def split(items: list[Item], look: Look) -> list[list[Item]]:
    """The rows as parts: each part as many as the look holds, in order; scenery rows in every part."""
    scenery = [i for i in items if i.key in look.scenery]
    parts: list[list[Item]] = []
    cur: list[Item] = []
    used = 0.0
    for it in (i for i in items if i.key not in look.scenery):
        if cur and (len(cur) >= look.rows or used + it.unit > look.units + 1e-6):
            parts.append(cur)
            cur, used = [], 0.0
        cur.append(it)
        used += it.unit
    if cur or not parts:
        parts.append(cur)
    return [scenery + p for p in parts]


def _part_dots(draw, sc: Scene, on: str, off: str) -> None:
    """Small dots at the bottom right: which part of the page is shown."""
    if sc.parts < 2:
        return
    for i in range(sc.parts):
        x = WIDTH - 10 - (sc.parts - 1 - i) * 9
        draw.ellipse((x - 2, HEIGHT - 6, x + 2, HEIGHT - 2), fill=on if i == sc.part else off)


# ---------------------------------------------------------------------------
# A: Split-flap board
# ---------------------------------------------------------------------------


def _flaps(draw, x: float, y: float, text: str, n: int, w: int, h: int, c: dict, fg: str, tile: str) -> float:
    """n tiles from x with the text's letters, each tile cut across the middle by a hairline."""
    f = font("mono_bold", max(9, int(h * 0.72)))
    letters = str(text).upper()[:n].ljust(n)
    for i, ch in enumerate(letters):
        x0 = x + i * (w + 2)
        draw.rounded_rectangle((x0, y, x0 + w, y + h), radius=2, fill=tile)
        if ch != " ":
            draw.text((x0 + w / 2, y + h / 2 + 1), ch, font=f, fill=fg, anchor="mm")
        draw.line((x0, y + h // 2, x0 + w, y + h // 2), fill=c["bg"], width=1)
    return x + n * (w + 2)


def _spill(text: str, n: int) -> tuple[str, str]:
    """The words that fit in n letters, and the rest."""
    head = ""
    words = text.split()
    while words and len((head + " " + words[0]).strip()) <= n:
        head = (head + " " + words.pop(0)).strip()
    return head, " ".join(words)


def draw_splitflap(draw, sc: Scene) -> None:
    c = sc.c
    tile = c["card_hi"]
    fg = c["fg"]
    x = _flaps(draw, 10, 6, sc.name, 10, 15, 22, c, fg, tile)
    status = "ALERT" if sc.warning else sc.status
    tone = "crit" if sc.warning else sc.status_tone
    _flaps(draw, x + 10, 6, status, 7, 15, 22, c, ink(tone_color(tone, c), c), tile)
    if sc.hero:
        n = len(sc.time)
        x0 = (WIDTH - n * 58 + 2) / 2
        _flaps(draw, x0, 38, sc.time, n, 56, 84, c, fg, tile)
        n = len(sc.date)
        _flaps(draw, (WIDTH - n * 17 + 2) / 2, 134, sc.date, n, 15, 24, c, mix(fg, tile, 0.78), tile)
        return
    n = len(sc.time)
    _flaps(draw, WIDTH - 10 - n * 17 + 2, 6, sc.time, n, 15, 22, c, fg, tile)
    for row in range(4):
        y = 38 + row * 33
        it = sc.items[row] if row < len(sc.items) else None
        lamp = tone_color(it.tone, c) if it else tile
        draw.ellipse((10, y + 10, 18, y + 18), fill=lamp)
        value, detail = (it.value, it.detail) if it else ("", "")
        quiet = mix(fg, tile, 0.78)
        if it is not None and it.key == "alert":  # the warning's words run on across both fields
            value, rest = _spill(it.detail, 8)
            detail, quiet = _spill(rest, 13)[0] or rest, c["crit"]
        _flaps(draw, 26, y, it.label if it else "", 8, 18, 28, c, fg, tile)
        _flaps(draw, 196, y, value, 8, 18, 28, c, ink(tone_color(it.tone, c), c) if it else fg, tile)
        _flaps(draw, 366, y, detail, 13, 18, 28, c, quiet, tile)
    _part_dots(draw, sc, c["brand"], tile)


# ---------------------------------------------------------------------------
# B: Retro display (seven segments as polygons)
# ---------------------------------------------------------------------------

_SEGMENTS = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgedc",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
    "-": "g",
}


def _segment_shapes(x: float, y: float, w: float, h: float, t: float) -> dict[str, list[tuple[float, float]]]:
    """The seven segments of a digit in the box (x, y, w, h) with stroke t, leaning a little."""
    g = t * 0.35  # the gap between segments
    half = t / 2

    def lean(px: float, py: float) -> tuple[float, float]:
        return (px + (y + h - py) * 0.07, py)

    def hseg(yc: float) -> list[tuple[float, float]]:
        x0, x1 = x + half + g, x + w - half - g
        pts = [(x0, yc), (x0 + half, yc - half), (x1 - half, yc - half), (x1, yc), (x1 - half, yc + half)]
        return [lean(px, py) for px, py in [*pts, (x0 + half, yc + half)]]

    def vseg(xc: float, y0: float, y1: float) -> list[tuple[float, float]]:
        y0, y1 = y0 + g, y1 - g
        pts = [(xc, y0), (xc + half, y0 + half), (xc + half, y1 - half), (xc, y1), (xc - half, y1 - half)]
        return [lean(px, py) for px, py in [*pts, (xc - half, y0 + half)]]

    top, mid, bot = y + half, y + h / 2, y + h - half
    left, right = x + half, x + w - half
    return {
        "a": hseg(top),
        "g": hseg(mid),
        "d": hseg(bot),
        "f": vseg(left, top, mid),
        "b": vseg(right, top, mid),
        "e": vseg(left, mid, bot),
        "c": vseg(right, mid, bot),
    }


def seven_segment(draw, x: float, y: float, text: str, w: float, h: float, on: str, off: str) -> float:
    """Digits and colons in seven segments from x; unlit segments faintly, as on a real display.
    Returns the right edge."""
    t = max(3.0, w * 0.2)
    for ch in text:
        if ch == ":":
            s = t * 0.9
            for cy in (y + h * 0.3, y + h * 0.7):
                draw.rectangle((x + s * 0.3, cy - s / 2, x + s * 1.3, cy + s / 2), fill=on)
            x += s * 1.8
            continue
        if ch == " ":
            x += w * 0.5
            continue
        lit = _SEGMENTS.get(ch, "")
        for name, pts in _segment_shapes(x, y, w, h, t).items():
            draw.polygon(pts, fill=on if name in lit else off)
        x += w + t * 0.9
    return x


class _NoDraw:
    """Measures seven-segment text without drawing it."""

    def polygon(self, *_a, **_kw) -> None:
        return None

    def rectangle(self, *_a, **_kw) -> None:
        return None


def _clock_parts(time_text: str) -> tuple[str, str]:
    """ "10:23 PM" -> ("10:23", "PM")."""
    head, _, tail = time_text.partition(" ")
    return head, tail


def draw_retro(draw, sc: Scene) -> None:
    c = sc.c
    on = c["brand"]
    off = mix(on, c["bg"], 0.1)
    digits, suffix = _clock_parts(sc.time)
    if sc.hero:
        wide = seven_segment(_NoDraw(), 0, 0, digits, 70, 112, on, off) + (60 if suffix else 0)
        right = seven_segment(draw, (WIDTH - wide) / 2, 24, digits, 70, 112, on, off)
        if suffix:
            _text(draw, (right + 10, 32), suffix, font("mono_bold", 22), on)
        _text(draw, (WIDTH / 2, 160), sc.date, font("mono_bold", 15), on, anchor="mm")
        return
    right = seven_segment(draw, 16, 22, digits, 40, 76, on, off)
    if suffix:
        _text(draw, (right + 4, 24), suffix, font("mono_bold", 14), on)
    _text(draw, (18, 122), sc.date, font("mono_bold", 14), on, max_w=230, anchor="lm")
    status = sc.warning or sc.status
    tone = "crit" if sc.warning else sc.status_tone
    line = f"{sc.name.upper()} {status}"
    _text(draw, (18, 146), line, font("mono_bold", 14), on if tone == "ok" else tone_color(tone, c), 230, "lm")
    f = font("mono_bold", 16)
    for row, it in enumerate(sc.items[:5]):
        y = 24 + row * 29
        color = on if it.tone in ("ok", "muted") else tone_color(it.tone, c)
        words = f"{it.label[:9]:<9}{it.value:>8} {it.detail}"
        _text(draw, (270, y), words, f, color, max_w=WIDTH - 280, anchor="lm")
    _part_dots(draw, sc, on, off)


# ---------------------------------------------------------------------------
# C: Morning paper (a light look: paper and ink, the accent as its one colour)
# ---------------------------------------------------------------------------

PAPER = "#f3eee2"
PAPER_INK = "#1d1b16"
PAPER_GREY = "#5d574b"
_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def _count(n: int) -> str:
    return _WORDS[n] if 0 <= n < len(_WORDS) else str(n)


def _drive_marks(items: list[Item]) -> list[tuple[str, str, bool]]:
    marks: list[tuple[str, str, bool]] = []
    for it in items:
        if it.key in ("disks", "drive"):
            marks.extend(it.stars)
    return marks


def headline(sc: Scene) -> str:
    """The morning paper's headline in plain words."""
    if sc.warning:
        return sc.warning
    if sc.hero:
        h = sc.hour
        part = "night" if h < 5 or h >= 22 else "morning" if h < 12 else "afternoon" if h < 17 else "evening"
        return f"Good {part}, it is {sc.long_date}"
    marks = _drive_marks(sc.all_items)
    bad = [m for m in marks if m[1] in ("warn", "crit")]
    if bad:
        return f"{_count(len(bad)).capitalize()} drive{'s' if len(bad) != 1 else ''} need{'s' if len(bad) == 1 else ''} a look"
    if sc.status_tone != "ok":
        return f"{sc.name} says {sc.status.lower()}"
    full = [i for i in sc.all_items if i.key == "storage" and i.tone != "ok"]
    if full:
        return "Storage is filling up" if full[0].tone == "warn" else "Storage is nearly full"
    if sc.page == "network":
        rates = {i.key: i.value for i in sc.all_items}
        return f"{rates.get('rx', '0 B/s')} in, {rates.get('tx', '0 B/s')} out"
    if sc.page == "copy":
        copying = [i for i in sc.all_items if i.key == "copy" and i.pct is not None]
        return "A card copy is under way" if copying else "The array is quiet"
    if marks:
        n = len(marks)
        if n == 1:
            return "The drive is healthy"
        return f"All {_count(n)} drives are healthy" if n > 2 else "Both drives are healthy"
    return f"All is well on {sc.name}"


def draw_paper(draw, sc: Scene) -> None:
    c = sc.c
    accent = c["brand"]
    kicker = mix(accent, PAPER_INK, 0.5)
    draw.rectangle((0, 0, WIDTH, HEIGHT), fill=PAPER)
    name = sc.name.upper()
    mast = name if name.startswith("THE ") or "'" in name or "’" in name else f"THE {name}"  # not "THE SAM'S NAS"
    _text(draw, (12, 17), sc.long_date.upper(), font("serif", 11), PAPER_GREY, max_w=160, anchor="lm")
    _text(draw, (WIDTH / 2, 17), mast, _sized(draw, mast, "serif_bold", 26, 16, 290), PAPER_INK, 290, "mm")
    _text(draw, (WIDTH - 12, 17), sc.time, font("serif_bold", 15), PAPER_INK, anchor="rm")
    draw.rectangle((10, 33, WIDTH - 10, 34), fill=accent)
    draw.line((10, 37, WIDTH - 10, 37), fill=PAPER_INK)
    words = headline(sc)
    alarm = sc.warning or sc.status_tone != "ok"
    color = (
        mix(c["crit"] if sc.warning or sc.status_tone == "crit" else c["warn"], PAPER_INK, 0.8) if alarm else PAPER_INK
    )
    _text(draw, (12, 55), words, _sized(draw, words, "serif_bold", 22, 15, WIDTH - 24), color, WIDTH - 24, "lm")
    draw.line((10, 71, WIDTH - 10, 71), fill=PAPER_INK)
    if sc.hero:
        _text(draw, (WIDTH / 2, 121), sc.time, font("serif_bold", 64), PAPER_INK, anchor="mm")
        return
    cols = [i for i in sc.items if i.key != "alert"]
    if not cols:
        return
    room = WIDTH - 20 - 14 * (len(cols) - 1)
    units = sum(i.unit for i in cols)
    x = 10.0
    for n, it in enumerate(cols):
        w = room * it.unit / units
        if n:
            draw.line((x - 7, 78, x - 7, 162), fill=mix(PAPER_INK, PAPER, 0.35))
        tone = PAPER_INK if it.tone in ("ok", "muted") else mix(tone_color(it.tone, c), PAPER_INK, 0.8)
        _text(draw, (x, 85), it.label, font("bold", 10), kicker, max_w=w, anchor="lm")
        _text(draw, (x, 112), it.value, _sized(draw, it.value, "serif_bold", 28, 16, w), tone, w, "lm")
        _text(draw, (x, 142), it.detail, font("serif", 12), PAPER_GREY, max_w=w, anchor="lm")
        x += w + 14
    _part_dots(draw, sc, accent, mix(PAPER_INK, PAPER, 0.2))


# ---------------------------------------------------------------------------
# D: Pixel pet (a 5x7 bitmap font and a pixel grid)
# ---------------------------------------------------------------------------

# each glyph: seven rows of five bits, the leftmost the highest
_GLYPHS: dict[str, tuple[int, ...]] = {
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F),
    "3": (0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    "A": (0x0E, 0x11, 0x11, 0x11, 0x1F, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x11, 0x19, 0x15, 0x13, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x15, 0x0A),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x11, 0x0A, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    " ": (0, 0, 0, 0, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 0x0C, 0x0C),
    ",": (0, 0, 0, 0, 0x0C, 0x04, 0x08),
    ":": (0, 0x0C, 0x0C, 0, 0x0C, 0x0C, 0),
    "%": (0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03),
    "/": (0, 0x01, 0x02, 0x04, 0x08, 0x10, 0),
    "-": (0, 0, 0, 0x1F, 0, 0, 0),
    "+": (0, 0x04, 0x04, 0x1F, 0x04, 0x04, 0),
    "°": (0x0C, 0x12, 0x12, 0x0C, 0, 0, 0),
    "'": (0x0C, 0x04, 0x08, 0, 0, 0, 0),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0, 0x04),
    "?": (0x0E, 0x11, 0x01, 0x02, 0x04, 0, 0x04),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
    "·": (0, 0, 0, 0x0C, 0x0C, 0, 0),
}


def pixel_width(text: str, scale: int) -> int:
    return max(0, len(text) * 6 * scale - scale)


def pixel_text(draw, x: float, y: float, text: str, scale: int, fill: str, max_w: float | None = None) -> float:
    """Text in the built-in 5x7 bitmap font, each dot a scale x scale square. Returns the right edge."""
    text = str(text).upper()
    if max_w is not None and pixel_width(text, scale) > max_w:
        text = text[: max(0, int((max_w + scale) // (6 * scale)))]
    for ch in text:
        rows = _GLYPHS.get(ch, _GLYPHS["?"])
        for ry, bits in enumerate(rows):
            for rx in range(5):
                if bits & (0x10 >> rx):
                    px, py = x + rx * scale, y + ry * scale
                    draw.rectangle((px, py, px + scale - 1, py + scale - 1), fill=fill)
        x += 6 * scale
    return x - scale


# the creature: B body, . nothing (16 x 13)
_PET = (
    "...BB......BB...",
    "..BBBB....BBBB..",
    "..BBBBBBBBBBBB..",
    ".BBBBBBBBBBBBBB.",
    ".BBBBBBBBBBBBBB.",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    ".BBBBBBBBBBBBBB.",
    ".BBBBBBBBBBBBBB.",
    "..BBB..BB..BBB..",
)
# its face for each mood: (x, y, k dark | c cheek | w light)
# fmt: off
_FACES: dict[str, tuple[tuple[int, int, str], ...]] = {
    "happy": (
        (4, 6, "k"), (5, 5, "k"), (6, 6, "k"), (9, 6, "k"), (10, 5, "k"), (11, 6, "k"),
        (6, 8, "k"), (7, 9, "k"), (8, 9, "k"), (9, 8, "k"), (3, 8, "c"), (12, 8, "c"),
    ),
    "sleepy": (
        (4, 6, "k"), (5, 6, "k"), (6, 6, "k"), (9, 6, "k"), (10, 6, "k"), (11, 6, "k"),
        (7, 9, "k"), (8, 9, "k"),
    ),
    "worried": (
        (4, 5, "k"), (5, 5, "k"), (4, 6, "k"), (5, 6, "k"), (10, 5, "k"), (11, 5, "k"), (10, 6, "k"), (11, 6, "k"),
        (4, 3, "k"), (5, 2, "k"), (10, 2, "k"), (11, 3, "k"),
        (5, 9, "k"), (6, 8, "k"), (7, 9, "k"), (8, 8, "k"), (9, 9, "k"), (10, 8, "k"), (14, 3, "w"), (14, 4, "w"),
    ),
    "sick": (
        (4, 4, "k"), (6, 4, "k"), (5, 5, "k"), (4, 6, "k"), (6, 6, "k"),
        (9, 4, "k"), (11, 4, "k"), (10, 5, "k"), (9, 6, "k"), (11, 6, "k"),
        (6, 9, "k"), (7, 8, "k"), (8, 9, "k"), (9, 8, "k"),
    ),
}
# fmt: on


def mood(sc: Scene) -> str:
    """The pet's face: sick on an alert, worried on a warning (a held one included), sleepy at night or
    while every drive sleeps, happy when all is fine."""
    tones = {i.tone for i in sc.all_items if i.key != "alert"}
    if sc.status_tone == "crit" or "crit" in tones:
        return "sick"
    if sc.warning or sc.status_tone == "warn" or "warn" in tones:
        return "worried"
    if sc.night or sc.idle:
        return "sleepy"
    return "happy"


def draw_pet(draw, x: int, y: int, scale: int, face: str, c: dict) -> None:
    """The creature at (x, y), each grid dot scale x scale, coloured by its mood."""
    body = {"worried": c["warn"], "sick": c["crit"], "sleepy": mix(c["brand"], c["bg"], 0.7)}.get(face, c["brand"])
    for gy, row in enumerate(_PET):
        for gx, cell in enumerate(row):
            if cell == "B":
                draw.rectangle(
                    (x + gx * scale, y + gy * scale, x + gx * scale + scale - 1, y + gy * scale + scale - 1), fill=body
                )
    colours = {"k": c["bg"], "c": mix(c["crit"], body, 0.45), "w": mix(c["fg"], body, 0.8)}
    for gx, gy, kind in _FACES.get(face, _FACES["happy"]):
        draw.rectangle(
            (x + gx * scale, y + gy * scale, x + gx * scale + scale - 1, y + gy * scale + scale - 1), fill=colours[kind]
        )
    if face == "sleepy":
        pixel_text(draw, x + 15 * scale, y - 2 * scale, "Z", 2, c["muted"])
        pixel_text(draw, x + 17 * scale, y - 5 * scale, "Z", 3, c["muted"])


def _blocks(draw, x0: float, y: float, x1: float, pct: float, on: str, off: str) -> None:
    """A bar of 20 pixel blocks, as many lit as the percent."""
    n = 20
    w = (x1 - x0 - (n - 1) * 2) / n
    lit = round(max(0.0, min(100.0, pct)) / 5)
    for i in range(n):
        bx = x0 + i * (w + 2)
        draw.rectangle((bx, y, bx + w - 1, y + 7), fill=on if i < lit else off)


def draw_pet_look(draw, sc: Scene) -> None:
    c = sc.c
    face = mood(sc)
    fg = c["fg"]
    status = sc.warning or sc.status
    tone = "crit" if sc.warning else sc.status_tone
    pixel_text(draw, 12, 8, sc.name, 2, fg, max_w=230)
    if sc.hero:
        draw_pet(draw, 40, 40, 8, face, c)
        pixel_text(draw, 230, 52, sc.time, 6, ink(c["brand"], c), max_w=400)
        pixel_text(draw, 232, 120, sc.date, 3, c["muted"], max_w=400)
        return
    right = WIDTH - 12
    pixel_text(draw, right - pixel_width(sc.time, 2), 8, sc.time, 2, fg)
    pixel_text(draw, 260, 8, status, 2, ink(tone_color(tone, c), c), max_w=right - pixel_width(sc.time, 2) - 280)
    draw_pet(draw, 20, 44, 8, face, c)
    x0 = 172
    for row, it in enumerate(sc.items[:4]):
        y = 36 + row * 34
        color = ink(tone_color(it.tone, c), c)
        end = pixel_text(draw, x0, y, it.label, 2, fg, max_w=200)
        value_w = pixel_width(it.value, 2)
        pixel_text(draw, max(end + 12, right - value_w), y, it.value, 2, color, max_w=right - end - 12)
        if it.pct is not None:
            _blocks(draw, x0, y + 19, right, it.pct, tone_color(it.tone, c), c["track"])
        else:
            pixel_text(draw, x0, y + 19, it.detail, 1, c["muted"], max_w=right - x0)
    _part_dots(draw, sc, c["brand"], c["track"])


# ---------------------------------------------------------------------------
# E: Oscilloscope (ten minutes in memory)
# ---------------------------------------------------------------------------

SCOPE_SECS = 600.0  # what the scope shows: the last ten minutes
SCOPE_STEP = 5.0  # one sample every five seconds at most


class _Scope:
    """The readings of the last ten minutes, in memory only (nothing is written)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.samples: deque[tuple[float, dict[str, float]]] = deque(maxlen=int(SCOPE_SECS / SCOPE_STEP) + 1)

    def __copy__(self) -> _Scope:
        return _Scope()

    def clear(self) -> None:
        with self.lock:
            self.samples.clear()

    def note(self, values: dict[str, float], at: float | None = None) -> None:
        """Keeps a sample of the readings, at most one each SCOPE_STEP seconds."""
        at = time.monotonic() if at is None else at
        with self.lock:
            if self.samples and at - self.samples[-1][0] < SCOPE_STEP:
                return
            self.samples.append((at, dict(values)))

    def series(self, key: str, at: float | None = None) -> list[tuple[float, float]]:
        """(seconds ago, value) of one reading over the last ten minutes, oldest first."""
        with self.lock:
            kept = list(self.samples)
        at = kept[-1][0] if at is None and kept else (time.monotonic() if at is None else at)
        return [(at - t, v[key]) for t, v in kept if key in v and 0 <= at - t <= SCOPE_SECS]


SCOPE = _Scope()


def _trace(draw, box, points: list[tuple[float, float]], color: str, glow: str) -> None:
    x0, y0, x1, y1 = box
    xy = [(x1 - age / SCOPE_SECS * (x1 - x0), y1 - max(0.0, min(100.0, v)) / 100 * (y1 - y0)) for age, v in points]
    if len(xy) == 1:
        xy = [(xy[0][0] - 3, xy[0][1]), xy[0]]
    draw.line(xy, fill=glow, width=5, joint="curve")
    draw.line(xy, fill=color, width=2, joint="curve")


def draw_scope(draw, sc: Scene) -> None:
    c = sc.c
    box = (10, 8, WIDTH - 10, HEIGHT - 8)
    x0, y0, x1, y1 = box
    grid = mix(c["brand"], c["bg"], 0.16)
    axis = mix(c["brand"], c["bg"], 0.32)
    for i in range(11):
        x = x0 + i * (x1 - x0) / 10
        draw.line((x, y0, x, y1), fill=axis if i == 5 else grid)
    for i in range(5):
        y = y0 + i * (y1 - y0) / 4
        draw.line((x0, y, x1, y), fill=axis if i == 2 else grid)
    for i in range(51):  # the small ticks on the middle lines
        x = x0 + i * (x1 - x0) / 50
        draw.line((x, (y0 + y1) / 2 - 2, x, (y0 + y1) / 2 + 2), fill=axis)
    # each reading's own line: CPU and network out brightest (the scope's first purpose)
    colours = {
        "cpu": c["brand"],
        "tx": mix(c["fg"], c["brand"], 0.6),
        "rx": mix(c["fg"], c["bg"], 0.55),
        "mem": c["muted"],
        "storage": mix(c["brand"], c["bg"], 0.5),
    }
    traced = {it.series: it for it in sc.items if it.series}
    for key in ("storage", "mem", "rx", "tx", "cpu"):  # the brightest drawn last, on top
        it = traced.get(key)
        points = SCOPE.series(key) if it else []
        if it and points:
            color = colours[key] if it.tone in ("ok", "muted") else tone_color(it.tone, c)
            _trace(draw, box, points, color, mix(color, c["bg"], 0.3))
    f_small, f_big = font("mono", 10), font("mono_bold", 16)
    if sc.hero:
        _backed(draw, (WIDTH / 2, HEIGHT / 2 - 4), sc.time, font("mono_bold", 60), c["fg"], c["bg"], 600, "mm")
        _backed(draw, (WIDTH / 2, HEIGHT / 2 + 40), sc.date, font("mono", 13), c["muted"], c["bg"], 600, "mm")
        return
    corners = ((x0 + 8, y0 + 6, "la"), (x1 - 8, y0 + 6, "ra"), (x0 + 8, y1 - 6, "ld"), (x1 - 8, y1 - 6, "rd"))
    for it, (x, y, anchor) in zip(sc.items[:4], corners, strict=False):
        up = anchor[1] == "a"
        label = it.label + (f" · {it.detail}" if it.detail else "")
        ly, vy = (y, y + 14) if up else (y - 18, y)
        _backed(draw, (x, ly), label, f_small, c["muted"], c["bg"], 260, anchor[0] + ("a" if up else "d"))
        own = colours.get(it.series, c["fg"])
        color = ink(own, c) if it.tone in ("ok", "muted") else tone_color(it.tone, c)
        _backed(draw, (x, vy), it.value, f_big, color, c["bg"], 260, anchor)
    _backed(draw, (WIDTH / 2, y0 + 6), sc.time, font("mono_bold", 14), c["fg"], c["bg"], 200, "ma")
    status = sc.warning or sc.status
    tone = "crit" if sc.warning else sc.status_tone
    line = f"{sc.name} · {status} · 10 MIN"
    _backed(draw, (WIDTH / 2, y1 - 6), line, f_small, ink(tone_color(tone, c), c), c["bg"], 250, "md")
    _part_dots(draw, sc, c["brand"], grid)


# ---------------------------------------------------------------------------
# F: Horizon (ambient: the sea is storage, the stars are drives)
# ---------------------------------------------------------------------------


def _star(draw, x: float, y: float, r: float, color: str) -> None:
    s = r * 0.32
    draw.polygon(
        [
            (x, y - r),
            (x + s, y - s),
            (x + r, y),
            (x + s, y + s),
            (x, y + r),
            (x - s, y + s),
            (x - r, y),
            (x - s, y - s),
        ],
        fill=color,
    )


def draw_horizon(draw, sc: Scene) -> None:
    c = sc.c
    sky_low = mix(c["brand"], c["bg"], 0.26)
    for y in range(HEIGHT):  # the sky, darker at the top
        draw.line((0, y, WIDTH, y), fill=mix(sky_low, c["bg"], y / HEIGHT))
    storage = next((i for i in sc.items if i.key == "storage"), None)
    level = HEIGHT - 8.0
    if storage is not None:
        level = HEIGHT - 8 - max(0.0, min(100.0, storage.pct or 0.0)) / 100 * (HEIGHT - 66)
        surface = c["brand"] if storage.tone == "ok" else tone_color(storage.tone, c)
        waves = [(float(x), level + 2.2 * math.sin(x / 37.0)) for x in range(0, WIDTH + 8, 8)]
        draw.polygon([*waves, (WIDTH, HEIGHT), (0, HEIGHT)], fill=mix(surface, c["bg"], 0.42))
        draw.line(waves, fill=surface, width=2)
        for row in range(1, 4):
            y = level + row * 11
            if y < HEIGHT - 4:
                for x in range(20 + row * 17, WIDTH, 90):
                    draw.line((x, y, x + 26, y), fill=mix(surface, c["bg"], 0.62))
        sky = f"{storage.free} of sky left" if storage.free else f"{100 - (storage.pct or 0):.0f}% of sky left"
        _text(draw, (14, min(HEIGHT - 12, level + 16)), sky, font("regular", 12), c["fg"], 300, "lm")
    else:
        draw.line((0, level, WIDTH, level), fill=mix(c["brand"], c["bg"], 0.45))
    words = [i for i in sc.items if i.key not in HORIZON.scenery]
    marks = _drive_marks(sc.items)
    left = 220 if words else 40
    for n, (name, tone, asleep) in enumerate(marks):
        x = left + (n + 0.5) * (WIDTH - 40 - left) / max(1, len(marks))
        h = zlib.crc32(name.encode()) % 1000 / 1000
        y = 30 + h * max(10.0, level - 70)
        bad = tone in ("warn", "crit")
        color = tone_color(tone, c) if bad else mix(c["fg"], c["bg"], 0.35 if asleep else 1.0)
        if bad:
            draw.ellipse((x - 9, y - 9, x + 9, y + 9), outline=color, width=1)
        _star(draw, x, y, 7 if bad else 3 if asleep else 5, color)
        _text(draw, (x, y + 12), name, font("mono", 9), mix(c["fg"], c["bg"], 0.35 if asleep else 0.7), 60, "ma")
    _text(
        draw,
        (WIDTH - 14, 18),
        sc.time,
        font("bold", 20 if not sc.hero else 52),
        c["fg"],
        anchor="rm" if not sc.hero else "ra",
    )
    if sc.hero:
        _text(draw, (WIDTH - 16, 80), sc.long_date, font("regular", 14), c["muted"], anchor="ra")
        return
    _text(draw, (14, 16), sc.name, font("bold", 13), c["fg"], 190, "lm")
    status = sc.warning or ("" if sc.status_tone == "ok" else sc.status)
    y = 34
    if status:
        _text(
            draw, (14, y), status, font("bold", 11), tone_color("crit" if sc.warning else sc.status_tone, c), 190, "lm"
        )
        y += 16
    for it in words[:3]:
        if it.key == "alert":
            continue
        label = it.label if len(it.label) <= 3 else it.label.capitalize()
        line = f"{label} {it.value}" + (f" · {it.detail}" if it.detail else "")
        color = mix(c["fg"], c["bg"], 0.8) if it.tone in ("ok", "muted") else tone_color(it.tone, c)
        _text(draw, (14, y), line, font("regular", 11), color, 196, "lm")
        y += 16
    _part_dots(draw, sc, c["fg"], mix(c["fg"], c["bg"], 0.3))


# ---------------------------------------------------------------------------
# G: Swiss poster (a light look: one solid block of the accent, hairline rules)
# ---------------------------------------------------------------------------

POSTER = "#f4f3ee"
POSTER_INK = "#121212"


def draw_swiss(draw, sc: Scene) -> None:
    c = sc.c
    draw.rectangle((0, 0, WIDTH, HEIGHT), fill=POSTER)
    _text(draw, (10, 15), sc.name.upper(), font("bold", 13), POSTER_INK, 220, "lm")
    status = sc.warning or sc.status
    tone = "crit" if sc.warning else sc.status_tone
    shade = POSTER_INK if tone == "ok" else mix(tone_color(tone, c), POSTER_INK, 0.8)
    _text(draw, (240, 15), status.upper(), font("bold", 11), shade, 250, "lm")
    _text(draw, (WIDTH - 10, 15), sc.time, font("bold", 13), POSTER_INK, anchor="rm")
    draw.line((10, 28, WIDTH - 10, 28), fill=POSTER_INK)
    first = Item("time", "TIME", sc.time, sc.date) if sc.hero else (sc.items[0] if sc.items else None)
    rest = [] if sc.hero else sc.items[1:]
    bw = WIDTH - 20 if sc.hero or not rest else 214
    if first is not None:
        block = c["brand"] if first.tone in ("ok", "muted") else tone_color(first.tone, c)
        on = _on(block, "#ffffff", POSTER_INK)
        draw.rectangle((10, 36, 10 + bw, HEIGHT - 8), fill=block)
        _text(draw, (20, 48), first.label, font("bold", 11), on, bw - 20, "lm")
        size = 92 if sc.hero else 60
        _text(draw, (20, 128), first.value, _sized(draw, first.value, "bold", size, 18, bw - 30), on, bw - 30, "ls")
        _text(draw, (20, 150), first.detail, font("regular", 12), on, bw - 30, "lm")
    if not rest:
        return
    x = 10 + bw + 12
    room = WIDTH - 10 - x - 12 * (len(rest) - 1)
    units = sum(i.unit for i in rest)
    for it in rest:
        w = room * it.unit / units
        draw.line((x, 36, x, HEIGHT - 8), fill=POSTER_INK)
        tone_ink = POSTER_INK if it.tone in ("ok", "muted") else mix(tone_color(it.tone, c), POSTER_INK, 0.8)
        _text(draw, (x + 7, 46), it.label, font("bold", 10), POSTER_INK, w - 10, "lm")
        _text(draw, (x + 7, 100), it.value, _sized(draw, it.value, "bold", 30, 14, w - 12), tone_ink, w - 12, "ls")
        _text(draw, (x + 7, 120), it.detail, font("regular", 11), mix(POSTER_INK, POSTER, 0.65), w - 12, "lm")
        if it.pct is not None:
            draw.rectangle((x + 7, 140, x + 7 + (w - 14) * max(0.0, min(100.0, it.pct)) / 100, 143), fill=tone_ink)
            draw.line((x + 7, 144, x + w - 7, 144), fill=POSTER_INK)
        x += w + 12
    _part_dots(draw, sc, c["brand"], mix(POSTER_INK, POSTER, 0.2))


# ---------------------------------------------------------------------------
# The looks by id (lcd_pil adds Cards and Big and clear before them)
# ---------------------------------------------------------------------------

HORIZON = Look("horizon", draw_horizon, rows=3, scenery=frozenset({"storage", "disks", "drive"}))
LOOKS: dict[str, Look] = {
    look.id: look
    for look in (
        Look("splitflap", draw_splitflap, rows=4),
        Look("retro", draw_retro, rows=5),
        Look("paper", draw_paper, rows=4, units=3.0, scenery=frozenset({"alert"})),  # the headline says it
        Look("pet", draw_pet_look, rows=4),
        Look("scope", draw_scope, rows=4),
        HORIZON,
        Look("swiss", draw_swiss, rows=4, units=3.6),
    )
}
