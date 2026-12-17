import { ensureResponsiveStyles } from '../device.js';
/**
 * Phone mode (UX-13): on a phone, a launcher of big tiles, one full-screen page at a time with
 * a Back button, and tabs at the bottom instead of desktop windows and a dock.
 *
 * The launcher is the layer under every page and the desktop (widgets, icons, dock) is hidden,
 * so closing a page never shows the desktop, however long its close animation takes. Back and
 * the tabs follow the open pages through a MutationObserver (no polling).
 *
 * The launcher opens with how the server is doing (UX-15): the same summary as the Overview
 * ("Everything is fine", or what needs attention with a button to open it), then the live
 * numbers and the person's desktop widgets (Home). The Settings tab shows the same layer with
 * every section as a tile instead.
 */
import { escapeHtml } from '../utils.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { ROUTES } from '../router.js';
import { KibotoEventBus } from '../event-bus.js';
import { watchDom } from '../dom-watch.js';
import { COMPACT_QUERY, PHONE_QUERY, SHORT_TOUCH_QUERY, TABLET_SHELL_QUERY, isPhone, shellKind } from '../device.js';
import { api } from '../api.js';
// the status box is drawn by the Overview's own code, loaded when a box is drawn: it was part of
// every first page load, on a desktop too (SET-12)
const overview = () => import('./management/overview.js');
import { announceChange } from '../a11y.js';
import { hideUnusable } from '../route-access.js';
import { formatFixed } from '../format.js';
import { readHints } from '../boot-hints.js';
import { openPhoneApps, setStartPrefetcher, warmPhoneApps } from './start/start-button.js';
import { triggerHaptic } from '../haptics.js';
import { prefetchWindow } from '../lazy-windows.js';

setStartPrefetcher(prefetchWindow);
import { prefetchManagementSection } from '../management-dom.js';

const PAGE_SELECTOR =
  '.os-window, .file-manager-window, #management-window, #notif-center-panel, #containers-manager-window, #phone-alerts-page';
// A page on its way out (or hidden by a utility class) is not open any more
const CLOSING =
  /(?:^|\s)(window-closing|closing|window-minimized|is-closing|minimized|hidden|d-none|is-hidden)(?:\s|$)/;

export const TILES = () => [
  // the apps by their one name (app-registry.js); the tab bar below uses File Explorer's short name
  ['files', t('dock.file_manager', 'Files'), '#i-storage', 'dock.file_manager'],
  // the Photos and Videos apps, as their desktop icons (for the roles that may open them: route-access.js)
  ['photos', t('photos.title', 'Photos'), '#i-camera', 'photos.title'],
  ['videos', t('vapp.title', 'Cinema'), '#i-video', 'vapp.title'],
  ['apps', t('dock.containers', 'Apps'), '#i-chip', 'dock.containers'],
  ['ask', t('kibw.title', 'Kib'), '#i-kib', 'kibw.title'], // the Kib window, for every role that may use Kib (AI 5)
  // every group of Settings as a list with its status line, a page and Back to the list (setui-c)
  ['overview', t('setc.all_settings', 'All settings'), '#i-grid', 'setc.all_settings'],
  ['storage', t('mgmt.sidebar_storage', 'Storage'), '#i-disk', 'mgmt.sidebar_storage'],
  ['shares', t('mgmt.sidebar_shared_folders', 'Shared folders'), '#i-net', 'mgmt.sidebar_shared_folders'],
  ['backup', t('mgmt.sidebar_backup', 'Backup'), '#i-save', 'mgmt.sidebar_backup'],
  ['users', t('mgmt.sidebar_people', 'People'), '#i-users', 'mgmt.sidebar_people'],
  ['away', t('mgmt.sidebar_away', 'Away from home'), '#i-globe', 'mgmt.sidebar_away'],
  ['ai', t('phone.kib_settings', 'Kib Settings'), '#i-management', 'phone.kib_settings'],
  ['appearance', t('mgmt.sidebar_appearance', 'Appearance'), '#i-screen', 'mgmt.sidebar_appearance'], // every page within two taps on a phone (Overview 7a)
  ['calendar', t('mgmt.sidebar_calendar', 'Calendar'), '#i-calendar', 'mgmt.sidebar_calendar'],
  ['power', t('mgmt.sidebar_ups', 'Power'), '#i-bolt', 'mgmt.sidebar_ups'],
  ['network', t('mgmt.sidebar_network', 'Network'), '#i-net', 'mgmt.sidebar_network'],
  ['hardware', t('mgmt.sidebar_hardware', 'Hardware'), '#i-fan', 'mgmt.sidebar_hardware'],
  ['vms', t('dock.vm_manager', 'Machines'), '#i-vm', 'dock.vm_manager'], // the VM window
  ['performance', t('mgmt.sidebar_activity', 'Performance'), '#i-cpu', 'mgmt.sidebar_activity'],
  // General opens General (it opened Security through #/settings)
  ['general', t('mgmt.sidebar_general', 'General'), '#i-sliders', 'mgmt.sidebar_general'],
];

