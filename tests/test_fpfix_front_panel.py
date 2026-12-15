"""fpfix-a: the Front panel app's screen is the device's own frame, and every tool under More changes it.

- One page order: front_screen.PAGES is the device's (lcd_pil draws page i as PAGES[i]), the app's
  (front-screen-app.js PAGES) and the preview's; the order and the pages that turn are the same table
  for the server and the app (frontend/src/__tests__/fixtures/lcd_page_order.json).
- Every page, in both styles and every colour theme, is a 640x172 frame; "Big and clear" draws every
  page in large type (the clock page is large in both).
- Each control left under More changes what lcd_pil draws: the overview's ticks and presets, the card
  sizes, "Your own colour", "Crisp white text", the clock's 12/24 hours; the start-up animation changes
  what the device plays.
- GET /api/lcd/preview.png draws from the last live readings at most once a second per page.
"""

import io
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from backend.services import front_screen, lcd_pil

ROOT = Path(__file__).resolve().parents[1]
ORDER_CASES = json.loads((ROOT / "frontend/src/__tests__/fixtures/lcd_page_order.json").read_text())
AT = datetime(2026, 12, 15, 9, 5)
MODULES = ("metric-storage", "metric-cpu", "metric-mem", "metric-fans", "metric-net", "metric-disks")

STATS = {
    "name": "Office NAS",
    "status": "3 OK",
    "ip": "192.0.2.10",
    "storage": {"used": "15TB", "total": "23TB", "pct": 65},
    "cpu": {"temp": 64, "util": 23, "load_avg": [0.4]},
    "mem": {"used_gb": 11.4, "total_gb": 32, "pct": 36},
    "fans": [1180, 960],
    "uptime": "3d 4h",
    "net": {"rx_bytes_sec": 2_500_000, "tx_bytes_sec": 16_000, "interfaces": {"eth0": {}}},
    "disks": [
        {"name": "sda", "dev": "sda", "temp": 41, "health_label": "ok", "health_score": 98},
        {"name": "sdb", "dev": "sdb", "temp": None, "standby": True, "health_label": "ok"},
        {"name": "nv0", "dev": "nvme0n1", "temp": 34, "health_label": "ok", "health_score": 100},
    ],
    "unraid": {"available": False},
    "copy_state": {"active": True, "status": "Copying DCIM", "progress": 40},
    "media_slots": {"sd": {"size": 64e9}},
    "layout": {"clock_format": "24", "style": "classic"},
}


def frame(stats=None, page=0, prefs=None, **layout):
    st = dict(stats or STATS)
    st["layout"] = {**STATS["layout"], **layout}
    return lcd_pil.render_frame(st, page, now=AT, prefs=prefs).tobytes()


# --- one page order --------------------------------------------------------------------------------


def test_the_device_draws_page_i_as_front_screen_pages_i(monkeypatch):
    assert lcd_pil.PAGE_IDS == front_screen.PAGES
    for big in (False, True):
        drawn: list[str] = []
        table = lcd_pil._BIG_DRAW if big else lcd_pil._PAGE_DRAW
        for name in front_screen.PAGES:
            monkeypatch.setitem(table, name, lambda draw, stats, c, *_a, _n=name, _to=drawn, **_kw: _to.append(_n))
        for i in range(len(front_screen.PAGES)):
            lcd_pil.render_frame({**STATS, "layout": {"style": "streamline" if big else "classic"}}, i, now=AT)
        assert drawn == list(front_screen.PAGES)


def test_the_app_names_the_pages_in_the_same_order():
    src = (ROOT / "frontend/src/components/front-screen-app.js").read_text()
    found = re.search(r"export const PAGES = \[([^\]]*)\]", src)
    assert found is not None
    assert tuple(re.findall(r"'([a-z]+)'", found.group(1))) == front_screen.PAGES
    assert ORDER_CASES["pages"] == list(front_screen.PAGES)


@pytest.mark.parametrize("case", ORDER_CASES["cases"], ids=lambda c: json.dumps(c["cfg"]))
def test_the_shared_order_table_is_what_the_server_does(case):
    cfg = case["cfg"]
    assert front_screen.page_order(cfg) == case["order"]
    assert front_screen.shown_pages(cfg) == case["shown"]
    assert front_screen.pages_off(cfg) == case["off"]


# --- 640 x 172, both styles, every theme --------------------------------------------------------------


