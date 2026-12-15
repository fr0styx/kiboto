import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterMounts, mountTool } from '../components/management/mounts-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openMountsDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('mounts-dialog', () => {
  it('filters mounts by status and query', () => {
    const rows = [
      { mountpoint: '/', device: '/dev/sda1', fstype: 'ext4', status: 'critical' },
      { mountpoint: '/run', device: 'tmpfs', fstype: 'tmpfs', status: 'ok' },
    ];
    expect(filterMounts(rows, 'all', '')).toHaveLength(2);
    expect(filterMounts(rows, 'attention', '')).toEqual([rows[0]]);
    expect(filterMounts(rows, 'all', 'tmpfs')).toEqual([rows[1]]);
  });

  it('renders mounts, filters attention & search, refreshes', async () => {
    api.get.mockResolvedValue({
      available: true,
      mount_count: 2,
      attention_count: 1,
      mounts: [
        {
          device: '/dev/sda1',
          mountpoint: '/',
          fstype: 'ext4',
          read_only: true,
          total_bytes: 20_000_000_000,
          used_bytes: 10_000_000_000,
          avail_bytes: 9_000_000_000,
          space_pct: 50.0,
          inodes_total: 1000,
          inodes_used: 980,
          inode_pct: 98.0,
          status: 'critical',
          hint: 'Inode table is nearly exhausted.',
        },
        {
          device: 'tmpfs',
          mountpoint: '/run',
          fstype: 'tmpfs',
          read_only: false,
          total_bytes: 1_000_000_000,
          used_bytes: 100_000_000,
          avail_bytes: 900_000_000,
          space_pct: 10.0,
          inodes_total: 0,
          inodes_used: 0,
          inode_pct: null,
          status: 'ok',
          hint: '',
        },
      ],
    });

    const dlg = await openMountsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/mounts');
    expect(dlg.textContent).toContain('/dev/sda1');
    expect(dlg.textContent).toContain('Read-only');
    expect(dlg.textContent).toContain('98%');

    dlg.querySelector('[data-hmnt-filter="attention"]').click();
    expect(dlg.querySelector('#hmnt-list').textContent).toContain('/dev/sda1');
    expect(dlg.querySelector('#hmnt-list').textContent).not.toContain('tmpfs');

    const input = dlg.querySelector('#hmnt-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hmnt-list').textContent).toContain('No matching');

    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('handles unavailable state and API failures cleanly', async () => {
    api.get.mockResolvedValue({ available: false, mount_count: 0, attention_count: 0, mounts: [] });
    const dlgUnavail = await openMountsDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read mounted filesystems.'));
    const dlgErr = await openMountsDialog();
    expect(dlgErr.querySelector('#hmnt-error').textContent).toContain('Could not read mounted filesystems.');
  });
});
