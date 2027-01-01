// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_DOCK_PREFS,
  DEFAULT_NAVBAR_H,
  clampFloatingRect,
  computeWorkArea,
  readDockPrefsFromStorage,
  resolveEffectiveRect,
} from '../window-geometry.js';
import {
  DockManager,
  OPEN_WINDOWS_KEY,
  applySavedBounds,
  clearMobileInlineBounds,
  initDockSettingsControls,
  initSnapAssistFlyout,
  restoreOpenWindowsState,
  restoreWindowsAfterWiden,
  saveOpenWindowsState,
  saveWindowBounds,
  setWindowRestorationComplete,
} from '../components/dock.js';
import * as dockModule from '../components/dock.js';
import {
  OWNER_KEY,
  TAB_SESSION_KEY,
  WIN_SEED_KEY,
  clampWindowsIntoView,
  windowSession,
} from '../components/dock/window-state.js';
import { KNOWN_APPS } from '../components/dock/apps.js';
import { claimTabLock, migrateLegacySession } from '../window-session.js';
import { KibotoEventBus } from '../event-bus.js';
import { getAuthProfileReady, hideUnusable, setAuthProfileReady } from '../route-access.js';
import { sayLock } from '../components/lock-sync.js';
import { finishSignIn, initAuth, lockDesktop } from '../components/auth.js';
import { auth } from '../api.js';
import { fetchCurrentProfile, setCurrentUser } from '../components/session.js';
import { lazyWindow } from '../lazy-windows.js';

const ROOT = resolve(process.cwd(), 'frontend/src');
const readSrc = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

function setUser(user) {
  setCurrentUser(user);
  hideUnusable(document.body, user);
}

function resetStorage() {
  localStorage.clear();
  sessionStorage.clear();
}

