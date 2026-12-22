// music-7: shared household playlists of Kiboto's own music server. My account › Music: the person's own
// playlists, each with a switch that shares it with the household (off until turned on), saying what
// happened and putting the switch back when the server refuses. Settings › Apps › Music (administrators):
// the shared playlists by name and owner only, each with "Stop sharing". Drawn by music-share.js (its own
// words) into the spots music-own.js leaves.
import { describe, it, expect, vi, afterEach } from 'vitest';

const share = await import('../components/music-share.js');
const own = await import('../components/music-own.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  passwords: [],
  keys: [],
  home: { on: false, folder: '', songs: 0 },
  playlists: [],
  shared_playlists: [
    { id: 'pl-a', name: 'Road trip', owner: 'sam', changed: 1765800000 },
    { id: 'pl-b', name: 'Kids’ car songs', owner: 'jo', changed: 1765700000 },
  ],
  library_folders: [],
  formats: ['mp3'],
};
const SAM = {
  ...ADMIN,
  admin: false,
  user: 'sam',
  shared_playlists: [],
  playlists: [
    { id: 'pl-a', name: 'Road trip', songs: 1042, shared: true },
    { id: 'pl-q', name: 'Quiet evenings', songs: 18, shared: false },
  ],
};
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = '';
});

function mount(markup) {
  const root = document.createElement('div');
  root.innerHTML = markup;
  document.body.append(root);
  return root;
}

describe('the shared playlists (administrators)', () => {
  it('lists each by name and owner, never a song or a count, each with Stop sharing', () => {
    const html = String(share.sharedHtml(ADMIN));
    expect(html).toContain('Shared playlists');
    expect(html).toContain('Shared by sam');
    expect(html).toContain('data-mplist-stop="pl-b"');
    expect(html).toContain('aria-label="Stop sharing: Road trip"');
    expect(html).toContain('How sharing works');
    expect(html).not.toContain('Songs');
    expect(String(share.sharedHtml({ ...ADMIN, shared_playlists: undefined }))).toContain('No shared playlists yet');
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mplshared');
    expect(String(own.ownCardHtml({ ...ADMIN, on: false }))).not.toContain('data-mplshared');
    expect(String(own.ownCardHtml(SAM))).not.toContain('data-mplshared');
  });

  it('stops a share and says so; a refusal says why and lets the button be tried again', async () => {
    const root = mount('<div data-mplshared></div>');
    const put = vi.fn(async () => ({ ...ADMIN, shared_playlists: ADMIN.shared_playlists.slice(1) }));
    const heard = [];
    share.fill(root, ADMIN, { put }, (o) => heard.push(o));
    /** @type {HTMLElement} */ (root.querySelector('[data-mplist-stop="pl-a"]')).click();
    await vi.waitFor(() => expect(heard).toHaveLength(1));
    expect(put).toHaveBeenCalledWith('/api/music/own/playlists/pl-a', { shared: false });
    expect(root.querySelector('[data-mplist-stop="pl-a"]')).toBeNull();
    expect(root.querySelector('[data-mplist-said]')?.textContent).toContain('Stopped sharing');
    expect(document.activeElement).toBe(root.querySelector('[data-mplist-stop="pl-b"]'));

    put.mockImplementationOnce(async () => ({ ...ADMIN, shared_playlists: [] }));
    /** @type {HTMLElement} */ (root.querySelector('[data-mplist-stop="pl-b"]')).click();
    await vi.waitFor(() => expect(heard).toHaveLength(2));
    expect(root.textContent).toContain('No shared playlists yet');
    expect(document.activeElement).toBe(root.querySelector('h3'));

    const bad = mount('<div data-mplshared></div>');
    const refuse = vi.fn(async () => {
      throw new Error('Only its owner can share a playlist.');
    });
    share.fill(bad, ADMIN, { put: refuse });
    const btn = /** @type {HTMLElement} */ (bad.querySelector('[data-mplist-stop]'));
    btn.click();
    await vi.waitFor(() => expect(bad.querySelector('[data-mplist-said]')?.textContent).toContain('Only its owner'));
    expect(bad.querySelector('[data-mplist-said]')?.classList.contains('is-err')).toBe(true);
    expect(btn.hasAttribute('disabled')).toBe(false);
    bad.click(); // a click elsewhere does nothing
    expect(refuse).toHaveBeenCalledTimes(1);
  });
});

