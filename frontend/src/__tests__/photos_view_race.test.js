/** The Photos app's views: a slow, older view that answers late never draws over the one picked. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

let answers = {};
const answer = async (url) => {
  const found = answers[url.split('?')[0]];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found(url) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer(url),
    put: (url) => answer(url),
    post: (url) => answer(url),
    delete: (url) => answer(url),
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: vi.fn() }));

const app = await import('../components/photos-app/photos-app.js');
await import('../components/photos-app/map-view.js'); // Map's own chunk, loaded: the races are about answers

/** An answer that comes when the test says so. */
function later() {
  let open;
  const promise = new Promise((r) => {
    open = r;
  });
  return { promise, open: (v) => open(v) };
}
const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const view = () => /** @type {HTMLElement} */ (document.querySelector('[data-pa-view]'));
const nav = (v) => /** @type {HTMLElement} */ (document.querySelector(`[data-view="${v}"]`)).click();
const photo = (n) => ({ path: `/p/${n}.jpg`, name: `${n}.jpg`, file_id: n, thumb: true, mtime: 1700000000 });
const MAP = { points: [{ key: '20:3', lat: 41.9, lon: 12.5, count: 2, place: 'Rome' }] };

describe('Photos views that answer late', () => {
  beforeEach(async () => {
    document.body.innerHTML = '';
    app.S.view = 'timeline';
    app.S.pick = null;
    app.S.albums = null;
    answers = {
      '/api/photos/overview': { index: true, photos: 3, is_admin: true, can_name: true, me: 'ann' },
      '/api/photos/map': MAP,
      '/api/photos/timeline/months': { total: 1, months: [{ month: '2024-05', count: 1, places: [], covers: [] }] },
      '/api/photos/timeline': {
        total: 1,
        next_offset: null,
        days: [{ date: '2024-05-02', count: 1, items: [photo(1)] }],
      },
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, json: async () => ({ rings: [] }) }))
    ); // Map's outline
    await app.openPhotos();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.getActiveFmInstance;
  });

  it('Places (slow) then Map: the map stays, with Map marked', async () => {
    const slow = later();
    answers['/api/photos/albums'] = () => slow.promise;
    nav('places');
    nav('map');
    await flush();
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
    slow.open({ places: [{ key: 'it|rome', name: 'Rome', count: 2 }], things: [] });
    await flush();
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
    expect(view().querySelector('.pa-cards')).toBeNull();
    expect(document.querySelector('[data-view="map"]').getAttribute('aria-current')).toBe('page');
  });

  it('a late error of an older view is not shown over the new one', async () => {
    const slow = later();
    answers['/api/photos/on-this-day'] = () => slow.promise;
    nav('memories');
    nav('map');
    await flush();
    slow.open(Promise.reject(new Error('slow failure')));
    await flush();
    expect(view().textContent).not.toContain('slow failure');
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
  });

  it('People (slow) then Timeline, and the timeline (slow) then a folder', async () => {
    const faces = later();
    answers['/api/photos/faces'] = () => faces.promise;
    nav('people');
    nav('timeline');
    await flush();
    faces.open({ enabled: false });
    await flush();
    expect(view().querySelector('.pa-tile')).not.toBeNull();
    expect(view().textContent).not.toContain('People in photos is off');

    const list = later();
    answers['/api/photos/timeline/months'] = () => list.promise;
    answers['/api/photos/folders'] = { path: '', crumbs: [], folders: [], state: 'ready', found: 0, days: [] };
    nav('timeline');
    app.setView('folders'); // the Timeline | Folders switch
    list.open({ total: 1, months: [{ month: '2024-05', count: 1, places: [], covers: [] }] });
    await flush();
    expect(view().textContent).toContain('Photos has no folders to show yet');
    expect(view().querySelector('.pa-tile')).toBeNull();
  });

  it('Shared albums (slow) then Map; a month answering after a view change draws nothing', async () => {
    const albums = later();
    answers['/api/photos/shared-albums'] = () => albums.promise;
    nav('shared');
    nav('map');
    await flush();
    albums.open({ albums: [{ id: 'a1', name: 'Holiday', count: 1 }] });
    await flush();
    expect(view().textContent).not.toContain('Holiday');

    const more = later();
    answers['/api/photos/timeline'] = () => more.promise;
    nav('timeline');
    await flush();
    expect(view().querySelector('[data-pa-vt]')).not.toBeNull();
    nav('map');
    await flush();
    more.open({ total: 2, next_offset: null, days: [{ date: '2024-05-01', count: 1, items: [photo(3)] }] });
    await flush();
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
    expect(view().querySelector('.pa-tile')).toBeNull();
  });

  it('a view picked while the overview loads is kept', async () => {
    const ov = later();
    answers['/api/photos/overview'] = () => ov.promise;
    const opening = app.openPhotos({ view: 'timeline' });
    nav('map');
    await flush();
    ov.open({ index: true, photos: 3 });
    await opening;
    await flush();
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
    expect(document.querySelector('[data-view="map"]').getAttribute('aria-current')).toBe('page');
  });

  it('a view picked before the first overview came is drawn again with it (R5-11)', async () => {
    app.S.overview = null; // the first opening: nothing known yet
    const ov = later();
    answers['/api/photos/overview'] = () => ov.promise;
    const opening = app.openPhotos({ view: 'timeline' });
    nav('places'); // drawn without the overview: no empty-library note
    await flush();
    ov.open({ index: true, photos: 0 });
    await opening;
    await flush();
    expect(view().textContent).toContain('No photos you can open are in Photos yet'); // the empty library says so now
    expect(view().querySelector('[data-pa-add-folders]')).toBeNull(); // the overview has no administrator
    expect(document.querySelector('[data-view="places"]').getAttribute('aria-current')).toBe('page');
  });

  it('a second opening while the first loads draws once, from the second', async () => {
    const first = later();
    answers['/api/photos/overview'] = () => first.promise;
    const one = app.openPhotos({ view: 'timeline' });
    answers['/api/photos/overview'] = { index: true, photos: 3 };
    await app.openPhotos({ view: 'map' });
    await flush();
    first.open({ index: true, photos: 3 });
    await one;
    await flush();
    expect(view().querySelector('[data-pa-map]')).not.toBeNull();
  });
});
