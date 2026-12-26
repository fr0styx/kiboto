"""The page markup as the browser ends up with it: index.html with Mission Control's markup
(frontend/src/windows/management-window.html, inserted when first needed, FE-04) in its slot."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def with_management_markup(page: str) -> str:
    mc = (ROOT / "frontend" / "src" / "windows" / "management-window.html").read_text(encoding="utf-8")
    drawer = (ROOT / "frontend" / "src" / "windows" / "drawer.html").read_text(encoding="utf-8")
    page = re.sub(r'<template id="management-window-slot">.*?</template>', lambda _m: mc, page, count=1, flags=re.S)
    # the hardware-settings drawer is inserted with its code too (B6 first-load budget), and so are
    # the reading window and the setup wizard (budgetmv2)
    page = page.replace('<template id="led-drawer-slot"></template>', drawer, 1)
    for slot, name in (
        ("smart-modal-slot", "smart-dialog.html"),
        ("setup-wizard-slot", "setup-wizard.html"),
        ("diagnostics-preview-slot", "diagnostics-preview.html"),
        ("event-detail-slot", "event-detail.html"),
        ("fan-presets-slot", "fan-presets.html"),
        ("folder-browser-slot", "folder-browser.html"),
        ("user-dialogs-slot", "user-dialogs.html"),
        ("cloud-remote-slot", "cloud-remote.html"),
        ("console-window-slot", "console-window.html"),
        ("desktop-menus-slot", "desktop-menus.html"),
    ):
        part = (ROOT / "frontend" / "src" / "windows" / name).read_text(encoding="utf-8")
        page = page.replace(f'<template id="{slot}"></template>', part, 1)
    return page


def read_index_html() -> str:
    return with_management_markup((ROOT / "frontend" / "index.html").read_text(encoding="utf-8"))
