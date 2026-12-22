/** D3: Look-alikes, a view of Photos: Kib's look-alike photos as cards of sets, one kept and the
 *  others moved to the Bin through the same checked request as File Explorer's, after one question. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

let answers = {};
const calls = [];
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const found = answers[`${method} ${url.split('?')[0]}`] ?? answers[url.split('?')[0]];
  return typeof found === 'function' ? found(url, body) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer('GET', url),
    put: (url, body) => answer('PUT', url, body),
    post: (url, body) => answer('POST', url, body),
    delete: (url) => answer('DELETE', url),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

const app = await import('../components/photos-app/photos-app.js');
const same = await import('../components/photos-app/look-alike.js');
const toast = await import('../toast.js');

const photo = (id, path, size, extra = {}) => ({
  file_id: id,
  path,
  name: path.split('/').pop(),
  size,
  mtime_ns: 2e18,
  thumb: true,
  thumb_edge: 512,
  width: 4000,
  height: 3000,
  taken_at: '2025-07-12T10:21:00',
  may_move: true,
  ...extra,
});
const GROUPS = {
  total_groups: 1,
  wasted_bytes: 1_500_000,
  groups: [
    {
      kind: 'photo',
      id: 'a1b2c3d4e5f60718',
      wasted_bytes: 1_500_000,
      keep: '/mnt/user/photos/Holidays/beach.jpg',
      files: [
        photo(1, '/mnt/user/photos/Holidays/beach.jpg', 3_000_000),
        photo(2, '/mnt/user/backup/Phone/beach small.jpg', 1_500_000, {
          width: 1000,
          height: 750,
          mtime_ns: 1e18,
          taken_at: '2025-07-14T08:00:00',
        }),
      ],
    },
  ],
};
const group = (n, extra = {}) => ({
  kind: 'photo',
  id: `00000000000000${String(n).padStart(2, '0')}`,
  wasted_bytes: 1000 - n,
  keep: `/mnt/user/p/${n}/a.jpg`,
  files: [photo(100 + n, `/mnt/user/p/${n}/a.jpg`, 2000), photo(200 + n, `/mnt/user/p/${n}/b.jpg`, 1000 - n)],
  ...extra,
});

async function openSame(overview = { index: true, photos: 2, is_admin: false }, groups = GROUPS) {
  answers['/api/photos/overview'] = overview;
  answers['/api/photos/timeline'] = { total: 0, next_offset: null, days: [] };
  answers['/api/photos/faces'] = { enabled: false };
  answers['/api/media/duplicates'] = groups;
  const win = await app.openPhotos();
  /** @type {HTMLElement} */ (win.querySelector('[data-view="same"]')).click();
  await vi.waitFor(() => expect(win.querySelector('.pa-la-view')).not.toBeNull());
  return win;
}
// the question waits for the Bin's own rule (how many days it keeps things, A11-UX-7)
const asked = () => vi.waitFor(() => expect(toast.showConfirmToast).toHaveBeenCalled());
const confirmed = async () => {
  await asked();
  return toast.showConfirmToast.mock.calls.at(-1)[2]();
};

beforeEach(() => {
  answers = {};
  calls.length = 0;
  vi.clearAllMocks();
  document.body.innerHTML = '';
  app.S.view = 'timeline'; // each test opens Photos as it first opens, then picks the view
});
afterEach(() => {
  delete window.DockManager;
});

