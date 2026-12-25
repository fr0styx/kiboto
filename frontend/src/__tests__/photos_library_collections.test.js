/** Photos' Library + Collections (phui-b): the sidebar by permission with counts and old links, its
 *  icons-only width, the phone's tabs and Collections tiles, the Memories row (from index covers
 *  only) and its switch, selection with its bar and actions, and the indexing and empty states. */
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
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
const viewer = vi.fn();
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: viewer }));
// Photos' own viewer (photos_viewer.test.js has it): here a photo opened there counts like one in Quick Look
vi.mock('../components/photos-app/viewer.js', () => ({
  openViewer: (list, i) => viewer(list[i].path, list[i].name, null, list),
}));
const shareLink = vi.fn();
vi.mock('../components/file-manager.js', () => ({ openShareLinkModal: shareLink }));

const app = await import('../components/photos-app/photos-app.js');
const nav = await import('../components/photos-app/nav.js');
const mem = await import('../components/photos-app/memories.js');
const sel = await import('../components/photos-app/select.js');
const { statusHtml } = await import('../components/photos-app/collections.js');
const tl = await import('../components/photos-app/timeline.js');
const toast = await import('../toast.js');

const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const view = () => /** @type {HTMLElement} */ (document.querySelector('[data-pa-view]'));
const win = () => /** @type {HTMLElement} */ (document.getElementById('photos-window'));
const item = (v) => /** @type {HTMLElement} */ (document.querySelector(`.pa-nav [data-view="${v}"]`));
const photo = (n, extra = {}) => ({
  path: `/mnt/user/Photos/p${n}.jpg`,
  name: `p${n}.jpg`,
  file_id: n,
  thumb: true,
  width: 400,
  height: 300,
  ...extra,
});
const OV = { index: true, photos: 4, is_admin: true, can_link: true, can_name: true, can_album: true, me: 'ann' };
const PREFS = { start: 'timeline', group: 'day', people: true, map: true, on_this_day: true, memories: true };
const click = (el, opts = {}) =>
  el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...opts }));

/** A library of four photos over three days of one month; the next months only for Memories. */
function library(months = [{ month: '2026-10', count: 4, places: ['Halifax'], covers: [1, 2] }]) {
  answers['/api/photos/timeline/months'] = { total: 4, months };
  answers['/api/photos/timeline'] = (url) => {
    const q = new URLSearchParams(url.split('?')[1]);
    const off = Number(q.get('offset'));
    if (off >= 4) return { total: 5, next_offset: null, days: [{ date: '2026-07-04', count: 1, items: [photo(5)] }] };
    return {
      total: 4,
      next_offset: null,
      days: [
        { date: '2026-10-08', count: 2, items: [photo(1), photo(2)] },
        { date: '2026-10-07', count: 1, items: [photo(3, { asleep: true })] },
        { date: '2026-10-01', count: 1, items: [photo(4)] },
      ],
    };
  };
}

const open = async (ov = {}, prefs = {}, opts = {}) => {
  answers['/api/photos/overview'] = { ...OV, prefs: { ...PREFS, ...prefs }, ...ov };
  await app.openPhotos(opts);
  await flush();
};
const tiles = () => /** @type {HTMLElement[]} */ ([...view().querySelectorAll('.pa-tile[data-i]')]);
const tile = (n) => /** @type {HTMLElement} */ (view().querySelector(`.pa-tile[data-i="${n}"]`));
const bar = () => /** @type {HTMLElement} */ (document.querySelector('[data-pa-selbar]'));

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  answers = { 'PUT /api/photos/settings/me': (_u, body) => ({ me: body }) };
  document.body.innerHTML = '';
  document.body.className = '';
  viewer.mockClear();
  shareLink.mockClear();
  app.S.view = 'timeline';
  app.S.pick = null;
  app.S.started = true;
  tl.Z.zoom = '';
  sel.stopSelect();
  library();
});
afterEach(() => {
  tl.stopTimeline();
  sel.stopSelect();
  document.body.className = '';
  vi.useRealTimers();
});

