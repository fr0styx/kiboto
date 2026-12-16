"""Light theme palette (UX-7).

The dark themes hard-code their colours in thousands of declarations, so the light theme
cannot work by swapping a few tokens: its dark text ended up on dark panels. This tool
rewrites each hard-coded colour in a color, background or border declaration to

    var(--lt-<kind>-<rrggbbaa>, <the original colour>)

and writes frontend/src/styles/58-light-palette.css, which defines those variables for the
light theme only. Each light value is computed from its original: dark surfaces become light
ones with the same tint, light text becomes a darker shade of its hue with at least 4.5:1
contrast on white, white glazes and black shades become faint slate ones. Every other theme
still gets the original colour (the var() fallback), so nothing changes there.

Left alone: the front LCD and its preview, the VM console, the desktop and wallpaper
previews, the photo viewer, the yak theme and the theme definitions themselves.

Semantic colour tokens (UX-10): the colours used most, by role, have names (SEMANTIC below,
defined in 50-components.css). Their dark value is the colour itself and their light value is
what this tool computes for it, so swapping var(--lt-...) for the token changes nothing on
screen. convert writes the token for those colours; new code should use the names directly.

    python scripts/light_theme.py convert   # rewrite sources, then write the palette
    python scripts/light_theme.py tokens    # swap var(--lt-...) for the semantic tokens, then the palette
    python scripts/light_theme.py palette   # regenerate the palette from the sources
    python scripts/light_theme.py check     # exit 1 when the palette is out of date
"""

from __future__ import annotations

import colorsys
import functools
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import themes  # noqa: E402  (scripts/themes.py: the role ramp)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
PALETTE = os.path.join(FRONTEND, "src", "styles", "58-light-palette.css")
# the front screen's pictures reset every --lt-* token (lightfix-b: loaded with light-lazy.css, as the
# pictures only show in windows, so the first page does not carry it)
RESET = os.path.join(FRONTEND, "src", "styles", "58-light-lcd-reset.css")
# where the front screen is pictured: the Hardware drawer's preview and the Front panel window's twin
LCD_PICTURES = ("#mini-lcd-canvas", "#screen")

# Files that must keep their own colours (dark by design, or theme definitions)
SKIP_FILES = {
    "lcd-direct.css",
    "vm-console-direct.css",
    "00-tokens.css",
    "01-themes.css",
    "02-lcd-themes.css",
    "04-yak-theme.css",
    "06-lcd-bigip-layout.css",
    "27-chassis-twin.css",
    "40-vm-console.css",
    "48-viewer.css",
    "58-light-palette.css",
    "58-light-lcd-reset.css",
    "mini-preview.js",
    "screensaver.js",
    "wallpapers.js",
    "vm-console.js",
    "lcd-preview.js",
}
# Rules in mixed files that style the LCD or the desktop preview stay as they are
SKIP_SELECTOR = re.compile(
    r"body\.theme-|#screen\b|#mini-lcd|mini-preview|mini-lcd|desktop-screensaver|screensaver-clock|screensaver-wake|\.lcd-|#lcd-|lcd-theme|\.hardware-screen|\.dt-|#dt-|desktop-twin|#console-window"
)
# Elements whose inline styles stay as they are (the LCD, its preview, the desktop preview)
SKIP_IDS = ("console-window", "mini-lcd-canvas", "desktop-twin-viewport")

