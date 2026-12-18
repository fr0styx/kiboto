"""UX-8 and UX-13 in a real browser: a keyboard-only journey, and German text that fits.

Needs the live test server, like test_e2e_a11y.py. The German check lists buttons, labels and
headings whose text is cut off; overflows already known are in tests/german_overflow_baseline.json
(KIBOTO_GERMAN_UPDATE=1 rewrites it, to remove entries only, please). KIBOTO_GERMAN_SHOTS=<dir>
saves a screenshot of each view for a native speaker's review.
"""

import contextlib
import json
import os

import pytest

from tests.test_e2e_a11y import BASE, PANES
from tests.test_e2e_integration import _skip_or_fail, is_server_reachable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "german_overflow_baseline.json")
UPDATE = os.environ.get("KIBOTO_GERMAN_UPDATE") == "1"
SHOTS = os.environ.get("KIBOTO_GERMAN_SHOTS", "")
PASSWORD = os.environ.get("KIBOTO_E2E_PASSWORD") or os.environ.get("WEB_PASSWORD", "admin")

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

CUT_OFF = """(root) => {
  const sel = 'button, label, h1, h2, h3, .mgmt-sidebar-text, .btn-pill-toggle, .mgmt-app-title, .setup-steps li';
  const out = [];
  for (const el of (root || document).querySelectorAll(sel)) {
    if (!el.offsetParent || !el.textContent.trim()) continue;
    if (el.closest('.sr-only')) continue;  // read aloud only: clipped on purpose
    const st = getComputedStyle(el);
    const clips = st.overflow === 'hidden' || st.overflowX === 'hidden' || st.textOverflow === 'ellipsis' || st.whiteSpace === 'nowrap';
    if (clips && el.scrollWidth > el.clientWidth + 2) out.push((el.id ? '#' + el.id + ' ' : '') + el.textContent.trim().slice(0, 40));
  }
  return [...new Set(out)].sort();
}"""


def _browser(p):
    try:
        return p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"),
        )
    except Exception as e:
        _skip_or_fail(f"Playwright chromium not available: {e}")


# The account keeps the language a page chose (desktop preferences) and puts it on every later
# sign-in: a German test forgets it again (null), so the tests after it see the pages they expect
ENGLISH_AGAIN = """async () => {
  if (localStorage.getItem('kiboto_signed_in') !== '1') return;
  const page = localStorage.getItem('kiboto_page_key') || '';
  await fetch('/api/auth/me/preferences', {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) },
    body: JSON.stringify({ desktop: { kiboto_language: null } }),
  });
}"""


def _english_again(page):
    with contextlib.suppress(Exception):
        page.evaluate(ENGLISH_AGAIN)


def _sign_in_with_keyboard(page):
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
    page.wait_for_timeout(600)
    if page.is_visible("#login-toggle-manual"):
        page.focus("#login-toggle-manual")
        page.keyboard.press("Enter")
    if page.is_visible("#login-username"):
        page.focus("#login-username")
        page.keyboard.press("Control+A")  # the name may be filled in already
        page.keyboard.type("admin")
    page.focus("#login-password")
    page.keyboard.press("Control+A")
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    try:
        page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=4000)
    except Exception:
        page.focus("#login-btn")  # Enter in the field didn't submit: the button, by keyboard
        page.keyboard.press("Enter")
        page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=8000)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#management-desktop-icon", state="visible", timeout=15000)
    page.wait_for_timeout(1500)


def _close_setup_wizard(page):
    """The first-run wizard opens a moment after sign-in; on a busy machine it opened only after a test
    had closed it, and then covered the window the test was checking. Wait for it, then close it."""
    try:
        page.wait_for_selector("#setup-wizard-modal.open", state="attached", timeout=8000)
    except Exception:
        return  # this account has no wizard to show
    page.evaluate("() => document.getElementById('setup-wizard-modal').classList.remove('open')")
    page.wait_for_selector("#setup-wizard-modal.open", state="detached", timeout=4000)


def test_a_keyboard_only_journey():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        page.evaluate(
            "() => { const m = document.getElementById('setup-wizard-modal'); if (m) m.classList.remove('open'); }"
        )
        # Settings opens from the keyboard, takes focus, and Escape gives it back
        page.focus("#management-desktop-icon")
        page.keyboard.press("Enter")
        page.wait_for_selector("#management-window", state="visible", timeout=8000)
        page.wait_for_timeout(800)
        assert page.evaluate("() => document.getElementById('management-window').contains(document.activeElement)"), (
            "focus did not move into Settings"
        )
        page.keyboard.press("Escape")
        page.wait_for_timeout(800)
        assert (
            page.evaluate("() => document.activeElement && document.activeElement.id") == "management-desktop-icon"
        ), "focus did not come back"
        # the setup wizard can be walked with Tab and Enter
        page.evaluate("() => window.openSetupWizard && window.openSetupWizard(null, true)")
        page.wait_for_selector("#setup-wizard-modal", state="visible", timeout=6000)
        for _ in range(40):
            if page.evaluate("() => document.activeElement && document.activeElement.id") == "setup-wizard-next":
                break
            page.keyboard.press("Tab")
        assert page.evaluate("() => document.activeElement && document.activeElement.id") == "setup-wizard-next", (
            "Next can't be reached with Tab"
        )
        page.keyboard.press("Enter")
        assert page.is_visible("#setup-current-pwd"), "Enter on Next did not move to the password step"
        browser.close()


