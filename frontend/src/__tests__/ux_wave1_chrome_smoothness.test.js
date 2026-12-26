import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', async (importOriginal) => {
  const actual = /** @type {Record<string, any>} */ (await importOriginal());
  return {
    ...actual,
    api: {
      ...actual.api,
      get: vi.fn(() => Promise.resolve({})),
      put: vi.fn(() => Promise.resolve({ ok: true })),
    },
  };
});

import { KibotoEventBus } from '../event-bus.js';
import { applyLook, SHELL_TOKENS_KEY, _resetForTests as resetLook } from '../look.js';
import {
  mountLiveWallpaper,
  shouldPauseLiveWallpaper,
  _resetLiveWallpapersForTest,
} from '../components/wallpaper-live.js';
import { toggleUserProfileFlyout } from '../components/dock/user-flyout.js';
import { showConfirmToast, showToast, hideConfirmToast } from '../toast.js';

const STYLES_DIR = resolve(__dirname, '../styles');
const readStyle = (name) => readFileSync(resolve(STYLES_DIR, name), 'utf8');

describe('UX Wave 1 Pod B — Atomic theme switching', () => {
  beforeEach(() => {
    resetLook();
    localStorage.clear();
    document.documentElement.className = '';
    document.body.className = '';
    document.body.removeAttribute('style');
    document.head.innerHTML = '<meta name="theme-color" content="#000000">';
  });

  afterEach(() => {
    resetLook();
    vi.restoreAllMocks();
  });

  it('adds kb-theme-switching synchronously and removes it only after double-rAF', () => {
    /** @type {Array<() => void>} */
    const rafs = [];
    const fakeWin = {
      navigator: { userAgent: 'jsdom' },
      matchMedia: () => ({ matches: true, addEventListener() {} }),
      requestAnimationFrame: (cb) => {
        rafs.push(cb);
        return rafs.length;
      },
      cancelAnimationFrame: vi.fn(),
      getComputedStyle: vi.fn(() => ({ getPropertyValue: () => '' })),
    };

    applyLook({ theme: 'lagoon', mode: 'dark' }, document, /** @type {any} */ (fakeWin));
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(true);
    expect(rafs.length).toBeGreaterThanOrEqual(1);

    // First rAF schedules second rAF; guard remains active
    rafs.shift()();
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(true);
    expect(rafs.length).toBeGreaterThanOrEqual(1);

    // Second rAF releases the guard
    rafs.shift()();
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(false);
  });

  it('keeps kb-theme-switching across rapid consecutive toggles and defers getComputedStyle into requestIdleCallback', () => {
    /** @type {Array<{ id: number, cb: () => void, cancelled: boolean }>} */
    const rafs = [];
    /** @type {Array<{ id: number, cb: () => void, cancelled: boolean }>} */
    const idles = [];
    const getCS = vi.fn(() => ({
      getPropertyValue: (k) => (k === '--fg' ? '#ffffff' : ''),
    }));

    const fakeWin = {
      matchMedia: () => ({ matches: true, addEventListener() {} }),
      requestAnimationFrame: (cb) => {
        const entry = { id: rafs.length + 1, cb, cancelled: false };
        rafs.push(entry);
        return entry.id;
      },
      cancelAnimationFrame: (id) => {
        const e = rafs.find((x) => x.id === id);
        if (e) e.cancelled = true;
      },
      requestIdleCallback: (cb) => {
        const entry = { id: idles.length + 1, cb, cancelled: false };
        idles.push(entry);
        return entry.id;
      },
      cancelIdleCallback: (id) => {
        const e = idles.find((x) => x.id === id);
        if (e) e.cancelled = true;
      },
      getComputedStyle: getCS,
    };

    applyLook({ theme: 'lagoon', mode: 'dark' }, document, /** @type {any} */ (fakeWin));
    // Zero synchronous getComputedStyle call during applyLook when requestIdleCallback exists
    expect(getCS).not.toHaveBeenCalled();
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(true);

    // Rapid second toggle cancels earlier release RAFs
    applyLook({ theme: 'lagoon', mode: 'dark', trueBlack: true }, document, /** @type {any} */ (fakeWin));
    expect(getCS).not.toHaveBeenCalled();
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(true);

    // Flush active RAFs
    for (let pass = 0; pass < 3; pass++) {
      for (const r of [...rafs]) {
        if (!r.cancelled) {
          r.cancelled = true;
          r.cb();
        }
      }
    }
    expect(document.documentElement.classList.contains('kb-theme-switching')).toBe(false);
    expect(getCS).not.toHaveBeenCalled();

    // Flush idle callback -> persists tokens once
    for (const ic of idles) {
      if (!ic.cancelled) {
        ic.cancelled = true;
        ic.cb();
      }
    }
    expect(getCS).toHaveBeenCalledTimes(1);
    const saved = JSON.parse(localStorage.getItem(SHELL_TOKENS_KEY) || '{}');
    expect(saved.trueBlack).toBe(true);
    expect(saved['--fg']).toBe('#ffffff');
  });

  it('preserves custom --accent-rgb on documentElement on the fast lagoon dark path (tint=0)', () => {
    applyLook({ theme: 'lagoon', mode: 'dark', tint: 0, accent: '#ff5500' }, document);
    expect(document.documentElement.style.getPropertyValue('--accent-rgb').trim()).toMatch(/^\d+,\s*\d+,\s*\d+$/);
  });

  it('flushes deferred shell token persistence synchronously on pagehide', () => {
    /** @type {Record<string, Array<() => void>>} */
    const listeners = {};
    const getCS = vi.fn(() => ({
      getPropertyValue: (k) => (k === '--fg' ? '#e0f0f0' : ''),
    }));
    const fakeWin = {
      matchMedia: () => ({ matches: true, addEventListener() {} }),
      requestAnimationFrame: () => 1,
      cancelAnimationFrame: vi.fn(),
      requestIdleCallback: () => 2,
      cancelIdleCallback: vi.fn(),
      addEventListener: (ev, fn) => {
        (listeners[ev] ||= []).push(fn);
      },
      getComputedStyle: getCS,
    };

    applyLook({ theme: 'lagoon', mode: 'dark', trueBlack: true }, document, /** @type {any} */ (fakeWin));
    expect(localStorage.getItem(SHELL_TOKENS_KEY)).toBeNull();
    expect(listeners.pagehide?.length).toBe(1);

    // Simulate reload before idle callback fires
    listeners.pagehide[0]();
    expect(getCS).toHaveBeenCalledTimes(1);
    const saved = JSON.parse(localStorage.getItem(SHELL_TOKENS_KEY) || '{}');
    expect(saved.trueBlack).toBe(true);
    expect(saved['--fg']).toBe('#e0f0f0');
  });
});

