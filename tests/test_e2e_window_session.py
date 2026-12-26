"""Suite A: CI-safe hard-refresh window session, geometry, multi-tab, router & auth E2E tests.

Exercises the desktop window session engine through public DOM state and
``sessionStorage["kiboto_tab_session_v3"]`` / ``localStorage["kiboto_win_seed_v3"]`` with zero
production test hooks, zero CPU throttling, and zero screencast overhead so every test stays
flake-free on shared 2-vCPU CI runners.

Cold hard reloads use CDP ``Network.setCacheDisabled(True)``, ``Network.setBypassServiceWorker(True)``,
and ``Page.reload(ignoreCache=True)``.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import POOL, _close_wizard, _delete_user, _post
from tests.test_e2e_keyboard_german import PASSWORD, _browser
from tests.test_e2e_reload import PUT_LANGUAGE, _sign_in

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

VIEWPORT = {"width": 1440, "height": 900}
SESSION_KEY = "kiboto_tab_session_v3"
SEED_KEY = "kiboto_win_seed_v3"
OWNER_KEY = "kiboto_desktop_owner"

WIN_SELECTORS = {
    "fm": "#file-manager-window",
    "fm-2": "#file-manager-window-2",
    "management": "#management-window",
    "notes": "#notes-window",
    "containers": "#containers-manager-window",
}

HEADER_SELECTORS = {
    "fm": "#file-manager-window .os-window-header",
    "fm-2": "#file-manager-window-2 .os-window-header",
    "management": "#management-window-header",
    "notes": "#notes-window .os-window-header",
    "containers": "#containers-manager-window .os-window-header",
}

CLOSE_SELECTORS = {
    "fm": "#fm-close",
    "fm-2": "#fm-2-close",
    "management": "#management-close",
    "notes": '#notes-window [data-ntw="close"]',
    "containers": "#containers-close",
}

# Pure test-side probe injected via context.add_init_script: observes ONLY public browser APIs
# (layout-shift PerformanceObserver) and public Frame-0 `.kb-window-shell[data-kb-shell="1"]`
# elements before hydration swaps them out.
SESSION_WATCH = r"""
(() => {
  const probe = (window.__kbSessionProbe = {
    shifts: [],
    shells: {},
    shellIds: [],
    maxShellCount: 0,
  });
  const nodeName = (n) => {
    if (!n || !n.tagName) return String(n && n.nodeName);
    const cls = typeof n.className === 'string' && n.className.trim()
      ? '.' + n.className.trim().split(/\s+/)[0]
      : '';
    return n.tagName.toLowerCase() + (n.id ? '#' + n.id : cls);
  };
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        probe.shifts.push({
          t: Math.round(e.startTime),
          value: e.value,
          moved: (e.sources || []).map((s) => nodeName(s.node)),
        });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (e) {}

  const readBox = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) {
      return { left: r.left, top: r.top, width: r.width, height: r.height };
    }
    return {
      left: parseFloat(el.style.left) || 0,
      top: parseFloat(el.style.top) || 0,
      width: parseFloat(el.style.width) || 0,
      height: parseFloat(el.style.height) || 0,
    };
  };

  const captureShells = () => {
    const nodes = document.querySelectorAll('.kb-window-shell[data-kb-shell="1"]');
    if (nodes.length > probe.maxShellCount) probe.maxShellCount = nodes.length;
    for (const el of nodes) {
      const id = el.dataset.windowId || el.getAttribute('data-window-id') || el.id || '';
      if (!id) continue;
      if (!probe.shellIds.includes(id)) probe.shellIds.push(id);
      const cs = getComputedStyle(el);
      const z = parseInt(cs.zIndex || el.style.zIndex || '0', 10) || 0;
      const box = readBox(el);
      const prev = probe.shells[id];
      if (!prev || (box.width > 0 && box.height > 0)) {
        probe.shells[id] = {
          id,
          rect: box,
          zIndex: z,
          ariaHidden: el.getAttribute('aria-hidden'),
          inert: el.hasAttribute('inert'),
        };
      }
    }
  };

  try {
    const mo = new MutationObserver(() => {
      captureShells();
      if (document.querySelector('.kb-window-shell[data-kb-shell="1"]')) {
        requestAnimationFrame(captureShells);
      }
    });
    mo.observe(document.documentElement, { childList: true, subtree: true });
  } catch (e) {}
  document.addEventListener('DOMContentLoaded', () => {
    captureShells();
    requestAnimationFrame(captureShells);
  });
})();
"""


def _wait_desktop_ready(page, timeout=30000):
    """Waits until desktop boot and window-session hydration have settled with zero shells left."""
    page.wait_for_load_state("load", timeout=timeout)
    page.wait_for_selector("#management-desktop-icon", state="visible", timeout=timeout)
    page.wait_for_function(
        """() => {
          const root = document.documentElement;
          return !root.classList.contains('kb-booting')
            && !root.classList.contains('kb-win-hydrating')
            && document.querySelectorAll('.kb-window-shell[data-kb-shell="1"]').length === 0;
        }""",
        timeout=timeout,
    )
    page.wait_for_timeout(300)


def _sign_in_desktop(page):
    """Signs in as admin, clears first-run overlays, and lands on a settled desktop."""
    _sign_in(page)
    # the account keeps its language and puts it on every page: a German test before this one
    # would otherwise turn these pages German as they load, moving what is drawn (null forgets it)
    page.evaluate(PUT_LANGUAGE, None)
    page.evaluate("() => localStorage.removeItem('kiboto_language')")
    page.reload(wait_until="domcontentloaded")
    _close_wizard(page)
    page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
    _wait_desktop_ready(page)


def _cold_hard_reload(page, context, *, expect_desktop=True):
    """Cold hard reload via CDP: cache off, service worker bypassed, ignoreCache=True.

    No CPU throttling and no screencast, keeping Suite A deterministic on 2-vCPU runners.
    """
    cdp = context.new_cdp_session(page)
    try:
        cdp.send("Network.enable")
        cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
        cdp.send("Network.setBypassServiceWorker", {"bypass": True})
        with page.expect_navigation(wait_until="commit", timeout=30000):
            cdp.send("Page.reload", {"ignoreCache": True})
        if expect_desktop:
            _wait_desktop_ready(page)
        else:
            page.wait_for_load_state("load", timeout=30000)
            page.wait_for_selector("#login-password", state="visible", timeout=15000)
            page.wait_for_timeout(300)
    finally:
        with contextlib.suppress(Exception):
            cdp.send("Network.setCacheDisabled", {"cacheDisabled": False})
            cdp.send("Network.setBypassServiceWorker", {"bypass": False})
        with contextlib.suppress(Exception):
            cdp.detach()


def _read_storage_json(page, storage, key):
    return page.evaluate(
        """([which, k]) => {
          const raw = window[which].getItem(k);
          if (!raw) return null;
          try { return JSON.parse(raw); } catch { return null; }
        }""",
        [storage, key],
    )


def _read_tab_session(page):
    return _read_storage_json(page, "sessionStorage", SESSION_KEY)


def _read_seed_session(page):
    return _read_storage_json(page, "localStorage", SEED_KEY)


def _is_window_visible(page, win_id):
    sel = WIN_SELECTORS[win_id]
    return bool(
        page.evaluate(
            """(sel) => {
              const el = document.querySelector(sel);
              if (!el) return false;
              if (el.classList.contains('window-minimized')) return false;
              const cs = getComputedStyle(el);
              if (cs.display === 'none' || cs.visibility === 'hidden') return false;
              const overlay = el.closest('.smart-modal-backdrop');
              if (overlay && getComputedStyle(overlay).display === 'none') return false;
              const r = el.getBoundingClientRect();
              return r.width > 50 && r.height > 50;
            }""",
            sel,
        )
    )


def _wait_window_visible(page, win_id, timeout=15000):
    sel = WIN_SELECTORS[win_id]
    page.wait_for_function(
        """(sel) => {
          const el = document.querySelector(sel);
          if (!el || el.classList.contains('window-minimized')) return false;
          const cs = getComputedStyle(el);
          if (cs.display === 'none' || cs.visibility === 'hidden') return false;
          const overlay = el.closest('.smart-modal-backdrop');
          if (overlay && getComputedStyle(overlay).display === 'none') return false;
          const r = el.getBoundingClientRect();
          return r.width > 50 && r.height > 50;
        }""",
        arg=sel,
        timeout=timeout,
    )


def _wait_window_hidden(page, win_id, timeout=10000):
    sel = WIN_SELECTORS[win_id]
    page.wait_for_function(
        """(sel) => {
          const el = document.querySelector(sel);
          if (!el) return true;
          if (el.classList.contains('window-minimized')) return true;
          const cs = getComputedStyle(el);
          if (cs.display === 'none' || cs.visibility === 'hidden') return true;
          const overlay = el.closest('.smart-modal-backdrop');
          if (overlay && getComputedStyle(overlay).display === 'none') return true;
          const r = el.getBoundingClientRect();
          return r.width <= 1 || r.height <= 1;
        }""",
        arg=sel,
        timeout=timeout,
    )


def _wait_window_settled(page, win_id, timeout=6000):
    """Waits until any active WAAPI open/snap/FLIP animation on win_id finishes."""
    sel = WIN_SELECTORS[win_id]
    page.wait_for_function(
        """(sel) => {
          const el = document.querySelector(sel);
          if (!el || el.classList.contains('window-animating')) return false;
          if (typeof el.getAnimations === 'function') {
            return el.getAnimations().every((a) => a.playState !== 'running');
          }
          return true;
        }""",
        arg=sel,
        timeout=timeout,
    )


def _window_rect(page, win_id):
    sel = WIN_SELECTORS[win_id]
    return page.evaluate(
        """(sel) => {
          const r = document.querySelector(sel).getBoundingClientRect();
          return { left: r.left, top: r.top, width: r.width, height: r.height };
        }""",
        sel,
    )


def _effective_z(page, win_id):
    sel = WIN_SELECTORS[win_id]
    return int(
        page.evaluate(
            """(sel) => {
              const el = document.querySelector(sel);
              if (!el) return -1;
              const ownZ = parseInt(getComputedStyle(el).zIndex || el.style.zIndex || '0', 10) || 0;
              const overlay = el.closest('.smart-modal-backdrop');
              const ovZ = overlay
                ? parseInt(getComputedStyle(overlay).zIndex || overlay.style.zIndex || '0', 10) || 0
                : 0;
              return Math.max(ownZ, ovZ);
            }""",
            sel,
        )
    )


def _visible_z_order(page, win_ids):
    pairs = [(wid, _effective_z(page, wid)) for wid in win_ids]
    pairs.sort(key=lambda item: item[1])
    zs = [z for _, z in pairs]
    assert all(zs[i] < zs[i + 1] for i in range(len(zs) - 1)), f"non-strict z-order: {pairs}"
    return [wid for wid, _ in pairs]


def _active_window_id(page):
    return page.evaluate(
        """(map) => {
          for (const [wid, sel] of Object.entries(map)) {
            const el = document.querySelector(sel);
            if (el && el.classList.contains('active-window')) return wid;
          }
          return null;
        }""",
        WIN_SELECTORS,
    )


def _header_drag_point(page, win_id):
    """Finds a safe non-button pointer coordinate inside a window's titlebar."""
    hdr_sel = HEADER_SELECTORS[win_id]
    return page.evaluate(
        """(sel) => {
          const hdr = document.querySelector(sel);
          if (!hdr) return null;
          const r = hdr.getBoundingClientRect();
          const cy = r.top + Math.min(20, r.height / 2);
          for (const frac of [0.35, 0.25, 0.45, 0.55, 0.18]) {
            const cx = r.left + r.width * frac;
            const hit = document.elementFromPoint(cx, cy);
            if (hit && !hit.closest('button, input, [data-no-drag]')) {
              return { x: cx, y: cy };
            }
          }
          return { x: r.left + Math.min(120, r.width * 0.3), y: cy };
        }""",
        hdr_sel,
    )


