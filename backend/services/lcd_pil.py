"""
The front LCD drawn with Pillow, without a browser.

The Chromium renderer screenshots the web dashboard. This one draws the same five
pages (overview, drive bays, network, array, clock) straight from the cached stats, so the
image needs no Chromium (about 600 MiB) and a frame costs a few milliseconds.

It follows the screen's choices in the Front panel app (fpfix-a): the page order is
front_screen.PAGES; Style "Big and clear" (layout.style "streamline") draws every page in
large type; the overview shows only the cards ticked under More (layout.vis); the colours
are the theme, "Your own colour" (lcd_custom_accent) and "Crisp white text"
(lcd_text_clarity). The app's "Showing now" is this very frame (preview_png).

The screen's look (fpstyle-a, ``lcd_screen_look`` in the household's preferences): Cards (today's pages,
the default) and Big and clear (layout.style "streamline") are drawn here; the seven whole-screen looks
(split-flap board, retro display, morning paper, pixel pet, oscilloscope, horizon, Swiss poster) are
drawn by lcd_looks from the rows built here (``page_items``): the overview's ticked cards in their order,
the drives, the network, the array and copy, or the time. A look that cannot hold every row shows them a
part at a time; the part turns with the page speed (front_screen.tick, ``parts_for``).

The screen is 640×172 landscape; the framebuffer is mounted portrait, so frames are
rotated a quarter turn clockwise before they are written (the web page does the
same with a CSS rotate).
"""

from __future__ import annotations

import io
import math
import re
import threading
import time
from datetime import datetime
from typing import Any

from PIL import Image, ImageDraw

from backend.services import collector_pace, lcd_looks
from backend.services.front_screen import PAGES as PAGE_IDS
from backend.services.lcd_looks import Item, Scene, font
from backend.services.lcd_looks import ink as _ink
from backend.services.lcd_looks import mix as _mix

WIDTH, HEIGHT = 640, 172
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
PAGE_NAMES = ("Overview", "Drive bays", "Network", "Array", "Clock")  # by index, as PAGE_IDS
CLEAR_FG = "#eaf1f8"  # "Crisp white text" on a dark theme (the web screen's --fg with text-clarity-on)

# Same palettes as the web LCD themes (frontend/src/styles/02-lcd-themes.css, 03-performance-a11y.css).
THEMES: dict[str, dict[str, str]] = {
    "cyber": {
        "bg": "#0b1118",
        "card": "#131b24",
        "card_hi": "#1c2734",
        "fg": "#eaf1f8",
        "muted": "#94a3b8",
        "ok": "#00f0ff",
        "ok2": "#25c2a0",
        "warn": "#ffb830",
        "crit": "#ff4757",
        "track": "#1e293b",
        "brand": "#00f0ff",
    },
    "amber": {
        "bg": "#120d04",
        "card": "#1f1708",
        "card_hi": "#2b200b",
        "fg": "#fef3c7",
        "muted": "#a67c29",
        "ok": "#ffbe40",
        "ok2": "#e09b20",
        "warn": "#ff8c00",
        "crit": "#e63946",
        "track": "#2a1f0a",
        "brand": "#ffbe40",
    },
    "emerald": {
        "bg": "#04120a",
        "card": "#082012",
        "card_hi": "#0c2e1a",
        "fg": "#e6fced",
        "muted": "#38b56f",
        "ok": "#3bf58b",
        "ok2": "#24d673",
        "warn": "#eab308",
        "crit": "#ef4444",
        "track": "#0e331f",
        "brand": "#3bf58b",
    },
    "sapphire": {
        "bg": "#070e17",
        "card": "#0c1929",
        "card_hi": "#132438",
        "fg": "#f0f7ff",
        "muted": "#6482a6",
        "ok": "#38bdf8",
        "ok2": "#0ea5e9",
        "warn": "#f59e0b",
        "crit": "#ef4444",
        "track": "#15263d",
        "brand": "#38bdf8",
    },
    "amethyst": {
        "bg": "#0e0717",
        "card": "#180e28",
        "card_hi": "#24153b",
        "fg": "#fbf7ff",
        "muted": "#b399cf",
        "ok": "#c084fc",
        "ok2": "#a855f7",
        "warn": "#fb923c",
        "crit": "#f43f5e",
        "track": "#26163d",
        "brand": "#c084fc",
    },
    "crimson": {
        "bg": "#14070a",
        "card": "#220c12",
        "card_hi": "#30131b",
        "fg": "#fff1f2",
        "muted": "#c48995",
        "ok": "#fb7185",
        "ok2": "#f43f5e",
        "warn": "#f59e0b",
        "crit": "#ef4444",
        "track": "#36141e",
        "brand": "#f43f5e",
    },
    "light": {
        "bg": "#f8fafc",
        "card": "#cbd5e1",
        "card_hi": "#dce4ed",
        "fg": "#0a0f1d",
        "muted": "#475569",
        "ok": "#0284c7",
        "ok2": "#059669",
        "warn": "#d97706",
        "crit": "#dc2626",
        "track": "#94a3b8",
        "brand": "#0284c7",
    },
}


def clear_text(prefs: dict | None) -> bool:
    """ "Crisp white text": on unless it was turned off, as on the web screen (lcd_text_clarity)."""
    return str((prefs or {}).get("lcd_text_clarity", "true")).strip().lower() not in ("false", "0", "off")


def own_accent(colors: dict[str, str], accent: str) -> dict[str, str]:
    """ "Your own colour" over a theme: every accent the screen draws takes it (rings, bars, labels, outlines,
    the page number), the quiet text and the empty part of rings and bars lean towards it, and warning and
    alert colours keep their meaning. Before, only the outlines followed it and the rings, bars and quiet text
    kept the theme's own colour (owner photo, 15 Dec)."""
    accent = accent.lower()
    return {
        "brand": accent,
        "ok": accent,
        "ok2": accent,
        "muted": _mix(accent, colors["muted"], 0.5),
        "track": _mix(accent, colors["bg"], 0.22),
    }


def palette(prefs: dict | None) -> dict[str, str]:
    """The theme the user picked for the LCD, with their accent colour if set. With "Crisp white
    text" a dark theme's letters are plain white and its colours stay on rings, bars and outlines
    (``clear``; _ink); the white theme keeps its dark ink."""
    prefs = prefs or {}
    theme = str(prefs.get("lcd_theme") or "cyber")
    colors = dict(THEMES.get(theme, THEMES["cyber"]))
    accent = str(prefs.get("lcd_custom_accent") or "").strip()
    if _HEX_COLOR.fullmatch(accent):
        colors.update(own_accent(colors, accent))
    clear = clear_text(prefs)
    if clear and theme in THEMES and theme != "light":
        colors["fg"] = CLEAR_FG
    colors["clear"] = "1" if clear else ""
    return colors


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------


def _w(draw: ImageDraw.ImageDraw, text: str, f) -> float:
    return draw.textlength(text, font=f)


def _fit(draw: ImageDraw.ImageDraw, text: str, f, max_w: float) -> str:
    """Shortens text with an ellipsis so it fits max_w pixels."""
    text = str(text)
    if _w(draw, text, f) <= max_w:
        return text
    while text and _w(draw, text + "…", f) > max_w:
        text = text[:-1]
    return text + "…" if text else ""


def _text(draw, xy, text, f, fill, max_w=None, anchor="la"):
    if max_w is not None:
        text = _fit(draw, text, f, max_w)
    draw.text(xy, text, font=f, fill=fill, anchor=anchor)


def _card(draw, box, c, outline=None):
    draw.rounded_rectangle(box, radius=6, fill=c["card"], outline=outline or c["card_hi"], width=1)


