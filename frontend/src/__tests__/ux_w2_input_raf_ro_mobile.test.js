// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';

const SRC = resolve(__dirname, '..');

function pointerEv(type, opts = {}) {
  const e = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    button: opts.button ?? 0,
    clientX: opts.clientX ?? 0,
    clientY: opts.clientY ?? 0,
  });
  Object.defineProperty(e, 'pointerId', { value: opts.pointerId ?? 1, configurable: true });
  Object.defineProperty(e, 'pointerType', { value: opts.pointerType ?? 'touch', configurable: true });
  Object.defineProperty(e, 'isPrimary', { value: opts.isPrimary ?? true, configurable: true });
  if (opts.timeStamp !== undefined)
    Object.defineProperty(e, 'timeStamp', { value: opts.timeStamp, configurable: true });
  return e;
}

describe('UX Wave 2 Pod E: Fan curve global touchmove removal & dynamic per-drag capture', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('registers zero permanent global window touchmove listeners on init, caches SVG rect, and cleans up on pointerup/cancel/blur', async () => {
    const addSpy = vi.spyOn(window, 'addEventListener');
    const removeSpy = vi.spyOn(window, 'removeEventListener');

    document.body.innerHTML = `
      <svg id="fan-curve-svg" class="fan-curve-svg" width="300" height="140">
        <path id="curve-svg-path" d="" />
        <path id="curve-area-path" d="" />
        <circle class="curve-handle" id="ch-0" cx="0" cy="0" />
        <circle class="curve-handle" id="ch-1" cx="0" cy="0" />
        <circle class="curve-handle" id="ch-2" cx="0" cy="0" />
        <circle class="curve-handle" id="ch-3" cx="0" cy="0" />
        <circle class="curve-handle" id="ch-4" cx="0" cy="0" />
        <circle class="curve-handle" id="ch-5" cx="0" cy="0" />
      </svg>
      <div id="curve-readout-text"></div>
    `;

    const svg = /** @type {SVGSVGElement} */ (document.getElementById('fan-curve-svg'));
    const rectSpy = vi.fn(() => /** @type {DOMRect} */ ({ left: 0, top: 0, width: 300, height: 140 }));
    svg.getBoundingClientRect = rectSpy;

    const h1 = /** @type {HTMLElement} */ (document.getElementById('ch-1'));
    h1.setPointerCapture = vi.fn();
    h1.releasePointerCapture = vi.fn();

    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({
      mode: 'curve',
      curve_points: [
        [30, 0],
        [36, 32],
        [42, 48],
        [48, 65],
        [54, 82],
        [60, 100],
      ],
    });
    vi.spyOn(api, 'post').mockResolvedValue({ ok: true });

    const { initFanControl } = await import('../components/fan-control.js');
    initFanControl();

    // No permanent global touchmove or mousemove listener attached at init
    expect(
      addSpy.mock.calls.filter(([ev]) => ev === 'touchmove' || ev === 'mousemove' || ev === 'pointermove')
    ).toEqual([]);
    expect(h1.style.touchAction).toBe('none');

    // Start dragging handle 1: rect cached once, pointer captured, dynamic listeners bound
    h1.dispatchEvent(pointerEv('pointerdown', { clientX: 100, clientY: 80, pointerId: 7 }));
    expect(h1.setPointerCapture).toHaveBeenCalledWith(7);
    expect(rectSpy).toHaveBeenCalledTimes(1);
    expect(addSpy.mock.calls.some(([ev]) => ev === 'pointermove')).toBe(true);
    expect(addSpy.mock.calls.some(([ev]) => ev === 'touchmove')).toBe(true);

    // Multiple pointermoves coalesce in one RAF and never re-read getBoundingClientRect
    window.dispatchEvent(pointerEv('pointermove', { clientX: 110, clientY: 70, pointerId: 7 }));
    window.dispatchEvent(pointerEv('pointermove', { clientX: 120, clientY: 60, pointerId: 7 }));
    await new Promise((r) => requestAnimationFrame(() => r(undefined)));
    expect(rectSpy).toHaveBeenCalledTimes(1);

    // Pointerup tears down all dynamic window listeners including touchmove
    window.dispatchEvent(pointerEv('pointerup', { clientX: 120, clientY: 60, pointerId: 7 }));
    expect(removeSpy.mock.calls.some(([ev]) => ev === 'pointermove')).toBe(true);
    expect(removeSpy.mock.calls.some(([ev]) => ev === 'touchmove')).toBe(true);
    expect(h1.releasePointerCapture).toHaveBeenCalledWith(7);
  });
});

