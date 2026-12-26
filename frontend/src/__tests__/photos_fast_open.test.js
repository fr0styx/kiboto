/** Fast-open optimization tests for Photos (SWR instant timeline paint, parallel fetches, reconciliation, eager tiles). */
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

vi.mock('../api.js', async () => {
  const actual = await vi.importActual('../api.js');
  return {
    ...actual,
    api: {
      get: (url) => answer('GET', url),
      put: (url, body) => answer('PUT', url, body),
      post: (url, body) => answer('POST', url, body),
      delete: (url) => answer('DELETE', url),
    },
  };
});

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
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: vi.fn() }));
vi.mock('../components/photos-app/viewer.js', () => ({ openViewer: vi.fn() }));

const { auth } = await import('../api.js');
const swr = await import('../app-swr.js');
const app = await import('../components/photos-app/photos-app.js');
const timeline = await import('../components/photos-app/timeline.js');
const grid = await import('../components/photos-app/grid.js');
const memories = await import('../components/photos-app/memories.js');

function later() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};

const photo = (n, extra = {}) => ({
  path: `/mnt/user/Photos/p${n}.jpg`,
  name: `p${n}.jpg`,
  file_id: n,
  thumb: true,
  thumb_edge: 512,
  width: 4000,
  height: 3000,
  mtime: 1700000000 + n,
  place: 'Rome',
  ...extra,
});

const view = () => document.querySelector('[data-pa-view]');

