import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import {
  exposureLabel,
  filterListeningPorts,
  openListeningPortsDialog,
} from '../components/management/listening-ports-dialog.js';

const SAMPLE = {
  supported: true,
  total_count: 2,
  exposed_count: 1,
  ports: [
    { protocol: 'tcp', address: '0.0.0.0', port: 445, exposure: 'all_interfaces', process: 'smbd', pid: 1234 },
    { protocol: 'tcp', address: '127.0.0.1', port: 8082, exposure: 'loopback', process: 'python', pid: 999 },
  ],
};

describe('listening-ports-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('formats exposure labels and filters ports', () => {
    expect(exposureLabel('all_interfaces')).toBe('All interfaces');
    expect(exposureLabel('loopback')).toBe('Localhost only');
    expect(exposureLabel('specific_ip')).toBe('Specific IP');
    expect(filterListeningPorts(SAMPLE.ports, 'smbd')).toHaveLength(1);
    expect(filterListeningPorts(SAMPLE.ports, '')).toHaveLength(2);
  });

  it('renders open ports, filters live, handles unsupported & errors, and closes', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openListeningPortsDialog();
    expect(dlg.textContent).toContain('TCP :445');
    expect(dlg.textContent).toContain('smbd');

    const filter = /** @type {HTMLInputElement} */ (dlg.querySelector('#lp-filter'));
    filter.value = '8082';
    filter.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#lp-list')?.textContent).toContain('python');
    expect(dlg.querySelector('#lp-list')?.textContent).not.toContain('smbd');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-lp-close]')).click();
    expect(document.getElementById('net-listening-ports-dialog')).toBeNull();

    apiGet.mockResolvedValueOnce({ supported: false });
    const dlgU = await openListeningPortsDialog();
    expect(dlgU.textContent).toContain('ss socket utility');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-lp-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('door offline'));
    const dlgErr = await openListeningPortsDialog();
    expect(dlgErr.querySelector('#lp-error')?.textContent).toContain('door offline');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-lp-close]')).click();
  });
});