const TABS = () => [
  ['home', t('phone.home', 'Home'), '#i-grid', 'phone.home'],
  ['files', t('mgmt.sidebar_files', 'Files'), '#i-storage', 'mgmt.sidebar_files'], // File Explorer's shortTitle
  // All apps (the Start menu's list), for everyone; App Center is one of its entries
  ['all', t('stm.ph_tab', 'All apps'), '#i-chip', 'stm.ph_tab'],
  ['alerts', t('phone.alerts', 'Alerts'), '#i-bell', 'phone.alerts'],
  // Settings' shortTitle: "Einstellungen" is wider than a fifth of a 360 px screen
  ['settings', t('phone.tab_settings', 'Settings'), '#i-shield', 'phone.tab_settings'],
];

// What each tab opens (alerts: the history, where what is new and unread is on top; home, settings
// and all: the launcher's views)
const TAB_ROUTES = { files: 'files' };
let launcherView = 'home';

function syncLauncherInert(launcher, view) {
  if (!launcher) return;
  for (const c of launcher.children) {
    const cl = c.classList;
    const on =
      view === 'settings'
        ? cl.contains('phone-settings')
        : view === 'all'
          ? cl.contains('phone-all')
          : !cl.contains('phone-settings') && !cl.contains('phone-all');
    c.toggleAttribute('inert', !on);
    if ('inert' in c) /** @type {HTMLElement} */ (c).inert = !on;
  }
}

/** Home (status and widgets), Settings (every section as a tile) or All apps (start-phone.js). */
function showView(view) {
  launcherView = view;
  const launcher = document.getElementById('phone-launcher');
  if (!launcher) return;
  launcher.dataset.view = view;
  syncLauncherInert(launcher, view);
  launcher.scrollTop = 0;
}

let loadingTimer = 0;
let awaitTimer = 0;
let navGen = 0;
let navTarget = 'launcher';

function ensureLoadingShell(shell = document.getElementById('phone-shell')) {
  if (!shell) return null;
  let el = document.getElementById('phone-loading-shell');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'phone-loading-shell';
  el.className = 'phone-loading-shell';
  el.setAttribute('role', 'status');
  el.setAttribute('aria-live', 'polite');
  el.setAttribute('aria-busy', 'true');
  el.hidden = true;
  el.innerHTML =
    '<h2 class="phone-loading-title"></h2><div class="phone-loading-rows"><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span></div>';
  shell.insertBefore(el, shell.querySelector('#phone-tabs'));
  return el;
}

export function showLoadingShell(label = '') {
  const el = ensureLoadingShell();
  if (!el) return;
  const h = el.querySelector('.phone-loading-title');
  if (h) h.textContent = String(label || '').trim() || t('common.loading', 'Loading…');
  el.hidden = false;
  clearTimeout(loadingTimer);
  loadingTimer = /** @type {any} */ (setTimeout(hideLoadingShell, PAGE_WAIT_MS));
}

function scheduleAwaitFallback() {
  clearTimeout(awaitTimer);
  awaitTimer = /** @type {any} */ (setTimeout(schedule, PAGE_WAIT_MS + 50));
}

function runRouteSafe(fn, gen) {
  const beforePage = topPage();
  const abort = () => {
    if (gen !== navGen) return;
    awaitingPage = 0;
    hideLoadingShell();
    schedule();
  };
  try {
    Promise.resolve(fn?.())
      .then((res) => {
        if (gen !== navGen) {
          if (navTarget === 'launcher') {
            const nowPage = topPage();
            if (nowPage && nowPage !== beforePage) {
              closeAllPages();
              schedule();
            }
          }
          return;
        }
        if (res === false) abort();
      })
      .catch(abort);
  } catch {
    abort();
  }
}

export function hideLoadingShell() {
  clearTimeout(loadingTimer);
  loadingTimer = 0;
  const el = document.getElementById('phone-loading-shell');
  if (el) el.hidden = true;
}

/** Speculatively warms lazy chunks on pointerdown without opening or mutating state. */
export function prefetchRoute(route) {
  if (!route) return;
  const p = prefetchWindow(route);
  if (p) {
    p.catch?.(() => {});
    return;
  }
  prefetchWindow('management-window')?.catch?.(() => {});
  prefetchManagementSection(route).catch(() => {});
}

// The desktop's widget layer lives on Home while the phone shell is on, and goes back after
let widgetsHome = null;
function adoptWidgets(on) {
  const w = document.getElementById('desktop-widgets-container');
  const slot = document.getElementById('phone-widgets');
  if (!w) return;
  if (on && slot && w.parentElement !== slot) {
    widgetsHome = { parent: w.parentElement, next: w.nextSibling };
    slot.appendChild(w);
  } else if (!on && widgetsHome && w.parentElement === slot) {
    const { parent, next } = widgetsHome;
    parent.insertBefore(w, next && next.parentNode === parent ? next : null);
    widgetsHome = null;
  }
}

