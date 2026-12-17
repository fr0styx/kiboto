import fs from 'node:fs';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { api, auth } from '../api.js';
import { state } from '../state.js';
import { loadWallpapers, setWallpaper, applyWallpaperChoice } from '../components/wallpapers.js';
import { noteHidden, drawKept, readHints } from '../boot-hints.js';
import { TABLET_QUERY, SHORT_TOUCH_QUERY, isTablet, ensureTabletStyles } from '../device.js';
import { initRouter } from '../router.js';
import { applyStats, isConsoleVisible, getLocalClock } from '../components/dashboard.js';
import { initWidgets, loadWidgetConfig, updateClock, widgetsObscured } from '../components/widgets.js';
import { isRelevantDomChange, followTopBar, initPhoneShell, enablePhoneShell } from '../components/phone-shell.js';
import { PROBE_BACKOFF_MS, PROBE_TIMEOUT_MS, isOffline, reportOffline, reportOnline } from '../connection.js';

function mockMatchMedia(matcher) {
  const orig = window.matchMedia;
  const listeners = new Map();
  window.matchMedia = vi.fn((query) => {
    const mql = {
      matches: Boolean(matcher(query)),
      media: query,
      addEventListener: vi.fn((ev, cb) => {
        if (ev === 'change') listeners.set(query, cb);
      }),
      removeEventListener: vi.fn(),
    };
    return mql;
  });
  return {
    listeners,
    restore() {
      window.matchMedia = orig;
    },
  };
}

