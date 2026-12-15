"""The five themes (APP-B): the generated stylesheets, their contrast and look.js's tables."""

import json
import os
import re
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import themes  # noqa: E402

PAL = json.loads(Path(themes.PALETTES).read_text(encoding="utf-8"))
LOOK_JS = Path(ROOT, "frontend", "src", "look.js").read_text(encoding="utf-8")


def _table(name):
    body = re.search(r"const " + name + r" = \{(.*?)\n\};", LOOK_JS, flags=re.S).group(1)
    return {k: re.findall(r"'(#[0-9a-f]{6})'", v) for k, v in re.findall(r"(\w+): (\[[^\]]*\])", body)}


def test_the_stylesheets_match_the_generator():
    for theme in themes.THEMES:
        path = os.path.join(themes.OUT_DIR, f"{theme}.css")
        assert Path(path).read_text(encoding="utf-8") == themes.render(theme, PAL), (
            f"run python scripts/themes.py write ({theme})"
        )


def test_every_text_and_border_pair_reads_in_every_theme_and_at_every_tint():
    assert themes.contrast_failures(PAL) == []


def test_status_colours_are_the_same_in_every_theme():
    for theme in themes.THEMES:
        for mode in ("dark", "light"):
            r = themes.roles(theme, mode, PAL)
            for k, v in r.items():
                if any(k.startswith(s) or k == f"on-{s}" for s in themes.STATUS):
                    assert v == PAL["themes"]["lagoon"][mode][k], (theme, mode, k)


def test_lagoon_is_the_brand_palette():
    # docs/BRAND.md: Lagoon's roles come from the brand tokens, unchanged (only the border is
    # lifted to 3:1 on every panel)
    r = themes.roles("lagoon", "dark", PAL)
    assert (r["primary"], r["accent"], r["bg"]) == ("#33cdb8", "#f6b44c", "#0a1113")
    assert themes.roles("lagoon", "light", PAL)["primary"] == "#0a7a70"


def test_teal_moves_to_the_theme_and_status_colours_stay():
    assert themes.move("#33cdb8", "fjord", "dark", PAL) != "#33cdb8"  # Lagoon's teal
    for status in ("#46c776", "#f2b237", "#f26b5e", "#8db1ff", "#ffffff", "rgba(255, 255, 255, 0.08)"):
        assert themes.move(status, "canyon", "dark", PAL) == status


def test_look_js_knows_the_palettes_page_and_main_colours():
    page, primary = _table("PAGE"), _table("PRIMARY")
    for theme in themes.THEMES:
        t = PAL["themes"][theme]
        assert page[theme] == [t["dark"]["bg"], t["light"]["bg"]], theme
        assert primary[theme] == [t["dark"]["primary"], t["light"]["primary"]], theme


def test_look_js_translates_old_names_as_the_palettes_say():
    for old, new in PAL["migration"].items():
        if not isinstance(new, dict):
            continue  # yak: unchanged, outside the family
        m = re.search(r"\b" + old + r": \{([^}]*)\}", LOOK_JS)
        assert m, old
        entry = dict(re.findall(r"(\w+): '?(\w+)'?", m.group(1)))
        assert entry.get("theme") == new["theme"], old
        if "mode" in new:
            assert entry.get("mode") == new["mode"], old
        if new.get("trueBlack"):
            assert entry.get("trueBlack") == "true", old


def test_look_js_caps_the_tint_like_the_generator():
    caps = dict(re.findall(r"(\w+): (\d+(?:\.\d+)?)", re.search(r"const TINT_MAX = \{([^}]*)\}", LOOK_JS).group(1)))
    assert {k: float(v) for k, v in caps.items()} == themes.TINT_MAX


# A11-UX-1: a person's own accent keeps its hue and moves its lightness per mode
FITS = json.loads(Path(ROOT, "tests", "fixtures", "accent_fit.json").read_text(encoding="utf-8"))["fits"]


def test_every_offered_accent_reads_in_every_theme_mode_and_tint():
    offered = themes.offered_accents()
    assert len(offered) == 7  # Appearance's seven dots; the theme's own colour is the eighth
    assert themes.accent_failures(PAL, offered + list(FITS)) == []
    lim = themes.accent_limits(PAL)
    for accent in offered:
        for mode in ("dark", "light"):
            fit = themes.parse(themes.fit_accent(accent, mode, lim))[:3]
            for theme in themes.THEMES:
                p = themes.roles(theme, mode, PAL)
                assert themes.contrast(fit, themes.parse(p["on-primary"])[:3]) >= 4.5, (accent, theme, mode)
                assert themes.contrast(fit, themes.parse(p["surface"])[:3]) >= 3.0, (accent, theme, mode)


def test_the_fit_keeps_the_hue_and_moves_only_the_needed_way():
    lim = themes.accent_limits(PAL)
    for accent, want in FITS.items():
        L0, C0, H0 = themes.to_lch(themes.parse(accent))
        for mode in ("dark", "light"):
            got = themes.fit_accent(accent, mode, lim)
            assert got == want[mode], (accent, mode)  # accent-fit.js is held to the same table
            L, C, H = themes.to_lch(themes.parse(got))
            if C0 > 0.03 and C > 0.03:
                assert themes.hue_dist(H, H0) <= 2.0, (accent, mode, H0, H)
            assert L >= L0 - 1e-6 if mode == "dark" else L <= L0 + 1e-6, (accent, mode)
    # an accent that already reads is left as it is
    assert themes.fit_accent("#ffbe40", "dark", lim) == "#ffbe40"
    assert themes.fit_accent("#4c1d95", "light", lim) == "#4c1d95"
    # Amber, white words at 2.15:1 before (the audit's example), reads in light mode now
    assert themes.contrast(themes.parse(FITS["#f59e0b"]["light"]), (255, 255, 255)) >= 4.5


def test_accent_fit_js_has_the_generated_limits(tmp_path, monkeypatch):
    have, want = themes.accent_js_wants(PAL)
    assert have == want, "run python scripts/themes.py write (accent-fit.js)"
    # a stale limit is found by check and put right by write
    stale = tmp_path / "accent-fit.js"
    stale.write_text(have.replace(themes.accent_line(PAL), "const LIMIT = { dark: 0.2, light: 0.2 }; // old"))
    monkeypatch.setattr(themes, "ACCENT_JS", str(stale))
    monkeypatch.setattr(themes, "OUT_DIR", str(tmp_path / "themes"))
    assert themes.main(["themes.py", "check"]) == 1
    assert themes.main(["themes.py", "write"]) == 0
    assert stale.read_text() == have
    assert themes.main(["themes.py", "check"]) == 0
    monkeypatch.setattr(themes, "ACCENT_JS", str(tmp_path / "missing.js"))
    assert themes.accent_js_wants(PAL) == (None, None)