describe('PR 1: Zero-import leaf geometry projector (window-geometry.js)', () => {
  it('has zero import statements', () => {
    const src = readSrc('window-geometry.js');
    expect(src).not.toMatch(/^\s*import\s+/m);
  });

  it('reads exact dock localStorage keys and falls back cleanly', () => {
    const store = new Map([
      ['kiboto_dock_position', 'left'],
      ['kiboto_dock_size', 'large'],
      ['kiboto_dock_scale', '1.6'],
      ['kiboto_dock_autohide', 'true'],
    ]);
    const prefs = readDockPrefsFromStorage({ getItem: (k) => store.get(k) ?? null });
    expect(prefs).toEqual({ position: 'left', size: 'large', scale: 1.6, autohide: true });

    const invalid = readDockPrefsFromStorage({
      getItem: (k) =>
        ({
          kiboto_dock_position: 'right',
          kiboto_dock_size: 'xl',
          kiboto_dock_scale: 'NaN',
          kiboto_dock_autohide: 'false',
        })[k] ?? null,
    });
    expect(invalid).toEqual(DEFAULT_DOCK_PREFS);

    const throwing = readDockPrefsFromStorage({
      getItem() {
        throw new Error('denied');
      },
    });
    expect(throwing).toEqual(DEFAULT_DOCK_PREFS);
  });

  it('computes work area for bottom, left, top, sizes, autohide, and custom navbarH', () => {
    const vp = { w: 1440, h: 900 };
    expect(computeWorkArea(vp, { position: 'bottom', size: 'medium', autohide: false })).toMatchObject({
      left: 8,
      top: DEFAULT_NAVBAR_H,
      width: 1424,
      height: 776,
    });
    expect(computeWorkArea(vp, { position: 'bottom', size: 'large', autohide: false })).toMatchObject({
      left: 8,
      top: 48,
      width: 1424,
      height: 764,
    });
    expect(computeWorkArea(vp, { position: 'bottom', size: 'small', autohide: false })).toMatchObject({
      left: 8,
      top: 48,
      width: 1424,
      height: 784,
    });
    expect(computeWorkArea(vp, { position: 'left', size: 'large', autohide: false })).toMatchObject({
      left: 96,
      top: 48,
      width: 1336,
      height: 836,
    });
    expect(computeWorkArea(vp, { position: 'left', size: 'small', autohide: false }).left).toBe(72);
    expect(computeWorkArea(vp, { position: 'top', size: 'medium', autohide: false }, 52)).toMatchObject({
      left: 8,
      top: 124,
      width: 1424,
      height: 760,
    });
    expect(computeWorkArea(vp, { position: 'top', size: 'small', autohide: false }).top).toBe(112);
    expect(computeWorkArea(vp, { position: 'top', size: 'large', autohide: false }).top).toBe(132);
    expect(computeWorkArea(vp, { position: 'bottom', size: 'medium', autohide: true })).toMatchObject({
      left: 8,
      top: 48,
      width: 1424,
      height: 836,
    });
  });

  it('clamps floating rects across all 4 edges without mutating input', () => {
    const wa = computeWorkArea({ w: 1016, h: 724 }, { position: 'bottom', size: 'medium', autohide: false });
    const input = { left: -900, top: 10, width: 1200, height: 800 };
    const clamped = clampFloatingRect(input, wa);
    expect(clamped.width).toBe(wa.width);
    expect(clamped.height).toBe(wa.height);
    expect(clamped.top).toBe(wa.top);
    expect(clamped.left).toBeGreaterThanOrEqual(wa.left - clamped.width + 96);
    expect(input).toEqual({ left: -900, top: 10, width: 1200, height: 800 });

    const offRightBottom = clampFloatingRect({ left: 2000, top: 2000, width: 400, height: 300 }, wa);
    expect(offRightBottom.left).toBe(wa.right - 96);
    expect(offRightBottom.top).toBe(wa.bottom - 96);

    const centered = clampFloatingRect({ width: 500, height: 300 }, wa);
    expect(centered).toEqual({
      left: Math.round(wa.left + (wa.width - 500) / 2),
      top: Math.round(wa.top + (wa.height - 300) / 2),
      width: 500,
      height: 300,
    });
  });

  it('projects floating and all 7 snap/maximize zones while keeping preferredRect immutable', () => {
    const vp = { w: 1440, h: 900 };
    const prefs = { position: 'bottom', size: 'medium', autohide: false };
    const preferred = { left: 120.4, top: 90.6, width: 800.2, height: 500.7 };
    const floating = resolveEffectiveRect({ preferredRect: preferred }, vp, prefs);
    expect(floating).toEqual({ left: 120, top: 91, width: 800, height: 501, snapped: '', maximized: false });
    expect(preferred).toEqual({ left: 120.4, top: 90.6, width: 800.2, height: 500.7 });

    const zones = ['maximize', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right'];
    const rects = Object.fromEntries(
      zones.map((snapped) => [snapped, resolveEffectiveRect({ preferredRect: preferred, snapped }, vp, prefs)])
    );
    expect(rects.maximize).toEqual({
      left: 8,
      top: 48,
      width: 1424,
      height: 776,
      snapped: 'maximize',
      maximized: true,
    });
    expect(rects.left.width).toBe(708);
    expect(rects.right.left).toBe(rects.left.left + rects.left.width + 8);
    expect(rects['top-left'].height).toBe(384);
    expect(rects['bottom-right'].top).toBe(rects['top-right'].top + rects['top-right'].height + 8);
    expect(resolveEffectiveRect({ preferredRect: preferred, maximized: true }, vp, prefs)).toEqual(rects.maximize);
    expect(preferred).toEqual({ left: 120.4, top: 90.6, width: 800.2, height: 500.7 });
  });
});

describe('PR 1: Dock exports snapshot, hover preview lazy-split & lazy controls/snap-assist', () => {
  it('preserves every export name, function arity, and window global in dock/exports.txt', () => {
    const snap = readFileSync(resolve(ROOT, '__tests__/__snapshots__/dock/exports.txt'), 'utf8')
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    for (const line of snap) {
      const [key, spec] = line.split(': ');
      if (key.startsWith('window.')) {
        const name = key.slice('window.'.length);
        expect(typeof window[name], key).toBe(spec);
      } else if (spec.startsWith('function(')) {
        const arity = Number(spec.slice('function('.length, -1));
        expect(typeof dockModule[key], key).toBe('function');
        expect(dockModule[key].length, `${key}.length`).toBe(arity);
      } else {
        expect(typeof dockModule[key], key).toBe(spec);
      }
    }
  });

  it('lazy-loads dock-settings-controls and snap-assist cleanly', async () => {
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock"></div></div>
      <button class="dock-pos-btn" data-pos="left"></button>
      <button class="dock-size-btn" data-size="large"></button>
      <input type="checkbox" id="dock-magnification-toggle" />
      <input type="range" id="dock-magnification-slider" value="1.5" />
      <span id="dock-magnification-val"></span>
      <input type="checkbox" id="dock-autohide-toggle" />
      <button id="dock-reset-btn"></button>
      <div id="demo-window" class="os-window"><button class="win-btn max-btn"></button></div>
    `;
    await initDockSettingsControls();
    document.querySelector('.dock-pos-btn').click();
    expect(localStorage.getItem('kiboto_dock_position')).toBe('left');
    document.querySelector('.dock-size-btn').click();
    expect(localStorage.getItem('kiboto_dock_size')).toBe('large');
    const magToggle = document.getElementById('dock-magnification-toggle');
    magToggle.checked = false;
    magToggle.dispatchEvent(new Event('change'));
    expect(localStorage.getItem('kiboto_dock_magnification')).toBe('false');
    const autohide = document.getElementById('dock-autohide-toggle');
    autohide.checked = true;
    autohide.dispatchEvent(new Event('change'));
    expect(localStorage.getItem('kiboto_dock_autohide')).toBe('true');

    await initSnapAssistFlyout();
    const flyout = document.getElementById('snap-assist-flyout');
    expect(flyout).not.toBeNull();
    expect(flyout.querySelectorAll('.snap-slot').length).toBe(6);
  });

  it('renders lazyStub and copy hover previews and handles left/top positioning', async () => {
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock"></div></div>
      <div id="copy-toast-status">Copying 3 files</div>
      <div id="copy-toast-pct">42%</div>
      <div id="copy-toast-file">movie.mkv</div>
    `;
    DockManager.windows = {
      notes: { lazyStub: true, el: null, title: 'Notes', icon: '#i-notes', minimized: true, closed: false },
    };
    const btn = document.createElement('button');
    btn.getBoundingClientRect = () => ({ left: 40, top: 300, width: 48, height: 48, right: 88, bottom: 348 });
    document.body.appendChild(btn);

    const { hydrateDockTooltipPreview } = await import('../components/dock/dock-hover-preview.js');
    const restoreSpy = vi.spyOn(DockManager, 'restore').mockImplementation(() => {});
    hydrateDockTooltipPreview(null, {
      dockItem: btn,
      dockPos: 'left',
      wasVisibleForItem: false,
      id: 'notes',
      isRunning: true,
      isMinimized: true,
      title: 'Notes',
      icon: '#i-notes',
      DockManager,
      KNOWN_APPS,
      hideDockTooltip: () => {},
      cancelHide: () => {},
      bringToFront: () => {},
      bellEvents: () => [],
      isEventChecked: () => false,
    });
    const preview = document.getElementById('dock-tooltip-preview-content');
    const row = document.querySelector('#dock-tooltip-app .dkw');
    expect(row.dataset.state).toBe('min');
    row.querySelector('button.dkw-main').click();
    expect(restoreSpy).toHaveBeenCalledWith('notes');

    hydrateDockTooltipPreview(document.getElementById('dock-hover-tooltip'), {
      dockItem: btn,
      dockPos: 'top',
      wasVisibleForItem: false,
      id: 'copy',
      isRunning: true,
      isMinimized: false,
      title: 'Copy',
      icon: '#i-copy',
      DockManager,
      KNOWN_APPS,
      hideDockTooltip: () => {},
      cancelHide: () => {},
      bringToFront: () => {},
      bellEvents: () => [],
      isEventChecked: () => false,
    });
    expect(preview.textContent).toContain('Copying 3 files');
    expect(preview.textContent).toContain('42%');
    restoreSpy.mockRestore();
  });
});

describe('PR 1: TabSessionV3 core, dirty Tier-2 seed, LWW geometry, Web Locks & hydration', () => {
  beforeEach(() => {
    resetStorage();
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    document.documentElement.className = '';
    DockManager.windows = {};
    DockManager.activeId = null;
    windowSession.resetForTesting();
    setUser(null);
    setAuthProfileReady(null);
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 });
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    windowSession.resetForTesting();
    setAuthProfileReady(null);
    setUser(null);
  });

  it('starts unsettled (isWindowRestorationComplete=false) and ignores pre-settlement saves', () => {
    expect(windowSession.phase).toBe('BOOT_SHELLS');
    expect(windowSession.isSettled()).toBe(false);
    expect(windowSession.instanceId).toMatch(/^inst-/);

    const el = document.createElement('div');
    el.id = 'notes-window';
    document.body.appendChild(el);
    DockManager.windows.notes = { el, title: 'Notes', icon: '#i-notes', minimized: false, closed: false };

    saveOpenWindowsState();
    expect(sessionStorage.getItem(TAB_SESSION_KEY)).toBeNull();
    expect(localStorage.getItem(WIN_SEED_KEY)).toBeNull();

    setWindowRestorationComplete(true);
    expect(windowSession.isSettled()).toBe(true);
    saveOpenWindowsState();
    const t1 = windowSession.readTabSession();
    const t2 = windowSession.readWinSeed();
    expect(t1?.v).toBe(3);
    expect(t1?.openApps).toContain('notes');
    expect(t2?.openApps).toContain('notes');
    expect(windowSession.isDirty()).toBe(false);
  });

  it('keeps mirroredHashes strictly in Tier-1 and prevents idle tabs from overwriting Tier-2 seed', () => {
    setWindowRestorationComplete(true);
    const el = document.createElement('div');
    el.id = 'notes-window';
    document.body.appendChild(el);
    DockManager.windows.notes = { el, title: 'Notes', icon: '#i-notes', minimized: false, closed: false };
    windowSession.setMirroredHash('notes', '#/notes/42');
    expect(windowSession.getMirroredHashes()).toEqual({ notes: '#/notes/42' });

    saveOpenWindowsState();
    const t1 = windowSession.readTabSession();
    const t2 = windowSession.readWinSeed();
    expect(t1.mirroredHashes).toEqual({ notes: '#/notes/42' });
    expect(t2.mirroredHashes).toBeUndefined();

    // Another tab updates Tier-2 seed while this tab is idle (_dirty === false)
    localStorage.setItem(
      WIN_SEED_KEY,
      JSON.stringify({
        v: 3,
        tabId: 'tab-other',
        openApps: ['photos'],
        zOrder: ['photos'],
        windows: { photos: { id: 'photos' } },
      })
    );
    // A ResizeObserver measurement after hydration must not claim the other tab's layout,
    // either immediately or when the current page is hidden.
    saveWindowBounds('notes', { width: 640, height: 480 }, { passive: true });
    expect(windowSession.readWinGeom().notes.preferredRect).toMatchObject({ width: 640, height: 480 });
    expect(windowSession.isDirty()).toBe(false);
    expect(windowSession.readWinSeed().openApps).toEqual(['photos']);
    window.dispatchEvent(new Event('pagehide'));
    expect(windowSession.readWinSeed().openApps).toEqual(['photos']);
    expect(windowSession.readTabSession().openApps).toEqual(['notes']);

    windowSession.setMirroredHash('notes', '');
    expect(windowSession.getMirroredHashes()).toEqual({});
  });

  it('merges Tier-2 geometry per-app with LWW updatedAt and keeps preferredRect immutable when snapped/maximized', () => {
    const t1 = 1000;
    const t2 = 2000;
    const g1 = windowSession.mergeWinGeom('editor-window', { left: 100.4, top: 80.6, width: 900.2, height: 600.8 }, t2);
    expect(g1.preferredRect).toEqual({ left: 100, top: 81, width: 900, height: 601 });

    // Stale write must NOT overwrite newer timestamp
    const stale = windowSession.mergeWinGeom('editor', { left: 50, top: 50, width: 500, height: 400 }, t1);
    expect(stale.preferredRect).toEqual({ left: 100, top: 81, width: 900, height: 601 });

    // Sibling app does not clobber editor
    windowSession.mergeWinGeom('notes', { left: 200, top: 120, width: 700, height: 500 }, t2 + 10);
    const all = windowSession.readWinGeom();
    expect(all.editor.preferredRect.width).toBe(900);
    expect(all.notes.preferredRect.width).toBe(700);

    // Snapping / maximizing keeps preferredRect intact
    const snapped = windowSession.mergeWinGeom(
      'editor',
      { left: 8, top: 48, width: 1424, height: 776, snapped: 'maximize', maximized: true },
      t2 + 50
    );
    expect(snapped.maximized).toBe(true);
    expect(snapped.snapped).toBe('maximize');
    expect(snapped.preferredRect).toEqual({ left: 100, top: 81, width: 900, height: 601 });
  });

  it('restores a wide Settings window where its first frame was painted', () => {
    const rect = { left: 200, top: 124, width: 1240, height: 732 };
    saveWindowBounds('management', rect);
    const win = document.createElement('div');
    applySavedBounds(win, 'management');
    for (const [key, value] of Object.entries(rect)) expect(win.style[key]).toBe(`${value}px`);
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 });
    applySavedBounds(win, 'management');
    expect(win.style.left).toBe('40px');
    expect(win.style.width).toBe('1240px');
  });

  it('canonicalizes all window ID aliases and preserves Front Panel (#fsapp-window) size while stripping #console-window size', () => {
    expect(windowSession.canonicalWindowId('file-manager-window')).toBe('fm');
    expect(windowSession.canonicalWindowId('file-manager-window-3')).toBe('fm-3');
    expect(windowSession.canonicalWindowId('fsapp-window')).toBe('console');
    expect(windowSession.canonicalWindowId('my-apps-window')).toBe('myapps');
    expect(windowSession.canonicalWindowId('jobs-app-window')).toBe('jobs');
    expect(windowSession.canonicalWindowId('notif-center-panel')).toBe('notif');
    expect(windowSession.canonicalWindowId('smart-modal-window')).toBe('smart');

    saveWindowBounds('fsapp-window', { left: 140, top: 100, width: 920, height: 610 });

    const fsapp = document.createElement('div');
    fsapp.id = 'fsapp-window';
    document.body.appendChild(fsapp);
    applySavedBounds(fsapp, 'console');
    expect(fsapp.style.width).toBe('920px');
    expect(fsapp.style.height).toBe('610px');

    const legacyConsole = document.createElement('div');
    legacyConsole.id = 'console-window';
    legacyConsole.style.width = '800px';
    legacyConsole.style.height = '400px';
    document.body.appendChild(legacyConsole);
    applySavedBounds(legacyConsole, 'console');
    expect(legacyConsole.style.width).toBe('');
    expect(legacyConsole.style.height).toBe('');

    clearMobileInlineBounds(fsapp);
    expect(fsapp.style.width).toBe('');
    fsapp.classList.add('os-window');
    fsapp.getBoundingClientRect = () => ({ left: 1410, top: 860, width: 500, height: 400, right: 1910, bottom: 1260 });
    clampWindowsIntoView(80);
    expect(fsapp.style.left).toBe('940px');
    restoreWindowsAfterWiden();
  });

  it('deduplicates tabId via Web Locks when contested (Duplicate Tab) and falls back cleanly', async () => {
    let releaser = null;
    const freeLocks = {
      request: vi.fn((_name, _opts, cb) => cb({ name: _name })),
    };
    const claimed1 = await claimTabLock('tab-original', {
      locksApi: freeLocks,
      onReleaser: (r) => (releaser = r),
    });
    expect(claimed1).toBe('tab-original');
    expect(typeof releaser).toBe('function');
    releaser();

    windowSession.writeTabSession({ v: 3, tabId: 'tab-dup', windows: { notes: { id: 'notes' } } });
    const held = new Set(['kiboto-tab:tab-dup']);
    const contestedLocks = {
      request: vi.fn((name, _opts, cb) => {
        if (held.has(name)) return Promise.resolve(cb(null));
        held.add(name);
        return Promise.resolve(cb({ name }));
      }),
    };
    const claimed2 = await claimTabLock('tab-dup', { locksApi: contestedLocks, ws: windowSession });
    expect(claimed2).not.toBe('tab-dup');
    expect(claimed2).toMatch(/^tab-/);
    expect(windowSession.readTabSession().tabId).toBe(claimed2);

    const fallback = await claimTabLock('tab-nolock', { locksApi: {} });
    expect(fallback).toBe('tab-nolock');
  });

  it('migrates legacy v1/v2 state losslessly into TabSessionV3', () => {
    const migrated = migrateLegacySession({
      legacyOpen: {
        activeId: 'file-manager-window-2',
        who: 'alice',
        windows: {
          'file-manager-window-2': { open: true, minimized: false, activePath: '/mnt/user/media' },
          management: { open: true, minimized: true, activePane: 'storage' },
          notif: { open: true, minimized: false },
          smart: { open: true, minimized: false },
          diagnostics: { open: true, minimized: false },
        },
      },
      legacyBounds: {
        'file-manager-window-2': { left: 120, top: 80, width: 900, height: 600, snapped: 'left' },
      },
      ownerId: '7',
      who: 'alice',
      tabId: 'tab-mig',
      canonicalIdFn: windowSession.canonicalWindowId,
      appIdFn: (id) => (id.startsWith('fm-') ? 'fm' : id),
    });
    expect(migrated.v).toBe(3);
    expect(migrated.whoId).toBe('7');
    expect(migrated.focusedId).toBe('fm-2');
    expect(migrated.openApps).toEqual(['fm-2', 'management', 'notif']);
    expect(migrated.zOrder).toEqual(['management', 'fm-2']);
    expect(migrated.windows['fm-2'].state).toEqual({ activePath: '/mnt/user/media' });
    expect(migrated.windows['fm-2'].preferredRect).toEqual({ left: 120, top: 80, width: 900, height: 600 });
    expect(migrated.windows['fm-2'].snapped).toBe('left');
    expect(migrated.windows.management.state).toEqual({ activePane: 'storage' });
    expect(migrated.windows.smart).toBeUndefined();
    expect(migrated.windows.diagnostics).toBeUndefined();
  });

  it('prunes unauthorized apps post-auth (canOpen), removes their shells, and launches allowed apps', async () => {
    const launchTerm = vi.fn();
    const launchNotes = vi.fn();
    const origTerm = KNOWN_APPS.terminal;
    const origNotes = KNOWN_APPS.notes;
    KNOWN_APPS.terminal = { ...origTerm, launch: launchTerm };
    KNOWN_APPS.notes = { ...origNotes, launch: launchNotes };

    const termShell = document.createElement('div');
    termShell.className = 'kb-window-shell';
    termShell.dataset.kbShell = '1';
    termShell.dataset.windowId = 'terminal';
    document.body.appendChild(termShell);

    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-rbac',
      whoId: '12',
      who: 'bob',
      openApps: ['terminal', 'notes'],
      zOrder: ['terminal', 'notes'],
      focusedId: 'notes',
      windows: {
        terminal: { id: 'terminal', appId: 'terminal', minimized: false },
        notes: { id: 'notes', appId: 'notes', minimized: false },
      },
    });

    const user = { id: 12, username: 'bob', is_admin: false, scopes: ['notes:read'] };
    setUser(user);
    setAuthProfileReady(Promise.resolve(user));

    try {
      const res = await restoreOpenWindowsState();
      expect(res.status).toBe('settled');
      expect(res.prunedIds).toContain('terminal');
      expect(res.restoredIds).toContain('notes');
      expect(launchTerm).not.toHaveBeenCalled();
      expect(launchNotes).toHaveBeenCalledTimes(1);
      expect(document.querySelector('[data-window-id="terminal"]')).toBeNull();
      expect(await windowSession.ready).toEqual(res);
    } finally {
      KNOWN_APPS.terminal = origTerm;
      KNOWN_APPS.notes = origNotes;
    }
  });

  it('tears down shells WITHOUT wiping Tier-1 on 503/locked and automatically recovers on auth:unlocked', async () => {
    const launchNotes = vi.fn();
    const origNotes = KNOWN_APPS.notes;
    KNOWN_APPS.notes = { ...origNotes, launch: launchNotes };

    const shell = document.createElement('div');
    shell.className = 'kb-window-shell';
    shell.dataset.kbShell = '1';
    shell.dataset.windowId = 'notes';
    document.body.appendChild(shell);

    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-503',
      whoId: '5',
      who: 'alice',
      openApps: ['notes'],
      zOrder: ['notes'],
      focusedId: 'notes',
      windows: { notes: { id: 'notes', appId: 'notes', minimized: false } },
    });

    setAuthProfileReady(Promise.resolve(null));
    try {
      const deferred = await restoreOpenWindowsState();
      expect(deferred.status).toBe('deferred');
      expect(deferred.reason).toBe('auth-unavailable');
      expect(document.querySelector('.kb-window-shell')).toBeNull();
      expect(windowSession.readTabSession()?.openApps).toEqual(['notes']);
      expect(launchNotes).not.toHaveBeenCalled();

      const alice = { id: 5, username: 'alice', is_admin: true, scopes: ['*'] };
      setUser(alice);
      setAuthProfileReady(Promise.resolve(alice));
      KibotoEventBus.emit('auth:unlocked');
      await new Promise((r) => setTimeout(r, 30));
      const recovered = await windowSession.ready;
      expect(recovered.status).toBe('settled');
      expect(launchNotes).toHaveBeenCalledTimes(1);
    } finally {
      KNOWN_APPS.notes = origNotes;
    }
  });

  it('wipes Tier-1, Tier-2, legacy open-windows, and drafts on whoId mismatch', async () => {
    sessionStorage.setItem('kiboto:docs:draft:1', 'secret');
    localStorage.setItem('kiboto_editor_recent_v1:1', 'secret');
    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-a',
      whoId: '1',
      who: 'alice',
      openApps: ['notes'],
      zOrder: ['notes'],
      windows: { notes: { id: 'notes', appId: 'notes', minimized: false } },
    });
    const bob = { id: 2, username: 'bob', is_admin: true, scopes: ['*'] };
    setAuthProfileReady(Promise.resolve(bob));

    const res = await restoreOpenWindowsState();
    expect(res.status).toBe('mismatch');
    expect(sessionStorage.getItem(TAB_SESSION_KEY)).toBeNull();
    expect(localStorage.getItem(WIN_SEED_KEY)).toBeNull();
    expect(sessionStorage.getItem('kiboto:docs:draft:1')).toBeNull();
    expect(localStorage.getItem('kiboto_editor_recent_v1:1')).toBeNull();
  });
});