describe('Look-alikes', () => {
  it('is a view of its own: a header with the totals and one card per set, read from the index a page at a time', async () => {
    expect(app.VIEWS).toContain('same');
    const win = await openSame();
    expect(win.querySelector('[data-view="same"]').textContent).toContain('Look-alikes');
    // the totals sit beside the title, as on the other Photos pages (Albums, Map)
    expect(win.querySelector('.pa-title').firstChild.textContent.trim()).toBe('Look-alikes');
    expect(win.querySelector('.pa-title .pa-al-sum.pa-la-line')).not.toBeNull();
    expect(win.querySelector('.pa-la-line').textContent).toBe('Sets: 1 · 1.4 MB can be freed');
    expect(win.querySelector('[data-la-all]').textContent).toBe('Keep the suggested ones in all sets');
    expect(calls.some(([m, url]) => m === 'GET' && url === '/api/media/duplicates?kind=photo&offset=0&limit=30')).toBe(
      true
    );
    const card = win.querySelector('.dup-card');
    expect(card.querySelector('.dup-card-title').textContent).toBe('beach.jpg'); // the one suggested
    expect([...card.querySelectorAll('.dup-pic img')].map((i) => i.getAttribute('src'))).toEqual([
      '/api/media/thumbnail/1?v=512',
      '/api/media/thumbnail/2?v=512',
    ]);
    const folder = /** @type {HTMLElement} */ (card.querySelector('.dup-folder'));
    expect([folder.textContent, folder.title]).toEqual(['photos/Holidays', '/mnt/user/photos/Holidays']);
    expect(card.textContent).toContain('4000 × 3000');
    const items = [...card.querySelectorAll('.dup-item')];
    expect(items.map((i) => [...i.querySelectorAll('.dup-mark')].map((m) => m.textContent))).toEqual([
      ['Larger', 'Older'],
      [],
    ]);
    const kept = /** @type {HTMLElement} */ (card.querySelector('[data-dup-pick][aria-pressed="true"]'));
    expect(kept.dataset.path).toBe('/mnt/user/photos/Holidays/beach.jpg');
    expect(kept.textContent).toBe('Keep');
    expect([...card.querySelectorAll('.dup-card-acts button')].map((b) => b.textContent.trim())).toEqual([
      'Keep this one',
      'Not look-alikes',
      'Open',
    ]);
  });

  it('keeps the picture picked: the others go to the Bin after one plain question, with Undo', async () => {
    const win = await openSame();
    /** @type {HTMLElement} */ (
      win.querySelector('[data-dup-pick][data-path="/mnt/user/backup/Phone/beach small.jpg"]')
    ).click();
    expect(win.querySelectorAll('.dup-item.is-keep').length).toBe(1);
    answers['POST /api/fs/duplicates/bin'] = {
      status: 'ok',
      moved: 1,
      freed_bytes: 3_000_000,
      results: [{ path: '/mnt/user/photos/Holidays/beach.jpg', ok: true, size: 3_000_000, trash_id: 't9' }],
    };
    /** @type {HTMLElement} */ (win.querySelector('[data-dup-move]')).click();
    await asked();
    const [title, msg] = toast.showConfirmToast.mock.calls.at(-1);
    expect(title).toBe('Move to the Bin?');
    expect(msg).toBe(
      'Pictures to move to the Bin: 1 (2.9 MB). The Bin keeps them for 30 days, or less if it gets full, so you can put them back. The picture you keep in each set stays.'
    );
    await confirmed();
    await vi.waitFor(() => expect(win.querySelector('.dup-card')).toBeNull());
    expect(calls.find(([m]) => m === 'POST')).toEqual([
      'POST',
      '/api/fs/duplicates/bin',
      {
        source: 'photos',
        sets: [{ keep: '/mnt/user/backup/Phone/beach small.jpg', move: ['/mnt/user/photos/Holidays/beach.jpg'] }],
      },
    ]);
    expect(win.querySelector('.pa-view').textContent).toContain('No photos that look the same');
    const [said, undo, act] = toast.showActionToast.mock.calls.at(-1);
    expect([said, undo]).toEqual(['Moved to the Bin: 2.9 MB is freed when the Bin is emptied', 'Undo']);
    answers['POST /api/fs/trash/restore'] = { ok: true };
    await act();
    expect(
      calls.some(([m, url, body]) => m === 'POST' && url === '/api/fs/trash/restore' && body.item_id === 't9')
    ).toBe(true);
    await vi.waitFor(() => expect(win.querySelector('.dup-card')).not.toBeNull()); // read again
  });

  it('keeps the suggested ones in every set, pages not shown yet included, asking once', async () => {
    const first = { total_groups: 32, wasted_bytes: 9999, groups: Array.from({ length: 30 }, (_, i) => group(i)) };
    answers['/api/media/duplicates'] = (url) =>
      url.includes('offset=0') ? first : { total_groups: 32, groups: [group(30), group(31)] };
    const win = await openSame(undefined, answers['/api/media/duplicates']);
    expect(win.querySelectorAll('.dup-card').length).toBe(30);
    expect(win.querySelector('[data-la-more]').textContent).toBe('Show more (30 of 32)');
    /** @type {HTMLElement} */ (
      win.querySelector('[data-dup-pick="0000000000000003"][data-path="/mnt/user/p/3/b.jpg"]')
    ).click();
    /** @type {HTMLElement} */ (win.querySelector('[data-la-all]')).click();
    await vi.waitFor(() => expect(toast.showConfirmToast).toHaveBeenCalled());
    expect(calls.some(([, url]) => url === '/api/media/duplicates?kind=photo&offset=30&limit=200')).toBe(true);
    expect(toast.showConfirmToast.mock.calls.at(-1)[1]).toContain('Pictures to move to the Bin: 32 (');
    answers['POST /api/fs/duplicates/bin'] = { status: 'ok', moved: 0, freed_bytes: 0, results: [] };
    await confirmed();
    const sent = calls.find(([m]) => m === 'POST')[2].sets;
    expect(sent.length).toBe(32);
    expect(sent[3]).toEqual({ keep: '/mnt/user/p/3/b.jpg', move: ['/mnt/user/p/3/a.jpg'] }); // the pick stays
    expect(sent[31]).toEqual({ keep: '/mnt/user/p/31/a.jpg', move: ['/mnt/user/p/31/b.jpg'] });
  });

  it('Show more adds the next page and keeps the picks made', async () => {
    const first = { total_groups: 31, groups: Array.from({ length: 30 }, (_, i) => group(i)) };
    answers['/api/media/duplicates'] = (url) =>
      url.includes('offset=0') ? first : { total_groups: 31, groups: [group(30)] };
    const win = await openSame(undefined, answers['/api/media/duplicates']);
    /** @type {HTMLElement} */ (
      win.querySelector('[data-dup-pick="0000000000000001"][data-path="/mnt/user/p/1/b.jpg"]')
    ).click();
    /** @type {HTMLElement} */ (win.querySelector('[data-la-more]')).click();
    await vi.waitFor(() => expect(win.querySelectorAll('.dup-card').length).toBe(31));
    expect(calls.some(([, url]) => url === '/api/media/duplicates?kind=photo&offset=30&limit=30')).toBe(true);
    expect(win.querySelector('[data-la-more]')).toBeNull();
    expect(
      /** @type {HTMLElement} */ (win.querySelector('[data-dup-pick="0000000000000001"][aria-pressed="true"]')).dataset
        .path
    ).toBe('/mnt/user/p/1/b.jpg');
  });

  it('Not look-alikes hides the set for this person, with Undo', async () => {
    const win = await openSame();
    answers['POST /api/photos/look-alikes/hide'] = { status: 'ok', hidden: 1 };
    /** @type {HTMLElement} */ (win.querySelector('[data-dup-notalike]')).click();
    await vi.waitFor(() => expect(win.querySelector('.dup-card')).toBeNull());
    expect(calls.find(([m]) => m === 'POST')).toEqual([
      'POST',
      '/api/photos/look-alikes/hide',
      { id: 'a1b2c3d4e5f60718', hidden: true },
    ]);
    const [said, undo, act] = toast.showActionToast.mock.calls.at(-1);
    expect([said, undo]).toEqual(['Hidden from your Look-alikes', 'Undo']);
    await act();
    expect(calls.at(-2)).toEqual(['POST', '/api/photos/look-alikes/hide', { id: 'a1b2c3d4e5f60718', hidden: false }]);
    await vi.waitFor(() => expect(win.querySelector('.dup-card')).not.toBeNull());
  });

  it('a picture the person may not change stays, said in words; a set with nothing to move has its button off', async () => {
    const ro = structuredClone(GROUPS);
    ro.groups[0].files[1].may_move = false;
    const win = await openSame(undefined, ro);
    expect(win.querySelector('.dup-ro').textContent).toBe('You may not change this folder');
    const move = /** @type {HTMLButtonElement} */ (win.querySelector('[data-dup-move]'));
    expect(move.disabled).toBe(true);
    expect(move.title).toBe('You may not change this folder');
    /** @type {HTMLElement} */ (
      win.querySelector('[data-dup-pick][data-path="/mnt/user/backup/Phone/beach small.jpg"]')
    ).click();
    expect(move.disabled).toBe(false); // keeping the read-only one, the other may go
    expect(move.title).toBe('');
  });

  it('Open shows the set in the viewer at the picture kept', async () => {
    const win = await openSame();
    /** @type {HTMLElement} */ (win.querySelector('[data-dup-openset]')).click();
    await vi.waitFor(() => expect(win.querySelector('.pa-vw')).not.toBeNull());
  });

  it('a picture pressed opens in the viewer', async () => {
    const win = await openSame();
    /** @type {HTMLElement} */ (win.querySelectorAll('.dup-pic.is-open img')[1]).click();
    await vi.waitFor(() => expect(win.querySelector('.pa-vw')).not.toBeNull());
  });

  it('shows a guest the sets without picks or a button that could only be refused', async () => {
    const win = await openSame({ index: true, photos: 2, can_album: false });
    expect(win.querySelector('.dup-card')).not.toBeNull();
    expect(win.querySelector('[data-dup-move]')).toBeNull();
    expect(win.querySelector('[data-dup-pick]')).toBeNull();
    expect(win.querySelector('[data-la-all]')).toBeNull();
  });

  it('says so when there are none', async () => {
    const win = await openSame(undefined, { total_groups: 0, groups: [] });
    expect(win.querySelector('.pa-view').textContent).toContain('No photos that look the same');
  });

  it('a set says what the index saw of each picture', () => {
    const s = same.asSet(GROUPS.groups[0]);
    expect(s.size).toBe(0);
    expect(s.keep).toBe('/mnt/user/photos/Holidays/beach.jpg');
    expect(s.files.map((f) => [f.newest, f.oldest, f.width, f.may_move])).toEqual([
      [true, false, 4000, true],
      [false, true, 1000, true],
    ]);
  });
});
