import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterDmVolumes, openBlockRaidDmDialog } from '../components/block-raid-dm-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('block-raid-dm-dialog', () => {
  it('filters DM volumes across device, name, kind, and null rows', () => {
    const rows = [
      { device: 'dm-0', name: 'crypt-data', kind: 'luks' },
      { device: 'dm-1', name: 'vg0-root', kind: 'lvm' },
      {},
    ];
    expect(filterDmVolumes(rows, '')).toHaveLength(3);
    expect(filterDmVolumes(null, '')).toEqual([]);
    expect(filterDmVolumes(null, 'luks')).toEqual([]);
    expect(filterDmVolumes(rows, 'luks')).toEqual([rows[0]]);
    expect(filterDmVolumes(rows, 'vg0')).toEqual([rows[1]]);
    expect(filterDmVolumes(rows, 'dm-0')).toEqual([rows[0]]);
    expect(filterDmVolumes(rows, 'zzz')).toEqual([]);
  });

  it('renders healthy & degraded MD arrays and DM volumes, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      degraded_count: 1,
      md_arrays: [
        {
          array: 'md0',
          state: 'active',
          level: 'raid1',
          members: ['sda1', 'sdb1'],
          active_devices: 1,
          raid_devices: 2,
          health_map: 'U_',
          degraded: true,
          sync_action: 'recovery',
          sync_pct: '42.0%',
        },
        {
          array: 'md1',
          state: 'active',
          level: 'raid5',
          members: [],
          active_devices: 3,
          raid_devices: 3,
          health_map: '',
          degraded: false,
          sync_action: '',
          sync_pct: '',
        },
      ],
      dm_volumes: [
        { device: 'dm-0', name: 'crypt-data', kind: 'luks' },
        { device: 'dm-1', name: '', kind: '' },
      ],
    });

    const dlg = await openBlockRaidDmDialog();
    expect(api.get).toHaveBeenCalledWith('/api/storage/disks/raid-dm');
    expect(dlg.textContent).toContain('/dev/md0');
    expect(dlg.textContent).toContain('Degraded');
    expect(dlg.textContent).toContain('LUKS');

    const input = dlg.querySelector('#brdm-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#brdm-dm-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({ available: true, degraded_count: 0, md_arrays: [], dm_volumes: [] });
    dlg.querySelector('#brdm-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('No Linux MDADM');

    dlg.querySelector('[data-brdm-close]').click();
    expect(document.getElementById('block-raid-dm-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, md_arrays: [], dm_volumes: [] });
      const dlgUnavail = await openBlockRaidDmDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('block-raid-dm-dialog')).toBeNull();

      api.get.mockRejectedValue('raw raid err');
      const dlgStr = await openBlockRaidDmDialog();
      expect(dlgStr.querySelector('#brdm-error').textContent).toContain('raw raid err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('block-raid-dm-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('RAID API error'));
      const dlgErr = await openBlockRaidDmDialog();
      expect(dlgErr.querySelector('#brdm-error').textContent).toContain('RAID API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
