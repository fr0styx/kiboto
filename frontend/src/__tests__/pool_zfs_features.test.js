import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterZfsFeatures, openZfsFeaturesDialog } from '../components/pool-zfs-features.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('pool-zfs-features', () => {
  it('filters by state tab and search query', () => {
    const rows = [
      { name: 'lz4_compress', state: 'active' },
      { name: 'bookmarks', state: 'enabled' },
      { name: 'zstd_compress', state: 'disabled' },
    ];
    expect(filterZfsFeatures(rows, 'all', '')).toHaveLength(3);
    expect(filterZfsFeatures(rows, 'active', '')).toEqual([{ name: 'lz4_compress', state: 'active' }]);
    expect(filterZfsFeatures(rows, 'all', 'zstd')).toEqual([{ name: 'zstd_compress', state: 'disabled' }]);
    expect(filterZfsFeatures(rows, 'enabled', 'zstd')).toEqual([]);
  });

  it('renders properties, counts, upgradable hint, and filters interactively', async () => {
    api.get.mockResolvedValue({
      pool_id: 'tank',
      properties: {
        ashift: '12',
        compatibility: 'off',
        autotrim: 'on',
        failmode: 'wait',
        fragmentation: '8%',
        dedupratio: '1.00x',
        bcloneratio: '1.05x',
      },
      active_count: 1,
      enabled_count: 1,
      disabled_count: 1,
      total_features: 3,
      upgradable: true,
      features: [
        { name: 'lz4_compress', state: 'active' },
        { name: 'bookmarks', state: 'enabled' },
        { name: 'zstd_compress', state: 'disabled' },
      ],
    });

    const dlg = await openZfsFeaturesDialog('tank', 'tank');
    expect(api.get).toHaveBeenCalledWith('/api/storage/pools/tank/zfs-features');
    expect(dlg.textContent).toContain('ashift 12');
    expect(dlg.textContent).toContain('lz4_compress');
    expect(dlg.textContent).toContain('zstd_compress');

    const disabledBtn = dlg.querySelector('[data-zf-state="disabled"]');
    disabledBtn.click();
    expect(dlg.querySelector('#zf-list').textContent).toContain('zstd_compress');
    expect(dlg.querySelector('#zf-list').textContent).not.toContain('lz4_compress');

    const input = dlg.querySelector('#zf-filter');
    input.value = 'nomatch';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#zf-list').textContent).toContain('No matching');

    dlg.querySelector('[data-zf-close]').click();
    expect(document.getElementById('pool-zfs-features-dialog')).toBeNull();
  });

  it('renders error banner cleanly when API fails', async () => {
    api.get.mockRejectedValue(new Error('Could not read ZFS pool features.'));
    const dlg = await openZfsFeaturesDialog('tank');
    expect(dlg.querySelector('#zf-error').textContent).toContain('Could not read ZFS pool features.');
  });
});