def _focus_window(page, win_id):
    """Clicks a window's header (without dragging) to bring it to front and focus it."""
    pt = _header_drag_point(page, win_id)
    assert pt is not None, f"missing header for {win_id}"
    page.mouse.click(pt["x"], pt["y"])
    page.wait_for_timeout(120)


def _drag_window_to(page, win_id, target_left, target_top):
    """Drags a floating window via real pointer events on its titlebar to target coordinates."""
    _focus_window(page, win_id)
    rect = _window_rect(page, win_id)
    pt = _header_drag_point(page, win_id)
    assert pt is not None, f"missing header for {win_id}"
    dx = target_left - rect["left"]
    dy = target_top - rect["top"]
    page.mouse.move(pt["x"], pt["y"])
    page.mouse.down()
    page.mouse.move(pt["x"] + dx, pt["y"] + dy, steps=8)
    page.mouse.up()
    page.wait_for_timeout(200)
    return _window_rect(page, win_id)


def _open_window(page, win_id, *, path=None, section=None):
    if win_id == "fm":
        page.evaluate("(p) => window.openFileManager && window.openFileManager(p)", path)
    elif win_id == "fm-2":
        page.evaluate("(p) => window.openNewFileManagerWindow && window.openNewFileManagerWindow(p)", path)
    elif win_id == "management":
        if section:
            page.evaluate(
                "(s) => (window.openManagementSection || window.openManagementWindow)(s)",
                section,
            )
        else:
            page.evaluate("() => window.openManagementWindow && window.openManagementWindow()")
    elif win_id == "notes":
        page.evaluate("() => document.getElementById('notes-desktop-icon')?.click()")
    elif win_id == "containers":
        page.evaluate("() => window.openContainersManager && window.openContainersManager()")
    else:
        raise ValueError(f"Unknown window id: {win_id}")
    _wait_window_visible(page, win_id)
    _wait_window_settled(page, win_id)
    page.wait_for_timeout(120)


