import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { formatPsiRow, openPressureDialog } from '../components/management/pressure-dialog.js';

const SAMPLE = {
  psi_supported: true,
  psi: {
    cpu: { some: { avg10: 2.5, avg60: 1.1, avg300: 0.4 } },
    memory: { some: { avg10: 0.25, avg60: 0.1, avg300: 0.05 } },
    io: { some: { avg10: 5.0, avg60: 2.0, avg300: 0.8 } },
  },
  memory: {
    total_bytes: 16 * 1024 ** 3,
    available_bytes: 10 * 1024 ** 3,
    used_bytes: 6 * 1024 ** 3,
    cached_bytes: 4 * 1024 ** 3,
    buffers_bytes: 512 * 1024 ** 2,
    slab_bytes: 1024 ** 3,
    dirty_bytes: 4 * 1024 ** 2,
  },
  swap_count: 1,
  swaps: [
    { filename: '/dev/zram0', kind: 'zram', size_bytes: 4 * 1024 ** 3, used_bytes: 512 * 1024 ** 2, priority: 100 },
  ],
};

describe('pressure-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('formats PSI rows accurately', () => {
    expect(formatPsiRow(SAMPLE.psi.cpu)).toContain('2.50%');
    expect(formatPsiRow(null)).toContain('Not available');
  });

  it('renders RAM breakdown, PSI metrics, swaps, refreshes, and closes', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openPressureDialog();
    expect(dlg.textContent).toContain('/dev/zram0');
    expect(dlg.textContent).toContain('5.00%');

    apiGet.mockResolvedValueOnce({ ...SAMPLE, psi_supported: false, swap_count: 0, swaps: [] });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#rp-refresh')).click();
    await vi.waitFor(() => expect(dlg.textContent).toContain('No swap or ZRAM devices'));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-rp-close]')).click();
    expect(document.getElementById('machine-pressure-dialog')).toBeNull();
  });

  it('handles API errors cleanly', async () => {
    apiGet.mockRejectedValueOnce(new Error('proc unreadable'));
    const dlg = await openPressureDialog();
    expect(dlg.querySelector('#rp-error')?.textContent).toContain('proc unreadable');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-rp-close]')).click();
  });
});