@pytest.mark.parametrize("theme", sorted(lcd_pil.THEMES))
@pytest.mark.parametrize("style", ["classic", "streamline"])
def test_every_page_style_and_theme_is_one_640_by_172_frame(theme, style):
    for page in range(len(front_screen.PAGES)):
        img = lcd_pil.render_frame({**STATS, "layout": {"style": style}}, page, now=AT, prefs={"lcd_theme": theme})
        assert img.size == (640, 172)
        assert img.getpixel((2, 170)) == Image.new("RGB", (1, 1), lcd_pil.THEMES[theme]["bg"]).getpixel((0, 0))


def test_big_and_clear_draws_every_page_large_but_the_clock_is_large_in_both():
    for page, name in enumerate(front_screen.PAGES):
        cards = frame(page=page, style="classic")
        big = frame(page=page, style="streamline")
        assert (cards == big) == (name == "clock"), name


def test_the_themes_differ():
    seen = {frame(prefs={"lcd_theme": t}) for t in lcd_pil.THEMES}
    assert len(seen) == len(lcd_pil.THEMES)


# --- every tool under More changes the frame ------------------------------------------------------


@pytest.mark.parametrize("module", MODULES)
def test_each_overview_tick_changes_the_cards_frame(module):
    on = frame(vis={m: True for m in MODULES})
    off = frame(vis={**{m: True for m in MODULES}, module: False})
    assert on != off


@pytest.mark.parametrize("module", [m for m in MODULES if m != "metric-fans"])
def test_each_overview_tick_changes_the_big_and_clear_frame(module):
    on = frame(style="streamline", vis={m: True for m in MODULES})
    off = frame(style="streamline", vis={**{m: True for m in MODULES}, module: False})
    assert on != off


def test_big_and_clear_with_every_card_is_as_before():
    """The default (every card ticked) keeps the "Big and clear" overview's three cards as they were."""
    cards, rows, disks = lcd_pil.streamline_plan({"vis": {m: True for m in MODULES}})
    assert cards == list(lcd_pil._BIG_CARDS) and rows == ["metric-cpu", "metric-mem"] and disks is True
    cards, rows, _disks = lcd_pil.streamline_plan({"vis": {"metric-mem": False, "metric-net": False}})
    assert [n for n, _w in cards] == ["storage", "compute"] and rows == ["metric-cpu"]


def _presets() -> dict[str, dict[str, bool]]:
    """The presets as the app defines them (mini-preview.js PRESETS; default = every card)."""
    src = (ROOT / "frontend/src/components/mini-preview.js").read_text()
    src = src[src.index("export const PRESETS = {") : src.index("\n};", src.index("export const PRESETS = {"))]
    out: dict[str, dict[str, bool]] = {"default": {m: True for m in MODULES}}
    for name, body in re.findall(r"\n  '?([a-z-]+)'?: \{([^}]*)\}", src):
        out[name] = {m: v == "true" for m, v in re.findall(r"'(metric-[a-z]+)': (true|false)", body)}
    return out


def test_each_preset_draws_a_different_overview():
    presets = _presets()
    assert set(presets) == {"default", "thermal", "storage", "disks-only"}
    for style in ("classic", "streamline"):
        drawn = {name: frame(style=style, vis=vis) for name, vis in presets.items()}
        assert len(set(drawn.values())) == len(drawn), style


def test_only_the_drives_fill_the_screen():
    img = lcd_pil.render_frame({**STATS, "layout": {"vis": {m: m == "metric-disks" for m in MODULES}}}, 0, now=AT)
    bg = img.getpixel((2, 170))
    # the drive tiles reach from under the header to the bottom: the temperature sits mid-screen
    assert any(img.getpixel((x, 106)) != bg for x in range(40, 200))
    assert img.crop((12, 40, 628, 166)).getbbox() is not None


def test_a_card_size_changes_the_frame():
    assert frame(sizes={"metric-cpu": "compact"}) != frame(sizes={})


def test_your_own_colour_changes_the_frame_and_the_themes_colour_brings_it_back():
    plain = frame(prefs={"lcd_theme": "cyber"})
    own = frame(prefs={"lcd_theme": "cyber", "lcd_custom_accent": "#ff00aa"})
    back = frame(prefs={"lcd_theme": "cyber", "lcd_custom_accent": ""})
    assert own != plain and back == plain


@pytest.mark.parametrize("theme", ["cyber", "amber", "light"])
def test_crisp_white_text_changes_the_frame(theme):
    crisp = frame(prefs={"lcd_theme": theme, "lcd_text_clarity": "true"}, style="streamline")
    soft = frame(prefs={"lcd_theme": theme, "lcd_text_clarity": "false"}, style="streamline")
    assert crisp != soft
    # unset is on, as on the web screen and the switch
    assert frame(prefs={"lcd_theme": theme}, style="streamline") == crisp