describe('Photos fast-open (SWR, parallel fetch, reconciliation, eager priority)', () => {
  beforeEach(() => {
    calls.length = 0;
    toasts.length = 0;
    answers = {};
    document.body.innerHTML = '';
    document.documentElement.className = 'has-auth-session';
    localStorage.clear();
    swr._resetSwrForTesting();
    auth.setToken('tok-photos-test', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u1');
    app.S.view = 'timeline';
    app.S.started = false;
    app.S.overview = null;
    app.S.prefs = null;
    app.S.memories = null;
    app.S.pick = null;
    app.S.folder = '';
    timeline.Z.zoom = '';
  });

  afterEach(() => {
    timeline.stopTimeline();
    auth.clearToken();
    localStorage.clear();
  });

  it('paints cached SWR timeline + memories synchronously (< 1 tick) without "Reading…" flash', async () => {
    const ov = { index: true, photos: 3, is_admin: true, me: 'ann', prefs: { start: 'timeline', group: 'day' } };
    const months = { total: 3, months: [{ month: '2024-05', count: 3, places: ['Rome'], covers: [1], edges: [512] }] };
    const tl0 = {
      total: 3,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 3, items: [photo(1), photo(2), photo(3)] }],
    };
    const memRaw = {
      otd: { date: '05-02', years: [{ year: 2020, years_ago: 4, count: 1, items: [photo(9)] }] },
      more: [
        { kind: 'theme', key: 'theme:snow_days:2022', theme: 'snow_days', year: 2022, count: 4, cover: 4, edge: 512 },
      ],
    };

    swr.writeSwr('photos:overview', ov);
    swr.writeSwr('photos:months', months);
    swr.writeSwr('photos:timeline:0', tl0);
    swr.writeSwr('photos:memories', memRaw);

    const dOv = later();
    const dMo = later();
    const dTl = later();
    answers['/api/photos/overview'] = () => dOv.promise;
    answers['/api/photos/timeline/months'] = () => dMo.promise;
    answers['/api/photos/timeline'] = () => dTl.promise;
    answers['/api/photos/on-this-day'] = { date: '05-02', years: memRaw.otd.years };
    answers['/api/photos/memories'] = { memories: memRaw.more };
    answers['/api/photos/albums'] = { places: [], things: [] };
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = { albums: [] };

    const opening = app.openPhotos();

    // Synchronously in the opening frame (0 ticks, before any server promise resolves):
    const win = document.getElementById('photos-window');
    expect(win?.classList.contains('open')).toBe(true);
    expect(view().textContent).not.toContain('Reading…');
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(3);
    expect(view().querySelector('.pa-tile img')?.getAttribute('fetchpriority')).toBe('high');
    expect(view().querySelectorAll('.pa-mem')).toHaveLength(2);

    // Hydrated theme memory has a working load() closure even after JSON roundtrip
    expect(typeof app.S.memories?.[1]?.load).toBe('function');

    const firstTileEl = view().querySelector('.pa-tile');
    const firstMemEl = view().querySelector('.pa-mem');

    // Unchanged fresh responses reconcile cleanly without resetting DOM nodes
    dOv.resolve(ov);
    dMo.resolve(months);
    dTl.resolve(tl0);
    await opening;
    await flush();

    expect(view().querySelector('.pa-tile')).toBe(firstTileEl);
    expect(view().querySelector('.pa-mem')).toBe(firstMemEl);
  });

  it('launches overview and months in parallel on cold open and seeds SWR for subsequent opens', async () => {
    const dOv = later();
    const dMo = later();
    answers['/api/photos/overview'] = () => dOv.promise;
    answers['/api/photos/timeline/months'] = () => dMo.promise;
    answers['/api/photos/timeline'] = (url) => {
      const q = new URLSearchParams(url.split('?')[1]);
      const off = Number(q.get('offset') || 0);
      const lim = Number(q.get('limit') || 300);
      const all = [photo(1), photo(2), photo(3)];
      const slice = all.slice(off, off + lim);
      return {
        total: 3,
        next_offset: off + slice.length < all.length ? off + slice.length : null,
        days: slice.length ? [{ date: '2024-05-02', count: 3, items: slice }] : [],
      };
    };
    answers['/api/photos/on-this-day'] = { date: '05-02', years: [] };
    answers['/api/photos/memories'] = { memories: [] };
    answers['/api/photos/albums'] = { places: [], things: [] };
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = { albums: [] };

    const opening = app.openPhotos();
    await Promise.resolve();

    // Both overview and months must already be in flight in parallel before overview resolves
    const urlsBeforeOv = calls.map((c) => c[1]);
    expect(urlsBeforeOv).toContain('/api/photos/overview');
    expect(urlsBeforeOv).toContain('/api/photos/timeline/months');
    // Cold open without SWR months must NOT fire timeline(0, 300) before months resolves
    expect(urlsBeforeOv.some((u) => u.startsWith('/api/photos/timeline?'))).toBe(false);

    dOv.resolve({ index: true, photos: 3, is_admin: true, me: 'ann', prefs: { start: 'timeline', group: 'day' } });
    dMo.resolve({ total: 3, months: [{ month: '2024-05', count: 3, places: [], covers: [1] }] });
    await opening;
    await flush();

    expect(calls.map((c) => c[1])).toContain('/api/photos/timeline?offset=0&limit=3&group=day');
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(3);
    expect(swr.readSwr('photos:overview')?.data.photos).toBe(3);
    expect(swr.readSwr('photos:months')?.data.total).toBe(3);
    expect(swr.readSwr('photos:timeline:0')?.data.total).toBe(3);
    expect(swr.readSwr('photos:memories')?.data).toEqual({ otd: { date: '05-02', years: [] }, more: [] });
  });

  it('fires overview, months, and timeline(0, min(300, count)) in parallel when SWR months exists without timeline:0', async () => {
    const ov = { index: true, photos: 5, is_admin: true, me: 'ann', prefs: { start: 'timeline', group: 'day' } };
    const months = { total: 5, months: [{ month: '2024-05', count: 5, places: [], covers: [1] }] };
    swr.writeSwr('photos:overview', ov);
    swr.writeSwr('photos:months', months);

    const dOv = later();
    const dMo = later();
    const dTl = later();
    answers['/api/photos/overview'] = () => dOv.promise;
    answers['/api/photos/timeline/months'] = () => dMo.promise;
    answers['/api/photos/timeline'] = () => dTl.promise;
    answers['/api/photos/on-this-day'] = { years: [] };
    answers['/api/photos/memories'] = { memories: [] };
    answers['/api/photos/albums'] = { places: [], things: [] };
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = { albums: [] };

    const opening = app.openPhotos();
    await Promise.resolve();

    const inFlight = calls.map((c) => c[1]);
    expect(inFlight).toContain('/api/photos/overview');
    expect(inFlight).toContain('/api/photos/timeline/months');
    expect(inFlight.filter((u) => u === '/api/photos/timeline?offset=0&limit=5&group=day')).toHaveLength(1);

    dOv.resolve(ov);
    dMo.resolve(months);
    dTl.resolve({
      total: 5,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 5, items: [photo(1), photo(2), photo(3), photo(4), photo(5)] }],
    });
    await opening;
    await flush();

    // Timeline.pump() must NOT have fired a duplicate timeline(0, 5) request
    expect(calls.filter((c) => c[1].startsWith('/api/photos/timeline?'))).toHaveLength(1);
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(5);
  });

  it('reconciles added photos, empty library, folders start preference, memories updates, and transient errors cleanly', async () => {
    const oldOv = { index: true, photos: 2, is_admin: true, me: 'ann', prefs: { start: 'timeline', group: 'day' } };
    const oldMo = { total: 2, months: [{ month: '2024-05', count: 2, places: [], covers: [1] }] };
    const oldTl = {
      total: 2,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 2, items: [photo(1), photo(2)] }],
    };
    const oldMem = { otd: { date: '05-02', years: [] }, more: [] };
    swr.writeSwr('photos:overview', oldOv);
    swr.writeSwr('photos:months', oldMo);
    swr.writeSwr('photos:timeline:0', oldTl);
    swr.writeSwr('photos:memories', oldMem);

    // 1. Fresh response adds a photo + a memory while preserving scrollTop
    answers['/api/photos/overview'] = { ...oldOv, photos: 3 };
    answers['/api/photos/timeline/months'] = {
      total: 3,
      months: [{ month: '2024-05', count: 3, places: ['Rome'], covers: [1] }],
    };
    answers['/api/photos/timeline'] = {
      total: 3,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 3, items: [photo(1), photo(2), photo(3)] }],
    };
    answers['/api/photos/on-this-day'] = {
      date: '05-02',
      years: [{ year: 2019, years_ago: 5, count: 1, items: [photo(8)] }],
    };
    answers['/api/photos/memories'] = {
      memories: [
        { kind: 'theme', key: 'theme:snow_days:2022', theme: 'snow_days', year: 2022, count: 4, cover: 4, edge: 512 },
      ],
    };
    answers['/api/photos/albums'] = { places: [], things: [] };
    answers['/api/photos/shared-albums'] = { albums: [] };
    answers['/api/photos/smart-albums'] = { albums: [] };

    const p1 = app.openPhotos();
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(2);
    view().scrollTop = 42;
    await p1;
    await flush();
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(3);
    expect(view().scrollTop).toBe(42);
    expect(view().querySelectorAll('.pa-mem')).toHaveLength(2); // On this day + theme memory

    // 2. Transient network error keeps cached timeline visible and warns via toast
    app.S.started = false;
    answers['/api/photos/overview'] = new Error('network timeout');
    await app.openPhotos();
    expect(view().querySelectorAll('.pa-tile')).toHaveLength(3);
    expect(toasts.at(-1)).toEqual(['network timeout', 'warn']);

    // 3. Fresh overview saying photos: 0 transitions cleanly to empty library state
    app.S.started = false;
    answers['/api/photos/overview'] = { ...oldOv, photos: 0 };
    await app.openPhotos();
    expect(view().textContent).toMatch(/No photos you can open are in Photos yet/);

    // 4. Memories pref toggle reconciliation when months/firstPage are unchanged
    const sameMo = { total: 3, months: [{ month: '2024-05', count: 3, places: ['Rome'], covers: [1] }] };
    const sameTl = {
      total: 3,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 3, items: [photo(1), photo(2), photo(3)] }],
    };
    swr.writeSwr('photos:overview', {
      ...oldOv,
      photos: 3,
      prefs: { start: 'timeline', group: 'day', memories: true },
    });
    swr.writeSwr('photos:months', sameMo);
    swr.writeSwr('photos:timeline:0', sameTl);
    swr.writeSwr('photos:memories', {
      otd: { date: '05-02', years: [{ year: 2019, years_ago: 5, count: 1, items: [photo(8)] }] },
      more: [],
    });
    answers['/api/photos/overview'] = {
      ...oldOv,
      photos: 3,
      prefs: { start: 'timeline', group: 'day', memories: false },
    };
    answers['/api/photos/timeline/months'] = sameMo;
    answers['/api/photos/timeline'] = sameTl;
    await app.openPhotos();
    await flush();
    expect(view().querySelectorAll('.pa-mem')).toHaveLength(0);

    // 5. Auth 401 while user switched to another tab still displays alert; close cancels in-flight open
    const d401 = later();
    swr.writeSwr('photos:overview', { ...oldOv, photos: 3 });
    answers['/api/photos/overview'] = () => d401.promise;
    const pAuth = app.openPhotos();
    document.querySelector('[data-view="shared"]')?.click();
    d401.reject(Object.assign(new Error('auth expired'), { status: 401 }));
    await pAuth;
    expect(view().querySelector('[role="alert"]')?.textContent).toContain('auth expired');

    const dClose = later();
    answers['/api/photos/overview'] = () => dClose.promise;
    const pClose = app.openPhotos();
    document.getElementById('photos-window')?.querySelector('[data-paw="close"]')?.click();
    dClose.resolve({ ...oldOv, photos: 3 });
    await pClose;
    expect(document.getElementById('photos-window')?.classList.contains('open')).toBe(false);

    // 6. Fresh overview with prefs.start === 'folders' switches cleanly to folders
    app.S.started = false;
    swr.writeSwr('photos:overview', oldOv);
    swr.writeSwr('photos:months', oldMo);
    answers['/api/photos/overview'] = { ...oldOv, photos: 3, prefs: { start: 'folders', group: 'day' } };
    answers['/api/photos/folders'] = { path: '', crumbs: [], folders: [], state: 'ready', found: 0, days: [] };
    await app.openPhotos();
    await flush();
    expect(app.S.view).toBe('folders');
  });

  it('Timeline.seedFirstPage leaves m.done=false when cached slice is truncated below m.count', async () => {
    const monthsRes = { total: 3, months: [{ month: '2024-05', count: 3, places: [], covers: [1] }] };
    const truncatedSlice = {
      total: 2,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 2, items: [photo(1), photo(2)] }],
    };
    const tl = new timeline.Timeline(
      {
        main: document.createElement('div'),
        win: null,
        tools: document.createElement('div'),
        stage: document.createElement('div'),
        scrub: document.createElement('div'),
        bar: document.createElement('div'),
        prefs: () => ({ group: 'day' }),
        turn: () => 1,
        isCurrent: () => true,
        chosen: () => null,
        choose: () => false,
        chooseDay: () => {},
        head: () => '',
        bindHead: () => {},
        savePrefs: () => {},
      },
      1,
      monthsRes
    );
    tl.seedFirstPage(truncatedSlice);
    expect(tl.months[0].items).toHaveLength(2);
    expect(tl.months[0].done).toBe(false);
  });

  it('marks first ~18 above-the-fold tiles and top memory cards with eager + fetchpriority="high"', () => {
    for (let i = 0; i < 22; i++) {
      const jt = String(timeline.jtileHtml(photo(i + 1), i, null));
      const gt = String(grid.tileHtml(photo(i + 1), i, null));
      if (i < 18) {
        expect(jt).toContain('loading="eager"');
        expect(jt).toContain('fetchpriority="high"');
        expect(gt).toContain('loading="eager"');
        expect(gt).toContain('fetchpriority="high"');
      } else {
        expect(jt).toContain('loading="lazy"');
        expect(jt).toContain('decoding="async"');
        expect(jt).not.toContain('fetchpriority="high"');
        expect(gt).toContain('loading="lazy"');
        expect(gt).toContain('decoding="async"');
        expect(gt).not.toContain('fetchpriority="high"');
      }
    }
    for (let i = 0; i < 8; i++) {
      const mc = String(
        memories.cardHtml(
          {
            kind: 'theme',
            key: `k${i}`,
            title: 'T',
            short: 'T',
            sub: '2024',
            cover: i + 1,
            edge: 512,
            count: 2,
            load: async () => ({}),
          },
          i
        )
      );
      if (i < 6) {
        expect(mc).toContain('loading="eager"');
        expect(mc).toContain('fetchpriority="high"');
      } else {
        expect(mc).toContain('loading="lazy"');
        expect(mc).not.toContain('fetchpriority="high"');
      }
    }
  });

  it('refreshes memories against freshMonths when monthsChanged is true even if early memories resolved against stale swrMonths', async () => {
    const ov = {
      index: true,
      photos: 4,
      is_admin: true,
      me: 'ann',
      prefs: { start: 'timeline', group: 'day', memories: true },
    };
    const staleMonths = {
      total: 2,
      months: [{ month: '2024-05', count: 2, places: ['Rome'], covers: [1], edges: [512] }],
    };
    const freshMonths = {
      total: 4,
      months: [
        { month: '2024-06', count: 2, places: ['Paris'], covers: [3], edges: [512] },
        { month: '2024-05', count: 2, places: ['Rome'], covers: [1], edges: [512] },
      ],
    };
    const tl0 = {
      total: 2,
      next_offset: null,
      days: [{ date: '2024-05-02', count: 2, items: [photo(1), photo(2)] }],
    };
    const memRaw = {
      otd: { date: '05-02', years: [{ year: 2020, years_ago: 4, count: 1, items: [photo(9)] }] },
      more: [],
    };
    swr.writeSwr('photos:overview', ov);
    swr.writeSwr('photos:months', staleMonths);
    swr.writeSwr('photos:timeline:0', tl0);
    swr.writeSwr('photos:memories', memRaw);

    const dMonths = later();
    let otdCalls = 0;
    answers['/api/photos/overview'] = ov;
    answers['/api/photos/timeline/months'] = () => dMonths.promise;
    answers['/api/photos/timeline'] = () => ({
      total: 4,
      next_offset: null,
      days: [{ date: '2024-06-01', count: 2, items: [photo(3), photo(4)] }],
    });
    answers['/api/photos/on-this-day'] = () => {
      otdCalls += 1;
      return memRaw.otd;
    };
    answers['/api/photos/memories'] = () => ({ memories: [] });
    answers['/api/photos/counts'] = {};

    const openP = app.openPhotos();
    // Let early bindHead(box, staleMonths) resolve BEFORE freshMonths arrives
    await flush();
    expect(otdCalls).toBe(1);

    // Now resolve months with changed months -> must refresh memories against freshMonths!
    dMonths.resolve(freshMonths);
    await openP;
    await flush();
    expect(otdCalls).toBeGreaterThanOrEqual(2);
    expect(app.S.months.map((m) => m.key)).toContain('2024-06');
  });
});
