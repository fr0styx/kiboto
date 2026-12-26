/**
 * The Start menu's panel (opened by start-button.js and Ctrl/Cmd+K): a search box, the
 * person's pinned apps, all apps A–Z or in groups, and a footer with their account, Switch person,
 * Lock, Sign out and (with system:power) Restart or shut down.
 *
 * A non-modal dialog drawn as a plain fixed element at --z-start (6050): above the windows and the
 * dock, below drawers, dialogs, toasts and the lock screen. It closes on lock, sign-out and a
 * change of person, never opens while the screen is locked or a modal dialog is open, and closes
 * itself on Escape (window-focus.js leaves that Escape to it). Focus goes back to where it was.
 *
 * Search is a combobox with a listbox of results (focus stays in the box, aria-activedescendant
 * marks the result). It is the one search: apps first, then Spotlight's Settings pages, its actions
 * and typed commands (handed over as ctx.searchIndex, gated as in Spotlight), a row that searches
 * the files, then anything else Spotlight finds; each kind under its heading. Pinned and All apps are lists of buttons with one tab stop each (roving
 * tabindex, arrow keys). An app's menu (right-click, Shift+F10, the Menu key or a long press) is
 * the shared app menu (app-menu.js, role=menu).
 *
 * Hiding an app here is presentation only: every app and page checks the person's rights itself.
 */
