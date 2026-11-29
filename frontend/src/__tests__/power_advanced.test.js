// SET-31: with no UPS, "Set up a UPS" opens Advanced, where the connection settings are.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { fetchAndRenderUpsTelemetry } from '../components/management/ups.js';

afterEach(() => vi.restoreAllMocks());

describe('Set up a UPS', () => {
  it('opens the closed Advanced section', async () => {
    document.body.innerHTML =
      '<div id="mgmt-sec-ups"><div id="ups-status-line"></div><details id="pw-advanced"><summary>Advanced</summary><div id="ups-cockpit-config-section"></div></details></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ available: false });
    await fetchAndRenderUpsTelemetry();
    const advanced = /** @type {HTMLDetailsElement} */ (document.getElementById('pw-advanced'));
    expect(advanced.open).toBe(false);
    /** @type {HTMLElement} */ (document.getElementById('ups-show-setup')).click();
    expect(advanced.open).toBe(true);
  });

  it('shows the connection settings when Advanced is opened by hand', async () => {
    document.body.innerHTML =
      '<div id="mgmt-sec-ups"><div id="ups-status-line"></div><details id="pw-advanced"><summary>Advanced</summary><div id="ups-cockpit-config-section"></div></details></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ available: false });
    await fetchAndRenderUpsTelemetry();
    const pane = /** @type {HTMLElement} */ (document.getElementById('mgmt-sec-ups'));
    const advanced = /** @type {HTMLDetailsElement} */ (document.getElementById('pw-advanced'));
    expect(pane.dataset.upsState).toBe('none');
    expect(pane.classList.contains('ups-show-all')).toBe(false);
    advanced.open = true;
    advanced.dispatchEvent(new Event('toggle'));
    expect(pane.classList.contains('ups-show-all')).toBe(true);
    expect(/** @type {HTMLElement} */ (document.getElementById('ups-show-setup')).hidden).toBe(true);
  });

  it('leaves a page with a UPS as it is', async () => {
    document.body.innerHTML =
      '<div id="mgmt-sec-ups" data-ups-state="online"><details id="pw-advanced"><summary>Advanced</summary></details></div>';
    const pane = /** @type {HTMLElement} */ (document.getElementById('mgmt-sec-ups'));
    vi.spyOn(api, 'get').mockResolvedValue({ available: false });
    await fetchAndRenderUpsTelemetry();
    pane.dataset.upsState = 'online';
    const advanced = /** @type {HTMLDetailsElement} */ (document.getElementById('pw-advanced'));
    advanced.open = true;
    advanced.dispatchEvent(new Event('toggle'));
    expect(pane.classList.contains('ups-show-all')).toBe(false);
  });
});
