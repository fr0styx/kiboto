"""UX-38 in a real browser: the riskiest paths by keyboard alone, and German with no English left.

Needs the live test server, like test_e2e_a11y.py. Journeys: add a person, sign in with a
recovery code, find a folder in Files and come back, and delete a file and bring it back from the
Recycle Bin with Ctrl+Z.
The German run opens the sign-in screen, the people page and the backup pane at 820 and 390 px
and fails on any visible text that is still the English of a translated key.
"""

import json
import os
import re
import time

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_keyboard_german import PASSWORD, _browser, _english_again, _sign_in_with_keyboard

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POOL = os.environ.get("KIBOTO_E2E_MEDIA_DIR") or os.environ.get("POOL_PATH", "")

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

FOCUS_ID = "() => document.activeElement && document.activeElement.id"


def _tab_to(page, element_id, limit=40, back=False):
    """Tab (or Shift+Tab) until the element has focus, as a keyboard user would."""
    for _ in range(limit):
        if page.evaluate(FOCUS_ID) == element_id:
            return
        page.keyboard.press("Shift+Tab" if back else "Tab")
    assert page.evaluate(FOCUS_ID) == element_id, f"#{element_id} can't be reached with Tab"


def _tab_to_sel(page, selector, limit=40):
    """Tab until the element the selector names has focus."""
    check = f"() => document.activeElement && document.activeElement.matches({selector!r})"
    for _ in range(limit):
        if page.evaluate(check):
            return
        page.keyboard.press("Tab")
    assert page.evaluate(check), f"{selector} can't be reached with Tab"


ORIGIN = {"Origin": BASE}  # a cookie session's writes must come from the server's own pages (SEC-17)
# page keys of sessions signed in through _post rather than the page (whose own storage keeps it)
_PAGE_KEYS = {}


def _writes(page):
    """Headers for a write with the page's cookie: same origin, and the session's page key (ADR 0025)."""
    key = _PAGE_KEYS.get(id(page), "")
    if not key:
        try:
            key = page.evaluate("() => localStorage.getItem('kiboto_page_key') || ''")
        except Exception:
            key = ""  # a blank page has no storage of Kiboto's
    return {**ORIGIN, "X-Kiboto-Page": key} if key else dict(ORIGIN)


# a read by the page's own script sends the page key too (ADR 0025 step 2)
KEYED_TRASH = (
    "() => fetch('/api/fs/trash', {credentials: 'include',"
    " headers: {'X-Kiboto-Page': localStorage.getItem('kiboto_page_key') || ''}}).then((r) => r.json())"
)


def _post(page, path, data=None):
    r = page.request.post(BASE + path, data=data or {}, headers=_writes(page))
    if path == "/api/auth/login" and r.ok:
        _PAGE_KEYS[id(page)] = r.json().get("page_key") or ""
    return r


def _confirmed(page, action, target):
    r = _post(page, "/api/confirmations", {"action": action, "target": target})
    return {"X-Confirm-Token": r.json()["token"], **_writes(page)}


def _delete_user(page, username):
    users = page.request.get(BASE + "/api/users", headers=_writes(page)).json().get("users", [])
    for u in users:
        if u.get("username") == username:
            uid = str(u["id"])
            page.request.delete(BASE + f"/api/users/{uid}", headers=_confirmed(page, "users.delete", uid))


def _sign_in(page):
    """Keyboard sign-in that works at any width (the phone layout has no desktop icons)."""
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
    page.wait_for_timeout(600)
    if page.is_visible("#login-toggle-manual"):
        page.focus("#login-toggle-manual")
        page.keyboard.press("Enter")
    if page.is_visible("#login-username"):
        page.focus("#login-username")
        page.keyboard.press("Control+A")
        page.keyboard.type("admin")
    page.focus("#login-password")
    page.keyboard.press("Control+A")
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=10000)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_timeout(2500)


def _close_wizard(page):
    page.evaluate(
        "() => { const m = document.getElementById('setup-wizard-modal'); if (m) m.classList.remove('open'); }"
    )


def test_add_a_person_by_keyboard():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _delete_user(page, "kbjourney")
        page.evaluate("() => window.openManagementWindow('mgmt-pane-users')")
        page.wait_for_selector("#btn-add-user", state="visible", timeout=8000)
        page.focus("#btn-add-user")
        page.keyboard.press("Enter")
        page.wait_for_selector(".ap-dialog", state="visible", timeout=5000)
        # the flow moves focus inside itself a moment after it opens; Tab before that wanders the page
        page.wait_for_function(
            "() => document.querySelector('.ap-dialog')?.contains(document.activeElement)", timeout=5000
        )
        # 1. Who: the name, then the role with the arrow keys (Family member -> Kid)
        _tab_to_sel(page, ".ap-dialog [data-ap-name]")
        page.keyboard.type("Keyboard Journey")
        _tab_to_sel(page, '.ap-dialog input[name="ap-role"]:checked')
        page.keyboard.press("ArrowDown")
        assert page.evaluate("() => document.querySelector('input[name=\"ap-role\"]:checked').value") == "kid"
        _tab_to_sel(page, ".ap-dialog [data-ap-next]")
        page.keyboard.press("Enter")
        # 2. What they can use: the defaults
        page.wait_for_selector(".ap-dialog >> text=Step 2 of 3", timeout=5000)
        _tab_to_sel(page, ".ap-dialog [data-ap-next]")
        page.keyboard.press("Enter")
        # 3. How they get in: the account now, with a sign-in name and a first password
        page.wait_for_selector(".ap-dialog [data-ap-username]", state="visible", timeout=5000)
        _tab_to_sel(page, ".ap-dialog [data-ap-username]")
        page.keyboard.press("Control+A")
        page.keyboard.type("kbjourney")
        _tab_to_sel(page, ".ap-dialog [data-ap-password]")
        page.keyboard.type("journey-Pass-1")
        _tab_to_sel(page, ".ap-dialog [data-ap-next]")
        page.keyboard.press("Enter")
        page.wait_for_selector(".ap-dialog >> text=Keyboard Journey was added", timeout=8000)
        page.keyboard.press("Escape")
        try:
            page.wait_for_selector("#users-table-body >> text=@kbjourney", timeout=8000)
        finally:
            _delete_user(page, "kbjourney")
        browser.close()