COLOR = re.compile(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{4}\b|#[0-9a-fA-F]{3}\b|rgba?\([^()]*\)|\bwhite\b")
SHADOW = re.compile(r"(?<![\w-])(text-shadow)(\s*:\s*)([^;{}\"'`]+)")
PROPS = r"color|background|background-color|background-image|border(?:-(?:top|bottom|left|right))?(?:-color)?"
DECL = re.compile(r"(?<![\w-])(" + PROPS + r")(\s*:\s*)([^;{}\"'`]+)")
VAR_USE = re.compile(r"var\(--lt-([tbr])-([0-9a-f]{8}),\s*([^()]*(?:\([^()]*\))?[^()]*?)\)")
SLATE = (14, 28, 30)
PAGE = (245, 249, 249)
# Text must read on the darkest light surface it can sit on, not only on white
DARKEST_SURFACE = (214, 223, 224)
# Text set in the brand colour gets a dark shade in the light theme (the brand stays for fills)
BRAND_VARS = ("brand", "accent-cyan")
BRAND_INK = "var(--role-primary-text)"

# Semantic colour tokens (UX-10): (kind, rrggbbaa) -> token. t = text, r = border, b = background.
# Lines, glazes (white over a surface) and shades (black over it) are named by their opacity
# in percent: --kb-line-8 is a white line at 8 %.
SEMANTIC = {
    ("t", "ffffffff"): "kb-text-strong",
    ("t", "f1f7f7ff"): "kb-text-bright",
    ("t", "e6efefff"): "kb-text",
    ("t", "c9d6d7ff"): "kb-text-soft",
    ("t", "95a8abff"): "kb-text-muted",
    ("t", "4fd8c4ff"): "kb-text-accent",
    ("t", "34d399ff"): "kb-text-ok",
    ("t", "fbbf24ff"): "kb-text-warn",
    ("t", "f87171ff"): "kb-text-crit",
    ("t", "c084fcff"): "kb-text-ai",
    ("r", "ffffff0d"): "kb-line-5",
    ("r", "ffffff0f"): "kb-line-6",
    ("r", "ffffff12"): "kb-line-7",
    ("r", "ffffff14"): "kb-line-8",
    ("r", "ffffff1a"): "kb-line-10",
    ("r", "ffffff1f"): "kb-line-12",
    ("r", "ffffff24"): "kb-line-14",
    ("r", "ffffff26"): "kb-line-15",
    ("r", "ffffff2e"): "kb-line-18",
    ("r", "ffffff33"): "kb-line-20",
    ("b", "ffffff05"): "kb-glaze-2",
    ("b", "ffffff08"): "kb-glaze-3",
    ("b", "ffffff0a"): "kb-glaze-4",
    ("b", "ffffff0d"): "kb-glaze-5",
    ("b", "ffffff0f"): "kb-glaze-6",
    ("b", "ffffff14"): "kb-glaze-8",
    ("b", "ffffff1a"): "kb-glaze-10",
    ("b", "ffffff1f"): "kb-glaze-12",
    ("b", "ffffff26"): "kb-glaze-15",
    ("b", "00000033"): "kb-shade-20",
    ("b", "00000040"): "kb-shade-25",
    ("b", "0000004c"): "kb-shade-30",
    ("b", "00000059"): "kb-shade-35",
    ("b", "00000066"): "kb-shade-40",
}
# Tokens whose light value 50-components.css sets by hand (they predate the tool)
LIGHT_BY_HAND = {"kb-text-strong", "kb-text", "kb-text-soft", "kb-text-muted"}
TOKEN_FILE = os.path.join(FRONTEND, "src", "styles", "50-components.css")


def token_value(name: str) -> str:
    """The dark value of a semantic token: the colour it stands for."""
    (k, h) = next(pair for pair, n in SEMANTIC.items() if n == name)
    r, g, b, a = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16) / 255
    return css((r, g, b), round(a, 2))


def token_light(name: str) -> str | None:
    (k, h) = next(pair for pair, n in SEMANTIC.items() if n == name)
    return LIGHT[k](parse(token_value(name)))


# ---------------------------------------------------------------------------
# Colour maths
# ---------------------------------------------------------------------------


def parse(c: str):
    c = c.strip().lower()
    if c == "white":
        return 255, 255, 255, 1.0
    if c.startswith("#"):
        h = c[1:]
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return r, g, b, a
    m = re.match(r"rgba?\(([^)]*)\)", c)
    if not m:
        return None
    parts = [p for p in re.split(r"[\s,/]+", m.group(1).strip()) if p]
    if len(parts) < 3 or any("%" in p for p in parts[:3]):
        return None
    try:
        r, g, b = (int(round(float(p))) for p in parts[:3])
        a = float(parts[3].rstrip("%")) / (100 if parts[3].endswith("%") else 1) if len(parts) > 3 else 1.0
    except ValueError:
        return None
    return r, g, b, a


