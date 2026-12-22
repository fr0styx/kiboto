/**
 * Jobs as the boards draw it (jobscv-a): Needs you with Why and What to do, Running now with
 * progress, time left and its buttons, Waiting with why (Start now asks before it wakes a drive),
 * Finished today, Coming up with Change links for administrators only, and the phone's tabs.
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
vi.mock('../components/transfer-center.js', () => ({
  transferCenter: { connect: vi.fn(), asJobs: () => [], onAction: vi.fn(), clearFinished: vi.fn() },
}));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  openJobsApp,
  sortJobs,
  timeLeft,
  waitWhy,
  dayWord,
  timeWord,
  showJobsView,
  _resetJobsAppForTesting,
} from '../components/jobs-app.js';

const at = (h, m = 0, d = 13) => new Date(2026, 11, d, h, m).getTime() / 1000;
const NOW = new Date(2026, 11, 13, 10, 0).getTime();

const JOBS = () => ({
  active: [
    {
      id: 'copy:media',
      kind: 'media_import',
      title: 'Copying photos from the SD card',
      status: 'running',
      percent: 50,
      started_at: at(9, 56), // four minutes ago, half done: about 4 min left
      detail: '3.1 of 5 GB',
    },
    {
      id: 'job:kib',
      kind: 'ai_index',
      title: 'Kib is reading new files',
      status: 'running',
      percent: 18,
      owner: 'sam',
      can_cancel: true,
      started_at: at(9, 59),
    },
    {
      id: 'wait:backup:b2',
      kind: 'backup',
      title: 'Back up “Old projects”',
      title_id: 'jobs.w.backup',
      title_params: { name: 'Old projects' },
      status: 'queued',
      wait: 'drive_asleep',
      can_start_now: true,
    },
    { id: 'job:prev', kind: 'thumbnails', title: 'Making previews', status: 'queued' },
  ],
  history: [
    {
      id: 'backup:b1:1',
      kind: 'backup',
      title: 'Backup: Family documents',
      status: 'error',
      error: 'The USB drive was unplugged.',
      finished_at: at(2, 14),
    },
    { id: 'job:snap', kind: 'rollback', title: 'Nightly snapshots', status: 'done', finished_at: at(3, 0) },
    {
      id: 'job:old',
      kind: 'backup',
      title: 'Backup: last week',
      status: 'error',
      error: 'old',
      finished_at: at(3, 0, 6),
    },
  ],
});

const COMING = (canChange = true) => ({
  can_change: canChange,
  items: [
    {
      id: 'backup:b1',
      kind: 'backup',
      title: 'Back up “Family documents”',
      title_id: 'jobs.w.backup',
      title_params: { name: 'Family documents' },
      at: at(2, 0, 14),
      every: 'daily',
      app: 'backup',
      note_id: 'jobs.cu.keeps',
      note: 'Copies kept: 7',
      note_params: { n: 7 },
    },
    {
      id: 'smart:short',
      kind: 'smart_test',
      title: 'Short health test of every drive',
      title_id: 'jobs.cu.smart_short',
      at: at(4, 0, 18),
      every: 'weekly',
      app: 'drive-health',
    },
    {
      id: 'kib:read',
      kind: 'ai_index',
      title: 'Kib reads new and changed files',
      title_id: 'jobs.cu.kib',
      at: null,
      every: 'idle',
      app: 'kib',
      note_id: 'jobs.cu.idle',
      note: 'When nobody uses this Kiboto',
    },
  ],
});

function answer(coming = COMING()) {
  api.get.mockImplementation((url) => Promise.resolve(url === '/api/jobs/coming-up' ? coming : JOBS()));
}

const win = () => /** @type {HTMLElement} */ (document.getElementById('jobs-app-window'));
const click = (sel) => /** @type {HTMLElement} */ (win().querySelector(sel)).click();

beforeEach(() => {
  _resetJobsAppForTesting();
  document.body.innerHTML = '';
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'] };
  api.get.mockReset();
  api.post.mockReset().mockResolvedValue({});
  vi.mocked(showToast).mockReset();
  answer();
});

