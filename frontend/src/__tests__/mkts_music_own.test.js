// mkt-s: Kiboto's own music server. Settings › Apps › Music: the household switch (administrators, off by
// default), the counts and last look, "Look for new music"; My account › Music: while it is on, each
// person's music phone passwords (shown once, listed, removable) and what to type into the player.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: vi.fn(async () => {}) }));

const own = await import('../components/music-own.js');
const mp = await import('../components/music-phone.js');
const settings = await import('../components/videos/videos-settings.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  path: '/rest',
  passwords: [],
  folders: ['Music'],
  songs: 1520,
  albums: 140,
  scanned_at: 1765800000,
  scanning: false,
};
const NAVI = { installed: false, running: false, connected: false, admin: true, people: [] };
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = '';
});

describe('Settings › Apps › Music: Kiboto’s own music server', () => {
  it('says what it is now, for an administrator and for another adult', () => {
    const admin = String(own.ownCardHtml(ADMIN));
    expect(admin).toContain('data-mown-switch');
    expect(admin).toContain('checked');
    expect(admin).toContain('Songs: 1,520 · albums: 140');
    expect(admin).toContain('Last looked through');
    expect(admin).toContain('Look for new music');
    expect(String(own.ownCardHtml({ ...ADMIN, folders: [] }))).toContain('No shared folder is called Music');
    const off = String(own.ownCardHtml({ ...ADMIN, on: false }));
    expect(off).toContain('Kiboto gives phone players no answer');
    expect(off).not.toContain('data-mown="scan"');
    const adult = String(own.ownCardHtml({ ...ADMIN, admin: false }));
    expect(adult).not.toContain('data-mown-switch');
    expect(adult).toContain('My account › Music');
    expect(own.ownCardHtml(null)).toBe('');
    expect(String(own.ownCardHtml({ ...ADMIN, scanning: true }))).toMatch(
      /data-mown="scan" disabled title="Kiboto is looking/
    );
  });

  it('is drawn above Navidrome, and no longer read by Cinema settings (Settings › Apps › Music)', async () => {
    const lib = { adult: true, folders: [], reading: {} };
    const replies = { '/api/videos/library': lib, '/api/music/phone': NAVI, '/api/music/own': ADMIN };
    const get = vi.fn(async (url) => replies[url] || null);
    await settings.loadSettings(get);
    expect(get).not.toHaveBeenCalledWith('/api/music/own');
    const body = String(mp.musicCardHtml({ ...NAVI, own: ADMIN }));
    expect(body.indexOf('data-mown-switch')).toBeLessThan(body.indexOf('Install Navidrome'));
    const ownOnly = String(mp.musicCardHtml({ navidrome: false, own: ADMIN }));
    expect(ownOnly).toContain('data-mown-switch');
    expect(ownOnly).not.toContain('Navidrome');
  });

  it('an administrator turns it off, and looks for new music', async () => {
    const put = vi.fn(async () => ({ ...ADMIN, on: false }));
    const post = vi.fn(async () => ({ ...ADMIN, scanning: true }));
    const get = vi.fn(async () => NAVI);
    const body = document.createElement('div');
    body.innerHTML = `<div data-vset-body="music">${mp.musicCardHtml({ ...NAVI, own: ADMIN })}</div>`;
    document.body.append(body);
    const bound = mp.bindMusic({ body, http: { get, put, post }, own: ADMIN });
    const sw = /** @type {HTMLInputElement} */ (body.querySelector('[data-mown-switch]'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/music/own', { on: false });
    expect(body.textContent).toContain('Kiboto gives phone players no answer');
    expect(document.activeElement).toBe(body.querySelector('[data-mown-switch]'));
    // drawn again for Navidrome's sake, the own part stays as last read
    body.innerHTML = `<div data-vset-body="music">${mp.musicCardHtml({ ...NAVI, own: ADMIN })}</div>`;
    /** @type {HTMLElement} */ (body.querySelector('[data-mown="scan"]')).click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/own/scan', {});
    expect(body.querySelector('[data-mown="scan"]')?.hasAttribute('disabled')).toBe(true);
    bound.destroy();
  });

  it('a refused switch says why and can be tried again', async () => {
    const put = vi.fn(async () => Promise.reject(new Error('not now')));
    const body = document.createElement('div');
    body.innerHTML = `<div data-vset-body="music">${mp.musicCardHtml({ ...NAVI, own: ADMIN })}</div>`;
    document.body.append(body);
    const bound = mp.bindMusic({ body, http: { get: vi.fn(), put }, own: ADMIN });
    const sw = /** @type {HTMLInputElement} */ (body.querySelector('[data-mown-switch]'));
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(body.querySelector('[data-mph-said]')?.textContent).toContain('not now');
    expect(sw.disabled).toBe(false);
    expect(await own.ownAct(document.createElement('button'), { put })).toBeNull();
    bound.destroy();
  });
});

describe('My account › Music: music phone passwords', () => {
  let group;
  beforeEach(() => {
    group = document.createElement('section');
    group.id = 'acc-g-services';
    document.body.append(group);
  });

  const KID = { ...ADMIN, admin: false, user: 'den', folders: [], songs: 0, albums: 0 };

  it('shows what to type into the player, only while it is on and for people who may use it', () => {
    const html = String(own.myOwnHtml(KID, 'https://nas.example:8443'));
    expect(html).toContain('https://nas.example:8443');
    expect(html).toContain('user name den');
    expect(html).toContain('No music phone passwords yet.');
    expect(own.myOwnHtml({ ...KID, on: false })).toBe('');
    expect(own.myOwnHtml({ ...KID, may_use: false })).toBe('');
    expect(own.myOwnHtml(null)).toBe('');
  });

  it('a kid (no Navidrome) makes a password, sees it once, then removes it', async () => {
    const item = { token_id: 't-1', name: 'Den’s phone', last_used_at: 1765800000 };
    let state = KID;
    const get = vi.fn(async (url) => (url === '/api/music/own' ? state : { can_turn_on: false }));
    const post = vi.fn(async () => {
      state = { ...KID, passwords: [item] };
      return { password: 'abcd-efgh-ijkm-npqr', item };
    });
    const del = vi.fn(async () => {
      state = KID;
      return { status: 'ok' };
    });
    const mount = /** @type {HTMLElement} */ (await mp.installMyMusic(document, { get, post, delete: del }));
    expect(mount.querySelector('[data-mph-me]')).toBeNull(); // Navidrome is for adults
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-mown-add]'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(mount.querySelector('[data-mown-made]')?.textContent).toBe('Give the phone a name.');
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = ' Den’s phone ';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(post).toHaveBeenCalledWith('/api/music/own/passwords', { name: 'Den’s phone' });
    expect(mount.querySelector('[data-mown-made]')?.textContent).toContain('abcd-efgh-ijkm-npqr');
    expect(mount.textContent).toContain('Last used');
    const remove = /** @type {HTMLElement} */ (mount.querySelector('[data-mown-remove]'));
    expect(remove.getAttribute('aria-label')).toBe('Remove: Den’s phone');
    remove.click();
    await flush();
    expect(del).toHaveBeenCalledWith('/api/music/own/passwords/t-1');
    expect(mount.textContent).toContain('No music phone passwords yet.');
  });

  it('says why when making or removing fails', async () => {
    const withOne = { ...KID, passwords: [{ token_id: 't-2', name: 'Old', last_used_at: null }] };
    const post = vi.fn(async () => Promise.reject(new Error('At most 20')));
    const del = vi.fn(async () => Promise.reject(new Error('gone')));
    const mount = /** @type {HTMLElement} */ (
      await mp.installMyMusic(document, { get: vi.fn(async () => withOne), post, delete: del })
    );
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-mown-add]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value = 'New';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(mount.querySelector('[data-mown-made]')?.textContent).toContain('At most 20');
    const remove = /** @type {HTMLElement} */ (mount.querySelector('[data-mown-remove]'));
    remove.click();
    await flush();
    expect(remove.hasAttribute('disabled')).toBe(false);
    expect(mount.querySelector('[data-mown-made]')?.textContent).toContain('gone');
    mount.dispatchEvent(new Event('click', { bubbles: true }));
    mount.dispatchEvent(new Event('submit', { bubbles: true }));
    expect(post).toHaveBeenCalledTimes(1);
  });

  it('is not there when the server is off and the person is no adult', async () => {
    const get = vi.fn(async (url) => (url === '/api/music/own' ? { ...KID, on: false } : { can_turn_on: false }));
    expect(await mp.installMyMusic(document, { get })).toBeNull();
    expect(group.querySelector('#account-music-mount')).toBeNull();
  });
});