import { getLanguage, t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { html, raw } from '../../html.js';
import { avatarHtml } from '../session.js';
import { closeAppMenu, openAppMenu } from '../app-menu.js';
import { lockScreen, mayPower, openAccount, openPower, signOut, switchPerson } from '../dock/account-actions.js';
import {
  compactFor,
  HIDDEN_STORE,
  PINS_STORE,
  RECENT_STORE,
  VIEW_STORE,
  byName,
  clearRecent,
  closedAliasItems,
  fold,
  imeSafe,
  isPinned,
  movePin,
  nextIndex,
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
import { householdSource, lxcSource, nameHtml, resetSources, vmSource } from './start-sources.js';
import { cancelDrag, wireReorder } from './start-reorder.js';
import '../../styles/start-lazy.css';

const PANEL_ID = 'kb-start';
const LONG_PRESS_MS = 500;
const OUTSIDE_OK = '.cw-menu, #mobile-bottom-sheet, #mobile-sheet-backdrop';

/** @type {any} */
let _ctx = null;
/** @type {HTMLElement | null} */
let _panel = null;
/** @type {Element | null} */
let _opener = null;
let _query = '';
let _active = 0;
/** @type {any[]} */
let _items = [];
/** Pinned tiles of old entries whose new home this person cannot open (Pinned only, never search). @type {any[]} */
let _closed = [];
/** The result rows in the order they are shown (the groups one after another). @type {any[]} */
let _rows = [];
/** @type {{busy: (e: KeyboardEvent) => boolean} | null} */
let _ime = null;
let _userId = null;
let _statusTimer = 0;
let _swallowClick = false;
/** Stops the long press under way (null: none). @type {(() => void) | null} */
let _cancelPress = null;
let _pressTop = 0; // where the lists were scrolled to when the press began
let _hover = false;
let _pending = false;

/**
 * Sources of entries beyond Kiboto's own: the household's apps and virtual machines
 * (start-sources.js). Each has items({user, ctx}) for its entries now, and refresh({user, ctx,
 * visibleKeys}), which reads its list when Start opens and resolves true when it changed.
 * @type {{items: (a: any) => any[], refresh: (a: any) => Promise<boolean>}[]}
 */
const _sources = [householdSource, vmSource, lxcSource];
export function addSource(source) {
  _sources.push(source);
}

export function isOpen() {
  return Boolean(_panel && _panel.classList.contains('open'));
}

/** Whether something is on screen: not hidden by itself or by any parent. */
function shown(el) {
  if (!el || !el.isConnected || el.hidden) return false;
  for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
    const st = getComputedStyle(n);
    if (st.display === 'none' || st.visibility === 'hidden') return false;
  }
  return true;
}

/** A native <dialog> opened with showModal() (one opened with show() is not modal). */
function nativeModal(d) {
  try {
    return d.matches(':modal');
  } catch {
    return true; // a browser that does not know :modal: an open dialog counts as modal
  }
}

// The Settings window still carries its old modal-dialog marking, yet it is an ordinary window beside
// the others (the hardware drawer skips it too); Start opens over it like over any other window.
const NOT_MODAL = '#management-modal-overlay';

/** Start never opens over the lock screen, the sign-in page or a modal dialog. */
export function mayOpen() {
  const root = document.documentElement;
  if (root.classList.contains('is-desktop-locked') || root.classList.contains('auth-required')) return false;
  if (['lock-overlay', 'login-overlay'].some((id) => shown(document.getElementById(id)))) return false;
  if (Array.from(document.querySelectorAll('dialog[open]')).some(nativeModal)) return false;
  const modal = document.querySelectorAll('[role="dialog"][aria-modal="true"], #confirm-toast-modal.open');
  return !Array.from(modal).some((el) => !el.matches(NOT_MODAL) && shown(el));
}

/* ---------- entries ---------- */

function gateCtx(user) {
  return { user, canOpen: _ctx.canOpen, hasScope: _ctx.hasScope, hasLcd: _ctx.hasLcd };
}

/** Everything this person may open from Start, as entries of one shape. */
function collect(user) {
  const own = visibleApps(_ctx.apps, gateCtx(user)).map((e) => ({
    key: e.id,
    kind: 'app',
    name: e.title(),
    keys: e.keywords || [],
    alt: englishName(e),
    sub: e.subtitle ? e.subtitle() : '',
    icon: e.icon,
    group: e.group,
    entry: e,
    open: () => _ctx.open(e.id),
  }));
  const views = viewItems(_ctx.views, _ctx.apps, gateCtx(user), _ctx.open); // found by search only
  // the Front screen app on a machine with no front display: search says so (setui-c)
  const absent = absentItems(_ctx.apps, gateCtx(user), (text) => _ctx.toast?.(text, 'info'));
  return own.concat(views, absent, ..._sources.map((src) => src.items({ user, ctx: _ctx }) || []));
}

const itemByKey = (key) => _items.find((i) => i.key === key) || _closed.find((i) => i.key === key) || null;
/** The entries Pinned and All apps list; search finds the rest too (an app hidden from Start). */
const listed = () => _items.filter((i) => i.listed !== false);
/** The keys Pinned may show: the listed entries and the views inside apps (found by search, kept once pinned). */
const pinnable = () =>
  new Set([..._items.filter((i) => i.listed !== false || i.kind === 'view'), ..._closed].map((i) => i.key));

/** Reads the sources' lists; one that changed is drawn when the pointer is not over Start. */
function refreshSources(user) {
  const visibleKeys = () =>
    new Set(
      collect(user)
        .filter((i) => i.listed !== false || i.kind === 'view')
        .map((i) => i.key)
    );
  for (const src of _sources)
    src
      .refresh({ user, ctx: _ctx, visibleKeys })
      .then((changed) => changed && requestRender())
      .catch(() => {});
}

/** Draws the lists again now, or once the pointer leaves Start, so nothing moves under a click. */
function requestRender() {
  if (!isOpen()) return;
  if (_hover) _pending = true;
  else render();
}

function iconHtml(item) {
  if (item.iconHtml) return item.iconHtml(); // a household app's logo (stage 3)
  return html`<span class="kb-start-ico" aria-hidden="true"><svg class="ic"><use href="${item.icon}" /></svg></span>`;
}

function tileHtml(item) {
  const extra = item.extraHtml ? item.extraHtml() : '';
  const label = item.label ? item.label() : item.name;
  return html`<li>
    <button type="button" class="kb-start-tile" data-key="${item.key}" tabindex="-1" aria-label="${label}">
      ${iconHtml(item)}${nameHtml(item)}${extra}
    </button>
  </li>`;
}

function listHtml(items, nav, cls, labelId) {
  return html`<ul role="list" class="${cls}" data-nav="${nav}" aria-labelledby="${labelId}">
    ${items.map(tileHtml)}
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
  return (names[g] || (() => g))();
}

function allAppsHtml(items, view) {
  if (view !== 'groups') return listHtml(byName(items, getLanguage()), 'all', 'kb-start-list', 'kb-start-all-h');
  return html`${_ctx.groups.map((g) => {
    const inGroup = items.filter((i) => i.group === g);
    if (!inGroup.length) return ''; // an empty group is not shown
    const id = `kb-start-grp-${g}`;
    return html`<h3 class="kb-start-grp" id="${id}">${groupName(g)}</h3>
        ${listHtml(inGroup, 'all', 'kb-start-list', id)}`;
  })}`;
}

function homeHtml(user) {
  const items = listed();
  if (compactFor(user.role_id)) {
    // guests, children and administrator roles (compactFor): one grid, A–Z, no sections
    return html`<h2 class="sr-only" id="kb-start-all-h">${t('stm.all', 'All apps')}</h2>
      ${listHtml(byName(items, getLanguage()), 'all', 'kb-start-grid', 'kb-start-all-h')}${hiddenNote()}`;
  }
  const middle = _sections.map((fn) => fn({ user, items, listHtml }) || '');
  return html`${pinnedSection(user)}${middle}${allSection(items)}`;
}

/**
 * Optional sections between Pinned and All apps (Recent, later). Each returns its section's html,
 * or '' to show nothing; its lists use listHtml with their own data-nav name (one tab stop each).
 * @type {((a: {user: any, items: any[], listHtml: typeof listHtml}) => any)[]}
 */
const _sections = [];
export function addHomeSection(fn) {
  _sections.push(fn);
}

function pinnedSection(user) {
  const pinned = pinsFor(user.role_id, pinnable()).map(itemByKey).filter(Boolean);
  return html`<section class="kb-start-sec" aria-labelledby="kb-start-pinned-h">
    <h2 class="kb-start-h" id="kb-start-pinned-h">${t('stm.pinned', 'Pinned')}</h2>
    ${
      pinned.length
        ? listHtml(pinned, 'pinned', 'kb-start-grid', 'kb-start-pinned-h')
        : html`<p class="kb-start-hint">${t('stm.pinned_none', 'Pin apps here from their menu: right-click an app, or press Shift+F10.')}</p>`
    }
  </section>`;
}

/** Recent (stage 6a): the apps the person opened lately, newest first. Nothing until they turn it on
 *  in the footer's options; an app they may no longer open, or hid, is left out; none, no section. */
function recentSection({ items, listHtml: list }) {
  const rec = readRecent();
  if (!rec.on) return '';
  const byKey = new Map(items.map((i) => [i.key, i]));
  const shown = rec.apps.map((k) => byKey.get(k)).filter(Boolean);
  if (!shown.length) return '';
  return html`<section class="kb-start-sec" aria-labelledby="kb-start-recent-h">
    <div class="kb-start-head">
      <h2 class="kb-start-h" id="kb-start-recent-h">${t('stm.recent', 'Recent')}</h2>
      <button type="button" class="btn-pill-toggle kb-start-rclear" aria-describedby="kb-start-recent-h">${t('stm.rec_clear', 'Clear')}</button>
    </div>
    ${list(shown, 'recent', 'kb-start-grid', 'kb-start-recent-h')}
  </section>`;
}
addHomeSection(recentSection);

function allSection(items) {
  const view = readView();
  const groups = view === 'groups';
  return html`<section class="kb-start-sec" aria-labelledby="kb-start-all-h">
      <div class="kb-start-head">
        <h2 class="kb-start-h" id="kb-start-all-h">${t('stm.all', 'All apps')}</h2>
        <button type="button" class="btn-pill-toggle kb-start-view" aria-pressed="${groups ? 'true' : 'false'}">
          ${t('stm.groups', 'Groups')}
        </button>
      </div>
      ${allAppsHtml(items, view)}${hiddenNote()}
    </section>`;
}

/** How many apps are not listed, and that search still finds them (a view inside an app is no app). */
function hiddenNote() {
  const count = _items.filter((i) => i.listed === false && i.kind !== 'view' && !i.absent).length;
  if (!count) return '';
  return html`<p class="kb-start-hint">
    ${t('stm.hid_note', '{count, plural, one {# app is hidden from Start. Search finds it.} other {# apps are hidden from Start. Search finds them.}}', { count })}
  </p>`;
}

function footHtml(user) {
  const name = user.display_name || user.username || '';
  return html`<button type="button" class="kb-start-person" data-act="account" title="${t('account.title', 'My account')}" data-i18n-title="account.title">
      ${raw(avatarHtml(user, 'kb-start-avatar'))}
      <span class="kb-start-person-name">${name}</span>
      <span class="sr-only">${t('account.title', 'My account')}</span>
    </button>
    <div class="kb-start-acts">
      <button type="button" class="btn-pill-toggle" data-act="switch">${t('dock.uf_switch', 'Switch person')}</button>
      <button type="button" class="btn-pill-toggle" data-act="lock">${t('dock.uf_lock', 'Lock screen')}</button>
      <button type="button" class="btn-pill-toggle" data-act="signout">${t('mgmt.sec_logout', 'Sign out')}</button>
      ${
        mayPower(user)
          ? html`<button type="button" class="btn-pill-toggle" data-act="power">
            ${t('pws.title', 'Restart or shut down')}
          </button>`
          : ''
      }
      ${
        !compactFor(user.role_id)
          ? html`<button type="button" class="btn-pill-toggle kb-start-opts" aria-haspopup="menu" aria-label="${t('stm.options', 'Start options')}" data-i18n-aria-label="stm.options" title="${t('stm.options', 'Start options')}" data-i18n-title="stm.options">
            <svg class="ic" aria-hidden="true"><use href="#i-sliders" /></svg>
          </button>`
          : ''
      }
    </div>`;
}

/* ---------- drawing ---------- */

function ensurePanel() {
  if (_panel && _panel.isConnected) return _panel;
  const panel = document.createElement('div');
  panel.id = PANEL_ID;
  panel.className = 'kb-start';
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', t('stm.button', 'Start'));
  panel.hidden = true;
  panel.innerHTML = html`<div class="kb-start-top">
      <label class="sr-only" for="kb-start-search">${t('stm.search', 'Search apps, settings and files')}</label>
      <svg class="ic kb-start-search-ico" aria-hidden="true"><use href="#i-search" /></svg>
      <input
        id="kb-start-search"
        class="kb-start-search"
        type="search"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded="false"
        aria-controls="kb-start-results"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        enterkeyhint="go"
        placeholder="${t('stm.search', 'Search apps, settings and files')}"
      />
    </div>
    <div class="kb-start-body">
      <div id="kb-start-results" class="kb-start-results" role="listbox" aria-label="${t('stm.results_label', 'Results')}" data-i18n-aria-label="stm.results_label" hidden></div>
      <p class="kb-start-empty" hidden></p>
      <div class="kb-start-home"></div>
    </div>
    <div class="kb-start-status sr-only" role="status" aria-live="polite"></div>
    <div class="kb-start-foot"></div>`;
  document.body.appendChild(panel);
  wire(panel);
  _panel = panel;
  return panel;
}

/** Draws the lists again (after a pin, a view change, the household's list arriving), keeping focus. */
function render() {
  const user = _ctx.user();
  if (!_panel || !user) return;
  const focusKey = /** @type {HTMLElement | null} */ (document.activeElement)?.closest?.('.kb-start-tile')?.dataset
    ?.key;
  const focusNav = document.activeElement?.closest?.('[data-nav]')?.getAttribute('data-nav');
  const focusAt = focusKey ? navTiles(focusNav).indexOf(/** @type {any} */ (document.activeElement)) : -1;
  _items = collect(user);
  _closed = closedAliasItems(_ctx.aliases, _ctx.views, _ctx.apps, new Set(_items.map((i) => i.key)), (text) =>
    _ctx.toast?.(text, 'info')
  );
  _panel.setAttribute('aria-label', t('stm.button', 'Start'));
  _pending = false;
  _panel.classList.toggle('kb-start-compact', compactFor(user.role_id));
  const home = /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-home'));
  home.innerHTML = homeHtml(user);
  /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-foot')).innerHTML = footHtml(user);
  const navs = new Set(Array.from(home.querySelectorAll('[data-nav]'), (l) => l.getAttribute('data-nav')));
  for (const nav of navs) {
    const first = /** @type {HTMLElement | null} */ (home.querySelector(`[data-nav="${nav}"] .kb-start-tile`));
    if (first) first.tabIndex = 0; // one tab stop per list
  }
  if (_query) showResults();
  if (focusKey) refocus(focusKey, focusNav, focusAt);
}

/** The tiles of one list (Pinned, All apps in every group) in order. */
function navTiles(nav) {
  return Array.from(_panel?.querySelectorAll(`[data-nav="${nav}"] .kb-start-tile`) || []);
}

/** @type {Record<string, string>} */
const NAV_HEADS = { pinned: 'kb-start-pinned-h', recent: 'kb-start-recent-h', all: 'kb-start-all-h' };

/**
 * Focus after drawing again: the same tile; if it is gone (hidden from Start), the tile now at its
 * place in that list, else the list's heading, else the search box. Focus never falls out of Start.
 */
function refocus(key, nav, at) {
  const home = /** @type {HTMLElement} */ (_panel?.querySelector('.kb-start-home'));
  const again =
    home.querySelector(`[data-nav="${nav}"] .kb-start-tile[data-key="${CSS.escape(key)}"]`) ||
    home.querySelector(`.kb-start-tile[data-key="${CSS.escape(key)}"]`);
  if (again) return roveTo(/** @type {HTMLElement} */ (again));
  const tiles = navTiles(nav);
  if (tiles.length) return roveTo(/** @type {HTMLElement} */ (tiles[Math.max(0, Math.min(at, tiles.length - 1))]));
  const head = /** @type {HTMLElement | null} */ (
    nav && NAV_HEADS[nav] ? document.getElementById(NAV_HEADS[nav]) : null
  );
  if (head && _panel?.contains(head)) {
    head.tabIndex = -1; // focusable from code only: no new tab stop
    head.focus();
  } else /** @type {HTMLElement | null} */ (_panel?.querySelector('#kb-start-search'))?.focus();
}

/** Where the panel goes: beside the Start button, for a dock at the bottom, left or top. */
function place() {
  if (!_panel) return;
  if (asSheet()) return sheetPlace(); // a tablet held upright: a bottom sheet (stage 4)
  const btn = _ctx.button;
  const r =
    btn && btn.isConnected ? btn.getBoundingClientRect() : { left: 8, right: 8, top: innerHeight, bottom: innerHeight };
  const dock = document.getElementById('os-dock-container');
  const pos = dock?.classList.contains('dock-pos-left')
    ? 'left'
    : dock?.classList.contains('dock-pos-top')
      ? 'top'
      : 'bottom';
  const bar = document.querySelector('.suite-navbar')?.getBoundingClientRect().bottom || 0;
  const gap = 8;
  const width = _panel.offsetWidth || 0;
  const s = _panel.style;
  s.left = `${Math.round(Math.max(gap, Math.min(pos === 'left' ? r.right + gap : r.left, innerWidth - width - gap)))}px`;
  if (pos === 'bottom') {
    s.top = '';
    s.bottom = `${Math.round(innerHeight - r.top + gap)}px`;
    s.setProperty('--kb-start-max-h', `${Math.round(Math.max(240, r.top - bar - 2 * gap))}px`);
  } else {
    const top = pos === 'top' ? r.bottom + gap : bar + gap;
    s.bottom = '';
    s.top = `${Math.round(top)}px`;
    s.setProperty('--kb-start-max-h', `${Math.round(Math.max(240, innerHeight - top - gap))}px`);
  }
}

/* ---------- open and close ---------- */

/**
 * Opens or closes Start.
 * @param {any} ctx what the first load hands over (start-button.js)
 * @param {{search?: boolean, opener?: Element | null}} [opts]
 */
export function toggleStart(ctx, opts = {}) {
  _ctx = ctx;
  if (isOpen()) {
    close({ focus: true });
    return false;
  }
  return open(opts);
}

/**
 * Opens Start, or keeps it open, with these words searched: what openSpotlight(words) does.
 * @param {any} ctx
 * @param {{query?: string, opener?: Element | null}} [opts]
 */
export function openStart(ctx, opts = {}) {
  _ctx = ctx;
  if (!isOpen() && !open({ opener: opts.opener })) return false;
  const input = /** @type {HTMLInputElement} */ (_panel?.querySelector('#kb-start-search'));
  input.value = String(opts.query || '');
  setQuery(input.value);
  input.focus();
  return true;
}

function open(opts = {}) {
  const user = _ctx.user();
  if (!user || !mayOpen()) return false;
  const panel = ensurePanel();
  _userId = user.id ?? null;
  _opener = opts.opener || document.activeElement;
  _query = '';
  _swallowClick = false;
  _hover = false;
  const input = /** @type {HTMLInputElement} */ (panel.querySelector('#kb-start-search'));
  input.value = '';
  hideResults();
  render();
  refreshSources(user);
  _ctx
    .searchIndex?.()
    ?.load?.()
    .then(() => isOpen() && _query && showResults()) // Settings pages arrive with Spotlight's index
    .catch(() => {});
  panel.hidden = false;
  panel.classList.add('open');
  place();
  _ctx.button?.setAttribute('aria-expanded', 'true');
  document.getElementById('os-dock-container')?.classList.add('kb-start-open'); // an auto-hiding dock stays shown
  document.addEventListener('pointerdown', onOutside, true);
  document.addEventListener('keydown', onDocKey);
  window.addEventListener('resize', place);
  const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  if (opts.search !== false && !coarse) input.focus();
  else /** @type {HTMLElement | null} */ (panel.querySelector('.kb-start-tile[tabindex="0"]'))?.focus();
  KibotoEventBus.emit('start:opened');
  return true;
}

/**
 * Closes Start. With focus: back to the element that had it before (or the Start button).
 * @param {{focus?: boolean}} [o]
 */
export function close({ focus = false } = {}) {
  if (!isOpen() || !_panel) return;
  cancelDrag();
  _cancelPress?.();
  closeAppMenu();
  _panel.classList.remove('open');
  _panel.hidden = true;
  _query = '';
  _ctx?.button?.setAttribute('aria-expanded', 'false');
  document.getElementById('os-dock-container')?.classList.remove('kb-start-open');
  document.removeEventListener('pointerdown', onOutside, true);
  document.removeEventListener('keydown', onDocKey);
  window.removeEventListener('resize', place);
  if (!focus) return;
  const back = _opener && _opener.isConnected && shown(_opener) && _opener !== document.body ? _opener : _ctx?.button;
  /** @type {HTMLElement | null} */ (back)?.focus?.();
}

function onOutside(e) {
  const target = /** @type {Element} */ (e.target);
  if (!_panel || _panel.contains(target) || _ctx.button?.contains(target) || target.closest?.(OUTSIDE_OK)) return;
  close({ focus: false });
}

/** An Escape that nothing inside Start used (focus on the dock, say) closes it. */
function onDocKey(e) {
  if (e.key !== 'Escape' || e.defaultPrevented || !isOpen()) return;
  if (/** @type {Element} */ (e.target)?.closest?.(OUTSIDE_OK)) return; // the app menu closed itself
  e.preventDefault();
  close({ focus: true });
}

/* ---------- opening an entry ---------- */

function activate(item) {
  if (!item) return;
  close({ focus: false }); // the app's window takes focus
  if (item.kind === 'app' || item.kind === 'household') _ctx.noteRecent?.(item.key); // only while Recent is on
  item.open();
}

/* ---------- search ---------- */

function hideResults() {
  const box = _panel?.querySelector('#kb-start-results');
  if (!box || !_panel) return;
  box.hidden = true;
  box.innerHTML = '';
  /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-home')).hidden = false;
  /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-empty')).hidden = true;
  const input = _panel.querySelector('#kb-start-search');
  input?.setAttribute('aria-expanded', 'false');
  input?.removeAttribute('aria-activedescendant');
}

function optionHtml(item, i) {
  const line = item.extraHtml ? item.extraHtml() : item.sub ? html`<span class="kb-start-line">${item.sub}</span>` : '';
  // an entry with its own label (a household app, a machine) is named by it, as its tile is
  const label = item.label ? html` aria-label="${item.label()}"` : '';
  return html`<div role="option" class="kb-start-opt" id="kb-start-opt-${i}" data-i="${i}" aria-selected="${i === _active ? 'true' : 'false'}"${label}>
    ${iconHtml(item)}<span class="kb-start-opt-text">${nameHtml(item)}${line}</span>
  </div>`;
}

const HEADINGS = {
  apps: () => t('stm.h_apps', 'Apps'),
  settings: () => t('stm.h_settings', 'Settings'),
  actions: () => t('stm.h_actions', 'Actions'),
  files: () => t('stm.h_files', 'Files'),
  more: () => t('stm.h_more', 'Folders and more'),
};
// Spotlight's kinds of entry, as Start's groups of results
const KIND = {
  app: 'apps',
  setting: 'settings',
  settings: 'settings',
  action: 'actions',
  ai: 'actions',
};
const GLYPH = { apps: '#i-grid', settings: '#i-management', actions: '#i-bolt', more: '#i-storage' };

/** A Spotlight entry as a result: it runs as in Spotlight, and has no menu (it cannot be pinned). */
function spotRow(item) {
  const group = KIND[item.category] || 'more';
  return {
    key: `sp:${item.id}`,
    group,
    name: item.title,
    sub: item.subtitle || '',
    icon: GLYPH[group],
    noMenu: true,
    open: () => item.run?.(),
  };
}

/** The row that searches the files' names and the text inside them, in File Explorer. */
function filesRow(words) {
  return {
    key: '__files',
    name: t('stm.files_for', 'Search files for “{q}”', { q: words }),
    icon: '#i-search',
    noMenu: true,
    // File Explorer's own code, loaded when asked (no window global: the ratchet keeps those few)
    open: () =>
      import('../file-manager.js')
        .then((m) => m.searchFiles(words))
        .catch((err) => console.warn('Could not search files:', err)),
  };
}

/**
 * The results, grouped and in order: apps (Kiboto's, the household's, machines), Settings pages,
 * actions and typed commands, searching the files, then anything else Spotlight finds. A typed
 * command (">snap pool", "? words") shows only what Spotlight shows for it.
 * @returns {[string, any[]][]}
 */
function resultGroups(query) {
  const index = _ctx.searchIndex?.();
  const command = Boolean(index?.isCommand(query));
  // a Settings place that is one of Start's entries too (Storage, Backup, People) is listed once, as the entry
  const routes = new Set(_items.map((i) => i.entry?.route).filter(Boolean));
  const names = new Set(_items.map((i) => fold(i.name)));
  const twin = (/** @type {any} */ s) => s.id?.startsWith('page-') && (routes.has(s.route) || names.has(fold(s.title)));
  const spot = index
    ? index
        .matches(query, { search })
        .filter((/** @type {any} */ s) => !twin(s))
        .map(spotRow)
    : [];
  const of = (/** @type {string} */ g) => spot.filter((r) => r.group === g);
  /** @type {[string, any[]][]} */
  const groups = [
    ['apps', [...(command ? [] : search(query, _items, getLanguage())), ...of('apps')]],
    ['settings', of('settings')],
    ['actions', of('actions')],
    ['files', command ? [] : [filesRow(query.trim())]],
    ['more', of('more')],
  ];
  return groups.filter(([, rows]) => rows.length);
}

function showResults() {
  if (!_panel) return;
  const was = _rows[_active]?.key;
  const groups = resultGroups(_query);
  _rows = groups.flatMap(([, rows]) => rows);
  _active = was
    ? Math.max(
        0,
        _rows.findIndex((r) => r.key === was)
      )
    : 0; // a late list moves nothing
  let i = 0;
  const box = /** @type {HTMLElement} */ (_panel.querySelector('#kb-start-results'));
  box.innerHTML = html`${groups.map(
    ([g, rows]) => html`<div role="group" class="kb-start-rgroup" aria-labelledby="kb-start-rg-${g}">
      <div class="kb-start-rh" id="kb-start-rg-${g}">${HEADINGS[g]()}</div>
      ${rows.map((row) => optionHtml(row, i++))}
    </div>`
  )}`;
  box.hidden = !_rows.length;
  /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-home')).hidden = true;
  const empty = /** @type {HTMLElement} */ (_panel.querySelector('.kb-start-empty'));
  empty.hidden = Boolean(_rows.length); // a typed command that matches nothing
  empty.textContent = t('stm.none', 'Nothing matches. Try other words.');
  const input = /** @type {HTMLElement} */ (_panel.querySelector('#kb-start-search'));
  input.setAttribute('aria-expanded', String(Boolean(_rows.length)));
  if (_rows.length) input.setAttribute('aria-activedescendant', `kb-start-opt-${_active}`);
  else input.removeAttribute('aria-activedescendant');
  const found = _rows.filter((r) => r.key !== '__files').length;
  clearTimeout(_statusTimer);
  _statusTimer = /** @type {any} */ (
    setTimeout(() => {
      const status = _panel?.querySelector('.kb-start-status');
      if (status)
        status.textContent = found
          ? t('stm.found', '{count, plural, one {# result} other {# results}}', { count: found })
          : t('stm.none', 'Nothing matches. Try other words.');
    }, 400)
  );
}

function setQuery(value) {
  _query = String(value || '').trim() ? String(value) : '';
  _active = 0;
  _rows = [];
  if (_query) showResults();
  else hideResults();
}

function rowAt(i) {
  return _rows[i] || null;
}

function moveActive(delta) {
  const count = _rows.length;
  if (!count) return;
  _active = Math.max(0, Math.min(count - 1, _active + delta));
  const box = _panel?.querySelector('#kb-start-results');
  box?.querySelectorAll('[role="option"]').forEach((o, i) => o.setAttribute('aria-selected', String(i === _active)));
  _panel?.querySelector('#kb-start-search')?.setAttribute('aria-activedescendant', `kb-start-opt-${_active}`);
  box?.querySelector(`#kb-start-opt-${_active}`)?.scrollIntoView?.({ block: 'nearest' });
}

function openActive() {
  activate(rowAt(_active));
}

function onInputKey(e) {
  const composing = Boolean(_ime?.busy(e));
  if (e.key === 'Enter') {
    if (composing || !_query) return; // the Enter that confirms a Chinese word opens nothing
    e.preventDefault();
    openActive();
  } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'PageDown' || e.key === 'PageUp') {
    e.preventDefault();
    if (_query) moveActive({ ArrowDown: 1, ArrowUp: -1, PageDown: 5, PageUp: -5 }[e.key]);
    else if (e.key === 'ArrowDown')
      /** @type {HTMLElement | null} */ (_panel?.querySelector('.kb-start-tile[tabindex="0"]'))?.focus();
  } else if ((e.key === 'F10' && e.shiftKey) || e.key === 'ContextMenu') {
    const item = _query && rowAt(_active);
    if (!item || item.noMenu) return;
    e.preventDefault();
    const opt = /** @type {HTMLElement} */ (_panel?.querySelector(`#kb-start-opt-${_active}`));
    showMenu(item, opt, /** @type {HTMLElement} */ (e.target));
  }
}