afterEach(() => {
  _resetJobsAppForTesting();
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('sorting the jobs', () => {
  it('puts a failure from today under Needs you, waits apart from runs, and today apart from older', () => {
    const s = sortJobs(JOBS(), [], { now: NOW });
    expect(s.needs.map((j) => j.id)).toEqual(['backup:b1:1']);
    expect(s.running.map((j) => j.id)).toEqual(['copy:media', 'job:kib']); // the longest running first
    expect(s.waiting.map((j) => j.id).sort()).toEqual(['job:prev', 'wait:backup:b2']);
    expect(s.today.map((j) => j.id)).toEqual(['job:snap']);
    expect(s.finished).toHaveLength(3);
  });

  it('Mine keeps only what the person started', () => {
    const s = sortJobs(JOBS(), [], { scope: 'mine', now: NOW });
    expect(s.running.map((j) => j.id)).toEqual(['job:kib']);
    expect(s.needs).toEqual([]);
  });

  it('a pass paused with a reason waits; one paused by someone still runs', () => {
    const data = {
      active: [
        { id: 'a', kind: 'photo_thumbs', title: 'a', status: 'paused', wait: 'standby' },
        { id: 'b', kind: 'transfer', title: 'b', status: 'paused' },
      ],
      history: [],
    };
    const s = sortJobs(data, [], { now: NOW });
    expect(s.waiting.map((j) => j.id)).toEqual(['a']);
    expect(s.running.map((j) => j.id)).toEqual(['b']);
  });
});

describe('the words', () => {
  it('says the time left once a job has run a while', () => {
    expect(timeLeft({ percent: 50, started_at: at(9, 56) }, NOW)).toBe('about 4 min left');
    expect(timeLeft({ percent: 10, started_at: at(9, 0) }, NOW)).toBe('about 9 h left');
    expect(timeLeft({ percent: 50, started_at: NOW / 1000 - 5 }, NOW)).toBe(''); // too early to say
    expect(timeLeft({ percent: null, started_at: at(9) }, NOW)).toBe('');
  });

  it('says why a job waits', () => {
    expect(waitWhy({ wait: 'drive_asleep' })).toContain('asleep');
    expect(waitWhy({ wait: 'standby' })).toContain('asleep');
    expect(waitWhy({ wait: 'busy' })).toBe('Waits until this Kiboto is idle.');
    expect(waitWhy({ wait: 'outside-schedule' })).toBe('Waits for the hours it may run in.');
    expect(waitWhy({ wait: 'error' })).toContain('tries again');
    expect(waitWhy({ status: 'queued' })).toBe('Starts when the jobs before it are done.');
  });

  it('names the day and time of a scheduled job as the board does', () => {
    expect(dayWord({ at: at(21, 0), every: 'daily' }, NOW)).toBe('Tonight');
    expect(dayWord({ at: at(14, 0), every: 'daily' }, NOW)).toBe('Today');
    expect(dayWord({ at: at(2, 0, 14), every: 'daily' }, NOW)).toBe('Tonight'); // the coming night
    expect(dayWord({ at: at(9, 0, 14), every: 'daily' }, NOW)).toBe('Tomorrow');
    expect(dayWord({ at: at(4, 0, 18), every: 'weekly' }, NOW)).toMatch(/Fri/);
    expect(dayWord({ at: at(1, 0, 31), every: 'monthly' }, NOW)).toMatch(/31/);
    expect(dayWord({ at: null, every: 'idle' }, NOW)).toBe('Idle');
    expect(dayWord({ at: at(10, 15), every: 'hourly' }, NOW)).toBe('Hourly');
    expect(timeWord({ at: at(10, 15), every: 'hourly' })).toBe(':15');
    expect(timeWord({ at: null, every: 'idle' })).toBe('—');
    expect(timeWord({ at: at(2, 0), every: 'daily' })).toMatch(/02:00|2:00/);
  });
});

describe('the Jobs window', () => {
  it('draws Needs you, Running now, Waiting, Finished today and Coming up', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelectorAll('.jobsapp-cu').length).toBe(3));
    // on a phone its own header (the big title, the pill, More) takes the title strip's place (polish-b)
    expect(win().dataset.phoneHead).toBe('1');
    const need = /** @type {HTMLElement} */ (win().querySelector('.jobsapp-need'));
    expect(need.textContent).toContain('Didn’t finish');
    expect(need.textContent).toContain('The USB drive was unplugged.');
    expect(need.textContent).toContain('Open Backup to see what went wrong');
    expect(need.querySelector('[data-jobsapp-again]')).not.toBeNull(); // an administrator may run it again
    expect(win().querySelectorAll('.jobsapp-run')).toHaveLength(2);
    const bar = win().querySelector('[data-job="copy:media"] [role="progressbar"]');
    expect(bar?.getAttribute('aria-valuenow')).toBe('50');
    expect(win().querySelector('[data-job="copy:media"] .jobsapp-sub')?.textContent).toBe(
      '3.1 of 5 GB · about 4 min left · started by the copy button on the front'
    );
    expect(win().querySelector('[data-job="copy:media"]')?.textContent).toContain('copy button on the front');
    expect(win().querySelector('[data-job="job:kib"] [data-jobsapp-cancel]')).not.toBeNull();
    expect(win().querySelectorAll('.jobsapp-wait')).toHaveLength(2);
    expect(win().querySelector('.jobsapp-today')?.textContent).toContain('Nightly snapshots');
    expect(win().querySelector('.jobsapp-today')?.textContent).not.toContain('last week');
    const coming = /** @type {HTMLElement} */ (win().querySelector('.jobsapp-coming'));
    expect(coming.textContent).toContain('Back up “Family documents”');
    expect(coming.textContent).toContain('Every day · Copies kept: 7');
    expect(coming.textContent).toContain('Tonight');
    expect(coming.querySelectorAll('[data-jobsapp-open]')).toHaveLength(3);
    expect(/** @type {HTMLElement} */ (win().querySelector('[data-jobsapp-pill]')).textContent).toBe('2 running');
    expect(/** @type {HTMLElement} */ (win().querySelector('[data-jobsapp-scope]')).hidden).toBe(false);
  });

  it('lists the refresh of the calendar links every 6 hours, with a link to Calendar (calfix-a)', async () => {
    const coming = COMING();
    coming.items.push({
      id: 'calendar:links',
      kind: 'calendar_sync',
      title: 'Refresh the calendar links',
      title_id: 'jobs.cu.cal_links',
      at: at(1, 16, 30),
      every: '6h',
      app: 'calendar',
      note_id: 'jobs.cu.cal_links_n',
      note: 'Links: 2',
      note_params: { n: 2 },
    });
    answer(coming);
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelectorAll('.jobsapp-cu').length).toBe(4));
    const row = /** @type {HTMLElement} */ ([...win().querySelectorAll('.jobsapp-cu')].at(-1));
    expect(row.textContent).toContain('Refresh the calendar links');
    expect(row.textContent).toContain('Every 6 hours · Links: 2');
    expect(row.querySelector('[data-jobsapp-open="calendar"]')?.textContent).toBe('Calendar ›');
  });

  it('gives no Change links, Try again or Start now to someone who is not an administrator', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'alex', scopes: ['files:read'] };
    answer(COMING(false));
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelectorAll('.jobsapp-cu').length).toBe(3));
    expect(win().querySelector('.jobsapp-coming [data-jobsapp-open]')).toBeNull();
    expect(win().querySelector('[data-jobsapp-again]')).toBeNull();
    expect(win().querySelector('[data-jobsapp-ask]')).toBeNull();
    expect(/** @type {HTMLElement} */ (win().querySelector('[data-jobsapp-scope]')).hidden).toBe(true);
  });

  it('Start now asks first, and only Wake and start starts the waiting job', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelector('[data-jobsapp-ask]')).not.toBeNull());
    click('[data-jobsapp-ask]');
    expect(api.post).not.toHaveBeenCalled();
    expect(win().querySelector('.jobsapp-ask')?.textContent).toContain('wakes its sleeping drives');
    click('[data-jobsapp-noask]');
    expect(win().querySelector('.jobsapp-ask')).toBeNull();
    click('[data-jobsapp-ask]');
    click('[data-jobsapp-start]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/wait%3Abackup%3Ab2/start-now', {}));
    expect(showToast).toHaveBeenCalledWith('Started. Its drives are waking up.', 'success');
  });

  it('runs a failed backup again and takes its card away, or just takes it away', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelector('[data-jobsapp-again]')).not.toBeNull());
    click('[data-jobsapp-again]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/backup/schedule/b1/run', {}));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/backup%3Ab1%3A1/dismiss', {}));
    api.post.mockClear();
    click('[data-jobsapp-dismiss]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/backup%3Ab1%3A1/dismiss', {}));
  });

  it('cancels, says so when an action fails, and opens the app behind a job', async () => {
    const seen = [];
    const off = KibotoEventBus.on('app:open', (d) => seen.push(d.id));
    try {
      openJobsApp();
      await vi.waitFor(() => expect(win().querySelector('[data-jobsapp-cancel]')).not.toBeNull());
      click('[data-jobsapp-cancel]');
      await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/job%3Akib/cancel', {}));
      api.post.mockRejectedValueOnce(new Error('gone'));
      click('[data-jobsapp-dismiss]');
      await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('That did not work: gone', 'error'));
      click('.jobsapp-need [data-jobsapp-open]');
      click('.jobsapp-coming [data-jobsapp-open="drive-health"]');
      expect(seen).toEqual(['backup', 'drive-health']);
    } finally {
      off?.();
    }
  });

  it('switches to Mine, to every finished job and back, and clears the finished ones', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelectorAll('.jobsapp-run')).toHaveLength(2));
    click('[data-scope="mine"]');
    expect(win().querySelectorAll('.jobsapp-run')).toHaveLength(1);
    expect(win().querySelector('[data-scope="mine"]')?.getAttribute('aria-checked')).toBe('true');
    click('[data-scope="everyone"]');
    click('.jobsapp-today [data-jobsapp-view="finished"]');
    expect(win().dataset.view).toBe('finished');
    expect(win().querySelectorAll('.jobsapp-fin .jobsapp-done')).toHaveLength(3);
    expect(/** @type {any} */ (win()).pageBack()).toBe(true);
    expect(win().dataset.view).toBe('now');
    expect(/** @type {any} */ (win()).pageBack()).toBe(false);
    click('[data-jobsapp="clear"]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/history/clear', {}));
  });

  it('on a phone: tabs, the More button and the next scheduled job at the foot', async () => {
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelector('.jobsapp-foot')?.textContent).toContain('Next:'));
    expect(win().querySelector('.jobsapp-foot')?.textContent).toContain(
      'Next: Back up “Family documents” · Tonight 02:00'
    );
    click('.jobsapp-foot [data-jobsapp-view="coming"]');
    expect(win().dataset.view).toBe('coming');
    expect(win().querySelector('[data-jobsapp-tab="coming"]')?.getAttribute('aria-selected')).toBe('true');
    showJobsView('nonsense');
    expect(win().dataset.view).toBe('now');
    click('[data-jobsapp="more"]');
    expect(win().classList.contains('is-more')).toBe(true);
    click('[data-jobsapp="more"]');
    expect(win().classList.contains('is-more')).toBe(false);
  });

  it('says plainly when nothing runs, and when nothing is scheduled', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/api/jobs/coming-up' ? { items: [], can_change: true } : { active: [], history: [] })
    );
    openJobsApp();
    await vi.waitFor(() =>
      expect(win().querySelector('.jobsapp-coming')?.textContent).toContain('Nothing is scheduled.')
    );
    expect(win().querySelector('.jobsapp-empty')?.textContent).toContain('Nothing is running or waiting');
    expect(win().querySelector('.jobsapp-today')?.textContent).toContain('Nothing finished yet today.');
  });

  it('closes for good from its own button and the dock, and minimizes to the dock', async () => {
    const windows = {};
    /** @type {any} */ (window).DockManager = {
      windows,
      register: vi.fn((id, el) => {
        windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => delete windows[id]),
    };
    try {
      openJobsApp();
      expect(/** @type {any} */ (window).DockManager.register).toHaveBeenCalledWith('jobs', win(), '#i-chip', 'Tasks');
      click('[data-jobsw="min"]');
      expect(/** @type {any} */ (window).DockManager.minimize).toHaveBeenCalledWith('jobs');
      openJobsApp();
      windows.jobs.onClose();
      expect(/** @type {any} */ (window).DockManager.unregister).toHaveBeenCalledWith('jobs');
      expect(document.getElementById('jobs-app-window')).toBeNull();
      openJobsApp();
      click('[data-jobsw="close"]');
      expect(document.getElementById('jobs-app-window')).toBeNull();
    } finally {
      delete (/** @type {any} */ (window).DockManager);
    }
  });
});

