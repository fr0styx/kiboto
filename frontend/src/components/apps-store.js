/**
 * App Center's places and its Discover page (appui-a, laid out as its boards in appcv-a). A sidebar
 * leads to Discover · Installed · Updates, the catalog's categories (with their counts), "Add your
 * own app" and Settings; on a phone App Center has its own bar at the bottom and the categories are a
 * row of chips. Each place has its own address (#/apps/catalog, #/apps/installed, #/apps/updates,
 * #/apps/settings) that goes through the router, so Back steps through them. Discover opens with
 * the Featured card, Start here and a row per category (apps-home.js); an app's page
 * (#/apps/app/<id>) leaves Back at the same place in the same list. Choosing a category or typing
 * keeps the keyboard where it is: the list is drawn again, never the search or the categories.
 */
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { watchSideScroll } from '../side-scroll.js';
import {
  CATALOG_CATEGORIES,
  appPageUrl,
  catalogCardHtml,
  categoryCounts,
  categoryLabel,
  categoryOf,
  fillPills,
  filterCatalog,
  installedIndex,
  isChecked,
  isPick,
  PICKS,
} from './catalog-view.js';
import { catSvg, iconSvg } from './apps-icons.js';
import {
  FEATURED,
  START_HERE,
  categoryRowHtml,
  featuredHtml,
  featuredIndex,
  blurbOf,
  picksOf,
  shortLabel,
  startHereHtml,
} from './apps-home.js';
import { appPageHtml } from './apps-page.js';
import { api } from '../api.js';
import { placeWords } from './apps-settings.js';
import { installOf } from './app-installs.js';
import { emptyStateHtml } from './empty-state.js';
import { mirrorRouteHash } from '../route-hash.js';
import '../styles/apps-store-lazy.css'; // the tabs, Discover and the app page (tokens only)
import { attachFilterChipBar } from '../ui/mobile-primitives.js';

export const TABS = ['discover', 'installed', 'updates', 'settings'];
/** Each place's address: the router opens it (router.js), so a link or Back lands on the same place. */
export const TAB_HASH = {
  discover: '#/apps/catalog',
  installed: '#/apps/installed',
  updates: '#/apps/updates',
  settings: '#/apps/settings',
};
/** Rows per category on Discover's first page; "See all" shows the rest. */
export const ROW_APPS = 6;
const SEARCH_MS = 150;

let _tab = 'installed';
let _cat = 'all';
let _query = '';
let _pageId = '';
let _listScroll = 0;
/** @type {Array<{ tab: string, page: string }>} the steps a phone's Back takes back */
let _trail = [];
let _featured = -1; // the Featured pick the person chose with its dots; -1: the week's
/** @type {{ apps: any[], containers: any[], updates: any, canManage: boolean, asks: any[] }} */
let _data = { apps: [], containers: [], updates: null, canManage: false, asks: [] };
/** @type {Record<string, (...args: any[]) => unknown>} */
let _on = {};

/** One place in the sidebar or the phone's bar: its icon, its name and (Installed, Updates) a count. */
function navHtml(id, label, count = '') {
  return html`<button type="button" class="aps-nav" data-aps-tab="${id}" aria-controls="aps-${id}"><span class="aps-nav-ic">${iconSvg(id)}</span><span class="aps-nav-label">${label}</span>${count}</button>`;
}

/** The sidebar: Discover · Installed · Updates, the categories (Discover) or the person's folders
 *  (Installed), and at the foot "Add your own app" and Settings. Counts are filled in later. */
export function sideHtml() {
  return html`<nav class="aps-side" id="aps-side" aria-label="${t('apv.title', 'Apps')}" data-i18n-aria-label="apv.title">
    <div class="aps-side-places">
      ${navHtml('discover', t('aps.tab_discover', 'Discover'))}
      ${navHtml('installed', t('aps.tab_installed', 'Installed'), html`<span class="aps-nav-n" id="aps-n-installed"></span>`)}
      ${navHtml('updates', t('mgmt.docker_filter_updates', 'Updates'), html`<span class="aps-nav-badge" id="aps-n-updates" hidden></span>`)}
    </div>
    <div class="aps-side-cats">
      <h3 class="aps-side-h" id="aps-cats-h">${t('aps.categories', 'Categories')}</h3>
      <div class="aps-cats" id="aps-cats" role="group" aria-labelledby="aps-cats-h"></div>
    </div>
    <div class="aps-side-folders" id="aps-side-folders">
      <h3 class="aps-side-h" id="aps-folders-h">${t('acv.my_folders', 'My folders')}</h3>
      <div class="aps-folders" id="aps-side-folders-list" role="group" aria-labelledby="aps-folders-h" hidden></div>
    </div>
    <div class="aps-side-foot">
      <button type="button" id="btn-cw-own-app" class="aps-nav aps-own-btn" data-aps-manage title="${t('aps.own_note', 'For an app that is not here: from a Compose file, a link or a docker run line.')}" data-i18n-title="aps.own_note"><span class="aps-nav-ic">${iconSvg('own')}</span><span class="aps-nav-label">${t('own.title', 'Add your own app')}</span></button>
      ${navHtml('settings', t('aps.tab_settings', 'Settings'))}
    </div>
  </nav>`;
}

