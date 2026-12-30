/**
 * Unit + accessibility (axe-core) tests for the Wave 3 native Sync app & topbar indicator.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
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
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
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

    expect(win.textContent).toContain('Kiboto never wakes a drive just to sync');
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
    expect(win.textContent).toContain('Keep Kiboto’s copy');
    expect(win.textContent).toContain('Keep both');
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
      expect(apiGet).toHaveBeenCalledWith('/api/sync-hub/badge');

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

  it('renders Jobs-grade 2-column canvas, conflict Why/What-to-do card, running progress bar, and right spindown rail', async () => {
    const runningOverview = {
      ...SAMPLE_OVERVIEW,
      cloud_pairs: [
        {
          ...SAMPLE_OVERVIEW.cloud_pairs[0],
          status: 'syncing',
          running: true,
          progress: 64,
        },
        SAMPLE_OVERVIEW.cloud_pairs[1],
      ],
    };
    apiGet.mockResolvedValue(runningOverview);
    await openSyncApp();
    const win = document.getElementById(WIN_ID);

    // Spacious header with H1, subtitle, single primary button, and side-scroll watched tablist
    expect(win.querySelector('h1.sy-h1')?.textContent).toBe('Sync');
    expect(win.querySelector('.sy-subtitle')?.textContent).toContain('Keep your folders up to date');
    expect(win.querySelectorAll('.sy-top-actions .sy-btn.is-primary')).toHaveLength(1);
    expect(win.querySelector('#sy-tablist')?.dataset.sideWatch).toBe('1');

    // Asymmetric 2-column canvas: main column + contextual right rail
    expect(win.querySelector('.sy-canvas .sy-main')).toBeTruthy();
    expect(win.querySelector('.sy-canvas .sy-rail .sy-rail-card')).toBeTruthy();
    expect(win.querySelector('.sy-canvas .sy-rail .sy-know')?.textContent).toContain(
      'never wakes a drive just to sync'
    );

    // Needs-attention conflict card on Overview with Why / What to do; one main button per view, so Keep both is a plain one
    const conflictCard = win.querySelector('.sy-need[data-conflict-id="conf-1"]');
    expect(conflictCard).toBeTruthy();
    expect(conflictCard.textContent).toContain('Why:');
    expect(conflictCard.textContent).toContain('What to do:');
    expect(conflictCard.querySelector('[data-sy-mode="keep_both"]')?.classList.contains('is-primary')).toBe(false);
    expect(conflictCard.textContent).toContain('Keep Kiboto’s copy');
    // folders in folder words, the full path in the title
    expect(conflictCard.querySelector('.sy-need-sub')?.getAttribute('title')).toBe('/mnt/storage/Documents/report.md');
    expect(conflictCard.querySelector('.sy-need-sub')?.textContent).toContain('Documents');
    expect(conflictCard.querySelector('.sy-need-sub')?.textContent).not.toContain('/mnt/');

    // Running pair renders native <progress> with mono percentage (zero inline styles)
    const prog = win.querySelector('progress.sy-progress');
    expect(prog).toBeTruthy();
    expect(prog.getAttribute('value')).toBe('64');
    expect(win.querySelector('.sy-pct')?.textContent).toContain('64');
    expect(win.querySelector('[style]')).toBeNull();

    // Sync all triggers runnable pairs
    apiPost.mockResolvedValue({ status: 'ok' });
    win.querySelector('[data-sy-act="sync-all"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive/run', {});
    });
  });

  it('says folders, accounts, runs and times in plain words and keeps rarer pair actions in a ··· menu', async () => {
    const mod = await import('../components/sync-app/sync-app.js');
    expect(mod.friendlyLocal('/mnt/pool/Sam/Documents')).toBe('Sam › Documents');
    expect(mod.friendlyLocal('/srv/x')).toBe('srv › x');
    expect(mod.friendlyLocal('')).toBe('');
    expect(mod.friendlyRemote('b2:family-photos', 'Backblaze B2')).toBe('Backblaze B2 › family-photos');
    expect(mod.friendlyRemote('gdrive:School/Year 2', '')).toBe('gdrive › School › Year 2');
    expect(mod.friendlyRemote('/plain/path', 'WebDAV')).toBe('WebDAV › plain › path');
    expect(mod.changeWords({ to_remote: 3, to_local: 1 })).toBe('3 up · 1 down');
    expect(mod.changeWords({ delete_local: 2, conflicts: 1 })).toBe('2 removed · 1 to check');
    expect(mod.changeWords({})).toBe('No changes');
    const now = new Date();
    const noon = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12, 5).getTime() / 1000;
    expect(mod.shortWhen(noon)).toMatch(/^Today /);
    expect(mod.shortWhen(noon - 86400)).toMatch(/^Yesterday /);
    expect(mod.shortWhen(noon - 10 * 86400)).not.toMatch(/^(Today|Yesterday)/);
    expect(mod.shortWhen(0)).toBe('Never');

    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/sync-hub/history')) {
        return Promise.resolve({
          total: 1,
          runs: [
            {
              id: 'run-2',
              pair_id: 'docs-drive',
              pair_name: 'Documents',
              kind: 'preview',
              status: 'ok',
              started_at: 1700000000,
              finished_at: 1700000010,
              to_remote: 3,
              to_local: 1,
              bytes_transferred: 2048,
            },
          ],
        });
      }
      return Promise.resolve(SAMPLE_OVERVIEW);
    });
    await openSyncApp({ tab: 'cloud' });
    const win = document.getElementById(WIN_ID);

    // folders and cloud folders by name, the full path in the title
    const path = win.querySelector('[data-pair-id="docs-drive"] .sy-path-line');
    expect(path?.textContent).toContain('Documents');
    expect(path?.textContent).not.toContain('/mnt/');
    expect(path?.textContent).toContain('Google Drive › Docs');
    expect(path?.querySelector('[title="gdrive:Docs"]')).toBeTruthy();
    expect(win.querySelector('[data-pair-id="docs-drive"]')?.textContent).toContain('Both ways');
    expect(win.querySelector('[data-pair-id="photos-od"]')?.textContent).toContain('Copy to the cloud');

    // Preview, History and Edit sit in the pair's ··· menu; one open menu at a time; Escape closes it
    const menu = /** @type {HTMLDetailsElement} */ (win.querySelector('[data-pair-id="docs-drive"] .sy-more-menu'));
    expect(menu.querySelector('[data-sy-preview="docs-drive"]')).toBeTruthy();
    expect(menu.querySelector('[data-sy-history="docs-drive"]')).toBeTruthy();
    expect(menu.querySelector('[data-sy-edit-pair="docs-drive"]')).toBeTruthy();
    menu.open = true;
    win.querySelector('[data-sy-tab="cloud"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(menu.open).toBe(false);
    const again = /** @type {HTMLDetailsElement} */ (win.querySelector('[data-pair-id="docs-drive"] .sy-more-menu'));
    again.open = true;
    again.querySelector('summary')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(again.open).toBe(false);

    // the cloud account says its service, its owner under it
    const remote = win.querySelector('.sy-main .sy-list .sy-row-main[title="gdrive"]');
    expect(remote?.querySelector('.sy-row-title')?.textContent).toContain('Google Drive');

    // runs: Pair, Result, Changes, Average (speed), Moved, When; changes in words
    await vi.waitFor(() => {
      expect(win.querySelector('#sy-history-section table.kb-datatable')).toBeTruthy();
    });
    const heads = [...win.querySelectorAll('#sy-history-section th')].map((th) => th.textContent?.trim());
    expect(heads).toEqual(['Pair', 'Result', 'Changes', 'Average', 'Moved', 'When']);
    const row = win.querySelector('#sy-history-section tbody tr');
    expect(row?.textContent).toContain('3 up · 1 down');
    expect(row?.textContent).toContain('Preview');

    // Devices: Pair a computer is the main button; the header copies the address as a plain button
    win.querySelector('[data-sy-tab="devices"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-sy-act="open-pair-device-sheet"]')).toBeTruthy());
    expect(win.querySelector('[data-sy-act="open-pair-device-sheet"]')?.textContent).toContain('Pair a computer');
    expect(win.querySelectorAll('.sy-top-actions .sy-btn.is-primary')).toHaveLength(0);
    expect(win.querySelector('.sy-top-actions [data-sy-copy]')?.textContent).toContain('Copy address');
    expect(win.textContent).toContain('This Kiboto’s ID');
    expect(win.textContent).toContain('Paired computers');
    // a computer's folders by their names
    expect(win.querySelector('.sy-main .sy-row-sub')?.textContent).toContain('Work');

    // phone header: speed limit and refresh move into ···
    const phoneMenu = /** @type {HTMLDetailsElement} */ (win.querySelector('.sy-top-actions .sy-more-menu'));
    expect(phoneMenu.querySelector('[data-sy-act="open-bw-sheet"]')).toBeTruthy();
    expect(phoneMenu.querySelector('[data-sy-act="refresh"]')).toBeTruthy();
  });

  it('opens Add/Edit Cloud Pair side sheet with uiField, preserves focus/custom schedules, submits PUT /api/sync/pairs, and passes axe-core', async () => {
    const customScheduleOverview = {
      ...SAMPLE_OVERVIEW,
      cloud_pairs: [{ ...SAMPLE_OVERVIEW.cloud_pairs[0], every_hours: 8 }, SAMPLE_OVERVIEW.cloud_pairs[1]],
    };
    apiGet.mockResolvedValue(customScheduleOverview);
    apiPut.mockResolvedValue({ id: 'work-docs' });

    await openSyncApp({ tab: 'cloud' });
    const win = document.getElementById(WIN_ID);

    const openBtn = win.querySelector('[data-sy-act="open-pair-sheet"]');
    openBtn?.focus();
    openBtn?.click();
    const sheet = win.querySelector('.sy-sheet[role="dialog"]');
    expect(sheet).toBeTruthy();
    expect(sheet.querySelectorAll('.kb-field').length).toBeGreaterThanOrEqual(4);

    // Honest direction chips with plain-English two-way assurance note
    expect(sheet.querySelectorAll('[data-sy-direction]')).toHaveLength(3);
    expect(sheet.querySelector('.sy-sheet-info')?.textContent).toContain('Two-way sync');

    // Accessibility check while side sheet is open
    const sheetResults = await axe.run(win);
    expect(sheetResults.violations).toEqual([]);

    // Provider chip updates remote prefix AND preserves focus on the clicked chip
    sheet.querySelector('[data-sy-provider="onedrive"]')?.click();
    expect(win.querySelector('#sy-f-remote')?.value).toBe('onedrive:');
    expect(document.activeElement).toBe(win.querySelector('[data-sy-provider="onedrive"]'));

    // Fill fields and submit
    win.querySelector('#sy-f-name').value = 'Work Docs';
    win.querySelector('#sy-f-local').value = '/mnt/user/work';
    win.querySelector('#sy-f-remote').value = 'onedrive:Work';
    win.querySelector('#sy-f-every').value = '4';
    win.querySelector('#sy-pair-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    await vi.waitFor(() => {
      expect(apiPut).toHaveBeenCalledWith('/api/sync/pairs', {
        id: 'work-docs',
        new: true,
        name: 'Work Docs',
        local: '/mnt/user/work',
        remote: 'onedrive:Work',
        direction: 'two-way',
        conflict_policy: 'keep_both',
        every_hours: 4,
        max_delete: 25,
        ignore_filters: [],
      });
    });
    expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(true);

    // Edit existing pair preserves custom non-preset every_hours (8), closes on document Escape, and restores focus
    const editBtn = win.querySelector('[data-sy-edit-pair="docs-drive"]');
    editBtn?.focus();
    editBtn?.click();
    expect(win.querySelector('#sy-f-name')?.value).toBe('Documents');
    expect(win.querySelector('#sy-f-local')?.value).toBe('/mnt/storage/Documents');
    expect(win.querySelector('#sy-f-every')?.value).toBe('8');

    // Clicking a chip then pressing Escape on document still closes sheet & restores focus to editBtn
    win.querySelector('[data-sy-provider="dropbox"]')?.click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(true);
    expect(document.activeElement).toBe(editBtn);
  });

  it('passes axe-core in light mode and phone/mobile layout without inline styles or unstyled buttons', async () => {
    document.body.classList.add('theme-light', 'mobile-mode', 'phone-shell');
    try {
      apiGet.mockResolvedValue(SAMPLE_OVERVIEW);
      await openSyncApp();
      const win = document.getElementById(WIN_ID);
      expect(win).toBeTruthy();

      // Zero inline style attributes and zero unstyled buttons
      expect(win.querySelector('[style]')).toBeNull();
      const unstyledButtons = [...win.querySelectorAll('button')].filter((b) => !b.getAttribute('class'));
      expect(unstyledButtons).toEqual([]);

      const results = await axe.run(win);
      expect(results.violations).toEqual([]);
    } finally {
      document.body.classList.remove('theme-light', 'mobile-mode', 'phone-shell');
    }
  });

  it('supports dry-run preview, approve & enable, forget pair, ignore presets, direction/conflict policy, and test connection', async () => {
    const richOverview = {
      ...SAMPLE_OVERVIEW,
      failed_count: 1,
      all_paused: false,
      bandwidth: { limit_mb_s: 0, quiet_enabled: false, quiet_start: '08:00', quiet_end: '22:00' },
      cloud_pairs: [
        {
          ...SAMPLE_OVERVIEW.cloud_pairs[0],
          state: 'previewed',
          status: 'pending_preview',
          can_run: false,
          max_delete: 20,
          conflict_policy: 'keep_both',
          ignore_filters: ['*.tmp', '.DS_Store', 'Thumbs.db', '*.part', 'dist/**', '.git/**'],
          preview: {
            ok: true,
            to_remote: 2,
            to_local: 1,
            delete_remote: 1,
            delete_local: 0,
            conflicts: 1,
            too_many_deletes: true,
            first_run: true,
            at: 1700000100,
            files: { to_remote: ['a.txt', 'b.txt'], conflicts: ['c.txt'] },
          },
        },
      ],
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/sync-hub/history')) {
        return Promise.resolve({
          total: 1,
          runs: [
            {
              id: 'run-1',
              pair_id: 'docs-drive',
              pair_name: 'Documents',
              kind: 'run',
              status: 'error',
              started_at: 1700000000,
              finished_at: 1700000010,
              to_remote: 2,
              to_local: 0,
              delete_remote: 0,
              delete_local: 0,
              conflicts: 0,
              bytes_transferred: 4096,
              error: 'rate limit reached',
              files: { to_remote: ['notes.md'] },
            },
          ],
        });
      }
      return Promise.resolve(richOverview);
    });
    apiPost.mockResolvedValue({
      ok: true,
      remote_reachable: true,
      folder_exists: false,
      will_create: true,
      sample_dirs: ['Archive', 'Work'],
      error: '',
    });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiDelete.mockResolvedValue({ status: 'deleted', pair_id: 'docs-drive' });

    await openSyncApp({ tab: 'cloud' });
    const win = document.getElementById(WIN_ID);

    // Filter chips truncate >4 with +2 more
    expect(win.querySelectorAll('.sy-filter-chip')).toHaveLength(4);
    expect(win.querySelector('.sy-filter-more')?.textContent).toContain('+2');

    // Trigger Preview -> expands inline preview panel with counts, sample files, and too_many_deletes warning
    win.querySelector('[data-sy-preview="docs-drive"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive/preview', {});
    });
    await vi.waitFor(() => {
      const box = win.querySelector('[data-sy-preview-box="docs-drive"]');
      expect(box).toBeTruthy();
      expect(box.textContent).toContain('Safety stop');
      expect(box.textContent).toContain('a.txt');
    });

    // Approve & enable
    win.querySelector('[data-sy-approve="docs-drive"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive/approve', {});
    });

    // Recent runs history table & expandable details row
    await vi.waitFor(() => {
      expect(win.querySelector('#sy-history-section table.kb-datatable')).toBeTruthy();
    });
    win.querySelector('[data-sy-run-detail="run-1"]')?.click();
    expect(win.querySelector('.sy-hist-detail')?.textContent).toContain('rate limit reached');

    // Retry failed header button
    win.querySelector('[data-sy-act="retry-failed"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/retry-failed', {});
    });

    // Edit sheet: test connection + sample_dirs chip, direction toggle hides conflict policy, ignore preset toggles, Forget calls DELETE
    win.querySelector('[data-sy-edit-pair="docs-drive"]')?.click();
    expect(win.querySelector('#sy-f-conflict')).toBeTruthy();
    win.querySelector('[data-sy-direction="push"]')?.click();
    expect(win.querySelector('#sy-f-conflict')).toBeNull();
    expect(win.querySelector('.sy-sheet-info')?.textContent).toContain('Copy to the cloud: mirrors');

    win.querySelector('[data-sy-ignore-preset="dev"]')?.click();
    expect(win.querySelector('#sy-f-ignores')?.value).toContain('node_modules/**');

    win.querySelector('[data-sy-act="test-remote"]')?.click();
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/pairs/test-remote', { remote: 'gdrive:Docs' });
      expect(win.querySelector('[data-sy-pick-dir="Archive"]')).toBeTruthy();
    });
    win.querySelector('[data-sy-pick-dir="Archive"]')?.click();
    expect(win.querySelector('#sy-f-remote')?.value).toBe('gdrive:Archive');

    // Forget pair guarded by showDangerConfirm -> DELETE /api/sync-hub/pairs/docs-drive
    const forgetBtn = win.querySelector('[data-sy-act="forget-pair"]');
    expect(forgetBtn?.classList.contains('is-danger')).toBe(true);
    expect(forgetBtn?.innerHTML).toContain('#i-trash');
    forgetBtn?.click();
    await vi.waitFor(() => {
      expect(showDangerConfirm).toHaveBeenCalled();
      expect(apiDelete).toHaveBeenCalledWith('/api/sync-hub/pairs/docs-drive');
    });
  });

  it('supports Pause All, Speed Limit & Quiet Hours sheet, and Syncthing Pair/Unpair Device with 0 axe violations', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/desktop-sync') {
        return Promise.resolve({
          installed: true,
          running: true,
          connected: true,
          device_id: 'NAS-ID-1234567',
          folders: [{ path: '/mnt/storage/Work', label: 'Work', state: 'up_to_date' }],
          computers: [],
        });
      }
      return Promise.resolve({
        ...SAMPLE_OVERVIEW,
        all_paused: false,
        failed_count: 0,
        bandwidth: { limit_mb_s: 5, quiet_enabled: true, quiet_start: '08:00', quiet_end: '22:00' },
      });
    });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiPost.mockResolvedValue({ status: 'ok' });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openSyncApp({ tab: 'overview' });
    const win = document.getElementById(WIN_ID);

    // Pause all toggle
    win.querySelector('[data-sy-act="toggle-pause-all"]')?.click();
    await vi.waitFor(() => {
      expect(apiPut).toHaveBeenCalledWith('/api/sync-hub/pairs/pause-all', { paused: true });
    });

    // Speed limit sheet -> axe-core + submit PUT /api/sync-hub/settings/bandwidth
    win.querySelector('[data-sy-act="open-bw-sheet"]')?.click();
    expect(win.querySelector('#sy-bw-form')).toBeTruthy();
    expect((await axe.run(win)).violations).toEqual([]);
    win.querySelector('[data-sy-bw-preset="10"]')?.click();
    win.querySelector('#sy-bw-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(apiPut).toHaveBeenCalledWith('/api/sync-hub/settings/bandwidth', {
        limit_mb_s: 10,
        quiet_enabled: true,
        quiet_start: '08:00',
        quiet_end: '22:00',
      });
    });

    // Devices tab: + Pair device sheet (GET /api/desktop-sync -> POST /api/desktop-sync/computers) + Unpair
    win.querySelector('#sy-tab-devices')?.click();
    win.querySelector('[data-sy-act="open-pair-device-sheet"]')?.click();
    await vi.waitFor(() => {
      expect(apiGet).toHaveBeenCalledWith('/api/desktop-sync');
      expect(win.querySelector('#sy-dev-id')).toBeTruthy();
    });
    expect((await axe.run(win)).violations).toEqual([]);

    const validId = 'ABCDEFG-HIJKLMN-OPQRSTU-VWXYZ23-4567234-5672345-6723456-7234567';
    win.querySelector('#sy-dev-id').value = validId;
    win.querySelector('#sy-dev-name').value = 'Office Mac';
    win.querySelector('#sy-device-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/desktop-sync/computers', {
        device_id: validId,
        name: 'Office Mac',
        folders: ['/mnt/storage/Work'],
      });
    });

    // Unpair computer guarded by showDangerConfirm -> DELETE /api/desktop-sync/computers/DEV-1
    win.querySelector('[data-sy-unpair-device="DEV-1"]')?.click();
    await vi.waitFor(() => {
      expect(apiDelete).toHaveBeenCalledWith('/api/desktop-sync/computers/DEV-1');
    });
  });

  it('handles bidirectional preset sync, sibling sample_dirs selection, quiet hours validation, and Escape with confirm modal', async () => {
    apiGet.mockResolvedValue({
      ...SAMPLE_OVERVIEW,
      all_paused: false,
      failed_count: 0,
      bandwidth: { limit_mb_s: 5, quiet_enabled: true, quiet_start: '08:00', quiet_end: '22:00' },
    });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiPost.mockResolvedValue({
      ok: true,
      remote_reachable: true,
      folder_exists: true,
      will_create: false,
      sample_dirs: ['Documents', 'Photos'],
      error: '',
    });

    await openSyncApp({ tab: 'cloud' });
    const win = document.getElementById(WIN_ID);

    // 1. Open Edit sheet -> test connection on gdrive:Shared -> click Documents then Photos -> must NOT nest
    win.querySelector('[data-sy-edit-pair="docs-drive"]')?.click();
    const remoteInput = win.querySelector('#sy-f-remote');
    remoteInput.value = 'gdrive:Shared';
    win.querySelector('[data-sy-act="test-remote"]')?.click();
    await vi.waitFor(() => {
      expect(win.querySelector('[data-sy-pick-dir="Documents"]')).toBeTruthy();
    });
    win.querySelector('[data-sy-pick-dir="Documents"]')?.click();
    expect(win.querySelector('#sy-f-remote')?.value).toBe('gdrive:Shared/Documents');
    win.querySelector('[data-sy-pick-dir="Photos"]')?.click();
    expect(win.querySelector('#sy-f-remote')?.value).toBe('gdrive:Shared/Photos');

    // Typing into #sy-f-remote clears stale test result in place
    const remEl = win.querySelector('#sy-f-remote');
    remEl.value = 'gdrive:Other';
    remEl.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('.sy-test-result')).toBeNull();

    // 2. Bidirectional #sy-f-ignores textarea <-> preset chip aria-pressed sync without losing focus
    const igEl = win.querySelector('#sy-f-ignores');
    igEl.focus();
    igEl.value = '.DS_Store\nThumbs.db\ndesktop.ini\n._*';
    igEl.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('[data-sy-ignore-preset="os"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(document.activeElement).toBe(igEl);

    // 3. Escape must NOT close Edit Pair sheet while #confirm-toast-modal is visible
    const fakeModal = document.createElement('div');
    fakeModal.id = 'confirm-toast-modal';
    document.body.appendChild(fakeModal);
    try {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(false);

      // Once confirm modal hides, Escape closes the Edit Pair sheet cleanly
      fakeModal.style.display = 'none';
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(true);
    } finally {
      fakeModal.remove();
    }

    // 4. Bandwidth sheet: bidirectional input sync + Quiet Hours start === end client-side rejection
    win.querySelector('[data-sy-act="open-bw-sheet"]')?.click();
    const limitEl = win.querySelector('#sy-bw-limit');
    limitEl.value = '25';
    limitEl.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('[data-sy-bw-preset="25"]')?.getAttribute('aria-pressed')).toBe('true');

    win.querySelector('#sy-bw-start').value = '09:00';
    win.querySelector('#sy-bw-end').value = '09:00';
    apiPut.mockClear();
    win.querySelector('#sy-bw-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(apiPut).not.toHaveBeenCalled();
    expect(win.querySelector('.sy-sheet [role="alert"]')?.textContent).toContain('different');
  });

  it('embeds live Phone Backup & Friends Sync in Devices tab, macOS/Windows presets, and Keep newer for all', async () => {
    const multiOverview = structuredClone(SAMPLE_OVERVIEW);
    multiOverview.conflict_count = 2;
    multiOverview.conflicts = [
      {
        id: 'c-1',
        filename: 'budget.csv',
        path: '/mnt/storage/Documents/budget.csv',
        pair_name: 'Documents',
        source: 'cloud',
        source_label: 'Google Drive',
        nas_version: { size: 100, mtime: 2000, path: '/mnt/storage/Documents/budget.csv' },
        other_version: { size: 120, mtime: 1000, path: 'gdrive:Docs/budget.csv' },
      },
      {
        id: 'c-2',
        filename: 'notes.md',
        path: '/mnt/storage/Documents/notes.md',
        pair_name: 'Documents',
        source: 'device',
        source_label: 'Laptop',
        nas_version: { size: 50, mtime: 1000, path: '/mnt/storage/Documents/notes.md' },
        other_version: { size: 80, mtime: 3000, path: 'Laptop/notes.md' },
      },
    ];
    apiGet.mockImplementation(async (url) => {
      if (url === '/api/sync-hub/overview') return multiOverview;
      if (url === '/api/immich') return { url: 'https://photos.example.local', sso: true, phone_done: true };
      if (url === '/api/federation/folders') {
        return {
          on: true,
          shares: [],
          incoming: [{ id: 'ff-1', name: 'Family Photos', box: 'FriendBox' }],
          syncs: [
            {
              share: 'ff-1',
              peer: 'peer-1',
              box: 'FriendBox',
              name: 'Family Photos',
              direction: 'two-way',
              target: 'Photos',
              sub: 'Shared',
            },
          ],
        };
      }
      return { runs: [] };
    });
    apiPost.mockResolvedValue({ ok: true });

    await openSyncApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Switch to Devices tab -> loads Phone Backup & Friends Sync live sections
    win.querySelector('#sy-tab-devices')?.click();
    await vi.waitFor(() =>
      expect(win.querySelector('#sy-phone-backup-card')?.textContent).toContain('photos.example.local')
    );
    expect(win.querySelector('#sy-phone-backup-card')?.textContent).toContain('Backing up');
    expect(win.querySelector('#sy-friends-sync-card')?.textContent).toContain('Family Photos');

    // Run Friends Sync pair directly from Sync Hub & open real Friends settings pane
    win.querySelector('[data-sy-friend-run="ff-1"]')?.click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/federation/folders/in/ff-1/sync/run', {}));
    win.querySelector('[data-sy-act="open-friends-settings"]')?.click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-network-wireguard');

    // Edit pair sheet exposes macOS and Windows 1-click ignore presets
    win.querySelector('#sy-tab-cloud')?.click();
    win.querySelector('[data-sy-edit-pair="docs-drive"]')?.click();
    win.querySelector('[data-sy-ignore-preset="macos"]')?.click();
    win.querySelector('[data-sy-ignore-preset="windows"]')?.click();
    const igVal = /** @type {HTMLTextAreaElement} */ (win.querySelector('#sy-f-ignores')).value;
    expect(igVal).toContain('.Spotlight-V100');
    expect(igVal).toContain('Thumbs.db');
    win.querySelector('[data-sy-act="close-sheet"]')?.click();

    // Conflicts tab: Keep newer for all resolves c-1 with keep_nas and c-2 with keep_device
    apiPost.mockClear();
    win.querySelector('#sy-tab-conflicts')?.click();
    const bulkBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-sy-act="resolve-all-newer"]'));
    expect(bulkBtn).toBeTruthy();
    bulkBtn?.click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/conflicts/resolve', {
        conflict_id: 'c-1',
        resolution: 'keep_nas',
      })
    );
    expect(apiPost).toHaveBeenCalledWith('/api/sync-hub/conflicts/resolve', {
      conflict_id: 'c-2',
      resolution: 'keep_device',
    });
  });

  it('hides Friends Sync card on HTTP 403 instead of misreporting it as Off', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url === '/api/sync-hub/overview') return SAMPLE_OVERVIEW;
      if (url === '/api/immich') return { url: '' };
      if (url === '/api/federation/folders') {
        const err = Object.assign(new Error('Forbidden'), { status: 403 });
        throw err;
      }
      return { runs: [] };
    });
    await openSyncApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    win.querySelector('#sy-tab-devices')?.click();
    await vi.waitFor(() => expect(win.querySelector('#sy-phone-backup-card')).toBeTruthy());
    await vi.waitFor(() => expect(win.querySelector('#sy-friends-sync-card')).toBeNull());
  });
});
