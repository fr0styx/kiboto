// The Kib window: Ask and Search are an app of their own, for every role that may use Kib, and its
// settings are behind the gear (setui-b): For me, what this person may do, and Household, the
// settings of Kib for everyone (only those who manage Kib change them). The panes keep their markup
// and code: the window takes them out of Settings' markup the first time it needs them, so every
// handler the page code bound stays bound.
import { ensureManagementDom } from '../management-dom.js';
import { api } from '../api.js';
import { makeDraggable, bringToFront } from './dock.js';
import { KibotoEventBus } from '../event-bus.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import '../styles/kib-window.css';
import '../styles/ai-workspace-lazy.css'; // the window's own sheet loads with this code

export const KIB_PANES = ['mgmt-pane-ai-chat', 'mgmt-pane-ai-rag'];
const WIN_ID = 'kib-window';
/** What openKibWindow is given to open the settings. */
export const SETTINGS = 'settings';
const HOUSE_PANE = 'mgmt-pane-ai-index';
const esc = (s) => escapeHtml(String(s));

/** The pane a link asks for, as the window shows it: photo search is part of Search. */
export function kibPane(pane) {
  if (pane === 'mgmt-pane-ai-visual' || pane === 'mgmt-pane-ai-rag') return 'mgmt-pane-ai-rag';
  return 'mgmt-pane-ai-chat';
}

/** True for a Settings link that now belongs to the Kib window. */
export function isKibWindowPane(pane) {
  return pane === 'mgmt-pane-ai-chat' || pane === 'mgmt-pane-ai-rag' || pane === 'mgmt-pane-ai-visual';
}

function hide(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) (how === 'close' ? dm.closeWindow : dm.minimize).call(dm, 'kib');
}

/** Puts the window in the page once, with its two tabs and buttons. */
export function ensureKibWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const tabHtml = (
    pane,
    icon,
    words
  ) => `<button type="button" class="mgmt-inner-tab" role="tab" aria-selected="false" data-kib-tab="${pane}">
      <svg class="ic" style="width:14px;height:14px" aria-hidden="true"><use href="${icon}"/></svg><span>${escapeHtml(words)}</span></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    `
    <div id="kib-window" class="os-window kib-window" role="dialog" aria-labelledby="kib-window-title" style="display:none">
      <div class="os-window-header">
        <div class="os-window-title"><svg class="ic" style="width:14px;height:14px" aria-hidden="true"><use href="#i-kib"/></svg><span id="kib-window-title" data-i18n="kibw.title">${escapeHtml(t('kibw.title', 'Kib'))}</span></div>
        <button type="button" class="kibw-gear" data-kibw="settings" aria-pressed="false" title="${esc(t('setb.kib_settings', 'Kib settings'))}" aria-label="${esc(t('setb.kib_settings', 'Kib settings'))}" data-i18n-title="setb.kib_settings" data-i18n-aria-label="setb.kib_settings"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-settings"/></svg></button>
        <div class="os-window-controls">
          <button class="win-btn min-btn" data-kibw="min" title="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-title="window.minimize" aria-label="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-aria-label="window.minimize"></button>
          <button class="win-btn max-btn" data-kibw="max" title="${escapeHtml(t('ui.maximize', 'Maximize'))}" data-i18n-title="ui.maximize" aria-label="${escapeHtml(t('ui.maximize', 'Maximize'))}" data-i18n-aria-label="ui.maximize"></button>
          <button class="win-btn close-btn" data-kibw="close" title="${escapeHtml(t('diagnostics.close_btn', 'Close'))}" data-i18n-title="diagnostics.close_btn" aria-label="${escapeHtml(t('diagnostics.close_btn', 'Close'))}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="mgmt-inner-tabs kib-window-tabs" role="tablist">
        ${tabHtml('mgmt-pane-ai-chat', '#i-kib', t('ai.tab_chat', 'Ask Kib'))}
        ${tabHtml('mgmt-pane-ai-rag', '#i-search', t('ai.tab_rag', 'AI search'))}
      </div>
      <div class="kib-window-body"></div>
      ${settingsHtml()}
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  win.querySelector('[data-kibw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-kibw="close"]')?.addEventListener('click', () => hide(win, 'close'));
  win.querySelector('[data-kibw="max"]')?.addEventListener('click', () => win.classList.toggle('is-maximized'));
  win.querySelector('[data-kibw="settings"]')?.addEventListener('click', () => {
    if (win.classList.contains('is-settings')) closeKibSettings();
    else showKibSettings();
  });
  win.querySelector('[data-kibw="back"]')?.addEventListener('click', () => closeKibSettings());
  win
    .querySelectorAll('[data-kibset]')
    .forEach((b) => b.addEventListener('click', () => showKibSettings(/** @type {HTMLElement} */ (b).dataset.kibset)));
  win
    .querySelectorAll('[data-kib-tab]')
    .forEach((b) =>
      b.addEventListener('click', () => showKibPane(/** @type {HTMLElement} */ (b).dataset.kibTab || ''))
    );
  makeDraggable(win, win.querySelector('.os-window-header'));
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