def key(rgba) -> str:
    r, g, b, a = rgba
    return f"{r:02x}{g:02x}{b:02x}{round(a * 255):02x}"


def lum(r, g, b) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(c1, c2) -> float:
    a, b = lum(*c1[:3]), lum(*c2[:3])
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def hls(r, g, b):
    return colorsys.rgb_to_hls(r / 255, g / 255, b / 255)


def from_hls(h, lt, s):
    return tuple(int(round(v * 255)) for v in colorsys.hls_to_rgb(h, max(0, min(1, lt)), max(0, min(1, s))))


def css(rgb, a=1.0) -> str:
    r, g, b = rgb
    if a >= 0.999:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"rgba({r}, {g}, {b}, {round(a, 3)})"


def saturated_fill(rgba) -> bool:
    """A coloured fill (a badge, a primary button) whose text keeps its own colour."""
    r, g, b, a = rgba
    _, lig, s = hls(r, g, b)
    y = lum(r, g, b)
    return a >= 0.6 and s >= 0.35 and 0.05 <= y <= 0.6


# --- Light values by role (lightfix-a) ----------------------------------------------------------
# Each dark colour is given the light ROLE that does its job (scripts/themes.py: the role ramp in
# theme_palettes.json), not an inversion of itself: words get one of three text levels or a status
# or accent ink, surfaces the content white or the control grey, glazes and shades the hover and
# pressed washes, lines the strokes. A theme only changes the roles.


def _okl(rgb) -> tuple[float, float, float]:
    return themes.to_lch(rgb)


def ink_for(L: float, C: float, H: float) -> str:
    """The light role for a coloured word, by its hue (OKLCH degrees)."""
    if 172 <= H < 205:
        return "var(--role-primary-text)"  # the theme's own colour (Lagoon's teal and its kin)
    if 115 <= H < 172:
        return "var(--role-success-text)"
    if 40 <= H < 115:
        return "var(--role-warning-text)"
    if 205 <= H < 275:
        return "var(--role-info-text)"
    if 275 <= H < 345:
        return VIOLET_INK  # the AI's violet: no role, one calm ink in every theme
    return "var(--role-danger-text)"


# the AI's violet as a word: OKLCH .47 lightness, a calm chroma (7.0:1 on white, 5.6:1 on n4 in every theme)
VIOLET_INK = "#6c3fb4"


def light_text(rgba):
    """The role for a light word (None when it already reads on light surfaces)."""
    r, g, b, a = rgba
    if a == 0 or (a >= 0.99 and contrast((r, g, b), DARKEST_SURFACE) >= 4.6):
        return None
    L, C, H = _okl((r, g, b))
    if C < 0.04:  # white and grey words: the level they read at over a dark panel (L .17)
        eff = a * L + (1 - a) * 0.17
        return "var(--role-n11)" if eff >= 0.9 else "var(--role-n10)" if eff >= 0.62 else "var(--role-n9)"
    return ink_for(L, C, H)


def light_background(rgba):
    """The role for a dark-theme fill (None when light mode keeps it: light fills, coloured fills)."""
    r, g, b, a = rgba
    if a < 0.02:
        return None
    y = lum(r, g, b)
    _h, lig, s = hls(r, g, b)
    if y > 0.6:  # a white glaze: a wash of the ink; opaque light backgrounds stay
        if a >= 0.3:
            return None
        return "var(--kb-wash)" if a <= 0.035 else "var(--kb-hover)" if a <= 0.08 else "var(--kb-pressed)"
    if lig < 0.03 and a < 0.95:  # a black shade (a well, a scrim): a wash too
        return "var(--kb-wash)" if a <= 0.25 else "var(--kb-hover)" if a < 0.6 else "var(--kb-pressed)"
    if y < 0.06:  # a dark panel: content is white, raised controls one step down
        role = "n0" if _okl((r, g, b))[0] < 0.27 else "n3"
        return f"var(--role-{role})" if a >= 0.86 else "rgba(var(--role-n0-rgb), 0.92)"
    if s < 0.15 and y < 0.35:  # a mid grey (a chip, a track)
        return "var(--role-n3)" if a >= 0.86 else "var(--kb-pressed)" if a >= 0.3 else "var(--kb-hover)"
    return _accent_wash(rgba)  # coloured fills keep their colour; Lagoon's teal washes take the fill


