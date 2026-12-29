"""The installer's pages as a picture, drawn with the pen of the machine's own screen (machine_screen/draw.py).

Places and sizes are in the design's own pixels (1280 x 800) and scaled to the screen."""

from __future__ import annotations

import math
import os
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from backend.machine_screen import draw
from backend.machine_screen.draw import AMBER, CARD, CHOSEN, GROUND, INK, KEY, LINE, MUTED, ON_TEAL, SIDE, TEAL

EDGE, FAINT, SOFT, ON_AMBER, DASH = "#4c7f79", "#7fb3ab", "#7ee6d5", "#2b1b02", "#28605a"
OFF, KNOB, DISPLAY, EYES, WARN = "#3b625d", "#dcebe8", "#0a1113", "#4fd8c4", "#f6b44c"
# lines on a field of 24 x 24: each a row of points; "o" x y r from to is a piece of a circle, in degrees
ICONS: dict[str, tuple[tuple[Any, ...], ...]] = {
    "check": ((5, 12.5, 9.5, 17, 19, 7.5),),
    "arrow": ((5, 12, 19, 12), (13, 6, 19, 12, 13, 18)),
    "back": ((19, 12, 5, 12), (11, 6, 5, 12, 11, 18)),
    "chevron": ((9, 6, 15, 12, 9, 18),),
    "lock": ((6, 11, 18, 11, 18, 20, 6, 20, 6, 11), (8, 11, 8, 8), ("o", 12, 8, 4, 180, 360), (16, 8, 16, 11)),
    "net": ((12, 3, 12, 9), (5, 21, 5, 15, 19, 15, 19, 21), (12, 9, 12, 15), (9, 3, 15, 3)),
    "clock": (("o", 12, 12, 9, 0, 360), (12, 7, 12, 12, 15, 14)),
    "down": ((12, 4, 12, 16), (7, 11, 12, 16, 17, 11), (5, 20, 19, 20)),
    "screen": ((3, 5, 21, 5, 21, 17, 3, 17, 3, 5), (9, 21, 15, 21)),
    "warn": ((12, 4, 21, 20, 3, 20, 12, 4), (12, 10, 12, 14), (12, 17, 12, 17.01)),
}
# where a font with Chinese signs may lie: beside the program, or in the installer's own system
CHINESE = [p for p in os.environ.get("KIBOTO_CHINESE_FONT", "").split(":") if p]


def points(line: tuple[Any, ...]) -> list[tuple[float, float]]:
    if line[0] != "o":
        return [(line[i], line[i + 1]) for i in range(0, len(line), 2)]
    _o, x, y, r, a, b = line
    return [(x + r * math.cos(math.radians(d)), y + r * math.sin(math.radians(d))) for d in range(a, b + 1, 10)]


def _is_chinese(ch: str) -> bool:
    return ch >= "⺀" and not "︐" <= ch < "＀" or "　" <= ch <= "〿"