export function statusHtml() {
  // data-i18n: built before the language has loaded, the labels still follow it
  const cell = (key, label, i18n) =>
    `<div class="phone-stat"><span class="phone-stat-label" data-i18n="${i18n}">${escapeHtml(label)}</span><span class="phone-stat-val" data-phone-stat="${key}" data-live>–</span></div>`;
  return `<section class="phone-status" aria-label="${escapeHtml(t('phone.status', 'System status'))}" data-i18n-aria-label="phone.status">${[
    cell('cpu', t('phone.cpu', 'CPU'), 'phone.cpu'),
    cell('ram', t('phone.ram', 'Memory'), 'phone.ram'),
    cell('storage', t('mgmt.sidebar_storage', 'Storage'), 'mgmt.sidebar_storage'),
    cell('net', t('phone.network_now', 'Network'), 'phone.network_now'),
  ].join('')}</section>`;
}

export function launcherHtml() {
  // the server's own status, live like the numbers (data-live)
  const health = `<section class="phone-health" aria-label="${escapeHtml(t('overview.status_label', 'Status'))}" data-i18n-aria-label="overview.status_label" data-live hidden></section>`;
  const title = `<h2 id="phone-settings-title" class="phone-settings-title" data-i18n="mgmt.sidebar_system">${escapeHtml(t('mgmt.sidebar_system', 'Settings'))}</h2>`;
  // "Search settings" (SET-20): its code loads when the field is first used (wireSettingsSearch)
  const label = escapeHtml(t('mgmt.sidebar_search', 'Find a setting'));
  const search = `<div class="phone-settings-search" role="search"><svg class="ic" aria-hidden="true"><use href="#i-search"/></svg><input type="search" id="phone-settings-search" role="combobox" aria-expanded="false" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="${label}" aria-label="${label}" data-i18n-placeholder="mgmt.sidebar_search" data-i18n-aria-label="mgmt.sidebar_search"></div><div class="phone-settings-results" id="phone-settings-results" hidden></div>`;
  return `${health}${statusHtml()}<div class="phone-widgets" id="phone-widgets"></div><section class="phone-settings" aria-labelledby="phone-settings-title">${title}${search}<nav class="phone-launcher-grid" data-i18n-aria-label="mgmt.sidebar_system" aria-label="${escapeHtml(t('mgmt.sidebar_system', 'Settings'))}">${TILES()
    .map(
      ([route, name, icon, key]) =>
        `<button type="button" class="phone-tile" data-phone-open="${route}"><svg class="ic" aria-hidden="true"><use href="${icon}"/></svg><span data-i18n="${key}">${escapeHtml(name)}</span></button>`
    )
    .join('')}</nav></section>`;
}

export function tabsHtml() {
  return TABS()
    .map(
      ([id, name, icon, key]) =>
        `<button type="button" class="phone-tab" data-phone-tab="${id}"><svg class="ic" aria-hidden="true"><use href="${icon}"/></svg><span data-i18n="${key}">${escapeHtml(name)}</span></button>`
    )
    .join('');
}

function openZIndex(el) {
  const s = el.style;
  if (
    el.hidden ||
    s?.display === 'none' ||
    s?.visibility === 'hidden' ||
    (s?.opacity && parseFloat(s.opacity) < 0.05) ||
    CLOSING.test(el.className?.toString() || '') ||
    el.getAttribute('aria-hidden') === 'true' ||
    el.closest?.('.smart-modal-backdrop:not(.open), [hidden], .window-minimized')
  )
    return null;
  const rawZ = s?.zIndex || el.dataset?.zIndex;
  if (s?.display && rawZ && typeof el.checkVisibility === 'function') {
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return null;
    const zi = parseInt(rawZ, 10);
    if (!Number.isNaN(zi)) return zi;
  }
  const st = window.getComputedStyle(el);
  if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) < 0.05) return null;
  return parseInt(st.zIndex, 10) || 0;
}

function isOpen(el) {
  return openZIndex(el) !== null;
}

/** The page on top: the open window with the highest z-index. */
export function topPage(root = document) {
  let top = null;
  let z = -1;
  root.querySelectorAll(PAGE_SELECTOR).forEach((el) => {
    const zi = openZIndex(el);
    if (zi === null) return;
    if (zi >= z) {
      z = zi;
      top = el;
    }
  });
  return top;
}

function closePage(el) {
  if (!el) return;
  const close = el.querySelector(
    '.close-btn, [data-action="close"], .win-close, .notif-center-close, #management-close'
  );
  if (close) close.click();
  else el.style.display = 'none';
}

// The tab a page belongs to: the one it was opened from, else by what the page is
let openedFrom = 'home';
const PAGE_WAIT_MS = 8000;
let awaitingPage = 0; // until when the tab just tapped is still opening its page

export function tabForPage(page) {
  if (!page) return launcherView;
  if (page.matches('.file-manager-window')) return 'files';
  if (page.id === 'containers-manager-window') return 'all';
  if (page.id === 'notif-center-panel' || page.id === 'phone-alerts-page') return 'alerts';
  // Settings, an app (Activity from its Settings tile) or a page an alert opened: the tab it came
  // from; Home lit up while Activity, opened from Settings, was open
  return ['settings', 'alerts', 'all'].includes(openedFrom) ? openedFrom : 'home';
}

function closeAllPages() {
  let el = topPage();
  let guard = 0;
  while (el && guard++ < 10) {
    closePage(el);
    // a page that closes with an animation still looks open: hide it right away
    if (topPage() === el) el.style.display = 'none';
    el = topPage();
  }
}

