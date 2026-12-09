/**
 * App Center's tabs and its Discover page (appui-a). Discover · Installed · Settings are real tabs:
 * each has its own address (#/apps/catalog, #/apps/installed, #/apps/settings) that goes through the
 * router, so Back steps through them. Discover has the search on top, the categories in a list at
 * the side (a row that scrolls sideways on a phone), the bundles, a row per category, and an app's
 * page (#/apps/app/<id>) that Back leaves at the same place in the same list. Choosing a category
 * or typing keeps the keyboard where it is: the list is drawn again, never the search or the chips.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';
import { watchSideScroll } from '../side-scroll.js';
import {
  CATALOG_CATEGORIES,
  appPageUrl,
  catalogCardHtml,
  categoryCounts,
  categoryIcon,
  categoryLabel,
  categoryOf,
  filterCatalog,
  installedIndex,
  isChecked,
} from './catalog-view.js';
import { appPageHtml } from './apps-page.js';
import { installOf } from './app-installs.js';
import { emptyStateHtml } from './empty-state.js';
import '../styles/apps-store-lazy.css'; // the tabs, Discover and the app page (tokens only)

export const TABS = ['discover', 'installed', 'settings'];
/** Each tab's address: the router opens it (router.js), so a link or Back lands on the same tab. */
export const TAB_HASH = { discover: '#/apps/catalog', installed: '#/apps/installed', settings: '#/apps/settings' };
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
let _pageFromList = false; // the open page put itself on the history over the list: Back takes it off
/** @type {{ apps: any[], containers: any[], updates: any, canManage: boolean, asks: any[] }} */
let _data = { apps: [], containers: [], updates: null, canManage: false, asks: [] };
/** @type {Record<string, (...args: any[]) => unknown>} */
let _on = {};

/** The tab bar: three tabs, the chosen one marked (aria-selected) and the only one in the Tab order. */
export function tabsHtml() {
  const tab = (id, label) =>
    html`<button type="button" role="tab" class="aps-tab" id="aps-tab-${id}" data-aps-tab="${id}" aria-controls="aps-${id}" aria-selected="false" tabindex="-1"><span class="aps-tab-label">${label}</span></button>`;
  return html`<div class="aps-tabs" role="tablist" aria-label="${t('apv.title', 'App Center')}" data-i18n-aria-label="apv.title">
    ${tab('discover', t('aps.tab_discover', 'Discover'))}${tab('installed', t('aps.tab_installed', 'Installed'))}${tab('settings', t('aps.tab_settings', 'Settings'))}
  </div>`;
}

/** Discover's frame, drawn once: the search, "Add your own app", the categories and the list. */
export function discoverHtml() {
  return html`<div class="aps-head">
      <label class="aps-search-wrap">
        <svg class="aps-search-ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M20 20l-4-4"></path></svg>
        <input type="search" id="aps-search" class="aps-search" autocomplete="off" placeholder="${t('aps.search', 'Search apps, like “photos” or “recipes”')}" aria-label="${t('apps.search', 'Search apps')}" data-i18n-aria-label="apps.search">
      </label>
      <div class="aps-own" data-aps-manage>
        <button type="button" id="btn-cw-own-app" class="btn-pill-toggle aps-own-btn" aria-describedby="aps-own-note"><span aria-hidden="true">+</span> <span class="aps-own-label">${t('own.title', 'Add your own app')}</span></button>
        <span id="aps-own-note" class="aps-own-note">${t('aps.own_note', 'For an app that is not here: from a Compose file, a link or a docker run line.')}</span>
      </div>
    </div>
    <div class="aps-main" id="aps-main">
      <nav class="aps-cats" id="aps-cats" aria-label="${t('aps.categories', 'Categories')}" data-i18n-aria-label="aps.categories"></nav>
      <div class="aps-body" id="aps-body" data-scrollable="true">
        <p class="aps-checked" id="aps-checked"></p>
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

/** Shows a tab: its panel, the tab marked as chosen and reachable with Tab. Nothing else changes. */
export function showTab(win, tab) {
  if (!win || !TABS.includes(tab)) return false;
  _tab = tab;
  win.dataset.apsTab = tab;
  for (const id of TABS) {
    const btn = win.querySelector(`#aps-tab-${id}`);
    const panel = win.querySelector(`#aps-${id}`);
    const on = id === tab;
    if (btn) {
      btn.setAttribute('aria-selected', String(on));
      btn.tabIndex = on ? 0 : -1;
    }
    if (panel) panel.hidden = !on;
  }
  if (tab === 'discover' && !_pageId) showList(win);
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

/** Sets the window's address for a step inside it. On a desktop it goes on the history and the
 *  router answers it (Back comes back here); on a phone the step is kept for the phone's Back. */
function setAddress(hash, from) {
  if (typeof window === 'undefined' || window.location.hash === hash) return;
  if (phoneBack()) {
    _trail.push(from);
    window.history.replaceState(window.history.state, '', hash);
    return;
  }
  window.location.hash = hash;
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
  window.history.replaceState(
    window.history.state,
    '',
    view.page ? `#/apps/app/${encodeURIComponent(view.page)}` : TAB_HASH[view.tab]
  );
  return true;
}

