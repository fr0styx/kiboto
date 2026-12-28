"""Draws Kiboto's install and start-up pictures into packaging/brand/ from the mark's own paths and the
brand fonts, with the Chromium that Kiboto's image carries for the LCD:

    docker run --rm -v "$PWD":/src -v <fonts folder>:/fonts -w /src --entrypoint python <kiboto image> \\
        scripts/brand_images.py /fonts

The fonts folder holds MPLUSRounded1c-ExtraBold.ttf (used only here, for headings baked into pictures)
and the two Atkinson Hyperlegible fonts that packaging/brand/fonts also ships. The pictures are kept in
the repo, so building the install image needs no browser. Run it again after changing the art here."""

import base64
import os
import shutil
import sys

from grub_box import split
from PIL import Image
from playwright.sync_api import sync_playwright

OUT = "packaging/brand"
LAGOON, DISPLAY, TEAL, GLOW, AMBER = "#0d2e2b", "#0a1113", "#33cdb8", "#4fd8c4", "#f6b44c"
INK, MUTED, ON_TEAL = "#e6efef", "#9fbdb8", "#04201c"

BODY = (
    "M19 6H45A13 13 0 0 1 58 19V37.5A2.5 2.5 0 0 1 55.5 40H8.5A2.5 2.5 0 0 1 6 37.5V19A13 13 0 0 1 19 6Z"
    "M8.5 42.5H55.5A2.5 2.5 0 0 1 58 45V45A13 13 0 0 1 45 58H19A13 13 0 0 1 6 45V45A2.5 2.5 0 0 1 8.5 42.5Z"
)
SCREEN = "M19 13H45A6.5 6.5 0 0 1 51.5 19.5V27A6.5 6.5 0 0 1 45 33.5H19A6.5 6.5 0 0 1 12.5 27V19.5A6.5 6.5 0 0 1 19 13Z"
LIGHT = "M46.05 50.25A3.2 3.2 0 1 0 52.45 50.25A3.2 3.2 0 1 0 46.05 50.25Z"
WORD = (
    '<g fill="none" stroke="{ink}" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M3 2V38M3 29.5L17.5 15M9.2 23.3L19 38M29.5 16V38M40 2V38M114.5 6.5V31Q114.5 38 121.5 38H123.5M108 16H123.5"/>'
    '<circle cx="52" cy="26.25" r="12.25"/><circle cx="87.5" cy="26.25" r="12.25"/><circle cx="147" cy="26.25" r="12.25"/></g>'
    '<circle cx="29.5" cy="5.2" r="4.1" fill="{amber}"/>'
)


def eyes(open_: float) -> str:
    """Kib's eyes; open_ 1 = idle, 0 = closed (a blink is part of Idle, at most every 6 s)."""
    h = max(1.2, 11.0 * open_)
    cy = 23.25
    out = ""
    for cx in (24.75, 39.25):
        out += (
            f'<rect x="{cx - 3.25}" y="{cy - h / 2}" width="6.5" height="{h}" rx="{min(3.25, h / 2)}" fill="{GLOW}"/>'
        )
    return out


def mark(open_: float = 1.0, screen: str = DISPLAY) -> str:
    return f'<path d="{BODY}" fill="{TEAL}"/><path d="{SCREEN}" fill="{screen}"/>{eyes(open_)}<path d="{LIGHT}" fill="{AMBER}"/>'


def lockup(height: float, ink: str = INK) -> str:
    """Mark left, wordmark right, the wordmark's baseline on the mark's foot (the identity's lockup)."""
    w = height * 236 / 56
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 4 236 56" width="{w}" height="{height}">'
        f'<g transform="translate(-6 0)">{mark()}</g><g transform="translate(70 16.5)">{WORD.format(ink=ink, amber=AMBER)}</g></svg>'
    )


