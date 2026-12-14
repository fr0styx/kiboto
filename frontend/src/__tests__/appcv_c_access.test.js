/**
 * appcv-c: App Center → Settings, the AppsSettings board's access settings. Who may install
 * (administrators and app managers, or adults too), who a new app opens for, where new apps can be
 * reached from and Kiboto's sign-in in front of new apps: each saved to the server, only an
 * administrator's to change. In My apps an adult installs a plain catalog app themself while the
 * household lets adults install, and still asks for the rest.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn() }));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const aset = await import('../components/apps-settings.js');
const ask = await import('../components/my-apps-ask.js');

let gets = {};

beforeEach(() => {
  gets = {};
  vi.spyOn(api, 'get').mockImplementation(async (url) => gets[String(url)] ?? []);
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'put').mockResolvedValue({});
  ask._resetAskForTesting();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

const settingsPage = () => {
  document.body.innerHTML = `<div id="w"><div id="aps-settings">${String(aset.settingsHtml())}</div></div>`;
  const w = /** @type {HTMLElement} */ (document.getElementById('w'));
  aset.bindAppsSettings(w, {
    onBack() {},
    onDetails() {},
    onView() {},
    restore() {},
    prune() {},
    stacks() {},
  });
  return w;
};
const sel = (w, id) => /** @type {HTMLSelectElement} */ (w.querySelector(id));
const options = (w, id) => [...sel(w, id).options].map((o) => o.value);
const render = (w, admin) =>
  aset.renderAppsSettings(w, { details: false, view: 'table', manage: true, admin, names: [], reloadCatalog() {} });

describe('the four access settings of the AppsSettings board', () => {
  it('draws each with the safest choice first and fills them from the server', async () => {
    gets['/api/docker/app-center/settings'] = {
      registries: [],
      install_by: 'adults',
      new_open: 'everyone',
      new_reach: 'private',
      new_sign_in: false,
    };
    gets['/api/security/firewall'] = { possible: true, enabled: true, outside: { apps: false } };
    const w = settingsPage();
    expect(options(w, '#aps-set-install')).toEqual(['admins', 'adults']);
    expect(options(w, '#aps-set-new-open')).toEqual(['admins', 'everyone']);
    expect(options(w, '#aps-set-new-reach')).toEqual(['home', 'private']);
    expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-set-sign-in')).checked).toBe(true);
    await render(w, true);
    expect(sel(w, '#aps-set-install').value).toBe('adults');
    expect(sel(w, '#aps-set-new-open').value).toBe('everyone');
    expect(sel(w, '#aps-set-new-reach').value).toBe('private');
    expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-set-sign-in')).checked).toBe(false);
    expect(/** @type {HTMLElement} */ (w.querySelector('#aps-set-sign-in-fw')).hidden).toBe(true);
    expect(sel(w, '#aps-set-install').disabled).toBe(false);
  });

  it('says the sign-in needs the firewall while it is off', async () => {
    gets['/api/docker/app-center/settings'] = { registries: [] };
    gets['/api/security/firewall'] = { possible: true, enabled: false, outside: {} };
    const w = settingsPage();
    await render(w, true);
    expect(/** @type {HTMLElement} */ (w.querySelector('#aps-set-sign-in-fw')).hidden).toBe(false);
  });

  it('saves each one as it changes, and puts a refused choice back', async () => {
    gets['/api/docker/app-center/settings'] = { registries: [], install_by: 'admins', new_reach: 'home' };
    const w = settingsPage();
    await render(w, true);
    const pick = (id, value) => {
      const s = sel(w, id);
      s.value = value;
      s.dispatchEvent(new Event('change', { bubbles: true }));
    };
    pick('#aps-set-install', 'adults');
    pick('#aps-set-new-open', 'everyone');
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('#aps-set-sign-in'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledTimes(3));
    const sent = vi.mocked(api.put).mock.calls.map((c) => c[1]);
    expect(sent).toEqual([{ install_by: 'adults' }, { new_open: 'everyone' }, { new_sign_in: false }]);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('Only administrators change who installs apps.'));
    pick('#aps-set-new-reach', 'private');
    await vi.waitFor(() => expect(sel(w, '#aps-set-new-reach').value).toBe('home'));
    expect(toast.showToast).toHaveBeenCalledWith('Only administrators change who installs apps.', 'error');
  });

  it('is shown to an app manager but only an administrator changes it', async () => {
    gets['/api/docker/app-center/settings'] = { registries: [] };
    const w = settingsPage();
    await render(w, false);
    for (const id of ['#aps-set-install', '#aps-set-new-open', '#aps-set-new-reach', '#aps-set-sign-in']) {
      const el = /** @type {HTMLInputElement} */ (w.querySelector(id));
      expect(el.disabled).toBe(true);
      expect(el.title).toBe('Only administrators can change this.');
    }
  });
});

describe('My apps: an adult installs a plain app themself', () => {
  const apps = [
    { id: 'jellyfin', name: 'Jellyfin', description: 'Films', self_install: true },
    { id: 'minidlna', name: 'MiniDLNA', description: 'TV', self_install: false },
  ];

  it('offers Install for plain apps and Ask for the rest', () => {
    const el = document.createElement('div');
    el.innerHTML = String(ask.pickListHtml(apps, '', [], { ask: true, install: true }));
    expect(el.querySelector('[data-ma-install="jellyfin"]')).not.toBeNull();
    expect(el.querySelector('[data-ma-ask="minidlna"]')).not.toBeNull();
    el.innerHTML = String(ask.pickListHtml(apps, '', [], { ask: false, install: true }));
    expect(el.textContent).not.toContain('MiniDLNA'); // can neither install nor ask: not listed
    el.innerHTML = String(ask.pickListHtml(apps, '', [], { ask: true, install: false }));
    expect(el.querySelector('[data-ma-install]')).toBeNull();
    el.innerHTML = String(ask.askSectionHtml([], true));
    expect(el.textContent).toContain('Install one from Kiboto’s catalog.');
    expect(el.querySelector('[data-ma-ask-open]')?.textContent).toBe('Find an app');
  });

  it('starts the install, and says why when the server refuses', async () => {
    gets['/api/apps/requests/mine'] = { can_ask: true, can_install: true, requests: [] };
    gets['/api/apps/requests/catalog'] = { apps };
    const body = document.createElement('div');
    document.body.append(body);
    expect(await ask.renderAskSection(body)).toBe(true);
    /** @type {HTMLElement} */ (body.querySelector('[data-ma-ask-open]')).click();
    await vi.waitFor(() => expect(body.querySelector('[data-ma-install="jellyfin"]')).not.toBeNull());
    vi.mocked(api.post).mockRejectedValueOnce(Object.assign(new Error('x'), { error: 'app_install_there' }));
    /** @type {HTMLElement} */ (body.querySelector('[data-ma-install="jellyfin"]')).click();
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenCalledWith('This app is installed already.', 'error'));
    /** @type {HTMLElement} */ (body.querySelector('[data-ma-install="jellyfin"]')).click();
    await vi.waitFor(() => expect(body.textContent).toContain('Installing Jellyfin…'));
    expect(api.post).toHaveBeenLastCalledWith('/api/apps/install', { app_id: 'jellyfin' });
    expect(toast.showToast).toHaveBeenLastCalledWith('Installing Jellyfin. It shows here when it is ready.', 'success');
  });

  it('draws nothing for someone who may neither ask nor install', async () => {
    gets['/api/apps/requests/mine'] = { can_ask: false, can_install: false, requests: [] };
    expect(await ask.renderAskSection(document.createElement('div'))).toBe(false);
  });
});
