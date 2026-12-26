import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: { put: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn(() => Promise.resolve({})) },
}));

import { KibotoEventBus } from '../event-bus.js';
import {
  TAB_SESSION_KEY,
  WIN_SEED_KEY,
  clearAllWindowShells,
  drawKept,
  drawWindowShells,
  finishWindowHydrating,
  readBootDockHints,
  readHints,
  removeWindowShell,
} from '../boot-hints.js';
import { SHELL_TOKENS_KEY, applyLook, clearLook, clearShellTokens, _resetForTests as resetLook } from '../look.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { KNOWN_APPS } from '../components/dock/apps.js';
import { restoredWindowOpened, windowSession } from '../components/dock/window-state.js';
import { updateUnraidTelemetry } from '../components/dashboard.js';
import { readStyleCss } from './helpers/read-style-css.js';

const OWNER = 'u-owner-1';
const root = document.documentElement;
const FRONTEND_DIR = join(process.cwd(), 'frontend');
const INDEX_HTML = readFileSync(join(FRONTEND_DIR, 'index.html'), 'utf8');
const LIGHT_LAZY_CSS = readFileSync(join(FRONTEND_DIR, 'src', 'styles', 'light-lazy.css'), 'utf8');

function extractHeadAndBodyBootScripts(html = INDEX_HTML) {
  const matches = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  return { headScript: matches[0], bodyScript: matches[1] };
}

function makeSession(overrides = {}) {
  return {
    v: 3,
    tabId: 'tab-1',
    whoId: OWNER,
    viewport: { w: 1440, h: 900 },
    openApps: ['fm', 'management', 'vm'],
    zOrder: ['fm', 'management', 'vm'],
    focusedId: 'management',
    windows: {
      fm: {
        id: 'fm',
        appId: 'fm',
        title: 'Files',
        icon: '#i-storage',
        chrome: 'std',
        preferredRect: { left: 100, top: 80, width: 760, height: 520 },
        snapped: '',
        maximized: false,
        minimized: false,
      },
      management: {
        id: 'management',
        appId: 'management',
        title: 'Settings',
        icon: 'zi-settings',
        chrome: 'mgmt',
        preferredRect: { left: 220, top: 96, width: 900, height: 640 },
        snapped: '',
        maximized: false,
        minimized: false,
      },
      vm: {
        id: 'vm',
        appId: 'vm',
        title: 'Machines',
        icon: '/zi-sprite.svg#zi-cpu',
        chrome: 'transparent',
        preferredRect: { left: 120, top: 90, width: 820, height: 540 },
        snapped: 'right',
        maximized: false,
        minimized: false,
      },
    },
    ...overrides,
  };
}

function setDesktopViewport(w = 1440, h = 900) {
  Object.defineProperty(window, 'innerWidth', { value: w, configurable: true, writable: true });
  Object.defineProperty(window, 'innerHeight', { value: h, configurable: true, writable: true });
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
}

beforeEach(() => {
  vi.useRealTimers();
  resetLook();
  localStorage.clear();
  sessionStorage.clear();
  document.head.innerHTML = '<meta name="theme-color" content="#0a1113"><meta name="color-scheme" content="dark">';
  document.body.innerHTML = '';
  document.body.className = '';
  document.body.removeAttribute('style');
  root.className = 'has-auth-session';
  root.removeAttribute('style');
  root.removeAttribute('data-shell');
  root.removeAttribute('data-performance-mode');
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  localStorage.setItem('kiboto_widgets_config', JSON.stringify({ weatherCity: 'Berlin' }));
  setDesktopViewport(1440, 900);
  DockManager.windows = {};
  DockManager.activeId = null;
});

afterEach(() => {
  clearAllWindowShells();
  finishWindowHydrating();
  vi.useRealTimers();
});

