"""Terminal split panes with a real pointer and a real layout.

The Terminal's own answers (what it can open, the permits, the shells) are made up here, so no shell
runs. What is checked is where things are on the page, which the unit tests cannot see.
"""

from __future__ import annotations

import json
import os
import re

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard
from tests.test_e2e_keyboard_german import _browser
from tests.test_e2e_reload import _sign_in
from tests.test_e2e_window_controls import OPEN_APP

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

TARGETS = {
    "edition": "os",
    "host_shell_available": True,
    "host_shell_enabled": True,
    "idle_timeout_seconds": 900,
    "max_tabs": 8,
    "containers": [{"id": "abc123456789", "name": "jellyfin", "image": "jellyfin", "status": "Up", "state": "running"}],
    "light_machines": [],
    "quick_checks": [],
    "keep_sessions": True,
    "background_limit_seconds": 0,
}
BOXES = "#tm-stage [data-tm-box]"


def _saying(text):
    return lambda route: route.fulfill(content_type="application/json", body=text)


def _answer(page):
    """The Terminal's answers: every shell opens at once and says which session it is."""
    said = {
        "**/api/terminal/targets": TARGETS,
        "**/api/terminal/snippets": [],
        "**/api/terminal/sessions": {"sessions": [], "ended": [], "others": []},
        "**/api/terminal/host/permit": {"permit": "p"},
        "**/api/docker/containers/*/terminal/permit": {"permit": "p"},
    }
    for url, body in said.items():
        page.route(url, _saying(json.dumps(body)))
    opened = []

    def shell(ws):
        opened.append(ws.url)
        ws.on_message(lambda _message: None)
        ws.send(json.dumps({"type": "session", "id": f"session-{len(opened)}", "name": f"Shell {len(opened)}"}))
        ws.send(b"$ ")

    page.route_web_socket(re.compile(r"/api/(terminal|docker)/.*/ws\?"), shell)


def _terminal(page):
    _answer(page)
    _sign_in(page)
    _close_wizard(page)
    page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
    page.evaluate(OPEN_APP, "terminal")
    page.click("[data-tm-act='open-host']", timeout=15000)
    page.wait_for_function("() => document.querySelector('.tm-pane .xterm-screen')", timeout=15000)


def _split(page, how, kind, panes):
    page.click("[data-tm-act='toggle-split-menu']")
    page.click(f"[data-tm-act='split-{how}']")
    page.click(f"[data-tm-pick-kind='{kind}']")
    page.wait_for_function(f"() => document.querySelectorAll('{BOXES} .xterm-screen').length === {panes}")
    page.wait_for_timeout(300)


def _middle(page, selector):
    box = page.locator(selector).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _top(page):
    return page.locator("#tm-stage").bounding_box()["y"]


def test_the_first_press_on_a_panes_close_button_closes_it():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _terminal(page)
        _split(page, "right", "host", 2)
        _split(page, "down", "container", 3)
        ids = page.eval_on_selector_all(BOXES, "(all) => all.map((b) => b.dataset.tmBox)")

        # a new pane still choosing has no "End session", a shell has: pressing the shell makes the toolbar
        # one row taller at this width, but not while the button is down
        page.click("[data-tm-act='toggle-split-menu']")
        page.click("[data-tm-act='split-down']")
        page.wait_for_timeout(300)
        top = _top(page)
        page.mouse.move(*_middle(page, f"[data-tm-box='{ids[0]}'] .xterm-screen"))
        page.mouse.down()
        page.wait_for_timeout(100)
        assert page.locator(f"[data-tm-box='{ids[0]}'].is-focused").count() == 1
        assert _top(page) == top, "the panes moved while the button was down"
        page.mouse.up()
        page.wait_for_selector("#tm-toolbar [data-tm-act='sess-end-tab']", timeout=3000)
        assert _top(page) > top, "the toolbar grew no row: this width no longer checks anything"

        # the x of a pane without the focus, pressed as slowly as a person does
        page.mouse.move(*_middle(page, f"[data-tm-pane-close='{ids[1]}']"))
        page.mouse.down()
        page.wait_for_timeout(100)
        page.mouse.up()
        page.wait_for_function(f"() => document.querySelectorAll('{BOXES}').length === 3", timeout=3000)
        assert page.locator(f"[data-tm-box='{ids[1]}']").count() == 0
        assert page.locator(f"[data-tm-box='{ids[0]}'].is-focused").count() == 1, "the pane in use lost the focus"
        browser.close()


def test_a_split_tab_in_a_narrow_window_shows_one_pane_and_buttons_for_the_others():
    from playwright.sync_api import sync_playwright

    shown = f"() => [...document.querySelectorAll('{BOXES}')].filter((b) => b.getClientRects().length).length"
    choose = "#tm-pane-switch [data-tm-pane-go]"
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _terminal(page)
        _split(page, "right", "container", 2)
        assert page.evaluate(shown) == 2
        assert not page.is_visible(choose)

        # an open window made narrow, then the page as narrow as a phone
        page.evaluate("() => { document.querySelector('.terminal-window').style.width = '640px'; }")
        for wide in (1440, 390):
            page.set_viewport_size({"width": wide, "height": 844})
            page.wait_for_function(f"() => ({shown})() === 1", timeout=5000)
            assert page.locator(choose).count() == 2
            stage = page.locator("#tm-stage").bounding_box()
            pane = page.locator(f"{BOXES} >> visible=true").bounding_box()
            assert pane["width"] > stage["width"] - 24, "the pane does not have the window's width"
            before = page.locator(f"{BOXES} >> visible=true").get_attribute("data-tm-box")
            page.click(f"{choose}[aria-selected='false']")
            assert page.locator(f"{BOXES} >> visible=true").get_attribute("data-tm-box") != before
            assert page.locator(choose).first.bounding_box()["height"] >= 44

        page.set_viewport_size({"width": 1440, "height": 900})
        page.evaluate("() => { document.querySelector('.terminal-window').style.width = '1280px'; }")
        page.wait_for_function(f"() => ({shown})() === 2", timeout=5000)
        assert not page.is_visible(choose)
        browser.close()