def _badge(draw, right_x, y, text, color, c, f=None):
    """A small outlined label ending at right_x. Returns its left edge."""
    f = f or font("mono_bold", 10)
    w = _w(draw, text, f) + 12
    draw.rounded_rectangle((right_x - w, y, right_x, y + 15), radius=3, fill=c["bg"], outline=color)
    draw.text((right_x - w / 2, y + 8), text, font=f, fill=_ink(color, c), anchor="mm")
    return right_x - w


def _bar(draw, box, pct, color, c):
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=2, fill=c["track"])
    pct = max(0.0, min(100.0, float(pct or 0)))
    if pct > 0:
        draw.rounded_rectangle((x0, y0, x0 + max(3, (x1 - x0) * pct / 100), y1), radius=2, fill=color)


def _ring(draw, center, radius, pct, color, c, width=7):
    cx, cy = center
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    draw.arc(box, 0, 360, fill=c["track"], width=width)
    pct = max(0.0, min(100.0, float(pct or 0)))
    if pct > 0:
        draw.arc(box, -90, -90 + 360 * pct / 100, fill=color, width=width)


def _level_color(pct: float, c: dict, warn=80, crit=92) -> str:
    if pct >= crit:
        return c["crit"]
    if pct >= warn:
        return c["warn"]
    return c["ok"]


def _num(value, default=0.0) -> float:
    try:
        v = float(value)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _rate(bytes_per_s: float) -> str:
    b = max(0.0, bytes_per_s)
    if b >= 1024**3:
        return f"{b / 1024**3:.1f} GB/s"
    if b >= 1024**2:
        return f"{b / 1024**2:.1f} MB/s"
    if b >= 1024:
        return f"{b / 1024:.0f} KB/s"
    return f"{b:.0f} B/s"


def _status_tone(status: str) -> str:
    """crit, warn or ok for the stats' status ("2 ALERT", "1 WARN", "5 OK")."""
    s = (status or "").upper()
    if "ALERT" in s or "CRIT" in s or "FAIL" in s:
        return "crit"
    return "warn" if "WARN" in s else "ok"


def _status_color(status: str, c: dict) -> str:
    return {"crit": c["crit"], "warn": c["warn"]}.get(_status_tone(status), c["ok2"])


def _local_now(layout: dict | None) -> datetime:
    """Now in the screen's time zone (layout.timezone), else the NAS's."""
    tz = None
    tz_name = (layout or {}).get("timezone")
    if tz_name:
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(str(tz_name))
        except Exception:
            tz = None
    return datetime.now(tz)


def _clock(layout: dict | None, now: datetime | None) -> str:
    layout = layout or {}
    if now is None:
        now = _local_now(layout)
    if str(layout.get("clock_format", "24")) == "12":
        return now.strftime("%I:%M %p").lstrip("0")
    return now.strftime("%H:%M")


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


def _header(draw, stats, page, c, now):
    name = str(stats.get("name") or "Kiboto")
    f_name = font("bold", 21)
    _text(draw, (12, 17), name, f_name, c["fg"], max_w=180, anchor="lm")
    x = 12 + min(180, _w(draw, name, f_name)) + 10
    lcd = stats.get("lcd") or {}
    status = str(stats.get("status") or "OK")
    sc = _status_color(status, c)
    if lcd.get("held") == "warning" and lcd.get("warning"):
        # a warning the Front screen app holds on the screen until someone looks (front_screen.py)
        status, sc = _fit(draw, str(lcd["warning"]), font("bold", 11), 150), c["crit"]
    f_st = font("bold", 11)
    sw = _w(draw, status, f_st) + 28
    draw.rounded_rectangle((x, 7, x + sw, 27), radius=10, fill=c["card"], outline=sc)
    draw.ellipse((x + 8, 13, x + 16, 21), fill=sc)
    draw.text((x + 20, 17), status, font=f_st, fill=_ink(sc, c), anchor="lm")

    if page != PAGE_IDS.index("clock"):  # the clock page has its own, big
        draw.text((WIDTH / 2, 17), _clock(stats.get("layout"), now), font=font("bold", 24), fill=c["fg"], anchor="mm")

    f_dot = font("bold", 9)
    shown = [p for p in (lcd.get("pages") or range(len(PAGE_IDS) - 1)) if isinstance(p, int)]
    for i, p in enumerate(shown):  # a dot for each page that turns, in the order chosen
        x0 = WIDTH - 12 - (len(shown) - i) * 18
        on = p == page
        draw.rounded_rectangle(
            (x0, 10, x0 + 14, 24),
            radius=3,
            fill=c["brand"] if on else c["card"],
            outline=c["brand"] if on else c["card_hi"],
        )
        draw.text((x0 + 7, 17), str(i + 1), font=f_dot, fill=c["bg"] if on else c["muted"], anchor="mm")


def _section_title(draw, title, badge, badge_color, c, y=48):
    draw.rectangle((12, y - 5, 15, y + 5), fill=c["brand"])
    _text(draw, (22, y), title.upper(), font("bold", 11), c["fg"], max_w=420, anchor="lm")
    if badge:
        _badge(draw, WIDTH - 12, y - 8, badge.upper(), badge_color, c)
    draw.line((12, y + 12, WIDTH - 12, y + 12), fill=c["card_hi"])


def _mod_storage(draw, box, stats, c):
    x0, top, cw, _bottom = box
    storage = stats.get("storage") or {}
    pct = _num(storage.get("pct"))
    _ring(draw, (x0 + 28, top + 50), 19, pct, _level_color(pct, c), c, width=6)
    draw.text((x0 + 28, top + 50), f"{pct:.0f}%", font=font("bold", 11), fill=c["fg"], anchor="mm")
    f_big, f_small = font("bold", 15), font("regular", 10)
    _text(draw, (x0 + cw - 8, top + 42), str(storage.get("used", "")), f_big, c["fg"], max_w=cw - 60, anchor="rm")
    _text(
        draw,
        (x0 + cw - 8, top + 60),
        "of " + str(storage.get("total", "")),
        f_small,
        c["muted"],
        max_w=cw - 60,
        anchor="rm",
    )


def _mod_cpu(draw, box, stats, c):
    x0, top, cw, _bottom = box
    cpu = stats.get("cpu") or {}
    util = _num(cpu.get("util"))
    temp = cpu.get("temp")
    _ring(draw, (x0 + 28, top + 50), 19, util, _level_color(util, c), c, width=6)
    draw.text((x0 + 28, top + 50), f"{util:.0f}%", font=font("bold", 11), fill=c["fg"], anchor="mm")
    temp_txt = f"{_num(temp):.0f}°C" if temp is not None else "--°C"
    temp_color = _level_color(_num(temp), c, warn=75, crit=90) if temp is not None else c["muted"]
    _text(draw, (x0 + cw - 8, top + 42), temp_txt, font("bold", 15), _ink(temp_color, c), anchor="rm")
    load = cpu.get("load_avg") or []
    if load:
        _text(draw, (x0 + cw - 8, top + 60), f"load {_num(load[0]):.2f}", font("regular", 10), c["muted"], anchor="rm")


def _mod_mem(draw, box, stats, c):
    x0, top, cw, _bottom = box
    mem = stats.get("mem") or {}
    mpct = _num(mem.get("pct"))
    _ring(draw, (x0 + 28, top + 50), 19, mpct, _level_color(mpct, c), c, width=6)
    draw.text((x0 + 28, top + 50), f"{mpct:.0f}%", font=font("bold", 11), fill=c["fg"], anchor="mm")
    _text(draw, (x0 + cw - 8, top + 42), f"{_num(mem.get('used_gb')):.1f}G", font("bold", 15), c["fg"], anchor="rm")
    _text(
        draw,
        (x0 + cw - 8, top + 60),
        f"of {_num(mem.get('total_gb')):.0f}G",
        font("regular", 10),
        c["muted"],
        anchor="rm",
    )