def test_sign_in_with_a_recovery_code_by_keyboard():
    from playwright.sync_api import sync_playwright

    from backend.totp import generate_totp_code

    with sync_playwright() as p:
        browser = _browser(p)
        admin = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(admin)
        _delete_user(admin, "kbrecovery")
        r = _post(
            admin, "/api/users", {"username": "kbrecovery", "password": "recovery-Pass-1", "role_id": "share_user"}
        )
        assert r.ok, r.text()
        try:
            # the person turns two-step sign-in on (through the API: the setup dialog has its own tests)
            own = browser.new_context().new_page()
            assert _post(own, "/api/auth/login", {"username": "kbrecovery", "password": "recovery-Pass-1"}).ok
            setup = _post(own, "/api/auth/mfa/setup").json()
            enabled = _post(
                own,
                "/api/auth/mfa/enable",
                {
                    "secret": setup["secret"],
                    "code": generate_totp_code(setup["secret"]),
                    "current_password": "recovery-Pass-1",
                    "recovery_codes": setup["recovery_codes"],
                },
            )
            assert enabled.ok, enabled.text()
            code = enabled.json()["recovery_codes"][0]

            # ...and later signs in with a recovery code, by keyboard alone
            page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
            page.wait_for_timeout(600)
            if page.is_visible("#login-toggle-manual"):
                page.focus("#login-toggle-manual")
                page.keyboard.press("Enter")
            page.focus("#login-username")
            page.keyboard.press("Control+A")
            page.keyboard.type("kbrecovery")
            page.focus("#login-password")
            page.keyboard.type("recovery-Pass-1")
            page.keyboard.press("Enter")
            page.wait_for_selector("#login-step-mfa", state="visible", timeout=8000)
            _tab_to(page, "mfa-toggle-recovery")
            page.keyboard.press("Enter")
            assert page.evaluate(FOCUS_ID) == "mfa-challenge-code", "the code field did not take focus"
            page.keyboard.type(code)
            page.keyboard.press("Enter")
            try:
                page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=8000)
            except Exception:
                shown = page.evaluate(
                    "() => [...document.querySelectorAll('#login-error, #login-sso-error, .toast, [role=alert]')].map((e) => e.textContent.trim()).filter(Boolean)"
                )
                raise AssertionError(f"the recovery code did not sign in; the page says: {shown}") from None
        finally:
            _delete_user(admin, "kbrecovery")
        browser.close()


@pytest.fixture
def journey_folder():
    if not POOL or not os.path.isdir(POOL):
        pytest.skip("no browsable pool folder (KIBOTO_E2E_MEDIA_DIR)")
    folder = os.path.join(POOL, "Keyboard Journey")
    os.makedirs(os.path.join(folder, "Inside"), exist_ok=True)
    with open(os.path.join(folder, "Inside", "note.txt"), "w") as f:
        f.write("found by keyboard\n")
    with open(os.path.join(folder, "restore-me.txt"), "w") as f:
        f.write("bring me back\n")
    yield folder
    import shutil

    shutil.rmtree(folder, ignore_errors=True)


def _open_files_at(page, path, expect):
    page.evaluate(f"() => window.openFileManager && window.openFileManager({json.dumps(path)})")
    page.wait_for_selector(
        f".fm-row[data-path$={json.dumps('/' + expect)}], .fm-grid-card[data-path$={json.dumps('/' + expect)}]",
        timeout=10000,
    )
    page.wait_for_timeout(500)


def _focus_list(page):
    page.evaluate(
        "() => { const w = [...document.querySelectorAll('.file-manager-window')].pop(); (w.querySelector('.fm-file-list, .fm-list, [role=grid], [role=listbox]') || w).focus(); }"
    )


def _select(page, name, limit=30):
    for _ in range(limit):
        sel = page.evaluate(
            "() => [...document.querySelectorAll('.fm-row.selected, .fm-grid-card.selected')].map((e) => e.dataset.path || e.textContent).join('|')"
        )
        if name in sel:
            return
        page.keyboard.press("ArrowDown")
    rows = page.evaluate(
        "() => [...document.querySelectorAll('.fm-row, .fm-grid-card')].map((r) => (r.dataset.path || '') + (r.classList.contains('selected') ? '*' : ''))"
    )
    raise AssertionError(
        f"{name} can't be selected with the arrow keys; rows: {rows}; focus: {page.evaluate(FOCUS_ID)}"
    )


def test_files_by_keyboard(journey_folder):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "Inside")
        _focus_list(page)
        _select(page, "Inside")
        page.keyboard.press("Enter")
        page.wait_for_selector(".file-manager-window >> text=note.txt", timeout=6000)
        page.keyboard.press("Alt+ArrowLeft")
        page.wait_for_selector(".file-manager-window >> text=restore-me.txt", timeout=6000)
        browser.close()


@pytest.mark.parametrize("view", ["icon", "list"])
def test_selecting_a_file_moves_nothing(journey_folder, view):
    """The selection bar lies over the toolbar: selecting a file must not push the files down (owner, 9 Dec)."""
    from playwright.sync_api import sync_playwright

    item = ".file-manager-window .fm-grid-card[data-path$='/restore-me.txt'], .file-manager-window .fm-row[data-path$='/restore-me.txt']"
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "restore-me.txt")
        page.evaluate(
            f"() => [...document.querySelectorAll('.file-manager-window')].pop().querySelector('.fm-btn-view-{view}')?.click()"
        )
        page.wait_for_selector(item, timeout=6000)
        page.wait_for_timeout(300)
        before = page.locator(item).last.bounding_box()
        page.locator(item).last.locator(".fm-card-checkbox, .fm-row-checkbox").first.check(force=True)
        page.wait_for_selector(".file-manager-window .fm-selection-bar", state="visible", timeout=4000)
        page.wait_for_timeout(300)
        after = page.locator(item).last.bounding_box()
        assert before and after
        assert abs(after["y"] - before["y"]) <= 1, f"{view} view: the file moved from y={before['y']} to y={after['y']}"
        page.keyboard.press("Escape")
        page.wait_for_selector(".file-manager-window .fm-selection-bar", state="hidden", timeout=4000)
        again = page.locator(item).last.bounding_box()
        assert again and abs(again["y"] - before["y"]) <= 1, f"{view} view: the file moved when the selection ended"
        if view != "list":
            # the view follows the person and is saved 600 ms later: put the list back and wait for that save,
            # or the tests after this one open Files in icon view and find no rows
            with page.expect_response(
                lambda r: r.url.endswith("/api/auth/me/preferences") and r.request.method == "PUT", timeout=6000
            ):
                page.evaluate(
                    "() => [...document.querySelectorAll('.file-manager-window')].pop().querySelector('.fm-btn-view-list')?.click()"
                )
        browser.close()


