import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    put: vi.fn(),
    post: vi.fn(),
  },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { zfsSettingsButtonHtml } from '../components/chassis-visualizer.js';
import { openZfsSettingsDialog, trimStatusLabel } from '../components/pool-zfs-settings.js';

describe('ZFS pool tuning & SSD TRIM UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders ZFS tuning button only on unlocked ZFS pools and formats trim status labels', () => {
    expect(zfsSettingsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs' })).toContain('btn-pool-zfs-settings');
    expect(zfsSettingsButtonHtml({ id: 'tank', fs_type: 'zfs', locked: true })).toBe('');
    expect(zfsSettingsButtonHtml({ id: 'media', fs_type: 'btrfs' })).toBe('');

    expect(trimStatusLabel({ trim_running: true, trim_percent: 42.5 })).toContain('42.5%');
    expect(trimStatusLabel({ trim_running: true })).toContain('TRIM in progress');
    expect(trimStatusLabel({ trim_state: 'trimmed' })).toContain('Trimmed');
    expect(trimStatusLabel({ trim_state: 'untrimmed' })).toContain('Not trimmed');
    expect(trimStatusLabel({ trim_state: 'unsupported' })).toContain('Not supported');
    expect(trimStatusLabel({ trim_state: 'unknown' })).toContain('Ready');
  });

  it('saves updated ZFS properties and starts/stops SSD TRIM', async () => {
    const base = {
      pool_id: 'tank',
      editable: true,
      autotrim: 'off',
      autoexpand: 'off',
      compression: 'zstd',
      atime: 'off',
      recordsize: '128K',
      trim_state: 'untrimmed',
      trim_running: false,
      trim_percent: null,
      trim_supported: true,
    };
    vi.mocked(api.get).mockResolvedValue(base);
    vi.mocked(api.put).mockResolvedValue({ ...base, autotrim: 'on', recordsize: '1M' });
    vi.mocked(api.post).mockResolvedValue({ ...base, trim_running: true, trim_percent: 12.0 });

    const done = vi.fn();
    const dlg = await openZfsSettingsDialog('tank', 'tank', done);
    /** @type {HTMLSelectElement} */ (dlg.querySelector('#zp-autotrim')).value = 'on';
    /** @type {HTMLSelectElement} */ (dlg.querySelector('#zp-recordsize')).value = '1M';
    dlg.querySelector('#zp-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/storage/pools/tank/zfs-properties', {
      autotrim: 'on',
      autoexpand: 'off',
      compression: 'zstd',
      atime: 'off',
      recordsize: '1M',
    });
    expect(done).toHaveBeenCalledTimes(1);

    // Start TRIM, then cancel TRIM
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#zp-trim-btn')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/storage/pools/tank/trim', { action: 'start' }));

    vi.mocked(api.post).mockResolvedValueOnce({ ...base, trim_running: false, trim_state: 'trimmed' });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#zp-trim-btn')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/storage/pools/tank/trim', { action: 'cancel' }));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zp-close]')).click();
    expect(document.getElementById('pool-zfs-settings-dialog')).toBeNull();
  });

  it('handles read-only observer mode and API errors cleanly', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      pool_id: 'tank',
      editable: false,
      autotrim: 'on',
      autoexpand: 'off',
      compression: 'lz4',
      atime: 'off',
      recordsize: '128K',
      trim_state: 'trimmed',
      trim_running: false,
      trim_supported: true,
    });
    const dlg = await openZfsSettingsDialog('tank', 'tank');
    expect(dlg.querySelector('#zp-save')).toBeNull();
    expect(dlg.querySelector('#zp-trim-btn')).toBeNull();
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('pool-zfs-settings-dialog')).toBeNull();

    vi.mocked(api.get).mockRejectedValueOnce(new Error('pool missing'));
    const dlg2 = await openZfsSettingsDialog('tank', 'tank');
    expect(dlg2.querySelector('#zp-error')?.textContent).toContain('pool missing');
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-zp-close]')).click();
  });
});
