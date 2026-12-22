/**
 * Desktop Refresh PR 4: Multi-window Tier-1-only hash mirroring, initial-boot vs live
 * router arbitration, #/files?path=..., close/minimize hash handoff, and server-pref quarantine.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  ROUTES,
  arbitrateInitialRoute,
  argFromHash,
  clearWindowRouteHash,
  dayFromHash,
  getMirroredHashes,
  initRouter,
  mirrorRouteHash,
  onWorkerMessage,
  openRoute,
  routeFromHash,
} from '../router.js';
import { openLazyRoute } from '../router-lazy.js';
import { clearAddress, writeAddress } from '../components/management/settings-nav.js';
import {
  DESKTOP_KEYS,
  OWNER_KEY,
  _resetDesktopSync,
  flushDesktopPrefs,
  followAccountDesktop,
  hasOpenFileManagerWindows,
} from '../account-desktop-prefs.js';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import { DockManager } from '../components/dock.js';
import { saveOpenWindowsState, setWindowRestorationComplete, windowSession } from '../components/dock/window-state.js';
import * as cm from '../components/containers-manager.js';
import * as appsStore from '../components/apps-store.js';

const TAB_SESSION_KEY = 'kiboto_tab_session_v3'; // gitleaks:allow
const MIRROR_KEY = 'kiboto_mirrored_hashes_v1'; // gitleaks:allow

class FakeStorage {
  constructor(values = {}) {
    this.map = new Map(Object.entries(values));
  }
  getItem(k) {
    return this.map.has(k) ? this.map.get(k) : null;
  }
  setItem(k, v) {
    this.map.set(k, String(v));
  }
  removeItem(k) {
    this.map.delete(k);
  }
  clear() {
    this.map.clear();
  }
}

function resetUrl() {
  window.history.replaceState(null, '', '/');
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  resetUrl();
  document.body.className = '';
  document.body.innerHTML = '';
  document.documentElement.classList.remove('auth-required');
  delete (/** @type {any} */ (window).DockManager);
  delete (/** @type {any} */ (window).openFileManager);
  delete (/** @type {any} */ (window).openManagementSection);
  delete (/** @type {any} */ (window).openContainersManager);
  _resetDesktopSync();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  cm.stopCwAutoRefresh();
  resetUrl();
  sessionStorage.clear();
  localStorage.clear();
  _resetDesktopSync();
});

describe('PR 4: Tier-1-only mirroredHashes storage & replaceState mirroring', () => {
  it('stores mirroredHashes strictly in sessionStorage fallback key and never localStorage', () => {
    const pushSpy = vi.spyOn(window.history, 'pushState');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    expect(mirrorRouteHash('management', '#/settings/storage')).toBe(true);
    expect(pushSpy).not.toHaveBeenCalled();
    expect(replaceSpy).toHaveBeenCalledWith(
      { kbWinId: 'management', kbHash: '#/settings/storage' },
      '',
      '#/settings/storage'
    );
    expect(window.location.hash).toBe('#/settings/storage');
    expect(getMirroredHashes()).toEqual({ management: '#/settings/storage' });
    expect(JSON.parse(sessionStorage.getItem(MIRROR_KEY) || '{}')).toEqual({ management: '#/settings/storage' });
    expect(localStorage.getItem(MIRROR_KEY)).toBeNull();
    expect(localStorage.getItem(TAB_SESSION_KEY)).toBeNull();

    // Same hash returns false without redundant replaceState, but keeps mapping intact
    replaceSpy.mockClear();
    expect(mirrorRouteHash('management', '#/settings/storage')).toBe(false);
    expect(replaceSpy).not.toHaveBeenCalled();
    expect(getMirroredHashes()).toEqual({ management: '#/settings/storage' });
  });

  it('stores mirroredHashes inside kiboto_tab_session_v3 when present and preserves session fields', () => {
    sessionStorage.setItem(MIRROR_KEY, JSON.stringify({ stale: '#/apps/catalog' }));
    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify({ v: 3, tabId: 'tab-a', whoId: 'u1', zOrder: ['containers', 'management'], windows: {} })
    );

    expect(mirrorRouteHash('management', '#/settings/network/home')).toBe(true);
    const saved = JSON.parse(sessionStorage.getItem(TAB_SESSION_KEY) || '{}');
    expect(saved.tabId).toBe('tab-a');
    expect(saved.whoId).toBe('u1');
    expect(saved.zOrder).toEqual(['containers', 'management']);
    expect(saved.mirroredHashes).toEqual({ stale: '#/apps/catalog', management: '#/settings/network/home' });
    expect(sessionStorage.getItem(MIRROR_KEY)).toBeNull();
    expect(getMirroredHashes()).toEqual({ stale: '#/apps/catalog', management: '#/settings/network/home' });
  });

  it('falls back gracefully on corrupt JSON, invalid args, or blocked sessionStorage', () => {
    sessionStorage.setItem(TAB_SESSION_KEY, '{bad-json');
    sessionStorage.setItem(MIRROR_KEY, '{also-bad');
    expect(getMirroredHashes()).toEqual({});

    expect(mirrorRouteHash('', '#/settings/storage')).toBe(false);
    expect(mirrorRouteHash('management', 'settings/storage')).toBe(false);
    expect(clearWindowRouteHash('')).toBe(false);

    vi.stubGlobal('sessionStorage', {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
      removeItem: () => {
        throw new Error('blocked');
      },
    });
    expect(getMirroredHashes()).toEqual({});
    expect(mirrorRouteHash('management', '#/settings/about')).toBe(true);
  });
});