/** Wires the tab bar: a click or Enter chooses a tab; the arrow keys, Home and End move between tabs. */
export function bindTabs(win) {
  const bar = win && win.querySelector('.aps-tabs');
  if (!bar || bar._apsBound) return;
  bar._apsBound = true;
  bar.addEventListener('click', (e) => {
    const btn = e.target instanceof Element ? e.target.closest('[data-aps-tab]') : null;
    if (btn) goTab(win, /** @type {HTMLElement} */ (btn).dataset.apsTab || 'discover');
  });
  bar.addEventListener('keydown', (e) => {
    const keys = { ArrowRight: 1, ArrowLeft: -1, Home: -99, End: 99 };
    if (!(e.key in keys)) return;
    e.preventDefault();
    const i = TABS.indexOf(_tab);
    const step = keys[e.key];
    const next =
      TABS[Math.abs(step) === 99 ? (step < 0 ? 0 : TABS.length - 1) : (i + step + TABS.length) % TABS.length];
    goTab(win, next);
    /** @type {HTMLElement | null} */ (win.querySelector(`#aps-tab-${next}`))?.focus();
  });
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

/** The category list with counts: drawn again only when the catalog changes, never on a choice. */
export function renderCategories(win) {
  const nav = win && win.querySelector('#aps-cats');
  if (!nav) return;
  const counts = categoryCounts(_data.apps);
  if (_cat !== 'all' && !counts[_cat]) _cat = 'all';
  const item = (id, label, n, icon) =>
    html`<button type="button" class="aps-cat" data-cat="${id}" aria-pressed="${String(id === _cat)}"><span class="aps-cat-ic" aria-hidden="true">${icon}</span><span class="aps-cat-label">${label}</span><span class="aps-cat-count">${n}</span></button>`;
  nav.innerHTML = String(
    html`${item('all', t('catalog.cat_all', 'All apps'), (_data.apps || []).length, '')}${CATALOG_CATEGORIES.filter(
      ([id]) => counts[id]
    ).map(([id]) => item(id, categoryLabel(id), counts[id], categoryIcon(id)))}`
  );
  watchSideScroll(nav); // a phone: the list is a row that scrolls sideways, with the arrow where more is
}

/** Marks the chosen category in the list without drawing it again (the focus stays on it). */
function markCategory(win) {
  for (const btn of win.querySelectorAll('#aps-cats .aps-cat'))
    btn.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (btn).dataset.cat === _cat));
}

/** The line about checks above the list: true of every app shown, or of Kiboto's own ones. */
function checkedLine(win) {
  const line = win.querySelector('#aps-checked');
  if (!line) return;
  const community = (_data.apps || []).some((a) => isChecked(a) === false);
  line.textContent = community
    ? t('aps.checked_some', 'Kiboto checks every app in its own catalog. The others are marked “Not checked”.')
    : t('aps.checked_all', 'Every app here is checked by Kiboto');
}

/** Discover's list: a row per category (6 apps and "See all"), or every app of the chosen category
 *  or search. Only #aps-results is drawn again. */
