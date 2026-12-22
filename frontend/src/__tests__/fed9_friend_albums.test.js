/**
 * Albums shared with friends' boxes (Friends' Kiboto, ADR 0028 F9), in Photos: the maker's share panel
 * on an album page (to look at, or to look and add, with a folder and a room), the section on Albums,
 * a friend's album page (its small pictures, Add photos, Who sees it for administrators), the viewer of
 * screen-size copies with Take out for this box's own photos, and the reasons in the reader's words.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../signed-url.js', () => ({ signedUrl: (u) => `${u}?s=1` }));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import * as F from '../components/photos-app/friend-albums.js';

const ROOMS = [
  { id: 'small', photos: 100, bytes: 500 * 1024 ** 2 },
  { id: 'medium', photos: 500, bytes: 2 * 1024 ** 3 },
  { id: 'large', photos: 2000, bytes: 10 * 1024 ** 3 },
];
const ALBUM = { id: 'a1', title: 'Our holiday', days: [{ items: [{ path: '/mnt/pool/Photos/Holiday/b.jpg' }] }] };
const SHARE = { id: 's1', box: 'cellar', level: 'add', added: 3, allowed: true };
const IN = {
  id: 'f1',
  name: 'Their trip',
  box: 'attic',
  theirs: 'add',
  ours: 'add',
  level: 'add',
  sees: true,
  count: 2,
  covers: ['c'.repeat(20)],
  everyone: false,
  members: ['den'],
  can_manage: true,
  away_since: 0,
  room: { photos: 1, bytes: 1000, max_photos: 500, max_bytes: 2 * 1024 ** 3 },
  items: [
    { id: 'a'.repeat(20), mine: false, thumb: true },
    { id: 'b'.repeat(20), mine: true, by: 'den', thumb: true },
  ],
};

function ctx(main) {
  return {
    main,
    turn: () => 1,
    isCurrent: () => true,
    setView: vi.fn((_v, then) => then?.()),
    pick: vi.fn(),
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '<div id="photos-window"><div id="main"></div></div>';
});

describe('the maker shares an album with a friend’s box', () => {
  it('offers the boxes allowed to see shares, look or look and add, the folder and the room', async () => {
    api.get.mockResolvedValue({
      can_share: true,
      friends: [
        { id: 'p1', name: 'cellar', sharing: true },
        { id: 'p2', name: 'loft', sharing: false },
      ],
      shares: [SHARE],
      rooms: ROOMS,
    });
    const slot = document.createElement('div');
    await F.openShare(ALBUM, slot);
    expect(api.get).toHaveBeenCalledWith('/api/photos/friends/shares?album=a1');
    expect([...slot.querySelectorAll('select[name="peer"] option')].map((o) => o.textContent)).toEqual(['cellar']);
    expect(slot.textContent).toContain('without places, camera details or people’s names');
    expect(slot.querySelector('[data-fa-stop="s1"]').getAttribute('aria-label')).toBe('Stop sharing with cellar');
    const part = slot.querySelector('[data-fa-addpart]');
    expect(part.hidden).toBe(true);
    const add = slot.querySelector('input[value="add"]');
    add.checked = true;
    add.dispatchEvent(new Event('change', { bubbles: true }));
    expect(part.hidden).toBe(false);
    expect(slot.querySelector('input[name="folder"]').value).toBe('/mnt/pool/Photos/Holiday');
    expect(slot.querySelector('select[name="room"]').value).toBe('medium');
    api.post.mockResolvedValue({ share: { id: 's2' } });
    slot.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0]).toEqual([
      '/api/photos/friends/shares',
      { album: 'a1', peer: 'p1', level: 'add', folder: '/mnt/pool/Photos/Holiday', room: 'medium' },
    ]);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Shared'), 'success'));
  });

  it('sends no folder when shared to look at, and stops a share', async () => {
    api.get.mockResolvedValue({
      can_share: true,
      friends: [{ id: 'p1', name: 'cellar', sharing: true }],
      shares: [SHARE],
      rooms: ROOMS,
    });
    const slot = document.createElement('div');
    await F.openShare(ALBUM, slot);
    api.post.mockResolvedValue({});
    slot.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1]).toMatchObject({ level: 'view', folder: '' });
    api.delete.mockResolvedValue({ status: 'ok' });
    slot.querySelector('[data-fa-stop]').click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/photos/friends/shares/s1'));
  });

  it('says to allow a box first when none may see shares', async () => {
    api.get.mockResolvedValue({
      can_share: true,
      friends: [{ id: 'p2', name: 'loft', sharing: false }],
      shares: [],
      rooms: ROOMS,
    });
    const slot = document.createElement('div');
    await F.openShare(ALBUM, slot);
    expect(slot.querySelector('form')).toBeNull();
    expect(slot.textContent).toContain('Friends’ Kiboto');
  });

  it('a refusal reads in the reader’s words', async () => {
    api.get.mockResolvedValue({
      can_share: true,
      friends: [{ id: 'p1', name: 'cellar', sharing: true }],
      shares: [],
      rooms: ROOMS,
    });
    const slot = document.createElement('div');
    await F.openShare(ALBUM, slot);
    slot.querySelector('input[value="add"]').checked = true;
    api.post.mockRejectedValue({ body: { error: 'fedalb_folder' }, message: 'server words' });
    slot.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('Pick a folder in a shared folder that you may change.', 'error')
    );
    expect(F.why({ message: 'Plain' })).toBe('Plain');
    expect(F.why({})).toBe('Something went wrong.');
  });
});

describe('albums from friends’ boxes', () => {
  it('lists them on Albums with their box and opens one', async () => {
    api.get.mockImplementation(async (url) =>
      url.endsWith('/albums') ? { albums: [IN, { ...IN, id: 'f2', sees: false, covers: [], away_since: 5 }] } : IN
    );
    const host = document.createElement('div');
    document.body.appendChild(host);
    const c = ctx(document.getElementById('main'));
    await F.drawSection(c, host, 'albums');
    const cards = host.querySelectorAll('[data-fa-album]');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain('From attic');
    expect(cards[0].querySelector('img').getAttribute('src')).toBe(
      `/api/photos/friends/albums/f1/thumb/${'c'.repeat(20)}?s=1`
    );
    expect(cards[1].textContent).toContain('Pick who sees it');
    expect(cards[0].textContent).toContain('Look and add');
    expect(cards[1].textContent).toContain('attic is away');
    cards[0].click();
    await vi.waitFor(() => expect(c.main.querySelector('.pa-grid')).not.toBeNull());
  });

  it('draws nothing when there are none', () => {
    expect(String(F.sectionHtml([]))).toBe('');
  });

  it('shows the small pictures, adds photos as a job and lets an administrator pick its people', async () => {
    api.get.mockImplementation(async (url) =>
      url === '/api/photos/invitees'
        ? {
            users: [
              { username: 'den', name: 'Den' },
              { username: 'kit', name: 'Kit' },
            ],
          }
        : IN
    );
    const c = ctx(document.getElementById('main'));
    await F.renderFriendAlbum(c, 'f1');
    expect(c.main.querySelectorAll('.pa-tile img')).toHaveLength(2);
    expect(c.main.querySelectorAll('.pa-tile')[1].getAttribute('aria-label')).toContain('added from this Kiboto');
    expect(c.main.textContent).toContain('Room for added photos: 1 of 500 photos');
    c.main.querySelector('[data-fa-act="add"]').click();
    expect(c.pick).toHaveBeenCalled();
    api.post.mockResolvedValue({ job: 'j1' });
    await c.pick.mock.calls[0][1](['/mnt/poolb/Pictures/x.jpg']);
    expect(api.post).toHaveBeenCalledWith('/api/photos/friends/albums/f1/add', {
      paths: ['/mnt/poolb/Pictures/x.jpg'],
    });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Tasks window'), 'success');
    c.main.querySelector('[data-fa-act="people"]').click();
    await vi.waitFor(() => expect(c.main.querySelector('[data-fa-people]')).not.toBeNull());
    const form = c.main.querySelector('[data-fa-people]');
    expect(form.querySelector('[data-fa-user="den"]').checked).toBe(true);
    form.querySelector('[data-fa-user="kit"]').checked = true;
    api.patch.mockResolvedValue({});
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalled());
    expect(api.patch.mock.calls[0]).toEqual([
      '/api/photos/friends/albums/f1',
      { members: ['den', 'kit'], everyone: false, level: 'add' },
    ]);
  });

  it('look only: no Add photos, and add is off in Who sees it when the friend shares to look', async () => {
    const view = { ...IN, level: 'view', theirs: 'view', ours: 'view', room: {} };
    api.get.mockImplementation(async (url) => (url === '/api/photos/invitees' ? { users: [] } : view));
    const c = ctx(document.getElementById('main'));
    await F.renderFriendAlbum(c, 'f1');
    expect(c.main.querySelector('[data-fa-act="add"]')).toBeNull();
    c.main.querySelector('[data-fa-act="people"]').click();
    await vi.waitFor(() => expect(c.main.querySelector('input[value="add"]').disabled).toBe(true));
    expect(c.main.textContent).toContain('attic shares this album to look at only.');
  });

  it('says the box is away, and what an administrator who sees nothing yet does', async () => {
    api.get.mockResolvedValue({ ...IN, away_since: 9, sees: false, items: [] });
    const c = ctx(document.getElementById('main'));
    await F.renderFriendAlbum(c, 'f1');
    expect(c.main.textContent).toContain('attic can’t be reached just now');
    expect(c.main.textContent).toContain('until you pick its people');
    api.get.mockRejectedValue({ body: { error: 'fedalb_away' } });
    await F.renderFriendAlbum(c, 'f1');
    expect(c.main.querySelector('[role="alert"]').textContent).toContain('can’t be reached');
  });
});

describe('a friend’s photo, opened', () => {
  it('shows the screen-size copy, moves, and takes out only this box’s own photo', async () => {
    const changed = vi.fn();
    const v = F.openFriendViewer(IN, 0, changed);
    const root = document.querySelector('.pa-fa-vw');
    const img = root.querySelector('[data-fv-img]');
    expect(img.getAttribute('src')).toBe(`/api/photos/friends/albums/f1/photo/${'a'.repeat(20)}?s=1`);
    expect(root.querySelector('[data-fv="out"]').hidden).toBe(true);
    expect(root.querySelector('[data-fv="prev"]').hasAttribute('hidden')).toBe(true);
    root.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    expect(img.getAttribute('src')).toContain('b'.repeat(20));
    expect(root.querySelector('[data-fv-when]').textContent).toBe('2 of 2');
    const out = root.querySelector('[data-fv="out"]');
    expect(out.hidden).toBe(false);
    out.click();
    expect(showDangerConfirm).toHaveBeenCalled();
    api.post.mockResolvedValue({ removed: 1 });
    await showDangerConfirm.mock.calls[0][2]();
    expect(api.post).toHaveBeenCalledWith('/api/photos/friends/albums/f1/remove', { items: ['b'.repeat(20)] });
    expect(changed).toHaveBeenCalled();
    expect(document.querySelector('.pa-fa-vw')).toBeNull();
    expect(v).not.toBeNull();
  });

  it('closes with Escape and goes nowhere without a window', () => {
    F.openFriendViewer(IN, 1, vi.fn());
    const root = document.querySelector('.pa-fa-vw');
    root.querySelector('[data-fv-go="0"]').click();
    expect(root.querySelector('[data-fv-img]').getAttribute('src')).toContain('a'.repeat(20));
    root.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(document.querySelector('.pa-fa-vw')).toBeNull();
    expect(F.openFriendViewer(IN, 0, vi.fn(), null)).toBeNull();
  });

  it('words for rooms and levels', () => {
    expect(F.roomText(ROOMS[0])).toMatch(/^Up to 100 photos, /);
    expect(F.levelText({ sees: true, level: 'view' })).toBe('You can look at the photos');
    expect(F.suggestedFolder({ days: [] })).toBe('');
  });
});
