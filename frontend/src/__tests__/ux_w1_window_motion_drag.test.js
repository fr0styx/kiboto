/**
 * UX Smoothness Wave 1 Pod A — Window Lifecycle, GPU FLIP Motion, Drag/Resize,
 * Snap, Dock Magnification, Hover Preview, Desktop Icons & Lasso tests.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { aboveWindows } = await import('../window-focus.js');
const {
  animateWindowClose,
  animateWindowMinimize,
  animateWindowOpen,
  animateWindowRectFLIP,
  animateWindowRestore,
  cancelWindowAnimation,
  windowMotionMode,
} = await import('../components/dock/window-motion.js');
const { DockManager } = await import('../components/dock/dock-manager.js');
const { bringToFront, handleWindowActivation, makeDraggable, makeResizable } =
  await import('../components/dock/window-drag.js');
const { applyWindowSnap, restoreWindowSnap } = await import('../components/dock/snap.js');
const { initSnapAssistFlyout } = await import('../components/dock/snap-assist.js');
const { initWindowKeyboardShortcuts } = await import('../components/dock/shortcuts.js');
const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
const { startDesktopLasso } = await import('../components/dock/lasso.js');
const { applyDockSettings } = await import('../components/dock/dock-settings.js');
const { initParabolicDockMagnification } = await import('../components/dock/dock-settings-controls.js');
const { generatePreviewForWindow, hydrateDockTooltipPreview } =
  await import('../components/dock/dock-hover-preview.js');
const { setWindowRestorationComplete, windowSession } = await import('../components/dock/window-state.js');
const { initStackModal, _resetStackModalForTesting } = await import('../components/stack-modal.js');

const STYLES = resolve(process.cwd(), 'frontend/src/styles');
const readCss = (name) => readFileSync(resolve(STYLES, name), 'utf8');
const nextRaf = () => new Promise((r) => requestAnimationFrame(r));

function ptr(type, x, y, extra = {}) {
  const ev = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(ev, { clientX: x, clientY: y, button: 0, pointerId: 1, pointerType: 'mouse', ...extra });
  return ev;
}

function stubAnimate() {
  const calls = [];
  const orig = Element.prototype.animate;
  Element.prototype.animate = function (keyframes, options) {
    const rec = {
      el: this,
      keyframes,
      options,
      onfinish: null,
      oncancel: null,
      cancelled: false,
      cancel() {
        this.cancelled = true;
        this.oncancel?.();
      },
      finish() {
        this.onfinish?.();
      },
    };
    calls.push(rec);
    return /** @type {any} */ (rec);
  };
  return {
    calls,
    restore() {
      Element.prototype.animate = orig;
    },
  };
}