describe('the main administrator’s own scripts (sched-1)', () => {
  const SCRIPT_FAILED = {
    id: 'job:s1',
    kind: 'script',
    title: 'Script “Night copy”',
    title_id: 'jobs.t.script',
    title_params: { name: 'Night copy', id: 'a1' },
    status: 'error',
    error: 'The script “Night copy” ended with an error (exit code 2).',
    error_id: 'ev.script_failed_code.msg',
    error_params: { name: 'Night copy', code: 2 },
    finished_at: at(3, 31),
  };
  const SCRIPT_DONE = {
    ...SCRIPT_FAILED,
    id: 'job:s2',
    status: 'done',
    error: '',
    error_id: '',
    finished_at: at(4, 1),
  };
  const SCRIPT_RUNNING = { ...SCRIPT_FAILED, id: 'job:s3', status: 'running', error: '', error_id: '' };
  const NEXT = {
    id: 'script:w1',
    kind: 'script',
    title: 'Script “Weekly tidy”',
    title_id: 'jobs.t.script',
    title_params: { name: 'Weekly tidy', id: 'w1' },
    at: at(4, 0, 14),
    every: 'weekly',
    app: 'tasks',
  };

  function scripts() {
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/jobs/coming-up'
          ? { items: [NEXT], can_change: true }
          : { active: [SCRIPT_RUNNING], history: [SCRIPT_FAILED, SCRIPT_DONE] }
      )
    );
  }

  it('shows a run while it goes, a failed one under Needs you with why, a finished one, and the next one', async () => {
    scripts();
    openJobsApp();
    await vi.waitFor(() => expect(win().querySelector('.jobsapp-need')).not.toBeNull());
    const need = /** @type {HTMLElement} */ (win().querySelector('.jobsapp-need'));
    expect(need.textContent).toContain('Script “Night copy”');
    expect(need.textContent).toContain('The script “Night copy” ended with an error (exit code 2).');
    expect(need.textContent).toContain('Open Scheduled tasks to read what the script printed');
    const out = /** @type {HTMLElement} */ (need.querySelector('[data-jobsapp-open="tasks"]'));
    expect(out.textContent).toBe('See what it printed');
    expect(out.dataset.jobsappScript).toBe('a1');
    expect(win().textContent).toContain('Your own script'); // the kind, under Finished today
    const row = /** @type {HTMLElement} */ (
      [...win().querySelectorAll('.jobsapp-cu')].find((r) => r.textContent?.includes('Weekly tidy'))
    );
    expect(row.querySelector('[data-jobsapp-open="tasks"]')?.textContent).toBe('Scheduled tasks ›');
    expect(row.querySelector('[data-jobsapp-open="tasks"]')?.getAttribute('aria-label')).toBe(
      'Change Script “Weekly tidy”'
    );
  });

  it('leads to the Scheduled tasks page, with the script’s runs open there', async () => {
    scripts();
    const opened = [];
    /** @type {any} */ (window).openManagementSection = (where) => opened.push(where);
    const apps = [];
    const off = KibotoEventBus.on('app:open', (d) => apps.push(d.id));
    try {
      openJobsApp();
      await vi.waitFor(() => expect(win().querySelector('.jobsapp-need')).not.toBeNull());
      click('.jobsapp-need [data-jobsapp-open="tasks"]');
      expect(opened).toEqual(['settings/system/tasks']);
      expect(sessionStorage.getItem('kb-scripts-show')).toBe('a1');
      sessionStorage.clear();
      click('.jobsapp-coming [data-jobsapp-open="tasks"]');
      expect(opened).toEqual(['settings/system/tasks', 'settings/system/tasks']);
      expect(sessionStorage.getItem('kb-scripts-show')).toBe('w1');
      expect(apps).toEqual([]); // a page of Settings, not an app
    } finally {
      off?.();
      delete (/** @type {any} */ (window).openManagementSection);
      sessionStorage.clear();
    }
  });
});
