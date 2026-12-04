/**
 * The Videos sections: Films, TV shows and Home videos as grids with sort, a watched filter, years
 * for films and an A–Z jump, and Home videos grouped by month. Sorting and filtering happen in the
 * browser on the list already loaded (GET /api/videos/section reads the NAS's index once); the
 * choice follows the person (their account's "videos" preference).
 */
import { api } from '../../api.js';
import { formatDate } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const SORTS = ['added', 'name', 'year', 'watched'];
export const SHOWS = ['all', 'unwatched', 'started', 'watched'];
export const AZ_MIN = 30; // the A–Z jump appears on lists longer than this

const natural = (a, b) =>
  String(a || '').localeCompare(String(b || ''), undefined, { numeric: true, sensitivity: 'base' });

/** The person's sort and filter (their account's, else the defaults). */
export function savedView(user = /** @type {any} */ (globalThis).kibotoUser) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  const v = prefs.videos || {};
  return { sort: SORTS.includes(v.sort) ? v.sort : 'added', show: SHOWS.includes(v.show) ? v.show : 'all' };
}

/** Keeps the sort and filter with the person's account (and on this page at once). */
export function saveView(view, user = /** @type {any} */ (globalThis).kibotoUser) {
  const videos = { sort: view.sort, show: view.show };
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
 * Sorts and filters a loaded list. kind: films | shows | home; view: {sort, show, decade}.
 */
export function arrange(items, kind, view) {
  const show = view.show || 'all';
  let out = (items || []).filter((i) => show === 'all' || (kind === 'shows' ? showState(i) : stateOf(i)) === show);
  if (kind === 'films' && view.decade) out = out.filter((i) => decadeOf(i.year) === Number(view.decade));
  const title = (i) => (kind === 'shows' ? i.name : i.title || i.name);
  const watchedAt = (i) => (kind === 'shows' ? i.last_watched : i.progress && i.progress.updated) || 0;
  const sorters = {
    added: (a, b) => (b.seen || 0) - (a.seen || 0) || natural(title(a), title(b)),
    name: (a, b) => natural(title(a), title(b)),
    year: (a, b) => (b.year || 0) - (a.year || 0) || natural(title(a), title(b)),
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
    watched: t('vsec.sort_watched', 'Last watched'),
  };
  const sorts = kind === 'shows' ? SORTS.filter((s) => s !== 'year') : SORTS;
  return html`<label class="vapp-field"><span>${t('vsec.sort_label', 'Sort')}</span>
    <select class="vapp-select" data-vapp-sort>
      ${sorts.map((s) => html`<option value="${s}" ${view.sort === s ? 'selected' : ''}>${names[s]}</option>`)}
    </select></label>`;
}

function decades(items, view) {
  const all = [...new Set(items.map((i) => decadeOf(i.year)).filter(Boolean))].sort((a, b) => b - a);
  if (all.length < 2) return '';
  return html`<label class="vapp-field"><span>${t('vsec.years', 'Years')}</span>
    <select class="vapp-select" data-vapp-decade>
      <option value="">${t('vsec.all_years', 'All years')}</option>
      ${all.map((d) => html`<option value="${d}" ${String(view.decade) === String(d) ? 'selected' : ''}>${t('vsec.decade', '{n}s', { n: d })}</option>`)}
    </select></label>`;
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

/** The toolbar above a section's grid. */
export function toolsHtml(kind, all, shown, view) {
  const letters = view.sort === 'name' && shown.length > AZ_MIN ? lettersIn(shown, kind) : [];
  return html`<div class="vapp-tools" role="toolbar" aria-label="${t('vsec.tools', 'Sort and filter')}" data-i18n-aria-label="vsec.tools">
    ${kind === 'home' ? '' : sortSelect(view, kind)}
    ${chips(view)}
    ${kind === 'films' ? decades(all, view) : ''}
    ${letters.length > 1 ? azHtml(letters) : ''}
  </div>`;
}

/** Cards grouped under month headings (Home videos). */
export function monthsHtml(items, card) {
  const groups = new Map();
  for (const i of items) {
    const key = i.month || '';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  }
  return html`${[...groups].map(
    ([month, list], n) =>
      html`<section class="vapp-section" aria-labelledby="vapp-m-${n}">
        <h3 class="vapp-h" id="vapp-m-${n}">${monthLabel(month)} <span class="vapp-count">${list.length}</span></h3>
        <ul class="vapp-row is-grid" role="list">${list.map(card)}</ul>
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