def _mod_fans(draw, box, stats, c):
    x0, top, cw, bottom = box
    f_small = font("regular", 10)
    # Fans arrive as RPM numbers (older payloads: {"label", "rpm"} objects)
    fans = []
    for j, fan in enumerate(stats.get("fans") or []):
        if isinstance(fan, dict):
            fans.append((str(fan.get("label") or fan.get("name") or f"Fan {j + 1}"), fan.get("rpm")))
        else:
            fans.append((f"Fan {j + 1}", fan))
    uptime = stats.get("uptime")
    show_uptime = bool(uptime) and uptime != "?"
    if not fans:
        _text(draw, (x0 + 8, top + 46), "n/a", font("bold", 15), c["muted"], anchor="lm")
    for j, (label, rpm) in enumerate(fans[: 2 if show_uptime else 3]):
        y = top + 30 + j * 15
        _text(draw, (x0 + 8, y), label, f_small, c["muted"], max_w=cw - 60, anchor="lm")
        rpm_txt = f"{_num(rpm):.0f} rpm" if rpm is not None else "--"
        _text(draw, (x0 + cw - 8, y), rpm_txt, f_small, c["fg"], anchor="rm")
    if show_uptime:
        _text(draw, (x0 + 8, bottom - 9), f"up {uptime}", f_small, c["muted"], max_w=cw - 16, anchor="lm")


def _mod_net(draw, box, stats, c):
    x0, top, cw, _bottom = box
    net = stats.get("net") or {}
    for j, (label, key) in enumerate((("RX", "rx_bytes_sec"), ("TX", "tx_bytes_sec"))):
        y = top + 40 + j * 22
        _text(draw, (x0 + 8, y), label, font("bold", 10), c["muted"], anchor="lm")
        _text(
            draw,
            (x0 + cw - 8, y),
            _rate(_num(net.get(key))),
            font("bold", 15),
            _ink(c["ok2"], c),
            max_w=cw - 34,
            anchor="rm",
        )


# the overview's cards by the web layout's module names, with their titles
_MODULES = {
    "metric-storage": ("STORAGE", _mod_storage),
    "metric-cpu": ("CPU", _mod_cpu),
    "metric-mem": ("MEMORY", _mod_mem),
    "metric-fans": ("FANS", _mod_fans),
    "metric-net": ("NETWORK I/O", _mod_net),
}
_DEFAULT_ORDER = ("metric-storage", "metric-cpu", "metric-mem", "metric-fans", "metric-net", "metric-disks")


def shown_cards(layout: dict | None) -> list[tuple[str, float]]:
    """Every card ticked under More (the drives too), in the layout's order, a compact one narrower."""
    layout = layout or {}
    raw_vis, raw_sizes, raw_order = layout.get("vis"), layout.get("sizes"), layout.get("order")
    vis = raw_vis if isinstance(raw_vis, dict) else {}
    sizes = raw_sizes if isinstance(raw_sizes, dict) else {}
    order = [m for m in (raw_order if isinstance(raw_order, list) else []) if m in _DEFAULT_ORDER]
    order = list(dict.fromkeys(order)) + [m for m in _DEFAULT_ORDER if m not in order]
    return [(m, 0.6 if sizes.get(m) == "compact" else 1.0) for m in order if vis.get(m) is not False]


def overview_plan(layout: dict | None) -> tuple[list[tuple[str, float]], bool]:
    """The overview's cards as the layout chosen in Settings says: shown ones only, in its order,
    a compact one narrower; and whether the drive strip is shown. The built-in renderer drew its
    five cards and the strip whatever was chosen (#71)."""
    every = shown_cards(layout)
    return [(m, u) for m, u in every if m in _MODULES], any(m == "metric-disks" for m, _u in every)