describe('UX Wave 2 Pod E: Marquee RAF coalescing & rect caching (file-manager-helpers)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('caches viewport & item rects on pointerdown, RAF-coalesces pointermove with translate3d, and flushes on pointerup', async () => {
    const { FmMarqueeController } = await import('../components/file-manager-helpers.js');

    const viewport = document.createElement('div');
    const marqueeBox = document.createElement('div');
    marqueeBox.className = 'fm-marquee-box';
    const rowA = document.createElement('div');
    rowA.className = 'fm-row';
    rowA.dataset.path = '/a.txt';
    const rowB = document.createElement('div');
    rowB.className = 'fm-row';
    rowB.dataset.path = '/b.txt';
    viewport.append(marqueeBox, rowA, rowB);
    document.body.appendChild(viewport);

    const vpRectSpy = vi.fn(
      () => /** @type {DOMRect} */ ({ left: 0, top: 0, right: 400, bottom: 400, width: 400, height: 400 })
    );
    const rowARectSpy = vi.fn(
      () => /** @type {DOMRect} */ ({ left: 10, top: 10, right: 200, bottom: 40, width: 190, height: 30 })
    );
    const rowBRectSpy = vi.fn(
      () => /** @type {DOMRect} */ ({ left: 10, top: 60, right: 200, bottom: 90, width: 190, height: 30 })
    );
    viewport.getBoundingClientRect = vpRectSpy;
    rowA.getBoundingClientRect = rowARectSpy;
    rowB.getBoundingClientRect = rowBRectSpy;

    const fm = {
      viewport,
      marqueeBox,
      selectedPaths: new Set(),
      clearSelection: vi.fn(() => fm.selectedPaths.clear()),
      updateRowSelectionUI: vi.fn(),
      updateSelectionToolbar: vi.fn(),
      _suppressNextViewportClick: false,
    };

    const ctl = new FmMarqueeController(fm);
    viewport.dispatchEvent(
      pointerEv('pointerdown', { pointerType: 'mouse', button: 0, clientX: 5, clientY: 5, pointerId: 3 })
    );
    expect(vpRectSpy).toHaveBeenCalledTimes(1);
    expect(rowARectSpy).toHaveBeenCalledTimes(1);
    expect(rowBRectSpy).toHaveBeenCalledTimes(1);

    // Burst of 5 pointermoves inside a single frame coalesces to 1 RAF pass without re-measuring DOM rects
    for (let y = 20; y <= 100; y += 20) {
      window.dispatchEvent(pointerEv('pointermove', { pointerType: 'mouse', clientX: 150, clientY: y, pointerId: 3 }));
    }
    expect(fm.updateRowSelectionUI).toHaveBeenCalledTimes(0);

    await new Promise((r) => requestAnimationFrame(() => r(undefined)));
    expect(vpRectSpy).toHaveBeenCalledTimes(1);
    expect(rowARectSpy).toHaveBeenCalledTimes(1);
    expect(rowBRectSpy).toHaveBeenCalledTimes(1);
    expect(marqueeBox.style.transform).toContain('translate3d(5px, 5px, 0)');
    expect(fm.selectedPaths.has('/a.txt')).toBe(true);
    expect(fm.selectedPaths.has('/b.txt')).toBe(true);

    // Final move + immediate pointerup flushes final selection synchronously
    window.dispatchEvent(pointerEv('pointermove', { pointerType: 'mouse', clientX: 150, clientY: 30, pointerId: 3 }));
    window.dispatchEvent(pointerEv('pointerup', { pointerType: 'mouse', clientX: 150, clientY: 30, pointerId: 3 }));
    expect(fm.selectedPaths.has('/a.txt')).toBe(true);
    expect(fm.selectedPaths.has('/b.txt')).toBe(false);
    expect(marqueeBox.style.display).toBe('none');
    ctl.destroy();
  });
});

