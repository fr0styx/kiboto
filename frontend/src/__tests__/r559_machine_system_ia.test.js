import fs from 'node:fs';
import { describe, it, expect, vi } from 'vitest';

const apiMock = {
  get: vi.fn(async () => ({ managed: false })),
  put: vi.fn(async () => ({})),
};
vi.mock('../api.js', () => ({ api: apiMock }));

describe('Batch 2.1 (r559): #machine-card relocated under System -> This machine', () => {
  it('places #machine-card inside #mgmt-pane-machine in #mgmt-sec-system-group and not under Network', () => {
    const html = fs.readFileSync('frontend/src/windows/management-window.html', 'utf8');
    const netIdx = html.indexOf('id="mgmt-pane-network-services"');
    const sysIdx = html.indexOf('id="mgmt-sec-system-group"');
    const paneIdx = html.indexOf('id="mgmt-pane-machine"');
    const cardIdx = html.indexOf('id="machine-card"');
    expect(netIdx).toBeGreaterThan(0);
    expect(sysIdx).toBeGreaterThan(netIdx);
    expect(paneIdx).toBeGreaterThan(sysIdx);
    expect(cardIdx).toBeGreaterThan(paneIdx);
    expect(html).toContain('id="mgmt-tab-machine"');
  });

  it('toggles #mgmt-tab-machine visibility for Companion vs Kiboto OS hosts', async () => {
    document.body.innerHTML = '<button id="mgmt-tab-machine"></button><div id="machine-card"></div>';
    const { renderMachineCard } = await import('../components/management/machine-card.js');

    apiMock.get.mockResolvedValueOnce({ managed: false });
    await renderMachineCard();
    expect(document.getElementById('machine-card').hidden).toBe(true);
    expect(document.getElementById('mgmt-tab-machine').hidden).toBe(true);

    apiMock.get.mockResolvedValueOnce({
      managed: true,
      clock: { automatic: true, synced: true },
      ssh: { enabled: false },
      updates: { automatic: true },
      firewall: { enabled: true },
    });
    await renderMachineCard();
    expect(document.getElementById('machine-card').hidden).toBe(false);
    expect(document.getElementById('mgmt-tab-machine').hidden).toBe(false);
  });

  it('routes #/machine and Spotlight app-machine into System -> This machine', async () => {
    const openSection = vi.fn();
    const openWindow = vi.fn();
    window.openManagementSection = openSection;
    window.openManagementWindow = openWindow;
    try {
      const { openRoute } = await import('../router.js');
      openRoute('#/machine');
      expect(openSection).toHaveBeenCalledWith('mgmt-pane-machine');

      const { initSpotlight, openSpotlight, filterSpotlightResults, closeSpotlight, loadSpotlightPages } =
        await import('../components/spotlight.js');
      initSpotlight();
      openSpotlight();
      await loadSpotlightPages(); // the matcher Start's search shares loads on first use
      filterSpotlightResults('This machine');
      const first = document.querySelector('#spotlight-results .spotlight-result-item');
      if (first) /** @type {HTMLElement} */ (first).click();
      closeSpotlight();
      expect(openWindow).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-machine');
    } finally {
      delete window.openManagementSection;
      delete window.openManagementWindow;
    }
  });
});