describe('PR 4: Multi-window close/minimize hash handoff', () => {
  it('hands URL off to remainingTopWinId when closing top window (Settings + Apps)', () => {
    mirrorRouteHash('containers', '#/apps/catalog');
    mirrorRouteHash('management', '#/settings/storage');
    expect(window.location.hash).toBe('#/settings/storage');

    expect(clearWindowRouteHash('management', 'containers')).toBe(true);
    expect(window.location.hash).toBe('#/apps/catalog');
    expect(window.history.state).toEqual({ kbWinId: 'containers', kbHash: '#/apps/catalog' });
    expect(getMirroredHashes()).toEqual({ containers: '#/apps/catalog' });

    // Closing Apps leaves no mirroring window -> clears URL to pathname + search
    expect(clearWindowRouteHash('containers', null)).toBe(true);
    expect(window.location.hash).toBe('');
    expect(window.history.state).toBeNull();
    expect(getMirroredHashes()).toEqual({});
    expect(sessionStorage.getItem(MIRROR_KEY)).toBeNull();
  });

  it('auto-selects topmost remaining window via TabSessionV3 zOrder or DockManager zIndex', () => {
    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify({
        v: 3,
        zOrder: ['fm', 'containers', 'management'],
        windows: { fm: { minimized: false }, containers: { minimized: true }, management: { minimized: false } },
      })
    );
    mirrorRouteHash('fm', '#/files?path=%2Fmedia');
    mirrorRouteHash('containers', '#/apps/updates');
    mirrorRouteHash('management', '#/settings/storage');

    // containers is minimized in session, so handoff skips it and lands on fm
    expect(clearWindowRouteHash('management')).toBe(true);
    expect(window.location.hash).toBe('#/files?path=%2Fmedia');

    // Now test DockManager zIndex / activeId auto-pick when zOrder is absent
    sessionStorage.clear();
    const elApps = document.createElement('div');
    elApps.style.zIndex = '1020';
    const elFm = document.createElement('div');
    elFm.style.zIndex = '1010';
    /** @type {any} */ (window).DockManager = {
      activeId: 'containers',
      windows: {
        fm: { el: elFm, minimized: false, closed: false },
        containers: { el: elApps, minimized: false, closed: false },
        management: { el: document.createElement('div'), minimized: true, closed: false },
      },
    };
    mirrorRouteHash('fm', '#/files?path=%2Fmedia');
    mirrorRouteHash('containers', '#/apps/installed');
    mirrorRouteHash('management', '#/settings/overview');

    expect(clearWindowRouteHash('management')).toBe(true);
    expect(window.location.hash).toBe('#/apps/installed');
  });

  it('does not touch URL when closing a background window whose hash is not active', () => {
    mirrorRouteHash('management', '#/settings/storage');
    mirrorRouteHash('containers', '#/apps/catalog');
    expect(window.location.hash).toBe('#/apps/catalog');

    // Closing Settings while Apps owns the URL removes Settings from mirroredHashes only
    expect(clearWindowRouteHash('management')).toBe(false);
    expect(window.location.hash).toBe('#/apps/catalog');
    expect(getMirroredHashes()).toEqual({ containers: '#/apps/catalog' });
  });

  it('clears prefix-matched hash even without prior mirroredHashes entry and preserves non-kb history state', () => {
    window.history.replaceState({ zettPhonePage: true }, '', '#/apps/installed');
    expect(clearWindowRouteHash('containers')).toBe(true);
    expect(window.location.hash).toBe('');
    expect(window.history.state).toEqual({ zettPhonePage: true });
  });
});