/** App Center's own bar at the bottom of a phone: Discover · Installed · Updates · Settings. */
export function phoneBarHtml() {
  return html`<nav class="aps-phonebar" id="aps-phonebar" aria-label="${t('apv.title', 'Apps')}" data-i18n-aria-label="apv.title">
    ${navHtml('discover', t('aps.tab_discover', 'Discover'))}
    ${navHtml('installed', t('aps.tab_installed', 'Installed'))}
    ${navHtml('updates', t('mgmt.docker_filter_updates', 'Updates'), html`<span class="aps-nav-badge" data-aps-n-updates hidden></span>`)}
    ${navHtml('settings', t('aps.tab_settings', 'Settings'))}
  </nav>`;
}

/** The search's words: how many apps it looks through, once the catalog is read. */
export function searchWords(count, short = phoneBack()) {
  if (short)
    return count
      ? t('acv.search_short', 'Search {count, plural, one {# app} other {# apps}}', { count })
      : t('apps.search', 'Search apps');
  return count
    ? t('acv.search_n', 'Search {count, plural, one {# app} other {# apps}}, like “photos” or “recipes”', { count })
    : t('aps.search', 'Search apps, like “photos” or “recipes”');
}

/** Discover's frame, drawn once: on a phone its title and "+", the search with the line about
 *  checks beside it, the categories as chips (a phone), and the list. */
export function discoverHtml() {
  return html`<div class="aps-head">
      <div class="aps-ph-title"><h2 class="aps-ph-h">${t('aps.tab_discover', 'Discover')}</h2>
        <button type="button" class="aps-ph-add" data-aps-own data-aps-manage aria-label="${t('own.title', 'Add your own app')}" data-i18n-aria-label="own.title">${iconSvg('plus')}</button></div>
      <label class="aps-search-wrap">
        ${iconSvg('search', 'aps-search-ic')}
        <input type="search" id="aps-search" class="aps-search" autocomplete="off" placeholder="${searchWords(0)}" aria-label="${t('apps.search', 'Search apps')}" data-i18n-aria-label="apps.search">
      </label>
      <p class="aps-checked" id="aps-checked"></p>
    </div>
    <div class="aps-chips" id="aps-chips" role="group" aria-label="${t('aps.categories', 'Categories')}" data-i18n-aria-label="aps.categories"></div>
    <div class="aps-main" id="aps-main">
      <div class="aps-body" id="aps-body" data-scrollable="true">
        <div id="cw-catalog-bundles-strip" class="kb-bundles-strip" hidden></div>
        <div class="aps-results" id="aps-results"><p class="aps-loading">${t('cw.loading_catalog', 'Loading the app catalog…')}</p></div>
      </div>
    </div>
    <div class="aps-page-wrap" id="aps-page-wrap" data-scrollable="true" hidden></div>`;
}

/** The tab shown now. */
export function currentTab() {
  return _tab;
}

/** Shows a place: its panel, and the place marked as the current one in the sidebar and the
 *  phone's bar. Nothing else changes. */