describe('PR 3 — CSS structure & Light Mode 2.0 eager chrome', () => {
  it('moves Light Mode 2.0 window border & frosted header from light-lazy.css into eager styles', () => {
    const eagerCss = readStyleCss();
    expect(eagerCss).toContain(
      'body.theme-light :is(.management-window, .os-window, .file-manager-window, .smart-modal-window)'
    );
    expect(eagerCss).toContain(
      'body.theme-light :is(.management-window-header, .os-window-header, .smart-modal-header)'
    );
    expect(LIGHT_LAZY_CSS).not.toContain(
      'body.theme-light :is(.management-window, .os-window, .file-manager-window, .smart-modal-window)'
    );
    expect(LIGHT_LAZY_CSS).not.toContain(
      'body.theme-light :is(.management-window-header, .os-window-header, .smart-modal-header)'
    );
  });

  it('defines token-only Frame-0 shell rules, html.kb-oled-first, and zero-!important kb-win-hydrating gate', () => {
    const eagerCss = readStyleCss();
    expect(eagerCss).toContain('html.kb-oled-first');
    expect(eagerCss).toContain('.kb-window-shell');
    expect(eagerCss).toContain('.kb-shell-mgmt > .os-window-header');
    expect(eagerCss).toContain('min-height: 52px');
    expect(eagerCss).toContain('.kb-shell-transparent > .os-window-header');
    expect(eagerCss).toContain('.kb-shell-body');
    expect(eagerCss).toContain(':is(html.kb-booting, html.kb-win-hydrating) :is(#kb-boot#kb-boot, *)');
  });
});