describe('the sidebar', () => {
  it('keeps each collection only for those who can use it', () => {
    expect(nav.hiddenViews(null)).toEqual([]);
    expect(nav.hiddenViews(PREFS, { faces: { enabled: false }, is_admin: false })).toEqual(['people']);
    // an administrator keeps People: Photo settings turns it on from there
    expect(nav.hiddenViews(PREFS, { faces: { enabled: false }, is_admin: true })).toEqual([]);
    expect(nav.hiddenViews({ ...PREFS, people: false, map: false, year_albums: true }, null)).toEqual([
      'people',
      'map',
    ]);
    // Albums stays without year albums: it holds the albums people made too (the board PhotosAlbums)
    expect(nav.hiddenViews({ ...PREFS, on_this_day: false }, null)).toEqual([]); // the trips stay
    expect(nav.hiddenViews({ ...PREFS, on_this_day: false, memories: false }, null)).toContain('memories');
    expect(nav.hiddenViews(PREFS, null, { things: 0 })).toContain('things');
    expect(nav.hiddenViews(PREFS, null, { things: 3 })).not.toContain('things');
  });

  it('marks the view shown, counts what the app has, and drops Things when Kib named nothing', async () => {
    answers['/api/photos/albums'] = { places: [{ key: 'a' }, { key: 'b' }], things: [] };
    // Shared albums counts only the albums shared with other people
    answers['/api/photos/shared-albums'] = {
      albums: [
        { id: 'a1', title: 'Summer', users: ['den'] },
        { id: 'a2', title: 'Mine alone', users: [] },
      ],
    };
    await open({ favourites: 3, faces: { enabled: false } }, {}, {});
    expect(item('timeline').getAttribute('aria-current')).toBe('page');
    expect(item('timeline').hasAttribute('data-focus-first')).toBe(true);
    const count = (v) => item(v).querySelector('.pa-nav-count').textContent;
    expect([count('places'), count('shared'), count('favourites'), count('people')]).toEqual(['2', '1', '3', '']);
    expect(item('things').hidden).toBe(true);
    expect(item('people').hidden).toBe(false); // an administrator
    expect(calls.filter((c) => c[1] === '/api/photos/albums')).toHaveLength(1);
    item('places').click();
    await flush();
    expect(item('places').getAttribute('aria-current')).toBe('page');
    expect(item('timeline').getAttribute('aria-current')).toBeNull();
    expect(calls.filter((c) => c[1] === '/api/photos/albums')).toHaveLength(1); // the counts' answer is reused
    await open({ is_admin: false, faces: { enabled: false } });
    expect(item('people').hidden).toBe(true);
  });

  it('lands old links on their new places: Timeline is the Library, On this day is in Memories', async () => {
    answers['/api/photos/on-this-day'] = { years: [] };
    await open({}, {}, { view: 'timeline' });
    expect(app.S.view).toBe('timeline');
    await open({}, {}, { view: 'onthisday' });
    expect(app.S.view).toBe('memories');
    expect(item('memories').getAttribute('aria-current')).toBe('page');
    await open({}, {}, { view: 'library' });
    expect(app.S.view).toBe('timeline');
    await open({}, { year_albums: true }, { view: 'albums' });
    expect(app.S.view).toBe('albums');
    answers['/api/photos/favourites'] = { total: 0, next_offset: null, days: [] };
    await open({}, {}, { view: 'favourites' });
    expect(view().textContent).toMatch(/No favourites yet/);
    expect(calls.some((c) => c[1] === '/api/photos/favourites?offset=0&limit=300')).toBe(true);
  });

  it('keeps only its icons in a narrow window, and gives way to tabs on a phone', async () => {
    expect([nav.layoutFor(0), nav.layoutFor(1000), nav.layoutFor(700), nav.layoutFor(500)]).toEqual([
      'full',
      'full',
      'icons',
      'tabs',
    ]);
    expect(nav.layoutFor(1200, true)).toBe('tabs');
    await open();
    Object.defineProperty(win(), 'clientWidth', { value: 640, configurable: true });
    expect(nav.fitLayout(win())).toBe('icons');
    expect(win().classList.contains('pa-is-icons')).toBe(true);
    expect(document.querySelector('[data-pa-tabs]').hidden).toBe(true);
    // the search field leaves with the names: its button opens the search in the view
    document.querySelector('[data-pa-search-open]').click();
    await flush();
    expect(app.S.view).toBe('search');
    expect(view().querySelector('[data-pa-search-tab] input')).toBe(document.activeElement);
    Object.defineProperty(win(), 'clientWidth', { value: 420, configurable: true });
    expect(nav.fitLayout(win())).toBe('tabs');
    expect(document.querySelector('[data-pa-tabs]').hidden).toBe(false);
  });
});

