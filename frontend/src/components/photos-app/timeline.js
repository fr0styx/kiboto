// Photos' Timeline: every photo in justified rows that keep its shape (or square tiles, a per-person
// switch), under a short day header, with a sticky month bar, a date scrubber on the right edge and
// three zooms: Years, Months and Days. It starts from the months' counts (GET /api/photos/timeline/
// months) and loads a month's photos only as it scrolls near, at the month's offset in the timeline;
// only the rows within a few screens are in the page. Thumbnails come from Kib's index alone, so
// scrolling wakes no drive: a photo without one stays a plain tile.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { coverUrl, errorText, photosApi } from './api.js';
import { asleepNoteHtml, asleepState, emptyHtml, movingAttrHtml, openPhoto, rawBadgeHtml, tileLabel } from './grid.js';
import { burstBadgeHtml, burstLabel } from './later-words.js';
import { movingBadgeHtml } from './moving.js';
import { toBin } from './select.js';
import { GAP, edgeOf, estimate, justify, ratioOf, targetHeight } from './justify.js';
import { mountScrubber } from './scrubber.js';
import { monthsHtml, monthTitle, yearsHtml, zoomToolsHtml } from './zoom.js';

export const MONTH_H = 52; // a month's heading row
/** A phone-sized screen (the month bar is a pill there, photos-app-lazy.css). */
const phoneSized = () => typeof matchMedia === 'function' && Boolean(matchMedia('(max-width: 768px)')?.matches);
export const DAY_H = 34; // a day's heading row
const MONTH_GAP = 12;
export const CHUNK = 300; // photos asked at a time within a month
const MAX_LOADS = 3;
export const LONG_PRESS = 500; // ms a finger rests on a photo to start choosing
export const ZOOMS = /** @type {const} */ (['years', 'months', 'days']);

/**
 * @typedef {import('./grid.js').Photo & {width?: number, height?: number}} Photo
 * @typedef {{date: string, count: number, items: Photo[], offsets: number[]}} Day
 * @typedef {{kind: 'month'|'day'|'photos'|'rest'|'error', y: number, h: number, day?: Day,
 *   cells?: {o: number, w: number}[]}} Row
 * @typedef {{key: string, count: number, places: string[], covers: number[], edges: number[], offset: number,
 *   items: Photo[], days: Day[], next: number, done: boolean, loading: boolean, error: string,
 *   top: number, height: number, solid: number, rows: Row[]}} Month
 * @typedef {{main: HTMLElement, win: HTMLElement|null, tools: HTMLElement, stage: HTMLElement,
 *   scrub: HTMLElement, bar: HTMLElement, prefs: () => any, turn: () => number,
 *   isCurrent: (n: number) => boolean, chosen: () => Set<string>|null,
 *   choose: (list: Photo[], i: number, e: {shiftKey?: boolean, ctrlKey?: boolean, metaKey?: boolean}, start?: boolean) => boolean,
 *   chooseDay: (items: Photo[]) => void, head: () => any, bindHead: (box: HTMLElement, months: Month[]) => void,
 *   onTools?: (tools: HTMLElement) => void, onMonths?: (res: any) => void, onFirstPage?: (res: any) => void,
 *   savePrefs: (changes: any) => any}} TimelineCtx
 * @typedef {{list: Photo[], offs: number[], pos: {get: (o: number) => number|undefined}, sorted: boolean,
 *   asleep: number}} Loaded
 */

/** What stays while Photos is open: the zoom picked (the first time, from "Group photos by"). */
export const Z = { zoom: '' };

/** @type {Timeline|null} the timeline shown now */
let shown = null;

/** The timeline drawn now, if any (for tests and the window). */
export const current = () => shown;

/** Another view is shown: the timeline's listeners, rail, bar and tools go. */
export function stopTimeline() {
  shown?.stop();
  shown = null;
}

/** A day's short heading: "Thu 8 Oct" in the reader's language. */
export function dayShort(/** @type {string} */ day) {
  if (!day) return t('photos.no_date', 'No date');
  if (day.length < 10) return monthTitle(day);
  return formatDate(`${day}T12:00:00`, { weekday: 'short', day: 'numeric', month: 'short' }, day);
}

/** The place most of these photos were taken at, or "". */
export function placeOf(/** @type {Photo[]} */ items) {
  /** @type {Record<string, number>} */ const n = {};
  let best = '';
  for (const p of items) {
    if (!p.place) continue;
    n[p.place] = (n[p.place] || 0) + 1;
    if (!best || n[p.place] > n[best]) best = p.place;
  }
  return best;
}

const count = (/** @type {number} */ n) => t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n });

/** One photo of the grid: its index thumbnail only (never the file), else a plain tile. */
export function jtileHtml(
  /** @type {Photo} */ p,
  /** @type {number} */ o,
  /** @type {Set<string>|null} */ chosen,
  mark = false
) {
  const src = p.file_id && p.thumb ? coverUrl(p.file_id, p.thumb_edge) : '';
  // a stacked burst (photo settings' Stack bursts) says how many photos it holds
  const label = p.burst ? `${tileLabel(p)}, ${burstLabel(p.burst.count)}` : tileLabel(p);
  const on = chosen?.has(p.path);
  const cls = `pa-tile pa-jtile${p.asleep ? ' is-asleep' : ''}${src ? '' : ' is-plain'}${on ? ' is-chosen' : ''}`;
  const eager = o >= 0 && o < 18;
  const img = src
    ? eager
      ? html`<img src="${src}" alt="" loading="eager" fetchpriority="high" decoding="async" />`
      : html`<img src="${src}" alt="" loading="lazy" decoding="async" />`
    : '';
  return html`<button type="button" class="${cls}" data-i="${o}" tabindex="-1" aria-label="${label}" title="${p.name}"${chosen ? html` aria-pressed="${String(Boolean(on))}"` : ''}${movingAttrHtml(p)}>${img}${mark && p.asleep ? html`<span class="pa-tile-mark" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-moon" /></svg></span>` : ''}${rawBadgeHtml(p)}${burstBadgeHtml(p)}${movingBadgeHtml(p)}<span class="pa-tcheck" aria-hidden="true"></span></button>`;
}