describe('PR 4: Initial-boot arbitration vs live hashchange / popstate & Tab A -> Tab B isolation', () => {
  it('is a no-op on empty hash, suppresses mirrored hash of an open window, and opens explicit deep-links additively', () => {
    const openMgmt = vi.fn();
    const openApps = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    /** @type {any} */ (window).openContainersManager = openApps;

    expect(arbitrateInitialRoute('')).toBe(false);
    expect(openMgmt).not.toHaveBeenCalled();

    mirrorRouteHash('management', '#/settings/storage');
    // Settings is already open -> suppress openRoute (no focus theft!)
    expect(arbitrateInitialRoute('#/settings/storage', ['management'])).toBe(false);
    expect(arbitrateInitialRoute('#/settings/storage/', ['management'])).toBe(false);
    expect(openMgmt).not.toHaveBeenCalled();

    // Explicit deep-link (#/apps/updates not in mirroredHashes for open windows) -> additive open!
    expect(arbitrateInitialRoute('#/apps/updates', ['management'])).toBe(true);
    expect(openApps).toHaveBeenCalledWith({ view: 'updates' });
    expect(openMgmt).not.toHaveBeenCalled();
  });

  it('auto-detects open windows from DockManager and opens when matching window is minimized or closed', () => {
    const openMgmt = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    mirrorRouteHash('management', '#/settings/storage');

    /** @type {any} */ (window).DockManager = {
      windows: { management: { minimized: false, closed: false } },
    };
    expect(arbitrateInitialRoute('#/settings/storage')).toBe(false);
    expect(openMgmt).not.toHaveBeenCalled();

    // Minimized window does NOT suppress an explicit URL
    /** @type {any} */ (window).DockManager.windows.management.minimized = true;
    expect(arbitrateInitialRoute('#/settings/storage')).toBe(true);
    expect(openMgmt).toHaveBeenCalledWith('settings/storage');
  });

  it('counts a window the refresh is still bringing back as open: its own address does not open it twice', () => {
    // a slow machine: the restore's wait ended with Settings still loading (held, not yet in the dock's
    // windows); the address it left (#/settings/you/look) opened Look a second time, half drawn, under it
    const openMgmt = vi.fn();
    const openApps = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    /** @type {any} */ (window).openContainersManager = openApps;
    mirrorRouteHash('management', '#/settings/you/look');
    const restoring = new Set(['management']);
    /** @type {any} */ (window).DockManager = {
      windows: {},
      windowSession: { isRestoring: (id) => restoring.has(id) },
    };
    expect(arbitrateInitialRoute('#/settings/you/look')).toBe(false);
    expect(openMgmt).not.toHaveBeenCalled();

    // another place in the address still opens beside it
    expect(arbitrateInitialRoute('#/apps/updates')).toBe(true);
    expect(openApps).toHaveBeenCalledWith({ view: 'updates' });

    // once nothing brings it back (it opened and was closed, or never was there), the address opens it
    restoring.clear();
    expect(arbitrateInitialRoute('#/settings/you/look')).toBe(true);
    expect(openMgmt).toHaveBeenCalledWith('settings/you/look');
  });

  it('Tab A -> Tab B copy-paste URL treats pasted URL as explicit deep-link (Tier-1-only)', () => {
    const openMgmt = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;

    // Tab A mirrors Settings hash into Tier 1 sessionStorage only
    mirrorRouteHash('management', '#/settings/storage');
    expect(localStorage.getItem(TAB_SESSION_KEY)).toBeNull();
    expect(localStorage.getItem(MIRROR_KEY)).toBeNull();

    // Tab B opens with empty sessionStorage and pasted URL #/settings/storage (even with other windows open)
    sessionStorage.clear();
    expect(arbitrateInitialRoute('#/settings/storage', ['fm', 'management'])).toBe(true);
    expect(openMgmt).toHaveBeenCalledWith('settings/storage');
  });

  it('initRouter awaits both ready and windowSessionReady before initial arbitration, while live hashchange/popstate always run openRoute', async () => {
    vi.useFakeTimers();
    const openMgmt = vi.fn();
    const openApps = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    /** @type {any} */ (window).openContainersManager = openApps;

    window.history.replaceState(null, '', '#/apps/updates');
    let resolveReady;
    let resolveSession;
    const ready = new Promise((r) => {
      resolveReady = r;
    });
    const sessionReady = new Promise((r) => {
      resolveSession = r;
    });

    initRouter(ready, sessionReady);
    resolveReady();
    await vi.advanceTimersByTimeAsync(50);
    expect(openApps).not.toHaveBeenCalled(); // still waiting for windowSessionReady

    // Simulate restored session having containers open with mirrored #/apps/updates -> suppressed on boot
    mirrorRouteHash('containers', '#/apps/updates');
    /** @type {any} */ (window).DockManager = {
      windows: { containers: { minimized: false, closed: false } },
    };
    resolveSession();
    await vi.advanceTimersByTimeAsync(50);
    expect(openApps).not.toHaveBeenCalled();

    // Live runtime hashchange ALWAYS calls openRoute even when hash is in mirroredHashes!
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    expect(openApps).toHaveBeenCalledTimes(1);

    // Live runtime popstate (browser Back/Forward) ALWAYS calls openRoute on desktop
    window.history.replaceState(null, '', '#/settings/storage');
    window.dispatchEvent(new PopStateEvent('popstate', { state: null }));
    expect(openMgmt).toHaveBeenCalledWith('settings/storage');

    // Phone shell / zettPhonePage popstate is yielded to phone-shell.js
    openMgmt.mockClear();
    window.dispatchEvent(new PopStateEvent('popstate', { state: { zettPhonePage: true } }));
    expect(openMgmt).not.toHaveBeenCalled();
    document.body.classList.add('phone-shell');
    window.dispatchEvent(new PopStateEvent('popstate', { state: null }));
    expect(openMgmt).not.toHaveBeenCalled();
  });

  it('handles worker notification messages cleanly', () => {
    const openApps = vi.fn();
    /** @type {any} */ (window).openContainersManager = openApps;
    expect(onWorkerMessage({ data: { type: 'kiboto:open', url: '/#/apps/catalog' } })).toBe(true);
    expect(openApps).toHaveBeenCalledWith({ view: 'catalog' });
    expect(onWorkerMessage({ data: { type: 'other' } })).toBe(false);
  });
});

