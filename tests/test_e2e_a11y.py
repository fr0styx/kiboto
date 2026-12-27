"""FE-10 / FE-21: axe accessibility checks in a real browser, on desktop and on a touch phone.

Fails on any "serious" or "critical" WCAG 2.2 A/AA issue, which includes target-size (touch
targets of at least 24px or enough space around them). Covers the main windows, the setup
wizard, every Settings pane, the light theme, the file explorer with photos, the photo
viewer and the Docker cleanup dialog, on desktop and on a phone (UX-9). Needs the live test
server (KIBOTO_E2E_BASE, default :8082, like test_e2e_integration.py) and
node_modules/axe-core (npm ci). With KIBOTO_E2E_MEDIA_DIR set to a folder the server can
browse, sample photos go there.

Issues already known when a view was added are listed in tests/a11y_baseline.json; any other
issue fails. KIBOTO_A11Y_UPDATE=1 rewrites that file (only to remove entries, please).
"""

import json
import os

import pytest

from tests.test_e2e_integration import _skip_or_fail, is_server_reachable

BASE = os.environ.get("KIBOTO_E2E_BASE", "http://127.0.0.1:8082")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AXE = os.path.join(ROOT, "node_modules", "axe-core", "axe.min.js")
REPORT_ONLY = os.environ.get("KIBOTO_A11Y_REPORT") == "1"
UPDATE = os.environ.get("KIBOTO_A11Y_UPDATE") == "1"
BASELINE = os.path.join(ROOT, "tests", "a11y_baseline.json")
# Transitions and animations off while axe measures: a theme switch fades colours over 150 ms, and
# a slow runner measured them halfway (3 Nov 2026: the light sidebar at 3.4:1 mid-fade, 7.5:1 after)
STILL = (
    "addEventListener('DOMContentLoaded', () => { const s = document.createElement('style'); "
    "s.textContent = '*, *::before, *::after { transition: none !important; animation: none !important }'; "
    "document.documentElement.appendChild(s); })"
)
MEDIA_DIR = os.environ.get("KIBOTO_E2E_MEDIA_DIR", "")
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
# UX-8: moderate issues count too (KIBOTO_A11Y_IMPACTS narrows it for a quick look)
IMPACTS = os.environ.get("KIBOTO_A11Y_IMPACTS", "moderate,serious,critical").split(",")

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable at http://127.0.0.1:8082",
)

VIEWS = [
    ("desktop", None, "body"),
    ("mission-control", "window.openManagementWindow && window.openManagementWindow()", "#management-window"),
    ("file-manager", "window.openFileManager && window.openFileManager()", ".file-manager-window"),
    ("containers", "window.openContainersManager && window.openContainersManager()", "#containers-manager-window"),
    # an app of its own since D2 (it was a Settings page); the old link opens it
    ("calendar", "location.hash = '#/calendar'", "#calendar-window"),
    # Kib's chat (kibcv-a): My chats, what Kib can see, the composer with its Web switch
    ("kib-chat", "window.openKibWindow && window.openKibWindow()", "#kib-window"),
    # Kib's settings: the gear in its window (setui-b; they were a Settings page)
    ("kib-settings", "window.openKibWindow && window.openKibWindow('settings')", "#kib-settings"),
    # the Notification Center (notifcv-a): the bell's panel, and its own Settings (the household's alerts
    # were a Settings page; the old link opens them). The panel is closed again before the next view.
    ("notif-center", "window.toggleNotificationCenter && window.toggleNotificationCenter()", "#notif-center-panel"),
    (
        "notif-settings",
        "document.getElementById('notif-center-panel').style.display = 'none'; "
        "window.openManagementSection && window.openManagementSection('mgmt-pane-notifications')",
        "#notif-settings-window",
    ),
    # Videos opens on Home: the Up next banner, rows of titled tiles and the library line. The windows
    # opened above are closed first: they open at the same spot, and the file manager's buttons would
    # sit under Videos' own (axe counts a covered button as a neighbour of the close button).
    (
        "videos",
        "document.querySelectorAll('.os-window.open').forEach((w) => { w.classList.remove('open'); "
        "w.style.display = 'none'; }); location.hash = '#/videos'",
        "#videos-window",
    ),
]


