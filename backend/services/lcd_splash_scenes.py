"""Nine razor-sharp, pure-black 2D 640 x 172 OLED startup and shutdown animations.

Rendered procedurally with Pillow vector primitives and bundled Liberation TrueType fonts (zero blur,
zero per-pixel loops) so both physical hardware playback and browser GIF previews stay crisp and fast.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any

from PIL import Image, ImageDraw

from backend.services.lcd_looks import font

WIDTH, HEIGHT = 640, 172
SCENE_FPS = 20
SCENE_SECONDS = 3.0

SCENE_CHOICES: tuple[str, ...] = (
    "tape_deck",
    "split_flap",
    "cad_cutaway",
    "led_matrix",
    "vector_scope",
    "swiss_ribbon",
    "kib_peek",
    "kib_spark",
    "kib_hello",
)

# Pure-black OLED palette
BLACK = (0, 0, 0)
WHITE = (244, 248, 251)
SOFT = (182, 202, 210)
MUTED = (112, 134, 142)
DIM = (38, 54, 60)
LINE = (22, 36, 42)
TILE_BG = (17, 25, 29)
TILE_RIM = (42, 60, 68)
TEAL = (51, 205, 184)  # #33cdb8
CYAN = (78, 240, 216)  # #4ef0d8
AMBER = (246, 180, 76)  # #f6b44c
ORANGE = (245, 146, 48)

# Exact Dock #3 Neo-Flat Pop Kib palette (frontend/src/styles/themes/kib-skins.css)
NF_CASE = (15, 138, 125)  # #0f8a7d
NF_CASE_HI = (30, 168, 153)  # #1ea899
NF_INK = (7, 25, 28)  # #07191c
NF_VISOR = (11, 24, 27)  # #0b181b
NF_EYE = (78, 240, 216)  # #4ef0d8
NF_LED = (246, 180, 76)  # #f6b44c
CAPSULE_RIM = (34, 84, 88)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def _ease_out(x: float) -> float:
    t = _clamp01(x)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out(x: float) -> float:
    t = _clamp01(x)
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _ease_out_back(x: float) -> float:
    t = _clamp01(x)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


def _lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = _clamp01(t)
    return (
        round(a[0] + (b[0] - a[0]) * u),
        round(a[1] + (b[1] - a[1]) * u),
        round(a[2] + (b[2] - a[2]) * u),
    )


def _draw_arc_smile(draw: Any, cx: float, cy: float, rx: float, ry: float, width: int, color: Any) -> None:
    pts = []
    for k in range(9):
        a = math.pi * (k / 8.0)
        pts.append((round(cx - rx * math.cos(a)), round(cy - ry * math.sin(a))))
    draw.line(pts, fill=color, width=max(2, width), joint="curve")


def _draw_twin_eyes(
    draw: Any,
    cx: float,
    cy: float,
    w: float = 10,
    h: float = 22,
    gap: float = 16,
    open_frac: float = 1.0,
    color: Any = CYAN,
    mode: str = "pill",
    dx: float = 0.0,
    dy: float = 0.0,
) -> None:
    """Crisp twin eyes centered at (cx, cy): pill, smile (^ ^), wink (| ^), or sleep (- -)."""
    lx = cx - gap / 2.0 - w / 2.0 + dx
    rx = cx + gap / 2.0 + w / 2.0 + dx
    ey = cy + dy
    stroke = max(2, round(w * 0.44))
    for side, ex in ((0, lx), (1, rx)):
        if mode == "smile" or (mode == "wink" and side == 1):
            _draw_arc_smile(draw, ex, ey + h * 0.16, w * 0.72, h * 0.36, stroke, color)
        elif mode == "sleep":
            hh = max(1.5, w * 0.22)
            draw.rounded_rectangle(
                (round(ex - w * 0.65), round(ey - hh), round(ex + w * 0.65), round(ey + hh)),
                radius=max(1, round(hh)),
                fill=color,
            )
        else:
            eh = max(2.0, h * _clamp01(open_frac))
            rad = max(1, round(min(w, eh) / 2.0))
            draw.rounded_rectangle(
                (round(ex - w / 2.0), round(ey - eh / 2.0), round(ex + w / 2.0), round(ey + eh / 2.0)),
                radius=rad,
                fill=color,
            )


def _kiboto_dot_pos(draw: Any, x: int, y: int, size: int) -> tuple[int, int, int]:
    """Center (cx, cy) and radius of the i-dot in bold kiboto drawn at (x, y)."""
    f = font("bold", size)
    k_box = draw.textbbox((x, y), "k", font=f)
    ki_box = draw.textbbox((x, y), "ki", font=f)
    i_cx = round((k_box[2] + ki_box[2]) / 2.0) - 1
    dot_r = max(3, round(size * 0.082))
    dot_cy = y + round(size * 0.235)
    return i_cx, dot_cy, dot_r


def _draw_kiboto_wordmark(
    draw: Any,
    x: int,
    y: int,
    size: int = 56,
    color: tuple[int, int, int] = WHITE,
    dot_color: tuple[int, int, int] = AMBER,
    show_dot: bool = True,
    dot_lift: float = 0.0,
    bg: tuple[int, int, int] = BLACK,
) -> tuple[int, int, int]:
    """Crisp kiboto wordmark with a clean circular amber i-dot; returns (dot_cx, dot_cy, dot_r)."""
    f = font("bold", size)
    draw.text((x, y), "kiboto", font=f, fill=color)
    dot_cx, dot_cy, dot_r = _kiboto_dot_pos(draw, x, y, size)
    pad = dot_r + max(2, round(size * 0.05))
    draw.rectangle((dot_cx - pad, dot_cy - pad, dot_cx + pad, dot_cy + pad), fill=bg)
    if show_dot:
        cy = round(dot_cy - dot_lift)
        draw.ellipse((dot_cx - dot_r, cy - dot_r, dot_cx + dot_r, cy + dot_r), fill=dot_color)
    return dot_cx, dot_cy, dot_r


def _draw_neo_flat_kib(
    img: Image.Image,
    cx: float,
    cy: float,
    scale: float = 1.7,
    eye_mode: str = "pill",
    eye_open: float = 1.0,
    eye_dx: float = 0.0,
    eye_dy: float = 0.0,
    led_on: bool = True,
    led_color: tuple[int, int, int] = NF_LED,
    led_r_scale: float = 1.0,
    clip_y_max: int | None = None,
) -> tuple[float, float]:
    """Draws exact Dock #3 Neo-Flat Pop Kib centered at (cx, cy); returns absolute amber LED center (lx, ly).

    Matches frontend/src/components/kib-buddy-skins.js viewBox (64 x 64):
    head x=6..58 y=7..41, tray x=6..58 y=43.5..59, visor x=12.5..51.5 y=14..34.5, LED (48.8, 51.25).
    """
    pad = 8
    w = max(8, round(64 * scale) + pad * 2)
    h = max(8, round(64 * scale) + pad * 2)
    ox = pad
    oy = pad

    def sx(v: float) -> int:
        return round(ox + v * scale)

    def sy(v: float) -> int:
        return round(oy + v * scale)

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ink_w = max(2, round(2.2 * scale))
    drop = max(2, round(2.2 * scale))
    head_r = max(4, round(11 * scale))
    tray_r = max(3, round(8 * scale))
    visor_r = max(3, round(6.5 * scale))

    # Hard Neo-Flat drop shadow
    d.rounded_rectangle((sx(6) + drop, sy(7) + drop, sx(58) + drop, sy(41) + drop), radius=head_r, fill=(*NF_INK, 255))
    d.rounded_rectangle(
        (sx(6) + drop, sy(43.5) + drop, sx(58) + drop, sy(59) + drop), radius=tray_r, fill=(*NF_INK, 255)
    )

    # Head chassis + top rim highlight + bottom tray
    d.rounded_rectangle(
        (sx(6), sy(7), sx(58), sy(41)),
        radius=head_r,
        fill=(*NF_CASE, 255),
        outline=(*NF_INK, 255),
        width=ink_w,
    )
    d.line((sx(18), sy(9.6), sx(46), sy(9.6)), fill=(*NF_CASE_HI, 255), width=max(2, round(2.2 * scale)))
    d.rounded_rectangle(
        (sx(6), sy(43.5), sx(58), sy(59)),
        radius=tray_r,
        fill=(*NF_CASE, 255),
        outline=(*NF_INK, 255),
        width=ink_w,
    )

    # Dark visor
    d.rounded_rectangle((sx(12.5), sy(14), sx(51.5), sy(34.5)), radius=visor_r, fill=(*NF_VISOR, 255))

    # Eyes inside visor (w=6.2, h=10.6, centers x=24.6 & 39.4, y=24.0)
    _draw_twin_eyes(
        d,
        cx=ox + 32.0 * scale,
        cy=oy + 24.0 * scale,
        w=6.2 * scale,
        h=10.6 * scale,
        gap=8.6 * scale,
        open_frac=eye_open,
        color=(*NF_EYE, 255),
        mode=eye_mode,
        dx=eye_dx * scale,
        dy=eye_dy * scale,
    )

    # Tray slot + circular amber LED at (48.8, 51.25)
    d.rounded_rectangle((sx(15), sy(49.8), sx(35), sy(52.7)), radius=max(1, round(1.4 * scale)), fill=(*NF_INK, 255))
    led_cx_local = ox + 48.8 * scale
    led_cy_local = oy + 51.25 * scale
    if led_on:
        lr = max(2, round(3.3 * scale * led_r_scale))
        d.ellipse(
            (round(led_cx_local - lr), round(led_cy_local - lr), round(led_cx_local + lr), round(led_cy_local + lr)),
            fill=(*led_color, 255),
        )

    top_x = round(cx - ox - 32.0 * scale)
    top_y = round(cy - oy - 33.0 * scale)
    if clip_y_max is not None:
        max_h = clip_y_max - top_y
        if max_h <= 0:
            return (top_x + led_cx_local, top_y + led_cy_local)
        if max_h < h:
            layer = layer.crop((0, 0, w, max_h))
    img.paste(layer, (top_x, top_y), layer)
    return (top_x + led_cx_local, top_y + led_cy_local)


# ---------------------------------------------------------------------------
# 1. OP-1 Tape Deck
# ---------------------------------------------------------------------------
def _draw_reel(draw: Any, cx: int, cy: int, outer_r: int, angle: float, accent: tuple[int, int, int]) -> None:
    draw.ellipse((cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r), fill=(10, 14, 16), outline=WHITE, width=2)
    tape_r = outer_r - 10
    draw.ellipse((cx - tape_r, cy - tape_r, cx + tape_r, cy + tape_r), outline=DIM, width=4)
    hub_r = 16
    draw.ellipse((cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r), fill=BLACK, outline=accent, width=2)
    for k in range(3):
        a = angle + k * (2 * math.pi / 3)
        x1 = round(cx + math.cos(a) * (hub_r + 3))
        y1 = round(cy + math.sin(a) * (hub_r + 3))
        x2 = round(cx + math.cos(a) * (outer_r - 7))
        y2 = round(cy + math.sin(a) * (outer_r - 7))
        draw.line((x1, y1, x2, y2), fill=WHITE, width=3)
        tx = round(cx + math.cos(a) * 8)
        ty = round(cy + math.sin(a) * 8)
        draw.line((cx, cy, tx, ty), fill=accent, width=2)
    draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=accent)


def _scene_tape_deck(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    d.rounded_rectangle((14, 12, 626, 160), radius=12, outline=DIM, width=2)
    d.line((364, 14, 364, 158), fill=LINE, width=2)

    if which == "startup":
        angle = 2.8 * math.pi * (0.25 * p + 0.75 * p * p)
        level = _ease_out(min(1.0, p * 1.4))
        counter_sec = min(30, round(p * 30))
        tag = f"RUN // 00:{counter_sec:02d}"
        led_col = TEAL if (i // 5) % 2 == 0 or p > 0.75 else AMBER
    else:
        angle = -2.4 * math.pi * (1.0 - (1.0 - p) ** 2)
        level = 1.0 - _ease_out(p)
        counter_sec = max(0, round((1.0 - p) * 30))
        tag = f"HALT // 00:{counter_sec:02d}"
        led_col = AMBER if p < 0.85 else DIM

    lx, rx, ry, r = 104, 274, 82, 46
    d.line((lx, ry - r, rx, ry - r), fill=MUTED, width=2)
    tape_col = TEAL if which == "startup" else AMBER
    d.line((lx, ry + r, 156, 142), fill=tape_col, width=2)
    d.line((156, 142, 222, 142), fill=tape_col, width=2)
    d.line((222, 142, rx, ry + r), fill=tape_col, width=2)
    for gx in (156, 222):
        d.ellipse((gx - 5, 137, gx + 5, 147), fill=BLACK, outline=WHITE, width=2)
    d.rectangle((176, 132, 202, 148), fill=TILE_BG, outline=tape_col, width=2)

    _draw_reel(d, lx, ry, r, angle, TEAL)
    _draw_reel(d, rx, ry, r, angle * 1.15, AMBER)

    badge_bg = WHITE if (which == "startup" and p > 0.2) or (which == "shutdown" and p < 0.75) else DIM
    badge_fg = BLACK if badge_bg == WHITE else MUTED
    d.rounded_rectangle((386, 28, 522, 64), radius=6, fill=badge_bg)
    d.text((400, 35), "KIBOTO", font=font("bold", 22), fill=badge_fg)
    d.rounded_rectangle((536, 32, 604, 60), radius=6, fill=BLACK, outline=led_col, width=2)
    d.text((547, 39), "REC" if which == "startup" else "END", font=font("mono_bold", 13), fill=led_col)

    d.rounded_rectangle((386, 76, 604, 110), radius=6, fill=TILE_BG, outline=TILE_RIM, width=2)
    d.ellipse((398, 88, 408, 98), fill=led_col)
    d.text((418, 84), tag, font=font("mono_bold", 17), fill=WHITE if level > 0.1 else MUTED)

    lit = round(12 * level * (0.78 + 0.22 * math.sin(i * 0.65)))
    for k in range(12):
        bx = 386 + k * 18
        col = (AMBER if k >= 9 else TEAL) if k < lit else LINE
        d.rectangle((bx, 124, bx + 13, 142), fill=col)
    return img


# ---------------------------------------------------------------------------
# 2. Braun Split-Flap
# ---------------------------------------------------------------------------
_FLAP_RING = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _scene_split_flap(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    target = "KIBOTO" if which == "startup" else "SLEEP "
    start_word = "      " if which == "startup" else "KIBOTO"
    f_tile = font("mono_bold", 54)
    tile_w, tile_h, gap = 78, 96, 12
    total_w = 6 * tile_w + 5 * gap
    x0 = (WIDTH - total_w) // 2
    y0 = 24
    mid_y = y0 + tile_h // 2

    for idx in range(6):
        tx = x0 + idx * (tile_w + gap)
        t_start = idx * 0.08
        t_lock = 0.34 + idx * 0.095
        if p < t_start:
            ch = start_word[idx]
            flip_phase = 0.0
            locked = False
        elif p < t_lock:
            step = (i * 2 + idx * 5) % len(_FLAP_RING)
            ch = _FLAP_RING[step]
            flip_phase = ((p - t_start) * 18.0) % 1.0
            locked = False
        else:
            ch = target[idx]
            flip_phase = 0.0
            locked = True

        rim = (
            TEAL
            if (locked and which == "startup" and idx == 1)
            else (AMBER if (locked and which == "shutdown" and idx == 5) else TILE_RIM)
        )
        d.rounded_rectangle((tx, y0, tx + tile_w, y0 + tile_h), radius=8, fill=TILE_BG, outline=rim, width=2)
        d.rectangle((tx - 1, mid_y - 6, tx + 4, mid_y + 6), fill=DIM)
        d.rectangle((tx + tile_w - 4, mid_y - 6, tx + tile_w + 1, mid_y + 6), fill=DIM)

        if ch != " ":
            ch_col = WHITE if locked else SOFT
            bb = d.textbbox((0, 0), ch, font=f_tile)
            cw, ch_h = bb[2] - bb[0], bb[3] - bb[1]
            cx = tx + (tile_w - cw) // 2 - bb[0]
            cy = y0 + (tile_h - ch_h) // 2 - bb[1]
            d.text((cx, cy), ch, font=f_tile, fill=ch_col)
        elif locked and which == "shutdown" and idx == 5:
            d.ellipse((tx + tile_w // 2 - 8, mid_y - 8, tx + tile_w // 2 + 8, mid_y + 8), fill=AMBER)

        if locked and which == "startup" and idx == 1:
            d.ellipse((tx + tile_w - 14, y0 + 8, tx + tile_w - 6, y0 + 16), fill=AMBER)

        if not locked and flip_phase > 0.0:
            shutter = round(abs(math.sin(flip_phase * math.pi)) * 22)
            d.rectangle((tx + 2, mid_y - shutter, tx + tile_w - 2, mid_y + shutter), fill=(9, 14, 17))

        d.rectangle((tx + 2, mid_y - 1, tx + tile_w - 2, mid_y + 1), fill=BLACK)

    segs = 18
    seg_w, seg_gap = 20, 6
    bar_x = x0
    bar_y = 138
    filled = round(segs * _ease_out(p)) if which == "startup" else round(segs * (1.0 - _ease_out(p)))
    for s in range(segs):
        sx = bar_x + s * (seg_w + seg_gap)
        col = (AMBER if s >= segs - 4 else TEAL) if s < filled else LINE
        d.rectangle((sx, bar_y, sx + seg_w, bar_y + 12), fill=col)
    status = "ONLINE" if (which == "startup" and p > 0.8) else ("BOOT" if which == "startup" else "SLEEP")
    d.text((x0 + total_w - 64, 136), status, font=font("mono_bold", 14), fill=TEAL if which == "startup" else AMBER)
    return img


# ---------------------------------------------------------------------------
# 3. CAD Drive Cutaway
# ---------------------------------------------------------------------------
def _scene_cad_cutaway(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    q = _ease_out(p) if which == "startup" else (1.0 - _ease_out(p))
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    for cx, cy in ((20, 18), (620, 18), (20, 154), (620, 154)):
        d.line((cx - 6, cy, cx + 6, cy), fill=DIM, width=1)
        d.line((cx, cy - 6, cx, cy + 6), fill=DIM, width=1)
    d.text((34, 12), "ELEVATION // 4-BAY", font=font("mono", 11), fill=MUTED)
    d.text((516, 12), "640x172 OLED", font=font("mono", 11), fill=MUTED)

    x1, y1, x2, y2 = 42, 34, 262, 144
    draw_frac = _clamp01(q * 2.2)
    if draw_frac > 0.0:
        w_cur = round((x2 - x1) * draw_frac)
        h_cur = round((y2 - y1) * draw_frac)
        d.line((x1, y1, x1 + w_cur, y1), fill=WHITE, width=2)
        d.line((x1, y2, x1 + w_cur, y2), fill=WHITE, width=2)
        d.line((x1, y1, x1, y1 + h_cur), fill=WHITE, width=2)
        d.line((x2, y1, x2, y1 + h_cur), fill=WHITE, width=2)
        if draw_frac > 0.85:
            d.rectangle((x1 + 14, y2, x1 + 44, y2 + 6), fill=DIM, outline=WHITE, width=1)
            d.rectangle((x2 - 44, y2, x2 - 14, y2 + 6), fill=DIM, outline=WHITE, width=1)

    if q > 0.25:
        d.rounded_rectangle((x1 + 16, y1 + 10, x2 - 16, y1 + 36), radius=5, fill=NF_VISOR, outline=TEAL, width=2)
        eye_open = _clamp01((q - 0.25) / 0.25)
        _draw_twin_eyes(d, (x1 + x2) / 2, y1 + 23, w=6, h=14, gap=14, open_frac=eye_open, color=CYAN)

    tray_w, tray_gap = 40, 8
    tx0 = x1 + 18
    for b in range(4):
        bx = tx0 + b * (tray_w + tray_gap)
        appear = _clamp01((q - (0.18 + b * 0.08)) / 0.18)
        if appear <= 0.0:
            continue
        locked = q >= (0.48 + b * 0.11)
        slide = round((1.0 - _ease_out(appear)) * 18)
        ty1, ty2 = y1 + 46 + slide, y2 - 10 + slide
        col = TEAL if locked else AMBER
        d.rectangle((bx, ty1, bx + tray_w, min(y2 - 4, ty2)), fill=TILE_BG, outline=col, width=2)
        d.line((bx + 8, ty1 + 12, bx + tray_w - 8, ty1 + 12), fill=WHITE if locked else col, width=2)
        d.ellipse((bx + tray_w // 2 - 3, ty1 + 22, bx + tray_w // 2 + 3, ty1 + 28), fill=col)

    leader = _clamp01((q - 0.35) / 0.3)
    if leader > 0.0:
        d.line((x2 + 6, 56, x2 + 6 + round(36 * leader), 56), fill=TEAL, width=2)
        if leader > 0.5:
            d.line((x2 + 42, 56, x2 + 56, 70), fill=TEAL, width=2)
            d.ellipse((x2 + 2, 52, x2 + 10, 60), fill=AMBER)

    if q > 0.42:
        word_col = _lerp_rgb(BLACK, WHITE, (q - 0.42) / 0.3)
        dot_col = _lerp_rgb(BLACK, AMBER, (q - 0.42) / 0.3)
        _draw_kiboto_wordmark(d, 336, 48, size=58, color=word_col, dot_color=dot_col)
        d.line((336, 122, 336 + round(252 * _clamp01((q - 0.5) / 0.35)), 122), fill=DIM, width=2)
        status = (
            "DRIVES LOCKED // READY"
            if (which == "startup" and p > 0.78)
            else ("BOOT CHECK" if which == "startup" else "PARKING DRIVES")
        )
        d.text((336, 130), status, font=font("mono_bold", 13), fill=TEAL if which == "startup" else AMBER)
    return img


# ---------------------------------------------------------------------------
# 4. Sharp LED Matrix
# ---------------------------------------------------------------------------
def _scene_led_matrix(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    step, sz = 10, 6
    cols, rows = 63, 16
    ox, oy = 7, 8
    span = cols + rows + 24.0
    wave_pos = -12.0 + p * span if which == "startup" else (cols + rows + 12.0) - p * span

    px1, py1, px2, py2 = 114, 28, 526, 144
    pill_frac = (
        _ease_out(_clamp01((p - 0.24) / 0.32)) if which == "startup" else (1.0 - _ease_out(_clamp01((p - 0.42) / 0.35)))
    )

    for r in range(rows):
        y = oy + r * step
        for c in range(cols):
            x = ox + c * step
            if pill_frac > 0.3 and px1 + 4 <= x <= px2 - 10 and py1 + 4 <= y <= py2 - 10:
                continue
            diag = c + r * 1.4
            dist = diag - wave_pos
            if -6.0 <= dist <= 0.0:
                col = AMBER if (c + r) % 3 == 0 else CYAN
            elif -15.0 < dist < -6.0:
                col = TEAL
            elif (which == "startup" and dist < -15.0) or (which == "shutdown" and dist > 0.0):
                col = (14, 30, 34) if (c + r) % 2 == 0 else (9, 20, 23)
            else:
                continue
            d.rectangle((x, y, x + sz, y + sz), fill=col)

    if pill_frac > 0.05:
        cx, cy = (px1 + px2) // 2, (py1 + py2) // 2
        hw = round(((px2 - px1) / 2) * pill_frac)
        hh = round(((py2 - py1) / 2) * pill_frac)
        d.rounded_rectangle((cx - hw, cy - hh, cx + hw, cy + hh), radius=24, fill=BLACK, outline=TEAL, width=2)
        if pill_frac > 0.7:
            blink = 0.15 if (which == "startup" and 0.68 <= p <= 0.76) else 1.0
            mode = "sleep" if (which == "shutdown" and p > 0.32) else "pill"
            _draw_twin_eyes(d, 190, 86, w=11, h=28, gap=14, open_frac=blink, color=CYAN, mode=mode)
            d.text((246, 56), "KIBOTO", font=font("bold", 50), fill=WHITE)
            d.rectangle((482, 46, 494, 58), fill=AMBER)
    return img


# ---------------------------------------------------------------------------
# 5. Vector Oscilloscope
# ---------------------------------------------------------------------------
def _scene_vector_scope(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    x1, y1, x2, y2 = 16, 14, 624, 158
    mid_y = (y1 + y2) // 2
    d.rounded_rectangle((x1, y1, x2, y2), radius=10, outline=DIM, width=2)
    d.line((x1 + 8, mid_y, x2 - 8, mid_y), fill=LINE, width=1)
    for gx in range(x1 + 48, x2 - 20, 48):
        d.line((gx, y1 + 4, gx, y1 + 11), fill=DIM, width=1)
        d.line((gx, y2 - 11, gx, y2 - 4), fill=DIM, width=1)
        d.line((gx, mid_y - 3, gx, mid_y + 3), fill=LINE, width=1)
    for gy in (mid_y - 44, mid_y + 44):
        d.line((x1 + 4, gy, x1 + 11, gy), fill=DIM, width=1)
        d.line((x2 - 11, gy, x2 - 4, gy), fill=DIM, width=1)

    d.text((28, 22), "CH1 // 20Hz", font=font("mono", 12), fill=MUTED)
    locked = (which == "startup" and p >= 0.56) or (which == "shutdown" and p <= 0.34)
    lock_col = AMBER if locked else DIM
    d.rectangle((536, 22, 546, 32), fill=lock_col)
    d.text((552, 20), "LOCK" if locked else "SCAN", font=font("mono_bold", 12), fill=AMBER if locked else MUTED)

    if which == "startup":
        amp = 48.0 * (1.0 - _ease_in_out(_clamp01((p - 0.15) / 0.45)))
        word_a = _clamp01((p - 0.48) / 0.22)
    else:
        amp = 46.0 * math.sin(_clamp01((p - 0.2) / 0.7) * math.pi)
        word_a = 1.0 - _clamp01((p - 0.25) / 0.25)

    pts = []
    phase = i * 0.42
    for x in range(x1 + 12, x2 - 12, 4):
        u = (x - (x1 + 12)) / (x2 - x1 - 24)
        env = math.sin(u * math.pi)
        if word_a > 0.4 and 180 <= x <= 460:
            y = mid_y + round(math.sin(u * 14.0 + phase) * amp * 0.2)
        else:
            y = mid_y + round((math.sin(u * 14.0 + phase) * 0.72 + math.sin(u * 29.0 - phase * 1.4) * 0.28) * amp * env)
        pts.append((x, y))
    if len(pts) > 1:
        d.line(pts, fill=CYAN if word_a < 0.7 else TEAL, width=2)

    if word_a > 0.05:
        d.rectangle((196, 44, 456, 128), fill=BLACK)
        _draw_kiboto_wordmark(
            d,
            218,
            52,
            size=62,
            color=_lerp_rgb(BLACK, WHITE, word_a),
            dot_color=_lerp_rgb(BLACK, AMBER, word_a),
        )
        d.rectangle((454, 96, 468, 110), fill=_lerp_rgb(BLACK, AMBER, word_a))
    return img


# ---------------------------------------------------------------------------
# 6. Swiss Ribbon Cut
# ---------------------------------------------------------------------------
def _draw_ribbon(draw: Any, cx: float, width: float, color: tuple[int, int, int]) -> None:
    """An 18-degree angled flat Swiss geometric stripe spanning the full OLED height."""
    skew = math.tan(math.radians(18.0)) * HEIGHT
    hw = width / 2.0
    pts = [
        (round(cx - hw + skew / 2), 0),
        (round(cx + hw + skew / 2), 0),
        (round(cx + hw - skew / 2), HEIGHT),
        (round(cx - hw - skew / 2), HEIGHT),
    ]
    draw.polygon(pts, fill=color)


def _scene_swiss_ribbon(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    if which == "startup":
        if p < 0.34:
            u = _ease_out(p / 0.34)
            base_x = -120.0 + u * 440.0
            _draw_ribbon(d, base_x - 76, 52, TEAL)
            _draw_ribbon(d, base_x, 52, WHITE)
            _draw_ribbon(d, base_x + 76, 52, AMBER)
            return img
        u = _ease_in_out((p - 0.34) / 0.32)
        left_x = 244.0 - u * 188.0
        right_x = 396.0 + u * 188.0
        _draw_ribbon(d, left_x - 36, 44, TEAL)
        _draw_ribbon(d, left_x + 12, 18, WHITE)
        _draw_ribbon(d, right_x - 12, 18, WHITE)
        _draw_ribbon(d, right_x + 36, 44, AMBER)

        rev = _clamp01((p - 0.42) / 0.24)
        if rev > 0.0:
            hop_u = _clamp01((p - 0.68) / 0.22)
            hop = round(14.0 * math.sin(hop_u * math.pi)) if 0.0 < hop_u < 1.0 else 0.0
            _draw_twin_eyes(d, 198, 86, w=11, h=28, gap=14, open_frac=rev, color=CYAN)
            _draw_kiboto_wordmark(
                d,
                248,
                50,
                size=62,
                color=_lerp_rgb(BLACK, WHITE, rev),
                dot_color=_lerp_rgb(BLACK, AMBER, rev),
                dot_lift=hop,
            )
        return img

    if p < 0.55:
        u = _ease_in_out(p / 0.55)
        left_x = 56.0 + u * 188.0
        right_x = 584.0 - u * 188.0
        fade = _clamp01(1.0 - p / 0.38)
        if fade > 0.0:
            _draw_twin_eyes(
                d, 198, 86, w=11, h=28, gap=14, open_frac=fade, color=CYAN, mode="sleep" if p > 0.16 else "pill"
            )
            _draw_kiboto_wordmark(
                d, 248, 50, size=62, color=_lerp_rgb(BLACK, WHITE, fade), dot_color=_lerp_rgb(BLACK, AMBER, fade)
            )
        _draw_ribbon(d, left_x - 36, 44, TEAL)
        _draw_ribbon(d, left_x + 12, 18, WHITE)
        _draw_ribbon(d, right_x - 12, 18, WHITE)
        _draw_ribbon(d, right_x + 36, 44, AMBER)
    else:
        u = _ease_in_out((p - 0.55) / 0.45)
        base_x = 320.0 + u * 460.0
        _draw_ribbon(d, base_x - 76, 52, TEAL)
        _draw_ribbon(d, base_x, 52, WHITE)
        _draw_ribbon(d, base_x + 76, 52, AMBER)
    return img


# ---------------------------------------------------------------------------
# 7. Kib Peek-a-Boo Rise (exact Dock #3 Neo-Flat Pop Kib)
# ---------------------------------------------------------------------------
def _scene_kib_peek(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    horizon_y = 136
    kib_cx = 166.0
    scale = 1.68

    if which == "startup":
        if p < 0.24:
            u = _ease_out(p / 0.24)
            kib_cy = 186.0 - u * 40.0
            eye_dx, eye_mode, eye_open = 0.0, "pill", 1.0
        elif p < 0.50:
            kib_cy = 146.0
            g = (p - 0.24) / 0.26
            eye_dx = -4.2 if g < 0.42 else (4.2 if g < 0.84 else 0.0)
            eye_mode, eye_open = "pill", 1.0
        elif p < 0.78:
            u = _ease_out_back((p - 0.50) / 0.28)
            kib_cy = 146.0 - u * 66.0
            eye_dx = 0.0
            eye_mode = "smile" if p > 0.62 else "pill"
            eye_open = 1.0
        else:
            kib_cy = 80.0
            eye_dx, eye_mode, eye_open = 0.0, "smile", 1.0

        _draw_neo_flat_kib(
            img, kib_cx, kib_cy, scale=scale, eye_mode=eye_mode, eye_open=eye_open, eye_dx=eye_dx, clip_y_max=horizon_y
        )
        d.line((44, horizon_y, 596, horizon_y), fill=TEAL, width=2)
        d.line((44, horizon_y - 4, 44, horizon_y + 4), fill=TEAL, width=2)
        d.line((596, horizon_y - 4, 596, horizon_y + 4), fill=TEAL, width=2)

        if p > 0.58:
            w_u = _ease_out((p - 0.58) / 0.24)
            wy = round(66 + (1.0 - w_u) * 20)
            _draw_kiboto_wordmark(
                d, 266, wy, size=66, color=_lerp_rgb(BLACK, WHITE, w_u), dot_color=_lerp_rgb(BLACK, AMBER, w_u)
            )
            if w_u > 0.6:
                d.text((270, 144), "READY", font=font("mono_bold", 13), fill=TEAL)
        return img

    if p < 0.26:
        kib_cy = 80.0
        eye_mode = "sleep" if p > 0.12 else "pill"
        eye_dy = 2.0 if p > 0.12 else 0.0
    elif p < 0.72:
        u = _ease_in_out((p - 0.26) / 0.46)
        kib_cy = 80.0 + u * 66.0
        eye_mode, eye_dy = "pill", 2.0
    else:
        u = _ease_in_out((p - 0.72) / 0.28)
        kib_cy = 146.0 + u * 50.0
        eye_mode, eye_dy = "sleep", 0.0

    _draw_neo_flat_kib(img, kib_cx, kib_cy, scale=scale, eye_mode=eye_mode, eye_dy=eye_dy, clip_y_max=horizon_y)
    fade_line = 1.0 - _clamp01((p - 0.78) / 0.22)
    d.line((44, horizon_y, 596, horizon_y), fill=_lerp_rgb(BLACK, TEAL, fade_line), width=2)
    w_fade = 1.0 - _clamp01((p - 0.28) / 0.34)
    if w_fade > 0.0:
        _draw_kiboto_wordmark(
            d, 266, 66, size=66, color=_lerp_rgb(BLACK, WHITE, w_fade), dot_color=_lerp_rgb(BLACK, AMBER, w_fade)
        )
    return img


# ---------------------------------------------------------------------------
# 8. Kib Pulse & i-Dot Toss (exact Dock #3 Neo-Flat Pop Kib)
# ---------------------------------------------------------------------------
def _scene_kib_spark(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    kib_cx, kib_cy, scale = 176.0, 88.0, 1.66
    word_x, word_y, word_size = 278, 52, 64

    if which == "startup":
        pulse_u = _clamp01(p / 0.28)
        if p < 0.34:
            head_x = round(14 + pulse_u * 124)
            tail_x = max(14, head_x - 54)
            pts = []
            for x in range(tail_x, head_x + 1, 3):
                dy = 0
                if 62 <= x <= 74:
                    dy = -22 if x < 68 else 16
                elif 74 < x <= 82:
                    dy = -8
                pts.append((x, 74 + dy))
            if len(pts) > 1:
                d.line(pts, fill=CYAN, width=3)
            d.ellipse((head_x - 4, 70, head_x + 4, 78), fill=WHITE)

        if p < 0.27:
            eye_mode, led_scale = "sleep", 0.7
        elif p < 0.56:
            eye_mode, led_scale = "wink", 1.35 if p > 0.36 else 1.0
        elif p < 0.78:
            eye_mode, led_scale = "pill", 1.15
        else:
            eye_mode, led_scale = "smile", 1.0

        led_x, led_y = _draw_neo_flat_kib(img, kib_cx, kib_cy, scale=scale, eye_mode=eye_mode, led_r_scale=led_scale)
        dot_landed = p >= 0.76
        dot_cx, dot_cy, dot_r = _draw_kiboto_wordmark(
            d, word_x, word_y, size=word_size, color=WHITE, dot_color=AMBER, show_dot=dot_landed
        )

        if 0.44 <= p < 0.76:
            u = _ease_in_out((p - 0.44) / 0.32)
            for k, lag in enumerate((0.12, 0.06, 0.0)):
                tu = _clamp01(u - lag)
                sx = led_x + (dot_cx - led_x) * tu
                sy = led_y + (dot_cy - led_y) * tu - math.sin(tu * math.pi) * 92.0
                r = max(2, round(dot_r * (0.45 + 0.3 * k)))
                col = ORANGE if k < 2 else AMBER
                d.ellipse((round(sx - r), round(sy - r), round(sx + r), round(sy + r)), fill=col)

        if 0.76 <= p <= 0.90:
            bu = (p - 0.76) / 0.14
            r_in = round(dot_r + 3 + bu * 6)
            r_out = round(dot_r + 10 + bu * 10)
            for ang in (0, 90, 180, 270):
                rad = math.radians(ang)
                d.line(
                    (
                        round(dot_cx + math.cos(rad) * r_in),
                        round(dot_cy + math.sin(rad) * r_in),
                        round(dot_cx + math.cos(rad) * r_out),
                        round(dot_cy + math.sin(rad) * r_out),
                    ),
                    fill=AMBER,
                    width=2,
                )
        return img

    dot_home = p < 0.18
    eye_mode = "pill" if p < 0.52 else "sleep"
    led_scale = 1.3 if 0.50 <= p <= 0.64 else (0.7 if p > 0.75 else 1.0)
    led_x, led_y = _draw_neo_flat_kib(img, kib_cx, kib_cy, scale=scale, eye_mode=eye_mode, led_r_scale=led_scale)
    word_col = _lerp_rgb(WHITE, DIM, _clamp01((p - 0.55) / 0.35))
    dot_cx, dot_cy, dot_r = _draw_kiboto_wordmark(
        d, word_x, word_y, size=word_size, color=word_col, dot_color=AMBER, show_dot=dot_home
    )
    if 0.18 <= p < 0.52:
        u = _ease_in_out((p - 0.18) / 0.34)
        for k, lag in enumerate((0.10, 0.05, 0.0)):
            tu = _clamp01(u - lag)
            sx = dot_cx + (led_x - dot_cx) * tu
            sy = dot_cy + (led_y - dot_cy) * tu - math.sin(tu * math.pi) * 84.0
            r = max(2, round(dot_r * (0.45 + 0.3 * k)))
            d.ellipse((round(sx - r), round(sy - r), round(sx + r), round(sy + r)), fill=AMBER if k == 2 else ORANGE)
    if p >= 0.62:
        drain = _clamp01((p - 0.62) / 0.32)
        head_x = round(132 - drain * 118)
        d.line((head_x, 74, min(132, head_x + 42), 74), fill=_lerp_rgb(TEAL, BLACK, drain), width=2)
    return img


# ---------------------------------------------------------------------------
# 9. Kib HELLO -> kiboto Wink (Dock Companion Capsule)
# ---------------------------------------------------------------------------
def _scene_kib_hello(which: str, i: int, n: int) -> Image.Image:
    p = i / max(1, n - 1)
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)

    cap_box = (44, 18, 198, 154)
    rim_col = TEAL if (which == "startup" and p > 0.12) or (which == "shutdown" and p < 0.65) else CAPSULE_RIM
    d.rounded_rectangle(cap_box, radius=28, fill=NF_VISOR, outline=rim_col, width=2)
    pip_col = AMBER if (which == "startup" and p > 0.25) or (which == "shutdown" and p < 0.55) else DIM
    d.ellipse((178, 28, 188, 38), fill=pip_col)

    if which == "startup":
        if p < 0.20:
            eye_mode = "pill"
        elif p < 0.48:
            eye_mode = "wink"
        elif p < 0.68:
            eye_mode = "pill"
        else:
            eye_mode = "smile"
        _draw_neo_flat_kib(img, 121.0, 88.0, scale=1.52, eye_mode=eye_mode)

        if p < 0.44:
            u = _ease_out(min(1.0, p / 0.22))
            d.text((236, 44), "HELLO", font=font("bold", 60), fill=_lerp_rgb(BLACK, WHITE, u))
            if (i // 4) % 2 == 0:
                d.rectangle((454, 52, 464, 102), fill=TEAL)
        elif p < 0.56:
            u = (p - 0.44) / 0.12
            wx = round(236 + u * 336)
            d.rectangle((236, 78, wx, 84), fill=TEAL)
            d.rectangle((wx - 16, 78, wx, 84), fill=AMBER)
        else:
            u = _ease_out((p - 0.56) / 0.20)
            _draw_kiboto_wordmark(
                d, 236, 42, size=62, color=_lerp_rgb(BLACK, WHITE, u), dot_color=_lerp_rgb(BLACK, AMBER, u)
            )

        blocks = 10
        lit = round(blocks * _ease_out(_clamp01((p - 0.18) / 0.68)))
        for b in range(blocks):
            bx = 238 + b * 32
            col = (AMBER if b >= 7 else TEAL) if b < lit else LINE
            d.rounded_rectangle((bx, 126, bx + 24, 140), radius=3, fill=col)
        return img

    eye_mode = "wink" if p < 0.22 else "sleep"
    _draw_neo_flat_kib(img, 121.0, 88.0, scale=1.52, eye_mode=eye_mode, led_color=AMBER if p < 0.7 else DIM)
    if p < 0.62:
        fade = 1.0 - _clamp01((p - 0.45) / 0.17)
        d.text((236, 52), "GOODNIGHT", font=font("bold", 48), fill=_lerp_rgb(BLACK, WHITE, fade))
    else:
        fade = 1.0 - _clamp01((p - 0.68) / 0.30)
        _draw_kiboto_wordmark(
            d, 236, 44, size=60, color=_lerp_rgb(BLACK, SOFT, fade), dot_color=_lerp_rgb(BLACK, AMBER, fade)
        )
    blocks = 10
    lit = round(blocks * (1.0 - _ease_out(p)))
    for b in range(blocks):
        bx = 238 + b * 32
        col = (AMBER if b >= 7 else TEAL) if b < lit else LINE
        d.rounded_rectangle((bx, 126, bx + 24, 140), radius=3, fill=col)
    return img


_RENDERERS: dict[str, Callable[[str, int, int], Image.Image]] = {
    "tape_deck": _scene_tape_deck,
    "split_flap": _scene_split_flap,
    "cad_cutaway": _scene_cad_cutaway,
    "led_matrix": _scene_led_matrix,
    "vector_scope": _scene_vector_scope,
    "swiss_ribbon": _scene_swiss_ribbon,
    "kib_peek": _scene_kib_peek,
    "kib_spark": _scene_kib_spark,
    "kib_hello": _scene_kib_hello,
}


def scene_frames(choice: str, which: str, seconds: float = SCENE_SECONDS) -> Iterator[bytes]:
    """Yields 640 x 172 BGRX frames at SCENE_FPS for one of the 9 built-in OLED scenes."""
    fn = _RENDERERS.get(choice)
    if fn is None:
        return
    n = max(1, round(seconds * SCENE_FPS))
    for i in range(n):
        yield fn(which, i, n).tobytes("raw", "BGRX")
