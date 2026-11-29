import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { btrfsMaintButtonHtml } from '../components/chassis-visualizer.js';
import {
  balancePayloadForMode,
  balanceProgressText,
  openBtrfsMaintenanceDialog,
} from '../components/pool-btrfs-maintenance.js';

describe('Btrfs maintenance UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders Btrfs health button only on Btrfs pools and builds balance payloads', () => {
    expect(btrfsMaintButtonHtml({ id: 'media', name: 'media', fs_type: 'btrfs' })).toContain('btn-pool-btrfs-maint');
    expect(btrfsMaintButtonHtml({ id: 'tank', fs_type: 'zfs' })).toBe('');
    expect(btrfsMaintButtonHtml(null)).toBe('');

    expect(balancePayloadForMode('50')).toEqual({ dusage: 50, musage: 50, full: false });
    expect(balancePayloadForMode('25')).toEqual({ dusage: 25, musage: 25, full: false });
    expect(balancePayloadForMode('full')).toEqual({ dusage: 100, musage: 100, full: true });
    expect(balanceProgressText({ running: false })).toBe('');
    expect(balanceProgressText({ running: true, percent: 62.5 })).toContain('62.5%');
    expect(balanceProgressText({ running: true })).toContain('Balance in progress');
  });

  it('displays chunk allocation, device errors, starts a filtered balance, and cancels it', async () => {
    const base = {
      pool_id: 'media',
      editable: true,
      unallocated_bytes: 1_500_000_000,
      unallocated_pct: 9.2,
      balance_recommended: true,
      chunks: [
        { kind: 'Data', profile: 'RAID1', size_bytes: 8_000_000_000, used_bytes: 2_000_000_000, used_pct: 25.0 },
      ],
      devices: [
        { device: '/dev/vdc', total_errs: 0 },
        { device: '/dev/vdd', total_errs: 2 },
      ],
      total_errors: 2,
      balance: { running: false, paused: false, percent: null },
    };
    vi.mocked(api.get).mockResolvedValue(base);
    vi.mocked(api.post).mockResolvedValueOnce({
      ...base,
      balance: { running: true, paused: false, percent: 33.0 },
    });

    const done = vi.fn();
    const dlg = await openBtrfsMaintenanceDialog('media', 'media', done);
    expect(dlg.textContent).toContain('9.2%');
    expect(dlg.textContent).toContain('/dev/vdd');
    expect(dlg.textContent).toContain('2 I/O');

    // Choose 25% mode and start balance
    const r25 = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="bm-mode"][value="25"]'));
    r25.checked = true;
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#bm-start-btn')).click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/api/storage/pools/media/btrfs-balance',
        { dusage: 25, musage: 25, full: false },
        { confirmed: true }
      )
    );
    expect(dlg.textContent).toContain('33.0%');

    // Cancel running balance
    vi.mocked(api.post).mockResolvedValueOnce({ ...base, balance: { running: false, paused: false, percent: null } });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#bm-cancel-btn')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/storage/pools/media/btrfs-balance/cancel', {}));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bm-close]')).click();
    expect(document.getElementById('pool-btrfs-maint-dialog')).toBeNull();
  });

  it('handles observer mode, cancelled confirmations, and API errors cleanly', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      pool_id: 'media',
      editable: false,
      unallocated_bytes: 10_000_000_000,
      unallocated_pct: 60.0,
      balance_recommended: false,
      chunks: [],
      devices: [],
      balance: { running: false },
    });
    const dlg = await openBtrfsMaintenanceDialog('media', 'media');
    expect(dlg.querySelector('#bm-start-btn')).toBeNull();
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('pool-btrfs-maint-dialog')).toBeNull();

    vi.mocked(api.get).mockRejectedValueOnce(new Error('not mounted'));
    const dlg2 = await openBtrfsMaintenanceDialog('media', 'media');
    expect(dlg2.querySelector('#bm-error')?.textContent).toContain('not mounted');
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-bm-close]')).click();
  });
});
