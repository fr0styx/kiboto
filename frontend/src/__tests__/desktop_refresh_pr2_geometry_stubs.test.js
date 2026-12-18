import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
const tabletCssSrc = readFileSync('frontend/src/styles/14-tablet-overlay.css', 'utf8');
const readSrc = (p) => readFileSync(p, 'utf8');
import mgmtSrc from '../components/management.js?raw';
import fmSrc from '../components/file-manager.js?raw';
import containersSrc from '../components/containers-manager.js?raw';
import vmSrc from '../components/vm-manager.js?raw';
import kibSrc from '../components/kib-window.js?raw';
import videosSrc from '../components/videos/videos-app.js?raw';
import monitorSrc from '../components/monitor-app/monitor-app.js?raw';
import ciSrc from '../components/container-modal.js?raw';
import dockerSrc from '../components/management/docker.js?raw';
import consoleSrc from '../components/dock/console-window.js?raw';
import appsSrc from '../components/dock/apps.js?raw';

import {
  DockManager,
  KNOWN_APPS,
  activeWindowZIndex,
  applyDockSettings,
  applyDeterministicZIndex,
  applyWindowSnap,
  bringToFront,
  evaluateSnapZone,
  getSnapGeometry,
  getWorkspaceInsets,
  initDockSystem,
  initSnapAssistFlyout,
  loadSavedWindowBounds,
  makeDraggable,
  resolveCanonicalWindowId,
  restoreWindowSnap,
  setWindowRestorationComplete,
  syncActiveWindowZIndex,
  toggleWindowMaximize,
} from '../components/dock.js';
import { clampAllWindowsIntoView, initWindowClamping } from '../components/dock/clamp-windows.js';
import { closeStubEntry, isLazyStub, updateStubTitlesOnLangChange } from '../components/dock/minimized-stubs.js';
import { buildStubHoverPreview } from '../components/dock/dock-hover-preview.js';
import {
  initDockSettingsControls,
  initParabolicDockMagnification,
  syncDockSettingsControlsUI,
} from '../components/dock/dock-settings-controls.js';
import { APP_VIEW_OPENERS } from '../components/dock/app-view-openers.js';
import { moveIconWithKeys } from '../components/dock/icon-key-move.js';
import {
  TAB_SESSION_KEY,
  WIN_GEOM_KEY,
  applySavedBounds,
  restoreOpenWindowsState,
  saveOpenWindowsState,
  windowSession,
} from '../components/dock/window-state.js';
import { KibotoEventBus } from '../event-bus.js';
import { aboveWindows, placeIfUnplaced } from '../window-focus.js';

function makeWin(id, cls = 'os-window', rect = { left: 120, top: 100, width: 640, height: 420 }) {
  const el = document.createElement('div');
  el.id = id;
  el.className = cls;
  el.style.position = 'fixed';
  el.style.left = `${rect.left}px`;
  el.style.top = `${rect.top}px`;
  el.style.width = `${rect.width}px`;
  el.style.height = `${rect.height}px`;
  el.style.display = 'flex';
  const hdr = document.createElement('div');
  hdr.className = 'os-window-header';
  const maxBtn = document.createElement('button');
  maxBtn.className = 'win-btn max-btn';
  hdr.appendChild(maxBtn);
  el.appendChild(hdr);
  el.getBoundingClientRect = () => ({
    left: parseFloat(el.style.left) || rect.left,
    top: parseFloat(el.style.top) || rect.top,
    width: parseFloat(el.style.width) || rect.width,
    height: parseFloat(el.style.height) || rect.height,
    right: (parseFloat(el.style.left) || rect.left) + (parseFloat(el.style.width) || rect.width),
    bottom: (parseFloat(el.style.top) || rect.top) + (parseFloat(el.style.height) || rect.height),
    x: parseFloat(el.style.left) || rect.left,
    y: parseFloat(el.style.top) || rect.top,
    toJSON: () => ({}),
  });
  document.body.appendChild(el);
  return { el, hdr, maxBtn };
}

beforeEach(() => {
  localStorage.clear();
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.body.innerHTML =
    '<header class="suite-navbar"></header><div id="os-dock-container"><div id="os-dock"></div></div>';
  DockManager.windows = {};
  DockManager.activeId = null;
  setWindowRestorationComplete(true);
  applyDockSettings('bottom', true, 1.45, 'medium', false, false);
});