export function showTab(win, tab) {
  if (!win || !TABS.includes(tab)) return false;
  _tab = tab;
  win.dataset.apsTab = tab;
  for (const btn of win.querySelectorAll('[data-aps-tab]')) {
    if (/** @type {HTMLElement} */ (btn).dataset.apsTab === tab) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  }
  for (const id of TABS) {
    const panel = win.querySelector(`#aps-${id}`);
    if (panel) panel.hidden = id !== tab;
  }
  if (tab === 'discover' && !_pageId) showList(win);
  if (document.body.classList.contains('phone-shell')) {
    const pageId = win.id || 'containers-manager-window';
    if (tab === 'settings') {
      /** @type {any} */ (globalThis).kibotoPhoneShell?.setHeader?.({
        pageId,
        title: t('aps.tab_settings', 'Settings'),
        onBack: () => stepBack(win) || goTab(win, 'installed'),
      });
    } else if (!_pageId) {
      /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(pageId);
    }
  }
  return true;
}

/** Whether the phone's own Back is followed by the phone shell (phone-shell.js): there each step
 *  inside the window is kept here and taken back by pageBack, and the address is only replaced. */
function phoneBack() {
  if (typeof window === 'undefined') return false;
  return (
    document.body.classList.contains('phone-shell') ||
    Boolean(window.matchMedia && window.matchMedia('(max-width: 768px)').matches)
  );
}

/** The view shown now, to come back to. */
const viewNow = () => ({ tab: _tab, page: _pageId });

/** Mirrors the window's active view address via replaceState (never pushing zombie history entries). */
function setAddress(hash, from) {
  if (typeof window === 'undefined' || !hash) return;
  if (phoneBack() && window.location.hash !== hash) {
    _trail.push(from);
  }
  mirrorRouteHash('containers', hash);
}

/** A tab chosen by the person: shown at once, and its address set so Back comes back to it. */
export function goTab(win, tab) {
  const from = viewNow();
  if (tab === 'discover') _pageId = '';
  showTab(win, tab);
  setAddress(TAB_HASH[tab], from);
  _on.tab?.(tab);
}

/** The phone's Back inside the window (phone-shell.js pageBack): the step before, if there is one. */
export function stepBack(win) {
  const view = _trail.pop();
  if (!view) return false;
  if (view.page) openAppPage(win, view.page, { push: false });
  else {
    _pageId = '';
    showTab(win, view.tab);
  }
  mirrorRouteHash('containers', view.page ? `#/apps/app/${encodeURIComponent(view.page)}` : TAB_HASH[view.tab]);
  return true;
}

/** Wires the sidebar and the phone's bar: a place, a category (which opens Discover on it), and
 *  "Add your own app". */
export function bindTabs(win) {
  if (!win || win._apsNavBound) return;
  win._apsNavBound = true;
  win.addEventListener('click', (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el || !el.closest('.aps-side, .aps-phonebar')) return;
    const btn = /** @type {HTMLElement | null} */ (el.closest('.aps-nav[data-aps-tab]'));
    if (btn) return goPlace(win, btn.dataset.apsTab || 'discover');
    const cat = /** @type {HTMLElement | null} */ (el.closest('.aps-cat'));
    if (cat) {
      if (_tab !== 'discover' || _pageId) goTab(win, 'discover');
      return chooseCategory(win, cat.dataset.cat || 'all');
    }
    if (el.closest('#btn-cw-own-app')) _on.ownApp?.();
  });
}

/** A place chosen in the sidebar: Discover again from anywhere is its first page. */
function goPlace(win, tab) {
  if (tab === 'discover' && (_cat !== 'all' || _query) && _tab === 'discover' && !_pageId) {
    _cat = 'all';
    markCategory(win);
    return setSearch(win, '');
  }
  goTab(win, tab);
}

/** The counts beside Installed and on Updates (sidebar and phone's bar); an empty Updates has none. */
export function setNavCounts(win, { installed = null, updates = 0 } = {}) {
  const n = win && win.querySelector('#aps-n-installed');
  if (n) n.textContent = installed == null ? '' : String(installed);
  for (const badge of win ? win.querySelectorAll('#aps-n-updates, [data-aps-n-updates]') : []) {
    badge.textContent = updates ? String(updates) : '';
    /** @type {HTMLElement} */ (badge).hidden = !updates;
  }
  for (const btn of win ? win.querySelectorAll('[data-aps-tab="updates"]') : [])
    btn.setAttribute(
      'aria-label',
      updates ? t('acv.updates_n', 'Updates: {count}', { count: updates }) : t('mgmt.docker_filter_updates', 'Updates')
    );
  KibotoEventBus.emit?.('apps:updates-count', Number(updates) || 0);
}

/** The catalog and what is installed, for the cards; `canManage`: the person may install. */
export function setStoreData(data) {
  _data = { ..._data, ...data };
}

