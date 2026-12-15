/**
 * Jobs part 2 (jobscv-b): Partly done with the items left out and a button that runs only those
 * again, a failed backup's reason with the advice and button that fit (Wake and retry asks first),
 * Pause and Resume where a job keeps its place, a running job that can't pause saying why, and the
 * Notification Center's backup advice.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() }, auth: {}, ApiError: class extends Error {} }));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn((el) => {
    el.style.display = 'flex';
  }),
  makeDraggable: vi.fn(),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/transfer-center.js', async (importOriginal) => ({
  .../** @type {any} */ (await importOriginal()),
  transferCenter: { connect: vi.fn(), asJobs: () => [], onAction: vi.fn(), clearFinished: vi.fn() },
}));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { openJobsApp, sortJobs, _resetJobsAppForTesting } from '../components/jobs-app.js';
import { backupAdvice } from '../components/backup-advice.js';

const at = (h, m = 0, d = 13) => new Date(2026, 11, d, h, m).getTime() / 1000;
const NOW = new Date(2026, 11, 13, 10, 0).getTime();

const COPY = () => ({
  id: 'transfer:t1',
  kind: 'transfer',
  title: '3 of 41 files couldn’t be copied to Den',
  title_id: 'jobs.w.partly_copy',
  title_params: { n: 3, all: 41, place: 'Den' },
  status: 'partial',
  finished_at: at(9, 40),
  skipped: [
    { path: '/pool/Sam/a.jpg', to: '/pool/Den', name: 'a.jpg', code: 'full', error: 'The drive is full' },
    { path: '/pool/Sam/b.jpg', to: '/pool/Den', name: 'b.jpg', code: 'full', error: 'The drive is full' },
    { path: '/pool/Sam/x/c.jpg', to: '/pool/Den/x', name: 'c.jpg', code: 'full', error: 'The drive is full' },
  ],
  skipped_n: 3,
  retry: 'files',
  retry_with: { action: 'copy', policy: 'rename' },
});

const JOBS = () => ({
  active: [
    {
      id: 'backup:b2',
      kind: 'backup',
      title: 'Back up “Photos”',
      status: 'running',
      percent: 40,
      can_pause: true,
      started_at: at(9, 50),
    },
    { id: 'storage:check:tank', kind: 'storage_check', title: 'Checking tank', status: 'paused', can_pause: true },
    { id: 'job:upd', kind: 'app_update', title: 'Updating Music', status: 'running', started_at: at(9, 58) },
  ],
  history: [
    COPY(),
    {
      id: 'backup:b1:1',
      kind: 'backup',
      title: 'Backup: Family documents',
      status: 'partial',
      error: 'Upload left out 2 file(s)',
      reason: 'other',
      finished_at: at(3, 0),
      skipped: [{ path: 'Docs/tax.pdf', error: 'Kiboto may not read it' }],
      skipped_n: 102,
      retry: 'backup',
    },
    {
      id: 'backup:b3:1',
      kind: 'backup',
      title: 'Backup: Old projects',
      status: 'error',
      error: 'not mounted',
      reason: 'target_missing',
      finished_at: at(2, 0),
    },
    {
      id: 'job:apps',
      kind: 'apps_update_all',
      title: 'Update all apps',
      status: 'partial',
      finished_at: at(4, 0),
      skipped: [{ path: 'music', error: 'its new version did not start' }],
      skipped_n: 1,
      retry: 'apps',
    },
  ],
});

const win = () => /** @type {HTMLElement} */ (document.getElementById('jobs-app-window'));
const card = (id) => /** @type {HTMLElement} */ (win().querySelector(`.jobsapp-need[data-job="${id}"]`));
const click = (el) => /** @type {HTMLElement} */ (el).click();

beforeEach(() => {
  _resetJobsAppForTesting();
  document.body.innerHTML = '';
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'] };
  api.get.mockReset();
  api.post.mockReset().mockResolvedValue({});
  vi.mocked(showToast).mockReset();
  api.get.mockImplementation((url) => Promise.resolve(url === '/api/jobs/coming-up' ? { items: [] } : JOBS()));
});

