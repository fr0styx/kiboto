"""sched-1 in a real browser: Settings › System › Scheduled tasks.

The page has its new name in the sidebar and over the page, with "Your own scripts" in it and no
switch for all scripts. A new script is made in its sheet; saving it asks for the administrator's
password in the usual password prompt (the sheet steps aside while it asks), and the script is
then a row with its pause switch. The script is deleted again at the end: the test account is
shared by the other browser tests. Needs the live test server, like test_e2e_a11y.py.
"""

import os

import pytest

from tests.e2e_admin import PASSWORD
from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard
from tests.test_e2e_keyboard_german import _browser, _sign_in_with_keyboard

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

NAME = "e2e nightly tidy"
# the script made here deleted again by the API, if the page could not do it
FORGET = """async (name) => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const headers = { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) };
  const view = await fetch('/api/scripts', { credentials: 'include', headers }).then((r) => r.json());
  for (const s of view.scripts || [])
    if (s.name === name) await fetch('/api/scripts/' + s.id, { method: 'DELETE', credentials: 'include', headers });
}"""


def test_scheduled_tasks_page_and_a_script_saved_with_the_password():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        try:
            page.evaluate("() => window.openManagementWindow && window.openManagementWindow('settings/system/tasks')")
            entry = page.wait_for_selector('[data-settings-page="system/tasks"]', state="visible", timeout=10000)
            assert entry.inner_text().strip() == "Scheduled tasks"
            pane = "#mgmt-pane-sys-services"
            page.wait_for_selector(pane + " #scripts-title", state="visible", timeout=10000)
            assert "Scheduled tasks" in page.inner_text(pane + " .sth-title")
            assert page.inner_text(pane + " #scripts-title") == "Your own scripts"
            assert not page.query_selector(pane + " #scripts-toggle"), "a switch for all scripts is still there"
            # the old address still opens it
            page.evaluate("() => window.openManagementWindow('settings/system/services')")
            page.wait_for_selector(pane + " #scripts-title", state="visible", timeout=6000)

            page.click("#scripts-add")
            page.wait_for_selector("#scripts-sheet[open] form", state="visible", timeout=6000)
            page.fill('#scripts-sheet [name="name"]', NAME)
            page.fill('#scripts-sheet [name="body"]', "echo tidy")
            page.click('#scripts-sheet button[type="submit"]')
            page.wait_for_selector("#elevation-password", state="visible", timeout=6000)
            # the sheet steps aside (it fades out) so the prompt over the page can be reached
            page.wait_for_selector("#scripts-sheet", state="hidden", timeout=3000)
            page.fill("#elevation-password", PASSWORD)
            page.click("#elevation-allow")
            row = page.wait_for_selector(f'{pane} .scx-row:has-text("{NAME}")', state="visible", timeout=10000)
            assert not page.query_selector("#scripts-sheet"), "the sheet stayed open after saving"
            assert "Every day at 03:30" in row.inner_text()
            switch = row.query_selector('[role="switch"]')
            assert switch is not None and switch.is_checked()
        finally:
            page.evaluate(FORGET, NAME)
            browser.close()