describe('PR 1: Cross-tab logout, kiboto_desktop_owner, transient 401 & session authProfileReady', () => {
  beforeEach(() => {
    resetStorage();
    document.body.innerHTML =
      '<div id="login-overlay" style="display:none"></div><div id="lock-overlay" style="display:flex"></div>';
    windowSession.resetForTesting();
    setAuthProfileReady(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('writes kiboto_desktop_owner synchronously in finishSignIn and broadcasts cross-tab logout', () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }));
    finishSignIn({ token: 'tok-1', user: { id: 42, username: 'leon', is_admin: true } });
    expect(localStorage.getItem(OWNER_KEY)).toBe('42');

    windowSession.writeTabSession({ v: 3, tabId: 'tab-x', whoId: '42', windows: { notes: { id: 'notes' } } });
    localStorage.setItem(WIN_SEED_KEY, JSON.stringify({ v: 3, whoId: '42', windows: { notes: { id: 'notes' } } }));
    sessionStorage.setItem('kiboto:editor:draft:a', 'hello');
    const shell = document.createElement('div');
    shell.className = 'kb-window-shell';
    document.body.appendChild(shell);

    // Transient 401 (auth.clearToken + auth:required) tears down shells WITHOUT wiping Tier-1 or drafts
    auth.clearToken();
    KibotoEventBus.emit('auth:required');
    expect(document.querySelector('.kb-window-shell')).toBeNull();
    expect(windowSession.readTabSession()?.whoId).toBe('42');
    expect(sessionStorage.getItem('kiboto:editor:draft:a')).toBe('hello');

    // Cross-tab logout via storage event ('kiboto_lock_said' -> 'logout:<ts>') wipes everything and shows login overlay
    initAuth();
    const shell2 = document.createElement('div');
    shell2.className = 'kb-window-shell';
    document.body.appendChild(shell2);

    sayLock('logout');
    window.dispatchEvent(new StorageEvent('storage', { key: 'kiboto_lock_said', newValue: `logout:${Date.now()}` }));
    expect(sessionStorage.getItem(TAB_SESSION_KEY)).toBeNull();
    expect(localStorage.getItem(WIN_SEED_KEY)).toBeNull();
    expect(sessionStorage.getItem('kiboto:editor:draft:a')).toBeNull();
    expect(document.querySelector('.kb-window-shell')).toBeNull();
  });

  it('tracks fetchCurrentProfile() through getAuthProfileReady() for normal, locked, and error responses', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch');
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 9, username: 'dana', is_admin: false }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    const p1 = fetchCurrentProfile();
    expect(getAuthProfileReady()).not.toBeNull();
    const u1 = await p1;
    expect(u1?.username).toBe('dana');
    expect((await getAuthProfileReady())?.id).toBe(9);

    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ username: 'dana', session_locked: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    const u2 = await fetchCurrentProfile();
    expect(u2?.session_locked).toBe(true);
    expect((await getAuthProfileReady())?.session_locked).toBe(true);

    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    const u3 = await fetchCurrentProfile();
    expect(u3).toBeNull();
    expect(await getAuthProfileReady()).toBeNull();
    setUser(null);
  });
});

