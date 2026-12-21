// mkt-l: Music on your phone with Navidrome. Video settings › Household › Music on your phone (adults):
// install, connect with a Navidrome administrator's one-time sign-in, who uses it, disconnect; My account ›
// Music: the switch (off by default, adults only), the player password, and the players with the address.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const deploy = vi.fn(async () => {});
vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: deploy }));

const mp = await import('../components/music-phone.js');
const settings = await import('../components/videos/videos-settings.js');

const M = {
  installed: true,
  running: true,
  connected: true,
  address: 'http://192.0.2.10:4533',
  problem: '',
  admin: true,
  people: [
    { username: 'alex', display_name: 'Alex <3', on: true },
    { username: 'den', display_name: '', on: false },
  ],
};

const ME = {
  installed: true,
  address: 'http://192.0.2.10:4533',
  connected: true,
  on: false,
  linked: false,
  own_admin: false,
  can_turn_on: true,
  name: 'alex',
};

const flush = () => new Promise((r) => setTimeout(r, 0));

function mountCard(m, http) {
  const body = document.createElement('div');
  body.innerHTML = `<section data-vset-sec="music"><div class="vset-body" data-vset-body="music">${mp.musicCardHtml(m)}</div></section>`;
  document.body.append(body);
  return { body, bound: mp.bindMusic({ body, http }) };
}

afterEach(() => {
  document.body.innerHTML = '';
  deploy.mockClear();
});

