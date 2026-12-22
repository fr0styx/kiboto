"""The phone's All apps tab in a real browser (the Start menu on a phone).

A 390x844 touch phone: the Apps tab is All apps for everyone, a row opens its app as a
page with the tab still current, Back comes back to the list, a long press opens the row's menu,
and the ⋯ buttons are at least 44 px. The test account is an administrator, so it starts with the
regular list (Pinned and the groups switch; start-model.js compactFor); the letter picker is checked
in frontend/src/__tests__/start_phone.test.js. Needs the live test server, like test_e2e_a11y.py.
"""

import os
import re

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard, _sign_in
from tests.test_e2e_keyboard_german import _browser

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

LONG_PRESS = """(sel) => {
  const el = document.querySelector(sel);
  const r = el.getBoundingClientRect();
  const at = { bubbles: true, cancelable: true, pointerType: 'touch', isPrimary: true,
               clientX: r.left + 20, clientY: r.top + r.height / 2 };
  el.dispatchEvent(new PointerEvent('pointerdown', at));
  return true;
}"""
LIFT = """(sel) => {
  const el = document.querySelector(sel);
  el.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerType: 'touch' }));
}"""
SIZES = """() => Array.from(document.querySelectorAll('.phone-all-more, .phone-all-lbtn')).slice(0, 12)
  .map((b) => { const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })"""


def test_all_apps_on_a_phone():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page = context.new_page()
        # Two different sources can use the same name. Keep both badges visible even at phone width.
        name = "home-lab-long-machine-name-for-testing"
        page.route(
            re.compile(r"/api/vms\?launcher=1$"),
            lambda route: route.fulfill(
                json=[{"id": "vm-lab", "name": name, "os_family": "linux", "state": "stopped", "console": True}]
            ),
        )
        page.route(
            "**/api/containers",
            lambda route: route.fulfill(
                json={"here": True, "on": True, "containers": [{"name": name, "state": "running", "distro": "debian"}]}
            ),
        )
        _sign_in(page)
        _close_wizard(page)

        tab = '#phone-tabs [data-phone-tab="all"]'
        page.wait_for_selector(tab, state="visible", timeout=15000)
        assert not page.query_selector('#phone-tabs [data-phone-tab="apps"]'), "the App Center tab is still there"
        page.tap(tab)
        page.wait_for_selector('#phone-launcher[data-view="all"] .phone-all', state="visible", timeout=10000)
        page.wait_for_selector('.phone-all-open[data-key="fm"]', state="visible", timeout=10000)
        assert page.evaluate("() => document.activeElement && document.activeElement.id") != "phone-all-q", (
            "the search field took focus: the keyboard would cover the list"
        )
        # People: an admin-only entry that is not behind Advanced (App Center is, and a fresh server has it off)
        page.wait_for_selector('.phone-all-open[data-key="users"]', state="attached", timeout=10000)
        for w, h in page.evaluate(SIZES):
            assert w >= 44 and h >= 44, f"a target of {w}x{h} px is under 44 px"

        # an administrator starts with the regular list: Pinned and the groups switch, not the compact grid
        # (only guests and children start compact; each person can switch in Appearance)
        page.wait_for_selector(".phone-all:not(.phone-all-compact)", state="attached", timeout=4000)
        page.wait_for_selector(".phone-all-home .phone-all-h3", state="attached", timeout=4000)
        assert page.query_selector(".phone-all-view"), "an administrator's list has no groups switch"

        # a light machine's chip is "Light machine" (the Machines app's word); its label says the type in words
        for key, badge, said in (("vm:vm-lab", "VM", "VM"), (f"lxc:{name}", "Light machine", "LXC")):
            row = page.locator(f'.phone-all-home .phone-all-open[data-key="{key}"]').first
            chip = row.locator(".kb-start-name + .kb-start-chip")
            chip.wait_for(state="visible", timeout=10000)
            assert chip.inner_text() == badge
            assert said in (row.get_attribute("aria-label") or "")
            assert chip.evaluate("""chip => {
              const r = chip.getBoundingClientRect();
              const more = chip.closest('button').nextElementSibling.getBoundingClientRect();
              return r.width > 0 && r.right <= more.left && more.right <= innerWidth && chip.scrollWidth <= chip.clientWidth;
            }""")

        # a long press opens the row's menu (the shared bottom sheet); Cancel closes it
        page.evaluate(LONG_PRESS, '.phone-all-open[data-key="photos"]')
        page.wait_for_selector("#mobile-bottom-sheet.open", state="visible", timeout=4000)
        page.evaluate(LIFT, '.phone-all-open[data-key="photos"]')
        page.click("#sheet-cancel-btn")
        page.wait_for_selector("#mobile-bottom-sheet", state="hidden", timeout=4000)

        # a row opens its app as a page; the tab stays current; Back comes back to All apps. Photos has no
        # tab of its own (File Explorer would mark the Files tab, whose page it is)
        page.tap('.phone-all-home .phone-all-open[data-key="photos"]')
        page.wait_for_selector("body.phone-page-open", state="attached", timeout=10000)
        page.wait_for_function(
            "() => document.querySelector('[data-phone-tab=\"all\"]').getAttribute('aria-current') === 'page'",
            timeout=4000,
        )
        page.tap("#phone-back")
        page.wait_for_selector("body.phone-page-open", state="detached", timeout=4000)
        page.wait_for_selector('#phone-launcher[data-view="all"] .phone-all', state="visible", timeout=4000)
        browser.close()