def test_delete_and_restore_by_keyboard(journey_folder):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "restore-me.txt")
        _focus_list(page)
        _select(page, "restore-me.txt")
        page.keyboard.press("Delete")  # into the bin at once, with Undo on the message (filesui-b): no question
        deadline = time.time() + 8
        while os.path.exists(os.path.join(journey_folder, "restore-me.txt")) and time.time() < deadline:
            time.sleep(0.3)
        assert not os.path.exists(os.path.join(journey_folder, "restore-me.txt")), (
            "Delete did not move the file to the Recycle Bin"
        )
        # the "Moved to the Recycle Bin" message offers Undo; Ctrl+Z takes it (UX-27) and brings the file back
        page.wait_for_selector("button:has-text('Undo')", state="visible", timeout=8000)
        page.keyboard.press("Control+z")
        deadline = time.time() + 8
        while not os.path.exists(os.path.join(journey_folder, "restore-me.txt")) and time.time() < deadline:
            time.sleep(0.3)
        assert os.path.exists(os.path.join(journey_folder, "restore-me.txt")), "Restore did not bring the file back"
        browser.close()


def test_rename_sort_and_the_menu_on_empty_space(journey_folder):
    """SET-05: rename works (it answered 422 for every way in), the sort by Modified survives a
    refresh with its arrow, and a right-click on empty space opens a menu while one item is selected."""
    from playwright.sync_api import sync_playwright

    old, new = os.path.join(journey_folder, "restore-me.txt"), os.path.join(journey_folder, "renamed by F2.txt")
    os.utime(old, (1_000_000_000, 1_000_000_000))  # the oldest item: last when the newest comes first
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "restore-me.txt")
        _focus_list(page)
        _select(page, "restore-me.txt")

        # the menu on empty space, with one item selected
        box = page.locator(".file-manager-window .fm-viewport").last.bounding_box()
        page.mouse.click(box["x"] + box["width"] - 40, box["y"] + box["height"] - 30, button="right")
        page.wait_for_selector("#fm-context-menu [data-act=paste]", state="visible", timeout=4000)
        page.keyboard.press("Escape")

        # rename with F2
        _focus_list(page)
        _select(page, "restore-me.txt")
        page.keyboard.press("F2")
        page.wait_for_selector(".file-manager-window input.fm-inline-rename-input")
        page.keyboard.press("Control+a")
        page.keyboard.type("renamed by F2.txt")
        page.keyboard.press("Enter")
        deadline = time.time() + 8
        while not os.path.exists(new) and time.time() < deadline:
            time.sleep(0.3)
        assert os.path.exists(new) and not os.path.exists(old), "F2 did not rename the file"
        page.wait_for_selector(".file-manager-window >> text=renamed by F2.txt", timeout=6000)

        # sort by Changed, newest first; the folder was written last, the renamed file is the oldest
        # (through the menu on empty space: the first window is too narrow to show that column)
        for act in ("sort-mtime", "sort-desc"):
            page.mouse.click(box["x"] + box["width"] - 40, box["y"] + box["height"] - 30, button="right")
            page.click(f"#fm-context-menu [data-act={act}]")
        names = "() => [...[...document.querySelectorAll('.file-manager-window')].pop().querySelectorAll('.fm-row')].map((r) => r.dataset.path.split('/').pop())"
        assert page.evaluate(names)[-1] == "renamed by F2.txt"
        # Refresh is in the folder's own menu (▾ beside its name, filescv-a)
        page.locator(".file-manager-window .fm-folder-menu-btn").last.click()
        page.locator(".file-manager-window .fm-menu-item[data-for='.fm-refresh-btn']").last.click()
        page.wait_for_timeout(1200)
        assert page.evaluate(names)[-1] == "renamed by F2.txt", "the sort was lost at the refresh"
        head = "(c) => { const el = [...document.querySelectorAll('.file-manager-window .fm-header-row .fm-col-' + c)].pop(); return [el.getAttribute('aria-label'), el.textContent.trim()]; }"
        assert page.evaluate(head, "mtime") == ["Changed (Descending)", "Changed ▼"], (
            "the arrow left the column that sorts"
        )
        assert page.evaluate(head, "name") == ["Name", "Name"]
        browser.close()


def test_escape_closes_a_menu_first_then_the_window_on_top(journey_folder):
    """Escape is used by the thing on top: a menu closes and its File Explorer stays; once nothing
    else needs the key, Escape closes the window on top (it closed nothing at all before)."""
    from playwright.sync_api import sync_playwright

    shown = (
        "() => [...document.querySelectorAll('.file-manager-window')].filter((w) => w.isConnected"
        " && getComputedStyle(w).display !== 'none' && !w.classList.contains('window-minimized')).length"
    )
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "restore-me.txt")
        before = page.evaluate(shown)
        assert before >= 1

        box = page.locator(".file-manager-window .fm-viewport").last.bounding_box()
        page.mouse.click(box["x"] + box["width"] - 40, box["y"] + box["height"] - 30, button="right")
        page.wait_for_selector("#fm-context-menu [data-act=paste]", state="visible", timeout=4000)
        page.keyboard.press("Escape")
        page.wait_for_selector("#fm-context-menu [data-act=paste]", state="hidden", timeout=4000)
        page.wait_for_timeout(300)
        assert page.evaluate(shown) == before, "Escape on the menu closed the File Explorer too"

        # the first Escape may clear a selection; with nothing left to use it, Escape closes the window
        _focus_list(page)
        for _ in range(2):
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            if page.evaluate(shown) < before:
                break
        assert page.evaluate(shown) == before - 1, "Escape did not close the window on top"
        browser.close()