afterEach(() => {
  DockManager.windows = {};
  DockManager.activeId = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('PR 2.1: Unified Maximize / Snap, Dock-Inset Math & Canonical IDs', () => {
  it('computes live snap geometries across bottom, left, top, sizes, and autohide', () => {
    // Bottom medium (default)
    const botMax = getSnapGeometry('maximize');
    expect(botMax).toMatchObject({ left: 8, top: 48, width: 1424, height: 776 });

    // Bottom large
    applyDockSettings('bottom', true, 1.45, 'large', false, false);
    expect(getWorkspaceInsets().bottom).toBe(88);

    // Bottom small
    applyDockSettings('bottom', true, 1.45, 'small', false, false);
    expect(getWorkspaceInsets().bottom).toBe(68);

    // Left dock medium: must offset left edge and reclaim bottom height
    applyDockSettings('left', true, 1.45, 'medium', false, false);
    const leftMax = getSnapGeometry('maximize');
    const leftHalf = getSnapGeometry('left');
    const rightHalf = getSnapGeometry('right');
    expect(leftMax.left).toBe(82);
    expect(leftMax.top).toBe(48);
    expect(leftMax.width).toBe(1440 - 82 - 8);
    expect(leftMax.height).toBe(900 - 48 - 16);
    expect(leftHalf.left).toBe(82);
    expect(rightHalf.left).toBe(82 + leftHalf.width + 8);
    expect(rightHalf.left + rightHalf.width).toBe(1440 - 8);

    // Left dock large/small
    applyDockSettings('left', true, 1.45, 'large', false, false);
    expect(getWorkspaceInsets().left).toBe(96);
    applyDockSettings('left', true, 1.45, 'small', false, false);
    expect(getWorkspaceInsets().left).toBe(72);

    // Top dock medium/large/small: must clear navbar + top dock
    applyDockSettings('top', true, 1.45, 'medium', false, false);
    const topMax = getSnapGeometry('maximize');
    expect(topMax.top).toBe(48 + 64 + 8);
    expect(topMax.height).toBe(900 - 120 - 16);
    applyDockSettings('top', true, 1.45, 'large', false, false);
    expect(getWorkspaceInsets().top).toBe(48 + 76 + 8);
    applyDockSettings('top', true, 1.45, 'small', false, false);
    expect(getWorkspaceInsets().top).toBe(48 + 56 + 8);

    // Autohide reclaims full insets
    applyDockSettings('left', true, 1.45, 'large', true, false);
    const autoMax = getSnapGeometry('maximize');
    expect(autoMax).toMatchObject({ left: 8, top: 48, width: 1424, height: 836 });
    expect(getSnapGeometry('invalid-zone')).toBeNull();
  });

  it('evaluates snap zones with live dock insets (corners and edges)', () => {
    applyDockSettings('left', true, 1.45, 'medium', false, false);
    expect(evaluateSnapZone(90, 60)).toBe('top-left');
    expect(evaluateSnapZone(1430, 60)).toBe('top-right');
    expect(evaluateSnapZone(90, 880)).toBe('bottom-left');
    expect(evaluateSnapZone(1430, 880)).toBe('bottom-right');
    expect(evaluateSnapZone(700, 52)).toBe('maximize');
    expect(evaluateSnapZone(90, 450)).toBe('left');
    expect(evaluateSnapZone(1430, 450)).toBe('right');
    expect(evaluateSnapZone(700, 450)).toBeNull();
  });

  it('applies pixel geometry (zero hardcoded bottom-dock calc) and preserves preferredRect across multi-snap & reload', () => {
    applyDockSettings('left', true, 1.45, 'medium', false, false);
    const { el } = makeWin('monitor-window', 'os-window', { left: 180, top: 140, width: 720, height: 480 });
    DockManager.windows['monitor'] = { el, minimized: false, closed: false };

    applyWindowSnap(el, 'left', 'monitor');
    expect(el.dataset.snapped).toBe('left');
    expect(el.style.left).toBe('82px');
    expect(el.style.width).not.toContain('vw');
    expect(el.style.height).not.toContain('vh');

    // Re-snapping to maximize then bottom-right must NOT clobber the original preferredRect
    applyWindowSnap(el, 'maximize', 'monitor');
    applyWindowSnap(el, 'bottom-right', 'monitor');
    expect(JSON.parse(el.dataset.preferredRect)).toEqual({ left: 180, top: 140, width: 720, height: 480 });

    // Simulate reload: clear dataset & RAM cache, restoreWindowSnap recovers preferredRect from localStorage
    delete el.dataset.preferredRect;
    el._preSnapWidth = null;
    el._preSnapHeight = null;

    restoreWindowSnap(el, 'monitor');
    expect(el.dataset.snapped).toBe('');
    expect(el.style.left).toBe('180px');
    expect(el.style.top).toBe('140px');
    expect(el.style.width).toBe('720px');
    expect(el.style.height).toBe('480px');
    const saved = loadSavedWindowBounds()['monitor'];
    expect(saved).toMatchObject({ left: 180, top: 140, width: 720, height: 480, snapped: '' });
  });

  it('reuses saved preferredRect when re-snapping a window after reload (dataset.preferredRect absent)', () => {
    const { el } = makeWin('monitor-window', 'os-window', { left: 190, top: 130, width: 740, height: 490 });
    DockManager.windows['monitor'] = { el, minimized: false, closed: false };

    applyWindowSnap(el, 'left', 'monitor');
    expect(loadSavedWindowBounds()['monitor'].preferredRect).toEqual({ left: 190, top: 130, width: 740, height: 490 });

    // Simulate reload: DOM keeps snapped dimensions & dataset.snapped='left', but dataset.preferredRect & RAM cache are gone
    delete el.dataset.preferredRect;
    el._preSnapWidth = null;
    el._preSnapHeight = null;

    // Re-snapping to maximize must preserve original floating preferredRect, NOT overwrite with left-half rect!
    applyWindowSnap(el, 'maximize', 'monitor');
    expect(JSON.parse(el.dataset.preferredRect)).toEqual({ left: 190, top: 130, width: 740, height: 490 });
    expect(loadSavedWindowBounds()['monitor'].preferredRect).toEqual({ left: 190, top: 130, width: 740, height: 490 });

    restoreWindowSnap(el, 'monitor');
    expect([el.style.left, el.style.top, el.style.width, el.style.height]).toEqual([
      '190px',
      '130px',
      '740px',
      '490px',
    ]);
  });

  it('toggleWindowMaximize toggles standard windows cleanly and explicitly exempts #console-window', () => {
    const { el } = makeWin('management-window', 'mgmt-app-window', { left: 200, top: 110, width: 900, height: 600 });
    expect(toggleWindowMaximize(el, 'management')).toBe(true);
    expect(el.dataset.snapped).toBe('maximize');
    expect(el.style.transform).toBe('none');

    expect(toggleWindowMaximize(el, 'management')).toBe(false);
    expect(el.dataset.snapped).toBe('');
    expect(el.style.transform).toBe('none');
    expect([el.style.left, el.style.top, el.style.width, el.style.height]).toEqual([
      '200px',
      '110px',
      '900px',
      '600px',
    ]);

    // Exempt #console-window (712x270 bezel scale())
    const consoleWin = document.createElement('div');
    consoleWin.id = 'console-window';
    document.body.appendChild(consoleWin);
    const spyConsoleMax = vi.fn(() => {
      consoleWin.dataset.maximized = consoleWin.dataset.maximized === 'true' ? '' : 'true';
    });
    window.toggleConsoleMaximize = spyConsoleMax;
    expect(toggleWindowMaximize(consoleWin, 'console')).toBe(true);
    expect(spyConsoleMax).toHaveBeenCalledTimes(1);
    expect(consoleWin.dataset.snapped || '').toBe('');
    expect(toggleWindowMaximize(null)).toBe(false);
  });

  it('resolves canonical DockManager IDs for drag, shortcuts, and snap-assist flyout', async () => {
    const { el, maxBtn } = makeWin('monitor-window', 'os-window', { left: 140, top: 110, width: 700, height: 460 });
    DockManager.windows['monitor'] = { el, minimized: false, closed: false };
    expect(resolveCanonicalWindowId(el)).toBe('monitor');

    const unreg = document.createElement('div');
    unreg.id = 'containers-manager-window';
    expect(resolveCanonicalWindowId(unreg)).toBe('containers');

    const jobs = document.createElement('div');
    jobs.id = 'jobs-app-window';
    expect(resolveCanonicalWindowId(jobs)).toBe('jobs');

    // Snap-assist flyout resolves canonical dockId ('monitor', never 'monitor-window')
    vi.useFakeTimers();
    await initSnapAssistFlyout();
    maxBtn.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    vi.advanceTimersByTime(200);
    const leftSlot = document.querySelector('#snap-assist-flyout .snap-slot[data-snap="left"]');
    expect(leftSlot).not.toBeNull();
    leftSlot.click();
    vi.useRealTimers();

    expect(el.dataset.snapped).toBe('left');
    expect(loadSavedWindowBounds()['monitor']?.snapped).toBe('left');
    expect(windowSession.readWinGeom()['monitor']?.snapped).toBe('left');
    expect(windowSession.readWinGeom()['monitor-window']).toBeUndefined();
  });

  it('verifies all 6 maximize handlers, 10 stub guards, and tablet CSS snap exemption are wired in source', () => {
    expect(mgmtSrc).toContain("toggleWindowMaximize(win, 'management')");
    expect(mgmtSrc).not.toContain("win.style.transform = 'translate(-50%, -50%)'");
    expect(fmSrc).toContain('toggleWindowMaximize(this.windowEl, this.dockId)');
    expect(containersSrc).toContain("toggleWindowMaximize(containersWindow, 'containers')");
    expect(vmSrc).toContain("toggleWindowMaximize(vmState.window, 'vm')");
    expect(kibSrc).toContain("toggleWindowMaximize(win, 'kib')");
    expect(videosSrc).toContain('toggleWindowMaximize(win, dockId)');

    expect(mgmtSrc).toContain("if (!DockManager.windows['management']?.el)");
    expect(containersSrc).toContain("if (!window.DockManager.windows['containers']?.el)");
    expect(vmSrc).toContain("if (!window.DockManager.windows['vm']?.el)");
    expect(fmSrc).toContain('if (!window.DockManager.windows[this.dockId]?.el)');
    expect(monitorSrc).toContain('if (!d.windows?.[DOCK_ID]?.el)');
    expect(ciSrc).toContain("if (DockManager && !DockManager.windows['container-inspector']?.el)");
    expect(ciSrc).toContain("if (!DockManager.windows?.['container-inspector']?.el)");
    expect(dockerSrc).toContain("if (!DockManager.windows['app-deploy']?.el)");
    expect(consoleSrc).toContain("if (window.DockManager && !window.DockManager.windows['console']?.el)");
    expect(appsSrc).toContain("if (window.DockManager && !window.DockManager.windows['fm']?.el)");
    expect(appsSrc).toContain("if (window.DockManager && !window.DockManager.windows['containers']?.el)");
    expect(appsSrc).toContain("if (window.DockManager && !window.DockManager.windows['vm']?.el)");

    // Remaining 13 app registration guards check ?.el so lazy minimized stubs upgrade cleanly
    for (const [path, snippet] of [
      ['frontend/src/components/activity-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/calendar-app/calendar-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/cameras-app.js', 'if (!dm.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/contacts-app/contacts-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/editor-app/editor-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/jobs-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/kib-window.js', 'if (!dm.windows?.kib?.el)'],
      ['frontend/src/components/my-apps.js', 'if (!dm.windows?.myapps?.el)'],
      ['frontend/src/components/notif-center/settings.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/photos-app/photos-app.js', 'if (!dm.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/security-app/security-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/terminal-app/terminal-app.js', 'if (!d.windows?.[DOCK_ID]?.el)'],
      ['frontend/src/components/videos/videos-app.js', 'if (!d.windows?.[dockId]?.el)'],
    ]) {
      expect(readSrc(path)).toContain(snippet);
    }

    // File Manager idle/open checks treat lazy stubs (el: null) as idle/unopened
    expect(fmSrc).toContain('(!dockWin || dockWin.closed || !dockWin.el)');
    expect(fmSrc).toContain('if (existing) return { inst: existing, fresh: isIdle(existing) };');
    expect(fmSrc).toContain('if (!fresh && inst.isOpen() && opts.restoring) return inst;');
    expect(fmSrc).toContain('window.DockManager?.windows?.[w.dockId]?.el');

    expect(tabletCssSrc).toContain('.os-window:not(.maximized):not([data-snapped])');
  });
});

describe('PR 2.2: Drag Threshold, Double-Click Target Save, Overlay Z-Sync & ResizeObserver Hygiene', () => {
  it('defers titlebar unsnap until > 4px drag threshold (click on snapped titlebar does not unsnap)', () => {
    const { el, hdr } = makeWin('notes-window', 'os-window', { left: 160, top: 120, width: 680, height: 460 });
    makeDraggable(el, hdr, 'notes');
    applyWindowSnap(el, 'left', 'notes');
    const snappedLeft = el.style.left;

    // 0px click + 3px micro-jitter: must stay snapped!
    hdr.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 200, clientY: 60, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 203, clientY: 62, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 203, clientY: 62, bubbles: true }));
    expect(el.dataset.snapped).toBe('left');
    expect(el.style.left).toBe(snappedLeft);

    // Drag > 4px: unsnaps cleanly using preferredRect width/height and saves final floating position
    hdr.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 200, clientY: 60, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 240, clientY: 110, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 300, clientY: 140, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 300, clientY: 140, bubbles: true }));

    expect(el.dataset.snapped).toBe('');
    expect(el.style.width).toBe('680px');
    expect(el.style.height).toBe('460px');
    expect(loadSavedWindowBounds()['notes'].snapped).toBe('');
    expect(loadSavedWindowBounds()['notes'].width).toBe(680);
  });

  it('saves target geometry on titlebar double-click (never mid-transition t=0ms getBoundingClientRect)', () => {
    const { el, hdr } = makeWin('papers-window', 'os-window', { left: 150, top: 120, width: 700, height: 500 });
    makeDraggable(el, hdr, 'papers');

    // Simulate mid-transition getBoundingClientRect still returning old floating rect at t=0ms
    el.getBoundingClientRect = () => ({
      left: 150,
      top: 120,
      width: 700,
      height: 500,
      right: 850,
      bottom: 620,
      x: 150,
      y: 120,
      toJSON: () => ({}),
    });

    hdr.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    const maxGeom = getSnapGeometry('maximize');
    expect(el.dataset.snapped).toBe('maximize');
    expect(loadSavedWindowBounds()['papers']).toMatchObject({
      left: maxGeom.left,
      top: maxGeom.top,
      width: maxGeom.width,
      height: maxGeom.height,
      snapped: 'maximize',
    });

    // Double-click again: even if getBoundingClientRect still reports maximized size at t=0ms, saves floating target!
    el.getBoundingClientRect = () => ({
      left: maxGeom.left,
      top: maxGeom.top,
      width: maxGeom.width,
      height: maxGeom.height,
      right: maxGeom.left + maxGeom.width,
      bottom: maxGeom.top + maxGeom.height,
      x: maxGeom.left,
      y: maxGeom.top,
      toJSON: () => ({}),
    });
    hdr.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(el.dataset.snapped).toBe('');
    expect(loadSavedWindowBounds()['papers']).toMatchObject({
      left: 150,
      top: 120,
      width: 700,
      height: 500,
      snapped: '',
    });
  });

  it('gates ResizeObserver against snapped, compact, and pre-hydration (kbHydrated=0) states', () => {
    vi.useFakeTimers();
    let roCallback = null;
    const OrigRO = window.ResizeObserver;
    window.ResizeObserver = class {
      constructor(cb) {
        roCallback = cb;
      }
      observe() {}
      disconnect() {}
    };
    try {
      const { el, hdr } = makeWin('docs-window', 'os-window', { left: 100, top: 100, width: 800, height: 550 });
      makeDraggable(el, hdr, 'docs');

      // 1. Pre-hydration gate
      el.dataset.kbHydrated = '0';
      roCallback();
      vi.advanceTimersByTime(300);
      expect(loadSavedWindowBounds()['docs']).toBeUndefined();

      // 2. Snapped gate
      el.dataset.kbHydrated = '1';
      el.dataset.snapped = 'maximize';
      roCallback();
      vi.advanceTimersByTime(300);
      expect(loadSavedWindowBounds()['docs']).toBeUndefined();

      // 3. Settled floating desktop window -> persists
      el.dataset.snapped = '';
      roCallback();
      vi.advanceTimersByTime(300);
      expect(loadSavedWindowBounds()['docs']).toMatchObject({ width: 800, height: 550 });
    } finally {
      window.ResizeObserver = OrigRO;
      vi.useRealTimers();
    }
  });

  it('stamps deterministic z-index on both window and parent overlay while strictly excluding #notif-center-panel', () => {
    const overlay = document.createElement('div');
    overlay.id = 'management-modal-overlay';
    overlay.className = 'smart-modal-backdrop';
    const mgmtWin = document.createElement('div');
    mgmtWin.id = 'management-window';
    mgmtWin.className = 'mgmt-app-window';
    overlay.appendChild(mgmtWin);
    document.body.appendChild(overlay);

    expect(applyDeterministicZIndex(mgmtWin, 1025)).toBe(true);
    expect(mgmtWin.style.zIndex).toBe('1025');
    expect(overlay.style.zIndex).toBe('1025');
    expect(syncActiveWindowZIndex(1030)).toBeGreaterThanOrEqual(1030);

    // Next bringToFront must strictly exceed synced topZ
    const { el: other } = makeWin('sync-window', 'os-window');
    bringToFront(other);
    expect(parseInt(other.style.zIndex, 10)).toBeGreaterThan(1030);

    // #notif-center-panel is strictly excluded from desktop zOrder and keeps CSS z-index: 9999
    const notif = document.createElement('div');
    notif.id = 'notif-center-panel';
    document.body.appendChild(notif);
    const zBefore = syncActiveWindowZIndex(0);
    expect(applyDeterministicZIndex(notif, 1050)).toBe(false);
    expect(notif.style.zIndex).toBe('');
    bringToFront(notif);
    expect(notif.style.zIndex).toBe('');
    expect(syncActiveWindowZIndex(0)).toBe(zBefore);
  });

  it('placeIfUnplaced skips hidden/0x0 windows, fixes static-flow r.top>=52, and window-focus sees modal selectors', () => {
    // Hidden window: must not place
    const hidden = document.createElement('div');
    hidden.className = 'os-window';
    hidden.style.display = 'none';
    document.body.appendChild(hidden);
    placeIfUnplaced(hidden);
    expect(hidden.style.left).toBe('');

    // Visible 0x0 unmeasured window: must not stamp bogus 900x600 fallback
    const zero = document.createElement('div');
    zero.className = 'os-window';
    zero.style.display = 'flex';
    zero.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      width: 0,
      height: 0,
      right: 0,
      bottom: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    document.body.appendChild(zero);
    placeIfUnplaced(zero);
    expect(zero.style.left).toBe('');

    // Static-flow window with r.top >= 52: must NOT falsely bail, must switch to fixed & center
    const staticWin = document.createElement('div');
    staticWin.className = 'os-window';
    staticWin.style.display = 'flex';
    staticWin.style.position = 'static';
    staticWin.getBoundingClientRect = () => ({
      left: 0,
      top: 80,
      width: 640,
      height: 420,
      right: 640,
      bottom: 500,
      x: 0,
      y: 80,
      toJSON: () => ({}),
    });
    document.body.appendChild(staticWin);
    placeIfUnplaced(staticWin);
    expect(staticWin.style.position).toBe('fixed');
    expect(staticWin.style.left).toBe('400px');
    expect(parseInt(staticWin.style.top, 10)).toBeGreaterThanOrEqual(56);

    // Modal selectors recognized by aboveWindows
    const notif = document.createElement('div');
    notif.id = 'notif-center-panel';
    notif.style.display = 'flex';
    notif.style.zIndex = '9999';
    const ci = document.createElement('div');
    ci.id = 'container-inspector-window';
    ci.style.display = 'flex';
    ci.style.zIndex = '1001';
    document.body.append(notif, ci);
    expect(aboveWindows(notif)).toBe(true);
    ci.style.zIndex = '10005';
    expect(aboveWindows(notif)).toBe(false);
  });
});

