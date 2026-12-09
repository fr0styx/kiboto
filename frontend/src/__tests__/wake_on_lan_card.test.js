// Wake-on-LAN on the Power page: each wired port's switch and the address a wake app needs.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { renderWakeOnLanCard, wiredPorts, portState } from '../components/wake-on-lan-card.js';

const TOPO = {
  physical_interfaces: [
    { name: 'eth0', alias: 'Main', mac: 'aa:bb:cc:dd:ee:01', is_up: true },
    { name: 'eth1', alias: '', mac: 'aa:bb:cc:dd:ee:02', is_up: false },
    { name: 'docker0', mac: '02:42:00:00:00:00' },
  ],
};
const PORTS = { eth0: { wol_supported: true, wol_enabled: true }, eth1: { wol_supported: false, wol_enabled: false } };

function stubGet(canChange) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/network/capabilities') return { can_change: { wake_on_lan: canChange } };
    if (url === '/api/network/topology') return TOPO;
    const name = decodeURIComponent(String(url).split('/').pop());
    return PORTS[name];
  });
}

describe('Wake-on-LAN card', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('lists real ports only and says what each can do', () => {
    expect(wiredPorts(TOPO).map((p) => p.name)).toEqual(['eth0', 'eth1']);
    expect(portState({ wol_supported: true, wol_enabled: true })).toMatch(/magic packet/);
    expect(portState({ wol_supported: false })).toMatch(/can’t wake/);
  });

  it('shows each port with its switch and address, a card that cannot wake switched off for good', async () => {
    stubGet(true);
    const mount = document.createElement('section');
    mount.hidden = true;
    document.body.appendChild(mount);
    await renderWakeOnLanCard(mount);
    expect(mount.hidden).toBe(false);
    const eth0 = /** @type {HTMLInputElement} */ (mount.querySelector('input[data-port="eth0"]'));
    const eth1 = /** @type {HTMLInputElement} */ (mount.querySelector('input[data-port="eth1"]'));
    expect(eth0.checked).toBe(true);
    expect(eth0.disabled).toBe(false);
    expect(eth1.disabled).toBe(true);
    expect(mount.textContent).toContain('aa:bb:cc:dd:ee:01');
    expect(mount.textContent).toContain('Main (eth0)');
    expect(mount.querySelector('input[data-port="docker0"]')).toBeNull();
  });

  it('turns a port off through the same route as Network, and puts the switch back if that fails', async () => {
    stubGet(true);
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('No: the card refused'));
    const mount = document.createElement('section');
    document.body.appendChild(mount);
    await renderWakeOnLanCard(mount);
    const eth0 = /** @type {HTMLInputElement} */ (mount.querySelector('input[data-port="eth0"]'));
    eth0.checked = false;
    eth0.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(mount.querySelector('#wolc-error').hidden).toBe(false));
    expect(post).toHaveBeenCalledWith('/api/network/port/eth0', { wol_enabled: false });
    expect(eth0.checked).toBe(true);
    expect(mount.querySelector('#wolc-error').textContent).toContain('refused');
  });

  it('read-only where the host decides', async () => {
    stubGet(false);
    const mount = document.createElement('section');
    document.body.appendChild(mount);
    await renderWakeOnLanCard(mount);
    expect(mount.querySelector('input[data-port="eth0"]').disabled).toBe(true);
    expect(mount.textContent).toMatch(/its own system decides/);
  });

  it('is on the Network page by the ports (setui-b: it was on Power) and drawn when Network opens', () => {
    const html = readFileSync(resolve(__dirname, '..', 'windows/management-window.html'), 'utf8');
    const net = readFileSync(resolve(__dirname, '..', 'components/management/network.js'), 'utf8');
    const card = html.indexOf(
      '<section id="wake-on-lan-card" class="sec-advisor-card fw-card" data-admin-only hidden>'
    );
    expect(card).toBeGreaterThan(html.indexOf('id="net-port-rows"'));
    expect(card).toBeLessThan(html.indexOf('id="mgmt-sec-away"'));
    expect(html.split('id="wake-on-lan-card"').length).toBe(2); // one place
    expect(net).toContain("import('../wake-on-lan-card.js').then((m) => m.renderWakeOnLanCard())");
  });
});
