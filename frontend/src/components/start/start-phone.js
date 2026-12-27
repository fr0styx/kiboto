/**
 * The phone's All apps tab (the Start menu on a phone, loaded by start-button.js): the same
 * entries Start shows that person on a desktop, as a page of rows under the launcher's tabs. Kiboto's
 * own apps they may open, the household's apps and the virtual machines (start-sources.js), Pinned on
 * top, then A–Z (the default) or in groups (the same stored choice as on the desktop), and a search
 * field that is never focused by itself (the keyboard would cover the list).
 *
 * Every row has a ⋯ button beside it, not inside it (Open, Pin or Unpin, Hide from my Start, and for
 * administrators Show in or Hide from everyone's Start); a long press is a shortcut to the same menu,
 * with its own timer because iOS never sends contextmenu. Each letter heading opens a picker of the
 * letters present, bucketed per language (Chinese by the pinyin initial). A person who can open few
 * entries (guests, most children) gets one list without sections.
 *
 * Loaded on the first tap of the tab; the registry and the gates come from start-button.js, as for
 * the desktop panel. Hiding here is presentation only: every app and page checks rights itself.
 */
import { getLanguage, t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { html } from '../../html.js';
import { showActionToast } from '../../toast.js';
import { openAppMenu } from '../app-menu.js';
import {
  compactFor,
  HIDDEN_STORE,
  PINS_STORE,
  RECENT_STORE,
  VIEW_STORE,
  clearRecent,
  closedAliasItems,
  isPinned,
  movePin,
  pinsFor,
  readRecent,
  readView,
  search,
  setPinned,
  setRecentOn,
  viewItems,
  visibleApps,
  writeView,
  englishName,
  absentItems,
} from './start-model.js';
import { attachTouchScrubRail } from '../../ui/mobile-primitives.js';
import { householdSource, lxcSource, nameHtml, resetSources, vmSource } from './start-sources.js';
import '../../styles/start-lazy.css';
import '../../styles/start-phone-lazy.css';

const LONG_PRESS_MS = 500;
/** @type {{items: (a: any) => any[], refresh: (a: any) => Promise<boolean>}[]} */
const SOURCES = [householdSource, vmSource, lxcSource];

/* ---------- letters: an index per language, without ICU's AlphabeticIndex ---------- */

export const OTHER = '#';
const LATIN = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
/** Letters a language indexes on their own, after their base letter (CLDR index characters). */
const EXTRA_LETTERS = {
  es: ['Ñ'],
  sv: ['Å', 'Ä', 'Ö'],
  fi: ['Å', 'Ä', 'Ö'],
  da: ['Æ', 'Ø', 'Å'],
  nb: ['Æ', 'Ø', 'Å'],
};
/** Letters without a decomposition, to the Latin letter they are filed under elsewhere. */
const BARE = { Ø: 'O', Æ: 'A', Œ: 'O', Đ: 'D', Ł: 'L', Þ: 'T', ẞ: 'S' };
/**
 * Chinese (pinyin order): the first character of each initial; a name goes under the last one that
 * sorts at or before it. Mandarin has no syllables starting with I, U or V.
 */
const PINYIN = [
  ['阿', 'A'],
  ['八', 'B'],
  ['嚓', 'C'],
  ['咑', 'D'],
  ['妸', 'E'],
  ['发', 'F'],
  ['旮', 'G'],
  ['哈', 'H'],
  ['丌', 'J'],
  ['咔', 'K'],
  ['垃', 'L'],
  ['妈', 'M'],
  ['拏', 'N'],
  ['噢', 'O'],
  ['妑', 'P'],
  ['七', 'Q'],
  ['冄', 'R'],
  ['仨', 'S'],
  ['他', 'T'],
  ['屲', 'W'],
  ['夕', 'X'],
  ['丫', 'Y'],
  ['帀', 'Z'],
];

const _collators = new Map();
/** One collator per language, made once. */
function collator(locale) {
  const key = locale || '';
  if (!_collators.has(key))
    _collators.set(key, new Intl.Collator(locale || undefined, { numeric: true, sensitivity: 'base' }));
  return _collators.get(key);
}
const langOf = (locale) =>
  String(locale || '')
    .toLowerCase()
    .split(/[-_]/)[0];

/** The letters of a language's index, '#' (digits, symbols, other scripts) first. */
export function letters(locale) {
  const extra = EXTRA_LETTERS[/** @type {keyof typeof EXTRA_LETTERS} */ (langOf(locale))] || [];
  return [OTHER, ...[...LATIN, ...extra].sort(collator(locale).compare)];
}

function pinyinLetter(ch) {
  const c = collator('zh');
  let out = OTHER;
  for (const [first, letter] of PINYIN) {
    if (c.compare(first, ch) > 0) break;
    out = letter;
  }
  return out;
}

/**
 * The letter a name is filed under in this language: its first letter without accents (German Ä
 * under A), a letter of the language's own (Spanish Ñ, Swedish Ä after Z), a Chinese name by its
 * pinyin initial (设置 under S, beside Latin names starting with S), else '#'.
 * @param {string} name
 * @param {string} [locale]
 */
export function letterOf(name, locale) {
  const ch = (String(name || '').match(/[\p{L}\p{N}]/u) || [''])[0];
  if (!ch || /\p{N}/u.test(ch)) return OTHER;
  if (/\p{Script=Han}/u.test(ch)) return langOf(locale) === 'zh' ? pinyinLetter(ch) : OTHER;
  if (!/\p{Script=Latin}/u.test(ch)) return OTHER;
  const up = ch.normalize('NFC').toUpperCase();
  const extra = EXTRA_LETTERS[/** @type {keyof typeof EXTRA_LETTERS} */ (langOf(locale))] || [];
  const own = extra.find((x) => collator(locale).compare(x, up) === 0);
  if (own) return own;
  const bare = up.normalize('NFKD').replace(/\p{M}/gu, '')[0];
  const letter = BARE[/** @type {keyof typeof BARE} */ (bare)] || bare;
  return LATIN.includes(letter) ? letter : OTHER;
}

/**
 * The entries by letter, in the language's index order; each letter's names in its collation order.
 * @template {{name: string}} T
 * @param {T[]} items
 * @param {string} [locale]
 * @returns {[string, T[]][]}
 */
export function byLetter(items, locale) {
  const order = letters(locale);
  const c = collator(locale);
  /** @type {Map<string, T[]>} */
  const out = new Map();
  for (const item of items) {
    const l = letterOf(item.name, locale);
    if (!out.has(l)) out.set(l, []);
    out.get(l)?.push(item);
  }
  return [...out.entries()]
    .sort(([a], [b]) => order.indexOf(a) - order.indexOf(b))
    .map(([l, list]) => [l, list.sort((x, y) => c.compare(x.name, y.name))]);
}

/* ---------- state ---------- */

/** @type {any} */
let _ctx = null;
/** @type {HTMLElement | null} */
let _page = null;
/** @type {any[]} */
let _items = [];
/** Pinned tiles of old entries whose new home this person cannot open (Pinned only, never search). @type {any[]} */
let _closed = [];
let _query = '';
let _composing = false;
let _userId = null;
let _statusTimer = 0;
let _swallowClick = false;
let _touching = false;
let _pending = false;
/** @type {{box: HTMLElement, from: HTMLElement | null} | null} */
let _picker = null;
/** @type {(() => void) | null} */
let _cancelPress = null;
let _pressTop = 0; // where the list was scrolled to when the press began
let _filter = 'all'; // all | pinned | builtin | installed | vms
let _updateCount = 0;
/** @type {(() => void) | null} */
let _stopScrubRail = null;

const $ = (sel) => /** @type {HTMLElement | null} */ (_page?.querySelector(sel) || null);
const listed = () => _items.filter((i) => i.listed !== false);
/** The keys Pinned may show: the listed entries and the views inside apps (found by search, kept once pinned). */
const pinnable = () =>
  new Set([..._items.filter((i) => i.listed !== false || i.kind === 'view'), ..._closed].map((i) => i.key));
const itemByKey = (key) => _items.find((i) => i.key === key) || _closed.find((i) => i.key === key) || null;
const announce = (text) => /** @type {any} */ (window).announceA11y?.(text);

/** Everything this person may open from Start, as entries of one shape (start-panel.js's own). */
function collect(user) {
  const gate = {
    user,
    canOpen: _ctx.canOpen,
    hasScope: _ctx.hasScope,
    hasLcd: _ctx.hasLcd,
  };
  const own = visibleApps(_ctx.apps, gate).map((e) => ({
    key: e.id,
    kind: 'app',
    name: e.title(),
    keys: e.keywords || [],
    alt: englishName(e),
    icon: e.icon,
    group: e.group,
    entry: e,
    open: () => _ctx.open(e.id),
  }));
  const views = viewItems(_ctx.views, _ctx.apps, gate, _ctx.open); // found by search only
  // the Front screen app on a machine with no front display: search says so (setui-c)
  const absent = absentItems(_ctx.apps, gate, (text) => _ctx.toast?.(text, 'info'));
  return own.concat(views, absent, ...SOURCES.map((src) => src.items({ user, ctx: _ctx }) || []));
}

/* ---------- drawing ---------- */

function iconHtml(item) {
  if (item.iconHtml) return item.iconHtml(); // a household app's logo over its letter
  return html`<span class="kb-start-ico" aria-hidden="true"><svg class="ic"><use href="${item.icon}" /></svg></span>`;
}

/** A row's second line: a household app's state, or the app a view opens in. */
function extraHtml(item) {
  if (item.extraHtml) return item.extraHtml();
  return item.kind === 'view' ? html`<span class="kb-start-line">${item.sub}</span>` : '';
}

function rowHtml(item) {
  const label = item.label ? item.label() : item.name;
  return html`<li class="phone-all-row">
    <button type="button" class="phone-all-open" data-key="${item.key}" aria-label="${label}">
      ${iconHtml(item)}<span class="phone-all-text">${nameHtml(item)}${extraHtml(item)}</span>
    </button>
    <button type="button" class="phone-all-more" data-more="${item.key}" aria-haspopup="dialog" aria-label="${t('stm.ph_more', 'More for {name}', { name: item.name })}">
      <span aria-hidden="true">⋯</span>
    </button>
  </li>`;
}

function listHtml(items, label, nav = '') {
  return html`<ul role="list" class="phone-all-list" aria-label="${label}" data-nav="${nav}">
    ${items.map(rowHtml)}
  </ul>`;
}

function groupName(g) {
  const names = {
    files: () => t('stm.grp_files', 'Files & media'),
    installed: () => t('stm.grp_installed', 'Installed apps'),
    vms: () => t('stm.grp_vms', 'Machines'),
    tools: () => t('stm.grp_tools', 'Tools'),
    storage: () => t('stm.grp_storage', 'Storage & backup'),
    system: () => t('stm.grp_system', 'System'),
  };
  return (names[/** @type {keyof typeof names} */ (g)] || (() => g))();
}

function azHtml(items) {
  return byLetter(items, getLanguage()).map(
    ([letter, list]) => html`<h3 class="phone-all-letter phone-all-h3">
        <button type="button" class="phone-all-lbtn" data-letter="${letter}" aria-haspopup="dialog" aria-label="${t('stm.ph_letter', '{letter}: go to another letter', { letter })}">${letter}</button>
      </h3>
      ${listHtml(list, letter)}`
  );
}

function groupsHtml(items) {
  return _ctx.groups.map((/** @type {string} */ g) => {
    const inGroup = items.filter((i) => i.group === g);
    if (!inGroup.length) return ''; // an empty group is not shown
    return html`<h3 class="phone-all-h3">${groupName(g)}</h3>${listHtml(inGroup, groupName(g))}`;
  });
}

/** How many apps are not listed, and that search still finds them (a view inside an app is no app). */
function hiddenNote() {
  const count = _items.filter((i) => i.listed === false && i.kind !== 'view').length;
  if (!count) return '';
  return html`<p class="phone-all-hint">
    ${t('stm.hid_note', '{count, plural, one {# app is hidden from Start. Search finds it.} other {# apps are hidden from Start. Search finds them.}}', { count })}
  </p>`;
}

function canOpenDiscover(user) {
  if (!user || !_ctx?.canOpen) return false;
  return Boolean(_ctx.canOpen('apps/catalog', user));
}

function segHtml(user) {
  if (!canOpenDiscover(user)) return '';
  const domBadge = Number(document.querySelector('[data-aps-n-updates], #aps-n-updates')?.textContent || 0) || 0;
  const count = Math.max(_updateCount, domBadge);
  return html`<div class="phone-all-seg" role="tablist" aria-label="${t('apv.title', 'Apps')}">
    <button type="button" class="phone-all-seg-btn is-active" role="tab" aria-selected="true" data-phone-apps-seg="my">${t('phone.apps_my', 'My apps')}</button>
    <button type="button" class="phone-all-seg-btn" role="tab" aria-selected="false" data-phone-apps-seg="discover">${t('aps.tab_discover', 'Discover')}${count > 0 ? html`<span class="phone-all-seg-badge">${count > 99 ? '99+' : count}</span>` : ''}</button>
  </div>`;
}

function filteredItems(user, items) {
  if (_filter === 'pinned') return pinsFor(user.role_id, pinnable()).map(itemByKey).filter(Boolean);
  if (_filter === 'builtin') return items.filter((i) => i.kind === 'app');
  if (_filter === 'installed') return items.filter((i) => i.kind === 'household');
  if (_filter === 'vms') return items.filter((i) => i.kind === 'vm' || i.kind === 'lxc');
  return items;
}

function filterChipsHtml(items) {
  const hasInstalled = items.some((i) => i.kind === 'household');
  const hasVms = items.some((i) => i.kind === 'vm' || i.kind === 'lxc');
  const chips = [
    ['all', t('phone.apps_filter_all', 'All')],
    ['pinned', t('stm.pinned', 'Pinned')],
    ['builtin', t('phone.apps_filter_builtin', 'Built-in')],
  ];
  if (hasInstalled) chips.push(['installed', t('aps.tab_installed', 'Installed')]);
  if (hasVms) chips.push(['vms', t('stm.grp_vms', 'Machines')]);
  return html`<div class="phone-all-chips" role="toolbar" aria-label="${t('space.show', 'Show')}">
    ${chips.map(
      ([id, label]) =>
        html`<button type="button" class="phone-all-chip" data-phone-apps-filter="${id}" aria-pressed="${_filter === id ? 'true' : 'false'}">${label}</button>`
    )}
  </div>`;
}

function homeHtml(user, items) {
  const loc = getLanguage();
  if (compactFor(user.role_id)) {
    // guests, children and administrator roles (compactFor): one list, A–Z, no sections
    const az = [...items].sort((a, b) => collator(loc).compare(a.name, b.name));
    return html`${listHtml(az, t('stm.all', 'All apps'))}${hiddenNote()}`;
  }
  const shown = filteredItems(user, items);
  if (_filter === 'pinned') {
    const pinnedLabel = t('stm.pinned', 'Pinned');
    return html`${filterChipsHtml(items)}
      <h3 class="phone-all-h3">${pinnedLabel}</h3>
      ${shown.length ? listHtml(shown, pinnedLabel, 'pinned') : html`<p class="phone-all-hint">${t('stm.ph_pinned_none', 'Pin apps here with the ⋯ button next to an app.')}</p>`}${hiddenNote()}`;
  }
  const body =
    _filter !== 'all'
      ? shown.length
        ? listHtml(
            [...shown].sort((a, b) => collator(loc).compare(a.name, b.name)),
            t('stm.all', 'All apps')
          )
        : html`<p class="phone-all-hint">${t('stm.ph_none', 'No apps match. Try other words.')}</p>`
      : readView() === 'groups'
        ? groupsHtml(items)
        : azHtml(items);
  return html`${filterChipsHtml(items)}
    ${_filter === 'all' ? recentHtml(items) : ''}
    ${body}${hiddenNote()}${_filter === 'all' ? recentSwitchHtml() : ''}`;
}

/** Recent (stage 6a), as on the desktop: only after the person turned it on; none, nothing. */
function recentHtml(items) {
  const rec = readRecent();
  const byKey = new Map(items.map((i) => [i.key, i]));
  const shown = rec.on ? rec.apps.map((k) => byKey.get(k)).filter(Boolean) : [];
  if (!shown.length) return '';
  const label = t('stm.recent', 'Recent');
  return html`<div class="phone-all-rhead">
      <h3 class="phone-all-h3" id="phone-all-recent-h">${label}</h3>
      <button type="button" class="btn-pill-toggle phone-all-rclear" aria-describedby="phone-all-recent-h">${t('stm.rec_clear', 'Clear')}</button>
    </div>
    ${listHtml(shown, label, 'recent')}`;
}

/** The person's switch for Recent, off until they turn it on. */
function recentSwitchHtml() {
  const on = readRecent().on;
  return html`<label class="phone-all-opt">
    <input type="checkbox" class="phone-all-recent-on" ${on ? 'checked' : ''} />
    <span>${t('stm.rec_show', 'Show recently opened apps')}</span>
  </label>`;
}

function toolsHtml(compact) {
  if (compact) return '';
  const groups = readView() === 'groups';
  return html`<button type="button" class="btn-pill-toggle phone-all-view" aria-pressed="${groups ? 'true' : 'false'}">
    ${t('stm.groups', 'Groups')}
  </button>`;
}

function ensurePage(launcher) {
  if (_page && _page.isConnected && _page.parentElement === launcher) return _page;
  _page?.remove();
  const page = document.createElement('section');
  page.className = 'phone-all';
  page.setAttribute('aria-labelledby', 'phone-all-h');
  page.innerHTML = html`<h2 class="phone-all-title sr-only" id="phone-all-h">${t('stm.all', 'All apps')}</h2>
    <div class="phone-all-seg-wrap"></div>
    <div class="phone-all-find-row">
      <div class="phone-all-find">
        <label class="sr-only" for="phone-all-q">${t('stm.search_apps', 'Search apps')}</label>
        <svg class="ic phone-all-find-ico" aria-hidden="true"><use href="#i-search" /></svg>
        <input id="phone-all-q" class="phone-all-q" type="search" autocomplete="off" autocapitalize="none" spellcheck="false" enterkeyhint="search" placeholder="${t('stm.search_apps', 'Search apps')}" />
      </div>
      <div class="phone-all-tools"></div>
    </div>
    <div class="phone-all-results" hidden></div>
    <div class="phone-all-home"></div>
    <div class="phone-all-scrub-host"></div>
    <div class="phone-all-status sr-only" role="status" aria-live="polite"></div>`;
  launcher.appendChild(page);
  _page = page;
  wire(page);
  return page;
}

/** Draws the lists again (a pin, the view, a list arriving, the language), keeping focus. */
function render() {
  const user = _ctx?.user();
  if (!_page || !user) return;
  _pending = false;
  const active = /** @type {HTMLElement | null} */ (document.activeElement);
  const focus = _page.contains(active)
    ? { key: active?.dataset.key || active?.dataset.more, more: Boolean(active?.dataset.more), cls: active?.className }
    : null;
  _items = collect(user);
  _closed = closedAliasItems(_ctx.aliases, _ctx.views, _ctx.apps, new Set(_items.map((i) => i.key)), (text) =>
    _ctx.toast?.(text, 'info')
  );
  const showDiscover = canOpenDiscover(user);
  const items = showDiscover ? listed().filter((i) => i.key !== 'containers') : listed();
  const compact = compactFor(user.role_id);
  _page.classList.toggle('phone-all-compact', compact);
  if (
    (_filter === 'installed' && !items.some((i) => i.kind === 'household')) ||
    (_filter === 'vms' && !items.some((i) => i.kind === 'vm' || i.kind === 'lxc'))
  ) {
    _filter = 'all';
  }
  /** @type {HTMLElement} */ ($('#phone-all-h')).textContent = t('stm.all', 'All apps');
  const segWrap = $('.phone-all-seg-wrap');
  if (segWrap) segWrap.innerHTML = String(segHtml(user));
  /** @type {HTMLElement} */ ($('.phone-all-tools')).innerHTML = toolsHtml(compact);
  /** @type {HTMLElement} */ ($('.phone-all-home')).innerHTML = homeHtml(user, items);
  mountScrubRail(compact, items);
  if (_query) showResults();
  if (focus?.key) {
    const sel = focus.more ? '.phone-all-more' : '.phone-all-open';
    const again = Array.from(_page.querySelectorAll(sel)).find(
      (b) => /** @type {HTMLElement} */ (b).dataset[focus.more ? 'more' : 'key'] === focus.key
    );
    /** @type {HTMLElement | undefined} */ (again)?.focus({ preventScroll: true });
  } else if (focus?.cls?.includes('phone-all-view')) $('.phone-all-view')?.focus();
  else if (focus?.cls?.includes('phone-all-recent-on')) $('.phone-all-recent-on')?.focus();
}

function unmountScrubRail() {
  _stopScrubRail?.();
  _stopScrubRail = null;
  const host = $('.phone-all-scrub-host');
  if (host) host.replaceChildren();
  _page?.classList.remove('has-scrub-rail');
  $('.phone-all-home')?.classList.remove('has-scrub');
}

function mountScrubRail(compact, items) {
  unmountScrubRail();
  const host = $('.phone-all-scrub-host');
  const vw = typeof window !== 'undefined' ? window.innerWidth || 390 : 390;
  if (!host || compact || _query || _filter !== 'all' || readView() === 'groups' || items.length < 24 || vw < 360) {
    return;
  }
  const present = Array.from(
    _page?.querySelectorAll('.phone-all-lbtn') || [],
    (b) => /** @type {HTMLElement} */ (b).dataset.letter || ''
  ).filter(Boolean);
  if (present.length < 2) return;
  const rail = document.createElement('div');
  rail.className = 'mp-scrub-rail phone-all-scrub';
  rail.setAttribute('role', 'navigation');
  rail.setAttribute('aria-label', t('stm.ph_letters', 'Go to letter'));
  rail.innerHTML = String(
    html`${present.map((l) => html`<span class="mp-scrub-letter" data-letter="${l}">${l}</span>`)}`
  );
  host.appendChild(rail);
  _page?.classList.add('has-scrub-rail');
  $('.phone-all-home')?.classList.add('has-scrub');
  _stopScrubRail = attachTouchScrubRail(rail, {
    itemSelector: '.mp-scrub-letter',
    letterAttr: 'data-letter',
    onSelect: (letter) => goToLetter(letter, false),
  });
}

/** Draws now, or once the finger lifts, so nothing moves under a tap. */
function requestRender() {
  if (!_page) return;
  if (_touching) _pending = true;
  else render();
}

function refreshSources(user) {
  const visibleKeys = () =>
    new Set(
      collect(user)
        .filter((i) => i.listed !== false || i.kind === 'view')
        .map((i) => i.key)
    );
  for (const src of SOURCES)
    src
      .refresh({ user, ctx: _ctx, visibleKeys })
      .then((changed) => changed && requestRender())
      .catch(() => {});
}

/* ---------- search ---------- */

function showResults() {
  const box = $('.phone-all-results');
  const home = $('.phone-all-home');
  if (!box || !home) return;
  const found = search(_query, _items, getLanguage());
  box.innerHTML = found.length
    ? listHtml(found, t('stm.results_label', 'Results'))
    : html`<p class="phone-all-hint">${t('stm.ph_none', 'No apps match. Try other words.')}</p>`;
  box.hidden = false;
  home.hidden = true;
  clearTimeout(_statusTimer);
  _statusTimer = /** @type {any} */ (
    setTimeout(() => {
      const status = $('.phone-all-status');
      if (status)
        status.textContent = found.length
          ? t('stm.found', '{count, plural, one {# app} other {# apps}}', { count: found.length })
          : t('stm.ph_none', 'No apps match. Try other words.');
    }, 400)
  );
}

function setQuery(value) {
  _query = String(value || '').trim() ? String(value) : '';
  if (_query) return showResults();
  const box = $('.phone-all-results');
  const home = $('.phone-all-home');
  if (box) {
    box.hidden = true;
    box.innerHTML = '';
  }
  if (home) home.hidden = false;
}

/* ---------- opening, the ⋯ menu ---------- */

function activate(item) {
  if (!item) return;
  _cancelPress?.();
  if (item.kind === 'app' || item.kind === 'household') _ctx.noteRecent?.(item.key); // only while Recent is on
  item.open(); // inside the tap: a household app's tab opens without a pop-up block
}

/** "Pin to Start" or "Unpin from Start"; an unpin can be undone (a long press may be an accident). */
function pinItem(item) {
  const role = _ctx.user()?.role_id;
  const visible = pinnable();
  const pinned = isPinned(item.key, role, visible);
  return {
    label: pinned ? t('stm.unpin', 'Unpin from Start') : t('stm.pin', 'Pin to Start'),
    onClick: () => {
      setPinned(item.key, !pinned, role, visible);
      render();
      const said = pinned
        ? t('stm.unpinned', '{name}: unpinned from Start', { name: item.name })
        : t('stm.pinned_one', '{name}: pinned to Start', { name: item.name });
      if (!pinned) return announce(said);
      showActionToast(said, t('fm.undo', 'Undo'), () => {
        setPinned(item.key, true, role, visible);
        render();
      });
    },
  };
}

/** The menu of an entry: the household app's or machine's own (start-sources.js), else Open and Pin. */
export function menuItems(item) {
  const ui = { rerender: render, announce, activate: () => activate(item), pinItem: () => pinItem(item) };
  if (item.menu) return item.menu(ui);
  return [{ label: t('dock.open_app', 'Open'), onClick: ui.activate }, pinItem(item)];
}

function showMenu(item, anchor) {
  const moves = anchor?.closest?.('[data-nav="pinned"]') ? moveItems(item) : []; // a row in Pinned
  const items = [...menuItems(item), ...moves];
  return openAppMenu(anchor, { title: item.name, items, onCancel: () => anchor?.focus?.() });
}

/* ---------- moving a pin (stage 6a): Move up, Move down, Move to top ---------- */

function pinnedKeys() {
  return Array.from(
    _page?.querySelectorAll('[data-nav="pinned"] .phone-all-open') || [],
    (b) => /** @type {HTMLElement} */ (b).dataset.key || ''
  );
}

/** Moves a pin to place `to`, keeps focus on its row's ⋯ button and says where it is now. */
function movePinned(key, to) {
  const user = _ctx?.user();
  if (!user) return;
  const at = movePin(key, to, user.role_id, pinnable());
  if (at < 0) return;
  render();
  const more = Array.from(_page?.querySelectorAll('[data-nav="pinned"] .phone-all-more') || []).find(
    (b) => /** @type {HTMLElement} */ (b).dataset.more === key
  );
  /** @type {HTMLElement | undefined} */ (more)?.focus({ preventScroll: true });
  const status = $('.phone-all-status');
  clearTimeout(_statusTimer);
  if (status)
    status.textContent = t('stm.mv_pos', '{name}, position {pos} of {count}', {
      name: itemByKey(key)?.name || key,
      pos: at + 1,
      count: pinnedKeys().length,
    });
}

function moveItems(item) {
  const keys = pinnedKeys();
  const i = keys.indexOf(item.key);
  if (i < 0) return [];
  return [
    i > 0 && { label: t('stm.mv_up', 'Move up'), onClick: () => movePinned(item.key, i - 1) },
    i < keys.length - 1 && { label: t('stm.mv_down', 'Move down'), onClick: () => movePinned(item.key, i + 1) },
    i > 0 && { label: t('stm.mv_top', 'Move to top'), onClick: () => movePinned(item.key, 0) },
  ].filter(Boolean);
}

/* ---------- the letter picker ---------- */

function closePicker(focusBack = true) {
  const was = _picker;
  _picker = null;
  if (!was) return;
  was.box.remove();
  if (focusBack) was.from?.focus?.();
}

function openPicker(current, from) {
  closePicker(false);
  if (!_page) return;
  const present = byLetter(listed(), getLanguage()).map(([l]) => l);
  const box = document.createElement('div');
  box.className = 'phone-all-picker';
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-labelledby', 'phone-all-pick-h');
  box.innerHTML = html`<div class="phone-all-pick-box">
    <h3 class="phone-all-h3" id="phone-all-pick-h">${t('stm.ph_pick', 'Go to a letter')}</h3>
    <div class="phone-all-pick-grid">
      ${present.map((l) => html`<button type="button" class="phone-all-pick" data-go="${l}" aria-current="${l === current ? 'true' : 'false'}">${l}</button>`)}
    </div>
    <button type="button" class="btn-pill-toggle phone-all-pick-close">${t('common.close', 'Close')}</button>
  </div>`;
  box.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    closePicker(true);
  });
  box.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const go = /** @type {HTMLElement | null} */ (target.closest('[data-go]'));
    if (go) return goToLetter(go.dataset.go || '');
    if (target === box || target.closest('.phone-all-pick-close')) closePicker(true);
  });
  _page.appendChild(box);
  _picker = { box, from };
  const now = Array.from(box.querySelectorAll('.phone-all-pick')).find(
    (b) => b.getAttribute('aria-current') === 'true'
  );
  /** @type {HTMLElement | null} */ (now || box.querySelector('.phone-all-pick'))?.focus();
}

