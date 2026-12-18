import fs from 'node:fs';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { api, auth } from '../api.js';
import { state } from '../state.js';
import { loadWallpapers, setWallpaper, applyWallpaperChoice } from '../components/wallpapers.js';
import { noteHidden, drawKept, readHints } from '../boot-hints.js';
import {
  TABLET_QUERY,
  TABLET_SHELL_QUERY,
  SHORT_TOUCH_QUERY,
  isTablet,
  shellKind,
  ensureTabletStyles,
  ensureStackedModeStyles,
} from '../device.js';
import { initStackedViewToggle, STACKED_STORE } from '../components/dock/stacked-view.js';
import { initRouter } from '../router.js';
import { applyStats, isConsoleVisible, getLocalClock } from '../components/dashboard.js';
import { openConsoleWindow } from '../components/dock/console-window.js';
import { initWidgets, loadWidgetConfig, updateClock, widgetsObscured } from '../components/widgets.js';
import { isRelevantDomChange, followTopBar, initPhoneShell, enablePhoneShell } from '../components/phone-shell.js';
import { PROBE_BACKOFF_MS, PROBE_TIMEOUT_MS, isOffline, reportOffline, reportOnline } from '../connection.js';

function mockMatchMedia(matcher) {
  const orig = window.matchMedia;
  const listeners = new Map();
  window.matchMedia = vi.fn((query) => {
    const mql = {
      get matches() {
        return Boolean(matcher(query));
      },
      media: query,
      addEventListener: vi.fn((ev, cb) => {
        if (ev === 'change') {
          const list = listeners.get(query) || [];
          list.push(cb);
          listeners.set(query, list);
        }
      }),
      removeEventListener: vi.fn(),
    };
    return mql;
  });
  return {
    listeners,
    fire(query, matches) {
      for (const cb of listeners.get(query) || []) cb({ matches, media: query });
    },
    restore() {
      window.matchMedia = orig;
    },
  };
}

describe('Wave 1: index.html pre-boot shell detection, per-widget visibility & zero hidden wallpaper preload', () => {
  const html = fs.readFileSync('frontend/index.html', 'utf8');
  const headScript = html.match(/<head>[\s\S]*?<script>([\s\S]*?)<\/script>/)?.[1] || '';

  beforeEach(() => {
    document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a0a0a">';
    document.documentElement.className = '';
    delete document.documentElement.dataset.shell;
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    history.replaceState(null, '', '/');
    vi.restoreAllMocks();
  });

  it('hides desktop icons, dock, and getting-started card under html.phone-preboot', () => {
    expect(html).toContain('html.phone-preboot #desktop-icons-container');
    expect(html).toContain('html.phone-preboot #os-dock-container');
    expect(html).toContain('html.phone-preboot .getting-started-card');
  });

  it('sets data-shell=phone, keeps per-widget visibility rules, and skips desktop positioning/scale/glass & wallpaper preload', () => {
    localStorage.setItem('kiboto_signed_in', '1');
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({
        enabled: true,
        position: 'pos-top-left',
        scale: 'scale-compact',
        opacity: 'glass-subtle',
        widgets: { clock: false, cpu: true },
      })
    );
    localStorage.setItem('kiboto_active_wallpaper_url', '/api/wallpapers/download/hero.jpg');
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('phone');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(true);
      const wStyle = document.getElementById('kiboto-widgets-early-style')?.textContent || '';
      expect(wStyle).toContain('#widget-clock { display: none !important; }');
      expect(wStyle).toContain('#widget-cpu { display: block !important; }');
      expect(wStyle).not.toContain('top: 24px');
      expect(wStyle).not.toContain('scale(0.88)');
      expect(wStyle).not.toContain('backdrop-filter');
      expect(document.getElementById('kiboto-wallpaper-early-style')).toBeNull();
      expect(document.querySelector('link[rel="preload"]')).toBeNull();
    } finally {
      mm.restore();
    }
  });

  it('detects sideways phone as shell=phone when screen short side <= 500', () => {
    const mm = mockMatchMedia((q) => q === '(pointer: coarse) and (max-height: 500px)');
    const origScreen = window.screen;
    Object.defineProperty(window, 'screen', { configurable: true, value: { width: 844, height: 390 } });
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('phone');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(true);
    } finally {
      Object.defineProperty(window, 'screen', { configurable: true, value: origScreen });
      mm.restore();
    }
  });

  it('keeps isLcd working even when localStorage throws', () => {
    history.replaceState(null, '', '/?mode=lcd');
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    const getSpy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage disabled');
    });
    try {
      new Function(headScript)();
      expect(document.documentElement.classList.contains('has-auth-session')).toBe(true);
      expect(document.documentElement.dataset.shell).toBe('desktop');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(false);
    } finally {
      getSpy.mockRestore();
      mm.restore();
    }
  });

  it('sets data-shell=tablet and keeps early styles on tablet viewports', () => {
    localStorage.setItem('kiboto_signed_in', '1');
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ position: 'pos-top-right' }));
    localStorage.setItem('kiboto_active_wallpaper_url', '/api/wallpapers/download/hero.jpg');
    const mm = mockMatchMedia((q) => q === '(max-width: 1024px)');
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('tablet');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(false);
      expect(document.getElementById('kiboto-widgets-early-style')?.textContent).toContain('top: 24px');
      expect(document.getElementById('kiboto-wallpaper-early-style')).not.toBeNull();
      const preload = /** @type {HTMLLinkElement | null} */ (document.querySelector('link[rel="preload"]'));
      expect(preload).not.toBeNull();
      expect(preload?.as).toBe('image');
    } finally {
      mm.restore();
    }
  });

  it('sets data-shell=desktop on desktop viewports', () => {
    const mm = mockMatchMedia(() => false);
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('desktop');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(false);
    } finally {
      mm.restore();
    }
  });
});