/* ---------- lists: roving tabindex ---------- */

/** Makes `btn` the one tab stop of its list and focuses it. */
function roveTo(btn) {
  const nav = btn.closest('[data-nav]')?.getAttribute('data-nav');
  _panel?.querySelectorAll(`[data-nav="${nav}"] .kb-start-tile`).forEach((b) => b.setAttribute('tabindex', '-1'));
  btn.setAttribute('tabindex', '0');
  btn.focus();
}

function colsOf(list) {
  const cols = getComputedStyle(list).gridTemplateColumns || '';
  return Math.max(1, cols.split(' ').filter(Boolean).length);
}

/** Arrow keys, Home/End, Ctrl+Home/End and Page Up/Down inside Pinned or All apps. */
function onTileKey(e, btn) {
  const nav = btn.closest('[data-nav]')?.getAttribute('data-nav');
  const lists = Array.from(_panel?.querySelectorAll(`ul[data-nav="${nav}"]`) || []);
  const list = btn.closest('ul');
  const at = lists.indexOf(/** @type {HTMLUListElement} */ (list));
  const tiles = (/** @type {Element | undefined} */ l) => Array.from(l?.querySelectorAll('.kb-start-tile') || []);
  const mine = tiles(list);
  const ctrl = e.ctrlKey || e.metaKey;
  if (e.altKey && e.shiftKey && nav === 'pinned' && keyMove(e, btn)) return;
  let to;
  if ((e.key === 'Home' || e.key === 'End') && ctrl) {
    to = e.key === 'Home' ? tiles(lists[0])[0] : tiles(lists[lists.length - 1]).slice(-1)[0];
  } else if (e.key === 'PageDown' || e.key === 'PageUp') {
    to = e.key === 'PageDown' ? (tiles(lists[at + 1])[0] ?? mine.slice(-1)[0]) : (tiles(lists[at - 1])[0] ?? mine[0]);
  } else if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) {
    const rtl = getComputedStyle(btn).direction === 'rtl';
    const j = nextIndex(mine.indexOf(btn), e.key, { cols: colsOf(list), count: mine.length, rtl });
    if (j >= 0) to = mine[j];
    else {
      const forward = e.key === 'ArrowDown' || e.key === (rtl ? 'ArrowLeft' : 'ArrowRight');
      to = forward ? tiles(lists[at + 1])[0] : tiles(lists[at - 1]).slice(-1)[0];
    }
  } else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey) {
    // typing on a tile types into the search box (the letter lands there); Space opens the tile
    /** @type {HTMLElement | null} */ (_panel?.querySelector('#kb-start-search'))?.focus();
    return;
  } else if (e.key === 'Process') {
    /** @type {HTMLElement | null} */ (_panel?.querySelector('#kb-start-search'))?.focus();
    return;
  } else return;
  e.preventDefault();
  if (to) roveTo(/** @type {HTMLElement} */ (to));
}