/** Moves to a letter's section: its heading to the top, focus on its first app. */
function goToLetter(letter, focusFirst = true) {
  closePicker(false);
  const btn = Array.from(_page?.querySelectorAll('.phone-all-lbtn') || []).find(
    (b) => /** @type {HTMLElement} */ (b).dataset.letter === letter
  );
  const head = btn?.closest('h3');
  head?.scrollIntoView?.({ block: 'start' });
  if (focusFirst) {
    const first = /** @type {HTMLElement | null} */ (
      head?.nextElementSibling?.querySelector('.phone-all-open') || null
    );
    first?.focus({ preventScroll: true });
  }
}

/* ---------- wiring ---------- */

function onClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  if (_swallowClick) {
    _swallowClick = false; // the tap that ends a long press opened the menu already
    e.preventDefault();
    return;
  }
  const seg = /** @type {HTMLElement | null} */ (target.closest('[data-phone-apps-seg]'));
  if (seg) {
    if (seg.dataset.phoneAppsSeg === 'discover') _ctx?.open?.('containers', 'discover');
    return;
  }
  const chip = /** @type {HTMLElement | null} */ (target.closest('[data-phone-apps-filter]'));
  if (chip) {
    _filter = chip.dataset.phoneAppsFilter || 'all';
    render();
    return;
  }
  const open = /** @type {HTMLElement | null} */ (target.closest('.phone-all-open'));
  if (open) return activate(itemByKey(open.dataset.key));
  const more = /** @type {HTMLElement | null} */ (target.closest('.phone-all-more'));
  if (more) {
    const item = itemByKey(more.dataset.more);
    if (item) showMenu(item, more);
    return;
  }
  if (target.closest('.phone-all-rclear')) {
    clearRecent();
    render();
    $('.phone-all-recent-on')?.focus({ preventScroll: true });
    return announce(t('stm.rec_cleared', 'Recently opened apps cleared.'));
  }
  const letter = /** @type {HTMLElement | null} */ (target.closest('.phone-all-lbtn'));
  if (letter) return openPicker(letter.dataset.letter, letter);
  if (target.closest('.phone-all-view')) {
    writeView(readView() === 'groups' ? 'az' : 'groups');
    render();
    $('.phone-all-view')?.focus();
  }
}

