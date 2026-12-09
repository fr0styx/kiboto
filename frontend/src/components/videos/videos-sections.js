/**
 * The Videos sections (vidui-b): Films, TV shows and Home videos as grids with a real toolbar: sort
 * (Recently added, Name, Year, Rating, Last watched), the watched filter chips, a Filter menu with
 * genres and decades, how many are shown, and compact tiles; the A–Z jump on long lists sorted by
 * name. Home videos come grouped by month like Photos ("October 2026 · 14 videos"). Sorting and
 * filtering happen in the browser on the list already loaded (GET /api/videos/section reads the
 * NAS's index once); the sort, the filter chip, the tile size and Hide spoilers follow the person
 * (their account's "videos" preference).
 */
import { api } from '../../api.js';
import { formatDate } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const SORTS = ['added', 'name', 'year', 'rating', 'watched'];
export const DENSITIES = ['comfortable', 'compact'];
export const SHOWS = ['all', 'unwatched', 'started', 'watched'];
export const AZ_MIN = 30; // the A–Z jump appears on lists longer than this

const natural = (a, b) =>
  String(a || '').localeCompare(String(b || ''), undefined, { numeric: true, sensitivity: 'base' });

/** The person's sort, filter, tile size and Hide spoilers (their account's, else the defaults). */
export function savedView(user = /** @type {any} */ (globalThis).kibotoUser) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  const v = prefs.videos || {};
  return {
    sort: SORTS.includes(v.sort) ? v.sort : 'added',
    show: SHOWS.includes(v.show) ? v.show : 'all',
    density: DENSITIES.includes(v.density) ? v.density : 'comfortable',
    spoilers: v.spoilers === true,
  };
}

/** Keeps the view with the person's account (and on this page at once); the whole view goes each time. */
export function saveView(view, user = /** @type {any} */ (globalThis).kibotoUser) {
  const videos = {
    sort: view.sort,
    show: view.show,
    density: view.density === 'compact' ? 'compact' : 'comfortable',
    spoilers: view.spoilers === true,
  };
  if (user) {
    const holder = user.preferences ? user : user.user && user.user.preferences ? user.user : user;
    holder.preferences = { ...(holder.preferences || {}), videos };
  }
  return Promise.resolve()
    .then(() => api.put('/api/auth/me/preferences', { videos }))
    .catch(() => {});
}

/** Where the person is in an item: watched, started or not watched yet. */
export function stateOf(item) {
  const p = item && item.progress;
  if (p && p.finished) return 'watched';
  if (p && (p.position || 0) >= 15) return 'started';
  return 'unwatched';
}

function showState(s) {
  if (s.watched && s.watched >= s.count) return 'watched';
  if (s.watched) return 'started';
  return 'unwatched';
}

/** The first letter a name sorts under (# for digits and signs). */
export function letterOf(name) {
  const c = String(name || '')
    .replace(/^(the|a|an)\s+/i, '')
    .charAt(0)
    .toUpperCase();
  return /\p{L}/u.test(c) ? c : '#';
}

export function decadeOf(year) {
  return year ? Math.floor(Number(year) / 10) * 10 : null;
}

/**
 * Sorts and filters a loaded list. kind: films | shows | home; view: {sort, show, decade, genre}.
 * Rating sorts by the age the rating suits, youngest first, the unrated last.
 */
export function arrange(items, kind, view) {
  const show = view.show || 'all';
  let out = (items || []).filter((i) => show === 'all' || (kind === 'shows' ? showState(i) : stateOf(i)) === show);
  if (kind !== 'home' && view.decade) out = out.filter((i) => decadeOf(i.year) === Number(view.decade));
  if (kind !== 'home' && view.genre) out = out.filter((i) => (i.genres || []).includes(view.genre));
  const title = (i) => (kind === 'shows' ? i.name : i.title || i.name);
  const watchedAt = (i) => (kind === 'shows' ? i.last_watched : i.progress && i.progress.updated) || 0;
  const age = (i) => (i.age == null ? 99 : Number(i.age));
  const sorters = {
    added: (a, b) => (b.seen || 0) - (a.seen || 0) || natural(title(a), title(b)),
    name: (a, b) => natural(title(a), title(b)),
    year: (a, b) => (b.year || 0) - (a.year || 0) || natural(title(a), title(b)),
    rating: (a, b) => age(a) - age(b) || natural(title(a), title(b)),
    watched: (a, b) => watchedAt(b) - watchedAt(a) || natural(title(a), title(b)),
  };
  if (kind === 'home') return out; // the NAS sends them newest month first
  return [...out].sort(sorters[view.sort] || sorters.added);
}