describe('PR 2.3: 4-Edge Multi-Display Clamping & Dock Geometry Re-Projection', () => {
  it('clamps .os-window, #management-window, and .smart-modal-window on all 4 edges without mutating preferredRect', () => {
    applyDockSettings('left', true, 1.45, 'medium', false, false); // left inset = 82, top = 48, bottom = 16
    window.innerWidth = 1024;
    window.innerHeight = 700;

    // 1. Off-left & oversized .os-window
    const { el: osWin } = makeWin('photos-window', 'os-window', { left: -900, top: 10, width: 1200, height: 800 });
    osWin.dataset.preferredRect = JSON.stringify({ left: -900, top: 10, width: 1200, height: 800 });

    // 2. Off-right & off-bottom #management-window with translate
    const { el: mgmtWin } = makeWin('management-window', 'mgmt-app-window', {
      left: 1200,
      top: 800,
      width: 600,
      height: 400,
    });
    mgmtWin.style.transform = ''; // CSS-sheet translate(-50%, -50%) must still be cleared on clamp

    // 3. Off-top .smart-modal-window
    const { el: modalWin } = makeWin('cloud-remote-window', 'smart-modal-window', {
      left: 300,
      top: -40,
      width: 500,
      height: 360,
    });

    clampAllWindowsIntoView();

    // Oversized osWin shrunk in projected style, preferredRect untouched!
    expect(parseInt(osWin.style.width, 10)).toBe(1024 - 82 - 8);
    expect(parseInt(osWin.style.height, 10)).toBe(700 - 48 - 16);
    expect(parseInt(osWin.style.left, 10)).toBeGreaterThanOrEqual(82 - parseInt(osWin.style.width, 10) + 96);
    expect(parseInt(osWin.style.top, 10)).toBeGreaterThanOrEqual(48);
    expect(JSON.parse(osWin.dataset.preferredRect)).toEqual({ left: -900, top: 10, width: 1200, height: 800 });

    // mgmtWin pulled inside right & bottom edges and translate cleared
    expect(parseInt(mgmtWin.style.left, 10)).toBeLessThanOrEqual(1024 - 8 - 96);
    expect(parseInt(mgmtWin.style.top, 10)).toBeLessThanOrEqual(700 - 16 - 96);
    expect(mgmtWin.style.transform).toBe('none');

    // modalWin clamped below navbar
    expect(parseInt(modalWin.style.top, 10)).toBe(48);
  });

  it('re-projects [data-snapped] windows on viewport resize and dock:geometry-changed', () => {
    initWindowClamping();
    const { el } = makeWin('calendar-window', 'os-window', { left: 100, top: 100, width: 700, height: 500 });
    applyWindowSnap(el, 'maximize', 'calendar');
    expect(el.style.left).toBe('8px');

    // Move dock to left -> dock:geometry-changed re-projects snapped window automatically!
    applyDockSettings('left', true, 1.45, 'medium', false, false);
    expect(el.style.left).toBe('82px');
    expect(el.style.width).toBe(`${1440 - 82 - 8}px`);

    // Shrink viewport and fire resize -> re-projects snapped window while keeping preferredRect intact!
    window.innerWidth = 1200;
    window.innerHeight = 760;
    window.dispatchEvent(new Event('resize'));
    expect(el.style.width).toBe(`${1200 - 82 - 8}px`);
    expect(el.style.height).toBe(`${760 - 48 - 16}px`);
    expect(JSON.parse(el.dataset.preferredRect)).toEqual({ left: 100, top: 100, width: 700, height: 500 });
  });
});