describe('UX Wave 1 Pod A — Window Motion, Drag/Resize, Snap, Dock & Desktop Icons', () => {
  let origMatchMedia;

  beforeEach(() => {
    origMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn(
      () => /** @type {any} */ ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })
    );
    document.body.innerHTML = '';
    document.body.className = '';
    document.body.removeAttribute('data-performance-mode');
    document.body.style.userSelect = '';
    localStorage.clear();
    sessionStorage.clear();
    DockManager.windows = {};
    DockManager.activeId = null;
    window.DockManager = DockManager;
    DockManager.windowSession = windowSession;
    windowSession.resetForTesting();
    setWindowRestorationComplete(true);
    vi.clearAllMocks();
  });

  afterEach(() => {
    window.matchMedia = origMatchMedia;
    _resetStackModalForTesting();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('windowMotionMode() respects jsdom, reduced-motion, hydration phase, eco mode and full mode', () => {
    // In jsdom without Element.prototype.animate -> 'none'
    expect(windowMotionMode()).toBe('none');

    const waapi = stubAnimate();
    try {
      expect(windowMotionMode()).toBe('full');

      document.body.dataset.performanceMode = 'eco';
      expect(windowMotionMode()).toBe('eco');
      document.body.removeAttribute('data-performance-mode');

      window.matchMedia = vi.fn(() => /** @type {any} */ ({ matches: true }));
      expect(windowMotionMode()).toBe('none');
      window.matchMedia = vi.fn(() => /** @type {any} */ ({ matches: false }));

      DockManager.windowSession = /** @type {any} */ ({ phase: 'HYDRATING' });
      const origPhase = Object.getOwnPropertyDescriptor(windowSession, 'phase');
      Object.defineProperty(windowSession, 'phase', { get: () => 'HYDRATING', configurable: true });
      expect(windowMotionMode()).toBe('none');
      if (origPhase) Object.defineProperty(windowSession, 'phase', origPhase);
    } finally {
      waapi.restore();
    }
  });

  it('animateWindowRectFLIP plays compositor-only transform, drops blur via .window-animating, and cleans up', () => {
    const waapi = stubAnimate();
    try {
      const win = document.createElement('div');
      win.className = 'os-window';
      document.body.appendChild(win);

      let box = { left: 100, top: 80, width: 400, height: 300 };
      win.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ ...box, right: box.left + box.width, bottom: box.top + box.height });

      animateWindowRectFLIP(win, () => {
        box = { left: 8, top: 48, width: 700, height: 800 };
        win.style.left = '8px';
        win.style.top = '48px';
        win.style.width = '700px';
        win.style.height = '800px';
      });

      expect(waapi.calls).toHaveLength(1);
      expect(win.classList.contains('window-animating')).toBe(true);
      expect(win.style.transformOrigin).toBe('top left');
      expect(waapi.calls[0].keyframes[0].transform).toContain('translate3d(92px, 32px, 0)');
      expect(waapi.calls[0].keyframes[1].transform).toBe('none');
      expect(waapi.calls[0].options.duration).toBe(210);

      // Finish cleans up transient class and transform-origin without leaving transition/transform
      waapi.calls[0].finish();
      expect(win.classList.contains('window-animating')).toBe(false);
      expect(win.style.transformOrigin).toBe('');
      expect(win.style.transition).toBe('');

      // Eco mode uses 110ms duration
      document.body.dataset.performanceMode = 'eco';
      animateWindowRectFLIP(win, () => {
        box = { left: 200, top: 120, width: 500, height: 400 };
      });
      expect(waapi.calls[1].options.duration).toBe(110);
      waapi.calls[1].finish();
    } finally {
      waapi.restore();
    }
  });

  it('animateWindowMinimize/Restore compute dock target delta and cancel mid-flight cleanly without invoking stale onDone', () => {
    const waapi = stubAnimate();
    try {
      document.body.innerHTML =
        '<div id="os-dock"><button class="dock-item" data-window-id="notes"></button></div><div id="notes-window" class="os-window"></div>';
      const dockBtn = /** @type {HTMLElement} */ (document.querySelector('[data-window-id="notes"]'));
      const win = /** @type {HTMLElement} */ (document.getElementById('notes-window'));
      dockBtn.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ left: 500, top: 820, width: 48, height: 48, right: 548, bottom: 868 });
      win.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ left: 200, top: 100, width: 400, height: 300, right: 600, bottom: 400 });

      const onMinDone = vi.fn();
      animateWindowMinimize(win, 'notes', onMinDone);
      expect(win.classList.contains('window-animating')).toBe(true);
      expect(win.classList.contains('window-minimizing')).toBe(true);
      // Dock center (524, 844) - Window center (400, 250) = (124, 594)
      expect(waapi.calls[0].keyframes[1].transform).toContain('translate3d(124px, 594px, 0) scale(0.18)');

      // User immediately restores mid-flight: minimize is cancelled and onMinDone MUST NOT fire
      animateWindowRestore(win, 'notes');
      expect(waapi.calls[0].cancelled).toBe(true);
      expect(onMinDone).not.toHaveBeenCalled();
      expect(win.classList.contains('window-minimizing')).toBe(false);
      expect(waapi.calls[1].keyframes[0].transform).toContain('translate3d(124px, 594px, 0) scale(0.18)');
      waapi.calls[1].finish();
      expect(win.classList.contains('window-animating')).toBe(false);

      // Open & Close lifecycle
      animateWindowOpen(win);
      expect(waapi.calls[2].keyframes[0].opacity).toBe(0);
      waapi.calls[2].finish();

      const onCloseDone = vi.fn();
      animateWindowClose(win, onCloseDone);
      waapi.calls[3].finish();
      expect(onCloseDone).toHaveBeenCalledTimes(1);

      // Explicit cancel skips onDone
      const onCloseCancelled = vi.fn();
      animateWindowClose(win, onCloseCancelled);
      cancelWindowAnimation(win);
      expect(onCloseCancelled).not.toHaveBeenCalled();
      expect(win.classList.contains('window-animating')).toBe(false);
    } finally {
      waapi.restore();
    }
  });

  it('snap.js applyWindowSnap/restoreWindowSnap leave no orphaned inline transition', () => {
    const win = document.createElement('div');
    win.id = 'snap-clean-window';
    win.className = 'os-window';
    win.style.left = '120px';
    win.style.top = '90px';
    win.style.width = '500px';
    win.style.height = '380px';
    document.body.appendChild(win);

    applyWindowSnap(win, 'left', 'snap-clean');
    expect(win.style.transition).toBe('');
    restoreWindowSnap(win, 'snap-clean');
    expect(win.style.transition).toBe('');
  });

  it('bringToFront preserves .active-window on #os-dock .dock-item and defers saveOpenWindowsState', async () => {
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock" class="os-dock active"></div></div>
      <div id="notes-window" class="os-window" style="left:120px; top:100px; width:500px; height:400px;"></div>
      <button id="icon-a" class="chassis-hero-box">Icon</button>
    `;
    const win = /** @type {HTMLElement} */ (document.getElementById('notes-window'));
    DockManager.register('notes', win, '#i-notes', 'Notes', false);
    const dockBtn = document.querySelector('#os-dock .dock-item[data-window-id="notes"]');
    expect(dockBtn).not.toBeNull();

    const iconBtn = /** @type {HTMLElement} */ (document.getElementById('icon-a'));
    iconBtn.focus();
    expect(document.activeElement).toBe(iconBtn);

    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
    handleWindowActivation({ target: win, button: 0, clientX: 200, clientY: 200 });

    // Dock item retains .active-window immediately AND window gets .active-window
    expect(dockBtn?.classList.contains('active-window')).toBe(true);
    expect(win.classList.contains('active-window')).toBe(true);
    // Focused desktop icon was blurred
    expect(document.activeElement).not.toBe(iconBtn);
    // Storage write was deferred out of synchronous pointerdown
    expect(setItemSpy).not.toHaveBeenCalled();

    await Promise.resolve();
    expect(setItemSpy).toHaveBeenCalled();
  });

  it('tracks kb-window-interacting, emits window:interact, handles native CSS resize corner, and applies pickup delta immediately', () => {
    const win = document.createElement('div');
    win.id = 'drag-interact-window';
    win.className = 'os-window';
    win.style.left = '100px';
    win.style.top = '100px';
    win.style.width = '500px';
    win.style.height = '400px';
    const header = document.createElement('div');
    win.appendChild(header);
    document.body.appendChild(win);
    win.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 100, top: 100, width: 500, height: 400, right: 600, bottom: 500 });

    const events = [];
    const off = KibotoEventBus.on('window:interact', (p) => events.push(p));

    makeDraggable(win, header, 'drag-interact');
    header.dispatchEvent(ptr('pointerdown', 150, 120));
    // Threshold crossing applies initial curDx/curDy immediately (zero 1-frame pickup lag)
    window.dispatchEvent(ptr('pointermove', 175, 135));
    expect(win.style.transform).toBe('translate3d(25px, 15px, 0px)');
    expect(document.body.classList.contains('kb-window-interacting')).toBe(true);
    expect(document.body.classList.contains('kb-window-dragging')).toBe(true);
    expect(events).toEqual([{ active: true }]);

    window.dispatchEvent(ptr('pointerup', 175, 135));
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
    expect(document.body.classList.contains('kb-window-dragging')).toBe(false);
    expect(win.style.transition).toBe('');
    expect(events).toEqual([{ active: true }, { active: false }]);

    // Native CSS resize corner detection (bottom-right 28x28)
    handleWindowActivation({ target: win, button: 0, clientX: 590, clientY: 490 });
    expect(win.classList.contains('window-resizing')).toBe(true);
    expect(document.body.classList.contains('kb-window-resizing')).toBe(true);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(true);

    window.dispatchEvent(new Event('pointerup'));
    expect(win.classList.contains('window-resizing')).toBe(false);
    expect(document.body.classList.contains('kb-window-resizing')).toBe(false);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);

    // makeResizable clears inline transition on pointerup
    const grip = document.createElement('div');
    grip.className = 'window-resizer-grip';
    win.appendChild(grip);
    makeResizable(win, grip, 'drag-interact');
    grip.dispatchEvent(ptr('pointerdown', 595, 495));
    expect(document.body.classList.contains('kb-window-resizing')).toBe(true);
    window.dispatchEvent(ptr('pointerup', 620, 520));
    expect(win.style.transition).toBe('');
    expect(document.body.classList.contains('kb-window-resizing')).toBe(false);
    off?.();
  });

  it('snap-assist works on .os-window, previews snap zone ghost on slot hover, and shortcuts skip ghost under reduced motion', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <div id="notes-window" class="os-window active-window" data-window-id="notes" style="left:100px; top:100px; width:500px; height:400px;">
        <div class="os-window-header"><button class="win-btn max-btn"></button></div>
      </div>
    `;
    const applySnap = vi.fn();
    initSnapAssistFlyout({
      applyWindowSnap: applySnap,
      keyboardFocused: () => true,
      resolveCanonicalWindowId: () => 'notes',
    });

    const maxBtn = /** @type {HTMLElement} */ (document.querySelector('.win-btn.max-btn'));
    maxBtn.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    vi.advanceTimersByTime(200);
    const flyout = /** @type {HTMLElement} */ (document.getElementById('snap-assist-flyout'));
    expect(flyout.classList.contains('visible')).toBe(true);

    const leftSlot = /** @type {HTMLElement} */ (flyout.querySelector('.snap-slot[data-snap="left"]'));
    leftSlot.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }));
    const ghost = document.getElementById('window-snap-ghost');
    expect(ghost?.classList.contains('visible')).toBe(true);

    leftSlot.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(applySnap).toHaveBeenCalledWith(document.getElementById('notes-window'), 'left', 'notes');
    expect(ghost?.classList.contains('visible')).toBe(false);

    // Shortcuts respect prefersReducedMotion()
    window.matchMedia = vi.fn(() => /** @type {any} */ ({ matches: true }));
    initWindowKeyboardShortcuts();
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ArrowRight', ctrlKey: true, altKey: true, bubbles: true })
    );
    expect(document.getElementById('window-snap-ghost')?.classList.contains('visible')).toBe(false);
    vi.useRealTimers();
  });

  it('desktop icon drag applies translate3d + scale(1.05) without CSS !important lock and settles cleanly', () => {
    document.body.innerHTML = `
      <div id="desktop-icons-container">
        <div id="rb-desktop-icon" class="chassis-hero-box chassis-desktop-icon" style="left:24px; top:77px; width:136px; height:92px;">Trash</div>
      </div>
    `;
    const addSpy = vi.spyOn(HTMLElement.prototype, 'addEventListener');
    initDraggableDesktopIcons();
    // No permanent { passive: false } touchmove listeners on desktop icons
    const passiveFalseTouch = addSpy.mock.calls.filter(
      ([ev, , opts]) => ev === 'touchmove' && typeof opts === 'object' && opts?.passive === false
    );
    expect(passiveFalseTouch).toHaveLength(0);

    const icon = /** @type {HTMLElement} */ (document.getElementById('rb-desktop-icon'));
    icon.dispatchEvent(ptr('pointerdown', 40, 90));
    document.dispatchEvent(ptr('pointermove', 140, 190));
    expect(icon.classList.contains('dragging')).toBe(true);
    expect(icon.style.transform).toContain('translate3d(');
    expect(icon.style.transform).toContain('scale(1.05)');

    document.dispatchEvent(ptr('pointerup', 140, 190));
    expect(icon.classList.contains('dragging')).toBe(false);
    expect(icon.style.transform).toBe('');
    expect(parseInt(icon.style.left, 10)).toBeGreaterThan(24);
  });

  it('lasso uses GPU translate3d, disables user-select during drag, and diffs selected icon classes', async () => {
    document.body.innerHTML = '<div id="desktop"><div class="chassis-hero-box" id="ico-diff"></div></div>';
    const ico = /** @type {HTMLElement} */ (document.getElementById('ico-diff'));
    ico.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 50, top: 50, width: 80, height: 80, right: 130, bottom: 130 });
    const addSpy = vi.spyOn(ico.classList, 'add');

    startDesktopLasso(ptr('pointerdown', 10, 10));
    expect(document.body.style.userSelect).toBe('none');
    const lasso = /** @type {HTMLElement} */ (document.getElementById('desktop-lasso-rect'));
    expect(lasso.style.transform).toContain('translate3d(10px, 10px, 0px)');

    document.dispatchEvent(ptr('pointermove', 100, 100));
    await nextRaf();
    expect(addSpy).toHaveBeenCalledTimes(1);

    // Second move still overlapping must NOT churn classList.add again
    document.dispatchEvent(ptr('pointermove', 110, 110));
    await nextRaf();
    expect(addSpy).toHaveBeenCalledTimes(1);

    document.dispatchEvent(ptr('pointerup', 110, 110));
    expect(document.body.style.userSelect).toBe('');
  });

  it('dock magnification toggles .dock-tracking, uses offsetLeft centers, skips unchanged writes, and disables in Eco mode', async () => {
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"><button class="dock-item" id="d1"></button><button class="dock-item" id="d2"></button></div></div>';
    applyDockSettings('bottom', true, 1.5, 'medium', false, false);
    const dock = /** @type {HTMLElement} */ (document.getElementById('os-dock'));
    const d1 = /** @type {HTMLElement} */ (document.getElementById('d1'));
    const d2 = /** @type {HTMLElement} */ (document.getElementById('d2'));
    dock.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 100, top: 700, width: 200, height: 60, right: 300, bottom: 760 });
    Object.defineProperty(d1, 'offsetParent', { value: dock, configurable: true });
    Object.defineProperty(d1, 'offsetLeft', { value: 10, configurable: true });
    Object.defineProperty(d1, 'offsetWidth', { value: 48, configurable: true });
    Object.defineProperty(d2, 'offsetParent', { value: dock, configurable: true });
    Object.defineProperty(d2, 'offsetLeft', { value: 70, configurable: true });
    Object.defineProperty(d2, 'offsetWidth', { value: 48, configurable: true });

    initParabolicDockMagnification(dock);
    dock.dispatchEvent(new MouseEvent('pointerenter', { bubbles: true }));
    expect(dock.classList.contains('dock-tracking')).toBe(true);

    const setPropSpy = vi.spyOn(d1.style, 'setProperty');
    dock.dispatchEvent(new MouseEvent('pointermove', { clientX: 134, clientY: 724, bubbles: true }));
    await nextRaf();
    expect(setPropSpy).toHaveBeenCalledTimes(1);
    expect(parseFloat(d1.style.getPropertyValue('--dock-item-scale'))).toBeCloseTo(1.5, 2);

    // Same pointer position skips redundant CSS variable write
    dock.dispatchEvent(new MouseEvent('pointermove', { clientX: 134, clientY: 724, bubbles: true }));
    await nextRaf();
    expect(setPropSpy).toHaveBeenCalledTimes(1);

    dock.dispatchEvent(new MouseEvent('pointerleave', { bubbles: true }));
    expect(dock.classList.contains('dock-tracking')).toBe(false);
    expect(d1.style.getPropertyValue('--dock-item-scale')).toBe('1');

    // Eco mode disables magnification
    document.body.dataset.performanceMode = 'eco';
    dock.dispatchEvent(new MouseEvent('pointerenter', { bubbles: true }));
    expect(dock.classList.contains('dock-tracking')).toBe(false);
    dock.dispatchEvent(new MouseEvent('pointermove', { clientX: 134, clientY: 724, bubbles: true }));
    await nextRaf();
    expect(d1.style.getPropertyValue('--dock-item-scale')).toBe('1');
  });

  it('dock hover preview avoids deep-cloning giant windows (>350 nodes) and positions tooltip via --tip-x/--tip-y', () => {
    document.body.innerHTML =
      '<div id="os-dock"><button class="dock-item" data-window-id="giant"></button></div><div id="giant-window" class="os-window"></div>';
    const giant = /** @type {HTMLElement} */ (document.getElementById('giant-window'));
    const frag = document.createDocumentFragment();
    for (let i = 0; i < 360; i++) frag.appendChild(document.createElement('span'));
    giant.appendChild(frag);
    DockManager.windows.giant = { el: giant, icon: '#i-chip', title: 'Giant', minimized: false, closed: false };

    const cloneSpy = vi.spyOn(giant, 'cloneNode');
    const preview = generatePreviewForWindow({
      id: 'giant',
      isRunning: true,
      isMinimized: false,
      title: 'Giant',
      icon: '#i-chip',
      DockManager,
      KNOWN_APPS: {},
      hideDockTooltip: vi.fn(),
      bringToFront: vi.fn(),
      bellEvents: () => [],
      eventView: (e) => e,
      formatTime: () => '',
    });
    expect(cloneSpy).not.toHaveBeenCalled();
    expect(preview?.classList.contains('dock-preview-lightweight')).toBe(true);

    const dockItem = /** @type {HTMLElement} */ (document.querySelector('[data-window-id="giant"]'));
    hydrateDockTooltipPreview(null, {
      dockItem,
      dockPos: 'bottom',
      wasVisibleForItem: false,
      id: 'giant',
      isRunning: true,
      isMinimized: false,
      title: 'Giant',
      icon: '#i-chip',
      DockManager,
      KNOWN_APPS: {},
      hideDockTooltip: vi.fn(),
      cancelHide: vi.fn(),
      bringToFront: vi.fn(),
      bellEvents: () => [],
      isEventChecked: () => false,
      eventView: (e) => e,
      formatTime: () => '',
    });
    const tooltip = /** @type {HTMLElement} */ (document.getElementById('dock-hover-tooltip'));
    expect(tooltip.style.getPropertyValue('--tip-x')).toMatch(/px$/);
    expect(tooltip.style.getPropertyValue('--tip-y')).toMatch(/px$/);
  });

  it('stack-modal.js uses GPU makeDraggable instead of bespoke mousemove left/top drag', () => {
    initStackModal();
    const win = /** @type {any} */ (document.getElementById('stack-inspector-window'));
    expect(win?._draggableInitialized).toBe(true);
  });

  it('CSS sheets enforce GPU-only transitions and remove redundant nested backdrop-filter', () => {
    const studioCss = readCss('05-studio-stage.css');
    expect(studioCss).not.toContain('transform: scale(1.05) !important');
    expect(studioCss).toContain('will-change: transform;');

    const dockCss = readCss('16-dock.css');
    expect(dockCss).toMatch(/\.os-dock\s*\{[^}]*position:\s*relative;/);
    expect(dockCss).toContain('.window-animating');
    expect(dockCss).toContain('.window-closing');
    expect(dockCss).toContain('.dock-tracking');
    expect(dockCss).not.toContain('transform: scale(0.6) translateY(200px)');

    const previewCss = readCss('17-dock-preview.css');
    expect(previewCss).toContain('var(--tip-x');
    expect(previewCss).not.toMatch(/left\s+0\.15s/);

    const snapCss = readCss('22-window-snap.css');
    expect(snapCss).not.toContain('backdrop-filter: blur(16px)');
    expect(snapCss).not.toMatch(/transition-property:[^;]*width/);

    const mgmtCss = readCss('19-management-window.css');
    expect(mgmtCss).toContain('contain: style;');
    expect(mgmtCss).not.toContain('contain: layout');
    expect(mgmtCss).not.toMatch(/\.management-window\s*\{[^}]*transition:[^;]*box-shadow/);

    const mobCss = readCss('25-mobile-ergonomics.css');
    expect(mobCss).toMatch(/\.os-window\s*\{[^}]*contain:\s*style;/);
    expect(mobCss).not.toMatch(/\.os-window\s*\{[^}]*contain:\s*layout/);
    expect(mobCss).toMatch(/\.quicklook-modal\s*\{[^}]*transition-property:\s*transform,\s*opacity;/);

    const glassCss = readCss('35-glass-context-menu.css');
    expect(glassCss).toContain('.active-window:not(.dock-item)');
    expect(glassCss).toContain('transition: opacity 0.14s ease;');
  });

  it('Blocker 1: dock magnification & hover preview never double-count dockRect.left when offsetParent is .os-dock vs .os-dock-container', async () => {
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"><button class="dock-item" id="dc1" data-window-id="notes"></button><button class="dock-item" id="dc2" data-window-id="fm"></button></div></div>';
    applyDockSettings('bottom', true, 1.5, 'medium', false, false);
    const container = /** @type {HTMLElement} */ (document.getElementById('os-dock-container'));
    const dock = /** @type {HTMLElement} */ (document.getElementById('os-dock'));
    const dc1 = /** @type {HTMLElement} */ (document.getElementById('dc1'));
    const dc2 = /** @type {HTMLElement} */ (document.getElementById('dc2'));

    container.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 0, top: 700, width: 1440, height: 60, right: 1440, bottom: 760 });
    dock.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 500, top: 700, width: 200, height: 60, right: 700, bottom: 760 });

    // Case A: offsetParent === dockEl -> offsetLeft is relative to dock (10), true center = 500 + 10 + 24 = 534
    Object.defineProperty(dc1, 'offsetParent', { value: dock, configurable: true });
    Object.defineProperty(dc1, 'offsetLeft', { value: 10, configurable: true });
    Object.defineProperty(dc1, 'offsetWidth', { value: 48, configurable: true });

    // Case B: offsetParent === .os-dock-container -> offsetLeft already includes 500px dock offset (510), true center = 0 + 510 + 24 = 534
    Object.defineProperty(dc2, 'offsetParent', { value: container, configurable: true });
    Object.defineProperty(dc2, 'offsetLeft', { value: 510, configurable: true });
    Object.defineProperty(dc2, 'offsetWidth', { value: 48, configurable: true });

    initParabolicDockMagnification(dock);
    dock.dispatchEvent(new MouseEvent('pointerenter', { bubbles: true }));
    dock.dispatchEvent(new MouseEvent('pointermove', { clientX: 534, clientY: 724, bubbles: true }));
    await nextRaf();

    // Both items peak at 1.5x at clientX=534 (neither double-counted to 1034!)
    expect(parseFloat(dc1.style.getPropertyValue('--dock-item-scale'))).toBeCloseTo(1.5, 2);
    expect(parseFloat(dc2.style.getPropertyValue('--dock-item-scale'))).toBeCloseTo(1.5, 2);

    // Hover preview also computes centerX=534 without double-counting when offsetParent === container
    hydrateDockTooltipPreview(null, {
      dockItem: dc2,
      dockPos: 'bottom',
      wasVisibleForItem: false,
      id: 'fm',
      isRunning: false,
      isMinimized: true,
      title: 'Files',
      icon: '#i-folder',
      DockManager,
      KNOWN_APPS: {},
      hideDockTooltip: vi.fn(),
      cancelHide: vi.fn(),
      bringToFront: vi.fn(),
      bellEvents: () => [],
      isEventChecked: () => false,
      eventView: (e) => e,
      formatTime: () => '',
    });
    const tooltip = /** @type {HTMLElement} */ (document.getElementById('dock-hover-tooltip'));
    const tipX = parseInt(tooltip.style.getPropertyValue('--tip-x'), 10);
    // Centered around 534 with default width 280 -> 534 - 140 = 394 (NOT ~894)
    expect(tipX).toBe(394);
  });

  it('Blocker 2: dock hover preview populates preview content BEFORE measuring tooltip.offsetHeight for --tip-y', () => {
    document.body.innerHTML =
      '<div id="os-dock"><button class="dock-item" data-window-id="home"></button></div><div id="dock-hover-tooltip" class="dock-hover-tooltip"></div>';
    const dock = /** @type {HTMLElement} */ (document.getElementById('os-dock'));
    const dockItem = /** @type {HTMLElement} */ (document.querySelector('[data-window-id="home"]'));
    const tooltip = /** @type {HTMLElement} */ (document.getElementById('dock-hover-tooltip'));

    dock.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 400, top: 800, width: 300, height: 60, right: 700, bottom: 860 });
    dockItem.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 420, top: 806, width: 48, height: 48, right: 468, bottom: 854 });

    // Height is 60 when preview content is empty, 240 once preview content has been inserted
    Object.defineProperty(tooltip, 'offsetHeight', {
      configurable: true,
      get() {
        const preview = tooltip.querySelector('#dock-tooltip-preview-content');
        return preview && preview.childElementCount > 0 ? 240 : 60;
      },
    });
    Object.defineProperty(tooltip, 'offsetWidth', { configurable: true, get: () => 280 });

    hydrateDockTooltipPreview(tooltip, {
      dockItem,
      dockPos: 'bottom',
      wasVisibleForItem: false,
      id: 'home',
      isRunning: true,
      isMinimized: false,
      title: 'Home',
      icon: '#i-globe',
      DockManager,
      KNOWN_APPS: {},
      hideDockTooltip: vi.fn(),
      cancelHide: vi.fn(),
      bringToFront: vi.fn(),
      bellEvents: () => [],
      isEventChecked: () => false,
      eventView: (e) => e,
      formatTime: () => '',
    });

    // Expected: dockRect.top (800) - populated tooltipH (240) - 14 = 546 (NOT 800 - 60 - 14 = 726)
    expect(tooltip.style.getPropertyValue('--tip-y')).toBe('546px');
  });

  it('Blocker 3: native CSS resize ignores corner buttons, cleans up on mouseup & buttons===0, and compact swipe cleans up on blur', () => {
    const win = document.createElement('div');
    win.id = 'corner-guard-window';
    win.className = 'os-window';
    const header = document.createElement('div');
    const cornerBtn = document.createElement('button');
    cornerBtn.textContent = 'Save';
    win.append(header, cornerBtn);
    document.body.appendChild(win);
    win.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 100, top: 100, width: 500, height: 400, right: 600, bottom: 500 });

    // Clicking a button in bottom-right 28x28 corner must NOT activate resize
    handleWindowActivation({ target: cornerBtn, button: 0, clientX: 590, clientY: 490 });
    expect(win.classList.contains('window-resizing')).toBe(false);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);

    // Native resize cleaned up by mouseup (when Chromium swallows pointerup)
    handleWindowActivation({ target: win, button: 0, clientX: 590, clientY: 490 });
    expect(win.classList.contains('window-resizing')).toBe(true);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(true);
    window.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    expect(win.classList.contains('window-resizing')).toBe(false);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);

    // Native resize cleaned up by pointermove with buttons === 0
    handleWindowActivation({ target: win, button: 0, clientX: 592, clientY: 492 });
    expect(win.classList.contains('window-resizing')).toBe(true);
    window.dispatchEvent(ptr('pointermove', 610, 510, { buttons: 0 }));
    expect(win.classList.contains('window-resizing')).toBe(false);
    expect(document.body.classList.contains('kb-window-interacting')).toBe(false);

    // Compact swipe-to-dismiss cleans up on window blur
    const origW = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    try {
      makeDraggable(win, header, 'corner-guard');
      header.dispatchEvent(ptr('pointerdown', 180, 110, { pointerType: 'touch' }));
      expect(win.classList.contains('window-dragging')).toBe(true);
      expect(document.body.classList.contains('kb-window-interacting')).toBe(true);

      window.dispatchEvent(new Event('blur'));
      expect(win.classList.contains('window-dragging')).toBe(false);
      expect(document.body.classList.contains('kb-window-interacting')).toBe(false);
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: origW, configurable: true });
    }
  });

  it('Blocker 4: desktop icon touch long-press attaches non-passive touchmove dynamically during gesture and detaches on end', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <div id="desktop-icons-container">
        <div id="rb-desktop-icon" class="chassis-hero-box chassis-desktop-icon" style="left:24px; top:77px; width:136px; height:92px;">Trash</div>
      </div>
    `;
    const icon = /** @type {HTMLElement} */ (document.getElementById('rb-desktop-icon'));
    const addSpy = vi.spyOn(icon, 'addEventListener');
    initDraggableDesktopIcons();
    // Resting icon has zero permanent non-passive touchmove listeners
    expect(addSpy.mock.calls.filter(([ev]) => ev === 'touchmove')).toHaveLength(0);

    // Touch pointerdown attaches dynamic { passive: false } touchmove
    icon.dispatchEvent(ptr('pointerdown', 50, 100, { pointerType: 'touch' }));
    expect(
      addSpy.mock.calls.filter(
        ([ev, , opts]) => ev === 'touchmove' && typeof opts === 'object' && opts?.passive === false
      )
    ).toHaveLength(1);

    // Before 450ms long press: touchmove does not preventDefault (normal scroll still works)
    const earlyTouch = new Event('touchmove', { bubbles: true, cancelable: true });
    icon.dispatchEvent(earlyTouch);
    expect(earlyTouch.defaultPrevented).toBe(false);

    // After 450ms hold: picked up, touchmove prevents scroll so drag succeeds
    vi.advanceTimersByTime(460);
    expect(icon.classList.contains('dragging')).toBe(true);
    const activeTouch = new Event('touchmove', { bubbles: true, cancelable: true });
    icon.dispatchEvent(activeTouch);
    expect(activeTouch.defaultPrevented).toBe(true);

    // On pointerup: dynamic touchmove listener is removed
    document.dispatchEvent(ptr('pointerup', 50, 100, { pointerType: 'touch' }));
    const afterTouch = new Event('touchmove', { bubbles: true, cancelable: true });
    icon.dispatchEvent(afterTouch);
    expect(afterTouch.defaultPrevented).toBe(false);
    vi.useRealTimers();
  });

  it('Blocker 6: animateWindowRectFLIP maps all 4 corners of newRect to oldRect within 1px for both empty and translate(-50%,-50%) scale(S) finalTf', () => {
    const waapi = stubAnimate();
    try {
      const applyTransformList = (pt, origin, tfStr, boxW, boxH) => {
        const ops = [...tfStr.matchAll(/(translate3d|translate|scale)\(([^)]+)\)/g)];
        let x = pt.x - origin.x;
        let y = pt.y - origin.y;
        // CSS applies transform functions right-to-left
        for (let i = ops.length - 1; i >= 0; i--) {
          const [, fn, rawArgs] = ops[i];
          const args = rawArgs.split(',').map((a) => a.trim());
          if (fn === 'scale') {
            const sx = parseFloat(args[0]);
            const sy = args[1] !== undefined ? parseFloat(args[1]) : sx;
            x *= sx;
            y *= sy;
          } else {
            const parseCoord = (v, dim) => (v.endsWith('%') ? (parseFloat(v) / 100) * dim : parseFloat(v));
            x += parseCoord(args[0], boxW);
            y += parseCoord(args[1] || '0', boxH);
          }
        }
        return { x: x + origin.x, y: y + origin.y };
      };

      const checkCorners = (fromTf, origin, layoutBox, expectedOldRect) => {
        const layoutCorners = [
          { x: layoutBox.left, y: layoutBox.top },
          { x: layoutBox.left + layoutBox.width, y: layoutBox.top },
          { x: layoutBox.left, y: layoutBox.top + layoutBox.height },
          { x: layoutBox.left + layoutBox.width, y: layoutBox.top + layoutBox.height },
        ];
        const mapped = layoutCorners.map((c) =>
          applyTransformList(c, origin, fromTf, layoutBox.width, layoutBox.height)
        );
        const minX = Math.min(...mapped.map((p) => p.x));
        const maxX = Math.max(...mapped.map((p) => p.x));
        const minY = Math.min(...mapped.map((p) => p.y));
        const maxY = Math.max(...mapped.map((p) => p.y));
        expect(Math.abs(minX - expectedOldRect.left)).toBeLessThan(1);
        expect(Math.abs(minY - expectedOldRect.top)).toBeLessThan(1);
        expect(Math.abs(maxX - (expectedOldRect.left + expectedOldRect.width))).toBeLessThan(1);
        expect(Math.abs(maxY - (expectedOldRect.top + expectedOldRect.height))).toBeLessThan(1);
      };

      // Case A: empty finalTf (normal window snap)
      const winA = document.createElement('div');
      document.body.appendChild(winA);
      const oldA = { left: 100, top: 80, width: 400, height: 300 };
      const newA = { left: 8, top: 48, width: 700, height: 800 };
      let curA = oldA;
      winA.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ ...curA, right: curA.left + curA.width, bottom: curA.top + curA.height });
      animateWindowRectFLIP(winA, () => {
        curA = newA;
      });
      checkCorners(waapi.calls[0].keyframes[0].transform, { x: newA.left, y: newA.top }, newA, oldA);
      waapi.calls[0].finish();

      // Case B: console-window style translate(-50%, -50%) scale(1.2)
      const winB = document.createElement('div');
      document.body.appendChild(winB);
      const layoutBoxB = { left: 720, top: 450, width: 712, height: 270 };
      const oldB = { left: 100, top: 120, width: 712, height: 270 };
      const newB = { left: 720 - (712 * 1.2) / 2, top: 450 - (270 * 1.2) / 2, width: 712 * 1.2, height: 270 * 1.2 };
      let curB = oldB;
      winB.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ ...curB, right: curB.left + curB.width, bottom: curB.top + curB.height });
      animateWindowRectFLIP(winB, () => {
        curB = newB;
        winB.style.transform = 'translate(-50%, -50%) scale(1.2)';
      });
      expect(winB.style.transformOrigin).toBe('center center');
      const originB = { x: layoutBoxB.left + layoutBoxB.width / 2, y: layoutBoxB.top + layoutBoxB.height / 2 };
      checkCorners(waapi.calls[1].keyframes[0].transform, originB, layoutBoxB, oldB);
      waapi.calls[1].finish();
    } finally {
      waapi.restore();
    }
  });

  it('Mediums 7, 8, 9: HYDRATING fallback when BOOT_SHELLS, .window-closing pointer/focus guard, and HIDE_WIN_IDS reopen race', () => {
    const waapi = stubAnimate();
    try {
      // Medium 7: BOOT_SHELLS on windowSession must NOT short-circuit DockManager.windowSession.phase === 'HYDRATING'
      setWindowRestorationComplete(false); // sets windowSession.phase = 'BOOT_SHELLS'
      DockManager.windowSession = /** @type {any} */ ({ phase: 'HYDRATING' });
      expect(windowMotionMode()).toBe('none');
      DockManager.windowSession = windowSession;
      setWindowRestorationComplete(true);

      // Medium 8: .window-closing added during close, ignored by aboveWindows(), removed on finish
      const panel = document.createElement('div');
      panel.id = 'notif-center-panel';
      panel.style.zIndex = '1200';
      const other = document.createElement('div');
      other.className = 'os-window';
      other.style.zIndex = '1500';
      document.body.append(panel, other);
      expect(aboveWindows(panel)).toBe(false);

      animateWindowClose(other, vi.fn());
      expect(other.classList.contains('window-closing')).toBe(true);
      expect(aboveWindows(panel)).toBe(true);
      waapi.calls[0].finish();
      expect(other.classList.contains('window-closing')).toBe(false);

      // Medium 9: closing a HIDE_WIN_IDS window and immediately re-opening cancels extraEl close and never hides it
      const vmOverlay = document.createElement('div');
      vmOverlay.id = 'vm-overlay';
      const vmWin = document.createElement('div');
      vmWin.id = 'vm-manager-window';
      document.body.append(vmOverlay, vmWin);
      DockManager.register('vm', vmOverlay, '#i-vm', 'VMs', false);

      DockManager.closeWindow('vm');
      const closeAnimCount = waapi.calls.length;
      expect(closeAnimCount).toBeGreaterThan(1);

      // Immediately reopen vm before close animation completes
      DockManager.register('vm', vmOverlay, '#i-vm', 'VMs', false);
      // Even if a stale finish fires, vm-manager-window MUST stay visible
      for (let i = 1; i < closeAnimCount; i++) waapi.calls[i].finish();
      expect(vmWin.classList.contains('window-minimized')).toBe(false);
      expect(vmWin.style.display).not.toBe('none');
    } finally {
      waapi.restore();
    }
  });

  it('E2E regressions: DockManager.register defers placeIfUnplaced to microtask (preserving app firstOpenSize) and skips animateWindowOpen while isRestoring(id)', async () => {
    const waapi = stubAnimate();
    try {
      // 1. App calls DockManager.register() then sizes & places itself synchronously (like File Explorer)
      const fm = document.createElement('div');
      fm.id = 'file-manager-window';
      fm.className = 'os-window file-manager-window';
      document.body.appendChild(fm);
      fm.getBoundingClientRect = () =>
        /** @type {DOMRect} */ ({ left: 0, top: 0, width: 480, height: 320, right: 480, bottom: 320 });

      DockManager.register('fm', fm, '#i-storage', 'Files', false);
      // Immediately after register(), style.top MUST NOT be stamped yet so the app's own placeIfUnplaced() can size it
      expect(fm.style.top).toBe('');
      fm.style.width = '1024px';
      fm.style.height = '660px';
      fm.style.left = '208px';
      fm.style.top = '100px';
      await Promise.resolve();
      // Microtask placeIfUnplaced respects the app's own placement
      expect(fm.style.width).toBe('1024px');
      expect(fm.style.left).toBe('208px');
      expect(fm.style.top).toBe('100px');

      // 2. Late-restoring window (isRestoring(id) === true even after SETTLED) skips animateWindowOpen
      const callsBefore = waapi.calls.length;
      const mgmtOverlay = document.createElement('div');
      mgmtOverlay.id = 'management-modal-overlay';
      const mgmtWin = document.createElement('div');
      mgmtWin.id = 'management-window';
      mgmtWin.className = 'mgmt-app-window';
      mgmtOverlay.appendChild(mgmtWin);
      document.body.appendChild(mgmtOverlay);
      DockManager.windowSession = /** @type {any} */ ({
        phase: 'SETTLED',
        isRestoring: (id) => id === 'management',
      });
      expect(windowMotionMode('management')).toBe('none');
      DockManager.register('management', mgmtOverlay, '#i-management', 'Settings', false);
      expect(waapi.calls.length).toBe(callsBefore);
    } finally {
      waapi.restore();
    }
  });

  it('keeps transition:none across drag drop commit and excludes desktop OS windows from smart-modal transform transitions', () => {
    const css = readFileSync(resolve(process.cwd(), 'frontend/src/styles/11-fans-smart.css'), 'utf8');
    expect(css).toContain(
      '.smart-modal-backdrop:where(:not(#console-modal-overlay):not(#management-modal-overlay)) .smart-modal-window'
    );
    expect(css).not.toMatch(/^\.smart-modal-backdrop \.smart-modal-window\s*\{/m);

    const dragEl = document.createElement('div');
    dragEl.id = 'management-window';
    dragEl.className = 'smart-modal-window';
    dragEl.style.left = '200px';
    dragEl.style.top = '100px';
    const handle = document.createElement('div');
    dragEl.appendChild(handle);
    document.body.appendChild(dragEl);

    let transitionDuringTransformReset = null;
    dragEl.getBoundingClientRect = () => {
      if (dragEl.style.transform === 'none') {
        transitionDuringTransformReset = dragEl.style.transition;
      }
      return { left: 200, top: 100, right: 800, bottom: 600, width: 600, height: 500, x: 200, y: 100, toJSON() {} };
    };

    const cleanup = makeDraggable(dragEl, handle, 'management');
    try {
      handle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, button: 0, pointerId: 1, clientX: 250, clientY: 120 })
      );
      window.dispatchEvent(
        new PointerEvent('pointermove', { bubbles: true, pointerId: 1, clientX: 410, clientY: 160 })
      );
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 1, clientX: 410, clientY: 160 }));
      expect(transitionDuringTransformReset).toBe('none');
      expect(dragEl.style.transition).toBe('');
      expect(dragEl.style.left).toBe('360px');
      expect(dragEl.style.transform).toBe('none');
    } finally {
      cleanup();
      dragEl.remove();
    }
  });
});