/** What the page's buttons do (containers-manager.js gives them): install, update, showInstalled,
 *  remove, ownApp, tab. */
export function setStoreHandlers(on) {
  _on = { ..._on, ...on };
}

/** The update check's answer for an installed container. */
function updateOf(box) {
  const map = (_data.updates && _data.updates.containers) || {};
  return map[box.name] || map[box.id] || null;
}

/** What one app is to this machine, for its button: an install under way, an update, Open, Install. */
export function actionOf(app, installedOf = installedIndex(_data.containers)) {
  const job = installOf(app.id);
  if (job && !job.done) return { action: 'installing', pct: job.percent, box: null };
  const box = installedOf(app);
  if (box) {
    if (_data.canManage && updateOf(box)?.has_update) return { action: 'update', box };
    const openUrl = appPageUrl(box);
    return { action: openUrl ? 'open' : 'show', openUrl, box };
  }
  return { action: _data.canManage ? 'install' : '', box: null };
}

/** The categories with their counts, in the sidebar and as a phone's chips ("For you" first): drawn
 *  again only when the catalog changes, never on a choice. */
export function renderCategories(win) {
  const nav = win && win.querySelector('#aps-cats');
  const chips = win && win.querySelector('#aps-chips');
  if (chips && !chips.dataset.mpChips) {
    chips.dataset.mpChips = '1';
    attachFilterChipBar(/** @type {HTMLElement} */ (chips));
  }
  const phoneBar = win && win.querySelector('#aps-phonebar');
  if (phoneBar && !phoneBar.dataset.mpChips) {
    phoneBar.dataset.mpChips = '1';
    attachFilterChipBar(/** @type {HTMLElement} */ (phoneBar));
  }
  if (!nav && !chips) return;
  const counts = categoryCounts(_data.apps);
  counts[PICKS] = (_data.apps || []).filter(isPick).length; // "Kiboto picks" (mkt-p), once its source is on
  if (_cat !== 'all' && _cat !== '*' && !counts[_cat]) _cat = 'all';
  const cats = [...CATALOG_CATEGORIES, [PICKS]].filter(([id]) => counts[id]);
  const item = (id, n) =>
    html`<button type="button" class="aps-cat" data-cat="${id}" aria-pressed="${String(id === _cat)}"><span class="aps-cat-ic">${catSvg(id)}</span><span class="aps-cat-label">${shortLabel(id)}</span><span class="aps-cat-count">${n}</span></button>`;
  if (nav) nav.innerHTML = String(html`${cats.map(([id]) => item(id, counts[id]))}`);
  const chip = (id, label) =>
    html`<button type="button" class="aps-chip" data-cat="${id}" aria-pressed="${String(id === _cat)}">${label}</button>`;
  if (chips) {
    chips.innerHTML = String(
      html`${chip('all', t('acv.for_you', 'For you'))}${cats.map(([id]) => chip(id, shortLabel(id)))}`
    );
    watchSideScroll(chips); // a phone: the chips scroll sideways, with the arrow where more is
  }
  const search = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-search'));
  if (search) search.placeholder = searchWords((_data.apps || []).length);
}

/** Marks the chosen category in the list without drawing it again (the focus stays on it). */
function markCategory(win) {
  for (const btn of win.querySelectorAll('#aps-cats .aps-cat, #aps-chips .aps-chip'))
    btn.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (btn).dataset.cat === _cat));
}

/** The line about checks beside the search: true of every app shown, or of Kiboto's own ones. */
function checkedLine(win) {
  const line = win.querySelector('#aps-checked');
  if (!line) return;
  const community = (_data.apps || []).some((a) => isChecked(a) === false);
  const picks = !community && (_data.apps || []).some(isPick); // reviewed by hand, not tried like its own
  line.innerHTML = String(
    html`${iconSvg('shield', 'aps-checked-ic')}<span>${
      community
        ? t('aps.checked_some', 'Kiboto checks every app in its own catalog. The others are marked “Not checked”.')
        : picks
          ? t('kpk.checked_line', 'Kiboto checks every app in its own catalog and reviewed each Kiboto pick by hand.')
          : t('aps.checked_all', 'Every app here is checked by Kiboto')
    }</span>`
  );
}

