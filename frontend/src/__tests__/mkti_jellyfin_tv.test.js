// mkt-i: Jellyfin on the TV. Video settings › Household › TV (adults): install, connect with a Jellyfin
// administrator's one-time sign-in, sync now, Kiboto's sign-in when the SSO plugin is there, disconnect,
// the kids' switches; My account › TV: "Use on the TV" (off by default, adults), the TV password, and the
// TV apps with this Kiboto address.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const deploy = vi.fn(async () => {});
vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: deploy }));

const tvMod = await import('../components/videos/videos-tv.js');
const myTv = await import('../components/my-tv.js');
const help = await import('../components/tv-help.js');
const settings = await import('../components/videos/videos-settings.js');

const TV = {
  installed: true,
  running: true,
  connected: true,
  version: '10.11.0',
  address: 'http://192.0.2.10:8096',
  web_port: 8096,
  sso_plugin: false,
  signin: false,
  problem: '',
  admin: true,
  people: [
    { username: 'alex', display_name: 'Alex', kid: false, on: true, linked: true },
    { username: 'ana', display_name: 'Ana <3', kid: true, on: false, linked: false },
  ],
};

const flush = () => new Promise((r) => setTimeout(r, 0));

function mountCard(tv, http) {
  const body = document.createElement('div');
  body.innerHTML = `<section data-vset-sec="tv"><div class="vset-body" data-vset-body="tv">${tvMod.tvHtml(tv)}</div></section>`;
  document.body.append(body);
  const bound = tvMod.bindTv({ body, http });
  return { body, bound };
}

afterEach(() => {
  document.body.innerHTML = '';
  deploy.mockClear();
});

