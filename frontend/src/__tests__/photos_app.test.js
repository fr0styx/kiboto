/** The Photos app: its server calls, the grid by day, people, shared albums and the window. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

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
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn((el) => (el.dataset.snapped = 'maximize')),
  restoreWindowSnap: vi.fn((el) => delete el.dataset.snapped),
}));
const viewer = vi.fn();
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: viewer }));
// Photos' own viewer (photos_viewer.test.js has it): here a photo opened there counts like one in Quick Look
vi.mock('../components/photos-app/viewer.js', () => ({
  openViewer: (list, i) => viewer(list[i].path, list[i].name, null, list),
}));

const { query, thumbUrl, errorText, photosApi } = await import('../components/photos-app/api.js');
const grid = await import('../components/photos-app/grid.js');
const people = await import('../components/photos-app/people.js');
const shared = await import('../components/photos-app/shared-albums.js');
const app = await import('../components/photos-app/photos-app.js');
const { worldMapPointsSvg } = await import('../components/image-viewer/world-map.js');
const toast = await import('../toast.js');
const dock = await import('../components/dock.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const photo = (n, extra = {}) => ({
  path: `/mnt/user/Photos/p${n}.jpg`,
  name: `p${n}.jpg`,
  file_id: n,
  thumb: true,
  mtime: 1700000000 + n,
  size: 1000,
  dominant: '#336699',
  ...extra,
});
const days = (...lists) => lists.map(([date, items]) => ({ date, count: items.length, items }));
const ctxOf = (main, extra = {}) => ({
  main,
  overview: { is_admin: true, can_link: true, can_name: true, me: 'ann' },
  showList: vi.fn(),
  pick: vi.fn(),
  pickFrom: vi.fn(),
  setView: vi.fn((v, then) => then?.()),
  ...extra,
});

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  answers = {};
  document.body.innerHTML = '';
  viewer.mockClear();
});
afterEach(() => {
  delete window.DockManager;
  delete window.getActiveFmInstance;
});

describe('server calls', () => {
  it('builds query strings from the set values only', () => {
    expect(query({ a: 1, b: '', c: null, d: undefined, q: 'a b&c' })).toBe('a=1&q=a%20b%26c');
  });

  it('takes the index picture first, none while asleep, else the file thumbnail', () => {
    expect(thumbUrl({ path: '/x.jpg', file_id: 7, thumb: true, asleep: true })).toBe('/api/media/thumbnail/7');
    expect(thumbUrl({ path: '/x.jpg', file_id: 7, thumb: false, asleep: true })).toBe('');
    expect(thumbUrl({ path: '/a b.jpg', mtime: 5 })).toBe('/api/fs/preview/image?path=%2Fa%20b.jpg&thumb=1&v=5');
    expect(thumbUrl({ path: '/a.jpg' })).toBe('/api/fs/preview/image?path=%2Fa.jpg&thumb=1');
  });

  it('asks for a picture the index made again by its new edge, so an older cached one is not shown', () => {
    expect(thumbUrl({ path: '/x.jpg', file_id: 7, thumb: true, thumb_edge: 512 })).toBe('/api/media/thumbnail/7?v=512');
    expect(thumbUrl({ path: '/x.jpg', file_id: 7, thumb: true, thumb_edge: 0 })).toBe('/api/media/thumbnail/7');
  });

  it('names the known reasons and falls back to the detail', () => {
    expect(errorText({ body: { error: 'faces_off' } })).toMatch(/off/);
    expect(errorText({ error: 'album_guest' })).toMatch(/Guests/);
    for (const code of [
      'album_not_found',
      'album_not_yours',
      'album_needs_title',
      'album_too_many',
      'album_link_role',
      'album_link_private',
      'person_not_found',
      'faces_guest',
    ])
      expect(errorText({ body: { error: code } })).not.toBe(code);
    expect(errorText({ body: { error: 'faces_guest' } })).toBe("Kids and guests can't name or hide people.");
    expect(errorText({ body: { error: 'face_model_busy' } })).toMatch(/still stopping/);
    expect(errorText({ body: { detail: 'Bad date' } })).toBe('Bad date');
    expect(errorText(new Error('boom'))).toBe('boom');
    // the message is already in the reader's language: it wins over the server's English detail
    const translated = Object.assign(new Error('Ungültiges Datum'), { body: { detail: 'Bad date' } });
    expect(errorText(translated)).toBe('Ungültiges Datum');
    expect(errorText(null)).toMatch(/wrong/);
  });

  it('asks the right addresses', async () => {
    await photosApi.timeline(300);
    await photosApi.onThisDay('2024-06-01');
    await photosApi.album('place', 'it|rome', 0);
    await photosApi.search('red car');
    await photosApi.folders('/mnt/user/Photos', 300);
    await photosApi.people(true);
    await photosApi.people();
    await photosApi.person(3, 0);
    await photosApi.setPerson(3, { name: 'Ann' });
    await photosApi.setFaces({ enabled: true });
    await photosApi.forgetFaces();
    await photosApi.sharedOne('a/b');
    await photosApi.newShared({ title: 'x' });
    await photosApi.changeShared('a1', { title: 'y' });
    await photosApi.deleteShared('a1');
    await photosApi.addToShared('a1', ['/p']);
    await photosApi.removeFromShared('a1', ['/p']);
    await photosApi.linkShared('a1', { expires_hours: 168 });
    await photosApi.invitees();
    await photosApi.map();
    await photosApi.albums();
    await photosApi.faces();
    const urls = calls.map((c) => `${c[0]} ${c[1]}`);
    expect(urls).toContain('GET /api/photos/timeline?offset=300&limit=300');
    expect(urls).toContain('GET /api/photos/on-this-day?date=2024-06-01');
    expect(urls).toContain('GET /api/photos/album?kind=place&key=it%7Crome&offset=0&limit=300');
    expect(urls).toContain('GET /api/photos/search?q=red%20car&offset=0&limit=300');
    expect(urls).toContain('GET /api/photos/folders?path=%2Fmnt%2Fuser%2FPhotos&offset=300&limit=300');
    expect(urls).toContain('GET /api/photos/people?hidden=true');
    expect(urls).toContain('GET /api/photos/people');
    expect(urls).toContain('GET /api/photos/shared-albums/a%2Fb');
    expect(urls).toContain('POST /api/photos/shared-albums/a1/photos/remove');
    expect(urls).toContain('POST /api/photos/shared-albums/a1/link');
    expect(urls).toContain('DELETE /api/photos/shared-albums/a1');
  });
});

describe('the grid', () => {
  it('heads a day, or says there is no date', () => {
    expect(grid.dayTitle('')).toBe('No date');
    expect(grid.dayTitle('2023-06-03')).toMatch(/2023/);
  });

  it('marks a photo on a sleeping drive and a chosen one', () => {
    const asleep = String(grid.tileHtml(photo(1, { asleep: true, thumb: false }), 0));
    expect(asleep).toContain('is-asleep');
    expect(asleep).toContain('is-plain'); // no small copy: the plain placeholder, no picture
    expect(asleep).not.toContain('<img');
    expect(asleep).not.toContain('Asleep'); // no badge on the tile: one notice over the view says it
    expect(asleep).toContain('on a drive that is asleep');
    const chosen = String(grid.tileHtml(photo(2), 4, new Set([photo(2).path])));
    expect(chosen).toContain('is-chosen');
    expect(chosen).toContain('aria-pressed="true"');
    expect(chosen).toContain('data-i="4"');
    expect(String(grid.tileHtml(photo(3), 0, new Set()))).toContain('aria-pressed="false"');
  });

  it('counts tiles through every day and joins a day cut by the page edge', () => {
    const d = days(['2024-01-02', [photo(1), photo(2)]], ['2024-01-01', [photo(3)]]);
    const out = grid.daysHtml(d, 10).join('');
    expect(out).toContain('data-i="10"');
    expect(out).toContain('data-i="12"');
    expect(grid.flatten(d).map((p) => p.file_id)).toEqual([1, 2, 3]);
    const merged = grid.mergeDays(d, days(['2024-01-01', [photo(4)]], ['2023-12-31', [photo(5)]]));
    expect(merged.map((x) => x.items.length)).toEqual([2, 2, 1]);
    expect(d[1].items.length).toBe(1);
  });

  it('leaves the plain placeholder when a small picture does not load, and paints no colour wash', () => {
    const root = document.createElement('div');
    const items = [photo(1), photo(2)];
    root.innerHTML = grid.daysHtml(days(['2024-01-01', items])).join('');
    grid.paintTiles(root, items);
    const tiles = root.querySelectorAll('.pa-tile');
    expect(tiles[0].style.getPropertyValue('--pa-dominant')).toBe('');
    expect(tiles[0].classList.contains('is-plain')).toBe(false);
    tiles[1].querySelector('img').dispatchEvent(new Event('error'));
    expect(tiles[1].classList.contains('is-plain')).toBe(true);
    expect(tiles[0].classList.contains('is-plain')).toBe(false);
  });

  it('opens an awake photo at once and asks before waking a drive', async () => {
    const opener = vi.fn();
    const items = [photo(1), photo(2, { asleep: true }), photo(3)];
    expect(await grid.openPhoto(items, 0, opener)).toBe(true);
    expect(opener.mock.calls[0][1].map((p) => p.file_id)).toEqual([1, 3]);
    expect(await grid.openPhoto(items, 1, opener)).toBe(false);
    expect(toast.showConfirmToast).toHaveBeenCalled();
    expect(opener.mock.calls[1][1].map((p) => p.file_id)).toEqual([1, 2, 3]);
    expect(await grid.openPhoto(items, 9, opener)).toBe(false);
  });

  it('opens the picture viewer by default', async () => {
    await grid.openPhoto([photo(1), photo(2)], 1);
    expect(viewer).toHaveBeenCalledWith(photo(2).path, 'p2.jpg', null, expect.any(Array));
  });
});

describe('the world map with many places', () => {
  it('draws a dot per place, bigger for more photos', () => {
    const svg = worldMapPointsSvg([
      { key: '10:20', lat: 41.9, lon: 12.5, count: 9 },
      { key: '-3:4"x', lat: 95, lon: -200, count: 1 },
    ]);
    expect(svg).toContain('data-key="10:20"');
    expect(svg).toContain('data-key="-3:4"');
    expect((svg.match(/iv-map-dot/g) || []).length).toBe(2);
    expect(worldMapPointsSvg([])).toContain('iv-map-land');
  });
});

describe('people', () => {
  it('fits a face into its circle', () => {
    expect(people.faceFit(null)).toEqual({ size: 'cover', pos: '50% 50%' });
    const fit = people.faceFit([0.4, 0.2, 0.2, 0.2]);
    expect(fit.size).toMatch(/^31[23]%$/);
    expect(fit.pos).toMatch(/^\d+% \d+%$/);
    expect(people.faceFit([0, 0, 1, 1]).pos).toBe('50% 50%');
  });

  it('says whether it is off, waiting for a model or reading', () => {
    expect(people.stateText(null)).toMatch(/off/);
    expect(people.stateText({ enabled: true, model: null })).toMatch(/face model is not on this NAS/);
    expect(people.stateText({ enabled: true, model: 'm', running: true })).toMatch(/Reading/);
    expect(people.stateText({ enabled: true, model: 'm', running: false })).toBe('');
    const failed = { enabled: true, model: null, fetch: { state: 'failed' } };
    expect(people.stateText(failed, true)).toMatch(/face model is not working/);
    expect(people.stateText(failed, false)).toMatch(/face model is not on this NAS/);
  });

  it('ends a name being typed with Escape or Cancel, and keeps focus on the person after Save', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm' };
    answers['/api/photos/people'] = { people: [{ person_id: 5, name: '', count: 2, cover: { file_id: 12 } }] };
    answers['PUT /api/photos/people/5'] = { person_id: 5, name: 'Bo', merged: false };
    const main = document.createElement('div');
    document.body.appendChild(main);
    await people.renderPeople(ctxOf(main, { overview: { is_admin: false, can_name: true } }));
    const rename = main.querySelector('[data-name-pid="5"]');
    rename.click();
    main.querySelector('.pa-name-form input').dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(main.querySelector('.pa-name-form')).not.toBeNull();
    main
      .querySelector('.pa-name-form input')
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(main.querySelector('.pa-name-form')).toBeNull();
    expect(document.activeElement).toBe(rename);
    rename.click();
    main.querySelector('[data-name-cancel]').click();
    expect(main.querySelector('.pa-name-form')).toBeNull();
    expect(document.activeElement).toBe(rename);
    rename.click();
    const form = main.querySelector('.pa-name-form');
    form.querySelector('input').value = 'Bo';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(document.activeElement?.dataset?.pid).toBe('5'));
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ name: 'Bo' });
    main.remove();
  });

  it('gives a person a birthday beside their name, sent only when it changed', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm' };
    answers['/api/photos/people'] = {
      people: [
        { person_id: 5, name: 'Sam', count: 2, cover: { file_id: 12 }, birthday: '2015-03-14' },
        { person_id: 6, name: 'Den', count: 2, cover: { file_id: 13 }, birthday: '03-14' },
      ],
    };
    answers['PUT /api/photos/people/5'] = { person_id: 5, name: 'Sam', merged: false };
    answers['PUT /api/photos/people/6'] = { person_id: 6, name: 'Den', merged: false };
    const main = document.createElement('div');
    document.body.appendChild(main);
    await people.renderPeople(ctxOf(main, { overview: { is_admin: false, can_name: true } }));
    main.querySelector('[data-name-pid="5"]').click();
    let form = main.querySelector('.pa-name-form');
    expect(form.querySelector('input').value).toBe('Sam'); // the name as it is, to keep or change
    const day = /** @type {HTMLInputElement} */ (form.querySelector('[data-bday]'));
    expect([day.type, day.value]).toEqual(['date', '2015-03-14']);
    expect(form.querySelector('.pa-bday span').textContent).toBe('Birthday, for memories (optional)');
    day.value = '2015-03-15';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(calls.some((c) => c[0] === 'PUT')).toBe(true));
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ name: 'Sam', birthday: '2015-03-15' });
    await vi.waitFor(() => expect(main.querySelector('[data-name-pid="6"]')).not.toBeNull());
    // a birthday kept without its year can't be shown in the field: Save leaves it as it is
    main.querySelector('[data-name-pid="6"]').click();
    form = main.querySelector('.pa-name-form');
    expect(form.querySelector('[data-bday]').value).toBe('');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(calls.filter((c) => c[0] === 'PUT')).toHaveLength(2));
    expect(calls.filter((c) => c[0] === 'PUT')[1][2]).toEqual({ name: 'Den' });
    expect(people.birthdayValue({ birthday: '2015-03-14' })).toBe('2015-03-14');
    expect(people.birthdayValue(null)).toBe('');
    main.remove();
  });

  it('leaves out the people this person hid, with a way to see them and show one again', async () => {
    let hidden = [4, 9];
    answers['/api/photos/faces'] = { enabled: true, model: 'm' };
    answers['/api/photos/people'] = () => ({
      people: [
        { person_id: 4, name: 'Ann', count: 3, cover: { file_id: 12 }, hidden_by_me: hidden.includes(4) },
        { person_id: 5, name: 'Bo', count: 2, cover: { file_id: 13 }, hidden_by_me: false },
      ],
    });
    answers['/api/photos/settings'] = () => ({ me: { hidden_people: hidden } });
    answers['PUT /api/photos/settings/me'] = (_u, body) => {
      hidden = body.hidden_people;
      return { me: { hidden_people: hidden } };
    };
    const main = document.createElement('div');
    const applyPrefs = vi.fn();
    const ctx = ctxOf(main, { overview: { is_admin: false, can_name: false }, applyPrefs });
    const res = await people.renderPeople(ctx);
    expect(res.people.map((p) => p.person_id)).toEqual([5]);
    expect(main.querySelector('[data-pid="4"]')).toBeNull();
    const toggle = main.querySelector('[data-people-hidden]');
    expect(toggle.textContent).toContain('Show hidden people: 1');
    toggle.click();
    await vi.waitFor(() => expect(main.querySelector('[data-pid="4"]')).not.toBeNull());
    expect(main.querySelector('.is-hidden-by-me').textContent).toContain('Hidden from your People');
    expect(main.querySelector('[data-people-hidden]').getAttribute('aria-pressed')).toBe('true');
    main.querySelector('[data-unhide-pid="4"]').click();
    await vi.waitFor(() => expect(main.querySelector('[data-unhide-pid]')).toBeNull());
    // only Ann leaves the list; a person hidden who is not in these photos stays hidden
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ hidden_people: [9] });
    expect(applyPrefs).toHaveBeenCalledWith({ hidden_people: [9] });
    expect(main.querySelector('[data-pid="4"]')).not.toBeNull();
    expect(main.querySelector('[data-people-hidden]')).toBeNull(); // nobody hidden is left here
  });

  it('says everyone is hidden instead of "no people yet", and says why Show again failed', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm' };
    answers['/api/photos/people'] = { people: [{ person_id: 4, name: '', count: 3, hidden_by_me: true }] };
    answers['/api/photos/settings'] = new Error('down');
    answers['PUT /api/photos/settings/me'] = Object.assign(new Error('Refused'), { body: { error: 'faces_off' } });
    const main = document.createElement('div');
    const ctx = ctxOf(main, { overview: { is_admin: false } });
    await people.renderPeople(ctx);
    expect(main.textContent).toContain('Everyone found is hidden from your People.');
    expect(main.textContent).not.toMatch(/No people yet/);
    main.querySelector('[data-people-hidden]').click();
    await vi.waitFor(() => expect(main.querySelector('[data-unhide-pid="4"]')).not.toBeNull());
    main.querySelector('[data-unhide-pid="4"]').click();
    await vi.waitFor(() => expect(toasts.at(-1)).toEqual(['People in photos is off on this NAS.', 'error']));
  });

  it('draws people and, for administrators, the settings', () => {
    expect(String(people.peopleHtml([]))).toMatch(/No people yet/);
    const out = String(people.peopleHtml([{ person_id: 1, name: '', count: 3, cover: { file_id: 9 } }], false));
    expect(out).toContain('Unnamed');
    expect(out).not.toContain('data-name-pid');
    const st = String(people.settingsHtml({ enabled: false, kids: ['kim', 'lou'], kids_allowed: ['lou'], scanned: 4 }));
    expect(st).toContain(' open');
    expect(st).toMatch(/data-faces-kid="lou" checked/);
    expect(st).not.toMatch(/data-faces-kid="kim" checked/);
    expect(String(people.settingsHtml({ enabled: true }))).not.toContain('pa-kids');
  });

  it('shows the faces off for a person who is not an administrator', async () => {
    answers['/api/photos/faces'] = { enabled: false };
    const main = document.createElement('div');
    const res = await people.renderPeople(ctxOf(main, { overview: { is_admin: false } }));
    expect(res.people).toEqual([]);
    expect(main.textContent).toMatch(/off/);
    expect(main.querySelector('.pa-faces-admin')).toBeNull();
    expect(calls.some((c) => c[1].startsWith('/api/photos/people'))).toBe(false);
  });

  it('lets an administrator turn it on, allow a kid, name a person and forget everything', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm', kids: ['kim'], kids_allowed: [] };
    answers['/api/photos/people'] = {
      people: [
        { person_id: 4, name: 'Ann', count: 5, cover: { file_id: 11, box: [0.1, 0.1, 0.2, 0.2] } },
        { person_id: 5, name: '', count: 2, cover: { file_id: 12 } },
      ],
    };
    answers['PUT /api/photos/faces'] = {};
    answers['POST /api/photos/faces/forget'] = {};
    answers['PUT /api/photos/people/5'] = { merged: true, name: 'Ann' };
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    await people.renderPeople(ctx);
    const face = main.querySelector('.pa-face[data-face="11"]');
    expect(face.style.getPropertyValue('background-image')).toContain(
      '/api/media/thumbnail/11?v=0.1%2C0.1%2C0.2%2C0.2'
    );
    // a face without a box: the plain address
    expect(main.querySelector('.pa-face[data-face="12"]').style.getPropertyValue('background-image')).toContain(
      '/api/media/thumbnail/12")'
    );
    expect(face.style.getPropertyValue('background-size')).toMatch(/^31[23]%$/);

    main.querySelector('[data-pid="4"]').click();
    expect(ctx.showList).toHaveBeenCalledWith('Ann', expect.any(Function), { back: 'people' });
    ctx.showList.mock.calls[0][1](300);
    expect(calls.at(-1)[1]).toBe('/api/photos/people/4?offset=300&limit=300');

    const kid = main.querySelector('[data-faces-kid="kim"]');
    kid.checked = true;
    kid.dispatchEvent(new Event('change'));
    await flush();
    expect(calls.find((c) => c[0] === 'PUT' && c[1] === '/api/photos/faces')[2]).toEqual({ kids_allowed: ['kim'] });

    await flush();
    const on = main.querySelector('[data-faces-on]');
    on.checked = false;
    on.dispatchEvent(new Event('change'));
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT' && c[1] === '/api/photos/faces').at(-1)[2]).toEqual({
      enabled: false,
    });

    await flush();
    main.querySelector('[data-name-pid="5"]').click();
    const form = main.querySelector('.pa-name-form');
    main.querySelector('[data-name-pid="5"]').click();
    expect(main.querySelectorAll('.pa-name-form').length).toBe(1);
    form.querySelector('input').value = 'Ann';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.find((c) => c[1] === '/api/photos/people/5')[2]).toEqual({ name: 'Ann' });
    expect(toasts.some(([m]) => /Put together with Ann/.test(m))).toBe(true);

    await flush();
    main.querySelector('[data-faces-forget]').click();
    await flush();
    expect(calls.some((c) => c[1] === '/api/photos/faces/forget')).toBe(true);
    expect(toasts.some(([m]) => /forgotten/.test(m))).toBe(true);
  });

  it('says the NAS did not answer instead of "off"', async () => {
    answers['/api/photos/faces'] = new Error('Kiboto is not answering');
    const main = document.createElement('div');
    expect(await people.renderPeople(ctxOf(main))).toBeNull();
    expect(main.textContent).toContain('Kiboto is not answering');
    expect(main.textContent).not.toMatch(/is off/);
    expect(main.querySelector('[role="alert"]')).not.toBeNull();
  });

  it('refreshes "Reading faces…" while faces are read, a bounded number of times', async () => {
    vi.useFakeTimers();
    try {
      let reads = 0;
      answers['/api/photos/faces'] = () => {
        reads += 1;
        return { enabled: true, model: 'm', running: reads < 3 };
      };
      answers['/api/photos/people'] = { people: [] };
      const main = document.createElement('div');
      document.body.appendChild(main);
      await people.renderPeople(ctxOf(main, { overview: { is_admin: false } }));
      expect(main.textContent).toMatch(/Reading faces/);
      await vi.advanceTimersByTimeAsync(people.RUN_MS);
      expect(reads).toBe(2);
      await vi.advanceTimersByTimeAsync(people.RUN_MS);
      expect(reads).toBe(3);
      expect(main.textContent).not.toMatch(/Reading faces/); // done: the line goes
      await vi.advanceTimersByTimeAsync(people.RUN_MS * 3);
      expect(reads).toBe(3); // and nothing more is asked
      // a reading that never ends is asked about RUN_ROUNDS times, then left alone
      answers['/api/photos/faces'] = () => {
        reads += 1;
        return { enabled: true, model: 'm', running: true };
      };
      reads = 0;
      await people.renderPeople(ctxOf(main, { overview: { is_admin: false } }));
      await vi.advanceTimersByTimeAsync(people.RUN_MS * (people.RUN_ROUNDS + 5));
      expect(reads).toBe(people.RUN_ROUNDS + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('reports a refused change', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm' };
    answers['/api/photos/people'] = { people: [] };
    answers['PUT /api/photos/faces'] = Object.assign(new Error('x'), { body: { error: 'faces_off' } });
    answers['POST /api/photos/faces/forget'] = new Error('nope');
    const main = document.createElement('div');
    await people.renderPeople(ctxOf(main));
    main.querySelector('[data-faces-on]').dispatchEvent(new Event('change'));
    await flush();
    expect(toasts.at(-1)).toEqual(['People in photos is off on this NAS.', 'error']);
    await flush();
    main.querySelector('[data-faces-forget]').click();
    await flush();
    expect(toasts.some(([m]) => m === 'nope')).toBe(true);
  });
});

describe('shared albums', () => {
  const album = {
    id: 'a1',
    title: 'Summer',
    owner: 'ann',
    users: ['ben'],
    groups: ['family'],
    count: 2,
    hidden: 1,
    can_manage: true,
    days: days(['2024-07-01', [photo(1), photo(2)]]),
  };

  it('draws the album cards, who made it and the form', () => {
    expect(String(shared.albumsHtml([]))).toMatch(/No shared albums yet/);
    const cards = String(
      shared.albumsHtml([
        { id: 'a1', title: 'Summer', count: 2, cover_id: 7, cover_edge: 512 },
        { id: 'a2', title: 'Empty', count: 0 },
      ])
    );
    expect(cards).toContain('/api/media/thumbnail/7?v=512');
    expect(cards).toContain('pa-card-blank');
    expect(shared.membersText(album, 'ann')).toBe('Made by you · with ben, family');
    expect(shared.membersText({ owner: 'ben' }, 'ann')).toBe('Made by ben');
    const box = document.createElement('div');
    box.innerHTML = String(
      shared.formHtml(
        {
          users: [
            { username: 'ben', name: 'Ben' },
            { username: 'cy', name: 'Cy' },
          ],
          groups: ['family'],
        },
        album
      )
    );
    expect(shared.readForm(box.querySelector('form'))).toEqual({ title: 'Summer', users: ['ben'], groups: ['family'] });
    expect(String(shared.formHtml({}))).not.toContain('pa-who');
  });

  it('lists the albums and makes a new one', async () => {
    answers['/api/photos/shared-albums'] = { albums: [{ id: 'a1', title: 'Summer', count: 2 }] };
    answers['/api/photos/invitees'] = { users: [{ username: 'ben', name: 'Ben' }], groups: [] };
    answers['POST /api/photos/shared-albums'] = { id: 'a9' };
    answers['/api/photos/shared-albums/a9'] = { ...album, id: 'a9', title: 'New' };
    answers['/api/photos/shared-albums/a1'] = album;
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    expect(await shared.renderShared(ctx)).toHaveLength(1);
    main.querySelector('[data-sa-new]').click();
    await flush();
    main.querySelector('[data-sa-cancel]').click();
    expect(main.querySelector('form')).toBeNull();
    main.querySelector('[data-sa-new]').click();
    await flush();
    const form = main.querySelector('form');
    form.querySelector('[name="title"]').value = 'New';
    form.querySelector('[data-sa-user="ben"]').checked = true;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(calls.find((c) => c[0] === 'POST')[2]).toEqual({ title: 'New', users: ['ben'], groups: [] });
    expect(main.querySelector('.pa-title').textContent).toBe('New');
  });

  it('makes one album however often "Make the album" is pressed while it is on its way', async () => {
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/invitees'] = { users: [], groups: [] };
    let reply;
    answers['POST /api/photos/shared-albums'] = () =>
      new Promise((r) => {
        reply = r;
      });
    answers['/api/photos/shared-albums/a9'] = { ...album, id: 'a9', title: 'New' };
    const main = document.createElement('div');
    document.body.appendChild(main);
    await shared.renderShared(ctxOf(main));
    main.querySelector('[data-sa-new]').click();
    await flush();
    const form = main.querySelector('form');
    form.querySelector('[name="title"]').value = 'New';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(form.querySelector('[type="submit"]').disabled).toBe(true);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.filter((c) => c[0] === 'POST')).toHaveLength(1);
    reply({ id: 'a9' });
    await flush();
    await flush();
    expect(main.querySelector('.pa-title').textContent).toBe('New');
  });

  it('hides New album from guests and says when the list cannot be read', async () => {
    answers['/api/photos/shared-albums'] = { albums: [] };
    const main = document.createElement('div');
    await shared.renderShared(ctxOf(main, { overview: { can_name: false } }));
    expect(main.querySelector('[data-sa-new]')).not.toBeNull(); // a kid can't name people but makes albums
    await shared.renderShared(ctxOf(main, { overview: { can_name: false, can_album: false } }));
    expect(main.querySelector('[data-sa-new]')).toBeNull();
    answers['/api/photos/shared-albums'] = new Error('down');
    expect(await shared.renderShared(ctxOf(main))).toEqual([]);
    expect(main.textContent).toContain('down');
  });

  it('opens one album: photos, add, take out, link, change and delete', async () => {
    answers['/api/photos/shared-albums/a1'] = album;
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['POST /api/photos/shared-albums/a1/photos'] = { added: ['/x'] };
    answers['POST /api/photos/shared-albums/a1/photos/remove'] = { removed: 1 };
    answers['POST /api/photos/shared-albums/a1/link'] = { url: '/s/abc' };
    answers['/api/photos/invitees'] = { users: [], groups: ['family'] };
    answers['PUT /api/photos/shared-albums/a1'] = album;
    answers['DELETE /api/photos/shared-albums/a1'] = {};
    const main = document.createElement('div');
    document.body.appendChild(main);
    const ctx = ctxOf(main);
    await shared.renderAlbum(ctx, 'a1');
    expect(main.textContent).toMatch(/1 photo is in folders you can/);
    expect(main.querySelectorAll('.pa-tile')).toHaveLength(2);
    main.querySelector('.pa-tile[data-i="1"]').click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalled()); // the picture viewer loads lazily

    main.querySelector('[data-sa-act="add"]').click();
    expect(ctx.pick).toHaveBeenCalled();
    await ctx.pick.mock.calls[0][1](['/x']);
    expect(toasts.some(([m]) => m === '1 photo added')).toBe(true);
    expect(ctx.setView).toHaveBeenCalledWith('shared', expect.any(Function));
    await flush();

    main.querySelector('[data-sa-act="remove"]').click();
    await ctx.pickFrom.mock.calls[0][2]([photo(1).path]);
    expect(calls.find((c) => c[1].endsWith('/photos/remove'))[2]).toEqual({ paths: [photo(1).path] });
    await flush();

    Object.defineProperty(navigator, 'clipboard', { value: { writeText: vi.fn(async () => {}) }, configurable: true });
    main.querySelector('[data-sa-act="link"]').click();
    await flush();
    expect(main.querySelector('.pa-link input').value).toBe(`${location.origin}/s/abc`);
    // the outsiders' page is written in the maker's language
    // a new link lasts 30 days unless the person chose otherwise
    expect(calls.find((c) => c[1].endsWith('/link'))[2]).toEqual({ expires_hours: 720, language: 'en' });
    main.querySelector('[data-sa-copy]').click();
    await flush();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(`${location.origin}/s/abc`);

    main.querySelector('[data-sa-act="change"]').click();
    await flush();
    const form = main.querySelector('form');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ title: 'Summer', users: [], groups: ['family'] });
    await flush();

    main.querySelector('[data-sa-act="delete"]').click();
    await flush();
    expect(calls.some((c) => c[0] === 'DELETE')).toBe(true);
    main.innerHTML = '';
    await shared.renderAlbum(ctx, 'a1');
    main.querySelector('[data-sa-back]').click();
    await flush();
    expect(main.textContent).toMatch(/No shared albums yet/);
  });

  it('a link that leaves photos out says how many it shows; an empty one is refused in words (R5-8)', async () => {
    expect(String(shared.reachNote({ count: 3, album_count: 10 }))).toContain(
      'The link shows 3 of 10 photos: only photos you added and may change are shown.'
    );
    expect(String(shared.reachNote({ count: 4, album_count: 4 }))).toBe('');
    expect(String(shared.reachNote({ url: '/s/old' }))).toBe(''); // an older server says nothing
    answers['/api/photos/shared-albums/a1'] = album;
    answers['POST /api/photos/shared-albums/a1/link'] = { url: '/s/abc', count: 1, album_count: 2 };
    const main = document.createElement('div');
    document.body.appendChild(main);
    await shared.renderAlbum(ctxOf(main), 'a1');
    main.querySelector('[data-sa-act="link"]').click();
    await flush();
    expect(main.querySelector('.pa-link').textContent).toContain('The link shows 1 of 2 photos');
    answers['POST /api/photos/shared-albums/a1/link'] = Object.assign(new Error('x'), {
      body: { error: 'album_link_empty' },
    });
    main.querySelector('[data-sa-act="link"]').click();
    await flush();
    expect(toasts.some(([m]) => m.startsWith('A link shows only the photos you added yourself'))).toBe(true);
    main.remove();
  });

  it('shows only what a member may do and reports failures', async () => {
    const theirs = { ...album, can_manage: false, count: 0, hidden: 0, days: [] };
    answers['/api/photos/shared-albums/a1'] = theirs;
    answers['POST /api/photos/shared-albums/a1/photos'] = Object.assign(new Error('x'), {
      body: { error: 'album_not_found' },
    });
    const main = document.createElement('div');
    const ctx = ctxOf(main);
    await shared.renderAlbum(ctx, 'a1');
    expect(main.querySelector('[data-sa-act="delete"]')).toBeNull();
    expect(main.querySelector('[data-sa-act="remove"]')).toBeNull();
    expect(main.textContent).toMatch(/No photos in this album yet/);
    main.querySelector('[data-sa-act="add"]').click();
    await ctx.pick.mock.calls[0][1](['/x']);
    expect(toasts.at(-1)[1]).toBe('error');
    answers['/api/photos/shared-albums/a1'] = new Error('gone');
    expect(await shared.renderAlbum(ctx, 'a1')).toBeNull();
    expect(main.textContent).toContain('gone');
  });

  it('offers to take out only what the person may, says what stayed, and nothing to a guest', async () => {
    const mixed = {
      ...album,
      can_manage: false,
      days: days(['2024-07-01', [photo(1, { added_by: 'ann' }), photo(2, { added_by: 'ben' })]]),
    };
    expect(shared.removable(mixed, mixed.days[0].items, '')).toEqual([]);
    expect(shared.removable(album, album.days[0].items, '')).toHaveLength(2); // the maker: any
    answers['/api/photos/shared-albums/a1'] = mixed;
    answers['POST /api/photos/shared-albums/a1/photos/remove'] = { removed: [] };
    const main = document.createElement('div');
    const ctx = ctxOf(main, { overview: { me: 'ann', can_album: true } });
    await shared.renderAlbum(ctx, 'a1');
    main.querySelector('[data-sa-act="remove"]').click();
    expect(ctx.pickFrom.mock.calls[0][0].map((p) => p.path)).toEqual([photo(1).path]);
    await ctx.pickFrom.mock.calls[0][2]([photo(1).path]);
    expect(toasts.at(-1)).toEqual([expect.stringMatching(/^Some photos stayed in the album/), 'warn']);

    await shared.renderAlbum(ctxOf(main, { overview: { me: 'cat', can_album: true } }), 'a1');
    expect(main.querySelector('[data-sa-act="remove"]')).toBeNull(); // cat added none of them
    expect(main.querySelector('[data-sa-act="add"]')).not.toBeNull();

    await shared.renderAlbum(ctxOf(main, { overview: { me: 'ann', can_album: false } }), 'a1');
    expect(main.querySelector('[data-sa-act="add"]')).toBeNull(); // a guest can't write to albums
    expect(main.querySelector('[data-sa-act="remove"]')).toBeNull();
  });

  it('says a link shows the photos the maker added', async () => {
    answers['/api/photos/shared-albums/a1'] = album;
    answers['POST /api/photos/shared-albums/a1/link'] = { url: '/s/abc' };
    const main = document.createElement('div');
    await shared.renderAlbum(ctxOf(main), 'a1');
    main.querySelector('[data-sa-act="link"]').click();
    await flush();
    expect(main.querySelector('.pa-link').textContent).toContain('sees the photos you added to this album');
  });
});