describe('Wave 1: CSS split (tablet-lazy, stacked-mode-lazy, mobile-bottom-sheet, notif-center-panel)', () => {
  it('restores .sheet-action-arrow & .sheet-footer in mobile-bottom-sheet.css without --kb-fs-2xs', () => {
    const mbs = fs.readFileSync('frontend/src/styles/mobile-bottom-sheet.css', 'utf8');
    expect(mbs).toContain('.sheet-action-arrow {');
    expect(mbs).toContain('.sheet-footer {');
    expect(mbs).not.toContain('.sheet-action-desc');
    expect(mbs).not.toContain('--kb-fs-2xs');
    expect(mbs).toMatch(/\.sheet-cancel-btn\s*\{\s*width:\s*100%/);
  });

  it('keeps tablet-lazy.css limited to 769-1024px, moves notif-center-panel to 23-mobile-stacked.css, and splits stacked-mode-lazy.css', () => {
    const tabletCss = fs.readFileSync('frontend/src/styles/tablet-lazy.css', 'utf8');
    const stackedLazy = fs.readFileSync('frontend/src/styles/stacked-mode-lazy.css', 'utf8');
    const mobileStacked = fs.readFileSync('frontend/src/styles/23-mobile-stacked.css', 'utf8');
    expect(tabletCss).toContain('@media (min-width: 769px) and (max-width: 1024px)');
    expect(tabletCss).not.toContain('body.mobile-mode');
    expect(stackedLazy).toContain('24-tablet-bottom-sheet.css');
    expect(mobileStacked).toContain('body.mobile-mode:not(.phone-shell) #notif-center-panel');
  });

  it('loads stacked-mode-lazy.css via stacked-view.js for >768px and landscape phones, not portrait phones', async () => {
    await expect(ensureStackedModeStyles()).resolves.toBe(true);
    await expect(ensureTabletStyles()).resolves.toBe(true);

    document.body.className = '';
    document.body.innerHTML = '<button id="mobile-view-toggle-btn"></button>';
    localStorage.setItem(STACKED_STORE, '1');
    const origW = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900 });
    const mm = mockMatchMedia((q) => q.includes('1024px') || q.includes('769px'));
    try {
      expect(initStackedViewToggle()).toBe(true);
      expect(document.body.classList.contains('mobile-mode')).toBe(true);
      // Toggle off and back on
      const btn = /** @type {HTMLButtonElement} */ (document.getElementById('mobile-view-toggle-btn'));
      btn.click();
      expect(document.body.classList.contains('mobile-mode')).toBe(false);
      btn.click();
      await vi.waitFor(() => expect(document.body.classList.contains('mobile-mode')).toBe(true));
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: origW });
      localStorage.removeItem(STACKED_STORE);
      document.body.className = '';
      mm.restore();
    }
  });
});

describe('Wave 1: wallpapers.js skips fetches and hidden paints on phone unless forced', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    document.body.style.removeProperty('background-image');
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('skips GET /api/wallpapers on phone, and forwards { force: true } through loadWallpapers to applyWallpaperChoice', async () => {
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ files: ['lake.jpg'], active: 'lake.jpg' });
    const onWpSet = vi.fn();
    const unsub = KibotoEventBus.on('wallpaper:set', onWpSet);
    try {
      expect(await loadWallpapers()).toBeNull();
      expect(getSpy).not.toHaveBeenCalled();

      setWallpaper('/api/wallpapers/download/lake.jpg', 'lake.jpg');
      expect(document.body.style.getPropertyValue('background-image')).toBe('');

      await loadWallpapers({ force: true });
      expect(getSpy).toHaveBeenCalledWith('/api/wallpapers');
      await vi.waitFor(() => {
        expect(document.body.style.getPropertyValue('background-image')).toContain('lake.jpg');
      });
      expect(onWpSet).toHaveBeenCalled();

      applyWallpaperChoice({ files: ['lake.jpg'], active: 'lake.jpg' }, { force: true });
      setWallpaper(null, null, { force: true });
      expect(document.body.style.getPropertyValue('background-image')).toBe('');
    } finally {
      unsub();
      mm.restore();
    }
  });
});