/** The settings view: a way back, the two tabs and their parts. */
function settingsHtml() {
  const tab = (view, controls, key, words) =>
    `<button type="button" class="mgmt-inner-tab" role="tab" aria-selected="false" aria-controls="${controls}" data-kibset="${view}" data-i18n="${key}">${esc(t(key, words))}</button>`;
  return `<div id="kib-settings" class="kibw-settings" hidden>
        <div class="kibw-set-head">
          <button type="button" class="btn-pill-toggle is-small" data-kibw="back" data-i18n="setb.kib_back">${esc(t('setb.kib_back', 'Back to Kib'))}</button>
          <div class="mgmt-inner-tabs kibw-set-tabs" role="tablist" aria-label="${esc(t('setb.kib_settings', 'Kib settings'))}">
            ${tab('me', 'kib-set-me', 'setb.for_me', 'For me')}${tab('house', 'kib-set-house', 'setb.household', 'Household')}
          </div>
        </div>
        <section id="kib-set-me" class="kibw-set-part" role="tabpanel"></section>
        <section id="kib-set-house" class="kibw-set-part" role="tabpanel" hidden>
          <p class="kb-muted" data-kibset-only data-i18n="setb.kib_house_only">${esc(t('setb.kib_house_only', 'Only the people who run Kib change these. Ask them if something should change.'))}</p>
        </section>
      </div>`;
}

/**
 * For me: Kib's state and what this person may do with it, from GET /api/ai/access/me and the status.
 * @param {{ allowed?: boolean, search?: boolean } | null} me
 * @param {string} [state] Kib's state in a few words (kib-status-line.js kibState)
 */
export function forMeHtml(me, state = '') {
  const line = (on, yes, no) => `<li>${esc(on ? yes : no)}</li>`;
  return `<h4>${esc(t('setb.for_me', 'For me'))}</h4>
    ${state ? `<p class="kibw-set-state" role="status">${esc(state)}</p>` : ''}
    <ul class="kibw-set-can">
      ${line(me?.allowed !== false, t('setb.kib_can_ask', 'You can ask Kib.'), t('setb.kib_no_ask', 'Asking Kib is turned off for you.'))}
      ${line(me?.search !== false, t('setb.kib_can_search', 'You can search your files and photos with Kib.'), t('setb.kib_no_search', 'Searching with Kib is turned off for you.'))}
    </ul>
    <p class="kb-muted">${esc(t('setb.kib_me_note', 'Your chats are kept for you alone. Who may use Kib and what it reads are the household’s settings, under Household.'))}</p>`;
}

/** Draws For me. */
async function drawForMe() {
  const box = document.getElementById('kib-set-me');
  if (!box) return;
  const [me, status] = await Promise.all([
    api.get('/api/ai/access/me').catch(() => null),
    api.get('/api/ai/status').catch(() => null),
  ]);
  const state = status ? (await import('./management/kib-status-line.js')).kibState(status).title : '';
  box.innerHTML = forMeHtml(me, state);
}

/** Household: Kib's settings for everyone, taken out of Settings' markup into the window (once). */
async function drawHousehold() {
  const box = document.getElementById('kib-set-house');
  if (!box) return;
  const { mayManageKib, loadKibExtras } = await import('./management/kib-access.js');
  const may = mayManageKib();
  const note = /** @type {HTMLElement | null} */ (box.querySelector('[data-kibset-only]'));
  if (note) note.hidden = may;
  const pane = document.getElementById(HOUSE_PANE);
  document.getElementById('mgmt-tab-ai-index')?.setAttribute('hidden', '');
  if (!pane) return;
  let more = document.getElementById('kib-more-mount'); // the settings Kib had only in its API (setui-b)
  if (!more) more = Object.assign(document.createElement('div'), { id: 'kib-more-mount', hidden: true });
  if (!may) {
    pane.style.display = 'none';
    more.hidden = true;
    return;
  }
  if (pane.parentElement !== box) box.appendChild(pane);
  box.appendChild(more); // after the pane
  pane.style.display = 'block';
  import('./kib-more.js').then((m) => m.renderKibMore(true)).catch(() => {});
  const ai = await import('./management/ai.js');
  if ('initAiKnowledgeEngine' in ai && typeof ai.initAiKnowledgeEngine === 'function') ai.initAiKnowledgeEngine();
  ai.fetchAndRenderAiStatus();
  loadKibExtras(HOUSE_PANE);
}

/**
 * Shows the settings in place of Ask and Search: For me, or Household (the first view of those who
 * manage Kib, when no view is asked for).
 * @param {string} [view] "me" or "house"
 * @returns {Promise<string>} the view shown
 */