describe('UX Wave 1 Pod B — Live wallpaper drag pause & offscreen glow sprites', () => {
  /** @type {Map<number, (ts: number) => void>} */
  let rafMap;
  let nextId;

  beforeEach(() => {
    _resetLiveWallpapersForTest();
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    document.body.className = '';
    document.documentElement.className = 'has-auth-session';
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    window.matchMedia = vi.fn(() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
    rafMap = new Map();
    nextId = 1;
    vi.stubGlobal('requestAnimationFrame', (cb) => {
      const id = nextId++;
      rafMap.set(id, cb);
      return id;
    });
    vi.stubGlobal('cancelAnimationFrame', (id) => {
      rafMap.delete(id);
    });
  });

  afterEach(() => {
    _resetLiveWallpapersForTest();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const flushRaf = (ts = 16) => {
    for (const [id, cb] of [...rafMap.entries()]) {
      rafMap.delete(id);
      cb(ts);
    }
  };

  it('pauses live wallpaper when body.kb-window-interacting is active and reacts to window:interact bus event', () => {
    const grad = { addColorStop: vi.fn() };
    const ctx = {
      createLinearGradient: vi.fn(() => grad),
      createRadialGradient: vi.fn(() => grad),
      drawImage: vi.fn(),
      fillRect: vi.fn(),
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      arc: vi.fn(),
      ellipse: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      fillStyle: '',
      strokeStyle: '',
      globalAlpha: 1,
      lineWidth: 1,
    };
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(/** @type {any} */ (ctx));

    const host = document.getElementById('desktop-wallpaper');
    const root = mountLiveWallpaper(host, 'live-bio-tide');
    expect(root?.classList.contains('is-running')).toBe(true);
    expect(shouldPauseLiveWallpaper()).toBe(false);

    // Start dragging a window -> body class + bus event pauses RAF loop
    document.body.classList.add('kb-window-interacting');
    expect(shouldPauseLiveWallpaper()).toBe(true);
    KibotoEventBus.emit('window:interact', { active: true });
    flushRaf(32);
    expect(root?.classList.contains('is-paused')).toBe(true);
    expect(root?.classList.contains('is-running')).toBe(false);

    // Release window -> resumes cleanly
    document.body.classList.remove('kb-window-interacting');
    KibotoEventBus.emit('window:interact', { active: false });
    flushRaf(64);
    expect(root?.classList.contains('is-paused')).toBe(false);
    expect(root?.classList.contains('is-running')).toBe(true);
  });

  it('pre-bakes 64x64 offscreen glow sprites for live-bio-tide and live-carina-drift instead of per-frame gradients', () => {
    const grad = { addColorStop: vi.fn() };
    const ctx = {
      createLinearGradient: vi.fn(() => grad),
      createRadialGradient: vi.fn(() => grad),
      drawImage: vi.fn(),
      fillRect: vi.fn(),
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      arc: vi.fn(),
      ellipse: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      fillStyle: '',
      strokeStyle: '',
      globalAlpha: 1,
      lineWidth: 1,
    };
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(/** @type {any} */ (ctx));

    const host = document.getElementById('desktop-wallpaper');
    mountLiveWallpaper(host, 'live-bio-tide');
    // 1 gradient call to bake the sprite, 48 drawImage blits for the first frame
    expect(ctx.createRadialGradient).toHaveBeenCalledTimes(1);
    expect(ctx.drawImage).toHaveBeenCalledTimes(48);

    // Subsequent animation frame allocates 0 radial gradients
    ctx.createRadialGradient.mockClear();
    ctx.drawImage.mockClear();
    flushRaf(100);
    flushRaf(200);
    expect(ctx.createRadialGradient).toHaveBeenCalledTimes(0);
    expect(ctx.drawImage.mock.calls.length).toBeGreaterThanOrEqual(48);

    // Carina drift pre-bakes star halo sprite once (only 1 gas gradient per frame instead of 11)
    ctx.createRadialGradient.mockClear();
    ctx.drawImage.mockClear();
    mountLiveWallpaper(host, 'live-carina-drift');
    expect(ctx.drawImage).toHaveBeenCalledTimes(10);
    // 1 gas gradient + 1 sprite bake = 2 on frame 1
    expect(ctx.createRadialGradient).toHaveBeenCalledTimes(2);
    ctx.createRadialGradient.mockClear();
    ctx.drawImage.mockClear();
    flushRaf(300);
    // Subsequent frame: only 1 gas gradient, 0 halo gradient allocations, 10 sprite blits
    expect(ctx.createRadialGradient).toHaveBeenCalledTimes(1);
    expect(ctx.drawImage).toHaveBeenCalledTimes(10);
  });
});

describe('UX Wave 1 Pod B — User flyout reduced-motion & toast/confirm timing', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.useFakeTimers();
  });

  afterEach(() => {
    hideConfirmToast();
    vi.useRealTimers();
  });

  it('uses CSS classes instead of inline style.animation on #user-profile-flyout so prefers-reduced-motion applies', () => {
    const topAnchor = document.createElement('button');
    topAnchor.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ top: 8, bottom: 36, left: 20, right: 120, width: 100, height: 28, x: 20, y: 8 });
    document.body.appendChild(topAnchor);

    toggleUserProfileFlyout(topAnchor);
    const flyout = document.getElementById('user-profile-flyout');
    expect(flyout).not.toBeNull();
    expect(flyout?.style.animation).toBe('');
    expect(flyout?.classList.contains('is-from-top')).toBe(true);
    expect(flyout?.classList.contains('is-from-bottom')).toBe(false);

    // Close then reopen from bottom dock
    toggleUserProfileFlyout(topAnchor);
    const bottomAnchor = document.createElement('button');
    bottomAnchor.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ top: 820, bottom: 860, left: 400, right: 440, width: 40, height: 40, x: 400, y: 820 });
    document.body.appendChild(bottomAnchor);
    toggleUserProfileFlyout(bottomAnchor);
    expect(flyout?.style.animation).toBe('');
    expect(flyout?.classList.contains('is-from-bottom')).toBe(true);
    expect(flyout?.classList.contains('is-from-top')).toBe(false);
  });

  it('opens confirm modal via double-rAF and smoothly collapses stacked toasts on dismiss', () => {
    showConfirmToast('Delete file', 'Are you sure?', vi.fn());
    const modal = document.getElementById('confirm-toast-modal');
    expect(modal?.style.display).toBe('flex');
    vi.advanceTimersByTime(40);
    expect(modal?.classList.contains('open')).toBe(true);

    // Stacked toast dismiss removes target cleanly without errors
    showToast('First toast', 'info');
    showToast('Second toast', 'success');
    const items = document.querySelectorAll('#top-toast-container .top-toast-item');
    expect(items.length).toBe(2);
    /** @type {HTMLElement} */ (items[0].querySelector('.top-toast-close')).click();
    vi.advanceTimersByTime(220);
    expect(document.querySelectorAll('#top-toast-container .top-toast-item').length).toBe(1);
  });
});

