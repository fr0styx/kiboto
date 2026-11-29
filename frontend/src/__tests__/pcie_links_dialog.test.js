import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterPcieLinks, openPcieLinksDialog } from '../components/management/pcie-links-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('pcie-links-dialog', () => {
  it('filters PCIe endpoints across mode, fields, and null rows', () => {
    const rows = [
      { address: '0000:01:00.0', driver: 'nvme', vendor: '0x144d', device_id: '0xa80a', downgraded: true },
      { address: '0000:02:00.0', driver: 'igc', vendor: '0x8086', device_id: '0x125c', downgraded: false },
      {},
    ];
    expect(filterPcieLinks(rows, 'all', '')).toHaveLength(3);
    expect(filterPcieLinks(null, 'all', '')).toEqual([]);
    expect(filterPcieLinks(rows, 'downgraded', '')).toEqual([rows[0]]);
    expect(filterPcieLinks(rows, 'all', 'igc')).toEqual([rows[1]]);
    expect(filterPcieLinks(rows, 'all', '0x144d')).toEqual([rows[0]]);
    expect(filterPcieLinks(rows, 'all', '0x125c')).toEqual([rows[1]]);
    expect(filterPcieLinks(rows, 'all', 'zzz')).toEqual([]);
  });

  it('renders full & downgraded devices, toggles mode, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      device_count: 2,
      downgraded_count: 1,
      devices: [
        {
          address: '0000:01:00.0',
          driver: 'nvme',
          vendor: '0x144d',
          device_id: '0xa80a',
          current_speed: '16.0 GT/s PCIe',
          max_speed: '16.0 GT/s PCIe',
          current_width: 2,
          max_width: 4,
          power_state: 'D0',
          downgraded: true,
          hint: 'Running at x2 width instead of rated x4.',
        },
        {
          address: '0000:02:00.0',
          driver: '',
          vendor: '',
          device_id: '',
          current_speed: '',
          max_speed: '',
          current_width: 0,
          max_width: 0,
          power_state: '',
          downgraded: false,
          hint: '',
        },
      ],
    });

    const dlg = await openPcieLinksDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/pcie-links');
    expect(dlg.textContent).toContain('0000:01:00.0');
    expect(dlg.textContent).toContain('Downgraded');
    expect(dlg.textContent).toContain('unbound');

    dlg.querySelector('[data-hpci-mode="downgraded"]').click();
    expect(dlg.querySelector('#hpci-list').textContent).toContain('0000:01:00.0');
    expect(dlg.querySelector('#hpci-list').textContent).not.toContain('0000:02:00.0');
    dlg.querySelector('[data-hpci-mode="all"]').click();

    const input = dlg.querySelector('#hpci-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hpci-list').textContent).toContain('No matching');

    dlg.querySelector('#hpci-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hpci-close]').click();
    expect(document.getElementById('machine-pcie-links-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, device_count: 0, downgraded_count: 0, devices: [] });
      const dlgUnavail = await openPcieLinksDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-pcie-links-dialog')).toBeNull();

      api.get.mockRejectedValue('raw pci err');
      const dlgStr = await openPcieLinksDialog();
      expect(dlgStr.querySelector('#hpci-error').textContent).toContain('raw pci err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-pcie-links-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('PCIe API error'));
      const dlgErr = await openPcieLinksDialog();
      expect(dlgErr.querySelector('#hpci-error').textContent).toContain('PCIe API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