def _accent_wash(rgba):
    """A see-through wash of Lagoon's teal: the same wash of the theme's fill (its bright teal read
    1.04 to 1.36:1 on white as a selection)."""
    r, g, b, a = rgba
    L, C, H = _okl((r, g, b))
    if a >= 0.5 or C < 0.06 or not 172 <= H < 205:  # teal only: the greens of "ok" keep their colour
        return None
    return f"rgba(var(--role-primary-rgb), {round(a, 3)})"


def light_border(rgba):
    """The stroke for a dark-theme line: divider .08, card .10 and .12, control .16 (of the ink)."""
    r, g, b, a = rgba
    y = lum(r, g, b)
    if y > 0.6 and a < 0.5:
        return (
            "var(--kb-stroke-1)"
            if a <= 0.06
            else "var(--kb-stroke-2)"
            if a <= 0.1
            else "var(--kb-stroke-3)"
            if a <= 0.14
            else "var(--kb-stroke-4)"
        )
    if y < 0.06 and a > 0.3:
        return "var(--kb-stroke-4)"
    return _accent_wash(rgba)


LIGHT = {"t": light_text, "b": light_background, "r": light_border}


def resolve(value: str, theme: str = "lagoon", k_max: float = 1.0):
    """The colour a light value is in a theme (rgba), with the tint slider's chroma factor k_max
    (1 = Subtle, themes.TINT_MAX = Strong): var(--role-x), rgba(var(--role-x-rgb), a), the washes
    and strokes, or a literal. For the tests and the contrast checks."""
    m = re.fullmatch(r"var\(--kb-([\w-]+)\)", value)
    if m and m.group(1) in COMPOSITES:
        return resolve(COMPOSITES[m.group(1)], theme, k_max)
    roles = themes._light_at(_palettes()["themes"][theme]["light"], k_max)
    m = re.fullmatch(r"var\(--role-([\w-]+)\)", value)
    if m:
        return (*roles[m.group(1)][:3], 1.0)
    m = re.fullmatch(r"rgba\(var\(--role-([\w-]+)-rgb\), ([\d.]+)\)", value)
    if m:  # the triplets do not follow the slider
        rgb = parse(_palettes()["themes"][theme]["light"][m.group(1)])
        assert rgb, m.group(1)
        return (*rgb[:3], float(m.group(2)))
    return parse(value)


@functools.cache
def _palettes() -> dict:
    with open(themes.PALETTES, encoding="utf-8") as f:
        return json.load(f)


