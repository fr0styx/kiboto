"""Every app window's minimize, maximize and close buttons look the same.

The shared window styles colour the title-bar buttons by their kind class (`min-btn`, `max-btn`,
`close-btn`) and draw the symbols on hover. A window that gives its buttons other classes shows
plain grey dots (Notes did). This opens each app on the live test server and compares its buttons'
computed colours, size and hover symbols with File Explorer's, in the dark and the light look, with
the window in front and behind another, and with a different see-through setting.
"""

from __future__ import annotations

import os

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard
from tests.test_e2e_keyboard_german import _browser
from tests.test_e2e_reload import _sign_in

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

# Apps that open a window of their own (File Explorer, the reference, first)
APPS = (
    "fm",
    "notes",
    "photos",
    "videos",
    "editor",
    "terminal",
    "monitor",
    "security-hub",
    "contacts",
    "papers",
    "sync",
    "docs",
    "containers",
    "cameras",
    "myapps",
    "vm",
    "kib",
    "calendar",
    "drive-health",
    "activity",
    "jobs",
    "console",
    "management",
)

OPEN_APP = """(id) => {
  const b = document.createElement('button');
  b.dataset.action = 'open-app';
  b.dataset.app = id;
  b.hidden = true;
  document.body.appendChild(b);
  b.click();
  b.remove();
}"""

# The title-bar buttons of every visible window: kind, colour, size and hover symbol
CONTROLS = """() => {
  const shown = (w) => {
    const s = getComputedStyle(w);
    const r = w.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 50 && r.height > 50;
  };
  const out = {};
  for (const w of document.querySelectorAll('.os-window, #management-window')) {
    if (!w.id || !shown(w)) continue;
    const head = w.querySelector('.os-window-controls, .management-window-controls');
    if (!head) continue;
    out[w.id] = [...head.querySelectorAll('button.win-btn')].map((b) => {
      const s = getComputedStyle(b);
      const kind = ['min', 'max', 'close'].find((k) => b.classList.contains(k + '-btn')) || null;
      return { kind, label: b.getAttribute('aria-label'), bg: s.backgroundColor, w: s.width, h: s.height,
               radius: s.borderRadius, img: s.backgroundImage };
    });
  }
  return out;
}"""

HOVER_IMAGES = """(id) => [...document.querySelectorAll('#' + id + ' .os-window-controls button.win-btn')]
  .map((b) => getComputedStyle(b).backgroundImage)"""


def _open(page, app):
    before = set(page.evaluate(CONTROLS))
    page.evaluate(OPEN_APP, app)
    try:
        page.wait_for_function(
            "(n) => Object.keys((" + CONTROLS + ")()).some((id) => !n.includes(id))", arg=list(before), timeout=8000
        )
    except Exception:
        pass  # an app that can't run here (no Docker) may not open a window; the counts below say enough


def _reference(page):
    btns = page.evaluate(CONTROLS)["file-manager-window"]
    ref = {b["kind"]: b for b in btns}
    assert set(ref) == {"min", "max", "close"}, btns
    return ref


def _same_as(ref, controls, where):
    bad = []
    for win, btns in controls.items():
        assert btns, f"{where}: {win} has no title-bar buttons"
        for b in btns:
            want = ref.get(b["kind"])
            got = (b["bg"], b["w"], b["h"], b["radius"])
            if want is None or got != (want["bg"], want["w"], want["h"], want["radius"]):
                bad.append(f"{win} {b['label']!r}: kind={b['kind']} {got}")
    assert not bad, f"{where}: title-bar buttons unlike File Explorer's:\n" + "\n".join(bad)


def _hover_images(page, win_id):
    """The buttons' symbols while the pointer is over the first one, with the window in front."""
    page.evaluate("(id) => { document.getElementById(id).style.zIndex = '99990'; }", win_id)
    page.hover(f"#{win_id} .os-window-controls button.win-btn >> nth=0")
    page.wait_for_timeout(250)
    got = page.evaluate(HOVER_IMAGES, win_id)
    page.mouse.move(2, 2)
    page.evaluate("(id) => { document.getElementById(id).style.zIndex = ''; }", win_id)
    return got


def test_every_window_has_the_same_title_bar_buttons():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
        for app in APPS:
            _open(page, app)
        _close_wizard(page)
        controls = page.evaluate(CONTROLS)
        assert "file-manager-window" in controls and "notes-window" in controls, sorted(controls)
        assert len(controls) >= 15, f"only {len(controls)} app windows opened: {sorted(controls)}"
        ref = _reference(page)
        # Notes sits behind the windows opened after it here
        _same_as(ref, controls, "dark look")

        # Hovering the buttons shows the same symbols as File Explorer's
        ref_hover = _hover_images(page, "file-manager-window")
        assert len(ref_hover) == 3 and all(img != "none" for img in ref_hover), ref_hover
        got = _hover_images(page, "notes-window")
        assert got == ref_hover, f"Notes' hover symbols {got} differ from File Explorer's {ref_hover}"

        # Another see-through setting and the light look change nothing about them
        page.evaluate("() => document.documentElement.style.setProperty('--glass-opacity', '0.9')")
        _same_as(ref, page.evaluate(CONTROLS), "other see-through")
        page.evaluate("() => document.body.classList.add('theme-light')")
        page.wait_for_timeout(300)
        _same_as(_reference(page), page.evaluate(CONTROLS), "light look")
        context.close()
        browser.close()
