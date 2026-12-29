"""The picture on the machine's own screen, drawn with Pillow for any size from 640 x 480 up.

Places and sizes are in the design's own pixels (1280 x 800) and scaled to the screen; a screen less
than 1024 wide has no machine beside the words, so that they stay large enough. Runs in a child of
services/screen_program.py that ends when the picture is there, and its memory with it."""

from __future__ import annotations

import os
from array import array
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont

BRAND = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "packaging/brand")
GROUND, SIDE, INK, MUTED, TEAL, AMBER = "#0d2e2b", "#0a2522", "#e6efef", "#a9c7c2", "#33cdb8", "#f6b44c"
CARD, KEY, LINE, QR_INK = "#123b37", "#1d524c", "#1f5650", (10, 31, 29)
CHOSEN, ON_TEAL = "#14463f", "#04201c"  # the chosen line of a menu; words on teal
# a drive in its bay: ground, bar, light, words (kind: drive, sys = Kiboto's own, free)
BAYS = {
    "drive": ("#0c4a45", "#176c63", "#4fd8c4", "#cfeae5"),
    "sys": (AMBER, "#b87a18", "#5b3a05", "#3a2503"),
    "free": ("#0b5a52", "", "", "#58b5a9"),
}
# a line in a box: size, weight, colour, fixed width
LINES = {
    "head": (18, 600, INK, False),
    "notice": (18, 600, AMBER, False),
    "code": (36, 600, AMBER, True),
    "small": (17, 400, MUTED, False),
    "plain": (17, 400, INK, False),
}
SMALL = 1024  # narrower than this: no machine beside the words
FINE = 4  # words and corners are drawn this much larger, then made smaller: their places need no whole pixels
Look = tuple[int, int, bool]


@lru_cache(64)
def _font(px: int, weight: int, mono: bool) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(f"{BRAND}/fonts/AtkinsonHyperlegible{'Mono' if mono else 'Next'}.ttf", px)
    font.set_variation_by_axes([weight])
    return font


