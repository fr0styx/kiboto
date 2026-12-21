// hs-3: this NAS joins its own remote access server. The join step (headscale-join.js), its place in
// the setup window, and the choice and the way back in Use from anywhere, with the API stubbed.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ withElevationPassword: (fn) => fn({}) }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async () => '<svg data-qr="1"></svg>') } }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as hj from '../components/headscale-join.js';
import * as hs from '../components/headscale-setup.js';

const NAME = 'home.duckdns.org';
const STOPS = ['share_links', 'family_portal', 'public_apps', 'invites', 'tsnet_https'];
const READY = {
  server: 'running',
  url: `https://${NAME}`,
  tailscale: 'container',
  kiboto_made: true,
  loopback: false,
  joined: false,
  own_profile: '',
  back: null,
  stops: STOPS.map((id, i) => ({ id, in_use: i === 0 })),
  command: '',
};
const JOINED = { ...READY, joined: true, stops: [], back: { id: 'a1b2', tailnet: 'example.ts.net', login_server: '' } };

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the join step’s words', () => {
  it('names each service that stops, and the way back', () => {
    const said = STOPS.map(hj.stopWords);
    expect(new Set(said).size).toBe(STOPS.length);
    expect(hj.stopWords('x')).toBe('x');
    expect(hj.backWords(null)).toBe('Go back to Tailscale');
    expect(hj.backWords({ login_server: 'https://hs.example.com' })).toBe('Go back to hs.example.com');
    expect(hj.joinStepName()).toBe('This NAS');
  });

  it('draws each state from what the server says', () => {
    const div = document.createElement('div');
    div.innerHTML = hj.joinHtml(null);
    expect(div.textContent).toContain('Start the server first');
    div.innerHTML = hj.joinHtml(READY);
    expect(div.querySelectorAll('[data-hsj-stop]').length).toBe(5);
    expect(div.querySelector('[data-hsj-stop="share_links"] .kb-tag')?.textContent).toBe('In use now');
    expect(div.querySelector('[data-hsj-stop="invites"] .kb-tag')).toBe(null);
    expect(div.textContent).toContain('going back takes one tap');
    expect(div.querySelector('[data-hsj="join"]')).not.toBe(null);
    div.innerHTML = hj.joinHtml({ ...READY, stops: [], tailscale: 'none' });
    expect(div.textContent).toContain('puts Tailscale on this NAS first');
    expect(div.querySelector('[data-hsj-stops]')).toBe(null);
    div.innerHTML = hj.joinHtml({ ...READY, kiboto_made: false });
    expect(div.textContent).toContain('NAT loopback');
    div.innerHTML = hj.joinHtml({
      ...READY,
      tailscale: 'host',
      command: `tailscale login --login-server=https://${NAME}`,
    });
    expect(div.querySelector('[data-hsj-command]')?.textContent).toContain(NAME);
    expect(div.querySelector('[data-hsj="join"]')).toBe(null);
    div.innerHTML = hj.joinHtml(JOINED);
    expect(div.textContent).toContain('own server’s private network');
    expect(div.querySelector('[data-hsj="back"]')?.textContent).toContain('Go back to Tailscale');
    div.innerHTML = hj.joinHtml({ ...JOINED, back: null });
    expect(div.querySelector('[data-hsj="back"]')).toBe(null);
  });

  it('lets only someone who may change settings switch', () => {
    expect(hj.mayChange(undefined)).toBe(true);
    expect(hj.mayChange({ scopes: ['system:config'] })).toBe(true);
    expect(hj.mayChange({ scopes: ['system:view'] })).toBe(false);
  });
});

