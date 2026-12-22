"""Desktop themes (APP-B): the generated stylesheets, their contrast and look.js's tables."""

import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import themes  # noqa: E402

PAL = json.loads(Path(themes.PALETTES).read_text(encoding="utf-8"))
LOOK_JS = Path(ROOT, "frontend", "src", "look.js").read_text(encoding="utf-8")


THEME_META = json.loads(Path(ROOT, "frontend", "src", "theme-meta.json").read_text(encoding="utf-8"))


def _table(name):
    return THEME_META[name.lower()]


def test_the_stylesheets_match_the_generator():
    for theme in themes.THEMES:
        path = os.path.join(themes.OUT_DIR, f"{theme}.css")
        assert Path(path).read_text(encoding="utf-8") == themes.render(theme, PAL), (
            f"run python scripts/themes.py write ({theme})"
        )


def test_every_text_and_border_pair_reads_in_every_theme_and_at_every_tint():
    assert themes.contrast_failures(PAL) == []


def test_status_colours_are_the_same_in_every_dark_theme():
    for theme in themes.THEMES:
        r = themes.roles(theme, "dark", PAL)
        for k, v in r.items():
            if any(k.startswith(s) or k == f"on-{s}" for s in themes.STATUS):
                assert v == PAL["themes"]["lagoon"]["dark"][k], (theme, k)


def test_light_status_colours_keep_their_meaning_in_every_theme():
    """lightfix-a: light mode derives each theme's status inks from Lagoon's recipe at the theme's
    own hue offsets, so each reads at its target on that theme's own surfaces (the whole matrix is
    in themes.light_pairs()), and green stays green, red red, amber amber, blue blue."""
    hue = {"success": (120, 175), "warning": (40, 110), "danger": (0, 40), "info": (230, 290)}
    for theme in themes.THEMES:
        r = themes.roles(theme, "light", PAL)
        for status, (lo, hi) in hue.items():
            _L, _C, H = themes.to_lch(themes.parse(r[f"{status}-text"]))
            assert lo <= H % 360 <= hi or (status == "danger" and H % 360 >= 345), (theme, status, H)
        assert themes.light_failures(theme, r) == [], theme


def test_the_light_matrix_covers_every_role_on_every_surface_it_meets():
    pairs = themes.light_pairs()
    assert len(pairs) >= 99
    fgs = {fg for fg, _bg, _need in pairs}
    for role in ("n11", "n10", "n9", "primary-text", "primary-strong", "on-primary", "border", "focus"):
        assert role in fgs, role
    for status in ("success", "warning", "danger", "info"):
        assert f"{status}-text" in fgs, status
    # words on glass are checked over the darkest wallpaper (#10202A)
    assert themes.WORST_WALLPAPER == (16, 32, 42)
    assert any(isinstance(bg, tuple) for _fg, bg, _need in pairs)
    # no light block may hold a value the generator would not make
    assert themes.palette_light_stale(PAL) == []


def test_lagoon_is_the_brand_palette():
    # docs/BRAND.md: Lagoon's roles come from the brand tokens, unchanged (only the border is
    # lifted to 3:1 on every panel)
    r = themes.roles("lagoon", "dark", PAL)
    assert (r["primary"], r["accent"], r["bg"]) == ("#33cdb8", "#f6b44c", "#0a1113")
    # light mode: the research recipe (scripts/theme_palettes.json: lightRecipe), as it is
    light = themes.roles("lagoon", "light", PAL)
    assert (light["primary"], light["n0"], light["n1"], light["n11"]) == ("#0b8274", "#ffffff", "#f2f5f5", "#0f1b1a")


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


def test_look_preference_accepts_all_themes():
    from pydantic import ValidationError

    from backend.api.auth import LookPreference

    for theme_id in themes.THEMES:
        pref = LookPreference(theme=theme_id)
        assert pref.theme == theme_id
    with pytest.raises(ValidationError):
        LookPreference(theme="not-a-theme")


def test_collections_match_the_account_and_bundled_wallpapers():
    from typing import get_args

    from backend.api.auth import LookPreference
    from backend.services.wallpaper_choice import BUILTIN_PRESET_IDS

    collections = {k for k, spec in PAL["themes"].items() if "collection" in spec}
    assert len(collections) == 13
    assert set(get_args(LookPreference.model_fields["theme"].annotation)) == set(PAL["themes"])
    assert {f"scenic-collection-{k}" for k in collections} == {
        k for k in BUILTIN_PRESET_IDS if k.startswith("scenic-collection-")
    }