# --- Elevation (lightfix-a) -----------------------------------------------------------------------
# Light mode never draws the dark theme's black shadows: each box-shadow with a black layer becomes
# var(--kb-elev-<n>, <the original>), so the dark themes keep the original and light mode draws the
# level's tinted, layered shadow (58-light-palette.css). 1 card, 2 widget/raised, 3 window or dialog,
# 4 menu/popover; 0 (none) for dock icons, sidebar entries and desktop icon tiles.
BOX = re.compile(r"(?<![\w-])(box-shadow)(\s*:\s*)([^;{}\"'`]+)")
BLACK = re.compile(r"rgba\(\s*0\s*,\s*0\s*,\s*0\s*,\s*[\d.]+\s*\)")
ELEV_NONE = re.compile(r"dock-item|mgmt-sidebar-item|desktop-shortcut|desktop-icon|studio-icon")
ELEV_RAISED = re.compile(r"widget")
ELEV_FLOAT = re.compile(r"menu|popover|dropdown|context|flyout|tooltip|suggest|toast|preview|picker|sheet|panel")
ELEVATION = {
    0: "none",
    1: "0 1px 2px rgba(var(--role-ink-rgb), 0.05), 0 1px 3px rgba(var(--role-ink-rgb), 0.04)",
    2: "0 0 0 1px rgba(var(--role-ink-rgb), 0.06), 0 2px 6px rgba(var(--role-ink-rgb), 0.06), "
    "0 8px 20px -4px rgba(var(--role-ink-rgb), 0.1)",
    3: "0 0 0 1px rgba(var(--role-ink-rgb), 0.08), 0 12px 32px -4px rgba(var(--role-ink-rgb), 0.14), "
    "0 28px 64px -8px rgba(var(--role-ink-rgb), 0.18)",
    4: "0 0 0 1px rgba(var(--role-ink-rgb), 0.08), 0 6px 16px -2px rgba(var(--role-ink-rgb), 0.12), "
    "0 16px 36px -6px rgba(var(--role-ink-rgb), 0.16)",
}
# a window behind the one in front: about half of level 3
ELEVATION_QUIET = (
    "0 0 0 1px rgba(var(--role-ink-rgb), 0.06), 0 4px 14px rgba(var(--role-ink-rgb), 0.07), "
    "0 14px 32px -4px rgba(var(--role-ink-rgb), 0.09)"
)


# washes (hover .055, pressed .095, a faint .03) and strokes (divider .065, card .09 and .12, control .17)
# of the theme's ink, and words that are off (text1 at 38 %)
COMPOSITES = {
    "wash": "rgba(var(--role-ink-rgb), 0.03)",
    "hover": "rgba(var(--role-ink-rgb), 0.055)",
    "pressed": "rgba(var(--role-ink-rgb), 0.095)",
    "stroke-1": "rgba(var(--role-ink-rgb), 0.065)",
    "stroke-2": "rgba(var(--role-ink-rgb), 0.09)",
    "stroke-3": "rgba(var(--role-ink-rgb), 0.12)",
    "stroke-4": "rgba(var(--role-ink-rgb), 0.17)",
    "text-disabled": "color-mix(in srgb, var(--role-n11) 38%, transparent)",
}


def _layers(value: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in value:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out + [cur.strip()]


def elevation(value: str, selector: str = "") -> int | None:
    """The light elevation for a box-shadow, or None when it has no outer black layer."""
    outer = [p for p in _layers(value) if "inset" not in p and BLACK.search(p)]
    if not outer:
        return None
    if ELEV_NONE.search(selector):
        return 0
    if ELEV_RAISED.search(selector):
        return 2
    if ELEV_FLOAT.search(selector):
        return 4
    blur = 0.0
    for p in outer:
        nums = [t for t in BLACK.sub("", p).split() if re.fullmatch(r"-?[\d.]+(?:px)?", t)]
        blur = max(blur, float(nums[2].removesuffix("px")) if len(nums) > 2 else 0.0)
    return 3 if blur >= 50 else 4 if blur > 20 else 2 if blur > 6 else 1


def _elevate(selector: str):
    def sub(m):
        value = m.group(3).rstrip()
        imp = ""
        if value.endswith("!important"):
            value, imp = value[: -len("!important")].rstrip(), " !important"
        if value.startswith("var(--kb-elev") or "${" in value:
            return m.group(0)
        n = elevation(value, selector)
        if n is None:
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}var(--kb-elev-{n}, {value}){imp}" + m.group(3)[len(m.group(3).rstrip()) :]

    return sub


def kind(prop: str) -> str:
    return "t" if prop == "color" else "b" if prop.startswith("background") else "r"


# ---------------------------------------------------------------------------
# Rewriting
# ---------------------------------------------------------------------------


