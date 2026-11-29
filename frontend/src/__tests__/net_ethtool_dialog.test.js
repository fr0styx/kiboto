import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterEthtoolInterfaces, openNetEthtoolDialog } from '../components/management/net-ethtool-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-ethtool-dialog', () => {
  it('filters NICs across name, driver, firmware, bus, and null rows', () => {
    const rows = [
      { name: 'eth0', driver: 'igc', firmware: '2.1', bus_info: '0000:02:00.0' },
      { name: 'eth1', driver: 'atlantic', firmware: '3.1', bus_info: '0000:03:00.0' },
      {},
    ];
    expect(filterEthtoolInterfaces(rows, '')).toHaveLength(3);
    expect(filterEthtoolInterfaces(null, '')).toEqual([]);
    expect(filterEthtoolInterfaces(null, 'igc')).toEqual([]);
    expect(filterEthtoolInterfaces(rows, 'igc')).toEqual([rows[0]]);
    expect(filterEthtoolInterfaces(rows, '3.1')).toEqual([rows[1]]);
    expect(filterEthtoolInterfaces(rows, '03:00')).toEqual([rows[1]]);
    expect(filterEthtoolInterfaces(rows, 'zzz')).toEqual([]);
  });

  it('renders full and sparse NIC payloads, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      ethtool_present: true,
      interfaces: [
        {
          name: 'eth0',
          operstate: 'up',
          speed_mbps: 10000,
          mtu: 9000,
          driver: 'atlantic',
          firmware: '3.1.121',
          bus_info: '0000:03:00.0',
          offloads: { 'generic-receive-offload': 'on', 'rx-checksumming': 'on' },
          rings: { rx_max: 8192, tx_max: 8192, rx_current: 4096, tx_current: 4096 },
          hint: 'Check MTU consistency',
        },
        {
          name: 'eth1',
          operstate: '',
          speed_mbps: 0,
          mtu: 0,
          driver: '',
          firmware: '',
          bus_info: '',
          offloads: {},
          rings: { rx_max: 0, tx_max: 0, rx_current: 0, tx_current: 0 },
          hint: '',
        },
      ],
    });

    const dlg = await openNetEthtoolDialog();
    expect(api.get).toHaveBeenCalledWith('/api/network/diagnostics/ethtool');
    expect(dlg.textContent).toContain('atlantic');
    expect(dlg.textContent).toContain('10000 Mbps');
    expect(dlg.textContent).toContain('Link down');
    expect(dlg.textContent).toContain('Check MTU consistency');

    const input = dlg.querySelector('#neth-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#neth-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({ available: true, ethtool_present: false, interfaces: [] });
    dlg.querySelector('#neth-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('sysfs fallback');

    dlg.querySelector('[data-neth-close]').click();
    expect(document.getElementById('net-ethtool-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, ethtool_present: false, interfaces: [] });
      const dlgUnavail = await openNetEthtoolDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('net-ethtool-dialog')).toBeNull();

      api.get.mockRejectedValue('raw ethtool err');
      const dlgStr = await openNetEthtoolDialog();
      expect(dlgStr.querySelector('#neth-error').textContent).toContain('raw ethtool err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('net-ethtool-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Ethtool API failed'));
      const dlgErr = await openNetEthtoolDialog();
      expect(dlgErr.querySelector('#neth-error').textContent).toContain('Ethtool API failed');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
