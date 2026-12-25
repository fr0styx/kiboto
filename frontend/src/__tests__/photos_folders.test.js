/** Photos' Folders collection: in the sidebar, breadcrumbs, folder cards, scanning and sleeping drives. */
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
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
  showPromptToast: vi.fn(),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
const viewer = vi.fn();
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: viewer }));
// Photos' own viewer (photos_viewer.test.js has it): here a photo opened there counts like one in Quick Look
vi.mock('../components/photos-app/viewer.js', () => ({
  openViewer: (list, i) => viewer(list[i].path, list[i].name, null, list),
}));
const folders = await import('../components/photos-app/folders.js');
const app = await import('../components/photos-app/photos-app.js');
const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const photo = (n, extra = {}) => ({
  path: `/mnt/user/Photos/Trips/p${n}.jpg`,
  name: `p${n}.jpg`,
  file_id: n,
  thumb: true,
  mtime: 1700000000 + n,
  ...extra,
});
const TOP = {
  path: '',
  crumbs: [],
  folders: [
    { path: '/mnt/user/Photos', name: 'Photos', count: 3, cover: { file_id: 9, thumb: true, edge: 512 } },
    { path: '/mnt/user/Phone uploads', name: 'Phone uploads', count: 0, cover: null },
  ],
  state: 'ready',
  found: 0,
  total: 0,
  next_offset: null,
  days: [],
};
const TRIPS = (extra = {}) => ({
  path: '/mnt/user/Photos/Trips',
  crumbs: [
    { name: 'Photos', path: '/mnt/user/Photos' },
    { name: 'Trips', path: '/mnt/user/Photos/Trips' },
  ],
  folders: [],
  state: 'ready',
  found: 2,
  total: 2,
  next_offset: null,
  days: [{ date: '2024-05-02', count: 2, items: [photo(1), photo(2)] }],
  ...extra,
});
const byPath = (url) => {
  const path = new URL(url, 'http://x').searchParams.get('path') || '';
  if (path === '/mnt/user/Photos/Trips') return TRIPS();
  if (path === '/mnt/user/Photos')
    return {
      ...TRIPS({ path, crumbs: [{ name: 'Photos', path }], days: [], total: 0 }),
      folders: [{ path: '/mnt/user/Photos/Trips', name: 'Trips', count: 2, cover: { file_id: 1, thumb: false } }],
    };
  return TOP;
};
const view = () => document.querySelector('[data-pa-view]');
const overview = { index: true, photos: 3, is_admin: true, can_link: true, can_name: true, me: 'ann' };

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  document.body.innerHTML = '';
  app.S.view = 'timeline';
  app.S.pick = null;
  app.S.folder = '';
  answers = {
    '/api/photos/overview': overview,
    '/api/photos/timeline': {
      total: 1,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 1, items: [photo(1)] }],
    },
    '/api/photos/folders': byPath,
    'PUT /api/photos/settings/me': (url, body) => ({ me: body }),
  };
});

describe('the parts', () => {
  it('draws breadcrumbs from All folders down, the last one not a button', () => {
    const box = document.createElement('div');
    box.innerHTML = String(folders.crumbsHtml(TRIPS().crumbs));
    const buttons = [...box.querySelectorAll('[data-crumb]')];
    expect(buttons.map((b) => b.dataset.crumb)).toEqual(['', '/mnt/user/Photos']);
    expect(buttons[0].textContent).toBe('All folders');
    expect(box.querySelector('[aria-current="page"]').textContent).toBe('Trips');
  });

  it('draws folder cards with the cover from the index, or a plain card', () => {
    const box = document.createElement('div');
    box.innerHTML = String(folders.folderCardsHtml(TOP.folders));
    expect(box.querySelector('img').getAttribute('src')).toBe('/api/media/thumbnail/9?v=512&w=256');
    expect(box.querySelectorAll('.pa-card-blank')).toHaveLength(1);
    expect(box.textContent).toMatch(/3 photos/);
    expect(box.textContent).toMatch(/0 photos/);
  });

  it('says when Kib still reads a folder, with a count, or waits for its drive', () => {
    expect(String(folders.stateHtml({ state: 'scanning', found: 1 }))).toMatch(
      /Still looking through this folder\. Photos found so far: 1\./
    );
    expect(String(folders.stateHtml({ state: 'scanning' }))).toMatch(/Photos found so far: 0\./);
    expect(String(folders.stateHtml({ state: 'waiting' }))).toMatch(/when its drive is awake/);
    expect(String(folders.stateHtml({ state: 'ready' }))).toBe('');
    expect(String(folders.stateHtml({ state: 'asleep' }))).toBe('');
  });
});