describe('Video settings › TV', () => {
  it('says what Jellyfin is now, for an administrator and for another adult', () => {
    expect(tvMod.stateText({ installed: false })).toContain('not installed');
    expect(tvMod.stateText({ installed: true, running: false })).toContain('stopped');
    expect(tvMod.stateText({ installed: true, running: true, connected: false, admin: true })).toContain(
      'password is used once and not kept'
    );
    expect(tvMod.stateText({ installed: true, running: true, connected: false })).toContain('An administrator');
    expect(tvMod.stateText(TV)).toBe('Connected to Jellyfin 10.11.0.');
    expect(tvMod.stateText({ ...TV, version: '' })).toBe('Connected to Jellyfin.');
  });

  it('draws the people: a switch for a kid, a state for an adult, names as text', () => {
    const { body } = mountCard(TV, {});
    const kid = body.querySelector('[data-jtv-kid="ana"]');
    expect(kid?.getAttribute('aria-label')).toBe('Ana <3: use Jellyfin on the TV');
    expect(body.querySelector('.jtv-people')?.textContent).toContain('On the TV');
    expect(body.innerHTML).not.toContain('<3:'); // escaped
    expect(body.querySelector('[data-jtv="sync"]')).not.toBeNull();
    expect(body.textContent).toContain('needs Jellyfin’s SSO plugin');
    expect(body.querySelector('[data-jtv="signin"]')).toBeNull();
  });

  it('installs from the catalog when it is not there, and opens App Center when it is stopped', async () => {
    const { body } = mountCard({ ...TV, installed: false, connected: false, people: [] }, {});
    expect(body.querySelector('[data-jtv-help]')).toBeNull();
    /** @type {HTMLElement} */ (body.querySelector('[data-jtv="install"]')).click();
    await vi.waitFor(() => expect(deploy).toHaveBeenCalledWith('jellyfin'));
    const stopped = mountCard({ ...TV, running: false }, {});
    /** @type {HTMLElement} */ (stopped.body.querySelector('[data-jtv="apps"]')).click();
    expect(window.location.hash).toBe('#/apps/installed');
  });

  it('connects with a one-time sign-in and leaves no password in the page', async () => {
    const post = vi.fn(async () => TV);
    const { body } = mountCard({ ...TV, connected: false, people: [] }, { post });
    const form = /** @type {HTMLFormElement} */ (body.querySelector('[data-jtv-connect]'));
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    expect(post).not.toHaveBeenCalled();
    expect(body.querySelector('[data-jtv-said]')?.textContent).toContain('name and password');
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = ' root ';
    /** @type {HTMLInputElement} */ (form.elements.namedItem('password')).value = 'secret pw';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    expect(post).toHaveBeenCalledWith('/api/videos/tv/connect', { name: 'root', password: 'secret pw' });
    await vi.waitFor(() => expect(body.querySelector('[data-jtv="sync"]')).not.toBeNull());
    expect(body.innerHTML).not.toContain('secret pw');
    expect(document.activeElement?.getAttribute('data-jtv')).toBe('sync');
  });

  it('says why a connection was refused and lets the person try again', async () => {
    const post = vi.fn(async () => {
      throw new Error('Jellyfin did not accept that name and password.');
    });
    const { body } = mountCard({ ...TV, connected: false, people: [] }, { post });
    const form = /** @type {HTMLFormElement} */ (body.querySelector('[data-jtv-connect]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = 'root';
    /** @type {HTMLInputElement} */ (form.elements.namedItem('password')).value = 'nope';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() =>
      expect(body.querySelector('[data-jtv-said]')?.textContent).toContain('did not accept that name')
    );
    expect(form.querySelector('button')?.hasAttribute('disabled')).toBe(false);
  });

  it('syncs now and says how many went each way', async () => {
    const post = vi.fn(async () => ({ people: 1, to_kiboto: 2, to_jellyfin: 3, waiting: 1 }));
    const { body } = mountCard(TV, { post });
    /** @type {HTMLElement} */ (body.querySelector('[data-jtv="sync"]')).click();
    await vi.waitFor(() =>
      expect(body.querySelector('[data-jtv-said]')?.textContent).toBe(
        'Synced: 2 to Kiboto, 3 to Jellyfin. Waiting for a drive to wake: 1.'
      )
    );
    expect(tvMod.syncedText({ to_kiboto: 0, to_jellyfin: 0, waiting: 0 })).toBe('Synced: 0 to Kiboto, 0 to Jellyfin.');
  });

  it('sets the sign-in up when the plugin is there, and disconnects', async () => {
    const post = vi.fn(async (url) =>
      url.endsWith('/signin') ? { ...TV, sso_plugin: true, signin: true } : { ...TV, connected: false }
    );
    const { body } = mountCard({ ...TV, sso_plugin: true }, { post });
    const signin = /** @type {HTMLElement} */ (body.querySelector('[data-jtv="signin"]'));
    expect(signin.textContent).toBe('Set up');
    signin.click();
    await vi.waitFor(() => expect(body.querySelector('[data-jtv="signin"]')?.textContent).toBe('Set up again'));
    /** @type {HTMLElement} */ (body.querySelector('[data-jtv="disconnect"]')).click();
    await vi.waitFor(() => expect(body.querySelector('[data-jtv-connect]')).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/api/videos/tv/disconnect', {});
  });

  // mkt-r: the SSO plugin from Jellyfin's official repository, only on an administrator's click
  it('offers Install sign-in plugin when Jellyfin’s repository has it, then waits for Jellyfin’s restart', async () => {
    expect(tvMod.signinHtml({ ...TV }).toString()).toContain('doesn’t offer it');
    const post = vi.fn(async () => ({ ...TV, sso_restart: true }));
    const { body } = mountCard({ ...TV, sso_offered: true }, { post });
    expect(body.textContent).toContain('from its official plugin repository');
    expect(post).not.toHaveBeenCalled(); // nothing installs without the click
    /** @type {HTMLElement} */ (body.querySelector('[data-jtv="plugin"]')).click();
    await vi.waitFor(() => expect(body.textContent).toContain('starts when Jellyfin restarts'));
    expect(post).toHaveBeenCalledWith('/api/videos/tv/signin/plugin', {});
    expect(body.querySelector('[data-jtv="plugin"]')).toBeNull();
    expect(document.activeElement).toBe(body.querySelector('[data-jtv="sync"]'));
    expect(body.querySelector('[data-jtv="signin"]')).toBeNull();
  });

  it('a failed action is said and its button works again', async () => {
    const post = vi.fn(async () => {
      throw new Error('Jellyfin does not answer. Is it running?');
    });
    const { body } = mountCard(TV, { post });
    const off = /** @type {HTMLElement} */ (body.querySelector('[data-jtv="disconnect"]'));
    off.click();
    await vi.waitFor(() => expect(body.querySelector('[data-jtv-said]')?.textContent).toContain('does not answer'));
    expect(off.hasAttribute('disabled')).toBe(false);
    /** @type {HTMLElement} */ (body.querySelector('[data-jtv="sync"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  });

  it('an adult turns a kid on; a refusal puts the switch back', async () => {
    const put = vi.fn(async () => TV);
    const { body } = mountCard(TV, { put });
    const kid = /** @type {HTMLInputElement} */ (body.querySelector('[data-jtv-kid="ana"]'));
    kid.checked = true;
    kid.dispatchEvent(new Event('change', { bubbles: true }));
    expect(put).toHaveBeenCalledWith('/api/videos/tv/kids/ana', { on: true });
    await vi.waitFor(() => expect(body.querySelector('[data-jtv-said]')?.textContent).toBe('Saved.'));
    put.mockRejectedValueOnce(new Error('There is no such kid.'));
    kid.checked = false;
    kid.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(kid.checked).toBe(true));
    expect(kid.disabled).toBe(false);
  });

  it('shows the TV apps and the address behind its button', () => {
    const { body, bound } = mountCard({ ...TV, admin: false, people: [TV.people[1]] }, {});
    expect(body.querySelector('[data-jtv="sync"]')).toBeNull(); // an adult who is not an administrator
    const btn = /** @type {HTMLElement} */ (body.querySelector('[data-jtv-help]'));
    const box = /** @type {HTMLElement} */ (body.querySelector('#jtv-vset-help'));
    expect(box.hidden).toBe(true);
    btn.click();
    expect(box.hidden).toBe(false);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(box.querySelector('.jtv-code')?.textContent).toBe('http://192.0.2.10:8096');
    expect([...box.querySelectorAll('.jtv-app')].map((e) => e.textContent)).toContain('Jellyfin for webOS');
    bound.destroy();
    btn.click();
    expect(box.hidden).toBe(false); // nothing listens after destroy
  });

  it('is a card of Video settings for adults only, loaded with the rest', async () => {
    const lib = { adult: true, folders: [], reading: {} };
    const get = vi.fn(async (url) => (url === '/api/videos/library' ? lib : url === '/api/videos/tv' ? TV : null));
    const d = await settings.loadSettings(get);
    expect(d.tv).toEqual(TV);
    expect(settings.sectionsFor(d).house.map((s) => s.id)).toContain('tv');
    const kid = vi.fn(async (url) => (url === '/api/videos/library' ? { ...lib, adult: false } : TV));
    const k = await settings.loadSettings(kid);
    expect(k.tv).toBeNull();
    expect(kid).not.toHaveBeenCalledWith('/api/videos/tv');
    expect(settings.sectionsFor(k).house.map((s) => s.id)).not.toContain('tv');
  });
});

describe('My account › TV', () => {
  let mount;
  beforeEach(() => {
    mount = document.createElement('div');
    mount.id = 'account-tv-mount';
    document.body.append(mount);
  });

  const ME = {
    installed: true,
    address: 'http://192.0.2.10:8096',
    connected: true,
    on: false,
    linked: false,
    can_turn_on: true,
    kid_waits: false,
    name: 'alex',
  };

  it('says why it waits', () => {
    expect(myTv.waitText({ installed: false })).toContain('not installed');
    expect(myTv.waitText({ installed: true, connected: false })).toContain('connects Jellyfin');
    expect(myTv.waitText({ installed: true, connected: true, kid_waits: true })).toContain('An adult turns this on');
    expect(myTv.waitText(ME)).toBe('');
  });

  it('an adult turns it on, then sets the TV password, which is not left in the page', async () => {
    const http = {
      get: vi.fn(async () => ME),
      put: vi.fn(async () => ({ ...ME, on: true, linked: true })),
      post: vi.fn(async () => ({ ...ME, on: true, linked: true })),
    };
    await myTv.installMyTv(document, http);
    const sw = /** @type {HTMLInputElement} */ (mount.querySelector('[data-jtv-me]'));
    expect(sw.checked).toBe(false);
    expect(mount.querySelector('[data-jtv-pw]')).toBeNull();
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-pw]')).not.toBeNull());
    expect(http.put).toHaveBeenCalledWith('/api/videos/tv/me', { on: true });
    expect(mount.textContent).toContain('Your name in Jellyfin: alex');
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-jtv-pw]'));
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    input.value = 'short';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    expect(mount.querySelector('[data-jtv-said]')?.textContent).toContain('at least 8');
    input.value = 'my tv password';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-said]')?.textContent).toBe('TV password set.'));
    expect(http.post).toHaveBeenCalledWith('/api/videos/tv/me/password', { password: 'my tv password' });
    expect(input.value).toBe('');
    // a second visit draws again and does not wire twice
    await myTv.installMyTv(document, http);
    expect(http.get).toHaveBeenCalledTimes(2);
  });

  it('a refused switch goes back and says why; a refused password is said', async () => {
    const http = {
      get: vi.fn(async () => ({ ...ME, on: true, linked: true })),
      put: vi.fn(async () => {
        throw new Error('Jellyfin does not answer.');
      }),
      post: vi.fn(async () => {
        throw new Error('Turn on Use on the TV first.');
      }),
    };
    await myTv.installMyTv(document, http);
    const sw = /** @type {HTMLInputElement} */ (mount.querySelector('[data-jtv-me]'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(sw.checked).toBe(true));
    expect(mount.querySelector('[data-jtv-said]')?.textContent).toContain('does not answer');
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-jtv-pw]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('password')).value = 'a long password';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-said]')?.textContent).toContain('Turn on'));
  });

  it('a kid sees no switch until an adult turns it on, and the help is there', async () => {
    const http = { get: vi.fn(async () => ({ ...ME, can_turn_on: false, kid_waits: true })) };
    await myTv.installMyTv(document, http);
    expect(mount.querySelector('[data-jtv-me]')).toBeNull();
    expect(mount.textContent).toContain('An adult turns this on for you');
    const btn = /** @type {HTMLElement} */ (mount.querySelector('[data-jtv-help]'));
    btn.click();
    expect(/** @type {HTMLElement} */ (mount.querySelector('#jtv-acc-help')).hidden).toBe(false);
  });

  it('a switch that cannot be used yet is off and says why; a NAS that does not answer draws nothing', async () => {
    await myTv.installMyTv(document, { get: vi.fn(async () => ({ ...ME, connected: false })) });
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[data-jtv-me]')).disabled).toBe(true);
    expect(mount.textContent).toContain('An administrator connects Jellyfin');
    expect(await myTv.installMyTv(document.implementation.createHTMLDocument(''), {})).toBeNull();
    await myTv.installMyTv(document, {
      get: vi.fn(async () => {
        throw new Error('404');
      }),
    });
    expect(mount.textContent).toBe('');
  });

  it('makes its own section in Connected services, before the administrators’ part', async () => {
    mount.remove();
    const group = document.createElement('section');
    group.id = 'acc-g-services';
    group.innerHTML = '<section id="media"></section><section id="api" data-admin-only></section>';
    document.body.append(group);
    await myTv.installMyTv(document, { get: vi.fn(async () => ME) });
    expect([...group.children].map((c) => c.id || c.querySelector('h4')?.id)).toEqual(['media', 'acc-tv-title', 'api']);
    expect(group.querySelector('#account-tv-mount [data-jtv-me]')).not.toBeNull();
    await myTv.installMyTv(document, { get: vi.fn(async () => ME) });
    expect(group.querySelectorAll('#account-tv-mount').length).toBe(1);
  });

  it('names every TV app and says when there is no address yet', () => {
    const div = document.createElement('div');
    div.innerHTML = String(help.tvHelpHtml(''));
    expect(div.textContent).toContain('no port on this Kiboto');
    expect(help.tvApps().map((a) => a[1])).toEqual([
      'Jellyfin for Tizen',
      'Jellyfin for webOS',
      'Jellyfin for Android TV',
      'Jellyfin for Fire TV',
      'Jellyfin for Roku',
      'Swiftfin',
      'Jellyfin for Xbox',
      'Jellyfin for Kodi',
    ]);
  });
});
