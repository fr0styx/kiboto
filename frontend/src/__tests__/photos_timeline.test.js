/** Photos' Timeline: justified rows that keep each photo's shape, Years · Months · Days, the date
 *  scrubber, Square tiles kept per person, months loaded as they come near with only nearby rows in
 *  the page, the keyboard on the grid, and thumbnails only from Kib's index. */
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
const viewer = vi.fn();
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: viewer }));
// Photos' own viewer (photos_viewer.test.js has it): here a photo opened there counts like one in Quick Look
vi.mock('../components/photos-app/viewer.js', () => ({
  openViewer: (list, i) => viewer(list[i].path, list[i].name, null, list),
}));

const app = await import('../components/photos-app/photos-app.js');
const tl = await import('../components/photos-app/timeline.js');
const { justify, ratioOf, targetHeight, estimate, tallest, edgeOf, GAP } =
  await import('../components/photos-app/justify.js');
const { yearMarks, scrubKey } = await import('../components/photos-app/scrubber.js');
const { yearsOf, monthTitle } = await import('../components/photos-app/zoom.js');

const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const view = () => document.querySelector('[data-pa-view]');
const now = () => tl.current();

/**
 * A library: each month (newest first) holds `per` photos over three days; a photo's offset in the
 * timeline is its number. `shape(o)` gives a photo's size.
 */
function library(
  keys,
  per,
  { shape = () => [4000, 3000], thumb = () => true, asleep = () => false, edge = () => undefined } = {}
) {
  answers['/api/photos/timeline/months'] = {
    total: keys.length * per,
    months: keys.map((k, i) => ({ month: k, count: per, places: ['Lisbon'], covers: [i * per + 1, i * per + 2] })),
  };
  const third = Math.ceil(per / 3);
  answers['/api/photos/timeline'] = (url) => {
    const q = new URLSearchParams(url.split('?')[1]);
    const off = Number(q.get('offset'));
    const lim = Number(q.get('limit'));
    const days = [];
    for (let o = off; o < Math.min(off + lim, keys.length * per); o++) {
      const key = keys[Math.floor(o / per)];
      const date = `${key}-${String(28 - 10 * Math.floor((o % per) / third)).padStart(2, '0')}`;
      const [width, height] = shape(o);
      const p = {
        path: `/p/${o}.jpg`,
        name: `${o}.jpg`,
        file_id: o + 1,
        thumb: thumb(o),
        width,
        height,
        place: 'Lisbon',
        asleep: asleep(o),
        thumb_edge: edge(o),
      };
      if (days.at(-1)?.date === date) days.at(-1).items.push(p);
      else days.push({ date, count: third, items: [p] });
    }
    return { total: keys.length * per, next_offset: off + lim < keys.length * per ? off + lim : null, days };
  };
}
const timelineAsks = () => calls.filter((c) => c[1].startsWith('/api/photos/timeline?'));
const open = async (prefs = {}) => {
  answers['/api/photos/overview'] = {
    index: true,
    photos: 9,
    is_admin: true,
    me: 'ann',
    prefs: { start: 'timeline', group: 'day', ...prefs },
  };
  await app.openPhotos();
  await flush();
  return now();
};
const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
const scroll = async (y) => {
  view().scrollTop = y;
  view().dispatchEvent(new Event('scroll'));
  await nextFrame();
  await flush();
};

beforeEach(() => {
  calls.length = 0;
  answers = {};
  document.body.innerHTML = '';
  viewer.mockClear();
  app.S.view = 'timeline';
  app.S.pick = null;
  app.S.started = true;
  tl.Z.zoom = '';
  answers['PUT /api/photos/settings/me'] = (_url, body) => ({ me: body });
});
afterEach(() => {
  tl.stopTimeline();
  delete window.DockManager;
});