/** Tab and Shift+Tab go round inside the panel, as in Windows' Start. */
function onTab(e) {
  if (!_panel) return;
  const stops = Array.from(
    _panel.querySelectorAll('input, button:not([tabindex="-1"]), .kb-start-tile[tabindex="0"]')
  ).filter((el) => shown(el) && !(/** @type {HTMLButtonElement} */ (el).disabled));
  if (!stops.length) return;
  const first = /** @type {HTMLElement} */ (stops[0]);
  const last = /** @type {HTMLElement} */ (stops[stops.length - 1]);
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

/* ---------- an entry's menu ---------- */

function announce(text) {
  /** @type {any} */ (window).announceA11y?.(text);
}

/** "Pin to Start" or "Unpin from Start" for any entry. */
function pinItem(item) {
  const role = _ctx.user()?.role_id;
  const visible = pinnable();
  const pinned = isPinned(item.key, role, visible);
  return {
    label: pinned ? t('stm.unpin', 'Unpin from Start') : t('stm.pin', 'Pin to Start'),
    onClick: () => {
      setPinned(item.key, !pinned, role, visible);
      render();
      announce(
        pinned
          ? t('stm.unpinned', '{name}: unpinned from Start', { name: item.name })
          : t('stm.pinned_one', '{name}: pinned to Start', { name: item.name })
      );
    },
  };
}

function menuItems(item) {
  if (item.menu)
    // a household app or a virtual machine (start-sources.js)
    return item.menu({ rerender: render, announce, activate: () => activate(item), pinItem: () => pinItem(item) });
  const id = item.key;
  const out = [{ label: t('dock.open_app', 'Open'), onClick: () => activate(item) }, pinItem(item)];
  if (_ctx.canPinDock(id) && !_ctx.isDockPinned(id))
    out.push({ label: t('dock.pin', 'Pin to Dock'), onClick: () => _ctx.pinDock(id) });
  if (!_ctx.onDesktop?.(item.entry))
    out.push({ label: t('stm.to_desktop', 'Add to desktop'), onClick: () => _ctx.addToDesktop(item.entry) });
  return out;
}

/**
 * The menu of an entry; focus goes back to `back` (a tile, or the search box for a result) when it
 * closes. Until then focus stays in the menu, so its arrow keys, Enter and Escape work.
 */
function showMenu(item, anchor, back = anchor) {
  const moves = anchor?.closest?.('[data-nav="pinned"]') ? moveItems(item) : []; // a tile in Pinned
  let items = [...menuItems(item), ...moves];
  if (back !== anchor)
    // a result's row takes no focus: the box gets it back before the item runs
    items = items.map((it) => ({
      ...it,
      onClick: () => {
        back?.focus?.();
        return it.onClick?.();
      },
    }));
  return openAppMenu(anchor, { title: item.name, items, onCancel: () => back?.focus?.() });
}

/* ---------- wiring ---------- */

function onPanelKey(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  if (e.key === 'Escape') {
    e.preventDefault(); // Start's own: window-focus.js closes no window behind it
    if (_query) {
      const input = /** @type {HTMLInputElement} */ (_panel?.querySelector('#kb-start-search'));
      input.value = '';
      setQuery('');
      input.focus();
    } else close({ focus: true });
    return;
  }
  if (e.key === 'Tab') return onTab(e);
  if (target.id === 'kb-start-search') return onInputKey(e);
  const tile = target.closest('.kb-start-tile');
  if (tile) onTileKey(e, tile);
}

function onPanelClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  if (_swallowClick) {
    _swallowClick = false; // the click that ends a long press opened the menu already
    e.preventDefault();
    return;
  }
  const tile = /** @type {HTMLElement | null} */ (target.closest('.kb-start-tile'));
  if (tile) return activate(itemByKey(tile.dataset.key));
  const opt = /** @type {HTMLElement | null} */ (target.closest('.kb-start-opt'));
  if (opt) {
    _active = Number(opt.dataset.i) || 0;
    return openActive();
  }
  if (target.closest('.kb-start-rclear')) return clearRecentNow();
  if (target.closest('.kb-start-opts'))
    return showOptions(/** @type {HTMLElement} */ (target.closest('.kb-start-opts')));
  if (target.closest('.kb-start-view')) {
    writeView(readView() === 'groups' ? 'az' : 'groups');
    render();
    /** @type {HTMLElement | null} */ (_panel?.querySelector('.kb-start-view'))?.focus();
    return;
  }
  const act = /** @type {HTMLElement | null} */ (target.closest('[data-act]'))?.dataset.act;
  if (!act) return;
  close({ focus: false });
  ({ account: openAccount, switch: switchPerson, lock: lockScreen, signout: signOut, power: openPower })[act]?.();
}