class Sheet(draw.Page):
    """draw.Page, with lines, dashes and Chinese."""

    end = 0.0  # where the last block ends: for the test that nothing runs into the buttons

    def runs(self, text: str) -> list[tuple[str, bool]]:
        out: list[tuple[str, bool]] = []
        for ch in text:
            other = _is_chinese(ch) and bool(CHINESE)
            if out and out[-1][1] == other:
                out[-1] = (out[-1][0] + ch, other)
            else:
                out.append((ch, other))
        return out

    def chinese(self, px: float) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(CHINESE[0], self.s(px * draw.FINE))

    def width(self, text: str, px: float, weight: int = 400, mono: bool = False) -> float:
        wide = super().width
        return sum(
            self.chinese(px).getlength(p) / draw.FINE / self.u if zh else wide(p, px, weight, mono)
            for p, zh in self.runs(text)
        )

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
        runs = self.runs(text)
        if not any(zh for _p, zh in runs):
            return super().text(x, y, text, px, color, weight, mono, anchor)
        x -= {"l": 0, "m": 0.5, "r": 1}[anchor] * self.width(text, px, weight, mono)
        for part, zh in runs:
            if not zh:
                x = super().text(x, y, part, px, color, weight, mono)
                continue
            font, wide = self.chinese(px), self.width(part, px)
            size = (self.s(wide) + 4, self.s(px * 1.7))
            mask = Image.new("L", (size[0] * draw.FINE, size[1] * draw.FINE))
            bold = draw.FINE // 2 if weight >= 600 else 0  # the font has one weight
            ImageDraw.Draw(mask).text((0, self.s(px * 1.2) * draw.FINE), part, 255, font, "ls", stroke_width=bold)
            self.im.paste(color, (self.s(x), self.s(y) - self.s(px * 1.2)), mask.resize(size, Image.Resampling.BOX))
            x += wide
        return x

    def wrap(self, text: str, room: float, px: float, weight: int = 400) -> list[str]:
        """Chinese has no spaces: a line may end after any of its signs."""
        lines = [""]
        word = ""
        for ch in f"{text} ":
            if ch != " " and not _is_chinese(ch):
                word += ch
                continue
            for part in (word, ch):
                if (
                    part
                    and self.width(lines[-1] + part.rstrip(), px, weight) > room
                    and lines[-1]
                    and part not in "，。、；：？！”）"
                ):
                    lines[-1] = lines[-1].rstrip()
                    lines.append("")
                if part != " " or lines[-1]:
                    lines[-1] += part
            word = ""
        return [self.fit(line.rstrip(), room, px, weight) for line in lines if line.strip()] or [""]

    def lines(self, rows: list[list[tuple[float, float]]], color: str, width: float) -> None:
        """Lines with round ends, through points in the design's pixels."""
        xs, ys = [x for r in rows for x, _ in r], [y for r in rows for _, y in r]
        left, top = int(min(xs) * self.u - width * self.u) - 1, int(min(ys) * self.u - width * self.u) - 1
        size = (int((max(xs) + 2 * width) * self.u) - left + 3, int((max(ys) + 2 * width) * self.u) - top + 3)
        mask = Image.new("L", (size[0] * draw.FINE, size[1] * draw.FINE))
        pen, w = ImageDraw.Draw(mask), max(1.0, width * self.u * draw.FINE)
        for row in rows:
            at = [((x * self.u - left) * draw.FINE, (y * self.u - top) * draw.FINE) for x, y in row]
            pen.line(at, 255, round(w), "curve")
            for x, y in at:
                pen.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), 255)
        self.im.paste(color, (left, top), mask.resize(size, Image.Resampling.BOX))

    def icon(self, name: str, x: float, y: float, size: float, color: str, width: float = 2) -> None:
        k = size / 24
        self.lines([[(x + a * k, y + b * k) for a, b in points(line)] for line in ICONS[name]], color, width * k)

    def dashed(self, x: float, y: float, w: float, h: float, r: float, color: str, line: float = 2) -> None:
        """The outline of a card that can't be chosen."""
        way: list[tuple[float, float]] = []
        for cx, cy, a in (
            (x + w - r, y + r, -90),
            (x + w - r, y + h - r, 0),
            (x + r, y + h - r, 90),
            (x + r, y + r, 180),
        ):
            way += [
                (cx + r * math.cos(math.radians(a + d)), cy + r * math.sin(math.radians(a + d)))
                for d in range(0, 91, 10)
            ]
        way.append(way[0])
        rows, row, left, on = [], [way[0]], 6.0, True
        for (ax, ay), (bx, by) in zip(way, way[1:], strict=False):
            far = math.hypot(bx - ax, by - ay)
            gone = 0.0
            while far - gone > left:
                gone += left
                here = (ax + (bx - ax) * gone / far, ay + (by - ay) * gone / far)
                if on:
                    rows.append([*row, here])
                row, on, left = [here], not on, 5.0 if on else 6.0
            left -= far - gone
            row.append((bx, by))
        self.lines(rows, color, line)