def _page_overview(draw, stats, c):
    cards, disks = overview_plan(stats.get("layout"))
    top, gap = 40, 6
    bottom = 120 if disks else HEIGHT - 6
    # a card taller than the usual 80 px (no drive strip) keeps its reading in the middle
    lift = max(0, (bottom - top - 80) // 2)
    if cards:
        units = sum(u for _m, u in cards)
        room = WIDTH - 24 - gap * (len(cards) - 1)
        x0 = 12.0
        for metric, unit in cards:
            cw = room * unit / units
            title, draw_module = _MODULES[metric]
            _card(draw, (x0, top, x0 + cw, bottom), c)
            _text(draw, (x0 + 8, top + 11), title, font("bold", 10), c["fg"], max_w=cw - 16, anchor="lm")
            draw_module(draw, (x0, top + lift, cw, bottom), stats, c)
            x0 += cw + gap
    if disks:
        _drive_strip(draw, stats.get("disks") or [], c, top=bottom + 6 if cards else top)


# "Big and clear" overview: storage, compute and the address, each as wide as today's when all show
_BIG_CARDS = (("storage", 150.0), ("compute", 170.0), ("ip", 284.0))


def streamline_plan(layout: dict | None) -> tuple[list[tuple[str, float]], list[str], bool]:
    """The "Big and clear" overview's cards for the ticked modules: storage; compute (CPU and memory,
    the ticked ones); the address with the network's speed. Widths fill the row; the drive strip as
    the overview's. Fans have no card of their own here (one reading at a time)."""
    cards, disks = overview_plan(layout)
    shown = {m for m, _u in cards}
    rows = [m for m in ("metric-cpu", "metric-mem") if m in shown]
    want = {"storage": "metric-storage" in shown, "compute": bool(rows), "ip": "metric-net" in shown}
    picked = [(name, w) for name, w in _BIG_CARDS if want[name]]
    return picked, rows, disks


def _big_storage(draw, box, stats, c, lift):
    x, top, w, bottom = box
    storage = stats.get("storage") or {}
    pct = _num(storage.get("pct"))
    _text(draw, (x + 8, top + 11), "STORAGE", font("bold", 10), c["fg"], anchor="lm")
    _ring(draw, (x + 32, top + lift + 50), 21, pct, _level_color(pct, c), c, width=7)
    draw.text((x + 32, top + lift + 50), f"{pct:.0f}%", font=font("bold", 12), fill=c["fg"], anchor="mm")
    num_w = w - 66
    _text(
        draw,
        (x + w - 8, top + lift + 40),
        str(storage.get("used", "")),
        font("bold", 15),
        c["fg"],
        max_w=num_w,
        anchor="rm",
    )
    total = "/ " + str(storage.get("total", ""))
    _text(draw, (x + w - 8, top + lift + 60), total, font("regular", 10), c["muted"], max_w=num_w, anchor="rm")


def _big_compute(draw, box, stats, c, lift, rows):
    x, top, w, bottom = box
    cpu = stats.get("cpu") or {}
    mem = stats.get("mem") or {}
    _text(draw, (x + 8, top + 11), "COMPUTE", font("bold", 10), c["fg"], anchor="lm")
    readings = {
        "metric-cpu": (
            "CPU",
            _num(cpu.get("util")),
            f"{_num(cpu.get('temp')):.0f}°C" if cpu.get("temp") is not None else "--°C",
        ),
        "metric-mem": (
            "MEMORY",
            _num(mem.get("pct")),
            f"{_num(mem.get('used_gb')):.1f}G" if mem.get("used_gb") is not None else "--",
        ),
    }
    first = top + lift + (30 if len(rows) > 1 else 43)  # one row sits in the middle
    for j, metric in enumerate(rows):
        label, value, sub_txt = readings[metric]
        y = first + j * 26
        _text(draw, (x + 8, y), label, font("regular", 10), c["muted"], anchor="lm")
        _text(draw, (x + w - 8, y), f"{value:.0f}%  {sub_txt}", font("bold", 10), c["fg"], anchor="rm")
        _bar(draw, (x + 8, y + 8, x + w - 8, y + 13), value, _level_color(value, c), c)


def _big_ip(draw, box, stats, c, lift):
    x, top, w, bottom = box
    net = stats.get("net") or {}
    _text(draw, (x + 8, top + 11), "IP ADDRESS", font("bold", 10), c["fg"], anchor="lm")
    ip_w = w - 16
    ip = str(stats.get("ip") or "0.0.0.0")
    size = 30
    while size > 14 and _w(draw, ip, font("bold", size)) > ip_w:
        size -= 2
    draw.text((x + w / 2, top + lift + 44), ip, font=font("bold", size), fill=_ink(c["brand"], c), anchor="mm")
    rates = f"TX: {_rate(_num(net.get('tx_bytes_sec')))}   RX: {_rate(_num(net.get('rx_bytes_sec')))}"
    _text(draw, (x + w / 2, top + lift + 68), rates, font("regular", 10), c["muted"], max_w=ip_w, anchor="mm")


def _page_streamline(draw, stats, c):
    """The "Big and clear" overview: storage, compute and the address in large type, then the
    drive strip; only the cards ticked under More, widened to fill the row (streamline_plan)."""
    cards, rows, disks = streamline_plan(stats.get("layout"))
    top, gap = 40, 6
    bottom = 120 if disks else HEIGHT - 6
    lift = max(0, (bottom - top - 80) // 2)
    if cards:
        room = WIDTH - 24 - gap * (len(cards) - 1)
        scale = room / sum(w for _n, w in cards)
        x = 12.0
        for name, weight in cards:
            w = weight * scale
            _card(draw, (x, top, x + w, bottom), c, outline=c["brand"] if name == "ip" else None)
            box = (x, top, w, bottom)
            if name == "storage":
                _big_storage(draw, box, stats, c, lift)
            elif name == "compute":
                _big_compute(draw, box, stats, c, lift, rows)
            else:
                _big_ip(draw, box, stats, c, lift)
            x += w + gap
    if disks:
        _drive_strip(draw, stats.get("disks") or [], c, top=bottom + 6 if cards else top)


# The words Drive Health uses for a verdict (drive_health.LABELS), coloured by how bad it is; the
# panel used to say FAIL/WARN/OK from the raw SMART health, which disagreed with the page.
_LABEL_TONE = {
    "now_replace": "crit",
    "now_other": "crit",
    "soon_replace": "warn",
    "soon_other": "warn",
    "watch": "warn",
    "ok": "ok2",
}
NEEDS_ATTENTION = ("now_replace", "now_other", "soon_replace", "soon_other")


def _disk_words(disk: dict) -> tuple[str, str]:
    """(words, tone: crit, warn, ok2 or muted) for a drive: its Drive Health label and score ("Replace
    soon 45"); a sleeping drive that is not in trouble says Asleep, one not judged yet says so."""
    from backend.drive_health import LABELS

    key = str(disk.get("health_label") or "unknown")
    if key not in LABELS:
        key = "unknown"
    if _asleep(disk) and key not in NEEDS_ATTENTION:
        return "Asleep", "muted"
    score = disk.get("health_score")
    words = LABELS[key] + (f" {int(score)}" if isinstance(score, (int, float)) and key != "unknown" else "")
    return words, _LABEL_TONE.get(key, "muted")


def _asleep(disk: dict) -> bool:
    return bool(disk.get("standby")) or str(disk.get("health") or "").lower() == "standby"


def _disk_state(disk: dict, c: dict) -> tuple[str, str]:
    """(words, colour) for a drive (_disk_words)."""
    words, tone = _disk_words(disk)
    return words, c[tone]


def _disk_temp(disk: dict) -> str:
    t = disk.get("temp")
    return f"{_num(t):.0f}°C" if t is not None else "--°C"


def _drive_strip(draw, disks, c, top):
    disks = [d for d in disks if isinstance(d, dict)][:6]
    if not disks:
        _text(draw, (12, top + 18), "No drives found", font("regular", 11), c["muted"], anchor="lm")
        return
    if HEIGHT - 6 - top > 60:  # the overview shows only the drives: the strip fills the screen
        _drive_tiles(draw, disks, c, top)
        return
    gap = 6
    w = (WIDTH - 24 - gap * (len(disks) - 1)) / len(disks)
    for i, d in enumerate(disks):
        x0 = 12 + i * (w + gap)
        label, color = _disk_state(d, c)
        _card(draw, (x0, top, x0 + w, HEIGHT - 6), c)
        draw.rectangle((x0, top + 4, x0 + 3, HEIGHT - 10), fill=color)
        _text(
            draw,
            (x0 + 10, top + 13),
            str(d.get("name") or d.get("dev") or "?"),
            font("bold", 12),
            c["fg"],
            max_w=w - 60,
            anchor="lm",
        )
        _text(draw, (x0 + w - 8, top + 13), _disk_temp(d), font("regular", 11), c["fg"], anchor="rm")
        _text(draw, (x0 + 10, top + 30), label, font("bold", 9), _ink(color, c), max_w=w - 16, anchor="lm")


def _drive_tiles(draw, disks, c, top, big=False):
    """A tall tile per drive: its name, its temperature large and its state (the overview with only
    the drives ticked, and the "Big and clear" bays page)."""
    gap = 6
    w = (WIDTH - 24 - gap * (len(disks) - 1)) / len(disks)
    bottom = HEIGHT - 6
    mid = (top + bottom) / 2
    for i, d in enumerate(disks):
        x0 = 12 + i * (w + gap)
        label, color = _disk_state(d, c)
        _card(draw, (x0, top, x0 + w, bottom), c)
        draw.rectangle((x0, top + 4, x0 + 3, bottom - 4), fill=color)
        cx = x0 + 2 + w / 2
        name = str(d.get("name") or d.get("dev") or "?")
        _text(draw, (cx, top + 16), name, font("bold", 16 if big else 14), c["fg"], max_w=w - 14, anchor="mm")
        _text(draw, (cx, mid + 4), _disk_temp(d), font("bold", 30 if big else 26), c["fg"], max_w=w - 10, anchor="mm")
        _text(
            draw, (cx, bottom - 15), label, font("bold", 13 if big else 11), _ink(color, c), max_w=w - 12, anchor="mm"
        )


def _bay_slots(stats: dict, disks: list[dict]) -> list[tuple[str, dict | None]]:
    """The tiles of the bays page: each bay of the chassis with its disk, then the M.2 drives when
    there is room (#71). Without the chassis's map, the plain list of disks as before."""
    plan = stats.get("drive_bays") or {}
    bays = plan.get("bays") if isinstance(plan, dict) else None
    if not isinstance(bays, list) or not bays or len(bays) > 8:
        return [(f"BAY {i + 1}", disks[i] if i < len(disks) else None) for i in range(max(6, min(8, len(disks))))]
    by_dev = {d.get("dev"): d for d in disks}
    tiles: list[tuple[str, dict | None]] = [
        (f"BAY {i + 1}", by_dev.get(dev) if dev else None) for i, dev in enumerate(bays)
    ]
    for dev in plan.get("m2") or []:
        if len(tiles) < 8 and dev in by_dev:
            tiles.append(("M.2", by_dev[dev]))
    return tiles


def _page_bays(draw, stats, c):
    disks = [d for d in (stats.get("disks") or []) if isinstance(d, dict)]
    tiles = _bay_slots(stats, disks)
    bad = [d for _label, d in tiles if d and d.get("health_label") in NEEDS_ATTENTION]
    if bad:
        _section_title(draw, "Drive bays & SMART", f"{len(bad)} need attention", c["warn"], c)
    else:
        _section_title(draw, "Drive bays & SMART", "All drives healthy", c["ok2"], c)
    slots = len(tiles)
    gap = 6
    w = (WIDTH - 24 - gap * (slots - 1)) / slots
    top = 68
    for i, (label, disk) in enumerate(tiles):
        x0 = 12 + i * (w + gap)
        _card(draw, (x0, top, x0 + w, HEIGHT - 6), c)
        _text(
            draw,
            (x0 + w / 2, top + 12),
            label,
            font("bold", 10),
            c["muted"] if disk else c["track"],
            anchor="mm",
        )
        cx, cy = x0 + w / 2, top + 38
        ring = c["fg"] if disk else c["track"]
        draw.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), outline=ring, width=2)
        draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=ring)
        if not disk:
            _text(draw, (cx, top + 64), "EMPTY", font("bold", 10), c["track"], anchor="mm")
            continue
        label, color = _disk_state(disk, c)
        _text(
            draw,
            (cx, top + 62),
            str(disk.get("name") or disk.get("dev") or "?"),
            font("bold", 11),
            c["fg"],
            max_w=w - 10,
            anchor="mm",
        )
        _text(draw, (cx, top + 77), _disk_temp(disk), font("regular", 10), c["fg"], anchor="mm")
        _text(draw, (cx, top + 90), label, font("bold", 9), _ink(color, c), max_w=w - 8, anchor="mm")