/** A right-click, or Android's long press; a long press may have opened the menu already. */
function onContextMenu(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const tile = /** @type {HTMLElement | null} */ (target.closest('.kb-start-tile, .kb-start-opt'));
  if (!tile) return;
  e.preventDefault();
  if (_swallowClick) return; // the long press's own timer was first
  const touch = Boolean(_cancelPress); // the browser's was first: the timer opens nothing more,
  _cancelPress?.();
  if (touch) _swallowClick = true; // nor does the tap that ends the press
  const opt = tile.classList.contains('kb-start-opt');
  const item = opt ? rowAt(Number(tile.dataset.i)) : itemByKey(tile.dataset.key);
  const box = /** @type {HTMLElement | null} */ (_panel?.querySelector('#kb-start-search'));
  if (item && !item.noMenu) showMenu(item, tile, opt && box ? box : tile); // a result's row takes no focus
}

/**
 * A long press on a touch screen opens the menu (iOS never sends contextmenu): own timer, cancelled
 * by a move, a lift or a scroll of the lists.
 */
function onPointerDown(e) {
  _swallowClick = false; // a new touch: a long press that ended without a click swallows nothing more
  if (e.pointerType !== 'touch' && e.pointerType !== 'pen') return;
  const tile = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.kb-start-tile'));
  if (!tile) return;
  _cancelPress?.();
  const x = e.clientX;
  const y = e.clientY;
  _pressTop = _panel?.querySelector('.kb-start-body')?.scrollTop || 0;
  const timer = setTimeout(() => {
    _cancelPress = null;
    _swallowClick = true;
    const item = itemByKey(tile.dataset.key);
    if (item) showMenu(item, tile);
  }, LONG_PRESS_MS);
  const stop = () => {
    clearTimeout(timer);
    _cancelPress = null;
    tile.removeEventListener('pointerup', stop);
    tile.removeEventListener('pointercancel', stop);
    tile.removeEventListener('pointermove', moved);
  };
  const moved = (/** @type {PointerEvent} */ m) => Math.hypot(m.clientX - x, m.clientY - y) > 10 && stop();
  _cancelPress = stop;
  tile.addEventListener('pointerup', stop);
  tile.addEventListener('pointercancel', stop);
  tile.addEventListener('pointermove', moved);
}

