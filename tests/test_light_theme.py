"""The generated light theme (UX-7): readable colours, other themes untouched, palette in sync."""

import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import light_theme as lt  # noqa: E402


def test_palette_matches_the_sources():
    with open(lt.PALETTE, encoding="utf-8") as f:
        assert lt.palette_text() == f.read(), "run: python scripts/light_theme.py palette"


def test_sources_are_fully_converted():
    """A new hard-coded colour gets its light value from the codemod, not by hand."""
    left = []
    for f in lt.sources():
        with open(f, encoding="utf-8") as fh:
            old = fh.read()
        new = lt.rewrite_css(old) if f.endswith(".css") else lt.rewrite_markup(old)
        if new != old:
            left.append(os.path.relpath(f, ROOT))
    assert not left, "run: python scripts/light_theme.py convert  (unconverted colours in " + ", ".join(left) + ")"


THEME_NAMES = ("lagoon", "fjord", "moss", "heather", "canyon")
# Subtle and Strong (the tint slider's chroma factor at its ends)
TINTS = [(t, k) for t in THEME_NAMES for k in sorted({1.0, lt.themes.TINT_MAX[t]})]
TEXT = ["#ffffff", "#e2e8f0", "#94a3b8", "#00f0ff", "#38bdf8", "#22c55e", "#fca5a5", "#f5b731", "#c084fc", "#ff4d6d"]


@pytest.mark.parametrize("theme,k", TINTS)
@pytest.mark.parametrize("c", TEXT)
def test_light_text_reads_on_every_light_surface(c, theme, k):
    """lightfix-a: each word becomes a role, and every role reads at 4.5:1 on the opaque surfaces it
    sits on (n0 content, n1 window, n2 sidebar, n3 control) in every theme, Subtle and Strong."""
    value = lt.light_text(lt.parse(c))
    assert value is not None
    fg = lt.resolve(value, theme, k)[:3]
    for surface in ("n0", "n1", "n2", "n3"):
        bg = lt.resolve(f"var(--role-{surface})", theme, k)[:3]
        assert lt.contrast(fg, bg) >= 4.5, (c, value, theme, k, surface)
    if value in ("var(--role-n11)", "var(--role-n10)"):  # text1 and text2 also on n4 (pressed controls)
        assert lt.contrast(fg, lt.resolve("var(--role-n4)", theme, k)[:3]) >= 4.5, (c, theme, k)


def test_light_text_keeps_the_hue():
    assert lt.light_text(lt.parse("#22c55e")) == "var(--role-success-text)"
    for theme in THEME_NAMES:
        r, g, b, _ = lt.resolve(lt.light_text(lt.parse("#22c55e")), theme)
        assert g > r and g > b, theme  # green stays green
    assert lt.light_text(lt.parse("#33cdb8")) == "var(--role-primary-text)"  # the theme's own colour
    assert lt.light_text(lt.parse("#f26b5e")) == "var(--role-danger-text)"


def test_light_words_go_by_how_bright_they_were():
    """White and grey words take one of three text levels, by how they read over a dark panel."""
    assert lt.light_text(lt.parse("#ffffff")) == "var(--role-n11)"
    assert lt.light_text(lt.parse("#94a3b8")) == "var(--role-n10)"
    assert lt.light_text(lt.parse("rgba(255, 255, 255, 0.4)")) == "var(--role-n9)"


@pytest.mark.parametrize("theme", THEME_NAMES)
@pytest.mark.parametrize(
    "c", ["#0d141e", "rgba(13, 20, 30, 0.88)", "#111a24", "rgba(0, 0, 0, 0.35)", "rgba(255, 255, 255, 0.05)"]
)
def test_dark_surfaces_become_light(c, theme):
    r, g, b, a = lt.resolve(lt.light_background(lt.parse(c)), theme)
    assert lt.lum(r, g, b) > 0.8 or a <= 0.1  # a light surface, or only a faint wash of the ink


def test_surfaces_take_the_roles():
    assert lt.light_background(lt.parse("#0d141e")) == "var(--role-n0)"  # content is white
    assert lt.light_background(lt.parse("rgba(0, 0, 0, 0.35)")) == "var(--kb-hover)"
    assert lt.light_background(lt.parse("rgba(255, 255, 255, 0.12)")) == "var(--kb-pressed)"
    assert lt.light_border(lt.parse("rgba(255, 255, 255, 0.08)")) == "var(--kb-stroke-2)"
    assert lt.light_border(lt.parse("rgba(255, 255, 255, 0.2)")) == "var(--kb-stroke-4)"


