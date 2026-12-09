"""vmfixh: the VM dialogs' buttons and the running badge were fixed light greys and greens, 1.4:1 on a
light theme's white. They now take the theme's tokens; this reads each of the five themes in dark and
light from the stylesheets and checks the pairs those rules draw at 4.5:1."""

import os
import re

import pytest

from scripts.themes import contrast, parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STYLES = os.path.join(ROOT, "frontend", "src", "styles")
THEMES = ("lagoon", "fjord", "moss", "heather", "canyon")
BLOCK = re.compile(r"([^{}]+)\{([^{}]*)\}")
DECL = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")


def _read(name):
    with open(os.path.join(STYLES, name), encoding="utf-8") as f:
        return re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)


def _wanted(sel, theme, mode):
    """The blocks that set the plain theme (no True black, no tint, no front screen)."""
    parts = {" ".join(p.split()) for p in sel.split(";")[-1].split(",")}  # after any @import line
    dark = {":root", "body", f"body.kb-theme-{theme}:not(.theme-light):not(.lcd-direct)"}
    light = {
        "body.theme-light",
        "body.theme-light:not(.lcd-direct)",
        f"body.kb-theme-{theme}.theme-light:not(.lcd-direct)",
    }
    return bool(parts & dark) if mode == "dark" else bool(parts & (dark | light))


def tokens(theme, mode):
    out = {}
    files = ["00-tokens.css", "01-themes.css", "50-components.css", "58-light-palette.css"]
    if theme != "lagoon":
        files.append(f"themes/{theme}.css")
    for name in files:
        text = _read(name)
        text = re.sub(r"@supports[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)  # the tint slider
        for sel, body in BLOCK.findall(text):
            if _wanted(sel, theme, mode):
                out.update({k: v.strip() for k, v in DECL.findall(body)})
    return out


def colour(toks, name, depth=0):
    v = toks[name]
    m = re.fullmatch(r"var\((--[\w-]+)(?:,\s*(.+))?\)", v)
    if m:
        return colour(toks, m.group(1), depth + 1) if m.group(1) in toks else parse(m.group(2))[:3]
    return parse(v)[:3]


def mix(fg, bg, share):
    return tuple(f * share + b * (1 - share) for f, b in zip(fg, bg, strict=True))


CASES = [(t, m) for t in THEMES for m in ("dark", "light")]


@pytest.mark.parametrize(("theme", "mode"), CASES)
def test_the_vm_dialog_colours_reach_4_5_to_1(theme, mode):
    toks = tokens(theme, mode)
    surface = colour(toks, "--c-raised")
    card = colour(toks, "--card") if "--card" in toks else surface
    for bg in (surface, card):
        assert contrast(colour(toks, "--kb-text-strong"), bg) >= 4.5  # .btn-console-act, the labels
        ok = colour(toks, "--kb-text-ok")  # .qemu-process-badge.active on its 10 % tint
        assert contrast(ok, mix(ok, bg, 0.10)) >= 4.5, (theme, mode, "running badge")
        warn = colour(toks, "--kb-text-warn")
        assert contrast(warn, mix(warn, bg, 0.10)) >= 4.5, (theme, mode, "paused badge")
    assert contrast(colour(toks, "--kb-confirm-on"), colour(toks, "--kb-confirm-ok")) >= 4.5  # .vmcon-go


def test_the_rules_use_those_tokens():
    css = _read("40-vm-console.css")

    def rule(sel):
        i = css.index(f"\n{sel} {{")
        return css[i : css.index("}", i)]

    assert "color: var(--kb-text-strong)" in rule(".btn-console-act")
    assert "var(--kb-confirm-ok)" in rule(".btn-console-act.vmcon-go")
    assert "color: var(--kb-text-ok)" in rule(".qemu-process-badge.active")
    assert "var(--kb-text-ok) 10%" in rule(".qemu-process-badge.active")
    for sel in (".btn-console-act", ".vnc-key-item", ".boot-order-label", ".firmware-label"):
        assert "#cbd5e1" not in rule(sel)