describe('justified rows', () => {
  it('fill the width at about the target height and keep each photo’s shape', () => {
    const ratios = [1.5, 1.5, 0.75, 1.5, 1.5, 1.5, 1.5, 1.33, 1.33, 1.33, 0.75, 0.75, 1.33];
    const rows = justify(ratios, 800, 200);
    for (const r of rows.filter((x) => !x.last)) {
      expect(r.widths.reduce((a, b) => a + b, 0) + GAP * (r.widths.length - 1)).toBe(800);
      expect(r.height).toBeGreaterThan(140);
      expect(r.height).toBeLessThanOrEqual(240);
      expect(r.height).toBeLessThanOrEqual(Math.min(...r.widths.map((_w, k) => tallest(ratios[r.start + k]))) + 1);
    }
    const first = rows[0];
    expect(first.widths[0] / first.height).toBeCloseTo(1.5, 1); // a 3:2 photo stays 3:2
    expect(rows.flatMap((r) => r.widths)).toHaveLength(ratios.length);
    expect(rows.map((r) => r.start)).toEqual([0, ...rows.slice(0, -1).map((r) => r.end)]);
  });

  it('leave a day’s last row at the target height instead of stretching it', () => {
    const rows = justify([1.33, 1.33, 1.33], 1000, 200);
    const last = rows.at(-1);
    expect(last.last).toBe(true);
    expect(last.height).toBe(200);
    expect(last.widths.reduce((a, b) => a + b, 0)).toBeLessThan(1000);
    expect(justify([1.33], 1000, 200)).toEqual([{ start: 0, end: 1, height: 200, widths: [266], last: true }]);
  });

  it('close a row before a photo when that is nearer the target, and start the next with it', () => {
    const rows = justify([1, 1, 1, 3], 800, 200);
    expect(rows.map((r) => [r.start, r.end, r.height, r.last])).toEqual([
      [0, 3, 264, false],
      [3, 4, 97, true], // the panorama alone: no taller than its thumbnail allows
    ]);
    expect(justify([0.6, 0.6, 3], 280, 200).map((r) => [r.start, r.end, r.height])).toEqual([
      [0, 2, 230],
      [2, 3, 93],
    ]);
  });

  it('take 4:3 for a photo whose size is not known, and never draw a thumbnail much past its size', () => {
    expect(ratioOf({ width: 0, height: 900 })).toBeCloseTo(4 / 3);
    expect(ratioOf({})).toBeCloseTo(4 / 3);
    expect(ratioOf({ width: 3000, height: 4000 })).toBe(0.75);
    expect(ratioOf({ width: 100000, height: 10 })).toBe(5); // held in
    // a panorama alone in a wide row: drawn no taller than 1.3 x its 224 px thumbnail allows
    const [pano] = justify([4], 2000, 200);
    expect(pano.height).toBeLessThanOrEqual(Math.ceil(tallest(4)));
    expect(tallest(4)).toBeCloseTo((1.3 * 224) / 4);
    expect(tallest(0.75)).toBeCloseTo(1.3 * 224);
  });

  it('let each photo’s own thumbnail edge set how tall its row may be', () => {
    expect([edgeOf({ thumb_edge: 512 }), edgeOf({ thumb_edge: 0 }), edgeOf({}), edgeOf(null)]).toEqual([
      512, 224, 224, 224,
    ]);
    // a panorama alone: 1.3 x its thumbnail allows ~73 px at 224 px, ~166 px at 512 px
    expect(justify([4], 2000, 200)[0].height).toBe(73);
    expect(justify([4], 2000, 200, { edges: [512] })[0].height).toBe(166);
    expect(justify([4], 2000, 200, { edge: 512 })[0].height).toBe(166);
    // one older picture in a row holds the row to what it allows
    expect(justify([4, 4], 4000, 200, { edges: [512, 224] }).map((r) => r.height)).toEqual([73]);
    expect(justify([4, 4], 4000, 200, { edges: [512, 512] }).map((r) => r.height)).toEqual([166]);
    // a photo that cannot fill the width at the target never leaves an empty row before it
    expect(justify([4], 800, 200)).toEqual([{ start: 0, end: 1, height: 73, widths: [291], last: true }]);
    expect(justify([1.5, 4], 800, 200, { edges: [512, 224] }).every((r) => r.end > r.start)).toBe(true);
  });

  it('aim at ~200 px in a wide window, ~150 px from 520 px, ~110 px below, and estimate from counts', () => {
    expect([targetHeight(1280), targetHeight(960), targetHeight(520), targetHeight(400)]).toEqual([200, 150, 150, 110]);
    expect(estimate(0, 800, 200)).toBe(0);
    expect(estimate(30, 800, 200)).toBeGreaterThan(estimate(30, 800, 200, true) - 1);
    expect(estimate(10, 800, 200)).toBe(4 * (200 + GAP));
  });
});