/** A stacked burst's tile opens its sheet (bursts.js, loaded when used): its photos, Open, and Keep
 *  only this one, which moves the others to the Trash of their folder (asked first). */
function openBurstOf(/** @type {string} */ key, /** @type {any} */ ctx) {
  const host = ctx.win || document.getElementById('photos-window') || document.body;
  return import('./bursts.js').then((m) => m.openBurst(key, { host, coverUrl, openPhoto, toBin }));
}

/** The first place in the rising list `offs` holding o or more. */
export function firstAtLeast(/** @type {number[]} */ offs, /** @type {number} */ o) {
  let lo = 0;
  let hi = offs.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (offs[mid] < o) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/**
 * The loaded photos with a look-up from offset to place. The offsets rise through the months, so the
 * look-up halves the list instead of keeping a map of every photo, which was made again for each page
 * (A11-PERF-18); if they ever did not rise, a map as before.
 * @param {Photo[]} list @param {number[]} offs @param {number} asleep
 * @param {boolean} [known] the offsets are known to rise (a list that rose, grown by a page that fits)
 * @returns {Loaded}
 */
export function cacheOf(list, offs, asleep, known = false) {
  let sorted = true;
  for (let k = 1; k < offs.length && sorted && !known; k++) sorted = offs[k - 1] < offs[k];
  if (sorted) {
    const get = (/** @type {number} */ o) => {
      const i = firstAtLeast(offs, o);
      return offs[i] === o ? i : undefined;
    };
    return { list, offs, pos: { get }, sorted, asleep };
  }
  const pos = new Map();
  offs.forEach((o, i) => pos.set(o, i));
  return { list, offs, pos, sorted, asleep };
}

const toEl = (/** @type {any} */ markup) => {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(markup);
  return /** @type {HTMLElement} */ (tpl.content.firstElementChild);
};

export class Timeline {
  /** @param {TimelineCtx} ctx @param {number} my @param {any} res the months' answer */
  constructor(ctx, my, res) {
    this.ctx = ctx;
    this.my = my;
    this.ac = new AbortController();
    this.drawn = new AbortController(); // the listeners of the zoom level drawn now
    let offset = 0;
    /** @type {Month[]} */
    this.months = (res?.months || []).map((/** @type {any} */ m) => {
      const month = /** @type {Month} */ ({
        key: String(m.month ?? ''),
        count: Math.max(0, Number(m.count) || 0),
        places: m.places || [],
        covers: m.covers || [],
        edges: m.edges || [],
        offset,
        items: [],
        days: [],
        next: 0,
        done: false,
        loading: false,
        error: '',
        top: 0,
        height: 0,
        solid: 0,
        rows: [],
      });
      offset += month.count;
      return month;
    });
    this.total = Number(res?.total) || offset;
    const group = ctx.prefs()?.group;
    this.zoom = Z.zoom || (group === 'year' ? 'years' : group === 'month' ? 'months' : 'days');
    this.square = Boolean(ctx.prefs()?.square);
    this.width = 0;
    this.target = 200;
    this.focus = -1; // the photo (its offset in the timeline) the grid's one Tab stop is on
    this.inflight = 0;
    /** @type {Map<string, HTMLElement>} */ this.rendered = new Map();
    /** @type {HTMLElement|null} */ this.vt = null;
    /** @type {Loaded|null} */ this.cache = null;
    this.height = 0;
    /** @type {ReturnType<typeof setTimeout>|undefined} */ this.calm = undefined;
    /** @type {number} */ this._scrollRaf = 0;
    /** @type {number} */ this._resizeRaf = 0;
    /** @type {HTMLElement|null} */ this._tabStopEl = null;
    /** @type {ReturnType<typeof mountScrubber>|null} */ this.rail = null;
    this.asleep = 'none';
    this.pressed = false; // a long press started choosing: its click is not an open
  }

  get dead() {
    return this.ac.signal.aborted || !this.ctx.isCurrent(this.my);
  }

  cancelScrollRaf() {
    if (this._scrollRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this._scrollRaf);
    this._scrollRaf = 0;
  }

  /** Coalesces timeline scroll work (render + pump) into one animation frame. */
  scheduleRender() {
    if (this._scrollRaf || this.dead) return;
    const run = () => {
      this._scrollRaf = 0;
      if (this.dead) return;
      this.render();
      this.pump();
    };
    if (typeof requestAnimationFrame === 'function') this._scrollRaf = requestAnimationFrame(run);
    else run();
  }

  stop() {
    this.cancelScrollRaf();
    if (this._resizeRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this._resizeRaf);
    this._resizeRaf = 0;
    this._tabStopEl = null;
    this.ac.abort();
    this.drawn.abort();
    this.ctx.tools.hidden = true;
    this.ctx.tools.innerHTML = '';
    this.ctx.scrub.hidden = true;
    this.ctx.scrub.innerHTML = '';
    this.ctx.bar.hidden = true;
    this.ctx.bar.textContent = '';
    delete this.ctx.bar.dataset.month;
    this.ctx.main.classList.remove('is-railed');
  }

  /** The tools over the view (zoom, count, view options) and the gestures that zoom. */
  start() {
    const { tools, stage } = this.ctx;
    const opts = { signal: this.ac.signal };
    tools.innerHTML = String(zoomToolsHtml(this.zoom, this.total, this.square));
    tools.hidden = false;
    this.ctx.onTools?.(tools); // the window's own tools: Select, Show Memories
    tools
      .querySelectorAll('[data-zoom]')
      .forEach((b) =>
        b.addEventListener(
          'click',
          () => this.setZoom(/** @type {any} */ (/** @type {HTMLElement} */ (b).dataset.zoom), this.monthShown()),
          opts
        )
      );
    const menu = /** @type {HTMLElement} */ (tools.querySelector('[data-pa-vmenu]'));
    const toggle = /** @type {HTMLElement} */ (tools.querySelector('[data-pa-vopts]'));
    const close = (back = false) => {
      menu.hidden = true;
      toggle.setAttribute('aria-expanded', 'false');
      if (back) toggle.focus();
    };
    toggle.addEventListener(
      'click',
      () => {
        const open = menu.hidden;
        menu.hidden = !open;
        toggle.setAttribute('aria-expanded', String(open));
        if (open) /** @type {HTMLElement} */ (menu.querySelector('[role="menuitemcheckbox"]'))?.focus();
      },
      opts
    );
    menu.addEventListener('keydown', (e) => e.key === 'Escape' && close(true), opts);
    document.addEventListener('click', (e) => !tools.contains(/** @type {Node} */ (e.target)) && close(), opts);
    tools.querySelector('[data-pa-square]')?.addEventListener(
      'click',
      (e) => {
        this.setSquare(!this.square);
        /** @type {HTMLElement} */ (e.currentTarget).setAttribute('aria-checked', String(this.square));
      },
      opts
    );
    this.gestures(stage, opts);
    this.draw();
  }

  /** Ctrl/⌘ + wheel, a pinch, and + / - move between Years, Months and Days. */
  gestures(/** @type {HTMLElement} */ stage, /** @type {AddEventListenerOptions} */ opts) {
    let wheel = 0;
    stage.addEventListener(
      'wheel',
      (e) => {
        if (!e.ctrlKey && !e.metaKey) return;
        e.preventDefault(); // the page itself does not zoom
        wheel += e.deltaY;
        if (Math.abs(wheel) < 40) return;
        this.step(wheel < 0 ? 1 : -1);
        wheel = 0;
      },
      { ...opts, passive: false }
    );
    let pinch = 0;
    const apart = (/** @type {TouchEvent} */ e) =>
      Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    stage.addEventListener('touchstart', (e) => (pinch = e.touches.length === 2 ? apart(e) : 0), {
      ...opts,
      passive: true,
    });
    stage.addEventListener(
      'touchmove',
      (e) => {
        if (!pinch || e.touches.length !== 2) return;
        const ratio = apart(e) / pinch;
        if (ratio > 1.3 || ratio < 0.77) {
          this.step(ratio > 1 ? 1 : -1);
          pinch = apart(e);
        }
      },
      { ...opts, passive: true }
    );
    this.ctx.stage.parentElement?.addEventListener(
      'keydown',
      (e) => {
        const el = /** @type {HTMLElement} */ (e.target);
        if (e.ctrlKey || e.metaKey || e.altKey || el.closest('input, textarea, select, [role="slider"]')) return;
        if (e.key === '+' || e.key === '=') this.step(1);
        else if (e.key === '-') this.step(-1);
        else return;
        e.preventDefault();
      },
      opts
    );
  }

  /** One zoom level in (Years → Months → Days) or out, at the month shown now. */
  step(/** @type {number} */ dir) {
    const i = ZOOMS.indexOf(/** @type {any} */ (this.zoom)) + dir;
    if (i < 0 || i >= ZOOMS.length) return;
    this.setZoom(ZOOMS[i], this.monthShown());
  }

  /** The month at the top of what is shown now, in whichever zoom. */
  monthShown() {
    if (this.zoom === 'days') return this.months[this.monthIndexAt(this.viewTop() + 1)]?.key ?? '';
    const box = this.ctx.main;
    const cards = /** @type {HTMLElement[]} */ ([...box.querySelectorAll('[data-month], [data-year]')]);
    const first = cards.find((el) => el.offsetTop + el.offsetHeight > box.scrollTop) || cards[0];
    const d = /** @type {HTMLElement|undefined} */ (first)?.dataset;
    if (!d) return '';
    return d.month ?? this.months.find((m) => m.key.slice(0, 4) === d.year)?.key ?? '';
  }

  /** Shows a zoom level; `at` (a month's key) is where it opens. */
  setZoom(/** @type {'years'|'months'|'days'} */ zoom, at = '') {
    if (!ZOOMS.includes(zoom)) return;
    this.zoom = zoom;
    Z.zoom = zoom;
    this.ctx.tools.querySelectorAll('[data-zoom]').forEach((b) => {
      b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.zoom === zoom));
    });
    this.draw(at);
  }

  /** Square tiles on or off: laid out again at the same place, and kept for the person. */
  setSquare(/** @type {boolean} */ on) {
    this.square = on;
    this.relayoutAll();
    const saved = this.ctx.savePrefs({ square: on });
    if (saved && typeof saved.catch === 'function') saved.catch(() => {}); // only next time's choice is lost
  }

  /** Draws the zoom level shown, opening at month `at`. */
  draw(at = '') {
    const box = this.ctx.main;
    this.cancelScrollRaf();
    this._tabStopEl = null;
    this.rendered.clear();
    this.vt = null;
    this.rail = null;
    this.cache = null;
    this.ctx.scrub.hidden = true;
    this.ctx.bar.hidden = true;
    box.classList.remove('is-railed');
    box.scrollTop = 0;
    const body = !this.months.length
      ? emptyHtml(t('photos.list_empty', 'No photos here.'))
      : this.zoom === 'years'
        ? yearsHtml(this.months)
        : this.zoom === 'months'
          ? monthsHtml(this.months)
          : html`<div class="pa-vt${this.square ? ' is-square' : ''}" data-pa-vt role="group" data-i18n-aria-label="photos.title" aria-label="${t('photos.title', 'Photos')}"></div>`;
    box.innerHTML = String(html`${this.ctx.head()}<div data-pa-asleep></div>${body}`);
    this.ctx.bindHead(box, this.months);
    this.asleepNote();
    this.drawn.abort();
    this.drawn = new AbortController();
    const opts = { signal: this.drawn.signal };
    if (this.zoom !== 'days') {
      box.querySelectorAll('[data-year]').forEach((el) =>
        el.addEventListener(
          'click',
          () => {
            const y = /** @type {HTMLElement} */ (el).dataset.year;
            this.setZoom('months', this.months.find((m) => m.key.slice(0, 4) === y)?.key);
          },
          opts
        )
      );
      box
        .querySelectorAll('[data-month]')
        .forEach((el) =>
          el.addEventListener('click', () => this.setZoom('days', /** @type {HTMLElement} */ (el).dataset.month), opts)
        );
      const target =
        at && box.querySelector(this.zoom === 'years' ? `[data-year="${at.slice(0, 4)}"]` : `[data-month="${at}"]`);
      if (target) box.scrollTop = Math.max(0, /** @type {HTMLElement} */ (target).offsetTop - 8);
      return;
    }
    this.vt = box.querySelector('[data-pa-vt]');
    if (!this.vt) return;
    this.measure();
    for (const m of this.months) this.layout(m);
    this.place();
    this.bindGrid(this.vt, opts);
    this.mountRail();
    const m = this.months.find((x) => x.key === at);
    if (m) this.scrollTo(m.top);
    this.render();
    this.pump();
  }

  /** The width of the grid and the row height the window's width asks for. */
  measure() {
    const box = this.ctx.main;
    this.width = this.vt?.clientWidth || box.clientWidth || 720;
    this.target = targetHeight(this.ctx.win?.clientWidth || window.innerWidth || 1024);
  }

  viewHeight() {
    return this.ctx.main.clientHeight || 600;
  }

  /** Where the grid starts within the scrolled view (the view is the grid's offset parent). */
  vtTop() {
    return this.vt?.offsetTop || 0;
  }

  /** The grid's y at the top of the view. */
  viewTop() {
    return this.ctx.main.scrollTop - this.vtTop();
  }

  scrollTo(/** @type {number} */ y) {
    this.ctx.main.scrollTop = Math.max(0, Math.round(y + this.vtTop()));
  }

  /** A month's rows: its heading, then each day's heading and photo rows; what is not loaded yet is estimated. */
  layout(/** @type {Month} */ m) {
    /** @type {Row[]} */ const rows = [{ kind: 'month', y: 0, h: MONTH_H }];
    let y = MONTH_H;
    for (const day of m.days) {
      rows.push({ kind: 'day', y, h: DAY_H, day });
      y += DAY_H;
      const ratios = day.items.map((p) => (this.square ? 1 : ratioOf(p)));
      const edges = day.items.map(edgeOf); // rows grow to the target once photos have 512 px pictures
      for (const r of justify(ratios, this.width, this.target, { edges })) {
        rows.push({
          kind: 'photos',
          y,
          h: r.height,
          cells: r.widths.map((w, k) => ({ o: day.offsets[r.start + k], w })),
        });
        y += r.height + GAP;
      }
    }
    m.solid = y;
    if (m.error) {
      rows.push({ kind: 'error', y, h: DAY_H * 2 });
      y += DAY_H * 2;
    } else if (!m.done) {
      const left = m.count - m.items.length;
      const h = estimate(left, this.width, this.target, this.square) + DAY_H * Math.ceil(left / 12);
      rows.push({ kind: 'rest', y, h });
      y += h;
    }
    m.rows = rows;
    m.height = y + MONTH_GAP;
  }

  /** Every month's top, one after the other; the grid as tall as all of them. */
  place() {
    let y = 0;
    for (const m of this.months) {
      m.top = y;
      y += m.height;
    }
    this.height = y;
    if (this.vt) this.vt.style.height = `${y}px`;
    this.rail?.marks();
  }

  /** The month at grid position y. */
  monthIndexAt(/** @type {number} */ y) {
    let lo = 0;
    let hi = this.months.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.months[mid].top <= y) lo = mid;
      else hi = mid - 1;
    }
    return Math.max(0, lo);
  }

  /** The month that holds the photo at this offset in the timeline. */
  monthOf(/** @type {number} */ o) {
    let lo = 0;
    let hi = this.months.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.months[mid].offset <= o) lo = mid;
      else hi = mid - 1;
    }
    return this.months[lo];
  }

  /** The photos loaded so far in the timeline's order, their offsets, where each offset sits in that list,
   *  and how many are on a sleeping drive. */
  loaded() {
    if (!this.cache) {
      /** @type {Photo[]} */ const list = [];
      /** @type {number[]} */ const offs = [];
      for (const m of this.months)
        m.days.forEach((d) =>
          d.items.forEach((p, k) => {
            offs.push(d.offsets[k]);
            list.push(p);
          })
        );
      this.cache = cacheOf(list, offs, asleepState(list).n);
    }
    return this.cache;
  }

  /**
   * A page just added to a month: the loaded list grows by it in place of being built again from every
   * month (A11-PERF-18). A new list each time, as before, since a viewer or a choice may hold the old one.
   * @param {Photo[]} items @param {number[]} offs the page's photos and their offsets, in order
   */
  extendCache(items, offs) {
    const c = this.cache;
    if (!c || !items.length) return;
    const at = firstAtLeast(c.offs, offs[0]);
    // the page sits between its neighbours (always, unless the library changed under the timeline):
    // otherwise the list is built again from the months, in their order
    if (
      !c.sorted ||
      (at < c.offs.length && c.offs[at] <= offs[offs.length - 1]) ||
      (at > 0 && c.offs[at - 1] >= offs[0])
    ) {
      this.cache = null;
      return;
    }
    const list = c.list.slice(0, at).concat(items, c.list.slice(at));
    const all = c.offs.slice(0, at).concat(offs, c.offs.slice(at));
    let rising = true;
    for (let k = 1; k < offs.length && rising; k++) rising = offs[k - 1] < offs[k];
    this.cache = cacheOf(list, all, c.asleep + asleepState(items).n, rising);
  }

  /** The photo at this offset, when its month has loaded it. */
  photoAt(/** @type {number} */ o) {
    const c = this.loaded();
    const i = c.pos.get(o);
    return i === undefined ? null : c.list[i];
  }

  /** The row (and its month) that holds the photo at offset o. */
  rowOf(/** @type {number} */ o) {
    const m = this.monthOf(o);
    if (!m) return null;
    const i = m.rows.findIndex((r) => r.kind === 'photos' && r.cells?.some((c) => c.o === o));
    return i < 0 ? null : { m, i, r: m.rows[i] };
  }

  /** Puts in the page the rows within a few screens of the view (and the focused photo's), takes out the rest. */
  render() {
    if (!this.vt || this.dead) return;
    const top = this.viewTop();
    const vh = this.viewHeight();
    const lo = top - vh * 1.5;
    const hi = top + vh * 2.5;
    /** @type {Map<string, [Month, Row]>} */ const want = new Map();
    for (let k = this.monthIndexAt(Math.max(0, lo)); k < this.months.length; k++) {
      const m = this.months[k];
      if (m.top > hi) break;
      m.rows.forEach((r, i) => {
        const y = m.top + r.y;
        if (y + r.h >= lo && y <= hi) want.set(`${m.key}|${i}`, [m, r]);
      });
    }
    const f = this.focus >= 0 ? this.rowOf(this.focus) : null;
    if (f) want.set(`${f.m.key}|${f.i}`, [f.m, f.r]);
    for (const [k, el] of this.rendered)
      if (!want.has(k)) {
        el.remove();
        this.rendered.delete(k);
      }
    const chosen = this.ctx.chosen();
    const frag = document.createDocumentFragment();
    for (const [k, [m, r]] of want) {
      if (this.rendered.has(k)) continue;
      const el = this.rowEl(m, r, chosen);
      el.style.top = `${m.top + r.y}px`;
      el.style.height = `${r.h}px`;
      frag.append(el);
      this.rendered.set(k, el);
    }
    if (frag.childNodes.length) this.vt.append(frag);
    if (
      !this._tabStopEl ||
      !this._tabStopEl.isConnected ||
      !this.vt.contains(this._tabStopEl) ||
      (this.focus >= 0 && Number(this._tabStopEl.dataset.i) !== this.focus)
    ) {
      this.tabStop(top);
    }
    this.chrome(top);
  }

  /** One row's element. */
  rowEl(/** @type {Month} */ m, /** @type {Row} */ r, /** @type {Set<string>|null} */ chosen) {
    if (r.kind === 'month') {
      const sub = [count(m.count), ...(m.places.length ? [m.places.join(', ')] : [])].join(' · ');
      return toEl(
        html`<h2 class="pa-vrow pa-mhead"><span class="pa-mhead-t">${monthTitle(m.key)}</span> <span class="pa-mhead-sub">${sub}</span></h2>`
      );
    }
    if (r.kind === 'day' && r.day) {
      const place = placeOf(r.day.items);
      const day = dayShort(r.day.date);
      const on = Boolean(chosen && r.day.items.length && r.day.items.every((p) => chosen.has(p.path)));
      return toEl(
        html`<h3 class="pa-vrow pa-dhead"><button type="button" class="pa-dsel" data-dsel="${m.key}|${m.days.indexOf(r.day)}"
          aria-pressed="${String(on)}" aria-label="${t('phb.sel_day', 'Select {day}', { day })}" title="${t('phb.sel_day', 'Select {day}', { day })}"></button><span class="pa-dhead-day">${day}</span>${
            place ? html`<span class="pa-dhead-place">${place}</span>` : ''
          }<span class="pa-dhead-count">${count(r.day.count)}</span></h3>`
      );
    }
    if (r.kind === 'error') return toEl(html`<p class="pa-vrow pa-note" role="alert">${m.error}</p>`);
    if (r.kind === 'rest') return toEl(html`<div class="pa-vrow pa-jrest" aria-hidden="true"></div>`);
    const mark = this.asleep === 'some';
    const el = toEl(
      html`<div class="pa-vrow pa-jrow">${(r.cells || []).map((c) => {
        const p = this.photoAt(c.o);
        return p ? jtileHtml(p, c.o, chosen, mark) : '';
      })}</div>`
    );
    el.querySelectorAll('.pa-tile').forEach((b, k) => {
      /** @type {HTMLElement} */ (b).style.width = `${r.cells?.[k]?.w ?? 0}px`;
    });
    return el;
  }

  /** Exactly one photo can be reached with Tab: the focused one, else the first one in view. */
  tabStop(/** @type {number} */ top) {
    if (!this.vt) return;
    const tiles = /** @type {HTMLElement[]} */ ([...this.vt.querySelectorAll('.pa-tile[data-i]')]);
    let stop = tiles.find((b) => Number(b.dataset.i) === this.focus);
    if (!stop) {
      const f = this.months[this.monthIndexAt(Math.max(0, top))];
      stop = tiles.find((b) => Number(b.dataset.i) >= (f?.offset ?? 0)) || tiles[0];
    }
    for (const b of tiles) b.tabIndex = b === stop ? 0 : -1;
    this._tabStopEl = stop || null;
  }

  /** The month bar and the rail follow the month at the top. */
  chrome(/** @type {number} */ top) {
    const i = this.monthIndexAt(Math.max(0, top + 1));
    const m = this.months[i];
    if (!m) return;
    const bar = this.ctx.bar;
    // on a phone the month floats as a pill while scrolling, over its own heading too (PhotosPhone);
    // elsewhere the bar shows once the month's heading has scrolled away
    const show = phoneSized() || top > m.top + MONTH_H * 0.6;
    if (show && bar.dataset.month !== m.key) {
      bar.dataset.month = m.key;
      bar.innerHTML = String(
        html`<span class="pa-mbar-t">${monthTitle(m.key)}</span> <span class="pa-mbar-sub">${count(m.count)}${m.places.length ? ` · ${m.places.join(', ')}` : ''}</span>`
      );
    }
    bar.hidden = !show;
    this.rail?.at(i, Math.max(0, top));
  }

  /** The rail on the right edge, from the months' places. */
  mountRail() {
    const host = this.ctx.scrub;
    host.hidden = this.months.length < 2;
    this.ctx.main.classList.toggle('is-railed', !host.hidden);
    if (host.hidden) return;
    this.rail = mountScrubber(host, {
      months: () => this.months,
      total: () => this.height || 1,
      title: monthTitle,
      jump: (y) => {
        this.scrollTo(y);
        this.render();
        this.pump();
      },
      toMonth: (i) => {
        const m = this.months[i];
        if (!m) return;
        this.scrollTo(m.top);
        this.render();
        this.pump();
      },
      signal: this.drawn.signal,
    });
    this.rail.marks();
  }

  /** Scrolling draws and loads; a click opens (or, while choosing, ticks); the arrows move between photos. */
  bindGrid(/** @type {HTMLElement} */ vt, /** @type {AddEventListenerOptions} */ opts) {
    const box = this.ctx.main;
    box.addEventListener(
      'scroll',
      () => {
        this.scheduleRender();
        // The month bar is looked up again on every read; keep the one this scroll marked, so a window
        // closed within the pause has nothing left to look up.
        const bar = this.ctx.bar;
        bar?.classList.add('is-scrolling');
        clearTimeout(this.calm);
        this.calm = setTimeout(() => bar?.classList.remove('is-scrolling'), 1200);
      },
      { ...opts, passive: true }
    );
    opts.signal?.addEventListener(
      'abort',
      () => {
        clearTimeout(this.calm);
        this.cancelScrollRaf();
      },
      { once: true }
    );
    vt.addEventListener(
      'error',
      (e) => /** @type {Element} */ (e.target).closest?.('.pa-tile')?.classList.add('is-plain'),
      {
        ...opts,
        capture: true,
      }
    );
    vt.addEventListener('click', (e) => this.clicked(e), opts);
    this.longPress(vt, opts);
    vt.addEventListener(
      'focusin',
      (e) => {
        const b = /** @type {HTMLElement} */ (e.target).closest?.('.pa-tile[data-i]');
        if (b) this.focus = Number(/** @type {HTMLElement} */ (b).dataset.i);
      },
      opts
    );
    vt.addEventListener('keydown', (e) => this.key(e), opts);
    const seen = { w: this.width, t: this.target };
    const runResize = () => {
      this._resizeRaf = 0;
      if (this.dead || !this.vt) return;
      this.measure();
      if (this.width !== seen.w || this.target !== seen.t) {
        seen.w = this.width;
        seen.t = this.target;
        this.relayoutAll();
      }
    };
    const ro = new ResizeObserver(() => {
      if (this.dead || !this.vt) {
        ro.disconnect();
        return;
      }
      if (this._resizeRaf) return;
      if (typeof requestAnimationFrame === 'function') this._resizeRaf = requestAnimationFrame(runResize);
      else runResize();
    });
    ro.observe(box);
    opts.signal?.addEventListener(
      'abort',
      () => {
        if (this._resizeRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this._resizeRaf);
        this._resizeRaf = 0;
        ro.disconnect();
      },
      { once: true }
    );
  }

  clicked(/** @type {MouseEvent} */ e) {
    const target = /** @type {Element} */ (e.target);
    const dsel = /** @type {HTMLElement|null} */ (target.closest('[data-dsel]'));
    if (dsel) {
      const [key, i] = String(dsel.dataset.dsel).split('|');
      const day = this.months.find((m) => m.key === key)?.days[Number(i)];
      if (day) this.ctx.chooseDay(day.items);
      return;
    }
    const b = /** @type {HTMLElement|null} */ (target.closest('.pa-tile[data-i]'));
    if (!b) return;
    const o = Number(b.dataset.i);
    if (!this.photoAt(o)) return;
    this.focus = o;
    if (this.pressed) {
      this.pressed = false; // the click that ends a long press: it started choosing already
      return;
    }
    const { list, pos } = this.loaded();
    const i = /** @type {number} */ (pos.get(o));
    if (this.ctx.choose(list, i, e, Boolean(target.closest('.pa-tcheck')))) return;
    const burst = list[i]?.burst;
    if (burst) return void openBurstOf(burst.key, this.ctx);
    openPhoto(list, i);
  }

  /** Ticks shown on the tiles and the days' circles follow what is chosen (no row is drawn again). */
  paintChosen() {
    if (!this.vt) return;
    const chosen = this.ctx.chosen();
    this.vt.querySelectorAll('.pa-tile[data-i]').forEach((b) => {
      const p = this.photoAt(Number(/** @type {HTMLElement} */ (b).dataset.i));
      const on = Boolean(chosen && p && chosen.has(p.path));
      b.classList.toggle('is-chosen', on);
      if (chosen) b.setAttribute('aria-pressed', String(on));
      else b.removeAttribute('aria-pressed');
    });
    this.vt.querySelectorAll('[data-dsel]').forEach((el) => {
      const [key, i] = String(/** @type {HTMLElement} */ (el).dataset.dsel).split('|');
      const items = this.months.find((m) => m.key === key)?.days[Number(i)]?.items || [];
      el.setAttribute(
        'aria-pressed',
        String(Boolean(chosen && items.length && items.every((p) => chosen.has(p.path))))
      );
    });
  }

  /** A long press on a photo (touch) starts choosing with it. */
  longPress(/** @type {HTMLElement} */ vt, /** @type {AddEventListenerOptions} */ opts) {
    /** @type {ReturnType<typeof setTimeout>|undefined} */ let timer;
    let at = { x: 0, y: 0 };
    const cancel = () => clearTimeout(timer);
    vt.addEventListener(
      'pointerdown',
      (e) => {
        const b = /** @type {HTMLElement|null} */ (/** @type {Element} */ (e.target).closest?.('.pa-tile[data-i]'));
        if (!b || e.pointerType !== 'touch') return;
        at = { x: e.clientX, y: e.clientY };
        this.pressed = false;
        cancel();
        timer = setTimeout(() => {
          const { list, pos } = this.loaded();
          const i = pos.get(Number(b.dataset.i));
          if (i === undefined || this.ctx.chosen()) return;
          this.pressed = this.ctx.choose(list, i, {}, true);
        }, LONG_PRESS);
      },
      opts
    );
    vt.addEventListener('pointermove', (e) => Math.hypot(e.clientX - at.x, e.clientY - at.y) > 10 && cancel(), opts);
    for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) vt.addEventListener(ev, cancel, opts);
    vt.addEventListener('contextmenu', (e) => this.pressed && e.preventDefault(), opts);
  }

  /** The arrow keys, Page Up/Down, Home and End move the focus between photos. */
  key(/** @type {KeyboardEvent} */ e) {
    const b = /** @type {HTMLElement|null} */ (/** @type {Element} */ (e.target).closest('.pa-tile[data-i]'));
    if (!b) return;
    const o = Number(b.dataset.i);
    const to = this.moveFrom(o, e.key);
    if (to === null) return;
    e.preventDefault();
    this.focusAt(to);
  }

  /** Where a key moves the focus from the photo at offset o (null: the key is not ours, or no photo there). */
  moveFrom(/** @type {number} */ o, /** @type {string} */ key) {
    const { offs, pos } = this.loaded();
    const i = pos.get(o);
    if (i === undefined) return null;
    const at = (/** @type {number} */ k) => offs[Math.min(Math.max(k, 0), offs.length - 1)];
    if (key === 'ArrowRight') return at(i + 1);
    if (key === 'ArrowLeft') return at(i - 1);
    if (key === 'Home') return at(0);
    if (key === 'End') return at(offs.length - 1);
    const dir = key === 'ArrowDown' || key === 'PageDown' ? 1 : key === 'ArrowUp' || key === 'PageUp' ? -1 : 0;
    if (!dir) return null;
    const page = key.startsWith('Page') ? this.viewHeight() : 0;
    return this.verticalFrom(o, dir, page);
  }

  /** The photo in the row above or below (or about a screen away), nearest across. */
  verticalFrom(/** @type {number} */ o, /** @type {number} */ dir, /** @type {number} */ page) {
    const at = this.rowOf(o);
    if (!at) return null;
    const xOf = (/** @type {Row} */ r, /** @type {number} */ off) => {
      let x = 0;
      for (const c of r.cells || []) {
        if (c.o === off) return x + c.w / 2;
        x += c.w + GAP;
      }
      return x;
    };
    const x = xOf(at.r, o);
    const from = at.m.top + at.r.y;
    /** @type {{m: Month, r: Row}|null} */ let found = null;
    scan: for (let k = this.months.indexOf(at.m); k >= 0 && k < this.months.length; k += dir) {
      const m = this.months[k];
      for (const r of dir > 0 ? m.rows : [...m.rows].reverse()) {
        if (r.kind !== 'photos' || !r.cells?.length) continue;
        const y = m.top + r.y;
        if (dir > 0 ? y <= from : y >= from) continue;
        found = { m, r };
        if (!page || Math.abs(y - from) >= page) break scan; // the next row, or the first a screen away
      }
    }
    if (!found) return null;
    let best = found.r.cells?.[0]?.o ?? null;
    let dx = Infinity;
    for (const c of found.r.cells || []) {
      const d = Math.abs(xOf(found.r, c.o) - x);
      if (d < dx) {
        dx = d;
        best = c.o;
      }
    }
    return best;
  }

  /** Moves the grid's focus to the photo at offset o, scrolling it into view. */
  focusAt(/** @type {number} */ o) {
    this.focus = o;
    const at = this.rowOf(o);
    if (at) {
      const y = at.m.top + at.r.y;
      const top = this.viewTop();
      const vh = this.viewHeight();
      if (y < top + MONTH_H) this.scrollTo(y - MONTH_H);
      else if (y + at.r.h > top + vh) this.scrollTo(y + at.r.h - vh + GAP);
    }
    this.render();
    this.pump();
    /** @type {HTMLElement|null|undefined} */ (this.vt?.querySelector(`.pa-tile[data-i="${o}"]`))?.focus({
      preventScroll: true,
    });
  }

  /** Loads the months near the view, the nearest first, a few at a time. */
  pump() {
    if (!this.vt || this.dead) return;
    const top = this.viewTop();
    const vh = this.viewHeight();
    const lo = top - vh;
    const hi = top + vh * 2.5;
    while (this.inflight < MAX_LOADS) {
      const near = this.months
        .filter((m) => !m.done && !m.loading && m.top + m.solid <= hi && m.top + m.height >= lo)
        .sort((a, b) => Math.abs(a.top - top) - Math.abs(b.top - top));
      if (!near.length) break;
      this.load(near[0]);
    }
  }

  /** Seeds the first month from a cached SWR first-page response before drawing. */
  seedFirstPage(/** @type {any} */ res) {
    const m = this.months[0];
    if (!m || !res || m.offset !== 0 || m.next !== 0 || m.count <= 0) return;
    let matched = 0;
    let totalItems = 0;
    for (const d of res?.days || []) {
      const n = (d.items || []).length;
      totalItems += n;
      if (String(d.date ?? '').slice(0, 7) === m.key) matched += n;
    }
    if (matched <= 0) return;
    this.ingest(m, res, matched);
    // Do not treat a truncated slice (< CHUNK and < m.count) as the full month
    if (m.items.length < m.count && m.items.length < CHUNK && totalItems === matched) {
      m.done = false;
    }
  }

  /** Attaches an already-in-flight first-page fetch to the first month so pump() does not re-fetch it. */
  async attachFirstPage(/** @type {Promise<any>} */ promise) {
    const m = this.months[0];
    if (!m || !promise || m.done || m.loading || m.next !== 0 || m.count <= 0) return;
    m.loading = true;
    this.inflight += 1;
    const ask = Math.min(CHUNK, Math.max(1, m.count));
    try {
      const res = await promise;
      if (!this.dead && res) {
        this.ctx.onFirstPage?.(res);
        this.ingest(m, res, ask);
      }
    } catch (err) {
      m.error = errorText(err);
      m.done = true;
    } finally {
      m.loading = false;
      this.inflight -= 1;
    }
    if (this.dead || !this.vt) return;
    this.relayout(m);
    this.render();
    this.pump();
  }

  /** The next part of a month, at its offset in the timeline. */
  async load(/** @type {Month} */ m) {
    m.loading = true;
    this.inflight += 1;
    const isFirst = m.offset === 0 && m.next === 0;
    const ask = Math.min(CHUNK, Math.max(1, m.count - m.next));
    try {
      const res = await photosApi.timeline(m.offset + m.next, ask, 'day');
      if (!this.dead) {
        if (isFirst && res) this.ctx.onFirstPage?.(res);
        this.ingest(m, res, ask);
      }
    } catch (err) {
      m.error = errorText(err);
      m.done = true;
    } finally {
      m.loading = false;
      this.inflight -= 1;
    }
    if (this.dead || !this.vt) return;
    this.relayout(m);
    this.render();
    this.pump();
  }

  /** A page of a month's photos, by day. A photo from another month (the library changed meanwhile) is left out. */
  ingest(/** @type {Month} */ m, /** @type {any} */ res, /** @type {number} */ ask) {
    m.next += ask;
    if (res?.next_offset === null || res?.next_offset === undefined || m.next >= m.count) m.done = true;
    /** @type {Photo[]} */ const added = [];
    /** @type {number[]} */ const addedOffs = [];
    for (const d of res?.days || []) {
      const date = String(d.date ?? '');
      if (date.slice(0, 7) !== m.key) continue;
      let day = m.days[m.days.length - 1];
      if (!day || day.date !== date) {
        day = { date, count: Number(d.count) || 0, items: [], offsets: [] };
        m.days.push(day);
      }
      for (const p of d.items || []) {
        const o = m.offset + m.items.length;
        day.offsets.push(o);
        day.items.push(p);
        m.items.push(p);
        added.push(p);
        addedOffs.push(o);
      }
      day.count = Math.max(day.count, day.items.length);
    }
    this.extendCache(added, addedOffs);
    const { list, asleep } = this.loaded();
    const state = asleep === 0 ? 'none' : asleep === list.length ? 'all' : 'some';
    if (state !== this.asleep) {
      this.asleep = state;
      this.asleepNote();
      for (const k of [...this.rendered.keys()]) this.drop(k);
    }
  }

  /** The one notice for photos on a sleeping drive, above the grid. */
  asleepNote() {
    const box = this.ctx.main.querySelector('[data-pa-asleep]');
    if (box) box.innerHTML = String(asleepNoteHtml(this.cache ? this.cache.list : []));
  }

  drop(/** @type {string} */ key) {
    this.rendered.get(key)?.remove();
    this.rendered.delete(key);
  }

  /** A month laid out again (more of it loaded): the view stays on what it showed. */
  relayout(/** @type {Month} */ m) {
    const before = { h: m.height, solid: m.solid, top: m.top };
    const focused = this.vt?.contains(document.activeElement);
    this.layout(m);
    for (const k of [...this.rendered.keys()]) if (k.startsWith(`${m.key}|`)) this.drop(k);
    this.place();
    for (const k of [...this.rendered.keys()]) {
      const [key, i] = k.split('|');
      const mm = this.months.find((x) => x.key === key);
      const el = this.rendered.get(k);
      if (mm && el) el.style.top = `${mm.top + mm.rows[Number(i)].y}px`;
    }
    const delta = m.height - before.h;
    // a change above the view's top moves the view with it, so what was shown stays put
    if (delta && before.solid > MONTH_H && before.top + Math.max(0, before.solid - this.target - GAP) < this.viewTop())
      this.ctx.main.scrollTop = Math.max(0, this.ctx.main.scrollTop + delta);
    if (focused && this.focus >= 0) {
      this.render();
      /** @type {HTMLElement|null|undefined} */ (this.vt?.querySelector(`.pa-tile[data-i="${this.focus}"]`))?.focus({
        preventScroll: true,
      });
    }
  }

  /** Every month laid out again (a new width, Square tiles), keeping the place shown. */
  relayoutAll() {
    if (!this.vt) return;
    const top = this.viewTop();
    const m = this.months[this.monthIndexAt(Math.max(0, top))];
    const frac = m && m.height ? (top - m.top) / m.height : 0;
    this.vt.classList.toggle('is-square', this.square);
    this.measure();
    for (const x of this.months) this.layout(x);
    for (const k of [...this.rendered.keys()]) this.drop(k);
    this.place();
    if (m && top > 0) this.scrollTo(m.top + frac * m.height); // above the grid (the switch in view): left as it is
    this.render();
    this.pump();
  }
}

