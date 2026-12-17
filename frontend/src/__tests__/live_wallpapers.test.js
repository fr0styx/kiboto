/**
 * Live Animated Wallpapers: 8 zero-asset presets, Live filter & badge, lazy mounting inside
 * #desktop-wallpaper and #dt-wallpaper preview, all 5 pause gates, Dark/Light Mode 2.0 adaptation,
 * motion speed persistence ('still' | 'gentle' | 'lively'), and clean unmount on static switch.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync, existsSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../management-dom.js', () => ({ onManagementDom: () => {} }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showPromptToast: vi.fn(), showConfirmToast: vi.fn() }));

const { KibotoEventBus } = await import('../event-bus.js');
const { DESKTOP_KEYS } = await import('../account-desktop-prefs.js');
const W = await import('../components/wallpapers.js');
const P = await import('../components/wallpaper-pane.js');
const DT = await import('../components/desktop-theme.js');
const { BUILTIN_WALLPAPERS, presetWallpaperById, presetWallpaperUrl } =
  await import('../components/wallpaper-presets.js');
const LIVE = await import('../components/wallpaper-live.js');

const EXPECTED_LIVE_IDS = [
  'live-nordic-aurora',
  'live-tahoe-silk',
  'live-bio-tide',
  'live-carina-drift',
  'live-prism-refraction',
  'live-ember-horizon',
  'live-alabaster-mist',
  'live-midnight-rain',
];

const CSS_LIVE_IDS = [
  'live-nordic-aurora',
  'live-tahoe-silk',
  'live-prism-refraction',
  'live-ember-horizon',
  'live-alabaster-mist',
];

const CANVAS_LIVE_IDS = ['live-bio-tide', 'live-carina-drift', 'live-midnight-rain'];

function makeMockCtx() {
  const grad = { addColorStop: vi.fn() };
  return {
    createLinearGradient: vi.fn(() => grad),
    createRadialGradient: vi.fn(() => grad),
    fillRect: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    closePath: vi.fn(),
    fill: vi.fn(),
    arc: vi.fn(),
    ellipse: vi.fn(),
    stroke: vi.fn(),
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 1,
  };
}

let reducedMotion = false;
let reducedMotionListeners = [];

function installMatchMedia() {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn((query) => ({
      matches: query.includes('prefers-reduced-motion') ? reducedMotion : false,
      media: query,
      addEventListener: (_ev, fn) => reducedMotionListeners.push(fn),
      removeEventListener: (_ev, fn) => {
        reducedMotionListeners = reducedMotionListeners.filter((f) => f !== fn);
      },
    })),
  });
}

function setDocumentHidden(hidden) {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true });
  document.dispatchEvent(new Event('visibilitychange'));
}

function buildLookDom() {
  document.body.innerHTML = `
    <div id="desktop-wallpaper" class="desktop-wallpaper"></div>
    <div id="desktop-wallpaper-dimmer" class="desktop-wallpaper-dimmer"></div>
    <div id="management-modal-overlay" class="modal-overlay open">
      <div id="desktop-twin-viewport" class="desktop-twin-viewport">
        <div id="dt-wallpaper" class="dt-wallpaper"></div>
        <div id="dt-wallpaper-dimmer" class="dt-wallpaper-dimmer"></div>
      </div>
      <div class="wallpaper-filter-pills">
        <button class="wallpaper-cat-pill active" data-cat="all">All</button>
        <button class="wallpaper-cat-pill" data-cat="gradient">Gradients</button>
        <button class="wallpaper-cat-pill" data-cat="scenic">Scenic</button>
        <button class="wallpaper-cat-pill" data-cat="cyber">Neon</button>
        <button class="wallpaper-cat-pill" data-cat="oled">Black</button>
        <button class="wallpaper-cat-pill" data-cat="live">Live</button>
        <span id="wallpaper-count-badge"></span>
      </div>
      <div id="wallpaper-gallery-grid"></div>
      <div class="wallpaper-toolbar-actions"><button id="wallpaper-upload-btn"></button></div>
      <div id="wallpaper-motion-row" class="look-row wp-motion-row" hidden>
        <span id="wallpaper-motion-label">Motion</span>
        <div class="wp-motion-selector look-seg" role="radiogroup" aria-labelledby="wallpaper-motion-label">
          <button type="button" class="wp-motion-btn" data-wp-motion="still" role="radio" aria-checked="false" tabindex="-1">Still</button>
          <button type="button" class="wp-motion-btn active" data-wp-motion="gentle" role="radio" aria-checked="true" tabindex="0">Gentle</button>
          <button type="button" class="wp-motion-btn" data-wp-motion="lively" role="radio" aria-checked="false" tabindex="-1">Lively</button>
        </div>
      </div>
      <select id="wallpaper-select"></select>
    </div>`;
}

describe('live animated wallpapers', () => {
  let mockCtx;
  let rafCallbacks;
  let nextRafId;

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    localStorage.clear();
    reducedMotion = false;
    reducedMotionListeners = [];
    installMatchMedia();
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.removeAttribute('data-performance-mode');
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    buildLookDom();

    mockCtx = makeMockCtx();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(mockCtx);

    rafCallbacks = new Map();
    nextRafId = 1;
    vi.stubGlobal('requestAnimationFrame', (cb) => {
      const id = nextRafId++;
      rafCallbacks.set(id, cb);
      return id;
    });
    vi.stubGlobal('cancelAnimationFrame', (id) => {
      rafCallbacks.delete(id);
    });
  });

  afterEach(() => {
    LIVE._resetLiveWallpapersForTest();
    vi.unstubAllGlobals();
  });

  it('registers all 8 live presets with static 1920x1080 poster SVGs and syncable motion key', () => {
    const livePresets = BUILTIN_WALLPAPERS.filter((wp) => wp.category === 'live');
    expect(livePresets.map((wp) => wp.id)).toEqual(EXPECTED_LIVE_IDS);
    for (const wp of livePresets) {
      expect(wp.animated).toBe(true);
      expect(presetWallpaperById(wp.id)).toEqual(wp);
      expect(presetWallpaperUrl(wp.id)).toBe(`/wallpapers/${wp.id}.svg`);
      expect(W.liveWallpaperId(`/wallpapers/${wp.id}.svg`)).toBe(wp.id);
      const svgPath = resolve(process.cwd(), 'frontend/public/wallpapers', wp.file);
      expect(existsSync(svgPath)).toBe(true);
      const svg = readFileSync(svgPath, 'utf8');
      expect(svg).toContain('viewBox="0 0 1920 1080"');
    }
    expect(W.liveWallpaperId('/wallpapers/scenic-alpine-lake.svg')).toBe('');
    expect(W.liveWallpaperId(null)).toBe('');
    expect(DESKTOP_KEYS).toContain(LIVE.MOTION_KEY);
    expect(LIVE.MOTION_KEY).toBe('kiboto_wallpaper_motion');
  });

  it('decouples wallpapers.js from wallpaper-presets.js and keeps management-window Live UI intact', () => {
    const wallpapersSrc = readFileSync(resolve(process.cwd(), 'frontend/src/components/wallpapers.js'), 'utf8');
    expect(wallpapersSrc).not.toContain("from './wallpaper-presets.js'");
    const mwHtml = readFileSync(resolve(process.cwd(), 'frontend/src/windows/management-window.html'), 'utf8');
    expect(mwHtml).toContain('data-cat="live"');
    expect(mwHtml).toContain('data-i18n="mw.wp_live"');
    expect(mwHtml).toContain('id="wallpaper-motion-row"');
    expect(mwHtml).toContain('data-wp-motion="still"');
    expect(mwHtml).toContain('data-wp-motion="gentle"');
    expect(mwHtml).toContain('data-wp-motion="lively"');
  });

  it('renders Live badges on live cards and filters cleanly by the Live category pill', () => {
    P.showWallpaperList(['lake.png'], null, 1, { files: ['lake.png'], mine: ['cat.png'] });
    for (const id of EXPECTED_LIVE_IDS) {
      const card = document.querySelector(`.wallpaper-card[data-choice="preset:${id}"]`);
      expect(card).not.toBeNull();
      expect(card.getAttribute('data-cat')).toBe('live');
      const badge = card.querySelector('.wallpaper-card-live-badge');
      expect(badge).not.toBeNull();
      expect(badge.textContent).toBe('Live');
    }
    expect(
      document.querySelector('.wallpaper-card[data-choice="preset:scenic-alpine-lake"] .wallpaper-card-live-badge')
    ).toBeNull();

    P.filterGalleryByCategory('live');
    expect(document.querySelector('.wallpaper-card[data-choice="preset:live-nordic-aurora"]').style.display).toBe(
      'flex'
    );
    expect(document.querySelector('.wallpaper-card[data-choice="preset:scenic-alpine-lake"]').style.display).toBe(
      'none'
    );
    expect(document.querySelector('.wallpaper-card[data-choice="shared:lake.png"]').style.display).toBe('none');
    expect(document.querySelector('.wallpaper-card[data-choice="mine:cat.png"]').style.display).toBe('none');
    expect(document.getElementById('wallpaper-count-badge').textContent).toBe('8 backgrounds');
  });

  it('lazily mounts CSS and Canvas2D live scenes inside #desktop-wallpaper, mirrors #dt-wallpaper, and unmounts cleanly on static switch', async () => {
    const wpHost = document.getElementById('desktop-wallpaper');
    const dtHost = document.getElementById('dt-wallpaper');

    W.setWallpaper('/wallpapers/live-nordic-aurora.svg');
    await vi.waitFor(() => expect(wpHost.querySelector('.kb-live-wp')).not.toBeNull());
    expect(wpHost.querySelector('.kb-live-wp').dataset.liveScene).toBe('live-nordic-aurora');
    expect(wpHost.querySelectorAll('.kb-live-layer').length).toBe(4);
    expect(dtHost.querySelector('.kb-live-wp')?.dataset.liveScene).toBe('live-nordic-aurora');

    // Switch to a Canvas2D scene
    W.setWallpaper('/wallpapers/live-bio-tide.svg');
    await vi.waitFor(() => expect(wpHost.querySelector('.kb-live-canvas')).not.toBeNull());
    const canvas = wpHost.querySelector('.kb-live-canvas');
    expect(canvas.width).toBeLessThanOrEqual(720);
    expect(canvas.height).toBeLessThanOrEqual(405);
    expect(mockCtx.fillRect).toHaveBeenCalled();

    // Advance throttled 24 fps frames
    const firstCb = [...rafCallbacks.values()].at(-1);
    firstCb?.(100);
    const secondCb = [...rafCallbacks.values()].at(-1);
    secondCb?.(150);
    expect(mockCtx.fill).toHaveBeenCalled();

    // Switch back to a static wallpaper -> clean unmount from both desktop and preview
    W.setWallpaper('/wallpapers/scenic-alpine-lake.svg');
    expect(wpHost.querySelector('.kb-live-wp')).toBeNull();
    expect(dtHost.querySelector('.kb-live-wp')).toBeNull();
  });

  it('mounts every CSS and Canvas2D scene cleanly and honours kb-booting fade-in gate', () => {
    const wpHost = document.getElementById('desktop-wallpaper');
    document.documentElement.classList.add('kb-booting');
    const root = LIVE.mountLiveWallpaper(wpHost, 'live-tahoe-silk');
    expect(root.classList.contains('is-ready')).toBe(false);

    document.documentElement.classList.remove('kb-booting');
    LIVE.syncLiveWallpaperState();
    for (const cb of [...rafCallbacks.values()]) cb(16);
    expect(root.classList.contains('is-ready')).toBe(true);

    for (const id of CSS_LIVE_IDS) {
      const el = LIVE.mountLiveWallpaper(wpHost, id);
      expect(el.classList.contains(`kb-live-scene-${id}`)).toBe(true);
      expect(el.querySelectorAll('.kb-live-layer').length).toBeGreaterThanOrEqual(3);
    }

    for (const id of CANVAS_LIVE_IDS) {
      mockCtx.fillRect.mockClear();
      const el = LIVE.mountLiveWallpaper(wpHost, id);
      expect(el.querySelector('.kb-live-canvas')).not.toBeNull();
      expect(mockCtx.fillRect).toHaveBeenCalled();
    }
  });

  it('enforces all 5 pause gates: hidden, reduced-motion, eco, still, and maximized/overlay occlusion', () => {
    const wpHost = document.getElementById('desktop-wallpaper');
    const root = LIVE.mountLiveWallpaper(wpHost, 'live-midnight-rain');
    expect(root.classList.contains('is-running')).toBe(true);
    expect(rafCallbacks.size).toBeGreaterThan(0);

    // 1. Document hidden
    setDocumentHidden(true);
    expect(root.classList.contains('is-paused')).toBe(true);
    setDocumentHidden(false);
    expect(root.classList.contains('is-running')).toBe(true);

    // 2. prefers-reduced-motion: reduce
    reducedMotion = true;
    reducedMotionListeners.forEach((fn) => fn({ matches: true }));
    expect(root.classList.contains('is-paused')).toBe(true);
    reducedMotion = false;
    reducedMotionListeners.forEach((fn) => fn({ matches: false }));
    expect(root.classList.contains('is-running')).toBe(true);

    // 3. Solid (Eco) performance mode
    document.body.setAttribute('data-performance-mode', 'eco');
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-paused')).toBe(true);
    document.body.removeAttribute('data-performance-mode');
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-running')).toBe(true);

    // 4. User motion setting 'still'
    localStorage.setItem(LIVE.MOTION_KEY, 'still');
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-paused')).toBe(true);
    localStorage.setItem(LIVE.MOTION_KEY, 'gentle');
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-running')).toBe(true);

    // 5a. Maximized window occlusion
    const win = document.createElement('div');
    win.setAttribute('data-snapped', 'maximize');
    document.body.appendChild(win);
    expect(LIVE.isDesktopOccluded()).toBe(true);
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-paused')).toBe(true);
    win.remove();
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-running')).toBe(true);

    // 5b. Lock overlay & screensaver occlusion
    const lock = document.createElement('div');
    lock.id = 'lock-overlay';
    document.body.appendChild(lock);
    document.documentElement.classList.add('is-desktop-locked');
    expect(LIVE.isDesktopOccluded()).toBe(true);
    LIVE.syncLiveWallpaperState();
    expect(root.classList.contains('is-paused')).toBe(true);
    document.documentElement.classList.remove('is-desktop-locked');
    lock.remove();

    const saver = document.createElement('div');
    saver.id = 'desktop-screensaver';
    saver.className = 'active';
    saver.style.display = 'block';
    document.body.appendChild(saver);
    expect(LIVE.isDesktopOccluded()).toBe(true);
    saver.style.display = 'none';
    expect(LIVE.isDesktopOccluded()).toBe(false);

    // pagehide pauses immediately
    window.dispatchEvent(new Event('pagehide'));
    expect(root.classList.contains('is-paused')).toBe(true);
  });

  it('persists motion speed (still/gentle/lively), toggles progressive-disclosure row, and supports keyboard arrows', async () => {
    P.initWallpaperMotionControls();
    const row = document.getElementById('wallpaper-motion-row');
    expect(row.hidden).toBe(true);

    W.setWallpaper('/wallpapers/live-ember-horizon.svg');
    await vi.waitFor(() => expect(row.hidden).toBe(false));

    const changed = vi.fn();
    KibotoEventBus.on('desktop-prefs:changed', changed);

    const livelyBtn = document.querySelector('[data-wp-motion="lively"]');
    livelyBtn.click();
    expect(localStorage.getItem(LIVE.MOTION_KEY)).toBe('lively');
    expect(LIVE.readWallpaperMotion()).toBe('lively');
    expect(livelyBtn.classList.contains('active')).toBe(true);
    expect(livelyBtn.getAttribute('aria-checked')).toBe('true');
    expect(changed).toHaveBeenCalled();

    await vi.waitFor(() =>
      expect(document.querySelector('#desktop-wallpaper .kb-live-wp')?.classList.contains('is-lively')).toBe(true)
    );

    // Keyboard navigation cycles from lively -> still
    livelyBtn.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(localStorage.getItem(LIVE.MOTION_KEY)).toBe('still');
    await vi.waitFor(() =>
      expect(document.querySelector('#desktop-wallpaper .kb-live-wp')?.classList.contains('is-paused')).toBe(true)
    );

    // Switching to static wallpaper hides the Motion row again
    W.setWallpaper('/wallpapers/black-pure-oled.svg');
    expect(row.hidden).toBe(true);
  });

  it('adapts Dark <-> Light Mode 2.0 palettes live and pauses #dt-wallpaper preview when Look closes', async () => {
    const wpHost = document.getElementById('desktop-wallpaper');
    const dtHost = document.getElementById('dt-wallpaper');
    const mgmtOverlay = document.getElementById('management-modal-overlay');

    const root = LIVE.mountLiveWallpaper(wpHost, 'live-carina-drift');
    expect(root.dataset.liveTheme).toBe('dark');

    // Switch to Light Mode 2.0 -> redraws Canvas2D with light palette immediately
    mockCtx.fillRect.mockClear();
    document.body.classList.add('theme-light');
    LIVE.syncLiveWallpaperState();
    expect(root.dataset.liveTheme).toBe('light');
    expect(mockCtx.fillRect).toHaveBeenCalled();

    // Sync desktop twin preview with a live wallpaper
    DT.syncDesktopTwinPreview({ wallpaperUrl: '/wallpapers/live-alabaster-mist.svg' });
    await vi.waitFor(() => expect(dtHost.querySelector('.kb-live-wp')).not.toBeNull());
    const previewRoot = dtHost.querySelector('.kb-live-wp');
    expect(previewRoot.classList.contains('is-running')).toBe(true);
    expect(previewRoot.dataset.liveTheme).toBe('light');

    // Closing Look window pauses preview automatically while desktop keeps running
    mgmtOverlay.classList.remove('open');
    LIVE.syncLiveWallpaperState();
    expect(previewRoot.classList.contains('is-paused')).toBe(true);
    expect(root.classList.contains('is-running')).toBe(true);

    // Switching preview to static removes preview live layer
    DT.syncDesktopTwinPreview({ wallpaperUrl: '/wallpapers/gradient-lagoon-silk.svg' });
    await vi.waitFor(() => expect(dtHost.querySelector('.kb-live-wp')).toBeNull());
  });
});