# Settings panes, opened one by one (UX-9)
PANES = [
    "mgmt-pane-storage-shares",
    "mgmt-pane-storage-care",  # Drive care (setui-b; the hidden disks inventory went)
    "mgmt-pane-storage-remotes",
    "mgmt-pane-network",
    "mgmt-pane-apps",  # Apps: the way into each app's settings (setui-b)
    "mgmt-pane-security",
    "mgmt-pane-users",
    "mgmt-pane-backups",  # Backup's first page; its other six are parts of it, Sign-in rules one of Security (setcv-e)
    "settings/backup/restore",
    "settings/backup/copies",
    "settings/backup/versions",
    "settings/backup/devices",
    "settings/backup/computers",  # PC backup on UrBackup (mkt-f)
    "settings/backup/settings",
    "settings/security/signin",
    # People, Shared folders and Network as pages, parts of their panes (setcv-f)
    "settings/people/invites",
    "settings/people/groups",
    "settings/people/kids",
    "settings/people/rules",
    "settings/folders/connect",
    "settings/folders/mac",
    "settings/folders/encrypted",
    "settings/folders/links",
    "settings/network/wiring",
    "settings/network/speed",
    "settings/network/services",
    "settings/network/watched",
    "mgmt-pane-events",
    "mgmt-pane-about",
    "mgmt-pane-wallpaper",
    "mgmt-pane-language",
    # the rest of Settings (18 Nov: a sweep of every page in every theme found 33 issues these
    # panes did not cover; each opens like the ones above, in dark and in light)
    "mgmt-sec-storage",  # Storage as one page (setcv-a)
    "mgmt-pane-chassis-twin",  # its Drives and pools, now a page behind it
    "mgmt-sec-away",
    "mgmt-sec-ups",
    "mgmt-pane-unraid",
    "mgmt-pane-hardware-copy",
    "mgmt-sec-activity",
    "mgmt-pane-connections",
    "mgmt-pane-sys-services",  # System's own pages (setui-b)
    "mgmt-pane-sys-power",
    "mgmt-pane-theme",
    "mgmt-pane-glass",
    "mgmt-pane-widgets",
]
MGMT = "#management-window"
# a page that is a part of its pane (setcv-e): what shows when it is open
PART_OF = {
    "settings/backup/restore": "bkp-restore",
    "settings/backup/copies": "bkp-copies",
    "settings/backup/versions": "bkp-versions",
    "settings/backup/devices": "bkp-devices",
    "settings/backup/computers": "bkp-computers",
    "settings/backup/settings": "bkp-settings",
    "settings/security/signin": "sec-signin",
    "settings/people/invites": "ppl-invites",
    "settings/people/groups": "ppl-groups",
    "settings/people/kids": "ppl-kids",
    "settings/people/rules": "ppl-rules",
    "settings/folders/connect": "shr-connect",
    "settings/folders/mac": "shr-mac",
    "settings/folders/encrypted": "shr-enc",
    "settings/folders/links": "shr-links",
    "settings/network/wiring": "net-p-wiring",
    "settings/network/speed": "net-p-speed",
    "settings/network/services": "net-p-services",
    "settings/network/watched": "net-p-watch",
}


# The pages are checked in parts, each a test of its own, so CI can run the parts at the same time
SETTINGS_PARTS = (1, 2, 3, 4)


def _part(items, part, parts):
    """The part'th (from 1) of `parts` runs of items, in order; together they are every item, once."""
    n = len(items)
    return items[n * (part - 1) // parts : n * part // parts]


def _panes(page, results, prefix, panes):
    for pane in panes:
        page.evaluate(f"() => (window.openManagementSection || window.openManagementWindow)({json.dumps(pane)})")
        try:
            page.wait_for_selector(f"#{PART_OF.get(pane, pane)}", state="visible", timeout=6000)
        except Exception:
            results[f"{prefix}{pane}"] = [
                {"id": "view-did-not-open", "impact": "critical", "count": 1, "sample": [pane]}
            ]
            continue
        page.wait_for_timeout(900)
        results[f"{prefix}{pane}"] = _axe(page, MGMT)


def _axe(page, selector):
    return page.evaluate(
        """async ([sel, tags, impacts]) => {
            const ctx = document.querySelector(sel) || document.body;
            const r = await axe.run(ctx, { runOnly: { type: 'tag', values: tags }, resultTypes: ['violations'] });
            return r.violations.filter(v => impacts.includes(v.impact))
                .map(v => ({ id: v.id, impact: v.impact, count: v.nodes.length,
                             sample: v.nodes.slice(0, 3).map(n => n.target.join(' ') + ' :: ' + (n.failureSummary || '').split('\\n')[1]) }));
        }""",
        [selector, TAGS, IMPACTS],
    )


def _photos():
    """A few sample photos in a folder the test server can browse; None when there is none."""
    if not MEDIA_DIR:
        return None
    from PIL import Image

    folder = os.path.join(MEDIA_DIR, "Photos")
    os.makedirs(folder, exist_ok=True)
    for i, size in enumerate([(1600, 1200), (1200, 1600), (1920, 1080)]):
        path = os.path.join(folder, f"IMG_{100 + i}.jpg")
        if not os.path.exists(path):
            Image.new("RGB", size, (40 + i * 60, 110, 170)).save(path, quality=80)
    return folder


def _login(page):
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
    page.add_script_tag(path=AXE)
    page.wait_for_timeout(800)
    login = _axe(page, "#login-overlay")
    if page.is_visible("#login-toggle-manual"):
        page.click("#login-toggle-manual")
    if page.is_visible("#login-username"):
        page.fill("#login-username", "admin")
    page.fill("#login-password", os.environ.get("KIBOTO_E2E_PASSWORD") or os.environ.get("WEB_PASSWORD", "admin"))
    page.click("#login-btn")
    page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=8000)
    page.reload(wait_until="domcontentloaded")
    # the desktop dock, or the launcher on a phone (phone mode hides the desktop, UX-13)
    page.wait_for_function(
        "() => ['#os-dock-container', '#phone-launcher'].some((s) => document.querySelector(s)"
        "?.checkVisibility({ visibilityProperty: true }))",
        timeout=8000,
    )
    page.add_script_tag(path=AXE)
    page.wait_for_timeout(1500)
    return login