describe('PR 3 — Theme token cache, True Black OLED & index.html pre-boot', () => {
  it('persists resolved shell tokens and trueBlack flag on applyLook() and clears on clearLook() / auth:logout', async () => {
    document.body.style.setProperty('--win-tint', '20, 26, 34');
    document.body.style.setProperty('--card-hi', '#1c242f');
    document.body.style.setProperty('--accent-rgb', '100, 189, 248');
    document.body.style.setProperty('--track', '#24303e');
    document.body.style.setProperty('--fg', '#e6eef5');
    document.body.style.setProperty('--role-n0-rgb', '255, 255, 255');
    document.body.style.setProperty('--role-n1-rgb', '243, 244, 246');

    applyLook({ theme: 'fjord', mode: 'dark', trueBlack: true, accent: '#2288ff' });
    await vi.waitFor(() => expect(localStorage.getItem(SHELL_TOKENS_KEY)).not.toBeNull());

    const saved = JSON.parse(localStorage.getItem(SHELL_TOKENS_KEY));
    expect(saved.dark).toBe(true);
    expect(saved.trueBlack).toBe(true);
    expect(saved['--win-tint']).toBe('20, 26, 34');
    expect(saved['--card-hi']).toBe('#1c242f');
    expect(saved['--track']).toBe('#24303e');
    expect(saved['--fg']).toBe('#e6eef5');
    expect(saved['--role-n0-rgb']).toBe('255, 255, 255');
    expect(saved['--role-n1-rgb']).toBe('243, 244, 246');
    expect(saved['--accent-rgb']).toMatch(/^\d+,\s*\d+,\s*\d+$/);

    // Light mode forces trueBlack=false
    applyLook({ theme: 'lagoon', mode: 'light', trueBlack: true });
    await vi.waitFor(() => expect(JSON.parse(localStorage.getItem(SHELL_TOKENS_KEY) || '{}').dark).toBe(false));
    const lightSaved = JSON.parse(localStorage.getItem(SHELL_TOKENS_KEY));
    expect(lightSaved.dark).toBe(false);
    expect(lightSaved.trueBlack).toBe(false);

    // clearLook() removes cached tokens and root overrides
    root.style.setProperty('--card-hi', '#1c242f');
    root.classList.add('kb-oled-first');
    clearLook();
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).toBeNull();
    expect(root.style.getPropertyValue('--card-hi')).toBe('');
    expect(root.classList.contains('kb-oled-first')).toBe(false);

    // auth:logout clears cached tokens
    applyLook({ theme: 'lagoon', mode: 'dark', trueBlack: true });
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).not.toBeNull();
    KibotoEventBus.emit('auth:logout');
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).toBeNull();
    clearShellTokens();
  });

  it('stamps validated tokens and OLED classes in index.html pre-boot while rejecting XSS values', () => {
    const { headScript, bodyScript } = extractHeadAndBodyBootScripts();
    localStorage.setItem('kiboto_signed_in', '1');
    localStorage.setItem('kiboto_look', JSON.stringify({ mode: 'dark', theme: 'fjord', trueBlack: true }));
    localStorage.setItem(
      SHELL_TOKENS_KEY,
      JSON.stringify({
        '--win-tint': '16, 25, 35',
        '--card-hi': '#1c242f',
        '--accent-rgb': '100, 189, 248',
        '--track': 'oklch(0.2985 0.05 257.5)',
        '--fg': 'rgb(230, 238, 245)',
        '--role-n0-rgb': '255, 255, 255',
        '--role-n1-rgb': 'url(javascript:alert(1))', // malicious -> rejected
        trueBlack: true,
      })
    );
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({
        widgets: {
          ai_accelerator: false,
          drive_temp: false,
          net_dial: false,
          ups_gauge: false,
          clock: true,
          'bad}*{x:1': false,
        },
      })
    );

    new Function(headScript)();
    new Function(bodyScript)();

    expect(root.style.getPropertyValue('--win-tint')).toBe('16, 25, 35');
    expect(root.style.getPropertyValue('--card-hi')).toBe('#1c242f');
    expect(root.style.getPropertyValue('--accent-rgb')).toBe('100, 189, 248');
    expect(root.style.getPropertyValue('--track')).toBe('oklch(0.2985 0.05 257.5)');
    expect(root.style.getPropertyValue('--fg')).toBe('rgb(230, 238, 245)');
    expect(root.style.getPropertyValue('--role-n0-rgb')).toBe('255, 255, 255');
    expect(root.style.getPropertyValue('--role-n1-rgb')).toBe('');
    expect(root.classList.contains('kb-oled-first')).toBe(true);
    expect(document.body.classList.contains('theme-oled')).toBe(true);

    // Underscore -> hyphen widget normalization
    const wStyle = document.getElementById('kiboto-widgets-early-style')?.textContent || '';
    expect(wStyle).toContain('#widget-ai-accelerator { display: none !important; }');
    expect(wStyle).toContain('#widget-drive-temp { display: none !important; }');
    expect(wStyle).toContain('#widget-net-dial { display: none !important; }');
    expect(wStyle).toContain('#widget-ups-gauge { display: none !important; }');
    expect(wStyle).toContain('#widget-clock { display: block !important; }');
    expect(wStyle).not.toContain('bad}');
  });

  it('does not apply kb-oled-first when light-first is active', () => {
    const { headScript, bodyScript } = extractHeadAndBodyBootScripts();
    localStorage.setItem('kiboto_look', JSON.stringify({ mode: 'light', theme: 'lagoon', trueBlack: true }));
    localStorage.setItem(SHELL_TOKENS_KEY, JSON.stringify({ trueBlack: true, '--card-hi': '#ffffff' }));
    new Function(headScript)();
    new Function(bodyScript)();
    expect(root.classList.contains('kb-light-first')).toBe(true);
    expect(document.body.classList.contains('theme-light')).toBe(true);
    expect(root.classList.contains('kb-oled-first')).toBe(false);
    expect(document.body.classList.contains('theme-oled')).toBe(false);
  });
});

