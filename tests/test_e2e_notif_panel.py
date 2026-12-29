"""The bell's panel follows the browser window (notifui-1): it was placed once, in pixels, when it opened,
so a window made narrower cut it off with its buttons out of reach. Measured in a real browser, on the
live test server, with the panel open while the window changes."""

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

BOX = """() => {
  const of = (el) => { const r = el?.getBoundingClientRect(); return r && r.width ? [r.left, r.top, r.right, r.bottom] : null; };
  const panel = document.getElementById('notif-center-panel');
  return { panel: of(panel), bar: of(document.querySelector('.suite-navbar')), dock: of(document.getElementById('os-dock')),
    buttons: [...panel.querySelectorAll('.ncx-head button')].map(of), w: innerWidth, h: innerHeight,
    phone: document.body.classList.contains('phone-shell'), stacked: document.body.classList.contains('mobile-mode') };
}"""


def _resize(page, w, h):
    page.set_viewport_size({"width": w, "height": h})
    if w < 600:  # the phone's layout, which a busy machine takes longer to switch to
        page.wait_for_selector("body.phone-shell", state="attached", timeout=15000)
        page.wait_for_selector("#notif-center-panel.is-phone", state="attached", timeout=15000)
    page.wait_for_timeout(700)  # the layout's own switch, and the Dock's glide
    return page.evaluate(BOX)


def _inside(m, where):
    left, top, right, bottom = m["panel"]
    assert left >= 0 and top >= 0 and right <= m["w"] and bottom <= m["h"], (where, m)
    for b in m["buttons"]:
        assert b[0] >= left and b[2] <= right and b[1] >= top and b[3] <= bottom, (where, m)


def test_the_panel_stays_at_the_edge_while_the_window_changes():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1973, "height": 1158}).new_page()
        _sign_in(page)
        _close_wizard(page)
        page.wait_for_selector(".dock-notif-btn", timeout=15000)
        page.evaluate("window.toggleNotificationCenter()")
        page.wait_for_selector("#notif-center-panel .ncx-head", timeout=15000)
        wrong = {}  # every size that is off, not only the first
        for w, h in ((1973, 1158), (1666, 1158), (1000, 1158), (1000, 600), (1973, 600), (1973, 1158)):
            m = _resize(page, w, h)
            left, top, right, bottom = m["panel"]
            under, above = m["bar"][3], m["dock"][1]
            if (right, right - left) != (w - 12, 412) or not (under <= top <= under + 16 and 4 <= above - bottom <= 20):
                wrong[f"{w}x{h}"] = f"panel {m['panel']}, top bar ends {under}, Dock starts {above}"
        assert not wrong, wrong
        _inside(_resize(page, 760, 1158), 760)
        phone = _resize(page, 390, 844)  # the phone's layout: its page, edge to edge, with its own way back
        assert phone["phone"] and phone["panel"][0] == 0 and phone["panel"][2] == 390, phone
        page.wait_for_selector("#notif-center-panel [data-ncx='close']", state="detached", timeout=5000)
        back = _resize(page, 1666, 900)
        page.wait_for_selector("#notif-center-panel [data-ncx='close']", timeout=5000)
        if back["panel"]:
            _inside(back, "back from the phone")
            assert back["panel"][2] == 1666 - 12, back
        page.click("#notif-center-panel [data-ncx='close']")
        page.wait_for_selector("#notif-center-panel", state="hidden", timeout=5000)
        browser.close()


def test_in_a_narrow_window_the_panel_hangs_below_a_dock_kept_at_the_left_or_the_top():
    """The Dock is then a bar under the top bar: it covered the panel's head, its × included. The Dock's
    place is set on the page only, so the account's own stays."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 768, "height": 900}).new_page()
        _sign_in(page)
        _close_wizard(page)
        page.wait_for_selector(".dock-notif-btn", timeout=15000)
        page.evaluate("window.toggleNotificationCenter()")
        page.wait_for_selector("#notif-center-panel .ncx-head", timeout=15000)
        for place in ("left", "top", "bottom"):
            page.evaluate(
                "(p) => { const c = document.getElementById('os-dock-container');"
                " c.classList.remove('dock-pos-bottom', 'dock-pos-left', 'dock-pos-top'); c.classList.add('dock-pos-' + p); }",
                place,
            )
            m = _resize(page, 768, 900)
            _inside(m, place)
            assert m["stacked"] and not m["phone"], m
            (_l, top, _r, bottom), (_dl, d_top, _dr, d_bottom) = m["panel"], m["dock"]
            assert bottom <= d_top if place == "bottom" else 4 <= top - d_bottom <= 20, (place, m)
        browser.close()
