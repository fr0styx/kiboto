// The Kib window (kibcv-a, the KibChat, KibSettings and KibPhone boards): My chats down the left,
// then two tabs, Ask and Find photos and files, with Pin chat, More and the gear beside them; above
// the chat, what Kib can see. The gear opens Kib's own Settings: For me (every person) and Household
// (those who manage Kib), with every technical setting under one For experts row. The panes keep their
// markup and code: the window takes them out of Settings' markup the first time it needs them, so
// every handler the page code bound stays bound.
import { ensureManagementDom, ensureManagementSection } from '../management-dom.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { api } from '../api.js';
import { readSwr, writeSwr } from '../app-swr.js';
import { makeDraggable, bringToFront, toggleWindowMaximize } from './dock.js';
import { KibotoEventBus } from '../event-bus.js';
import { escapeHtml } from '../utils.js';
import { loadTexts, t } from '../i18n.js';
import { ki } from './kib-icons.js';
import { wireTablist } from './tab-a11y.js';
import { followKibChatFace } from './kib-chat-face.js';
import '../styles/kib-window.css';
import '../styles/ai-workspace-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('kib');
// the window's own sheet loads with this code

export const KIB_PANES = ['mgmt-pane-ai-chat', 'mgmt-pane-ai-rag'];
const WIN_ID = 'kib-window';
/** What openKibWindow is given to open the settings. */
export const SETTINGS = 'settings';
const HOUSE_PANE = 'mgmt-pane-ai-index';
const esc = (s) => escapeHtml(String(s));

/** Paperwork's pane (management/kib-paperwork.js), there only while the person has it on. */
const PAPER = 'kib-pane-paper';

/** The pane a link asks for, as the window shows it: photo search is part of Find photos and files. */
export function kibPane(pane) {
  if (pane === 'mgmt-pane-ai-visual' || pane === 'mgmt-pane-ai-rag') return 'mgmt-pane-ai-rag';
  if (pane === PAPER) return PAPER;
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
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) (how === 'close' ? dm.closeWindow : dm.minimize).call(dm, 'kib');
}

/** Opens the phone overflow sheet restoring all chat actions hidden with the desktop toolbar. */
export async function openKibMoreSheet(win = document.getElementById(WIN_ID)) {
  const [{ openMobileSheet }, aiMod, lookMod] = await Promise.all([
    import('../mobile-sheet.js'),
    import('./management/ai.js').catch(() => null),
    import('./kib-chat-look.js').catch(() => null),
  ]);
  const chat = typeof aiMod?.activeChat === 'function' ? aiMod.activeChat() : null;
  const hasChat = Boolean(chat?.id);
  const pinned = Boolean(chat?.pinned);
  const title =
    (hasChat && typeof aiMod?.shownTitle === 'function' ? aiMod.shownTitle(chat.title) : '') ||
    win?.querySelector?.('[data-kibw-title]')?.textContent?.trim() ||
    t('kibw.title', 'Kib');
  /** @type {Array<any>} */
  const items = [
    {
      id: 'kib-more-find',
      iconHref: '/zi-sprite.svg#zi-search',
      label: t('ai.tab_rag', 'Find photos and files'),
      onClick: () => void showKibPane('mgmt-pane-ai-rag'),
    },
  ];
  if (hasChat) {
    items.push(
      {
        id: 'kib-more-pin',
        iconHref: '/zi-sprite.svg#zi-pin',
        label: pinned ? t('kibc.unpin', 'Unpin chat') : t('kibc.pin', 'Pin chat'),
        onClick: () => void lookMod?.togglePin?.(win),
      },
      {
        id: 'kib-more-rename',
        iconHref: '/zi-sprite.svg#zi-pencil',
        label: t('mgmt.wallpaper_rename', 'Rename'),
        onClick: () => void lookMod?.runMenu?.('rename'),
      },
      {
        id: 'kib-more-md',
        iconHref: '/zi-sprite.svg#zi-download',
        label: t('ai.export_md', 'Export as Markdown (.md)'),
        onClick: () => void lookMod?.runMenu?.('md'),
      },
      {
        id: 'kib-more-json',
        iconHref: '/zi-sprite.svg#zi-file-text',
        label: t('ai.export_json', 'Export as JSON (.json)'),
        onClick: () => void lookMod?.runMenu?.('json'),
      }
    );
  }
  items.push({
    id: 'kib-more-settings',
    iconHref: '/zi-sprite.svg#zi-sliders-horizontal',
    label: t('kibw.customize', 'Customize Kib'),
    onClick: () => void showKibSettings(),
  });
  if (hasChat) {
    items.push(
      {
        id: 'kib-more-clear',
        iconHref: '/zi-sprite.svg#zi-brush-cleaning',
        label: t('ai.chat_clear_btn', 'Clear chat'),
        destructive: true,
        onClick: () => void lookMod?.runMenu?.('clear'),
      },
      {
        id: 'kib-more-delete',
        iconHref: '/zi-sprite.svg#zi-trash-2',
        label: t('kibc.delete_chat', 'Delete this chat'),
        destructive: true,
        onClick: () => void lookMod?.runMenu?.('delete'),
      }
    );
  }
  openMobileSheet({ title, items });
}

