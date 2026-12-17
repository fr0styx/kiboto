/**
 * Unit + accessibility (axe-core) tests for the Wave 3 native Sync app & topbar indicator.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const copyText = vi.fn(() => Promise.resolve(true));
const applyWindowSnap = vi.fn((win) => {
  win.dataset.snapped = 'maximize';
});
const restoreWindowSnap = vi.fn((win) => {
  delete win.dataset.snapped;
});
const bringToFront = vi.fn();
const makeDraggable = vi.fn();

let mockUser = {
  username: 'admin',
  role_id: 'admin',
  scopes: ['*'],
};

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut },
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../utils.js', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, copyText };
});
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    currentUser: () => mockUser,
    canOpen: (route, user) => actual.canOpen(route, user ?? mockUser),
  };
});

const SAMPLE_OVERVIEW = {
  active_count: 1,
  is_syncing: true,
  conflict_count: 1,
  resolved_count: 2,
  spindown_safe: true,
  cloud_pairs: [
    {
      id: 'docs-drive',
      name: 'Documents',
      provider: 'Google Drive',
      remote_type: 'drive',
      local_path: '/mnt/storage/Documents',
      remote_path: 'gdrive:Docs',
      direction: 'two-way',
      every_hours: 4,
      last_sync: 1700000000,
      ignore_filters: ['*.tmp', '.DS_Store'],
      status: 'idle',
      state: 'active',
      paused: false,
      running: false,
      last_result: 'ok',
      can_run: true,
    },
    {
      id: 'photos-od',
      name: 'Photos',
      provider: 'OneDrive',
      remote_type: 'onedrive',
      local_path: '/mnt/storage/Photos',
      remote_path: 'onedrive:Photos',
      direction: 'push',
      every_hours: 6,
      last_sync: null,
      ignore_filters: [],
      status: 'paused',
      state: 'active',
      paused: true,
      running: false,
      last_result: '',
      can_run: false,
    },
  ],
  configured_remotes: [
    {
      name: 'gdrive',
      owner: '',
      kind: 'cloud',
      type: 'drive',
      provider: 'Google Drive',
      is_mounted: true,
      state: 'connected',
    },
  ],
  devices: {
    syncthing: {
      installed: true,
      running: true,
      connected: true,
      device_id: 'ABCDEFG-HIJKLMN-OPQRSTU-VWXYZ23-4567234-5672345-6723456-7234567',
      web_port: 8384,
      problem: '',
      folders: [{ id: 'f1', path: '/mnt/storage/Work', label: 'Work', state: 'syncing' }],
      computers: [{ id: 'DEV-1', name: 'Studio Mac', owner: 'admin', state: 'syncing', folders: ['Work'] }],
    },
    webdav: {
      enabled: true,
      running: true,
      port: 8084,
      proxy_url: '/webdav/',
      username: 'admin',
      read_only: false,
    },
  },
  conflicts: [
    {
      id: 'conf-1',
      pair_id: 'docs-drive',
      pair_name: 'Documents',
      path: '/mnt/storage/Documents/report.md',
      filename: 'report.md',
      source: 'cloud',
      source_label: 'Google Drive',
      nas_version: {
        path: '/mnt/storage/Documents/report.md',
        size: 4096,
        mtime: 1700000500,
        label: 'NAS',
      },
      other_version: {
        path: '/mnt/storage/Documents/report.md.path2',
        size: 5120,
        mtime: 1700000600,
        label: 'Google Drive',
      },
      detected_at: 1700000700,
      status: 'pending',
    },
  ],
  capabilities: {
    can_manage_cloud: true,
    can_manage_devices: true,
    can_resolve_conflicts: true,
    is_admin: true,
    webdav_url: '/webdav/',
  },
};

function mountTopbarPill() {
  document.body.innerHTML = `<button type="button" id="topbar-sync-pill" class="suite-pill hidden" data-route="sync"><span class="pulse-dot" id="topbar-sync-dot"></span> <span id="topbar-sync-text"></span></button>`;
}

describe('sync-app', () => {
  let openSyncApp;
  let closeSyncApp;
  let WIN_ID;
  let initSyncTopbar;
  let updateSyncTopbar;
  let _resetSyncTopbarForTests;
  let routeFromHash;
  let KibotoEventBus;

  beforeEach(async () => {
    mountTopbarPill();
    mockUser = { username: 'admin', role_id: 'admin', scopes: ['*'] };
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockClear();
    copyText.mockClear();
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    window.openManagementSection = vi.fn();
    window.DockManager = {
      windows: {},
      register: vi.fn((id, el) => {
        window.DockManager.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete window.DockManager.windows[id];
      }),
    };
    const mod = await import('../components/sync-app/sync-app.js');
    openSyncApp = mod.openSyncApp;
    closeSyncApp = mod.closeSyncApp;
    WIN_ID = mod.WIN_ID;
    const tb = await import('../components/sync-topbar.js');
    initSyncTopbar = tb.initSyncTopbar;
    updateSyncTopbar = tb.updateSyncTopbar;
    _resetSyncTopbarForTests = tb._resetSyncTopbarForTests;
    _resetSyncTopbarForTests();
    const router = await import('../router.js');
    routeFromHash = router.routeFromHash;
    const eb = await import('../event-bus.js');
    KibotoEventBus = eb.KibotoEventBus;
  });

  afterEach(() => {
    closeSyncApp?.();
    _resetSyncTopbarForTests?.();
    delete window.DockManager;
    delete window.openManagementSection;
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('renders all 4 tabs, supports keyboard tablist navigation, and passes axe-core with 0 violations', async () => {
    apiGet.mockResolvedValue(SAMPLE_OVERVIEW);
    await openSyncApp();

    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();
    expect(window.DockManager.register).toHaveBeenCalledWith('sync', win, '#i-sync', 'Sync', false);
    expect(window.DockManager.windows.sync.onClose).toBe(closeSyncApp);
    // Opening does NOT call restoreWindowSnap unconditionally
    expect(restoreWindowSnap).not.toHaveBeenCalled();

    expect(win.textContent).toContain('Spindown-safe');
    expect(win.textContent).toContain('Documents');

    let results = await axe.run(win);
    expect(results.violations).toEqual([]);

    const tabOverview = win.querySelector('#sy-tab-overview');
    tabOverview.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(win.querySelector('#sy-tab-cloud')?.getAttribute('aria-selected')).toBe('true');
    expect(win.textContent).toContain('Google Drive');
    expect(win.textContent).toContain('*.tmp');
    results = await axe.run(win);
    expect(results.violations).toEqual([]);

    win
      .querySelector('#sy-tab-cloud')
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(win.querySelector('#sy-tab-devices')?.getAttribute('aria-selected')).toBe('true');
    expect(win.textContent).toContain('Studio Mac');
    expect(win.textContent).toContain('/webdav/');
    results = await axe.run(win);
    expect(results.violations).toEqual([]);

    win.querySelector('#sy-tab-devices').dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    expect(win.querySelector('#sy-tab-conflicts')?.getAttribute('aria-selected')).toBe('true');
    expect(win.textContent).toContain('report.md');
    expect(win.textContent).toContain('Keep NAS');
    expect(win.textContent).toContain('Keep Device');
    expect(win.textContent).toContain('Keep Both');
    results = await axe.run(win);
    expect(results.violations).toEqual([]);

    win.querySelector('#sy-tab-conflicts').dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    expect(win.querySelector('#sy-tab-overview')?.getAttribute('aria-selected')).toBe('true');
  });

  it('triggers Sync Now, Pause/Resume, Copy WebDAV URL, Syncthing deep-link, and Conflict Resolution cleanly', async () => {
    apiGet.mockResolvedValue(SAMPLE_OVERVIEW);
    apiPost.mockResolvedValue({ status: 'ok' });
    apiPut.mockResolvedValue({ status: 'ok', paused: true });

    await openSyncApp({ tab: 'cloud' });
    const win = document.getElementById(WIN_ID);

    win.querySelector('[data-sy-run="docs-drive"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive/run', {});
    });
    await vi.waitFor(() => {
      expect(win.querySelector('[data-sy-pause="docs-drive"]')?.hasAttribute('disabled')).toBe(false);
    });

    win.querySelector('[data-sy-pause="docs-drive"]')?.click();
    await vi.waitFor(() => {
      expect(apiPut).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive/pause', { paused: true });
    });

    // Devices tab: Syncthing deep-link opens mgmt-pane-storage-shares & Copy URL works
    win.querySelector('#sy-tab-devices')?.click();
    win.querySelector('[data-sy-act="open-device-settings"]')?.click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-storage-shares');

    const copyBtns = win.querySelectorAll('[data-sy-copy]');
    expect(copyBtns.length).toBeGreaterThanOrEqual(2);
    copyBtns[1].click();
    await vi.waitFor(() => {
      expect(copyText).toHaveBeenCalled();
    });

    // Resolve conflicts: Keep NAS uses showDangerConfirm callback, Keep Both calls directly
    win.querySelector('#sy-tab-conflicts')?.click();
    win.querySelector('[data-sy-resolve="conf-1"][data-sy-mode="keep_nas"]')?.click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/conflicts/resolve', {
        conflict_id: 'conf-1',
        resolution: 'keep_nas',
      });
    });
    await vi.waitFor(() => {
      expect(win.querySelector('[data-sy-resolve="conf-1"][data-sy-mode="keep_both"]')?.hasAttribute('disabled')).toBe(
        false
      );
    });

    showDangerConfirm.mockClear();
    win.querySelector('[data-sy-resolve="conf-1"][data-sy-mode="keep_both"]')?.click();
    expect(showDangerConfirm).not.toHaveBeenCalled();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/conflicts/resolve', {
        conflict_id: 'conf-1',
        resolution: 'keep_both',
      });
    });
  });

  it('hides admin-only cloud controls for regular adults', async () => {
    mockUser = { username: 'alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    apiGet.mockResolvedValue({
      ...SAMPLE_OVERVIEW,
      capabilities: {
        can_manage_cloud: false,
        can_manage_devices: true,
        can_resolve_conflicts: true,
        is_admin: false,
        webdav_url: '/webdav/',
      },
    });
    await openSyncApp();
    const win = document.getElementById(WIN_ID);
    expect(win.querySelector('[data-sy-act="add-remote"]')).toBeNull();

    win.querySelector('#sy-tab-cloud')?.click();
    expect(win.querySelector('[data-sy-act="add-remote"]')).toBeNull();
    expect(win.querySelector('[data-sy-act="open-cloud-settings"]')).toBeNull();
  });

  it('routes conflict pill directly to conflicts tab, excludes kids from polling, and stops polling on auth:logout', async () => {
    const pill = document.getElementById('topbar-sync-pill');
    const txt = document.getElementById('topbar-sync-text');
    const opened = vi.fn();
    const off = KibotoEventBus.on('app:open', opened);

    try {
      // Idle with 0 conflicts stays hidden
      updateSyncTopbar({ is_syncing: false, active_count: 0, conflict_count: 0 });
      expect(pill.classList.contains('hidden')).toBe(true);

      // Active syncing reveals pill and clicks open overview
      updateSyncTopbar({ is_syncing: true, active_count: 2, conflict_count: 0 });
      expect(pill.classList.contains('hidden')).toBe(false);
      expect(txt.textContent).toContain('2');
      pill.click();
      expect(opened.mock.lastCall?.[0]).toEqual({ id: 'sync', arg: { tab: 'overview' } });

      // Conflicts warning clicks open conflicts tab directly
      updateSyncTopbar({ is_syncing: false, active_count: 0, conflict_count: 3 });
      expect(pill.classList.contains('hidden')).toBe(false);
      expect(pill.classList.contains('is-warn')).toBe(true);
      expect(txt.textContent).toContain('3');
      pill.click();
      expect(opened.mock.lastCall?.[0]).toEqual({ id: 'sync', arg: { tab: 'conflicts' } });

      // Kids with shares:user_write MUST NOT start background polling
      vi.useFakeTimers();
      _resetSyncTopbarForTests();
      apiGet.mockReset();
      mockUser = { username: 'kid', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] };
      initSyncTopbar();
      vi.advanceTimersByTime(120_000);
      expect(apiGet).not.toHaveBeenCalled();

      // Adult starts polling, then auth:logout clears timer and hides pill
      mockUser = { username: 'admin', role_id: 'admin', scopes: ['*'] };
      apiGet.mockResolvedValue({ is_syncing: true, active_count: 1, conflict_count: 0 });
      KibotoEventBus.emit('session:user', mockUser);
      await Promise.resolve();
      expect(apiGet).toHaveBeenCalledTimes(1);

      KibotoEventBus.emit('auth:logout');
      expect(pill.classList.contains('hidden')).toBe(true);
      apiGet.mockClear();
      vi.advanceTimersByTime(180_000);
      expect(apiGet).not.toHaveBeenCalled();

      // Kid & guest cannot open Sync app
      for (const role of ['kid', 'guest']) {
        mockUser = { username: role, role_id: role, scopes: ['shares:read', 'shares:user_write'] };
        await openSyncApp();
        expect(document.getElementById(WIN_ID)).toBeNull();
        expect(showToast).toHaveBeenCalled();
      }
    } finally {
      off?.();
    }
  });

  it('re-registers pinned dock entries on close+reopen and supports maximize/minimize and deep-links', async () => {
    expect(routeFromHash('#/sync')).toBe('sync');
    expect(routeFromHash('#/sync/conflicts')).toBe('sync/conflicts');
    expect(routeFromHash('#/sync/cloud')).toBe('sync/cloud');
    expect(routeFromHash('#/sync/devices')).toBe('sync/devices');
    expect(routeFromHash('#/sync/overview')).toBe('sync/overview');
    expect(routeFromHash('#/sync/invalid-tab')).toBeNull();

    // Simulate a pinned dock entry already registered before open
    window.DockManager.windows.sync = { el: document.createElement('div'), pinned: true };
    window.DockManager.unregister = vi.fn(); // pinned entry stays in windows map

    apiGet.mockResolvedValue(SAMPLE_OVERVIEW);
    await openSyncApp();
    const firstWin = document.getElementById(WIN_ID);
    expect(window.DockManager.register).toHaveBeenCalledWith('sync', firstWin, '#i-sync', 'Sync', false);
    expect(window.DockManager.windows.sync.el).toBe(firstWin);

    // Maximize toggle & restore
    firstWin.querySelector('[data-syw="max"]')?.click();
    expect(applyWindowSnap).toHaveBeenCalledWith(firstWin, 'maximize', 'sync');
    firstWin.querySelector('[data-syw="max"]')?.click();
    expect(restoreWindowSnap).toHaveBeenCalledWith(firstWin, 'sync');

    // Minimize
    firstWin.querySelector('[data-syw="min"]')?.click();
    expect(window.DockManager.minimize).toHaveBeenCalledWith('sync');

    // Close & reopen: must re-register with the fresh DOM element
    firstWin.querySelector('[data-syw="close"]')?.click();
    expect(document.getElementById(WIN_ID)).toBeNull();

    window.DockManager.register.mockClear();
    await openSyncApp();
    const secondWin = document.getElementById(WIN_ID);
    expect(secondWin).not.toBe(firstWin);
    expect(window.DockManager.register).toHaveBeenCalledWith('sync', secondWin, '#i-sync', 'Sync', false);
    expect(window.DockManager.windows.sync.el).toBe(secondWin);
  });
});
