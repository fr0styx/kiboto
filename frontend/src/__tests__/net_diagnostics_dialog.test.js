import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

import { api } from '../api.js';
import {
  filterInterfaces,
  formatLinkSpeed,
  openNetDiagnosticsDialog,
} from '../components/management/net-diagnostics-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-diagnostics-dialog', () => {
  it('formats link speeds cleanly without duplicate unknown text', () => {
    expect(formatLinkSpeed(10000, 'full')).toContain('10 Gbps');
    expect(formatLinkSpeed(10000, 'full')).toContain('full duplex');
    expect(formatLinkSpeed(100, 'half')).toContain('100 Mbps');
    expect(formatLinkSpeed(100, 'half')).toContain('half duplex');
    expect(formatLinkSpeed(2500, 'unknown')).toBe('2.5 Gbps');
    expect(formatLinkSpeed(null, 'unknown')).toBe('Link speed unknown');
  });

  it('filters interfaces by status and warning state', () => {
    const nics = [
      { name: 'eth0', operstate: 'down', link_up: false, has_errors: false },
      { name: 'eth1', operstate: 'up', link_up: true, has_errors: false },
      { name: 'bond0', operstate: 'up', link_up: true, has_errors: true },
    ];
    expect(filterInterfaces(nics, 'all')).toHaveLength(3);
    expect(filterInterfaces(nics, 'up')).toHaveLength(2);
    expect(filterInterfaces(nics, 'warn')).toEqual([nics[2]]);
  });

  it('runs Ping (TCP & ICMP), DNS PTR & A/AAAA/CNAME, preset chips, refresh, and filters', async () => {
    api.get.mockResolvedValue({
      interfaces: [
        {
          name: 'eth1',
          operstate: 'up',
          link_up: true,
          speed_mbps: 10000,
          duplex: 'full',
          mtu: 1500,
          mac_address: 'aa:bb:cc:dd:ee:ff',
          rx_bytes: 18000000000,
          tx_bytes: 678000000,
          rx_errors: 0,
          tx_errors: 0,
          rx_dropped: 0,
          tx_dropped: 0,
          has_errors: false,
        },
        {
          name: 'bond0',
          operstate: 'up',
          link_up: true,
          speed_mbps: 10000,
          duplex: 'full',
          mtu: 1500,
          rx_bytes: 18000000000,
          tx_bytes: 678000000,
          rx_errors: 0,
          tx_errors: 0,
          rx_dropped: 518,
          tx_dropped: 0,
          has_errors: true,
        },
        {
          name: 'eth0',
          operstate: 'down',
          link_up: false,
          speed_mbps: null,
          duplex: '',
          mtu: 1500,
          rx_bytes: 0,
          tx_bytes: 0,
          rx_errors: 0,
          tx_errors: 0,
          rx_dropped: 0,
          tx_dropped: 0,
          has_errors: false,
        },
        {
          name: 'shim0',
          operstate: 'unknown',
          link_up: false,
          speed_mbps: 1000,
          duplex: '',
          mtu: 1500,
          rx_bytes: 1024,
          tx_bytes: 1024,
          rx_errors: 0,
          tx_errors: 0,
          rx_dropped: 0,
          tx_dropped: 0,
          has_errors: false,
        },
      ],
    });
    api.post.mockImplementation(async (url, body) => {
      if (url.endsWith('/ping')) {
        if (body.target === 'cloudflare.com') {
          return {
            target: 'cloudflare.com',
            method: 'icmp',
            tcp_port: null,
            reachable: false,
            transmitted: 3,
            received: 0,
            loss_percent: 100,
            min_ms: null,
            avg_ms: null,
            max_ms: null,
          };
        }
        return {
          target: body.target,
          method: 'tcp',
          tcp_port: 443,
          reachable: true,
          transmitted: 3,
          received: 3,
          loss_percent: 0,
          min_ms: 8.1,
          avg_ms: 8.8,
          max_ms: 9.4,
        };
      }
      if (body.target === 'cloudflare.com') {
        return {
          target: 'cloudflare.com',
          record_type: 'A/AAAA',
          resolved: true,
          ptr_hostname: '',
          canonical_name: 'cf.example.net',
          addresses: ['104.16.132.229', '2606:4700::1'],
          ipv4_addresses: ['104.16.132.229'],
          ipv6_addresses: ['2606:4700::1'],
          nameservers: ['192.168.1.1'],
          elapsed_ms: 11.4,
          error: '',
        };
      }
      return {
        target: '1.1.1.1',
        record_type: 'PTR',
        resolved: true,
        ptr_hostname: 'one.one.one.one',
        canonical_name: 'one.one.one.one',
        addresses: ['1.1.1.1'],
        ipv4_addresses: ['1.1.1.1'],
        ipv6_addresses: [],
        nameservers: ['192.168.1.1'],
        elapsed_ms: 14.2,
        error: '',
      };
    });

    const dlg = await openNetDiagnosticsDialog();
    expect(dlg.getAttribute('closedby')).toBe('any');
    expect(dlg.textContent).toContain('10 Gbps');
    expect(dlg.textContent).toContain('bond0');

    dlg.querySelector('#nd-probe-form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(dlg.querySelector('#nd-ping-result')).not.toBeNull());
    expect(dlg.querySelector('#nd-ping-result').textContent).toContain('TCP :443');
    expect(dlg.querySelector('#nd-ping-result').textContent).toContain('Reachable');

    dlg.querySelector('#nd-run-dns').click();
    await vi.waitFor(() => expect(dlg.querySelector('#nd-dns-result')).not.toBeNull());
    expect(dlg.querySelector('#nd-dns-result').textContent).toContain('one.one.one.one');

    dlg.querySelector('[data-nd-preset="cloudflare.com"]').click();
    expect(dlg.querySelector('#nd-target').value).toBe('cloudflare.com');
    dlg.querySelector('#nd-probe-form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(dlg.querySelector('#nd-ping-result').textContent).toContain('Unreachable'));

    dlg.querySelector('#nd-run-dns').click();
    await vi.waitFor(() => expect(dlg.querySelector('#nd-dns-result').textContent).toContain('cf.example.net'));
    expect(dlg.querySelector('#nd-dns-result').textContent).toContain('2606:4700::1');

    dlg.querySelector('[data-nd-nic-filter="warn"]').click();
    expect(dlg.querySelectorAll('.nd-nic-card')).toHaveLength(1);
    dlg.querySelector('#nd-refresh').click();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));

    dlg.getBoundingClientRect = () => ({ left: 100, right: 500, top: 100, bottom: 500 });
    dlg.dispatchEvent(new MouseEvent('pointerdown', { clientX: 10, clientY: 10 }));
    dlg.dispatchEvent(new MouseEvent('pointerup', { clientX: 10, clientY: 10 }));
    expect(document.getElementById('net-diagnostics-dialog')).toBeNull();
  });

  it('handles failed DNS, fallback addresses, probe errors, empty NICs, and cancel cleanly', async () => {
    api.get.mockRejectedValueOnce(new Error('Interfaces unavailable'));
    const dlgErr = await openNetDiagnosticsDialog();
    expect(dlgErr.querySelector('#nd-error').textContent).toContain('Interfaces unavailable');
    expect(dlgErr.textContent).toContain('No physical network interfaces');

    api.post.mockResolvedValueOnce({
      target: 'legacy.local',
      record_type: 'A/AAAA',
      resolved: true,
      addresses: ['192.168.1.50'],
      elapsed_ms: 2.1,
      error: '',
    });
    dlgErr.querySelector('#nd-target').value = 'legacy.local';
    dlgErr.querySelector('#nd-run-dns').click();
    await vi.waitFor(() => expect(dlgErr.querySelector('#nd-dns-result').textContent).toContain('192.168.1.50'));

    api.post.mockResolvedValueOnce({
      target: 'bad.invalid',
      record_type: 'A/AAAA',
      resolved: false,
      addresses: [],
      ipv4_addresses: [],
      ipv6_addresses: [],
      nameservers: [],
      elapsed_ms: 4.0,
      error: 'NXDOMAIN',
    });
    dlgErr.querySelector('#nd-target').value = 'bad.invalid';
    dlgErr.querySelector('#nd-run-dns').click();
    await vi.waitFor(() => expect(dlgErr.querySelector('#nd-dns-result').textContent).toContain('NXDOMAIN'));

    api.post.mockRejectedValueOnce(new Error('Probe failed'));
    dlgErr.querySelector('#nd-run-dns').click();
    await vi.waitFor(() => expect(dlgErr.querySelector('#nd-error').textContent).toContain('Probe failed'));

    dlgErr.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('net-diagnostics-dialog')).toBeNull();
  });
});