def test_coloured_fills_keep_their_colour():
    assert lt.light_background(lt.parse("#0284c7")) is None
    assert lt.light_background(lt.parse("rgba(16, 185, 129, 0.15)")) is None  # an "ok" green wash
    # Lagoon's teal wash (1.04 to 1.36:1 on white as a selection) is a wash of the theme's fill
    assert lt.light_background(lt.parse("rgba(37, 194, 160, 0.15)")) == "rgba(var(--role-primary-rgb), 0.15)"


def test_the_ai_violet_reads_in_every_theme():
    for theme, k in TINTS:
        for surface in ("n0", "n1", "n2", "n3", "n4"):
            bg = lt.resolve(f"var(--role-{surface})", theme, k)[:3]
            assert lt.contrast(lt.parse(lt.VIOLET_INK)[:3], bg) >= 4.5, (theme, k, surface)


def test_black_shadows_become_light_elevation_levels():
    """lightfix-a: light mode draws a tinted, layered shadow per level instead of the dark black one;
    the dark themes keep the original as the fallback."""
    assert lt.rewrite_css(".x-menu { box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5); }") == (
        ".x-menu { box-shadow: var(--kb-elev-4, 0 8px 24px rgba(0, 0, 0, 0.5)); }"
    )
    assert lt.elevation("0 4px 10px rgba(0, 0, 0, 0.3)", ".dock-item") == 0  # the dock glass is the level
    assert lt.elevation("0 8px 32px rgba(0, 0, 0, 0.45)", ".desktop-widget") == 2
    assert lt.elevation("0 30px 80px rgba(0, 0, 0, 0.6)", ".x-window") == 3
    assert lt.elevation("0 1px 2px rgba(0, 0, 0, 0.4)", ".x-card") == 1
    assert lt.elevation("inset 0 1px 0 rgba(0, 0, 0, 0.3)", ".x") is None  # an inset only: kept
    out = lt.rewrite_css(".y { box-shadow: var(--kb-elev-2, 0 8px 32px rgba(0, 0, 0, 0.45)); }")
    assert out == ".y { box-shadow: var(--kb-elev-2, 0 8px 32px rgba(0, 0, 0, 0.45)); }"  # once only
    text = lt.palette_text()
    for n in range(5):
        assert f"--kb-elev-{n}: " in text
    assert "rgba(0, 0, 0" not in text.split("--kb-elev-0", 1)[1].split("--kb-elev-quiet", 1)[0]


def test_resolve_reads_the_roles_of_a_theme():
    assert lt.resolve("var(--role-n0)", "lagoon") == (255, 255, 255, 1.0)
    assert lt.resolve("rgba(var(--role-primary-rgb), 0.15)", "lagoon")[3] == 0.15
    assert lt.resolve("var(--kb-stroke-2)", "lagoon")[3] == 0.09


def test_other_themes_get_the_original_colour():
    css = ".x { color: #e5e7eb; background: #0d141e; border: 1px solid rgba(255,255,255,0.09); }"
    out = lt.rewrite_css(css)
    assert "var(--lt-t-e5e7ebff, #e5e7eb)" in out
    assert "var(--lt-b-0d141eff, #0d141e)" in out
    assert "var(--lt-r-ffffff17, rgba(255,255,255,0.09))" in out
    # colours with a semantic token (UX-10) get the token, whose dark value is that colour
    assert lt.rewrite_css(".y { color: #e6efef; }") == ".y { color: var(--kb-text); }"
    # every fallback is exactly the original literal
    for _k, key, fallback in re.findall(r"var\(--lt-([tbr])-([0-9a-f]{8}), ([^()]*(?:\([^()]*\))?)\)", out):
        assert lt.key(lt.parse(fallback)) == key


def test_lcd_and_previews_are_left_alone():
    css = "#screen .card { color: #e2e8f0; } .dt-window { background: #0d141e; } body.theme-light .x { color: #fff; }"
    assert lt.rewrite_css(css) == css
    html = '<div id="console-window"><div id="screen"><span style="color:#e6efef">x</span></div></div><b style="color:#e6efef">y</b>'
    out = lt.rewrite_markup(html)
    assert '<span style="color:#e6efef">' in out and "var(--kb-text)" in out


def test_white_text_on_a_coloured_fill_stays_white():
    assert lt.rewrite_css(".b { background: #0284c7; color: #fff; }") == ".b { background: #0284c7; color: #fff; }"


def test_brand_coloured_text_gets_a_dark_shade():
    out = lt.rewrite_css(".t { color: var(--brand, #00f0ff); }")
    assert out == ".t { color: var(--lt-ink-brand, var(--brand, #00f0ff)); }"
    assert lt.rewrite_css(out) == out


