// Photos' Memories: a row of cards at the top of the Library ("On this day · 2019", a trip such as
// "Lunenburg · March 2025", "Garden in June", "Sam turns 9", "Winter walks") and the Memories
// collection with all of them. They come from what Kib's index already holds: On this day's years
// (GET /api/photos/on-this-day), the timeline's months with their places and covers, and the
// server's other memories (GET /api/photos/memories: a month with many photos at one place, a
// birthday the household set in People, themed sets from Kib's labels). No face or place is worked
// out for it, no drive is read, and every cover is a small copy Kib's index keeps. A trip is a
// month whose most named place is not the one most months name (home). An On this day card ("On
// this day", "8 Dec 2019 · 14 photos"; on a phone "On this day · 2019") opens that day's photos in
// the viewer; the others open their photos in the grid, with Back. Only photos the person may open
// are in them: the server reads them as the person.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { coverUrl, photosApi, PAGE } from './api.js';
import { monthTitle } from './zoom.js';

export const MAX_TRIPS = 3;

/**
 * @typedef {{key: string, count: number, places: string[], covers: number[], edges: number[]}} MonthInfo
 * `short`: the title on a phone, where the card has no second line; `parts`: the second line's
 * pieces, each kept whole when it wraps; `items`, `year` and `day` (today, YYYY-MM-DD): an On this
 * day card's photos, for the viewer.
 * @typedef {{kind: 'day'|'trip'|'place'|'birthday'|'theme', key: string, title: string, short: string, sub: string, parts?: string[],
 *   cover: number|null, edge: number, count: number, load: (offset: number) => Promise<any>,
 *   items?: any[], year?: number, day?: string}} Memory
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

/** A server memory's title: "Garden in June", "Sam turns 9" (or "Sam's birthday" without the
 *  year of birth), "Winter walks". */
export function moreTitle(/** @type {any} */ m) {
  if (m.kind === 'place') {
    const month = formatDate(`${m.month}-01T12:00:00`, { month: 'long' }, '');
    return t('phm.place_month', '{place} in {month}', { place: m.place, month });
  }
  if (m.kind === 'birthday')
    return m.age
      ? t('phm.turns', '{name} turns {age}', { name: m.name, age: m.age })
      : t('phm.birthday', "{name}'s birthday", { name: m.name });
  const themes = /** @type {Record<string, () => string>} */ ({
    winter_walks: () => t('phm.winter_walks', 'Winter walks'),
    snow_days: () => t('phm.snow_days', 'Snow days'),
    beach_days: () => t('phm.beach_days', 'Beach days'),
    sunsets: () => t('phm.sunsets', 'Sunsets'),
  });
  return themes[m.theme]?.() || '';
}

/** The server's memories as cards ("2024 · 38 photos"), without a month at a place a trip shows. */
export function moreFrom(/** @type {any[]} */ more, /** @type {Set<string>} */ trips = new Set()) {
  /** @type {Memory[]} */ const out = [];
  for (const m of more || []) {
    const title = moreTitle(m);
    if (!title || !m.key || (m.kind === 'place' && trips.has(`${m.month}|${m.place}`))) continue;
    const many = t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: m.count });
    out.push({
      kind: m.kind,
      key: String(m.key),
      title,
      short: title,
      sub: `${m.year} · ${many}`,
      parts: [String(m.year), many],
      cover: m.cover ?? null,
      edge: Number(m.edge) || 0,
      count: Number(m.count) || 0,
      load: (/** @type {number} */ o) => photosApi.memoryPhotos(String(m.key), o),
    });
  }
  return out;
}

/** Every memory from On this day's answer, the months and the server's other memories (On this
 *  day first, then trips, a month at a place, birthdays and themes, as the boards draw them). */