def test_start_menu_by_keyboard():
    """The Start menu: the dock's Start button opens it with Enter and the search box focused, Escape
    gives focus back to the button; Ctrl+K opens it too, and typing a name and Enter opens that app
    with focus inside its window. There is no magnifier in the dock any more."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        _sign_in_with_keyboard(page)
        _close_setup_wizard(page)
        page.wait_for_selector("#kb-start-btn", state="attached", timeout=8000)
        assert not page.query_selector(".dock-item-spotlight"), "the magnifier is still in the dock"
        page.focus("#kb-start-btn")
        page.keyboard.press("Enter")
        page.wait_for_selector("#kb-start", state="visible", timeout=8000)
        page.wait_for_function("() => document.activeElement && document.activeElement.id === 'kb-start-search'")
        page.keyboard.press("Escape")
        page.wait_for_selector("#kb-start", state="hidden", timeout=4000)
        assert page.evaluate("() => document.activeElement && document.activeElement.id") == "kb-start-btn", (
            "focus did not come back to the Start button"
        )
        page.keyboard.press("Control+K")
        page.wait_for_selector("#kb-start", state="visible", timeout=8000)
        # on a busy machine keys typed before the search box has focus go elsewhere, and an Enter
        # pressed while the results still answer a part of the words opens another row
        page.wait_for_function("() => document.activeElement && document.activeElement.id === 'kb-start-search'")
        # the account's language follows the person, and an earlier journey may have left it German:
        # type File Explorer's name as this desktop shows it (its icon's title)
        name = page.evaluate("() => document.getElementById('fm-desktop-icon').title")
        words = name[:9].lower()
        page.keyboard.type(words)
        page.wait_for_function(
            "([name, words]) => { const o = document.getElementById('kb-start-opt-0');"
            " const i = document.getElementById('kb-start-search');"
            " return !!o && o.textContent.includes(name) && i.value === words"
            " && i.getAttribute('aria-activedescendant') === 'kb-start-opt-0'; }",
            arg=[name, words],
            timeout=8000,
        )
        page.keyboard.press("Enter")
        page.wait_for_selector("#kb-start", state="hidden", timeout=4000)
        try:
            page.wait_for_function(
                "() => { const w = document.querySelector('.file-manager-window');"
                " return !!w && w.contains(document.activeElement); }",
                timeout=10000,
            )
        except Exception:  # say where focus went instead of a bare timeout
            where = page.evaluate(
                "() => { const a = document.activeElement;"
                " return (a && (a.id || a.className || a.tagName)) + ' | open: ' +"
                " [...document.querySelectorAll('.modal.open, dialog[open], .file-manager-window')]"
                ".map((d) => d.id || d.className).join(', '); }"
            )
            raise AssertionError(f"focus is not in File Explorer: {where}") from None
        browser.close()


def test_german_text_fits():
    from playwright.sync_api import sync_playwright

    found = {}
    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_init_script("localStorage.setItem('kiboto_language', 'de')")
        page = context.new_page()
        _sign_in_with_keyboard(page)

        def look(name, selector=None):
            found[name] = page.evaluate(CUT_OFF, page.query_selector(selector) if selector else None)
            if SHOTS:
                os.makedirs(SHOTS, exist_ok=True)
                page.screenshot(path=os.path.join(SHOTS, f"de-{name}.png"))

        look("desktop")
        page.evaluate("() => window.openManagementWindow && window.openManagementWindow()")
        page.wait_for_selector("#management-window", state="visible", timeout=8000)
        page.wait_for_timeout(1200)
        look("mission-control", "#management-window")
        for pane in PANES:
            page.evaluate(f"() => (window.openManagementSection || window.openManagementWindow)({json.dumps(pane)})")
            try:
                page.wait_for_selector(f"#{pane}", state="visible", timeout=6000)
            except Exception:
                continue
            page.wait_for_timeout(700)
            look(pane, "#management-window")
        page.evaluate("() => window.openSetupWizard && window.openSetupWizard(null, true)")
        page.wait_for_timeout(700)
        look("setup-wizard", "#setup-wizard-modal")
        _english_again(page)
        browser.close()

    found = {k: v for k, v in found.items() if v}
    if UPDATE:
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(found, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        return
    known = {}
    if os.path.exists(BASELINE):
        with open(BASELINE, encoding="utf-8") as f:
            known = json.load(f)
    new = {k: [x for x in v if x not in known.get(k, [])] for k, v in found.items()}
    new = {k: v for k, v in new.items() if v}
    assert not new, "German text cut off:\n" + json.dumps(new, indent=1, ensure_ascii=False)
