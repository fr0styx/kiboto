// Photos' Memories: a row of cards at the top of the Library ("On this day · 2019", a trip such as
// "Lunenburg · March 2025") and the Memories collection with all of them. Everything comes from what
// the app already has: On this day's years (GET /api/photos/on-this-day) and the timeline's months
// with their places and covers. No face or place is worked out for it, no drive is read, and every
// cover is a small copy Kib's index keeps. A trip is a month whose most named place is not the one
// most months name (home). A card opens its photos in the grid, with Back.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { coverUrl, photosApi, PAGE } from './api.js';
import { monthTitle } from './zoom.js';

export const MAX_TRIPS = 3;

/**
 * @typedef {{key: string, count: number, places: string[], covers: number[], edges: number[]}} MonthInfo
 * @typedef {{kind: 'day'|'trip', key: string, title: string, sub: string, cover: number|null,
 *   edge: number, count: number, load: (offset: number) => Promise<any>}} Memory
 */

/** The months as the months' answer gives them (month → key). */
export const monthsOf = (/** @type {any} */ res) =>
  /** @type {MonthInfo[]} */ (
    (res?.months || []).map((/** @type {any} */ m) => ({
      key: String(m.month ?? m.key ?? ''),
      count: Math.max(0, Number(m.count) || 0),
      places: m.places || [],
      covers: m.covers || [],
      edges: m.edges || [],
    }))
  );

/** The place most months name first: home, which a trip is not. */
export function homeOf(/** @type {MonthInfo[]} */ months) {
  /** @type {Record<string, number>} */ const n = {};
  let best = '';
  for (const m of months) {
    const p = m.places[0];
    if (!p) continue;
    n[p] = (n[p] || 0) + 1;
    if (!best || n[p] > n[best]) best = p;
  }
  return best;
}

/** The latest months spent somewhere other than home that have a cover, newest first. */
export function tripsOf(/** @type {MonthInfo[]} */ months, max = MAX_TRIPS) {
  const home = homeOf(months);
  let offset = 0;
  const found = [];
  for (const m of months) {
    const at = offset;
    offset += m.count;
    if (m.key.length !== 7 || !m.places[0] || m.places[0] === home || !m.covers.length) continue;
    found.push({ m, at });
  }
  return found.sort((a, b) => b.m.key.localeCompare(a.m.key)).slice(0, max);
}

/** A month's photos a page at a time, at its place in the timeline (its offset). */
export function monthLoader(/** @type {MonthInfo} */ m, /** @type {number} */ at) {
  return async (/** @type {number} */ o) => {
    const ask = Math.max(1, Math.min(PAGE, m.count - o));
    const res = await photosApi.timeline(at + o, ask, 'day');
    const days = (res?.days || []).filter((/** @type {any} */ d) => String(d.date ?? '').slice(0, 7) === m.key);
    return { ...res, days, total: m.count, next_offset: o + ask < m.count ? o + ask : null };
  };
}

/** Every memory from On this day's answer and the months (On this day first). */
export function memoriesFrom(/** @type {any} */ otd, /** @type {MonthInfo[]} */ months) {
  /** @type {Memory[]} */ const out = [];
  const md = String(otd?.date || '');
  for (const y of otd?.skipped ? [] : otd?.years || []) {
    const items = y.items || [];
    const cover = items.find((/** @type {any} */ p) => p.file_id && p.thumb);
    const date = md.length === 5 ? `${y.year}-${md}` : '';
    out.push({
      kind: 'day',
      key: `day:${y.year}`,
      title: t('phb.mem_otd', 'On this day · {year}', { year: y.year }),
      sub: t('photos.years_ago', '{n, plural, one {# year ago} other {# years ago}}', { n: y.years_ago }),
      cover: cover ? cover.file_id : null,
      edge: cover ? Number(cover.thumb_edge) || 0 : 0,
      count: Number(y.count) || items.length,
      load: async () => ({ total: Number(y.count) || items.length, next_offset: null, days: [{ date, items }] }),
    });
  }
  for (const { m, at } of tripsOf(months)) {
    out.push({
      kind: 'trip',
      key: `trip:${m.key}`,
      title: m.places[0],
      sub: monthTitle(m.key),
      cover: m.covers[0],
      edge: m.edges[0] || 0,
      count: m.count,
      load: monthLoader(m, at),
    });
  }
  return out;
}

/** The memories for this person: none when they turned Memories off. */
export async function loadMemories(/** @type {any} */ prefs, /** @type {MonthInfo[]} */ months) {
  if (prefs?.memories === false) return [];
  let otd = null;
  if (prefs?.on_this_day !== false) {
    try {
      otd = await photosApi.onThisDay();
    } catch {
      otd = null; // On this day could not be read: the trips still show
    }
  }
  return memoriesFrom(otd, months);
}

/** One memory's card: its cover with the words on a dark scrim, or a plain card. */
export function cardHtml(/** @type {Memory} */ m, /** @type {number} */ i) {
  const pic =
    m.cover !== null
      ? html`<img class="pa-mem-pic" src="${coverUrl(m.cover, m.edge)}" alt="" loading="lazy" decoding="async" />`
      : html`<span class="pa-mem-pic pa-mem-blank" aria-hidden="true"></span>`;
  return html`<li><button type="button" class="pa-mem" data-mem="${i}" aria-label="${`${m.title}, ${m.sub}`}">
    ${pic}<span class="pa-mem-text" aria-hidden="true"><span class="pa-mem-t">${m.title}</span><span class="pa-mem-s">${m.sub}</span></span>
  </button></li>`;
}

/** The row over the Library (nothing at all when there is no memory). */
export function rowHtml(/** @type {Memory[]} */ list) {
  if (!list.length) return '';
  return html`<section class="pa-memories" aria-labelledby="pa-mem-h">
    <h2 class="pa-mem-h" id="pa-mem-h">${t('phb.memories', 'Memories')}</h2>
    <ul class="pa-mem-row" role="list" data-pa-mem-row>${list.map(cardHtml)}</ul>
  </section>`;
}

/** The cards' clicks; a sideways row says when more is hidden (side-scroll.js, loaded lazily). */
export function bindCards(
  /** @type {HTMLElement} */ box,
  /** @type {Memory[]} */ list,
  /** @type {(m: Memory) => void} */ open
) {
  box.querySelectorAll('[data-mem]').forEach((el) =>
    el.addEventListener('click', () => {
      const m = list[Number(/** @type {HTMLElement} */ (el).dataset.mem)];
      if (m) open(m);
    })
  );
  const row = /** @type {HTMLElement|null} */ (box.querySelector('[data-pa-mem-row]'));
  if (row) import('../../side-scroll.js').then((m) => m.watchSideScroll(row)).catch(() => {});
}