/** Android and a mouse send contextmenu; a long press may have opened the menu already. */
function onContextMenu(e) {
  const row = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.phone-all-open'));
  if (!row) return;
  e.preventDefault();
  if (_swallowClick) return; // the long press's own timer was first
  const touch = Boolean(_cancelPress); // the browser's was first: the timer opens nothing more,
  _cancelPress?.();
  if (touch) _swallowClick = true; // nor does the tap that ends the press
  const item = itemByKey(row.dataset.key);
  if (item) showMenu(item, row.nextElementSibling || row);
}

/** Speculatively warms a touched built-in app chunk without opening it or making API calls. */
function prefetchTouchedRow(row) {
  const key = row?.dataset?.key;
  if (!key || typeof _ctx?.prefetch !== 'function') return;
  const item = itemByKey(key);
  if (!item) return;
  if (item.kind === 'app') {
    _ctx.prefetch(item.entry?.id || item.key);
  } else if (item.kind === 'view' && item.app) {
    _ctx.prefetch(item.app);
  }
}

/** A long press opens the row's menu: own timer, cancelled by a move, a lift or a scroll. */
function onPointerDown(e) {
  _touching = true;
  _swallowClick = false; // a new touch: a long press that ended without a click swallows nothing more
  const row = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.phone-all-open'));
  if (row) prefetchTouchedRow(row);
  if (e.pointerType !== 'touch' && e.pointerType !== 'pen') return;
  if (!row) return;
  _cancelPress?.();
  const x = e.clientX;
  const y = e.clientY;
  _pressTop = _page?.parentElement?.scrollTop || 0;
  const timer = setTimeout(() => {
    _cancelPress = null;
    _swallowClick = true;
    const item = itemByKey(row.dataset.key);
    if (item) showMenu(item, /** @type {HTMLElement} */ (row.nextElementSibling || row));
  }, LONG_PRESS_MS);
  const moved = (/** @type {PointerEvent} */ m) => Math.hypot(m.clientX - x, m.clientY - y) > 10 && stop();
  const stop = () => {
    clearTimeout(timer);
    _cancelPress = null;
    row.removeEventListener('pointerup', stop);
    row.removeEventListener('pointercancel', stop);
    row.removeEventListener('pointermove', moved);
  };
  _cancelPress = stop;
  row.addEventListener('pointerup', stop);
  row.addEventListener('pointercancel', stop);
  row.addEventListener('pointermove', moved);
}

