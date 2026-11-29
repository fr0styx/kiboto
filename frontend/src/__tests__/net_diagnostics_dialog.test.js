import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
  },
}));

import { nicLinkSummary, openNetDiagnosticsDialog } from '../components/management/net-diagnostics-dialog.js';

const NICS = {
  count: 1,
  interfaces: [
    {
      name: 'eth0',
      operstate: 'up',
      speed_mbps: 2500,
      duplex: 'full',
      mtu: 1500,
      rx_bytes: 1024 * 1024,
      tx_bytes: 2048 * 1024,
      rx_errors: 1,
      tx_errors: 0,
      rx_dropped: 0,
      tx_dropped: 0,
      has_errors: true,
    },
  ],
};

describe('net-diagnostics-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
  });

  it('formats NIC link summaries', () => {
    expect(nicLinkSummary(NICS.interfaces[0])).toContain('2500 Mbps full');
    expect(nicLinkSummary({ operstate: 'down' })).toContain('unknown');
  });

  it('loads NIC counters and runs ping and DNS probes', async () => {
    apiGet.mockResolvedValueOnce(NICS);
    apiPost.mockResolvedValueOnce({
      target: '1.1.1.1',
      reachable: true,
      transmitted: 3,
      received: 3,
      loss_percent: 0,
      avg_ms: 8.4,
    });
    apiPost.mockResolvedValueOnce({
      target: 'example.com',
      resolved: true,
      addresses: ['93.184.216.34'],
      elapsed_ms: 5.1,
      error: '',
    });

    const dlg = await openNetDiagnosticsDialog();
    expect(dlg.textContent).toContain('eth0');
    expect(dlg.textContent).toContain('Errors/drops detected');

    dlg.querySelector('#nd-probe-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(dlg.querySelector('#nd-ping-result')?.textContent).toContain('Reachable'));

    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('#nd-target'));
    input.value = 'example.com';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#nd-run-dns')).click();
    await vi.waitFor(() => expect(dlg.querySelector('#nd-dns-result')?.textContent).toContain('93.184.216.34'));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nd-close]')).click();
    expect(document.getElementById('net-diagnostics-dialog')).toBeNull();
  });

  it('displays API errors cleanly', async () => {
    apiGet.mockRejectedValueOnce(new Error('sysfs error'));
    const dlg = await openNetDiagnosticsDialog();
    expect(dlg.querySelector('#nd-error')?.textContent).toContain('sysfs error');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nd-close]')).click();
  });
});
