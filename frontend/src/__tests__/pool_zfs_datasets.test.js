import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPut = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    put: (...a) => apiPut(...a),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => showToast(...a),
}));

import { zfsDatasetsButtonHtml } from '../components/chassis-visualizer.js';
import { openZfsDatasetsDialog, parseQuotaGib, quotaGibInput } from '../components/pool-zfs-datasets.js';

const SAMPLE = {
  pool_id: 'tank',
  read_only: false,
  editable: true,
  dataset_count: 2,
  total_used_bytes: 10 * 1024 ** 3,
  total_avail_bytes: 90 * 1024 ** 3,
  total_data_bytes: 7 * 1024 ** 3,
  total_snapshot_bytes: 3 * 1024 ** 3,
  datasets: [
    {
      name: 'tank',
      short_name: 'tank',
      is_root: true,
      used_bytes: 10 * 1024 ** 3,
      avail_bytes: 90 * 1024 ** 3,
      data_bytes: 1024 ** 3,
      snapshot_bytes: 512 * 1024 ** 2,
      compress_ratio: 1.25,
      quota_bytes: 0,
      compression: 'zstd',
      mountpoint: '/mnt/storage/tank',
    },
    {
      name: 'tank/photos',
      short_name: 'photos',
      is_root: false,
      used_bytes: 8 * 1024 ** 3,
      avail_bytes: 90 * 1024 ** 3,
      data_bytes: 6 * 1024 ** 3,
      snapshot_bytes: 2 * 1024 ** 3,
      compress_ratio: 1.05,
      quota_bytes: 20 * 1024 ** 3,
      compression: 'zstd',
      mountpoint: '/mnt/storage/tank/photos',
    },
  ],
};

describe('pool-zfs-datasets', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
  });

  it('converts quota GiB helpers accurately', () => {
    expect(quotaGibInput(0)).toBe('');
    expect(quotaGibInput(10 * 1024 ** 3)).toBe('10');
    expect(quotaGibInput(Math.round(2.5 * 1024 ** 3))).toBe('2.5');
    expect(parseQuotaGib('')).toBe(0);
    expect(parseQuotaGib('0')).toBe(0);
    expect(parseQuotaGib('5')).toBe(5 * 1024 ** 3);
    expect(parseQuotaGib('0.05')).toBeNull();
    expect(parseQuotaGib('-1')).toBeNull();
    expect(parseQuotaGib('abc')).toBeNull();
  });

  it('renders Datasets button only on unlocked ZFS pools', () => {
    expect(zfsDatasetsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: false })).toContain(
      'btn-pool-zfs-datasets'
    );
    expect(zfsDatasetsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: true })).toBe('');
    expect(zfsDatasetsButtonHtml({ id: 'media', name: 'media', fs_type: 'btrfs' })).toBe('');
  });

  it('loads datasets, picks a dataset, validates, saves, and clears quota', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const updated = {
      ...SAMPLE,
      datasets: [SAMPLE.datasets[0], { ...SAMPLE.datasets[1], quota_bytes: 50 * 1024 ** 3 }],
    };
    apiPut.mockResolvedValueOnce(updated);
    const done = vi.fn();

    const dlg = await openZfsDatasetsDialog('tank', 'tank', done);
    expect(dlg.textContent).toContain('photos');
    expect(dlg.textContent).toContain('1.25x (zstd)');

    // Click Edit quota on tank/photos
    const pickBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zds-pick="tank/photos"]'));
    pickBtn.click();
    const sel = /** @type {HTMLSelectElement} */ (dlg.querySelector('#zds-dataset'));
    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('#zds-quota-gib'));
    expect(sel.value).toBe('tank/photos');
    expect(input.value).toBe('20');

    // Invalid value shows error without calling API
    input.value = '0.01';
    dlg.querySelector('#zds-quota-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(apiPut).not.toHaveBeenCalled();
    expect(dlg.querySelector('#zds-error')?.hasAttribute('hidden')).toBe(false);

    // Valid value saves
    input.value = '50';
    dlg.querySelector('#zds-quota-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(apiPut).toHaveBeenCalledWith('/api/storage/pools/tank/datasets/quota', {
      dataset: 'tank/photos',
      quota_bytes: 50 * 1024 ** 3,
    });
    expect(done).toHaveBeenCalledTimes(1);
    expect(showToast).toHaveBeenCalled();

    // Clear quota
    apiPut.mockResolvedValueOnce(SAMPLE);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#zds-clear')).click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(2));
    expect(apiPut).toHaveBeenLastCalledWith('/api/storage/pools/tank/datasets/quota', {
      dataset: 'tank/photos',
      quota_bytes: 0,
    });
  });

  it('shows read-only note when not editable and handles load/save errors', async () => {
    apiGet.mockResolvedValueOnce({ ...SAMPLE, editable: false, datasets: [] });
    const dlgRo = await openZfsDatasetsDialog('tank');
    expect(dlgRo.querySelector('#zds-quota-form')).toBeNull();
    expect(dlgRo.textContent).toContain('read-only');

    apiGet.mockRejectedValueOnce(new Error('pool offline'));
    const dlgErr = await openZfsDatasetsDialog('tank');
    expect(dlgErr.querySelector('#zds-error')?.textContent).toContain('pool offline');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-zds-close]')).click();
    expect(document.getElementById('pool-zfs-datasets-dialog')).toBeNull();
  });
});