def _close_window(page, win_id):
    page.click(CLOSE_SELECTORS[win_id])
    _wait_window_hidden(page, win_id)
    page.wait_for_timeout(150)


def _assert_rect_close(actual, expected, *, tol=1.0, label=""):
    for key in ("left", "top", "width", "height"):
        delta = abs(float(actual[key]) - float(expected[key]))
        assert delta <= tol, (
            f"{label}: rect.{key} drifted by {delta:.2f}px (actual={actual[key]}, expected={expected[key]}, tol={tol})"
        )


def _assert_zero_cls(page, label=""):
    shifts = page.evaluate("() => (window.__kbSessionProbe && window.__kbSessionProbe.shifts) || []")
    moved = [s for s in shifts if s.get("value", 0) > 0]
    assert not moved, f"{label}: non-zero CLS after hard reload: {moved}"


def _put_desktop_prefs(page, desktop_updates):
    return page.evaluate(
        """async (updates) => {
          const pageKey = localStorage.getItem('kiboto_page_key') || '';
          const headers = {
            'Content-Type': 'application/json',
            ...(pageKey ? { 'X-Kiboto-Page': pageKey } : {}),
          };
          const meRes = await fetch('/api/auth/me', { credentials: 'include', headers });
          const me = await meRes.json();
          const prev = (me.preferences && me.preferences.desktop) || {};
          const putRes = await fetch('/api/auth/me/preferences', {
            method: 'PUT',
            credentials: 'include',
            headers,
            body: JSON.stringify({ desktop: updates }),
          });
          return { ok: putRes.ok, status: putRes.status, prev };
        }""",
        desktop_updates,
    )