describe('UX Wave 2 Pod E: Terminal sidebar focus preservation & splitter RAF/deferred refit', () => {
  it('source keeps #tm-side-filter mounted in place, debounces #tm-search-input, and RAF-coalesces divider drag', () => {
    const src = readFileSync(resolve(SRC, 'components/terminal-app/terminal-app.js'), 'utf8');
    expect(src).toContain(
      "const existingFilter = /** @type {HTMLInputElement | null} */ (el.querySelector('#tm-side-filter'))"
    );
    expect(src).toContain('existingScroll.innerHTML = scrollHtml');
    expect(src).toContain('SEARCH_DEBOUNCE_MS');
    expect(src).toContain('moveDivider(_drag.path, ratio, { refit: false })');
    expect(src).toContain('refitActivePanes()');
  });

  it('terminal-view ResizeObserver skips unchanged dimensions and cancels pending RAF on dispose', async () => {
    let roCb = null;
    const disconnect = vi.fn();
    const OrigRO = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(cb) {
        roCb = cb;
      }
      observe() {}
      disconnect() {
        disconnect();
      }
    };
    try {
      const { TerminalView } = await import('../components/terminal-view.js');
      const host = document.createElement('div');
      let w = 640;
      let h = 320;
      Object.defineProperty(host, 'offsetWidth', { get: () => w, configurable: true });
      Object.defineProperty(host, 'offsetHeight', { get: () => h, configurable: true });
      document.body.appendChild(host);
      const view = new TerminalView(host, { fontSize: 13 });
      const fitMock = vi.fn();
      view._attachXterm(
        {
          Terminal: class {
            loadAddon() {}
            open() {}
            onData() {}
            onBinary() {}
            onResize() {}
            write() {}
            dispose() {}
          },
          FitAddon: class {
            fit() {
              fitMock();
            }
          },
        },
        13,
        {}
      );
      expect(fitMock).toHaveBeenCalledTimes(1);
      // Same dimensions -> skipped
      roCb?.();
      await new Promise((r) => requestAnimationFrame(() => r(undefined)));
      expect(fitMock).toHaveBeenCalledTimes(1);

      // Changed dimensions -> coalesced in one RAF
      w = 800;
      roCb?.();
      roCb?.();
      roCb?.();
      await new Promise((r) => requestAnimationFrame(() => r(undefined)));
      expect(fitMock).toHaveBeenCalledTimes(2);

      // Dispose cancels pending RAF & disconnects observer
      w = 900;
      roCb?.();
      view.dispose();
      await new Promise((r) => requestAnimationFrame(() => r(undefined)));
      expect(fitMock).toHaveBeenCalledTimes(2);
      expect(disconnect).toHaveBeenCalledTimes(1);
    } finally {
      globalThis.ResizeObserver = OrigRO;
      document.body.innerHTML = '';
    }
  });
});

