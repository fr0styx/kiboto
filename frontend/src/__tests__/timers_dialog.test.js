import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterTimers, mountTool } from '../components/management/timers-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openTimersDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('timers-dialog', () => {
  it('filters timers by category and query', () => {
    const rows = [
      { unit: 'fstrim.timer', activates: 'fstrim.service', category: 'storage' },
      { unit: 'apt-daily.timer', activates: 'apt-daily.service', category: 'updates' },
    ];
    expect(filterTimers(rows, 'all', '')).toHaveLength(2);
    expect(filterTimers(rows, 'storage', '')).toEqual([rows[0]]);
    expect(filterTimers(rows, 'all', 'apt')).toEqual([rows[1]]);
  });

  it('renders scheduled timers, category filters, and search', async () => {
    api.get.mockResolvedValue({
      available: true,
      total_count: 2,
      scheduled_count: 2,
      timers: [
        {
          unit: 'e2scrub_all.timer',
          activates: 'e2scrub_all.service',
          category: 'storage',
          scheduled: true,
          next_iso: '2026-11-30T03:00:00Z',
          last_iso: '2026-11-23T03:00:00Z',
        },
        {
          unit: 'apt-daily.timer',
          activates: 'apt-daily.service',
          category: 'updates',
          scheduled: true,
          next_iso: '2026-11-30T06:00:00Z',
          last_iso: '',
        },
      ],
    });

    const dlg = await openTimersDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/timers');
    expect(dlg.textContent).toContain('e2scrub_all.timer');
    expect(dlg.textContent).toContain('apt-daily.timer');

    dlg.querySelector('[data-htm-cat="storage"]').click();
    expect(dlg.querySelector('#htm-list').textContent).toContain('e2scrub_all.timer');
    expect(dlg.querySelector('#htm-list').textContent).not.toContain('apt-daily.timer');

    const input = dlg.querySelector('#htm-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#htm-list').textContent).toContain('No matching');
  });

  it('handles unavailable systemd and API failures cleanly', async () => {
    api.get.mockResolvedValue({ available: false, total_count: 0, scheduled_count: 0, timers: [] });
    const dlgUnavail = await openTimersDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read scheduled system timers.'));
    const dlgErr = await openTimersDialog();
    expect(dlgErr.querySelector('#htm-error').textContent).toContain('Could not read scheduled system timers.');
  });
});