describe('UX Wave 1 Pod B — Static CSS GPU hygiene & unified motion invariants', () => {
  it('removes background-attachment: fixed and body color transition and defines shared motion tokens in 00-tokens.css', () => {
    const css = readStyle('00-tokens.css');
    expect(css).not.toContain('background-attachment: fixed');
    expect(css).not.toContain('transition: background-color 0.35s ease, color 0.35s ease');
    expect(css).toContain('--kb-ease-out:');
    expect(css).toContain('--kb-ease-spring:');
    expect(css).toContain('--kb-dur-pop: 150ms');
    expect(css).toContain('--kb-dur-sheet: 200ms');
  });

  it('adds atomic theme-switching guard, drag hygiene, and composited skeleton shimmer in 03-performance-a11y.css', () => {
    const css = readStyle('03-performance-a11y.css');
    expect(css).toContain('kb-theme-switching');
    expect(css).toContain('kb-window-interacting');
    expect(css).toContain('animation-play-state: paused');
    expect(css).toContain('background: rgb(var(--win-tint, 18, 31, 33)) !important;');
    expect(css).toContain('transform: translate3d(-100%, 0, 0)');
    expect(css).not.toContain('background-position: 200%');
  });

  it('flattens redundant blurs on >=94% opaque chrome and upgrades keyframes/popovers/dialogs to GPU-composited motion', () => {
    expect(readStyle('52-jobs-centre.css')).not.toContain('margin-left: 60%');
    expect(readStyle('jobs-app-lazy.css')).not.toContain('margin-left: 60%');
    expect(readStyle('sync-lazy.css')).not.toContain('margin-left: 60%');
    expect(readStyle('37-screensaver.css')).not.toContain('transition: top 45s');
    expect(readStyle('37-screensaver.css')).toContain('transition: transform 45s ease');
    expect(readStyle('44-file-explorer.css')).not.toContain('backdrop-filter');
    expect(readStyle('49-file-explorer-layout.css')).not.toContain('backdrop-filter');
    const bulkBar = readStyle('47-containers-bulk.css').match(/\.docker-floating-bulk-bar\s*\{[^}]*\}/)?.[0] || '';
    expect(bulkBar).toBeTruthy();
    expect(bulkBar).not.toContain('backdrop-filter');
    expect(readStyle('50-components.css')).toContain('dialog:not(.kb-sheet):modal');
    expect(readStyle('50-components.css')).toContain('@starting-style');
    expect(readStyle('30-users-lock-screen.css')).toContain('@media (prefers-reduced-motion: reduce)');
    const ctxCss = readStyle('35-glass-context-menu.css');
    const ctxBase = ctxCss.match(/\.desktop-context-menu\s*\{[^}]*\}/)?.[0] || '';
    expect(ctxBase).toContain('opacity: 1;');
    expect(ctxCss).toMatch(/#desktop-context-menu,\s*#widget-context-menu/);
    expect(ctxCss).toContain('allow-discrete');

    const toastCss = readStyle('18-toasts-dialogs.css');
    const toastShow = toastCss.match(/\.top-toast-item\.show\s*\{[^}]*\}/)?.[0] || '';
    expect(toastShow).toBeTruthy();
    expect(toastShow).not.toContain('!important');

    const notifCss = readStyle('notif-lazy.css');
    expect(notifCss).toContain('@starting-style');
    expect(notifCss).toContain('#notif-center-panel.ncx:is(.window-dragging, .window-resizing)');
    expect(notifCss).not.toContain('allow-discrete');

    const startCss = readStyle('start-lazy.css');
    expect(startCss).not.toContain('kbStartSheet');
    expect(startCss).toContain('translate3d(0, 24px, 0)');

    expect(readStyle('03-performance-a11y.css')).toContain('.kib-buddy-art, .kib-buddy-art *');
    expect(readStyle('11-fans-smart.css')).toContain('allow-discrete');

    const qlCss = readStyle('90-image-viewer.css');
    expect(qlCss).toContain('@keyframes quicklookFadeOut');
    expect(qlCss).toContain('@keyframes quicklookScaleOut');
    expect(qlCss).toContain('.quicklook-modal-overlay.is-closing');
  });
});
