// E9: the Backups page shows each run of the scheduled backups (GET /api/backup/history), which nothing
// in the app read before: when it started, which backup, what came of it (and why, when skipped or
// failed) and how long it took. The list loads when its fold opens.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import fs from 'fs';
import path from 'path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/offsite-backup.js', () => ({ renderOffsite: vi.fn(), offerRecoveryKit: vi.fn() }));
const { api } = await import('../api.js');
const { fetchAndRenderBackupHistory, runTook, loadBackupPane } = await import('../components/management/backup.js');

const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

describe('backup runs', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="backup-history-mount"></div>';
  });

  it('lists each run with its result, the reason when it did not finish, and how long it took', async () => {
    api.get.mockResolvedValue({
      history: [
        { job_name: 'Settings nightly', started_at: 1000, completed_at: 1042, status: 'success' },
        { job_name: 'Settings nightly', started_at: 900, completed_at: 1500, status: 'error', error: 'remote <gone>' },
        {
          job_name: 'Settings weekly',
          started_at: 800,
          completed_at: 801,
          status: 'skipped',
          error: 'Skipped: writes frozen',
        },
        { job_name: 'Settings weekly', started_at: 700, completed_at: null, status: 'running' },
      ],
    });
    await fetchAndRenderBackupHistory();
    expect(api.get).toHaveBeenCalledWith('/api/backup/history?limit=20');
    const rows = [...document.querySelectorAll('#backup-history-mount tbody tr')];
    expect(rows).toHaveLength(4);
    expect(rows[0].textContent).toContain('Settings nightly');
    expect(rows[0].textContent).toContain('Done');
    expect(rows[0].textContent).toContain('42 s');
    expect(rows[1].textContent).toContain('Failed');
    expect(rows[1].querySelector('.bk-run-why').textContent).toBe('remote <gone>'); // text, not markup
    expect(rows[1].textContent).toContain('10 min');
    expect(rows[2].textContent).toContain('Skipped');
    expect(rows[2].querySelector('.bk-run-why').textContent).toBe('writes frozen'); // no second "Skipped"
    expect(rows[3].textContent).toContain('Running');
  });

  it('says so when there are no runs, or when they could not be loaded', async () => {
    api.get.mockResolvedValue({ history: [] });
    await fetchAndRenderBackupHistory();
    expect(document.getElementById('backup-history-mount').textContent).toContain('No runs yet.');
    api.get.mockRejectedValue(new Error('500'));
    await fetchAndRenderBackupHistory();
    expect(document.getElementById('backup-history-mount').textContent).toContain("Couldn't load the runs.");
  });

  it('has no duration for a run that has not ended', () => {
    expect(runTook({ started_at: 10, completed_at: null })).toBe('');
    expect(runTook({ started_at: 10, completed_at: 5 })).toBe('');
  });

  it('sits folded under the settings backups and loads only when opened', async () => {
    expect(HTML).toContain('id="backup-jobs-mount"');
    document.body.innerHTML = '<div id="backup-jobs-mount"></div>';
    api.get.mockResolvedValue({ jobs: [], history: [], snapshots: [], backups: [] });
    loadBackupPane(document);
    await Promise.resolve();
    expect(api.get.mock.calls.map((c) => c[0])).not.toContain('/api/backup/history?limit=20');
    const fold = document.querySelector('#backup-jobs-mount + details.bk-runs');
    expect(fold.querySelector('summary').textContent).toBe('Recent runs');
    loadBackupPane(document); // opening the page again makes no second fold
    expect(document.querySelectorAll('details.bk-runs')).toHaveLength(1);
    fold.open = true;
    fold.dispatchEvent(new Event('toggle'));
    expect(api.get.mock.calls.map((c) => c[0])).toContain('/api/backup/history?limit=20');
  });
});