export function memoriesFrom(
  /** @type {any} */ otd,
  /** @type {MonthInfo[]} */ months,
  /** @type {any[]} */ more = []
) {
  /** @type {Memory[]} */ const out = [];
  const md = String(otd?.date || '');
  for (const y of otd?.skipped ? [] : otd?.years || []) {
    const items = y.items || [];
    const cover = items.find((/** @type {any} */ p) => p.file_id && p.thumb);
    const date = md.length === 5 ? `${y.year}-${md}` : '';
    const count = Number(y.count) || items.length;
    const when = date ? formatDate(`${date}T12:00:00`, { day: 'numeric', month: 'short', year: 'numeric' }, '') : '';
    const many = t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: count });
    const now = Number(y.year) + Number(y.years_ago);
    out.push({
      kind: 'day',
      key: `day:${y.year}`,
      title: t('photos.nav_onthisday', 'On this day'),
      short: t('phb.mem_otd', 'On this day · {year}', { year: y.year }),
      sub: `${when || y.year} · ${many}`,
      parts: [when || String(y.year), many],
      cover: cover ? cover.file_id : null,
      edge: cover ? Number(cover.thumb_edge) || 0 : 0,
      count,
      load: async () => ({ total: count, next_offset: null, days: [{ date, items }] }),
      items,
      year: Number(y.year),
      day: md.length === 5 && Number.isFinite(now) ? `${now}-${md}` : '',
    });
  }
  const trips = new Set();
  for (const { m, at } of tripsOf(months)) {
    trips.add(`${m.key}|${m.places[0]}`);
    out.push({
      kind: 'trip',
      key: `trip:${m.key}`,
      title: m.places[0],
      short: m.places[0],
      sub: monthTitle(m.key),
      cover: m.covers[0],
      edge: m.edges[0] || 0,
      count: m.count,
      load: monthLoader(m, at),
    });
  }
  return [...out, ...moreFrom(more, trips)];
}

/** The server's other memories; none when they can't be read (the rest still show). */
export async function loadMore() {
  try {
    return (await photosApi.memories())?.memories || [];
  } catch {
    return []; // On this day and the trips still show
  }
}

/** Fetches raw serializable memories data (`{ otd, more }`) for SWR caching and `memoriesFrom`. */
export async function loadMemoriesRaw(/** @type {any} */ prefs) {
  if (prefs?.memories === false) return { otd: null, more: [] };
  const [otd, more] = await Promise.all([
    // On this day could not be read: the trips and the others still show
    prefs?.on_this_day !== false ? photosApi.onThisDay().catch(() => null) : null,
    loadMore(),
  ]);
  return { otd, more };
}

/** The memories for this person: none when they turned Memories off. */
export async function loadMemories(/** @type {any} */ prefs, /** @type {MonthInfo[]} */ months) {
  if (prefs?.memories === false) return [];
  const { otd, more } = await loadMemoriesRaw(prefs);
  return memoriesFrom(otd, months, more);
}

/** An On this day card's photos for the viewer: every photo of that day, read again as the person
 *  when the row's answer held only the first ones (the index alone; a failed read keeps those). */
export async function dayPhotos(/** @type {Memory} */ m) {
  const items = m.items || [];
  if (m.count <= items.length || !m.day) return items;
  try {
    const res = await photosApi.onThisDay(m.day, m.year);
    const all = res?.years?.find((/** @type {any} */ y) => Number(y.year) === m.year)?.items;
    return all?.length ? all : items;
  } catch {
    return items; // the first ones still open
  }
}

/** One memory's card: its cover with the words on a dark scrim, or a plain card. */
export function cardHtml(/** @type {Memory} */ m, /** @type {number} */ i) {
  const eager = i >= 0 && i < 6;
  const pic =
    m.cover !== null
      ? eager
        ? html`<img class="pa-mem-pic" src="${coverUrl(m.cover, m.edge)}" alt="" loading="eager" fetchpriority="high" decoding="async" />`
        : html`<img class="pa-mem-pic" src="${coverUrl(m.cover, m.edge)}" alt="" loading="lazy" decoding="async" />`
      : html`<span class="pa-mem-pic pa-mem-blank" aria-hidden="true"></span>`;
  const short = m.short && m.short !== m.title;
  const parts = m.parts || [m.sub];
  // "14 Dec 2019 ·" over "14 photos" on a narrow card, never "14 Dec 2019 · 14" over "photos"
  const sub = parts.map((p, n) => html`${n ? ' · ' : ''}<span class="pa-mem-nw">${p}</span>`);
  return html`<li><button type="button" class="pa-mem" data-mem="${i}" data-mem-kind="${m.kind}">
    ${pic}<span class="sr-only">${`${m.short || m.title}, ${m.sub}`}</span><span class="pa-mem-text" aria-hidden="true"><span class="pa-mem-t${short ? ' pa-mem-wide' : ''}">${m.title}</span>${
      short ? html`<span class="pa-mem-t pa-mem-short">${m.short}</span>` : ''
    }<span class="pa-mem-s">${sub}</span></span>
  </button></li>`;
}

/** The row over the Library (nothing at all when there is no memory); its name is for screen
 *  readers only, as the boards draw the cards straight over the photos. */
export function rowHtml(/** @type {Memory[]} */ list) {
  if (!list.length) return '';
  return html`<section class="pa-memories" aria-labelledby="pa-mem-h">
    <h2 class="sr-only" id="pa-mem-h">${t('phb.memories', 'Memories')}</h2>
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