describe('PR 2.4: Null-Safe DockManager.registerStub() & Minimized Stubs Lifecycle', () => {
  it('registers null-safe stub, makes minimize a no-op, and deduplicates concurrent hydrateStub calls', async () => {
    let resolveHydrate;
    const hydrateSpy = vi.fn(
      () =>
        new Promise((res) => {
          resolveHydrate = res;
        })
    );

    const rec = DockManager.registerStub('notes', {
      title: 'Project Plan',
      customTitle: true,
      hasUnsavedDraft: false,
      state: { noteId: 42 },
      hydrate: hydrateSpy,
    });
    expect(rec).toMatchObject({
      lazyStub: true,
      el: null,
      minimized: true,
      closed: false,
      title: 'Project Plan',
      customTitle: true,
    });
    expect(isLazyStub(rec)).toBe(true);

    // minimize() is a safe no-op on null-el stubs
    expect(() => DockManager.minimize('notes')).not.toThrow();
    expect(DockManager.windows['notes'].minimized).toBe(true);

    // Concurrent restore / toggle / focusWindow deduplicate to ONE hydrate call
    const p1 = DockManager.restore('notes');
    const p2 = DockManager.toggle('notes');
    const p3 = DockManager.focusWindow('notes');
    expect(p1).toBe(p2);
    expect(p2).toBe(p3);
    expect(hydrateSpy).toHaveBeenCalledTimes(1);
    expect(hydrateSpy).toHaveBeenCalledWith('notes', { noteId: 42 });

    // Completing hydration & registering real element clears lazyStub
    const { el } = makeWin('notes-window', 'os-window');
    DockManager.register('notes', el, '#i-note', 'Project Plan');
    resolveHydrate(el);
    await p1;

    expect(DockManager.windows['notes'].lazyStub).toBe(false);
    expect(DockManager.windows['notes'].el).toBe(el);
    // registerStub never clobbers an already-live open window
    expect(DockManager.registerStub('notes', { title: 'Should Not Clobber' })).toBe(DockManager.windows['notes']);
  });

  it('guards closing stubs with hasUnsavedDraft (sync, async, and window.confirm)', async () => {
    // 1. Sync onConfirmDiscard returning false keeps stub
    const confirmDeny = vi.fn(() => false);
    DockManager.registerStub('editor', { hasUnsavedDraft: true, onConfirmDiscard: confirmDeny });
    DockManager.closeWindow('editor');
    expect(confirmDeny).toHaveBeenCalledTimes(1);
    expect(DockManager.windows['editor']).toBeDefined();

    // 2. Async onConfirmDiscard resolving true removes stub
    DockManager.registerStub('docs', {
      hasUnsavedDraft: true,
      onConfirmDiscard: async () => true,
    });
    DockManager.closeWindow('docs');
    await vi.waitFor(() => expect(DockManager.windows['docs']).toBeUndefined());

    // 3. Fallback window.confirm guard
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    DockManager.registerStub('papers', { hasUnsavedDraft: true });
    DockManager.closeWindow('papers');
    expect(DockManager.windows['papers']).toBeDefined();
    DockManager.closeWindow('papers');
    expect(DockManager.windows['papers']).toBeUndefined();
    expect(confirmSpy).toHaveBeenCalledTimes(2);

    // 4. Clean close on pinned stub marks closed & clears lazyStub
    DockManager.pinApp('monitor');
    DockManager.registerStub('monitor', { hasUnsavedDraft: false });
    DockManager.closeWindow('monitor');
    expect(DockManager.windows['monitor'].closed).toBe(true);
    expect(DockManager.windows['monitor'].lazyStub).toBe(false);
    expect(closeStubEntry(DockManager, 'nonexistent')).toBe(false);
  });

  it('renders hover-preview "↩ Click to Restore" card for stubs and preserves customTitle on lang change', async () => {
    const hydrateSpy = vi.fn(async () => null);
    DockManager.registerStub('fm', {
      title: 'Media Share',
      customTitle: true,
      icon: '#i-storage',
      hydrate: hydrateSpy,
    });
    DockManager.registerStub('monitor', {
      title: 'Old Localized Title',
      customTitle: false,
      icon: '#i-activity',
    });

    // Even if a pre-built hidden #file-manager-window exists in DOM, hover preview shows stub restore card!
    const hiddenFm = document.createElement('div');
    hiddenFm.id = 'file-manager-window';
    hiddenFm.style.display = 'none';
    document.body.appendChild(hiddenFm);

    const fmBtn = document.querySelector('#os-dock [data-window-id="fm"]');
    expect(fmBtn).not.toBeNull();
    await DockManager.showTooltip(fmBtn, 'fm', 'Media Share', '#i-storage', true, false);
    const preview = document.getElementById('dock-tooltip-preview-content');
    const stubCard = preview.querySelector('.dock-preview-stub');
    expect(stubCard).not.toBeNull();
    expect(stubCard.textContent).toContain('↩');
    stubCard.click();
    expect(hydrateSpy).toHaveBeenCalledTimes(1);

    // Direct buildStubHoverPreview check
    const direct = buildStubHoverPreview('monitor', DockManager.windows['monitor'], hydrateSpy);
    direct.click();
    expect(hydrateSpy).toHaveBeenCalledTimes(2);

    // kiboto:lang-changed updates non-custom stub titles and preserves customTitle
    initDockSystem();
    updateStubTitlesOnLangChange(DockManager.windows, KNOWN_APPS);
    expect(DockManager.windows['fm'].title).toBe('Media Share');
    expect(DockManager.windows['monitor'].title).toBe(KNOWN_APPS.monitor.getTitle());

    window.dispatchEvent(new CustomEvent('kiboto:lang-changed'));
    expect(DockManager.windows['fm'].title).toBe('Media Share');
  });

  it('exercises lazy dock-settings-controls and app-view-openers modules cleanly', () => {
    document.body.innerHTML += `
      <button class="dock-pos-btn" data-pos="left"></button>
      <button class="dock-size-btn" data-size="large"></button>
      <input type="checkbox" id="dock-magnification-toggle" />
      <input type="range" id="dock-magnification-slider" value="1.45" />
      <span id="dock-magnification-val"></span>
      <input type="checkbox" id="dock-autohide-toggle" />
      <button id="dock-reset-btn"></button>
    `;
    initDockSettingsControls();
    syncDockSettingsControlsUI();
    initParabolicDockMagnification(document.getElementById('os-dock'));

    document.querySelector('.dock-pos-btn').click();
    expect(getWorkspaceInsets().left).toBeGreaterThan(8);
    document.querySelector('.dock-size-btn').click();
    expect(getWorkspaceInsets().left).toBe(96);

    const ah = /** @type {HTMLInputElement} */ (document.getElementById('dock-autohide-toggle'));
    ah.checked = true;
    ah.dispatchEvent(new Event('change'));
    expect(getWorkspaceInsets().left).toBe(8);

    const mag = /** @type {HTMLInputElement} */ (document.getElementById('dock-magnification-toggle'));
    mag.checked = false;
    mag.dispatchEvent(new Event('change'));

    const slider = /** @type {HTMLInputElement} */ (document.getElementById('dock-magnification-slider'));
    slider.value = '1.6';
    slider.dispatchEvent(new Event('input'));
    slider.dispatchEvent(new Event('change'));

    // APP_VIEW_OPENERS exports expected view tables
    expect(typeof APP_VIEW_OPENERS.fm.bin).toBe('function');
    expect(typeof APP_VIEW_OPENERS.containers.settings).toBe('function');
    expect(typeof APP_VIEW_OPENERS.kib.settings).toBe('function');
    // Lazy icon-key-move module covers arrow keys, Enter settle, and Escape revert
    const icon = document.createElement('div');
    icon.style.left = '24px';
    icon.style.top = '72px';
    document.body.appendChild(icon);
    const settleIcon = vi.fn();
    const ctx = {
      standsAt: (el) => ({ left: parseInt(el.style.left, 10) || 24, top: parseInt(el.style.top, 10) || 72 }),
      maxSpot: () => ({ left: 800, top: 600 }),
      settleIcon,
      ORIGIN_X: 24,
      ORIGIN_Y: 72,
      PITCH_X: 96,
      PITCH_Y: 100,
    };
    moveIconWithKeys(icon, 'fm-icon', ctx);
    icon.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(icon.style.left).toBe('120px');
    icon.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(settleIcon).toHaveBeenCalledWith(icon, 'fm-icon');

    moveIconWithKeys(icon, 'fm-icon', ctx);
    icon.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    icon.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(icon.style.top).toBe('72px');
  });
});