def font_css(fonts: str) -> str:
    def face(family: str, file: str, weight: str) -> str:
        with open(os.path.join(fonts, file), "rb") as f:
            data = base64.b64encode(f.read()).decode()
        return f"@font-face{{font-family:'{family}';src:url(data:font/ttf;base64,{data});font-weight:{weight};}}"

    return (
        face("Rounded", "MPLUSRounded1c-ExtraBold.ttf", "800")
        + face("Atkinson", "AtkinsonHyperlegibleNext.ttf", "200 800")
        + face("AtkinsonMono", "AtkinsonHyperlegibleMono.ttf", "200 800")
    )


def shoot(page, html: str, w: int, h: int, path: str, transparent: bool = False) -> None:
    page.set_viewport_size({"width": w, "height": h})
    page.set_content(
        f"<!doctype html><html><head><style>{CSS}html,body{{margin:0}}</style></head><body>{html}</body></html>"
    )
    page.wait_for_timeout(150)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    page.screenshot(path=path, omit_background=transparent, clip={"x": 0, "y": 0, "width": w, "height": h})
    print(path)


def box(w: int, h: int, bg: str, inner: str, extra: str = "") -> str:
    return (
        f'<div style="position:relative;width:{w}px;height:{h}px;background:{bg};overflow:hidden;{extra}">{inner}</div>'
    )


def iso(page) -> None:
    # BIOS menu and Debian's own menus behind "More options": the lockup alone, on lagoon
    shoot(
        page,
        box(
            640,
            480,
            LAGOON,
            f'<div style="position:absolute;left:40px;top:36px">{lockup(38)}</div>'
            f'<div style="position:absolute;right:40px;top:48px;font:800 12px Rounded;color:{MUTED}">Based on Debian 13</div>',
        ),
        640,
        480,
        f"{OUT}/iso/splash.png",
    )
    # Kiboto's own UEFI menu: lockup, heading and one line, over the theme's lagoon desktop colour
    shoot(
        page,
        box(
            688,
            176,
            "transparent",
            f'<div style="position:absolute;left:0;top:0">{lockup(47)}</div>'
            f'<div style="position:absolute;left:0;top:84px;font:800 30px/36px Rounded;color:{INK}">Install Kiboto OS</div>'
            f'<div style="position:absolute;left:0;top:126px;font:800 15px/22px Rounded;color:{MUTED}">'
            "The whole system disk becomes Kiboto&#8217;s; storage disks come later.</div>"
            f'<div style="position:absolute;right:0;top:8px;font:800 13px Rounded;color:#7fa39e">Based on Debian 13</div>',
        ),
        688,
        176,
        f"{OUT}/iso/kiboto-head.png",
        transparent=True,
    )
    highlight(page, f"{OUT}/iso", 30)


def highlight(page, folder: str, h: int) -> None:
    """The selected entry: a teal bar whose left end carries the amber light, drawn as its left end, middle
    and right end and cut into GRUB's nine pieces (grub_box.split)."""
    r = 4
    shoot(
        page,
        box(
            28,
            h,
            "transparent",
            f'<div style="position:absolute;inset:0;left:0;right:-8px;background:{TEAL};border-radius:{r}px 0 0 {r}px"></div>'
            f'<div style="position:absolute;left:10px;top:{h / 2 - 5}px;width:10px;height:10px;border-radius:5px;'
            f'background:{AMBER};box-shadow:0 0 0 2px {ON_TEAL}"></div>',
        ),
        28,
        h,
        f"{folder}/kbhl_w.png",
        transparent=True,
    )
    shoot(page, box(8, h, TEAL, ""), 8, h, f"{folder}/kbhl_c.png")
    shoot(
        page,
        box(
            8,
            h,
            "transparent",
            f'<div style="position:absolute;inset:0;left:-8px;background:{TEAL};border-radius:0 {r}px {r}px 0"></div>',
        ),
        8,
        h,
        f"{folder}/kbhl_e.png",
        transparent=True,
    )
    ends = [Image.open(f"{folder}/kbhl_{p}.png").copy() for p in ("w", "c", "e")]
    for path in split(folder, "kbhl", *ends):
        print(path)