describe('the window', () => {
  const overview = { index: true, photos: 3, is_admin: true, can_link: true, can_name: true, me: 'ann' };
  const dm = () => ({ windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), closeWindow: vi.fn() });
  const view = () => document.querySelector('[data-pa-view]');
  const nav = async (v) => {
    document.querySelector(`[data-view="${v}"]`).click();
    await flush();
    await flush();
  };

  beforeEach(() => {
    app.S.view = 'timeline';
    app.S.pick = null;
    app.S.folder = '';
    answers['/api/photos/overview'] = overview;
    answers['/api/photos/timeline/months'] = {
      total: 3,
      months: [{ month: '2024-05', count: 3, places: [], covers: [1] }],
    };
    answers['/api/photos/timeline'] = {
      total: 3,
      next_offset: null,
      days: days(['2024-05-02', [photo(1), photo(2), photo(3)]]),
    };
  });

  it('opens on the timeline, loads its month by day and registers in the dock', async () => {
    window.DockManager = dm();
    const win = await app.openPhotos();
    expect(window.DockManager.register).toHaveBeenCalledWith('photos', win, '#i-camera', 'Photos');
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-tile')).toHaveLength(3));
    expect(calls.map((c) => c[1])).toContain('/api/photos/timeline?offset=0&limit=3&group=day');
    expect(document.querySelector('[data-view="timeline"]').getAttribute('aria-current')).toBe('page');
    expect(view().querySelectorAll('.pa-dhead')).toHaveLength(1);
    expect(view().querySelector('[data-pa-more]')).toBeNull(); // no Show more: months load as they come near
    view().querySelector('.pa-tile[data-i="2"]').click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalledWith(photo(3).path, 'p3.jpg', null, expect.any(Array))); // the picture viewer loads lazily

    win.querySelector('[data-paw="max"]').click();
    expect(dock.applyWindowSnap).toHaveBeenCalled();
    win.querySelector('[data-paw="max"]').click();
    expect(dock.restoreWindowSnap).toHaveBeenCalled();
    win.querySelector('[data-paw="min"]').click();
    expect(window.DockManager.minimize).toHaveBeenCalledWith('photos');
    win.querySelector('[data-paw="close"]').click();
    expect(window.DockManager.closeWindow).toHaveBeenCalledWith('photos');
    expect(await app.openPhotos()).toBe(win);
  });

  it('shows why the library is empty: no "Pick a folder", Folders beside it, settings for administrators', async () => {
    answers['/api/photos/overview'] = { ...overview, index: false, photos: 0 };
    answers['/api/photos/folders'] = { path: '', crumbs: [], folders: [], state: 'ready', found: 0, days: [] };
    await app.openPhotos({ view: 'map' });
    expect(view().textContent).toMatch(/hasn't read any photos/);
    expect(view().textContent).not.toMatch(/Pick a folder/);
    expect(view().querySelector('[data-pa-mode]')).toBeNull(); // no Timeline | Folders switch any more
    expect(app.emptyText({ index: true })).toMatch(/No photos you can open/);
    await nav('timeline');
    expect(view().querySelector('[data-pa-add-folders]')).not.toBeNull();
    // anyone may bring photos home from Google or Apple from here (filescv-e): the dialog opens at its first step
    view().querySelector('[data-pa-bring-home]').click();
    await vi.waitFor(() => expect(document.querySelector('#modal-photo-import input[value="google"]')).not.toBeNull());
    document.getElementById('phi-close').click();
    await nav('folders');
    expect(app.S.view).toBe('folders');
    expect(view().textContent).toMatch(/Photos has no folders to show yet/);
  });

  it('says when the overview cannot be read', async () => {
    answers['/api/photos/overview'] = new Error('offline');
    await app.openPhotos();
    expect(view().textContent).toContain('offline');
    expect(app.S.overview).toBeNull();
  });

  it('shows places and things as cards that open their photos', async () => {
    answers['/api/photos/albums'] = {
      places: [
        { key: 'it|rome', name: 'Rome', country: 'Italy', count: 2, cover: { file_id: 1, thumb: true, edge: 512 } },
      ],
      things: [],
    };
    answers['/api/photos/album'] = { total: 1, next_offset: null, days: days(['2024-01-01', [photo(1)]]) };
    await app.openPhotos({ view: 'places' });
    expect(view().textContent).toContain('Italy');
    expect(view().querySelector('.pa-card-pic').getAttribute('src')).toBe('/api/media/thumbnail/1?v=512');
    view().querySelector('[data-key="it|rome"]').click();
    await flush();
    expect(calls.at(-1)[1]).toContain('kind=place&key=it%7Crome');
    view().querySelector('[data-pa-back]').click();
    await flush();
    expect(view().querySelector('[data-key]')).not.toBeNull();
    await nav('things');
    expect(view().textContent).toMatch(/No things yet/);
    expect(calls.filter((c) => c[1] === '/api/photos/albums')).toHaveLength(1);
  });

  it('draws the map and opens a place from a dot or the list', async () => {
    answers['/api/photos/map'] = {
      points: [{ key: '20:3', lat: 41.9, lon: 12.5, count: 2, place: 'Rome' }],
    };
    answers['/api/photos/album'] = (url) => ({
      total: 1,
      next_offset: null,
      state: url.includes('kind=cell') ? 'asleep' : undefined,
      days: days(['2024-01-01', [photo(1)]]),
    });
    await app.openPhotos({ view: 'map' });
    const dot = view().querySelector('.iv-map-dot[data-key="20:3"]');
    dot.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(calls.at(-1)[1]).toContain('kind=cell&key=20%3A3');
    expect(view().querySelector('.pa-tile.is-asleep')).not.toBeNull();
    await nav('map');
    view().querySelector('[data-point="0"]').click();
    await flush();
    expect(view().querySelector('.pa-title').textContent).toBe('Rome');
    answers['/api/photos/map'] = { points: [] };
    await nav('map');
    expect(view().textContent).toMatch(/No photos with a location/);
    answers['/api/photos/map'] = new Error('map down');
    await nav('map');
    expect(view().textContent).toContain('map down');
  });

  it('shows On this day in Memories (an old "onthisday" link lands there), a card opening its photos', async () => {
    answers['/api/photos/on-this-day'] = {
      date: '06-01',
      years: [{ year: 2020, years_ago: 4, count: 1, items: [photo(1)] }],
    };
    await app.openPhotos({ view: 'onthisday' });
    expect(app.S.view).toBe('memories');
    expect(document.querySelector('[data-view="memories"]').getAttribute('aria-current')).toBe('page');
    expect(view().textContent).toMatch(/Jun 1, 2020 · 1 photo/);
    expect(view().querySelector('.pa-mem').getAttribute('aria-label')).toBe(
      'On this day · 2020, Jun 1, 2020 · 1 photo'
    );
    view().querySelector('[data-mem="0"]').click();
    // the card's photos open in the viewer at once (all of them were in the answer: nothing more is read)
    await vi.waitFor(() => expect(viewer).toHaveBeenCalledWith(photo(1).path, 'p1.jpg', null, [photo(1)]));
    expect(calls.filter((c) => c[1].startsWith('/api/photos/on-this-day'))).toHaveLength(1);
    expect(app.S.view).toBe('memories');
    answers['/api/photos/on-this-day'] = { years: [] };
    await nav('memories');
    expect(view().textContent).toMatch(/No memories yet/);
    answers['/api/photos/on-this-day'] = new Error('otd down');
    await nav('memories');
    expect(view().textContent).toContain('otd down');
  });

  it('searches, and shows the people and shared views', async () => {
    answers['/api/photos/search'] = { total: 0, next_offset: null, days: [] };
    answers['/api/photos/faces'] = { enabled: false };
    answers['/api/photos/shared-albums'] = { albums: [] };
    await app.openPhotos();

    const input = document.querySelector('[data-pa-search] input');
    input.value = 'cat';
    document.querySelector('[data-pa-search]').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(view().textContent).toMatch(/Photos with “cat”/);
    expect(view().textContent).toMatch(/No photos here/);

    await nav('people');
    expect(view().textContent).toMatch(/People in photos is off/);
    await nav('shared');
    expect(view().textContent).toMatch(/No shared albums yet/);
  });

  it('chooses photos from the timeline for an album, and among an album’s photos', async () => {
    await app.openPhotos();
    const done = vi.fn();
    app.pick('Choose photos for Summer', done);
    await vi.waitFor(() => expect(view().querySelector('.pa-tile[data-i="1"]')).not.toBeNull());
    const bar = document.querySelector('[data-pa-pickbar]');
    expect(bar.hidden).toBe(false);
    expect(bar.querySelector('[data-pick-done]').disabled).toBe(true);
    const tile = view().querySelector('.pa-tile[data-i="0"]');
    tile.click();
    expect(tile.getAttribute('aria-pressed')).toBe('true');
    view().querySelector('.pa-tile[data-i="1"]').click();
    view().querySelector('.pa-tile[data-i="1"]').click();
    expect(bar.textContent).toMatch(/1 chosen/);
    bar.querySelector('[data-pick-done]').click();
    expect(done).toHaveBeenCalledWith([photo(1).path]);
    expect(bar.hidden).toBe(true);
    expect(viewer).not.toHaveBeenCalled();

    const out = vi.fn();
    answers['/api/photos/shared-albums'] = { albums: [] };
    app.pickFrom([photo(5), photo(6)], 'Take out', out);
    view().querySelector('.pa-tile[data-i="1"]').click();
    expect(app.S.pick.chosen.has(photo(6).path)).toBe(true);
    bar.querySelector('[data-pick-cancel]').click();
    await flush();
    expect(out).not.toHaveBeenCalled();
    expect(app.S.pick).toBeNull();
    expect(app.S.view).toBe('shared');

    app.pick('Again', done);
    await flush();
    await nav('places');
    expect(app.S.pick).toBeNull();

    app.pickFrom([photo(5)], 'Take out', out); // a take-out pick ends with its view, even on Timeline
    await nav('timeline');
    expect(app.S.pick).toBeNull();
    expect(bar.hidden).toBe(true);
    await vi.waitFor(() => expect(view().querySelector('.pa-tile[data-i="0"]')).not.toBeNull());
    view().querySelector('.pa-tile[data-i="0"]').click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalled()); // a tile opens again instead of being chosen
  });

  it('takes the choosing bar away when Photos is closed in the middle of choosing', async () => {
    window.DockManager = dm();
    const win = await app.openPhotos();
    app.pick('Choose photos for Summer', vi.fn());
    await flush();
    const bar = document.querySelector('[data-pa-pickbar]');
    expect(bar.hidden).toBe(false);
    win.querySelector('[data-paw="close"]').click();
    expect(app.S.pick).toBeNull();
    expect(bar.hidden).toBe(true);
    expect(bar.innerHTML).toBe('');
  });

  it('says when a list cannot be read or shown further', async () => {
    answers['/api/photos/timeline/months'] = new Error('index locked');
    await app.openPhotos();
    expect(view().textContent).toContain('index locked');
    let n = 0;
    await app.showList('T', async () => {
      if (n++) throw new Error('later');
      return { total: 9, next_offset: 1, days: days(['2024-01-01', [photo(1)]]) };
    });
    view().querySelector('[data-pa-more]').click();
    await flush();
    expect(toasts.at(-1)).toEqual(['later', 'error']);
    expect(app.VIEWS).toContain('shared');
    expect(String(app.windowHtml())).not.toContain('data-view="folder"');
    expect(String(app.windowHtml())).not.toContain('Pick a folder');
  });
});