def _wrap_brand(value: str) -> str:
    """color: var(--brand, ...) -> var(--lt-ink-brand, var(--brand, ...))"""
    out, i = [], 0
    pat = re.compile(r"var\(--(?:" + "|".join(BRAND_VARS) + r")\b")
    while True:
        m = pat.search(value, i)
        if not m:
            out.append(value[i:])
            return "".join(out)
        if value[max(0, m.start() - 18) : m.start()].endswith("--lt-ink-brand, "):
            out.append(value[i : m.end()])
            i = m.end()
            continue
        depth, j = 0, m.start() + 3  # at the "(" of var(
        while j < len(value):
            depth += value[j] == "("
            depth -= value[j] == ")"
            j += 1
            if depth == 0:
                break
        if depth != 0:  # unbalanced (cut off by the declaration regex): leave it
            out.append(value[i:])
            return "".join(out)
        out.append(value[i : m.start()] + "var(--lt-ink-brand, " + value[m.start() : j] + ")")
        i = j


def _light_defined() -> set[str]:
    """Custom properties the light theme defines itself (their fallbacks never apply there)."""
    names = set()
    for f in glob.glob(os.path.join(FRONTEND, "src", "styles", "*.css")):
        if os.path.basename(f) == "58-light-palette.css":
            continue
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        for m in re.finditer(r"body\.theme-light[^{,]*\{([^}]*)\}", text):
            names.update(re.findall(r"(--[\w-]+)\s*:", m.group(1)))
    return names


LIGHT_DEFINED = _light_defined()
# what 58-light-palette.css defines for light mode: the roles and what is drawn from them
LIGHT_ONLY = (
    "--lt-",
    "--role-",
    "--kb-elev-",
    "--kb-wash",
    "--kb-hover",
    "--kb-pressed",
    "--kb-stroke-",
    "--kb-text-disabled",
)
# var(--lt-ink-brand, var(--brand, var(--lt-t-..., X))) -> the inner one is never used
_REDUNDANT = re.compile(
    r"var\(--lt-ink-brand, var\((--[\w-]+),\s*var\(--lt-t-[0-9a-f]{8},\s*([^()]*(?:\([^()]*\))?)\)\)\)"
)
_FALLBACK = re.compile(r"var\((--[\w-]+),\s*(" + COLOR.pattern + r")\s*\)")


def _fallbacks(prop: str, value: str) -> str:
    """var(--text, #e2e8f0) -> var(--text, var(--lt-t-..., #e2e8f0)) when the light theme lacks --text."""
    k = kind(prop)

    def fb(m):
        name, lit = m.group(1), m.group(2)
        p = parse(lit)
        if name in LIGHT_DEFINED or name.startswith(LIGHT_ONLY) or not p or LIGHT[k](p) is None:
            return m.group(0)
        if k == "t" and name[2:] in BRAND_VARS:  # covered by --lt-ink-brand
            return m.group(0)
        return f"var({name}, var(--lt-{k}-{key(p)}, {lit}))"

    return _FALLBACK.sub(fb, value)


# The palette's colour tokens (APP-A) read as Lagoon's dark colours when deciding whether a
# background is a saturated fill (white text on a teal button keeps its colour)
_C_TOKENS = {
    "var(--c-primary-rgb)": "51, 205, 184",
    "var(--c-primary-text-rgb)": "79, 216, 196",
    "var(--c-primary)": "#33cdb8",
    "var(--c-primary-text)": "#4fd8c4",
    "var(--c-success)": "#46c776",
    "var(--c-accent)": "#f6b44c",
}


def _as_lagoon(value: str) -> str:
    for token, literal in _C_TOKENS.items():
        value = value.replace(token, literal)
    return value


