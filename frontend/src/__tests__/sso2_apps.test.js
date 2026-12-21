// Sign-in to apps with Kiboto (sso-2): the administrators' list of apps (add by hand, New secret,
// Disconnect) and My account's apps and e-mail confirmation.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
}));
vi.mock('../utils.js', async (orig) => ({
  .../** @type {object} */ (await orig()),
  copyText: vi.fn(() => Promise.resolve()),
}));

import { api } from '../api.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';
import { copyText } from '../utils.js';
import {
  addFormHtml,
  clientsHtml,
  installMySsoApps,
  madeHtml,
  myAppsHtml,
  renderClients,
} from '../components/sso-apps.js';

const flush = () => new Promise((r) => setTimeout(r, 0));

const CLIENT = {
  client_id: 'kiboto-mealie-a1b2c3',
  name: 'Mealie',
  app: 'mealie',
  public: false,
  issuer: 'https://den.local:8443/sso',
  redirect_uris: ['https://mealie.local/login'],
};

function routes(map) {
  api.get.mockImplementation((url) => {
    const v = map[url];
    return v instanceof Error ? Promise.reject(v) : Promise.resolve(v);
  });
}

describe('apps that sign in with Kiboto (administrators)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="slot"></div>';
  });

  it('lists apps, and a public app has no New secret', () => {
    const box = document.createElement('div');
    box.innerHTML = clientsHtml(
      [CLIENT, { ...CLIENT, client_id: 'kiboto-phone-000000', name: 'Phone', public: true }],
      []
    );
    const rows = box.querySelectorAll('[data-client]');
    expect(rows.length).toBe(2);
    expect(rows[0].querySelector('[data-ssoa="rekey"]')).not.toBeNull();
    expect(rows[1].querySelector('[data-ssoa="rekey"]')).toBeNull();
    expect(rows[1].textContent).toContain('No secret (PKCE)');
  });

  it('says when there is none', () => {
    const box = document.createElement('div');
    box.innerHTML = clientsHtml([], []);
    expect(box.textContent).toContain('No app signs in with Kiboto yet.');
  });

  it('offers the installed apps, else a text field', () => {
    const box = document.createElement('div');
    box.innerHTML = addFormHtml(['immich', 'mealie']);
    expect([...box.querySelectorAll('select[name="app"] option')].map((o) => o.textContent)).toEqual([
      'immich',
      'mealie',
    ]);
    box.innerHTML = addFormHtml([]);
    expect(box.querySelector('input[name="app"]')).not.toBeNull();
  });

  it('shows the secret once, escaped, and copies it', async () => {
    const box = document.createElement('div');
    box.innerHTML = madeHtml({ ...CLIENT, name: '<b>x</b>' }, 'S3cr3t-value');
    expect(box.querySelector('b')).toBeNull();
    expect(box.querySelector('[data-ssoa="secret"]').textContent).toBe('S3cr3t-value');
    box.innerHTML = madeHtml(CLIENT, '');
    expect(box.querySelector('[data-ssoa="secret"]')).toBeNull();
  });

  it('adds an app by hand and shows what to copy', async () => {
    routes({ '/api/sso-provider/clients': { clients: [] }, '/api/apps/mine': { apps: [{ name: 'mealie' }] } });
    api.post.mockResolvedValue({ client: CLIENT, secret: 'S3cr3t-value' });
    const slot = document.getElementById('slot');
    expect(await renderClients(slot)).toBe(true);
    const open = slot.querySelector('[data-ssoa="open-add"]');
    open.dispatchEvent(new Event('click'));
    const form = /** @type {HTMLFormElement} */ (slot.querySelector('[data-ssoa="add-form"]'));
    expect(form.hidden).toBe(false);
    expect(open.getAttribute('aria-expanded')).toBe('true');
    /** @type {HTMLInputElement} */ (form.querySelector('[name="name"]')).value = 'Mealie';
    /** @type {HTMLTextAreaElement} */ (form.querySelector('[name="redirect_uris"]')).value =
      'https://mealie.local/login\n https://mealie.example/login ';
    /** @type {HTMLInputElement} */ (form.querySelector('[name="refresh"]')).checked = true;
    form.dispatchEvent(new Event('submit'));
    await flush();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/clients', {
      name: 'Mealie',
      app: 'mealie',
      redirect_uris: ['https://mealie.local/login', 'https://mealie.example/login'],
      post_logout_uris: [],
      public: false,
      placeholder_email: false,
      refresh: true,
    });
    expect(slot.querySelector('[data-ssoa="secret"]').textContent).toBe('S3cr3t-value');
    slot.querySelector('[data-ssoa="copy"]').dispatchEvent(new Event('click'));
    expect(copyText).toHaveBeenCalledWith('S3cr3t-value');
  });

  it('says why an app was not added', async () => {
    routes({ '/api/sso-provider/clients': { clients: [] }, '/api/apps/mine': new Error('no') });
    api.post.mockRejectedValue(new Error('bad address'));
    const slot = document.getElementById('slot');
    await renderClients(slot);
    slot.querySelector('[data-ssoa="add-form"]').dispatchEvent(new Event('submit'));
    await flush();
    expect(showToast).toHaveBeenCalledWith('The app was not added: bad address', 'error');
  });

  it('asks before New secret and Disconnect', async () => {
    routes({ '/api/sso-provider/clients': { clients: [CLIENT] }, '/api/apps/mine': { apps: [] } });
    api.post.mockResolvedValue({ client: CLIENT, secret: 'N3w' });
    api.delete.mockResolvedValue({ ok: true });
    const slot = document.getElementById('slot');
    await renderClients(slot);
    slot.querySelector('[data-ssoa="rekey"]').dispatchEvent(new Event('click'));
    await flush();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/clients/kiboto-mealie-a1b2c3/secret', {});
    expect(slot.querySelector('[data-ssoa="secret"]').textContent).toBe('N3w');
    slot.querySelector('[data-ssoa="remove"]').dispatchEvent(new Event('click'));
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/sso-provider/clients/kiboto-mealie-a1b2c3');
  });

  it('shows errors of New secret and Disconnect', async () => {
    routes({ '/api/sso-provider/clients': { clients: [CLIENT] }, '/api/apps/mine': { apps: [] } });
    api.post.mockRejectedValue(new Error('gone'));
    api.delete.mockRejectedValue(new Error('gone too'));
    const slot = document.getElementById('slot');
    await renderClients(slot);
    slot.querySelector('[data-ssoa="rekey"]').dispatchEvent(new Event('click'));
    slot.querySelector('[data-ssoa="remove"]').dispatchEvent(new Event('click'));
    await flush();
    expect(showToast).toHaveBeenCalledWith('gone', 'error');
    expect(showToast).toHaveBeenCalledWith('gone too', 'error');
  });

  it('stays empty when the list cannot be read', async () => {
    routes({ '/api/sso-provider/clients': new Error('403') });
    const slot = document.getElementById('slot');
    expect(await renderClients(slot)).toBe(false);
    expect(await renderClients(null)).toBe(false);
  });
});