class _Peaks:
    """Highest network rate seen since start, for the network page."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rx = 0.0
        self.tx = 0.0

    def update(self, rx: float, tx: float) -> tuple[float, float]:
        with self.lock:
            self.rx = max(self.rx, rx)
            self.tx = max(self.tx, tx)
            return self.rx, self.tx


PEAKS = _Peaks()
_LINK_BYTES = 10e9 / 8  # bars are scaled to a 10 GbE link


def _link_pct(rate: float) -> float:
    """A rate as a bar's percent: a square-root scale, so everyday rates show next to a 10 GbE ceiling."""
    return 100 * math.sqrt(min(1.0, max(0.0, rate) / _LINK_BYTES))


def _page_network(draw, stats, c):
    net = stats.get("net") or {}
    rx, tx = _num(net.get("rx_bytes_sec")), _num(net.get("tx_bytes_sec"))
    peak_rx, peak_tx = PEAKS.update(rx, tx)
    ifaces = net.get("interfaces") or {}
    badge = f"{len(ifaces)} interface{'s' if len(ifaces) != 1 else ''}" if ifaces else "Interface live"
    _section_title(draw, "Network & storage I/O", badge, c["ok2"], c)
    rows = (("INBOUND (RX)", rx, peak_rx, c["ok2"]), ("OUTBOUND (TX)", tx, peak_tx, c["ok"]))
    for j, (label, rate, peak, color) in enumerate(rows):
        y0 = 68 + j * 51
        _card(draw, (12, y0, WIDTH - 12, y0 + 45), c)
        _text(draw, (24, y0 + 14), label, font("bold", 11), _ink(color, c), anchor="lm")
        _text(draw, (WIDTH - 24, y0 + 14), _rate(rate), font("mono_bold", 17), c["fg"], anchor="rm")
        _bar(draw, (24, y0 + 26, WIDTH - 24, y0 + 30), _link_pct(rate), color, c)
        _text(draw, (24, y0 + 38), f"Peak: {_rate(peak)}", font("mono", 9), c["muted"], anchor="lm")
        _text(draw, (WIDTH - 24, y0 + 38), "Scale: 10 GbE", font("mono", 9), c["muted"], anchor="rm")


def _page_array(draw, stats, c):
    unraid = stats.get("unraid") or {}
    available = bool(unraid.get("available"))
    state = str(unraid.get("state") or ("STANDALONE" if not available else "UNKNOWN"))
    healthy = unraid.get("is_healthy", True)
    _section_title(draw, "Array & media ingest", "Unraid" if available else "Standalone", c["ok2"], c)

    y0 = 68
    _card(draw, (12, y0, WIDTH - 12, y0 + 45), c)
    _text(draw, (24, y0 + 11), "ARRAY STATUS", font("bold", 11), c["fg"], anchor="lm")
    _badge(draw, WIDTH - 24, y0 + 4, state.upper(), c["ok2"] if healthy else c["crit"], c)
    dk = unraid.get("disks") or {}
    _text(
        draw,
        (24, y0 + 25),
        f"Disks: {dk.get('total', 0)} assigned • {dk.get('disabled', 0)} disabled • {dk.get('missing', 0)} missing",
        font("regular", 10),
        c["muted"],
        max_w=WIDTH - 48,
        anchor="lm",
    )
    pc = unraid.get("parity_check") or {}
    mover = unraid.get("mover") or {}
    if pc.get("active"):
        label = f"Parity check {_num(pc.get('progress_pct')):.0f}%" + (" (paused)" if pc.get("paused") else "")
        pct = _num(pc.get("progress_pct"))
    elif mover.get("active"):
        total = _num(mover.get("total_files"))
        done = total - _num(mover.get("remain_files"))
        label, pct = "Mover running", (100 * done / total if total else 0)
    else:
        label, pct = "Parity check idle", 0
    _text(draw, (24, y0 + 36), label, font("regular", 9), c["fg"], anchor="lm")
    _bar(draw, (200, y0 + 34, WIDTH - 24, y0 + 38), pct, c["ok"], c)

    y1 = y0 + 51
    _card(draw, (12, y1, WIDTH - 12, HEIGHT - 6), c)
    copy = stats.get("copy_state") or {}
    active = bool(copy.get("active"))
    _text(draw, (24, y1 + 11), "MEDIA INGEST", font("bold", 11), c["fg"], anchor="lm")
    _badge(draw, WIDTH - 24, y1 + 4, "COPYING" if active else "IDLE", c["ok"] if active else c["ok2"], c)
    slots = stats.get("media_slots") or {}

    def slot(name):
        s = slots.get(name) or {}
        size = _num(s.get("size"))
        return f"{name.upper()}: {f'{size / 1e9:.0f} GB' if size else 'empty'}"

    detail = str(copy.get("status") or "") if active else f"{slot('sd')} • {slot('tf')}"
    _text(draw, (24, y1 + 26), detail, font("regular", 10), c["muted"], max_w=WIDTH - 48, anchor="lm")
    if active:
        _bar(draw, (24, y1 + 36, WIDTH - 24, y1 + 40), _num(copy.get("progress")), c["ok"], c)


def _page_clock(draw, stats, c, now: datetime | None = None):
    """The clock page: the time, big, and the day (the night's page, frontcv-a)."""
    now = now or datetime.now()
    draw.text((WIDTH / 2, 92), _clock(stats.get("layout"), now), font=font("mono_bold", 76), fill=c["fg"], anchor="mm")
    draw.text((WIDTH / 2, 150), now.strftime("%a %d %b"), font=font("regular", 17), fill=c["muted"], anchor="mm")


def _page_bays_big(draw, stats, c):
    """ "Big and clear" bays: the drives in the bays (empty bays left out), each large."""
    disks = [d for d in (stats.get("disks") or []) if isinstance(d, dict)]
    drives = [d for _label, d in _bay_slots(stats, disks) if d][:6]
    bad = [d for d in drives if d.get("health_label") in NEEDS_ATTENTION]
    if bad:
        _section_title(draw, "Drive bays & SMART", f"{len(bad)} need attention", c["warn"], c)
    else:
        _section_title(draw, "Drive bays & SMART", "All drives healthy", c["ok2"], c)
    if drives:
        _drive_tiles(draw, drives, c, 68, big=True)
    else:
        _text(draw, (WIDTH / 2, 118), "No drives found", font("bold", 18), c["muted"], anchor="mm")