/** Syncs Kib's single unified phone Top App Bar (no duplicate .kibw-phone-top row). */
export function syncKibPhoneHeader(win = document.getElementById(WIN_ID)) {
  if (!document.body.classList.contains('phone-shell') || !win || !win.classList.contains('open')) return;
  const shell = /** @type {any} */ (globalThis).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  if (win.classList.contains('is-settings')) {
    shell.setHeader({
      pageId: WIN_ID,
      title: t('setb.kib_settings', 'Kib settings'),
      onBack: () => closeKibSettings(),
    });
    return;
  }
  if (win.classList.contains('is-find')) {
    shell.setHeader({
      pageId: WIN_ID,
      title: t('ai.tab_rag', 'Find photos and files'),
      onBack: () => void showKibPane('mgmt-pane-ai-chat'),
    });
    return;
  }
  if (win.classList.contains('is-paper')) {
    shell.setHeader({
      pageId: WIN_ID,
      title: t('kibw.paperwork', 'Paperwork'),
      onBack: () => void showKibPane('mgmt-pane-ai-chat'),
    });
    return;
  }
  const chatTitle = win.querySelector('[data-kibw-title]')?.textContent?.trim() || '';
  shell.setHeader({
    pageId: WIN_ID,
    title: chatTitle || t('kibw.title', 'Kib'),
    actions: [
      {
        id: 'kib-chats',
        iconHref: '/zi-sprite.svg#zi-message-circle',
        ariaLabel: t('kibc.my_chats', 'My chats'),
        onClick: () => {
          import('./management/ai.js').then((m) => m.toggleAiSidebar?.()).catch(() => {});
        },
      },
      {
        id: 'kib-new',
        iconHref: '/zi-sprite.svg#zi-plus',
        ariaLabel: t('ai.new_chat', 'New chat'),
        onClick: () => {
          import('./management/ai.js').then((m) => m.createNewAiConversation?.()).catch(() => {});
        },
      },
      {
        id: 'kib-more',
        iconHtml: ki('more', 18),
        ariaLabel: t('kibc.more', 'More for this chat'),
        onClick: () => void openKibMoreSheet(win),
      },
    ],
  });
}

/** A round icon button of the window's own rows. */
const iconBtn = (act, icon, key, words, extra = '') =>
  `<button type="button" class="kibw-ico" data-kibw="${act}" title="${esc(t(key, words))}" aria-label="${esc(t(key, words))}" data-i18n-title="${key}" data-i18n-aria-label="${key}"${extra}>${icon}</button>`;