function prefetchFromTarget(target) {
  const el = target?.closest?.('.kb-start-tile[data-key], .kb-start-opt[data-i]');
  if (!el) return;
  const item = el.classList.contains('kb-start-opt') ? rowAt(Number(el.dataset.i)) : itemByKey(el.dataset.key);
  if (!item || item.absent || item.closed) return;
  const appId = item.kind === 'view' ? item.entry?.app : item.kind === 'app' ? item.entry?.id || item.key : '';
  if (appId) _ctx?.prefetch?.(appId);
}

function wire(panel) {
  const input = /** @type {HTMLInputElement} */ (panel.querySelector('#kb-start-search'));
  _ime = imeSafe(input, setQuery); // a word still being composed (Chinese, Japanese) is not searched
  panel.addEventListener('keydown', onPanelKey);
  panel.addEventListener('click', onPanelClick);
  panel.addEventListener('contextmenu', onContextMenu);
  panel.addEventListener('pointerdown', onPointerDown);
  panel.addEventListener('pointerenter', (e) => prefetchFromTarget(e.target), true);
  panel.addEventListener('pointerdown', (e) => prefetchFromTarget(e.target));
  panel.addEventListener('focusin', (e) => prefetchFromTarget(e.target));
  // scrolling the lists is not a long press; a late scroll event that moved nothing cancels nothing
  const body = /** @type {HTMLElement} */ (panel.querySelector('.kb-start-body'));
  body.addEventListener('scroll', () => Math.abs(body.scrollTop - _pressTop) > 10 && _cancelPress?.(), {
    passive: true,
  });
  wireReorder(panel, { move: movePinned }); // dragging a pinned tile with a mouse
  // a list that arrives while the pointer is over Start waits until it leaves (nothing moves under a click)
  panel.addEventListener('pointermove', () => (_hover = true));
  panel.addEventListener('pointerleave', () => {
    _hover = false;
    if (_pending) render();
  });
  // a household app's logo that does not load leaves its letter (no inline handlers: the page's CSP)
  panel.addEventListener(
    'error',
    (e) => {
      const img = /** @type {Element} */ (e.target);
      if (img?.tagName === 'IMG' && img.closest('.kb-start-logo')) img.remove();
    },
    true
  );
  panel.addEventListener('focusout', (e) => {
    const to = /** @type {Element | null} */ (e.relatedTarget);
    if (to && !panel.contains(to) && to !== _ctx?.button && !to.closest?.(OUTSIDE_OK)) close({ focus: false });
  });
}

