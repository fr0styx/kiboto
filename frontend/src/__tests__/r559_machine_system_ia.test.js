import fs from 'node:fs';
import { describe, it, expect, vi } from 'vitest';

const apiMock = {
  get: vi.fn(async () => ({ managed: false })),
  put: vi.fn(async () => ({})),
};
vi.mock('../api.js', () => ({ api: apiMock }));

// r559 put This machine under System; setui-b split it into the pages that hold each part
describe('This machine: its parts on the pages of System, Security, Network and Power', () => {
  it('has no page of its own any more: each part sits on its page, none under Network services', () => {
    const html = fs.readFileSync('frontend/src/windows/management-window.html', 'utf8');
    const within = (part, holder) => {
      const at = html.indexOf(`id="${part}"`);
      const from = html.indexOf(`id="${holder}"`);
      return at > from && from > 0;
    };
    expect(html).not.toContain('id="mgmt-pane-machine"');
    expect(html).not.toContain('id="mgmt-tab-machine"');
    expect(within('machine-card', 'mgmt-pane-about')).toBe(true);
    expect(within('machine-ssh-mount', 'mgmt-pane-security')).toBe(true);
    expect(within('machine-clock-mount', 'mgmt-pane-sys-time')).toBe(true);
    expect(within('machine-boot-mount', 'mgmt-pane-sys-boot')).toBe(true);
    expect(within('machine-diag-mount', 'mgmt-pane-sys-diag')).toBe(true);
    expect(within('machine-bridge-mount', 'mgmt-sec-network')).toBe(true);
    expect(within('machine-power-mount', 'mgmt-sec-ups')).toBe(true);
    const services = html.indexOf('id="mgmt-pane-network-services"');
    expect(html.slice(services, services + 2000)).not.toContain('machine-');
  });

  it('shows the System pages that only hold its parts on Kiboto OS, not on a Companion host', async () => {
    document.body.innerHTML =
      '<button data-machine-only data-not-here hidden></button><div id="machine-card"></div><div id="machine-clock-mount"></div>';
    const { renderMachineCard } = await import('../components/management/machine-card.js');
    const page = /** @type {HTMLElement} */ (document.querySelector('[data-machine-only]'));

    apiMock.get.mockResolvedValueOnce({ managed: false });
    await renderMachineCard();
    expect(document.getElementById('machine-clock-mount')?.hidden).toBe(true);
    expect(page.hidden).toBe(true);

    apiMock.get.mockResolvedValueOnce({
      managed: true,
      clock: { automatic: true, synced: true },
      ssh: { enabled: false },
    });
    await renderMachineCard();
    expect(document.getElementById('machine-clock-mount')?.hidden).toBe(false);
    expect(page.hidden).toBe(false);
  });

  it('routes #/machine to About and Spotlight’s This machine to System › Services', async () => {
    const openSection = vi.fn();
    window.openManagementSection = openSection;
    try {
      const { openRoute } = await import('../router.js');
      openRoute('#/machine');
      expect(openSection).toHaveBeenCalledWith('mgmt-pane-machine'); // SUBPANE_MAP: System › About

      const { initSpotlight, spotlightMatches, loadSpotlightPages } = await import('../components/spotlight.js');
      initSpotlight();
      await loadSpotlightPages(); // the matcher Start's search shares loads on first use
      spotlightMatches('This machine')[0].run(); // the top result, as Enter in Start's search runs it
      expect(openSection).toHaveBeenLastCalledWith('settings/system/services');
    } finally {
      delete window.openManagementSection;
    }
  });
});