describe('my own playlists (My account › Music)', () => {
  it('lists each with its songs and a switch that says whether it is shared', () => {
    const html = String(share.listsHtml(SAM));
    expect(html).toContain('My playlists');
    expect(html).toContain('Songs: 1,042 · Shared with the household');
    expect(html).toContain('Songs: 18 · Only you');
    expect(html).toMatch(/data-mplist-own="pl-a"[^>]*checked/);
    expect(html).not.toMatch(/data-mplist-own="pl-q"[^>]*checked/);
    expect(html).toContain('aria-label="Share with the household: Quiet evenings"');
    expect(String(share.listsHtml({ ...SAM, playlists: undefined }))).toContain('No playlists yet');
    expect(String(own.myOwnHtml(SAM, 'https://kiboto.local'))).toContain('data-mplists');
  });

  it('shares and unshares with the switch; a refusal puts the switch back and says why', async () => {
    const root = mount('<div data-mplists></div><div data-mplshared></div>');
    const put = vi.fn(async (_url, body) => ({
      ...SAM,
      playlists: SAM.playlists.map((p) => (p.id === 'pl-q' ? { ...p, shared: body.shared } : p)),
    }));
    const heard = [];
    share.fill(root, SAM, { put }, (o) => heard.push(o));
    expect(root.querySelector('[data-mplshared]')?.innerHTML).toBe(''); // not an administrator
    const flip = (id, on) => {
      const el = /** @type {HTMLInputElement} */ (root.querySelector(`[data-mplist-own="${id}"]`));
      el.checked = on;
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    flip('pl-q', true);
    await vi.waitFor(() => expect(heard).toHaveLength(1));
    expect(put).toHaveBeenCalledWith('/api/music/own/playlists/pl-q', { shared: true });
    expect(root.querySelector('[data-mplists-said]')?.textContent).toContain('Shared. Everyone else');
    expect(root.textContent).toContain('Songs: 18 · Shared with the household');
    expect(document.activeElement).toBe(root.querySelector('[data-mplist-own="pl-q"]'));
    flip('pl-q', false);
    await vi.waitFor(() => expect(heard).toHaveLength(2));
    expect(root.querySelector('[data-mplists-said]')?.textContent).toContain('No longer shared');

    put.mockImplementationOnce(async () => {
      throw new Error('No such playlist.');
    });
    flip('pl-a', false);
    await vi.waitFor(() =>
      expect(root.querySelector('[data-mplists-said]')?.textContent).toContain('No such playlist.')
    );
    const el = /** @type {HTMLInputElement} */ (root.querySelector('[data-mplist-own="pl-a"]'));
    expect(el.checked).toBe(true);
    expect(el.disabled).toBe(false);
    expect(root.querySelector('[data-mplists-said]')?.classList.contains('is-err')).toBe(true);
    // a change of something else in the spot is not ours
    const other = document.createElement('input');
    root.querySelector('[data-mplists]')?.append(other);
    other.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(put).toHaveBeenCalledTimes(3);
  });

  it('draws nothing for a person who may not use the server, and loads only when there is a spot', async () => {
    const root = mount('<div data-mplists></div>');
    share.fill(root, { ...SAM, may_use: false }, { put: vi.fn() });
    expect(root.querySelector('[data-mplists]')?.innerHTML).toBe('');
    expect(await own.fillShare(null, SAM)).toBe(false);
    expect(await own.fillShare(mount('<div></div>'), SAM)).toBe(false);
    expect(await own.fillShare(root, { ...SAM, on: false })).toBe(false);
    expect(await own.fillShare(root, SAM, { put: vi.fn() })).toBe(true);
    expect(root.textContent).toContain('Quiet evenings');
  });
});
