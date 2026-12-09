// Photos' sidebar: Search on top, Library (the timeline), then under "Collections" Memories, People,
// Places, Things, Map, Albums, Shared albums, Look-alikes, Folders and Favourites, each only when the
// person can use it and with a count where the app already has one. Below about 720 px of window it
// keeps only its icons; below 520 px (or in the phone shell) it gives way to tabs at the bottom:
// Library · Collections · Search, where Collections is a grid of tiles for the same list.
import { formatNumber } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** The Library's view (it kept the timeline's name, so old links still land on it). */
export const LIBRARY = 'timeline';
export const COLLECTIONS = /** @type {const} */ ([
  'memories',
  'people',
  'places',
  'things',
  'map',
  'albums',
  'shared',
  'same',
  'folders',
  'favourites',
]);
/** Views asked for by an older name: the Timeline is the Library, On this day lives in Memories. */
export const ALIASES = /** @type {Record<string, string>} */ ({ library: LIBRARY, onthisday: 'memories' });
/** The phone's own views: the Collections tab's tiles and the Search tab. */
export const PHONE_VIEWS = ['collections', 'search'];
export const ICONS_BELOW = 720;
export const TABS_BELOW = 520;

const ICONS = /** @type {Record<string, string>} */ ({
  timeline: 'image',
  memories: 'calendar',
  people: 'users',
  places: 'map-pin',
  things: 'tag',
  map: 'map',
  albums: 'book-open',
  shared: 'folders',
  same: 'files',
  folders: 'folder',
  favourites: 'star',
  collections: 'library',
  search: 'search',
});

const icon = (/** @type {string} */ name, cls = 'pa-nav-ic') =>
  html`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** A view's name in the sidebar, the tabs and the tiles. */
export function label(/** @type {string} */ view) {
  const words = /** @type {Record<string, () => string>} */ ({
    timeline: () => t('phb.library', 'Library'),
    memories: () => t('phb.memories', 'Memories'),
    people: () => t('photos.nav_people', 'People'),
    places: () => t('photos.nav_places', 'Places'),
    things: () => t('photos.nav_things', 'Things'),
    map: () => t('photos.nav_map', 'Map'),
    albums: () => t('phb.albums', 'Albums'),
    shared: () => t('photos.nav_shared', 'Shared albums'),
    same: () => t('phb.look_alikes', 'Look-alikes'),
    folders: () => t('photos.nav_folders', 'Folders'),
    favourites: () => t('phb.favourites', 'Favourites'),
    collections: () => t('phb.collections', 'Collections'),
    search: () => t('phb.search_tab', 'Search'),
  });
  return words[view]?.() || view;
}

const item = (/** @type {string} */ v) =>
  html`<button type="button" class="pa-nav-item" data-view="${v}" title="${label(v)}">${icon(ICONS[v])}<span class="pa-nav-label">${label(v)}</span><span class="pa-nav-count" data-count="${v}"></span></button>`;

/** The sidebar: search, Library, and the Collections under their heading. */
export function navHtml() {
  return html`<form class="pa-search" role="search" data-pa-search>
      <input type="search" class="pa-input" name="q" maxlength="200" placeholder="${t('photos.search', 'Search photos')}"
        data-i18n-aria-label="photos.search" aria-label="${t('photos.search', 'Search photos')}" />
      <button type="button" class="pa-nav-item pa-search-btn" data-pa-search-open data-i18n-title="photos.search" data-i18n-aria-label="photos.search"
        title="${t('photos.search', 'Search photos')}"
        aria-label="${t('photos.search', 'Search photos')}">${icon('search')}</button>
    </form>
    ${item(LIBRARY)}
    <h2 class="pa-nav-h" id="pa-coll-h">${label('collections')}</h2>
    <div class="pa-nav-coll" role="group" aria-labelledby="pa-coll-h">${COLLECTIONS.map(item)}</div>`;
}

/** The tabs at the bottom on a phone: Library · Collections · Search. */
export function tabsHtml() {
  const tab = (/** @type {string} */ id) =>
    html`<button type="button" class="pa-tab" data-pa-tab="${id}">${icon(ICONS[id], 'pa-tab-ic')}<span>${label(id)}</span></button>`;
  return html`<nav class="pa-tabs" data-pa-tabs hidden data-i18n-aria-label="photos.title" aria-label="${t('photos.title', 'Photos')}">
    ${tab(LIBRARY)}${tab('collections')}${tab('search')}
  </nav>`;
}

/** Which tab a view belongs to. */
export const tabOf = (/** @type {string} */ view) =>
  view === LIBRARY ? LIBRARY : view === 'search' ? 'search' : 'collections';

/**
 * The views this person can't use now, so they leave the list: the ones they turned off in Photo
 * settings, People while people grouping is off (administrators keep it: they turn it on there),
 * Albums (the year albums) unless they turned them on, and Things when Kib named nothing.
 * @param {any} prefs @param {any} ov the overview @param {{things?: number|null}} [known] what the app counted
 */
export function hiddenViews(prefs, ov = null, known = {}) {
  const gone = [];
  if (prefs && !prefs.people) gone.push('people');
  else if (ov?.faces && ov.faces.enabled === false && !ov.is_admin) gone.push('people');
  if (prefs && !prefs.map) gone.push('map');
  if (prefs && !prefs.on_this_day && prefs.memories === false) gone.push('memories', 'onthisday');
  if (prefs && !prefs.year_albums) gone.push('albums');
  if (known.things === 0) gone.push('things');
  return gone;
}

/** Puts a count beside each collection that has one (an empty count says nothing). */
export function paintCounts(/** @type {HTMLElement} */ root, /** @type {Record<string, number|undefined>} */ counts) {
  root.querySelectorAll('[data-count]').forEach((el) => {
    const n = counts[/** @type {HTMLElement} */ (el).dataset.count || ''];
    el.textContent = typeof n === 'number' && n > 0 ? formatNumber(n) : '';
  });
}

/** The Collections tab: a tile for each collection the person can use. */
export function tilesHtml(/** @type {string[]} */ shown, /** @type {Record<string, number|undefined>} */ counts) {
  return html`<h2 class="pa-title pa-tiles-h">${label('collections')}</h2>
    <ul class="pa-tiles" role="list">${shown.map(
      (v) => html`<li><button type="button" class="pa-ctile" data-open="${v}">
        ${icon(ICONS[v], 'pa-ctile-ic')}<span class="pa-ctile-name">${label(v)}</span>
        ${typeof counts[v] === 'number' && /** @type {number} */ (counts[v]) > 0 ? html`<span class="pa-ctile-count">${formatNumber(counts[v])}</span>` : ''}
      </button></li>`
    )}</ul>`;
}

/** The layout a window this wide takes: the full sidebar, its icons only, or tabs at the bottom. */
export function layoutFor(/** @type {number} */ width, phone = false) {
  if (phone) return 'tabs';
  if (!width) return 'full'; // not measured (not on screen yet): as on a desktop
  if (width < TABS_BELOW) return 'tabs';
  return width < ICONS_BELOW ? 'icons' : 'full';
}

/** Puts the window in the layout its width asks for; returns it. */
export function fitLayout(/** @type {HTMLElement} */ win) {
  const phone = document.body.classList.contains('phone-shell');
  const how = layoutFor(win.clientWidth || 0, phone);
  win.classList.toggle('pa-is-icons', how === 'icons');
  win.classList.toggle('pa-is-tabs', how === 'tabs');
  const tabs = /** @type {HTMLElement|null} */ (win.querySelector('[data-pa-tabs]'));
  if (tabs) tabs.hidden = how !== 'tabs';
  return how;
}
