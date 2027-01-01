/**
 * "Find a setting" (SET-20): the field at the top of the Settings sidebar (and of the Overview on a
 * phone, setcv-b), and the same at the top of the phone's Settings list. Results come as you type (a
 * combobox with a listbox): each says the setting's name with the icon of its group or app, its way
 * there, its value when it is on screen already, and the app it opens in. Arrow keys and Enter (the
 * first is chosen), or a click, open it where it lives, highlighted; Escape clears. In the Settings
 * window the results drop under the field (the SettingsApps board) and the page stays as it is.
 * Loaded when the field is first used.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { guardDirtyNavigation } from '../management/dirty-guard.js';
import { imeSafe } from '../search-match.js';
import { KibotoEventBus } from '../../event-bus.js';
import { openStart } from '../start/start-button.js';
import { anchorOf, isDrawn, mayFind, openSettingsResult, searchSettings, settingsEntries } from './settings-index.js';
import { APP_ICONS } from './settings-extra.js';
import { loadSetValues, setValue } from './app-settings-list.js';
import { currentUser } from '../../route-access.js';
import '../../styles/settings-search-lazy.css';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons(); // App Center's icon beside its results is not in the first load (budgetmv)

const MAX = 40;

/** The sidebar icon of the group that holds a page (its own for a group of one page), or ''. */
export function groupIcon(item, doc = document) {
  const items = [...doc.querySelectorAll('.mgmt-sidebar-item')].map((el) => /** @type {HTMLElement} */ (el));
  const entry =
    items.find((b) => item.pane && b.dataset.mgmtPane === item.pane) ||
    items.find((b) => item.section && b.dataset.mgmtTarget === item.section && !b.dataset.mgmtPane);
  const box = entry?.closest('.mgmt-sidebar-pages');
  const group = box
    ? doc.querySelector(
        `.mgmt-sidebar-item[aria-controls="${box.id}"], .mgmt-sidebar-item[data-more-pages="${box.id}"]`
      )
    : entry;
  return group?.querySelector('.mgmt-sidebar-svg use')?.getAttribute('href') || '';
}

/** The icon of a result: its app's, else its group's, else the Settings window's. */
export function iconOf(item, doc = document) {
  const app = item.open?.app || item.set?.app;
  return (app && APP_ICONS[app]) || groupIcon(item, doc) || '#i-management';
}

/** What a setting is set to, when its one control is drawn already (no request for it): On or Off, the
 *  option chosen, the words in a field. '' for a page, an app's settings, or a part not drawn yet. */
export function valueOf(item, doc = document) {
  if (item.set) return setValue(item); // an app's own setting (setcv-f): what its app reads
  if (item.kind !== 's' || !item.anchor) return '';
  const el = anchorOf(item, doc);
  if (!el || !isDrawn(el)) return '';
  const all = el.matches('input, select')
    ? [el]
    : [...el.querySelectorAll('input:not([type="hidden"]):not([type="password"]):not([type="search"]), select')];
  if (all.length !== 1) return '';
  const ctl = /** @type {HTMLInputElement | HTMLSelectElement} */ (all[0]);
  if (ctl instanceof HTMLSelectElement) return ctl.selectedOptions[0]?.textContent?.trim() || '';
  if (ctl.type === 'checkbox' || ctl.type === 'radio')
    return ctl.checked ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off');
  if (ctl.type === 'password') return '';
  return ctl.value.length <= 24 ? ctl.value : '';
}

const arrow = html`<svg class="sset-chip-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8"/></svg>`;

/** One result: the icon, its name and way, its value and the app it opens in. */
function rowHtml(r, i, base, doc) {
  const value = valueOf(r, doc);
  return html`<li role="option" id="${base}-opt-${i}" class="sset-row" aria-selected="false" data-i="${i}">
    <span class="sset-ic" aria-hidden="true"><svg class="ic"><use href="${iconOf(r, doc)}"/></svg></span>
    <span class="sset-text"><span class="sset-name">${r.name}</span>${r.path ? html`<span class="sset-path">${r.path}</span>` : ''}${
      r.sub ? html`<span class="sset-desc">${r.sub}</span>` : ''
    }</span>${value ? html`<span class="sset-val">${value}</span>` : ''}${
      r.app ? html`<span class="sset-chip">${r.app}${arrow}</span>` : ''
    }</li>`;
}

/**
 * Wires a search field to a results list drawn into `host`.
 * @param {HTMLInputElement} input
 * @param {HTMLElement} host
 * @param {{onShow?: (shown: boolean) => void}} [hooks]
 */