def rewrite_block(block: str, selector: str = "") -> str:
    """Rewrites the declarations of one CSS rule (selector: its selector) or style attribute."""
    keep_text = False
    for m in DECL.finditer(block):
        background = _as_lagoon(m.group(3))
        if kind(m.group(1)) == "b" and "var(" not in background:
            for c in COLOR.findall(background):
                p = parse(c)
                if p and saturated_fill(p):
                    keep_text = True

    def decl(m):
        prop, sep, value = m.group(1), m.group(2), m.group(3)
        if "${" not in value and "var(--" in value and not (prop == "color" and keep_text):
            value = _REDUNDANT.sub(r"var(--lt-ink-brand, var(\1, \2))", _fallbacks(prop, value))
            return prop + sep + (_wrap_brand(value) if prop == "color" else value)
        if "var(" in value or "${" in value or (prop == "color" and keep_text):
            return m.group(0)
        k = kind(prop)

        def col(cm):
            p = parse(cm.group(0))
            # a teal wash not wrapped yet stays a literal: wrapping it would move it to each theme's
            # hue in dark mode too (the dark themes stay exactly as they are)
            if not p or LIGHT[k](p) is None or (k != "t" and _accent_wash(p)):
                return cm.group(0)
            if (k, key(p)) in SEMANTIC:
                return f"var(--{SEMANTIC[(k, key(p))]})"
            return f"var(--lt-{k}-{key(p)}, {cm.group(0)})"

        return prop + sep + COLOR.sub(col, value)

    def shadow(m):
        value = m.group(3).strip()
        if value.startswith("none") or "var(" in value or "${" in value:
            return m.group(0)
        return m.group(1) + m.group(2) + f"var(--lt-text-shadow, {value})"

    return BOX.sub(_elevate(selector), SHADOW.sub(shadow, DECL.sub(decl, block)))


def _skip_ranges(text: str) -> list[tuple[int, int]]:
    """Character ranges of the elements in SKIP_IDS (div nesting counted)."""
    ranges = []
    for el_id in SKIP_IDS:
        m = re.search(r'<div\b[^>]*\bid="' + re.escape(el_id) + r'"', text)
        if not m:
            continue
        depth, pos = 0, m.start()
        for t in re.finditer(r"<div\b|</div>", text[m.start() :]):
            depth += 1 if t.group(0) == "<div" else -1
            if depth == 0:
                pos = m.start() + t.end()
                break
        ranges.append((m.start(), pos))
    return ranges


def rewrite_css(text: str) -> str:
    def rule(m):
        if SKIP_SELECTOR.search(m.group(1)):
            return m.group(0)
        return m.group(1) + "{" + rewrite_block(m.group(2), m.group(1)) + "}"

    return re.sub(r"([^{}]*)\{([^{}]*)\}", rule, text)


def rewrite_markup(text: str) -> str:
    skip = _skip_ranges(text)

    def attr(m):
        if any(a <= m.start() < b for a, b in skip):
            return m.group(0)
        return m.group(1) + rewrite_block(m.group(2)) + m.group(3)

    text = re.sub(r'(style\s*=\s*")([^"]*)(")', attr, text)
    return re.sub(r"(style\s*=\s*')([^']*)(')", attr, text)


def sources() -> list[str]:
    pats = ("src/**/*.css", "src/**/*.js", "src/**/*.html")
    files = [f for p in pats for f in glob.glob(os.path.join(FRONTEND, p), recursive=True)]
    files.append(os.path.join(FRONTEND, "index.html"))
    return sorted(
        f
        for f in files
        if "__tests__" not in f and os.sep + "locales" + os.sep not in f and os.path.basename(f) not in SKIP_FILES
    )


def tokenize(text: str) -> str:
    """var(--lt-r-ffffff14, rgba(255, 255, 255, 0.08)) -> var(--kb-line-8)"""

    def swap(m):
        name = SEMANTIC.get((m.group(1), m.group(2)))
        p = parse(m.group(3))
        if not name or not p or key(p) != m.group(2):
            return m.group(0)
        return f"var(--{name})"

    return VAR_USE.sub(swap, text)


def tokens() -> int:
    changed = 0
    for f in sources():
        with open(f, encoding="utf-8") as fh:
            old = fh.read()
        new = tokenize(old)
        if new != old:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(new)
            changed += 1
    return changed


def convert() -> int:
    changed = 0
    for f in sources():
        with open(f, encoding="utf-8") as fh:
            old = fh.read()
        new = tokenize(rewrite_css(old) if f.endswith(".css") else rewrite_markup(old))
        if new != old:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(new)
            changed += 1
    return changed


