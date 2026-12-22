/** A map of one folder (Photos' Folders view: Map) and the people in a photo, shared by Photos'
 *  viewer and the Files picture viewer's info panel (photos-app/faces-block.js). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`] ?? answers[path];
  if (found instanceof Error) throw found;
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
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: vi.fn() }));
vi.mock('../components/photos-app/viewer.js', () => ({ openViewer: vi.fn() }));

const { photosApi } = await import('../components/photos-app/api.js');
const app = await import('../components/photos-app/photos-app.js');
const faces = await import('../components/photos-app/faces-block.js');
const { renderInspector } = await import('../components/image-viewer/info-panel.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const view = () => /** @type {HTMLElement} */ (document.querySelector('[data-pa-view]'));
const TRIP = '/mnt/user/Photos/Trips';
const photo = (n) => ({ path: `${TRIP}/p${n}.jpg`, name: `p${n}.jpg`, file_id: n, thumb: true, mtime: 1700000000 });
const folderAnswer = (found = 3) => ({
  path: TRIP,
  crumbs: [
    { name: 'Photos', path: '/mnt/user/Photos' },
    { name: 'Trips', path: TRIP },
  ],
  folders: [],
  state: 'ready',
  found,
  total: 1,
  next_offset: null,
  days: [{ date: '2024-05-02', count: 1, items: [photo(1)] }],
});
const POINTS = [{ key: '20:3', lat: 41.9, lon: 12.5, count: 2, place: 'Rome', country: 'Italy', months: ['2024-05'] }];

beforeEach(() => {
  calls.length = 0;
  answers = {
    '/api/photos/overview': { index: true, photos: 3, is_admin: true, can_link: true, can_name: true, me: 'ann' },
    '/api/photos/timeline/months': { total: 0, months: [] },
    '/api/photos/timeline': { total: 0, next_offset: null, days: [] },
    '/api/photos/folders': folderAnswer(),
  };
  document.body.innerHTML = '';
  app.S.view = 'timeline';
  app.S.pick = null;
  app.S.folder = '';
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true, json: async () => ({ rings: [] }) }))
  );
});

describe('server calls', () => {
  it('asks for a map and a place of one folder, and for the people of a photo by its path', async () => {
    answers['/api/photos/map'] = { points: [] };
    answers['/api/photos/album'] = { days: [] };
    answers['/api/photos/photo-people'] = { people: [] };
    await photosApi.map();
    await photosApi.map(TRIP);
    await photosApi.album('cell', '1:2', 0, TRIP);
    await photosApi.album('cell', '1:2');
    await photosApi.photoPeopleAt('/mnt/user/a b.jpg');
    expect(calls.map((c) => c[1])).toEqual([
      '/api/photos/map',
      '/api/photos/map?folder=%2Fmnt%2Fuser%2FPhotos%2FTrips',
      '/api/photos/album?kind=cell&key=1%3A2&offset=0&limit=300&folder=%2Fmnt%2Fuser%2FPhotos%2FTrips',
      '/api/photos/album?kind=cell&key=1%3A2&offset=0&limit=300',
      '/api/photos/photo-people?path=%2Fmnt%2Fuser%2Fa%20b.jpg',
    ]);
  });
});