def test_an_upload_onto_a_taken_name_asks(journey_folder, tmp_path):
    """SET-05, the owner's decision S16: the same name twice asks Replace, Keep both or Skip.
    It used to replace the file with no question and no copy in the Recycle Bin."""
    from playwright.sync_api import sync_playwright

    local = tmp_path / "restore-me.txt"
    local.write_text("the one from my computer\n")
    here = lambda name: os.path.join(journey_folder, name)  # noqa: E731

    def wait_for(path, what):
        deadline = time.time() + 8
        while not os.path.exists(path) and time.time() < deadline:
            time.sleep(0.3)
        assert os.path.exists(path), what

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in_with_keyboard(page)
        _close_wizard(page)
        _open_files_at(page, journey_folder, "restore-me.txt")
        picker = page.locator(".file-manager-window .fm-file-upload-input").last
        assert page.locator(".file-manager-window .fm-upload-btn").last.get_attribute("aria-label") == "Upload files"

        picker.set_input_files(str(local))
        page.wait_for_selector("#modal-fm-collision [role=dialog]", timeout=6000)  # the one clash dialog
        assert "restore-me.txt" in page.inner_text("#modal-fm-collision [role=dialog]")
        page.click("#fm-collision-keep-both")
        wait_for(here("restore-me (2).txt"), "Keep both did not save the second file")
        with open(here("restore-me.txt")) as f:
            assert f.read() == "bring me back\n", "the file that was there was changed"

        picker.set_input_files(str(local))
        page.wait_for_selector("#modal-fm-collision [role=dialog]", timeout=6000)
        page.click("#fm-collision-skip")
        page.wait_for_selector("#modal-fm-collision [role=dialog]", state="detached", timeout=4000)
        page.wait_for_timeout(800)
        assert sorted(n for n in os.listdir(journey_folder) if n.startswith("restore-me")) == [
            "restore-me (2).txt",
            "restore-me.txt",
        ]

        picker.set_input_files(str(local))
        page.wait_for_selector("#modal-fm-collision [role=dialog]", timeout=6000)
        page.click("#fm-collision-overwrite")
        deadline = time.time() + 8
        while time.time() < deadline:
            # the old file goes to the Recycle Bin first: for a moment the name is free
            if os.path.exists(here("restore-me.txt")):
                with open(here("restore-me.txt")) as f:
                    if f.read() == "the one from my computer\n":
                        break
            time.sleep(0.3)
        with open(here("restore-me.txt")) as f:
            assert f.read() == "the one from my computer\n", "Replace did not put the new file in place"
        binned = page.evaluate(KEYED_TRASH)
        assert any(str(i.get("original_path", "")).endswith("/restore-me.txt") for i in binned["items"]), (
            "the replaced file is not in the Recycle Bin"
        )
        browser.close()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_a_deleted_file_comes_back_from_the_bin_with_one_tap(journey_folder, width, height):
    """SET-05, bincv-a: the Bin is its own page in Files. Each row says who deleted it and has Put back,
    on a computer and on a phone, and the page says how long items stay."""
    from playwright.sync_api import sync_playwright

    gone = os.path.join(journey_folder, "restore-me.txt")
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": width, "height": height}).new_page()
        _sign_in(page)
        _close_wizard(page)
        deleted = _post(page, "/api/fs/delete", {"path": gone})
        assert deleted.status == 200 and not os.path.exists(gone), deleted.text()
        bins = page.evaluate(KEYED_TRASH)
        mine = next(i for i in bins["items"] if str(i.get("original_path", "")).endswith("/restore-me.txt"))
        assert mine["mine"] is True and mine["deleted_by"], mine  # who deleted it is recorded
        bin_folder = mine["path"][: mine["path"].index("/.RecycleBin") + len("/.RecycleBin")]
        page.evaluate(f"() => window.openFileManager && window.openFileManager({json.dumps(bin_folder)})")
        window = page.locator(".file-manager-window").last
        row = window.locator(f".fmbin-row[data-path={json.dumps(mine['path'])}]")
        row.wait_for(timeout=10000)
        assert "restore-me.txt" in row.inner_text()  # the name it had, not the stored one
        rules = window.locator(".fmbin-rules").inner_text()
        assert "30" in rules, rules
        assert row.locator(".fmbin-av").count() == 1  # the deleter's initial
        row.locator("[data-bin-act=preview]").click()
        viewer = page.locator("#quicklook-modal-dialog")
        assert "bring me back" in viewer.locator(".quicklook-code").inner_text(timeout=10000)
        assert viewer.locator("#ql-edit-btn, #ql-actions-btn").count() == 0
        assert not os.path.exists(gone)
        viewer.locator("#quicklook-close-btn").click()
        viewer.wait_for(state="detached")
        row.locator("[data-bin-act=restore]").click()
        deadline = time.time() + 8
        while not os.path.exists(gone) and time.time() < deadline:
            time.sleep(0.3)
        assert os.path.exists(gone), "Put back did not bring the file back"
        browser.close()


def test_a_question_from_the_restore_window_can_be_answered():
    """SET-06: the restore window is a native modal window. Its "are you sure?" was drawn under
    it, dimmed and dead, and the window opened in the top-left corner. The backup behind it is
    played by the test: only the page is under test here."""
    from playwright.sync_api import sync_playwright

    asked = []
    state = {
        "repo": {"id": "old-nas", "name": "Old NAS", "location": "rclone:cloud:nas"},
        "versions": [{"time": "2026-11-01T02:00:00Z", "paths": ["/mnt/user/Photos"]}],
        "settings": [{"time": "2026-11-01T02:00:00Z"}],
    }

    def restore_settings(route):
        asked.append(route.request.headers.get("x-confirm-token") or "")
        route.fulfill(
            status=428,
            content_type="application/json",
            body=json.dumps(
                {
                    "error": "confirmation_required",
                    "detail": "Restore system settings from a backup, replacing the current ones. Confirm to continue.",
                    "action": "system.restore",
                    "target": "",
                    "summary": "Restore system settings from a backup, replacing the current ones",
                    "code": 428,
                }
            ),
        )

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.route(
            "**/api/offsite/connect-kit",
            lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(state)),
        )
        # the card offers "Connect from a recovery kit" only where the backup tool is installed;
        # the machine that runs this test may not have it, and the page is what is under test
        page.route(
            "**/api/offsite",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"available": True, "repos": []})
            ),
        )
        page.route("**/api/offsite/repos/old-nas/restore-settings", restore_settings)
        _sign_in(page)
        _close_wizard(page)
        # Backup › Copies elsewhere holds the copies outside (setcv-e)
        page.evaluate("() => window.openManagementWindow && window.openManagementWindow('settings/backup/copies')")
        page.click("[data-off=connect]", timeout=15000)
        page.wait_for_selector("dialog#restore-box[open]")
        box = page.locator("dialog#restore-box").bounding_box()
        assert box["x"] > 100 and box["y"] > 20, f"the restore window is not centred: {box}"
        assert abs((box["x"] + box["width"] / 2) - 720) < 30, box

        page.fill("#restorebox-kit", "a recovery kit")
        page.click("[data-rb=connect]")
        page.click("[data-rb=settings]")
        page.wait_for_selector("#confirm-toast-modal", state="visible", timeout=6000)
        assert (
            page.evaluate("() => document.getElementById('confirm-toast-modal').closest('dialog')?.id") == "restore-box"
        )
        # the answer can be given: this click timed out before, with the card under the window
        page.click("#confirm-toast-modal #confirm-toast-cancel", timeout=5000)
        page.wait_for_selector("#confirm-toast-modal", state="hidden", timeout=4000)
        assert asked == [""], "the settings were asked for once, and never confirmed"
        assert page.is_visible("dialog#restore-box [data-rb=settings]")  # the window is still there
        browser.close()