describe('the phone tabs', () => {
  it('Library · Collections · Search: tiles for the collections, search full screen', async () => {
    document.body.classList.add('phone-shell');
    answers['/api/photos/albums'] = { places: [{ key: 'a' }], things: [{ key: 't' }] };
    answers['/api/photos/search'] = { total: 1, next_offset: null, days: [{ date: '2026-10-08', items: [photo(1)] }] };
    await open({ faces: { enabled: false }, is_admin: false }, { map: false });
    const tabs = [...document.querySelectorAll('[data-pa-tab]')];
    expect(tabs.map((b) => b.textContent.trim())).toEqual(['Library', 'Collections', 'Search']);
    expect(document.querySelector('[data-pa-tabs]').hidden).toBe(false);
    expect(document.querySelector('[data-pa-tab="timeline"]').getAttribute('aria-current')).toBe('page');
    expect(document.querySelectorAll('[data-focus-first]')).toHaveLength(1); // the tab, not the hidden sidebar
    expect(document.querySelector('[data-focus-first]').dataset.paTab).toBe('timeline');
    document.querySelector('[data-pa-tab="collections"]').click();
    await flush();
    const shown = [...view().querySelectorAll('[data-open]')].map((b) => b.dataset.open);
    expect(shown).not.toContain('people'); // faces are off
    expect(shown).not.toContain('map'); // turned off
    expect(shown).not.toContain('timeline');
    expect(shown).toContain('folders');
    expect(view().querySelector('[data-open="places"] .pa-ctile-count').textContent).toBe('1');
    view().querySelector('[data-open="places"]').click();
    await flush();
    expect(app.S.view).toBe('places');
    expect(document.querySelector('[data-pa-tab="collections"]').getAttribute('aria-current')).toBe('page');
    document.querySelector('[data-pa-tab="search"]').click();
    await flush();
    const form = view().querySelector('[data-pa-search-tab]');
    form.querySelector('input').value = 'beach';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(view().textContent).toMatch(/Photos with “beach”/);
    expect(view().querySelector('[data-pa-search-tab] input').value).toBe('beach'); // the field stays over the results
    expect(document.querySelector('[data-pa-tab="search"]').getAttribute('aria-current')).toBe('page');
  });

  it('their rules: 44 px or more, clear of the home bar, the same size whichever is shown', async () => {
    const { readFileSync } = await import('node:fs');
    const { resolve } = await import('node:path');
    const css = readFileSync(resolve(__dirname, '..', 'styles/photos-app-lazy.css'), 'utf8');
    const rule = (sel) => css.match(new RegExp(`\\n${sel.replace(/[.[\]]/g, '\\$&')} \\{[^}]*\\}`))?.[0] || '';
    expect(Number(rule('.pa-tab').match(/min-height: (\d+)px/)[1])).toBeGreaterThanOrEqual(44);
    expect(rule('.pa-tabs')).toContain('order: -1');
    expect(css).not.toContain('body.phone-own-tabs .phone-tabs');
    expect(rule('.pa-tab.is-active')).not.toMatch(/font-weight|padding|border|font-size|height/);
    expect(css).toMatch(/\.pa-is-tabs \.pa-sel-act \{[^}]*min-height: 44px/);
  });
});