export function attachSettingsSearch(input, host, hooks = {}) {
  const doc = input.ownerDocument;
  const base = input.id || 'sset';
  host.innerHTML = html`<div class="sset-head"><p class="sset-status" role="status" aria-live="polite"></p>
      <span class="sset-hint" aria-hidden="true">${t('setcv.enter_first', 'Enter opens the first')}</span></div>
    <ul class="sset-list" id="${base}-list" role="listbox"></ul>
    <div class="sset-empty" hidden><p class="sset-empty-text"></p>
      <button type="button" class="btn-pill-toggle sset-start">${t('sset.try_start', 'Search files and apps instead')}</button></div>`;
  const list = /** @type {HTMLElement} */ (host.querySelector('.sset-list'));
  const status = /** @type {HTMLElement} */ (host.querySelector('.sset-status'));
  const empty = /** @type {HTMLElement} */ (host.querySelector('.sset-empty'));
  list.setAttribute('aria-label', t('mgmt.sidebar_search', 'Find a setting'));
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', list.id);
  input.setAttribute('aria-expanded', 'false');

  /** @type {import('./settings-index.js').SettingsEntry[] | null} */
  let all = null;
  /** @type {import('./settings-index.js').SettingsEntry[]} */
  let results = [];
  let active = -1;
  let shown = false;

  const show = (on) => {
    if (on === shown) return;
    shown = on;
    input.setAttribute('aria-expanded', String(on && results.length > 0));
    hooks.onShow?.(on);
  };

  const mark = (i) => {
    active = results.length ? (i + results.length) % results.length : -1;
    list.querySelectorAll('[role="option"]').forEach((el, n) => {
      el.setAttribute('aria-selected', String(n === active));
      if (n === active) /** @type {HTMLElement} */ (el).scrollIntoView?.({ block: 'nearest' });
    });
    if (active >= 0) input.setAttribute('aria-activedescendant', `${base}-opt-${active}`);
    else input.removeAttribute('aria-activedescendant');
  };

  const draw = (q) => {
    // built in the language of the moment, and again when it changes
    all = all || settingsEntries();
    results = searchSettings(
      q,
      all.filter((item) => mayFind(item, undefined, doc))
    ).slice(0, MAX);
    list.innerHTML = html`${results.map((r, i) => rowHtml(r, i, base, doc))}`;
    empty.hidden = results.length > 0;
    if (!results.length)
      /** @type {HTMLElement} */ (empty.querySelector('.sset-empty-text')).textContent = t(
        'sset.none',
        'No setting matches “{q}”.',
        { q }
      );
    status.textContent = results.length ? t('sset.count', 'Results: {n}', { n: results.length }) : '';
    mark(results.length ? 0 : -1);
    // the apps' own settings say their values once their apps' answers are here (setcv-f)
    loadSetValues(results, currentUser())
      .then((more) => {
        if (!more || !shown || input.value.trim() !== q) return;
        const keep = active;
        draw(q);
        mark(keep); // the result the arrow keys were on stays chosen
      })
      .catch(() => {});
  };

  /** @type {ReturnType<typeof setTimeout> | null} */
  let searchTimer = null;
  const cancelSearch = () => {
    if (searchTimer !== null) {
      clearTimeout(searchTimer);
      searchTimer = null;
    }
  };
  const flushSearch = () => {
    if (searchTimer === null) return;
    clearTimeout(searchTimer);
    searchTimer = null;
    update(input.value);
  };

  const update = (text) => {
    cancelSearch();
    const q = String(text || '').trim();
    if (!q) {
      results = [];
      list.innerHTML = '';
      empty.hidden = true;
      status.textContent = '';
      mark(-1);
      show(false);
      return;
    }
    draw(q);
    show(true);
    input.setAttribute('aria-expanded', String(results.length > 0));
  };

  const clear = () => {
    input.value = '';
    update('');
  };

  const open = (i) => {
    const item = results[i];
    if (!item) return null;
    const go = () => {
      clear();
      return openSettingsResult(item, doc);
    };
    if (item.set || item.open?.app) return go();
    let result = null;
    guardDirtyNavigation(() => {
      result = go();
    });
    return result;
  };

  const ime = imeSafe(input, (text) => {
    cancelSearch();
    if (!String(text || '').trim()) {
      update('');
      return;
    }
    searchTimer = setTimeout(() => {
      searchTimer = null;
      update(input.value);
    }, 100);
  });
  input.addEventListener('keydown', (e) => {
    if (ime.busy(e)) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      flushSearch();
      if (!shown || !results.length) return;
      e.preventDefault();
      mark(active + (e.key === 'ArrowDown' ? 1 : -1));
    } else if (e.key === 'Home' && results.length && shown && e.ctrlKey) {
      e.preventDefault();
      mark(0);
    } else if (e.key === 'End' && results.length && shown && e.ctrlKey) {
      e.preventDefault();
      mark(results.length - 1);
    } else if (e.key === 'Enter') {
      flushSearch();
      if (!shown || active < 0) return;
      e.preventDefault();
      open(active);
    } else if (e.key === 'Escape' && input.value) {
      // the window's own Escape (close) waits until the field is empty
      e.preventDefault();
      e.stopPropagation();
      clear();
    }
  });
  list.addEventListener('mousedown', (e) => e.preventDefault()); // the field keeps the focus until a result opens
  list.addEventListener('click', (e) => {
    const row = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[role="option"]'));
    if (row) open(Number(row.dataset.i));
  });
  host.querySelector('.sset-start')?.addEventListener('click', () => {
    const q = input.value.trim();
    clear();
    openStart({ query: q, opener: input });
  });
  window.addEventListener('kiboto:lang-changed', () => {
    all = null;
    if (shown && input.value.trim()) draw(input.value.trim());
  });
  if (input.value.trim()) update(input.value);
  return {
    update,
    clear,
    open,
    hide: () => {
      cancelSearch();
      input.removeAttribute('aria-activedescendant');
      show(false);
    },
    results: () => results,
  };
}

