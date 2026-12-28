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

import { drawPowerModePage, profileLabel, renderPowerMode } from '../components/management/power-profile.js';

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

describe('CPU power mode, on its page', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div class="set-part" id="pw-p-cpu"><div id="machine-power-mount"></div></div>';
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
  });

  it('returns localized labels for each profile', () => {
    expect(profileLabel('powersave')).toContain('Power saver');
    expect(profileLabel('performance')).toContain('High performance');
    expect(profileLabel('balanced')).toBe('Balanced');
  });

  it('shows the modes and the clock on the page, and switches the mode', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiPut.mockResolvedValueOnce({ ...SAMPLE, profile: 'powersave', epp: 'power' });
    const page = /** @type {HTMLElement} */ (await drawPowerModePage());
    expect(document.querySelector('dialog')).toBeNull();
    expect(page.textContent).toContain('1600 MHz');
    expect(page.textContent).toContain('intel_pstate');
    expect(page.querySelectorAll('.pp-mode')).toHaveLength(3);
    expect(page.querySelector('[aria-current="true"]')?.textContent).toContain('Balanced');

    /** @type {HTMLButtonElement} */ (page.querySelector('[data-pp-set="powersave"]')).click();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/system/machine/power-profile', { profile: 'powersave' })
    );
    await vi.waitFor(() => expect(page.querySelector('[aria-current="true"]')?.textContent).toContain('Power saver'));
    expect(showToast).toHaveBeenCalled();
    apiPut.mockRejectedValueOnce(new Error('no'));
    const btn = /** @type {HTMLButtonElement} */ (page.querySelector('[data-pp-set="performance"]'));
    btn.click();
    await vi.waitFor(() => expect(page.querySelector('#pp-error')?.textContent).toBe('no'));
    expect(btn.disabled).toBe(false);
  });

  it('a mode nobody reported is not marked, one Kiboto may not change has no button', async () => {
    const page = document.createElement('div');
    apiGet.mockResolvedValueOnce({ ...SAMPLE, editable: false, profile: '' });
    await renderPowerMode(page);
    expect(page.textContent).toContain('read-only');
    expect(page.querySelector('[data-pp-set]')).toBeNull();
    expect(page.querySelector('[aria-current]')).toBeNull();
    apiGet.mockResolvedValueOnce({ supported: false });
    await renderPowerMode(page);
    expect(page.textContent).toContain('not exposed');
    apiGet.mockRejectedValueOnce(new Error('sysfs denied'));
    await renderPowerMode(page);
    expect(page.querySelector('[role="alert"]')?.textContent).toContain('sysfs denied');
    apiGet.mockResolvedValueOnce(SAMPLE);
    /** @type {HTMLElement} */ (page.querySelector('[data-try-again]')).click();
    await vi.waitFor(() => expect(page.querySelectorAll('.pp-mode')).toHaveLength(3));
  });

  it('asks the processor only when its page is the open one of Power', async () => {
    /** @type {HTMLElement} */ (document.getElementById('pw-p-cpu')).hidden = true;
    expect(await drawPowerModePage()).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();
  });
});