export function renderResults(win) {
  const box = win && win.querySelector('#aps-results');
  if (!box) return;
  checkedLine(win);
  const bundles = /** @type {HTMLElement | null} */ (win.querySelector('#cw-catalog-bundles-strip'));
  if (bundles && bundles.dataset.hasBundles === '1') bundles.hidden = Boolean(_query || _cat !== 'all');
  const installedOf = installedIndex(_data.containers);
  const card = (app) => catalogCardHtml(app, actionOf(app, installedOf));
  const apps = _data.apps || [];
  if (!_query && _cat === 'all') {
    /** @type {Array<[string, any[]]>} */
    const rows = CATALOG_CATEGORIES.map(
      ([id]) => /** @type {[string, any[]]} */ ([id, apps.filter((a) => categoryOf(a) === id)])
    ).filter(([, list]) => list.length);
    box.innerHTML = String(
      html`${rows.map(
        ([id, list]) => html`<section class="aps-row" aria-labelledby="aps-row-${id}">
          <div class="aps-row-head"><h3 class="aps-row-title" id="aps-row-${id}">${categoryLabel(id)}</h3>
          ${list.length > ROW_APPS ? html`<button type="button" class="aps-see-all" data-cat="${id}">${t('aps.see_all', 'See all {count}', { count: list.length })}</button>` : ''}</div>
          <div class="aps-grid">${list.slice(0, ROW_APPS).map((a) => card(a))}</div>
        </section>`
      )}`
    );
    return;
  }
  const found = filterCatalog(apps, _cat, _query);
  if (!found.length) {
    box.innerHTML = emptyStateHtml({
      title: t('catalog.none_match', 'No apps match'),
      body: t('aps.none_match_desc', 'Check the spelling, or look in another category.'),
      action: { id: 'cw-catalog-clear-filters', label: t('catalog.show_all', 'Show all apps') },
    });
    return;
  }
  const title = _cat !== 'all' ? categoryLabel(_cat) : t('aps.results', 'Search results');
  box.innerHTML = String(
    html`<h3 class="aps-results-title">${title} <span class="aps-results-count">${found.length}</span></h3>
    <div class="aps-grid">${found.map((a) => card(a))}</div>`
  );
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

/** The list again, where it was left: its scroll and the card the person came from. */
function showList(win) {
  const page = /** @type {HTMLElement | null} */ (win.querySelector('#aps-page-wrap'));
  const main = /** @type {HTMLElement | null} */ (win.querySelector('#aps-main'));
  const head = /** @type {HTMLElement | null} */ (win.querySelector('#aps-discover .aps-head'));
  if (!page || !main || page.hidden) return;
  const from = page.querySelector('.aps-page')?.getAttribute('data-app-id') || '';
  page.hidden = true;
  page.replaceChildren();
  main.hidden = false;
  if (head) head.hidden = false;
  renderResults(win); // an install started on the page shows on its card
  const body = win.querySelector('#aps-body');
  if (body) body.scrollTop = _listScroll;
  const link = /** @type {HTMLElement | null} */ (
    from ? win.querySelector(`#aps-results .aps-card-link[data-app-id="${CSS.escape(from)}"]`) : null
  );
  link?.focus({ preventScroll: true });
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
  const back =
    _query || _cat !== 'all'
      ? t('aps.back_to', 'Back to {place}', {
          place: _cat !== 'all' ? categoryLabel(_cat) : t('aps.results', 'Search results'),
        })
      : t('aps.back_discover', 'Back to Discover');
  wrap.innerHTML = String(
    appPageHtml(app, {
      ...state,
      canManage: _data.canManage,
      installed: Boolean(state.box),
      backLabel: back,
      asks: (_data.asks || []).filter((r) => r.app_id === app.id),
    })
  );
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
  const fromList = !_pageId && _tab === 'discover';
  if (!_pageId) _listScroll = win.querySelector('#aps-body')?.scrollTop || 0;
  _pageId = id;
  showTab(win, 'discover');
  refreshPage(win);
  main.hidden = true;
  const head = /** @type {HTMLElement | null} */ (win.querySelector('#aps-discover .aps-head'));
  if (head) head.hidden = true;
  wrap.hidden = false;
  wrap.scrollTop = 0;
  /** @type {HTMLElement | null} */ (wrap.querySelector('#aps-page-title'))?.focus({ preventScroll: true });
  if (push) {
    _pageFromList = fromList && !phoneBack();
    setAddress(`#/apps/app/${encodeURIComponent(id)}`, from);
  }
  return true;
}

/** Leaves the app's page for the list it came from (the Back button on the page). */
export function closeAppPage(win) {
  if (!_pageId) return;
  const page = `#/apps/app/${encodeURIComponent(_pageId)}`;
  const onHistory = _pageFromList && typeof window !== 'undefined' && window.location.hash === page;
  _pageId = '';
  _pageFromList = false;
  showList(win);
  if (onHistory) window.history.back(); // the list's own address, as the browser's Back does
  else if (phoneBack() && _trail.length) _trail.pop();
  if (!onHistory && typeof window !== 'undefined' && window.location.hash === page)
    window.history.replaceState(window.history.state, '', TAB_HASH.discover);
}

/** Discover's list, the page closed (the router's #/apps/catalog: a link, or Back from a page). */
export function showDiscover(win) {
  _pageId = '';
  _pageFromList = false;
  return showTab(win, 'discover');
}

/** Where a click in Discover leads: a category, "See all", a card's page, its button, Back. */
function onDiscoverClick(win, e) {
  const el = e.target instanceof Element ? e.target : null;
  if (!el) return;
  const cat = /** @type {HTMLElement | null} */ (el.closest('.aps-cat'));
  if (cat) return chooseCategory(win, cat.dataset.cat || 'all');
  const all = /** @type {HTMLElement | null} */ (el.closest('.aps-see-all'));
  if (all) {
    chooseCategory(win, all.dataset.cat || 'all');
    /** @type {HTMLElement | null} */ (win.querySelector(`#aps-cats .aps-cat[data-cat="${all.dataset.cat}"]`))?.focus();
    return;
  }
  if (el.closest('#cw-catalog-clear-filters')) {
    _cat = 'all';
    markCategory(win);
    return setSearch(win, '');
  }
  if (el.closest('.aps-back')) return closeAppPage(win);
  const link = /** @type {HTMLElement | null} */ (el.closest('.aps-card-link'));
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
  root.querySelector('#btn-cw-own-app')?.addEventListener('click', () => _on.ownApp?.());
}

/** Forgets the page's choices (tests). */
export function _resetStoreForTesting() {
  _tab = 'installed';
  _cat = 'all';
  _query = '';
  _pageId = '';
  _listScroll = 0;
  _trail = [];
  _pageFromList = false;
  _data = { apps: [], containers: [], updates: null, canManage: false, asks: [] };
  _on = {};
}