describe('PR 4: #/files?path=... query route & backwards-compatible routing', () => {
  it('parses and dispatches #/files?path=... while rejecting malformed queries and preserving existing routes', () => {
    const openFm = vi.fn();
    /** @type {any} */ (window).openFileManager = openFm;

    expect(routeFromHash('#/files?path=%2Fmedia')).toBe('files');
    expect(argFromHash('#/files?path=%2Fmedia')).toBe('/media');
    expect(dayFromHash('#/files?path=%2Fmedia')).toBe('');
    expect(openRoute('#/files?path=%2Fmedia')).toBe(true);
    expect(openFm).toHaveBeenCalledWith('/media');

    openFm.mockClear();
    expect(routeFromHash('#/files/?path=%2Fmnt%2Fuser%2FPhotos%202026')).toBe('files');
    expect(openRoute('#/files/?path=%2Fmnt%2Fuser%2FPhotos%202026')).toBe(true);
    expect(openFm).toHaveBeenCalledWith('/mnt/user/Photos 2026');

    openFm.mockClear();
    expect(routeFromHash('#/files')).toBe('files');
    expect(argFromHash('#/files')).toBe('');
    expect(openRoute('#/files')).toBe(true);
    expect(openFm).toHaveBeenCalledWith();

    // Invalid queries or path segments stay rejected
    expect(routeFromHash('#/files?other=1')).toBeNull();
    expect(routeFromHash('#/files?path=')).toBeNull();
    expect(routeFromHash('#/files?path=%00bad')).toBeNull();
    expect(routeFromHash('#/files/jellyfin')).toBeNull();
    expect(routeFromHash('#/apps?path=%2Fmedia')).toBeNull();

    // Existing routes remain intact
    expect(routeFromHash('#/apps/app/jellyfin')).toBe('apps/app');
    expect(argFromHash('#/apps/app/jellyfin')).toBe('jellyfin');
    expect(routeFromHash('#/calendar/2026-12-24')).toBe('calendar');
    expect(dayFromHash('#/calendar/2026-12-24')).toBe('2026-12-24');
    expect(routeFromHash('#/monitor')).toBe('monitor');
    expect(routeFromHash('#/vms/why/vm1')).toBe('vms/why');
    expect(routeFromHash('#/settings/storage/drives')).toBe('settings');
  });

  it('openLazyRoute resolves unknown kinds cleanly and ROUTES exposes lazy routes', async () => {
    await expect(openLazyRoute('unknown')).resolves.toBeUndefined();
    expect(typeof ROUTES['drives/damaged']).toBe('function');
    expect(typeof ROUTES['vms/why']).toBe('function');
    expect(typeof ROUTES.time).toBe('function');
    expect(typeof ROUTES['apps/map']).toBe('function');
    expect(typeof ROUTES.monitor).toBe('function');
    expect(typeof ROUTES.calendar).toBe('function');
  });
});

