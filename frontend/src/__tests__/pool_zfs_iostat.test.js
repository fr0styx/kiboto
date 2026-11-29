import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { fmtRate, openZfsIostatDialog } from '../components/pool-zfs-iostat.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('pool-zfs-iostat', () => {
  it('formats byte rates cleanly', () => {
    expect(fmtRate(0)).toContain('/s');
    expect(fmtRate(1048576)).toContain('/s');
  });

  it('renders per-vdev live IOPS, toggles auto-refresh, and cleans up on close', async () => {
    api.get.mockResolvedValue({
      pool_id: 'tank',
      sample_seconds: 1,
      vdev_count: 2,
      vdevs: [
        {
          name: 'tank',
          kind: 'pool',
          alloc_bytes: 104857600,
          free_bytes: 999999999,
          read_iops: 120,
          write_iops: 45,
          read_bytes_per_sec: 5242880,
          write_bytes_per_sec: 1048576,
          avg_read_bytes_per_sec: 4096,
          avg_write_bytes_per_sec: 2048,
        },
        {
          name: 'mirror-0',
          kind: 'vdev',
          alloc_bytes: 104857600,
          free_bytes: 999999999,
          read_iops: 120,
          write_iops: 45,
          read_bytes_per_sec: 5242880,
          write_bytes_per_sec: 1048576,
          avg_read_bytes_per_sec: 4096,
          avg_write_bytes_per_sec: 2048,
        },
      ],
    });

    const dlg = await openZfsIostatDialog('tank', 'tank');
    expect(api.get).toHaveBeenCalledWith('/api/storage/pools/tank/zfs-iostat');
    expect(dlg.textContent).toContain('mirror-0');
    expect(dlg.textContent).toContain('120 R IOPS');

    dlg.querySelector('#zio-auto').click();
    expect(dlg.querySelector('#zio-auto').textContent).toContain('on');

    dlg.querySelector('[data-zio-close]').click();
    expect(document.getElementById('pool-zfs-iostat-dialog')).toBeNull();
  });

  it('shows error banner when API fails', async () => {
    api.get.mockRejectedValue(new Error('Could not read ZFS pool I/O statistics.'));
    const dlg = await openZfsIostatDialog('tank');
    expect(dlg.querySelector('#zio-error').textContent).toContain('Could not read ZFS pool I/O statistics.');
  });

  it('renders all vdev kinds, empty state, refresh, and cancel cleanly', async () => {
    api.get.mockResolvedValueOnce({
      pool_id: 'tank',
      sample_seconds: 1,
      vdev_count: 5,
      vdevs: [
        { name: 'nvme0', kind: 'cache' },
        { name: 'nvme1', kind: 'logs' },
        { name: 'sda', kind: 'spares' },
        { name: 'nvme2', kind: 'special' },
        { name: 'sdb', kind: 'device' },
      ],
    });
    const dlg = await openZfsIostatDialog('tank');
    expect(dlg.textContent).toContain('L2ARC cache');
    expect(dlg.textContent).toContain('SLOG log');
    expect(dlg.textContent).toContain('Hot spare');
    expect(dlg.textContent).toContain('Special vdev');
    expect(dlg.textContent).toContain('Drive');

    api.get.mockResolvedValueOnce({ pool_id: 'tank', sample_seconds: 1, vdev_count: 0, vdevs: [] });
    dlg.querySelector('#zio-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(dlg.textContent).toContain('No vdev I/O statistics');

    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('pool-zfs-iostat-dialog')).toBeNull();
  });
});