def _spans(p: Sheet, x: float, y: float, spans: list[list[Any]], room: float, px: float, color: str) -> None:
    """Words, some of them in even letters, as many as there is room for."""
    end = x + room
    for i, (words, mono) in enumerate(spans):
        if i == len(spans) - 1:
            words = p.fit(words, end - x, px, 400, mono)
        x = p.text(x, y, words, px, INK if mono else color, 400, mono)


def _side(p: Sheet, st: dict[str, Any]) -> None:
    p.d.rectangle((0, 0, p.s(430) - 1, p.im.height), SIDE)
    p.pic("lockup", 48, 44, 172)
    top = 85 + (p.h - 85 - 36 - 402) / 2
    mood = st["mood"]
    p.pic(f"m-{'idle' if mood == 'down' else mood}-{st['light']}", 48, top, 340)
    if mood == "down":  # looks at the disk, with how far it is below the eyes
        p.rect(90, top + 38, 256, 106, 26, DISPLAY)
        for x in (166, 244):
            p.rect(x, top + 84, 26, 34, 13, EYES)
        p.rect(114, top + 126, 208, 6, 3, "#1c3b38")
        p.rect(114, top + 126, max(6, 208 * (st["pct"] or 0)), 6, 3, AMBER)
    draw.drive_bays(p, 48, top, st["bays"])
    for i, line in enumerate(p.wrap(st["cap"], 340, 17)[:3]):
        p.text(48, top + 362 + 25 * i, line, 17, MUTED)
    icon, words = st["net"]
    p.icon(icon, 48, p.h - 58, 18, TEAL)
    p.text(75, p.h - 43, p.fit(words, 330, 16), 16, MUTED)


def _ring(p: Sheet, x: float, y: float, w: float, h: float, r: float, on: bool) -> None:
    """Where the next key goes."""
    if on:
        p.rect(x - 6, y - 6, w + 12, h + 12, r + 6, AMBER)
        p.rect(x - 3, y - 3, w + 6, h + 6, r + 3, GROUND)


def _radio(p: Sheet, x: float, y: float, on: bool, ground: str) -> None:
    p.rect(x, y, 24, 24, 12, TEAL if on else FAINT)
    p.rect(x + 2, y + 2, 20, 20, 10, ground)
    if on:
        p.rect(x + 6, y + 6, 12, 12, 6, TEAL)


