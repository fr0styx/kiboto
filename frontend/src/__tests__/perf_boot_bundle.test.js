import fs from 'node:fs';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showConfirmToast: vi.fn(), showToast: vi.fn() }));

import { showConfirmToast } from '../toast.js';
import { BUILD_FALLBACK_MS, noteServerBuild, watchServerBuild, _resetStaleBuildForTesting } from '../stale-build.js';
import { api } from '../api.js';
import { initWallpapers } from '../components/wallpapers.js';

describe('Perf Batch 1: boot waterfall, X-Kiboto-Build seeding, wallpapers & SW cache', () => {
  beforeEach(() => {
    _resetStaleBuildForTesting();
    showConfirmToast.mockClear();
    localStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('seeds _loadedBuild from X-Kiboto-Build on API calls and skips the boot /api/health request', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json', 'X-Kiboto-Build': 'abc123456789' },
      })
    );

    const fakeWin = new EventTarget();
    Object.assign(fakeWin, {
      setInterval: () => 0,
      setTimeout: window.setTimeout.bind(window),
      location: { reload: vi.fn() },
    });
    watchServerBuild(/** @type {any} */ (fakeWin), document);
    expect(fetchSpy).not.toHaveBeenCalled();

    // Any normal API call carrying X-Kiboto-Build seeds _loadedBuild
    await api.get('/api/test-ping', { cache: false });
    fetchSpy.mockClear();

    // Even after BUILD_FALLBACK_MS elapses, /api/health is NOT fetched because build is already seeded
    await vi.advanceTimersByTimeAsync(BUILD_FALLBACK_MS + 100);
    expect(fetchSpy).not.toHaveBeenCalled();

    // A later response with a different build immediately offers a reload once
    expect(noteServerBuild('def987654321', fakeWin)).toBe(true);
    expect(noteServerBuild('def987654321', fakeWin)).toBe(false);
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
  });

  it('falls back to /api/health after BUILD_FALLBACK_MS when no X-Kiboto-Build header arrives', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValue(new Response(JSON.stringify({ build: 'fallback1234' }), { status: 200 }));
    const fakeWin = new EventTarget();
    Object.assign(fakeWin, {
      setInterval: () => 0,
      setTimeout: window.setTimeout.bind(window),
      location: { reload: vi.fn() },
    });

    watchServerBuild(/** @type {any} */ (fakeWin), document);
    expect(fetchSpy).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(BUILD_FALLBACK_MS);
    expect(fetchSpy).toHaveBeenCalledWith('/api/health', { cache: 'no-store' });
  });

  it('initWallpapers does not trigger /api/wallpapers when signed out', () => {
    const getSpy = vi.spyOn(api, 'get');
    initWallpapers();
    expect(getSpy).not.toHaveBeenCalled();
  });

  it('index.html preloads wallpaper with fetchpriority=low instead of high', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    expect(html).toContain("lWp.setAttribute('fetchpriority', 'low')");
    expect(html).not.toContain("lWp.setAttribute('fetchpriority', 'high')");
  });

  it('compress-assets lowers MIN_BYTES to 256, includes .wasm, and vite.config optimizes boot chunks & sw.js', async () => {
    const comp = fs.readFileSync('frontend/scripts/compress-assets.mjs', 'utf8');
    expect(comp).toContain('const MIN_BYTES = 256;');
    expect(comp).toContain("'.wasm'");
    const viteCfg = fs.readFileSync('vite.config.mjs', 'utf8');
    expect(viteCfg).toContain('BOOT_CORE_MODULES');
    expect(viteCfg).toContain("return 'boot-core';");
    expect(viteCfg).toContain('modulePreload: { polyfill: false }');
    expect(viteCfg).not.toContain("'role-names.js'");
    const { minifySwSource } = await import('../../../vite.config.mjs');
    const swRaw = fs.readFileSync('frontend/public/sw.js', 'utf8');
    const swMin = minifySwSource(swRaw);
    expect(swMin.length).toBeLessThan(swRaw.length * 0.7);
    expect(() => new Function('self', 'caches', 'fetch', swMin)).not.toThrow();
  });

  it('defers direct-mode, phone, and light-theme stylesheets out of eager main CSS', () => {
    const tokensCss = fs.readFileSync('frontend/src/styles/00-tokens.css', 'utf8');
    expect(tokensCss).not.toContain('lcd-direct.css');
    expect(tokensCss).not.toContain('vm-console-direct.css');
    const styleCss = fs.readFileSync('frontend/src/style.css', 'utf8');
    expect(styleCss).not.toContain('56-phone.css');
    expect(styleCss).not.toContain('57-light-surfaces.css');
    expect(styleCss).not.toContain('58-light-palette.css');
    const respLazy = fs.readFileSync('frontend/src/styles/responsive-lazy.css', 'utf8');
    expect(respLazy).toContain("@import './56-phone.css';");
    const lightLazy = fs.readFileSync('frontend/src/styles/light-lazy.css', 'utf8');
    expect(lightLazy).toContain("@import './57-light-surfaces.css';");
    expect(lightLazy).toContain("@import './58-light-palette.css';");
    const indexHtml = fs.readFileSync('frontend/index.html', 'utf8');
    expect(indexHtml).toContain('html.phone-preboot #desktop-widgets-container,');
    expect(indexHtml).toContain('sheet(files.responsive)');
    expect(indexHtml).toContain('sheet(files.lcd)');
    expect(indexHtml).toContain('sheet(files.vmConsole)');
  });

  it('withCollectionAssets emits responsive/lcd/vmConsole and places main-*.css before preboot script', async () => {
    const { withCollectionAssets, withMainStylesheetBeforePreboot } = await import('../../../vite.config.mjs');
    const { collections } = await import('../components/look-collections.js');
    const bundle = {
      'assets/collections-lazy-aaa.css': {},
      'assets/light-lazy-bbb.css': {},
      'assets/responsive-lazy-ccc.css': {},
      'assets/lcd-direct-ddd.css': {},
      'assets/vm-console-direct-eee.css': {},
      'assets/clear-tiles-fff.svg': {},
      'assets/clear-marks-ggg.svg': {},
      'assets/phone-shell-alerts-zzz.js': { name: 'phone-shell-alerts' },
      'assets/phone-shell-hhh.js': { name: 'phone-shell' },
      ...Object.fromEntries(collections.map(({ id }) => [`assets/${id}-111.css`, {}])),
    };
    const injected = withCollectionAssets('<script>var f = /* @kb-collection-files */ null;</script>', bundle);
    expect(injected).toContain('"responsive":"/assets/responsive-lazy-ccc.css"');
    expect(injected).toContain('"lcd":"/assets/lcd-direct-ddd.css"');
    expect(injected).toContain('"vmConsole":"/assets/vm-console-direct-eee.css"');
    expect(injected).toContain('"phoneShell":"/assets/phone-shell-hhh.js"');
    expect(injected).not.toContain('phone-shell-alerts-zzz.js');

    const sample =
      '<head><style>body{}</style>\n<script>preboot()</script>\n<link rel="stylesheet" crossorigin href="/assets/main-xyz.css"></head>';
    const ordered = withMainStylesheetBeforePreboot(sample);
    expect(ordered.indexOf('/assets/main-xyz.css')).toBeGreaterThan(ordered.indexOf('</style>'));
    expect(ordered.indexOf('/assets/main-xyz.css')).toBeLessThan(ordered.indexOf('<script>preboot()'));
  });

  it('sw.js precaches /zi-sprite.svg and caches /wallpapers/* with a 6-entry LRU cap', async () => {
    const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
    const store = new Map();
    const cache = {
      match: vi.fn(async (req) => store.get(typeof req === 'string' ? req : req.url)),
      put: vi.fn(async (req, res) => {
        const k = typeof req === 'string' ? req : req.url;
        store.delete(k);
        store.set(k, res);
      }),
      delete: vi.fn(async (req) => store.delete(typeof req === 'string' ? req : req.url)),
      keys: vi.fn(async () => [...store.keys()].map((u) => new Request(u))),
    };
    const fetchMock = vi.fn(async (req) => new Response('img:' + req.url, { status: 200 }));
    const self = { addEventListener() {}, skipWaiting() {}, clients: { claim() {} }, location: { origin: 'http://x' } };
    const sw = new Function(
      'self',
      'caches',
      'fetch',
      `${src}; return { SHELL_PRECACHE, WALLPAPERS_KEPT, isBundledWallpaper, fromWallpaperCache };`
    )(self, { open: vi.fn(async () => cache) }, fetchMock);

    expect(sw.SHELL_PRECACHE).toContain('/zi-sprite.svg');
    expect(sw.WALLPAPERS_KEPT).toBe(6);
    expect(sw.isBundledWallpaper('/wallpapers/scenic-alpine.webp')).toBe(true);
    expect(sw.isBundledWallpaper('/api/wallpapers')).toBe(false);

    for (let i = 1; i <= 8; i++) {
      await sw.fromWallpaperCache(new Request(`http://x/wallpapers/wp-${i}.webp`));
    }
    expect(store.size).toBe(6);
    expect(store.has('http://x/wallpapers/wp-1.webp')).toBe(false);
    expect(store.has('http://x/wallpapers/wp-2.webp')).toBe(false);
    expect(store.has('http://x/wallpapers/wp-8.webp')).toBe(true);

    // Cache hit avoids network fetch
    fetchMock.mockClear();
    const hit = await sw.fromWallpaperCache(new Request('http://x/wallpapers/wp-8.webp'));
    expect(await hit.text()).toBe('img:http://x/wallpapers/wp-8.webp');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('Wave 2 NBR: Boot JS & HTML slimming lazy loaders', () => {
  it('keeps phone-shell, modals, folder-browser, spotlight, toast, DOMPurify and error-text out of static boot graph', () => {
    const mainJs = fs.readFileSync('frontend/src/main.js', 'utf8');
    expect(mainJs).not.toContain("from './components/phone-shell.js'");
    expect(mainJs).not.toContain("import './modals.js'");
    expect(mainJs).not.toContain("import './folder-browser.js'");
    expect(mainJs).not.toContain("from './toast.js'");
    expect(mainJs).not.toContain("from './dialog-chrome.js'");
    expect(mainJs).toContain("import('./components/phone-shell.js')");
    expect(mainJs).toContain("import('./dialog-chrome.js')");

    const utilsJs = fs.readFileSync('frontend/src/utils.js', 'utf8');
    expect(utilsJs).not.toContain('dompurify');

    const indexHtml = fs.readFileSync('frontend/index.html', 'utf8');
    for (const slot of [
      'diagnostics-preview-slot',
      'event-detail-slot',
      'fan-presets-slot',
      'folder-browser-slot',
      'user-dialogs-slot',
      'cloud-remote-slot',
      'console-window-slot',
      'desktop-menus-slot',
    ]) {
      expect(indexHtml).toContain(`id="${slot}"`);
    }
  });

  it('error-details stores and clears server detail text and delegates to registered explainer', async () => {
    const { rememberDetails, detailsFor, registerErrorExplainer, explainErrorSync } =
      await import('../error-details.js');
    rememberDetails('Translated error', 'Raw server detail');
    expect(detailsFor('Translated error')).toBe('Raw server detail');
    expect(detailsFor('Unknown')).toBe('');
    registerErrorExplainer(null);
    expect(explainErrorSync('  raw detail  ', 'err')).toBe('raw detail');
    registerErrorExplainer((d, e) => `${e}:${d}`);
    expect(explainErrorSync('bad', 'code')).toBe('code:bad');
    registerErrorExplainer(null);
  });

  it('command-palette lazy facade wires window.openSpotlight and loads spotlight on demand', async () => {
    const { initCommandPalette, openCommandPalette } = await import('../components/command-palette.js');
    initCommandPalette();
    expect(typeof window.openSpotlight).toBe('function');
    await openCommandPalette('');
  });

  it('direct-loaders lazy stubs wire window.openFolderBrowser and modal globals without eager import', async () => {
    const { initFolderBrowserLazy, initModalsLazy } = await import('../direct-loaders.js');
    initFolderBrowserLazy();
    initModalsLazy();
    expect(typeof window.openFolderBrowser).toBe('function');
    expect(typeof window.openEventDetailModal).toBe('function');
    expect(typeof window.closeEventDetailModal).toBe('function');
    expect(typeof window.closeSmartModal).toBe('function');
    // Calling close helpers before load is a safe no-op
    expect(() => window.closeEventDetailModal()).not.toThrow();
    expect(() => window.closeSmartModal()).not.toThrow();
  });

  it('console-dom injects console-window.html on demand when slot exists', async () => {
    document.body.innerHTML = '<template id="console-window-slot"></template>';
    const { ensureConsoleDom } = await import('../components/dock/console-dom.js');
    const cb = vi.fn();
    await ensureConsoleDom(cb);
    expect(document.getElementById('console-modal-overlay')).not.toBeNull();
    expect(document.getElementById('console-window-slot')).toBeNull();
    expect(cb).toHaveBeenCalledTimes(1);
    document.body.innerHTML = '';
  });

  it('readIndexHtml helper inlines all 8 deferred modal, console, and menu templates', async () => {
    const { readIndexHtml } = await import('./helpers/read-index-html.js');
    const full = readIndexHtml();
    for (const id of [
      'id="screen"',
      'id="console-modal-overlay"',
      'id="diagnostics-preview-modal-overlay"',
      'id="event-detail-modal-overlay"',
      'id="fan-preset-modal-overlay"',
      'id="folder-browser-modal"',
      'id="modal-reset-password"',
      'id="modal-setup-2fa"',
      'id="modal-new-cloud-remote"',
      'id="desktop-context-menu"',
      'id="widget-context-menu"',
    ]) {
      expect(full).toContain(id);
    }
  });

  it('openConsoleWindow returns a Promise when injecting console-window.html lazily and emits console:dom-ready', async () => {
    document.body.innerHTML = '<template id="console-window-slot"></template>';
    const { KibotoEventBus } = await import('../event-bus.js');
    const readySpy = vi.fn();
    const off = KibotoEventBus.on('console:dom-ready', readySpy);
    const regSpy = vi.fn();
    const restoreSpy = vi.fn();
    window.DockManager = { windows: {}, register: regSpy, restore: restoreSpy };
    try {
      const { openConsoleWindow } = await import('../components/dock/console-window.js');
      const ret = openConsoleWindow();
      expect(typeof ret?.then).toBe('function');
      await ret;
      const overlay = document.getElementById('console-modal-overlay');
      expect(overlay).not.toBeNull();
      expect(overlay.classList.contains('open')).toBe(true);
      expect(regSpy).toHaveBeenCalledWith('console', overlay, '#i-screen', expect.any(String), false);
      expect(readySpy).toHaveBeenCalledTimes(1);
    } finally {
      off?.();
      document.body.innerHTML = '';
    }
  });

  it('first-click openMetricModal uses state.latestStats before any post-load stats_tick arrives', async () => {
    document.body.innerHTML = '<template id="smart-modal-slot"></template>';
    const { state } = await import('../state.js');
    const prevStats = state.latestStats;
    state.latestStats = {
      cpu: { temp: 47, util: 22, model: 'Test CPU', cores: 8 },
      mem: { used_gb: 8, total_gb: 32, pct: 25 },
      storage: { used: '1 TB', total: '4 TB', pct: 25 },
      disks: [],
      fans: [],
      ip: '192.168.1.50',
      net: { tx: '1 MB/s', rx: '2 MB/s' },
    };
    try {
      const { openMetricModal, closeSmartModal } = await import('../modals.js');
      openMetricModal('cpu');
      await vi.waitFor(() => {
        const overlay = document.getElementById('smart-modal-overlay');
        expect(overlay).not.toBeNull();
        expect(overlay.classList.contains('open')).toBe(true);
      });
      expect(document.getElementById('smart-meta-model')?.textContent).toBe('47°C');
      closeSmartModal();
    } finally {
      state.latestStats = prevStats;
      document.body.innerHTML = '';
    }
  });

  it('empty-desktop right-click with #desktop-menus-slot does not open legacy #desktop-ctx-menu fallback', async () => {
    document.body.innerHTML = '<div id="desktop-icons-container"></div><template id="desktop-menus-slot"></template>';
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    initDraggableDesktopIcons();
    const ev = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 120, clientY: 120 });
    document.body.dispatchEvent(ev);
    const fallback = document.getElementById('desktop-ctx-menu');
    expect(!fallback || fallback.style.display === 'none' || fallback.style.display === '').toBe(true);
    document.body.innerHTML = '';
  });

  it('lasso-lazy clears desktop-icon selection synchronously on quick empty-desktop pointerdown', async () => {
    document.body.className = '';
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 });
    window.matchMedia = vi.fn(() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
    document.body.innerHTML =
      '<div id="stage"></div><div class="chassis-hero-box desktop-icon-selected" id="ic1"></div>';
    document._desktopLassoInitialized = false;
    const { initDesktopLasso } = await import('../components/dock/lasso-lazy.js');
    initDesktopLasso();
    document
      .getElementById('stage')
      .dispatchEvent(
        new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, clientX: 50, clientY: 50 })
      );
    document.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }));
    expect(document.getElementById('ic1')?.classList.contains('desktop-icon-selected')).toBe(false);
    document.body.innerHTML = '';
  });
});