describe('a map of one folder', () => {
  it('opens from the folder, shows only its places, and goes back to the folder', async () => {
    await import('../components/photos-app/map-view.js'); // Map's own chunk, loaded
    answers['/api/photos/map'] = { points: POINTS, folder: TRIP };
    answers['/api/photos/album'] = {
      total: 2,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 2, items: [photo(1), photo(2)] }],
    };
    await app.openPhotos({ folder: TRIP });
    await vi.waitFor(() => expect(view().querySelector('[data-pa-folder-map]')).not.toBeNull());
    expect(view().querySelector('[data-pa-folder-map]').textContent).toBe('Map');
    view().querySelector('[data-pa-folder-map]').click();
    await vi.waitFor(() => expect(view().querySelector('[data-pa-map]')).not.toBeNull());
    expect(calls.map((c) => c[1])).toContain('/api/photos/map?folder=%2Fmnt%2Fuser%2FPhotos%2FTrips');
    expect(view().querySelector('.pa-title').textContent).toMatch(/^Map of Trips 2 photos in 1 place/);
    // Folders stays the view picked: the map is the folder's own
    expect(app.S.view).toBe('folders');
    expect(document.querySelector('[data-view="folders"]').getAttribute('aria-current')).toBe('page');
    // the strip and Show all ask for the place's photos in this folder only
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-map-ph')).toHaveLength(2));
    expect(calls.at(-1)[1]).toContain('folder=%2Fmnt%2Fuser%2FPhotos%2FTrips');
    view().querySelector('[data-map-show-all]').click();
    await vi.waitFor(() => expect(view().querySelector('[data-pa-back]')).not.toBeNull());
    expect(calls.at(-1)[1]).toContain('kind=cell&key=20%3A3');
    expect(calls.at(-1)[1]).toContain('folder=%2Fmnt%2Fuser%2FPhotos%2FTrips');
    // Back from the place's photos: the folder's map again, as it was left
    view().querySelector('[data-pa-back]').click();
    await vi.waitFor(() => expect(view().querySelector('[data-map-back]')).not.toBeNull());
    expect(view().querySelector('[data-map-row="20:3"]').getAttribute('aria-pressed')).toBe('true');
    // Back from the map: the folder
    const before = calls.length;
    view().querySelector('[data-map-back]').click();
    await vi.waitFor(() => expect(view().querySelector('[data-pa-folder-map]')).not.toBeNull());
    expect(
      calls.slice(before).some((c) => c[1].startsWith('/api/photos/folders?path=%2Fmnt%2Fuser%2FPhotos%2FTrips'))
    ).toBe(true);
  });

  it('says when no photo in the folder has a location, with a way back', async () => {
    await import('../components/photos-app/map-view.js');
    answers['/api/photos/map'] = { points: [], folder: TRIP };
    await app.openPhotos({ folder: TRIP });
    await vi.waitFor(() => expect(view().querySelector('[data-pa-folder-map]')).not.toBeNull());
    view().querySelector('[data-pa-folder-map]').click();
    await vi.waitFor(() => expect(view().textContent).toContain('No photo in this folder has a location yet.'));
    expect(view().querySelector('.pa-title').textContent).toBe('Map of Trips');
    view().querySelector('[data-map-back]').click();
    await vi.waitFor(() => expect(view().querySelector('[data-pa-folder-map]')).not.toBeNull());
  });

  it('has no Map button at the top of Folders or in a folder with no photos below it', async () => {
    answers['/api/photos/folders'] = folderAnswer(0);
    await app.openPhotos({ folder: TRIP });
    await vi.waitFor(() => expect(view().querySelector('.pa-crumbs')).not.toBeNull());
    expect(view().querySelector('[data-pa-folder-map]')).toBeNull();
    answers['/api/photos/folders'] = { path: '', crumbs: [], folders: [], state: 'ready', found: 0, days: [] };
    view().querySelector('[data-crumb=""]').click();
    await flush();
    expect(view().querySelector('[data-pa-folder-map]')).toBeNull();
  });

  it('a folder map keeps its own view: another folder starts afresh, the whole map keeps its own', async () => {
    const mv = await import('../components/photos-app/map-view.js');
    answers['/api/photos/map'] = (url) => ({
      points: url.includes('folder=')
        ? POINTS
        : [{ ...POINTS[0], key: '9:9', place: 'Sydney', lat: -33.9, lon: 151.2 }],
    });
    answers['/api/photos/album'] = { total: 0, next_offset: null, days: [] };
    const main = document.createElement('div');
    document.body.append(main);
    const ctx = { main, turn: () => 1, isCurrent: () => true, showList: vi.fn() };
    await mv.renderMap(ctx, 1, { folder: TRIP, name: 'Trips' });
    expect(main.querySelector('[data-map-row="20:3"]').getAttribute('aria-pressed')).toBe('true');
    await mv.renderMap(ctx, 1);
    expect(main.querySelector('[data-map-back]')).toBeNull();
    expect(main.querySelector('[data-map-row="9:9"]').getAttribute('aria-pressed')).toBe('true');
    await mv.renderMap(ctx, 1, { folder: `${TRIP}/2024`, name: '2024' });
    expect(main.querySelector('.pa-title').textContent).toMatch(/^Map of 2024/);
    main.querySelector('[data-map-show-all]').click();
    expect(ctx.showList.mock.calls[0][2].back).toBeTypeOf('function');
    await ctx.showList.mock.calls[0][1](0);
    expect(calls.at(-1)[1]).toContain('folder=%2Fmnt%2Fuser%2FPhotos%2FTrips%2F2024');
  });
});

