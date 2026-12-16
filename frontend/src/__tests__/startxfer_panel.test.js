/**
 * The top bar's ⇅ panel (Jobs) holds the transfers too (D1): copies and moves from the server and
 * uploads and deletes in this browser, in one list with the server's jobs, newest first, with the
 * Transfers panel's pause, resume, undo, dismiss and cancel. Now and Finished; for administrators,
 * who see everyone's jobs, Mine and Everyone. A server transfer that is also a job is one row. The
 * panel connects to the transfers' live list when it opens, whatever opened it.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

// the top bar's Jobs button as index.html draws it
const JOBS_BUTTON = fs
  .readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8')
  .match(/<button type="button" id="topbar-jobs-btn"[\s\S]*?<\/button>/)[0];

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  auth: {},
  ApiError: class extends Error {},
}));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn((el) => {
    el.style.display = 'flex';
  }),
  makeDraggable: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

class FakeSource {
  static all = /** @type {FakeSource[]} */ ([]);
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    FakeSource.all.push(this);
  }
  addEventListener() {}
  close() {
    this.readyState = 2;
  }
}
vi.stubGlobal('EventSource', FakeSource);

const { api } = await import('../api.js');
const jobs = await import('../components/jobs-centre.js');
const { transferCenter } = await import('../components/transfer-center.js');