describe('My account: apps signed in to with Kiboto', () => {
  const ME = {
    enabled: true,
    apps: [{ client_id: CLIENT.client_id, name: 'Mealie', last_at: 1_800_000_000, kept: true }],
    email: { address: 'sam@example.com', told: false, pending: false, can_send: true },
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<section id="acc-g-security"></section>';
  });

  it('draws nothing while the provider is off', async () => {
    routes({ '/api/sso-provider/me': { enabled: false, apps: [], email: {} } });
    expect(await installMySsoApps()).toBe(false);
    expect(document.getElementById('account-ssoa-mount')).toBeNull();
    routes({ '/api/sso-provider/me': new Error('401') });
    expect(await installMySsoApps()).toBe(false);
  });

  it('says what apps are told of the e-mail', () => {
    const box = document.createElement('div');
    box.innerHTML = myAppsHtml({ ...ME, email: { address: '' } });
    expect(box.textContent).toContain('your account has none');
    box.innerHTML = myAppsHtml({ ...ME, email: { address: 'sam@example.com', told: true } });
    expect(box.textContent).toContain('Apps may be told sam@example.com.');
    box.innerHTML = myAppsHtml({ ...ME, email: { address: 'sam@example.com', can_send: false } });
    expect(box.textContent).toContain('an administrator can confirm');
    box.innerHTML = myAppsHtml({ ...ME, apps: [] });
    expect(box.textContent).toContain('You have not signed in to an app with Kiboto yet.');
  });

  it('lists the apps and signs out of one after asking', async () => {
    routes({ '/api/sso-provider/me': ME });
    api.delete.mockResolvedValue({ ok: true });
    expect(await installMySsoApps()).toBe(true);
    const mount = document.getElementById('account-ssoa-mount');
    expect(mount.textContent).toContain('Mealie');
    mount.querySelector('[data-ssoa="signout"]').dispatchEvent(new Event('click'));
    await flush();
    expect(showConfirmToast).toHaveBeenCalled();
    expect(api.delete).toHaveBeenCalledWith('/api/sso-provider/me/apps/kiboto-mealie-a1b2c3');
  });

  it('sends a code and confirms the address', async () => {
    routes({ '/api/sso-provider/me': ME });
    api.post.mockResolvedValue({ ok: true });
    await installMySsoApps();
    let mount = document.getElementById('account-ssoa-mount');
    routes({ '/api/sso-provider/me': { ...ME, email: { ...ME.email, pending: true } } });
    mount.querySelector('[data-ssoa="send"]').dispatchEvent(new Event('click'));
    await flush();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/me/email/send', {});
    expect(showToast).toHaveBeenCalledWith('A code is on its way to your e-mail.', 'success');
    mount = document.getElementById('account-ssoa-mount');
    const form = mount.querySelector('[data-ssoa="code-form"]');
    expect(mount.querySelector('[data-ssoa="send"]').textContent).toContain('Send a new code');
    /** @type {HTMLInputElement} */ (form.querySelector('[name="code"]')).value = ' 123456 ';
    form.dispatchEvent(new Event('submit'));
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/me/email/confirm', { code: '123456' });
    api.post.mockRejectedValue(new Error('code_wrong'));
    form.dispatchEvent(new Event('submit'));
    await flush();
    expect(showToast).toHaveBeenCalledWith('That code did not work.', 'error');
  });

  it('shows a send or sign-out error', async () => {
    routes({ '/api/sso-provider/me': ME });
    api.post.mockRejectedValue(new Error('slow down'));
    api.delete.mockRejectedValue(new Error('nope'));
    await installMySsoApps();
    const mount = document.getElementById('account-ssoa-mount');
    mount.querySelector('[data-ssoa="send"]').dispatchEvent(new Event('click'));
    mount.querySelector('[data-ssoa="signout"]').dispatchEvent(new Event('click'));
    await flush();
    expect(showToast).toHaveBeenCalledWith('slow down', 'error');
    expect(showToast).toHaveBeenCalledWith('nope', 'error');
  });
});
