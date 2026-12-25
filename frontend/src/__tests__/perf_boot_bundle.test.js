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
      ...Object.fromEntries(collections.map(({ id }) => [`assets/${id}-111.css`, {}])),
    };
    const injected = withCollectionAssets('<script>var f = /* @kb-collection-files */ null;</script>', bundle);
    expect(injected).toContain('"responsive":"/assets/responsive-lazy-ccc.css"');
    expect(injected).toContain('"lcd":"/assets/lcd-direct-ddd.css"');
    expect(injected).toContain('"vmConsole":"/assets/vm-console-direct-eee.css"');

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
});