/** The first page: Featured, Start here, then a row per category. */
function homeHtml(apps, card, act) {
  const picks = picksOf(FEATURED, apps);
  /** @type {Array<[string, any[]]>} */
  const rows = CATALOG_CATEGORIES.map(
    ([id]) => /** @type {[string, any[]]} */ ([id, apps.filter((a) => categoryOf(a) === id)])
  ).filter(([, list]) => list.length);
  return html`${featuredHtml(picks, featuredIndex(picks.length, _featured), act)}${startHereHtml(picksOf(START_HERE, apps), act)}<div class="aps-bundles-slot" id="aps-bundles-slot"></div>${rows.map(
    ([id, list]) => categoryRowHtml(id, list, ROW_APPS, card, act)
  )}`;
}

/** Discover's list: the first page, or every app of the chosen category or search ("*": every app).
 *  Only #aps-results is drawn again. */
export function renderResults(win) {
  const box = win && win.querySelector('#aps-results');
  if (!box) return;
  checkedLine(win);
  const bundles = /** @type {HTMLElement | null} */ (win.querySelector('#cw-catalog-bundles-strip'));
  if (bundles && bundles.dataset.hasBundles === '1') bundles.hidden = Boolean(_query || _cat !== 'all');
  const installedOf = installedIndex(_data.containers);
  const act = (app) => actionOf(app, installedOf);
  const card = (app) => catalogCardHtml(app, act(app));
  const apps = _data.apps || [];
  if (!_query && _cat === 'all') {
    if (bundles && box.contains(bundles)) box.before(bundles); // kept: drawing the list again would drop it
    box.innerHTML = String(homeHtml(apps, card, act));
    fillPills(box);
    if (bundles) box.querySelector('#aps-bundles-slot')?.append(bundles); // the starter packs after Start here
    return;
  }
  if (bundles && box.contains(bundles)) box.before(bundles);
  // Start here and Featured can describe the same app in different words. Include both.
  const blurbs = new Map();
  if (_query) {
    for (const [id, key, fallback] of [...START_HERE, ...FEATURED]) {
      blurbs.set(id, [blurbs.get(id), t(key, fallback)].join(' '));
    }
  }
  const found = filterCatalog(apps, _cat === '*' ? 'all' : _cat, _query, blurbs);
  if (!found.length) {
    box.innerHTML = emptyStateHtml({
      title: t('catalog.none_match', 'No apps match'),
      body: t('aps.none_match_desc', 'Check the spelling, or look in another category.'),
      action: { id: 'cw-catalog-clear-filters', label: t('catalog.show_all', 'Show all apps') },
    });
    return;
  }
  const title =
    _cat === '*'
      ? t('catalog.cat_all', 'All apps')
      : _cat !== 'all'
        ? categoryLabel(_cat)
        : t('aps.results', 'Search results');
  box.innerHTML = String(
    html`<h3 class="aps-results-title" tabindex="-1">${title} <span class="aps-results-count">${found.length}</span></h3>
    <div class="aps-grid">${found.map((a) => card(a))}</div>`
  );
  fillPills(box);
}

/** Chooses a category: the list's mark moves and the apps are drawn again; the focus stays put. */
export function chooseCategory(win, cat) {
  _cat = cat || 'all';
  markCategory(win);
  renderResults(win);
  const body = win.querySelector('#aps-body');
  if (body) body.scrollTop = 0;
}

/** Sets the search (a link that opens the catalog with words typed in). */
export function setSearch(win, query) {
  _query = String(query || '')
    .trim()
    .toLowerCase();
  const input = /** @type {HTMLInputElement | null} */ (win && win.querySelector('#aps-search'));
  if (input && input.value !== String(query || '')) input.value = String(query || '');
  renderResults(win);
}

/** The search and the chips above the list: shown with the list, not over an app's page. */
function listChrome(win, on) {
  for (const el of win.querySelectorAll('#aps-discover .aps-head, #aps-discover .aps-chips'))
    /** @type {HTMLElement} */ (el).hidden = !on;
}

/** The list again, where it was left: its scroll and the card the person came from. */
function showList(win) {
  const page = /** @type {HTMLElement | null} */ (win.querySelector('#aps-page-wrap'));
  const main = /** @type {HTMLElement | null} */ (win.querySelector('#aps-main'));
  if (!page || !main || page.hidden) return;
  const from = page.querySelector('.aps-page')?.getAttribute('data-app-id') || '';
  page.hidden = true;
  page.replaceChildren();
  main.hidden = false;
  listChrome(win, true);
  renderResults(win); // an install started on the page shows on its card
  const body = win.querySelector('#aps-body');
  if (body) body.scrollTop = _listScroll;
  const link = /** @type {HTMLElement | null} */ (
    from ? win.querySelector(`#aps-results .aps-card-link[data-app-id="${CSS.escape(from)}"]`) : null
  );
  link?.focus({ preventScroll: true });
}