/**
 * A field of the Settings window (the sidebar's, and the Overview's on a phone): while there are words
 * in it, the results drop under it over the page (setcv-b, the SettingsApps board), and the page stays
 * as it is. A click elsewhere folds them; the field's focus with words in it shows them again.
 * @param {HTMLInputElement} input
 */
export function mountWindowSearch(input, doc = document) {
  if (input.dataset.ssetReady) return null;
  input.dataset.ssetReady = '1';
  const win = /** @type {HTMLElement} */ (input.closest('#management-window') || doc.body);
  const drop = doc.createElement('div');
  drop.id = input.id === 'mgmt-search-input' ? 'mgmt-search-view' : `${input.id}-drop`;
  drop.className = 'sset-view sset-drop';
  drop.hidden = true;
  win.append(drop);
  const field = /** @type {HTMLElement} */ (input.closest('.mgmt-sidebar-search, .mgmt-phone-search') || input);
  // under the field, as wide as the board's (480 px) where the window has room, never past its edge
  const place = () => {
    const box = field.getBoundingClientRect();
    const frame = win.getBoundingClientRect();
    drop.style.top = `${Math.round(box.bottom - frame.top + 6)}px`;
    drop.style.left = `${Math.round(box.left - frame.left)}px`;
    drop.style.width = `${Math.round(Math.max(box.width, Math.min(480, frame.right - box.left - 16)))}px`;
  };
  // where the field is only its magnifier (a tablet's icon rail), the words typed show above the results
  const echo = () => {
    const q = drop.querySelector('.sset-query');
    if (q) q.textContent = input.value.trim() ? `“${input.value.trim()}”` : '';
  };
  input.addEventListener('input', echo);
  const api = attachSettingsSearch(input, drop, {
    onShow(on) {
      drop.hidden = !on;
      field.classList.toggle('has-query', on);
      if (on) place();
      echo();
    },
  });
  // Tab, click or tap elsewhere must also cancel a pending search. Keep the empty-state action reachable.
  const hideOutside = (e) => {
    const at = /** @type {Node} */ (e.target);
    if (!drop.contains(at) && !field.contains(at)) api.hide();
  };
  doc.addEventListener('pointerdown', hideOutside);
  doc.addEventListener('focusin', hideOutside);
  // The popup is appended after the whole window, so Tab cannot reach its action directly.
  const start = /** @type {HTMLButtonElement} */ (drop.querySelector('.sset-start'));
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab' || e.shiftKey || drop.hidden || api.results().length) return;
    e.preventDefault();
    start.focus();
  });
  start.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab' || !e.shiftKey) return;
    e.preventDefault();
    input.focus();
  });
  input.addEventListener('focus', () => {
    if (input.value.trim()) api.update(input.value);
  });
  // a page opened while words are typed (the sidebar, a Start result, a link): the search is done
  KibotoEventBus.on('mgmt:page-shown', () => {
    if (input.value.trim()) api.clear();
  });
  const q = doc.createElement('p');
  q.className = 'sset-query';
  q.setAttribute('aria-hidden', 'true'); // the field itself says it to a screen reader
  drop.prepend(q);
  echo();
  return api;
}

/**
 * The phone's field above the Settings list: while there are words in it, the results take the
 * tiles' place.
 * @param {HTMLInputElement} input
 * @param {HTMLElement} host
 * @param {HTMLElement | null} tiles
 */
export function mountPhoneSearch(input, host, tiles) {
  if (input.dataset.ssetReady) return null;
  input.dataset.ssetReady = '1';
  return attachSettingsSearch(input, host, {
    onShow(on) {
      host.hidden = !on;
      if (tiles) tiles.style.display = on ? 'none' : '';
    },
  });
}