describe('UX Wave 2 Pod E: Passive scroll listeners & RAF coalescing', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('registers passive scroll listeners in lift-menu, time-picker, app-page-compose, and side-scroll', () => {
    for (const rel of [
      'components/lift-menu.js',
      'components/time-picker.js',
      'components/app-page-compose.js',
      'side-scroll.js',
    ]) {
      const code = readFileSync(resolve(SRC, rel), 'utf8');
      expect(code, `${rel} should use passive: true on scroll`).toMatch(
        /addEventListener\(\s*['"]scroll['"][\s\S]{0,220}passive:\s*true/
      );
    }
  });

  it('app-page-compose syncs gutter scroll immediately inside passive scroll listener (no 1-frame lag)', async () => {
    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({
      compose_yaml: 'services:\n  app:\n    image: alpine\n',
      env_content: '',
      compose_path: '/stacks/demo/compose.yaml',
      env_path: '/stacks/demo/.env',
    });
    const { mountCompose } = await import('../components/app-page-compose.js');
    const panel = document.createElement('div');
    document.body.appendChild(panel);
    const ctl = await mountCompose(panel, { name: 'demo', stack: 'demo' }, {});
    const text = /** @type {HTMLTextAreaElement} */ (panel.querySelector('[data-apc-text]'));
    const gutter = /** @type {HTMLElement} */ (panel.querySelector('[data-apc-gutter]'));
    text.scrollTop = 120;
    text.dispatchEvent(new Event('scroll'));
    expect(gutter.scrollTop).toBe(120);
    text.scrollTop = 240;
    text.dispatchEvent(new Event('scroll'));
    expect(gutter.scrollTop).toBe(240);
    ctl.dispose();
  });
});

describe('UX Wave 2 Pod E: Mobile edge swipe-back, bottom sheet & notification swipe polish', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.className = 'phone-shell';
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.className = '';
    document.body.innerHTML = '';
  });

  it('phone-gestures applies 60fps translate3d drag feedback, clears immediately when onBack closes target, springs back for in-app stepBack, ignores underlying windows when #mobile-bottom-sheet is open, and respects prefers-reduced-motion', async () => {
    const { installEdgeSwipeBack } = await import('../phone-gestures.js');
    const page = document.createElement('div');
    page.className = 'os-window open';
    document.body.appendChild(page);

    let closeOnBack = false;
    const onBack = vi.fn(() => {
      if (closeOnBack) page.classList.remove('open');
    });
    const unsub = installEdgeSwipeBack({ canBack: () => true, onBack });

    // 1) Interactive drag below commit threshold -> live translate3d via RAF, then spring-back and cleanup on transitionend
    page.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 1 }));
    page.dispatchEvent(pointerEv('pointermove', { clientX: 48, clientY: 202, pointerId: 1 }));
    vi.advanceTimersByTime(16);
    expect(page.style.transform).toBe('translate3d(40px, 0, 0)');
    expect(page.hasAttribute('data-kb-edge-swiping')).toBe(true);

    page.dispatchEvent(pointerEv('pointerup', { clientX: 48, clientY: 202, pointerId: 1 }));
    expect(onBack).not.toHaveBeenCalled();
    expect(page.style.transform).toBe('translate3d(0px, 0, 0)');
    expect(page.style.transition).toContain('transform');

    const te = new Event('transitionend');
    Object.defineProperty(te, 'propertyName', { value: 'transform' });
    page.dispatchEvent(te);
    expect(page.style.transform).toBe('');
    expect(page.style.transition).toBe('');
    expect(page.hasAttribute('data-kb-edge-swiping')).toBe(false);

    // 2) Commit where onBack keeps window open (in-app stepBack) -> springs smoothly back to 0px (never 100% off-screen)
    closeOnBack = false;
    page.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 2 }));
    page.dispatchEvent(pointerEv('pointermove', { clientX: 90, clientY: 204, pointerId: 2 }));
    vi.advanceTimersByTime(16);
    expect(page.style.transform).toBe('translate3d(82px, 0, 0)');
    page.dispatchEvent(pointerEv('pointerup', { clientX: 90, clientY: 204, pointerId: 2 }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(page.style.transform).toBe('translate3d(0px, 0, 0)');
    vi.advanceTimersByTime(300);
    expect(page.style.transform).toBe('');
    expect(page.style.transition).toBe('');

    // 3) Commit where onBack closes target -> inline styles cleared IMMEDIATELY (zero stale transform on rapid reopen)
    closeOnBack = true;
    page.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 3 }));
    page.dispatchEvent(pointerEv('pointermove', { clientX: 92, clientY: 202, pointerId: 3 }));
    vi.advanceTimersByTime(16);
    expect(page.style.transform).toBe('translate3d(84px, 0, 0)');
    page.dispatchEvent(pointerEv('pointerup', { clientX: 92, clientY: 202, pointerId: 3 }));
    expect(onBack).toHaveBeenCalledTimes(2);
    expect(page.style.transform).toBe('');
    expect(page.style.transition).toBe('');
    expect(page.hasAttribute('data-kb-edge-swiping')).toBe(false);

    // 4) Reopen page + open #mobile-bottom-sheet.open -> underlying window is NOT dragged
    page.classList.add('open');
    closeOnBack = false;
    const sheet = document.createElement('div');
    sheet.id = 'mobile-bottom-sheet';
    sheet.className = 'mobile-bottom-sheet open';
    document.body.appendChild(sheet);
    page.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 4 }));
    page.dispatchEvent(pointerEv('pointermove', { clientX: 60, clientY: 200, pointerId: 4 }));
    vi.advanceTimersByTime(16);
    expect(page.style.transform).toBe('');
    page.dispatchEvent(pointerEv('pointerup', { clientX: 60, clientY: 200, pointerId: 4 }));
    sheet.remove();

    // 5) Reduced motion -> skips inline drag transform while still committing back
    const origMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue(/** @type {any} */ ({ matches: true }));
    try {
      page.dispatchEvent(pointerEv('pointerdown', { clientX: 8, clientY: 200, pointerId: 5 }));
      page.dispatchEvent(pointerEv('pointermove', { clientX: 95, clientY: 200, pointerId: 5 }));
      vi.advanceTimersByTime(16);
      expect(page.style.transform).toBe('');
      page.dispatchEvent(pointerEv('pointerup', { clientX: 95, clientY: 200, pointerId: 5 }));
      expect(onBack).toHaveBeenCalledTimes(3);
    } finally {
      window.matchMedia = origMatchMedia;
    }
    unsub();
  });

  it('mobile-sheet clears active drag on window blur and settles close on transitionend', async () => {
    const { showBottomSheet } = await import('../mobile-sheet.js');
    const onCancel = vi.fn();
    showBottomSheet({ title: 'Test', items: [{ icon: '•', label: 'Action' }], onCancel });
    const sheet = /** @type {HTMLElement} */ (document.getElementById('mobile-bottom-sheet'));
    const handle = /** @type {HTMLElement} */ (sheet.querySelector('.sheet-handle-bar'));

    handle.dispatchEvent(pointerEv('pointerdown', { clientY: 100, pointerId: 4 }));
    handle.dispatchEvent(pointerEv('pointermove', { clientY: 185, pointerId: 4 }));
    vi.advanceTimersByTime(16);
    expect(sheet.style.transform).toBe('translate3d(0, 85px, 0)');

    // Window blur cleans up drag without dismissing
    window.dispatchEvent(new Event('blur'));
    expect(onCancel).not.toHaveBeenCalled();
    expect(sheet.style.transform).toBe('');

    // Clicking cancel closes and transitionend hides immediately before fallback timeout
    /** @type {HTMLElement} */ (document.getElementById('sheet-cancel-btn')).click();
    expect(onCancel).toHaveBeenCalledTimes(1);
    const te = new Event('transitionend');
    Object.defineProperty(te, 'propertyName', { value: 'transform' });
    sheet.dispatchEvent(te);
    expect(sheet.style.display).toBe('none');
  });

  it('notif-center wireSwipe uses setPointerCapture, RAF-coalesced translate3d, and cleans up on blur', async () => {
    const { wireSwipe } = await import('../components/notif-center/center.js');
    const panel = document.createElement('div');
    panel.innerHTML = `<div class="ncx-card-wrap"><div class="ncx-card"></div><button class="ncx-swipe-btn" tabindex="-1">Done</button></div>`;
    document.body.appendChild(panel);
    wireSwipe(panel);

    const wrap = /** @type {HTMLElement} */ (panel.querySelector('.ncx-card-wrap'));
    const card = /** @type {HTMLElement} */ (panel.querySelector('.ncx-card'));
    card.setPointerCapture = vi.fn();
    card.releasePointerCapture = vi.fn();

    card.dispatchEvent(pointerEv('pointerdown', { clientX: 250, clientY: 20, pointerId: 9 }));
    card.dispatchEvent(pointerEv('pointermove', { clientX: 160, clientY: 20, pointerId: 9 }));
    expect(card.setPointerCapture).toHaveBeenCalledWith(9);
    expect(wrap.classList.contains('is-dragging')).toBe(true);
    expect(card.style.transform).toBe('');
    vi.advanceTimersByTime(16);
    expect(card.style.transform).toBe('translate3d(-90px, 0, 0)');

    // Blur cancels cleanly without leaving card open or stuck
    window.dispatchEvent(new Event('blur'));
    expect(card.releasePointerCapture).toHaveBeenCalledWith(9);
    expect(card.style.transform).toBe('');
    expect(wrap.classList.contains('is-dragging')).toBe(false);
    expect(wrap.classList.contains('is-open')).toBe(false);
  });
});