describe('PR 4: Wired Settings & Apps close/minimize hash clearing', () => {
  it('clears Settings mirrored hash via clearAddress and hands off to open Apps', () => {
    mirrorRouteHash('containers', '#/apps/catalog');
    expect(writeAddress('storage')).toBe(true);
    expect(window.location.hash).toBe('#/settings/storage');

    /** @type {any} */ (window).DockManager = {
      windows: {
        containers: { minimized: false, closed: false, el: document.createElement('div') },
        management: { minimized: true, closed: false, el: document.createElement('div') },
      },
    };
    expect(clearAddress()).toBe(true);
    expect(window.location.hash).toBe('#/apps/catalog');
    expect(getMirroredHashes()).toEqual({ containers: '#/apps/catalog' });
  });

  it('clears Apps hash on BOTH minimize AND close so reload never resurrects Apps', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    /** @type {any} */ (window)._containersManagerInitialized = false;
    /** @type {any} */ (window).DockManager = DockManager;
    DockManager.windows = {};
    cm._resetCwAutoRefreshForTesting();
    appsStore._resetStoreForTesting();
    vi.spyOn(api, 'get').mockResolvedValue([]);

    cm.initContainersManager();
    cm.openContainersManager();
    /** @type {HTMLElement} */ (document.querySelector('.aps-side .aps-nav[data-aps-tab="updates"]')).click();
    expect(window.location.hash).toBe('#/apps/updates');
    expect(getMirroredHashes().containers).toBe('#/apps/updates');

    // Minimize clears URL hash & mirroredHashes.containers
    /** @type {HTMLElement} */ (document.getElementById('containers-min')).click();
    expect(window.location.hash).toBe('');
    expect(getMirroredHashes().containers).toBeUndefined();

    // Reopen, switch tab, then Close -> clears URL hash & mirroredHashes.containers
    cm.openContainersManager();
    /** @type {HTMLElement} */ (document.querySelector('.aps-side .aps-nav[data-aps-tab="settings"]')).click();
    expect(window.location.hash).toBe('#/apps/settings');
    /** @type {HTMLElement} */ (document.getElementById('containers-close')).click();
    expect(window.location.hash).toBe('');
    expect(getMirroredHashes().containers).toBeUndefined();

    // Reload arbitration on empty hash does NOT resurrect closed Apps
    const reopenSpy = vi.fn();
    /** @type {any} */ (window).openContainersManager = reopenSpy;
    expect(arbitrateInitialRoute(window.location.hash)).toBe(false);
    expect(reopenSpy).not.toHaveBeenCalled();
  });

  it('mirrors pre-existing #/apps hash when openContainersManager opens from deep link', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    /** @type {any} */ (window)._containersManagerInitialized = false;
    /** @type {any} */ (window).DockManager = DockManager;
    DockManager.windows = {};
    cm._resetCwAutoRefreshForTesting();
    appsStore._resetStoreForTesting();
    vi.spyOn(api, 'get').mockResolvedValue([]);
    window.history.replaceState(null, '', '#/apps/installed');

    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    expect(getMirroredHashes().containers).toBe('#/apps/installed');
  });

  it('clears #/apps/... when closing App Center via DockManager.closeWindow (Dock X / Close-All / logout)', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    /** @type {any} */ (window)._containersManagerInitialized = false;
    /** @type {any} */ (window).DockManager = DockManager;
    DockManager.windows = {};
    cm._resetCwAutoRefreshForTesting();
    appsStore._resetStoreForTesting();
    vi.spyOn(api, 'get').mockResolvedValue([]);

    cm.initContainersManager();
    cm.openContainersManager();
    /** @type {HTMLElement} */ (document.querySelector('.aps-side .aps-nav[data-aps-tab="updates"]')).click();
    expect(window.location.hash).toBe('#/apps/updates');
    expect(getMirroredHashes().containers).toBe('#/apps/updates');
    expect(typeof DockManager.windows.containers?.onClose).toBe('function');

    DockManager.closeWindow('containers');
    expect(window.location.hash).toBe('');
    expect(getMirroredHashes().containers).toBeUndefined();
    expect(DockManager.windows.containers).toBeUndefined();
  });

  it('mirrors #/apps/... on light view switch when deep-linking into an already-open App Center', () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    /** @type {any} */ (window)._containersManagerInitialized = false;
    /** @type {any} */ (window).DockManager = DockManager;
    DockManager.windows = {};
    cm._resetCwAutoRefreshForTesting();
    appsStore._resetStoreForTesting();
    vi.spyOn(api, 'get').mockResolvedValue([]);

    cm.initContainersManager();
    cm.openContainersManager();
    /** @type {HTMLElement} */ (document.querySelector('.aps-side .aps-nav[data-aps-tab="discover"]')).click();
    expect(getMirroredHashes().containers).toBe('#/apps/catalog');

    // Simulate live hashchange / notification deep-link while App Center is already open on screen
    window.history.replaceState(null, '', '#/apps/updates');
    cm.openContainersManager({ view: 'updates' });
    expect(getMirroredHashes().containers).toBe('#/apps/updates');
  });
});

