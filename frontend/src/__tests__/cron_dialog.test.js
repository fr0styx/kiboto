import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterCronJobs, mountTool } from '../components/management/cron-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openCronDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('cron-dialog', () => {
  it('filters cron jobs by kind and query', () => {
    const rows = [
      { schedule: '0 3 * * *', user: 'root', command: '/usr/bin/backup', source: '/etc/cron.d/b', kind: 'crontab' },
      {
        schedule: '@daily',
        user: 'root',
        command: '/etc/cron.daily/logrotate',
        source: '/etc/cron.daily',
        kind: 'daily',
      },
    ];
    expect(filterCronJobs(rows, 'all', '')).toHaveLength(2);
    expect(filterCronJobs(rows, 'crontab', '')).toEqual([rows[0]]);
    expect(filterCronJobs(rows, 'periodic', '')).toEqual([rows[1]]);
    expect(filterCronJobs(rows, 'all', 'logrotate')).toEqual([rows[1]]);
  });

  it('renders cron jobs, switches filter tabs, searches, refreshes', async () => {
    api.get.mockResolvedValue({
      available: true,
      total_count: 2,
      crontab_count: 1,
      periodic_count: 1,
      jobs: [
        { schedule: '0 3 * * *', user: 'root', command: '/usr/bin/backup', source: '/etc/cron.d/b', kind: 'crontab' },
        {
          schedule: '@daily',
          user: 'root',
          command: '/etc/cron.daily/logrotate',
          source: '/etc/cron.daily',
          kind: 'daily',
        },
      ],
    });

    const dlg = await openCronDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/cron');
    expect(dlg.textContent).toContain('/usr/bin/backup');
    expect(dlg.textContent).toContain('logrotate');

    dlg.querySelector('[data-hcr-kind="periodic"]').click();
    expect(dlg.querySelector('#hcr-list').textContent).toContain('logrotate');
    expect(dlg.querySelector('#hcr-list').textContent).not.toContain('/usr/bin/backup');

    const input = dlg.querySelector('#hcr-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hcr-list').textContent).toContain('No matching');

    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('handles unavailable state and API failures cleanly', async () => {
    api.get.mockResolvedValue({ available: false, total_count: 0, crontab_count: 0, periodic_count: 0, jobs: [] });
    const dlgUnavail = await openCronDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read cron jobs.'));
    const dlgErr = await openCronDialog();
    expect(dlgErr.querySelector('#hcr-error').textContent).toContain('Could not read cron jobs.');
  });
});
