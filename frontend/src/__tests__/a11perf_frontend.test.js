// The frontend half of audit 11's performance findings (A11-PERF-10, -18, -19, -20, -21): People loads a
// face's picture when its circle comes near the screen; the Photos timeline grows its list of loaded
// photos by each page; Files adds a big folder's pages to one list; the Apps window sorted by processor
// use patches its rows while their order holds; phones draw no blur behind a nearly solid dock or sheet.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { paintFaces } from '../components/photos-app/people.js';
import { Timeline, cacheOf, firstAtLeast } from '../components/photos-app/timeline.js';

/** An IntersectionObserver stand-in: the test says which elements come into view. */
function fakeObserver() {
  /** @type {any[]} */ const made = [];
  class FakeIO {
    constructor(/** @type {Function} */ cb, /** @type {any} */ opts) {
      this.cb = cb;
      this.opts = opts;
      this.watched = new Set();
      this.disconnected = false;
      made.push(this);
    }
    observe(/** @type {Element} */ el) {
      this.watched.add(el);
    }
    unobserve(/** @type {Element} */ el) {
      this.watched.delete(el);
    }
    disconnect() {
      this.disconnected = true;
      this.watched.clear();
    }
    show(/** @type {Element[]} */ els, on = true) {
      this.cb(els.map((target) => ({ target, isIntersecting: on })));
    }
  }
  return { FakeIO, made };
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('People: face pictures near the screen only (A11-PERF-10)', () => {
  const PEOPLE = Array.from({ length: 40 }, (_, i) => ({
    person_id: i + 1,
    cover: { file_id: 100 + i, box: [0.1, 0.1, 0.2, 0.2] },
  }));
  const grid = () => {
    const root = document.createElement('div');
    root.innerHTML = PEOPLE.map((p) => `<span class="pa-face" data-face="${p.cover.file_id}"></span>`).join('');
    document.body.appendChild(root);
    return root;
  };
  const painted = (root) =>
    [...root.querySelectorAll('.pa-face')].filter((el) => el.style.getPropertyValue('background-image')).length;

  it('fetches no face until its circle comes near the screen, then that one only, once', () => {
    const { FakeIO, made } = fakeObserver();
    vi.stubGlobal('IntersectionObserver', FakeIO);
    const root = grid();
    paintFaces(root, PEOPLE);
    expect(painted(root)).toBe(0);
    const io = made[0];
    expect(io.watched.size).toBe(40);
    expect(io.opts.rootMargin).toBe('600px 0px');
    const first = [...root.querySelectorAll('.pa-face')].slice(0, 3);
    io.show(first, false); // still off the screen
    expect(painted(root)).toBe(0);
    io.show(first);
    expect(painted(root)).toBe(3);
    expect(io.watched.size).toBe(37);
    expect(first[0].style.getPropertyValue('background-image')).toContain(
      '/api/media/thumbnail/100?v=0.1%2C0.1%2C0.2%2C0.2'
    );
    expect(first[0].style.getPropertyValue('background-size')).toMatch(/^31[23]%$/);
  });

  it('drawing the grid again stops watching the old circles', () => {
    const { FakeIO, made } = fakeObserver();
    vi.stubGlobal('IntersectionObserver', FakeIO);
    paintFaces(grid(), PEOPLE);
    paintFaces(grid(), PEOPLE);
    expect(made[0].disconnected).toBe(true);
    expect(made[1].disconnected).toBe(false);
  });

  it('leaves out a circle whose person is not in the list', () => {
    const { FakeIO, made } = fakeObserver();
    vi.stubGlobal('IntersectionObserver', FakeIO);
    const root = document.createElement('div');
    root.innerHTML = '<span class="pa-face" data-face="999"></span>';
    paintFaces(root, PEOPLE);
    made[0].show([root.firstElementChild]);
    expect(painted(root)).toBe(0);
  });
});

describe('the Photos timeline: the loaded list grows by each page (A11-PERF-18)', () => {
  const ctx = () =>
    /** @type {any} */ ({ main: document.createElement('div'), prefs: () => ({}), isCurrent: () => true });
  const months = (/** @type {number[]} */ counts) => ({
    months: counts.map((count, i) => ({ month: `2026-${String(12 - i).padStart(2, '0')}`, count })),
  });
  /** A page of month m's photos from photo `from`, `n` long, all on its first day (asleep when asked). */
  const page = (m, from, n, asleep = false) => ({
    next_offset: 1,
    days: [
      {
        date: `${m.key}-0${1 + Math.floor(from / 1000)}`,
        items: Array.from({ length: n }, (_, k) => ({ path: `/p/${m.key}/${from + k}.jpg`, name: 'x.jpg', asleep })),
      },
    ],
  });
  const rebuilt = (/** @type {any} */ tl) => {
    const keep = tl.cache;
    tl.cache = null;
    const fresh = tl.loaded();
    tl.cache = keep;
    return fresh;
  };

  it('matches the list built from every month, whatever order the months load in', () => {
    const tl = new Timeline(ctx(), 1, months([5, 7, 4]));
    const [a, b, c] = tl.months;
    tl.ingest(b, page(b, 0, 3), 3);
    tl.loaded(); // the list exists, so the next pages grow it
    tl.ingest(c, page(c, 0, 4), 4);
    tl.ingest(a, page(a, 0, 2), 2);
    tl.ingest(b, page(b, 3, 4, true), 4);
    tl.ingest(a, page(a, 2, 3), 3);
    const now = tl.loaded();
    const whole = rebuilt(tl);
    expect(now.list).toEqual(whole.list);
    expect(now.offs).toEqual(whole.offs);
    expect(now.offs).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]);
    expect(now.asleep).toBe(4);
    expect(tl.asleep).toBe('some');
    for (const o of now.offs) expect(tl.photoAt(o)).toBe(whole.list[/** @type {number} */ (whole.pos.get(o))]);
    expect(now.pos.get(16)).toBeUndefined();
    expect(now.pos.get(-1)).toBeUndefined();
  });

  it('gives a new list for each page: a viewer or a choice holding the old one keeps it as it was', () => {
    const tl = new Timeline(ctx(), 1, months([6]));
    const [m] = tl.months;
    tl.ingest(m, page(m, 0, 3), 3);
    const before = tl.loaded().list;
    tl.ingest(m, page(m, 3, 3), 3);
    expect(before).toHaveLength(3);
    expect(tl.loaded().list).toHaveLength(6);
    expect(tl.loaded().list).not.toBe(before);
  });

  it('says all asleep, then some, from its running count', () => {
    const tl = new Timeline(ctx(), 1, months([4]));
    const [m] = tl.months;
    tl.ingest(m, page(m, 0, 2, true), 2);
    expect(tl.asleep).toBe('all');
    tl.ingest(m, page(m, 2, 2), 2);
    expect(tl.asleep).toBe('some');
  });

  it('builds the list again when a page does not fit between its neighbours (the library changed)', () => {
    const tl = new Timeline(ctx(), 1, months([2, 2]));
    const [a, b] = tl.months;
    tl.ingest(b, page(b, 0, 2), 2);
    tl.loaded();
    a.items.push({ path: '/x/1.jpg' }, { path: '/x/2.jpg' }); // more than the month said it holds
    a.count = 4;
    tl.extendCache([{ path: '/x/3.jpg' }], [2]);
    expect(tl.cache).toBeNull();
    tl.extendCache([{ path: '/x/3.jpg' }], [2]); // nothing to grow: it waits to be built
    expect(tl.cache).toBeNull();
  });

  it('finds offsets by halving a rising list, and keeps a map when they do not rise', () => {
    expect(firstAtLeast([1, 4, 9], 0)).toBe(0);
    expect(firstAtLeast([1, 4, 9], 4)).toBe(1);
    expect(firstAtLeast([1, 4, 9], 5)).toBe(2);
    expect(firstAtLeast([1, 4, 9], 10)).toBe(3);
    const rising = cacheOf(['a', 'b', 'c'], [3, 5, 8], 0);
    expect(rising.sorted).toBe(true);
    expect([rising.pos.get(5), rising.pos.get(4)]).toEqual([1, undefined]);
    const mixed = cacheOf(['a', 'b', 'c'], [5, 3, 8], 1);
    expect(mixed.sorted).toBe(false);
    expect([mixed.pos.get(3), mixed.pos.get(8), mixed.pos.get(4)]).toEqual([1, 2, undefined]);
  });
});