afterEach(() => {
  _resetJobsAppForTesting();
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('sorting', () => {
  it('puts today’s partly done jobs under Needs you, never under Finished today', () => {
    const s = sortJobs(JOBS(), [], { now: NOW });
    expect(s.needs.map((j) => j.id).sort()).toEqual(['backup:b1:1', 'backup:b3:1', 'job:apps', 'transfer:t1']);
    expect(s.today).toEqual([]);
  });

  it('a copy this browser knows takes its Partly done from the server', () => {
    const data = { active: [], history: [COPY()] };
    const mine = {
      id: 't1',
      kind: 'transfer',
      title: 'Copy 41 items',
      status: 'done',
      finished_at: at(9, 40),
      acts: [],
    };
    const s = sortJobs(data, [mine], { now: NOW });
    expect(s.needs).toHaveLength(1);
    expect(s.needs[0]).toMatchObject({ id: 't1', status: 'partial', skipped_n: 3, retry: 'files' });
    const plain = sortJobs({ active: [], history: [] }, [mine], { now: NOW });
    expect(plain.needs).toEqual([]);
  });
});

describe('Partly done', () => {
  it('lists what was left out, says what to do, and copies only those again', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(card('transfer:t1')).not.toBeNull());
    const c = card('transfer:t1');
    expect(c.classList.contains('is-warn')).toBe(true);
    expect(c.querySelector('.jobsapp-tag')?.textContent).toContain('Partly done');
    expect(c.textContent).toContain('The drive is full');
    expect(c.textContent).toContain('Make room there, then copy the left-out files again.');
    expect(c.querySelectorAll('.jobsapp-skipped li')).toHaveLength(3);
    click(c.querySelector('[data-jobsapp-retry]'));
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/fs/transfer/async', {
        sources: ['/pool/Sam/a.jpg', '/pool/Sam/b.jpg'],
        destination_dir: '/pool/Den',
        action: 'copy',
        collision_policy: 'rename',
        target_names: ['a.jpg', 'b.jpg'],
      })
    );
    expect(api.post).toHaveBeenCalledWith(
      '/api/fs/transfer/async',
      expect.objectContaining({ destination_dir: '/pool/Den/x' })
    );
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/transfer%3At1/dismiss', {}));
    expect(showToast).toHaveBeenCalledWith('Started again. You get a note when it is done.', 'success');
  });

  it('a copy that left out more than the card lists sends every one again, a part at a time (A11-REL-2)', async () => {
    const many = Array.from({ length: 1203 }, (_, i) => ({
      path: `/pool/Sam/p${i}.jpg`,
      to: i < 1100 ? '/pool/Den' : '/pool/Den/x',
      name: `p${i}.jpg`,
      code: 'full',
    }));
    api.get.mockImplementation((url) => {
      if (url === '/api/fs/transfers/t1/skipped') return Promise.resolve({ items: many });
      if (url === '/api/jobs/coming-up') return Promise.resolve({ items: [] });
      const jobs = JOBS();
      jobs.history = jobs.history.map((j) => (j.id === 'transfer:t1' ? { ...j, skipped_n: 1203 } : j));
      return Promise.resolve(jobs);
    });
    openJobsApp();
    await vi.waitFor(() => expect(card('transfer:t1')).not.toBeNull());
    click(card('transfer:t1').querySelector('[data-jobsapp-retry]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/transfer%3At1/dismiss', {}));
    const sent = api.post.mock.calls.filter(([url]) => url === '/api/fs/transfer/async').map(([, b]) => b);
    expect(sent.map((b) => [b.destination_dir, b.sources.length])).toEqual([
      ['/pool/Den', 500],
      ['/pool/Den', 500],
      ['/pool/Den', 100],
      ['/pool/Den/x', 103],
    ]);
    expect(new Set(sent.flatMap((b) => b.sources)).size).toBe(1203);
  });

  it('a retry that could not send every part keeps the card', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/api/fs/transfers/t1/skipped') return Promise.reject(new Error('offline'));
      if (url === '/api/jobs/coming-up') return Promise.resolve({ items: [] });
      const jobs = JOBS();
      jobs.history = jobs.history.map((j) => (j.id === 'transfer:t1' ? { ...j, skipped_n: 400 } : j));
      return Promise.resolve(jobs);
    });
    openJobsApp();
    await vi.waitFor(() => expect(card('transfer:t1')).not.toBeNull());
    click(card('transfer:t1').querySelector('[data-jobsapp-retry]'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(api.post).not.toHaveBeenCalledWith('/api/jobs/transfer%3At1/dismiss', {});
    expect(api.post).not.toHaveBeenCalledWith('/api/fs/transfer/async', expect.anything());
  });

  it('a backup says how many more it left out and backs up only those again', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(card('backup:b1:1')).not.toBeNull());
    const c = card('backup:b1:1');
    expect(c.textContent).toContain('Files left out: 102. The rest is in the backup.');
    expect(c.textContent).toContain('and 101 more');
    expect(c.querySelector('[data-jobsapp-retry]')?.textContent).toBe('Back up the 102 again');
    click(c.querySelector('[data-jobsapp-retry]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/backup%3Ab1%3A1/retry-skipped', {}));
  });

  it('Update all updates only the apps it left', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(card('job:apps')).not.toBeNull());
    expect(card('job:apps').querySelector('[data-jobsapp-retry]')?.textContent).toBe('Update the 1 again');
    click(card('job:apps').querySelector('[data-jobsapp-retry]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/job%3Aapps/retry-skipped', {}));
  });

  it('gives no backup or app retry to someone without those rights', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'alex', scopes: ['files:read', 'system:manage'] };
    openJobsApp();
    await vi.waitFor(() => expect(card('job:apps')).not.toBeNull());
    expect(card('job:apps').querySelector('[data-jobsapp-retry]')).toBeNull();
    expect(card('backup:b1:1').querySelector('[data-jobsapp-retry]')).toBeNull();
    expect(card('transfer:t1').querySelector('[data-jobsapp-retry]')).not.toBeNull(); // Files checks again
  });
});