def _langs(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    one = (w - 12) / 2
    for i, (code, name, on) in enumerate(b["items"]):
        left, top = x + (i % 2) * (one + 12), y + (i // 2) * 70
        _ring(p, left, top, one, 58, 16, focus == f"lang:{code}")
        fill = CHOSEN if on else CARD
        p.rect(left, top, one, 58, 16, fill, TEAL if on else LINE, 2)
        _radio(p, left + 20, top + 17, on, fill)
        p.text(left + 60, top + 36, name, 19, INK, 700)
    return y + (len(b["items"]) + 1) // 2 * 70 + 4


def _input(p: Sheet, x: float, y: float, w: float, on: bool) -> None:
    p.rect(x, y, w, 52, 13, SIDE, AMBER if on else EDGE, 2)


def _keyboard(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    p.rect(x, y, w, 116, 18, CARD, LINE, 1)
    one = (w - 60) / 2
    for i, (label, which) in enumerate(((b["label"], "keyboard"), (b["try"], "try"))):
        left = x + 21 + i * (one + 18)
        p.text(left, y + 34, p.fit(label, one, 16, 700), 16, INK, 700)
        _input(p, left, y + 46, one, focus == which)
        if which == "keyboard":
            p.text(left + 18, y + 79, p.fit(b["name"], one - 60, 19), 19)
            for turn, dx in (("back", 58), ("arrow", 32)):
                p.icon(turn, left + one - dx, y + 63, 18, FAINT)
        else:
            tried = b["tried"]
            while tried and p.width(tried, 19, 400, True) > one - 40:
                tried = tried[1:]
            end = p.text(left + 18, y + 79, tried, 19, INK, 400, True)
            if focus == "try":
                p.rect(end + 3, y + 60, 2, 24, 1, AMBER)
    return y + 134


def _phone(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    wide = p.scan(b["scan"], x, y, 118) + 20 if b["scan"] else 0.0
    left, room = x + wide, w - wide
    p.text(left, y + 18, p.fit(b["head"], room, 18, 700), 18, INK, 700)
    at, row = left, y + 43
    for words, kind in b["say"]:
        color = {"address": INK, "code": AMBER}.get(kind, MUTED)
        parts = [words] if kind else [f"{word} " for word in words.split(" ")]
        if not kind:
            parts[-1] = parts[-1][:-1]
        for part in parts:
            if at > left and at + p.width(part.rstrip(), 17, 700 if kind == "code" else 400, bool(kind)) > left + room:
                at, row = left, row + 23
            at = p.text(at, row, part, 17, color, 600 if kind == "code" else 400, bool(kind))
    for i, line in enumerate(p.wrap(b["note"], room, 15)[:3] if b["note"] else []):
        p.text(left, row + 24 + 19 * i, line, 15, MUTED)
    return y + 130


def _tag(p: Sheet, right: float, y: float, words: str, kind: str) -> float:
    w = p.width(words, 15, 700) + 22
    ground, ink = {"g": (TEAL, ON_TEAL), "a": (AMBER, ON_AMBER)}.get(kind, (KEY, INK))
    p.rect(right - w, y - 15, w, 30, 9, ground)
    p.text(right - w / 2, y + 5, words, 15, ink, 700, anchor="m")
    return w


def _disks(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    for r in b["rows"]:
        kind = r["kind"]
        ground = CHOSEN if kind == "sel" else CARD
        if kind == "dim":
            p.dashed(x + 1, y + 1, w - 2, 74, 16, DASH)
            p.icon("lock", x + 21, y + 27, 22, FAINT)
        else:
            _ring(p, x, y, w, 76, 16, focus == f"disk:{r['id']}")
            p.rect(x, y, w, 76, 16, ground, TEAL if kind == "sel" else LINE, 2)
            _radio(p, x + 20, y + 26, kind == "sel", ground)
        room = w - 60 - 34 - _tag(p, x + w - 20, y + 38, *r["tag"])
        p.text(x + 60, y + 33, p.fit(r["name"], room, 19, 700), 19, INK, 700)
        _spans(p, x + 60, y + 57, r["under"], room, 16, MUTED)
        y += 87
    for words, color in ((b["more"], INK), (b["say"], MUTED)):
        for line in p.wrap(words, w, 16)[:3] if words else []:
            p.text(x, y + 11, line, 16, color)
            y += 22
    return y + 5


def _switch(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    _ring(p, x, y, w, 74, 18, focus == b["id"])
    p.rect(x, y, w, 74, 18, CARD, LINE, 1)
    p.icon(b["icon"], x + 21, y + 25, 24, TEAL)
    room = w - 61 - 90
    p.text(x + 61, y + 32, p.fit(b["name"], room, 18, 700), 18, INK, 700)
    p.text(x + 61, y + 56, p.fit(b["under"], room, 16), 16, MUTED)
    p.rect(x + w - 73, y + 22, 52, 30, 15, TEAL if b["on"] else OFF)
    p.rect(x + w - (47 if b["on"] else 69), y + 26, 22, 22, 11, ON_TEAL if b["on"] else KNOB)
    return y + 88


def _fields(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    one = (w - 22) / 2
    for i, f in enumerate(b["items"]):
        left, on = x + i * (one + 22), focus == f["id"]
        p.text(left, y + 15, p.fit(f["label"], one, 16, 700), 16, INK, 700)
        _input(p, left, y + 26, one, on)
        end = p.width(f["end"], 15) + 34 if f["end"] else 18
        p.text(left + one - 18, y + 57, f["end"], 15, MUTED, anchor="r")
        room = one - 18 - end
        if f["secret"] and not f["shown"]:
            n = min(len(f["value"]), int(room / 15))
            for k in range(n):
                p.rect(left + 18 + 15 * k, y + 47, 10, 10, 5, INK)
            at = left + 18 + 15 * n
        else:
            said = f["value"]
            while said and p.width(said, 19, 400, f["secret"]) > room:
                said = said[1:]
            at = p.text(left + 18, y + 59, said, 19, INK, 400, f["secret"])
        if on:
            p.rect(at + 3, y + 40, 2, 24, 1, AMBER)
        words, kind = f["under"]
        dx = 0
        if kind and words:
            p.icon("check" if kind == "ok" else "warn", left, y + 86, 16, SOFT if kind == "ok" else WARN, 2.4)
            dx = 22
        for k, line in enumerate(p.wrap(words, one - dx, 16)[:2] if words else []):
            p.text(left + dx, y + 100 + 21 * k, line, 16, {"ok": SOFT, "warn": WARN}.get(kind, MUTED))
    return y + 124


def _note(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    lines = p.wrap(b["under"], w - 86, 16)
    high = 52 + 22 * len(lines)
    y += 14
    p.rect(x, y, w, high, 18, CARD, LINE, 1)
    p.icon(b["icon"], x + 21, y + 20, 24, TEAL)
    p.text(x + 61, y + 31, p.fit(b["name"], w - 86, 18, 700), 18, INK, 700)
    for i, line in enumerate(lines):
        p.text(x + 61, y + 56 + 22 * i, line, 16, MUTED)
    return y + high + 14


def _both(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    one, gone, kept = (w - 16) / 2, b["gone"], b["kept"]
    names = [
        p.wrap(gone["name"], one - 44, 19, 700)[:2],
        [p.wrap(under, one - 44, 16)[:2] for _name, under in kept["rows"]],
    ]
    say = p.wrap(gone["say"], one - 44, 17)[:3]
    left_high = 62 + 26 * len(names[0]) + 26 + 10 + 23 * len(say) + 12
    right_high = (
        58
        + sum(
            (24 if name else 0) + 21 * len(under) + 9 for (name, _u), under in zip(kept["rows"], names[1], strict=True)
        )
        + 10
    )
    high = max(170, left_high, right_high)
    p.rect(x, y, one, high, 18, CARD, AMBER, 2)
    p.text(x + 22, y + 39, p.fit(gone["head"], one - 44, 22, 800), 22, AMBER, 800)
    at = y + 72
    for line in names[0]:
        p.text(x + 22, at, line, 19, INK, 700)
        at += 26
    _spans(p, x + 22, at - 1, gone["under"], one - 44, 17, MUTED)
    for i, line in enumerate(say):
        p.text(x + 22, at + 33 + 23 * i, line, 17, MUTED)
    left = x + one + 16
    p.rect(left, y, one, high, 18, CARD, LINE, 1)
    p.text(left + 21, y + 39, p.fit(kept["head"], one - 44, 22, 800), 22, SOFT, 800)
    at = y + 70
    for (name, _under), lines in zip(kept["rows"], names[1], strict=True):
        if name:
            p.text(left + 21, at, p.fit(name, one - 44, 17, 700), 17, INK, 700)
            at += 22
        for line in lines:
            p.text(left + 21, at, line, 16, MUTED)
            at += 21
        at += 10
    return y + high + 16


def _gone(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    say = p.wrap(b["say"], w - 44, 17)[:2]
    high = 118 + 23 * len(say)
    p.rect(x, y, w, high, 18, CARD, AMBER, 2)
    p.text(x + 22, y + 39, p.fit(b["head"], w - 44, 22, 800), 22, AMBER, 800)
    p.text(x + 22, y + 71, p.fit(b["name"], w - 44, 19, 700), 19, INK, 700)
    _spans(p, x + 22, y + 96, b["under"], w - 44, 17, MUTED)
    for i, line in enumerate(say):
        p.text(x + 22, y + 122 + 23 * i, line, 17, MUTED)
    return y + high + 14


def _summary(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:
    p.rect(x, y, w, 49 * len(b["rows"]) + 8, 18, CARD, LINE, 1)
    end = p.width(b["change"], 17, 700)
    for i, (which, name, value) in enumerate(b["rows"]):
        top = y + 4 + 49 * i
        if i:
            p.rect(x + 21, top, w - 42, 1, 0, LINE)
        p.text(x + 21, top + 31, p.fit(name, 215, 17), 17, MUTED)
        p.text(x + 250, top + 31, p.fit(value, w - 292 - end, 17), 17)
        if focus == f"change:{which}":
            p.rect(x + w - 33 - end, top + 7, end + 24, 35, 10, AMBER)
            p.rect(x + w - 31 - end, top + 9, end + 20, 31, 8, CARD)
        p.text(x + w - 21, top + 31, b["change"], 17, SOFT, 700, anchor="r")
    return y + 49 * len(b["rows"]) + 24


def _say(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    for i, line in enumerate(p.wrap(b["words"], w, 16)[:3]):
        p.text(x, y + 14 + 22 * i, line, 16, MUTED)
        y += 0
    return y + 60


def _wait(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    p.rect(x, y, w, 68, 16, CARD, LINE, 2)
    p.icon("clock", x + 21, y + 22, 24, AMBER, 2.4)
    p.text(x + 60, y + 40, p.fit(b["words"], w - 80, 18), 18)
    return y + 84


def _bar(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    p.rect(x, y + 6, w, 22, 11, SIDE)
    p.rect(x, y + 6, max(22, w * b["share"]), 22, 11, TEAL)
    return y + 58


def _steps(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    for kind, words in b["rows"]:
        icon, color, ink = {
            "done": ("check", SOFT, MUTED),
            "now": ("down", AMBER, INK),
            "here": ("arrow", AMBER, INK),
        }.get(kind, ("clock", EDGE, FAINT))
        p.icon(icon, x, y + 2, 24, color, 2.4)
        p.text(x + 40, y + 21, p.fit(words, w - 40, 20), 20, ink)
        y += 47
    return y + 8


def _open(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    then = p.wrap(b["then"], w - 250 if b["scan"] else w - 54, 17)[:2]
    y += 12
    p.rect(x, y, w, 224, 18, CARD, LINE, 1)
    left = x + 27
    if b["scan"]:
        left += p.scan(b["scan"], left, y + 27, 170) + 28
    room = x + w - 24 - left
    p.text(left, y + 58, p.fit(b["lead"], room, 17), 17, MUTED)
    size = 36
    while size > 18 and p.width(b["name"], size, 800) > room:
        size -= 1
    p.text(left, y + 100, p.fit(b["name"], room, size, 800), size, INK, 800)
    if b["or"]:
        p.text(left, y + 129, b["or"], 17, INK, 400, True)
    for i, line in enumerate(then):
        p.text(left, y + 160 + 24 * i, line, 17, MUTED)
    return y + 240


def _warned(p: Sheet, x: float, y: float, w: float, b: dict[str, Any], focus: str) -> float:  # noqa: ARG001
    rows = p.wrap(b["head"], w - 90, 19, 700)
    say = p.wrap(b["say"], w - 90, 17) if b["say"] else []
    high = 36 + 26 * len(rows) + (52 if b["name"] else 0) + (10 + 24 * len(say) if say else 0)
    p.rect(x, y, w, high, 18, CARD, AMBER, 2)
    p.icon("warn", x + 21, y + 21, 26, AMBER, 2.4)
    at = y + 41
    for line in rows:
        p.text(x + 64, at, line, 19, INK, 700)
        at += 26
    if b["name"]:
        p.text(x + 64, at, p.fit(b["name"], w - 90, 18), 18)
        _spans(p, x + 64, at + 25, b["under"], w - 90, 16, MUTED)
        at += 52
    for i, line in enumerate(say):
        p.text(x + 64, at + 8 + 24 * i, line, 17, AMBER)
    return y + high + 14


BLOCKS = {"langs": _langs, "keyboard": _keyboard, "phone": _phone, "disks": _disks, "switch": _switch, "fields": _fields,
          "note": _note, "both": _both, "gone": _gone, "summary": _summary, "say": _say, "wait": _wait, "bar": _bar, "steps": _steps,
          "open": _open, "warned": _warned}  # fmt: skip


def _button(p: Sheet, right: float, words: str, kind: str, on: bool, icon: str = "") -> float:
    """A button that ends at `right`; where the one before it ends."""
    w, y = p.width(words, 18, 700) + 52 + (30 if icon else 0), p.h - 92
    left = right - w
    _ring(p, left, y, w, 52, 14, on)
    ground, edge, ink = {
        "pri": (TEAL, TEAL, ON_TEAL),
        "dng": (AMBER, AMBER, ON_AMBER),
        "no": (GROUND, LINE, FAINT),
    }.get(kind, (GROUND, EDGE, INK))
    p.rect(left, y, w, 52, 14, ground, edge, 2)
    p.text(left + 26, y + 32, words, 18, ink, 700)
    if icon:
        p.icon(icon, left + w - 48, y + 16, 20, ink)
    return left - 20


def picture(st: dict[str, Any], w: int, h: int, pen: type[Sheet] = Sheet) -> Image.Image:
    return sheet(st, w, h, pen).im


def sheet(st: dict[str, Any], w: int, h: int, pen: type[Sheet] = Sheet) -> Sheet:
    p = pen(w, h)
    x, y, right = (40, 76, p.w - 40) if p.small else (490, 56, p.w - 64)
    if p.small:
        p.pic("lockup", 40, 24, 120)
    else:
        _side(p, st)
    if st["step"]:
        for i in range(4):
            wide = 54 if not p.small else 30
            left = x + i * (wide + 8) if not p.small else right - (4 - i) * (wide + 8) + 8
            p.rect(
                left,
                y if not p.small else 38,
                wide,
                6,
                3,
                TEAL if i + 1 < st["step"] else AMBER if i + 1 == st["step"] else KEY,
            )
    y += 32 if st["step"] and not p.small else 0
    size = 40
    while size > 26 and p.width(st["head"], size, 800) > right - x:
        size -= 1
    p.text(x, y + 36, p.fit(st["head"], right - x, size, 800), size, INK, 800)
    y += 46
    for line in p.wrap(st["sub"], min(right - x, 690), 19)[:3] if st["sub"] else []:
        p.text(x, y + 26, line, 19, MUTED)
        y += 27
    y += 22 if st["sub"] else 26
    for b in st["blocks"]:
        y = BLOCKS[b["is"]](p, x, y, right - x, b, st["focus"])
    p.end = y
    at = right
    if st["next"]:
        words, kind = st["next"]
        at = _button(
            p, right, words, kind, st["focus"] == "next", "arrow" if kind in ("pri", "no") and st["step"] else ""
        )
    if st.get("other"):
        at = _button(p, at, st["other"][1], "", st["focus"] == st["other"][0])
    if st["back"]:
        wide = p.width(st["back"], 18, 700) + 50
        _ring(p, x, p.h - 92, wide, 52, 14, st["focus"] == "back")
        p.icon("back", x + 10, p.h - 76, 20, MUTED)
        x = p.text(x + 40, p.h - 60, st["back"], 18, MUTED, 700) + 24
    if at - x - 10 > p.width(st["keys"], 15):
        p.text(x, p.h - 60, st["keys"], 15, FAINT)
    return p
