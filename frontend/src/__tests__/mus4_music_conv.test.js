// music-4: converted songs of Kiboto's own music server. My account › Music: the person's own format
// for converted songs; Settings › Apps › Music (administrators): what kept conversions use, the cap
// (only lower than 2 GB), the slots and formats this NAS can't make. Drawn by music-conv.js (its own
// words) into the spots music-own.js leaves.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: vi.fn(async () => {}) }));

const conv = await import('../components/music-conv.js');
const own = await import('../components/music-own.js');
const mp = await import('../components/music-phone.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  path: '/rest',
  passwords: [],
  folders: ['Music'],
  songs: 12,
  albums: 2,
  scanned_at: 1765800000,
  scanning: false,
  format: '',
  formats: ['mp3', 'opus', 'aac', 'm4a'],
  conv_bytes: 150 * 1024 * 1024,
  conv_cap_mb: 2048,
  conv_caps_mb: [256, 512, 1024, 2048],
  conv_slots: 2,
  missing_formats: [],
};
const SAM = { ...ADMIN, admin: false, user: 'sam', conv_bytes: 0, conv_cap_mb: 0, conv_caps_mb: [], conv_slots: 0 };
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the converted songs’ parts', () => {
  it('a person chooses among the formats this NAS makes', () => {
    const html = String(conv.mineHtml({ ...SAM, format: 'opus' }));
    expect(html).toContain('Format for converted songs');
    expect(html).toMatch(/<option value="opus" selected>Opus: smaller/);
    expect(html).toContain('M4A: AAC for iPhone players');
    expect(String(conv.mineHtml({ ...SAM, formats: [] }))).toMatch(/<option value="mp3" selected>MP3/);
  });

  it('an administrator sees what is kept, the cap, the slots and what can’t be made', () => {
    const html = String(conv.adminHtml({ ...ADMIN, missing_formats: ['opus'] }));
    expect(html).toContain('Converted songs kept: 150');
    expect(html).toContain('Songs converted at once: 2');
    expect(html).toMatch(/<option value="2048" selected>/);
    expect(html).toContain('can’t convert to: OPUS');
    expect(String(conv.adminHtml({ ...ADMIN, conv_caps_mb: undefined, conv_bytes: undefined }))).not.toContain(
      'can’t convert'
    );
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mconv="admin"');
    expect(String(own.ownCardHtml({ ...ADMIN, on: false }))).not.toContain('data-mconv');
    expect(String(own.ownCardHtml(SAM))).not.toContain('data-mconv');
    expect(String(own.myOwnHtml(SAM))).toContain('data-mconv="mine"');
  });

  it('a change is saved at once and drawn again, a failure says why', async () => {
    const root = document.createElement('div');
    root.innerHTML = '<div data-mconv="mine"></div><div data-mconv="admin"></div>';
    document.body.append(root);
    const put = vi.fn(async (_url, body) => ({ ...SAM, format: body.format }));
    const heard = [];
    conv.fill(root, SAM, { put }, (o) => heard.push(o));
    expect(root.querySelector('[data-mconv="admin"]')?.innerHTML).toBe(''); // not an administrator
    const select = /** @type {HTMLSelectElement} */ (root.querySelector('[data-mconv-format]'));
    select.value = 'opus';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/music/own/format', { format: 'opus' });
    expect(heard[0].format).toBe('opus');
    expect(root.querySelector('[data-mconv-said]')?.textContent).toBe('Saved.');
    expect(document.activeElement).toBe(root.querySelector('[data-mconv-format]'));
    const again = /** @type {HTMLSelectElement} */ (root.querySelector('[data-mconv-format]'));
    again.value = 'mp3';
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenLastCalledWith('/api/music/own/format', { format: '' });
    const failing = vi.fn(async () => Promise.reject(new Error('not that one')));
    conv.fill(root, SAM, { put: failing });
    const third = /** @type {HTMLSelectElement} */ (root.querySelector('[data-mconv-format]'));
    third.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(third.disabled).toBe(false);
    expect(root.querySelector('[data-mconv-said]')?.textContent).toContain('not that one');
    root.querySelector('[data-mconv="mine"]')?.dispatchEvent(new Event('change', { bubbles: true }));
    expect(failing).toHaveBeenCalledTimes(1);
  });

  it('an administrator lowers the cap', async () => {
    const root = document.createElement('div');
    root.innerHTML = '<div data-mconv="admin"></div>';
    const put = vi.fn(async (_url, body) => ({ ...ADMIN, conv_cap_mb: body.cap_mb }));
    conv.fill(root, ADMIN, { put });
    const select = /** @type {HTMLSelectElement} */ (root.querySelector('[data-mconv-cap]'));
    select.value = '512';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/music/own/conversions', { cap_mb: 512 });
    expect(root.querySelector('[data-mconv-cap] option[selected]')?.getAttribute('value')).toBe('512');
  });
});

describe('where the parts are drawn', () => {
  let group;
  beforeEach(() => {
    group = document.createElement('section');
    group.id = 'acc-g-services';
    document.body.append(group);
  });

  it('fillConv loads them only for a spot while the server is on', async () => {
    const root = document.createElement('div');
    expect(await own.fillConv(root, ADMIN)).toBe(false);
    expect(await own.fillConv(null, ADMIN)).toBe(false);
    root.innerHTML = '<div data-mconv="mine"></div>';
    expect(await own.fillConv(root, { ...SAM, on: false })).toBe(false);
    expect(await own.fillConv(root, SAM, { put: vi.fn() })).toBe(true);
    expect(root.querySelector('[data-mconv-format]')).not.toBeNull();
  });

  it('My account › Music draws the person’s format', async () => {
    const get = vi.fn(async (url) => (url === '/api/music/own' ? SAM : { can_turn_on: false }));
    const put = vi.fn(async () => ({ ...SAM, format: 'm4a' }));
    const mount = /** @type {HTMLElement} */ (await mp.installMyMusic(document, { get, put }));
    await vi.waitFor(() => expect(mount.querySelector('[data-mconv-format]')).not.toBeNull());
    const select = /** @type {HTMLSelectElement} */ (mount.querySelector('[data-mconv-format]'));
    select.value = 'm4a';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/music/own/format', { format: 'm4a' }));
  });

  it('Settings › Apps › Music draws the administrators’ part, and again after a redraw', async () => {
    const NAVI = { installed: false, running: false, connected: false, admin: true, people: [] };
    const body = document.createElement('div');
    body.innerHTML = `<div data-vset-body="music">${mp.musicCardHtml({ ...NAVI, own: ADMIN })}</div>`;
    document.body.append(body);
    const post = vi.fn(async () => ({ ...ADMIN, scanning: true }));
    const bound = mp.bindMusic({ body, http: { get: vi.fn(async () => NAVI), post, put: vi.fn() }, own: ADMIN });
    await vi.waitFor(() => expect(body.querySelector('[data-mconv-cap]')).not.toBeNull());
    /** @type {HTMLElement} */ (body.querySelector('[data-mown="scan"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    await vi.waitFor(() => expect(body.querySelector('[data-mconv-cap]')).not.toBeNull());
    bound.destroy();
  });
});