describe('UX Wave 2 Pod E: Player scrubber GPU transform & pointer capture (no transition lag/overshoot)', () => {
  it('player.js uses setPointerCapture, cached dragRect, RAF coalescing, and CSS never transitions transform on the thumb', () => {
    const src = readFileSync(resolve(SRC, 'components/player/player.js'), 'utf8');
    const css = readFileSync(resolve(SRC, 'styles/25-mobile-ergonomics.css'), 'utf8');
    expect(src).toContain('scrubEl.setPointerCapture?.(pointerId)');
    expect(src).toContain('progressBarEl.style.transform = `scaleX(${clamped})`');
    expect(src).toContain('translate3d(${(clamped * trackWidth).toFixed(1)}px, -50%, 0) translateX(-50%)');
    expect(src).toContain('dragRaf = requestAnimationFrame(applyDragFrame)');
    expect(css).toContain('transition: scale 0.15s ease;');
    expect(css).toMatch(
      /\.quicklook-video-scrub-container\.is-dragging \.quicklook-video-scrub-thumb\s*\{\s*transition:\s*none;/
    );
  });
});

describe('UX Wave 2 Pod E: Photos scrubber flushes final pointermove on immediate pointerup', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('jumps to the final pointermove coordinate even when pointerup fires before RAF runs', async () => {
    const { mountScrubber } = await import('../components/photos-app/scrubber.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    const ac = new AbortController();
    const jumped = [];
    const months = [
      { key: '2026-01', top: 0, height: 1000 },
      { key: '2025-01', top: 1000, height: 1000 },
    ];
    mountScrubber(host, {
      months: () => months,
      total: () => 2000,
      title: (k) => k,
      jump: (y) => jumped.push(Math.round(y)),
      toMonth: () => {},
      signal: ac.signal,
    });
    const rail = /** @type {HTMLElement} */ (host.querySelector('[data-pa-rail]'));
    Object.defineProperty(rail, 'clientHeight', { value: 400, configurable: true });
    rail.getBoundingClientRect = () => /** @type {DOMRect} */ ({ top: 0, left: 0, width: 24, height: 400 });
    rail.setPointerCapture = vi.fn();
    rail.releasePointerCapture = vi.fn();

    rail.dispatchEvent(pointerEv('pointerdown', { clientY: 100, pointerId: 11 }));
    expect(jumped[jumped.length - 1]).toBe(500);

    // Fast drag + immediate pointerup BEFORE requestAnimationFrame fires
    rail.dispatchEvent(pointerEv('pointermove', { clientY: 360, pointerId: 11 }));
    expect(jumped[jumped.length - 1]).toBe(500);
    rail.dispatchEvent(pointerEv('pointerup', { clientY: 360, pointerId: 11 }));
    expect(jumped[jumped.length - 1]).toBe(1800);
    expect(rail.releasePointerCapture).toHaveBeenCalledWith(11);
    ac.abort();
  });
});