/** The Hardware panel lies over the pages: a tab opened under it stayed hidden behind it. Its
 *  module is loaded only once the panel was opened, so it is imported then, never on first load. */
function closeHardwarePanel() {
  if (!document.body.classList.contains('hwd-is-open')) return;
  import('./hardware-drawer.js').then((m) => m.closeHardwareDrawer()).catch(() => {});
}

function openTab(id, label = '') {
  const gen = ++navGen;
  openedFrom = id;
  const isLauncherTab = id === 'home' || id === 'settings' || id === 'all';
  navTarget = isLauncherTab ? 'launcher' : 'page';
  // a tab's page may be loaded first and open a moment later: until then the bar already shows the
  // tab that was tapped, and "no page open" does not yet mean "back on the launcher"
  awaitingPage = isLauncherTab ? 0 : Date.now() + PAGE_WAIT_MS;
  if (awaitingPage) scheduleAwaitFallback();
  const alreadyMatchesTab =
    (id === 'files' && Boolean(topPage()?.matches('.file-manager-window'))) ||
    (id === 'alerts' && Boolean(topPage()?.matches('#notif-center-panel, #phone-alerts-page')));
  const needsShell =
    (!isLauncherTab && !alreadyMatchesTab) || (id === 'all' && !document.querySelector('#phone-launcher > .phone-all'));
  if (needsShell) showLoadingShell(label);
  else hideLoadingShell();
  closeHardwarePanel();
  closeAllPages();
  // Alerts opens the Notification Center as a page (its board, NotifPhone): Needs you and By app,
  // Activity one tap away. Where the bell's code is not there, the list of what needs attention.
  if (id === 'alerts') openCenterPage();
  else if (id === 'home' || id === 'settings') showView(id);
  else if (id === 'all') showAllApps(gen);
  else {
    runRouteSafe(ROUTES[TAB_ROUTES[id]], gen);
  }
  if (!isLauncherTab && (topPage() || hardwarePanelOpen() || dialogOpen())) hideLoadingShell();
  schedule();
}

/** The Notification Center as the Alerts tab's page (opens it when it is not open yet). */
function openCenterPage() {
  const panel = document.getElementById('notif-center-panel');
  const toggle = /** @type {any} */ (window).toggleNotificationCenter;
  if (!panel || typeof toggle !== 'function') return void openAlertsPage();
  if (panel.style.display === 'none' || panel.style.display === '') toggle();
}

/** All apps: the tab is current at once; the list shows once its code is in. */
function showAllApps(gen = navGen) {
  const launcher = document.getElementById('phone-launcher');
  if (!launcher) return;
  const was = launcherView;
  launcherView = 'all';
  openPhoneApps(launcher)
    .then((ok) => {
      if (gen !== navGen || launcherView !== 'all') return; // another tab was tapped meanwhile
      showView(ok ? 'all' : was);
      hideLoadingShell();
      schedule();
    })
    .catch(() => {
      if (gen !== navGen) return;
      showView(was);
      hideLoadingShell();
      schedule();
    });
}

/** What needs attention now, each with its Open button, and the history one tap away (UX-37).
 *  The Alerts tab opens the history itself; this page is for where that cannot be opened. */
export async function openAlertsPage() {
  let page = document.getElementById('phone-alerts-page');
  if (!page) {
    page = document.createElement('section');
    page.id = 'phone-alerts-page';
    page.className = 'phone-alerts-page';
    page.setAttribute('aria-labelledby', 'phone-alerts-title');
    page.innerHTML = html`<header class="phone-alerts-head"><h2 id="phone-alerts-title">${t('phone.attention', 'Needs attention')}</h2>
      <button type="button" class="close-btn phone-alerts-close" aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button></header>
      <div class="phone-alerts-body"></div>
      <button type="button" class="btn-pill-toggle phone-alerts-log" data-phone-log>${t('phone.all_activity', 'All activity')}</button>`;
    document.body.appendChild(page);
    page.addEventListener('click', (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('.phone-alerts-close')) {
        page.hidden = true;
      } else if (/** @type {HTMLElement} */ (e.target).closest('[data-phone-log]')) {
        ROUTES.events?.(); // the Event Log: "activity" is the page of that name now
      } else {
        const open = /** @type {HTMLElement} */ (e.target).closest('[data-ov-open]');
        if (open && ROUTES[open.dataset.ovOpen]) ROUTES[open.dataset.ovOpen]();
      }
      schedule();
    });
  }
  page.hidden = false;
  const body = page.querySelector('.phone-alerts-body');
  try {
    const [ov, summary] = await Promise.all([overview(), api.get('/api/system/status-summary')]);
    body.innerHTML = ov.statusHtml(summary);
  } catch {
    body.textContent = t('phone.attention_unreadable', "The status couldn't be read just now.");
  }
  schedule();
  return page;
}

/** A page with its own way back (File Explorer's folder history) goes back there first. */
function stepBack(page) {
  return Boolean(page && typeof page.pageBack === 'function' && page.pageBack());
}