describe('switching', () => {
  it('joins with the admin’s password when asked, and goes back', async () => {
    api.get.mockResolvedValue(READY);
    api.post.mockImplementation(async (url) => (url.endsWith('/join') ? JOINED : { ...READY, stops: [] }));
    const after = vi.fn();
    const dlg = await hj.openJoinDialog(after);
    expect(dlg.textContent).toContain('Tailscale share invites');
    /** @type {HTMLElement} */ (dlg.querySelector('[data-hsj="join"]')).click();
    await vi.waitFor(() => expect(after).toHaveBeenCalledWith(JOINED));
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/join', {}, { timeout: 90000 });
    expect(showToast).toHaveBeenCalledWith('This NAS is on its own server.', 'success');
    /** @type {HTMLElement} */ (dlg.querySelector('[data-hsj="back"]')).click();
    await vi.waitFor(() => expect(after).toHaveBeenCalledTimes(2));
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/back', {});
    expect(showToast).toHaveBeenLastCalledWith('This NAS is back on Tailscale.', 'success');
    /** @type {HTMLElement} */ (dlg.querySelector('[data-hsj-close]')).click();
    expect(document.getElementById('hs-join-dialog')).toBe(null);
  });

  it('says what went wrong and lets the button be pressed again', async () => {
    api.get.mockResolvedValue(READY);
    api.post.mockRejectedValue(new Error('Switching moves this NAS to another private network: do it from home.'));
    const dlg = await hj.openJoinDialog();
    const b = /** @type {HTMLElement} */ (dlg.querySelector('[data-hsj="join"]'));
    b.click();
    await vi.waitFor(() => expect(b.hasAttribute('disabled')).toBe(false));
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('do it from home'), 'error');
    api.post.mockRejectedValue(Object.assign(new Error('x'), { error: 'cancelled' }));
    b.click();
    await vi.waitFor(() => expect(b.hasAttribute('disabled')).toBe(false));
    expect(showToast).toHaveBeenCalledTimes(1);
  });

  it('says so when the state can’t be read', async () => {
    api.get.mockRejectedValue(new Error('offline'));
    const dlg = await hj.openJoinDialog();
    expect(dlg.textContent).toContain('Start the server first');
    expect(showToast).toHaveBeenCalledWith('offline', 'error');
  });
});