describe('Wave 1: boot-hints.js skips desktop icon work on phone', () => {
  beforeEach(() => {
    localStorage.clear();
    document.head.innerHTML = '';
    document.body.innerHTML = '<button id="kib-buddy"></button>';
    document.documentElement.className = 'has-auth-session';
    localStorage.setItem('kiboto_desktop_owner', 'u-phone');
  });

  it('does not write desktop hidden icon hints or inject icon hide style on phone', () => {
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    try {
      noteHidden(['vm-desktop-icon']);
      expect(readHints().hide).toBeUndefined();

      localStorage.setItem(
        'kiboto_boot_hints',
        JSON.stringify({ u: 'u-phone', hide: ['vm-desktop-icon'], on: ['nokib'] })
      );
      drawKept();
      expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
      expect(document.getElementById('kib-buddy')?.hidden).toBe(false);
    } finally {
      mm.restore();
    }
  });
});

describe('Wave 1: device.js unified shellKind & tablet detection', () => {
  it('aligns shellKind across phone, 601-1024px tablet, landscape phone, and desktop', () => {
    expect(TABLET_QUERY).toBe('(min-width: 769px) and (max-width: 1024px)');
    expect(TABLET_SHELL_QUERY).toBe('(max-width: 1024px)');

    const mmTablet = mockMatchMedia((q) => q === TABLET_QUERY || q === TABLET_SHELL_QUERY);
    try {
      expect(isTablet()).toBe(true);
      expect(shellKind()).toBe('tablet');
    } finally {
      mmTablet.restore();
    }

    // 601-768px compact viewport: matches TABLET_SHELL_QUERY (max-width: 1024px), not phone
    const mmCompact = mockMatchMedia((q) => q === TABLET_SHELL_QUERY);
    try {
      expect(shellKind()).toBe('tablet');
    } finally {
      mmCompact.restore();
    }

    const mmLandscapePhone = mockMatchMedia((q) => q === TABLET_QUERY || q === SHORT_TOUCH_QUERY);
    const origScreen = window.screen;
    Object.defineProperty(window, 'screen', { configurable: true, value: { width: 844, height: 390 } });
    try {
      expect(isTablet()).toBe(false);
      expect(shellKind()).toBe('phone');
    } finally {
      Object.defineProperty(window, 'screen', { configurable: true, value: origScreen });
      mmLandscapePhone.restore();
    }

    const mmDesktop = mockMatchMedia(() => false);
    try {
      expect(shellKind()).toBe('desktop');
    } finally {
      mmDesktop.restore();
    }
  });
});

describe('Wave 1: router.js resolves initial deep link immediately without 1200ms stall', () => {
  const origHash = window.location.hash;

  afterEach(() => {
    history.replaceState(null, '', window.location.pathname + window.location.search);
    document.documentElement.classList.remove('auth-required');
    delete window.openContainersManager;
    vi.restoreAllMocks();
  });

  it('skips initial deep link while auth-required is set, and opens immediately once signed in and ready', async () => {
    vi.useFakeTimers();
    try {
      const openApps = vi.fn();
      window.openContainersManager = openApps;
      history.replaceState(null, '', '#/apps');
      document.documentElement.classList.add('auth-required');
      initRouter();
      await vi.advanceTimersByTimeAsync(50);
      expect(openApps).not.toHaveBeenCalled();

      document.documentElement.classList.remove('auth-required');
      let resolveReady;
      const ready = new Promise((r) => {
        resolveReady = r;
      });
      initRouter(ready);
      expect(openApps).not.toHaveBeenCalled();

      resolveReady();
      await Promise.resolve();
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(25);
      expect(openApps).toHaveBeenCalledTimes(1);
    } finally {
      history.replaceState(null, '', origHash || '/');
      vi.useRealTimers();
    }
  });
});