// UX-15: one history entry stands for "a page is open", so the phone's own Back closes it.
// A pop-up over a page that is not modal (VM Create and Edit can be minimised) is closed before the
// page too: Back closed the page under it and left the pop-up floating over the launcher.
const DIALOGS =
  '#confirm-toast-modal, [role="dialog"][aria-modal="true"], [role="alertdialog"], .smart-modal-window[role="dialog"]';
let backEntry = false;
let ignorePop = false;

function openDialogs() {
  // checkVisibility also sees a hidden ancestor (a dialog inside a closed overlay)
  return Array.from(document.querySelectorAll(DIALOGS)).filter((el) => {
    // a page that calls itself a dialog (Settings does) is the page, not a question on top of
    // it: Back sent it Escape, which closes nothing, so Back did not close Settings (SET-12)
    if (el.matches(PAGE_SELECTOR) || el.querySelector(PAGE_SELECTOR)) return false;
    return typeof el.checkVisibility === 'function'
      ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && isOpen(el)
      : isOpen(el);
  });
}

function dialogOpen() {
  return openDialogs().length > 0;
}

const CLOSE_BUTTON = '.win-btn.close-btn, .close-btn, .modal-close-btn, .modal-close, [data-close]';

/** The z-index an element is drawn at: its own, else that of the nearest ancestor that sets one. */
function stackZ(el) {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    const z = parseInt(window.getComputedStyle(n).zIndex, 10);
    if (!Number.isNaN(z)) return z;
  }
  return 0;
}

/** Closes the dialog on top as the phone's own Back does: most dialogs close themselves on Escape,
 *  and one with changes it would throw away (VM Create and Edit) asks first. Escape starts at the
 *  dialog, so a dialog listening on itself (Add a person) hears it as well as one listening on the
 *  page. One that does not answer Escape (Save preset) is closed with its own close button. */
function closeTopDialog() {
  const before = openDialogs();
  const top = before.reduce((a, d) => (stackZ(d) >= stackZ(a) ? d : a), before[0]);
  (top || document).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  const after = openDialogs();
  if (!top || after.length !== before.length || after.some((d) => !before.includes(d))) return;
  /** @type {HTMLElement | null} */ (top.querySelector(CLOSE_BUTTON))?.click();
}

const DIALOG_WAIT_MS = 400; // a dialog that fades out is still on screen for a moment

/** Runs `done` once one of the dialogs `before` has gone. Nothing runs when a question came up
 *  instead (keep or throw away the changes?) or nothing closed: the person answers it first. */
function afterDialogCloses(before, done, waited = 0) {
  const after = openDialogs();
  if (after.some((d) => !before.includes(d))) return;
  if (after.length < before.length) done();
  else if (waited < DIALOG_WAIT_MS) setTimeout(() => afterDialogCloses(before, done, waited + 50), 50);
}

/** A tab tapped while a dialog is open closes the dialog, as Back does, then opens the tab; a dialog
 *  stacked on another closes one after the other. */
function tabTapped(id, tries = 5, label = '') {
  const before = openDialogs();
  if (!before.length) {
    openTab(id, label);
    return;
  }
  if (tries <= 0) return;
  closeTopDialog();
  schedule();
  afterDialogCloses(before, () => tabTapped(id, tries - 1, label));
}

/** The Hardware panel is a full-screen sheet on a phone: the phone's own Back closes it, also when
 *  it was opened from the launcher with no page under it. */
function hardwarePanelOpen() {
  return document.body.classList.contains('hwd-is-open');
}

function followBackEntry(page) {
  if (page && !backEntry) {
    // The entry under ours is where Back (or closing the page) lands. A page opened by its address
    // (Settings writes #/settings/<group>/<page>) left that address on it, so landing there changed
    // the address and the router opened the page again: the tabs and Back could not leave it. The
    // address moves up onto our entry; the one under it keeps none.
    const { pathname, search, hash } = window.location;
    if (hash.startsWith('#/')) history.replaceState(history.state, '', pathname + search);
    history.pushState({ zettPhonePage: true }, '', pathname + search + hash);
    backEntry = true;
  } else if (!page && backEntry) {
    backEntry = false;
    if (history.state?.zettPhonePage) {
      ignorePop = true; // closed on screen: take our entry back off the history
      history.back();
    }
  }
}

export function onPhoneBack() {
  if (ignorePop) {
    ignorePop = false;
    return;
  }
  if (!backTracking()) return;
  backEntry = false; // the browser just used it
  navGen += 1;
  navTarget = 'launcher';
  awaitingPage = 0;
  hideLoadingShell();
  if (dialogOpen()) {
    // Back closes the dialog first, as on any phone app
    closeTopDialog();
  } else if (!stepBack(topPage())) {
    const page = topPage();
    closePage(page);
    if (page && topPage() === page) page.style.display = 'none';
  }
  schedule();
}

const RELEVANT_SELECTOR = `${PAGE_SELECTOR}, ${DIALOGS}, #phone-shell`;
let _lastHwdOpen = false;

function nodeRelevant(node) {
  if (!node || node.nodeType !== 1) return false;
  const el = /** @type {Element} */ (node);
  if (el === document.body) return false;
  if (el.id === 'desktop-widgets-container') return true;
  if (el.closest?.('#desktop-widgets-container')) return false;
  if (el.matches(RELEVANT_SELECTOR)) return true;
  return el.childElementCount > 0 && Boolean(el.querySelector(RELEVANT_SELECTOR));
}