describe('Use from anywhere', () => {
  const formCard = () => {
    const card = document.createElement('div');
    card.innerHTML = `<form data-remote-form><fieldset><legend>How</legend>
      <label><input type="radio" name="remote-kind" value="tailscale" checked></label></fieldset>
      <button type="submit">Connect</button></form>`;
    document.body.append(card);
    return card;
  };
  const connectedCard = () => {
    const card = document.createElement('div');
    card.innerHTML = `<div class="away-how-text"><strong>Connected to your Headscale server</strong></div>
      <details class="away-change"><div class="remote-actions"><button data-remote="disconnect">Disconnect</button></div></details>`;
    document.body.append(card);
    return card;
  };

  it('offers this NAS’s own server in the form, and opens its window instead of connecting', async () => {
    api.get.mockResolvedValue(READY);
    const card = formCard();
    const plain = vi.fn((e) => e.preventDefault());
    card.querySelector('form')?.addEventListener('submit', plain);
    expect(await hj.decorateRemoteCard(card, { state: 'NeedsLogin' })).toBe(true);
    await hj.decorateRemoteCard(card, { state: 'NeedsLogin' });
    expect(card.querySelectorAll('[value="kiboto"]').length).toBe(1);
    const form = /** @type {HTMLFormElement} */ (card.querySelector('form'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(plain).toHaveBeenCalledTimes(1); // Tailscale chosen: the card's own submit
    /** @type {HTMLInputElement} */ (card.querySelector('[value="kiboto"]')).checked = true;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(plain).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(document.getElementById('hs-join-dialog')).not.toBe(null));
    // the card draws its form again: one listener, the new form's choice
    document.getElementById('hs-join-dialog')?.remove();
    const before = card.querySelector('form');
    card.innerHTML = before ? before.outerHTML.replace(/<label class="remote-choice">.*?<\/label>/s, '') : '';
    expect(card.querySelector('[value="kiboto"]')).toBe(null);
    await hj.decorateRemoteCard(card, { state: 'NeedsLogin' });
    /** @type {HTMLInputElement} */ (card.querySelector('[value="kiboto"]')).checked = true;
    card.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelectorAll('#hs-join-dialog').length).toBe(1));
  });

  it('adds nothing while the own server is off, or for someone who may only look', async () => {
    api.get.mockResolvedValue({ ...READY, server: 'off' });
    expect(await hj.decorateRemoteCard(formCard(), { state: 'NeedsLogin' })).toBe(false);
    api.get.mockRejectedValue(new Error('403'));
    expect(await hj.decorateRemoteCard(formCard(), { state: 'NeedsLogin' })).toBe(false);
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['system:view'] };
    expect(await hj.decorateRemoteCard(formCard(), { state: 'NeedsLogin' })).toBe(false);
    expect(await hj.decorateRemoteCard(null, {})).toBe(false);
  });

  it('on the own server: says so and offers the way back', async () => {
    api.get.mockResolvedValue(JOINED);
    api.post.mockResolvedValue({ ...READY, stops: [] });
    const card = connectedCard();
    const redraw = vi.fn();
    await hj.decorateRemoteCard(card, { state: 'Running', own: true }, redraw);
    expect(card.querySelector('strong')?.textContent).toBe('Connected to this NAS’s own server');
    const back = /** @type {HTMLElement} */ (card.querySelector('[data-hsj="back"]'));
    expect(back.textContent).toBe('Go back to Tailscale');
    await hj.decorateRemoteCard(card, { state: 'Running', own: true }, redraw);
    expect(card.querySelectorAll('[data-hsj="back"]').length).toBe(1);
    back.click();
    await vi.waitFor(() => expect(redraw).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/back', {});
    api.get.mockResolvedValue({ ...JOINED, back: null });
    const lone = connectedCard();
    await hj.decorateRemoteCard(lone, { state: 'Running', own: true });
    expect(lone.querySelector('[data-hsj]')).toBe(null);
  });

  it('on Tailscale: offers the switch to the own server', async () => {
    api.get.mockResolvedValue(READY);
    const card = connectedCard();
    await hj.decorateRemoteCard(card, { state: 'Running', own: false });
    const b = /** @type {HTMLElement} */ (card.querySelector('[data-hsj-open]'));
    expect(b.textContent).toContain('Switch to this NAS’s own server');
    b.click();
    await vi.waitFor(() => expect(document.getElementById('hs-join-dialog')?.textContent).toContain('Funnel'));
    expect(await hj.decorateRemoteCard(document.createElement('div'), { state: 'Stopped' })).toBe(false);
  });
});

describe('the setup window’s last step', () => {
  it('walks on from the router to this NAS and joins there', async () => {
    const server = { state: 'running', hostname: NAME, cert: {}, outside: true };
    api.get.mockImplementation(async (url) => {
      if (url === '/api/network/headscale') return server;
      if (url === '/api/network/ddns') return { hostname: NAME, token_set: true };
      if (url === '/api/network/headscale/port-test') return { result: null };
      if (url === '/api/network/headscale/join') return READY;
      throw new Error(url);
    });
    api.post.mockResolvedValue(JOINED);
    const dlg = await hs.openHeadscaleSetup();
    const next = async () => {
      const b = /** @type {HTMLElement} */ (dlg.querySelector('[data-hs="next"]'));
      b.click();
      await vi.waitFor(() => expect(b.isConnected).toBe(false));
    };
    await next();
    await next();
    expect(dlg.querySelectorAll('.kb-zvpn-steps li[aria-current]').length).toBe(4);
    await next();
    expect(dlg.querySelector('[aria-current="step"]')?.textContent).toContain('This NAS');
    expect(dlg.querySelector('[data-hs="next"]')).toBe(null);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-hsj="join"]')).click();
    await vi.waitFor(() => expect(dlg.querySelector('[data-hsj="back"]')).not.toBe(null));
    dlg.dispatchEvent(new Event('close'));
  });
});
