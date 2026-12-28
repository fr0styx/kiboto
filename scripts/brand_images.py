"""Draws Kiboto's install and start-up pictures into packaging/brand/ from the mark's own paths and the
brand fonts, with the Chromium that Kiboto's image carries for the LCD:

    docker run --rm -v "$PWD":/src -v <fonts folder>:/fonts -w /src -e PYTHONPATH=/src \\
        --entrypoint python <kiboto image> scripts/brand_images.py /fonts [iso installer grub plymouth]

The fonts folder holds MPLUSRounded1c-ExtraBold.ttf (used only here, for headings baked into pictures)
and the two Atkinson Hyperlegible fonts that packaging/brand/fonts also ships. The pictures are kept in
the repo, so building the install image needs no browser. Run it again after changing the art here."""

import base64
import os
import sys

from grub_box import PIECES, split
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from backend.services import boot_pictures

OUT = "packaging/brand"
LAGOON, DISPLAY, TEAL, GLOW, AMBER = "#0d2e2b", "#0a1113", "#33cdb8", "#4fd8c4", "#f6b44c"
INK, MUTED, ON_TEAL = "#e6efef", "#9fbdb8", "#04201c"
SOFT = "#a9c7c2"  # the second line on the start-up screens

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


def shoot(page, html: str, w: int, h: int, path: str, transparent: bool = False, scale: float = 1) -> None:
    """`scale`: the picture's own pixels for each one here (a splash grows with the screen)."""
    if scale != 1:
        page = page.context.browser.new_page(device_scale_factor=scale)
    page.set_viewport_size({"width": w, "height": h})
    page.set_content(
        f"<!doctype html><html><head><style>{CSS}html,body{{margin:0}}</style></head><body>{html}</body></html>"
    )
    page.wait_for_timeout(150)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    page.screenshot(path=path, omit_background=transparent, clip={"x": 0, "y": 0, "width": w, "height": h})
    if scale != 1:
        page.close()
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
    shoot(page, box(236, 56, "transparent", lockup(56)), 236, 56, f"{OUT}/iso/kiboto-lockup.png", transparent=True)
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


# Kib's eyes on the machine's display (340 x 318); "closing" and "closed" are the happy eyes' blink
MOODS = {
    "idle": f'<g fill="{GLOW}"><rect x="118" y="70" width="26" height="42" rx="13"/>'
    '<rect x="196" y="70" width="26" height="42" rx="13"/></g>',
    "down": f'<g fill="{GLOW}"><rect x="118" y="88" width="26" height="34" rx="13"/>'
    '<rect x="196" y="88" width="26" height="34" rx="13"/></g>',
    "happy": f'<path d="M114 98q17-30 34 0M192 98q17-30 34 0" fill="none" stroke="{GLOW}" stroke-width="13" stroke-linecap="round"/>',
    "closing": f'<path d="M114 97q17-13 34 0M192 97q17-13 34 0" fill="none" stroke="{GLOW}" stroke-width="12" stroke-linecap="round"/>',
    "closed": f'<path d="M115 95h32M193 95h32" fill="none" stroke="{GLOW}" stroke-width="10" stroke-linecap="round"/>',
    "asleep": '<path d="M116 94h30M194 94h30" fill="none" stroke="#2f8f83" stroke-width="10" stroke-linecap="round"/>',
}


def machine(mood: str, w: float, light: str = AMBER) -> str:
    """The machine with Kib on its display over four drives."""
    bays = ""
    for x in (34, 104, 174, 244):
        bays += (
            f'<rect x="{x}" y="196" width="62" height="92" rx="7" fill="#0c4a45"/>'
            f'<rect x="{x + 7}" y="204" width="48" height="5" rx="2.5" fill="#176c63"/>'
            f'<circle cx="{x + 31}" cy="276" r="3.4" fill="{GLOW}"/>'
        )
    return (
        f'<svg width="{w}" viewBox="0 0 340 318" style="display:block"><ellipse cx="170" cy="306" rx="140" ry="9" fill="#061b19" opacity=".55"/>'
        f'<path d="M46 8H294A40 40 0 0 1 334 48V166A8 8 0 0 1 326 174H14A8 8 0 0 1 6 166V48A40 40 0 0 1 46 8Z" fill="{TEAL}"/>'
        '<path d="M14 182H326A8 8 0 0 1 334 190V262A40 40 0 0 1 294 302H46A40 40 0 0 1 6 262V190A8 8 0 0 1 14 182Z" fill="#1fae9b"/>'
        '<path d="M46 8H294A40 40 0 0 1 332 36Q330 18 294 15H46Q10 18 8 36A40 40 0 0 1 46 8Z" fill="#7ee6d5" opacity=".7"/>'
        f'<rect x="42" y="38" width="256" height="106" rx="26" fill="{DISPLAY}"/>{MOODS[mood]}'
        f'{bays}<circle cx="311" cy="160" r="5" fill="{light}"/></svg>'
    )