def _open(page, results, name, opener, selector):
    if opener:
        page.evaluate(f"() => {{ {opener}; }}")
        try:
            page.wait_for_selector(selector, state="visible", timeout=6000)
        except Exception:
            results[name] = [{"id": "view-did-not-open", "impact": "critical", "count": 1, "sample": [selector]}]
            return False
        page.wait_for_timeout(1200)
    results[name] = _axe(page, selector)
    return True


def _explorer_and_viewer(page, results, prefix, folder):
    if not folder:
        return
    _open(
        page,
        results,
        f"{prefix}explorer-photos",
        f"window.openFileManager({json.dumps(folder)})",
        ".file-manager-window",
    )
    page.evaluate(
        "() => { const b = document.querySelector('.file-manager-window .fm-btn-view-icon'); b && b.click(); }"
    )
    page.wait_for_timeout(1200)
    results[f"{prefix}explorer-icons"] = _axe(page, ".file-manager-window")
    page.evaluate(
        "() => { const b = document.querySelector('.file-manager-window .fm-btn-view-list'); b && b.click(); }"
    )
    page.wait_for_timeout(600)
    photo = os.path.join(folder, "IMG_100.jpg")
    _open(
        page,
        results,
        f"{prefix}photo-viewer",
        f"window.openFilePreviewModal({json.dumps(photo)}, 'IMG_100.jpg')",
        "#quicklook-modal-overlay",
    )
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)