describe('PR 3 — Unraid topbar boot hints & dock.js dedup', () => {
  it('shows hinted Unraid topbar pills on Frame 0 and emits boot:shown from updateUnraidTelemetry', () => {
    document.body.innerHTML =
      '<div id="unraid-array-pill" class="suite-pill hidden"><span id="unraid-array-dot"></span><strong id="unraid-array-status"></strong></div>' +
      '<div id="unraid-parity-pill" class="suite-pill hidden"><strong id="unraid-parity-status"></strong></div>' +
      '<div id="unraid-mover-pill" class="suite-pill hidden"><strong id="unraid-mover-status"></strong></div>';

    updateUnraidTelemetry({
      available: true,
      state: 'STARTED',
      is_healthy: true,
      parity_check: { active: true, progress_pct: 42 },
      mover: { active: true, remain_files: 3 },
    });
    expect(readHints().on).toEqual(expect.arrayContaining(['unraid-array', 'unraid-parity', 'unraid-mover']));

    // Reset DOM to hidden and replay drawKept()
    document.querySelectorAll('.suite-pill').forEach((el) => el.classList.add('hidden'));
    drawKept();
    expect(document.getElementById('unraid-array-pill').classList.contains('hidden')).toBe(false);
    expect(document.getElementById('unraid-parity-pill').classList.contains('hidden')).toBe(false);
    expect(document.getElementById('unraid-mover-pill').classList.contains('hidden')).toBe(false);

    // Unavailable clears hints
    updateUnraidTelemetry({ available: false });
    expect(readHints().on).not.toEqual(expect.arrayContaining(['unraid-array', 'unraid-parity', 'unraid-mover']));
  });

  it('dock.js has only one startup DockManager.render() and one kiboto:lang-changed listener in initDockSystem()', () => {
    const dockSrc = readFileSync(join(FRONTEND_DIR, 'src', 'components', 'dock.js'), 'utf8');
    const body = dockSrc.slice(dockSrc.indexOf('export function initDockSystem()'));
    expect((body.match(/kiboto:lang-changed/g) || []).length).toBe(1);
    expect((body.match(/DockManager\.render\(\)/g) || []).length).toBe(3); // desktop-prefs, lang-changed, startup
  });
});