def styled_box(folder: str, name: str, radius: int, fill: str | None, line: str | None = None) -> None:
    """One of GRUB's nine-piece boxes with round corners (`line`: a border of two pixels)."""
    many, w = 8, 2 * radius + 8 if radius > 8 else 2 * radius + 2
    big = Image.new("RGBA", (w * many, w * many), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    if fill:
        draw.rounded_rectangle((0, 0, w * many - 1, w * many - 1), radius * many, line or fill)
    if fill and line:
        draw.rounded_rectangle((2 * many, 2 * many, (w - 2) * many - 1, (w - 2) * many - 1), (radius - 2) * many, fill)
    whole = big.resize((w, w), Image.Resampling.LANCZOS)
    cut = {"start": (0, radius), "": (radius, w - radius), "end": (w - radius, w)}
    for piece in PIECES:
        top, bottom = cut["start" if "n" in piece else "end" if "s" in piece else ""]
        left, right = cut["start" if "w" in piece else "end" if "e" in piece else ""]
        whole.crop((left, top, right, bottom)).save(f"{folder}/{name}_{piece}.png")


def grub(page) -> None:
    """The installed machine's boot menu (theme.txt, pictures.txt): the ground with the machine, held at the
    screen's right edge, the heading, the line at the foot, the entries and the box around the chosen one."""
    folder = f"{OUT}/grub"
    shoot(
        page,
        box(
            1280,
            800,
            "linear-gradient(#0f3834,#0a2522)",
            f'<div style="position:absolute;right:92px;top:318px">{machine("idle", 330)}</div>',
        ),
        1280,
        800,
        f"{folder}/kiboto-ground.png",
        scale=1.5,
    )
    ground = Image.open(f"{folder}/kiboto-ground.png").convert("RGB")
    ground.quantize(256, Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB").save(
        f"{folder}/kiboto-ground.png", optimize=True
    )
    shoot(
        page,
        box(
            560,
            190,
            "transparent",
            f'{lockup(45)}<div style="position:absolute;left:0;top:98px;font:800 42px/61px Rounded;letter-spacing:-.2px;color:{INK};white-space:nowrap">Start Kiboto</div>'
            f'<div style="position:absolute;left:2px;top:156px;font:400 19px/28px Atkinson;color:{SOFT};white-space:nowrap">It starts by itself. You only need this when something is wrong.</div>',
        ),
        560,
        190,
        f"{folder}/kiboto-head.png",
        transparent=True,
    )
    shoot(
        page,
        box(
            520,
            26,
            "transparent",
            f'<div style="position:absolute;left:2px;top:0;font:400 18px/26px Atkinson;color:{SOFT};white-space:nowrap">Up and Down to choose, Enter to start</div>',
        ),
        520,
        26,
        f"{folder}/kiboto-foot.png",
        transparent=True,
    )
    os.makedirs(f"{folder}/icons", exist_ok=True)
    for name, (title, second) in boot_pictures.WORDS.items():
        boot_pictures.draw(title, second, f"{OUT}/fonts/AtkinsonHyperlegibleNext.ttf").save(
            f"{folder}/icons/{name}.png"
        )
    styled_box(folder, "kbox", 16, "#1d524c", TEAL)
    styled_box(folder, "kbno", 16, None)  # the other entries: the same room, nothing drawn
    styled_box(folder, "kbtr", 3, "#1d524c")  # there is more than fits: the bar beside the list
    styled_box(folder, "kbth", 3, TEAL)


def plymouth(page) -> None:
    """The splash's pictures (kiboto.script), at twice their size on a 1280 x 800 screen."""
    folder = f"{OUT}/plymouth/kiboto"
    for mood in ("happy", "closing", "closed", "down", "asleep"):
        shoot(page, machine(mood, 420), 420, 393, f"{folder}/machine-{mood}.png", transparent=True, scale=2)
    shoot(page, machine("asleep", 420, "#33524d"), 420, 393, f"{folder}/machine-off.png", transparent=True, scale=2)
    shoot(page, lockup(50), 210, 50, f"{folder}/lockup.png", transparent=True, scale=2)
    for name, w, h, style in (
        ("field", 460, 54, f"background:#0a2522;border:2px solid {AMBER};border-radius:13px;box-sizing:border-box"),
        ("dot", 9, 9, f"background:{INK};border-radius:5px"),
        ("track", 245, 7, "background:#1c3b38;border-radius:3.5px"),
        ("fill", 8, 7, f"background:{AMBER}"),
    ):
        inner = f'<div style="width:{w}px;height:{h}px;{style}"></div>'
        shoot(page, inner, w, h, f"{folder}/{name}.png", transparent=True, scale=2)


CSS = ""

if __name__ == "__main__":
    CSS = font_css(sys.argv[1] if len(sys.argv) > 1 else "/fonts")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page()
        wanted = sys.argv[2:] or ["iso", "installer", "grub", "plymouth"]
        for name, draw_them in (("iso", iso), ("installer", installer), ("grub", grub), ("plymouth", plymouth)):
            if name in wanted:
                draw_them(page)
        browser.close()