function onPointerEnd() {
  _touching = false;
  if (_pending) render();
}

function wire(page) {
  const input = /** @type {HTMLInputElement} */ (page.querySelector('#phone-all-q'));
  input.addEventListener('input', (e) => {
    if (/** @type {InputEvent} */ (e).isComposing || _composing) return;
    setQuery(input.value);
  });
  input.addEventListener('compositionstart', () => (_composing = true));
  input.addEventListener('compositionend', () => {
    _composing = false;
    setQuery(input.value);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229 || _composing || !_query) return;
    e.preventDefault(); // the Enter that confirms a Chinese word opens nothing
    const first = search(_query, _items, getLanguage())[0];
    if (first) activate(first);
  });
  page.addEventListener('click', onClick);
  page.addEventListener('change', (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    if (!box.classList?.contains('phone-all-recent-on')) return;
    setRecentOn(box.checked); // off clears the list
    render();
    announce(
      box.checked
        ? t('stm.rec_on', 'Start shows the apps you open from now on.')
        : t('stm.rec_off', 'Recently opened apps cleared. Start no longer records them.')
    );
  });
  page.addEventListener('contextmenu', onContextMenu);
  page.addEventListener('pointerdown', onPointerDown, { passive: true });
  page.addEventListener('pointerup', onPointerEnd);
  page.addEventListener('pointercancel', onPointerEnd);
  // scrolling the list is not a long press; a scroll event that arrives after the press began from a
  // scroll that had already ended (a letter jump, the end of a fling) moved nothing and cancels nothing
  page.parentElement?.addEventListener(
    'scroll',
    () => {
      if (Math.abs((page.parentElement?.scrollTop || 0) - _pressTop) > 10) _cancelPress?.();
    },
    { passive: true }
  );
  // a household app's logo that does not load leaves its letter (no inline handlers: the page's CSP)
  page.addEventListener(
    'error',
    (e) => {
      const img = /** @type {Element} */ (e.target);
      if (img?.tagName === 'IMG' && img.closest('.kb-start-logo')) img.remove();
    },
    true
  );
}

