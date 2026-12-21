"""ftree-1 in a real browser: Files' folder tree.

Off at first; turned on with its switch in Files' Settings, each place of the sidebar heads a tree
(role=tree, fmside-1). Opening a folder marks its row and opens the way to it; the arrow keys walk the tree and Enter
opens a folder in the window. The switch is turned off again at the end: the test account is shared by
the other browser tests. axe checks the open tree. Needs the live test server, like test_e2e_a11y.py.
"""

import contextlib
import json
import os
import shutil

import pytest

from tests.test_e2e_a11y import AXE, BASE, _axe
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import POOL, _close_wizard
from tests.test_e2e_keyboard_german import _browser, _sign_in_with_keyboard

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

WIN = ".file-manager-window"
ROW = WIN + ' [role="treeitem"][data-id={}]'
FOCUSED = "() => document.activeElement && document.activeElement.getAttribute('data-id')"
PLACES = """() => [...document.querySelectorAll('.file-manager-window [role="treeitem"][aria-level="1"]')]
  .map((r) => r.getAttribute('data-id'))"""
# the switch off again by the account's own preferences, if the page could not do it
TREE_OFF = """async () => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const headers = { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) };
  const me = await fetch('/api/auth/me', { credentials: 'include', headers }).then((r) => r.json());
  const files = { ...((me.preferences || {}).files || {}), folder_tree: false, side_folded: ['system'], tree_open: [] };
  await fetch('/api/auth/me/preferences', { method: 'PUT', credentials: 'include', headers, body: JSON.stringify({ files }) });
}"""


def _switch(page):
    """Files' Settings › Look › Show folder tree, clicked, and Settings closed again."""
    page.click(WIN + " .fm-settings-btn")
    page.wait_for_selector('[data-cfg="folder_tree"]', state="attached", timeout=6000)
    page.click('label.fm-cfg-row:has([data-cfg="folder_tree"])')
    page.click("#fm-cfg-close")
    page.wait_for_selector("#fm-settings-modal", state="detached", timeout=4000)


def test_the_folder_tree_by_keyboard():
    if not POOL or not os.path.isdir(POOL):
        pytest.skip("no browsable pool folder (KIBOTO_E2E_MEDIA_DIR)")
    from playwright.sync_api import sync_playwright

    made = made_top = None
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()  # axe
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        try:
            page.evaluate("() => window.openFileManager && window.openFileManager()")
            page.wait_for_selector(WIN + " .fm-settings-btn", state="visible", timeout=10000)
            assert not page.query_selector(WIN + ' [role="tree"]'), "the folder tree is on before it was turned on"
            _switch(page)
            page.wait_for_selector(WIN + ' [role="tree"] [role="treeitem"]', state="visible", timeout=10000)

            # a place of the tree in the test pool, with a folder in it to walk to: one that is there, or
            # a shared folder the server names but nobody made yet (made here, removed at the end)
            places = page.evaluate(PLACES)
            pool = os.path.realpath(POOL)
            inside = [r for r in places if os.path.realpath(r) == pool or os.path.realpath(r).startswith(pool + os.sep)]
            top = next((r for r in inside if os.path.isdir(r)), None) or next(
                (r for r in inside if "/homes/" not in r), None
            )
            assert top, f"no place of the tree is in the test pool {POOL}: {places}"
            if not os.path.isdir(top):
                os.makedirs(top)
                made_top = top
            made = os.path.join(top, "Tree Walk")
            os.makedirs(os.path.join(made, "Branch", "Leaf"), exist_ok=True)
            page.evaluate(f"() => window.openFileManager({json.dumps(made)})")

            # the folder on screen is marked, and the way to it opened
            here = ROW.format(json.dumps(made))
            page.wait_for_selector(here + '[aria-selected="true"]', timeout=10000)
            assert page.get_attribute(ROW.format(json.dumps(top)), "aria-expanded") == "true"

            # Right opens it, Down goes into it, Enter opens that folder in the window
            page.focus(here)
            page.keyboard.press("ArrowRight")
            branch = ROW.format(json.dumps(made + "/Branch"))
            page.wait_for_selector(branch, timeout=6000)
            assert page.get_attribute(here, "aria-expanded") == "true"
            if os.path.exists(AXE):  # the tree as a screen reader meets it: no serious issue
                page.add_script_tag(path=AXE)
                found = _axe(page, WIN + ' [role="tree"]:has(' + here[len(WIN) + 1 :] + ")")  # the place's own tree
                assert not found, f"accessibility issues in the folder tree: {found}"
                page.focus(here)
            page.keyboard.press("ArrowDown")
            assert page.evaluate(FOCUSED) == made + "/Branch"
            page.keyboard.press("Enter")
            page.wait_for_selector(
                f'{WIN} .fm-row[data-path$="/Leaf"], {WIN} .fm-grid-card[data-path$="/Leaf"]', timeout=8000
            )
            page.wait_for_selector(branch + '[aria-selected="true"]', timeout=6000)
            # Left goes back up to the folder above, and closes it
            page.focus(branch)
            page.keyboard.press("ArrowLeft")
            assert page.evaluate(FOCUSED) == made
            page.keyboard.press("ArrowLeft")
            assert page.get_attribute(here, "aria-expanded") == "false"

            _switch(page)  # off again: the tree goes at once
            page.wait_for_selector(WIN + ' [role="tree"]', state="detached", timeout=6000)
        finally:
            with contextlib.suppress(Exception):
                page.evaluate(TREE_OFF)
            if made:
                shutil.rmtree(made, ignore_errors=True)
            if made_top:
                shutil.rmtree(made_top, ignore_errors=True)
            browser.close()