class Page:
    def __init__(self, w: int, h: int):
        self.small = w < SMALL
        self.u = max(min(w / 1280, h / 800), min(0.8, h / 720) if self.small else 0.0)
        self.w, self.h = w / self.u, h / self.u
        self.im = Image.new("RGB", (w, h), GROUND)
        self.d = ImageDraw.Draw(self.im)

    def s(self, n: float) -> int:
        return int(n * self.u + 0.5)

    def width(self, text: str, px: float, weight: int = 400, mono: bool = False) -> float:
        return _font(self.s(px * FINE), weight, mono).getlength(text) / FINE / self.u

    def fit(self, text: str, room: float, px: float, weight: int = 400, mono: bool = False) -> str:
        """The text, or as much of it as the room holds."""
        if self.width(text, px, weight, mono) <= room:
            return text
        while text and self.width(text + "…", px, weight, mono) > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def wrap(self, text: str, room: float, px: float, weight: int = 400) -> list[str]:
        lines = [""]
        for word in text.split():
            longer = f"{lines[-1]} {word}".strip()
            if lines[-1] and self.width(longer, px, weight) > room:
                lines.append(word)
            else:
                lines[-1] = longer
        return [self.fit(line, room, px, weight) for line in lines]

    def text(
        self,
        x: float,
        y: float,
        text: str,
        px: float,
        color: str = INK,
        weight: int = 400,
        mono: bool = False,
        anchor: str = "l",
    ) -> float:
        """Words on their base line; the place where they end."""
        wide = self.width(text, px, weight, mono)
        left = x - {"l": 0, "m": wide / 2, "r": wide}[anchor]
        up, over = self.s(px * 1.2), self.s(px * 0.2)  # room above the line, and for a letter that leans out
        size = (self.s(wide) + 2 * over + 2, up + self.s(px * 0.5))
        mask = Image.new("L", (size[0] * FINE, size[1] * FINE))
        whole = int(left * self.u)
        start = ((left * self.u - whole + over) * FINE, up * FINE)
        ImageDraw.Draw(mask).text(start, text, 255, _font(self.s(px * FINE), weight, mono), "ls")
        self.im.paste(color, (whole - over, self.s(y) - up), mask.resize(size, Image.Resampling.BOX))
        return x + wide

    def rect(
        self, x: float, y: float, w: float, h: float, r: float, fill: str, edge: str = "", line: float = 0
    ) -> None:
        size = (max(1, self.s(w)), max(1, self.s(h)))
        mask = Image.new("L", (size[0] * FINE, size[1] * FINE))
        box = (0, 0, size[0] * FINE - 1, size[1] * FINE - 1)
        ImageDraw.Draw(mask).rounded_rectangle(box, r * self.u * FINE, 255)
        self.im.paste(edge or fill, (self.s(x), self.s(y)), mask.resize(size, Image.Resampling.LANCZOS))
        if edge:
            self.rect(x + line, y + line, w - 2 * line, h - 2 * line, max(0, r - line), fill)

    def pic(self, name: str, x: float, y: float, w: float) -> None:
        with Image.open(f"{BRAND}/screen/{name}.png") as f:
            i = f.convert("RGBA")
        i = i.resize((self.s(w), self.s(w * i.height / i.width)), Image.Resampling.LANCZOS)
        self.im.paste(i, (self.s(x), self.s(y)), i)

    def scan(self, rows: list[list[int]], x: float, y: float, size: float) -> float:
        """The code to scan, in whole pixels so that a phone reads it; how wide it became."""
        n = len(rows) + 8
        one = max(2, self.s(size) // n)
        code = Image.new("RGB", (n, n), "white")
        for r, row in enumerate(rows):
            for c, on in enumerate(row):
                if on:
                    code.putpixel((c + 4, r + 4), QR_INK)
        self.im.paste(code.resize((n * one, n * one), Image.Resampling.NEAREST), (self.s(x), self.s(y)))
        return n * one / self.u


def drive_bays(p: Page, x: float, y: float, bays: list[list[str]]) -> None:
    n = len(bays) or 1
    gap = 8 if n <= 6 else 5
    w = (272 - gap * (n - 1)) / n
    for i, (words, kind) in enumerate(bays):
        fill, bar, dot, ink = BAYS.get(kind, BAYS["drive"])
        bx, by = x + 34 + i * (w + gap), y + 196
        if bar:
            p.rect(bx, by, w, 92, 7, fill)
            p.rect(bx + 7, by + 8, w - 14, 5, 2.5, bar)
            p.rect(bx + w / 2 - 3.4, by + 76.6, 6.8, 6.8, 3.4, dot)
        else:
            p.rect(bx, by, w, 92, 7, fill, "#1c8a7d", 1.5)
        size = 14 if n <= 5 else 12
        while size > 8 and p.width(words, size, 700) > w - 4:
            size -= 1
        if p.width(words, size, 700) <= w - 2:  # a bay too narrow for its size says none
            p.text(bx + w / 2, by + 50, words, size, ink, 700, anchor="m")


def _machine(p: Page, st: dict[str, Any], lines: list[str]) -> None:
    p.d.rectangle((0, 0, p.s(440) - 1, p.im.height), SIDE)
    p.pic("lockup", 48, 44, 172)
    top = 85 + (p.h - 85 - 36 - 402) / 2
    p.pic(f"m-{st['mood']}-{st['light']}", 48, top, 340)
    drive_bays(p, 48, top, st["bays"])
    y = top + 366
    if st["title"]:
        p.text(48, y, p.fit(st["title"], 372, 20, 700), 20, INK, 700)
        y += 29
    for i, line in enumerate([part for text in lines if text for part in p.wrap(text, 372, 20)][:4]):
        p.text(48, y + 29 * i, line, 20, MUTED)


def _box(p: Page, x: float, y: float, w: float, box: dict[str, Any], limit: float) -> float:
    """One notice with an edge; where the next one begins. Left out where it would run into the keys."""
    lines = [(words, *LINES[kind]) for words, kind in box["lines"]]
    high = 28 + sum(int(px * 1.5) for _w, px, *_ in lines)
    if y + high > limit:
        return y
    p.rect(x, y, w, high, 16, CARD, TEAL if box.get("edge") == "teal" else AMBER, 2)
    at = y + 14
    for words, px, weight, color, mono in lines:
        p.text(x + 22, at + px * 1.08, p.fit(words, w - 44, px, weight, mono), px, color, weight, mono)
        at += int(px * 1.5)
    return y + high + 16


def _key_wide(p: Page, key: str, words: str = "") -> float:
    w = max(27, p.width(key, 15, 600, True) + 18)
    return w + 9 + p.width(words, 18) if words else w


def _key(p: Page, x: float, y: float, key: str, words: str = "") -> float:
    """A key and what it does; where the next one begins."""
    w = _key_wide(p, key)
    p.rect(x, y - 19, w, 26, 7, KEY)
    p.text(x + w / 2, y, key, 15, INK, 600, True, "m")
    if words:
        p.text(x + w + 9, y, words, 18)
    return x + _key_wide(p, key, words) + 28


def page(st: dict[str, Any], w: int, h: int) -> Image.Image:
    """The whole picture. st: title, sub, mood (happy, idle, unsure), light (g, a), bays [words, kind],
    lead, name, or_address, then, scan (rows), rows [icon, name, words], boxes, note, keys [key, words]."""
    p = Page(w, h)
    x, y, right = (40, 84, p.w - 40) if p.small else (500, 62, p.w - 64)
    if p.small:
        p.pic("lockup", 40, 28, 130)
        p.text(right, 52, p.fit(st["title"], right - 200, 18, 700), 18, INK, 700, anchor="r")
    else:
        _machine(p, st, [st["sub"]])
    p.text(x, y + 22, st["lead"], 21, MUTED)
    size = 60
    while size > 30 and p.width(st["name"], size, 800) > right - x:
        size -= 2
    p.text(x, y + 84, p.fit(st["name"], right - x, size, 800), size, INK, 800)
    end = x
    if st["or_address"]:
        end = p.text(p.text(x, y + 125, "or ", 19, MUTED), y + 125, st["or_address"], 19, INK, 400, True) + 16
    if st.get("then"):
        p.text(end, y + 125, p.fit(st["then"], right - end, 19), 19, MUTED)
    top = y + 163
    wide = p.scan(st["scan"], x, top, 214) if st["scan"] else -28.0
    rows = st["rows"]
    at = top + ((wide if st["scan"] else 214) - (len(rows) * 61.5 - 12)) / 2
    words_x = x + wide + 28 + 38
    for icon, name, words in rows:
        p.pic("i-" + icon, words_x - 38, at + 12, 24)
        p.text(words_x, at + 18, p.fit(name, right - words_x, 17, 700), 17, INK, 700)
        p.text(words_x, at + 42, p.fit(words, right - words_x, 17), 17, MUTED)
        at += 61.5
    at = top + (wide if st["scan"] else 214) + 26
    for box in st["boxes"]:
        at = _box(p, x, at, right - x, box, p.h - 97)
    p.d.rectangle((p.s(x), p.s(p.h - 87), p.s(right), p.s(p.h - 87)), LINE)
    if st["note"]:
        p.text(x, p.h - 47, p.fit(st["note"], right - x, 18, 600), 18, AMBER, 600)
    else:
        at = x
        for key, words in st["keys"]:
            at = _key(p, at, p.h - 47, key, words)
        _key(p, right - p.width("Command line", 18) - 36, p.h - 47, "T", "Command line")
    return p.im


# --- Help and repair (help_pages.py says what stands on a page) -------------------------------------
def _row(p: Page, x: float, y: float, w: float, b: dict[str, Any]) -> float:
    """One check, or one line of the menu; where the next block begins."""
    kind = b["kind"]
    lines = p.wrap(b["words"], w - 98, 16)[:2] if b["words"] else []
    high = 72 + 23 * (len(lines) - 1) if lines else 52
    p.rect(x, y, w, high, 16, CHOSEN if kind == "sel" else CARD, {"warn": AMBER, "sel": TEAL}.get(kind, LINE), 2)
    if b["key"]:
        p.rect(x + 20, y + high / 2 - 14, 28, 28, 7, TEAL if kind == "sel" else KEY)
        p.text(x + 34, y + high / 2 + 5, b["key"], 15, ON_TEAL if kind == "sel" else INK, 600, True, "m")
        p.pic("i-next", x + w - 40, y + high / 2 - 10, 20)
    icon = {"ok": "i-check", "warn": "i-warn", "now": "i-clock"}.get(kind)
    if icon:
        p.pic(icon, x + 20, y + high / 2 - 13, 26)
    at = y + (31 if lines else 32.5)
    p.text(x + 64, at, p.fit(b["name"], w - 98, 19, 700), 19, MUTED if kind == "later" else INK, 700)
    for i, line in enumerate(lines):
        p.text(x + 64, at + 24 + 23 * i, line, 16, MUTED)
    return y + high + 9


def _card(p: Page, x: float, y: float, w: float, b: dict[str, Any]) -> float:
    lines = [part for text in b["lines"] for part in p.wrap(text, w - 44, 17)]
    high = 60 + 25 * len(lines) + 46 * len(b["typed"])
    p.rect(x, y, w, high, 18, CARD, LINE, 1)
    p.text(x + 21, y + 37, p.fit(b["head"], w - 44, 19, 700), 19, INK, 700)
    at = y + 46
    for line in lines:
        p.text(x + 21, at + 18, line, 17, MUTED)
        at += 25
    for typed in b["typed"]:  # whole, or it is no use: smaller where the room is short
        p.rect(x + 21, at + 5, w - 42, 36, 9, SIDE)
        size = 17.0
        while size > 9 and p.width(typed, size, 400, True) > w - 68:
            size -= 0.5
        p.text(x + 34, at + 29, typed, size, INK, 400, True)
        at += 46
    return y + high + 14


def _address(p: Page, x: float, y: float, w: float, b: dict[str, Any]) -> float:
    wide = p.scan(b["scan"], x, y, 190)
    left, room = x + wide + 28, w - wide - 28
    size = 44
    while size > 22 and p.width(b["name"], size, 800) > room:
        size -= 2
    p.text(left, y + wide / 2 - 2, p.fit(b["name"], room, size, 800), size, INK, 800)
    at = y + wide / 2 + 34
    if b["or"]:
        p.text(p.text(left, at, "or ", 19, MUTED), at, b["or"], 19, INK, 400, True)
        at += 30
    if b["then"]:
        p.text(left, at, p.fit(b["then"], room, 19), 19, MUTED)
    return y + wide + 20


def _passed(p: Page, x: float, y: float, w: float, b: dict[str, Any]) -> float:
    """The checks that were fine, two to a line."""
    for i, name in enumerate(b["items"]):
        left, top = x + (i % 2) * (w / 2), y + (i // 2) * 34
        p.pic("i-check", left, top + 2, 22)
        p.text(left + 32, top + 19, p.fit(name, w / 2 - 40, 17), 17)
    return y + 34 * ((len(b["items"]) + 1) // 2) + 12


def _field(p: Page, x: float, y: float, w: float, b: dict[str, Any]) -> float:
    """Where a password is typed. A long one shows its end."""
    p.rect(x, y, w, 60, 14, SIDE, AMBER, 2)
    if b["shown"]:
        said = b["shown"]
        while said and p.width(said, 22, 400, True) > w - 44:
            said = said[1:]
        p.text(x + 22, y + 38, said, 22, INK, 400, True)
    else:
        for i in range(min(b["dots"], int((w - 40) / 16))):
            p.rect(x + 22 + 16 * i, y + 25, 10, 10, 5, INK)
    at = y + 60
    for line in [part for text in b["lines"] for part in p.wrap(text, w, 17)]:
        p.text(x, at + 30, line, 17, MUTED)
        at += 25
    return at + 24


_BLOCKS = {"field": _field, "row": _row, "card": _card, "address": _address, "passed": _passed}


def _button(p: Page, right: float, y: float, key: str, words: str) -> None:
    """What one key starts, as the button it would be on a page."""
    w, top = p.width(words, 18, 700) + 52, p.h - 92
    p.rect(right - w - 6, top - 6, w + 12, 64, 20, AMBER)
    p.rect(right - w - 3, top - 3, w + 6, 58, 17, GROUND)
    p.rect(right - w, top, w, 52, 14, TEAL)
    p.text(right - w / 2, top + 32, words, 18, ON_TEAL, 700, anchor="m")
    _key(p, right - w - 20 - _key_wide(p, key), y, key)


def _tight(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For a small screen: the checks that were fine on a line or two, below the others; and where three or
    more things are wrong, only the first in more than its name."""
    good = [b for b in blocks if b.get("kind") == "ok"]
    rest = [b for b in blocks if b not in good]
    wrong = [b for b in rest if b.get("kind") == "warn"]
    if len(wrong) > 2:
        rest = [{**b, "words": ""} if b in wrong[1:] else b for b in rest]
    at = max((i + 1 for i, b in enumerate(rest) if b["is"] == "row"), default=0)
    return [*rest[:at], {"is": "passed", "items": [b["name"] for b in good]}, *rest[at:]] if good else rest


def help_page(st: dict[str, Any], w: int, h: int, tight: bool = False) -> Image.Image:
    """A page of Help and repair. st: as help_pages._page makes it, with the bays."""
    p = Page(w, h)
    x, y, right = (40, 84, p.w - 40) if p.small else (500, 56, p.w - 64)
    if p.small:
        p.pic("lockup", 40, 28, 130)
        p.text(right, 52, st["stamp"], 18, MUTED, anchor="r")
    else:
        _machine(p, st, [st["sub"], st["stamp"]])
    size = 40
    while size > 24 and p.width(st["head"], size, 800) > right - x:
        size -= 1
    p.text(x, y + 36, p.fit(st["head"], right - x, size, 800), size, INK, 800)
    y += 45
    for line in p.wrap(st["under"], right - x, 19) if st["under"] else []:
        p.text(x, y + 29, line, 19, MUTED)
        y += 27
    y += 14 if tight else 34 if st["under"] else 25
    foot = st["foot"]
    button = foot.get("button")
    for b in _tight(st["blocks"]) if tight else st["blocks"]:
        y = _BLOCKS[b["is"]](p, x, y, right - x, b)
    if y - 9 > p.h - (98 if button else 78) and not tight:
        return help_page(st, w, h, True)
    base = p.h - (60 if button else 47)
    if "say" in foot:
        p.text(x, base, p.fit(foot["say"], right - x - 110, 18), 18, MUTED)
    at = x
    for key, words in foot.get("left", []):
        at = _key(p, at, base, key, words)
    if button:
        _button(p, right, base, *button)
    at = right
    for key, words in foot.get("right", []):
        at -= _key_wide(p, key, words)
        _key(p, at, base, key, words)
    return p.im


def raw(im: Image.Image, look: Look) -> bytes:
    """The picture as the screen's memory holds it: (bytes per row, bits per pixel, red first)."""
    stride, bpp, red_first = look
    if bpp == 32:
        data = im.convert("RGBA").tobytes("raw", "RGBA" if red_first else "BGRA")
    elif bpp == 24:
        data = im.tobytes("raw", "RGB" if red_first else "BGR")
    else:
        rgb = im.tobytes()  # 5 bits red, 6 green, 5 blue, the red in the high ones
        five, six = bytes(v >> 3 for v in range(256)), bytes(v >> 2 for v in range(256))
        r, g, b = rgb[0::3].translate(five), rgb[1::3].translate(six), rgb[2::3].translate(five)
        both = array("H", (x << 11 | y << 5 | z for x, y, z in zip(r, g, b, strict=True)))
        data = both.tobytes()
    width = im.width * (bpp // 8)
    if stride == width:
        return data
    pad = bytes(stride - width)
    return b"".join(data[r * width : (r + 1) * width] + pad for r in range(im.height))