/** The row above the chat: the two tabs, Pin chat, More and the gear (the KibChat board). */
function topRowHtml() {
  const tab = (pane, key, words) =>
    `<button type="button" class="kibw-tab" role="tab" aria-selected="false" data-kib-tab="${pane}" data-i18n="${key}">${esc(t(key, words))}</button>`;
  return `<div class="kibw-top">
      <div class="kib-window-tabs kibw-tabs" role="tablist" aria-label="${esc(t('kibw.title', 'Kib'))}">
        ${tab('mgmt-pane-ai-chat', 'kibc.tab_ask', 'Ask')}${tab('mgmt-pane-ai-rag', 'ai.tab_rag', 'Find photos and files')}
      </div>
      <span class="kibw-grow"></span>
      <button type="button" class="kibw-sec" data-kibw="pin" aria-pressed="false" data-chat-only>${ki('pin')}<span>${esc(t('kibc.pin', 'Pin chat'))}</span></button>
      <div class="kibw-more-wrap" data-chat-only>
        ${iconBtn('more', ki('more'), 'kibc.more', 'More for this chat', ' aria-haspopup="menu" aria-expanded="false"')}
        <div class="kibw-menu" role="menu" hidden>
          <button type="button" class="kibw-menu-item" role="menuitem" data-kibw-menu="rename">${esc(t('mgmt.wallpaper_rename', 'Rename'))}</button>
          <button type="button" class="kibw-menu-item" role="menuitem" data-kibw-menu="md">${esc(t('ai.export_md', 'Export as Markdown (.md)'))}</button>
          <button type="button" class="kibw-menu-item" role="menuitem" data-kibw-menu="json">${esc(t('ai.export_json', 'Export as JSON (.json)'))}</button>
          <button type="button" class="kibw-menu-item" role="menuitem" data-kibw-menu="clear">${esc(t('ai.chat_clear_btn', 'Clear chat'))}</button>
          <button type="button" role="menuitem" class="is-danger" data-kibw-menu="delete">${esc(t('kibc.delete_chat', 'Delete this chat'))}</button>
        </div>
      </div>
      ${iconBtn('customize', ki('palette', 18), 'kibw.customize', 'Customize Kib')}
      ${iconBtn('settings', ki('gear', 18), 'setb.kib_settings', 'Kib settings', ' aria-pressed="false"').replace('class="kibw-ico"', 'class="kibw-ico kibw-gear"')}
    </div>`;
}

/** A phone's row: My chats, Kib with the chat's title, New chat and the settings (KibPhone board). */
function phoneRowHtml() {
  return `<div class="kibw-phone-top">
      ${iconBtn('chats', ki('menu', 20), 'kibc.my_chats', 'My chats')}
      <span class="kibw-phone-name"><span class="kibw-phone-kib">${ki('spark', 18)}${esc(t('kibw.title', 'Kib'))}</span><span class="kibw-phone-chat" data-kibw-title></span></span>
      ${iconBtn('new', ki('plus', 20), 'ai.new_chat', 'New chat')}
      ${iconBtn('phone-settings', ki('sliders', 20), 'setb.kib_settings', 'Kib settings')}
    </div>`;
}

/** Puts the window in the page once, with its rows and buttons. */
/** The spark of Kib's header. */
const sparkHtml = () => ki('spark');

