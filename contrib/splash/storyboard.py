# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The approved storyboard drawings (startup and shutdown) as SVG, and the shapes the
animation is built from. Pure standard library; build.py does the rendering.

Provenance (see PROVENANCE.md): the body of Kib below comes from Kiboto's mark,
docs/img/kiboto-mark.svg. Limbs, nightcap, extra expressions and the room are new.
"""

from __future__ import annotations

BG = "#0a1113"
TEAL, TEAL_DARK, SCREEN, EYE = "#33cdb8", "#1f9a8a", "#0a1113", "#6ff0da"
AMBER = "#f6b44c"
WOOD, WOOD_DARK, WOOD_LIGHT = "#8d5a31", "#5c3719", "#b47a45"
CREAM, CREAM_SHADE = "#f3e4c0", "#d8c397"
FLAP_TOP, FLAP_BOTTOM = "#33261d", "#281d16"
ORANGE, RUST, MUSTARD = "#e2762f", "#a8461f", "#d9a02b"
FLOOR_Y = 157

# Mark geometry from Kiboto's docs/img/kiboto-mark.svg (52x52 units, x/y 6..58).
BODY = (
    "M19 6H45A13 13 0 0 1 58 19V37.5A2.5 2.5 0 0 1 55.5 40H8.5A2.5 2.5 0 0 1 6 37.5V19A13 13 0 0 1 19 6Z"
    "M8.5 42.5H55.5A2.5 2.5 0 0 1 58 45V45A13 13 0 0 1 45 58H19A13 13 0 0 1 6 45V45A2.5 2.5 0 0 1 8.5 42.5Z"
)
SCALE = 1.7


def path(d: str, fill: str = "none", stroke: str = "none", width: float = 0, extra: str = "") -> str:
    return (
        f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
        f'stroke-linecap="round" stroke-linejoin="round" {extra}/>'
    )


def rect(x, y, w, h, rx, fill, extra: str = "") -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" {extra}/>'


def circle(cx, cy, r, fill, extra: str = "") -> str:
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" {extra}/>'


def group(content: str, transform: str = "", extra: str = "") -> str:
    return f'<g transform="{transform}" {extra}>{content}</g>'


# ---------------------------------------------------------------- Kib


def face(mood: str, look: float = 0) -> str:
    def both(shape) -> str:
        return shape(24.75) + shape(39.25)

    if mood == "asleep":
        return both(lambda x: path(f"M{x - 4} 23Q{x} 27.4 {x + 4} 23", stroke=EYE, width=2.4))
    if mood == "half":
        eyes = both(lambda x: rect(x - 3.25 + look, 22.4, 6.5, 5.6, 2.6, EYE))
        return eyes
    if mood == "open":
        return both(lambda x: rect(x - 3.5 + look, 16.8, 7, 12.4, 3.5, EYE))
    if mood == "happy":
        return both(lambda x: path(f"M{x - 4.3} 25.5Q{x} 16.5 {x + 4.3} 25.5", stroke=EYE, width=3.2))
    if mood == "yawn":
        eyes = path("M20.5 18L26.5 20L20.5 22M43.5 18L37.5 20L43.5 22", stroke=EYE, width=2.1)
        mouth = f'<ellipse cx="32" cy="27.2" rx="4.6" ry="5.1" fill="#12332f" stroke="{EYE}" stroke-width="1.8"/>'
        return eyes + mouth
    raise ValueError(mood)


def nightcap() -> str:
    cone = "M50 9C48 -6 32 -13 18 -10C3 -6 -8 3 -11 18L-3 20C-2 11 4 5 14 4C12 5.500 11 7 11 9Z"
    return (
        path(cone, ORANGE)
        + path("M39 -7C35 -3 33 2 33 8M18 -8C17 -4 17 0 18 3", stroke=CREAM, width=3.4)
        + rect(10.500, 4.800, 43, 7, 3.500, CREAM)
        + circle(-7, 22, 5.500, CREAM)
    )


def arm(pose: str, side: str) -> str:
    shapes = {
        "down": "M7 30C1 32 -1 38 0 44",
        "up": "M7 27C-1 25 -6 18 -6 8",
        "wave": "M7 30C0 29 -5 23 -4 15",
        "back": "M7 30C0 31 -5 35 -7 40",
        "forward": "M7 30C2 34 3 41 8 44",
    }
    body = path(shapes[pose], stroke=TEAL_DARK, width=6.5)
    return body if side == "left" else group(body, "translate(64 0) scale(-1 1)")


def slipper(x: float, y: float, facing: int = 1, tilt: float = 0) -> str:
    """A chunky slipper in Kib units; (x, y) is the middle of the sole."""
    shape = (
        path("M-10 0C-11 -5.500 -7 -9 -1 -8C5 -9.500 12 -6 12 -1.500Q12 0 10 0Z", RUST)
        + path("M-8 -6.500Q-4 -10.500 0 -8Q3 -10 5 -7", stroke=CREAM, width=3.2)
        + circle(8.500, -5.500, 2.4, CREAM)
    )
    return group(shape, f"translate({x} {y}) rotate({tilt}) scale({facing} 1)")


def kib(
    cx: float,
    cy: float,
    mood: str,
    *,
    angle: float = 0,
    look: float = 0,
    arms: tuple[str, str] | None = ("down", "down"),
    legs: str = "stand",
    slippers: bool = False,
    facing: int = 1,
    led: str = AMBER,
) -> str:
    """Kib centred on (cx, cy): the mark, a nightcap, stubby arms, legs and feet."""
    parts = []
    if legs != "none":
        feet = {
            "stand": ((19, 66, 0), (45, 66, 0)),
            "walk": ((14, 63, 18), (48, 66, -6)),
            "climb": ((6, 58, -24), (44, 69, 8)),
            "sit": ((39, 70, 0), (63, 70, 0)),
        }[legs]
        for (fx, fy, tilt), hip in zip(feet, (23, 41), strict=True):
            knee = f"L{fx - 3} {fy - 13}" if legs == "sit" else ""
            parts.append(path(f"M{hip} 55{knee}L{fx} {fy - 3}", stroke=TEAL_DARK, width=8))
            if slippers:
                parts.append(slipper(fx, fy + 3, facing, tilt))
            else:
                parts.append(f'<ellipse cx="{fx + 2 * facing}" cy="{fy}" rx="8" ry="4.200" fill="{TEAL_DARK}"/>')
    sides = list(zip(arms or (), ("left", "right"), strict=False))
    parts += [arm(pose, side) for pose, side in sides if pose != "up"]
    parts.append(path(BODY, TEAL))
    parts.append(rect(12.500, 13, 39, 20.500, 6.500, SCREEN))
    parts.append(face(mood, look))
    parts.append(circle(49.250, 50.250, 3.200, led))
    parts.append(nightcap())
    parts += [arm(pose, side) for pose, side in sides if pose == "up"]
    return group("".join(parts), f"translate({cx} {cy}) rotate({angle}) scale({SCALE}) translate(-32 -32)")


# ---------------------------------------------------------------- Room


def bed_back() -> str:
    return (
        rect(12, 60, 18, 97, 6, WOOD)
        + rect(16, 66, 5, 82, 2.500, WOOD_LIGHT)
        + circle(21, 57, 8, WOOD_LIGHT)
        + rect(26, 125, 236, 15, 7, CREAM_SHADE)
        + rect(24, 137, 242, 10, 3, WOOD)
        + rect(246, 144, 9, 13, 2, WOOD_DARK)
    )


def pillow() -> str:
    return group(
        path(
            "M-38 -22Q-42 -34 -28 -31Q0 -37 30 -31Q43 -34 40 -20Q46 0 40 21Q43 34 28 30Q0 36 -29 30Q-43 33 -39 19Q-45 0 -38 -22Z",
            CREAM,
        )
        + path("M-28 -22Q-33 0 -28 20", stroke=CREAM_SHADE, width=3),
        "translate(70 97) rotate(-20)",
    )


def footboard() -> str:
    return rect(258, 98, 14, 59, 5, WOOD) + circle(265, 96, 6.500, WOOD_LIGHT)


def blanket(top: float, left: float = 66, fold: bool = True) -> str:
    shape = (
        f"M{left} {top + 8}C{left + 24} {top - 4} {left + 64} {top - 1} {left + 100} {top + 6}"
        f"C{left + 140} {top + 14} 224 {top + 4} 258 {top + 15}Q264 {top + 18} 263 142H{left + 4}Q{left - 3} 142 {left - 2} 134Z"
    )
    clip = f"blanket-{int(top)}-{int(left)}"
    stripes = "".join(
        path(f"M{x} {top - 8}L{x - 14} 146", stroke=RUST, width=9)
        + path(f"M{x + 13} {top - 8}L{x - 1} 146", stroke=ORANGE, width=4)
        for x in range(int(left) + 30, 290, 46)
    )
    out = f'<clipPath id="{clip}"><path d="{shape}"/></clipPath>'
    out += path(shape, MUSTARD) + group(stripes, extra=f'clip-path="url(#{clip})"')
    if fold:
        out += path(
            f"M{left + 2} {top + 9}C{left + 26} {top - 2} {left + 64} {top + 1} {left + 100} {top + 8}"
            f"C{left + 140} {top + 16} 222 {top + 6} 256 {top + 16}",
            stroke=CREAM, width=7,
        )  # fmt: skip
    return out


def zees(items: list[tuple[float, float, float]]) -> str:
    return "".join(
        path(
            f"M{x} {y}H{x + s}L{x} {y + s}H{x + s}",
            stroke=CREAM,
            width=round(max(2.6, s * 0.2), 1),
        )
        for x, y, s in items
    )


def motion(lines: str) -> str:
    return path(lines, stroke="#5f7377", width=3)


# ---------------------------------------------------------------- Flip clock

DIGITS = {
    "0": "M18 0C6 0 1 11 1 30S6 60 18 60S35 49 35 30S30 0 18 0Z",
    "1": "M8 12L22 0V60",
    "2": "M2 15C3 5 10 0 18 0C28 0 35 6 35 16C35 24 29 30 20 38L2 60H36",
    "3": "M3 9C6 3 11 0 18 0C28 0 34 6 34 15C34 24 27 29 15 29C28 29 36 35 36 44C36 54 28 60 18 60C10 60 4 56 1 50",
    "4": "M27 60V0L1 42H37",
    "5": "M32 0H6L3 29C7 25 12 23 18 23C29 23 36 31 36 41C36 52 28 60 17 60C10 60 4 57 1 51",
}
FX, FY, FW, FH = 480, 48, 92, 88  # the big flap
MID = FY + FH / 2


def glyph(char: str, cx: float, cy: float, scale: float, width: float = 10.5) -> str:
    if char == "-":
        return rect(cx - 20, cy - 13, 40, 9, 4.500, CREAM)
    return group(
        path(DIGITS[char], stroke=CREAM, width=width),
        f"translate({cx} {cy}) scale({scale}) translate(-18 -30)",
    )


def flap(char: str, x: float, y: float, w: float, h: float, scale: float, key: str) -> str:
    cx, cy = x + w / 2, y + h / 2
    return (
        rect(x, y, w, h, 7, FLAP_TOP)
        + path(
            f"M{x} {cy}H{x + w}V{y + h - 7}Q{x + w} {y + h} {x + w - 7} {y + h}H{x + 7}Q{x} {y + h} {x} {y + h - 7}Z",
            FLAP_BOTTOM,
        )
        + glyph(char, cx, cy, scale)
        + rect(x, cy - 0.9, w, 1.8, 0, "#0d0907")
        + (
            rect(x - 2, cy - 5, 4, 10, 1.500, CREAM_SHADE) + rect(x + w - 2, cy - 5, 4, 10, 1.500, CREAM_SHADE)
            if w > 40
            else ""
        )
    )


def flipping(old: str, new: str) -> str:
    """The big flap part-way through falling from `old` to `new`."""
    cx = FX + FW / 2
    clips = (
        f'<clipPath id="top"><rect x="{FX}" y="{FY}" width="{FW}" height="{FH / 2}"/></clipPath>'
        f'<clipPath id="low"><rect x="{FX}" y="{MID}" width="{FW}" height="{FH / 2}"/></clipPath>'
    )
    behind = group(flap(new, FX, FY, FW, FH, 1.0, "new"), extra='clip-path="url(#top)"')
    below = group(flap(old, FX, FY, FW, FH, 1.0, "old"), extra='clip-path="url(#low)"')
    lean = MID - FH * 0.115
    leaf = f"M{FX} {MID}L{FX - 5} {lean}H{FX + FW + 5}L{FX + FW} {MID}Z"
    falling = (
        f'<clipPath id="leaf"><path d="{leaf}"/></clipPath>'
        + path(leaf, "#5a4331")
        + group(
            group(glyph(old, cx, MID, 1.0), f"translate(0 {MID}) scale(1 0.230) translate(0 {-MID})"),
            extra='clip-path="url(#leaf)"',
        )
    )
    edge = path(f"M{FX - 4} {lean}H{FX + FW + 4}", stroke=CREAM, width=2.4)
    blur = motion(f"M{cx - 62} 44L{cx - 56} 52M{cx + 62} 44L{cx + 56} 52")
    return clips + behind + below + falling + edge + blur


def clock_case(inner: str, alarm_light: bool = False) -> str:
    grain = path(
        "M448 41C500 36 560 45 618 39M446 143C490 148 570 138 620 145M449 62C453 82 446 112 450 132",
        stroke=WOOD_DARK, width=1.6,
    )  # fmt: skip
    return (
        path("M462 148L455 157M606 148L613 157", stroke="#c9973f", width=6)
        + rect(440, 32, 188, 120, 22, WOOD)
        + rect(445, 36, 178, 6, 3, WOOD_LIGHT)
        + grain
        + rect(464, 40, 124, 104, 13, CREAM)
        + rect(472, 44, 108, 96, 9, "#17100c")
        + inner
        + circle(607, 68, 9.500, CREAM)
        + path("M607 68L612 62", stroke=WOOD_DARK, width=2.6)
        + circle(607, 99, 9.500, CREAM)
        + path("M607 99L600 96", stroke=WOOD_DARK, width=2.6)
        + circle(607, 127, 4, AMBER if alarm_light else "#4a2f17")
    )


def clock(char: str) -> str:
    return clock_case(flap(char, FX, FY, FW, FH, 1.0, "big"))


def clock_flip(old: str, new: str) -> str:
    return clock_case(flipping(old, new))


# ---------------------------------------------------------------- Desk and computer


def chair() -> str:
    return (
        rect(352, 68, 12, 89, 6, WOOD)
        + circle(358, 68, 8, WOOD_LIGHT)
        + rect(352, 134, 80, 9, 4, WOOD)
        + rect(420, 141, 8, 16, 2, WOOD_DARK)
    )


def desk(screen_on: bool = True) -> str:
    """A small wooden desk with a chunky 1970s-style computer."""
    top = (
        rect(492, 115, 8, 42, 2, WOOD_DARK)
        + rect(574, 119, 48, 30, 4, WOOD_DARK)
        + circle(598, 133, 3.200, CREAM_SHADE)
        + rect(614, 146, 8, 11, 2, WOOD_DARK)
        + rect(456, 111, 176, 10, 4, WOOD)
        + rect(461, 112.500, 166, 2.500, 1.200, WOOD_LIGHT)
    )
    monitor = (
        rect(547, 101, 42, 11, 3, CREAM_SHADE)
        + rect(524, 40, 92, 66, 12, CREAM)
        + rect(532, 47, 68, 50, 8, "#12332f" if screen_on else "#100d0a")
        + path("M607 56V70", stroke=CREAM_SHADE, width=3)
        + circle(608, 91, 3.200, AMBER)
    )
    if screen_on:
        monitor += path("M541 58H570M541 68H588M549 78H576M541 88H556", stroke=EYE, width=3.600) + rect(
            562, 84.500, 7, 7, 1.500, EYE
        )
    keyboard = path("M470 104H516L521 111H465Z", CREAM, CREAM, 2) + path(
        "M475 106.500H512", stroke=WOOD_DARK, width=2, extra='stroke-dasharray="3 4"'
    )
    return top + monitor + keyboard


def typing_arms() -> str:
    """Both of Kib's arms reaching from the chair to the keyboard (canvas coordinates)."""
    arms = path("M446 90Q456 106 479 105", stroke=TEAL_DARK, width=10) + path(
        "M446 108Q468 118 500 107", stroke=TEAL_DARK, width=10
    )
    return arms + circle(481, 105, 6.500, TEAL_DARK) + circle(501, 106, 6.500, TEAL_DARK)