// Start closes when the screen locks, the person signs out or another person signs in
for (const ev of ['auth:locked', 'auth:session-locked', 'auth:logout', 'auth:required'])
  KibotoEventBus.on?.(ev, () => close({ focus: false }));
KibotoEventBus.on?.('session:user', (/** @type {any} */ user) => {
  if ((user?.id ?? null) === _userId) return;
  _userId = user?.id ?? null;
  close({ focus: false });
  resetSources(); // another person's apps are not kept
});
// the person's pins or view from their account, or a new language: drawn again while open
KibotoEventBus.on?.('desktop-prefs:applied', (/** @type {any} */ d) => {
  if (
    isOpen() &&
    (d?.keys || []).some((/** @type {string} */ k) => [PINS_STORE, VIEW_STORE, HIDDEN_STORE, RECENT_STORE].includes(k))
  )
    render();
});
if (typeof window !== 'undefined') window.addEventListener('kiboto:lang-changed', () => isOpen() && render());

/* ---------- tablets held upright (stage 4): a bottom sheet ---------- */

const SHEET_QUERY = '(max-width: 1024px) and (pointer: coarse) and (orientation: portrait)';

/** A touch tablet held upright opens Start as a full-width bottom sheet (start-lazy.css). */
export function asSheet() {
  return typeof matchMedia === 'function' && matchMedia(SHEET_QUERY).matches;
}