describe('the scrubber', () => {
  it('thins the year labels so they never overlap', () => {
    const months = [
      { key: '2024-05', top: 0, height: 10 },
      { key: '2024-01', top: 10, height: 10 },
      { key: '2023-12', top: 20, height: 10 }, // 4 px further on a 200 px rail: left out
      { key: '2022-06', top: 300, height: 100 },
      { key: '2021-02', top: 600, height: 400 },
    ];
    expect(yearMarks(months, 1000, 200).map((m) => m.year)).toEqual(['2024', '2022', '2021']);
    expect(yearMarks(months, 1000, 2000).map((m) => m.year)).toEqual(['2024', '2023', '2022', '2021']);
    expect(yearMarks([], 0, 200)).toEqual([]);
  });

  it('moves a month with the arrows, a year with Page Up/Down, and to the ends with Home/End', () => {
    const keys = ['2024-05', '2024-03', '2023-11', '2023-04', '2022-05'];
    expect(scrubKey('ArrowDown', 0, keys)).toBe(1);
    expect(scrubKey('ArrowUp', 0, keys)).toBe(0);
    expect(scrubKey('ArrowDown', 4, keys)).toBe(4);
    expect(scrubKey('PageDown', 0, keys)).toBe(3); // May 2024 → the nearest month of 2023: April
    expect(scrubKey('PageDown', 3, keys)).toBe(4);
    expect(scrubKey('PageUp', 4, keys)).toBe(3);
    expect(scrubKey('PageUp', 2, keys)).toBe(0);
    expect(scrubKey('PageUp', 0, keys)).toBe(0);
    expect(scrubKey('PageDown', 4, keys)).toBe(4);
    expect([scrubKey('Home', 3, keys), scrubKey('End', 1, keys), scrubKey('x', 1, keys)]).toEqual([0, 4, null]);
    expect(scrubKey('ArrowDown', 0, [])).toBeNull();
  });

  it('is a slider that follows the month shown and jumps by keyboard and pointer', async () => {
    library(['2024-03', '2024-01', '2023-11', '2022-05'], 6);
    const t = await open();
    const rail = document.querySelector('[data-pa-rail]');
    expect(rail.getAttribute('role')).toBe('slider');
    expect(rail.getAttribute('aria-valuemax')).toBe('3');
    expect(document.querySelector('[data-pa-scrub]').hidden).toBe(false);
    expect(view().classList.contains('is-railed')).toBe(true);
    await scroll(t.months[2].top + 5);
    expect(rail.getAttribute('aria-valuenow')).toBe('2');
    expect(rail.getAttribute('aria-valuetext')).toBe(monthTitle('2023-11'));
    rail.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(view().scrollTop).toBe(Math.round(t.months[3].top));
    view().dispatchEvent(new Event('scroll'));
    rail.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageUp', bubbles: true }));
    expect(view().scrollTop).toBe(Math.round(t.months[2].top));
    rail.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true })); // not the slider's
    // the pointer half way down the 400 px rail: the middle of the timeline, the month named beside it
    rail.dispatchEvent(new MouseEvent('pointerdown', { clientY: 200, bubbles: true }));
    const bubble = document.querySelector('[data-pa-bubble]');
    expect(bubble.hidden).toBe(false);
    expect(view().scrollTop).toBe(Math.round(t.height / 2));
    rail.dispatchEvent(new MouseEvent('pointermove', { clientY: 400, bubbles: true }));
    await nextFrame();
    expect(bubble.textContent).toBe(monthTitle('2022-05'));
    expect(bubble.style.transform).toContain('translate3d(0,');
    rail.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }));
    expect(bubble.hidden).toBe(true);
    rail.dispatchEvent(new MouseEvent('pointermove', { clientY: 0, bubbles: true })); // hover: the label only
    await nextFrame();
    expect(bubble.textContent).toBe(monthTitle('2024-03'));
    rail.dispatchEvent(new MouseEvent('pointerleave', { bubbles: true }));
    expect(bubble.hidden).toBe(true);
  });
});