describe('phones: no blur behind a fill nothing shows through (A11-PERF-21)', () => {
  const PHONE_SHEETS = ['23-mobile-stacked.css', '24-tablet-bottom-sheet.css'];
  /** Every rule of a sheet with a blur, and the lowest opacity its background names. */
  const blurred = (/** @type {string} */ css) =>
    [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .map(([, sel, body]) => {
        const blur = /(?:^|[;\s])backdrop-filter:\s*([^;]+)/.exec(body)?.[1].trim() || '';
        const bg = [...body.matchAll(/background(?:-color)?:\s*([^;]+)/g)].map((m) => m[1]).join(' ');
        const alphas = [...bg.matchAll(/rgba\([^()]*,\s*([0-9.]+)\s*\)/g)].map((m) => Number(m[1]));
        return { sel: sel.trim(), blur, alpha: alphas.length && !bg.includes('--glass') ? Math.min(...alphas) : 0 };
      })
      .filter((r) => r.blur);

  it('the phone dock and the bottom sheet draw no blur', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const rules = PHONE_SHEETS.flatMap((f) =>
      blurred(fs.readFileSync(path.resolve(__dirname, '..', 'styles', f), 'utf8'))
    );
    const opaque = rules.filter((r) => r.alpha >= 0.9);
    expect(opaque.map((r) => r.sel.split('\n').pop())).toEqual(
      expect.arrayContaining(['.os-dock', 'body.mobile-mode .os-dock', '.mobile-bottom-sheet'])
    );
    for (const r of opaque) expect([r.sel, r.blur]).toEqual([r.sel, expect.stringMatching(/^none\b/)]);
    // a see-through fill keeps its blur: the sheet's dimmed backdrop
    expect(rules.find((r) => r.sel.endsWith('.mobile-sheet-backdrop'))?.blur).toBe('blur(8px)');
  });
});
