"""fmside-1 in a real browser: Files' sidebar in sections.

An administrator's sidebar has its sections in order, with System last and folded at first; its heading opens
it, and the choice is kept with the account. An adult's sidebar has no System section. A shared folder named
isos is made for the test (a system folder, which shows under System as Disc images) and removed at the end,
with the adult account. Needs the live test server, like test_e2e_a11y.py.
"""

import contextlib
import json
import os

import pytest

from tests.test_e2e_a11y import AXE, BASE, _axe
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import POOL, _close_wizard, _confirmed, _delete_user, _post, _writes
from tests.test_e2e_keyboard_german import _browser, _sign_in_with_keyboard
from tests.test_e2e_window_session import _sign_in_as

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

WIN = ".file-manager-window"
SECTIONS = ["pinned", "shared", "views", "drives", "cloud", "system"]
ADULT, ADULT_PASS = "kbfmside", "fmside-Pass-1"
# the account's sidebar as it starts: System folded, no folder of the tree opened
SIDE_RESET = """async () => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const headers = { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) };
  const me = await fetch('/api/auth/me', { credentials: 'include', headers }).then((r) => r.json());
  const files = { ...((me.preferences || {}).files || {}), side_folded: ['system'], tree_open: [] };
  await fetch('/api/auth/me/preferences', { method: 'PUT', credentials: 'include', headers, body: JSON.stringify({ files }) });
}"""
FOLDED = """async () => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const me = await fetch('/api/auth/me', { credentials: 'include', headers: { 'X-Kiboto-Page': page } }).then((r) => r.json());
  return ((me.preferences || {}).files || {}).side_folded;
}"""
ORDER = "() => [...document.querySelectorAll('.file-manager-window [data-side]')].map((s) => s.dataset.side)"


def _listed(page, path):
    """True once Files' places list the shared folder at `path` (the server reads its shares every 30 s)."""
    roots = page.request.get(BASE + "/api/fs/roots", headers=_writes(page)).json()
    return any(h.get("path") == path for h in roots.get("household") or [])


def _open_files(page):
    page.evaluate("() => window.openFileManager && window.openFileManager()")
    page.wait_for_selector(WIN + " [data-side]", state="attached", timeout=10000)


def test_the_sidebar_in_sections():
    if not POOL or not os.path.isdir(POOL):
        pytest.skip("no browsable pool folder (KIBOTO_E2E_MEDIA_DIR)")
    from playwright.sync_api import sync_playwright

    isos = os.path.join(os.path.realpath(POOL), "isos")
    made_dir = made_share = False
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()  # axe
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        try:
            page.evaluate(SIDE_RESET)
            if not os.path.isdir(isos):
                os.makedirs(isos)
                made_dir = True
            names = [s.get("name") for s in page.request.get(BASE + "/api/samba/shares", headers=_writes(page)).json()]
            if "isos" not in names:
                made = _post(page, "/api/samba/shares", {"name": "isos", "path": isos})
                assert made.ok, made.text()
                made_share = True
            for _ in range(30):  # up to 45 s
                if _listed(page, isos):
                    break
                page.wait_for_timeout(1500)
            assert _listed(page, isos), "the new shared folder never reached Files' places"

            # an administrator: the sections in order, System last and folded, its folder named for what it is
            _open_files(page)
            order = page.evaluate(ORDER)
            assert order == [s for s in SECTIONS if s in order] and order[-1] == "system", order
            assert {"cloud", "system"} <= set(order), order
            toggle = WIN + ' [data-side-toggle="system"]'
            assert page.get_attribute(toggle, "aria-expanded") == "false"
            row = WIN + f' [data-side="system"] [data-path={json.dumps(isos)}]'
            assert not page.is_visible(row), "System shows its folders before it was opened"
            tree_row = WIN + f" .fm-sidebar-tree [data-path={json.dumps(isos)}]"
            page.wait_for_selector(tree_row, state="attached", timeout=5000)  # the tree draws after the window opens
            assert page.locator(tree_row).count() == 1  # once only
            page.click(toggle)
            page.wait_for_selector(row, state="visible", timeout=4000)
            assert page.get_attribute(toggle, "aria-expanded") == "true"
            assert page.inner_text(row + " .fm-tree-label").strip() == "Disc images"
            assert page.inner_text(row + " .fm-side-hint").strip() == "isos"
            page.wait_for_function(f"async () => JSON.stringify(await ({FOLDED})()) === '[]'", timeout=6000)
            if os.path.exists(AXE):  # the headings and the "+" as a screen reader meets them
                page.add_script_tag(path=AXE)
                found = _axe(page, WIN + " .fm-sidebar-tree")
                assert not found, f"accessibility issues in the sidebar: {found}"

            # an adult: no System section, whatever they may open
            _delete_user(page, ADULT)
            made = _post(page, "/api/users", {"username": ADULT, "password": ADULT_PASS, "role_id": "share_user"})
            assert made.ok, made.text()
            adult = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
            adult.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
            _sign_in_as(adult, ADULT, ADULT_PASS)
            _open_files(adult)
            order = adult.evaluate(ORDER)
            assert "system" not in order, order
            assert adult.locator(WIN + ' [data-side-toggle="system"]').count() == 0
            assert order == [s for s in SECTIONS if s in order], order
        finally:
            with contextlib.suppress(Exception):
                page.evaluate(SIDE_RESET)
            with contextlib.suppress(Exception):
                _delete_user(page, ADULT)
            if made_share:
                with contextlib.suppress(Exception):
                    page.request.delete(
                        BASE + "/api/samba/shares/isos", headers=_confirmed(page, "share.delete", "isos")
                    )
            if made_dir:
                with contextlib.suppress(OSError):
                    os.rmdir(isos)
            browser.close()
