import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import {
  filterNeighbors,
  filterRoutes,
  openNetNeighborsDialog,
} from '../components/management/net-neighbors-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-neighbors-dialog', () => {
  it('filters routes and neighbors cleanly', () => {
    const routes = [
      { destination: 'default', gateway: '192.168.1.1', interface: 'eth0', protocol: 'dhcp' },
      { destination: '172.17.0.0/16', gateway: '', interface: 'docker0', protocol: 'kernel' },
    ];
    const neigh = [
      { ip: '192.168.1.1', mac: 'aa:bb:cc:dd:ee:01', interface: 'eth0', state: 'REACHABLE' },
      { ip: '192.168.1.25', mac: 'aa:bb:cc:dd:ee:02', interface: 'eth0', state: 'STALE' },
    ];
    expect(filterRoutes(routes, 'docker0')).toEqual([routes[1]]);
    expect(filterNeighbors(neigh, 'ee:01')).toEqual([neigh[0]]);
  });

  it('renders routes, switches to ARP neighbors tab, filters, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      route_count: 1,
      neighbor_count: 1,
      reachable_count: 1,
      routes: [
        {
          family: 'ipv4',
          destination: 'default',
          gateway: '192.168.1.1',
          interface: 'eth0',
          protocol: 'dhcp',
          source: '192.168.1.50',
          metric: 100,
          linkdown: false,
        },
      ],
      neighbors: [
        {
          ip: '192.168.1.1',
          mac: 'aa:bb:cc:dd:ee:01',
          interface: 'eth0',
          state: 'REACHABLE',
          family: 'ipv4',
        },
      ],
    });

    const dlg = await openNetNeighborsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/network/diagnostics/neighbors');
    expect(dlg.textContent).toContain('default via 192.168.1.1');

    dlg.querySelector('[data-nnb-tab="neighbors"]').click();
    expect(dlg.querySelector('#nnb-list').textContent).toContain('aa:bb:cc:dd:ee:01');

    const input = dlg.querySelector('#nnb-filter');
    input.value = 'nomatch';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#nnb-list').textContent).toContain('No matching');

    dlg.querySelector('[data-nnb-close]').click();
    expect(document.getElementById('net-neighbors-dialog')).toBeNull();
  });

  it('handles unavailable iproute2 and API errors cleanly', async () => {
    api.get.mockResolvedValue({
      available: false,
      route_count: 0,
      neighbor_count: 0,
      reachable_count: 0,
      routes: [],
      neighbors: [],
    });
    const dlgUnavail = await openNetNeighborsDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Network error'));
    const dlgErr = await openNetNeighborsDialog();
    expect(dlgErr.querySelector('#nnb-error').textContent).toContain('Network error');
  });
});