def _halves(draw, c, items):
    """Two large readings side by side under the section title: (title, words, colour, bar % or None)."""
    half = (WIDTH - 24 - 6) / 2
    for j, (title, words, color, pct) in enumerate(items):
        x0 = 12 + j * (half + 6)
        _card(draw, (x0, 68, x0 + half, HEIGHT - 6), c)
        _text(draw, (x0 + 14, 84), title, font("bold", 12), _ink(color, c), max_w=half - 28, anchor="lm")
        _text(draw, (x0 + half / 2, 116), words, font("mono_bold", 32), c["fg"], max_w=half - 24, anchor="mm")
        if pct is not None:
            _bar(draw, (x0 + 14, 146, x0 + half - 14, 152), pct, color, c)


def _page_network_big(draw, stats, c):
    """ "Big and clear" network: the speed in and out, large."""
    net = stats.get("net") or {}
    rx, tx = _num(net.get("rx_bytes_sec")), _num(net.get("tx_bytes_sec"))
    PEAKS.update(rx, tx)
    ifaces = net.get("interfaces") or {}
    badge = f"{len(ifaces)} interface{'s' if len(ifaces) != 1 else ''}" if ifaces else "Interface live"
    _section_title(draw, "Network & storage I/O", badge, c["ok2"], c)
    _halves(
        draw,
        c,
        (("INBOUND (RX)", _rate(rx), c["ok2"], _link_pct(rx)), ("OUTBOUND (TX)", _rate(tx), c["ok"], _link_pct(tx))),
    )


def _page_array_big(draw, stats, c):
    """ "Big and clear" array and card copy: the array's state and the copy's progress, large."""
    unraid = stats.get("unraid") or {}
    available = bool(unraid.get("available"))
    state = str(unraid.get("state") or ("STANDALONE" if not available else "UNKNOWN")).upper()
    healthy = unraid.get("is_healthy", True)
    _section_title(draw, "Array & media ingest", "Unraid" if available else "Standalone", c["ok2"], c)
    pc = unraid.get("parity_check") or {}
    copy = stats.get("copy_state") or {}
    active = bool(copy.get("active"))
    progress = _num(copy.get("progress"))
    _halves(
        draw,
        c,
        (
            (
                "ARRAY STATUS",
                state,
                c["ok2"] if healthy else c["crit"],
                _num(pc.get("progress_pct")) if pc.get("active") else None,
            ),
            ("MEDIA INGEST", f"{progress:.0f}%" if active else "IDLE", c["ok"], progress if active else None),
        ),
    )


# each page's drawing by its name (front_screen.PAGES: one order for the device, the app and the preview)
_PAGE_DRAW = {
    "overview": _page_overview,
    "drives": _page_bays,
    "network": _page_network,
    "copy": _page_array,
    "clock": _page_clock,
}
# Style "Big and clear" (layout.style "streamline"): every page in large type, not only the overview
_BIG_DRAW = {
    **_PAGE_DRAW,
    "overview": _page_streamline,
    "drives": _page_bays_big,
    "network": _page_network_big,
    "copy": _page_array_big,
}
_PAGES = tuple(_PAGE_DRAW[p] for p in PAGE_IDS)


def big_and_clear(stats: dict | None) -> bool:
    """Style "Big and clear" (the layout's "streamline") was chosen for the screen."""
    return str(((stats or {}).get("layout") or {}).get("style") or "classic") == "streamline"


def page_drawer(page: int, big: bool = False):
    """The drawing for page index `page` (front_screen.PAGES order) in the chosen style."""
    return (_BIG_DRAW if big else _PAGE_DRAW)[PAGE_IDS[page % len(PAGE_IDS)]]


# ---------------------------------------------------------------------------
# Looks (fpstyle-a): Cards and Big and clear here, the others in lcd_looks
# ---------------------------------------------------------------------------

LOOK_PREF = "lcd_screen_look"  # the household's choice (client preferences); none = Cards or Big and clear
LOOK_IDS = ("cards", "big", *lcd_looks.LOOKS)  # the gallery's order


def look_of(stats: dict | None, prefs: dict | None) -> str:
    """The look the screen draws: a whole-screen look the household chose, else Cards or Big and clear
    as the layout's style says (so nothing changed for anyone until they chose)."""
    chosen = str((prefs or {}).get(LOOK_PREF) or "")
    if chosen in lcd_looks.LOOKS:
        return chosen
    return "big" if big_and_clear(stats) else "cards"


def _tone(pct: float, warn: float = 80, crit: float = 92) -> str:
    return "crit" if pct >= crit else "warn" if pct >= warn else "ok"


def _worse(*tones: str) -> str:
    return next((t for t in ("crit", "warn") if t in tones), "ok")


_SIZE = re.compile(r"\s*([0-9.]+)\s*([KMGTP]?)B?\s*$", re.I)


def _gb(text: Any) -> float | None:
    """ "15TB" -> 15000.0 (GB), as read_storage writes sizes; None when it is not a size."""
    m = _SIZE.match(str(text or ""))
    if not m:
        return None
    return _num(m.group(1)) * {"": 1e-9, "K": 1e-6, "M": 1e-3, "G": 1.0, "T": 1e3, "P": 1e6}[m.group(2).upper()]


def _free(storage: dict) -> str:
    """What is left of the storage ("8TB"), from the used and total sizes; "" when they are unknown."""
    used, total = _gb(storage.get("used")), _gb(storage.get("total"))
    if used is None or total is None or total <= 0:
        return ""
    left = max(0.0, total - used)
    return f"{left / 1000:.0f}TB" if left >= 1000 else f"{left:.0f}GB"


def _item_storage(stats: dict, unit: float) -> Item:
    storage = stats.get("storage") or {}
    pct = _num(storage.get("pct"))
    free = _free(storage)
    detail = f"{free} FREE" if free else f"OF {storage.get('total', '')}".strip()
    return Item("storage", "STORAGE", f"{pct:.0f}%", detail, pct, _tone(pct), unit, "storage", free=free)


def _item_cpu(stats: dict, unit: float) -> Item:
    cpu = stats.get("cpu") or {}
    util, temp = _num(cpu.get("util")), cpu.get("temp")
    hot = _tone(_num(temp), 75, 90) if temp is not None else "ok"
    detail = f"{_num(temp):.0f}°C" if temp is not None else "--°C"
    return Item("cpu", "CPU", f"{util:.0f}%", detail, util, _worse(_tone(util), hot), unit, "cpu")


def _item_mem(stats: dict, unit: float) -> Item:
    mem = stats.get("mem") or {}
    pct = _num(mem.get("pct"))
    detail = f"{_num(mem.get('used_gb')):.1f}G OF {_num(mem.get('total_gb')):.0f}G"
    return Item("mem", "MEMORY", f"{pct:.0f}%", detail, pct, _tone(pct), unit, "mem")


def _item_fans(stats: dict, unit: float) -> Item:
    rpms = []
    for fan in stats.get("fans") or []:
        rpm = fan.get("rpm") if isinstance(fan, dict) else fan
        if rpm is not None:
            rpms.append(_num(rpm))
    n = len(stats.get("fans") or [])
    uptime = stats.get("uptime")
    detail = f"UP {uptime}".upper() if uptime and uptime != "?" else f"{n} FAN{'S' if n != 1 else ''}"
    value = f"{max(rpms):.0f} RPM" if rpms else "N/A"
    return Item("fans", "FANS", value, detail, None, "ok" if rpms else "muted", unit)


