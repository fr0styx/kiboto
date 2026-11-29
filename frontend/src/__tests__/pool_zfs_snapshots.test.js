import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => showToast(...a),
}));

import { zfsSnapshotsButtonHtml } from '../components/chassis-visualizer.js';
import { filterSnapshots, openZfsSnapshotsDialog } from '../components/pool-zfs-snapshots.js';

const SAMPLE = {
  pool_id: 'tank',
  read_only: false,
  editable: true,
  snapshot_count: 2,
  held_count: 1,
  total_used_bytes: 60 * 1024 * 1024,
  snapshots: [
    {
      name: 'tank/photos@keep-me',
      dataset: 'tank/photos',
      snapshot: 'keep-me',
      used_bytes: 10 * 1024 * 1024,
      referenced_bytes: 1024 ** 3,
      created_epoch: 1795600000,
      holds: 1,
      held: true,
    },
    {
      name: 'tank/photos@auto-1',
      dataset: 'tank/photos',
      snapshot: 'auto-1',
      used_bytes: 50 * 1024 * 1024,
      referenced_bytes: 1024 ** 3,
      created_epoch: 1795500000,
      holds: 0,
      held: false,
    },
  ],
};

describe('pool-zfs-snapshots', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    showToast.mockReset();
  });

  it('filters snapshots and renders button only on unlocked ZFS pools', () => {
    expect(filterSnapshots(SAMPLE.snapshots, 'keep')).toHaveLength(1);
    expect(filterSnapshots(SAMPLE.snapshots, '')).toHaveLength(2);
    expect(zfsSnapshotsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: false })).toContain(
      'btn-pool-zfs-snapshots'
    );
    expect(zfsSnapshotsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: true })).toBe('');
    expect(zfsSnapshotsButtonHtml({ id: 'media', name: 'media', fs_type: 'btrfs' })).toBe('');
  });

  it('lists snapshots, locks/unlocks, deletes unheld, and filters', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiPost.mockResolvedValueOnce({ ...SAMPLE, held_count: 2 });
    const done = vi.fn();

    const dlg = await openZfsSnapshotsDialog('tank', 'tank', done);
    expect(dlg.textContent).toContain('tank/photos@keep-me');
    expect(dlg.querySelector('[data-zsn-del="tank/photos@keep-me"]')).toBeNull();

    // Lock auto-1
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zsn-hold="tank/photos@auto-1"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/storage/pools/tank/zfs-snapshots/hold', {
        snapshot: 'tank/photos@auto-1',
        hold: true,
      })
    );
    expect(done).toHaveBeenCalledTimes(1);

    // Delete auto-1
    apiPost.mockResolvedValueOnce({ ...SAMPLE, snapshot_count: 1, snapshots: [SAMPLE.snapshots[0]] });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zsn-del="tank/photos@auto-1"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/storage/pools/tank/zfs-snapshots/delete', {
        snapshot: 'tank/photos@auto-1',
      })
    );
    expect(showToast).toHaveBeenCalled();

    // Filter
    const filter = /** @type {HTMLInputElement} */ (dlg.querySelector('#zsn-filter'));
    filter.value = 'nomatch';
    filter.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#zsn-list')?.textContent).toContain('No matching ZFS snapshots');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zsn-close]')).click();
    expect(document.getElementById('pool-zfs-snapshots-dialog')).toBeNull();
  });

  it('handles read-only mode and API errors cleanly', async () => {
    apiGet.mockResolvedValueOnce({ ...SAMPLE, editable: false });
    const dlgRo = await openZfsSnapshotsDialog('tank');
    expect(dlgRo.textContent).toContain('read-only');
    /** @type {HTMLButtonElement} */ (dlgRo.querySelector('[data-zsn-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('pool offline'));
    const dlgErr = await openZfsSnapshotsDialog('tank');
    expect(dlgErr.querySelector('#zsn-error')?.textContent).toContain('pool offline');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-zsn-close]')).click();
  });
});