describe('Wave 1: dashboard.js skips hidden LCD DOM mutations on phone, recognizes .fsapp.open, and supports force refresh', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.innerHTML =
      '<div id="console-modal-overlay" style="display: none;"><div id="console-window">' +
      '<div id="screen"></div>' +
      '<span id="nasName">INIT</span><span id="clock">00:00</span><span id="cpuTemp">0</span><span id="memPct">0</span><span id="storagePct">0%</span>' +
      '</div></div>';
    state.latestStats = null;
  });

  afterEach(() => {
    document.body.className = '';
    vi.restoreAllMocks();
  });

  it('skips hidden console mutations on phone-shell, keeps layout state synced, supports force refresh & .fsapp.open', async () => {
    document.body.classList.add('phone-shell');
    expect(isConsoleVisible()).toBe(false);

    const onUpdated = vi.fn();
    const onTick = vi.fn();
    const u1 = KibotoEventBus.on('stats:updated', onUpdated);
    const u2 = KibotoEventBus.on('stats_tick', onTick);
    try {
      const payload = {
        name: 'MyBox',
        cpu: { util: 33, temp: 52 },
        mem: { pct: 48 },
        storage: { pct: 60, used: '6 TB', total: '10 TB' },
        hardware: { has_lcd: true },
        layout: { version: 99, timezone: 'UTC', clock_format: '24' },
      };
      applyStats(payload);
      await vi.waitFor(() => {
        expect(onUpdated).toHaveBeenCalledTimes(1);
        expect(onTick).toHaveBeenCalledTimes(1);
      });
      expect(state.currentTimezone).toBe('UTC');
      expect(document.getElementById('nasName')?.textContent).toBe('INIT');
      expect(document.getElementById('cpuTemp')?.textContent).toBe('0');

      // Opening console via openConsoleWindow triggers force refresh with unchanged stats
      openConsoleWindow();
      expect(isConsoleVisible()).toBe(true);
      expect(document.getElementById('nasName')?.textContent).toBe('MyBox');
      expect(document.getElementById('cpuTemp')?.textContent).toBe('52');

      // Front screen app (.fsapp.open) containing #screen also marks console visible
      const overlay = document.getElementById('console-modal-overlay');
      overlay.classList.remove('open');
      overlay.style.display = 'none';
      expect(isConsoleVisible()).toBe(false);
      const fsapp = document.createElement('div');
      fsapp.className = 'fsapp open';
      fsapp.appendChild(document.getElementById('screen'));
      document.body.appendChild(fsapp);
      expect(isConsoleVisible()).toBe(true);

      expect(getLocalClock('UTC', '24')).toMatch(/\d+:\d{2}/);
      expect(getLocalClock('UTC', '24')).toMatch(/\d+:\d{2}/);
    } finally {
      u1();
      u2();
    }
  });
});

describe('Wave 1: widgets.js caches Intl.DateTimeFormat and pauses when hidden or phone-page-open', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.innerHTML =
      '<div id="desktop-widgets-container">' +
      '<div id="widget-clock"><span id="w-clock-time">00:00<span id="w-clock-sec">:00</span></span><span id="w-clock-ampm"></span><span id="w-clock-date"></span><span id="w-clock-tz"></span></div>' +
      '<div id="widget-cpu"><span id="w-cpu-val">0%</span><div id="w-cpu-bar"></div></div>' +
      '</div>';
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({ enabled: true, clockFormat: '24', clockTimezone: 'UTC', widgets: { clock: true, cpu: true } })
    );
    state.latestStats = null;
  });

  afterEach(() => {
    document.body.className = '';
    vi.restoreAllMocks();
  });

  it('reuses cached Intl.DateTimeFormat instances across repeated clock ticks', () => {
    loadWidgetConfig();
    const OrigDTF = Intl.DateTimeFormat;
    let dtfCalls = 0;
    const SpyDTF = function (...args) {
      dtfCalls += 1;
      return new OrigDTF(...args);
    };
    SpyDTF.prototype = OrigDTF.prototype;
    SpyDTF.supportedLocalesOf = OrigDTF.supportedLocalesOf;
    vi.stubGlobal('Intl', { ...Intl, DateTimeFormat: SpyDTF });
    try {
      updateClock();
      const firstCalls = dtfCalls;
      updateClock();
      updateClock();
      updateClock();
      expect(dtfCalls).toBe(firstCalls);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('pauses clock and SSE widget updates while phone-page-open or hidden, and refreshes on resume', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    initWidgets();

    document.body.classList.add('phone-page-open');
    expect(widgetsObscured()).toBe(true);
    const secEl = document.getElementById('w-clock-sec');
    secEl.textContent = ':PAUSED';
    updateClock();
    expect(secEl.textContent).toBe(':PAUSED');

    const cpuVal = document.getElementById('w-cpu-val');
    cpuVal.textContent = 'OLD%';
    state.latestStats = { cpu: { util: 77 } };
    KibotoEventBus.emit('stats:updated', state.latestStats);
    expect(cpuVal.textContent).toBe('OLD%');

    document.body.classList.remove('phone-page-open');
    expect(widgetsObscured()).toBe(false);
    KibotoEventBus.emit('phone:home-visible');
    expect(secEl.textContent).not.toBe(':PAUSED');
    expect(cpuVal.textContent).toBe('77%');

    const hiddenSpy = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    expect(widgetsObscured()).toBe(true);
    cpuVal.textContent = 'HIDDEN%';
    state.latestStats = { cpu: { util: 88 } };
    KibotoEventBus.emit('stats:updated', state.latestStats);
    expect(cpuVal.textContent).toBe('HIDDEN%');

    hiddenSpy.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(cpuVal.textContent).toBe('88%');
  });
});