describe('Wave 1: index.html pre-boot shell detection & zero hidden wallpaper preload', () => {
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
    vi.restoreAllMocks();
  });

  it('hides desktop icons, dock, and getting-started card under html.phone-preboot', () => {
    expect(html).toContain('html.phone-preboot #desktop-icons-container');
    expect(html).toContain('html.phone-preboot #os-dock-container');
    expect(html).toContain('html.phone-preboot .getting-started-card');
  });

  it('sets data-shell=phone, adds phone-preboot, and skips widget & wallpaper preload on phone', () => {
    localStorage.setItem('kiboto_signed_in', '1');
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ position: 'pos-top-left' }));
    localStorage.setItem('kiboto_active_wallpaper_url', '/api/wallpapers/download/hero.jpg');
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('phone');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(true);
      expect(document.getElementById('kiboto-widgets-early-style')).toBeNull();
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

  it('sets data-shell=tablet and keeps early styles on tablet viewports', () => {
    localStorage.setItem('kiboto_signed_in', '1');
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ position: 'pos-top-right' }));
    localStorage.setItem('kiboto_active_wallpaper_url', '/api/wallpapers/download/hero.jpg');
    const mm = mockMatchMedia((q) => q === '(max-width: 1024px)');
    try {
      new Function(headScript)();
      expect(document.documentElement.dataset.shell).toBe('tablet');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(false);
      expect(document.getElementById('kiboto-widgets-early-style')).not.toBeNull();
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

describe('Wave 1: wallpapers.js skips fetches and hidden paints on phone unless forced', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    document.body.style.removeProperty('background-image');
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('skips GET /api/wallpapers and body background paint on phone, but honors { force: true }', async () => {
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ files: ['lake.jpg'], active: 'lake.jpg' });
    try {
      expect(await loadWallpapers()).toBeNull();
      expect(getSpy).not.toHaveBeenCalled();

      setWallpaper('/api/wallpapers/download/lake.jpg', 'lake.jpg');
      expect(document.body.style.getPropertyValue('background-image')).toBe('');

      await loadWallpapers({ force: true });
      expect(getSpy).toHaveBeenCalledWith('/api/wallpapers');
      expect(document.body.style.getPropertyValue('background-image')).toBe('');

      applyWallpaperChoice({ files: ['lake.jpg'], active: 'lake.jpg' }, { force: true });
      await vi.waitFor(() => {
        expect(document.body.style.getPropertyValue('background-image')).toContain('lake.jpg');
      });
      setWallpaper(null, null, { force: true });
      expect(document.body.style.getPropertyValue('background-image')).toBe('');
    } finally {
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

describe('Wave 1: device.js splits tablet-only CSS out of phone load path', () => {
  it('identifies tablets (769-1024px) separately from phones and sideways phones', async () => {
    expect(TABLET_QUERY).toBe('(min-width: 769px) and (max-width: 1024px)');

    const mmTablet = mockMatchMedia((q) => q === TABLET_QUERY);
    try {
      expect(isTablet()).toBe(true);
    } finally {
      mmTablet.restore();
    }

    const mmLandscapePhone = mockMatchMedia((q) => q === TABLET_QUERY || q === SHORT_TOUCH_QUERY);
    const origScreen = window.screen;
    Object.defineProperty(window, 'screen', { configurable: true, value: { width: 844, height: 390 } });
    try {
      expect(isTablet()).toBe(false);
    } finally {
      Object.defineProperty(window, 'screen', { configurable: true, value: origScreen });
      mmLandscapePhone.restore();
    }

    await expect(ensureTabletStyles()).resolves.toBe(true);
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

describe('Wave 1: dashboard.js skips hidden LCD DOM mutations on phone & caches clock formatter', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.innerHTML =
      '<div id="console-modal-overlay" style="display: none;"><div id="console-window">' +
      '<span id="nasName">INIT</span><span id="clock">00:00</span><span id="cpuTemp">0</span><span id="memPct">0</span><span id="storagePct">0%</span>' +
      '</div></div>';
    state.latestStats = null;
  });

  afterEach(() => {
    document.body.className = '';
    vi.restoreAllMocks();
  });

  it('skips hidden console mutations on phone-shell while keeping stats:updated and stats_tick', async () => {
    document.body.classList.add('phone-shell');
    expect(isConsoleVisible()).toBe(false);

    const onUpdated = vi.fn();
    const onTick = vi.fn();
    const u1 = KibotoEventBus.on('stats:updated', onUpdated);
    const u2 = KibotoEventBus.on('stats_tick', onTick);
    try {
      applyStats({
        name: 'MyBox',
        cpu: { util: 33, temp: 52 },
        mem: { pct: 48 },
        storage: { pct: 60, used: '6 TB', total: '10 TB' },
      });
      await vi.waitFor(() => {
        expect(onUpdated).toHaveBeenCalledTimes(1);
        expect(onTick).toHaveBeenCalledTimes(1);
      });
      expect(document.getElementById('nasName')?.textContent).toBe('INIT');
      expect(document.getElementById('cpuTemp')?.textContent).toBe('0');

      const overlay = document.getElementById('console-modal-overlay');
      overlay.classList.add('open');
      overlay.style.removeProperty('display');
      expect(isConsoleVisible()).toBe(true);

      applyStats({
        name: 'MyBox',
        cpu: { util: 45, temp: 57 },
        mem: { pct: 55 },
        storage: { pct: 61, used: '6.1 TB', total: '10 TB' },
      });
      expect(document.getElementById('nasName')?.textContent).toBe('MyBox');
      expect(document.getElementById('cpuTemp')?.textContent).toBe('57');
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

describe('Wave 1: phone-shell.js filters MutationObserver records and batches followTopBar', () => {
  afterEach(() => {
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
});

describe('Wave 1: sw.js navigation preload, 6s timeout, sprite SWR, debounced pruning & safe-area offline page', () => {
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
      `${src}; return { offlinePage, isImmutableStaticAsset, revalidates, maybeDropOldAssets, navigateWithTimeout };`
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

  it('caches /zi-sprite.svg with stale-while-revalidate', () => {
    const { isImmutableStaticAsset, revalidates } = loadSw();
    expect(isImmutableStaticAsset('/zi-sprite.svg')).toBe(true);
    expect(revalidates('/zi-sprite.svg')).toBe(true);
  });

  it('debounces dropOldAssets to at most once per 30s or every 20 puts', async () => {
    const { maybeDropOldAssets } = loadSw();
    const cache = { keys: vi.fn(async () => []), delete: vi.fn(async () => true) };
    const t0 = Date.now();
    for (let i = 0; i < 19; i++) {
      expect(await maybeDropOldAssets(cache, t0 + 1000)).toBe(false);
    }
    expect(cache.keys).not.toHaveBeenCalled();
    expect(await maybeDropOldAssets(cache, t0 + 1000)).toBe(true);
    expect(cache.keys).toHaveBeenCalledTimes(1);
    expect(await maybeDropOldAssets(cache, t0 + 5000)).toBe(false);
    expect(await maybeDropOldAssets(cache, t0 + 32000)).toBe(true);
    expect(cache.keys).toHaveBeenCalledTimes(2);
  });

  it('uses navigationPreload response when available and aborts slow navigations at timeout', async () => {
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

    fetchMock.mockImplementation(
      (_r, opts) =>
        new Promise((_res, rej) => {
          opts.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
        })
    );
    const r2 = await navigateWithTimeout({ preloadResponse: Promise.resolve(null) }, req, 20);
    expect(await r2.text()).toContain('Kiboto is not reachable');
  });
});

describe('Wave 1: connection.js visibility pause, bounded backoff, and 4s abort timeout', () => {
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
});

describe('Wave 1: main.js boot architecture invariants', () => {
  it('gates desktop-only inits on phone, defers widgets/dashboard clicks on unauth, and deduplicates SSE/tick and security badge', () => {
    const src = fs.readFileSync('frontend/src/main.js', 'utf8');
    expect(src).toContain('const phoneBoot = isPhone();');
    expect(src).toContain("if (!phoneBoot) import('./components/getting-started.js')");
    expect(src).toContain('if (!phoneBoot) {\n    initDesktopContextMenu();');
    expect(src).toContain('function startTelemetry()');
    expect(src).toContain('if (!_sseGotFrame && (auth.hasToken() || state.isLcdDirect)) tick();');
    expect(src).toContain('initRouter(textsReady);');
    expect(src).toContain('SEC_BADGE_COOLDOWN_MS');
    expect(src).toContain('ensureDashboardClicks();');
    expect(src).toContain('ensureWidgets();');
  });
});

describe('Wave 1: connection.js retry button & online event + device.js tablet resize listener', () => {
  afterEach(() => {
    reportOnline();
    vi.restoreAllMocks();
  });

  it('probes immediately on Retry click and window online event', async () => {
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response('ok', { status: 200 }));

    reportOffline();
    const retryBtn = document.querySelector('.kb-offline-retry');
    expect(retryBtn).not.toBeNull();
    /** @type {HTMLButtonElement} */ (retryBtn).click();
    await vi.waitFor(() => expect(isOffline()).toBe(false));
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    reportOffline();
    window.dispatchEvent(new Event('online'));
    await vi.waitFor(() => expect(isOffline()).toBe(false));
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('syncs data-shell and phone-preboot in initPhoneShell and emits phone:home-visible when closing page', async () => {
    document.documentElement.className = 'has-auth-session';
    document.body.innerHTML =
      '<header class="suite-navbar"></header><div id="desktop-widgets-container"></div>' +
      '<div id="management-window" style="display:block; z-index: 2000;"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ ok: true, items: [] });
    const mm = mockMatchMedia((q) => q === '(max-width: 600px)');
    const onHomeVisible = vi.fn();
    const unsub = KibotoEventBus.on('phone:home-visible', onHomeVisible);
    try {
      initPhoneShell();
      expect(document.documentElement.dataset.shell).toBe('phone');
      expect(document.documentElement.classList.contains('phone-preboot')).toBe(true);
      expect(document.body.classList.contains('phone-page-open')).toBe(true);

      // Hide the open page and tap Home tab -> transitions to home & emits phone:home-visible
      document.getElementById('management-window').style.display = 'none';
      const homeTab = /** @type {HTMLElement | null} */ (document.querySelector('[data-phone-tab="home"]'));
      homeTab?.click();
      await vi.waitFor(() => expect(onHomeVisible).toHaveBeenCalled());
    } finally {
      unsub();
      enablePhoneShell(false);
      mm.restore();
    }
  });
});

describe('Wave 1: auth.js skips SSO fetch on signed-in refresh and loads on auth:required', () => {
  afterEach(() => {
    auth.clearToken();
    vi.restoreAllMocks();
  });

  it('does not request /api/auth/oidc/config when already signed in, then loads when auth:required fires', async () => {
    vi.resetModules();
    document.body.innerHTML =
      '<div id="login-overlay"><button id="login-sso-btn" hidden></button><div id="login-users-chooser"></div><form id="login-step-credentials"><input id="login-username"><input id="login-password"><button id="login-btn"></button></form></div>';
    const { auth: freshAuth } = await import('../api.js');
    const { KibotoEventBus: freshBus } = await import('../event-bus.js');
    const { initAuth } = await import('../components/auth.js');

    freshAuth.setToken('session-ok');
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((url) => {
      if (String(url).includes('/api/auth/oidc/config')) {
        return Promise.resolve(new Response(JSON.stringify({ enabled: true, label: 'SSO' }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ username: 'alex', role_id: 'admin' }), { status: 200 }));
    });

    initAuth();
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes('/api/auth/oidc/config'))).toBe(false);

    freshBus.emit('auth:required');
    await vi.waitFor(() => {
      expect(fetchSpy.mock.calls.some(([u]) => String(u).includes('/api/auth/oidc/config'))).toBe(true);
    });
    freshAuth.clearToken();
  });
});

describe('Wave 1: main.js runtime phone boot, SSE-first fallback & security badge deduplication', () => {
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('boots cleanly on phone without desktop fetches, deduplicates SSE/tick and security badge', async () => {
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

      // SSE started without immediate /api/stats tick
      expect(sseInstances.length).toBeGreaterThanOrEqual(1);
      expect(fetched.some((u) => u.includes('/api/stats'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/lcd_status'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/dashboard_layout'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/wallpapers'))).toBe(false);

      // Security badge deduplicated across boot + session:user within cooldown
      freshBus.emit('session:user', { username: 'admin', role_id: 'admin', is_admin: true, scopes: ['system:config'] });
      await vi.advanceTimersByTimeAsync(20);
      const badgeCallsBefore = fetched.filter((u) => u.includes('/api/security-hub/badge')).length;
      expect(badgeCallsBefore).toBe(1);

      // Explicit security:badge-refresh bypasses cooldown
      freshBus.emit('security:badge-refresh');
      await vi.advanceTimersByTimeAsync(20);
      expect(fetched.filter((u) => u.includes('/api/security-hub/badge')).length).toBe(2);

      // Delivering an SSE frame cancels the 1500ms fallback tick
      sseInstances[sseInstances.length - 1].onmessage?.({ data: JSON.stringify({ cpu: { util: 12 } }) });
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetched.some((u) => u.includes('/api/stats'))).toBe(false);

      // auth:unlocked restarts telemetry; if no SSE frame arrives within 1500ms, fallback tick fires!
      freshBus.emit('auth:unlocked');
      await vi.advanceTimersByTimeAsync(1550);
      expect(fetched.some((u) => u.includes('/api/stats'))).toBe(true);

      // auth:login also re-enters cleanly on phone without LCD/wallpaper fetches
      freshBus.emit('auth:login');
      await vi.advanceTimersByTimeAsync(50);
      expect(fetched.some((u) => u.includes('/api/lcd_status'))).toBe(false);
      expect(fetched.some((u) => u.includes('/api/wallpapers'))).toBe(false);

      mainMod.stopSSE();
      freshAuth.clearToken();
    } finally {
      mm.restore();
    }
  });
});