export async function showKibSettings(view) {
  const win = document.getElementById(WIN_ID);
  if (!win) return '';
  const { mayManageKib } = await import('./management/kib-access.js');
  const v = view === 'me' || view === 'house' ? view : mayManageKib() ? 'house' : 'me';
  win.classList.add('is-settings');
  win.querySelector('[data-kibw="settings"]')?.setAttribute('aria-pressed', 'true');
  for (const sel of ['.kib-window-tabs', '.kib-window-body'])
    /** @type {HTMLElement | null} */ (win.querySelector(sel))?.setAttribute('hidden', '');
  /** @type {HTMLElement} */ (win.querySelector('#kib-settings')).hidden = false;
  win.querySelectorAll('[data-kibset]').forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.kibset === v;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  /** @type {HTMLElement} */ (win.querySelector('#kib-set-me')).hidden = v !== 'me';
  /** @type {HTMLElement} */ (win.querySelector('#kib-set-house')).hidden = v !== 'house';
  await (v === 'me' ? drawForMe() : drawHousehold()).catch(() => {});
  return v;
}

/** Back to Ask and Search. */
export function closeKibSettings() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  win.classList.remove('is-settings');
  win.querySelector('[data-kibw="settings"]')?.setAttribute('aria-pressed', 'false');
  for (const sel of ['.kib-window-tabs', '.kib-window-body']) win.querySelector(sel)?.removeAttribute('hidden');
  /** @type {HTMLElement} */ (win.querySelector('#kib-settings')).hidden = true;
  const open = /** @type {HTMLElement | null} */ (win.querySelector('[data-kib-tab].active'));
  showKibPane(open?.dataset.kibTab || 'mgmt-pane-ai-chat');
}

/** Takes Ask and Search out of Settings into the window (once). */
export function adoptPanes(win) {
  const body = win.querySelector('.kib-window-body');
  if (!body) return;
  for (const id of KIB_PANES) {
    const pane = document.getElementById(id);
    if (pane && pane.parentElement !== body) body.appendChild(pane);
    document.getElementById(id.replace('mgmt-pane-', 'mgmt-tab-'))?.setAttribute('hidden', '');
  }
}

/**
 * Says "Kib is turned off for you" before anyone types (AI 5): Who can use Kib may switch asking
 * or searching off for a role. The box and button of a switched-off pane are disabled.
 * @param {{ allowed?: boolean, search?: boolean } | null} me GET /api/ai/access/me
 */
export function markKibAccess(me) {
  const parts = [
    ['mgmt-pane-ai-chat', me?.allowed !== false, ['ai-chat-input', 'btn-ai-chat-send']],
    ['mgmt-pane-ai-rag', me?.search !== false, ['ai-visual-search-input', 'btn-ai-rag-ask']],
  ];
  for (const [paneId, on, controls] of parts) {
    const pane = document.getElementById(/** @type {string} */ (paneId));
    if (!pane) continue;
    let note = pane.querySelector(':scope > .kib-off-note');
    if (!on && !note) {
      note = document.createElement('p');
      note.className = 'kib-off-note';
      note.setAttribute('role', 'status');
      note.textContent = t(
        'kibw.off_for_you',
        'Kib is turned off for you. The person who runs this NAS can turn it on in Kib’s settings, under Household.'
      );
      pane.prepend(note);
    }
    if (on && note) note.remove();
    for (const id of /** @type {string[]} */ (controls)) {
      const el = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
      if (el) el.disabled = !on;
    }
  }
}

/** Shows one pane and marks its tab. */
export function showKibPane(pane) {
  for (const id of KIB_PANES) {
    const el = document.getElementById(id);
    if (el) el.style.display = id === pane ? (id === 'mgmt-pane-ai-chat' ? 'flex' : 'block') : 'none';
  }
  document.querySelectorAll('#kib-window [data-kib-tab]').forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.kibTab === pane;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  import('./management/ai.js')
    .then((ai) => {
      if ('initAiKnowledgeEngine' in ai && typeof ai.initAiKnowledgeEngine === 'function') ai.initAiKnowledgeEngine();
      ai.fetchAndRenderAiStatus();
      import('./management/kib-access.js').then((m) => m.loadKibExtras(pane)).catch(() => {}); // each person's Immich with Search
      if (pane === 'mgmt-pane-ai-chat') document.getElementById('ai-chat-input')?.focus();
      else ai.runAiVisualSearch(ai._getActiveAiSearchQuery() || null);
    })
    .catch(() => {});
}

/**
 * Opens the Kib window on Ask, Search or its settings (SETTINGS). Settings' markup is loaded first if
 * it is not yet, since the panes live there until the window takes them.
 * @param {string} [pane]
 */
export async function openKibWindow(pane = 'mgmt-pane-ai-chat') {
  await ensureManagementDom('mgmt-sec-ai');
  const win = ensureKibWindow();
  adoptPanes(win);
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.kib) dm.register('kib', win, '#i-kib', t('kibw.title', 'Kib')); // its one name, as in its header
    dm.restore('kib');
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  if (pane === SETTINGS) await showKibSettings();
  else {
    if (win.classList.contains('is-settings')) closeKibSettings();
    showKibPane(kibPane(pane));
  }
  api
    .get('/api/ai/access/me')
    .then(markKibAccess)
    .catch(() => {}); // unknown: leave it as it is
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  return win;
}

export function initKibWindow() {
  /** @type {any} */ (window).openKibWindow = openKibWindow;
}
