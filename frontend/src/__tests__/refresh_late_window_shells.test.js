/**
 * A refresh on a slow machine: a window whose code is still loading when the restore stops waiting
 * keeps its shell and its place in the dock until it is up. Before, its place emptied (and the dock
 * lost its button) at the restore's 2.5 s or the boot's 3 s failsafe, then both came back.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: { put: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn(() => Promise.resolve({})) },
}));

import { KibotoEventBus } from '../event-bus.js';
import {
  TAB_SESSION_KEY,
  claimWindowShells,
  clearAllWindowShells,
  drawWindowShells,
  finishWindowHydrating,
  keepWindowShells,
  readBootDockHints,
  removeWindowShell,
} from '../boot-hints.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { KNOWN_APPS } from '../components/dock/apps.js';
import { restoreOpenWindowsState, windowSession } from '../components/dock/window-state.js';
import '../window-session.js'; // in before the restore asks for it, as on a page that has it cached

const OWNER = 'u-owner-1';
const root = document.documentElement;
const shells = () => [...document.querySelectorAll('[data-kb-shell="1"]')].map((el) => el.dataset.windowId);
const docked = (id) => document.querySelector(`#os-dock .dock-item[data-window-id="${id}"]`);

function win(id, title, left) {
  return {
    id,
    appId: id,
    title,
    icon: '#i-storage',
    preferredRect: { left, top: 80, width: 700, height: 500 },
    snapped: '',
    maximized: false,
    minimized: false,
  };
}

function seed() {
  sessionStorage.setItem(
    TAB_SESSION_KEY,
    JSON.stringify({
      v: 3,
      tabId: 'tab-late',
      whoId: OWNER,
      viewport: { w: 1440, h: 900 },
      openApps: ['fm', 'management'],
      zOrder: ['fm', 'management'],
      focusedId: 'management',
      windows: { fm: win('fm', 'Files', 100), management: win('management', 'Settings', 220) },
      updatedAt: Date.now(),
    })
  );
}

beforeEach(() => {
  vi.useRealTimers();
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  document.body.className = '';
  root.className = 'has-auth-session';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true, writable: true });
  Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true, writable: true });
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  DockManager.windows = {};
  DockManager.activeId = null;
});

afterEach(() => {
  clearAllWindowShells();
  finishWindowHydrating();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('shells the restore has claimed', () => {
  it('outlast the 3 s failsafe; the restore ends the gate and keeps the shells of windows still loading', () => {
    vi.useFakeTimers();
    seed();
    expect(drawWindowShells()).toBe(2);
    claimWindowShells(document);
    vi.advanceTimersByTime(3000);
    expect(shells()).toEqual(['fm', 'management']);
    expect(root.classList.contains('kb-win-hydrating')).toBe(true);

    const done = vi.fn();
    const off = KibotoEventBus.on('boot:shells-done', done);
    expect(keepWindowShells(['management', 'nope', '../x'])).toEqual(['management']);
    expect(shells()).toEqual(['management']);
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);
    expect(done).toHaveBeenCalledTimes(1);
    // the dock keeps the place of the window on its way only
    expect(Object.keys(readBootDockHints()?.windows || {})).toEqual(['management']);

    removeWindowShell('fm'); // not waited for: nothing changes
    expect(done).toHaveBeenCalledTimes(1);
    removeWindowShell('management');
    off();
    expect(shells()).toEqual([]);
    expect(done).toHaveBeenCalledTimes(2);
    expect(readBootDockHints()).toBeNull();
  });

  it('a restore that never ends is cut off after its time; keeping nothing ends at once', () => {
    vi.useFakeTimers();
    seed();
    drawWindowShells();
    claimWindowShells(document, 5000);
    vi.advanceTimersByTime(4999);
    expect(shells()).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(shells()).toEqual([]);
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);

    drawWindowShells();
    claimWindowShells(document, 5000);
    keepWindowShells(['management']);
    const done = vi.fn();
    const off = KibotoEventBus.on('boot:shells-done', done);
    vi.advanceTimersByTime(5000); // the window never came: its shell goes and the dock is told
    off();
    expect(shells()).toEqual([]);
    expect(done).toHaveBeenCalledTimes(1);

    drawWindowShells();
    expect(keepWindowShells([])).toEqual([]);
    expect(shells()).toEqual([]);
    expect(readBootDockHints()).toBeNull();
  });

  it('windowSession.teardownShells keeps the named windows; an event payload is not a list', () => {
    seed();
    drawWindowShells();
    expect(windowSession.teardownShells(['fm'])).toEqual(['fm']);
    expect(shells()).toEqual(['fm']);
    drawWindowShells();
    expect(windowSession.teardownShells({ reason: 'locked' })).toEqual([]);
    expect(shells()).toEqual([]);
  });
});

describe('a refresh with a window still loading after the restore stops waiting', () => {
  it('keeps its shell and its dock button until it is up, then the dock drops the stand-in', async () => {
    vi.useFakeTimers();
    seed();
    expect(drawWindowShells()).toBe(2);
    DockManager.render();
    expect(docked('management')).not.toBeNull();

    vi.spyOn(KNOWN_APPS.fm, 'launch').mockImplementation(() => {
      const el = document.createElement('div');
      el.id = 'file-manager-window';
      el.className = 'os-window';
      document.body.appendChild(el);
      DockManager.register('fm', el, '#i-storage', 'Files');
    });
    /** @type {(v?: unknown) => void} */
    let arrive = () => {};
    vi.spyOn(KNOWN_APPS.management, 'launch').mockImplementation(() => new Promise((resolve) => (arrive = resolve)));
    const render = vi.spyOn(DockManager, 'render');

    let settled = false;
    restoreOpenWindowsState().then(() => (settled = true));
    // past the restore's wait and the boot's failsafe (each check moves the clock on 50 ms)
    await vi.waitFor(() => expect(settled).toBe(true), { timeout: 15000, interval: 50 });
    expect(windowSession.phase).not.toBe('HYDRATING');
    expect(root.classList.contains('kb-win-hydrating')).toBe(false);
    expect(shells()).toEqual(['management']);
    DockManager.render();
    expect(docked('management')).not.toBeNull();

    // Settings arrives
    const overlay = document.createElement('div');
    overlay.id = 'management-modal-overlay';
    overlay.className = 'smart-modal-backdrop open';
    document.body.appendChild(overlay);
    DockManager.register('management', overlay, '#i-sliders', 'Settings');
    render.mockClear();
    arrive();
    await vi.advanceTimersByTimeAsync(200);
    expect(shells()).toEqual([]);
    expect(render).toHaveBeenCalled();
    expect(readBootDockHints()).toBeNull();
    expect(docked('management')).not.toBeNull();
  });
});