def _sign_in_as(page, username, password):
    """Signs in as a specific account via the login overlay."""
    page.wait_for_selector("#login-password", state="visible", timeout=15000)
    if page.is_visible("#login-toggle-manual"):
        page.eval_on_selector("#login-toggle-manual", "(a) => a.click()")
    if page.is_visible("#login-username"):
        page.fill("#login-username", username)
    page.fill("#login-password", password)
    page.click("#login-btn")
    page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=15000)
    page.reload(wait_until="domcontentloaded")
    _close_wizard(page)
    page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
    _wait_desktop_ready(page)


def test_hard_reload_preserves_multi_window_geometry_snap_minimize_zorder_and_state():
    """Heterogeneous windows survive a cold hard reload under asymmetric lazy-chunk delays with
    <= 1 px Frame-0 shell and post-hydration accuracy, exact z-order & focus, preserved pre-snap
    preferredRect on un-snap, minimized Notes excluded from Frame-0 shells, and CLS === 0."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        context.add_init_script(SESSION_WATCH)
        page = context.new_page()
        try:
            _sign_in_desktop(page)

            # 1. Open fm and fm-2 at distinct custom floating coordinates
            _open_window(page, "fm")
            fm_rect = _drag_window_to(page, "fm", 84, 92)

            _open_window(page, "fm-2")
            fm2_rect = _drag_window_to(page, "fm-2", 520, 146)

            # 2. Open management at a distinct pre-snap floating rect, then snap 'left'
            _open_window(page, "management", section="mgmt-sec-wallpaper")
            pre_snap_mgmt_rect = _drag_window_to(page, "management", 250, 132)
            _focus_window(page, "management")
            page.keyboard.press("Control+Alt+ArrowLeft")
            page.wait_for_function(
                "() => document.getElementById('management-window')?.dataset.snapped === 'left'",
                timeout=6000,
            )
            _wait_window_settled(page, "management")
            snapped_mgmt_rect = _window_rect(page, "management")
            assert (
                abs(snapped_mgmt_rect["left"] - pre_snap_mgmt_rect["left"]) > 40
                or abs(snapped_mgmt_rect["width"] - pre_snap_mgmt_rect["width"]) > 40
            ), f"management snap did not change rect: pre={pre_snap_mgmt_rect} snapped={snapped_mgmt_rect}"

            # 3. Open notes and minimize it
            _open_window(page, "notes")
            page.click('#notes-window [data-ntw="min"]')
            _wait_window_hidden(page, "notes")
            page.wait_for_timeout(150)

            # 4. Open containers focused on top at a custom position
            _open_window(page, "containers")
            containers_rect = _drag_window_to(page, "containers", 316, 114)
            _focus_window(page, "containers")

            visible_ids = ["fm", "fm-2", "management", "containers"]
            pre_rects = {
                "fm": fm_rect,
                "fm-2": fm2_rect,
                "management": snapped_mgmt_rect,
                "containers": containers_rect,
            }
            pre_z_order = _visible_z_order(page, visible_ids)
            assert pre_z_order[-1] == "containers", f"expected containers on top, got {pre_z_order}"
            assert _active_window_id(page) == "containers"

            pre_session = _read_tab_session(page)
            assert pre_session and pre_session.get("v") == 3, f"missing v3 tab session: {pre_session}"
            assert pre_session["windows"]["notes"].get("minimized") is True
            assert pre_session["windows"]["management"].get("snapped") == "left"
            _assert_rect_close(
                pre_session["windows"]["management"]["preferredRect"],
                pre_snap_mgmt_rect,
                tol=1.0,
                label="pre-reload management preferredRect",
            )

            # 5. Asymmetric lazy-chunk delays so background windows arrive AFTER frontmost containers
            delayed_hits = []

            def _delay_chunk(delay_ms):
                def _handler(route):
                    delayed_hits.append(route.request.url)
                    page.wait_for_timeout(delay_ms)
                    with contextlib.suppress(Exception):
                        route.continue_()

                return _handler

            page.route("**/assets/file-manager-*.js", _delay_chunk(250))
            page.route("**/assets/management-*.js", _delay_chunk(120))
            try:
                _cold_hard_reload(page, context)
            finally:
                with contextlib.suppress(Exception):
                    page.unroute("**/assets/file-manager-*.js")
                with contextlib.suppress(Exception):
                    page.unroute("**/assets/management-*.js")

            assert delayed_hits, "expected asymmetric chunk route to intercept at least one lazy chunk"

            # 6. Frame-0 .kb-window-shell assertions (captured via public DOM MutationObserver)
            probe = page.evaluate("() => window.__kbSessionProbe")
            shells = probe["shells"]
            for wid in visible_ids:
                assert wid in shells, f"Frame-0 shell missing for {wid}; saw {sorted(shells)}"
                _assert_rect_close(shells[wid]["rect"], pre_rects[wid], tol=1.0, label=f"Frame-0 shell {wid}")
                assert shells[wid]["ariaHidden"] == "true", f"Frame-0 shell {wid} must be aria-hidden"
                assert shells[wid]["inert"] is True, f"Frame-0 shell {wid} must be inert"

            assert "notes" not in shells and "notes" not in probe["shellIds"], (
                f"minimized notes must not paint a Frame-0 shell: {probe['shellIds']}"
            )
            shell_z_order = [
                wid for wid, _ in sorted(((wid, shells[wid]["zIndex"]) for wid in visible_ids), key=lambda kv: kv[1])
            ]
            assert shell_z_order == pre_z_order, f"Frame-0 shell z-order {shell_z_order} != {pre_z_order}"

            # 7. Post-hydration geometry, z-order, focus, minimize & CLS assertions
            for wid in visible_ids:
                assert _is_window_visible(page, wid), f"{wid} should be visible after hard reload"
                _assert_rect_close(_window_rect(page, wid), pre_rects[wid], tol=1.0, label=f"hydrated {wid}")

            assert not _is_window_visible(page, "notes"), "minimized notes must stay minimized after hard reload"
            assert page.locator('.dock-item.minimized[data-window-id="notes"]').count() == 1, (
                "minimized notes must appear as a minimized dock stub"
            )
            assert _visible_z_order(page, visible_ids) == pre_z_order
            assert _active_window_id(page) == "containers"
            assert page.evaluate("() => document.getElementById('management-window')?.dataset.snapped") == "left"
            _assert_zero_cls(page, label="multi-window hard reload")

            post_session = _read_tab_session(page)
            assert post_session and post_session.get("v") == 3
            assert post_session["windows"]["notes"].get("minimized") is True

            # 8. Un-snap management and verify pre-snap floating preferredRect is restored
            _focus_window(page, "management")
            page.keyboard.press("Control+Alt+ArrowDown")
            page.wait_for_function(
                "() => !document.getElementById('management-window')?.dataset.snapped",
                timeout=6000,
            )
            _wait_window_settled(page, "management")
            _assert_rect_close(
                _window_rect(page, "management"),
                pre_snap_mgmt_rect,
                tol=1.0,
                label="un-snapped management preferredRect",
            )
        finally:
            browser.close()


def test_two_tabs_isolated_on_hard_reload():
    """Tab A and Tab B maintain independent window sets and rects across cold hard reloads,
    while a fresh Tab C seeds cleanly from localStorage['kiboto_win_seed_v3']."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        context.add_init_script(SESSION_WATCH)
        tab_a = context.new_page()
        try:
            _sign_in_desktop(tab_a)

            # Tab A: fm + management at custom positions
            _open_window(tab_a, "fm")
            a_fm_rect = _drag_window_to(tab_a, "fm", 88, 96)
            _open_window(tab_a, "management", section="mgmt-sec-wallpaper")
            a_mgmt_rect = _drag_window_to(tab_a, "management", 430, 124)
            tab_a_session = _read_tab_session(tab_a)
            assert tab_a_session and tab_a_session.get("tabId")

            # Tab B in the same browser context: close any seeded windows, open containers + notes
            tab_b = context.new_page()
            tab_b.goto(BASE + "/", wait_until="domcontentloaded", timeout=15000)
            _wait_desktop_ready(tab_b)
            for seeded_id in ("fm", "management"):
                if _is_window_visible(tab_b, seeded_id):
                    _close_window(tab_b, seeded_id)

            _open_window(tab_b, "containers")
            b_containers_rect = _drag_window_to(tab_b, "containers", 140, 108)
            _open_window(tab_b, "notes")
            b_notes_rect = _drag_window_to(tab_b, "notes", 96, 48)
            tab_b_session = _read_tab_session(tab_b)
            assert tab_b_session and tab_b_session.get("tabId")
            assert tab_b_session["tabId"] != tab_a_session["tabId"], "tabs must hold distinct tabIds"

            # Cold hard reload Tab A: preserves Tab A windows & rects untouched by Tab B
            _cold_hard_reload(tab_a, context)
            assert _is_window_visible(tab_a, "fm")
            assert _is_window_visible(tab_a, "management")
            assert not _is_window_visible(tab_a, "containers")
            assert not _is_window_visible(tab_a, "notes")
            _assert_rect_close(_window_rect(tab_a, "fm"), a_fm_rect, tol=1.0, label="Tab A fm")
            _assert_rect_close(_window_rect(tab_a, "management"), a_mgmt_rect, tol=1.0, label="Tab A management")

            assert _read_seed_session(tab_a)["tabId"] == tab_b_session["tabId"]
            # Finishing a language load redraws Settings without a user action. It must
            # not make this older tab the source for the next desktop.
            tab_a.evaluate("() => window.dispatchEvent(new CustomEvent('kiboto:lang-changed'))")
            assert _read_seed_session(tab_a)["tabId"] == tab_b_session["tabId"]

            # Cold hard reload Tab B: preserves Tab B windows & rects untouched by Tab A
            _cold_hard_reload(tab_b, context)
            assert _is_window_visible(tab_b, "containers")
            assert _is_window_visible(tab_b, "notes")
            assert not _is_window_visible(tab_b, "fm")
            assert not _is_window_visible(tab_b, "management")
            _assert_rect_close(_window_rect(tab_b, "containers"), b_containers_rect, tol=1.0, label="Tab B containers")
            _assert_rect_close(_window_rect(tab_b, "notes"), b_notes_rect, tol=1.0, label="Tab B notes")

            # Tier-2 seed reflects the latest dirty tab (Tab B) and never leaks mirroredHashes
            seed = _read_seed_session(tab_b)
            assert seed and seed.get("v") == 3, f"expected v3 seed in localStorage, got {seed}"
            assert "mirroredHashes" not in seed, "Tier-2 seed must never persist mirroredHashes"
            assert set(seed.get("openApps", [])) >= {"containers", "notes"}

            # Fresh Tab C (empty sessionStorage) seeds cleanly from localStorage['kiboto_win_seed_v3']
            tab_c = context.new_page()
            tab_c.goto(BASE + "/", wait_until="domcontentloaded", timeout=15000)
            _wait_desktop_ready(tab_c)
            assert _is_window_visible(tab_c, "containers")
            assert _is_window_visible(tab_c, "notes")
            _assert_rect_close(
                _window_rect(tab_c, "containers"), b_containers_rect, tol=1.0, label="Tab C seeded containers"
            )
            _assert_rect_close(_window_rect(tab_c, "notes"), b_notes_rect, tol=1.0, label="Tab C seeded notes")
            tab_c_session = _read_tab_session(tab_c)
            assert tab_c_session and tab_c_session.get("tabId") not in {
                tab_a_session["tabId"],
                tab_b_session["tabId"],
            }
        finally:
            browser.close()


