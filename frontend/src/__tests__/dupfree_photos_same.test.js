/** D3: Photos that look the same, a view of Photos: Kib's look-alike photos as sets, one kept and
 *  the others moved to the recycle bin through the same checked request as File Explorer's. */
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
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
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

const GROUPS = {
  total_groups: 1,
  groups: [
    {
      kind: 'photo',
      id: 'g1',
      wasted_bytes: 1_500_000,
      files: [
        { file_id: 1, path: '/mnt/user/photos/beach.jpg', name: 'beach.jpg', size: 3_000_000, mtime_ns: 2e18 },
        {
          file_id: 2,
          path: '/mnt/user/backup/beach small.jpg',
          name: 'beach small.jpg',
          size: 1_500_000,
          mtime_ns: 1e18,
        },
      ],
    },
  ],
};

async function openSame(overview = { index: true, photos: 2, is_admin: false }) {
  answers['/api/photos/overview'] = overview;
  answers['/api/photos/timeline'] = { total: 0, next_offset: null, days: [] };
  answers['/api/photos/faces'] = { enabled: false };
  answers['/api/media/duplicates'] = GROUPS;
  const win = await app.openPhotos();
  /** @type {HTMLElement} */ (win.querySelector('[data-view="same"]')).click();
  await vi.waitFor(() => expect(win.querySelector('.pa-same')).not.toBeNull());
  return win;
}

beforeEach(() => {
  answers = {};
  calls.length = 0;
  document.body.innerHTML = '';
  app.S.view = 'timeline'; // each test opens Photos as it first opens, then picks the view
});
afterEach(() => {
  delete window.DockManager;
});

describe('Photos that look the same', () => {
  it('is a view of its own in the sidebar, read from the index (photos only)', async () => {
    expect(app.VIEWS).toContain('same');
    const win = await openSame();
    expect(win.querySelector('[data-view="same"]').textContent).toContain('Look-alikes'); // short in the sidebar
    expect(win.querySelector('.pa-title').textContent).toBe('Photos that look the same');
    expect(calls.some(([m, url]) => m === 'GET' && url === '/api/media/duplicates?kind=photo&limit=200')).toBe(true);
    const view = win.querySelector('.pa-same');
    expect(view.textContent).toContain('/mnt/user/backup');
    expect([...view.querySelectorAll('img.dup-thumb')].map((i) => i.getAttribute('src'))).toEqual([
      '/api/media/thumbnail/1',
      '/api/media/thumbnail/2',
    ]);
    const kept = /** @type {HTMLInputElement} */ (view.querySelector('input[data-dup-keep="g1"]:checked'));
    expect(kept.value).toBe('/mnt/user/backup/beach small.jpg'); // the oldest at first
  });

  it('keeps the photo chosen and moves the others through the checked request', async () => {
    const win = await openSame();
    /** @type {HTMLInputElement} */ (win.querySelector('input[value="/mnt/user/photos/beach.jpg"]')).checked = true;
    answers['POST /api/fs/duplicates/bin'] = {
      status: 'ok',
      moved: 1,
      freed_bytes: 1_500_000,
      results: [{ path: '/mnt/user/backup/beach small.jpg', ok: true }],
    };
    /** @type {HTMLElement} */ (win.querySelector('[data-dup-move="g1"]')).click();
    await vi.waitFor(() => expect(win.querySelector('.dup-group')).toBeNull());
    expect(calls.find(([m]) => m === 'POST')).toEqual([
      'POST',
      '/api/fs/duplicates/bin',
      { source: 'photos', sets: [{ keep: '/mnt/user/photos/beach.jpg', move: ['/mnt/user/backup/beach small.jpg'] }] },
    ]);
    expect(win.querySelector('.pa-view').textContent).toContain('No photos that look the same');
  });

  it('shows a guest the sets without a button that could only be refused', async () => {
    const win = await openSame({ index: true, photos: 2, can_album: false });
    expect(win.querySelector('.dup-group')).not.toBeNull();
    expect(win.querySelector('[data-dup-move]')).toBeNull();
  });

  it('a group of re-saved copies says each copy its own size', () => {
    const s = same.asSet(GROUPS.groups[0]);
    expect(s.size).toBe(0);
    expect(s.files.map((f) => [f.newest, f.oldest])).toEqual([
      [true, false],
      [false, true],
    ]);
  });
});
