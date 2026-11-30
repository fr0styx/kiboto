# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The timelines. Each segment is a function of time (seconds) returning one SVG frame.

    startup-intro    asleep -> yawn -> hop into slippers -> waiting spot      plays once
    startup-waiting  glance, blink, foot tap                                  loops
    startup-finale   flip clock 5 -> 0, Kib cheers                            plays once, holds
    shutdown         typing -> yawn -> stand -> walk -> bed -> asleep         plays once, holds
"""

from __future__ import annotations

import math

from . import rig
from . import storyboard as sb
from .rig import (
    ARM_BACK,
    ARM_DOWN,
    ARM_FORWARD,
    ARM_TUCK,
    ARM_UP,
    ARM_WAVE,
    FEET,
    KIB,
    TYPE_FAR,
    TYPE_NEAR,
    lerp,
    mirror,
)

FPS = 30


# ---------------------------------------------------------------- easing and keyframes


def clamp(v: float) -> float:
    return max(0.0, min(1.0, v))


def linear(p: float) -> float:
    return p


def smooth(p: float) -> float:
    return p * p * (3 - 2 * p)


def ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


def ease_in(p: float) -> float:
    return p**2


def overshoot(p: float) -> float:
    c = 1.4
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def ramp(t: float, start: float, end: float, ease=smooth) -> float:
    return ease(clamp((t - start) / (end - start)))


def arc(t: float, start: float, end: float) -> float:
    """0 -> 1 -> 0 over the interval."""
    p = clamp((t - start) / (end - start))
    return 4 * p * (1 - p)


def blink(t: float, at: float, length: float = 0.2) -> float:
    """Multiplier for eye openness."""
    return 1 - max(0.0, 1 - abs(t - at) / (length / 2))


class Track:
    """
    Keyframes. Each key is (start, end, changes, ease): between start and end the named
    values move from whatever they were to the new ones. Strings, booleans and the slipper
    direction switch at `start`.
    """

    def __init__(self, base: dict, keys: list):
        self.base, self.keys = base, sorted(keys, key=lambda k: k[0])

    def at(self, t: float) -> dict:
        state = dict(self.base)
        for start, end, changes, ease in self.keys:
            if t < start:
                continue
            p = 1.0 if end <= start or t >= end else ease((t - start) / (end - start))
            for name, target in changes.items():
                old = state[name]
                if isinstance(target, (str, bool)) or name == "facing":
                    state[name] = target
                elif isinstance(target, tuple):
                    state[name] = tuple(lerp(a, b, p) for a, b in zip(old, target, strict=True))
                else:
                    state[name] = lerp(old, target, p)
        return state


def arms(left: tuple, right: tuple | None = None, front: bool = False) -> dict:
    """Left-hand pose names for each side; `right` is mirrored to the other side."""
    return dict(arm_l=left, arm_r=mirror(right or left), front_l=front, front_r=front)


def feet(name: str) -> dict:
    return dict(foot_l=FEET[name][0], foot_r=FEET[name][1])


def walk_cycle(k: dict, p: float, steps: float, strength: float) -> None:
    """Alternating feet and a little bob; strength fades the cycle in and out."""
    if strength <= 0:
        return
    for index, name in enumerate(("foot_l", "foot_r")):
        phase = math.pi * (steps * p + index)
        lift = max(0.0, math.sin(phase)) * strength
        x, y, tilt = k[name]
        k[name] = (x - 6 * math.cos(phase) * strength, y - 5 * lift, tilt + 16 * lift * k["facing"])
    bob = abs(math.sin(math.pi * steps * p)) * strength
    k["y"] -= 3 * bob
    k["cap"] += 5 * math.sin(math.pi * steps * p * 2) * strength


# ---------------------------------------------------------------- startup

STAND = sb.STAND_Y
WAITING = dict(KIB, x=366.0, y=float(STAND), look=4.2)
LANDING = (330.0, float(STAND))


def _landing_slippers() -> str:
    x, y = LANDING
    return "".join(
        rig.floor_slipper(x + (fx - 32) * sb.SCALE, y + (fy + 3 - 32) * sb.SCALE) for fx, fy, _ in FEET["stand"]
    )


def _startup_scene(k: dict, *, front: bool, blanket=(121.0, 112.0), clock=("-", "-", 0.0), slippers_on_floor=False,
                   motion: str = "", dim: float = 0.0, zs: str = "", cover: str = "") -> str:  # fmt: skip
    kib = rig.kib(k)
    content = (
        sb.bed_back()
        + sb.pillow()
        + ("" if front else kib)
        + rig.blanket(*blanket)
        + sb.footboard()
        + (_landing_slippers() if slippers_on_floor else "")
        + (kib if front else "")
        + cover
        + motion
        + rig.clock(*clock)
    )
    return sb.scene(content, dim=round(dim, 4), over=zs)


ASLEEP = dict(
    KIB, x=120.0, y=91.0, angle=-17.0, face="asleep", open=0.0, lit=0.0, slippers=False,
    **arms(ARM_TUCK), **feet("tuck"),
)  # fmt: skip

INTRO = Track(
    ASLEEP,
    [
        (0.90, 1.30, {"lit": 1.0}, smooth),
        # stirs
        (1.00, 1.00, {"face": "eyes"}, linear),
        (1.00, 1.15, {"open": 0.4}, smooth),
        (1.18, 1.26, {"open": 0.05}, smooth),
        (1.28, 1.40, {"open": 0.4}, smooth),
        # sits up
        (1.30, 1.78, {"x": 134.0, "y": 83.0, "angle": 0.0}, overshoot),
        (1.35, 1.70, arms(ARM_DOWN), smooth),
        # stretches and yawns
        (1.75, 2.15, arms(ARM_UP, front=True), overshoot),
        (1.80, 1.80, {"face": "yawn"}, linear),
        (1.80, 2.20, {"mouth": 1.0, "sy": 1.05, "sx": 0.97}, smooth),
        (2.55, 2.85, {"mouth": 0.0, "sy": 1.0, "sx": 1.0}, smooth),
        (2.62, 2.95, arms(ARM_DOWN), smooth),
        (2.86, 2.86, {"face": "eyes"}, linear),
        (2.86, 3.05, {"open": 0.75}, smooth),
        # crouches, then hops out of bed
        (3.15, 3.35, {"y": 87.0, "sy": 0.9, "sx": 1.07}, smooth),
        (3.35, 3.55, {"y": 81.0, "x": 150.0, "sy": 1.04, "sx": 0.97, "open": 1.0}, ease_out),
        (3.35, 3.55, {**feet("walk"), **arms(ARM_WAVE, ARM_DOWN)}, smooth),
        (3.55, 4.10, {"x": LANDING[0]}, linear),
        (3.55, 4.10, {"y": LANDING[1], "sy": 1.0, "sx": 1.0}, ease_in),
        (3.85, 4.10, feet("stand"), smooth),
        (4.10, 4.10, {"slippers": True}, linear),
        # lands in the slippers
        (4.10, 4.20, {"sy": 0.9, "sx": 1.07, "open": 0.4}, ease_out),
        (4.20, 4.42, {"sy": 1.0, "sx": 1.0}, overshoot),
        (4.20, 4.40, arms(ARM_DOWN), smooth),
        # walks to the waiting spot and looks at the clock
        (4.45, 4.95, {"x": WAITING["x"]}, smooth),
        (4.55, 4.85, {"open": 1.0}, smooth),
        (4.75, 5.05, {"look": WAITING["look"]}, smooth),
    ],
)


def startup_intro(t: float) -> str:
    k = INTRO.at(t)
    k["y"] -= 5 * arc(t, 3.55, 4.10)  # the hop
    walk_cycle(k, ramp(t, 4.45, 4.95, linear), 3, arc(t, 4.45, 4.95) ** 0.5)
    k["cap"] += 14 * arc(t, 3.55, 4.10) - 9 * arc(t, 4.10, 4.40)
    k["open"] *= blink(t, 3.05)
    if t < 1.0:  # slow breathing in bed
        k["sy"] = 1 + 0.02 * math.sin(math.pi * t / 0.8) ** 2
    covers = (lerp(105, 112, ramp(t, 1.30, 1.75)), 66.0)
    thrown = ramp(t, 3.18, 3.50, linear)
    cover = ""
    if thrown > 0:  # Kib comes in front; what is left of the covers slides away downwards
        covers = (121.0, 112.0)
        if thrown < 1:
            reveal = lerp(104, 148, ease_in(thrown))
            cover = (
                f'<clipPath id="throw"><rect x="0" y="{reveal:.3f}" width="640" height="172"/></clipPath>'
                + rig.group(rig.blanket(112, 66, "cover"), extra='clip-path="url(#throw)"')
                + sb.footboard()
            )
    fade = 1 - ramp(t, 0.85, 1.20)
    drift = -3 * math.sin(math.pi * clamp(t / 1.2))
    speed = arc(t, 3.60, 4.45)
    return _startup_scene(
        k,
        front=thrown > 0,
        blanket=covers,
        cover=cover,
        slippers_on_floor=t < 4.10,
        motion=rig.motion("M296 136L286 128M292 152H278", min(1.0, speed * 1.4) if t > 3.9 else 0),
        dim=0.28 * (1 - ramp(t, 0.85, 1.35)),
        zs=rig.zees([fade] * 3, drift),
    )


def startup_waiting(t: float) -> str:
    k = dict(WAITING)
    k["open"] = blink(t, 0.55) * blink(t, 2.30)
    # looks out at the viewer, then back to the clock
    k["look"] = lerp(WAITING["look"], -0.8, ramp(t, 1.65, 1.90) * (1 - ramp(t, 2.45, 2.70)))
    if 0.80 < t < 1.70:  # taps a slipper three times
        tap = abs(math.sin(3 * math.pi * (t - 0.80) / 0.90))
        x, y, _ = k["foot_r"]
        k["foot_r"] = (x + 1.5 * tap, y - 1.8 * tap, -17 * tap)
        k["cap"] = 2.5 * tap
    return _startup_scene(k, front=True)


FLIPS = [(0.0, "-", "5"), (1.0, "5", "4"), (2.0, "4", "3"), (3.0, "3", "2"), (4.0, "2", "1"), (5.0, "1", "0")]
FLIP_S = 0.30

FINALE = Track(
    WAITING,
    [
        (1.95, 2.20, arms(ARM_DOWN, ARM_WAVE), overshoot),
        (2.75, 3.00, arms(ARM_DOWN), smooth),
        (3.05, 3.35, arms(ARM_DOWN, ARM_WAVE), overshoot),
        (3.85, 4.10, arms(ARM_DOWN), smooth),
        # gathers itself, then cheers
        (4.55, 5.10, {"y": STAND + 3.0, "sy": 0.9, "sx": 1.07}, smooth),
        (4.55, 5.00, {"look": 4.2}, smooth),
        (5.18, 5.18, {"face": "happy"}, linear),
        (5.18, 5.40, {"x": 358.0, "y": STAND - 7.0, "sy": 1.0, "sx": 1.0}, ease_out),
        (5.18, 5.42, arms(ARM_UP, front=True), overshoot),
    ],
)


def startup_finale(t: float) -> str:
    k = FINALE.at(t)
    for at, _old, _new in FLIPS[1:5]:
        k["y"] -= 4 * arc(t, at + FLIP_S, at + FLIP_S + 0.28)  # a small bounce as each number lands
    k["y"] -= 9 * arc(t, 5.25, 5.65)
    k["cap"] += 10 * arc(t, 5.25, 5.65)
    k["open"] *= blink(t, 1.75)
    state = ("-", "-", 0.0)
    for at, old, new in FLIPS:
        if t >= at:
            state = (old, new, clamp((t - at) / FLIP_S))
    cheer = ramp(t, 5.28, 5.48)
    return _startup_scene(
        k, front=True, clock=state, motion=rig.motion("M298 48L286 40M296 68H281M418 44L429 35", cheer)
    )


# ---------------------------------------------------------------- shutdown

SEATED = dict(
    KIB, x=float(sb.SEAT_X), y=float(sb.SEAT_Y), look=4.2, knee=1.0, **feet("sit"),
    arm_l=TYPE_NEAR, arm_r=TYPE_FAR, front_l=True, front_r=True, arm_w=5.9, hand=3.8,
)  # fmt: skip
LAUNCH = (266.0, 102.0)

NIGHT = Track(
    SEATED,
    [
        # lets go of the keyboard
        (1.30, 1.52, {"arm_l": ARM_DOWN, "arm_r": mirror(ARM_DOWN), "hand": 0.0, "arm_w": 6.5, "look": 0.0}, smooth),
        # stretches and yawns
        (1.52, 1.82, arms(ARM_UP, front=True), overshoot),
        (1.55, 1.55, {"face": "yawn"}, linear),
        (1.55, 1.90, {"mouth": 1.0, "sy": 1.05, "sx": 0.97}, smooth),
        (2.18, 2.42, {"mouth": 0.0, "sy": 1.0, "sx": 1.0}, smooth),
        (2.22, 2.46, arms(ARM_DOWN), smooth),
        (2.40, 2.40, {"face": "eyes"}, linear),
        (2.40, 2.40, {"open": 0.4}, linear),
        # gets up from the chair
        (2.48, 2.48, {"facing": -1}, linear),
        (2.45, 2.80, {"x": 392.0, "y": 90.0, "knee": 0.0, "look": -4.0, **feet("stand")}, smooth),
        (2.80, 3.00, {"y": float(STAND)}, smooth),
        # shuffles to bed
        (2.88, 4.35, {"x": LAUNCH[0]}, linear),
        (2.88, 3.12, {"angle": -5.0}, smooth),
        (2.88, 3.15, dict(arm_l=ARM_FORWARD, arm_r=mirror(ARM_BACK)), smooth),
        # crouches and hops up, kicking off the slippers
        (4.35, 4.52, {"y": LAUNCH[1] + 3, "sy": 0.9, "sx": 1.07, "angle": 0.0}, smooth),
        (4.55, 4.55, {"slippers": False}, linear),
        (4.52, 5.02, {"x": 204.0, "y": 82.0, "angle": -18.0}, smooth),
        (4.52, 4.75, {"sy": 1.0, "sx": 1.0}, smooth),
        (4.52, 4.85, feet("climb"), smooth),
        # slides up to the pillow and tucks in
        (5.08, 5.50, {"x": 120.0, "y": 91.0, "angle": -11.0, "look": 0.0}, smooth),
        (5.10, 5.40, {**arms(ARM_TUCK), **feet("tuck")}, smooth),
        # falls asleep
        (5.95, 6.15, {"open": 0.15}, smooth),
        (6.15, 6.25, {"open": 0.35}, smooth),
        (6.25, 6.40, {"open": 0.0}, smooth),
        (6.40, 6.40, {"face": "asleep"}, linear),
        (6.20, 6.75, {"angle": -17.0}, smooth),
        (6.30, 6.80, {"lit": 0.0}, smooth),
    ],
)

KICK_TARGETS = ((292.0, 153.0, -1, -14.0), (326.0, 148.0, 1, 24.0))


def _kicked(t: float) -> str:
    if t < 4.55:
        return ""
    out = ""
    start = NIGHT.at(4.549)
    for index, ((tx, ty, facing, tilt), name) in enumerate(zip(KICK_TARGETS, ("foot_l", "foot_r"), strict=True)):
        fx, fy, _ = start[name]
        x0, y0 = start["x"] + (fx - 32) * sb.SCALE, start["y"] + (fy + 3 - 32) * sb.SCALE
        p = ramp(t, 4.55, 4.98 + 0.07 * index, linear)
        x, y = lerp(x0, tx, p), lerp(y0, ty, p) - (26 + 8 * index) * 4 * p * (1 - p)
        angle = tilt * p + (90 if index else -115) * arc(p, 0, 1)
        out += rig.floor_slipper(x, y, facing if p > 0.5 else -1, angle if p < 1 else tilt)
    return out


def shutdown(t: float) -> str:
    k = NIGHT.at(t)
    typing = 1 - ramp(t, 1.22, 1.32)
    if typing > 0:  # hands tap in turn; both rest on the keys at t = 0
        for name, sign in (("arm_l", 1), ("arm_r", -1)):
            lift = max(0.0, sign * math.sin(2 * math.pi * 3.75 * t)) * 3.2 * typing
            a = k[name]
            k[name] = a[:5] + (a[5] - lift * 0.5, a[6], a[7] - lift)
    k["open"] *= blink(t, 0.75) * blink(t, 3.65, 0.34)
    walking = ramp(t, 2.88, 3.08) * (1 - ramp(t, 4.15, 4.35))
    walk_cycle(k, ramp(t, 2.88, 4.35, linear), 5, walking)
    swing = math.sin(math.pi * 5 * ramp(t, 2.88, 4.35, linear)) * walking
    if walking > 0:
        a = k["arm_r"]
        k["arm_r"] = a[:6] + (a[6] + 2 * swing, a[7] - 3 * swing)
    k["y"] -= 6 * arc(t, 4.52, 5.02)  # the hop onto the bed
    k["cap"] += 16 * arc(t, 4.52, 5.02) - 6 * arc(t, 5.10, 5.50)

    covered = ramp(t, 5.38, 5.95)
    tucked = t >= 5.95
    covers_top = lerp(108, 105, ramp(t, 6.20, 6.70))
    reveal = lerp(146, 92, covered)
    kib = rig.kib(k)
    content = sb.bed_back() + sb.pillow()
    content += (kib + rig.blanket(covers_top, 66)) if tucked else rig.blanket(121, 112)
    content += sb.footboard() + sb.chair() + sb.desk(screen_on=False)
    content += rig.screen(int(max(0.0, min(t, 1.3)) / 0.26), 1 - ramp(t, 2.72, 3.02, linear))
    if not tucked:
        content += kib
        if covered > 0:  # the blanket comes up over Kib
            content += (
                f'<clipPath id="pull"><rect x="0" y="{reveal:.3f}" width="640" height="172"/></clipPath>'
                + rig.group(rig.blanket(108, 66, "cover"), extra='clip-path="url(#pull)"')
                + sb.footboard()
            )
    content += _kicked(t)
    grip = ramp(t, 5.42, 5.62) * (1 - ramp(t, 6.12, 6.40))
    if grip > 0.02:  # hands holding the top of the blanket
        for x, y in ((90, 108), (162, 115)):
            content += rig.circle(
                x,
                round(max(y, reveal + 4), 3),
                round(7 * grip, 3),
                sb.TEAL_DARK,
                f'stroke="{sb.BG}" stroke-width="1.5"',
            )
    if walking > 0:
        x = k["x"]
        flicker = walking * (0.35 + 0.65 * abs(math.sin(math.pi * 5 * ramp(t, 2.88, 4.35, linear))))
        content += rig.motion(f"M{x + 70:.2f} 98h20M{x + 72:.2f} 112h26", flicker if t > 3.15 else 0)
    content += rig.motion("M278 134L271 126M342 126L348 119", arc(t, 4.60, 5.15))
    dim = 0.12 * ramp(t, 5.50, 5.95) + 0.26 * ramp(t, 6.25, 6.80)
    zs = rig.zees([ramp(t, at, at + 0.22) for at in (6.30, 6.48, 6.66)])
    return sb.scene(content, dim=round(dim, 4), over=zs)


# name -> (function, seconds, loops, time after which nothing moves)
SEGMENTS = {
    "startup-intro": (startup_intro, 5.2, False, None),
    "startup-waiting": (startup_waiting, 3.0, True, None),
    "startup-finale": (startup_finale, 6.2, False, 5.7),
    "shutdown": (shutdown, 7.0, False, 6.9),
}