SEAT_X, SEAT_Y = 414, 91  # Kib's centre when sitting on the chair


# ---------------------------------------------------------------- Scenes


def scene(content: str, dim: float = 0, over: str = "") -> str:
    shade = rect(0, 0, 640, 172, 0, "#000000", f'opacity="{dim}"') if dim else ""
    floor = path(f"M8 {FLOOR_Y + 1}H632", stroke="#233033", width=2)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="172" viewBox="0 0 640 172">'
        f'<rect width="640" height="172" fill="{BG}"/>{floor}{content}{shade}{over}</svg>'
    )


def in_bed(mood: str, *, top: float = 105, angle: float = -17, **kw) -> str:
    kw.setdefault("arms", None)
    return bed_back() + pillow() + kib(120, 91, mood, angle=angle, legs="none", **kw) + blanket(top) + footboard()


def empty_bed() -> str:
    return bed_back() + pillow() + blanket(121, 112, fold=True) + footboard()


STAND_Y = 100  # Kib's centre when its feet are on the floor

STARTUP = [
    (
        "start-1-asleep",
        "1. Asleep",
        "Opening picture. The clock waits with a dash.",
        scene(
            in_bed("asleep", led="#7a6030") + clock("-"),
            dim=0.28,
            over=zees([(176, 61, 10), (199, 39, 15), (229, 13, 20)]),
        ),
    ),
    (
        "start-2-yawn",
        "2. Wake and yawn",
        "Kib sits up and stretches.",
        scene(
            bed_back()
            + pillow()
            + kib(134, 83, "yawn", legs="none", arms=("up", "up"))
            + blanket(112)
            + footboard()
            + clock("-")
        ),
    ),
    (
        "start-3-slippers",
        "3. Slippers on",
        "Kib hops out of bed.",
        scene(
            empty_bed()
            + kib(340, STAND_Y - 6, "half", legs="walk", slippers=True, arms=("wave", "down"))
            + motion("M296 136L286 128M292 152H278")
            + clock("-")
        ),
    ),
    (
        "start-4-waiting",
        "4. Waiting",
        "Repeats until ready: glance, blink, foot tap.",
        scene(empty_bed() + kib(366, STAND_Y, "open", look=4.2, slippers=True) + clock("-")),
    ),
    (
        "start-5-five",
        "5. Dashboard ready: 5",
        "The countdown begins.",
        scene(empty_bed() + kib(366, STAND_Y, "open", look=4.2, slippers=True) + clock("5")),
    ),
    (
        "start-6-flip",
        "6. Flip",
        "Each number falls like a real flip clock (4 becoming 3).",
        scene(
            empty_bed()
            + kib(366, STAND_Y, "open", look=4.2, slippers=True, arms=("down", "wave"))
            + clock_flip("4", "3")
        ),
    ),
    (
        "start-7-zero",
        "7. Zero",
        "Kib cheers, then the real Kiboto dashboard appears.",
        scene(
            empty_bed()
            + kib(358, STAND_Y - 7, "happy", slippers=True, arms=("up", "up"))
            + motion("M298 48L286 40M296 68H281M418 44L429 35")
            + clock("0")
        ),
    ),
]