def test_router_vs_session_arbitration():
    """Passive #/settings/... does not steal focus from frontmost Files on hard reload;
    explicit deep-links open additively without closing other windows; closing Apps/Settings
    clears their hashes so hard reload never resurrects closed windows."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        context.add_init_script(SESSION_WATCH)
        page = context.new_page()
        try:
            _sign_in_desktop(page)

            # 1. Open Settings (mirrors #/settings/...) then bring Files in front
            _open_window(page, "management", section="mgmt-sec-wallpaper")
            page.wait_for_function("() => location.hash.startsWith('#/settings/')", timeout=8000)
            mirrored_hash = page.evaluate("() => location.hash")

            _open_window(page, "fm")
            _drag_window_to(page, "fm", 120, 108)
            _focus_window(page, "fm")
            assert page.evaluate("() => location.hash") == mirrored_hash
            assert _active_window_id(page) == "fm"
            assert _effective_z(page, "fm") > _effective_z(page, "management")

            session = _read_tab_session(page)
            assert session and session.get("mirroredHashes", {}).get("management") == mirrored_hash

            # Cold hard reload: passive #/settings/... must NOT steal focus from frontmost Files
            _cold_hard_reload(page, context)
            assert _is_window_visible(page, "fm")
            assert _is_window_visible(page, "management")
            assert _active_window_id(page) == "fm", "passive #/settings/... stole focus from frontmost Files"
            assert _effective_z(page, "fm") > _effective_z(page, "management")

            # 2. Explicit deep-link (#/apps, not in mirroredHashes) opens additively on reload
            page.evaluate("() => history.replaceState(null, '', '#/apps')")
            _cold_hard_reload(page, context)
            assert _is_window_visible(page, "containers"), "explicit #/apps deep-link did not open Apps"
            assert _is_window_visible(page, "fm"), "explicit deep-link closed existing Files window"
            assert _is_window_visible(page, "management"), "explicit deep-link closed existing Settings window"
            assert _active_window_id(page) == "containers"

            # 3. Closing Apps and Settings clears their hashes so hard reload never resurrects them
            _close_window(page, "containers")
            assert not page.evaluate("() => location.hash.startsWith('#/apps')"), "closing Apps left stale #/apps hash"
            _close_window(page, "management")
            assert page.evaluate("() => location.hash") == "", (
                f"closing Settings left stale hash: {page.evaluate('() => location.hash')}"
            )

            _cold_hard_reload(page, context)
            assert not _is_window_visible(page, "containers"), "closed Apps resurrected after hard reload"
            assert not _is_window_visible(page, "management"), "closed Settings resurrected after hard reload"
            assert _is_window_visible(page, "fm"), "Files should remain open after closing Apps and Settings"
        finally:
            browser.close()


def test_server_prefs_do_not_clobber_live_window_geometry():
    """PUT /api/auth/me/preferences changing dock size/position + kiboto_fm_last_path never
    overwrites an open FM window's folder or floating preferredRect while re-projecting snapped windows."""
    from playwright.sync_api import sync_playwright

    temp_root = None
    live_dir = None
    other_path = "/tmp/kiboto-pref-other"
    if POOL and os.path.isdir(POOL):
        temp_root = tempfile.mkdtemp(prefix="kb-e2e-winsess-", dir=POOL)
        live_dir = os.path.join(temp_root, "live-folder")
        other_dir = os.path.join(temp_root, "server-pref-folder")
        os.makedirs(live_dir, exist_ok=True)
        os.makedirs(other_dir, exist_ok=True)
        other_path = other_dir

    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        context.add_init_script(SESSION_WATCH)
        page = context.new_page()
        orig_prefs = None
        try:
            _sign_in_desktop(page)
            # Start from known bottom/medium dock so changing to left/large shifts snapped left inset clearly
            init_res = _put_desktop_prefs(
                page,
                {"kiboto_dock_position": "bottom", "kiboto_dock_size": "medium"},
            )
            assert init_res["ok"], f"failed to initialize dock prefs: {init_res}"
            orig_prefs = init_res["prev"]
            _cold_hard_reload(page, context)

            # Open floating fm at a custom position (and specific folder when POOL is available)
            _open_window(page, "fm", path=live_dir)
            if live_dir:
                page.wait_for_function(
                    "(want) => (document.querySelector('#file-manager-window .fm-path-input')?.value || '').includes(want)",
                    arg="live-folder",
                    timeout=10000,
                )
            fm_rect = _drag_window_to(page, "fm", 164, 128)
            pre_fm_path = page.evaluate(
                "() => document.querySelector('#file-manager-window .fm-path-input')?.value || ''"
            )

            # Open management at distinct pre-snap floating rect, then snap 'left'
            _open_window(page, "management", section="mgmt-sec-wallpaper")
            pre_snap_mgmt_rect = _drag_window_to(page, "management", 240, 136)
            _focus_window(page, "management")
            page.keyboard.press("Control+Alt+ArrowLeft")
            page.wait_for_function(
                "() => document.getElementById('management-window')?.dataset.snapped === 'left'",
                timeout=6000,
            )
            _wait_window_settled(page, "management")
            pre_snapped_mgmt_rect = _window_rect(page, "management")

            # Push conflicting server preferences (dock position+size AND kiboto_fm_last_path)
            upd = _put_desktop_prefs(
                page,
                {
                    "kiboto_dock_position": "left",
                    "kiboto_dock_size": "large",
                    "kiboto_fm_last_path": other_path,
                },
            )
            assert upd["ok"], f"PUT /api/auth/me/preferences failed: {upd}"

            _cold_hard_reload(page, context)

            # Floating fm keeps its exact preferredRect and its open folder (not overwritten by server pref)
            assert _is_window_visible(page, "fm")
            _assert_rect_close(_window_rect(page, "fm"), fm_rect, tol=1.0, label="floating fm after server prefs")
            post_fm_path = page.evaluate(
                "() => document.querySelector('#file-manager-window .fm-path-input')?.value || ''"
            )
            assert post_fm_path == pre_fm_path, (
                f"server kiboto_fm_last_path overwrote open FM folder: {post_fm_path!r} != {pre_fm_path!r}"
            )
            assert other_path not in post_fm_path

            # Snapped management re-projects for the new left-large dock while keeping its preferredRect
            assert _is_window_visible(page, "management")
            assert page.evaluate("() => document.getElementById('management-window')?.dataset.snapped") == "left"
            post_snapped_mgmt_rect = _window_rect(page, "management")
            assert post_snapped_mgmt_rect["left"] > pre_snapped_mgmt_rect["left"] + 40, (
                f"snapped management did not re-project for left/large dock: "
                f"before={pre_snapped_mgmt_rect} after={post_snapped_mgmt_rect}"
            )
            post_session = _read_tab_session(page)
            assert post_session
            _assert_rect_close(
                post_session["windows"]["fm"]["preferredRect"],
                fm_rect,
                tol=1.0,
                label="fm preferredRect persisted",
            )
            _assert_rect_close(
                post_session["windows"]["management"]["preferredRect"],
                pre_snap_mgmt_rect,
                tol=1.0,
                label="snapped management preferredRect preserved",
            )
        finally:
            if orig_prefs is not None:
                restore = {
                    k: orig_prefs.get(k, default)
                    for k, default in (
                        ("kiboto_dock_position", "bottom"),
                        ("kiboto_dock_size", "medium"),
                        ("kiboto_fm_last_path", ""),
                    )
                }
                with contextlib.suppress(Exception):
                    _put_desktop_prefs(page, restore)
            browser.close()
            if temp_root:
                shutil.rmtree(temp_root, ignore_errors=True)