describe('the people in a photo', () => {
  it('draws each face cut from the photo, named or Unnamed, and Add a name only when asked', () => {
    const box = document.createElement('div');
    const people = [
      { person_id: 1, name: 'Sam', box: [0.4, 0.2, 0.2, 0.2] },
      { person_id: 2, name: '', box: null },
    ];
    box.innerHTML = String(faces.facesHtml(people, 9));
    faces.paintFaces(box);
    expect([...box.querySelectorAll('.pa-vi-pname')].map((e) => e.textContent)).toEqual(['Sam', 'Unnamed']);
    const face = /** @type {HTMLElement} */ (box.querySelector('.pa-vi-face'));
    expect(face.style.backgroundImage).toContain('/api/media/thumbnail/9');
    expect(face.style.backgroundSize).toBe(faces.faceFit([0.4, 0.2, 0.2, 0.2]).size);
    expect(box.querySelector('[data-vi-name]')).toBeNull();
    box.innerHTML = String(faces.facesHtml(people, 9, true));
    expect(box.querySelector('[data-vi-name="2"]').textContent).toContain('Add a name');
    box.innerHTML = String(faces.facesHtml(people, ''));
    faces.paintFaces(box);
    expect(/** @type {HTMLElement} */ (box.querySelector('.pa-vi-face')).style.backgroundImage).toBe('');
  });

  it('finds the people by path: none for a photo the index does not know', async () => {
    answers['/api/photos/photo-people'] = { enabled: true, file_id: 9, people: [{ person_id: 1, name: 'Sam' }] };
    expect(await faces.peopleAt('/mnt/user/Photos/a.jpg')).toEqual({
      fileId: 9,
      people: [{ person_id: 1, name: 'Sam' }],
    });
    answers['/api/photos/photo-people'] = { enabled: true, file_id: null, people: [] };
    expect(await faces.peopleAt('/x.jpg')).toEqual({ fileId: null, people: [] });
    answers['/api/photos/photo-people'] = { enabled: false, people: [] };
    expect(await faces.peopleAt('/x.jpg')).toEqual({ fileId: null, people: [] });
  });

  it("puts them in the Files picture viewer's info panel, after what Kib sees", () => {
    const el = document.createElement('div');
    const people = [{ person_id: 1, name: 'Sam', box: [0.4, 0.2, 0.2, 0.2] }];
    const paint = vi.fn();
    renderInspector(el, {
      meta: { path: '/mnt/user/Photos/a.jpg', exif: {} },
      insights: { caption: 'A walk' },
      people: { html: faces.facesHtml(people, 9), paint },
    });
    const sec = /** @type {HTMLElement} */ (el.querySelector('.iv-people'));
    expect(sec.querySelector('.quicklook-section-title').textContent).toBe('People');
    expect(sec.querySelector('.pa-vi-pname').textContent).toBe('Sam');
    expect(paint).toHaveBeenCalledWith(sec);
    const titles = [...el.querySelectorAll('.quicklook-section-title')].map((e) => e.textContent);
    expect(titles.indexOf('People')).toBe(titles.indexOf('What Kib sees') + 1);
    renderInspector(el, { meta: { path: '/x.jpg', exif: {} }, people: null });
    expect(el.querySelector('.iv-people')).toBeNull();
  });
});