def palette_text() -> str:
    found: dict[str, str] = {}
    for f in sources():
        with open(f, encoding="utf-8") as fh:
            for m in VAR_USE.finditer(fh.read()):
                p = parse(m.group(3))
                if p is None or key(p) != m.group(2):
                    continue
                value = LIGHT[m.group(1)](p)
                if value:
                    found[f"--lt-{m.group(1)}-{m.group(2)}"] = value
    pal = _palettes()
    lines = [
        "/* Generated by scripts/light_theme.py from the var(--lt-...) colours in the sources and the light",
        "   roles in scripts/theme_palettes.json; do not edit. Light-theme values for colours the dark themes",
        "   hard-code (UX-7), each drawn from the role that does its job (lightfix-a). Other themes use the",
        "   var() fallbacks, i.e. their original colours. */",
        "body.theme-light:not(.lcd-direct) {",
        "  /* Lagoon's light roles (scripts/themes.py; a theme's own file sets its own) */",
        *(f"  {k}: {v};" for k, v in themes.role_vars("lagoon", pal).items()),
        "  /* drawn from the roles: washes, strokes, disabled words and elevation */",
        *(f"  --kb-{k}: {v};" for k, v in COMPOSITES.items()),
        *(f"  --kb-elev-{n}: {v};" for n, v in ELEVATION.items()),
        f"  --kb-elev-quiet: {ELEVATION_QUIET};",
        f"  --lt-ink-brand: {BRAND_INK};",
        "  --lt-text-shadow: none;",
        *(f"  {k}: {v};" for k, v in sorted(found.items())),
        "  /* the semantic tokens (UX-10) */",
        *(
            f"  --{name}: {token_light(name)};"
            for name in sorted(SEMANTIC.values())
            if name not in LIGHT_BY_HAND and token_light(name)
        ),
        "}",
        "",
    ]
    return "\n".join(lines)


def _found_tokens() -> list[str]:
    found = set()
    for f in sources():
        with open(f, encoding="utf-8") as fh:
            for m in VAR_USE.finditer(fh.read()):
                p = parse(m.group(3))
                if p is not None and key(p) == m.group(2) and LIGHT[m.group(1)](p):
                    found.add(f"--lt-{m.group(1)}-{m.group(2)}")
    return sorted(found)


def reset_text() -> str:
    """The front screen's pictures (LCD_PICTURES) show that screen, which is dark whatever the page's
    theme: inside them every --lt-* token is reset, so each var(--lt-..., dark) falls back to its dark
    colour. A sheet of its own that light-lazy.css brings: the pictures only show in windows."""
    sel = ", ".join(f"body.theme-light:not(.lcd-direct) {p}" for p in LCD_PICTURES)
    lines = [
        "/* Generated by scripts/light_theme.py; do not edit. The front screen's pictures (the Hardware",
        "   drawer's preview, the Front panel's twin) show a dark screen whatever the page's theme: inside",
        "   them each --lt-* colour falls back to its dark value (initial = no value). light-lazy.css",
        "   brings this sheet with the light look. */",
        f"{sel} {{",
        *(f"  {k}: initial;" for k in ["--lt-ink-brand", "--lt-text-shadow", *_found_tokens()]),
        "}",
        "",
    ]
    return "\n".join(lines)


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "convert":
        print(f"rewrote {convert()} files")
    if cmd == "tokens":
        print(f"tokenised {tokens()} files")
    if cmd in ("convert", "tokens", "palette"):
        for path, text in ((PALETTE, palette_text()), (RESET, reset_text())):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            print(f"wrote {os.path.relpath(path, ROOT)}")
        return 0
    if cmd == "check":
        for path, text in ((PALETTE, palette_text()), (RESET, reset_text())):
            current = ""
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    current = fh.read()
            if current != text:
                print(f"{os.path.basename(path)} is out of date: run python scripts/light_theme.py palette")
                return 1
        print("light palette up to date")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