/** The installed app that already answers on this app's port here, by name ('' when it is free). */
export function portUserOf(app, self = null) {
  const port = Number(app && app.default_port) || 0;
  if (!port) return '';
  const user = (_data.containers || []).find(
    (c) => c !== self && (c.ports || []).some((p) => Number(p && (p.public_port ?? p.PublicPort)) === port)
  );
  return user ? String(user.name || '') : '';
}

/** The app's page open now, or ''. */
export function openPageId() {
  return _pageId;
}

/** Draws the open app page again (an install moved on, the list of apps changed). */
export function refreshPage(win) {
  if (!_pageId) return;
  const wrap = win && win.querySelector('#aps-page-wrap');
  const app = (_data.apps || []).find((a) => a.id === _pageId);
  if (!wrap || !app) return;
  const state = actionOf(app);
  const place = _query && _cat === 'all' ? t('aps.results', 'Search results') : '';
  const backName =
    place ||
    (_cat === '*'
      ? t('catalog.cat_all', 'All apps')
      : _cat !== 'all'
        ? shortLabel(_cat)
        : t('aps.tab_discover', 'Discover'));
  const back = t('aps.back_to', 'Back to {place}', {
    place:
      place ||
      (_cat === '*'
        ? t('catalog.cat_all', 'All apps')
        : _cat !== 'all'
          ? categoryLabel(_cat)
          : t('aps.tab_discover', 'Discover')),
  });
  wrap.innerHTML = String(
    appPageHtml(app, {
      ...state,
      canManage: _data.canManage,
      installed: Boolean(state.box),
      backLabel: back,
      backName,
      blurb: blurbOf(app.id),
      portUser: portUserOf(app, state.box),
      catCount: (_data.apps || []).filter((a) => categoryOf(a) === categoryOf(app)).length,
      asks: (_data.asks || []).filter((r) => r.app_id === app.id),
      dataPlace: _place,
      gpu: _gpu,
    })
  );
}

let _place = null; // where a new app keeps its data ({name, where}), read once for the app pages
let _gpu = false; // this NAS has a graphics chip apps can use

/** Reads where a new app keeps its data and whether this NAS has a graphics chip apps can use (App
 *  Center's Settings) once, then draws the page again. */
function readPlace(win) {
  if (_place) return;
  api
    .get('/api/docker/app-center/settings', { ttlMs: 60000 })
    .then((s) => {
      const folder = s?.new_data_folder || s?.data_folder;
      if (!folder) return;
      const words = placeWords(folder);
      _place = { name: s.new_data_name || words.name, where: words.where };
      _gpu = s.gpu === true;
      refreshPage(win);
    })
    .catch(() => {}); // someone who may not read it: the page keeps its general line
}

/**
 * Opens an app's page in Discover (its address is #/apps/app/<id>). The list keeps its scroll for Back.
 * @returns {boolean} false when the catalog has no such app (yet)
 */
export function openAppPage(win, id, { push = true } = {}) {
  const app = (_data.apps || []).find((a) => a.id === id);
  const wrap = /** @type {HTMLElement | null} */ (win && win.querySelector('#aps-page-wrap'));
  const main = /** @type {HTMLElement | null} */ (win && win.querySelector('#aps-main'));
  if (!app || !wrap || !main) return false;
  const from = viewNow();
  if (!_pageId) _listScroll = win.querySelector('#aps-body')?.scrollTop || 0;
  _pageId = id;
  showTab(win, 'discover');
  refreshPage(win);
  readPlace(win);
  main.hidden = true;
  listChrome(win, false);
  wrap.hidden = false;
  wrap.scrollTop = 0;
  if (document.body.classList.contains('phone-shell')) {
    /** @type {any} */ (globalThis).kibotoPhoneShell?.setHeader?.({
      pageId: win.id || 'containers-manager-window',
      title: app.name || app.id || '',
      onBack: () => closeAppPage(win),
    });
  }
  /** @type {HTMLElement | null} */ (wrap.querySelector('#aps-page-title'))?.focus({ preventScroll: true });
  if (push) {
    setAddress(`#/apps/app/${encodeURIComponent(id)}`, from);
  }
  return true;
}

