// Sign-in to apps with Kiboto (sso-1): the administrators' card in Settings and the hop back to
// the app after Kiboto's own sign-in.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn() },
  auth: { hasToken: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));

import { api, auth } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { cardHtml, renderSsoProviderCard } from '../components/sso-provider-card.js';
import { initSsoReturn, resumeUrl } from '../sso-return.js';

const ON = {
  enabled: true,
  skip_adults: false,
  issuer: '',
  available: { tailnet: 'https://den.tail1.ts.net/sso', local: 'https://den.local:8443/sso' },
  issuer_now: 'https://den.tail1.ts.net/sso',
  keys: [
    { kid: 'abcdefghijklmnop', use_from: 1_800_000_000, state: 'signing' },
    { kid: 'qrstuvwxyz012345', use_from: 1_800_600_000, state: 'next' },
  ],
  apps: 0,
};

function pane() {
  document.body.innerHTML = '<div><div id="sec-sso-card"></div></div>';
}

describe('Sign in to apps with Kiboto: the card', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    pane();
  });

  it('shows only the switch while off', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml({ ...ON, enabled: false, keys: [] });
    expect(box.querySelector('[data-ssop="enabled"]')).not.toBeNull();
    expect(box.querySelector('[data-ssop="skip"]')).toBeNull();
    expect(box.querySelector('[data-ssop="rotate"]')).toBeNull();
  });

  it('lists the addresses, the keys and their states while on', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml(ON);
    const opts = [...box.querySelectorAll('[data-ssop="issuer"] option')].map((o) => o.getAttribute('value'));
    expect(opts).toEqual(['', ON.available.tailnet, ON.available.local]);
    expect(box.textContent).toContain('Automatic: https://den.tail1.ts.net/sso');
    expect(box.textContent).toContain('signs now');
    expect(box.textContent).toContain('published, signs soon');
    expect(box.textContent).toContain('abcdefghijkl');
  });

  it('says when there is no HTTPS address', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml({ ...ON, available: {} });
    expect(box.querySelector('[data-ssop="issuer"]')).toBeNull();
    expect(box.textContent).toContain('Turn on HTTPS');
  });

  it('escapes what comes from the server', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml({ ...ON, available: { local: 'https://x/"><img src=x onerror=alert(1)>' } });
    expect(box.querySelector('img')).toBeNull();
  });

  it('mounts before the company sign-in and saves each switch', async () => {
    api.get.mockResolvedValue(ON);
    api.put.mockResolvedValue({ ...ON, skip_adults: true });
    expect(await renderSsoProviderCard()).toBe(true);
    const mount = document.getElementById('sso-provider-card');
    expect(mount.nextElementSibling.id).toBe('sec-sso-card');
    const skip = /** @type {HTMLInputElement} */ (mount.querySelector('[data-ssop="skip"]'));
    skip.checked = true;
    skip.dispatchEvent(new Event('change'));
    await Promise.resolve();
    expect(api.put).toHaveBeenCalledWith('/api/sso-provider', { skip_adults: true });
    const issuer = /** @type {HTMLSelectElement} */ (mount.querySelector('[data-ssop="issuer"]'));
    issuer.value = ON.available.local;
    issuer.dispatchEvent(new Event('change'));
    expect(api.put).toHaveBeenCalledWith('/api/sso-provider', { issuer: ON.available.local });
    const on = /** @type {HTMLInputElement} */ (mount.querySelector('[data-ssop="enabled"]'));
    on.checked = false;
    on.dispatchEvent(new Event('change'));
    expect(api.put).toHaveBeenCalledWith('/api/sso-provider', { enabled: false });
  });

  it('asks before rotating the key', async () => {
    api.get.mockResolvedValue(ON);
    api.post.mockResolvedValue(ON);
    await renderSsoProviderCard();
    document.querySelector('[data-ssop="rotate"]').dispatchEvent(new Event('click'));
    expect(showDangerConfirm).toHaveBeenCalled();
    await Promise.resolve();
    await Promise.resolve();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/keys/rotate', {});
    expect(showToast).toHaveBeenCalledWith('A new signing key is in use.', 'success');
  });

  it('shows the error and draws again when saving fails', async () => {
    api.get.mockResolvedValue(ON);
    api.put.mockRejectedValue(new Error('bad_issuer'));
    await renderSsoProviderCard();
    const on = /** @type {HTMLInputElement} */ (document.querySelector('[data-ssop="enabled"]'));
    on.dispatchEvent(new Event('change'));
    await new Promise((r) => setTimeout(r, 0));
    expect(showToast).toHaveBeenCalledWith('Not saved: bad_issuer', 'error');
  });

  it('stays empty for people who may not see it', async () => {
    api.get.mockRejectedValue(new Error('403'));
    expect(await renderSsoProviderCard()).toBe(false);
    expect(document.getElementById('sso-provider-card').children.length).toBe(0);
    document.body.innerHTML = '';
    expect(await renderSsoProviderCard()).toBe(false);
  });
});

describe('back to the app after signing in to Kiboto', () => {
  const T = 'aB3_dE5-fG7hI9jK1lM3nO5pQ7';

  function fakeWin(search) {
    return {
      location: { search, pathname: '/', hash: '', replace: vi.fn() },
      history: { replaceState: vi.fn() },
    };
  }

  beforeEach(() => vi.clearAllMocks());

  it('goes straight on when already signed in', () => {
    auth.hasToken.mockReturnValue(true);
    const win = fakeWin(`?sso_return=${T}`);
    const bus = { on: vi.fn() };
    expect(initSsoReturn(win, bus)).toBe(true);
    expect(win.history.replaceState).toHaveBeenCalledWith(null, '', '/');
    expect(win.location.replace).toHaveBeenCalledWith(resumeUrl(T));
    expect(bus.on).not.toHaveBeenCalled();
  });

  it('waits for a real sign-in when asked to, or when signed out', () => {
    auth.hasToken.mockReturnValue(true);
    for (const search of [`?sso_return=${T}&signin=1`, `?sso_return=${T}`]) {
      const win = fakeWin(search);
      const handlers = [];
      const bus = { on: vi.fn((ev, fn) => handlers.push([ev, fn])) };
      if (!search.includes('signin')) auth.hasToken.mockReturnValue(false);
      initSsoReturn(win, bus);
      expect(win.location.replace).not.toHaveBeenCalled();
      expect(handlers[0][0]).toBe('auth:login');
      handlers[0][1]();
      expect(win.location.replace).toHaveBeenCalledWith(`/sso/authorize/resume?ticket=${T}`);
    }
  });

  it('ignores anything that is not a ticket', () => {
    for (const bad of ['', 'short', 'a/b' + 'x'.repeat(30), 'x'.repeat(200)]) {
      const win = fakeWin(`?sso_return=${encodeURIComponent(bad)}`);
      expect(initSsoReturn(win, { on: vi.fn() })).toBe(false);
      expect(win.location.replace).not.toHaveBeenCalled();
    }
  });
});
