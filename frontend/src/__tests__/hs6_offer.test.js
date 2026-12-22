// hs-6: the own remote access server's names and its home network and home internet switches for
// administrators, on its card in Away from home once this NAS is on the server's network. The block of
// headscale-offer.js, its place on the card, and turning a switch, with the API stubbed.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import * as ho from '../components/headscale-offer.js';
import * as hs from '../components/headscale-setup.js';

const NET = '192.0.2.0/24';
const JOINED = {
  server: 'running',
  joined: true,
  domain: 'den.internal',
  nas_name: 'kiboto.den.internal',
  names: ['dens-tablet.den.internal', 'sams-phone.den.internal'],
  more: 0,
  home: { state: 'off', routes: [] },
  exit_node: { state: 'off' },
  offered: [NET],
  error: '',
};

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

const draw = (st) => {
  const div = document.createElement('div');
  div.innerHTML = ho.offerHtml(st);
  return div;
};

describe('the names and the two switches', () => {
  it('show nothing until the server runs and this NAS is on its network', () => {
    expect(ho.offerHtml(null)).toBe('');
    expect(ho.offerHtml({ ...JOINED, server: 'stopped' })).toBe('');
    expect(ho.offerHtml({ ...JOINED, joined: false })).toBe('');
  });

  it('list the names on the network, the NAS first, and count the rest', () => {
    const div = draw({ ...JOINED, more: 3 });
    const names = [...div.querySelectorAll('[data-hso-names] code')].map((c) => c.textContent);
    expect(names).toEqual(['kiboto.den.internal', 'dens-tablet.den.internal', 'sams-phone.den.internal']);
    expect(div.textContent).toContain('More devices: 3');
    expect(draw({ ...JOINED, nas_name: '', names: [] }).querySelector('[data-hso-names]')).toBe(null);
  });

  it('say what each does and that only administrators can use it', () => {
    const div = draw(JOINED);
    const home = div.querySelector('[data-hso-row="home"]');
    const exit = div.querySelector('[data-hso-row="exit"]');
    expect(home?.textContent).toContain('Your home network, for administrators');
    expect(home?.textContent).toContain('Adults, kids and guests can’t.');
    expect(home?.textContent).toContain(`Networks: ${NET}`); // what turning it on would offer
    expect(exit?.textContent).toContain('Your home internet, for administrators');
    expect(exit?.textContent).toContain('Nobody else can.');
    const box = /** @type {HTMLInputElement} */ (div.querySelector('[data-hso="home"]'));
    expect(box.getAttribute('role')).toBe('switch') && expect(box.checked).toBe(false);
    expect(box.getAttribute('aria-labelledby')).toBe('hso-home-t');
    expect(div.querySelector('[data-hso-row="home"] .kb-tag')?.textContent).toBe('Off');
  });

  it('show each state in words and colour', () => {
    const div = draw({ ...JOINED, home: { state: 'on', routes: [NET] }, exit_node: { state: 'waiting' } });
    expect(div.querySelector('[data-hso-row="home"] .kb-tag--ok')?.textContent).toBe('On');
    expect(div.querySelector('[data-hso-row="exit"] .kb-tag--warn')?.textContent).toBe(
      'Waiting for this NAS and the server'
    );
    expect(/** @type {HTMLInputElement} */ (div.querySelector('[data-hso="exit"]')).checked).toBe(true);
    expect(ho.stateWords('odd')).toBe('Off');
  });

  it('cannot offer a home network the NAS does not have, and says why', () => {
    const div = draw({ ...JOINED, offered: [] });
    const box = /** @type {HTMLInputElement} */ (div.querySelector('[data-hso="home"]'));
    expect(box.disabled).toBe(true);
    expect(box.title).toBe('Kiboto found no home network on this NAS.');
    expect(div.querySelector('[data-hso-row="home"]')?.textContent).not.toContain('Networks:');
  });
});

describe('on the card', () => {
  it('draws the block once the NAS is on the network, and turns a switch', async () => {
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    api.get.mockImplementation(async (url) =>
      url.endsWith('/offer') ? JOINED : { state: 'running', hostname: 'home.duckdns.org' }
    );
    const card = await hs.loadOwnServerCard();
    expect(api.get).toHaveBeenCalledWith('/api/network/headscale/offer');
    const box = /** @type {HTMLInputElement} */ (card?.querySelector('[data-hso="home"]'));
    expect(box).toBeTruthy();
    api.post.mockResolvedValue({ ...JOINED, home: { state: 'on', routes: [NET] } });
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(card?.querySelector('[data-hso-row="home"] .kb-tag--ok')).toBeTruthy());
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/offer', { home_network: true }, { timeout: 60000 });
  });

  it('says why a switch did not change and puts it back', async () => {
    const mount = document.createElement('div');
    document.body.append(mount);
    api.get.mockResolvedValue({ ...JOINED, exit_node: { state: 'on' } });
    await ho.drawOffer(mount);
    await ho.drawOffer(mount); // drawn again: still one listener
    api.post.mockRejectedValue(new Error('Tailscale on this NAS did not take the change.'));
    const box = /** @type {HTMLInputElement} */ (mount.querySelector('[data-hso="exit"]'));
    box.checked = false;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-hso-error]')?.hasAttribute('hidden')).toBe(false));
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/offer', { exit_node: false }, { timeout: 60000 });
    expect(mount.querySelector('[data-hso-error]')?.textContent).toBe('Tailscale on this NAS did not take the change.');
    expect(box.checked).toBe(true) && expect(box.disabled).toBe(false);
  });

  it('shows no block while the server is off or cannot say', async () => {
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    api.get.mockResolvedValue({ state: 'off' });
    const card = await hs.loadOwnServerCard();
    expect(api.get).not.toHaveBeenCalledWith('/api/network/headscale/offer');
    expect(card?.querySelector('[data-hso-block]')).toBe(null);
    api.get.mockImplementation(async (url) => {
      if (url.endsWith('/offer')) throw new Error('down');
      return { state: 'running' };
    });
    expect(await ho.loadOffer()).toBe(null);
    await hs.loadOwnServerCard();
    expect(document.querySelector('[data-hso-block]')).toBe(null);
  });
});
