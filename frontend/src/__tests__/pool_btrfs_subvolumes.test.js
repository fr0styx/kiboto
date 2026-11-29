import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterBtrfsSubvolumes, openBtrfsSubvolumesDialog } from '../components/pool-btrfs-subvolumes.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('pool-btrfs-subvolumes', () => {
  it('filters by kind tab and query', () => {
    const rows = [
      { id: 256, path: '@shares', uuid: 'aaa', is_snapshot: false },
      { id: 279, path: '@snapshots/media@auto', uuid: 'bbb', is_snapshot: true },
    ];
    expect(filterBtrfsSubvolumes(rows, 'all', '')).toHaveLength(2);
    expect(filterBtrfsSubvolumes(rows, 'subvolumes', '')).toEqual([rows[0]]);
    expect(filterBtrfsSubvolumes(rows, 'snapshots', '')).toEqual([rows[1]]);
    expect(filterBtrfsSubvolumes(rows, 'all', '279')).toEqual([rows[1]]);
  });

  it('renders tree summary, qgroup space, tabs, search, and closes cleanly', async () => {
    api.get.mockResolvedValue({
      pool_id: 'media',
      mountpoint: '/mnt/storage/media',
      total_count: 2,
      subvolume_count: 1,
      snapshot_count: 1,
      readonly_count: 1,
      quotas_enabled: true,
      subvolumes: [
        {
          id: 256,
          gen: 120,
          parent_id: 5,
          top_level: 5,
          path: '@shares',
          uuid: 'u-1',
          is_snapshot: false,
          read_only: false,
          referenced_bytes: 4194304,
          exclusive_bytes: 4194304,
        },
        {
          id: 279,
          gen: 125,
          parent_id: 257,
          top_level: 257,
          path: '@snapshots/photos@auto',
          uuid: 'u-2',
          is_snapshot: true,
          read_only: true,
          referenced_bytes: 8388608,
          exclusive_bytes: 1048576,
        },
      ],
    });

    const dlg = await openBtrfsSubvolumesDialog('media', 'media');
    expect(api.get).toHaveBeenCalledWith('/api/storage/pools/media/btrfs-subvolumes');
    expect(dlg.textContent).toContain('@shares');
    expect(dlg.textContent).toContain('@snapshots/photos@auto');
    expect(dlg.textContent).toContain('Read-only');

    dlg.querySelector('[data-bsv-kind="snapshots"]').click();
    expect(dlg.querySelector('#bsv-list').textContent).toContain('@snapshots/photos@auto');
    expect(dlg.querySelector('#bsv-list').textContent).not.toContain('@shares');

    const input = dlg.querySelector('#bsv-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#bsv-list').textContent).toContain('No matching');

    dlg.querySelector('[data-bsv-close]').click();
    expect(document.getElementById('pool-btrfs-subvolumes-dialog')).toBeNull();
  });

  it('shows error banner when API request fails', async () => {
    api.get.mockRejectedValue(new Error('Could not read Btrfs subvolumes.'));
    const dlg = await openBtrfsSubvolumesDialog('media');
    expect(dlg.querySelector('#bsv-error').textContent).toContain('Could not read Btrfs subvolumes.');
  });
});