def test_crisp_white_text_keeps_warnings_in_their_colour():
    c = lcd_pil.palette({"lcd_theme": "amber", "lcd_text_clarity": "true"})
    assert c["fg"] == lcd_pil.CLEAR_FG
    assert lcd_pil._ink(c["ok"], c) == c["fg"] and lcd_pil._ink(c["crit"], c) == c["crit"]
    soft = lcd_pil.palette({"lcd_theme": "amber", "lcd_text_clarity": "false"})
    assert soft["fg"] == lcd_pil.THEMES["amber"]["fg"] and lcd_pil._ink(soft["ok"], soft) == soft["ok"]
    light = lcd_pil.palette({"lcd_theme": "light"})
    assert light["fg"] == lcd_pil.THEMES["light"]["fg"]  # the white screen keeps its dark ink


def test_the_clock_choice_changes_the_frame():
    assert frame(clock_format="12") != frame(clock_format="24")
    assert frame(page=4, clock_format="12") != frame(page=4, clock_format="24")


def test_the_start_up_animation_choice_changes_what_the_device_plays(tmp_path, monkeypatch):
    from backend.services import lcd_splash

    monkeypatch.setattr(lcd_splash, "SETTINGS_FILE", str(tmp_path / "splash.json"))
    assert lcd_splash.settings()["startup"] == "off"
    assert lcd_splash.set_choice("startup", "kib")["startup"] == "kib"
    assert lcd_splash.settings() == {**lcd_splash.settings(), "startup": "kib"}
    lcd_splash.set_choice("startup", "off")
    assert lcd_splash.settings()["startup"] == "off"


# --- the night clock, a held warning, a card copy ---------------------------------------------------


def test_the_night_clock_and_a_held_warning_are_drawn():
    night = lcd_pil.render_frame({**STATS, "lcd": {"page": 4, "pages": [0, 1, 2, 3], "held": "night"}}, now=AT)
    day = lcd_pil.render_frame({**STATS, "lcd": {"page": 0, "pages": [0, 1, 2, 3]}}, now=AT)
    assert night.tobytes() != day.tobytes()
    held = {**STATS, "lcd": {"page": 0, "pages": [0, 1, 2, 3], "held": "warning", "warning": "Drive 2 is failing"}}
    crit = Image.new("RGB", (1, 1), lcd_pil.THEMES["cyber"]["crit"]).getpixel((0, 0))
    img = lcd_pil.render_frame(held, now=AT)
    assert any(img.getpixel((x, 17)) == crit for x in range(120, 320))


# --- the preview route ---------------------------------------------------------------------------


def test_the_preview_is_drawn_at_most_once_a_second(monkeypatch):
    calls: list[int | None] = []
    monkeypatch.setattr(lcd_pil, "_PREVIEWS", {})
    real = lcd_pil.preview_png

    def counted(stats, page=None, prefs=None, **_kw):
        calls.append(page)
        return real(stats, page, prefs)

    monkeypatch.setattr(lcd_pil, "preview_png", counted)
    a = lcd_pil.cached_preview(STATS, 1, {}, now=100.0)
    b = lcd_pil.cached_preview(STATS, 1, {}, now=100.5)
    assert a == b and calls == [1]
    lcd_pil.cached_preview(STATS, 2, {}, now=100.6)  # another page is its own drawing
    lcd_pil.cached_preview(STATS, 1, {"lcd_theme": "amber"}, now=100.7)  # so are other colours
    assert calls == [1, 2, 1]
    lcd_pil.cached_preview(STATS, 1, {}, now=101.2)
    assert calls == [1, 2, 1, 1]
    assert len(lcd_pil._PREVIEWS) <= 3  # old drawings go


class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return AT.replace(tzinfo=tz)


def test_the_route_draws_the_screens_page_from_the_live_readings(client, auth_headers, monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(lcd_pil, "_PREVIEWS", {})
    monkeypatch.setattr(lcd_pil, "datetime", _Frozen)  # one minute on the clock for every drawing
    with Z_STATE.lock:
        before = Z_STATE.cached_stats
        Z_STATE.cached_stats = {**STATS, "lcd": {"page": 2, "pages": [0, 1, 2, 3]}}
    try:
        r = client.get("/api/lcd/preview.png", headers=auth_headers)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        got = Image.open(io.BytesIO(r.content))
        assert got.size == (640, 172)
        two = client.get("/api/lcd/preview.png?page=2", headers=auth_headers).content
        zero = client.get("/api/lcd/preview.png?page=0", headers=auth_headers).content
        assert r.content == two != zero
    finally:
        with Z_STATE.lock:
            Z_STATE.cached_stats = before