describe('Wave 1: phone-shell.js filters MutationObserver, batches followTopBar, and syncs data-shell on resize', () => {
  afterEach(() => {
    enablePhoneShell(false);
    document.body.className = '';
    document.documentElement.style.removeProperty('--phone-top-h');
    vi.restoreAllMocks();
  });

  it('ignores clock/widget mutations and only schedules on page/dialog/shell/drawer changes', () => {
    document.body.innerHTML =
      '<div id="desktop-widgets-container"><div id="w-cpu-bar"></div><span id="w-clock-sec"></span></div>' +
      '<div id="phone-shell"><button id="phone-back"></button></div>' +
      '<div id="management-modal-overlay"><div id="management-window"></div></div>' +
      '<div id="some-dialog" role="dialog" aria-modal="true"></div>';

    const cpuBar = document.getElementById('w-cpu-bar');
    const clockSec = document.getElementById('w-clock-sec');
    const backBtn = document.getElementById('phone-back');
    const overlay = document.getElementById('management-modal-overlay');
    const mgmt = document.getElementById('management-window');
    const dlg = document.getElementById('some-dialog');

    expect(
      isRelevantDomChange([
        { type: 'attributes', target: cpuBar, attributeName: 'style' },
        { type: 'childList', target: clockSec, addedNodes: [document.createTextNode(':12')], removedNodes: [] },
        { type: 'attributes', target: backBtn, attributeName: 'hidden' },
        { type: 'attributes', target: document.body, attributeName: 'class' },
      ])
    ).toBe(false);

    expect(isRelevantDomChange([{ type: 'attributes', target: mgmt, attributeName: 'style' }])).toBe(true);
    expect(isRelevantDomChange([{ type: 'attributes', target: overlay, attributeName: 'class' }])).toBe(true);
    expect(isRelevantDomChange([{ type: 'attributes', target: dlg, attributeName: 'aria-hidden' }])).toBe(true);
    expect(
      isRelevantDomChange([{ type: 'childList', target: document.body, addedNodes: [mgmt], removedNodes: [] }])
    ).toBe(true);

    document.body.classList.add('hwd-is-open');
    expect(isRelevantDomChange([{ type: 'attributes', target: document.body, attributeName: 'class' }])).toBe(true);
    document.body.classList.remove('hwd-is-open');

    const bar = document.createElement('header');
    bar.getBoundingClientRect = () => ({ bottom: 52.4 });
    let rafCb = null;
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      rafCb = cb;
      return 1;
    });
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
    followTopBar(bar);
    expect(document.documentElement.style.getPropertyValue('--phone-top-h')).toBe('');
    rafCb();
    expect(document.documentElement.style.getPropertyValue('--phone-top-h')).toBe('53px');
    followTopBar(null);
    expect(document.documentElement.style.getPropertyValue('--phone-top-h')).toBe('');
  });

  it('syncs data-shell on desktop<->tablet resize and emits phone:home-visible when closing page', async () => {
    document.documentElement.className = 'has-auth-session';
    document.body.innerHTML =
      '<header class="suite-navbar"></header><div id="desktop-widgets-container"></div>' +
      '<div id="management-window" style="display:block; z-index: 2000;"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ ok: true, items: [] });

    let mode = 'phone';
    const mm = mockMatchMedia((q) => {
      if (mode === 'phone') return q === '(max-width: 600px)' || q === TABLET_SHELL_QUERY;
      if (mode === 'tablet') return q === TABLET_SHELL_QUERY;
      return false;
    });
    const onHomeVisible = vi.fn();
    const unsub = KibotoEventBus.on('phone:home-visible', onHomeVisible);
    try {
      initPhoneShell();
      expect(document.documentElement.dataset.shell).toBe('phone');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(true);
      expect(document.body.classList.contains('phone-page-open')).toBe(true);

      document.getElementById('management-window').style.display = 'none';
      const homeTab = /** @type {HTMLElement | null} */ (document.querySelector('[data-phone-tab="home"]'));
      homeTab?.click();
      await vi.waitFor(() => expect(onHomeVisible).toHaveBeenCalled());

      // Transition phone -> tablet -> desktop via TABLET_SHELL_QUERY change listener
      mode = 'tablet';
      mm.fire('(max-width: 600px)', false);
      expect(document.documentElement.dataset.shell).toBe('tablet');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(false);

      mode = 'desktop';
      mm.fire(TABLET_SHELL_QUERY, false);
      expect(document.documentElement.dataset.shell).toBe('desktop');
    } finally {
      unsub();
      mm.restore();
    }
  });
});