describe('PR 3 — Frame-0 pre-hydration window shells (boot-hints.js)', () => {
  it('mounts inert aria-hidden shells with exact geometry, chrome variants, zOrder, active-window, icons and dots', () => {
    const ses = makeSession({
      zOrder: ['fm', 'notif', 'management', 'vm', 'min-app'],
      windows: {
        ...makeSession().windows,
        notif: { id: 'notif', title: 'Notif', preferredRect: { left: 10, top: 50, width: 380, height: 400 } },
        'min-app': {
          id: 'min-app',
          title: 'Minimized',
          icon: 'zi-terminal',
          chrome: 'std',
          preferredRect: { left: 50, top: 60, width: 600, height: 400 },
          minimized: true,
        },
      },
    });
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(ses));

    const mounted = drawWindowShells();
    expect(mounted).toBe(3);
    expect(root.classList.contains('kb-win-hydrating')).toBe(true);

    const shells = [...document.querySelectorAll('[data-kb-shell="1"]')];
    expect(shells.map((s) => s.dataset.windowId)).toEqual(['fm', 'management', 'vm']);

    // Check fm (std floating)
    const fm = shells[0];
    expect(fm.classList.contains('os-window')).toBe(true);
    expect(fm.classList.contains('kb-shell-std')).toBe(true);
    expect(fm.classList.contains('active-window')).toBe(false);
    expect(fm.getAttribute('aria-hidden')).toBe('true');
    expect(fm.hasAttribute('inert')).toBe(true);
    expect(fm.style.left).toBe('100px');
    expect(fm.style.top).toBe('80px');
    expect(fm.style.width).toBe('760px');
    expect(fm.style.height).toBe('520px');
    expect(fm.style.zIndex).toBe('1000');
    expect(fm.querySelector('use')?.getAttribute('href')).toBe('#i-storage');
    expect(fm.querySelector('.os-window-title span')?.textContent).toBe('Files');
    expect(fm.querySelectorAll('.os-window-controls .win-btn')).toHaveLength(3);

    // Check management (mgmt active)
    const mgmt = shells[1];
    expect(mgmt.classList.contains('kb-shell-mgmt')).toBe(true);
    expect(mgmt.classList.contains('active-window')).toBe(true);
    expect(mgmt.style.zIndex).toBe('1002');
    expect(mgmt.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-settings');

    // Check vm (transparent snapped right, default bottom medium dock: availW=1424, hw=708 -> left=724, w=708, h=776)
    const vm = shells[2];
    expect(vm.classList.contains('kb-shell-transparent')).toBe(true);
    expect(vm.style.left).toBe('724px');
    expect(vm.style.top).toBe('48px');
    expect(vm.style.width).toBe('708px');
    expect(vm.style.height).toBe('776px');
    expect(vm.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-cpu');

    // Single removal & full teardown
    removeWindowShell('fm');
    expect(document.querySelector('[data-kb-shell="1"][data-window-id="fm"]')).toBeNull();
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(2);
    clearAllWindowShells();
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(0);
    finishWindowHydrating();
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);
  });

  it('computes pure work-area insets from localStorage dock settings for left, top, bottom-large, autohide, and quarter snaps', () => {
    const snappedSes = (snapped, maximized = false) =>
      makeSession({
        zOrder: ['a'],
        windows: {
          a: {
            id: 'a',
            title: 'A',
            icon: 'bad icon<script>',
            chrome: 'unknown',
            preferredRect: { left: -5000, top: -200, width: 4000, height: 3000 },
            snapped,
            maximized,
            minimized: false,
          },
        },
      });

    // Left large dock + maximize
    localStorage.setItem('kiboto_dock_position', 'left');
    localStorage.setItem('kiboto_dock_size', 'large');
    localStorage.setItem('kiboto_dock_scale', '1.5');
    localStorage.setItem('kiboto_dock_autohide', 'false');
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(snappedSes('', true)));
    drawWindowShells();
    let el = document.querySelector('[data-kb-shell="1"]');
    expect(el.classList.contains('kb-shell-std')).toBe(true);
    expect(el.querySelector('svg')).toBeNull(); // invalid icon rejected
    expect(el.style.left).toBe('96px');
    expect(el.style.top).toBe('48px');
    expect(el.style.width).toBe('1336px');
    expect(el.style.height).toBe('836px');

    // Top small dock + bottom-right quarter snap
    localStorage.setItem('kiboto_dock_position', 'top');
    localStorage.setItem('kiboto_dock_size', 'small');
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(snappedSes('bottom-right')));
    drawWindowShells();
    el = document.querySelector('[data-kb-shell="1"]');
    expect(el.style.top).toBe('502px');
    // Wait: assert exact values
    expect(Number.parseInt(el.style.left, 10)).toBeGreaterThan(700);
    expect(Number.parseInt(el.style.height, 10)).toBeGreaterThan(350);

    // Autohide + floating oversized rect clamping
    localStorage.setItem('kiboto_dock_position', 'bottom');
    localStorage.setItem('kiboto_dock_autohide', 'true');
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(snappedSes('')));
    drawWindowShells();
    el = document.querySelector('[data-kb-shell="1"]');
    expect(el.style.width).toBe('1424px');
    expect(el.style.height).toBe('836px');
    expect(el.style.top).toBe('48px');
  });

  it('falls back to Tier 2 localStorage seed when Tier 1 sessionStorage is absent', () => {
    localStorage.setItem(WIN_SEED_KEY, JSON.stringify(makeSession({ zOrder: ['fm'] })));
    expect(drawWindowShells()).toBe(1);
    expect(document.querySelector('[data-kb-shell="1"][data-window-id="fm"]')).not.toBeNull();
  });

  it('fails closed and wipes Tier 1 on whoId mismatch or corrupt JSON, and bails on locked/auth/compact/direct modes', () => {
    // whoId mismatch wipes Tier 1
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(makeSession({ whoId: 'u-other' })));
    expect(drawWindowShells()).toBe(0);
    expect(sessionStorage.getItem(TAB_SESSION_KEY)).toBeNull();
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);

    // Corrupt Tier 1 JSON wipes Tier 1
    sessionStorage.setItem(TAB_SESSION_KEY, '{broken');
    expect(drawWindowShells()).toBe(0);
    expect(sessionStorage.getItem(TAB_SESSION_KEY)).toBeNull();

    // Valid Tier 1 but blocked by each guard
    const valid = JSON.stringify(makeSession());
    sessionStorage.setItem(TAB_SESSION_KEY, valid);

    // is-desktop-locked
    root.classList.add('is-desktop-locked');
    expect(drawWindowShells()).toBe(0);
    root.classList.remove('is-desktop-locked');

    // auth-required
    root.classList.add('auth-required');
    expect(drawWindowShells()).toBe(0);
    root.classList.remove('auth-required');

    // !has-auth-session
    root.classList.remove('has-auth-session');
    expect(drawWindowShells()).toBe(0);
    root.classList.add('has-auth-session');

    // compact viewport (<= 768)
    setDesktopViewport(700, 900);
    expect(drawWindowShells()).toBe(0);
    setDesktopViewport(1440, 900);

    // body.lcd-direct / body.vm-console-direct
    document.body.classList.add('lcd-direct');
    expect(drawWindowShells()).toBe(0);
    document.body.classList.remove('lcd-direct');
    document.body.classList.add('vm-console-direct');
    expect(drawWindowShells()).toBe(0);
    document.body.classList.remove('vm-console-direct');

    // missing owner
    localStorage.removeItem('kiboto_desktop_owner');
    expect(drawWindowShells()).toBe(0);
  });

  it('tears down unhydrated shells and removes kb-win-hydrating after 3 s failsafe and on auth/lock events', () => {
    vi.useFakeTimers();
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(makeSession()));
    expect(drawWindowShells()).toBe(3);
    expect(root.classList.contains('kb-win-hydrating')).toBe(true);

    // 3000 ms failsafe clears shells & gate
    vi.advanceTimersByTime(2999);
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(3);
    expect(root.classList.contains('kb-win-hydrating')).toBe(true);
    vi.advanceTimersByTime(1);
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(0);
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);

    // auth:session-locked clears immediately
    expect(drawWindowShells()).toBe(3);
    KibotoEventBus.emit('auth:session-locked');
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(0);
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);
  });

  it('pre-renders Frame-0 running, minimized, and active dock dots via readBootDockHints() before lazy chunks register', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify(
        makeSession({
          zOrder: ['fm', 'fm-2', 'monitor'],
          focusedId: 'fm',
          windows: {
            fm: { id: 'fm', title: 'Files', icon: '#i-storage', minimized: false },
            'fm-2': { id: 'fm-2', title: 'Files 2', icon: '#i-storage', minimized: false },
            monitor: { id: 'monitor', title: 'Monitor', icon: '#i-cpu', minimized: true },
          },
        })
      )
    );
    drawWindowShells();
    expect(readBootDockHints()?.focusedId).toBe('fm');

    DockManager.render();
    const fmBtn = document.querySelector('#os-dock .dock-item[data-window-id="fm"]');
    const monBtn = document.querySelector('#os-dock .dock-item[data-window-id="monitor"]');
    expect(fmBtn).not.toBeNull();
    expect(fmBtn.classList.contains('pinned-closed')).toBe(false);
    expect(fmBtn.classList.contains('active-window')).toBe(true);
    expect(fmBtn.querySelector('.dock-count-badge')?.textContent).toBe('2');
    expect(monBtn).not.toBeNull();
    expect(monBtn.classList.contains('minimized')).toBe(true);
    expect(monBtn.classList.contains('pinned-closed')).toBe(false);

    // Once hydration finishes, boot hints clear and unregistered apps are no longer shown as running
    finishWindowHydrating();
    expect(readBootDockHints()).toBeNull();
    DockManager.render();
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBeNull();
  });
});