const ADMIN = { username: 'Den', role_id: 'superadmin', scopes: ['*'] };
const ADULT = { username: 'sam', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
const w = /** @type {any} */ (globalThis);

// the server's answer: a copy (also in the transfers stream), a backup of Den's, a system job,
// and in the history a finished copy (also in the stream) and an older backup
const SERVER = {
  active: [
    {
      id: 'transfer:t1',
      kind: 'transfer',
      title: 'Copy 1 item(s) to /x',
      status: 'running',
      owner: 'den',
      started_at: 300,
      can_cancel: true,
    },
    { id: 'job:b1', kind: 'backup', title: 'Backup: photos', status: 'running', owner: 'Den', started_at: 200 },
    { id: 'thumbs:x', kind: 'thumbnails', title: 'Thumbnails', status: 'running', owner: null, started_at: 100 },
    { id: 'job:k1', kind: 'backup', title: 'Backup: kim', status: 'running', owner: 'kim', started_at: 50 },
  ],
  history: [
    {
      id: 'transfer:t0',
      kind: 'transfer',
      title: 'Copy 2 item(s) to /y',
      status: 'done',
      owner: 'den',
      finished_at: 90,
    },
    { id: 'job:old', kind: 'backup', title: 'Backup: music', status: 'done', owner: 'Den', finished_at: 80 },
  ],
};
const T1 = {
  id: 't1',
  owner: 'den',
  status: 'running',
  action: 'copy',
  sources: ['/mnt/user/a'],
  destination: '/mnt/user/Movies',
  total_files: 10,
  processed_files: 4,
  percent: 40,
  current_file: 'a/film.mkv',
  created_at: 300,
};
const T0 = { ...T1, id: 't0', status: 'completed', percent: 100, created_at: 10, completed_at: 95 };
const KIMS = { ...T1, id: 'tk', owner: 'kim', created_at: 150, current_file: '' };

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const titles = (list) => $$(`#${list} .jobs-title`).map((n) => n.textContent);

beforeEach(() => {
  jobs._resetJobsCentreForTesting();
  document.body.innerHTML = `<div class="suite-telemetry-pills">${JOBS_BUTTON}</div>`;
  transferCenter.tasks.clear();
  transferCenter.local.clear();
  transferCenter.watch.clear();
  transferCenter.source = null;
  FakeSource.all = [];
  vi.mocked(api.get).mockResolvedValue(SERVER);
  vi.mocked(api.post).mockResolvedValue({});
  vi.mocked(api.delete).mockResolvedValue({});
  w.kibotoUser = ADMIN;
});
afterEach(() => {
  jobs.closeJobsCentre();
  delete w.kibotoUser;
});

async function openPanel(opts) {
  jobs.openJobsCentre(opts);
  await vi.waitFor(() => expect(FakeSource.all.length).toBe(1)); // the transfers loaded and connected
  await vi.waitFor(() => expect($$('#jobs-active-list .jobs-row').length).toBeGreaterThan(0));
}

describe('the ⇅ panel', () => {
  it('connects to the transfers live list when it opens, with no File Explorer window', async () => {
    expect(transferCenter.source).toBeNull();
    await openPanel();
    expect(FakeSource.all[0].url).toContain('/api/fs/transfers/stream');
    jobs.closeJobsCentre();
    jobs.openJobsCentre();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    expect(FakeSource.all).toHaveLength(1); // the open stream is reused
  });

  it('lists uploads, deletes and server transfers with the jobs, newest first; a transfer is one row', async () => {
    await openPanel();
    transferCenter.update(T1);
    const upload = transferCenter.startLocal({
      kind: 'upload',
      label: 'Uploading 2 files to Den',
      totalFiles: 2,
      cancel: vi.fn(),
    });
    transferCenter.tasks.get(upload.id).created_at = 400;
    transferCenter.render();
    await vi.waitFor(() => expect(titles('jobs-active-list')).toHaveLength(5));
    expect(titles('jobs-active-list')).toEqual([
      'Uploading 2 files to Den',
      'Copying 1 item to Movies', // the stream's row, not also the server's "Copy 1 item(s)"
      'Backup: photos',
      'Thumbnails',
      'Backup: kim',
    ]);
    const copy = $$('#jobs-active-list .jobs-row')[1];
    expect(copy.querySelector('.jobs-kind')?.textContent).toBe('File transfer');
    expect(copy.querySelector('.jobs-file')?.textContent).toBe('a/film.mkv');
    expect(copy.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('40');
    expect(copy.querySelectorAll('[data-act]').length).toBe(2); // pause and cancel
    expect(copy.querySelector('[data-job-cancel]')).toBeNull();
    expect($$('#jobs-active-list .jobs-row')[0].querySelector('.jobs-kind')?.textContent).toBe('Upload');
  });

  it("a transfer's buttons work from the panel: pause goes to the server, an upload's cancel stops it", async () => {
    await openPanel();
    transferCenter.update(T1);
    const cancel = vi.fn();
    transferCenter.startLocal({ kind: 'trash', label: 'Moving 3 items to the Recycle Bin', totalFiles: 3, cancel });
    await vi.waitFor(() => expect($('#jobs-active-list [data-act="pause"]')).not.toBeNull());
    $('#jobs-active-list [data-act="pause"]').click();
    expect(api.post).toHaveBeenCalledWith('/api/fs/transfers/t1/pause', {});
    const del = $$('#jobs-active-list .jobs-row').find((r) => r.textContent.includes('Recycle Bin'));
    expect(del?.querySelector('.jobs-kind')?.textContent).toBe('Delete');
    /** @type {HTMLElement} */ (del?.querySelector('[data-act="cancel"]')).click();
    expect(cancel).toHaveBeenCalled();
  });

  it('a transfer stopped by a restart waits under Now with Resume, Undo and Dismiss', async () => {
    await openPanel();
    transferCenter.update({ ...T1, status: 'interrupted', can_undo: true });
    await vi.waitFor(() => expect($('#jobs-active-list [data-act="dismiss"]')).not.toBeNull());
    const row = $$('#jobs-active-list .jobs-row')[0];
    expect(row.querySelector('.jobs-status')?.textContent).toBe('Stopped by a restart · 40%'); // how far it got
    expect([...row.querySelectorAll('[data-act]')].map((b) => b.getAttribute('data-act'))).toEqual([
      'resume',
      'undo',
      'dismiss',
    ]);
  });

  it('Now and Finished are tabs; Finished holds finished jobs and transfers, newest first', async () => {
    await openPanel();
    transferCenter.update(T0);
    const done = transferCenter.startLocal({ kind: 'upload', label: 'Uploading 1 file to Den', totalFiles: 1 });
    done.finish('completed');
    transferCenter.tasks.get(done.id).completed_at = 99;
    transferCenter.render();
    const now = $('#jobs-tab-now');
    const fin = $('#jobs-tab-finished');
    expect(now.getAttribute('aria-selected')).toBe('true');
    expect($('#jobs-finished').hidden).toBe(true);
    fin.click();
    expect(fin.getAttribute('aria-selected')).toBe('true');
    expect($('#jobs-finished').hidden).toBe(false);
    expect($('#jobs-now').hidden).toBe(true);
    expect(titles('jobs-history-list')).toEqual([
      'Uploading 1 file to Den',
      'Copying 1 item to Movies',
      'Backup: music',
    ]);
    fin.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(now.getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(now);
  });

  it('Clear empties Finished on the server and the finished transfers here', async () => {
    await openPanel({ tab: 'finished' });
    transferCenter.update(T0);
    await vi.waitFor(() => expect($('#jobs-history-clear').hidden).toBe(false));
    $('#jobs-history-clear').click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/fs/transfers/completed'));
    expect(api.post).toHaveBeenCalledWith('/api/jobs/history/clear', {});
    expect(transferCenter.tasks.has('t0')).toBe(false);
  });
});

describe('Mine and Everyone', () => {
  it('administrators switch between their own jobs and everyone’s', async () => {
    await openPanel();
    transferCenter.update(T1);
    transferCenter.update(KIMS);
    transferCenter.startLocal({ kind: 'upload', label: 'Uploading 2 files to Den', totalFiles: 2 });
    expect($('#jobs-scope').hidden).toBe(false);
    await vi.waitFor(() => expect(titles('jobs-active-list')).toHaveLength(6)); // Everyone first, as before
    $('[data-jobs-scope="mine"]').click();
    expect($('[data-jobs-scope="mine"]').getAttribute('aria-pressed')).toBe('true');
    expect(titles('jobs-active-list')).toEqual([
      'Uploading 2 files to Den',
      'Copying 1 item to Movies',
      'Backup: photos',
    ]);
    expect($('#jobs-now-n').textContent).toBe('3');
    $('[data-jobs-scope="everyone"]').click();
    expect(titles('jobs-active-list')).toHaveLength(6);
  });

  it('opens on Mine when asked, and others have no switch (the server lists only theirs)', async () => {
    await openPanel({ scope: 'mine' });
    expect(titles('jobs-active-list')).toEqual(['Copy 1 item(s) to /x', 'Backup: photos']);
    jobs.closeJobsCentre();
    jobs._resetJobsCentreForTesting();
    document.body.innerHTML = '';
    w.kibotoUser = ADULT;
    jobs.openJobsCentre({ scope: 'mine' });
    await vi.waitFor(() => expect($$('#jobs-active-list .jobs-row').length).toBe(4));
    expect($('#jobs-scope').hidden).toBe(true);
  });

  it('follows the server’s rule for who sees everyone', () => {
    expect(jobs.seesEveryone(ADMIN)).toBe(true);
    expect(jobs.seesEveryone({ scopes: ['system:manage'] })).toBe(true);
    expect(jobs.seesEveryone(ADULT)).toBe(false);
    expect(jobs.seesEveryone(null)).toBe(false);
  });
});

describe('the top-bar button', () => {
  it('counts uploads in this browser at once, and says what is in it', async () => {
    vi.mocked(api.get).mockResolvedValue({ active: [], history: [] });
    jobs.initJobsCentre();
    const btn = $('#topbar-jobs-btn');
    expect(btn.title).toBe('Copies, uploads and other jobs');
    expect(btn.getAttribute('data-i18n-title')).toBe('jobs.tip');
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    const job = transferCenter.startLocal({ kind: 'upload', label: 'Uploading 1 file to Den', totalFiles: 1 });
    transferCenter.render();
    expect($('#topbar-jobs-count').textContent).toBe('1');
    expect($('#topbar-jobs-count').hidden).toBe(false);
    job.finish('completed');
    transferCenter.render();
    expect($('#topbar-jobs-count').hidden).toBe(true);
    btn.click(); // the click event is not taken for options
    await vi.waitFor(() => expect($('#jobs-tab-now').getAttribute('aria-selected')).toBe('true'));
  });
});
