/**
 * "Search settings" (SET-20): the field at the top of the Settings sidebar, and the same at the top of
 * the phone's Settings list. Results come as you type (a combobox with a listbox): each says the
 * setting's name, its page › tab and a line about it. Arrow keys and Enter, or a click, open it where
 * it lives, highlighted; Escape clears. Loaded when the field is first used.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { imeSafe } from '../search-match.js';
import { KibotoEventBus } from '../../event-bus.js';
import { openStart } from '../start/start-button.js';
import { mayFind, needsAdvanced, openSettingsResult, searchSettings, settingsEntries } from './settings-index.js';
import '../../styles/settings-search-lazy.css';

const MAX = 40;

/**
 * Wires a search field to a results list drawn into `host`.
 * @param {HTMLInputElement} input
 * @param {HTMLElement} host
 * @param {{onShow?: (shown: boolean) => void}} [hooks]
 */
export function attachSettingsSearch(input, host, hooks = {}) {
  const doc = input.ownerDocument;
  const base = input.id || 'sset';
  host.innerHTML = html`<p class="sset-status" role="status" aria-live="polite"></p>
    <ul class="sset-list" id="${base}-list" role="listbox"></ul>
    <div class="sset-empty" hidden><p class="sset-empty-text"></p>
      <button type="button" class="btn-pill-toggle sset-start">${t('sset.try_start', 'Search files and apps instead')}</button></div>`;
  const list = /** @type {HTMLElement} */ (host.querySelector('.sset-list'));
  const status = /** @type {HTMLElement} */ (host.querySelector('.sset-status'));
  const empty = /** @type {HTMLElement} */ (host.querySelector('.sset-empty'));
  list.setAttribute('aria-label', t('mgmt.sidebar_search', 'Search settings'));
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
    list.innerHTML = html`${results.map(
      (r, i) =>
        html`<li role="option" id="${base}-opt-${i}" class="sset-row" aria-selected="false" data-i="${i}">
          <span class="sset-name">${r.name}</span>${r.path ? html`<span class="sset-path">${r.path}</span>` : ''}${
            r.sub ? html`<span class="sset-desc">${r.sub}</span>` : ''
          }${needsAdvanced(r) ? html`<span class="sset-note">${t('sset.adv_note', 'Shown with “Show advanced tools”')}</span>` : ''}</li>`
    )}`;
    empty.hidden = results.length > 0;
    if (!results.length)
      /** @type {HTMLElement} */ (empty.querySelector('.sset-empty-text')).textContent = t(
        'sset.none',
        'No setting matches “{q}”.',
        { q }
      );
    status.textContent = results.length ? t('sset.count', 'Results: {n}', { n: results.length }) : '';
    mark(results.length ? 0 : -1);
  };

  const update = (text) => {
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
    clear();
    return openSettingsResult(item, doc);
  };

  const ime = imeSafe(input, update);
  input.addEventListener('keydown', (e) => {
    if (ime.busy(e)) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!results.length) return;
      e.preventDefault();
      mark(active + (e.key === 'ArrowDown' ? 1 : -1));
    } else if (e.key === 'Home' && results.length && shown && e.ctrlKey) {
      e.preventDefault();
      mark(0);
    } else if (e.key === 'End' && results.length && shown && e.ctrlKey) {
      e.preventDefault();
      mark(results.length - 1);
    } else if (e.key === 'Enter') {
      if (active < 0) return;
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
    if (input.value.trim()) draw(input.value.trim());
  });
  if (input.value.trim()) update(input.value);
  return { update, clear, open, results: () => results };
}

/**
 * The Settings window's field: while there are words in it, the results take the content pane's
 * place, and the page that was open comes back when it is cleared.
 * @param {HTMLInputElement} input
 */
export function mountWindowSearch(input, doc = document) {
  if (input.dataset.ssetReady) return null;
  input.dataset.ssetReady = '1';
  const pane = doc.getElementById('mgmt-content-pane');
  if (!pane) return null;
  const view = doc.createElement('div');
  view.id = 'mgmt-search-view';
  view.className = 'sset-view';
  view.hidden = true;
  pane.prepend(view);
  // where the field is only its magnifier (a tablet's icon rail), the words typed show above the results
  const echo = () => {
    const q = view.querySelector('.sset-query');
    if (q) q.textContent = input.value.trim() ? `“${input.value.trim()}”` : '';
  };
  input.addEventListener('input', echo);
  /** @type {Map<string, string>} */
  const was = new Map();
  const api = attachSettingsSearch(input, view, {
    onShow(on) {
      view.hidden = !on;
      input.closest('.mgmt-sidebar-search')?.classList.toggle('has-query', on);
      for (const id of ['management-hub-view', 'management-detail-container']) {
        const el = doc.getElementById(id);
        if (!el) continue;
        if (on) {
          was.set(id, el.style.display);
          el.style.display = 'none';
        } else if (was.has(id)) {
          el.style.display = was.get(id) || '';
          was.delete(id);
        }
      }
      if (on) pane.scrollTop = 0;
      echo();
    },
  });
  // a page opened while words are typed (the sidebar, a Start result, a link): the results give way to it, and
  // the page shown before the search is not put back over it (OS10-UI-13)
  KibotoEventBus.on('mgmt:page-shown', () => {
    if (!input.value.trim()) return;
    was.clear();
    api.clear();
  });
  const q = doc.createElement('p');
  q.className = 'sset-query';
  q.setAttribute('aria-hidden', 'true'); // the field itself says it to a screen reader
  view.prepend(q);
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