describe('Memories', () => {
  const TRIP = [
    { month: '2026-10', count: 4, places: ['Halifax'], covers: [1, 2] },
    { month: '2026-07', count: 1, places: ['Lunenburg'], covers: [5], edges: [512] },
    { month: '2026-05', count: 0, places: ['Halifax'], covers: [] },
  ];

  it('finds trips away from home and On this day, with covers from the index alone', () => {
    const months = mem.monthsOf({ months: TRIP });
    expect(mem.homeOf(months)).toBe('Halifax');
    expect(mem.tripsOf(months).map((x) => [x.m.key, x.at])).toEqual([['2026-07', 4]]);
    const list = mem.memoriesFrom(
      { date: '12-08', years: [{ year: 2019, years_ago: 7, count: 2, items: [photo(9, { thumb: false }), photo(8)] }] },
      months
    );
    expect(list.map((m) => [m.title, m.short, m.sub, m.cover])).toEqual([
      ['On this day', 'On this day · 2019', 'Dec 8, 2019 · 2 photos', 8],
      ['Lunenburg', 'Lunenburg', 'July 2026', 5],
    ]);
    expect([list[0].year, list[0].day, list[0].items.length]).toEqual([2019, '2026-12-08', 2]);
    expect(mem.memoriesFrom({ skipped: true, years: [{ year: 2019, items: [] }] }, [])).toEqual([]);
    expect(String(mem.rowHtml([]))).toBe('');
  });

  it('shows a row over the Library that opens its photos, and never asks for an original', async () => {
    library(TRIP);
    answers['/api/photos/on-this-day'] = {
      date: '12-08',
      years: [{ year: 2019, years_ago: 7, count: 1, items: [photo(9, { thumb_edge: 512 })] }],
    };
    await open();
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-mem')).toHaveLength(2));
    const srcs = [...view().querySelectorAll('.pa-memories img')].map((i) => i.getAttribute('src'));
    // each asked by its picture's edge, so a sharper remade one is not served from the cache
    expect(srcs).toEqual(['/api/media/thumbnail/9?v=512&w=256', '/api/media/thumbnail/5?v=512&w=256']);
    expect(calls.some((c) => /\/api\/fs\/(preview|download)/.test(c[1]))).toBe(false);
    view().querySelector('[data-mem="1"]').click();
    await flush();
    expect(calls.map((c) => c[1])).toContain('/api/photos/timeline?offset=4&limit=1&group=day');
    expect(view().querySelector('.pa-title').textContent).toBe('Lunenburg');
    expect(tiles()).toHaveLength(1);
    view().querySelector('[data-pa-back]').click();
    await flush();
    expect(app.S.view).toBe('timeline');
    // read once per opening: the Library drawn again uses them at once
    expect(calls.filter((c) => c[1].startsWith('/api/photos/on-this-day'))).toHaveLength(1);
    expect(view().querySelectorAll('.pa-mem')).toHaveLength(2);
  });

  it('draws On this day as the boards do: the date and count, the year alone on a phone', () => {
    const [day, trip] = mem.memoriesFrom(
      { date: '12-08', years: [{ year: 2019, years_ago: 7, count: 14, items: [photo(8)] }] },
      mem.monthsOf({ months: TRIP })
    );
    const box = document.createElement('ul');
    box.innerHTML = String(mem.cardHtml(day, 0)) + String(mem.cardHtml(trip, 1));
    const [a, b] = [...box.querySelectorAll('.pa-mem')];
    expect(a.querySelector('.pa-mem-wide').textContent).toBe('On this day');
    expect(a.querySelector('.pa-mem-short').textContent).toBe('On this day · 2019');
    expect(a.querySelector('.pa-mem-s').textContent).toBe('Dec 8, 2019 · 14 photos');
    // a narrow card breaks the line between the date and the count, never inside either
    expect([...a.querySelectorAll('.pa-mem-nw')].map((e) => e.textContent)).toEqual(['Dec 8, 2019', '14 photos']);
    expect(b.querySelectorAll('.pa-mem-nw')).toHaveLength(1);
    expect(a.querySelector('.sr-only')?.textContent).toBe('On this day · 2019, Dec 8, 2019 · 14 photos');
    expect(a.dataset.memKind).toBe('day');
    // a trip's title is the same on a phone: one title only
    expect(b.querySelectorAll('.pa-mem-t')).toHaveLength(1);
    expect(b.querySelector('.pa-mem-wide, .pa-mem-short')).toBeNull();
    // the row is named for screen readers only, as the boards draw no heading over it
    const row = document.createElement('div');
    row.innerHTML = String(mem.rowHtml([day]));
    expect(row.querySelector('#pa-mem-h').className).toBe('sr-only');
  });

  it('a card opens every photo of that day in the viewer, read again when the row had only the first', async () => {
    library(TRIP);
    const first = [photo(9), photo(8)];
    const all = [photo(9), photo(8), photo(7, { asleep: true }), photo(6)];
    answers['/api/photos/on-this-day'] = (url) =>
      url.includes('year=')
        ? { date: '12-08', years: [{ year: 2019, years_ago: 7, count: 4, items: all }] }
        : { date: '12-08', years: [{ year: 2019, years_ago: 7, count: 4, items: first }] };
    await open();
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-mem')).toHaveLength(2));
    view().querySelector('[data-mem="0"]').click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalled());
    expect(calls.map((c) => c[1])).toContain('/api/photos/on-this-day?date=2026-12-08&year=2019');
    // the viewer moves through the day's photos that are awake, from the first
    expect(viewer).toHaveBeenCalledWith(photo(9).path, 'p9.jpg', null, [photo(9), photo(8), photo(6)]);
    expect(app.S.view).toBe('timeline'); // the Library stays behind the viewer
    // a failed read still opens the photos the row had
    viewer.mockClear();
    answers['/api/photos/on-this-day'] = new Error('down');
    expect(await mem.dayPhotos({ ...app.S.memories[0] })).toEqual(first);
    // a card with no photo it may open opens nothing
    expect(await mem.dayPhotos({ kind: 'day', count: 0, items: [] })).toEqual([]);
  });

  it('reads the memories again when the person changes what they show', async () => {
    library(TRIP);
    answers['/api/photos/on-this-day'] = { date: '12-08', years: [] };
    await open();
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-mem')).toHaveLength(1));
    expect(app.S.memories).not.toBeNull();
    app.applyPrefs({ ...PREFS }, false);
    expect(app.S.memories).not.toBeNull(); // the same choices: kept
    app.applyPrefs({ ...PREFS, on_this_day: false }, false);
    expect(app.S.memories).toBeNull();
  });

  const MORE = [
    {
      kind: 'place',
      key: 'place:2026-07:Lunenburg',
      place: 'Lunenburg',
      month: '2026-07',
      year: 2026,
      count: 30,
      cover: 5,
      edge: 512,
    },
    {
      kind: 'place',
      key: 'place:2024-06:Halifax',
      place: 'Halifax',
      month: '2024-06',
      year: 2024,
      count: 38,
      cover: 6,
      edge: 512,
    },
    { kind: 'birthday', key: 'birthday:4:2023', name: 'Sam', age: 9, year: 2023, count: 52, cover: 7, edge: 0 },
    { kind: 'birthday', key: 'birthday:5:2022', name: 'Den', age: null, year: 2022, count: 3, cover: null, edge: 0 },
    {
      kind: 'theme',
      key: 'theme:winter_walks:2022',
      theme: 'winter_walks',
      year: 2022,
      count: 21,
      cover: 8,
      edge: 512,
    },
    { kind: 'theme', key: 'theme:parties:2022', theme: 'parties', year: 2022, count: 9, cover: 8, edge: 512 },
  ];

  it('adds a month at one place, birthdays and themed sets as the boards name them', () => {
    const list = mem.memoriesFrom(null, mem.monthsOf({ months: TRIP }), MORE);
    // a month at a place a trip card shows already is left out; a theme this app has no words for too
    expect(list.map((m) => [m.kind, m.title, m.short, m.sub, m.cover])).toEqual([
      ['trip', 'Lunenburg', 'Lunenburg', 'July 2026', 5],
      ['place', 'Halifax in June', 'Halifax in June', '2024 · 38 photos', 6],
      ['birthday', 'Sam turns 9', 'Sam turns 9', '2023 · 52 photos', 7],
      ['birthday', "Den's birthday", "Den's birthday", '2022 · 3 photos', null],
      ['theme', 'Winter walks', 'Winter walks', '2022 · 21 photos', 8],
    ]);
    expect(list[2].parts).toEqual(['2023', '52 photos']);
    expect(mem.moreTitle({ kind: 'theme', theme: 'sunsets' })).toBe('Sunsets');
    expect(mem.moreTitle({ kind: 'theme', theme: 'snow_days' })).toBe('Snow days');
    expect(mem.moreTitle({ kind: 'theme', theme: 'beach_days' })).toBe('Beach days');
    expect(mem.moreFrom([{ kind: 'place', place: 'Rome', month: '2024-06', year: 2024, count: 2 }])).toEqual([]); // no key
  });

  it('opens a server memory in the grid with Back, and the rest show when it can’t be read', async () => {
    library(TRIP);
    answers['/api/photos/on-this-day'] = { date: '12-08', years: [] };
    answers['/api/photos/memories'] = { memories: MORE };
    answers['/api/photos/memories/photos'] = {
      key: 'theme:winter_walks:2022',
      total: 1,
      next_offset: null,
      days: [{ date: '2022-01-04', count: 1, items: [photo(8)] }],
    };
    await open();
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-mem')).toHaveLength(5));
    const walks = /** @type {HTMLElement} */ (view().querySelector('[data-mem="4"]'));
    expect(walks.dataset.memKind).toBe('theme');
    walks.click();
    await flush();
    expect(calls.map((c) => c[1])).toContain(
      '/api/photos/memories/photos?key=theme%3Awinter_walks%3A2022&offset=0&limit=300'
    );
    expect(view().querySelector('.pa-title').textContent).toBe('Winter walks');
    expect(tiles()).toHaveLength(1);
    view().querySelector('[data-pa-back]').click();
    await flush();
    expect(app.S.view).toBe('timeline');

    app.S.memories = null;
    answers['/api/photos/memories'] = new Error('down');
    expect((await mem.loadMemories(PREFS, mem.monthsOf({ months: TRIP }))).map((m) => m.kind)).toEqual(['trip']);
  });

  it('lists the server memories in the Memories collection too', async () => {
    library(TRIP);
    answers['/api/photos/on-this-day'] = { date: '12-08', years: [] };
    answers['/api/photos/memories'] = { memories: MORE.slice(2, 3) };
    await open();
    click(item('memories'));
    await vi.waitFor(() => expect(view().querySelectorAll('.pa-mem-grid .pa-mem')).toHaveLength(2));
    expect(view().querySelector('[data-mem="1"] .pa-mem-t').textContent).toBe('Sam turns 9');
  });

  it('asks for HDR pictures only on a screen that shows HDR', async () => {
    const api = await import('../components/photos-app/api.js');
    const saved = window.matchMedia;
    try {
      window.matchMedia = /** @type {any} */ ((q) => ({ matches: q === '(dynamic-range: high)' }));
      expect(api.hdrScreen()).toBe(true);
      expect(api.coverUrl(9, 512)).toBe('/api/media/thumbnail/9?v=512&w=256&hdr=1');
      expect(api.coverUrl(9)).toBe('/api/media/thumbnail/9?w=256&hdr=1');
      window.matchMedia = /** @type {any} */ (() => ({ matches: false }));
      expect(api.coverUrl(9, 512)).toBe('/api/media/thumbnail/9?v=512&w=256');
      expect(api.coverUrl(9)).toBe('/api/media/thumbnail/9?w=256');
    } finally {
      window.matchMedia = saved;
    }
  });

  it('is left out when there is none, and the switch in the view options keeps the choice', async () => {
    answers['/api/photos/on-this-day'] = { years: [] };
    await open();
    expect(view().querySelector('.pa-memories')).toBeNull();
    library(TRIP);
    answers['/api/photos/on-this-day'] = { years: [] };
    await open();
    await vi.waitFor(() => expect(view().querySelector('.pa-memories')).not.toBeNull());
    const memset = /** @type {HTMLElement} */ (document.querySelector('[data-pa-memset]'));
    expect(memset.getAttribute('aria-checked')).toBe('true');
    memset.click();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ memories: false });
    expect(memset.getAttribute('aria-checked')).toBe('false');
    expect(view().querySelector('.pa-memories')).toBeNull();
    memset.click();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ memories: true });
    expect(view().querySelector('.pa-memories')).not.toBeNull();
    // turned off: not even asked for
    calls.length = 0;
    await open({}, { memories: false });
    expect(calls.some((c) => c[1].startsWith('/api/photos/on-this-day'))).toBe(false);
    expect(calls.some((c) => c[1].startsWith('/api/photos/memories'))).toBe(false);
    expect(view().querySelector('.pa-memories')).toBeNull();
  });
});