def installer(page) -> None:
    """Debian's installer banner, 800 x 75: the lockup at its left; wider screens repeat its right edge
    column (logo_debian.ini), so that edge is the flat background colour."""
    for name, bg, line in (
        ("logo_debian.png", LAGOON, ""),
        ("logo_debian_dark.png", DISPLAY, f"border-bottom:2px solid {GLOW};box-sizing:border-box;"),
    ):
        shoot(
            page,
            box(800, 75, bg, f'<div style="position:absolute;left:24px;top:20px">{lockup(34)}</div>', line),
            800,
            75,
            f"{OUT}/installer/{name}",
        )


def grub(page) -> None:
    Image.new("RGB", (8, 8), LAGOON).save(
        f"{OUT}/grub/kiboto-ground.png"
    )  # the ground as a picture (theme.txt says why)
    shoot(page, box(236, 56, "transparent", lockup(56)), 236, 56, f"{OUT}/grub/kiboto-lockup.png", transparent=True)
    highlight(page, f"{OUT}/grub", 38)


def plymouth(page) -> None:
    """Two-step theme pictures: Kib blinking (the throbber loop, 30 frames a second: one blink in five
    seconds), the wordmark (watermark), and the passphrase prompt's pieces."""
    blink = {0: 1.0, 1: 0.6, 2: 0.15, 3: 0.15, 4: 0.6}
    for i in range(150):
        o = blink.get(i - 140, 1.0)
        shoot(
            page,
            box(168, 168, "transparent", f'<svg viewBox="6 6 52 52" width="168" height="168">{mark(o)}</svg>'),
            168,
            168,
            f"{OUT}/plymouth/kiboto/throbber-{i:04d}.png",
            transparent=True,
        )
    # two-step takes throbber- frames for its end animation when no animation- frames exist, and then
    # shows no throbber: one still frame under that name keeps the blinking loop where it belongs
    shutil.copyfile(f"{OUT}/plymouth/kiboto/throbber-0000.png", f"{OUT}/plymouth/kiboto/animation-0001.png")
    shoot(
        page,
        box(
            189,
            51,
            "transparent",
            f'<svg viewBox="0 0 172 46" width="189" height="51"><g transform="translate(4 3)">{WORD.format(ink=INK, amber=AMBER)}</g></svg>',
        ),
        189,
        51,
        f"{OUT}/plymouth/kiboto/watermark.png",
        transparent=True,
    )
    shoot(
        page,
        box(
            440,
            48,
            "transparent",
            f'<div style="position:absolute;inset:0;background:{DISPLAY};border:2px solid {GLOW};border-radius:10px"></div>',
        ),
        440,
        48,
        f"{OUT}/plymouth/kiboto/entry.png",
        transparent=True,
    )
    shoot(
        page,
        box(
            14,
            14,
            "transparent",
            f'<div style="width:10px;height:10px;margin:2px;border-radius:5px;background:{INK}"></div>',
        ),
        14,
        14,
        f"{OUT}/plymouth/kiboto/bullet.png",
        transparent=True,
    )
    shoot(
        page,
        box(
            40,
            40,
            "transparent",
            f'<svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="{MUTED}" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2"/>'
            '<path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
        ),
        40,
        40,
        f"{OUT}/plymouth/kiboto/lock.png",
        transparent=True,
    )
    shoot(
        page,
        box(
            120,
            24,
            "transparent",
            f'<div style="font:700 14px/24px Atkinson;color:{AMBER};text-align:center">Caps Lock is on</div>',
        ),
        120,
        24,
        f"{OUT}/plymouth/kiboto/capslock.png",
        transparent=True,
    )


CSS = ""

if __name__ == "__main__":
    CSS = font_css(sys.argv[1] if len(sys.argv) > 1 else "/fonts")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page()
        iso(page)
        installer(page)
        grub(page)
        plymouth(page)
        browser.close()