describe('zoom levels', () => {
  const keys = ['2024-03', '2024-01', '2023-11', '2022-05'];

  it('Years shows a tile per year; a year opens Months there, a month opens Days at it', async () => {
    library(keys, 3);
    await open();
    expect(document.querySelector('[data-pa-tools]').hidden).toBe(false);
    document.querySelector('[data-zoom="years"]').click();
    const years = [...view().querySelectorAll('.pa-year')];
    expect(years.map((b) => b.dataset.year)).toEqual(['2024', '2023', '2022']);
    expect(years[0].textContent).toMatch(/6 photos/);
    expect(years[0].querySelector('img').getAttribute('src')).toContain('/api/media/thumbnail/1');
    expect(document.querySelector('[data-zoom="years"]').getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelector('[data-pa-scrub]').hidden).toBe(true); // the rail is the Days zoom's

    years[1].click();
    expect(tl.Z.zoom).toBe('months');
    const cards = [...view().querySelectorAll('.pa-month')];
    expect(cards.map((b) => b.dataset.month)).toEqual(keys);
    expect(cards[2].getAttribute('aria-label')).toBe(`${monthTitle('2023-11')}, 3 photos`);
    expect(cards[2].querySelectorAll('.pa-mosaic img')).toHaveLength(2);
    expect(cards[2].textContent).toContain('Lisbon');
    expect(view().querySelectorAll('.pa-mon-y')).toHaveLength(3);

    cards[2].click();
    await flush();
    expect(tl.Z.zoom).toBe('days');
    expect(now().monthShown()).toBe('2023-11');
    expect(timelineAsks().some((c) => c[1].startsWith('/api/photos/timeline?offset=6&limit=3&group=day'))).toBe(true);
  });

  it('moves in and out with + and -, Ctrl + wheel and a pinch, at the month shown', async () => {
    library(keys, 3);
    const t = await open();
    const stage = document.querySelector('[data-pa-stage]');
    stage.dispatchEvent(new KeyboardEvent('keydown', { key: '-', bubbles: true }));
    expect(t.zoom).toBe('months');
    stage.dispatchEvent(new KeyboardEvent('keydown', { key: '-', bubbles: true }));
    expect(t.zoom).toBe('years');
    stage.dispatchEvent(new KeyboardEvent('keydown', { key: '-', bubbles: true })); // no further out
    expect(t.zoom).toBe('years');
    stage.dispatchEvent(new KeyboardEvent('keydown', { key: '+', bubbles: true }));
    expect(t.zoom).toBe('months');
    const wheel = new WheelEvent('wheel', { deltaY: -120, ctrlKey: true, bubbles: true, cancelable: true });
    stage.dispatchEvent(wheel);
    expect(wheel.defaultPrevented).toBe(true);
    expect(t.zoom).toBe('days');
    stage.dispatchEvent(new WheelEvent('wheel', { deltaY: 120, bubbles: true })); // a plain wheel scrolls
    expect(t.zoom).toBe('days');
    const touch = (type, gap) => {
      const e = new Event(type, { bubbles: true });
      e.touches = [
        { clientX: 0, clientY: 0 },
        { clientX: gap, clientY: 0 },
      ];
      stage.dispatchEvent(e);
    };
    touch('touchstart', 100);
    touch('touchmove', 50); // pinched together: out
    expect(t.zoom).toBe('months');
    touch('touchmove', 100); // apart again: in
    expect(t.zoom).toBe('days');
    const input = document.querySelector('.pa-input');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: '-', bubbles: true })); // typing in search: no zoom
    expect(t.zoom).toBe('days');
  });

  it('opens on the zoom "Group photos by" names, and keeps the one picked while Photos is open', async () => {
    library(keys, 3);
    await open({ group: 'month' });
    expect(view().querySelector('.pa-months')).not.toBeNull();
    expect(document.querySelector('[data-zoom="months"]').getAttribute('aria-pressed')).toBe('true');
    document.querySelector('[data-zoom="years"]').click();
    await app.setView('places');
    answers['/api/photos/albums'] = { places: [], things: [] };
    expect(document.querySelector('[data-pa-tools]').hidden).toBe(true); // the tools are the timeline's
    await app.setView('timeline');
    await flush();
    expect(view().querySelector('.pa-years')).not.toBeNull();
    tl.Z.zoom = '';
    await open({ group: 'year' });
    expect(view().querySelector('.pa-years')).not.toBeNull();
  });
});