describe('selecting', () => {
  const ready = async (ov = {}) => {
    await open(ov);
    await vi.waitFor(() => expect(tiles()).toHaveLength(4));
  };

  it('Select, a click, Shift for a range, a day’s circle and Escape', async () => {
    await ready();
    const btn = /** @type {HTMLElement} */ (document.querySelector('[data-pa-select]'));
    expect(btn.textContent).toBe('Select');
    btn.click();
    expect(btn.getAttribute('aria-pressed')).toBe('true');
    expect(win().classList.contains('pa-is-selecting')).toBe(true);
    expect(bar().hidden).toBe(false);
    expect(bar().querySelector('[role="status"]').textContent).toBe('0 selected');
    expect(bar().querySelector('[data-sel-act="download"]').disabled).toBe(true);
    expect(bar().querySelector('[data-sel-act="download"]').title).toMatch(/Select photos first/);
    click(tile(0));
    expect(tile(0).getAttribute('aria-pressed')).toBe('true');
    expect(tile(1).getAttribute('aria-pressed')).toBe('false');
    click(tile(3), { shiftKey: true });
    expect(tiles().map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'true', 'true', 'true']);
    const status = bar().querySelector('[role="status"]');
    expect(status.textContent).toBe('4 selected');
    expect(bar().querySelector('[role="status"]')).toBe(status); // one live region, kept
    expect(viewer).not.toHaveBeenCalled();
    const day = /** @type {HTMLElement} */ (view().querySelector('[data-dsel]'));
    expect(day.getAttribute('aria-pressed')).toBe('true');
    click(day); // all of the day were ticked: the circle unticks them
    expect([tile(0), tile(1)].map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'false']);
    expect(day.getAttribute('aria-pressed')).toBe('false');
    win().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(bar().hidden).toBe(true);
    expect(tile(0).hasAttribute('aria-pressed')).toBe(false);
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    click(tile(0));
    await vi.waitFor(() => expect(viewer).toHaveBeenCalled()); // a click opens again
  });

  it('starts with Ctrl/⌘-click, a tile’s circle, a day’s circle or a long press', async () => {
    await ready();
    click(tile(1), { ctrlKey: true });
    expect(sel.selecting()).toBe(true);
    expect(tile(1).getAttribute('aria-pressed')).toBe('true');
    click(tile(1), { metaKey: true });
    expect(tile(1).getAttribute('aria-pressed')).toBe('false');
    sel.stopSelect();
    click(tile(2).querySelector('.pa-tcheck'));
    expect(sel.SEL.chosen.has(photo(3).path)).toBe(true);
    sel.stopSelect();
    click(view().querySelectorAll('[data-dsel]')[0]);
    expect([...sel.SEL.chosen]).toEqual([photo(1).path, photo(2).path]);
    sel.stopSelect();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const down = new Event('pointerdown', { bubbles: true });
    Object.assign(down, { pointerType: 'touch', clientX: 5, clientY: 5 });
    tile(3).dispatchEvent(down);
    vi.advanceTimersByTime(tl.LONG_PRESS + 10);
    vi.useRealTimers();
    expect(sel.SEL.chosen.has(photo(4).path)).toBe(true);
    click(tile(3)); // the click that ends the press neither opens nor unticks
    expect(sel.SEL.chosen.has(photo(4).path)).toBe(true);
    expect(viewer).not.toHaveBeenCalled();
  });

  it('adds to an album, marks favourites, shares one photo, downloads and moves to the bin', async () => {
    answers['/api/photos/shared-albums'] = { albums: [{ id: 'a1', title: 'Summer' }] };
    answers['POST /api/photos/shared-albums/a1/photos'] = {
      added: [photo(1).path],
      skipped: [{ path: photo(2).path }],
    };
    answers['PUT /api/fs/photo/meta'] = (url) => {
      if (url.includes('p2.jpg')) throw new Error('read only');
      return {};
    };
    answers['POST /api/fs/delete'] = { results: [{ ok: true }, { ok: false, error: 'refused' }] };
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null);
    await ready();
    sel.startSelect();
    click(tile(0));
    bar().querySelector('[data-sel-act="link"]').click();
    await vi.waitFor(() => expect(shareLink).toHaveBeenCalledWith(photo(1).path, 'p1.jpg'));
    bar().querySelector('[data-sel-act="download"]').click();
    expect(opened.mock.calls.at(-1)[0]).toContain('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fp1.jpg');
    click(tile(1));
    expect(bar().querySelector('[data-sel-act="link"]').disabled).toBe(true); // one photo at a time
    expect(bar().querySelector('[data-sel-act="link"]').title).toMatch(/one photo at a time/);
    bar().querySelector('[data-sel-act="download"]').click();
    expect(opened.mock.calls.at(-1)[0]).toContain('/api/fs/download-zip?paths=%2Fmnt%2Fuser%2FPhotos%2Fp1.jpg&paths=');
    bar().querySelector('[data-sel-act="album"]').click();
    await flush();
    bar().querySelector('[data-album="a1"]').click();
    await flush();
    expect(calls.find((c) => c[1] === '/api/photos/shared-albums/a1/photos')[2]).toEqual({
      paths: [photo(1).path, photo(2).path],
    });
    expect(toasts.map((x) => x[0])).toEqual(
      expect.arrayContaining(['1 photo added', expect.stringMatching(/not added.*: 1$/)])
    );
    expect(sel.selecting()).toBe(false);

    sel.startSelect();
    click(tile(0));
    click(tile(1));
    bar().querySelector('[data-sel-act="fav"]').click();
    await flush();
    const puts = calls.filter((c) => c[0] === 'PUT' && c[1].startsWith('/api/fs/photo/meta'));
    expect(puts.map((c) => [c[1], c[2]])).toEqual([
      ['/api/fs/photo/meta?path=%2Fmnt%2Fuser%2FPhotos%2Fp1.jpg', { favourite: true }],
      ['/api/fs/photo/meta?path=%2Fmnt%2Fuser%2FPhotos%2Fp2.jpg', { favourite: true }],
    ]);
    expect(toasts.slice(-2)).toEqual([
      ['Marked as favourites: 1', 'success'],
      ['Photos that could not be changed: 1', 'warn'],
    ]);

    sel.startSelect();
    click(tile(0));
    click(tile(3));
    bar().querySelector('[data-sel-act="bin"]').click();
    await flush();
    expect(toast.showDangerConfirm.mock.calls.at(-1)[1]).toMatch(/Photos: 2\. They go to the Trash/);
    expect(calls.find((c) => c[1] === '/api/fs/delete')[2]).toEqual({ paths: [photo(1).path, photo(4).path] });
    expect(toasts.slice(-2)).toEqual([
      ['Moved to Trash: 1', 'success'],
      ['Photos that could not be changed: 1', 'warn'],
    ]);
    opened.mockRestore();
  });

  it('asks first when a photo sleeps, and offers each person only what they may do', async () => {
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null);
    await ready();
    sel.startSelect();
    click(tile(2)); // on a sleeping drive
    toast.showConfirmToast.mockClear();
    bar().querySelector('[data-sel-act="download"]').click();
    expect(toast.showConfirmToast.mock.calls[0][1]).toMatch(/Photos asleep: 1\. This wakes their drive/);
    expect(opened).toHaveBeenCalledTimes(1);
    sel.stopSelect();
    const acts = () => [...bar().querySelectorAll('[data-sel-act]')].map((b) => b.dataset.selAct);
    await ready({ can_album: false, can_link: false }); // a guest
    sel.startSelect();
    expect(acts()).toEqual(['download']);
    sel.stopSelect();
    await ready({ can_link: false }); // a kid
    sel.startSelect();
    expect(acts()).toEqual(['album', 'fav', 'download', 'bin']);
    opened.mockRestore();
  });

  it('works in a list view too: Ctrl-click, Shift range and the day’s circle', async () => {
    answers['/api/photos/favourites'] = {
      total: 3,
      next_offset: null,
      days: [
        { date: '2026-10-08', count: 2, items: [photo(1), photo(2)] },
        { date: '2026-10-01', count: 1, items: [photo(4)] },
      ],
    };
    await open({}, {}, { view: 'favourites' });
    click(tile(0), { ctrlKey: true });
    click(tile(2), { shiftKey: true });
    expect(tiles().map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'true', 'true']);
    const day = /** @type {HTMLElement} */ (view().querySelector('[data-dsel-range="2-2"]'));
    expect(day.getAttribute('aria-pressed')).toBe('true');
    click(day);
    expect(tile(2).getAttribute('aria-pressed')).toBe('false');
    item('places').click(); // another view: the selection ends
    await flush();
    expect(sel.selecting()).toBe(false);
  });
});

describe('what is happening', () => {
  it('says that Kib reads (the folder to administrators), or that folders wait for a drive', () => {
    expect(String(statusHtml({ state: 'reading', files: 12, folder: 'Trips' }))).toMatch(
      /Kib is reading photos in Trips\. Files read so far: 12\./
    );
    expect(String(statusHtml({ state: 'reading', files: 3 }))).toMatch(
      /Kib is reading photos\. Files read so far: 3\./
    );
    expect(String(statusHtml({ state: 'waiting', waiting: 2 }))).toMatch(/waiting for their drive to wake: 2/);
    expect(String(statusHtml({ state: 'idle' }))).toBe('');
    expect(String(statusHtml(null))).toBe('');
  });

  it('puts the line over the Library and over an empty one', async () => {
    await open({ reading: { state: 'reading', files: 7 } });
    expect(view().querySelector('.pa-status').textContent).toMatch(/Files read so far: 7/);
    await open({ photos: 0, reading: { state: 'waiting', waiting: 1 } });
    expect(view().querySelector('.pa-status').textContent).toMatch(/waiting for their drive/);
    expect(view().querySelector('[data-pa-add-folders]')).not.toBeNull();
  });
});