def test_main_views_have_no_serious_accessibility_issues():
    if not os.path.exists(AXE):
        _skip_or_fail("axe-core is not installed (npm ci)")
    from playwright.sync_api import sync_playwright

    folder = _photos()
    results = {}
    with sync_playwright() as p:
        browser = _browser(p)
        context, page = _desktop(browser)
        results["login"] = _login(page)
        for name, opener, selector in VIEWS:
            _open(page, results, name, opener, selector)
        # the old hardware drawer is no longer shown (Hardware 2): its cards are on the Hardware page,
        # checked with mgmt-pane-unraid above
        page.keyboard.press("Escape")
        page.evaluate("() => document.getElementById('drawer-close-btn')?.click()")
        page.wait_for_timeout(400)
        # App Center was closed before Videos was checked: open its Settings again for the clean-up
        # dialog, which is under Upkeep with the Docker details on
        if not page.is_visible("#btn-cw-prune"):
            page.evaluate("() => window.openContainersManager && window.openContainersManager({ view: 'settings' })")
            page.wait_for_timeout(1200)
        if not page.is_visible("#btn-cw-prune"):
            page.evaluate(
                "() => { const b = document.getElementById('aps-set-details');"
                " if (b && !b.checked) { b.checked = true; b.dispatchEvent(new Event('change')); } }"
            )
            page.wait_for_timeout(400)
        if page.is_visible("#btn-cw-prune"):
            page.evaluate("() => document.getElementById('btn-cw-prune').click()")  # the setup wizard may cover it
            try:
                page.wait_for_selector("#docker-prune-modal-window", state="visible", timeout=6000)
                page.wait_for_timeout(800)
                results["docker-cleanup"] = _axe(page, "#docker-prune-modal-window")
            except Exception:
                results["docker-cleanup"] = [
                    {
                        "id": "view-did-not-open",
                        "impact": "critical",
                        "count": 1,
                        "sample": ["#docker-prune-modal-window"],
                    }
                ]
            page.keyboard.press("Escape")
        _explorer_and_viewer(page, results, "", folder)
        # the setup wizard, one step at a time
        page.evaluate("() => window.openSetupWizard && window.openSetupWizard(null, false)")
        try:
            page.wait_for_selector("#setup-wizard-modal", state="visible", timeout=6000)
            page.wait_for_timeout(600)
            for step in (1, 2, 3, 4, 5, 6):  # the six-step setup (UX-17)
                results[f"wizard-step-{step}"] = _axe(page, "#setup-wizard-modal")
                if step in (1, 3, 4, 5):
                    page.click("#setup-wizard-next")
                elif step == 2:
                    page.evaluate(
                        "() => ['setup-current-pwd','setup-new-pwd','setup-confirm-pwd'].forEach((id, i) => { "
                        "const el = document.getElementById(id); if (el) el.value = i ? 'Axe-Check-Pass-1' : 'x'; })"
                    )
                    page.click("#setup-wizard-next")
                page.wait_for_timeout(300)
            page.evaluate("() => document.getElementById('setup-wizard-skip')?.click()")
        except Exception:
            results["wizard-step-1"] = [
                {"id": "view-did-not-open", "impact": "critical", "count": 1, "sample": ["#setup-wizard-modal"]}
            ]
        page.wait_for_timeout(400)
        # the Settings pages are checked by their own test (dark below, light after it), so CI can
        # run them on other runners at the same time
        # the cloud drive dialog: a form built from each provider's fields
        _open(
            page,
            results,
            "cloud-remote",
            "window.openNewCloudRemoteModal && window.openNewCloudRemoteModal()",
            "#modal-new-cloud-remote",
        )
        page.keyboard.press("Escape")
        page.evaluate("() => document.getElementById('modal-remote-close-btn')?.click()")
        page.wait_for_timeout(400)
        context.close()

        # A touch phone: where small targets hurt most
        phone = browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, bypass_csp=True
        )
        phone.add_init_script(STILL)
        page = phone.new_page()
        results["phone-login"] = _login(page)
        _explorer_and_viewer(page, results, "phone-", folder)
        _open(
            page, results, "phone-mission-control", "window.openManagementWindow && window.openManagementWindow()", MGMT
        )
        phone.close()
        browser.close()

    _check(results)


@pytest.mark.parametrize("part", SETTINGS_PARTS)
def test_settings_in_the_dark_theme_have_no_serious_accessibility_issues(part):
    """Every Settings page in the dark theme, a quarter of them per part."""
    if not os.path.exists(AXE):
        _skip_or_fail("axe-core is not installed (npm ci)")
    from playwright.sync_api import sync_playwright

    results = {}
    with sync_playwright() as p:
        browser = _browser(p)
        context, page = _desktop(browser)
        _login(page)  # the sign-in page is checked by the main views
        _panes(page, results, "", _part(PANES, part, len(SETTINGS_PARTS)))
        floored, solid = _glass_alphas(page)
        context.close()
        browser.close()
    _check(results)
    # A11-UX-2: the slider at its lowest still leaves Settings' glass at 0.88; More contrast makes it solid
    assert abs(floored - 0.88) < 0.005, floored
    assert solid == 1, solid


_ALPHA = """() => { const c = getComputedStyle(document.getElementById('management-window')).backgroundColor;
    const p = (c.match(/\\(([^)]*)\\)/) || [, ''])[1].split(/[\\s,\\/]+/).filter(Boolean);
    return p.length > 3 ? Number(p[3]) : 1; }"""


def _glass_alphas(page):
    """Settings' window glass with the see-through slider at its lowest (30%), then with the device's
    More contrast on (prefers-contrast: more)."""
    page.evaluate("() => document.documentElement.style.setProperty('--glass-opacity', '0.30')")
    page.wait_for_timeout(200)
    floored = page.evaluate(_ALPHA)
    page.emulate_media(contrast="more")
    page.wait_for_timeout(200)
    solid = page.evaluate(_ALPHA)
    page.emulate_media(contrast="no-preference")
    page.evaluate("() => document.documentElement.style.removeProperty('--glass-opacity')")
    return floored, solid


