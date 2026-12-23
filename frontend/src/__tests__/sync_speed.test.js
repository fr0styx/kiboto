/**
 * later-sync: how fast a cloud sync goes, in the Sync window: a running pair's graph and Now / Average / Peak,
 * kept up to date every few seconds while it runs; each run's Average in History, its graph in its details, and a
 * pair's last 24 hours.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({ api: { get: apiGet, post: apiPost, put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm: vi.fn() }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  const user = { username: 'sam', role_id: 'admin', scopes: ['*'] };
  return { ...actual, currentUser: () => user, canOpen: (route, u) => actual.canOpen(route, u ?? user) };
});

const MB = 1024 * 1024;
const NOW_S = Math.floor(Date.now() / 1000);
const LIVE = {
  samples: [
    [5, 6 * MB],
    [10, 12 * MB],
    [15, 18 * MB],
    [20, 12 * MB],
  ],
  now: 12 * MB,
  average: 10 * MB,
  peak: 18 * MB,
  bytes: 200 * MB,
  seconds: 20,
  every: 5,
  started_at: NOW_S - 20,
};

const pair = (over = {}) => ({
  id: 'photos',
  name: 'Family photos',
  provider: 'Google Drive',
  remote_type: 'drive',
  local_path: '/mnt/pool/Photos',
  remote_path: 'gdrive:Photos',
  direction: 'push',
  every_hours: 6,
  last_sync: NOW_S - 3600,
  ignore_filters: [],
  status: 'syncing',
  state: 'active',
  paused: false,
  running: true,
  last_result: 'ok',
  can_run: false,
  speed: LIVE,
  ...over,
});

const overview = (pairs) => ({
  active_count: 1,
  is_syncing: pairs.some((p) => p.running),
  conflict_count: 0,
  resolved_count: 0,
  spindown_safe: true,
  cloud_pairs: pairs,
  configured_remotes: [],
  devices: { syncthing: { installed: false }, webdav: { enabled: false } },
  conflicts: [],
  capabilities: { can_manage_cloud: true, can_manage_devices: true, can_resolve_conflicts: true, is_admin: true },
});

const RUNS = [
  {
    id: 'run-1',
    pair_id: 'photos',
    pair_name: 'Family photos',
    kind: 'run',
    status: 'ok',
    started_at: NOW_S - 7200,
    finished_at: NOW_S - 6962,
    duration_s: 238,
    to_remote: 412,
    bytes_transferred: 1700 * MB,
    files: {},
    speed: { ...LIVE, average: 7 * MB, peak: 15 * MB, started_at: NOW_S - 7200 },
  },
  {
    id: 'run-2',
    pair_id: 'photos',
    pair_name: 'Family photos',
    kind: 'preview',
    status: 'ok',
    started_at: NOW_S - 9000,
    finished_at: NOW_S - 8990,
    to_remote: 3,
    bytes_transferred: 0,
  },
  {
    id: 'run-3',
    pair_id: 'photos',
    pair_name: 'Family photos',
    kind: 'run',
    status: 'ok',
    started_at: NOW_S - 3 * 86400,
    finished_at: NOW_S - 3 * 86400 + 60,
    to_remote: 1,
    bytes_transferred: 5 * MB,
    speed: { ...LIVE, average: 2 * MB, peak: 99 * MB, started_at: NOW_S - 3 * 86400 },
  },
];

describe('sync-speed.js pieces', () => {
  let sp;
  beforeEach(async () => {
    sp = await import('../components/sync-app/sync-speed.js');
  });

  it('says speeds, durations and averages in words', () => {
    expect(sp.rateText(12 * MB)).toBe('12 MB/s');
    expect(sp.rateText(-5)).toBe('0 B/s');
    expect(sp.tookText(238)).toBe('3 min 58 sec');
    expect(sp.tookText(7260)).toBe('2 h 1 min');
    expect(sp.tookText(9)).toBe('9 sec');
    expect(String(sp.averageCell(RUNS[0]))).toBe('7 MB/s');
    expect(String(sp.averageCell(RUNS[1]))).toContain('No speed was measured for this run.');
    expect(sp.hasSpeed({ samples: [['x', 1]] })).toBe(false);
    expect(sp.anyRunning(overview([pair({ running: false, status: 'idle' })]))).toBe(false);
    expect(sp.anyRunning(overview([pair()]))).toBe(true);
  });

  it('draws a run so far, waits for the first numbers, and draws a finished run and a day', () => {
    document.body.innerHTML = `<div id="a">${sp.liveHtml(LIVE)}</div><div id="b">${sp.liveHtml(null)}</div>`;
    expect(document.querySelector('#a .syspeed-stats')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'Now 12 MB/s · Average 10 MB/s · Peak 18 MB/s'
    );
    expect(document.querySelector('#a svg')?.getAttribute('aria-label')).toBe('Speed of this run so far');
    // from the start (0) through each sample
    expect(document.querySelector('#a polyline')?.getAttribute('points')?.split(' ')).toHaveLength(5);
    expect(document.querySelector('#b')?.textContent).toContain('Speed shows after the first few seconds.');

    document.body.innerHTML = String(sp.runDetailHtml(RUNS[0]));
    expect(document.querySelector('.syspeed-title')?.textContent).toBe('Speed during this run');
    expect(document.querySelector('.syspeed-stats')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'Average 7 MB/s · Peak 15 MB/s · Took 3 min 58 sec'
    );
    expect(document.querySelector('.syspeed-plot')?.getAttribute('role')).toBe('img');
    expect(document.querySelector('.syspeed-y-top')?.textContent).toBe('19.8 MB/s');
    expect(document.querySelector('.syspeed-note')?.textContent).toBe('Samples every 5 seconds while it ran.');
    expect(String(sp.runDetailHtml(RUNS[1]))).toBe('');

    // the last 24 hours: runs (not previews) and what they moved; a run three days ago is left out
    document.body.innerHTML = String(sp.dayHtml(RUNS, { nowS: NOW_S, since: 'Yesterday 10:00' }));
    expect(document.querySelector('.syspeed-stats')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'Runs 1 · Moved 1.7 GB · Peak 15 MB/s'
    );
    expect(document.querySelectorAll('polyline')).toHaveLength(1);
    const xs = document
      .querySelector('polyline')
      ?.getAttribute('points')
      ?.split(' ')
      .map((p) => Number(p.split(',')[0]));
    // two hours ago, on a day 600 wide: near the right end
    expect(xs?.[0]).toBeGreaterThan(540);
    expect(document.querySelector('.syspeed-x-left')?.textContent).toBe('Yesterday 10:00');
    expect(document.querySelector('.syspeed-x-right')?.textContent).toBe('Now');
    document.body.innerHTML = String(sp.dayHtml([RUNS[2]], { nowS: NOW_S, since: 'x' }));
    expect(document.body.textContent).toContain('No run in the last 24 hours measured its speed.');
  });
});

describe('the Sync window', () => {
  let mod;
  beforeEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    apiGet.mockReset();
    apiPost.mockReset();
    window.DockManager = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), unregister: vi.fn() };
    mod = await import('../components/sync-app/sync-app.js');
  });
  afterEach(() => {
    mod?.closeSyncApp?.();
    delete window.DockManager;
    vi.useRealTimers();
  });

  it('shows a running pair’s speed and brings it up to date in place every few seconds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let state = overview([pair()]);
    apiGet.mockImplementation(async (url) => (url.startsWith('/api/sync-hub/history') ? { runs: RUNS } : state));
    await mod.openSyncApp({ tab: 'cloud' });
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    await vi.waitFor(() => expect(win.querySelector('[data-sy-speed="photos"] .syspeed-stats')).toBeTruthy());
    expect(win.querySelector('[data-sy-speed="photos"]')?.textContent).toContain('Now');
    const row = win.querySelector('[data-pair-id="photos"]');
    const overviewCalls = () => apiGet.mock.calls.filter(([u]) => u === '/api/sync-hub/overview').length;
    const before = overviewCalls();

    state = overview([pair({ speed: { ...LIVE, now: 3 * MB } })]);
    await vi.advanceTimersByTimeAsync(5000);
    expect(overviewCalls()).toBe(before + 1);
    // the same row: only its speed changed
    expect(win.querySelector('[data-pair-id="photos"]')).toBe(row);
    expect(win.querySelector('[data-sy-speed="photos"]')?.textContent).toContain('3 MB/s');

    // hidden: no asking; shown again: asks again
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    await vi.advanceTimersByTimeAsync(5000);
    const whileHidden = overviewCalls();
    await vi.advanceTimersByTimeAsync(15000);
    expect(overviewCalls()).toBe(whileHidden);
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(5000);
    expect(overviewCalls()).toBe(whileHidden + 1);

    // the run ended: the window and History again, and no more asking
    state = overview([pair({ running: false, status: 'idle', speed: null, can_run: true })]);
    await vi.advanceTimersByTimeAsync(5000);
    await vi.waitFor(() => expect(win.querySelector('[data-sy-speed]')).toBeNull());
    const after = overviewCalls();
    await vi.advanceTimersByTimeAsync(20000);
    expect(overviewCalls()).toBe(after);
  });

  it('closing the window stops the asking', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    apiGet.mockImplementation(async (url) =>
      url.startsWith('/api/sync-hub/history') ? { runs: [] } : overview([pair({ speed: null })])
    );
    await mod.openSyncApp({ tab: 'cloud' });
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    await vi.waitFor(() => expect(win.querySelector('.syspeed-wait')).toBeTruthy());
    mod.closeSyncApp();
    const calls = apiGet.mock.calls.length;
    await vi.advanceTimersByTimeAsync(20000);
    expect(apiGet.mock.calls.length).toBe(calls);
  });

  it('History: each run’s Average, its graph in Details, and a pair’s last 24 hours; passes axe', async () => {
    apiGet.mockImplementation(async (url) =>
      url.startsWith('/api/sync-hub/history')
        ? { runs: RUNS }
        : overview([pair({ running: false, status: 'idle', speed: null })])
    );
    await mod.openSyncApp({ tab: 'cloud' });
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    await vi.waitFor(() => expect(win.querySelector('#sy-history-section tbody tr')).toBeTruthy());
    const cells = [...win.querySelectorAll('#sy-history-section tbody tr')[0].querySelectorAll('td')].map((td) =>
      td.textContent?.trim()
    );
    expect(cells[3]).toBe('7 MB/s');
    // a preview has no speed and nothing else to show: no Details
    expect(win.querySelector('[data-sy-run-detail="run-2"]')).toBeNull();
    win.querySelector('[data-sy-run-detail="run-1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.sy-hist-detail .syspeed-run')).toBeTruthy());
    expect(win.querySelector('.sy-hist-detail-row td')?.getAttribute('colspan')).toBe('6');
    expect(win.querySelector('#sy-history-section .syspeed-day')).toBeNull();

    // the pair's own History: its last 24 hours on top
    win.querySelector('[data-sy-history="photos"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('#sy-history-section .syspeed-day')).toBeTruthy());
    expect(win.querySelector('.syspeed-day .syspeed-x-left')?.textContent).toMatch(/^Yesterday /);
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);
  });
});