describe('Wave 1: sw.js navigation preload timeout, event.waitUntil SWR, req.signal abort & prune concurrency', () => {
  function loadSw(overrides = {}) {
    const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
    const listeners = {};
    const self = {
      addEventListener(name, fn) {
        listeners[name] = fn;
      },
      skipWaiting: vi.fn(),
      clients: { claim: vi.fn() },
      navigator: { language: 'en' },
      location: { origin: 'http://x' },
      registration: { navigationPreload: { enable: vi.fn(() => Promise.resolve()) } },
      ...overrides,
    };
    const apiOut = new Function(
      'self',
      'caches',
      'fetch',
      `${src}; return { offlinePage, isImmutableStaticAsset, revalidates, maybeDropOldAssets, fromShellCache, navigateWithTimeout };`
    )(self, overrides.caches || globalThis.caches, overrides.fetch || globalThis.fetch);
    return { ...apiOut, self, listeners };
  }

  it('renders offlinePage with viewport-fit=cover, 100dvh, and safe-area padding', () => {
    const { offlinePage } = loadSw();
    const out = offlinePage('en');
    expect(out).toContain('viewport-fit=cover');
    expect(out).toContain('min-height:100dvh');
    expect(out).toContain('env(safe-area-inset-top,0px)');
  });

  it('caches /zi-sprite.svg with stale-while-revalidate and passes background refresh to event.waitUntil', async () => {
    const cachedHit = new Response('<svg/>', { status: 200 });
    const cache = {
      match: vi.fn(async () => cachedHit),
      put: vi.fn(async () => {}),
      keys: vi.fn(async () => []),
      delete: vi.fn(async () => true),
    };
    const fetchMock = vi.fn(async () => new Response('<svg>new</svg>', { status: 200 }));
    const { isImmutableStaticAsset, revalidates, fromShellCache } = loadSw({
      caches: { open: vi.fn(async () => cache) },
      fetch: fetchMock,
    });
    expect(isImmutableStaticAsset('/zi-sprite.svg')).toBe(true);
    expect(revalidates('/zi-sprite.svg')).toBe(true);

    const waitPromises = [];
    const res = await fromShellCache(
      { waitUntil: (p) => waitPromises.push(p) },
      new Request('http://x/zi-sprite.svg'),
      '/zi-sprite.svg'
    );
    expect(res).toBe(cachedHit);
    expect(waitPromises.length).toBe(1);
    await waitPromises[0];
    expect(cache.put).toHaveBeenCalledTimes(1);
  });

  it('debounces dropOldAssets and prevents concurrent cache.keys() scans via _pruneInFlight', async () => {
    const { maybeDropOldAssets } = loadSw();
    let releaseKeys;
    const cache = {
      keys: vi.fn(
        () =>
          new Promise((r) => {
            releaseKeys = () => r([]);
          })
      ),
      delete: vi.fn(async () => true),
    };
    const t0 = Date.now();
    for (let i = 0; i < 19; i++) {
      expect(await maybeDropOldAssets(cache, t0 + 1000)).toBe(false);
    }
    expect(cache.keys).not.toHaveBeenCalled();

    // 20th put starts prune; concurrent 21st put skips because _pruneInFlight is active
    const p1 = maybeDropOldAssets(cache, t0 + 1000);
    const p2 = maybeDropOldAssets(cache, t0 + 40000);
    expect(await p2).toBe(false);
    expect(cache.keys).toHaveBeenCalledTimes(1);
    releaseKeys();
    expect(await p1).toBe(true);
  });

  it('races hanging preloadResponse against timeout, links req.signal, and serves preload when fast', async () => {
    const preloadRes = new Response('preloaded', { status: 200 });
    const fetchMock = vi.fn();
    const { navigateWithTimeout, listeners, self } = loadSw({
      fetch: fetchMock,
      caches: {
        keys: vi.fn(async () => []),
        open: vi.fn(async () => ({ keys: vi.fn(async () => []), delete: vi.fn(async () => true) })),
        delete: vi.fn(async () => true),
      },
    });

    let actDone;
    listeners.activate({ waitUntil: (p) => (actDone = p) });
    await actDone;
    expect(self.registration.navigationPreload.enable).toHaveBeenCalledTimes(1);

    const req = new Request('http://x/', { headers: { 'accept-language': 'en' } });
    const r1 = await navigateWithTimeout({ preloadResponse: Promise.resolve(preloadRes) }, req, 50);
    expect(r1).toBe(preloadRes);
    expect(fetchMock).not.toHaveBeenCalled();

    // Hanging preloadResponse times out cleanly into offlinePage
    const neverPreload = new Promise(() => {});
    const rPreloadTimeout = await navigateWithTimeout({ preloadResponse: neverPreload }, req, 20);
    expect(await rPreloadTimeout.text()).toContain('Kiboto is not reachable');

    // Aborting req.signal aborts the downstream fetch signal
    const reqCtrl = new AbortController();
    let seenAborted = false;
    fetchMock.mockImplementationOnce(
      (_r, opts) =>
        new Promise((_res, rej) => {
          opts.signal.addEventListener('abort', () => {
            seenAborted = true;
            rej(new DOMException('aborted', 'AbortError'));
          });
          queueMicrotask(() => reqCtrl.abort());
        })
    );
    const reqWithSig = new Request('http://x/', { signal: reqCtrl.signal, headers: { 'accept-language': 'en' } });
    const rAborted = await navigateWithTimeout({ preloadResponse: Promise.resolve(null) }, reqWithSig, 5000);
    expect(seenAborted).toBe(true);
    expect(await rAborted.text()).toContain('Kiboto is not reachable');
  });
});