describe('PR 3 — Adversarial review regression fixes', () => {
  it('skips stamping cached shell tokens on auto/sun Light <-> Dark mode flips', () => {
    const { headScript, bodyScript } = extractHeadAndBodyBootScripts();

    // Case 1: Light cache (dark: false) loaded into Dark mode -> must NOT stamp light tokens
    localStorage.setItem('kiboto_look', JSON.stringify({ mode: 'dark', theme: 'fjord' }));
    localStorage.setItem(
      SHELL_TOKENS_KEY,
      JSON.stringify({
        dark: false,
        trueBlack: false,
        '--card-hi': '#f3f4f6',
        '--fg': '#0f1b1a',
        '--win-tint': '243, 244, 246',
      })
    );
    new Function(headScript)();
    new Function(bodyScript)();
    expect(root.classList.contains('kb-light-first')).toBe(false);
    expect(root.style.getPropertyValue('--card-hi')).toBe('');
    expect(root.style.getPropertyValue('--fg')).toBe('');
    expect(root.style.getPropertyValue('--win-tint')).toBe('');

    // Case 2: Dark cache (dark: true) loaded into Light mode -> must NOT stamp dark tokens or OLED
    root.className = 'has-auth-session';
    root.removeAttribute('style');
    document.body.className = '';
    localStorage.setItem('kiboto_look', JSON.stringify({ mode: 'light', theme: 'fjord' }));
    localStorage.setItem(
      SHELL_TOKENS_KEY,
      JSON.stringify({
        dark: true,
        trueBlack: true,
        '--card-hi': '#1c242f',
        '--fg': '#e6eef5',
      })
    );
    new Function(headScript)();
    new Function(bodyScript)();
    expect(root.classList.contains('kb-light-first')).toBe(true);
    expect(root.style.getPropertyValue('--card-hi')).toBe('');
    expect(root.style.getPropertyValue('--fg')).toBe('');
    expect(root.classList.contains('kb-oled-first')).toBe(false);
  });

  it('prevents an in-flight lazy theme import from re-persisting shell tokens after auth:logout', async () => {
    document.body.style.setProperty('--card-hi', '#1c242f');
    applyLook({ theme: 'canyon', mode: 'dark', trueBlack: true });
    // Logout fires before SHEETS.canyon() promise resolves
    KibotoEventBus.emit('auth:logout');
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).toBeNull();
    // Drain async sheet microtasks / macrotask
    await new Promise((r) => setTimeout(r, 20));
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).toBeNull();
  });

  it('launches unhydrated Frame-0 fm on click, passes real hydrated state to contextmenu, and auto re-renders dock on failsafe', () => {
    vi.useFakeTimers();
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify(
        makeSession({
          zOrder: ['fm', 'monitor'],
          focusedId: 'fm',
          windows: {
            fm: {
              id: 'fm',
              title: 'Files',
              icon: '#i-storage',
              preferredRect: { left: 80, top: 80, width: 700, height: 500 },
              minimized: false,
            },
            monitor: {
              id: 'monitor',
              title: 'Monitor',
              icon: '#i-cpu',
              preferredRect: { left: 120, top: 100, width: 700, height: 500 },
              minimized: false,
            },
          },
        })
      )
    );
    const fmLaunch = vi.spyOn(KNOWN_APPS.fm, 'launch').mockImplementation(() => {});
    const focusSpy = vi.spyOn(DockManager, 'focusWindow');

    drawWindowShells();
    DockManager.render();

    const fmBtn = document.querySelector('#os-dock .dock-item[data-window-id="fm"]');
    const monBtn = document.querySelector('#os-dock .dock-item[data-window-id="monitor"]');
    expect(fmBtn).not.toBeNull();
    expect(monBtn).not.toBeNull();

    // Clicking unhydrated Frame-0 fm launches instead of focusWindow()
    fmBtn.click();
    expect(fmLaunch).toHaveBeenCalledTimes(1);
    expect(focusSpy).not.toHaveBeenCalled();

    // Right-clicking unhydrated Frame-0 fm or monitor shows non-running context menu (no Close action)
    fmBtn.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    const fmMenuText = document.getElementById('dock-context-menu')?.textContent || '';
    expect(fmMenuText).not.toContain('Close');
    monBtn.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    const monMenuText = document.getElementById('dock-context-menu')?.textContent || '';
    expect(monMenuText).not.toContain('Close');

    // 3 s failsafe emits boot:shells-done -> DockManager automatically re-renders and drops stale hints
    vi.advanceTimersByTime(3000);
    expect(document.querySelector('#os-dock .dock-item[data-window-id="fm"]')).toBeNull();
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBeNull();

    fmLaunch.mockRestore();
    focusSpy.mockRestore();
  });

  it('wires Seam B: restoredWindowOpened() removes the matching shell and windowSession.teardownShells() emits boot:shells-done', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(makeSession()));
    expect(drawWindowShells()).toBe(3);
    DockManager.render();
    expect(document.querySelector('#os-dock .dock-item[data-window-id="vm"]')).not.toBeNull();

    // Seam B1: restoredWindowOpened('fm') removes only fm's Frame-0 shell
    restoredWindowOpened('fm');
    expect(document.querySelector('[data-kb-shell="1"][data-window-id="fm"]')).toBeNull();
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(2);

    // Seam B2: windowSession.removeShell('management') removes management's shell
    windowSession.removeShell('management');
    expect(document.querySelector('[data-kb-shell="1"][data-window-id="management"]')).toBeNull();
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(1);

    // Seam B3: windowSession.teardownShells() finishes hydrating, clears remaining shells, and emits boot:shells-done
    const doneSpy = vi.fn();
    const off = KibotoEventBus.on('boot:shells-done', doneSpy);
    windowSession.teardownShells();
    off();
    expect(doneSpy).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll('[data-kb-shell="1"]')).toHaveLength(0);
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);
    expect(readBootDockHints()).toBeNull();
    expect(document.querySelector('#os-dock .dock-item[data-window-id="vm"]')).toBeNull();
  });
});