def test_logout_and_user_switch_clears_shells_and_session():
    """Signing out scrubs kiboto_tab_session_v3, kiboto_win_seed_v3, and kiboto_desktop_owner,
    leaves zero .kb-window-shell elements on reload, and prevents cross-user shell leakage on switch."""
    from playwright.sync_api import sync_playwright

    second_user = "kbwinsess2"
    second_pass = "WinSess-Pass-2"

    with sync_playwright() as p:
        browser = _browser(p)
        # Keep a dedicated admin context strictly for creating/cleaning up the temporary second user
        admin_ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        admin_page = admin_ctx.new_page()
        context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1, locale="en-US")
        context.add_init_script(SESSION_WATCH)
        page = context.new_page()
        try:
            assert _post(admin_page, "/api/auth/login", {"username": "admin", "password": PASSWORD}).ok
            _delete_user(admin_page, second_user)
            created = _post(
                admin_page,
                "/api/users",
                {"username": second_user, "password": second_pass, "role_id": "share_user"},
            )
            assert created.ok, f"could not create second test user: {created.status} {created.text()}"

            # 1. Sign in as admin and open windows so all 3 session/owner keys are populated
            _sign_in_desktop(page)
            _open_window(page, "fm")
            _drag_window_to(page, "fm", 116, 108)
            _open_window(page, "management", section="mgmt-sec-wallpaper")
            _cold_hard_reload(page, context)

            admin_owner = page.evaluate("(k) => localStorage.getItem(k)", OWNER_KEY)
            assert admin_owner, "kiboto_desktop_owner must be populated while signed in"
            assert _read_tab_session(page) is not None, "kiboto_tab_session_v3 must exist before logout"
            assert _read_seed_session(page) is not None, "kiboto_win_seed_v3 must exist before logout"

            # 2. Sign out through the user flyout
            page.click("#topbar-user-pill")
            page.wait_for_selector("#btn-flyout-logout", state="visible", timeout=8000)
            page.click("#btn-flyout-logout")
            page.wait_for_selector("#login-password", state="visible", timeout=15000)
            page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') !== '1'", timeout=10000)

            assert page.evaluate("(k) => sessionStorage.getItem(k)", SESSION_KEY) is None
            assert page.evaluate("(k) => localStorage.getItem(k)", SEED_KEY) is None
            assert page.evaluate("(k) => localStorage.getItem(k)", OWNER_KEY) is None
            assert page.locator(".kb-window-shell").count() == 0

            # 3. Cold hard reload while signed out must render zero Frame-0 shells
            _cold_hard_reload(page, context, expect_desktop=False)
            probe_out = page.evaluate("() => window.__kbSessionProbe")
            assert probe_out["shellIds"] == [], f"signed-out reload drew window shells: {probe_out}"
            assert page.locator(".kb-window-shell").count() == 0

            # 4. User switch: stale foreign tab session must be rejected and never paint admin windows
            page.evaluate(
                """([key, owner]) => {
                  sessionStorage.setItem(key, JSON.stringify({
                    v: 3,
                    tabId: 'stale-admin-tab',
                    whoId: owner,
                    viewport: { w: 1440, h: 900 },
                    openApps: ['management'],
                    zOrder: ['management'],
                    focusedId: 'management',
                    mirroredHashes: {},
                    windows: {
                      management: {
                        id: 'management',
                        appId: 'management',
                        title: 'Settings',
                        chrome: 'mgmt',
                        preferredRect: { left: 100, top: 100, width: 900, height: 600 },
                        snapped: '',
                        maximized: false,
                        minimized: false,
                        updatedAt: Date.now(),
                      },
                    },
                  }));
                }""",
                [SESSION_KEY, admin_owner],
            )
            _sign_in_as(page, second_user, second_pass)
            _cold_hard_reload(page, context)

            new_owner = page.evaluate("(k) => localStorage.getItem(k)", OWNER_KEY)
            assert new_owner and new_owner != admin_owner, (
                f"kiboto_desktop_owner did not switch users: {new_owner!r} vs {admin_owner!r}"
            )
            probe_user2 = page.evaluate("() => window.__kbSessionProbe")
            assert "management" not in probe_user2["shellIds"], (
                f"foreign user Frame-0 shell leaked on user switch: {probe_user2}"
            )
            assert not _is_window_visible(page, "management"), "foreign user Settings window leaked on user switch"
            assert page.locator(".kb-window-shell").count() == 0
        finally:
            with contextlib.suppress(Exception):
                _delete_user(admin_page, second_user)
            with contextlib.suppress(Exception):
                admin_ctx.close()
            browser.close()
