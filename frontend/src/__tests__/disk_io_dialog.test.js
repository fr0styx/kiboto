import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { formatDiskIoRate, openDiskIoDialog } from '../components/disk-io-dialog.js';

const SAMPLE = {
  disk_count: 1,
  sample_ms: 400,
  total_read_mb_s: 120.5,
  total_write_mb_s: 45.25,
  disks: [
    {
      name: 'nvme0n1',
      read_mb_s: 120.5,
      write_mb_s: 45.25,
      read_iops: 1400.0,
      write_iops: 600.0,
      busy_percent: 42.5,
      in_flight: 4,
      total_read_bytes: 10 * 1024 ** 3,
      total_write_bytes: 5 * 1024 ** 3,
    },
  ],
};

describe('disk-io-dialog', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('formats disk I/O rate strings', () => {
    expect(formatDiskIoRate(SAMPLE.disks[0])).toContain('120.50 MB/s');
    expect(formatDiskIoRate(null)).toBe('');
  });

  it('displays live per-drive stats, refreshes, and closes', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openDiskIoDialog();
    expect(dlg.textContent).toContain('/dev/nvme0n1');
    expect(dlg.textContent).toContain('42.5% busy');
    expect(dlg.textContent).toContain('Queue 4');

    apiGet.mockResolvedValueOnce({ disk_count: 0, total_read_mb_s: 0, total_write_mb_s: 0, disks: [] });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#dio-refresh')).click();
    await vi.waitFor(() => expect(dlg.textContent).toContain('No physical block devices'));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-dio-close]')).click();
    expect(document.getElementById('storage-disk-io-dialog')).toBeNull();
  });

  it('handles API errors cleanly', async () => {
    apiGet.mockRejectedValueOnce(new Error('proc denied'));
    const dlg = await openDiskIoDialog();
    expect(dlg.querySelector('#dio-error')?.textContent).toContain('proc denied');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-dio-close]')).click();
  });
});
