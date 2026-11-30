# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The posable scene: Kib, bed, blanket, flip clock and computer, as SVG.

Shapes come from storyboard.py (the approved designs). This file adds the parts that
need to move continuously. A pose is a plain dict, see KIB below.
"""

from __future__ import annotations

from . import storyboard as sb
from .storyboard import circle, group, path, rect


def mirror(arm: tuple) -> tuple:
    return tuple(64 - v if i % 2 == 0 else v for i, v in enumerate(arm))


# Arms as one cubic curve each: start, control, control, end (Kib units). Left-hand versions.
ARM_DOWN = (7, 30, 1, 32, -1, 38, 0, 44)
ARM_UP = (7, 27, -1, 25, -6, 18, -6, 8)
ARM_WAVE = (7, 30, 0, 29, -5, 23, -4, 15)
ARM_BACK = (7, 30, 0, 31, -5, 35, -7, 40)
ARM_FORWARD = (7, 30, 2, 34, 3, 41, 8, 44)
ARM_TUCK = (14, 30, 14, 30, 14, 30, 14, 30)  # hidden behind the body
# Both arms reaching right, to the keyboard (not mirrored).
TYPE_FAR = (50.8, 31.4, 54.7, 37.7, 61.2, 40.6, 70.2, 40.2)
TYPE_NEAR = (50.8, 42.0, 59.5, 45.9, 70.1, 45.7, 82.6, 41.4)

# Feet as (x, y, tilt).
FEET = {
    "stand": ((19, 66, 0), (45, 66, 0)),
    "walk": ((14, 63, 18), (48, 66, -6)),
    "climb": ((6, 58, -24), (44, 69, 8)),
    "sit": ((39, 70, 0), (63, 70, 0)),
    "tuck": ((24, 50, 0), (40, 50, 0)),  # hidden behind the body
}

KIB = dict(
    x=366.0, y=100.0, angle=0.0, sx=1.0, sy=1.0, cap=0.0,
    face="eyes", open=1.0, mouth=0.0, look=0.0,
    arm_l=ARM_DOWN, arm_r=mirror(ARM_DOWN), hand=0.0, arm_w=6.5, front_l=False, front_r=False,
    foot_l=FEET["stand"][0], foot_r=FEET["stand"][1], knee=0.0, slippers=True, facing=1,
    lit=1.0,
)  # fmt: skip


def lerp(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


def mix(a: str, b: str, p: float) -> str:
    pairs = zip((int(a[i : i + 2], 16) for i in (1, 3, 5)), (int(b[i : i + 2], 16) for i in (1, 3, 5)), strict=True)
    return "#" + "".join(f"{round(lerp(x, y, max(0, min(1, p)))):02x}" for x, y in pairs)


def face(k: dict) -> str:
    if k["face"] in ("asleep", "happy"):
        return sb.face(k["face"])
    if k["face"] == "yawn":
        m = max(0.12, k["mouth"])
        eyes = path("M20.5 18L26.5 20L20.5 22M43.5 18L37.5 20L43.5 22", stroke=sb.EYE, width=2.1)
        return eyes + (
            f'<ellipse cx="32" cy="27.2" rx="{4.6 * m:.2f}" ry="{5.1 * m:.2f}" fill="#12332f" '
            f'stroke="{sb.EYE}" stroke-width="1.8"/>'
        )
    o = max(0.0, min(1.0, k["open"]))
    if o <= 0.4:
        height, width, centre = lerp(1.6, 5.6, o / 0.4), 6.5, 25.2
    else:
        p = (o - 0.4) / 0.6
        height, width, centre = lerp(5.6, 12.4, p), lerp(6.5, 7, p), lerp(25.2, 23.0, p)
    return "".join(
        rect(
            round(x - width / 2 + k["look"], 3),
            round(centre - height / 2, 3),
            round(width, 3),
            round(height, 3),
            round(min(width / 2, height / 2, 3.5), 3),
            sb.EYE,
        )  # fmt: skip
        for x in (24.75, 39.25)
    )


def _arm(points: tuple, width: float, hand: float) -> str:
    a = [round(v, 3) for v in points]
    out = path(f"M{a[0]} {a[1]}C{a[2]} {a[3]} {a[4]} {a[5]} {a[6]} {a[7]}", stroke=sb.TEAL_DARK, width=round(width, 3))
    if hand > 0.2:
        out += circle(a[6] + 1, a[7], round(hand, 3), sb.TEAL_DARK)
    return out


def kib(k: dict) -> str:
    parts = []
    for foot, hip in ((k["foot_l"], 23), (k["foot_r"], 41)):
        fx, fy, tilt = (round(v, 3) for v in foot)
        if fy <= 50.05 and not k["slippers"]:  # fully tucked away behind the body
            continue
        mid_x, mid_y = (hip + fx) / 2, (55 + fy - 3) / 2
        knee_x = round(lerp(mid_x, fx - 3, k["knee"]), 3)
        knee_y = round(lerp(mid_y, fy - 13, k["knee"]), 3)
        knee = f"L{knee_x} {knee_y}" if k["knee"] > 0.001 else ""  # a straight leg has no joint
        parts.append(path(f"M{hip} 55{knee}L{fx} {fy - 3}", stroke=sb.TEAL_DARK, width=8))
        if k["slippers"]:
            parts.append(sb.slipper(fx, fy + 3, k["facing"], tilt))
        else:
            parts.append(f'<ellipse cx="{fx + 2 * k["facing"]}" cy="{fy}" rx="8" ry="4.2" fill="{sb.TEAL_DARK}"/>')
    arms = [
        (a, front)
        for a, front in ((k["arm_l"], k["front_l"]), (k["arm_r"], k["front_r"]))
        if max(a[0::2]) - min(a[0::2]) > 0.05 or max(a[1::2]) - min(a[1::2]) > 0.05  # skip a tucked arm
    ]
    parts += [_arm(a, k["arm_w"], k["hand"]) for a, front in arms if not front]
    parts.append(path(sb.BODY, sb.TEAL))
    parts.append(rect(12.5, 13, 39, 20.5, 6.5, sb.SCREEN))
    parts.append(face(k))
    parts.append(circle(49.25, 50.25, 3.2, mix("#7a6030", sb.AMBER, k["lit"])))
    parts.append(group(sb.nightcap(), f"rotate({k['cap']:.3f} 32 8)"))
    parts += [_arm(a, k["arm_w"], k["hand"]) for a, front in arms if front]
    transform = (
        f"translate({k['x']:.3f} {k['y']:.3f}) rotate({k['angle']:.3f}) scale({sb.SCALE}) translate(-32 -32) "
        f"translate(32 69) scale({k['sx']:.4f} {k['sy']:.4f}) translate(-32 -69)"
    )
    return group("".join(parts), transform)


def floor_slipper(x: float, y: float, facing: int = 1, tilt: float = 0.0) -> str:
    """A slipper lying in the room (canvas coordinates)."""
    return group(sb.slipper(0, 0, facing, round(tilt, 3)), f"translate({x:.3f} {y:.3f}) scale({sb.SCALE})")


def blanket(top: float, left: float, key: str = "blanket") -> str:
    """storyboard.blanket, accepting in-between positions."""
    t, x0 = round(top, 3), round(left, 3)
    shape = (
        f"M{x0} {t + 8}C{x0 + 24} {t - 4} {x0 + 64} {t - 1} {x0 + 100} {t + 6}"
        f"C{x0 + 140} {t + 14} 224 {t + 4} 258 {t + 15}Q264 {t + 18} 263 142H{x0 + 4}Q{x0 - 3} 142 {x0 - 2} 134Z"
    )
    stripes, x = "", x0 + 30
    while x < 290:
        stripes += path(f"M{x} {t - 8}L{x - 14} 146", stroke=sb.RUST, width=9)
        stripes += path(f"M{x + 13} {t - 8}L{x - 1} 146", stroke=sb.ORANGE, width=4)
        x += 46
    fold = path(
        f"M{x0 + 2} {t + 9}C{x0 + 26} {t - 2} {x0 + 64} {t + 1} {x0 + 100} {t + 8}"
        f"C{x0 + 140} {t + 16} 222 {t + 6} 256 {t + 16}",
        stroke=sb.CREAM, width=7,
    )  # fmt: skip
    clip = f'<clipPath id="{key}"><path d="{shape}"/></clipPath>'
    return clip + path(shape, sb.MUSTARD) + group(stripes, extra=f'clip-path="url(#{key})"') + fold


def clock(old: str, new: str, phase: float) -> str:
    """The flip clock, with the big flap `phase` (0..1) of the way from `old` to `new`."""
    x, y, w, h, mid = sb.FX, sb.FY, sb.FW, sb.FH, sb.MID
    if phase <= 0 or phase >= 1:
        return sb.clock(old if phase <= 0 else new)
    clips = (
        f'<clipPath id="top"><rect x="{x - 3}" y="{y}" width="{w + 6}" height="{h / 2}"/></clipPath>'
        f'<clipPath id="low"><rect x="{x - 3}" y="{mid}" width="{w + 6}" height="{h / 2}"/></clipPath>'
    )

    def half(char: str, which: str) -> str:
        return group(sb.flap(char, x, y, w, h, 1.0, which), extra=f'clip-path="url(#{which})"')

    behind = half(new, "top") + half(old, "low")
    if phase < 0.5:  # the old top half falls towards the viewer
        scale, char, which = 1 - (phase * 2) ** 2, old, "top"
        edge = mid - h / 2 * scale
    else:  # and lands as the new bottom half
        scale, char, which = 1 - (1 - (phase - 0.5) * 2) ** 2, new, "low"
        edge = mid + h / 2 * scale
    scale = max(scale, 0.02)
    leaf = group(half(char, which), f"translate(0 {mid}) scale(1 {scale:.4f}) translate(0 {-mid})")
    shade = rect(x, round(min(edge, mid), 3), w, round(abs(mid - edge), 3), 3, "#d8a070", 'opacity="0.18"')
    lip = path(f"M{x - 2} {edge:.3f}H{x + w + 2}", stroke=sb.CREAM_SHADE, width=2)
    return sb.clock_case(clips + behind + leaf + shade + lip)


SCREEN_LINES = (  # (x1, x2, y); the first set is the approved storyboard screen
    ((541, 570), (541, 588), (549, 576), (541, 556)),
    ((541, 588), (549, 576), (541, 556), (549, 566)),
    ((549, 576), (541, 556), (549, 566), (541, 579)),
    ((541, 556), (549, 566), (541, 579), (549, 586)),
    ((549, 566), (541, 579), (549, 586), (541, 562)),
)


def screen(step: int, power: float) -> str:
    """Lit computer screen over sb.desk(screen_on=False). power 1 = on, 0 = off."""
    if power <= 0:
        return ""
    if power >= 1:
        a, b, c, d = SCREEN_LINES[step % len(SCREEN_LINES)]
        lines = "".join(f"M{x1} {y}H{x2}" for (x1, x2), y in zip((a, b, c, d), (58, 68, 78, 88), strict=True))
        return (
            rect(532, 47, 68, 50, 8, "#12332f")
            + path(lines, stroke=sb.EYE, width=3.6)
            + rect(min(d[1] + 6, 590), 84.5, 7, 7, 1.5, sb.EYE)
        )
    # switching off: the picture collapses to a line, then a dot
    if power > 0.5:
        height = 50 * (power - 0.5) * 2 + 2
        return rect(
            532,
            round(72 - height / 2, 3),
            68,
            round(height, 3),
            min(8, height / 2),
            mix("#12332f", "#bff7ec", 1 - power),
        )
    width = 60 * power * 2 + 3
    return rect(round(566 - width / 2, 3), 70.5, round(width, 3), 3, 1.5, "#bff7ec")


def zees(alpha: list[float], drift: float = 0.0) -> str:
    """The three approved Zs; each pops in as its alpha goes from 0 to 1."""
    out = ""
    for index, ((x, y, size), a) in enumerate(zip(sb.ZEES, alpha, strict=True)):
        if a <= 0.02:
            continue
        scale = 0.4 + 0.6 * min(1.0, a)
        small = size * scale
        item = sb.zees(
            [
                (
                    round(x + (size - small) / 2, 3),
                    round(y + (size - small) / 2 + drift * (index + 1), 3),
                    round(small, 3),
                )
            ]
        )
        out += group(item, extra=f'opacity="{min(1.0, a):.3f}"')
    return out


def motion(lines: str, alpha: float = 1.0) -> str:
    return group(sb.motion(lines), extra=f'opacity="{alpha:.3f}"') if alpha > 0.02 else ""