def _item_net(stats: dict, unit: float) -> Item:
    net = stats.get("net") or {}
    rx, tx = _num(net.get("rx_bytes_sec")), _num(net.get("tx_bytes_sec"))
    return Item("net", "NETWORK", _rate(rx), f"OUT {_rate(tx)}", _link_pct(max(rx, tx)), "ok", unit, "tx")


def _drive_list(stats: dict) -> list[dict]:
    return [d for d in (stats.get("disks") or []) if isinstance(d, dict)]


def _star(disk: dict) -> tuple[str, str, bool]:
    _words, tone = _disk_words(disk)
    return (str(disk.get("name") or disk.get("dev") or "?"), "ok" if tone == "ok2" else tone, _asleep(disk))


def _item_disks(stats: dict, unit: float) -> Item:
    drives = _drive_list(stats)
    if not drives:
        return Item("disks", "DRIVES", "0", "NO DRIVES", None, "muted", unit)
    bad = [d for d in drives if d.get("health_label") in NEEDS_ATTENTION]
    asleep = sum(1 for d in drives if _asleep(d))
    stars = tuple(_star(d) for d in drives)
    tone = _worse(*(t for _n, t, _a in stars))
    if bad:
        detail = f"{len(bad)} NEED{'S' if len(bad) == 1 else ''} A LOOK"
    else:
        detail = f"OK, {asleep} ASLEEP" if asleep else "ALL HEALTHY"
    return Item("disks", "DRIVES", str(len(drives)), detail, None, tone if bad else "ok", unit, stars=stars)


_ITEMS = {
    "metric-storage": _item_storage,
    "metric-cpu": _item_cpu,
    "metric-mem": _item_mem,
    "metric-fans": _item_fans,
    "metric-net": _item_net,
    "metric-disks": _item_disks,
}


def page_items(stats: dict, page: str, now: datetime) -> list[Item]:
    """The rows a whole-screen look draws for a page: the overview's ticked cards in their order (a
    warning held on the screen first), each drive, the network, the array and card copy, or the time."""
    if page == "overview":
        rows = [_ITEMS[m](stats, u) for m, u in shown_cards(stats.get("layout"))]
        lcd = stats.get("lcd") or {}
        if lcd.get("held") == "warning" and lcd.get("warning"):
            rows.insert(0, Item("alert", "WARNING", "!", str(lcd["warning"]).upper(), None, "crit"))
        return rows
    if page == "drives":
        drives = [d for _label, d in _bay_slots(stats, _drive_list(stats)) if d]
        rows = []
        for d in drives:
            words, _tone_key = _disk_words(d)
            name, tone, asleep = _star(d)
            rows.append(
                Item("drive", name.upper(), _disk_temp(d), words.upper(), None, tone, stars=((name, tone, asleep),))
            )
        return rows
    if page == "network":
        net = stats.get("net") or {}
        rx, tx = _num(net.get("rx_bytes_sec")), _num(net.get("tx_bytes_sec"))
        peak_rx, peak_tx = PEAKS.update(rx, tx)
        return [
            Item("rx", "IN", _rate(rx), f"PEAK {_rate(peak_rx)}", _link_pct(rx), "ok", series="rx"),
            Item("tx", "OUT", _rate(tx), f"PEAK {_rate(peak_tx)}", _link_pct(tx), "ok", series="tx"),
        ]
    if page == "copy":
        unraid = stats.get("unraid") or {}
        pc = unraid.get("parity_check") or {}
        copy = stats.get("copy_state") or {}
        active = bool(copy.get("active"))
        progress = _num(copy.get("progress"))
        if unraid.get("available"):
            disks = (unraid.get("disks") or {}).get("total", 0)
            state, detail = str(unraid.get("state") or "UNKNOWN").upper(), f"{disks} DISKS"
        else:
            state, detail = "N/A", "STANDALONE"
        parity = _num(pc.get("progress_pct")) if pc.get("active") else None
        tone = "ok" if unraid.get("is_healthy", True) else "crit"
        doing = str(copy.get("status") or "").upper() if active else "NOTHING TO COPY"
        return [
            Item("array", "ARRAY", state, detail, parity, tone),
            Item("copy", "COPY", f"{progress:.0f}%" if active else "IDLE", doing, progress if active else None),
        ]
    return [Item("time", "TIME", _clock(stats.get("layout"), now), now.strftime("%a %d %b").upper())]


def _scope_values(stats: dict) -> dict[str, float]:
    """The readings the oscilloscope keeps, as percents (network on the link's square-root scale)."""
    net = stats.get("net") or {}
    return {
        "cpu": _num((stats.get("cpu") or {}).get("util")),
        "mem": _num((stats.get("mem") or {}).get("pct")),
        "storage": _num((stats.get("storage") or {}).get("pct")),
        "rx": _link_pct(_num(net.get("rx_bytes_sec"))),
        "tx": _link_pct(_num(net.get("tx_bytes_sec"))),
    }


def _held_warning(stats: dict) -> bool:
    lcd = stats.get("lcd") or {}
    return lcd.get("held") == "warning" and bool(lcd.get("warning"))


def parts_for(stats: dict | None, page: int, prefs: dict | None = None, now: datetime | None = None) -> int:
    """How many parts the page has in the chosen look (1 for Cards, Big and clear and a held warning)."""
    stats = stats or {}
    prefs = prefs if prefs is not None else stats.get("client_preferences")
    look = look_of(stats, prefs)
    if look not in lcd_looks.LOOKS or _held_warning(stats):
        return 1
    name = PAGE_IDS[int(_num(page)) % len(PAGE_IDS)]
    rows = page_items(stats, name, now or _local_now(stats.get("layout")))
    return len(lcd_looks.split(rows, lcd_looks.LOOKS[look]))


def scene_for(stats: dict, page: int, c: dict, now: datetime | None, part: int, look: str) -> Scene:
    """What a whole-screen look draws for this page and part."""
    layout = stats.get("layout") or {}
    now = now or _local_now(layout)
    name = PAGE_IDS[page % len(PAGE_IDS)]
    rows = page_items(stats, name, now)
    parts = lcd_looks.split(rows, lcd_looks.LOOKS[look])
    k = 0 if _held_warning(stats) else int(_num(part)) % len(parts)  # a held warning is on the first part
    status = str(stats.get("status") or "OK")
    tone = _status_tone(status)
    drives = _drive_list(stats)
    lcd = stats.get("lcd") or {}
    return Scene(
        c=c,
        items=parts[k],
        name=str(stats.get("name") or "Kiboto"),
        status=status,
        status_tone=tone,
        warning=str(lcd.get("warning") or "") if _held_warning(stats) else "",
        time=_clock(layout, now),
        date=now.strftime("%a %d %b").upper(),
        long_date=now.strftime("%A %d %B").replace(" 0", " "),
        hour=now.hour,
        page=name,
        part=k,
        parts=len(parts),
        hero=name == "clock",
        night=lcd.get("held") == "night" or now.hour >= 22 or now.hour < 7,
        idle=bool(drives) and all(_asleep(d) for d in drives),
        all_items=rows,
    )


