import fs from 'node:fs';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readStyleCss } from './helpers/read-style-css.js';
import { phoneIdleWarmupOk } from '../load-when.js';
import {
  lazyWindow,
  prefetchWindow,
  registerPrefetch,
  setFallbackPrefetch,
  _lazyEntriesForTesting,
} from '../lazy-windows.js';
import { resolveLazySectionId } from '../management-dom.js';
import { KNOWN_APPS, prefetchKnownApp } from '../components/dock/apps.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { OPEN_WINDOWS_KEY } from '../components/dock/window-state.js';
import { focusWindow, installWindowFocus } from '../window-focus.js';
import { showBottomSheet } from '../toast.js';
import { openMenu } from '../components/videos/videos-actions.js';
import { setStartPrefetcher } from '../components/start/start-button.js';
import { showPhoneApps, resetPhoneApps } from '../components/start/start-phone.js';
import { enablePhoneShell, showLoadingShell, prefetchRoute, topPage, onPhoneBack } from '../components/phone-shell.js';
import { ROUTES } from '../router.js';

function mockMatchMedia(matcher) {
  const orig = window.matchMedia;
  window.matchMedia = vi.fn((query) => ({
    get matches() {
      return Boolean(matcher(query));
    },
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  return () => {
    window.matchMedia = orig;
  };
}

describe('Wave 2 CSS: tap feedback, containment, content-visibility, sheet motion & GPU blur hygiene', () => {
  const combined = readStyleCss();
  const phoneCss = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
  const touchCss = fs.readFileSync('frontend/src/styles/61-touch.css', 'utf8');
  const sheetCss = fs.readFileSync('frontend/src/styles/mobile-bottom-sheet.css', 'utf8');
  const hwdCss = fs.readFileSync('frontend/src/styles/hardware-drawer.css', 'utf8');
  const vmCss = fs.readFileSync('frontend/src/styles/90-vm-rebuild.css', 'utf8');
  const startPhoneCss = fs.readFileSync('frontend/src/styles/start-phone-lazy.css', 'utf8');
  const perfCss = fs.readFileSync('frontend/src/styles/03-performance-a11y.css', 'utf8');

  it('adds touch-action: manipulation, tap-highlight suppression, touch-callout suppression & compositor :active feedback', () => {
    expect(touchCss).toContain('touch-action: manipulation;');
    expect(touchCss).toContain('-webkit-tap-highlight-color: transparent;');
    expect(touchCss).toContain('-webkit-touch-callout: none;');
    expect(touchCss).toMatch(/\.phone-tabs,\s*\.phone-tile,\s*\.fm-row,\s*\.fm-grid-card,\s*\.pa-tile/);
    expect(touchCss).toContain('@media (prefers-reduced-motion: no-preference)');
    expect(touchCss).toContain('transform: scale(0.96);');
    expect(touchCss).toContain('opacity: 0.84;');
    expect(touchCss).toContain('transition: transform 80ms ease-out, opacity 80ms ease-out;');
    expect(vmCss).toMatch(/\.vmsh-tile,\s*\.vmsh-row[\s\S]*touch-action: manipulation/);
    expect(vmCss).toContain('animation: vmxSheetIn 180ms cubic-bezier(0.2, 0.9, 0.3, 1);');
  });

  it('uses content-visibility: hidden with @supports fallback for inactive phone-launcher panes', () => {
    expect(touchCss).toContain('content-visibility: hidden;');
    expect(touchCss).toContain('@supports not (content-visibility: hidden)');
    expect(touchCss).toContain('.phone-loading-shell');
    expect(startPhoneCss).toContain('content-visibility: auto;');
    expect(startPhoneCss).toContain('contain-intrinsic-size: auto 56px;');
    expect(startPhoneCss).toContain('@supports not (content-visibility: auto)');
  });

  it('fixes iOS -webkit-backdrop-filter: none and disables blur on phone overlays & scrolling cards', () => {
    expect(phoneCss).toContain('-webkit-backdrop-filter: none; backdrop-filter: none;');
    expect(touchCss).toContain(':root body.phone-shell #phone-widgets .desktop-widget');
    expect(touchCss).toContain(':root body.phone-shell #notif-center-panel');
    expect(touchCss).toContain(':root body.phone-shell #confirm-toast-modal');
    expect(touchCss).toContain(':root body.phone-shell #confirm-toast-backdrop');
    expect(touchCss).toContain(':root body.phone-shell .quicklook-modal-overlay');
    expect(sheetCss).toContain(':root body.phone-shell .mobile-sheet-backdrop');
    expect(hwdCss).toContain(':root body.phone-shell .hwd');
    expect(hwdCss).toContain(':root body.phone-shell .hwd-backdrop');
  });

  it('applies layout/style/paint containment and tightened transitions with no transition: all', () => {
    expect(combined).toContain('contain: layout style paint;');
    expect(perfCss).toContain('#notif-center-panel');
    expect(sheetCss).toContain('transition: transform 190ms cubic-bezier(0.2, 0.9, 0.3, 1);');
    expect(sheetCss).toContain('contain: layout style paint;');
    expect(hwdCss).toContain('transition: transform 200ms cubic-bezier(0.2, 0.9, 0.3, 1);');
    for (const css of [phoneCss, touchCss, sheetCss, hwdCss, startPhoneCss]) {
      expect(css).not.toMatch(/transition:\s*all\b/);
    }
  });
});

describe('Wave 2 Phone Shell: loading shell, haptics, inert panes, pointerdown prefetch & fast topPage()', () => {
  let origRoutes;
  let origVibrate;

  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
    origRoutes = { ...ROUTES };
    origVibrate = navigator.vibrate;
    Object.defineProperty(navigator, 'vibrate', { configurable: true, value: vi.fn(() => true) });
    vi.useFakeTimers();
  });

  afterEach(() => {
    enablePhoneShell(false);
    Object.assign(ROUTES, origRoutes);
    Object.defineProperty(navigator, 'vibrate', { configurable: true, value: origVibrate });
    setFallbackPrefetch(null);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('paints #phone-loading-shell synchronously on async tab/tile tap, triggers light haptic, and hides on open/back/timeout/error', async () => {
    let resolveFiles;
    ROUTES.files = vi.fn(() => new Promise((r) => (resolveFiles = r)));
    ROUTES.network = vi.fn(() => Promise.reject(new Error('offline')));
    ROUTES.storage = vi.fn(() => {
      throw new Error('sync fail');
    });

    enablePhoneShell(true);
    const shell = document.getElementById('phone-shell');
    const loading = document.getElementById('phone-loading-shell');
    expect(loading).not.toBeNull();
    expect(loading.hidden).toBe(true);
    expect(loading.querySelectorAll('.kb-skeleton').length).toBe(3);

    // Initial launcher inert state: home active, settings inert
    const launcher = document.getElementById('phone-launcher');
    expect(launcher.querySelector('.phone-settings').hasAttribute('inert')).toBe(true);
    expect(launcher.querySelector('.phone-status').hasAttribute('inert')).toBe(false);

    // Tap Files tab: light haptic + immediate optimistic loading shell in same click frame
    const filesTab = shell.querySelector('[data-phone-tab="files"]');
    filesTab.click();
    expect(navigator.vibrate).toHaveBeenCalledWith(12);
    expect(loading.hidden).toBe(false);
    expect(loading.querySelector('.phone-loading-title').textContent).toBeTruthy();

    // Opening a page hides the loading shell when sync runs
    const fm = document.createElement('div');
    fm.className = 'file-manager-window';
    fm.style.display = 'flex';
    fm.style.zIndex = '1200';
    document.body.appendChild(fm);
    vi.advanceTimersByTime(32);
    expect(loading.hidden).toBe(true);
    resolveFiles?.();

    // Tapping #phone-back hides loading shell if showing
    showLoadingShell('Slow Page');
    expect(loading.hidden).toBe(false);
    expect(loading.querySelector('.phone-loading-title').textContent).toBe('Slow Page');
    shell.querySelector('#phone-back').click();
    expect(loading.hidden).toBe(true);

    // onPhoneBack hides loading shell too
    showLoadingShell('Back Test');
    onPhoneBack();
    expect(loading.hidden).toBe(true);

    // Timeout safety hides loading shell after PAGE_WAIT_MS
    showLoadingShell('Timeout Test');
    expect(loading.hidden).toBe(false);
    vi.advanceTimersByTime(8100);
    expect(loading.hidden).toBe(true);

    // Switch to Settings tab: launcher inert swaps cleanly and loading shell stays hidden
    shell.querySelector('[data-phone-tab="settings"]').click();
    expect(launcher.dataset.view).toBe('settings');
    expect(launcher.querySelector('.phone-settings').hasAttribute('inert')).toBe(false);
    expect(launcher.querySelector('.phone-status').hasAttribute('inert')).toBe(true);
    expect(loading.hidden).toBe(true);

    // Tile tap with async rejection hides loading shell cleanly
    fm.remove();
    shell.querySelector('[data-phone-open="network"]').click();
    expect(loading.hidden).toBe(false);
    await Promise.resolve();
    await Promise.resolve();
    expect(loading.hidden).toBe(true);

    // Tile tap with synchronous throw hides loading shell immediately
    shell.querySelector('[data-phone-open="storage"]').click();
    expect(loading.hidden).toBe(true);

    // Disabling phone shell cleans up and re-renders DockManager
    const renderSpy = vi.fn();
    window.DockManager = { render: renderSpy };
    enablePhoneShell(false);
    expect(renderSpy).toHaveBeenCalledOnce();
    delete window.DockManager;
  });

  it('prefetches tabs and management routes/sections on passive pointerdown without opening them', async () => {
    const fmLoad = vi.fn(() => Promise.resolve({}));
    const mgmtLoad = vi.fn(() => Promise.resolve({}));
    const notifLoad = vi.fn(() => Promise.resolve({}));
    const photosLoad = vi.fn(() => Promise.resolve({}));
    registerPrefetch('file-manager-window', fmLoad);
    registerPrefetch('management', mgmtLoad);
    registerPrefetch('notif', notifLoad);
    registerPrefetch('photos', photosLoad);

    enablePhoneShell(true);
    const shell = document.getElementById('phone-shell');
    const fireDown = (sel) => {
      const el = shell.querySelector(sel);
      el.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    };

    fireDown('[data-phone-tab="files"]');
    fireDown('[data-phone-tab="alerts"]');
    fireDown('[data-phone-tab="settings"]');
    fireDown('[data-phone-open="photos"]');
    await Promise.resolve();
    expect(fmLoad).toHaveBeenCalledTimes(1);
    expect(notifLoad).toHaveBeenCalledTimes(1);
    expect(mgmtLoad).toHaveBeenCalledTimes(1);
    expect(photosLoad).toHaveBeenCalledTimes(1);

    // Route pointing to a lazy management section warms management-window + section
    prefetchRoute('network');
    prefetchRoute('');
    expect(mgmtLoad).toHaveBeenCalledTimes(1);
  });

  it('fast-paths topPage() without getComputedStyle for inline-visible z-indexed and fast-hidden windows', () => {
    const gcs = vi.spyOn(window, 'getComputedStyle');

    const hiddenWin = document.createElement('div');
    hiddenWin.className = 'os-window window-minimized';
    hiddenWin.style.display = 'flex';
    hiddenWin.style.zIndex = '5000';

    const opacityZero = document.createElement('div');
    opacityZero.className = 'os-window';
    opacityZero.style.display = 'flex';
    opacityZero.style.opacity = '0';
    opacityZero.style.zIndex = '4000';

    const lowWin = document.createElement('div');
    lowWin.className = 'os-window';
    lowWin.style.display = 'flex';
    lowWin.style.zIndex = '1000';

    const topWin = document.createElement('div');
    topWin.className = 'file-manager-window';
    topWin.style.display = 'flex';
    topWin.dataset.zIndex = '1500';

    document.body.append(hiddenWin, opacityZero, lowWin, topWin);
    expect(topPage()).toBe(topWin);
    expect(gcs).not.toHaveBeenCalled();

    // Fallback to getComputedStyle when inline display/zIndex are not set
    const cssWin = document.createElement('div');
    cssWin.className = 'os-window';
    document.body.append(cssWin);
    topPage();
    expect(gcs).toHaveBeenCalled();
  });
});

describe('Wave 2 Network-aware warmup, lazy-windows beforeEnsure, start-phone prefetch & resolveLazySectionId', () => {
  afterEach(() => {
    resetPhoneApps();
    setStartPrefetcher(null);
    setFallbackPrefetch(null);
    document.body.className = '';
    document.documentElement.className = '';
    document.body.innerHTML = '';
  });

  it('phoneIdleWarmupOk checks phone-shell, auth, flags, saveData, and 2G/slow-2g', () => {
    document.body.className = 'phone-shell';
    expect(phoneIdleWarmupOk(document, {}, { connection: { saveData: false, effectiveType: '4g' } })).toBe(true);
    expect(phoneIdleWarmupOk(document, {}, {})).toBe(true);
    expect(phoneIdleWarmupOk(document, {}, { connection: { saveData: true, effectiveType: '4g' } })).toBe(false);
    expect(phoneIdleWarmupOk(document, {}, { connection: { saveData: false, effectiveType: '2g' } })).toBe(false);
    expect(phoneIdleWarmupOk(document, {}, { connection: { saveData: false, effectiveType: 'slow-2g' } })).toBe(false);
    expect(phoneIdleWarmupOk(document, { lcd: true }, {})).toBe(false);
    expect(phoneIdleWarmupOk(document, { console: true }, {})).toBe(false);

    document.documentElement.classList.add('auth-required');
    expect(phoneIdleWarmupOk(document, {}, {})).toBe(false);
    document.documentElement.classList.remove('auth-required');

    document.body.classList.remove('phone-shell');
    expect(phoneIdleWarmupOk(document, {}, {})).toBe(false);
  });

  it('resolveLazySectionId maps all 8 lazy sections, routes, and subpanes', () => {
    expect(resolveLazySectionId('mgmt-sec-network')).toBe('mgmt-sec-network');
    expect(resolveLazySectionId('network')).toBe('mgmt-sec-network');
    expect(resolveLazySectionId('shares')).toBe('mgmt-sec-shares');
    expect(resolveLazySectionId('mgmt-pane-storage-shares')).toBe('mgmt-sec-shares');
    expect(resolveLazySectionId('ai')).toBe('mgmt-sec-ai');
    expect(resolveLazySectionId('mgmt-pane-ai-chat')).toBe('mgmt-sec-ai');
    expect(resolveLazySectionId('power')).toBe('mgmt-sec-ups');
    expect(resolveLazySectionId('away')).toBe('mgmt-sec-away');
    expect(resolveLazySectionId('mgmt-pane-network-wireguard')).toBe('mgmt-sec-away');
    expect(resolveLazySectionId('system')).toBe('mgmt-sec-system');
    expect(resolveLazySectionId('mgmt-pane-sys-time')).toBe('mgmt-sec-system');
    expect(resolveLazySectionId('appearance')).toBe('mgmt-sec-wallpaper');
    expect(resolveLazySectionId('performance')).toBe('mgmt-sec-activity');
    expect(resolveLazySectionId('storage')).toBeNull();
    expect(resolveLazySectionId('')).toBeNull();
  });

  it('lazyWindow runs beforeEnsure in parallel with load() and resolves management-window alias + fallback prefetch', async () => {
    const order = [];
    let releaseLoad;
    let releaseExtra;
    const beforeEnsure = vi.fn((name, args) => {
      order.push(`before:${name}:${args[0]}`);
      return new Promise((r) => (releaseExtra = r));
    });
    const realFn = vi.fn();
    lazyWindow({
      id: 'wave2-test-win',
      load: () => {
        order.push('load');
        return new Promise((r) => (releaseLoad = () => r({ init: () => (window.openWave2Test = realFn) })));
      },
      init: 'init',
      globals: ['openWave2Test'],
      beforeEnsure,
    });

    const p = window.openWave2Test('mgmt-sec-network');
    await Promise.resolve();
    // Both beforeEnsure() and load() started in parallel before either resolved
    expect(order).toEqual(['before:openWave2Test:mgmt-sec-network', 'load']);
    releaseExtra();
    releaseLoad();
    await p;
    expect(realFn).toHaveBeenCalledWith('mgmt-sec-network');
    delete _lazyEntriesForTesting()['wave2-test-win'];
    delete window.openWave2Test;

    // Fallback prefetch via setFallbackPrefetch + prefetchKnownApp
    const fallback = vi.fn(() => Promise.resolve('warm'));
    setFallbackPrefetch(fallback);
    expect(await prefetchWindow('unknown-app-wave2')).toBe('warm');
    expect(fallback).toHaveBeenCalledWith('unknown-app-wave2');

    // prefetchKnownApp caches and recovers on failure
    expect(prefetchKnownApp('not-a-known-app')).toBeUndefined();
    const origLoad = KNOWN_APPS.photos.load;
    const mockLoad = vi.fn().mockRejectedValueOnce(new Error('net')).mockResolvedValueOnce({ ok: true });
    KNOWN_APPS.photos.load = mockLoad;
    try {
      await prefetchKnownApp('photos');
      const res = await prefetchKnownApp('photos');
      expect(res).toEqual({ ok: true });
      expect(mockLoad).toHaveBeenCalledTimes(2);
    } finally {
      KNOWN_APPS.photos.load = origLoad;
    }
  });

  it('start-phone.js speculatively prefetches touched app rows on pointerdown without opening them', () => {
    const launcher = document.createElement('div');
    launcher.id = 'phone-launcher';
    document.body.appendChild(launcher);
    const openSpy = vi.fn();
    const prefetchSpy = vi.fn();
    const ctx = {
      apps: [
        { id: 'photos', title: () => 'Photos', icon: '#i-camera', group: 'files', listed: true },
        { id: 'fm', title: () => 'Files', icon: '#i-storage', group: 'files', listed: true },
      ],
      views: [{ app: 'fm', view: 'bin', title: () => 'Bin', route: 'bin' }],
      aliases: [],
      groups: ['files'],
      user: () => ({ id: 'u1', role_id: 'owner', scopes: ['*'] }),
      canOpen: () => true,
      hasScope: () => true,
      hasLcd: () => false,
      open: openSpy,
      prefetch: prefetchSpy,
    };
    showPhoneApps(launcher, ctx);
    const btn = launcher.querySelector('.phone-all-open[data-key="photos"]');
    expect(btn).not.toBeNull();
    btn.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(prefetchSpy).toHaveBeenCalledWith('photos');
    expect(openSpy).not.toHaveBeenCalled();
  });
});

describe('Wave 2 Sheets, Videos passive listener, Dock phone fast-path & Window focus coalescing', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    localStorage.clear();
    DockManager.windows = {};
    DockManager.activeId = null;
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('showBottomSheet uses double-rAF with preventScroll focus and 150ms exit under normal motion', () => {
    vi.useFakeTimers();
    const restoreMM = mockMatchMedia(() => false);
    const rafs = [];
    const origRaf = window.requestAnimationFrame;
    const origCancel = window.cancelAnimationFrame;
    window.requestAnimationFrame = vi.fn((cb) => {
      rafs.push(cb);
      return rafs.length;
    });
    window.cancelAnimationFrame = vi.fn();
    try {
      showBottomSheet({ title: 'Menu', items: [{ label: 'Open', onClick: vi.fn() }] });
      const sheet = document.getElementById('mobile-bottom-sheet');
      const backdrop = document.getElementById('mobile-sheet-backdrop');
      const firstBtn = sheet.querySelector('button');
      const focusSpy = vi.spyOn(firstBtn, 'focus');

      expect(sheet.style.display).toBe('flex');
      expect(sheet.classList.contains('open')).toBe(false);
      expect(rafs.length).toBe(1);
      rafs.shift()();
      expect(sheet.classList.contains('open')).toBe(false);
      expect(rafs.length).toBe(1);
      rafs.shift()();
      expect(sheet.classList.contains('open')).toBe(true);
      expect(backdrop.classList.contains('open')).toBe(true);
      expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true });

      document.getElementById('sheet-cancel-btn').click();
      expect(sheet.style.display).toBe('flex');
      vi.advanceTimersByTime(149);
      expect(sheet.style.display).toBe('flex');
      vi.advanceTimersByTime(1);
      expect(sheet.style.display).toBe('none');
      expect(backdrop.style.display).toBe('none');
    } finally {
      window.requestAnimationFrame = origRaf;
      window.cancelAnimationFrame = origCancel;
      restoreMM();
    }
  });

  it('showBottomSheet respects prefers-reduced-motion with 0ms open and 0ms close', () => {
    const restoreMM = mockMatchMedia((q) => q === '(prefers-reduced-motion: reduce)');
    try {
      showBottomSheet({ title: 'Reduced', items: [{ label: 'Go' }] });
      const sheet = document.getElementById('mobile-bottom-sheet');
      const backdrop = document.getElementById('mobile-sheet-backdrop');
      expect(sheet.classList.contains('open')).toBe(true);
      expect(backdrop.classList.contains('open')).toBe(true);

      document.getElementById('sheet-cancel-btn').click();
      expect(sheet.style.display).toBe('none');
      expect(backdrop.style.display).toBe('none');
    } finally {
      restoreMM();
    }
  });

  it('videos-actions openMenu registers document touchstart with { capture: true, passive: true }', () => {
    const addSpy = vi.spyOn(document, 'addEventListener');
    const host = document.createElement('div');
    const anchor = document.createElement('button');
    document.body.append(host, anchor);
    const close = openMenu(host, anchor, [{ act: 'play', label: 'Play' }], 'Clip', vi.fn());
    try {
      const touchCall = addSpy.mock.calls.find(([ev]) => ev === 'touchstart');
      expect(touchCall).toBeTruthy();
      expect(touchCall[2]).toEqual({ capture: true, passive: true });
    } finally {
      close();
    }
  });

  it('DockManager skips hidden dock render() and defers saveOpenWindowsState() on phone-shell', () => {
    vi.useFakeTimers();
    document.body.classList.add('phone-shell');
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    const win = document.createElement('div');
    win.className = 'os-window';
    document.body.appendChild(win);

    const origRic = window.requestIdleCallback;
    const idleQueue = [];
    window.requestIdleCallback = vi.fn((cb) => {
      idleQueue.push(cb);
      return idleQueue.length;
    });
    try {
      DockManager.register('photos', win, '#i-camera', 'Photos', false);
      DockManager.restore('photos');
      expect(document.getElementById('os-dock').children.length).toBe(0);
      expect(idleQueue.length).toBe(1);
      expect(localStorage.getItem(OPEN_WINDOWS_KEY)).toBeNull();
      idleQueue.shift()();
      window.requestIdleCallback = undefined;
      DockManager.minimize('photos');
      vi.advanceTimersByTime(1);
    } finally {
      window.requestIdleCallback = origRic;
    }
  });

  it('window-focus coalesces same-tick register+restore and focuses container directly on phone-shell', () => {
    vi.useFakeTimers();
    const rafs = [];
    const origRaf = window.requestAnimationFrame;
    window.requestAnimationFrame = vi.fn((cb) => {
      rafs.push(cb);
      return rafs.length;
    });
    try {
      document.body.classList.add('phone-shell');
      const win = document.createElement('div');
      win.className = 'os-window';
      const input = document.createElement('input');
      win.appendChild(input);
      document.body.appendChild(win);
      const winFocus = vi.spyOn(win, 'focus');
      const inputFocus = vi.spyOn(input, 'focus');

      const fakeDock = {
        windows: {},
        register(id, el) {
          this.windows[id] = { el, minimized: false, closed: false };
        },
        restore() {},
        minimize() {},
        unregister() {},
      };
      installWindowFocus(fakeDock);
      fakeDock.register('photos', win);
      fakeDock.restore('photos');

      while (rafs.length) rafs.shift()();
      expect(win.getAttribute('tabindex')).toBe('-1');
      expect(winFocus).toHaveBeenCalledTimes(1);
      expect(winFocus).toHaveBeenCalledWith({ preventScroll: true });
      expect(inputFocus).not.toHaveBeenCalled();

      focusWindow(win);
      expect(winFocus).toHaveBeenCalledTimes(2);
    } finally {
      window.requestAnimationFrame = origRaf;
    }
  });
});