def test_shut_down_asks_and_the_card_follows_the_machine():
    """SET-07: "Shut down" ended the machine after two seconds, without a question. It now asks,
    only asks the system inside, and the card follows by itself: "Shutting down", and "Turn off
    now" once the server offers it. The machine is played by the test."""
    from playwright.sync_api import sync_playwright

    vm = {
        "id": "vm-j1",
        "name": "alpha",
        "state": "running",
        "vcpus": 2,
        "ram_gb": 2,
        "disk_size_gb": 20,
        "disk_format": "qcow2",
        "bridge": "br0",
        "os_family": "linux",
    }
    sent = []

    def action(route):
        act = json.loads(route.request.post_data or "{}").get("action")
        sent.append(act)
        if act == "stop":
            vm.update(state="shutting_down", turn_off_offered=False)
        elif act == "force_off":
            vm.update(state="stopped")
            vm.pop("turn_off_offered", None)
        route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"status": "ok", "state": vm["state"]})
        )

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.route(  # the full list and the light one the page reads every 10 s (/api/vms?light=1)
            re.compile(r".*/api/vms(\?.*)?$"),
            lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps([vm])),
        )
        page.route("**/api/vms/vm-j1/action", action)
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => window.openVmManager && window.openVmManager()")
        card = page.locator("[data-vm-id=vm-j1]")
        card.locator("[aria-controls=vmx-more-vm-j1]").click(timeout=15000)  # "Shut down" is in the tile's "⋯"
        card.locator("#vmx-more-vm-j1 [data-cmd=stop]").click()
        page.wait_for_selector("#confirm-toast-modal", state="visible", timeout=6000)
        assert "alpha" in page.inner_text("#confirm-toast-modal")
        assert sent == [], "nothing is sent before the answer"
        page.click("#confirm-toast-modal #confirm-toast-ok")
        card.locator(".vm-shutting-note").wait_for(timeout=8000)
        assert sent == ["stop"]
        assert card.locator('[data-act="screen"]').is_visible()
        assert "Waiting for the machine to turn off" in card.locator(".vm-shutting-note").inner_text()
        assert card.locator(".btn-vm-start").count() == 0  # a machine that shuts down is not "stopped"
        assert card.locator(".btn-vm-force-off").count() == 0  # and nothing ends it yet

        vm["turn_off_offered"] = True  # two minutes later, on the server's clock
        card.locator(".btn-vm-force-off").wait_for(
            timeout=25000
        )  # the card reads the list again by itself (every 10 s)
        assert card.locator('[data-act="screen"]').is_visible()
        assert "boot disk" in card.locator(".vm-shutting-note").inner_text()
        card.locator(".btn-vm-force-off").click()
        page.wait_for_selector("#confirm-toast-modal", state="visible", timeout=6000)
        assert sent == ["stop"]
        page.click("#confirm-toast-modal #confirm-toast-ok")
        card.locator(".btn-vm-start").wait_for(timeout=8000)
        assert sent == ["stop", "force_off"]
        browser.close()


# every item of an open menu, at its four corners, is the item itself on screen (nothing covers or cuts it);
# a menu taller than the room it has scrolls, so each item is first scrolled into the menu's own view
# (the menu alone: scrolling the card around it would hide a cut)
_MENU_ITEMS_SEEN = """(sel) => [...document.querySelectorAll(sel + ' [role=menuitem]')].map((it) => {
  const menu = document.querySelector(sel);
  menu.scrollTop = it.offsetTop - menu.clientHeight / 2;
  const r = it.getBoundingClientRect();
  const seen = r.width > 0 && r.height > 0 && [[r.left + 2, r.top + 2], [r.right - 2, r.top + 2],
    [r.left + 2, r.bottom - 2], [r.right - 2, r.bottom - 2]].every(([x, y]) => {
      const hit = document.elementFromPoint(x, y);
      return !!hit && it.contains(hit);
    });
  return [it.dataset.cmd, seen, it.getAttribute('aria-disabled') === 'true'];
})"""


def test_a_machine_menu_shows_every_item_in_a_small_window():
    """A machine card's "⋯" menu was drawn inside the card, which cut it off after two items
    ("Delete" half shown, the rest hidden). In a small window every item is now on screen and can
    be clicked; the keys still work and Escape gives the focus back to the button."""
    from playwright.sync_api import sync_playwright

    vms = [
        {"id": f"vm-m{i}", "name": f"box {i}", "state": state, "vcpus": 2, "ram_gb": 2, "disk_size_gb": 20}
        for i, state in enumerate(["stopped", "running"])
    ]
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 800, "height": 520}).new_page()
        page.route(
            re.compile(r".*/api/vms(\?.*)?$"),
            lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(vms)),
        )
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => window.openVmManager && window.openVmManager()")
        for vm in vms:
            menu = f"#vmx-more-{vm['id']}"
            button = page.locator(f"[aria-controls=vmx-more-{vm['id']}]")
            button.click(timeout=15000)
            page.wait_for_selector(menu, state="visible", timeout=6000)
            box = page.locator(menu).bounding_box()
            assert box and box["y"] >= 0 and box["y"] + box["height"] <= 520 and box["x"] + box["width"] <= 800, box
            seen = page.evaluate(_MENU_ITEMS_SEEN, menu)
            assert len(seen) >= 3, seen
            assert [cmd for cmd, ok, _off in seen if not ok] == [], f"cut off or covered in {vm['state']}: {seen}"
            for cmd, _ok, off in seen:  # each one takes the pointer where it is drawn (a trial: nothing is done)
                item = page.locator(f"{menu} [data-cmd='{cmd}']")
                (item.hover if off else item.click)(trial=True, timeout=3000)  # a held item says why on hover
            page.keyboard.press("ArrowDown")
            assert page.evaluate(
                f"() => document.activeElement === document.querySelectorAll('{menu} [role=menuitem]')[1]"
            )
            page.keyboard.press("Escape")
            page.wait_for_selector(menu, state="hidden", timeout=3000)
            assert page.evaluate("() => document.activeElement.getAttribute('aria-controls')") == f"vmx-more-{vm['id']}"
        browser.close()


_LXC_ROOT_WORDS = (
    "lxc-create failed: ERROR: Missing required tool: xz\n"
    "lxc-create: lx-bad: lxccontainer.c: create_run_template: 1628 Failed to create container from template"
)