def render_frame(
    stats: dict | None,
    page: int | None = None,
    now: datetime | None = None,
    prefs: dict | None = None,
    part: int = 0,
    look: str | None = None,
) -> Image.Image:
    """One 640×172 landscape LCD frame (RGB) for the given stats and page, in the chosen look (or `look`),
    part `part` of the page where the look shows it in parts."""
    stats = stats or {}
    if page is None:
        page = (stats.get("lcd") or {}).get("page", 0)
    page = int(_num(page)) % len(_PAGES)
    prefs = prefs if prefs is not None else stats.get("client_preferences")
    c = palette(prefs)
    look = look if look in LOOK_IDS else look_of(stats, prefs)
    img = Image.new("RGB", (WIDTH, HEIGHT), c["bg"])
    draw = ImageDraw.Draw(img)
    try:
        lcd_looks.SCOPE.note(_scope_values(stats))  # the oscilloscope's ten minutes, whatever look is on
        if look in lcd_looks.LOOKS:
            lcd_looks.LOOKS[look].draw(draw, scene_for(stats, page, c, now, part, look))
            return img
        _header(draw, stats, page, c, now)
        draw_page = page_drawer(page, look == "big")
        if draw_page is _page_clock:
            _page_clock(draw, stats, c, now)
        else:
            draw_page(draw, stats, c)
    except Exception as exc:  # a bad value must not blank the screen
        _text(draw, (12, 90), f"Display error: {exc}", font("regular", 11), c["crit"], max_w=WIDTH - 24, anchor="lm")
    return img


def to_framebuffer(img: Image.Image) -> Image.Image:
    """Rotates a landscape frame a quarter turn clockwise for the portrait framebuffer."""
    return img.transpose(Image.Transpose.ROTATE_270)


def preview_png(
    stats: dict | None, page: int | None = None, prefs: dict | None = None, part: int = 0, look: str | None = None
) -> bytes:
    buf = io.BytesIO()
    render_frame(stats, page, prefs=prefs, part=part, look=look).save(buf, "PNG", optimize=True)
    return buf.getvalue()


PREVIEW_SECS = 1.0  # the app asks for "Showing now" with each live reading: one drawing a second at most
_PREVIEWS: dict[str, tuple[float, bytes]] = {}
_PREVIEWS_LOCK = threading.Lock()


def cached_preview(
    stats: dict | None,
    page: int | None,
    prefs: dict | None,
    now: float | None = None,
    part: int = 0,
    look: str | None = None,
) -> bytes:
    """preview_png for the Front panel app, kept PREVIEW_SECS for the same page, part, look, readings and
    choices (several open windows and the gallery's pictures share one drawing)."""
    now = time.monotonic() if now is None else now
    stats_key = sorted((stats or {}).items(), key=lambda kv: str(kv[0]))
    key = repr((page, part, look, stats_key, sorted((prefs or {}).items(), key=lambda kv: str(kv[0]))))
    with _PREVIEWS_LOCK:
        hit = _PREVIEWS.get(key)
        if hit is not None and now - hit[0] < PREVIEW_SECS:
            return hit[1]
    png = preview_png(stats, page, prefs=prefs, part=part, look=look)
    with _PREVIEWS_LOCK:
        for k in [k for k, (at, _png) in _PREVIEWS.items() if now - at >= PREVIEW_SECS]:
            del _PREVIEWS[k]
        _PREVIEWS[key] = (now, png)
    return png


def seconds_to_next_minute(now: float | None = None) -> float:
    """Time until the clock on the LCD changes (a little after the minute turns)."""
    now = time.time() if now is None else now
    return 60.0 - (now % 60.0) + 0.05


def _note_parts(state: Any, stats: dict, page: int) -> int:
    """Tells the page turner how many parts the page has in the chosen look (front_screen.tick turns
    them before the page); returns the part to draw."""
    lcd = getattr(state, "lcd", None)
    if lcd is None or not hasattr(lcd, "part"):
        return 0
    n = parts_for(stats, page)
    with lcd.lock:
        lcd.parts = n
        return int(lcd.part) % n


# An idle box (hwidle-1): numbers that only moved (a CPU percent, a network rate) are drawn at most this
# often; everything else (a page or part that turns, the minute, a warning, a status, a setting) at once
VALUES_IDLE_S = 10.0


# Compare the readings used by the screen and keep power changes immediate. The app inventory,
# the event history and the detailed fan controls can be large and change on every sample, even on an idle box.
_SCREEN_FIELDS = (
    "name",
    "status",
    "ip",
    "storage",
    "cpu",
    "mem",
    "fans",
    "copy_state",
    "media_slots",
    "uptime",
    "disks",
    "drive_bays",
    "layout",
    "unraid",
    "lcd",
    "ups",
    "client_preferences",
)


def _screen_values(stats: dict) -> dict:
    """Values to compare, without the dashboard's formatted speeds or per-interface counters.

    The screen uses the two numeric rates and the number of interfaces. The same rate as text
    ("1 KB/s", "2 KB/s", ...) would turn every idle sample into an immediate change of words.
    """
    values = {k: stats[k] for k in _SCREEN_FIELDS if k in stats}
    net = stats.get("net") or {}
    values["net"] = (net.get("rx_bytes_sec"), net.get("tx_bytes_sec"))
    values["interfaces"] = str(len(net.get("interfaces") or {}))
    return values


def _without_numbers(v: Any) -> Any:
    """The readings with every number blanked: what is left changes when the screen says something else."""
    if isinstance(v, dict):
        return {str(k): _without_numbers(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_without_numbers(x) for x in v]
    return 0 if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def _at_once_key(stats: dict, page: int, part: int) -> tuple:
    """What the screen must show as soon as it changes."""
    settings = [repr(stats.get(k)) for k in ("layout", "client_preferences")]  # their numbers are choices
    said = repr(sorted(_without_numbers(stats).items()))
    return (page, part, time.strftime("%Y%m%d%H%M"), *settings, said)


def run_loop(fb: Any, max_wait_s: float, screen_off, state, clock=time.monotonic) -> None:
    """
    Draws frames until shutdown. The loop sleeps on the LCD's own wake-up event
    (state.lcd_wake), set by each new stats sample, a page change, a button press, an
    alert or a theme change, and otherwise wakes when the clock's minute turns (at most
    max_wait_s apart). A frame is written only when it differs from the last one. On an
    idle box, readings that only moved are drawn at most every VALUES_IDLE_S (hwidle-1).
    """
    wake = getattr(state, "lcd_wake", None) or state.ui_wake
    prev = None
    prev_key = None
    prev_at_once = None
    drawn_at = 0.0
    blanked = False
    while not state.shutting_down:
        blanked = screen_off(fb, blanked)
        state.lcd_blanked = blanked  # the stats loop then stops waking it every sample (PERF-20)
        if blanked:
            prev = None
            prev_key = prev_at_once = None  # lit again: drawn at once
            # a button press, a page change or an alert sets the wake event; the blanking schedule
            # changes on the minute (PERF-16, not a poll every second)
            if wake.wait(min(max_wait_s, seconds_to_next_minute())):
                wake.clear()
            continue
        with state.lock:
            stats = dict(state.cached_stats or {})
            page = state.current_lcd_page
        part = _note_parts(state, stats, page)
        # the same values on the same page in the same minute draw the same frame: skip the render
        # (PERF-16); the minute is part of it for the clock
        values = _screen_values(stats)
        at_once = _at_once_key(values, page, part)
        key = (at_once, repr(values))
        now = clock()
        if key != prev_key and (
            at_once != prev_at_once or collector_pace.busy(stats) or now - drawn_at >= VALUES_IDLE_S
        ):
            frame = to_framebuffer(render_frame(stats, page, part=part))
            raw = frame.tobytes()
            if raw != prev:
                fb.write_image(frame)
                prev = raw
            prev_key, prev_at_once, drawn_at = key, at_once, now
        timeout = min(max_wait_s, seconds_to_next_minute())
        if key != prev_key:  # moved readings wait for their turn
            timeout = min(timeout, max(0.05, VALUES_IDLE_S - (now - drawn_at)))
        if wake.wait(timeout):
            wake.clear()
