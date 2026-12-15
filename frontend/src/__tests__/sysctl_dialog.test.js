import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterSysctlParams, mountTool } from '../components/management/sysctl-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openSysctlDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('sysctl-dialog', () => {
  it('filters parameters by category, advisory state, and search query', () => {
    const rows = [
      {
        key: 'fs.inotify.max_user_watches',
        category: 'filesystem',
        label: 'Watches',
        value: '8192',
        status: 'attention',
      },
      { key: 'net.ipv4.tcp_congestion_control', category: 'network', label: 'TCP', value: 'bbr', status: 'ok' },
    ];
    expect(filterSysctlParams(rows, 'all', '')).toHaveLength(2);
    expect(filterSysctlParams(rows, 'attention', '')).toEqual([rows[0]]);
    expect(filterSysctlParams(rows, 'network', '')).toEqual([rows[1]]);
    expect(filterSysctlParams(rows, 'all', 'bbr')).toEqual([rows[1]]);
  });

  it('renders sysctl parameters, advisory filter, search', async () => {
    api.get.mockResolvedValue({
      total_count: 2,
      attention_count: 1,
      parameters: [
        {
          key: 'fs.inotify.max_user_watches',
          category: 'filesystem',
          label: 'Max watches',
          value: '8192',
          status: 'attention',
          hint: 'Low watch limit.',
        },
        {
          key: 'net.ipv4.tcp_congestion_control',
          category: 'network',
          label: 'TCP',
          value: 'bbr',
          status: 'ok',
          hint: '',
        },
      ],
    });

    const dlg = await openSysctlDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/sysctl');
    expect(dlg.textContent).toContain('fs.inotify.max_user_watches');
    expect(dlg.textContent).toContain('bbr');

    dlg.querySelector('[data-hsy-filter="attention"]').click();
    expect(dlg.querySelector('#hsy-list').textContent).toContain('fs.inotify.max_user_watches');
    expect(dlg.querySelector('#hsy-list').textContent).not.toContain('bbr');

    const input = dlg.querySelector('#hsy-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hsy-list').textContent).toContain('No matching');
  });

  it('renders error banner when API request fails', async () => {
    api.get.mockRejectedValue(new Error('Could not read sysctl parameters.'));
    const dlg = await openSysctlDialog();
    expect(dlg.querySelector('#hsy-error').textContent).toContain('Could not read sysctl parameters.');
  });
});