def test_fallbacks_of_variables_the_light_theme_lacks():
    out = lt.rewrite_css(".t { color: var(--never-defined, #e2e8f0); }")
    assert "var(--never-defined, var(--lt-t-e2e8f0ff, #e2e8f0))" in out
    assert lt.rewrite_css(".t { color: var(--fg, #e2e8f0); }") == ".t { color: var(--fg, #e2e8f0); }"


def test_text_glows_are_off_in_the_light_theme():
    assert lt.rewrite_css(".t { text-shadow: 0 1px 3px rgba(0,0,0,0.9); }") == (
        ".t { text-shadow: var(--lt-text-shadow, 0 1px 3px rgba(0,0,0,0.9)); }"
    )
    assert "--lt-text-shadow: none;" in lt.palette_text()


def test_palette_applies_to_the_light_theme_only():
    text = lt.palette_text()
    assert "body.theme-light:not(.lcd-direct) {" in text
    assert text.count("{") == 1


def test_the_front_screen_pictures_keep_their_dark_colours():
    """The Hardware drawer's preview and the Front panel's twin are pictures of a dark screen: inside
    them every --lt-* token is reset, so each var(--lt-..., dark) falls back to its dark colour (axe
    found it grey on near-black in light mode: the drawer's preview, then the Front panel's twin)."""
    text = lt.reset_text()
    head = "body.theme-light:not(.lcd-direct) #mini-lcd-canvas, body.theme-light:not(.lcd-direct) #screen {"
    assert text.count("{") == 1 and head in text
    reset = text.split(head, 1)[1].split("}", 1)[0]
    lines = [line.strip() for line in reset.strip().splitlines()]
    assert lines and all(line.startswith("--lt-") and line.endswith(": initial;") for line in lines)
    page = lt.palette_text().split("body.theme-light:not(.lcd-direct) {", 1)[1].split("}", 1)[0]
    lt_names = {line.split(":")[0].strip() for line in page.splitlines() if line.strip().startswith("--lt-")}
    assert lt_names == {line.split(":")[0] for line in lines}
    # a sheet the light look brings (the pictures only show in windows), not the first page's
    with open(os.path.join(ROOT, "frontend", "src", "style.css"), encoding="utf-8") as f:
        assert "58-light-lcd-reset.css" not in f.read()
    with open(os.path.join(ROOT, "frontend", "src", "styles", "light-lazy.css"), encoding="utf-8") as f:
        assert "@import './58-light-lcd-reset.css';" in f.read()


# --- UX-10: semantic colour tokens --------------------------------------------------------

# var(--lt-...) colours left in the sources; lower it when you replace some, never raise it
HARD_CODED_BASELINE = 493


def _sources_text():
    for f in lt.sources():
        with open(f, encoding="utf-8") as fh:
            yield f, fh.read()


def test_every_semantic_token_is_defined_with_its_colour():
    with open(lt.TOKEN_FILE, encoding="utf-8") as f:
        text = f.read()
    for (_k, h), name in lt.SEMANTIC.items():
        assert lt.key(lt.parse(lt.token_value(name))) == h, name
        if name in lt.LIGHT_BY_HAND:
            continue
        assert f"--{name}: {lt.token_value(name)};" in text, f"{name} is not defined in 50-components.css"


def test_mapped_colours_use_their_token():
    left = []
    for f, text in _sources_text():
        for m in lt.VAR_USE.finditer(text):
            if (m.group(1), m.group(2)) in lt.SEMANTIC:
                left.append(f"{os.path.relpath(f, ROOT)}: {m.group(0)}")
    assert not left, "run: python scripts/light_theme.py tokens\n" + "\n".join(left[:10])


def test_hard_coded_colours_do_not_grow():
    n = sum(len(lt.VAR_USE.findall(text)) for _, text in _sources_text())
    assert n <= HARD_CODED_BASELINE, f"{n} hard-coded colours (baseline {HARD_CODED_BASELINE}): use a --zn- token"


def test_new_colours_get_the_token_directly():
    assert lt.rewrite_block("color: #fff; border: 1px solid rgba(255,255,255,0.08)") == (
        "color: var(--kb-text-strong); border: 1px solid var(--kb-line-8)"
    )
    assert lt.tokenize("background: var(--lt-b-0000004c, rgba(0, 0, 0, 0.3))") == "background: var(--kb-shade-30)"
    # a mismatched fallback is not swapped
    assert lt.tokenize("color: var(--lt-t-ffffffff, #eee)") == "color: var(--lt-t-ffffffff, #eee)"


def test_token_light_values_match_what_they_replaced():
    for name in lt.SEMANTIC.values():
        if name not in lt.LIGHT_BY_HAND:
            assert lt.token_light(name) is not None, name
    with open(lt.PALETTE, encoding="utf-8") as f:
        palette = f.read()
    assert f"--kb-shade-30: {lt.token_light('kb-shade-30')};" in palette
