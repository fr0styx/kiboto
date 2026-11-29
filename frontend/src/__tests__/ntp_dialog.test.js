import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPut = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    put: (...a) => apiPut(...a),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => showToast(...a),
}));

import { ntpSyncSummary, openNtpDialog, parseNtpInput } from '../components/management/ntp-dialog.js';

const SAMPLE = {
  managed: true,
  can: true,
  automatic: true,
  in_step: true,
  server: '2.debian.pool.ntp.org',
  server_ip: '173.230.154.254',
  stratum: 2,
  offset: '-4.9ms',
  jitter: '1.2ms',
  poll_interval: '34min 8s',
  servers: ['192.168.1.1'],
};

describe('ntp-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
  });

  it('parses server input and formats sync summaries', () => {
    expect(parseNtpInput(' 192.168.1.1, time.cloudflare.com  pool.ntp.org ')).toEqual([
      '192.168.1.1',
      'time.cloudflare.com',
      'pool.ntp.org',
    ]);
    expect(parseNtpInput('')).toEqual([]);
    expect(ntpSyncSummary({ can: false })).toContain('unavailable');
    expect(ntpSyncSummary({ can: true, automatic: false })).toContain('turned off');
    expect(ntpSyncSummary({ can: true, automatic: true, in_step: true })).toContain('synchronized');
    expect(ntpSyncSummary({ can: true, automatic: true, in_step: false })).toContain('Waiting');
  });

  it('displays live telemetry, saves custom servers, and resets to defaults', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const saved = { ...SAMPLE, servers: ['192.168.1.1', 'time.cloudflare.com'] };
    apiPut.mockResolvedValueOnce(saved);
    const done = vi.fn();

    const dlg = await openNtpDialog(done);
    expect(dlg.textContent).toContain('2.debian.pool.ntp.org (stratum 2)');
    expect(dlg.textContent).toContain('-4.9ms');

    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('#ntp-servers-input'));
    expect(input.value).toBe('192.168.1.1');
    input.value = '192.168.1.1, time.cloudflare.com';
    dlg.querySelector('#ntp-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/system/machine/ntp', {
        servers: ['192.168.1.1', 'time.cloudflare.com'],
      })
    );
    expect(done).toHaveBeenCalledTimes(1);
    expect(showToast).toHaveBeenCalled();

    apiPut.mockResolvedValueOnce({ ...SAMPLE, servers: [] });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#ntp-reset')).click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenLastCalledWith('/api/system/machine/ntp', { servers: [] }));
  });

  it('handles unmanaged hosts and load/save errors', async () => {
    apiGet.mockResolvedValueOnce({ managed: false });
    const dlgU = await openNtpDialog();
    expect(dlgU.textContent).toContain('host system');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-ntp-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('network error'));
    const dlgErr = await openNtpDialog();
    expect(dlgErr.querySelector('#ntp-error')?.textContent).toContain('network error');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-ntp-close]')).click();
  });
});