describe('the Days grid', () => {
  it('shows a month heading, short day headings with the place and count, and a month bar once scrolled', async () => {
    library(['2024-03', '2024-01'], 6);
    const t = await open();
    const month = view().querySelector('.pa-mhead');
    expect(month.textContent).toContain(monthTitle('2024-03'));
    expect(month.textContent).toContain('6 photos · Lisbon');
    const day = view().querySelector('.pa-dhead');
    expect(day.querySelector('.pa-dhead-day').textContent).toBe(tl.dayShort('2024-03-28'));
    expect(tl.dayShort('2024-03-28')).toMatch(/Thu/);
    expect(tl.dayShort('2024-03-28')).not.toMatch(/2024/);
    expect(day.querySelector('.pa-dhead-place').textContent).toBe('Lisbon');
    expect(day.querySelector('.pa-dhead-count').textContent).toBe('2 photos');
    const bar = document.querySelector('[data-pa-mbar]');
    expect(bar.hidden).toBe(true); // the month's own heading is in view
    await scroll(t.months[1].top + 200);
    expect(bar.hidden).toBe(false);
    expect(bar.textContent).toContain(monthTitle('2024-01'));
    expect(bar.classList.contains('is-scrolling')).toBe(true);
    expect(tl.placeOf([{ place: 'A' }, { place: 'B' }, { place: 'B' }, {}])).toBe('B');
    expect(tl.dayShort('')).toBe('No date');
    expect(tl.dayShort('2024-03')).toBe(monthTitle('2024-03'));
  });

  it('on a phone the month floats as a pill while scrolling, over the month’s own heading too (mediacv-a)', async () => {
    const real = window.matchMedia;
    window.matchMedia = /** @type {any} */ ((q) => ({ matches: q === '(max-width: 768px)', media: q }));
    try {
      library(['2024-03', '2024-01'], 6);
      await open();
      await scroll(1); // a plain scroll at the very top, the month's heading still in view
      const bar = document.querySelector('[data-pa-mbar]');
      expect(bar.hidden).toBe(false);
      expect(bar.textContent).toContain(monthTitle('2024-03'));
      expect(bar.classList.contains('is-scrolling')).toBe(true);
    } finally {
      window.matchMedia = real;
    }
  });

  it('leaves nothing behind when the timeline closes right after a scroll', async () => {
    library(['2024-03', '2024-01'], 6);
    const t = await open();
    await scroll(t.months[1].top + 200);
    expect(document.querySelector('[data-pa-mbar]').classList.contains('is-scrolling')).toBe(true);
    const errors = [];
    const onError = (e) => errors.push(e);
    window.addEventListener('error', onError);
    tl.stopTimeline();
    document.body.innerHTML = '';
    await new Promise((r) => setTimeout(r, 1300));
    window.removeEventListener('error', onError);
    expect(errors).toEqual([]);
  });

  it('draws thumbnails only from Kib’s index and leaves a photo without one a plain tile', async () => {
    library(['2024-03'], 6, { thumb: (o) => o !== 2 });
    await open();
    const imgs = [...view().querySelectorAll('.pa-tile img')];
    expect(imgs).toHaveLength(5);
    for (const img of imgs) expect(img.getAttribute('src')).toMatch(/\/api\/media\/thumbnail\/\d+/);
    const plain = view().querySelector('.pa-tile[data-i="2"]');
    expect(plain.classList.contains('is-plain')).toBe(true);
    expect(plain.querySelector('img')).toBeNull();
    expect(calls.some((c) => c[1].startsWith('/api/fs/'))).toBe(false); // no file is read, no drive wakes
    imgs[0].dispatchEvent(new Event('error'));
    expect(imgs[0].closest('.pa-tile').classList.contains('is-plain')).toBe(true); // never a broken image
  });

  it('marks sleeping photos only among awake ones, with one notice', async () => {
    library(['2024-03'], 6, { asleep: (o) => o < 2 });
    await open();
    expect(view().querySelector('.pa-asleep-note').textContent).toMatch(/Some photos here/);
    expect(view().querySelectorAll('.pa-tile-mark')).toHaveLength(2);
    expect(view().querySelector('.pa-tile[data-i="0"]').getAttribute('aria-label')).toMatch(/asleep/);
  });

  it('keeps a portrait tall and a landscape wide in one row', async () => {
    library(['2024-03'], 3, { shape: (o) => (o === 1 ? [3000, 4000] : [4000, 3000]) });
    await open();
    const w = (i) => parseFloat(view().querySelector(`.pa-tile[data-i="${i}"]`).style.width);
    expect(w(0)).toBeGreaterThan(w(1));
    expect(view().querySelector('.pa-jrow').style.height).toBe('200px'); // a day's one short row: the target
  });

  it('lets a row grow to the target once its photos have 512 px pictures, and asks for those', async () => {
    library(['2024-03'], 3, {
      shape: (o) => (o === 0 ? [8000, 2000] : [4000, 3000]),
      edge: (o) => (o === 0 ? 512 : 0),
    });
    await open();
    const row = (i) => view().querySelector(`.pa-tile[data-i="${i}"]`).closest('.pa-jrow');
    expect(row(0).style.height).toBe('166px'); // a panorama: 1.3 x 512 / 4, not 73 px
    expect(view().querySelector('.pa-tile[data-i="0"] img').getAttribute('src')).toBe(
      '/api/media/thumbnail/1?v=512&w=256'
    );
    expect(view().querySelector('.pa-tile[data-i="1"] img').getAttribute('src')).toBe('/api/media/thumbnail/2?w=256');
  });

  it('says when a month cannot be read', async () => {
    library(['2024-03'], 3);
    answers['/api/photos/timeline'] = new Error('index locked');
    await open();
    expect(view().querySelector('.pa-vt [role="alert"]').textContent).toBe('index locked');
  });

  it('has one Tab stop; the arrows, Page Up/Down, Home and End move between photos', async () => {
    library(['2024-03'], 9, { shape: () => [4000, 3000] }); // one day of 9: rows of three
    const t = await open();
    const stops = () => [...view().querySelectorAll('.pa-tile[tabindex="0"]')].map((b) => b.dataset.i);
    expect(stops()).toEqual(['0']);
    const press = (key) => {
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
      return document.activeElement.dataset.i;
    };
    view().querySelector('.pa-tile[data-i="0"]').focus();
    expect(press('ArrowRight')).toBe('1');
    expect(stops()).toEqual(['1']);
    expect(press('ArrowDown')).toBe('4');
    expect(press('ArrowUp')).toBe('1');
    expect(press('ArrowLeft')).toBe('0');
    expect(press('End')).toBe('8');
    expect(press('Home')).toBe('0');
    expect(press('PageDown')).toBe('6'); // less than a screen of rows: the last row, nearest across
    expect(press('PageUp')).toBe('0');
    expect(press('ArrowUp')).toBe('0'); // nothing above
    expect(press('Enter')).toBe('0'); // the button's own: opens
    expect(t.moveFrom(99, 'ArrowRight')).toBeNull();
  });

  it('turns Square tiles on from the view options, keeps it for the person and opens with it', async () => {
    library(['2024-03'], 3, { shape: (o) => (o === 1 ? [3000, 4000] : [4000, 3000]) });
    await open();
    const toggle = document.querySelector('[data-pa-vopts]');
    const menu = document.querySelector('[data-pa-vmenu]');
    toggle.click();
    expect(menu.hidden).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(menu.querySelector('[data-pa-square]'));
    menu.querySelector('[data-pa-square]').click();
    expect(menu.querySelector('[data-pa-square]').getAttribute('aria-checked')).toBe('true');
    expect(calls).toContainEqual(['PUT', '/api/photos/settings/me', { square: true }]);
    expect(app.S.prefs.square).toBe(true);
    const widths = [0, 1, 2].map((i) => view().querySelector(`.pa-tile[data-i="${i}"]`).style.width);
    expect(new Set(widths).size).toBe(1);
    expect(view().querySelector('.pa-vt').classList.contains('is-square')).toBe(true);
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(menu.hidden).toBe(true);
    expect(document.activeElement).toBe(toggle);
    toggle.click();
    document.body.click(); // a click elsewhere closes it
    expect(menu.hidden).toBe(true);

    await open({ square: true });
    expect(view().querySelector('.pa-vt').classList.contains('is-square')).toBe(true);
    expect(document.querySelector('[data-pa-square]').getAttribute('aria-checked')).toBe('true');
  });

  it('ticks photos while choosing them for an album', async () => {
    library(['2024-03'], 3);
    await open();
    const done = vi.fn();
    app.pick('Choose', done);
    await flush();
    const tile = view().querySelector('.pa-tile[data-i="1"]');
    expect(tile.getAttribute('aria-pressed')).toBe('false');
    tile.click();
    expect(tile.getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelector('[data-pa-pickbar]').textContent).toMatch(/1 chosen/);
    tile.click();
    expect(tile.classList.contains('is-chosen')).toBe(false);
    expect(viewer).not.toHaveBeenCalled();
  });
});