/** True only when a DOM mutation batch touches a page, dialog, shell, widget host, or hardware drawer. */
export function isRelevantDomChange(records) {
  for (const r of records || []) {
    if (r.type === 'attributes') {
      if (r.target === document.body) {
        if (r.attributeName === 'class' && hardwarePanelOpen() !== _lastHwdOpen) return true;
        continue;
      }
      if (nodeRelevant(r.target)) return true;
    } else if (r.type === 'childList') {
      for (const n of r.addedNodes || []) if (nodeRelevant(n)) return true;
      for (const n of r.removedNodes || []) if (nodeRelevant(n)) return true;
    }
  }
  return false;
}

function onDomRecords(records) {
  if (isRelevantDomChange(records)) schedule();
}

function sync() {
  // Read phase: gather layout/DOM state before mutating classes or attributes
  const page = topPage();
  const hwdOpen = hardwarePanelOpen();
  const dlgOpen = dialogOpen();
  _lastHwdOpen = hwdOpen;
  const isShell = document.body.classList.contains('phone-shell');
  const wasPageOpen = document.body.classList.contains('phone-page-open');
  const ownTabs = Boolean(page && page.dataset.ownTabs);
  const back = isShell ? document.getElementById('phone-back') : null;
  const tabs = isShell ? document.querySelectorAll('[data-phone-tab]') : null;

  // Write phase
  followBackEntry(page || hwdOpen);
  if (!isShell) return; // 601-768 px: only Back
  // only real changes: rewriting the same value would wake the observer again
  if (back && back.hidden !== !page) back.hidden = !page;
  if (wasPageOpen !== Boolean(page)) document.body.classList.toggle('phone-page-open', Boolean(page));
  // a page with a bar of its own at the bottom (App Center: data-own-tabs) stands in for the tabs
  document.body.classList.toggle('phone-own-tabs', ownTabs);
  adoptWidgets(true); // the widget layer may be drawn after the shell
  if (page || hwdOpen || dlgOpen) {
    awaitingPage = 0;
    hideLoadingShell();
  }
  const opening = !page && Date.now() < awaitingPage;
  if (!page && !opening) {
    if (launcherView !== 'all') hideLoadingShell();
    openedFrom = launcherView;
    refreshHealth(); // back on the launcher: the summary is at most a minute old
  }
  const current = opening ? openedFrom : tabForPage(page);
  tabs?.forEach((b) => {
    const on = b.dataset.phoneTab === current;
    if (b.classList.contains('is-current') !== on) b.classList.toggle('is-current', on);
    if (on) {
      if (b.getAttribute('aria-current') !== 'page') b.setAttribute('aria-current', 'page');
    } else if (b.hasAttribute('aria-current')) {
      b.removeAttribute('aria-current');
    }
  });
  if (wasPageOpen && !page) KibotoEventBus.emit('phone:home-visible');
}

let pending = false;
function schedule() {
  if (pending) return;
  pending = true;
  (window.requestAnimationFrame || ((fn) => setTimeout(fn, 16)))(() => {
    pending = false;
    if (backTracking()) sync();
  });
}

