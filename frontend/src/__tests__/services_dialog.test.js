import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => showToast(...a),
}));

import { openServicesDialog, serviceStateLabel } from '../components/management/services-dialog.js';

const SAMPLE = {
  managed: true,
  total_count: 2,
  active_count: 1,
  failed_count: 1,
  services: [
    {
      id: 'smbd',
      unit: 'smbd.service',
      label: 'Samba File Sharing (SMB)',
      category: 'shares',
      active_state: 'active',
      sub_state: 'running',
      enabled: 'enabled',
      since: 'Sat 2026-11-28',
      restartable: true,
    },
    {
      id: 'kiboto-door',
      unit: 'kiboto-door.service',
      label: 'Kiboto Host Door',
      category: 'core',
      active_state: 'failed',
      sub_state: 'failed',
      enabled: 'enabled',
      since: '',
      restartable: false,
    },
  ],
};

describe('services-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    showToast.mockReset();
  });

  it('formats systemd service state labels', () => {
    expect(serviceStateLabel({ active_state: 'active' })).toBe('Running');
    expect(serviceStateLabel({ active_state: 'failed' })).toBe('Failed');
    expect(serviceStateLabel({ active_state: 'activating' })).toBe('Starting');
    expect(serviceStateLabel({ active_state: 'inactive' })).toBe('Stopped');
  });

  it('lists services, fetches logs, hides logs, and restarts a service', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiGet.mockResolvedValueOnce({
      id: 'smbd',
      unit: 'smbd.service',
      label: 'Samba File Sharing (SMB)',
      line_count: 1,
      lines: ['2026-11-28 Started smbd.service.'],
    });
    apiPost.mockResolvedValueOnce({ ...SAMPLE, failed_count: 0, active_count: 2 });

    const dlg = await openServicesDialog();
    expect(dlg.textContent).toContain('Samba File Sharing (SMB)');
    expect(dlg.querySelector('[data-hsvc-restart="kiboto-door"]')).toBeNull();

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hsvc-logs="smbd"]')).click();
    await vi.waitFor(() => expect(dlg.querySelector('#hsvc-logs-box')?.textContent).toContain('Started smbd.service.'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#hsvc-logs-close')).click();
    expect(dlg.querySelector('#hsvc-logs-box')).toBeNull();

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hsvc-restart="smbd"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/system/machine/services/smbd/restart', {}));
    expect(showToast).toHaveBeenCalled();

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hsvc-close]')).click();
    expect(document.getElementById('machine-services-dialog')).toBeNull();
  });

  it('handles unmanaged hosts and API errors cleanly', async () => {
    apiGet.mockResolvedValueOnce({ managed: false, services: [] });
    const dlgU = await openServicesDialog();
    expect(dlgU.textContent).toContain('host operating system');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-hsvc-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('dbus unavailable'));
    const dlgErr = await openServicesDialog();
    expect(dlgErr.querySelector('#hsvc-error')?.textContent).toContain('dbus unavailable');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-hsvc-close]')).click();
  });
});