describe('PR 1: Critical app restore, maximize & guard fixes', () => {
  beforeEach(() => {
    resetStorage();
    document.body.innerHTML = '';
    setUser(null);
  });

  it('removes duplicate wasOpen() auto-launch from lazy-windows.js', () => {
    localStorage.setItem(OPEN_WINDOWS_KEY, JSON.stringify({ windows: { notes: { open: true } } }));
    const loader = vi.fn(() => Promise.resolve({ openNotes: vi.fn() }));
    lazyWindow('openNotes', 'notes', loader);
    expect(loader).not.toHaveBeenCalled();
  });

  it('fixes file-manager.js isOpen/restoring cascade, removes 4 destructive restoreWindowSnap() calls, fixes 3 swapped max args, and guards terminal/contacts with canOpen()', async () => {
    const fmSrc = readSrc('components/file-manager.js');
    expect(fmSrc).toContain('if (!fresh && inst.isOpen() && opts.restoring)');
    expect(fmSrc).toContain('if (fresh && !opts.restoring && !inst.windowEl.style.left && !isCompact())');

    const mainSrc = readSrc('main.js');
    expect(mainSrc).toContain('if (!windowSession.isSettled() || DockManager.windows?.fm) return;');

    for (const [rel, dockId] of [
      ['components/editor-app/editor-app.js', 'editor'],
      ['components/terminal-app/terminal-app.js', 'terminal'],
      ['components/contacts-app/contacts-app.js', 'contacts'],
    ]) {
      const src = readSrc(rel);
      expect(src, `${rel} max args`).toContain(`applyWindowSnap?.(win, 'maximize', DOCK_ID)`);
      expect(src, `${rel} no swapped args`).not.toContain(`applyWindowSnap?.(DOCK_ID, 'maximize'`);
      expect(src, `${rel} no restoreWindowSnap in showWindow`).not.toMatch(
        /function showWindow[\s\S]{0,600}restoreWindowSnap/
      );
    }
    const secSrc = readSrc('components/security-app/security-app.js');
    expect(secSrc).not.toMatch(/function showWindow[\s\S]{0,600}restoreWindowSnap/);

    setUser({ id: 3, username: 'guest', is_admin: false, scopes: ['notes:read'] });
    const { openTerminalApp } = await import('../components/terminal-app/terminal-app.js');
    const { openContactsApp } = await import('../components/contacts-app/contacts-app.js');
    openTerminalApp();
    openContactsApp();
    expect(document.getElementById('terminal-app-window')).toBeNull();
    expect(document.getElementById('contacts-app-window')).toBeNull();
  });
});