describe('PR 4: Server-Pref Quarantine (account-desktop-prefs.js)', () => {
  const ANNA = 'user-anna';
  const BEN = 'user-ben';
  let store;
  let fetchMock;

  beforeEach(() => {
    store = new FakeStorage();
    vi.stubGlobal('localStorage', store);
    fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);
    window.fetch = fetchMock;
  });

  it('explicitly excludes all open-window & geometry keys from DESKTOP_KEYS and ignores them in server payloads', () => {
    const excluded = [
      'kiboto_open_windows_v1',
      'kiboto_window_bounds_v2',
      'kiboto_tab_session_v3',
      'kiboto_win_seed_v3',
      'kiboto_win_geom_v3',
      'kiboto_mirrored_hashes_v1',
      'kiboto_desktop_owner',
    ];
    for (const k of excluded) {
      expect(DESKTOP_KEYS).not.toContain(k);
    }
    const poisoned = Object.fromEntries(excluded.map((k) => [k, '{"poison":true}']));
    const changed = followAccountDesktop({ id: ANNA, preferences: { desktop: poisoned } }, store);
    expect(changed).toEqual([]);
    for (const k of excluded) {
      if (k !== OWNER_KEY) expect(store.getItem(k)).toBeNull();
    }
  });

  it('emits dock:geometry-changed after desktop-prefs:applied when any kiboto_dock_* key changes', () => {
    const order = [];
    const offApplied = KibotoEventBus.on('desktop-prefs:applied', (d) => order.push(['applied', d]));
    const offGeom = KibotoEventBus.on('dock:geometry-changed', (d) => {
      if (d?.source === 'desktop-prefs') order.push(['geom', d]);
    });
    try {
      followAccountDesktop(
        {
          id: ANNA,
          preferences: {
            desktop: { kiboto_dock_position: 'left', kiboto_dock_size: 'small', kiboto_eco_mode: 'true' },
          },
        },
        store
      );
      expect(order).toEqual([
        ['applied', { keys: ['kiboto_dock_size', 'kiboto_dock_position', 'kiboto_eco_mode'] }],
        ['geom', { keys: ['kiboto_dock_size', 'kiboto_dock_position'], source: 'desktop-prefs' }],
      ]);

      // Non-dock change does not emit dock:geometry-changed
      order.length = 0;
      followAccountDesktop(
        {
          id: ANNA,
          preferences: {
            desktop: { kiboto_dock_position: 'left', kiboto_dock_size: 'small', kiboto_eco_mode: 'false' },
          },
        },
        store
      );
      expect(order).toEqual([['applied', { keys: ['kiboto_eco_mode'] }]]);
    } finally {
      offApplied();
      offGeom();
    }
  });

  it('quarantines kiboto_fm_last_path and kiboto_fm_tabs when File Explorer windows are already open', async () => {
    store.setItem(OWNER_KEY, ANNA);
    store.setItem('kiboto_fm_last_path', '/mnt/user/live-folder');
    store.setItem('kiboto_fm_tabs', '{"fm":{"active":0,"tabs":[{"paths":["/mnt/user/live-folder"]}]}}');
    /** @type {any} */ (window).DockManager = {
      windows: { fm: { closed: false, minimized: false } },
    };
    expect(hasOpenFileManagerWindows()).toBe(true);

    const applied = vi.fn();
    const off = KibotoEventBus.on('desktop-prefs:applied', applied);
    try {
      const changed = followAccountDesktop(
        {
          id: ANNA,
          preferences: {
            desktop: {
              kiboto_fm_last_path: '/mnt/user/stale-server-folder',
              kiboto_fm_tabs: '{"fm":{"active":0,"tabs":[{"paths":["/mnt/user/stale"]}]}}',
              kiboto_eco_mode: 'true',
            },
          },
        },
        store
      );
      expect(changed).toEqual(['kiboto_eco_mode']);
      expect(store.getItem('kiboto_fm_last_path')).toBe('/mnt/user/live-folder');
      expect(store.getItem('kiboto_fm_tabs')).toContain('/mnt/user/live-folder');
      expect(applied).toHaveBeenCalledWith(
        {
          keys: ['kiboto_eco_mode'],
          quarantinedFmKeys: ['kiboto_fm_last_path', 'kiboto_fm_tabs'],
          skipFmLiveNav: true,
        },
        expect.anything()
      );
    } finally {
      off();
    }
  });

  it('does not upload null to delete server FM prefs when local FM key was unset and quarantined', async () => {
    const fmEl = document.createElement('div');
    fmEl.className = 'file-manager-window open';
    document.body.appendChild(fmEl);
    expect(hasOpenFileManagerWindows()).toBe(true);

    followAccountDesktop(
      { id: ANNA, preferences: { desktop: { kiboto_fm_last_path: '/mnt/user/server-saved' } } },
      store
    );
    expect(store.getItem('kiboto_fm_last_path')).toBeNull();
    expect(await flushDesktopPrefs()).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('does not clobber server FM prefs with retained local values on subsequent sync ticks', async () => {
    vi.useFakeTimers();
    store.setItem(OWNER_KEY, ANNA);
    store.setItem('kiboto_fm_last_path', '/mnt/user/live-local');
    store.setItem('kiboto_fm_tabs', '{"fm":{"active":0,"tabs":[{"paths":["/mnt/user/live-local"]}]}}');
    /** @type {any} */ (window).DockManager = {
      windows: { fm: { closed: false, minimized: false } },
    };

    followAccountDesktop(
      {
        id: ANNA,
        preferences: {
          desktop: {
            kiboto_fm_last_path: '/mnt/user/other-browser',
            kiboto_fm_tabs: '{"fm":{"active":0,"tabs":[{"paths":["/mnt/user/other-browser"]}]}}',
          },
        },
      },
      store
    );
    expect(store.getItem('kiboto_fm_last_path')).toBe('/mnt/user/live-local');
    await vi.advanceTimersByTimeAsync(10000);
    expect(await flushDesktopPrefs()).toBe(false);
    const prefPuts = fetchMock.mock.calls.filter(([url]) => String(url).includes('/api/auth/me/preferences'));
    expect(prefPuts).toEqual([]);
  });

  it('applies FM prefs normally when no FM windows are open and drops previous user FM prefs on account switch', () => {
    expect(hasOpenFileManagerWindows()).toBe(false);
    const changed = followAccountDesktop(
      { id: ANNA, preferences: { desktop: { kiboto_fm_last_path: '/mnt/user/anna' } } },
      store
    );
    expect(changed).toEqual(['kiboto_fm_last_path']);
    expect(store.getItem('kiboto_fm_last_path')).toBe('/mnt/user/anna');

    // Different user signs in even if an FM window DOM element lingered -> MUST NOT leak ANNA's folder
    /** @type {any} */ (window).DockManager = { windows: { 'fm-2': { closed: false } } };
    followAccountDesktop({ id: BEN, preferences: { desktop: { kiboto_fm_last_path: '/mnt/user/ben' } } }, store);
    expect(store.getItem('kiboto_fm_last_path')).toBe('/mnt/user/ben');
  });
});

describe('PR 4: auth:login arbitration & management minimize/close integration', () => {
  it('routes auth:login through arbitrateInitialRoute instead of raw openRoute', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const mainSrc = fs.readFileSync(path.resolve(__dirname, '../main.js'), 'utf8');
    expect(mainSrc).toContain('arbitrateInitialRoute(window.location.hash)');
    expect(mainSrc).not.toMatch(/auth:login[\s\S]*?openRoute\(window\.location\.hash\)/);

    // Simulate auth:login flow: restored window owns mirrored hash -> suppressed (no focus theft);
    // explicit deep-link not in mirroredHashes -> opened additively.
    const openMgmt = vi.fn();
    const openApps = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    /** @type {any} */ (window).openContainersManager = openApps;
    /** @type {any} */ (window).DockManager = {
      windows: { management: { minimized: false, closed: false } },
    };
    mirrorRouteHash('management', '#/settings/storage');
    expect(arbitrateInitialRoute(window.location.hash)).toBe(false);
    expect(openMgmt).not.toHaveBeenCalled();

    window.history.replaceState(null, '', '#/apps/catalog');
    expect(arbitrateInitialRoute(window.location.hash)).toBe(true);
    expect(openApps).toHaveBeenCalledWith({ view: 'catalog' });
  });

  it('management.js clears address on both minimize and close', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const mgmtSrc = fs.readFileSync(path.resolve(__dirname, '../components/management.js'), 'utf8');
    expect(mgmtSrc).toMatch(/DockManager\.minimize\('management'\);\s*clearAddress\(\);/);
    expect(mgmtSrc).toMatch(/DockManager\.unregister\('management'\);\s*clearAddress\(\);/);
  });

  it('handles openRoute errors cleanly without throwing', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    /** @type {any} */ (window).openFileManager = () => {
      throw new Error('boom');
    };
    expect(openRoute('#/files?path=%2Fmedia')).toBe(false);
    expect(warn).toHaveBeenCalled();
  });
});