def test_a_light_machine_that_could_not_be_made_says_why():
    """lxcui-1: a light machine whose making failed showed root's words cut off on its tile. Its red
    line now opens the details, by mouse and by keyboard: the reason in plain words first, root's full
    words to select and copy, and Try again and Delete. Escape gives the focus back to the line."""
    from playwright.sync_api import sync_playwright

    bad = {
        "name": "lx-bad",
        "distro": "debian",
        "release": "trixie",
        "state": "failed",
        "error": _LXC_ROOT_WORDS,
        "cpus": 1,
        "memory_mb": 512,
        "network": "nat",
        "pool": "",
        "shares": [],
        "nesting": False,
        "autostart": False,
        "ips": [],
    }
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.route(  # the light machines are played by the test (the test server has none)
            re.compile(r".*/api/containers(\?.*)?$"),
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"here": True, "on": True, "why": "", "edition": "os", "containers": [bad]}),
            ),
        )
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => window.openVmManager && window.openVmManager()")
        line = page.locator('[data-ct="lx-bad"] .vmlx-why')
        line.wait_for(state="visible", timeout=15000)
        assert "missing a tool" in line.inner_text()
        line.click()
        sheet = page.locator("#modal-vm-lxc-why")
        sheet.wait_for(state="visible", timeout=6000)
        text = sheet.inner_text()
        assert "This Kiboto is missing a tool that light machines need: xz." in text
        assert "Failed to create container from template" in sheet.locator("pre.vmlx-why-pre").inner_text()
        for act in ("copy", "retry", "delete", "close"):
            assert sheet.locator(f'[data-why="{act}"]').is_visible(), act
        assert page.evaluate("() => document.activeElement.dataset.why") == "retry"
        page.keyboard.press("Escape")
        sheet.wait_for(state="detached", timeout=4000)

        # by keyboard: the line is a button, Enter opens the same details, Escape goes back to it
        line.focus()
        assert page.evaluate("() => document.activeElement.matches('[data-ct=lx-bad] .vmlx-why')")
        page.keyboard.press("Enter")
        sheet.wait_for(state="visible", timeout=6000)
        _tab_to_sel(page, "#modal-vm-lxc-why pre.vmlx-why-pre")  # root's words can be reached to select
        page.keyboard.press("Escape")
        sheet.wait_for(state="detached", timeout=4000)
        assert page.evaluate("() => document.activeElement.matches('[data-ct=lx-bad] .vmlx-why')")
        browser.close()


def test_add_a_backup_job_opens_on_a_choice_that_works():
    """SET-06: the form's default was a choice the server always refused, and the passphrase field
    of a settings backup showed for a folder job (a style rule beat `hidden`)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        _sign_in(page)
        _close_wizard(page)
        # the settings backups are on Backup › Kiboto's own settings (setcv-e; folded under More before)
        page.evaluate("() => window.openManagementWindow && window.openManagementWindow('settings/backup/settings')")
        page.click("#btn-open-create-backup-job", timeout=15000)
        page.wait_for_selector("#create-backup-job-form", state="visible")
        # one purpose since SET-21 (decision 2 A): Kiboto's settings, to a folder or a cloud account
        assert page.input_value("#backup-job-kind") == "config"
        assert not page.is_visible("#backup-job-kind")
        assert page.is_visible("#backup-job-passphrase")
        assert page.input_value("#backup-job-dest-type") == "local_folder"
        shown = page.evaluate(
            "() => [...document.querySelectorAll('#backup-job-dest-type option')].filter((o) => !o.hidden).map((o) => o.value)"
        )
        assert shown == ["remote", "local_folder"], shown
        browser.close()


def _strings(lang):
    with open(os.path.join(ROOT, "frontend", "src", "locales", f"{lang}.js"), encoding="utf-8") as f:
        src = f.read()
    return {m.group(1): json.loads(m.group(2)) for m in re.finditer(r'\n  "([^"]+)": ("(?:[^"\\]|\\.)*")', src)}


VISIBLE_TEXT = """(root) => {
  const out = [];
  const walk = document.createTreeWalker(root || document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement;
    const text = walk.currentNode.textContent.trim();
    if (!text || !el || !el.getClientRects().length) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || el.closest('[hidden], [aria-hidden="true"], script, style, code')) continue;
    out.push(text);
  }
  return out;
}"""

# the screens translated first (UX-21): what a German speaker sees there must be German
GERMAN_SCREENS = [
    ("sign-in", None, "#login-overlay"),
    ("people", "mgmt-pane-users", "#mgmt-pane-users"),
    ("backups", "mgmt-pane-backups", "#mgmt-pane-backups"),
]


FOLDER_NAMES = """async () => {
  const r = await fetch('/api/storage/shares', {
    credentials: 'same-origin',
    headers: { 'X-Kiboto-Page': localStorage.getItem('kiboto_page_key') || '' },
  });
  if (!r.ok) return [];
  const body = await r.json();
  return (body.shares || []).map((s) => String(s.name || '')).filter(Boolean);
}"""


def _folder_names(page):
    """The test machine's shared folders (e.g. one called "storage"): a name the household chose is
    shown as it is in every language, so it is not English left on a German screen (run 48: a new
    English value "storage" matched the test machine's folder of that name)."""
    try:
        return set(page.evaluate(FOLDER_NAMES))
    except Exception:
        return set()


@pytest.mark.parametrize("width,height", [(820, 1180), (390, 844)])
def test_german_shows_no_english(width, height):
    from playwright.sync_api import sync_playwright

    en, de = _strings("en"), _strings("de")
    # English of keys whose German differs: seeing one of these on a German screen is a leftover
    english = {v.strip() for k, v in en.items() if "{" not in v and len(v.strip()) > 3 and de.get(k, v) != v}
    found = {}
    data_names = set()  # the machine's own folder names are the household's words, not Kiboto's
    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport={"width": width, "height": height})
        context.add_init_script("localStorage.setItem('kiboto_language', 'de')")
        page = context.new_page()
        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
        page.wait_for_timeout(1500)
        for name, pane, root in GERMAN_SCREENS:
            if pane:
                if name == "people" and not page.evaluate("() => localStorage.getItem('kiboto_signed_in') === '1'"):
                    _sign_in(page)
                    _close_wizard(page)
                page.evaluate(f"() => window.openManagementWindow && window.openManagementWindow({json.dumps(pane)})")
                try:
                    page.wait_for_selector(root, state="visible", timeout=8000)
                except Exception:
                    found[name] = ["(the screen did not open)"]
                    continue
                page.wait_for_timeout(1500)
            texts = page.evaluate(VISIBLE_TEXT, page.query_selector(root))
            if pane and not data_names:
                data_names = _folder_names(page)
            left = sorted({t for t in texts if t in english and t not in data_names})
            if left:
                found[name] = left
        _english_again(page)
        browser.close()
    assert not found, f"English left on German screens at {width} px:\n" + json.dumps(
        found, indent=1, ensure_ascii=False
    )


