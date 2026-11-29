import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterBlockRows, flattenBlockTree, openBlockTopologyDialog } from '../components/block-topology-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('block-topology-dialog', () => {
  it('flattens nested block trees and filters cleanly', () => {
    const flat = flattenBlockTree([
      {
        name: 'sda',
        type: 'disk',
        children: [{ name: 'sda1', type: 'part', fstype: 'ext4', mountpoint: '/' }],
      },
    ]);
    expect(flat.map((r) => [r.name, r.depth])).toEqual([
      ['sda', 0],
      ['sda1', 1],
    ]);
    expect(filterBlockRows(flat, 'ext4')).toHaveLength(1);
    expect(filterBlockRows(flat, 'missing')).toHaveLength(0);
  });

  it('renders disks and partitions, toggles virtual devices, filters, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      disk_count: 1,
      partition_count: 1,
      devices: [
        {
          name: 'vda',
          type: 'disk',
          size_bytes: 25769803776,
          transport: 'virtio',
          rotational: false,
          model: 'VirtIO',
          serial: 'OSDISK',
          children: [
            {
              name: 'vda1',
              type: 'part',
              size_bytes: 25635569152,
              fstype: 'ext4',
              mountpoint: '/',
              uuid: 'u-123',
              children: [],
            },
          ],
        },
      ],
    });

    const dlg = await openBlockTopologyDialog();
    expect(api.get).toHaveBeenCalledWith('/api/storage/disks/topology?include_virtual=false');
    expect(dlg.textContent).toContain('/dev/vda');
    expect(dlg.textContent).toContain('/dev/vda1');
    expect(dlg.textContent).toContain('ext4');

    dlg.querySelector('#btop-virtual').click();
    expect(api.get).toHaveBeenCalledWith('/api/storage/disks/topology?include_virtual=true');

    const input = dlg.querySelector('#btop-filter');
    input.value = 'nomatch';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#btop-list').textContent).toContain('No matching');

    dlg.querySelector('[data-btop-close]').click();
    expect(document.getElementById('block-topology-dialog')).toBeNull();
  });

  it('handles unavailable lsblk and API failures cleanly', async () => {
    api.get.mockResolvedValue({ available: false, disk_count: 0, partition_count: 0, devices: [] });
    const dlgUnavail = await openBlockTopologyDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read disk partition topology.'));
    const dlgErr = await openBlockTopologyDialog();
    expect(dlgErr.querySelector('#btop-error').textContent).toContain('Could not read disk partition topology.');
  });
});
