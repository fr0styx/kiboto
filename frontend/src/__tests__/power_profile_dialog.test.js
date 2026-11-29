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

import { openPowerProfileDialog, profileLabel } from '../components/management/power-profile-dialog.js';

const SAMPLE = {
  supported: true,
  editable: true,
  driver: 'intel_pstate',
  profile: 'balanced',
  governor: 'powersave',
  available_governors: ['performance', 'powersave'],
  epp: 'balance_performance',
  available_epps: ['performance', 'balance_performance', 'power'],
  cur_mhz: 1600,
  min_mhz: 400,
  max_mhz: 4500,
  core_count: 8,
};

describe('power-profile-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
  });

  it('returns localized labels for each profile', () => {
    expect(profileLabel('powersave')).toContain('Power saver');
    expect(profileLabel('performance')).toContain('High performance');
    expect(profileLabel('balanced')).toBe('Balanced');
  });

  it('displays frequency stats and switches power profile', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiPut.mockResolvedValueOnce({ ...SAMPLE, profile: 'powersave', epp: 'power' });

    const dlg = await openPowerProfileDialog();
    expect(dlg.textContent).toContain('1600 MHz');
    expect(dlg.textContent).toContain('intel_pstate');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-pp-set="powersave"]')).click();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/system/machine/power-profile', { profile: 'powersave' })
    );
    expect(showToast).toHaveBeenCalled();

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-pp-close]')).click();
    expect(document.getElementById('machine-power-profile-dialog')).toBeNull();
  });

  it('handles read-only, unsupported, and API errors cleanly', async () => {
    apiGet.mockResolvedValueOnce({ ...SAMPLE, editable: false });
    const dlgRo = await openPowerProfileDialog();
    expect(dlgRo.textContent).toContain('read-only');
    /** @type {HTMLButtonElement} */ (dlgRo.querySelector('[data-pp-close]')).click();

    apiGet.mockResolvedValueOnce({ supported: false });
    const dlgU = await openPowerProfileDialog();
    expect(dlgU.textContent).toContain('not exposed');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-pp-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('sysfs denied'));
    const dlgErr = await openPowerProfileDialog();
    expect(dlgErr.querySelector('#pp-error')?.textContent).toContain('sysfs denied');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-pp-close]')).click();
  });
});
