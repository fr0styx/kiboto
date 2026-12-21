"""kbdui-1 in a real browser: Files' Settings › Keyboard shortcuts.

The button opens a titled panel under the header with the keys in groups, each key drawn as a key cap;
it does not push the settings cards down. Esc closes the panel only (Settings stays) and focus goes back
to the button. axe checks the open panel. Needs the live test server, like test_e2e_a11y.py.
"""

import os

import pytest

from tests.test_e2e_a11y import AXE, BASE, _axe
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard
from tests.test_e2e_keyboard_german import _browser, _sign_in_with_keyboard

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

WIN = ".file-manager-window"
BTN = "#fm-cfg-keys-btn"
POP = "#fm-cfg-keys"
FIRST_CARD_TOP = "() => document.querySelector('#fm-settings-modal .fm-cfg-card').getBoundingClientRect().top"


def test_the_keyboard_shortcuts_panel():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()  # axe
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        try:
            page.evaluate("() => window.openFileManager && window.openFileManager()")
            page.wait_for_selector(WIN + " .fm-settings-btn", state="visible", timeout=10000)
            page.click(WIN + " .fm-settings-btn")
            page.wait_for_selector(BTN, state="visible", timeout=6000)
            assert page.get_attribute(BTN, "aria-expanded") == "false"
            card_top = page.evaluate(FIRST_CARD_TOP)

            page.click(BTN)
            page.wait_for_selector(POP, state="visible", timeout=4000)
            assert page.get_attribute(BTN, "aria-expanded") == "true"
            assert page.get_attribute(POP, "role") == "dialog"
            assert page.inner_text(POP + " .fm-keys-title") == "Keyboard shortcuts"
            groups = page.eval_on_selector_all(POP + " .fm-keys-gtitle", "els => els.map((e) => e.textContent)")
            assert groups == ["Find and open", "Selection", "Move around", "Edit files"], groups
            assert page.eval_on_selector_all(POP + " kbd.fm-key", "els => els.length") >= 20
            assert "·" not in page.inner_text(POP)
            # a panel over the page: the cards stay where they were
            assert page.evaluate(FIRST_CARD_TOP) == card_top
            # every row inside the panel, none cut off at its right edge
            cut = page.evaluate(
                """() => { const box = document.querySelector('#fm-cfg-keys').getBoundingClientRect();
                return [...document.querySelectorAll('#fm-cfg-keys .fm-keys-row')]
                  .filter((r) => r.getBoundingClientRect().right > box.right + 1).length; }"""
            )
            assert cut == 0
            if os.path.exists(AXE):  # the panel as a screen reader meets it: no serious issue
                page.add_script_tag(path=AXE)
                found = _axe(page, POP)
                assert not found, f"accessibility issues in the keyboard shortcuts panel: {found}"

            # Esc closes the panel only; focus goes back to the button
            page.focus(POP + " .fm-keys-close")
            page.keyboard.press("Escape")
            page.wait_for_selector(POP, state="hidden", timeout=4000)
            assert page.get_attribute(BTN, "aria-expanded") == "false"
            assert page.evaluate("() => document.activeElement && document.activeElement.id") == "fm-cfg-keys-btn"
            assert page.is_visible("#fm-settings-modal")
        finally:
            browser.close()