/** Leaves the app's page for the list it came from (the Back button on the page). */
export function closeAppPage(win) {
  if (!_pageId) return;
  const page = `#/apps/app/${encodeURIComponent(_pageId)}`;
  _pageId = '';
  showList(win);
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(win?.id || 'containers-manager-window');
  if (phoneBack() && _trail.length) _trail.pop();
  if (typeof window !== 'undefined' && window.location.hash === page) mirrorRouteHash('containers', TAB_HASH.discover);
}

/** Discover's list, the page closed (the router's #/apps/catalog: a link, or Back from a page). */
export function showDiscover(win) {
  _pageId = '';
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(win?.id || 'containers-manager-window');
  return showTab(win, 'discover');
}

/** Where a click in Discover leads: a category, "See all", a card's page, its button, Back. */
function onDiscoverClick(win, e) {
  const el = e.target instanceof Element ? e.target : null;
  if (!el) return;
  const all = /** @type {HTMLElement | null} */ (el.closest('.aps-see-all'));
  if (all) {
    chooseCategory(win, all.dataset.cat || 'all');
    // The original button is gone. Phones hide the sidebar and Start here has no category.
    // Focusing the heading reads its label and result count without adding a tab stop.
    const category = phoneBack() ? null : win.querySelector('#aps-cats .aps-cat[aria-pressed="true"]');
    const target = category || win.querySelector('#aps-results .aps-results-title, #cw-catalog-clear-filters');
    /** @type {HTMLElement | null} */ (target)?.focus();
    return;
  }
  const chip = /** @type {HTMLElement | null} */ (el.closest('.aps-chip'));
  if (chip) return chooseCategory(win, chip.dataset.cat || 'all');
  const dot = /** @type {HTMLElement | null} */ (el.closest('.aps-ft-dot'));
  if (dot) {
    _featured = Number(dot.dataset.ft) || 0;
    renderResults(win);
    /** @type {HTMLElement | null} */ (win.querySelector(`.aps-ft-dot[data-ft="${_featured}"]`))?.focus();
    return;
  }
  if (el.closest('[data-aps-own]')) return _on.ownApp?.();
  if (el.closest('#cw-catalog-clear-filters')) {
    _cat = 'all';
    markCategory(win);
    return setSearch(win, '');
  }
  if (el.closest('.aps-back')) return closeAppPage(win);
  const link = /** @type {HTMLElement | null} */ (el.closest('.aps-card-link, .aps-ft-more'));
  if (link) {
    e.preventDefault();
    return openAppPage(win, link.dataset.appId || '');
  }
  const btn = /** @type {HTMLElement | null} */ (el.closest('button[data-appid]'));
  if (!btn) return;
  const id = btn.dataset.appid || '';
  const app = (_data.apps || []).find((a) => a.id === id) || { id };
  if (btn.classList.contains('catalog-remove-link')) return _on.remove?.(id, btn);
  const { box } = actionOf(app);
  if (btn.classList.contains('aps-act-update') && box) return _on.update?.(box, btn);
  if (btn.classList.contains('aps-act-show') && box) return _on.showInstalled?.(box);
  if (btn.matches('.btn-deploy-app, .aps-act-installing')) return _on.install?.(id);
}

/** Wires Discover once: the search (drawn after a pause in typing), the categories, the cards. */
export function bindDiscover(win) {
  const root = win && win.querySelector('#aps-discover');
  if (!root || root._apsBound) return;
  root._apsBound = true;
  root.addEventListener('click', (e) => onDiscoverClick(win, e));
  const input = /** @type {HTMLInputElement | null} */ (root.querySelector('#aps-search'));
  let timer = null;
  input?.addEventListener('input', () => {
    _query = (input.value || '').trim().toLowerCase();
    clearTimeout(timer);
    timer = setTimeout(() => renderResults(win), SEARCH_MS);
  });
}

/** Forgets the page's choices (tests). */
export function _resetStoreForTesting() {
  _tab = 'installed';
  _cat = 'all';
  _query = '';
  _pageId = '';
  _listScroll = 0;
  _trail = [];
  _featured = -1;
  _data = { apps: [], containers: [], updates: null, canManage: false, asks: [] };
  _on = {};
  _place = null;
  _gpu = false;
}