describe('a long timeline', () => {
  const keys = Array.from(
    { length: 30 },
    (_, i) => `${2024 - Math.floor(i / 12)}-${String(12 - (i % 12)).padStart(2, '0')}`
  );

  it('loads only the months near the view and keeps only nearby rows in the page', async () => {
    library(keys, 120);
    const t = await open();
    expect(timelineAsks().map((c) => c[1])).toEqual(['/api/photos/timeline?offset=0&limit=120&group=day']);
    const first = view().querySelectorAll('.pa-tile').length;
    expect(first).toBeGreaterThan(5);
    expect(first).toBeLessThan(80);
    expect(view().querySelector('[data-pa-more]')).toBeNull();

    await scroll(t.months[15].top);
    expect(timelineAsks().some((c) => c[1].startsWith(`/api/photos/timeline?offset=${15 * 120}&`))).toBe(true);
    expect(timelineAsks().length).toBeLessThan(6); // not every month: only those near
    expect(t.monthShown()).toBe(keys[15]); // a month loading above did not move what is shown
    const tiles = [...view().querySelectorAll('.pa-tile')].map((b) => Number(b.dataset.i));
    expect(tiles.length).toBeLessThan(80);
    expect(tiles.every((o) => o >= 14 * 120)).toBe(true); // the first month's rows left the page
    expect(view().querySelectorAll('.pa-vrow').length).toBeLessThan(60);
  });

  it('loads a big month a part at a time and each part once', async () => {
    library(['2024-03'], 700);
    const t = await open();
    expect(timelineAsks().map((c) => c[1])).toEqual(['/api/photos/timeline?offset=0&limit=300&group=day']);
    view().dispatchEvent(new Event('scroll'));
    view().dispatchEvent(new Event('scroll'));
    await flush();
    expect(timelineAsks()).toHaveLength(1); // the next part waits until it comes near
    await scroll(t.months[0].solid - 300);
    expect(timelineAsks().map((c) => c[1])).toContain('/api/photos/timeline?offset=300&limit=300&group=day');
    expect(t.months[0].items).toHaveLength(600);
  });

  it('keeps the place and the focused photo when the viewer closes or the grid is laid out again', async () => {
    library(keys, 120);
    const t = await open();
    const tile = view().querySelector('.pa-tile[data-i="5"]');
    tile.focus();
    tile.click();
    await vi.waitFor(() => expect(viewer).toHaveBeenCalledWith('/p/5.jpg', '5.jpg', null, expect.any(Array)));
    expect(view().scrollTop).toBe(0);
    expect(tile.isConnected).toBe(true); // the viewer gives focus back to it when it closes
    await scroll(t.months[15].top);
    expect(view().querySelector('.pa-tile[data-i="5"]')).not.toBeNull(); // the focused photo stays in the page
    t.setSquare(true); // laid out again: the same month stays at the top
    await flush();
    expect(t.monthShown()).toBe(keys[15]);
    t.setSquare(false);
    expect(t.monthShown()).toBe(keys[15]);
    // at the very top, above the grid (the Timeline | Folders switch in view), a new layout leaves the view there
    Object.defineProperty(t.vt, 'offsetTop', { value: 52, configurable: true });
    await scroll(0);
    t.relayoutAll();
    expect(view().scrollTop).toBe(0);
  });

  it('drops a month that answers after another view was picked', async () => {
    library(keys, 120);
    let release;
    const real = answers['/api/photos/timeline'];
    answers['/api/photos/timeline'] = (url) => new Promise((r) => (release = () => r(real(url))));
    answers['/api/photos/albums'] = { places: [], things: [] };
    await open();
    await app.setView('places');
    release();
    await flush();
    expect(view().querySelector('.pa-tile')).toBeNull();
    expect(tl.current()).toBeNull();
  });
});