describe('in the window', () => {
  it('has no "Pick a folder" any more and no Timeline | Folders switch: Folders is a collection', async () => {
    await app.openPhotos();
    expect(document.querySelector('[data-view="folder"]')).toBeNull();
    expect(document.body.textContent).not.toMatch(/Pick a folder/);
    expect(view().querySelector('[data-pa-mode]')).toBeNull();
    expect(document.querySelector('.pa-nav-coll [data-view="folders"]')).not.toBeNull();
  });

  it('opens Folders from the sidebar, walks down and back up by the breadcrumbs', async () => {
    await app.openPhotos({ view: 'timeline' });
    document.querySelector('[data-view="folders"]').click();
    await flush();
    expect(app.S.view).toBe('folders');
    expect(calls.some((c) => c[0] === 'PUT' && 'start' in (c[2] || {}))).toBe(false); // no switch saves "Start with"
    expect(document.querySelector('[data-view="folders"]').getAttribute('aria-current')).toBe('page');
    expect(document.querySelector('[data-view="timeline"]').getAttribute('aria-current')).toBeNull();
    expect(view().querySelector('.pa-title').textContent).toBe('All folders');
    expect(view().querySelector('.pa-crumbs')).toBeNull();

    view().querySelector('[data-folder="/mnt/user/Photos"]').click();
    await flush();
    view().querySelector('[data-folder="/mnt/user/Photos/Trips"]').click();
    await flush();
    expect(app.S.folder).toBe('/mnt/user/Photos/Trips');
    expect(view().querySelector('.pa-title').textContent).toBe('Trips');
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(2);
    view().querySelector('.pa-tile[data-i="1"]').click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalledWith(photo(2).path, 'p2.jpg', null, expect.any(Array)));

    view().querySelector('[data-crumb="/mnt/user/Photos"]').click();
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('Photos');
    view().querySelector('[data-crumb=""]').click();
    await flush();
    expect(app.S.folder).toBe('');

    // back to the Library (an old "timeline" link lands there too)
    document.querySelector('[data-view="timeline"]').click();
    await flush();
    expect(app.S.view).toBe('timeline');
    await app.openPhotos({ view: 'library' });
    expect(app.S.view).toBe('timeline');
  });

  it('the first open follows "Start with", and a folder asked for opens there', async () => {
    app.S.started = false;
    answers['/api/photos/overview'] = {
      ...overview,
      prefs: { start: 'folders', people: true, map: true, on_this_day: true },
    };
    await app.openPhotos();
    expect(app.S.view).toBe('folders');
    expect(view().querySelector('.pa-title').textContent).toBe('All folders');
    await app.openPhotos({ folder: '/mnt/user/Photos/Trips' });
    expect(app.S.view).toBe('folders');
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('Trips');
  });

  it('opens where the person left Folders, on any device, and keeps each folder walked to', async () => {
    app.S.started = false;
    const prefs = { start: 'folders', people: true, map: true, on_this_day: true, folder: '/mnt/user/Photos/Trips' };
    answers['/api/photos/overview'] = { ...overview, prefs };
    await app.openPhotos();
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('Trips');
    expect(calls.filter((c) => c[0] === 'PUT')).toEqual([]); // the folder it opened at is saved already
    view().querySelector('[data-crumb="/mnt/user/Photos"]').click();
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)).toEqual([
      'PUT',
      '/api/photos/settings/me',
      { folder: '/mnt/user/Photos' },
    ]);
    expect(app.S.prefs.folder).toBe('/mnt/user/Photos');
    // a save that fails loses only next time's folder
    answers['PUT /api/photos/settings/me'] = new Error('down');
    view().querySelector('[data-crumb=""]').click();
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('All folders');
    expect(toasts).toEqual([]);
  });

  it('a kept folder that is gone or no longer allowed opens the top without a word', async () => {
    app.S.started = false;
    const gone = Object.assign(new Error('nope'), { body: { error: 'not_a_photo_folder' } });
    answers['/api/photos/folders'] = (url) => {
      if (url.includes('path=%2F')) throw gone;
      return TOP;
    };
    const prefs = { start: 'folders', people: true, map: true, on_this_day: true, folder: '/mnt/user/Old' };
    answers['/api/photos/overview'] = { ...overview, prefs };
    await app.openPhotos();
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('All folders');
    expect(toasts).toEqual([]);
    expect(app.S.folder).toBe('');
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ folder: '' });
  });

  it('says when Kib still reads the folder, and shows a sleeping drive from the index without waking it', async () => {
    answers['/api/photos/folders'] = () =>
      TRIPS({ state: 'scanning', found: 5, days: [{ date: '', count: 1, items: [photo(1, { asleep: true })] }] });
    await app.openPhotos({ folder: '/mnt/user/Photos/Trips' });
    await flush();
    expect(view().textContent).toMatch(/Still looking through this folder\. Photos found so far: 5\./);
    expect(view().textContent).toMatch(/drive that is asleep/);
    expect(view().querySelector('.pa-tile img').getAttribute('src')).toBe('/api/media/thumbnail/1?w=256');
    // nothing but the index was asked: no file preview, no drive read
    expect(calls.every((c) => !String(c[1]).startsWith('/api/fs/'))).toBe(true);

    answers['/api/photos/folders'] = () => TRIPS({ state: 'scanning', found: 0, days: [], total: 0 });
    app.setView('folders');
    await flush();
    expect(view().textContent).toMatch(/No photos found here yet/);
    answers['/api/photos/folders'] = () => TRIPS({ state: 'ready', days: [], total: 0 });
    app.setView('folders');
    await flush();
    expect(view().textContent).toMatch(/No photos here/);
  });

  it('pages with Show more, and says when a page cannot be read', async () => {
    let fail = false;
    answers['/api/photos/folders'] = (url) => {
      if (url.includes('offset=0')) return TRIPS({ total: 4, next_offset: 2 });
      if (fail) throw new Error('index locked');
      return TRIPS({ days: [{ date: '2024-05-02', count: 1, items: [photo(3)] }], next_offset: 3 });
    };
    await app.openPhotos({ folder: '/mnt/user/Photos/Trips' });
    await flush();
    view().querySelector('[data-pa-more]').click();
    await flush();
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(3);
    expect(view().querySelectorAll('.pa-day')).toHaveLength(1); // a day cut by the page edge stays one day
    fail = true;
    const more = view().querySelector('[data-pa-more]');
    more.click();
    more.click(); // a second press while the first loads adds nothing
    await flush();
    expect(toasts.filter((x) => x[0] === 'index locked')).toEqual([['index locked', 'error']]);
  });

  it('a folder gone from Photos goes back to the top; other errors say so', async () => {
    const gone = Object.assign(new Error('nope'), { body: { error: 'not_a_photo_folder' } });
    answers['/api/photos/folders'] = (url) => {
      if (url.includes('path=%2F')) throw gone;
      return TOP;
    };
    await app.openPhotos({ folder: '/mnt/user/Old' });
    await flush();
    expect(toasts.at(-1)[1]).toBe('warn');
    expect(toasts.at(-1)[0]).toMatch(/not one Photos reads/);
    expect(app.S.folder).toBe('');
    expect(view().querySelector('.pa-title').textContent).toBe('All folders');

    answers['/api/photos/folders'] = new Error('index locked');
    app.setView('folders');
    await flush();
    expect(view().querySelector('[role="alert"]').textContent).toBe('index locked');
  });

  it('with no folder at all: administrators get Add a folder, others are told who chooses', async () => {
    answers['/api/photos/folders'] = { ...TOP, folders: [] };
    await app.openPhotos({ view: 'timeline' });
    app.setView('folders');
    await flush();
    expect(view().textContent).toMatch(/Add the folders that hold your photos/);
    const add = view().querySelector('[data-pa-add-folders]');
    expect(add).not.toBeNull();
    answers['/api/photos/overview'] = { ...overview, is_admin: false };
    await app.openPhotos({ view: 'timeline' });
    app.setView('folders');
    await flush();
    expect(view().textContent).toMatch(/An administrator chooses the folders Photos reads/);
    expect(view().querySelector('[data-pa-add-folders]')).toBeNull();
  });

  it('photos chosen for an album can be ticked in Folders too', async () => {
    await app.openPhotos({ view: 'timeline' });
    const done = vi.fn();
    app.pick('Choose photos for Summer', done);
    await flush();
    document.querySelector('[data-view="folders"]').click();
    await flush();
    expect(app.S.pick).not.toBeNull(); // the choice survives going to Folders
    app.S.folder = '/mnt/user/Photos/Trips';
    app.setView('folders');
    await flush();
    const tile = view().querySelector('.pa-tile[data-i="0"]');
    expect(tile.getAttribute('aria-pressed')).toBe('false');
    tile.click();
    expect(tile.getAttribute('aria-pressed')).toBe('true');
    document.querySelector('[data-pick-done]').click();
    expect(done).toHaveBeenCalledWith([photo(1).path]);
    expect(viewer).not.toHaveBeenCalledWith(photo(1).path, expect.anything(), null, expect.anything());
  });

  it('the empty library points to Folders and offers settings to administrators, others whom to ask', async () => {
    answers['/api/photos/overview'] = { ...overview, index: true, photos: 0 };
    await app.openPhotos({ view: 'timeline' });
    expect(view().textContent).toMatch(/Folders shows what Kib is still reading/);
    expect(view().querySelector('[data-pa-add-folders]')).not.toBeNull();
    expect(view().textContent).not.toMatch(/Ask an administrator/);
    answers['/api/photos/overview'] = { ...overview, index: true, photos: 0, is_admin: false };
    await app.openPhotos({ view: 'timeline' });
    expect(view().querySelector('[data-pa-add-folders]')).toBeNull();
    expect(view().textContent).toMatch(/Ask an administrator to add the folders/);
  });
});