describe('PR 1: Adversarial review blocker regressions', () => {
  beforeEach(() => {
    resetStorage();
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"></div></div><div id="login-overlay" style="display:none"></div><div id="lock-overlay" style="display:none"></div>';
    document.documentElement.className = '';
    DockManager.windows = {};
    DockManager.activeId = null;
    windowSession.resetForTesting();
    setUser(null);
    setAuthProfileReady(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    windowSession.resetForTesting();
    setAuthProfileReady(null);
    setUser(null);
  });

  it('clears maximized when unmaximizing via { snapped: "" } so subsequent floating drags update preferredRect', () => {
    windowSession.mergeWinGeom('editor', { left: 100, top: 80, width: 800, height: 500 }, 1000);
    const maxRec = windowSession.mergeWinGeom('editor', { snapped: 'maximize' }, 2000);
    expect(maxRec.maximized).toBe(true);
    expect(maxRec.snapped).toBe('maximize');
    expect(maxRec.preferredRect).toEqual({ left: 100, top: 80, width: 800, height: 500 });

    // Unsnap/unmaximize with only { snapped: '' } (no explicit maximized key)
    const unsnapped = windowSession.mergeWinGeom('editor', { snapped: '' }, 3000);
    expect(unsnapped.snapped).toBe('');
    expect(unsnapped.maximized).toBe(false);
    expect(unsnapped.preferredRect).toEqual({ left: 100, top: 80, width: 800, height: 500 });

    // Subsequent floating drag MUST update preferredRect
    const dragged = windowSession.mergeWinGeom('editor', { left: 260, top: 140 }, 4000);
    expect(dragged.maximized).toBe(false);
    expect(dragged.preferredRect).toEqual({ left: 260, top: 140, width: 800, height: 500 });
  });

  it('avoids Web Lock self-contention on re-hydration and releases prior lock on tabId change', async () => {
    const held = new Set();
    const request = vi.fn((name, _opts, cb) => {
      if (held.has(name)) return Promise.resolve(cb(null));
      held.add(name);
      return Promise.resolve(cb({ name }));
    });
    let currentLocked = '';
    let releaseFn = null;
    const onReleaser = (rel, id) => {
      releaseFn = () => {
        held.delete(`kiboto-tab:${id}`);
        rel();
      };
      currentLocked = id;
    };

    const first = await claimTabLock('tab-self', { locksApi: { request }, onReleaser, lockedTabId: currentLocked });
    expect(first).toBe('tab-self');
    expect(request).toHaveBeenCalledTimes(1);

    // Second claim for same already-locked tabId MUST return immediately without re-requesting Web Lock
    const second = await claimTabLock('tab-self', { locksApi: { request }, onReleaser, lockedTabId: currentLocked });
    expect(second).toBe('tab-self');
    expect(request).toHaveBeenCalledTimes(1);

    // Claiming a different tabId releases the old lock first
    const switched = await claimTabLock('tab-next', {
      locksApi: { request },
      onReleaser,
      lockedTabId: currentLocked,
      onReleaseExisting: () => {
        releaseFn?.();
        currentLocked = '';
      },
    });
    expect(switched).toBe('tab-next');
    expect(held.has('kiboto-tab:tab-self')).toBe(false);
    expect(held.has('kiboto-tab:tab-next')).toBe(true);
  });

  it('deduplicates concurrent restoreOpenWindowsState() runs via monotonic generation guard', async () => {
    const launchNotes = vi.fn();
    const origNotes = KNOWN_APPS.notes;
    KNOWN_APPS.notes = { ...origNotes, launch: launchNotes };

    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-gen',
      whoId: '10',
      who: 'alice',
      openApps: ['notes'],
      zOrder: ['notes'],
      focusedId: 'notes',
      windows: { notes: { id: 'notes', appId: 'notes', minimized: false } },
    });

    /** @type {((u: any) => void) | null} */
    let resolveFirst = null;
    setAuthProfileReady(
      new Promise((r) => {
        resolveFirst = r;
      })
    );

    try {
      const run1 = restoreOpenWindowsState();
      const alice = { id: 10, username: 'alice', is_admin: true, scopes: ['*'] };
      setUser(alice);
      const run2 = restoreOpenWindowsState();
      resolveFirst?.(alice);

      const [r1, r2] = await Promise.all([run1, run2]);
      expect(r1.status).toBe('superseded');
      expect(r2.status).toBe('settled');
      expect(launchNotes).toHaveBeenCalledTimes(1);
    } finally {
      KNOWN_APPS.notes = origNotes;
    }
  });

  it('re-fetches profile on online recovery after 503 instead of reusing stale Promise.resolve(null)', async () => {
    const launchNotes = vi.fn();
    const origNotes = KNOWN_APPS.notes;
    KNOWN_APPS.notes = { ...origNotes, launch: launchNotes };

    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-online',
      whoId: '15',
      who: 'eve',
      openApps: ['notes'],
      zOrder: ['notes'],
      focusedId: 'notes',
      windows: { notes: { id: 'notes', appId: 'notes', minimized: false } },
    });

    let isOnline = false;
    vi.spyOn(window, 'fetch').mockImplementation(() =>
      Promise.resolve(
        isOnline
          ? new Response(JSON.stringify({ id: 15, username: 'eve', is_admin: true, scopes: ['*'] }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            })
          : new Response('service unavailable', { status: 503 })
      )
    );
    await fetchCurrentProfile();
    expect(await getAuthProfileReady()).toBeNull();

    try {
      const deferred = await restoreOpenWindowsState();
      expect(deferred.status).toBe('deferred');
      expect(launchNotes).not.toHaveBeenCalled();

      // Network recovers -> online event must trigger fresh fetchCurrentProfile()
      isOnline = true;
      window.dispatchEvent(new Event('online'));
      await new Promise((r) => setTimeout(r, 40));
      const settled = await windowSession.ready;
      expect(settled.status).toBe('settled');
      expect(launchNotes).toHaveBeenCalledTimes(1);
    } finally {
      KNOWN_APPS.notes = origNotes;
    }
  });

  it('stamps kiboto_desktop_owner via setCurrentUser (covering 2FA) and emits auth:unlocked AFTER updating authProfileReady', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 77, username: 'mfauser', is_admin: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    setCurrentUser({ id: 77, username: 'mfauser', is_admin: true });
    expect(localStorage.getItem(OWNER_KEY)).toBe('77');

    // Lock desktop with stale session_locked profile in authProfileReady
    lockDesktop({ tellServer: false });
    setAuthProfileReady(Promise.resolve({ id: 77, username: 'mfauser', session_locked: true }));

    let profileSeenAtUnlock = null;
    const off = KibotoEventBus.on('auth:unlocked', async () => {
      profileSeenAtUnlock = await getAuthProfileReady();
    });

    finishSignIn({ token: 'tok-mfa', user: { id: 77, username: 'mfauser', is_admin: true } });
    await new Promise((r) => setTimeout(r, 10));
    off();
    expect(profileSeenAtUnlock).toMatchObject({ id: 77, username: 'mfauser' });
    expect(profileSeenAtUnlock?.session_locked).toBeUndefined();
  });
});