describe('the months’ years', () => {
  it('add up counts, take the first cover and gather places', () => {
    const y = yearsOf([
      { key: '2024-03', count: 2, places: ['A'], covers: [] },
      { key: '2024-01', count: 3, places: ['B', 'A'], covers: [7], edges: [512] },
      { key: '', count: 1, places: [], covers: [] },
    ]);
    expect(y).toEqual([
      { year: '2024', count: 5, cover: 7, edge: 512, places: ['A', 'B'] },
      { year: '', count: 1, cover: null, edge: 0, places: [] },
    ]);
    expect(monthTitle('')).toBe('No date');
    expect(monthTitle('2024')).toBe('2024');
  });

  it('ask each cover by its picture edge, so a sharper one is not served from the cache', async () => {
    const { yearsHtml, monthsHtml } = await import('../components/photos-app/zoom.js');
    const months = [{ key: '2024-01', count: 3, places: [], covers: [7, 8], edges: [512, 0] }];
    const box = document.createElement('div');
    box.innerHTML = String(yearsHtml(months));
    expect(box.querySelector('img').getAttribute('src')).toBe('/api/media/thumbnail/7?v=512&w=256');
    box.innerHTML = String(monthsHtml(months));
    expect([...box.querySelectorAll('img')].map((i) => i.getAttribute('src'))).toEqual([
      '/api/media/thumbnail/7?v=512&w=256',
      '/api/media/thumbnail/8?w=256',
    ]);
  });
});