describe('PR 4 Seam A: route-hash.js <-> window-state.js mirroredHashes sync across window flushes', () => {
  afterEach(() => {
    windowSession.resetForTesting();
    DockManager.windows = {};
  });

  it('preserves mirroredHashes.management in kiboto_tab_session_v3 when another window opens or drags', () => {
    windowSession.resetForTesting();
    setWindowRestorationComplete(true);
    /** @type {any} */ (window).DockManager = DockManager;
    DockManager.windows = {
      management: {
        el: document.createElement('div'),
        title: 'Settings',
        icon: '#i-management',
        minimized: false,
        closed: false,
      },
    };

    // Initial flush establishes kiboto_tab_session_v3
    saveOpenWindowsState();
    expect(mirrorRouteHash('management', '#/settings/storage')).toBe(true);
    expect(windowSession.readTabSession()?.mirroredHashes).toEqual({ management: '#/settings/storage' });

    // Another window opens/drags and flushes window state -> mirroredHashes.management MUST survive!
    DockManager.windows.notes = {
      el: document.createElement('div'),
      title: 'Notes',
      icon: '#i-notes',
      minimized: false,
      closed: false,
    };
    saveOpenWindowsState();
    windowSession.flush({ passive: true });
    expect(windowSession.readTabSession()?.mirroredHashes).toEqual({ management: '#/settings/storage' });
    expect(getMirroredHashes()).toEqual({ management: '#/settings/storage' });

    // Clearing Settings hash removes it from BOTH sessionStorage and windowSession._hashes so later flushes stay clean
    expect(clearWindowRouteHash('management', null)).toBe(true);
    saveOpenWindowsState();
    expect(windowSession.readTabSession()?.mirroredHashes).toEqual({});
    expect(windowSession.getMirroredHashes()).toEqual({});
  });
});