@pytest.mark.parametrize("part", SETTINGS_PARTS)
def test_settings_in_the_light_theme_have_no_serious_accessibility_issues(part):
    """Every Settings page again in the light theme, a quarter of them per part. Each part starts where
    the dark pages end (Settings open on its last page); the first also measures the desktop."""
    if not os.path.exists(AXE):
        _skip_or_fail("axe-core is not installed (npm ci)")
    from playwright.sync_api import sync_playwright

    results = {}
    with sync_playwright() as p:
        browser = _browser(p)
        context, page = _desktop(browser)
        _login(page)  # the sign-in page is checked by the other half
        last = PANES[-1]
        page.evaluate(f"() => (window.openManagementSection || window.openManagementWindow)({json.dumps(last)})")
        page.wait_for_timeout(900)
        page.evaluate("() => document.body.classList.add('theme-light')")
        page.wait_for_timeout(400)
        if part == 1:
            results["light-desktop"] = _axe(page, "body")
        _panes(page, results, "light-", _part(PANES, part, len(SETTINGS_PARTS)))
        context.close()
        browser.close()
    _check(results)


# lightfix-a: the other four themes in light mode, on the desktop and the pages that show the most
# kinds of surface (a sidebar, cards, lists, chips, forms), chosen through Appearance itself
OTHER_LIGHT_THEMES = ("fjord", "moss", "heather", "canyon")
THEME_PANES = [
    "mgmt-pane-theme",
    "mgmt-pane-storage-shares",
    "mgmt-pane-network",
    "mgmt-pane-security",
    "mgmt-pane-users",
    "mgmt-pane-backups",
    "mgmt-sec-storage",
    "mgmt-sec-activity",
]


def _choose_look(page, theme, mode):
    """Wait for the lazy settings pane and the applied look, even on a busy runner."""
    page.evaluate("() => (window.openManagementSection || window.openManagementWindow)('settings/you/look')")
    page.locator(f'.desktop-theme-preset[data-theme-id="{theme}"]').click(timeout=12000)
    page.wait_for_function("theme => document.body.classList.contains('kb-theme-' + theme)", arg=theme, timeout=12000)
    page.locator(f'[data-look-mode="{mode}"]').click(timeout=12000)
    page.wait_for_function(
        "light => document.body.classList.contains('theme-light') === light", arg=mode == "light", timeout=12000
    )


@pytest.mark.parametrize("part", (1, 2))
def test_the_other_light_themes_have_no_serious_accessibility_issues(part):
    """Fjord, Moss, Heather and Canyon in light mode (Lagoon's light pages are the test above): the
    desktop and a page of each kind, with the theme's own stylesheet loaded, as a person picks it."""
    if not os.path.exists(AXE):
        _skip_or_fail("axe-core is not installed (npm ci)")
    from playwright.sync_api import sync_playwright

    results = {}
    with sync_playwright() as p:
        browser = _browser(p)
        context, page = _desktop(browser)
        _login(page)
        try:
            for theme in _part(OTHER_LIGHT_THEMES, part, 2):
                _choose_look(page, theme, "light")
                assert page.evaluate("() => document.body.classList.contains('theme-light')"), theme
                assert page.evaluate(f"() => document.body.classList.contains('kb-theme-{theme}')"), theme
                results[f"light-{theme}-desktop"] = _axe(page, "body")
                for pane in THEME_PANES:
                    page.evaluate(
                        f"() => (window.openManagementSection || window.openManagementWindow)({json.dumps(pane)})"
                    )
                    page.wait_for_selector(f"#{pane}", state="visible", timeout=6000)
                    page.wait_for_timeout(700)
                    results[f"light-{theme}-{pane}"] = _axe(page, MGMT)
        finally:
            _choose_look(page, "lagoon", "dark")  # the account's look as the other tests expect it
            context.close()
            browser.close()
    _check(results)


def _browser(p):
    try:
        return p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"),
        )
    except Exception as e:
        _skip_or_fail(f"Playwright chromium not available: {e}")


def _desktop(browser):
    # axe is injected as a script, so the page's CSP must not block it in this test only
    context = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True)
    context.add_init_script(STILL)
    return context, context.new_page()


def _check(results):
    """Fails on issues the baseline does not list for these views. KIBOTO_A11Y_UPDATE=1 writes this
    test's views into the baseline and leaves the other test's as they are."""
    print(json.dumps(results, indent=1))
    known = {}
    if os.path.exists(BASELINE):
        with open(BASELINE, encoding="utf-8") as f:
            known = json.load(f)
    if UPDATE:
        found = dict(known)
        for k, vs in results.items():
            ids = sorted({v["id"] for v in vs})
            if ids:
                found[k] = ids
            else:
                found.pop(k, None)
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(found, f, indent=1, sort_keys=True)
            f.write("\n")
        return
    if not REPORT_ONLY:
        problems = {k: [v for v in vs if v["id"] not in known.get(k, [])] for k, vs in results.items()}
        problems = {k: v for k, v in problems.items() if v}
        assert not problems, "Serious accessibility issues:\n" + json.dumps(problems, indent=1)