/**
 * Draws All apps into the phone's launcher (phone-shell.js shows it as the launcher's "all" view).
 * Each tap of the tab starts from the top with an empty search.
 * @param {HTMLElement} launcher #phone-launcher
 * @param {any} ctx what the first load hands over (start-button.js)
 * @returns {boolean} false while the person is not known
 */
export function showPhoneApps(launcher, ctx) {
  _ctx = ctx;
  const user = ctx.user();
  if (!launcher || !user) return false;
  if ((user.id ?? null) !== _userId) resetSources(); // another person's apps are not kept
  _userId = user.id ?? null;
  _filter = 'all';
  const page = ensurePage(launcher);
  closePicker(false);
  const input = /** @type {HTMLInputElement} */ (page.querySelector('#phone-all-q'));
  input.value = '';
  setQuery('');
  render();
  refreshSources(user);
  return true;
}

/** Forgets the page (the phone shell went away; tests). */
export function resetPhoneApps() {
  closePicker(false);
  unmountScrubRail();
  _page?.remove();
  _page = null;
  _items = [];
  _closed = [];
  _query = '';
  _filter = 'all';
  _touching = false;
  _pending = false;
  _swallowClick = false;
}

// another person signs in: their apps, not the last person's
KibotoEventBus.on?.('session:user', (/** @type {any} */ user) => {
  if ((user?.id ?? null) === _userId) return;
  _userId = user?.id ?? null;
  resetSources();
  if (_page?.isConnected && user) render();
});
// the person's pins or view from their account, or a new language: drawn again
KibotoEventBus.on?.('desktop-prefs:applied', (/** @type {any} */ d) => {
  if (
    _page?.isConnected &&
    (d?.keys || []).some((/** @type {string} */ k) => [PINS_STORE, VIEW_STORE, HIDDEN_STORE, RECENT_STORE].includes(k))
  )
    render();
});
KibotoEventBus.on?.('apps:updates-count', (/** @type {number} */ count) => {
  _updateCount = Math.max(0, Number(count) || 0);
  if (_page?.isConnected) requestRender();
});
if (typeof window !== 'undefined') window.addEventListener('kiboto:lang-changed', () => _page?.isConnected && render());
