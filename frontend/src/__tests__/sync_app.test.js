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
    expect(win.querySelector('.sy-canvas .sy-rail .sy-know')?.textContent).toContain('never wakes sleeping disks');

    // Needs-attention conflict card on Overview with Why / What to do & primary Keep Both
    const conflictCard = win.querySelector('.sy-need[data-conflict-id="conf-1"]');
    expect(conflictCard).toBeTruthy();
    expect(conflictCard.textContent).toContain('Why:');
    expect(conflictCard.textContent).toContain('What to do:');
    expect(conflictCard.querySelector('[data-sy-mode="keep_both"]')?.classList.contains('is-primary')).toBe(true);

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

    // No unbacked direction buttons; renders plain-English two-way assurance note
    expect(sheet.querySelector('[data-sy-dir]')).toBeNull();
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
        every_hours: 4,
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
});