describe('Wave 1: connection.js visibility pause, bounded backoff, 4s timeout & stale probe abort', () => {
  beforeEach(() => {
    reportOnline();
  });

  afterEach(() => {
    reportOnline();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('uses 3s -> 5s -> 10s -> 15s backoff, aborts at 4s, pauses when hidden, and resumes when visible', async () => {
    vi.useFakeTimers();
    expect(PROBE_BACKOFF_MS).toEqual([3000, 5000, 10000, 15000]);
    expect(PROBE_TIMEOUT_MS).toBe(4000);

    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockRejectedValueOnce(new TypeError('offline 1'))
      .mockImplementationOnce(
        (_u, opts) =>
          new Promise((_res, rej) => {
            opts.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
          })
      )
      .mockResolvedValueOnce(new Response('ok', { status: 200 }));

    reportOffline();
    expect(isOffline()).toBe(true);

    await vi.advanceTimersByTimeAsync(2999);
    expect(fetchSpy).toHaveBeenCalledTimes(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(4000);

    const hiddenSpy = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(30000);
    expect(fetchSpy).toHaveBeenCalledTimes(2);

    hiddenSpy.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledTimes(3);
      expect(isOffline()).toBe(false);
    });
  });

  it('aborts stale in-flight probe on hidden, Retry click, online event, and reportOnline', async () => {
    vi.useFakeTimers();
    const signals = [];
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockImplementationOnce((_u, opts) => {
        signals.push(opts.signal);
        return new Promise((_res, rej) => {
          opts.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
        });
      })
      .mockImplementationOnce((_u, opts) => {
        signals.push(opts.signal);
        return new Promise((_res, rej) => {
          opts.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
        });
      })
      .mockResolvedValueOnce(new Response('ok', { status: 200 }));

    reportOffline();
    // Kick off first probe at 3000ms (stays in flight)
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(signals[0].aborted).toBe(false);

    // Hiding tab aborts in-flight probe immediately
    const hiddenSpy = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(signals[0].aborted).toBe(true);

    // Returning to visible starts fresh probe (stays in flight)
    hiddenSpy.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(signals[1].aborted).toBe(false);

    // Clicking Retry aborts stale probe #2 and starts fresh probe #3 which succeeds
    const retryBtn = /** @type {HTMLButtonElement} */ (document.querySelector('.kb-offline-retry'));
    retryBtn.click();
    expect(signals[1].aborted).toBe(true);
    await vi.waitFor(() => expect(isOffline()).toBe(false));
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });
});

describe('Wave 1: auth.js & sso.js skip SSO on signed-in refresh and retry after transient failure', () => {
  afterEach(() => {
    auth.clearToken();
    vi.restoreAllMocks();
  });

  it('skips /api/auth/oidc/config when signed in, retries after transient failure on auth:required', async () => {
    vi.resetModules();
    document.body.innerHTML =
      '<div id="login-overlay"><button id="login-sso-btn" hidden></button><div id="login-users-chooser"></div><form id="login-step-credentials"><input id="login-username"><input id="login-password"><button id="login-btn"></button></form></div>';
    const { auth: freshAuth } = await import('../api.js');
    const { KibotoEventBus: freshBus } = await import('../event-bus.js');
    const { initAuth } = await import('../components/auth.js');

    freshAuth.setToken('session-ok');
    let oidcAttempts = 0;
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((url) => {
      if (String(url).includes('/api/auth/oidc/config')) {
        oidcAttempts += 1;
        if (oidcAttempts === 1) return Promise.resolve(new Response('err', { status: 503 }));
        return Promise.resolve(new Response(JSON.stringify({ enabled: true, label: 'SSO' }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ username: 'alex', role_id: 'admin' }), { status: 200 }));
    });

    initAuth();
    await new Promise((r) => setTimeout(r, 20));
    expect(oidcAttempts).toBe(0);

    // First auth:required hits 503 -> resets _ssoLoaded
    freshBus.emit('auth:required');
    await vi.waitFor(() => expect(oidcAttempts).toBe(1));
    await new Promise((r) => setTimeout(r, 10));
    expect(document.getElementById('login-sso-btn')?.hidden).toBe(true);

    // Second auth:required retries and reveals SSO button
    freshBus.emit('auth:required');
    await vi.waitFor(() => expect(oidcAttempts).toBe(2));
    await vi.waitFor(() => expect(document.getElementById('login-sso-btn')?.hidden).toBe(false));
    expect(fetchSpy).toHaveBeenCalled();
    freshAuth.clearToken();
  });
});

describe('Wave 1: main.js runtime phone & desktop boot, SSE fallback, onerror cleanup & security badge dedup', () => {
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    history.replaceState(null, '', '/');
  });

  it('boots cleanly on phone without desktop fetches, deduplicates SSE/tick and security badge, and clears fallback on SSE error', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    const sseInstances = [];
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.close = vi.fn();
        sseInstances.push(this);
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);

    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML =
      '<header class="suite-navbar"><button id="topbar-security-pill" class="hidden"><span id="topbar-security-count"></span></button></header>' +
      '<div id="desktop-widgets-container"></div>' +
      '<div id="login-overlay"><input id="login-username"><input id="login-password"><button id="login-btn"></button></div>';

    const fetched = [];
    vi.spyOn(window, 'fetch').mockImplementation((url) => {
      const u = String(url);
      fetched.push(u);
      if (u.includes('/api/security-hub/badge')) {
        return Promise.resolve(
          new Response(JSON.stringify({ attention_count: 2, status: 'attention' }), { status: 200 })
        );
      }
      if (u.includes('/api/auth/me')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ username: 'admin', role_id: 'admin', is_admin: true, scopes: ['system:config'] }),
            { status: 200 }
          )
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    });

    try {
      const { auth: freshAuth } = await import('../api.js');
      const { KibotoEventBus: freshBus } = await import('../event-bus.js');
      const { setCurrentUser } = await import('../components/session.js');
      freshAuth.setToken('tok-phone');
      setCurrentUser({ username: 'admin', role_id: 'admin', is_admin: true, scopes: ['system:config'] });

      const mainMod = await import('../main.js');
      document.dispatchEvent(new Event('DOMContentLoaded'));
      await vi.advanceTimersByTimeAsync(50);

      expect(sseInstances.length).toBeGreaterThanOrEqual(1);
      expect(fetched.some((u) => u.includes('/api/stats'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/lcd_status'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/layout'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/wallpapers'))).toBe(false);

      freshBus.emit('session:user', { username: 'admin', role_id: 'admin', is_admin: true, scopes: ['system:config'] });
      await vi.advanceTimersByTimeAsync(20);
      expect(fetched.filter((u) => u.includes('/api/security-hub/badge')).length).toBe(1);

      freshBus.emit('security:badge-refresh');
      await vi.advanceTimersByTimeAsync(20);
      expect(fetched.filter((u) => u.includes('/api/security-hub/badge')).length).toBe(2);

      // SSE frame cancels fallback tick
      sseInstances[sseInstances.length - 1].onmessage?.({ data: JSON.stringify({ cpu: { util: 12 } }) });
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetched.some((u) => u.includes('/api/stats'))).toBe(false);

      // SSE onerror clears fallback timer and switches to polling cleanly without double tick at 1500ms
      freshBus.emit('auth:unlocked');
      const statsCountBefore = fetched.filter((u) => u.includes('/api/stats')).length;
      sseInstances[sseInstances.length - 1].onerror?.();
      await vi.advanceTimersByTimeAsync(1600);
      expect(fetched.filter((u) => u.includes('/api/stats')).length).toBe(statsCountBefore + 1);

      // auth:login chains openRoute after loadRestOfLanguage
      history.replaceState(null, '', '#/apps');
      const openApps = vi.fn();
      window.openContainersManager = openApps;
      freshBus.emit('auth:login');
      await vi.advanceTimersByTimeAsync(50);
      expect(openApps).toHaveBeenCalled();

      mainMod.stopSSE();
      freshAuth.clearToken();
    } finally {
      delete window.openContainersManager;
      mm.restore();
    }
  });

  it('boots cleanly on desktop (!phoneBoot) with desktop layout, LCD status, and wallpapers', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    const mm = mockMatchMedia(() => false);
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.close = vi.fn();
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);

    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML =
      '<header class="suite-navbar"><button id="topbar-security-pill" class="hidden"><span id="topbar-security-count"></span></button></header>' +
      '<div id="desktop-widgets-container"></div>' +
      '<div id="login-overlay"><input id="login-username"><input id="login-password"><button id="login-btn"></button></div>';

    const fetched = [];
    vi.spyOn(window, 'fetch').mockImplementation((url) => {
      fetched.push(String(url));
      return Promise.resolve(new Response(JSON.stringify({ ok: true, files: [] }), { status: 200 }));
    });

    try {
      const { auth: freshAuth } = await import('../api.js');
      const { setCurrentUser } = await import('../components/session.js');
      const mainMod = await import('../main.js');
      freshAuth.setToken('tok-desktop');
      setCurrentUser({
        username: 'admin',
        role_id: 'admin',
        is_admin: true,
        scopes: ['system:config', 'hardware:read'],
      });
      document.dispatchEvent(new Event('DOMContentLoaded'));
      // Boot reaches the SSE fallback only after lazy imports resolve on real I/O, which a cold
      // CI shard can take seconds to do. vi.waitFor waits in real time and advances the fake
      // timers on every check, so the 1500 ms fallback fires whenever boot gets there.
      const seen = (part) => fetched.some((u) => u.includes(part));
      await vi.waitFor(
        () => {
          if (!seen('/api/stats')) throw new Error('SSE fallback has not polled /api/stats yet');
        },
        { timeout: 15000, interval: 100 }
      );

      expect(seen('/api/layout')).toBe(true);
      expect(seen('/api/lcd_status')).toBe(true);
      expect(seen('/api/wallpapers')).toBe(true);
      // No SSE message arrived -> 1500ms fallback tick fired
      expect(seen('/api/stats')).toBe(true);

      mainMod.stopSSE();
      freshAuth.clearToken();
    } finally {
      mm.restore();
    }
  });
});