KICKED = group(slipper(0, 0, -1, -14), f"translate(292 153) scale({SCALE})") + group(
    slipper(0, 0, 1, 24), f"translate(326 148) scale({SCALE})"
)

ZEES = [(176, 61, 10), (199, 39, 15), (229, 13, 20)]

SHUTDOWN = [
    (
        "stop-1-working",
        "1. Working late",
        "Kib types at the computer.",
        scene(
            empty_bed()
            + chair()
            + desk()
            + kib(SEAT_X, SEAT_Y, "open", look=4.2, legs="sit", slippers=True, arms=None)
            + typing_arms()
        ),
    ),
    (
        "stop-2-yawn",
        "2. Big yawn",
        "Time to stop.",
        scene(
            empty_bed() + chair() + desk() + kib(SEAT_X, SEAT_Y, "yawn", legs="sit", slippers=True, arms=("up", "up"))
        ),
    ),
    (
        "stop-3-stand",
        "3. Stand up",
        "Kib leaves the chair. The screen switches off.",
        scene(
            empty_bed()
            + chair()
            + desk(screen_on=False)
            + kib(326, STAND_Y - 6, "half", look=-4, slippers=True, facing=-1, arms=("down", "back"))
            + motion("M388 122V104M404 118V108")
        ),
    ),
    (
        "stop-4-shuffle",
        "4. Shuffle to bed",
        "A sleepy walk from right to left.",
        scene(
            empty_bed()
            + chair()
            + desk(screen_on=False)
            + kib(
                300,
                STAND_Y - 2,
                "half",
                look=-4,
                angle=-5,
                legs="walk",
                slippers=True,
                facing=-1,
                arms=("forward", "back"),
            )
            + motion("M370 98H390M372 112H398")
        ),
    ),
    (
        "stop-5-climb",
        "5. Climb in",
        "Slippers kicked off, up onto the bed.",
        scene(
            empty_bed()
            + chair()
            + desk(screen_on=False)
            + kib(204, 82, "half", look=-4, angle=-18, legs="climb", arms=("forward", "back"), facing=-1)
            + KICKED
            + motion("M278 134L271 126M342 126L348 119")
        ),
    ),
    (
        "stop-6-blanket",
        "6. Blanket up",
        "Kib pulls it up. Eyes grow heavy.",
        scene(
            in_bed("half", top=108, angle=-11)
            + "".join(
                circle(x, y, 7, TEAL_DARK, f'stroke="{BG}" stroke-width="1.500"') for x, y in ((90, 108), (162, 115))
            )
            + KICKED
            + chair()
            + desk(screen_on=False),
            dim=0.12,
        ),
    ),
    (
        "stop-7-asleep",
        "7. Goodnight",
        "The scene dims and three Zs float up.",
        scene(
            in_bed("asleep", led="#7a6030") + KICKED + chair() + desk(screen_on=False),
            dim=0.38,
            over=zees(ZEES),
        ),
    ),
]