# SET-00: what a page hid must not be shown again by the phone layout
HIDDEN_BUT_SHOWN = """() => {
  const forced = '.btn-pill-toggle, .mgmt-inner-tab, .btn-container-act, .btn-locate-topo, .btn-webui-badge';
  const name = (el) => (el.id ? '#' + el.id : el.tagName.toLowerCase() + '.' + String(el.className).split(' ')[0]);
  const shown = (el) => getComputedStyle(el).display !== 'none';
  const out = [...document.querySelectorAll('[hidden]')].filter(shown).map(name);
  for (const el of document.querySelectorAll(forced)) {
    if (el.style.display === 'none' && shown(el)) out.push(name(el) + ' (inline)');
  }
  return out;
}"""


@pytest.mark.parametrize("half", (1, 2))
def test_hidden_controls_stay_hidden_on_a_phone(half):
    """The launcher and every Settings page at 390 px; each half opens half of the pages."""
    from playwright.sync_api import sync_playwright

    found = {}
    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        _sign_in(page)
        _close_wizard(page)
        left = page.evaluate(HIDDEN_BUT_SHOWN)
        if left:
            found["launcher"] = left
        page.evaluate("() => window.openManagementWindow && window.openManagementWindow()")
        page.wait_for_selector("#management-window", state="attached", timeout=8000)
        count = page.evaluate("() => document.querySelectorAll('#management-window .mgmt-sidebar-item').length")
        assert count >= 8, "the Settings sidebar did not load"
        for i in range(count // 2) if half == 1 else range(count // 2, count):
            label = page.evaluate(
                """(i) => { const el = document.querySelectorAll('#management-window .mgmt-sidebar-item')[i];
                  el.click(); return el.dataset.route || el.dataset.mgmtPane || el.dataset.mgmtTarget || el.dataset.mgmtAction || String(i); }""",
                i,
            )
            page.wait_for_timeout(900)
            left = page.evaluate(HIDDEN_BUT_SHOWN)
            if left:
                found[label] = left
        browser.close()
    assert not found, "hidden controls are shown at 390 px:\n" + json.dumps(found, indent=1)


# SET-12: Settings' own navigation, measured at the widths where it broke
LAST_IN_REACH = """() => {
  const sideEl = document.querySelector('#management-window .mgmt-sidebar');
  // every group button carries data-settings-group; only the groups of several pages have .mgmt-sidebar-group
  const groups = Array.from(document.querySelectorAll('#management-window .mgmt-sidebar-item[data-settings-group]:not([hidden])'));
  const last = groups[groups.length - 1];
  last.scrollIntoView({ block: 'nearest' });
  const side = sideEl.getBoundingClientRect();
  const row = last.getBoundingClientRect();
  return { inside: row.top >= side.top - 1 && row.bottom <= side.bottom + 1 && row.left >= side.left - 1 && row.right <= side.right + 1,
           width: Math.round(row.width), height: Math.round(row.height), groups: groups.length };
}"""
STRIP = """() => {
  const nav = document.querySelector('#management-window .mgmt-sidebar-nav');
  const seen = Array.from(nav.querySelectorAll('.mgmt-sidebar-item:not([hidden])'))
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right <= window.innerWidth + 1; });
  return { length: nav.scrollWidth, seen: seen.length, widest: Math.max(...seen.map((el) => Math.round(el.getBoundingClientRect().width))) };
}"""
SETTINGS_OPEN = """() => { const o = document.getElementById('management-modal-overlay');
  return !!o && o.classList.contains('open') && getComputedStyle(o).display !== 'none'; }"""


def _open_settings(page):
    page.evaluate("() => window.openManagementWindow()")
    page.wait_for_selector('#management-window [data-settings-group="system"]', state="attached", timeout=8000)
    page.wait_for_timeout(500)


@pytest.mark.parametrize("width,height", [(1280, 820), (390, 844)])
def test_household_settings_separate_rules_and_desktop_defaults(width, height):
    """Rows have space between their contents and wallpaper never touches the pin editor."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": width, "height": height}).new_page()
        _sign_in(page)
        _close_wizard(page)
        _open_settings(page)
        page.evaluate("() => window.openManagementSection('settings/people/rules')")
        page.wait_for_selector("#stdef-role")
        page.wait_for_selector("#hhd-wallpaper-select")
        page.wait_for_selector("#household-mount .hh-row + .hh-row")
        gaps = page.evaluate("""() => {
          const rect = el => el.getBoundingClientRect();
          const [first, second] = document.querySelectorAll('#household-mount .hh-row');
          const bottom = Math.max(...Array.from(first.children, el => rect(el).bottom));
          const top = Math.min(...Array.from(second.children, el => rect(el).top));
          return {
            rows: top - bottom,
            panels: rect(document.querySelector('#stdef-card')).top - rect(document.querySelector('#hhd-wallpaper')).bottom,
            role: rect(document.querySelector('#stdef-role')).height,
          };
        }""")
        assert gaps["rows"] >= 16 and gaps["panels"] >= 12, gaps
        assert gaps["role"] >= (44 if width == 390 else 36), gaps
        browser.close()


def test_settings_navigation_at_every_width():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        # a desktop: the last group (System) is in reach inside the sidebar (setui-a: no Advanced switch)
        page = browser.new_context(viewport={"width": 1440, "height": 760}).new_page()
        _sign_in(page)
        _close_wizard(page)
        _open_settings(page)
        wide = page.evaluate(LAST_IN_REACH)
        # eleven groups: Notifications left the sidebar for the Notification Center's own Settings (notifcv-a);
        # Settings keeps a row for it on its Apps page
        assert wide["inside"] and wide["groups"] >= 11, f"the last Settings group is out of reach on a desktop: {wide}"
        page.context.close()

        # the icon rail: each group stays a button of its own
        page = browser.new_context(viewport={"width": 900, "height": 760}).new_page()
        _sign_in(page)
        _close_wizard(page)
        _open_settings(page)
        rail = page.evaluate(LAST_IN_REACH)
        assert rail["inside"] and rail["width"] >= 40 and rail["height"] >= 40, (
            f"on the icon rail the last Settings group is not a button of its own: {rail}"
        )
        page.context.close()

        # the strip: every entry kept the desktop's full width, so only "Overview" showed
        page = browser.new_context(viewport={"width": 700, "height": 800}).new_page()
        _sign_in(page)
        _close_wizard(page)
        _open_settings(page)
        strip = page.evaluate(STRIP)
        assert strip["seen"] >= 4 and strip["widest"] < 260 and strip["length"] < 2600, (
            f"the navigation strip at 700 px shows too little: {strip}"
        )
        page.context.close()

        # a phone: the browser's Back closes Settings
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => window.openManagementWindow()")
        page.wait_for_function(SETTINGS_OPEN, timeout=8000)
        page.wait_for_timeout(600)  # the shell adds its history entry once the page is open
        page.go_back()
        page.wait_for_timeout(900)
        assert not page.evaluate(SETTINGS_OPEN), "the phone's Back left Settings open"
        browser.close()


# NPERF-5: what a fresh browser downloads, as the bytes on the wire (compressed, headers too). A
# fresh install measured 382 kB for the sign-in page and 337 kB in the 10 s after signing in
# (3 Nov 2026, after the icon sprite was answered with 304 and the chassis photos were resized).
# 12 Nov 2026: 141 to 156 kB once Mission Control warms up after the first 10 s (main.js), so
# the budget came down from 420 to 200.
SIGN_IN_PAGE_KB = 450
FIRST_10S_KB = 200


def test_the_first_seconds_stay_within_their_byte_budget():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        done = []
        page.on("requestfinished", lambda r: done.append((time.time(), r)))
        page.goto(BASE + "/", wait_until="load", timeout=30000)
        page.wait_for_timeout(1500)
        sign_in = list(done)
        start = time.time()
        _sign_in_with_keyboard(page)
        page.wait_for_timeout(max(0, 10000 - int((time.time() - start) * 1000)))

        def size(r):
            s = r.sizes()
            return s["responseBodySize"] + s["responseHeadersSize"]

        after = [r for t, r in done[len(sign_in) :] if t - start <= 10]
        first_kb = sum(size(r) for _, r in sign_in) / 1000
        after_kb = sum(size(r) for r in after) / 1000
        biggest = sorted(((size(r), r.url.replace(BASE, "")) for r in after), reverse=True)[:5]
        browser.close()
    assert first_kb <= SIGN_IN_PAGE_KB, f"the sign-in page downloads {first_kb:.0f} kB (budget {SIGN_IN_PAGE_KB})"
    assert after_kb <= FIRST_10S_KB, (
        f"{after_kb:.0f} kB in the 10 s after signing in (budget {FIRST_10S_KB}): {biggest}"
    )


# synccard: My account › Sync with your computer. Syncthing is played by the test (the machine that runs
# it has none): the person's computer with its last-seen line and folders, the folder choice, and Add a
# computer with the QR code and a mistyped ID caught before anything is sent, at desktop and phone width.
SYNC_LAPTOP = "LAPTOP2-LAPTOPH-2LAPTOP-2LAPTOQ-P2LAPTO-P2LAPTO-OP2LAPT-OP2LAPZ"  # check characters right


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_sync_with_your_computer_in_my_account(width, height):
    from playwright.sync_api import sync_playwright

    nas = "MFZWI3D-BONSGYC-YLTMRWG-C43ENR5-QXGZDMM-FZWI3DP-BONSGYY-LTMRWAD"
    folders = [
        {"path": "/mnt/user/Family", "label": "Family", "state": "up_to_date"},
        {"path": "/mnt/user/homes/admin", "label": "admin", "state": "not_shared"},
    ]
    pc = {
        "id": SYNC_LAPTOP,
        "name": "Den laptop",
        "owner": "admin",
        "state": "offline",
        "folders": ["Family"],
        "paths": ["/mnt/user/Family"],
        "last_seen": 1797757200,
    }
    answer = {
        "installed": True,
        "running": True,
        "connected": True,
        "admin": True,
        "web_port": 8384,
        "device_id": nas,
        "folders": folders,
        "computers": [pc],
        "problem": "",
    }
    sent = []

    def sync(route):
        req = route.request
        if req.method != "GET":
            sent.append((req.method, req.url.split("/api/desktop-sync", 1)[1], json.loads(req.post_data or "{}")))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))

    with sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_context(viewport={"width": width, "height": height}).new_page()
        page.route(re.compile(r".*/api/desktop-sync(/[^?]*)?(\?.*)?$"), sync)
        _sign_in(page)
        _close_wizard(page)
        page.evaluate("() => window.openManagementWindow && window.openManagementWindow('mgmt-pane-account')")
        mine = page.locator("#account-dsync-mount")
        row = mine.locator(f'.dsy-row[data-pc="{SYNC_LAPTOP}"]')
        row.wait_for(timeout=15000)
        row.scroll_into_view_if_needed()
        assert "Den laptop" in row.inner_text() and "Last seen" in row.inner_text()
        assert "Not connected" in row.locator(".dsy-tag").inner_text()

        # Folders: the computer's folders ticked; the new choice is sent
        row.locator('[data-dsy="edit"]').click()
        assert mine.locator("#dsym-e-0").is_checked() and not mine.locator("#dsym-e-1").is_checked()
        mine.locator('label[for="dsym-e-1"]').click()
        mine.locator("form.dsy-edit [type=submit]").click()
        page.wait_for_function("() => !document.querySelector('#account-dsync-mount form.dsy-edit')", timeout=6000)
        assert sent == [("PUT", f"/computers/{SYNC_LAPTOP}/folders", {"folders": [f["path"] for f in folders]})]

        # Add a computer: this NAS's ID as text and QR; a mistyped ID is said and nothing is sent
        mine.locator('[data-dsy="steps"]').click()
        mine.locator("#dsym-steps .dsy-qr svg").wait_for(timeout=8000)
        assert mine.locator("#dsym-steps .dsy-id").inner_text() == nas
        systems = [x.strip() for x in mine.locator(".dsy-os .dsy-strong").all_inner_texts()]
        assert systems == ["Windows", "macOS", "Linux"]
        form = mine.locator('form[data-dsy="add"]')
        form.locator('[name="device_id"]').fill(SYNC_LAPTOP.replace("LAPTOPH", "LAPTOPA"))
        form.locator('[name="name"]').fill("Den desk")
        mine.locator('label[for="dsym-f-0"]').click()
        form.locator("[type=submit]").click()
        assert "typo" in form.locator(".dsy-said").inner_text()
        assert len(sent) == 1
        form.locator('[name="device_id"]').fill(SYNC_LAPTOP)
        form.locator("[type=submit]").click()
        page.wait_for_function("() => !document.querySelector('#account-dsync-mount form[data-dsy=add]')", timeout=6000)
        assert sent[1] == (
            "POST",
            "/computers",
            {"device_id": SYNC_LAPTOP, "name": "Den desk", "folders": [folders[0]["path"]]},
        )

        # nothing runs past the card's right edge; buttons are big enough to tap on a phone
        wide = page.evaluate(
            """() => { const m = document.getElementById('account-dsync-mount');
              const r = m.getBoundingClientRect();
              return [...m.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > r.right + 1).length; }"""
        )
        assert wide == 0, f"{wide} elements run past the card at {width} px"
        if width < 600:
            small = page.evaluate(
                """() => [...document.querySelectorAll('#account-dsync-mount button')]
                  .filter((b) => b.offsetParent && b.getBoundingClientRect().height < 44).length"""
            )
            assert small == 0, f"{small} buttons under 44 px on a phone"
        browser.close()