describe('Music on your phone (Settings › Apps › Music)', () => {
  it('says what Navidrome is now, for an administrator and for another adult', () => {
    expect(mp.stateText({ installed: false })).toContain('Music folder, read only');
    expect(mp.stateText({ installed: true, running: false })).toContain('stopped');
    expect(mp.stateText({ installed: true, running: true, connected: false, admin: true })).toContain(
      'password is used once and not kept'
    );
    expect(mp.stateText({ installed: true, running: true, connected: false })).toContain('An administrator');
    expect(mp.stateText(M)).toContain('Connected to Navidrome');
  });

  it('lists who uses it, names as text, and a problem instead of the state', () => {
    const { body } = mountCard(M, {});
    const rows = [...body.querySelectorAll('.jtv-person')].map((li) => li.textContent?.replace(/\s+/g, ' ').trim());
    expect(rows).toEqual(['Alex <3 Uses it', 'den Doesn’t use it']);
    expect(body.querySelector('[data-mph-state].is-ok')).not.toBeNull();
    const other = mountCard({ ...M, admin: false, problem: 'Navidrome answered 502.' }, {}).body;
    expect(other.querySelector('[data-mph-state]')?.textContent).toBe('Navidrome answered 502.');
    expect(other.querySelector('.jtv-person, [data-mph="disconnect"]')).toBeNull();
    expect(String(mp.musicCardHtml({ ...M, people: undefined }))).not.toContain('jtv-person');
    const plain = document.createElement('div');
    plain.innerHTML = '<form data-other></form>';
    mp.bindMusic({ body: plain }).destroy(); // the page's own API when none is given
    const lone = mountCard(M, {}).body;
    lone.append(plain);
    /** @type {HTMLFormElement} */ (plain.querySelector('form')).dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    );
    expect(lone.querySelector('[data-mph-said]')?.textContent).toBe('');
  });

  it('installs from the catalog when it is not there, and opens App Center when it is stopped', async () => {
    const { body } = mountCard({ ...M, installed: false, connected: false }, {});
    expect(body.querySelector('[data-mph-help]')).toBeNull();
    /** @type {HTMLElement} */ (body.querySelector('[data-mph="install"]')).click();
    await flush();
    expect(deploy).toHaveBeenCalledWith('navidrome');
    const stopped = mountCard({ ...M, running: false }, {}).body;
    /** @type {HTMLElement} */ (stopped.querySelector('[data-mph="apps"]')).click();
    await flush();
    expect(window.location.hash).toBe('#/apps/installed');
  });

  it('connects with a one-time sign-in and leaves no password in the page', async () => {
    const post = vi.fn(async () => M);
    const { body } = mountCard({ ...M, connected: false, people: [] }, { post });
    const form = /** @type {HTMLFormElement} */ (body.querySelector('[data-mph-connect]'));
    const name = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    const pw = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(body.querySelector('[data-mph-said]')?.textContent).toContain('name and password');
    expect(post).not.toHaveBeenCalled();
    name.value = ' root ';
    pw.value = 'navi admin pw';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(pw.value).toBe('');
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/phone/connect', { name: 'root', password: 'navi admin pw' });
    expect(body.innerHTML).not.toContain('navi admin pw');
    expect(document.activeElement?.getAttribute('data-mph')).toBe('disconnect');
  });

  it('says why a connection was refused and lets the person try again', async () => {
    const post = vi.fn(async () => {
      throw new Error('Navidrome did not accept that name and password.');
    });
    const { body } = mountCard({ ...M, connected: false }, { post });
    const form = /** @type {HTMLFormElement} */ (body.querySelector('[data-mph-connect]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = 'root';
    /** @type {HTMLInputElement} */ (form.elements.namedItem('password')).value = 'wrong';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    await flush();
    expect(body.querySelector('[data-mph-said]')?.textContent).toContain('did not accept');
    expect(form.querySelector('button[type="submit"]')?.hasAttribute('disabled')).toBe(false);
  });

  it('disconnects; a failed disconnect is said and its button works again', async () => {
    const post = vi.fn(async () => ({ ...M, connected: false }));
    const { body, bound } = mountCard(M, { post });
    /** @type {HTMLElement} */ (body.querySelector('[data-mph="disconnect"]')).click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/phone/disconnect', {});
    expect(body.querySelector('[data-mph-connect]')).not.toBeNull();
    bound.destroy();
    const silent = mountCard(M, { post: vi.fn(async () => Promise.reject(new Error())) }).body;
    /** @type {HTMLElement} */ (silent.querySelector('[data-mph="disconnect"]')).click();
    await flush();
    await flush();
    expect(silent.querySelector('[data-mph-said]')?.textContent).toBe('Could not do that: ');
    silent.remove();
    const failing = mountCard(M, { post: vi.fn(async () => Promise.reject(new Error('down'))) }).body;
    const btn = /** @type {HTMLElement} */ (failing.querySelector('[data-mph="disconnect"]'));
    btn.click();
    await flush();
    await flush();
    expect(failing.querySelector('[data-mph-said]')?.textContent).toContain('down');
    expect(btn.hasAttribute('disabled')).toBe(false);
  });

  it('shows the players and the address behind its button; clicks elsewhere do nothing', () => {
    const { body } = mountCard(M, {});
    const btn = /** @type {HTMLElement} */ (body.querySelector('[data-mph-help]'));
    const box = /** @type {HTMLElement} */ (body.querySelector('#mph-vset-help'));
    expect(box.hidden).toBe(true);
    btn.click();
    expect(box.hidden).toBe(false);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(box.textContent).toContain('http://192.0.2.10:4533');
    expect(box.textContent).toContain('Symfonium');
    btn.click();
    expect(box.hidden).toBe(true);
    /** @type {HTMLElement} */ (body.querySelector('[data-mph-state]')).click();
    btn.dataset.mphHelp = 'nothing-here';
    btn.click();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('Cinema settings has a line to Music’s own settings for adults, and reads nothing of it', async () => {
    const lib = { adult: true, folders: [], reading: {} };
    const get = vi.fn(async (url) => (url === '/api/videos/library' ? lib : url === '/api/music/phone' ? M : null));
    const d = await settings.loadSettings(get);
    expect(d.music).toBe(true);
    expect(get).not.toHaveBeenCalledWith('/api/music/phone');
    const card = settings.sectionsFor(d).house.find((s) => s.id === 'music');
    expect(String(card?.body)).toContain('data-vset-place="music"');
    expect(String(card?.body)).toContain('Settings › Apps › Music');
    const kid = vi.fn(async (url) => (url === '/api/videos/library' ? { ...lib, adult: false } : M));
    const k = await settings.loadSettings(kid);
    expect(k.music).toBe(false);
    expect(kid).not.toHaveBeenCalledWith('/api/music/phone');
    expect(settings.sectionsFor(k).house.map((s) => s.id)).not.toContain('music');
  });
});

describe('My account › Music', () => {
  let group;
  beforeEach(() => {
    group = document.createElement('section');
    group.id = 'acc-g-services';
    group.innerHTML = '<section id="media"></section><section id="api" data-admin-only></section>';
    document.body.append(group);
  });

  it('says why it waits', () => {
    expect(mp.waitText({ installed: false })).toContain('not installed');
    expect(mp.waitText({ installed: true, connected: false })).toContain('An administrator');
    expect(mp.waitText(ME)).toBe('');
  });

  it('makes its own section once, before the administrators’ part', async () => {
    const mount = await mp.installMyMusic(document, { get: vi.fn(async () => ME) });
    expect([...group.children].map((c) => c.id || c.querySelector('h4')?.id)).toEqual([
      'media',
      'acc-music-title',
      'api',
    ]);
    expect(mount?.querySelector('[data-mph-me]')).not.toBeNull();
    await mp.installMyMusic(document, { get: vi.fn(async () => ME) });
    expect(group.querySelectorAll('#account-music-mount').length).toBe(1);
    expect(await mp.installMyMusic(document.implementation.createHTMLDocument(''), {})).toBeNull();
  });

  it('is not there for kids and guests, or when the NAS does not answer', async () => {
    expect(await mp.installMyMusic(document, { get: vi.fn(async () => ({ ...ME, can_turn_on: false })) })).toBeNull();
    expect(group.querySelector('#account-music-mount')).toBeNull();
    expect(await mp.installMyMusic(document, { get: vi.fn(async () => Promise.reject(new Error('403'))) })).toBeNull();
    expect(group.querySelector('#account-music-mount')).toBeNull();
  });

  it('an adult turns it on, then sets the player password, which is not left in the page', async () => {
    const put = vi.fn(async () => ({ ...ME, on: true, linked: true }));
    const post = vi.fn(async () => ({ ...ME, on: true, linked: true }));
    const mount = /** @type {HTMLElement} */ (
      await mp.installMyMusic(document, { get: vi.fn(async () => ME), put, post })
    );
    const sw = /** @type {HTMLInputElement} */ (mount.querySelector('[data-mph-me]'));
    expect(sw.checked).toBe(false);
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/music/phone/me', { on: true });
    expect(mount.textContent).toContain('Your name in Navidrome: alex');
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-mph-pw]'));
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    input.value = 'short';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(mount.querySelector('[data-mph-said]')?.textContent).toContain('at least 8');
    input.value = 'alex player pw';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(input.value).toBe('');
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/phone/me/password', { password: 'alex player pw' });
    expect(mount.querySelector('[data-mph-said]')?.textContent).toBe('Player password set.');
    mount.dispatchEvent(new Event('change', { bubbles: true }));
    mount.dispatchEvent(new Event('submit', { bubbles: true }));
    expect(put).toHaveBeenCalledTimes(1);
  });

  it('a refused switch goes back and says why; a refused password is said', async () => {
    const put = vi.fn(async () => Promise.reject(new Error('not now')));
    const post = vi.fn(async () => Promise.reject(new Error('Navidrome answered 500.')));
    const me = { ...ME, on: true, linked: true };
    const mount = /** @type {HTMLElement} */ (
      await mp.installMyMusic(document, { get: vi.fn(async () => me), put, post })
    );
    const sw = /** @type {HTMLInputElement} */ (mount.querySelector('[data-mph-me]'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(sw.checked).toBe(true);
    expect(sw.disabled).toBe(false);
    expect(mount.querySelector('[data-mph-said]')?.textContent).toContain('not now');
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-mph-pw]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('password')).value = 'long enough pw';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(mount.querySelector('[data-mph-said]')?.textContent).toContain('answered 500');
  });

  it('a switch that cannot be used yet is off and says why; an administrator’s account has no password form', async () => {
    const waiting = String(mp.myMusicHtml({ ...ME, connected: false }));
    expect(waiting).toContain('disabled');
    expect(waiting).toContain('An administrator connects Navidrome');
    const admin = String(mp.myMusicHtml({ ...ME, on: true, linked: true, own_admin: true }));
    expect(admin).toContain('change its password in Navidrome');
    expect(admin).not.toContain('data-mph-pw');
    expect(String(mp.myMusicHtml({ ...ME, installed: false }))).not.toContain('data-mph-help');
  });

  it('opens the players and the address; says when there is no address yet', async () => {
    const mount = /** @type {HTMLElement} */ (await mp.installMyMusic(document, { get: vi.fn(async () => ME) }));
    const btn = /** @type {HTMLElement} */ (mount.querySelector('[data-mph-help]'));
    btn.click();
    expect(/** @type {HTMLElement} */ (mount.querySelector('#mph-acc-help')).hidden).toBe(false);
    mount.click();
    expect(mp.players().map(([, apps]) => apps)).toEqual([
      'Symfonium, Ultrasonic, Tempo',
      'Amperfy, play:Sub, substreamer',
      'Feishin, Supersonic',
    ]);
    expect(String(mp.helpHtml(''))).toContain('no port on this NAS');
  });
});