/** The sheet's place is its CSS: the panel's own left, top and bottom are taken away. */
function sheetPlace() {
  const s = /** @type {HTMLElement} */ (_panel).style;
  s.left = '';
  s.top = '';
  s.bottom = '';
  s.removeProperty('--kb-start-max-h');
}

/* ---------- moving a pin (stage 6a): the menu, Alt+Shift+arrows, dragging (start-reorder.js) ---------- */

/** Says something on the panel's status line (a screen reader reads it out). */
function say(text) {
  clearTimeout(_statusTimer);
  const status = _panel?.querySelector('.kb-start-status');
  if (status) status.textContent = text;
}

function pinnedKeys() {
  return Array.from(
    _panel?.querySelectorAll('[data-nav="pinned"] .kb-start-tile') || [],
    (b) => /** @type {HTMLElement} */ (b).dataset.key || ''
  );
}

function sayPlace(key) {
  const keys = pinnedKeys();
  const name = itemByKey(key)?.name || key;
  say(t('stm.mv_pos', '{name}, position {pos} of {count}', { name, pos: keys.indexOf(key) + 1, count: keys.length }));
}

/** Moves a pin to place `to` (0 first), keeps focus on its tile and says where it is now. */
function movePinned(key, to) {
  const user = _ctx?.user();
  if (!user || !isOpen()) return;
  if (movePin(key, to, user.role_id, pinnable()) < 0) return;
  render();
  const tile = _panel?.querySelector(`[data-nav="pinned"] .kb-start-tile[data-key="${CSS.escape(key)}"]`);
  if (tile) roveTo(/** @type {HTMLElement} */ (tile));
  sayPlace(key);
}

/** Move left, Move right and Move to start for a tile in Pinned (left and right as seen). */
function moveItems(item) {
  const keys = pinnedKeys();
  const i = keys.indexOf(item.key);
  if (i < 0) return [];
  const rtl = Boolean(_panel) && getComputedStyle(/** @type {HTMLElement} */ (_panel)).direction === 'rtl';
  const left = rtl ? i + 1 : i - 1;
  const right = rtl ? i - 1 : i + 1;
  const ok = (/** @type {number} */ j) => j >= 0 && j < keys.length;
  return [
    ok(left) && {
      label: t('stm.mv_left', 'Move left'),
      keys: 'Alt+Shift+ArrowLeft', // gitleaks:allow (a key shortcut, not a secret)
      onClick: () => movePinned(item.key, left),
    },
    ok(right) && {
      label: t('stm.mv_right', 'Move right'),
      keys: 'Alt+Shift+ArrowRight', // gitleaks:allow (a key shortcut, not a secret)
      onClick: () => movePinned(item.key, right),
    },
    i > 0 && {
      label: t('stm.mv_first', 'Move to start'),
      keys: 'Alt+Shift+Home', // gitleaks:allow (a key shortcut, not a secret)
      onClick: () => movePinned(item.key, 0),
    },
  ].filter(Boolean);
}

/** Alt+Shift with an arrow, Home or End on a pinned tile moves it; at an edge it says where it is. */
function keyMove(e, btn) {
  const keys = pinnedKeys();
  const i = keys.indexOf(btn.dataset.key);
  const arrows = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
  let j;
  if (e.key === 'Home') j = 0;
  else if (e.key === 'End') j = keys.length - 1;
  else if (arrows.includes(e.key)) {
    const rtl = getComputedStyle(btn).direction === 'rtl';
    j = nextIndex(i, e.key, { cols: colsOf(btn.closest('ul')), count: keys.length, rtl });
  } else return false;
  e.preventDefault();
  if (j >= 0 && j !== i) movePinned(btn.dataset.key, j);
  else sayPlace(btn.dataset.key);
  return true;
}

/* ---------- Recent's switch and Clear (stage 6a) ---------- */

function clearRecentNow() {
  clearRecent();
  render();
  /** @type {HTMLElement | null} */ (_panel?.querySelector('#kb-start-search'))?.focus();
  say(t('stm.rec_cleared', 'Recently opened apps cleared.'));
}

/** The footer's options: Recent is off until the person turns it on; off clears it. */
function showOptions(btn) {
  const on = readRecent().on;
  openAppMenu(btn, {
    title: t('stm.options', 'Start options'),
    items: [
      {
        label: t('stm.rec_show', 'Show recently opened apps'),
        checked: on,
        icon: on ? '✓' : '',
        onClick: () => {
          setRecentOn(!on);
          render();
          /** @type {HTMLElement | null} */ (_panel?.querySelector('.kb-start-opts'))?.focus();
          say(
            on
              ? t('stm.rec_off', 'Recently opened apps cleared. Start no longer records them.')
              : t('stm.rec_on', 'Start shows the apps you open from now on.')
          );
        },
      },
    ],
    onCancel: () => btn.focus(),
  });
}