export function ensureKibWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  document.body.insertAdjacentHTML(
    'beforeend',
    `
    <div id="kib-window" class="os-window kib-window" role="dialog" aria-labelledby="kib-window-title" style="display:none">
      <div class="os-window-header">
        <div class="os-window-title"><span class="kibw-spark">${sparkHtml()}</span><span id="kib-window-title" data-i18n="kibw.title">${escapeHtml(t('kibw.title', 'Kib'))}</span></div>
        <div class="os-window-controls">
          <button class="win-btn min-btn" data-kibw="min" title="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-title="window.minimize" aria-label="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-aria-label="window.minimize"></button>
          <button class="win-btn max-btn" data-kibw="max" title="${escapeHtml(t('ui.maximize', 'Maximize'))}" data-i18n-title="ui.maximize" aria-label="${escapeHtml(t('ui.maximize', 'Maximize'))}" data-i18n-aria-label="ui.maximize"></button>
          <button class="win-btn close-btn" data-kibw="close" title="${escapeHtml(t('diagnostics.close_btn', 'Close'))}" data-i18n-title="diagnostics.close_btn" aria-label="${escapeHtml(t('diagnostics.close_btn', 'Close'))}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="kibw-app">
        <div class="kibw-side"></div>
        <div class="kibw-main">
          ${phoneRowHtml()}
          ${topRowHtml()}
          <section class="kibw-sees" id="kib-sees" aria-label="${esc(t('kibc.sees_label', 'What Kib can see'))}" data-i18n-aria-label="kibc.sees_label" data-chat-only hidden></section>
          <div class="kib-window-body"></div>
        </div>
      </div>
      <div id="kib-settings" class="kibw-settings" hidden></div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  bindWindow(win);
  makeDraggable(win, win.querySelector('.os-window-header'), 'kib');
  win.addEventListener('mousedown', () => bringToFront(win));
  // the phone's own Back: Kib's settings or Find/Paperwork go back to Ask chat first
  /** @type {any} */ (win).pageBack = () => {
    if (win?.classList.contains('is-settings')) {
      closeKibSettings();
      return true;
    }
    if (win?.classList.contains('is-find') || win?.classList.contains('is-paper')) {
      void showKibPane('mgmt-pane-ai-chat');
      return true;
    }
    return false;
  };
  return win;
}

/** The window's own buttons. */
function bindWindow(win) {
  const on = (act, fn) => win.querySelector(`[data-kibw="${act}"]`)?.addEventListener('click', fn);
  on('min', () => hide(win, 'min'));
  on('close', () => hide(win, 'close'));
  on('max', () => toggleWindowMaximize(win, 'kib'));
  const gear = () => (win.classList.contains('is-settings') ? closeKibSettings() : showKibSettings());
  on('customize', async () => {
    await Promise.all([
      Promise.resolve(/** @type {any} */ (window).openManagementSection?.('settings/you/look')),
      ensureManagementSection('mgmt-sec-wallpaper').catch(() => {}),
    ]);
    const card = document.getElementById('mgmt-pane-kib-look');
    if (card) {
      card.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      card.classList.remove('is-highlighted');
      void card.offsetWidth;
      card.classList.add('is-highlighted');
      setTimeout(() => card.classList.remove('is-highlighted'), 1600);
    }
    KibotoEventBus.emit('kib:focus-look');
  });
  on('settings', gear);
  on('phone-settings', gear);
  win
    .querySelectorAll('[data-kib-tab]')
    .forEach((b) =>
      b.addEventListener('click', () => showKibPane(/** @type {HTMLElement} */ (b).dataset.kibTab || ''))
    );
  win.addEventListener('click', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('[data-kibw="back"]')) closeKibSettings();
    const link = /** @type {HTMLElement} */ (e.target).closest('[data-kib-tab-link]');
    if (link) showKibPane(/** @type {HTMLElement} */ (link).dataset.kibTabLink || '');
  });
  // arrow keys, Home and End between Ask and Find photos and files (A11-UX-24)
  wireTablist(/** @type {HTMLElement | null} */ (win.querySelector('.kibw-tabs')));
  import('./kib-chat-look.js').then((m) => m.bindChatRow(win)).catch(() => {});
}

/** For me, as the gear's tests and older links know it (the words now live in kib-settings.js). */
export function forMeHtml(me, state = '') {
  const line = (on, yes, no) => `<li>${esc(on ? yes : no)}</li>`;
  return `${state ? `<p class="kibw-set-state" role="status">${esc(state)}</p>` : ''}
    <ul class="kibw-set-can">
      ${line(me?.allowed !== false, t('setb.kib_can_ask', 'You can ask Kib.'), t('setb.kib_no_ask', 'Asking Kib is turned off for you.'))}
      ${line(me?.search !== false, t('setb.kib_can_search', 'You can search your files and photos with Kib.'), t('setb.kib_no_search', 'Searching with Kib is turned off for you.'))}
    </ul>`;
}

/**
 * Household's old settings, taken out of Settings' markup into For experts (once), with the settings
 * Kib had only in its API after them. Only for those who manage Kib.
 * @param {HTMLElement} box where For experts keeps them
 */
export async function adoptExperts(box) {
  const pane = document.getElementById(HOUSE_PANE);
  document.getElementById('mgmt-tab-ai-index')?.setAttribute('hidden', '');
  if (!pane) return;
  let more = document.getElementById('kib-more-mount'); // the settings Kib had only in its API (setui-b)
  if (!more) more = Object.assign(document.createElement('div'), { id: 'kib-more-mount', hidden: true });
  if (pane.parentElement !== box) box.appendChild(pane);
  box.appendChild(more); // after the pane
  pane.style.display = 'block';
  const { loadKibExtras } = await import('./management/kib-access.js');
  import('./kib-more.js').then((m) => m.renderKibMore(true)).catch(() => {});
  const ai = await import('./management/ai.js');
  if ('initAiKnowledgeEngine' in ai && typeof ai.initAiKnowledgeEngine === 'function') ai.initAiKnowledgeEngine();
  ai.fetchAndRenderAiStatus();
  loadKibExtras(HOUSE_PANE);
}

/**
 * Shows the settings in place of the chat: one page with For me, then Household for those who manage
 * Kib; a view asked for ("me", "house") is scrolled to.
 * @param {string} [view] "me" or "house"
 * @returns {Promise<string>} the view shown
 */
export async function showKibSettings(view) {
  const win = document.getElementById(WIN_ID);
  if (!win) return '';
  const { mayManageKib } = await import('./management/kib-access.js');
  const may = mayManageKib();
  const v = view === 'house' && may ? 'house' : 'me';
  win.classList.add('is-settings');
  win.querySelectorAll('[data-kibw="settings"], [data-kibw="phone-settings"]').forEach((b) => {
    b.setAttribute('aria-pressed', 'true');
  });
  /** @type {HTMLElement} */ (win.querySelector('.kibw-app')).hidden = true;
  const box = /** @type {HTMLElement} */ (win.querySelector('#kib-settings'));
  box.hidden = false;
  syncKibPhoneHeader(win);
  const m = await import('./kib-settings.js');
  await m.drawKibSettings(box, { may, view: v }).catch(() => {});
  return v;
}

/** Back to the chat or Find photos and files. */
export function closeKibSettings() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  win.classList.remove('is-settings');
  win.querySelectorAll('[data-kibw="settings"], [data-kibw="phone-settings"]').forEach((b) => {
    b.setAttribute('aria-pressed', 'false');
  });
  /** @type {HTMLElement} */ (win.querySelector('.kibw-app')).hidden = false;
  /** @type {HTMLElement} */ (win.querySelector('#kib-settings')).hidden = true;
  const open = /** @type {HTMLElement | null} */ (win.querySelector('[data-kib-tab][aria-selected="true"]'));
  showKibPane(open?.dataset.kibTab || 'mgmt-pane-ai-chat');
  syncKibPhoneHeader(win);
}

/** Takes the chat, Find photos and files and My chats out of Settings into the window (once). */
export function adoptPanes(win) {
  const body = win.querySelector('.kib-window-body');
  if (!body) return;
  for (const id of KIB_PANES) {
    const pane = document.getElementById(id);
    if (pane && pane.parentElement !== body) body.appendChild(pane);
    document.getElementById(id.replace('mgmt-pane-', 'mgmt-tab-'))?.setAttribute('hidden', '');
  }
  const side = win.querySelector('.kibw-side');
  const chats = document.getElementById('ai-chat-sidebar');
  if (side && chats && chats.parentElement !== side) side.appendChild(chats);
  // Find's recent searches and Immich go down the left, its chosen file to the right (KibFind
  // board); a phone keeps both in the tab, the side under the results and the file as a page over them
  const phone = document.body.classList.contains('phone-shell');
  const find = document.getElementById('mgmt-pane-ai-rag');
  const recent = document.getElementById('kibf-side');
  const preview = document.getElementById('ai-preview-inspector-pane');
  if (recent && side && !phone && recent.parentElement !== side) side.appendChild(recent);
  const app = win.querySelector('.kibw-app');
  if (preview && app && !phone && preview.parentElement !== app) app.appendChild(preview);
  if (phone && find && recent && recent.parentElement !== find) find.appendChild(recent);
}

/**
 * Says "Kib is turned off for you" before anyone types (AI 5): Who may use Kib may switch asking
 * or searching off for a person or a role. The box and button of a switched-off pane are disabled.
 * @param {{ allowed?: boolean, search?: boolean } | null} me GET /api/ai/access/me
 */
export function markKibAccess(me) {
  const parts = [
    ['mgmt-pane-ai-chat', me?.allowed !== false, ['ai-chat-input', 'btn-ai-chat-send']],
    ['mgmt-pane-ai-rag', me?.search !== false, ['ai-rag-query-input', 'btn-ai-rag-ask']],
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
        'Kib is turned off for you. The person who runs this Kiboto can turn it on in Kib’s settings, under Household.'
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

/** Paperwork's tab and pane follow the person's own switch; nothing loads while it is off. */
export function syncKibPaper(win = document.getElementById(WIN_ID)) {
  if (!win) return Promise.resolve(false);
  const on = /** @type {any} */ (globalThis).kibotoUser?.preferences?.kib?.paperwork === true;
  if (!on && !win.querySelector(`[data-kib-tab="${PAPER}"]`)) return Promise.resolve(false);
  return import('./management/kib-paperwork.js').then((m) => m.syncPaperTab(win, showKibPane)).catch(() => false);
}

function markTabs(pane) {
  for (const id of [...KIB_PANES, PAPER]) {
    const el = document.getElementById(id);
    if (el) el.style.display = id === pane ? 'flex' : 'none';
  }
  const win = document.getElementById(WIN_ID);
  win?.classList.toggle('is-find', pane === 'mgmt-pane-ai-rag');
  win?.classList.toggle('is-paper', pane === PAPER);
  document.querySelectorAll('#kib-window [data-kib-tab]').forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.kibTab === pane;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  document.getElementById('kib-phone-paper')?.setAttribute('aria-pressed', pane === PAPER ? 'true' : 'false');
  syncKibPhoneHeader(win);
}

/** Shows one pane and marks its tab; My chats, Pin chat, More and what Kib can see go with Ask.
 * @param {string} pane
 * @param {{ query?: string } | null} [opts]
 */
export async function showKibPane(pane, opts = null, preloadedAi = null) {
  if (pane === PAPER) {
    const on = await syncKibPaper();
    if (!on) return showKibPane('mgmt-pane-ai-chat', opts, preloadedAi);
    markTabs(PAPER);
    import('./management/kib-paperwork.js').then((m) => m.drawPaperwork()).catch(() => {});
    return;
  }
  markTabs(pane);
  try {
    const ai = preloadedAi || (await import('./management/ai.js'));
    if ('initAiKnowledgeEngine' in ai && typeof ai.initAiKnowledgeEngine === 'function') ai.initAiKnowledgeEngine();
    ai.fetchAndRenderAiStatus();
    import('./management/kib-access.js').then((m) => m.loadKibExtras(pane)).catch(() => {}); // each person's Immich with Search
    const q = String(opts?.query || '').trim();
    if (pane === 'mgmt-pane-ai-chat') {
      const chatInput = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-chat-input'));
      if (q) {
        if (chatInput) chatInput.value = q;
        void ai.sendAiChatMessage(q);
      } else if (!document.body.classList.contains('phone-shell')) {
        chatInput?.focus();
      }
    } else {
      const ragInput = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
      if (q && ragInput) ragInput.value = q;
      ai.runAiVisualSearch(q || undefined);
    }
  } catch {
    // AI module unavailable
  }
}

/**
 * Attaches paper context to Kib's chat input with a dismissible chip and prefilled prompt.
 * @param {{ paperId?: string, title?: string, sender?: string, docDate?: string, amount?: number|string|null, currency?: string, ocrSnippet?: string }} ctx
 */
function applyPaperContext(ctx) {
  const input = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ai-chat-input'));
  document.getElementById('ai-chat-paper-ctx')?.remove();
  if (!ctx || !input) return;
  const title = String(ctx.title || '').trim();
  const label = title || t('ppr.untitled', 'Document');
  const chip = document.createElement('div');
  chip.id = 'ai-chat-paper-ctx';
  chip.className = 'ai-chat-focus';
  const span = document.createElement('span');
  span.textContent = t('ppr.kib_ctx_chip', 'About paper: {title}', { title: label });
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'win-btn close-btn';
  closeBtn.setAttribute('aria-label', t('ppr.kib_ctx_clear', 'Clear paper context'));
  closeBtn.addEventListener('click', () => chip.remove());
  chip.append(span, closeBtn);
  (input.closest('div') || input).insertAdjacentElement('beforebegin', chip);

  const meta = [];
  if (ctx.sender) meta.push(`${t('ppr.field_sender', 'Sender')}: ${ctx.sender}`);
  if (ctx.docDate) meta.push(`${t('ppr.field_doc_date', 'Document date')}: ${ctx.docDate}`);
  if (ctx.amount !== null && ctx.amount !== undefined && String(ctx.amount) !== '') {
    meta.push(`${t('ppr.field_amount', 'Amount')}: ${ctx.amount}${ctx.currency ? ` ${ctx.currency}` : ''}`);
  }
  const snippet = String(ctx.ocrSnippet || '')
    .trim()
    .slice(0, 600);
  const lines = [t('ppr.kib_prompt_intro', 'Please help me understand this paper: "{title}".', { title: label })];
  if (meta.length) lines.push(meta.join(' · '));
  if (snippet) lines.push(`${t('ppr.kib_prompt_excerpt', 'Excerpt')}:\n${snippet}`);
  input.value = lines.join('\n');
  if (!document.body.classList.contains('phone-shell')) input.focus();
}

function seedKibMemoryCache() {
  const listEl = document.getElementById('ai-chat-threads-list');
  const cachedConvs = readSwr('kib:conversations', undefined, { memoryOnly: true })?.data;
  if (listEl && !listEl.childElementCount && Array.isArray(cachedConvs) && cachedConvs.length) {
    listEl.innerHTML = cachedConvs
      .slice(0, 20)
      .map((c) => `<div class="ai-thread-item" data-conv-id="${esc(c.id || '')}">${esc(c.title || '')}</div>`)
      .join('');
  }
}

/**
 * Opens the Kib window on Ask, Find photos and files or its settings (SETTINGS). Settings' markup is
 * loaded first if it is not yet, since the panes live there until the window takes them.
 * @param {string} [pane]
 * @param {{ query?: string, paperContext?: { paperId?: string, title?: string, sender?: string, docDate?: string, amount?: number|string|null, currency?: string, ocrSnippet?: string } } | null} [opts]
 */
export async function openKibWindow(pane = 'mgmt-pane-ai-chat', opts = null) {
  const accessPromise = api.get('/api/ai/access/me').catch(() => null);
  const aiPromise = import('./management/ai.js').catch(() => null);
  const lookPromise = import('./kib-chat-look.js').catch(() => null);
  readSwr('kib:status');
  const convPromise = api
    .get('/api/ai/conversations')
    .then((res) => {
      const convs = Array.isArray(res?.conversations) ? res.conversations : [];
      writeSwr('kib:conversations', convs, { memoryOnly: true });
      return convs;
    })
    .catch(() => null);
  const statusPromise = api
    .get('/api/media/status')
    .then((res) => {
      if (res) writeSwr('kib:status', res);
      return res;
    })
    .catch(() => null);

  await ensureManagementDom('mgmt-sec-ai');
  const win = ensureKibWindow();
  adoptPanes(win);
  seedKibMemoryCache();
  followKibChatFace(win); // the person's own mascot in the empty chat, as in the dock
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.kib?.el) dm.register('kib', win, '#i-kib', t('kibw.title', 'Kib')); // its one name, as in its header
    dm.restore('kib');
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  // on a phone the Kib row says it already, under the phone's own page bar (KibPhone board); the
  // attribute, as the phone layout forces the header on
  const head = /** @type {HTMLElement | null} */ (win.querySelector(':scope > .os-window-header'));
  if (head) head.hidden = document.body.classList.contains('phone-shell');
  const [, aiMod] = await Promise.all([syncKibPaper(win), aiPromise]);
  if (pane === SETTINGS) await showKibSettings();
  else {
    if (win.classList.contains('is-settings')) closeKibSettings();
    await showKibPane(kibPane(pane), opts, aiMod);
    if (opts?.paperContext && kibPane(pane) === 'mgmt-pane-ai-chat') {
      applyPaperContext(opts.paperContext);
    }
  }
  accessPromise.then((me) => {
    if (me) markKibAccess(me);
  });
  lookPromise.then((m) => m?.refreshChatLook?.(win)).catch(() => {});
  void convPromise;
  void statusPromise;
  applyPendingAppState('kib');
  syncKibPhoneHeader(win);
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  return win;
}

export function initKibWindow() {
  /** @type {any} */ (window).openKibWindow = openKibWindow;
}
let _kibTrackedConvId = '';
KibotoEventBus.on?.('kib:chat', (payload) => {
  _kibTrackedConvId = payload?.id ? String(payload.id) : '';
  const win = document.getElementById(WIN_ID);
  if (win) {
    const titleEl = win.querySelector('[data-kibw-title]');
    if (titleEl && typeof payload?.title === 'string') titleEl.textContent = payload.title;
    syncKibPhoneHeader(win);
  }
});
KibotoEventBus.on?.('kib:title-updated', () => {
  syncKibPhoneHeader();
});

setStateHooks('kib', {
  serializeState: () => {
    const win = document.getElementById(WIN_ID);
    const activeTab = /** @type {HTMLElement | null} */ (win?.querySelector('[data-kib-tab][aria-selected="true"]'));
    const pane = win?.classList?.contains('is-settings') ? SETTINGS : activeTab?.dataset?.kibTab || 'mgmt-pane-ai-chat';
    const findEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
    const findQ = String(findEl?.value || '')
      .trim()
      .slice(0, 120);
    return { v: 1, pane, convId: _kibTrackedConvId, findQ };
  },
  restoreState: async (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.pane === 'string' && snap.pane) {
      if (snap.pane === SETTINGS) await showKibSettings();
      else showKibPane(kibPane(snap.pane));
    }
    if (typeof snap.findQ === 'string' && snap.findQ) {
      const findEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
      if (findEl) findEl.value = snap.findQ.slice(0, 120);
    }
    if (typeof snap.convId === 'string' && snap.convId) {
      _kibTrackedConvId = snap.convId;
      import('./management/ai.js').then((ai) => ai.selectAiConversation?.(snap.convId)).catch(() => {});
    }
  },
});