/** Shows the Timeline: the months first, then each month's photos as it scrolls near. */
export async function renderTimeline(
  /** @type {TimelineCtx} */ ctx,
  /** @type {{monthsRes?: any, firstPageRes?: any, firstPagePromise?: Promise<any>|null, preserveScroll?: number}} */ opts = {}
) {
  stopTimeline();
  const my = ctx.turn();
  const box = ctx.main;
  const { monthsRes = null, firstPageRes = null, firstPagePromise = null, preserveScroll = 0 } = opts || {};
  let res = monthsRes;
  if (!res) {
    box.innerHTML = String(html`${ctx.head()}<p class="pa-note" role="status">${t('photos.loading', 'Reading…')}</p>`);
    try {
      res = await photosApi.months();
    } catch (err) {
      if (ctx.isCurrent(my)) {
        box.innerHTML = String(html`${ctx.head()}<p class="pa-note" role="alert">${errorText(err)}</p>`);
      }
      return null;
    }
    if (!ctx.isCurrent(my)) return null;
    ctx.onMonths?.(res);
  }
  const tl = new Timeline(ctx, my, res);
  if (firstPageRes) tl.seedFirstPage(firstPageRes);
  else if (firstPagePromise && tl.zoom === 'days') tl.attachFirstPage(firstPagePromise);
  shown = tl;
  tl.start();
  if (preserveScroll > 0 && tl.vt) {
    box.scrollTop = preserveScroll;
    tl.render();
    tl.pump();
  }
  return tl;
}
