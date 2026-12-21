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
import { prefetchManagementSection, prefetchManagementShell, resolveLazySectionId } from '../management-dom.js';
import { KNOWN_APPS, prefetchKnownApp } from '../components/dock/apps.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { OPEN_WINDOWS_KEY, setWindowRestorationComplete } from '../components/dock/window-state.js';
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
  const notifCss = fs.readFileSync('frontend/src/styles/notif-lazy.css', 'utf8');

  it('adds touch-action: manipulation, touch-callout suppression & compositor :active feedback', () => {
    expect(touchCss).toContain('touch-action: manipulation;');
    // the tap flash stays on everywhere but the video player (tap_flash_player_only.test.js)
    expect(touchCss).not.toContain('-webkit-tap-highlight-color');
    expect(touchCss).toContain('-webkit-touch-callout: none;');
    expect(touchCss).toMatch(/\.phone-tabs,\s*\.phone-tile\s*\{/);
    expect(touchCss).toMatch(/@media \(pointer: coarse\) \{[\s\S]*\.fm-row,[\s\S]*\.fm-grid-card,[\s\S]*\.pa-tile/);
    expect(touchCss).toContain('@media (prefers-reduced-motion: no-preference)');
    expect(touchCss).toContain('transform: scale(0.96);');
    expect(touchCss).toContain('opacity: 0.84;');
    expect(touchCss).toContain('transition: transform 80ms ease-out, opacity 80ms ease-out;');
    expect(vmCss).toMatch(/\.vmsh-tile,\s*\.vmsh-row[\s\S]*touch-action: manipulation/);
    expect(vmCss).toContain('animation: vmxSheetIn 180ms cubic-bezier(0.2, 0.9, 0.3, 1);');
  });

  it('uses content-visibility: hidden + visibility: hidden with @supports fallback, eager zero-CLS #phone-shell & safe .phone-launcher contain: style', () => {
    expect(phoneCss).not.toContain('#phone-shell { visibility: hidden; }');
    expect(phoneCss).not.toContain('#phone-widgets #desktop-widgets-container');
    expect(phoneCss).toMatch(/\.phone-launcher \{[^}]*contain: style;/);
    expect(phoneCss).not.toMatch(/\.phone-launcher \{[^}]*contain:[^;]*(layout|paint)/);
    expect(touchCss).toContain('content-visibility: hidden;');
    expect(touchCss).toContain('visibility: hidden;');
    expect(touchCss).toContain('@supports not (content-visibility: hidden)');
    expect(touchCss).toContain('.phone-loading-shell');
    expect(startPhoneCss).toContain('content-visibility: auto;');
    expect(startPhoneCss).toContain('contain-intrinsic-size: auto 56px;');
    expect(startPhoneCss).toContain('@supports not (content-visibility: auto)');
  });

  it('fixes iOS -webkit-backdrop-filter: none and disables blur on phone overlays & scrolling cards', () => {
    expect(phoneCss).toContain('-webkit-backdrop-filter: none; backdrop-filter: none;');
    expect(phoneCss).toContain('body.phone-shell .suite-navbar');
    expect(touchCss).toContain(':root body.phone-shell #notif-center-panel');
    expect(touchCss).toContain(':root body.phone-shell #confirm-toast-modal');
    expect(touchCss).toContain(':root body.phone-shell #confirm-toast-backdrop');
    expect(touchCss).toContain(':root body.phone-shell .quicklook-modal-overlay');
    expect(sheetCss).toContain(':root body.phone-shell .mobile-sheet-backdrop');
    expect(hwdCss).toContain(':root body.phone-shell .hwd');
    expect(hwdCss).toContain(':root body.phone-shell .hwd-backdrop');
    expect(notifCss).toContain('-webkit-backdrop-filter: none; backdrop-filter: none;');
    expect(phoneCss).toContain(':root body.theme-light.phone-shell .phone-pinned');
    expect(touchCss).toContain('border-color: var(--kb-stroke-2);');
    expect(sheetCss).toMatch(
      /@media \(prefers-reduced-motion: reduce\) \{[\s\S]*\.sheet-action-item,[\s\S]*\.sheet-cancel-btn[\s\S]*\.sheet-action-item:active/
    );
    expect(hwdCss).toMatch(/@media \(prefers-reduced-motion: reduce\) \{[\s\S]*\.hwd-tab/);
  });

  it('applies layout/style/paint containment and tightened transitions with no transition: all', () => {
    expect(combined).toContain('contain: layout style paint;');
    expect(perfCss).toContain('#notif-center-panel');
    expect(sheetCss).toContain('transition: transform 190ms cubic-bezier(0.2, 0.9, 0.3, 1), opacity 190ms ease-out;');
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

    // Initial launcher inert state: home active (no legacy .phone-settings grid)
    const launcher = document.getElementById('phone-launcher');
    expect(launcher.querySelector('.phone-settings')).toBeNull();
    expect(launcher.querySelector('.phone-status').hasAttribute('inert')).toBe(false);
    expect(launcher.querySelector('.phone-pinned').hasAttribute('inert')).toBe(false);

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

    // Switch to Settings tab: launches Overview directly via ROUTES.overview
    fm.remove();
    ROUTES.overview = vi.fn(() => Promise.resolve(false));
    shell.querySelector('[data-phone-tab="settings"]').click();
    expect(ROUTES.overview).toHaveBeenCalledTimes(1);
    expect(loading.hidden).toBe(false);
    await Promise.resolve();
    await Promise.resolve();
    expect(loading.hidden).toBe(true);

    // Tile tap with async rejection hides loading shell cleanly
    ROUTES.photos = vi.fn(() => Promise.reject(new Error('fail')));
    shell.querySelector('[data-phone-open="photos"]').click();
    expect(loading.hidden).toBe(false);
    await Promise.resolve();
    await Promise.resolve();
    expect(loading.hidden).toBe(true);

    // Tile tap with synchronous throw hides loading shell immediately
    ROUTES.videos = vi.fn(() => {
      throw new Error('boom');
    });
    shell.querySelector('[data-phone-open="videos"]').click();
    expect(loading.hidden).toBe(true);

    // Route resolving to false hides loading shell immediately without waiting 8s
    ROUTES.notes = vi.fn(() => Promise.resolve(false));
    shell.querySelector('[data-phone-open="notes"]').click();
    expect(loading.hidden).toBe(false);
    await Promise.resolve();
    await Promise.resolve();
    expect(loading.hidden).toBe(true);

    // Late-resolving route after switching back to Home closes stale opened page via navGen
    let resolveLate;
    ROUTES.files = vi.fn(
      () =>
        new Promise((r) => {
          resolveLate = () => {
            const late = document.createElement('div');
            late.id = 'late-fm';
            late.className = 'file-manager-window';
            late.style.display = 'flex';
            late.style.zIndex = '1400';
            document.body.appendChild(late);
            r(true);
          };
        })
    );
    shell.querySelector('[data-phone-tab="files"]').click();
    shell.querySelector('[data-phone-tab="home"]').click();
    resolveLate();
    await Promise.resolve();
    await Promise.resolve();
    expect(document.getElementById('late-fm').style.display).toBe('none');
    document.getElementById('late-fm')?.remove();

    // Opening a modal dialog hides loading shell on sync()
    showLoadingShell('Dialog Wait');
    const dlg = document.createElement('div');
    dlg.setAttribute('role', 'dialog');
    dlg.setAttribute('aria-modal', 'true');
    dlg.style.display = 'block';
    document.body.appendChild(dlg);
    vi.advanceTimersByTime(32);
    expect(loading.hidden).toBe(true);
    dlg.remove();

    // Disabling phone shell cleans up phone-own-tabs and re-renders DockManager only when leaving phone mode
    document.body.classList.add('phone-own-tabs');
    const renderSpy = vi.fn();
    window.DockManager = { render: renderSpy };
    enablePhoneShell(false);
    expect(document.body.classList.contains('phone-own-tabs')).toBe(false);
    expect(renderSpy).toHaveBeenCalledTimes(1);
    enablePhoneShell(false);
    expect(renderSpy).toHaveBeenCalledTimes(1);
    delete window.DockManager;
  });

  it('prefetches tabs and management routes/sections on passive pointerdown without opening them', async () => {
    const fmLoad = vi.fn(() => Promise.resolve({}));
    const mgmtLoad = vi.fn(() => Promise.resolve({}));
    const kibLoad = vi.fn(() => Promise.resolve({}));
    const photosLoad = vi.fn(() => Promise.resolve({}));
    registerPrefetch('file-manager-window', fmLoad);
    registerPrefetch('management', mgmtLoad);
    registerPrefetch('kib-window', kibLoad);
    registerPrefetch('photos', photosLoad);

    enablePhoneShell(true);
    const shell = document.getElementById('phone-shell');
    const fireDown = (sel) => {
      const el = shell.querySelector(sel);
      el.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    };

    fireDown('[data-phone-tab="files"]');
    fireDown('[data-phone-tab="kib"]');
    fireDown('[data-phone-tab="settings"]');
    fireDown('[data-phone-open="photos"]');
    await Promise.resolve();
    expect(fmLoad).toHaveBeenCalledTimes(1);
    expect(kibLoad).toHaveBeenCalledTimes(1);
    expect(mgmtLoad).toHaveBeenCalledTimes(1);
    expect(photosLoad).toHaveBeenCalledTimes(1);

    // Route pointing to a lazy management section warms management-window + section
    prefetchRoute('network');
    prefetchRoute('');
    expect(mgmtLoad).toHaveBeenCalledTimes(1);
  });

  it('fast-paths topPage() safely with checkVisibility, rejects hidden classes/ancestors, and falls back in jsdom', () => {
    const gcs = vi.spyOn(window, 'getComputedStyle');

    const hiddenWin = document.createElement('div');
    hiddenWin.className = 'os-window window-minimized';
    hiddenWin.style.display = 'flex';
    hiddenWin.style.zIndex = '5000';

    const utilHidden = document.createElement('div');
    utilHidden.className = 'os-window is-hidden';
    utilHidden.style.display = 'flex';
    utilHidden.style.zIndex = '4500';

    const closedBackdrop = document.createElement('div');
    closedBackdrop.className = 'smart-modal-backdrop';
    const closedChild = document.createElement('div');
    closedChild.id = 'management-window';
    closedChild.style.display = 'flex';
    closedChild.style.zIndex = '4200';
    closedBackdrop.appendChild(closedChild);

    const checkHidden = document.createElement('div');
    checkHidden.className = 'os-window';
    checkHidden.style.display = 'flex';
    checkHidden.style.zIndex = '4100';
    /** @type {any} */ (checkHidden).checkVisibility = () => false;

    const lowWin = document.createElement('div');
    lowWin.className = 'os-window';
    lowWin.style.display = 'flex';
    lowWin.style.zIndex = '1000';
    /** @type {any} */ (lowWin).checkVisibility = () => true;

    const topWin = document.createElement('div');
    topWin.className = 'file-manager-window';
    topWin.style.display = 'flex';
    topWin.dataset.zIndex = '1500';
    /** @type {any} */ (topWin).checkVisibility = () => true;

    document.body.append(hiddenWin, utilHidden, closedBackdrop, checkHidden, lowWin, topWin);
    expect(topPage()).toBe(topWin);
    expect(gcs).not.toHaveBeenCalled();

    // Without checkVisibility (jsdom), falls back to getComputedStyle even when inline display+zIndex are present
    const jsdomWin = document.createElement('div');
    jsdomWin.className = 'os-window';
    jsdomWin.style.display = 'flex';
    jsdomWin.style.zIndex = '2000';
    document.body.append(jsdomWin);
    expect(topPage()).toBe(jsdomWin);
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

    // lazyWindow prefetchLoad warms read-only chunks without invoking full load() until open
    const fullLoad = vi.fn(() => Promise.resolve({ init: vi.fn() }));
    const warmLoad = vi.fn(() => Promise.resolve());
    const ensureRo = lazyWindow({
      id: 'wave2-ro-win',
      load: fullLoad,
      prefetchLoad: warmLoad,
      init: 'init',
    });
    await prefetchWindow('wave2-ro-win');
    expect(warmLoad).toHaveBeenCalledTimes(1);
    expect(fullLoad).not.toHaveBeenCalled();
    await ensureRo();
    expect(fullLoad).toHaveBeenCalledTimes(1);
    delete _lazyEntriesForTesting()['wave2-ro-win'];

    // prefetchManagementShell & prefetchManagementSection are strictly read-only (no DOM insertion)
    await prefetchManagementShell();
    await prefetchManagementSection('network');
    expect(document.getElementById('management-modal-overlay')).toBeNull();
    expect(document.getElementById('mgmt-sec-network')).toBeNull();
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

  it('showBottomSheet uses double-rAF with preventScroll focus and 200ms exit under normal motion', () => {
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
      vi.advanceTimersByTime(199);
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

  it('showBottomSheet respects prefers-reduced-motion, restores prevFocus, and guards double-close', () => {
    const restoreMM = mockMatchMedia((q) => q === '(prefers-reduced-motion: reduce)');
    const trigger = document.createElement('button');
    trigger.id = 'sheet-trigger';
    document.body.appendChild(trigger);
    trigger.focus();
    const onCancel = vi.fn();
    try {
      showBottomSheet({ title: 'Reduced', items: [{ label: 'Go' }], onCancel });
      const sheet = document.getElementById('mobile-bottom-sheet');
      const backdrop = document.getElementById('mobile-sheet-backdrop');
      expect(sheet.classList.contains('open')).toBe(true);
      expect(backdrop.classList.contains('open')).toBe(true);
      expect(document.activeElement).not.toBe(trigger);

      const cancelBtn = document.getElementById('sheet-cancel-btn');
      cancelBtn.click();
      cancelBtn.click(); // double-tap guard
      expect(sheet.style.display).toBe('none');
      expect(backdrop.style.display).toBe('none');
      expect(document.activeElement).toBe(trigger);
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
    const origCic = window.cancelIdleCallback;
    const idleQueue = [];
    setWindowRestorationComplete(true);
    window.requestIdleCallback = vi.fn((cb) => {
      idleQueue.push(cb);
      return idleQueue.length;
    });
    window.cancelIdleCallback = vi.fn();
    try {
      DockManager.register('photos', win, '#i-camera', 'Photos', false);
      DockManager.restore('photos');
      expect(document.getElementById('os-dock').children.length).toBe(0);
      expect(idleQueue.length).toBe(1);
      expect(localStorage.getItem(OPEN_WINDOWS_KEY)).toBeNull();
      idleQueue.shift()();

      // Queued phone-shell save flushes immediately on pagehide and cancels idle callback
      /** @type {any} */ (window.cancelIdleCallback).mockClear();
      DockManager.minimize('photos');
      expect(idleQueue.length).toBe(1);
      window.dispatchEvent(new Event('pagehide'));
      expect(window.cancelIdleCallback).toHaveBeenCalledTimes(1);

      // Queued save also flushes on visibilitychange -> hidden
      DockManager.restore('photos');
      expect(idleQueue.length).toBe(2);
      const origVis = Object.getOwnPropertyDescriptor(document, 'visibilityState');
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
      expect(window.cancelIdleCallback).toHaveBeenCalledTimes(2);
      if (origVis) Object.defineProperty(document, 'visibilityState', origVis);
      else delete (/** @type {any} */ (document).visibilityState);

      // Fallback setTimeout(0) when requestIdleCallback is unavailable
      window.requestIdleCallback = undefined;
      DockManager.minimize('photos');
      vi.advanceTimersByTime(1);
    } finally {
      window.requestIdleCallback = origRic;
      window.cancelIdleCallback = origCic;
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
    expect(document.getElementById('hwd-panel').children.length).toBe(0);
    resolveDom();
    expect(await p).toBe(false);
    expect(drawer.hidden).toBe(true);

    // ensureManagementDom rejection closes drawer cleanly instead of sticking on skeleton
    vi.resetModules();
    vi.doMock('../management-dom.js', () => ({
      isManagementDomReady: () => false,
      ensureManagementDom: vi.fn(() => Promise.reject(new Error('dom failed'))),
    }));
    const hwdErr = await import('../components/hardware-drawer.js');
    expect(await hwdErr.openHardwareDrawer(['cooling'])).toBe(false);
    expect(document.getElementById('hw-drawer').hidden).toBe(true);
    expect(document.body.classList.contains('hwd-is-open')).toBe(false);
    expect(document.getElementById('hwd-panel').children.length).toBe(0);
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
    // Targeted [data-calx-people-host] patch preserves exact title DOM node, unsaved typing, and cursor
    expect(afterInput).toBe(titleInput);
    expect(afterInput.value).toBe('Lunch');
    expect(afterInput.selectionStart).toBe(2);
    expect(afterInput.selectionEnd).toBe(5);
    expect(document.activeElement).toBe(titleInput);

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

    // Warm path (domReady === true) calls openManagementWindow synchronously without re-fetching
    calls.length = 0;
    secReady = false;
    window.openManagementSection('mgmt-sec-network');
    expect(calls).toEqual([]);
    expect(openWinSpy).toHaveBeenCalledTimes(2);

    // Out-of-order cold opens: stale first call is dropped by _openSecGen
    domReady = false;
    let releaseFirst;
    let releaseSecond;
    const modDom = await import('../management-dom.js');
    /** @type {any} */ (modDom.ensureManagementDom)
      .mockImplementationOnce(() => new Promise((r) => (releaseFirst = r)))
      .mockImplementationOnce(() => new Promise((r) => (releaseSecond = r)));
    openWinSpy.mockClear();
    const p1 = window.openManagementSection('mgmt-sec-network');
    const p2 = window.openManagementSection('mgmt-sec-shares');
    releaseSecond();
    await p2;
    releaseFirst();
    await p1;
    expect(openWinSpy).toHaveBeenCalledTimes(1);
    expect(openWinSpy).toHaveBeenCalledWith('mgmt-sec-shares', null, null);
    vi.doUnmock('../management-dom.js');
  });
});