describe('Cross-PR Integration Seams A, B, and C (PR 1 + PR 2)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    DockManager.windows = {};
    DockManager.activeId = null;
    windowSession.resetForTesting();
    setWindowRestorationComplete(false);
    document.body.innerHTML = `<div id="os-dock-container"><div id="os-dock"></div></div>`;
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true });
    applyDockSettings('bottom', false, 1.45, 'normal', false, false);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    windowSession.resetForTesting();
    applyDockSettings('bottom', false, 1.45, 'normal', false, false);
  });

  it('Seam A: applySavedBounds projects snapped windows via live dock insets and stamps preferredRect for post-reload unsnap', () => {
    applyDockSettings('left', false, 1.45, 'large', false, false);
    const insets = getWorkspaceInsets();
    expect(insets.left).toBe(96);

    localStorage.setItem(
      WIN_GEOM_KEY,
      JSON.stringify({
        notes: {
          preferredRect: { left: 210, top: 130, width: 740, height: 510 },
          snapped: 'maximize',
          maximized: true,
          updatedAt: Date.now(),
        },
      })
    );

    const win = document.createElement('div');
    win.id = 'notes-window';
    win.className = 'os-window';
    win.dataset.windowId = 'notes';
    document.body.appendChild(win);

    applySavedBounds(win, 'notes');
    const maxGeom = getSnapGeometry('maximize');
    expect(win.style.left).toBe(`${maxGeom.left}px`);
    expect(win.style.top).toBe(`${maxGeom.top}px`);
    expect(win.style.width).toBe(`${maxGeom.width}px`);
    expect(win.style.height).toBe(`${maxGeom.height}px`);
    expect(win.style.width).not.toContain('calc(');
    expect(JSON.parse(win.dataset.preferredRect || '{}')).toEqual({
      left: 210,
      top: 130,
      width: 740,
      height: 510,
    });

    // Un-snapping after reload restores the exact saved floating preferredRect
    restoreWindowSnap(win, 'notes');
    expect(win.dataset.snapped).toBe('');
    expect(win.style.left).toBe('210px');
    expect(win.style.top).toBe('130px');
    expect(win.style.width).toBe('740px');
    expect(win.style.height).toBe('510px');
  });

  it('Seam B: deterministic async z-order and .active-window focus survive out-of-order chunk arrival', async () => {
    /** @type {Record<string, () => void>} */
    const openers = {};
    vi.spyOn(KNOWN_APPS.notes, 'launch').mockImplementation(() => {
      openers.notes = () => {
        const el = document.createElement('div');
        el.id = 'notes-window';
        el.className = 'os-window';
        document.body.appendChild(el);
        bringToFront(el); // simulates late chunk calling bringToFront
        DockManager.register('notes', el, '#i-notes', 'Notes');
      };
    });
    vi.spyOn(KNOWN_APPS.management, 'launch').mockImplementation(() => {
      openers.management = () => {
        const overlay = document.createElement('div');
        overlay.id = 'management-modal-overlay';
        overlay.className = 'smart-modal-backdrop';
        const win = document.createElement('div');
        win.id = 'management-window';
        win.className = 'mgmt-app-window';
        overlay.appendChild(win);
        document.body.appendChild(overlay);
        bringToFront(win);
        DockManager.register('management', overlay, '#i-sliders', 'Mission Control');
      };
    });
    vi.spyOn(KNOWN_APPS.terminal, 'launch').mockImplementation(() => {
      openers.terminal = () => {
        const el = document.createElement('div');
        el.id = 'terminal-window';
        el.className = 'os-window';
        document.body.appendChild(el);
        bringToFront(el);
        DockManager.register('terminal', el, '#i-terminal', 'Terminal');
      };
    });

    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify({
        v: 3,
        tabId: 'tab-z-test',
        who: '',
        whoId: '',
        openApps: ['notes', 'management', 'terminal'],
        zOrder: ['notes', 'management', 'terminal'],
        focusedId: 'terminal',
        windows: {
          notes: { id: 'notes', appId: 'notes', minimized: false },
          management: { id: 'management', appId: 'management', minimized: false },
          terminal: { id: 'terminal', appId: 'terminal', minimized: false },
        },
        updatedAt: Date.now(),
      })
    );

    await restoreOpenWindowsState();

    // Resolve chunks completely OUT OF ORDER: focused terminal first, then management, then bottom notes last!
    openers.terminal();
    openers.management();
    openers.notes();

    const notesZ = parseInt(document.getElementById('notes-window').style.zIndex, 10);
    const mgmtZ = parseInt(document.getElementById('management-window').style.zIndex, 10);
    const mgmtOverlayZ = parseInt(document.getElementById('management-modal-overlay').style.zIndex, 10);
    const termZ = parseInt(document.getElementById('terminal-window').style.zIndex, 10);

    expect(notesZ).toBe(1000);
    expect(mgmtZ).toBe(1001);
    expect(mgmtOverlayZ).toBe(1001);
    expect(termZ).toBe(1002);
    expect(activeWindowZIndex).toBeGreaterThanOrEqual(1002);

    // .active-window stays strictly on focusedId ('terminal') even though 'notes' arrived last
    expect(document.getElementById('terminal-window').classList.contains('active-window')).toBe(true);
    expect(document.getElementById('notes-window').classList.contains('active-window')).toBe(false);
    expect(document.getElementById('management-window').classList.contains('active-window')).toBe(false);
    expect(DockManager.activeId).toBe('terminal');
  });

  it('Seam C: minimized windows register as lazy stubs on restore without loading chunks and preserve state across reload', async () => {
    const photosLaunch = vi.spyOn(KNOWN_APPS.photos, 'launch').mockImplementation(() => {
      const el = document.createElement('div');
      el.id = 'photos-window';
      el.className = 'os-window';
      document.body.appendChild(el);
      DockManager.register('photos', el, '#i-photo', 'Photos');
    });
    const fmOpen = vi.fn((path, opts) => {
      const el = document.createElement('div');
      el.id = `file-manager-window-${opts?.dockId || 'fm'}`;
      el.className = 'file-manager-window';
      document.body.appendChild(el);
      DockManager.register(opts?.dockId || 'fm', el, '#i-folder', 'Files');
    });
    const prevFmOpen = window.openNewFileManagerWindow;
    window.openNewFileManagerWindow = fmOpen;

    try {
      sessionStorage.setItem(
        TAB_SESSION_KEY,
        JSON.stringify({
          v: 3,
          tabId: 'tab-stub-test',
          who: '',
          whoId: '',
          openApps: ['photos', 'fm-2'],
          zOrder: ['photos', 'fm-2'],
          focusedId: null,
          windows: {
            photos: { id: 'photos', appId: 'photos', title: 'Photos', icon: '#i-photo', minimized: true },
            'fm-2': {
              id: 'fm-2',
              appId: 'fm',
              title: 'Media',
              customTitle: true,
              icon: '#i-folder',
              minimized: true,
              state: { activePath: '/data/media' },
            },
          },
          updatedAt: Date.now(),
        })
      );

      await restoreOpenWindowsState();

      // Zero background chunk launches on reload
      expect(photosLaunch).not.toHaveBeenCalled();
      expect(fmOpen).not.toHaveBeenCalled();
      expect(DockManager.windows.photos?.lazyStub).toBe(true);
      expect(DockManager.windows.photos?.el).toBeNull();
      expect(DockManager.windows['fm-2']?.lazyStub).toBe(true);
      expect(DockManager.windows['fm-2']?.state).toEqual({ activePath: '/data/media' });

      // Saving session again before hydration preserves stub state losslessly
      saveOpenWindowsState();
      const persisted = JSON.parse(sessionStorage.getItem(TAB_SESSION_KEY) || '{}');
      expect(persisted.windows['fm-2']?.minimized).toBe(true);
      expect(persisted.windows['fm-2']?.state).toEqual({ activePath: '/data/media' });
      expect(persisted.windows['fm-2']?.customTitle).toBe(true);

      // Restoring stub hydrates it with its saved activePath
      await DockManager.restore('fm-2');
      expect(fmOpen).toHaveBeenCalledWith('/data/media', expect.objectContaining({ dockId: 'fm-2', restoring: true }));
      expect(DockManager.windows['fm-2']?.lazyStub).toBe(false);
      expect(DockManager.windows['fm-2']?.el).not.toBeNull();

      await DockManager.restore('photos');
      expect(photosLaunch).toHaveBeenCalledTimes(1);
      expect(DockManager.windows.photos?.lazyStub).toBe(false);
    } finally {
      window.openNewFileManagerWindow = prevFmOpen;
    }
  });
});