export function monthLabel(month) {
  if (!/^\d{4}-\d{2}$/.test(String(month || ''))) return t('vsec.no_date', 'No date');
  return formatDate(`${month}-15T12:00:00Z`, { month: 'long', year: 'numeric', timeZone: 'UTC' });
}

function chips(view) {
  const names = {
    all: t('vsec.show_all', 'All'),
    unwatched: t('vsec.show_unwatched', 'Not watched'),
    started: t('vsec.show_started', 'In progress'),
    watched: t('vsec.show_watched', 'Watched'),
  };
  return html`<div class="vapp-chips" role="radiogroup" aria-label="${t('vsec.show_label', 'Show')}" data-i18n-aria-label="vsec.show_label">
    ${SHOWS.map(
      (s) =>
        html`<button type="button" role="radio" class="vapp-chip" aria-checked="${view.show === s ? 'true' : 'false'}" tabindex="${view.show === s ? '0' : '-1'}" data-vapp-filter="${s}">${names[s]}</button>`
    )}
  </div>`;
}

function sortSelect(view, kind) {
  const names = {
    added: t('vsec.sort_added', 'Recently added'),
    name: t('vsec.sort_name', 'Name A–Z'),
    year: t('vsec.sort_year', 'Year'),
    rating: t('vsec.sort_rating', 'Age rating'),
    watched: t('vsec.sort_watched', 'Last watched'),
  };
  const sorts = kind === 'shows' ? SORTS.filter((s) => s !== 'year') : SORTS;
  return html`<label class="vapp-field"><span>${t('vsec.sort_label', 'Sort')}</span>
    <select class="vapp-select" data-vapp-sort>
      ${sorts.map((s) => html`<option value="${s}" ${view.sort === s ? 'selected' : ''}>${names[s]}</option>`)}
    </select></label>`;
}

/** The decades in a list, newest first. */
export function decadesIn(items) {
  return [...new Set((items || []).map((i) => decadeOf(i.year)).filter(Boolean))].sort((a, b) => b - a);
}

/** The genres in a list, the most common first (at most 16). */
export function genresIn(items) {
  const n = new Map();
  for (const i of items || []) for (const g of i.genres || []) n.set(g, (n.get(g) || 0) + 1);
  return [...n]
    .sort((a, b) => b[1] - a[1] || natural(a[0], b[0]))
    .slice(0, 16)
    .map(([g]) => g);
}

/** The Filter menu's entries: genres and decades, each a group of choices with "All" first. */
export function filterEntries(items, view) {
  const genres = genresIn(items);
  const decs = decadesIn(items);
  const out = [];
  if (genres.length) {
    out.push({ head: t('vsec.genre', 'Genre') });
    out.push({ act: 'genre', arg: '', label: t('vsec.all_genres', 'All genres'), checked: !view.genre });
    for (const g of genres) out.push({ act: 'genre', arg: g, label: g, checked: view.genre === g });
  }
  if (decs.length > 1) {
    out.push({ head: t('vsec.years', 'Years') });
    out.push({ act: 'decade', arg: '', label: t('vsec.all_years', 'All years'), checked: !view.decade });
    for (const d of decs)
      out.push({
        act: 'decade',
        arg: String(d),
        label: t('vsec.decade', '{n}s', { n: d }),
        checked: String(view.decade) === String(d),
      });
  }
  return out;
}

function filterButton(all, view) {
  if (!filterEntries(all, view).length) return '';
  const on = [view.genre, view.decade ? t('vsec.decade', '{n}s', { n: view.decade }) : ''].filter(Boolean);
  return html`<button type="button" class="vapp-chip vapp-filter-btn${on.length ? ' is-on' : ''}" data-vapp-filters aria-haspopup="menu"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-sliders-horizontal"/></svg>${
    on.length ? t('vsec.filter_on', 'Filter: {what}', { what: on.join(' · ') }) : t('vsec.filter', 'Filter')
  }</button>`;
}

/** How many are shown: "Films: 214", or "Films: 18 of 214" while a filter leaves some out. */
export function countText(kind, shownN, allN) {
  const n = shownN === allN ? String(allN) : t('vsec.n_of', '{n} of {total}', { n: shownN, total: allN });
  if (kind === 'shows') return t('vsec.n_shows', 'TV shows: {n}', { n });
  if (kind === 'home') return t('vsec.n_home', 'Home videos: {n}', { n });
  return t('vsec.n_films', 'Films: {n}', { n });
}