describe('a failed backup’s reason', () => {
  it('advises waking the drive, and Wake and retry asks before it runs', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(card('backup:b3:1')).not.toBeNull());
    const c = card('backup:b3:1');
    expect(c.textContent).toContain('Plug the drive in or wake it');
    click(c.querySelector('[data-jobsapp-ask]'));
    expect(api.post).not.toHaveBeenCalled();
    click(card('backup:b3:1').querySelector('.jobsapp-ask [data-jobsapp-again]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/backup/schedule/b3/run', {}));
  });

  it('has advice and a button for each reason, and none for other', () => {
    expect(backupAdvice('target_full')).toMatchObject({ act: 'open', label: 'Free up space' });
    expect(backupAdvice('target_missing')).toMatchObject({ act: 'wake', label: 'Wake and retry' });
    expect(backupAdvice('auth')).toMatchObject({ act: 'open', label: 'Sign in again' });
    expect(backupAdvice('network')).toMatchObject({ act: 'retry', label: 'Retry now' });
    expect(backupAdvice('source_changed')).toMatchObject({ act: 'retry', label: 'Retry now' });
    expect(backupAdvice('other')).toBeNull();
    expect(backupAdvice('')).toBeNull();
  });

  it('Free up space and Sign in again open Backup', async () => {
    const seen = [];
    const off = KibotoEventBus.on('app:open', (d) => seen.push(d.id));
    try {
      api.get.mockImplementation((url) =>
        Promise.resolve(
          url === '/api/jobs/coming-up'
            ? { items: [] }
            : { active: [], history: [{ ...JOBS().history[2], reason: 'target_full' }] }
        )
      );
      openJobsApp();
      await vi.waitFor(() => expect(card('backup:b3:1')).not.toBeNull());
      const first = card('backup:b3:1').querySelector('.jobsapp-need-acts .is-primary');
      expect(first?.textContent).toBe('Free up space');
      click(first);
      expect(seen).toEqual(['backup']);
    } finally {
      off?.();
    }
  });
});

describe('Pause and Resume', () => {
  it('pauses and resumes where a job keeps its place; others say why they can’t', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelector('[data-jobsapp-pause]')).not.toBeNull());
    click(win().querySelector('[data-jobsapp-pause="backup:b2"]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/backup%3Ab2/pause', {}));
    click(win().querySelector('[data-jobsapp-resume="storage:check:tank"]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/storage%3Acheck%3Atank/resume', {}));
    expect(win().querySelector('.jobsapp-nopause')?.textContent).toBe(
      'Can’t pause: an app is halfway through changing.'
    );
  });
});