describe('Wave 2 Parallel opens: hardware-drawer immediate skeleton & calendar-app non-blocking openEditor', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    document.body.className = '';
  });

  it('hardware-drawer unhides immediately with loading skeleton on cold open and aborts cleanly if closed mid-load', async () => {
    vi.resetModules();
    let resolveDom;
    vi.doMock('../management-dom.js', () => ({
      isManagementDomReady: () => false,
      ensureManagementDom: vi.fn(() => new Promise((r) => (resolveDom = r))),
    }));
    const hwd = await import('../components/hardware-drawer.js');

    const p = hwd.openHardwareDrawer(['cooling']);
    const drawer = document.getElementById('hw-drawer');
    const backdrop = document.getElementById('hw-drawer-backdrop');
    expect(drawer.hidden).toBe(false);
    expect(backdrop.hidden).toBe(false);
    expect(document.body.classList.contains('hwd-is-open')).toBe(true);
    expect(drawer.querySelectorAll('.kb-skeleton').length).toBe(3);

    hwd.closeHardwareDrawer();
    expect(drawer.hidden).toBe(true);
    resolveDom();
    expect(await p).toBe(false);
    expect(drawer.hidden).toBe(true);
    vi.doUnmock('../management-dom.js');
  });

  it('calendar-app openEditor opens and focuses immediately without waiting for /api/calendar/people, then populates async', async () => {
    vi.resetModules();
    let resolvePeople;
    const mockGet = vi.fn((url) => {
      if (url === '/api/calendar/people') return new Promise((r) => (resolvePeople = r));
      if (url.startsWith('/api/calendar/overview')) {
        return Promise.resolve({
          calendars: [{ id: 'c1', name: 'Mine', kind: 'personal', colour: 'teal', main: true, can_change: true }],
          events: [],
          tasks: [],
          notes: [],
          prefs: { view: 'week', day_start: '08:00' },
          me: { id: 'u1', name: 'Alex' },
        });
      }
      return Promise.resolve({});
    });
    vi.doMock('../api.js', () => ({
      api: { get: mockGet, post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn() },
      auth: { getToken: () => 'tok' },
      pageHeaders: () => ({}),
    }));
    const cal = await import('../components/calendar-app/calendar-app.js');
    cal.openCalendarApp({ day: '2026-12-10' });
    await vi.waitFor(() =>
      expect(document.querySelector('.calx-grid, .calx-month, .calx-list, .calx-ph')).not.toBeNull()
    );

    const opened = await cal.openEditor('', '', '2026-12-10', '10:00');
    expect(opened).toBe(true);
    const titleInput = /** @type {HTMLInputElement | null} */ (
      document.querySelector('[data-calx-drawer] [data-calx-field="title"]')
    );
    expect(titleInput).not.toBeNull();
    expect(document.querySelector('[data-calx-field="invite"]')).toBeNull();
    titleInput.focus();
    titleInput.value = 'Lunch';
    titleInput.setSelectionRange(2, 5);

    resolvePeople({ mail: 'ok', people: [{ id: 'u2', name: 'Sam' }] });
    await vi.waitFor(() => expect(document.querySelector('[data-calx-field="invite"]')).not.toBeNull());
    expect(document.querySelector('[data-calx-field="invite"]').textContent).toContain('Sam');
    const afterInput = /** @type {HTMLInputElement | null} */ (
      document.querySelector('[data-calx-drawer] [data-calx-field="title"]')
    );
    expect(document.activeElement).toBe(afterInput);

    // Second open closed before people resolves: stale response is ignored cleanly
    const opened2 = await cal.openEditor('', '', '2026-12-10', '11:00');
    expect(opened2).toBe(true);
    document.querySelector('[data-calx="close-editor"]')?.click();
    resolvePeople({ mail: 'ok', people: [{ id: 'u3', name: 'Stale' }] });
    await Promise.resolve();
    await Promise.resolve();
    expect(document.querySelector('[data-calx-drawer]')).toBeNull();

    vi.doUnmock('../api.js');
  });

  it('management openManagementSection parallelizes ensureManagementDom and ensureManagementSection when cold', async () => {
    vi.resetModules();
    let domReady = false;
    let secReady = false;
    const calls = [];
    vi.doMock('../management-dom.js', () => ({
      ensureManagementDom: vi.fn(() => {
        calls.push('dom');
        domReady = true;
        return Promise.resolve();
      }),
      ensureManagementSection: vi.fn((id) => {
        calls.push(`sec:${id}`);
        secReady = true;
        return Promise.resolve();
      }),
      isLazyManagementSection: (id) => id === 'mgmt-sec-network',
      isManagementDomReady: () => domReady,
      isManagementSectionReady: () => secReady,
      onManagementDom: vi.fn(),
      resolveLazySectionId: (id) => (id === 'mgmt-sec-network' || id === 'network' ? 'mgmt-sec-network' : null),
    }));
    const mgmt = await import('../components/management.js');
    document.body.innerHTML = '<div id="management-modal-overlay"><div id="management-window"></div></div>';
    mgmt.initManagement();
    const openWinSpy = vi.fn();
    window.openManagementWindow = openWinSpy;

    await window.openManagementSection('mgmt-sec-network');
    expect(calls).toEqual(['dom', 'sec:mgmt-sec-network']);
    expect(openWinSpy).toHaveBeenCalledWith('mgmt-sec-network', null, null);

    // Warm path calls openManagementWindow synchronously without re-fetching
    calls.length = 0;
    window.openManagementSection('mgmt-sec-network');
    expect(calls).toEqual([]);
    expect(openWinSpy).toHaveBeenCalledTimes(2);
    vi.doUnmock('../management-dom.js');
  });
});
