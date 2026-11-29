import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { formatBondSlaves, openNetBondsDialog } from '../components/management/net-bonds-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-bonds-dialog', () => {
  it('formats slave summaries for populated and null lists', () => {
    expect(formatBondSlaves([{ name: 'eth0', mii_status: 'up', speed: '10000 Mbps', link_failures: 0 }])).toContain(
      '10000 Mbps'
    );
    expect(formatBondSlaves([{ name: 'eth1', mii_status: '', speed: '', link_failures: 0 }])).toContain('unknown');
    expect(formatBondSlaves(null)).toBe('');
  });

  it('renders bonds, bridges, and VLANs with full & sparse payloads, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      degraded_bonds: 1,
      bonds: [
        {
          name: 'bond0',
          mode: 'active-backup',
          mii_status: 'up',
          active_slave: 'eth1',
          degraded: true,
          slaves: [{ name: 'eth1', mii_status: 'up', speed: '10000 Mbps', link_failures: 0 }],
        },
        { name: 'bond1', mode: '', mii_status: 'up', active_slave: '', degraded: false, slaves: [] },
      ],
      bridges: [
        { name: 'br0', stp_enabled: true, ports: ['bond0'] },
        { name: 'br1', stp_enabled: false, ports: [] },
      ],
      vlans: [{ interface: 'eth1.20', vid: 20, parent: 'eth1' }],
    });

    const dlg = await openNetBondsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/network/diagnostics/bonds');
    expect(dlg.textContent).toContain('bond0');
    expect(dlg.textContent).toContain('Degraded');
    expect(dlg.textContent).toContain('br0');
    expect(dlg.textContent).toContain('VLAN 20');

    api.get.mockResolvedValue({ available: true, degraded_bonds: 0, bonds: [], bridges: [], vlans: [] });
    dlg.querySelector('#nbnd-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('No Linux NIC bonds');

    dlg.querySelector('[data-nbnd-close]').click();
    expect(document.getElementById('net-bonds-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, bonds: [], bridges: [], vlans: [] });
      const dlgUnavail = await openNetBondsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('net-bonds-dialog')).toBeNull();

      api.get.mockRejectedValue('raw bond err');
      const dlgStr = await openNetBondsDialog();
      expect(dlgStr.querySelector('#nbnd-error').textContent).toContain('raw bond err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('net-bonds-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Bonds API error'));
      const dlgErr = await openNetBondsDialog();
      expect(dlgErr.querySelector('#nbnd-error').textContent).toContain('Bonds API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