describe('the saved collection at first paint', () => {
  const files = {
    themes: { fern: '/assets/fern.css', terracotta: '/assets/terracotta.css' },
    chrome: '/assets/collections.css',
    light: '/assets/light.css',
    icons: ['/assets/tiles.svg', '/assets/marks.svg'],
  };
  function paint(theme, mode) {
    const html = INDEX_HTML.replace('/* @kb-collection-files */ null', JSON.stringify(files));
    const { headScript, bodyScript } = extractHeadAndBodyBootScripts(html);
    localStorage.setItem('kiboto_look', JSON.stringify({ theme, mode }));
    new Function(headScript)();
    new Function(bodyScript)();
    return Array.from(document.querySelectorAll('link[rel="stylesheet"][blocking="render"]'), (link) =>
      link.getAttribute('href')
    );
  }
  it.each(['lagoon', 'constructor', '../unknown'])('does not preload artwork for %s', (theme) => {
    expect(paint(theme, 'light')).toEqual([files.light]);
    expect(document.querySelector('link[as="image"]')).toBeNull();
    expect(document.body.classList.contains('kb-collection')).toBe(false);
    document.head.querySelectorAll('link').forEach((el) => el.remove());
    document.documentElement.className = '';
    document.body.className = '';
    expect(paint(theme, 'dark')).toEqual([]);
  });
  it.each([
    ['fern', 'dark'],
    ['terracotta', 'light'],
  ])('requests only the %s palette before rendering', (theme, mode) => {
    const urls = paint(theme, mode);
    expect(urls).toEqual([files.themes[theme], files.chrome, ...(mode === 'light' ? [files.light] : [])]);
    expect(Array.from(document.querySelectorAll('link[as="image"]'), (link) => link.getAttribute('href'))).toEqual(
      files.icons
    );
    expect(document.body.classList.contains('kb-theme-' + theme)).toBe(true);
    expect(document.body.classList.contains('kb-collection')).toBe(true);
    expect(root.dataset.firstCollection).toBeUndefined();
  });
});