/** The letters a sorted-by-name list starts with, for the A–Z jump. */
export function lettersIn(items, kind) {
  return [...new Set(items.map((i) => letterOf(kind === 'shows' ? i.name : i.title || i.name)))];
}

function azHtml(letters) {
  return html`<nav class="vapp-az" aria-label="${t('vsec.jump', 'Jump to a letter')}" data-i18n-aria-label="vsec.jump">
      ${letters.map((l) => html`<button type="button" class="vapp-az-btn" data-vapp-letter="${l}">${l}</button>`)}
    </nav>
    <label class="vapp-field vapp-az-pick"><span>${t('vsec.jump', 'Jump to a letter')}</span>
      <select class="vapp-select" data-vapp-letter-pick>
        <option value=""></option>
        ${letters.map((l) => html`<option value="${l}">${l}</option>`)}
      </select></label>`;
}

/**
 * The toolbar above a section's grid: sort, the watched chips, Filter (genres, decades), how many
 * are shown and the Compact switch; the A–Z jump on its own line under them.
 */
export function toolsHtml(kind, all, shown, view) {
  const letters = view.sort === 'name' && shown.length > AZ_MIN ? lettersIn(shown, kind) : [];
  const compact = view.density === 'compact';
  return html`<div class="vapp-tools" role="toolbar" aria-label="${t('vsec.tools', 'Sort and filter')}" data-i18n-aria-label="vsec.tools">
    ${kind === 'home' ? '' : sortSelect(view, kind)}
    ${chips(view)}
    ${kind === 'home' ? '' : filterButton(all, view)}
    <span class="vapp-total" role="status">${countText(kind, shown.length, all.length)}</span>
    <button type="button" class="vapp-chip vapp-density" data-vapp-density aria-pressed="${compact ? 'true' : 'false'}" title="${t('vsec.compact_hint', 'Smaller tiles, more on screen')}" data-i18n-title="vsec.compact_hint">${t('vsec.compact', 'Compact')}</button>
    ${letters.length > 1 ? azHtml(letters) : ''}
  </div>`;
}

/** A grid's shape: tall (2:3) only when every tile has a real poster, else wide (16:9). */
export function gridShape(items, kind) {
  const list = (items || []).filter(Boolean);
  if (kind === 'home' || !list.length) return 'wide';
  return list.every((i) => i.art === 'poster') ? 'tall' : 'wide';
}

/** A grid of tiles in the section's shape and the person's tile size. */
export function gridHtml(cards, shape, view) {
  return html`<ul class="vapp-row is-grid is-${shape}${view && view.density === 'compact' ? ' is-compact' : ''}" role="list">${cards}</ul>`;
}

/** Home videos grouped under month headings like Photos: "October 2026 · 14 videos", wide tiles. */
export function monthsHtml(items, card, view = /** @type {any} */ (null)) {
  const groups = new Map();
  for (const i of items) {
    const key = i.month || '';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  }
  return html`${[...groups].map(
    ([month, list], n) =>
      html`<section class="vapp-section" aria-labelledby="vapp-m-${n}">
        <h3 class="vapp-h is-month" id="vapp-m-${n}">${monthLabel(month)}<span class="vapp-count"> · ${t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: list.length })}</span></h3>
        ${gridHtml(list.map(card), 'wide', view)}
      </section>`
  )}`;
}

/** Scrolls the section (not the page) to the first card under a letter. */
export function jumpTo(body, letter) {
  const card = /** @type {HTMLElement | null} */ (body.querySelector(`[data-vapp-letter-of="${CSS.escape(letter)}"]`));
  if (!card) return false;
  const top = card.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop - 8;
  body.scrollTop = Math.max(0, top);
  /** @type {HTMLElement | null} */ (card.querySelector('button'))?.focus({ preventScroll: true });
  return true;
}

/** Arrow keys move between the filter chips (a radio group). */
export function chipKeys(e) {
  const chip = /** @type {HTMLElement} */ (e.target).closest?.('.vapp-chip');
  if (!chip || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return null;
  const all = /** @type {HTMLElement[]} */ ([...(chip.parentElement?.querySelectorAll('.vapp-chip') || [])]);
  const i = all.indexOf(chip);
  const step = e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1;
  e.preventDefault();
  return all[(i + step + all.length) % all.length] || null;
}