function fmtRate(bytes) {
  const b = Number(bytes) || 0;
  if (b >= 1048576) return `${formatFixed(b / 1048576, 1)} MB/s`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB/s`;
  return `${Math.round(b)} B/s`;
}

export function updateStatus(stats, root = document) {
  if (!stats) return;
  const set = (key, text) => {
    const el = root.querySelector(`[data-phone-stat="${key}"]`);
    if (el && text != null) el.textContent = text;
  };
  if (stats.cpu?.util != null)
    set('cpu', `${Math.round(stats.cpu.util)}%${stats.cpu.temp ? ` · ${Math.round(stats.cpu.temp)}°C` : ''}`);
  if (stats.mem?.pct != null) set('ram', `${Math.round(stats.mem.pct)}%`);
  if (stats.storage?.used) set('storage', `${stats.storage.used} / ${stats.storage.total}`);
  if (stats.net) set('net', `↓ ${fmtRate(stats.net.rx_bytes_sec)} ↑ ${fmtRate(stats.net.tx_bytes_sec)}`);
}

// The health summary: when the launcher appears and at most once a minute while it is up
const HEALTH_EVERY_MS = 60000;
let healthAt = 0;

export async function refreshHealth(force = false, root = document) {
  const box = root.querySelector('#phone-shell .phone-health');
  if (!box || (!force && Date.now() - healthAt < HEALTH_EVERY_MS)) return null;
  healthAt = Date.now();
  try {
    const [ov, summary] = await Promise.all([overview(), api.get('/api/system/status-summary')]);
    box.innerHTML = ov.statusHtml(summary);
    box.hidden = false;
    announceChange('phone-health', ov.statusSentence(summary));
    return summary;
  } catch {
    box.hidden = true; // not allowed or not reachable: the launcher still works
    return null;
  } finally {
    keepHealthRoom(box);
  }
}

/** The summary's room: kept for the next refresh, which leaves it free from the first frame (boot-hints.js). */
function keepHealthRoom(box) {
  box.style.removeProperty('min-height');
  KibotoEventBus.emit('boot:tall', { id: 'phone-health', px: box.hidden ? 0 : box.offsetHeight });
}

/** Leaves the room the summary took last time until it is read again. */
export function holdHealthRoom(root = document) {
  const box = /** @type {HTMLElement | null} */ (root.querySelector('#phone-shell .phone-health'));
  const px = Number(readHints().tall?.['phone-health']);
  if (!box || !(px > 0)) return;
  box.hidden = false;
  box.style.setProperty('min-height', `${px}px`);
}

let unwatch = null;

// UX-37: between the phone (600 px) and compact (768 px) widths there is no phone shell, but
// windows fill the screen all the same: the browser's Back closes them there too
let compactBack = false;
let unwatchCompact = null;

function backTracking() {
  return document.body.classList.contains('phone-shell') || compactBack;
}

export function setCompactBack(on) {
  if (on === compactBack) return;
  compactBack = on;
  if (on) {
    window.addEventListener('popstate', onPhoneBack);
    unwatchCompact = watchDom({ attributes: ['style', 'class', 'hidden', 'aria-hidden'], onRecords: onDomRecords });
    schedule();
  } else {
    // turned from the compact width to the phone width, the phone shell has just added this very
    // listener (adding it again changed nothing): removing it here left Back leaving the app
    if (!document.body.classList.contains('phone-shell')) window.removeEventListener('popstate', onPhoneBack);
    unwatchCompact?.();
    unwatchCompact = null;
    backEntry = false;
  }
}

let barSize = null;
let barRaf = 0;
let lastTopH = '';

/** Messages sit just under the top bar, which grows with the phone's text size: where it ends,
 * kept in --phone-top-h for the CSS (56-phone.css). Batched through a single rAF to avoid layout thrash. */
export function followTopBar(bar) {
  barSize?.disconnect();
  barSize = null;
  if (barRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(barRaf);
    barRaf = 0;
  }
  const root = document.documentElement;
  if (!bar) {
    lastTopH = '';
    root.style.removeProperty('--phone-top-h');
    return;
  }
  const measure = () => {
    barRaf = 0;
    const next = `${Math.ceil(bar.getBoundingClientRect().bottom)}px`;
    if (next !== lastTopH) {
      lastTopH = next;
      root.style.setProperty('--phone-top-h', next);
    }
  };
  const queue = () => {
    if (barRaf) return;
    if (typeof window.requestAnimationFrame === 'function') barRaf = window.requestAnimationFrame(measure);
    else measure();
  };
  queue();
  if (typeof ResizeObserver === 'function') {
    barSize = new ResizeObserver(queue);
    barSize.observe(bar);
  }
}

/** The Settings list's search field: its code and index load on first focus. */
export function wireSettingsSearch(shell) {
  const input = /** @type {HTMLInputElement | null} */ (shell.querySelector('#phone-settings-search'));
  const host = /** @type {HTMLElement | null} */ (shell.querySelector('#phone-settings-results'));
  if (!input || !host) return;
  const load = () =>
    import('./settings-search/settings-search.js')
      .then((m) => m.mountPhoneSearch(input, host, shell.querySelector('.phone-launcher-grid')))
      .catch((err) => console.error('Search settings did not load:', err));
  input.addEventListener('focus', load, { once: true });
}

export function enablePhoneShell(on) {
  const wasPhone = document.body.classList.contains('phone-shell');
  if (on) ensureResponsiveStyles();
  document.body.classList.toggle('phone-shell', on);
  let shell = document.getElementById('phone-shell');
  if (!on) {
    navGen += 1;
    navTarget = 'launcher';
    awaitingPage = 0;
    clearTimeout(awaitTimer);
    awaitTimer = 0;
    hideLoadingShell();
    followTopBar(null);
    adoptWidgets(false); // before the shell goes, or the widgets would go with it
    shell?.remove();
    unwatch?.();
    unwatch = null;
    document.body.classList.remove('phone-page-open', 'phone-own-tabs');
    window.removeEventListener('popstate', onPhoneBack);
    backEntry = false;
    if (wasPhone) /** @type {any} */ (window).DockManager?.render?.();
    return;
  }
  if (shell) return;
  window.addEventListener('popstate', onPhoneBack);
  launcherView = 'home';
  shell = document.createElement('div');
  shell.id = 'phone-shell';
  shell.innerHTML = `<button type="button" id="phone-back" class="phone-back" hidden>‹ <span data-i18n="setup.back">${escapeHtml(t('setup.back', 'Back'))}</span></button>
    <div id="phone-launcher" class="phone-launcher" data-view="home">${launcherHtml()}</div>
    <nav id="phone-tabs" class="phone-tabs" data-i18n-aria-label="phone.tabs" aria-label="${escapeHtml(t('phone.tabs', 'Main sections'))}">${tabsHtml()}</nav>`;
  ensureLoadingShell(shell);
  document.body.appendChild(shell);
  syncLauncherInert(shell.querySelector('#phone-launcher'), 'home');
  holdHealthRoom();
  followTopBar(document.querySelector('.suite-navbar'));
  adoptWidgets(true);
  import('./session.js') // the account may be known already
    .then((m) => hideUnusable(shell, m.getCurrentUser()))
    .catch(() => {});
  wireSettingsSearch(shell);
  const tabPrefetch = { files: 'file-manager-window', alerts: 'notif', settings: 'management-window' };
  shell.addEventListener(
    'pointerdown',
    (e) => {
      const el = /** @type {HTMLElement | null} */ (e.target);
      const tab = /** @type {HTMLElement | null} */ (el?.closest?.('[data-phone-tab]'));
      if (tab) {
        const id = tab.dataset.phoneTab;
        if (id === 'all') warmPhoneApps();
        else if (tabPrefetch[id]) prefetchWindow(tabPrefetch[id])?.catch?.(() => {});
        return;
      }
      const tile = /** @type {HTMLElement | null} */ (el?.closest?.('[data-phone-open]'));
      if (tile?.dataset.phoneOpen) prefetchRoute(tile.dataset.phoneOpen);
    },
    { passive: true }
  );
  shell.addEventListener('click', (e) => {
    const tab = /** @type {HTMLElement} */ (e.target).closest('[data-phone-tab]');
    const tile = /** @type {HTMLElement} */ (e.target).closest('[data-phone-open]');
    if (/** @type {HTMLElement} */ (e.target).closest('#phone-back')) {
      navGen += 1;
      navTarget = 'launcher';
      awaitingPage = 0;
      hideLoadingShell();
      if (dialogOpen()) {
        // a question open on the page closes first, as the phone's own Back does: closing the
        // page under it left the dialog floating over the launcher
        closeTopDialog();
        schedule();
        return;
      }
      const page = topPage();
      if (stepBack(page)) return;
      closePage(page);
      if (page && topPage() === page) page.style.display = 'none';
      schedule();
    } else if (/** @type {HTMLElement} */ (e.target).closest('[data-ov-open]')) {
      const route = /** @type {HTMLElement} */ (e.target).closest('[data-ov-open]').dataset.ovOpen;
      if (ROUTES[route]) ROUTES[route]();
      schedule();
    } else if (tab) {
      triggerHaptic('light');
      tabTapped(tab.dataset.phoneTab, 5, tab.textContent?.trim() || '');
    } else if (tile && ROUTES[tile.dataset.phoneOpen]) {
      const gen = ++navGen;
      navTarget = 'page';
      openedFrom = launcherView;
      awaitingPage = Date.now() + PAGE_WAIT_MS;
      scheduleAwaitFallback();
      showLoadingShell(tile.textContent?.trim() || '');
      runRouteSafe(ROUTES[tile.dataset.phoneOpen], gen);
      if (topPage() || hardwarePanelOpen() || dialogOpen()) {
        awaitingPage = 0;
        hideLoadingShell();
      }
      schedule();
    }
  });
  // pages open and close from many places: follow their style and class changes
  unwatch = watchDom({ attributes: ['style', 'class', 'hidden', 'aria-hidden'], onRecords: onDomRecords });
  sync();
  refreshHealth(true);
}

export function initPhoneShell() {
  const mq = window.matchMedia ? window.matchMedia(PHONE_QUERY) : null;
  const cq = window.matchMedia ? window.matchMedia(COMPACT_QUERY) : null;
  // a phone turned sideways keeps the shell, so turning it back finds the same page (OS10-UI-4)
  const sq = window.matchMedia ? window.matchMedia(SHORT_TOUCH_QUERY) : null;
  const tq = window.matchMedia ? window.matchMedia(TABLET_SHELL_QUERY) : null;
  const apply = () => {
    const signedIn = !document.documentElement.classList.contains('auth-required');
    const phoneViewport = isPhone();
    const kind = shellKind();
    if (document.documentElement.dataset.shell !== kind) document.documentElement.dataset.shell = kind;
    if (document.documentElement.classList.contains('phone-preboot') !== phoneViewport) {
      document.documentElement.classList.toggle('phone-preboot', phoneViewport);
    }
    const phone = phoneViewport && signedIn;
    enablePhoneShell(phone);
    setCompactBack(Boolean(cq && cq.matches) && !phone && signedIn);
  };
  apply();
  // the stylesheet's "hide the desktop until the shell decides" for a phone on its side ends here
  document.documentElement.classList.add('phone-checked');
  mq?.addEventListener?.('change', apply);
  cq?.addEventListener?.('change', apply);
  sq?.addEventListener?.('change', apply);
  tq?.addEventListener?.('change', apply);
  // signing in or out switches the shell at once (react only to auth-required, not phone-preboot/phone-checked)
  let lastAuthRequired = document.documentElement.classList.contains('auth-required');
  new MutationObserver(() => {
    const authRequired = document.documentElement.classList.contains('auth-required');
    if (authRequired === lastAuthRequired) return;
    lastAuthRequired = authRequired;
    apply();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  KibotoEventBus.on('stats:updated', (stats) => {
    if (!document.body.classList.contains('phone-shell')) return;
    updateStatus(stats);
    if (!document.body.classList.contains('phone-page-open')) refreshHealth();
  });
}
