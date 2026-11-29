import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterLoginEvents, openLoginsDialog } from '../components/management/logins-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('logins-dialog', () => {
  it('filters SSH events by outcome and query', () => {
    const rows = [
      { outcome: 'accepted', user: 'root', source: '192.168.1.20', method: 'publickey' },
      { outcome: 'failed', user: 'admin', source: '192.168.1.99', method: 'password' },
    ];
    expect(filterLoginEvents(rows, 'all', '')).toHaveLength(2);
    expect(filterLoginEvents(rows, 'failed', '')).toEqual([rows[1]]);
    expect(filterLoginEvents(rows, 'accepted', '')).toEqual([rows[0]]);
    expect(filterLoginEvents(rows, 'all', '192.168.1.99')).toEqual([rows[1]]);
  });

  it('renders audit events, outcome filters, active sessions tab, and closes cleanly', async () => {
    api.get.mockResolvedValue({
      available: true,
      active_count: 1,
      recent_count: 2,
      failed_count: 1,
      active_sessions: [{ user: 'root', terminal: 'sshd', since: '2026-11-29 00:24', source: '192.168.1.20' }],
      recent_events: [
        {
          timestamp: '2026-11-29T00:24:00Z',
          outcome: 'accepted',
          method: 'publickey',
          user: 'root',
          source: '192.168.1.20',
        },
        {
          timestamp: '2026-11-29T00:23:00Z',
          outcome: 'failed',
          method: 'password',
          user: 'guest',
          source: '192.168.1.99',
        },
      ],
    });

    const dlg = await openLoginsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/logins?limit=50');
    expect(dlg.textContent).toContain('192.168.1.20');
    expect(dlg.textContent).toContain('192.168.1.99');

    dlg.querySelector('[data-hlg-outcome="failed"]').click();
    expect(dlg.querySelector('#hlg-list').textContent).toContain('guest');
    expect(dlg.querySelector('#hlg-list').textContent).not.toContain('root');

    dlg.querySelector('[data-hlg-tab="active"]').click();
    expect(dlg.querySelector('#hlg-list').textContent).toContain('sshd');

    dlg.querySelector('[data-hlg-close]').click();
    expect(document.getElementById('machine-logins-dialog')).toBeNull();
  });

  it('handles unavailable state and API failures cleanly', async () => {
    api.get.mockResolvedValue({
      available: false,
      active_count: 0,
      recent_count: 0,
      failed_count: 0,
      active_sessions: [],
      recent_events: [],
    });
    const dlgUnavail = await openLoginsDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read host login sessions.'));
    const dlgErr = await openLoginsDialog();
    expect(dlgErr.querySelector('#hlg-error').textContent).toContain('Could not read host login sessions.');
  });

  it('filters by search, handles invalid_user, empty active sessions, refresh, and cancel', async () => {
    api.get.mockResolvedValue({
      available: true,
      active_count: 0,
      recent_count: 1,
      failed_count: 1,
      active_sessions: [],
      recent_events: [
        {
          timestamp: '2026-11-29T00:25:00Z',
          outcome: 'invalid_user',
          method: 'ssh',
          user: 'scanner',
          source: '192.168.1.99',
        },
      ],
    });
    const dlg = await openLoginsDialog();
    expect(dlg.textContent).toContain('Invalid user');

    const input = dlg.querySelector('#hlg-filter');
    input.value = 'nomatch';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hlg-list').textContent).toContain('No matching');

    dlg.querySelector('[data-hlg-tab="active"]').click();
    expect(dlg.querySelector('#hlg-list').textContent).toContain('No active');

    dlg.querySelector('#hlg-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('machine-logins-dialog')).toBeNull();
  });
});
