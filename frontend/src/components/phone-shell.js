/**
 * Phone mode (UX-13 / Wave 3 Unified Shell): a calm 5-tab mobile shell (Home, Files, Apps, Kib,
 * Settings), one full-screen page at a time with a unified single-row Top App Bar, Back button,
 * and persistent bottom navigation across every app.
 */
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { guardDirtyNavigation } from './management/dirty-guard.js';
import { ROUTES } from '../router.js';
import { KibotoEventBus } from '../event-bus.js';
import { watchDom } from '../dom-watch.js';
import {
  COMPACT_QUERY,
  PHONE_QUERY,
  SHORT_TOUCH_QUERY,
  TABLET_SHELL_QUERY,
  ensureResponsiveStyles,
  isPhone,
  registerPhoneShell,
  syncShellDataset,
} from '../device.js';
import { api } from '../api.js';
import { state } from '../state.js';
// the status box is drawn by the Overview's own code, loaded when a box is drawn (SET-12)
const overview = () => import('./management/overview.js');
import { announceChange } from '../a11y.js';
import { canOpen, currentUser, hasScope, hideUnusable } from '../route-access.js';
import { canonicalAppId } from '../app-registry.js';
import { formatFixed, formatSizeWords } from '../format.js';
import { readHints } from '../boot-hints.js';
import { getPhonePinnedApps, openPhoneApps, openStart, warmPhoneApps } from './start/start-button.js';
import { triggerHaptic } from '../haptics.js';
import { prefetchWindow } from '../lazy-windows.js';

import { prefetchManagementSection } from '../management-dom.js';

const PAGE_SELECTOR =
  '.os-window, .file-manager-window, #management-window, #notif-center-panel, #containers-manager-window, #phone-alerts-page, #netmap-overlay';
// A page on its way out (or hidden by a utility class) is not open any more
const CLOSING =
  /(?:^|\s)(window-closing|closing|window-minimized|is-closing|minimized|hidden|d-none|is-hidden)(?:\s|$)/;

/** Legacy route-name registry kept exported for existing naming & route unit tests. */
export const TILES = () => [
  ['files', t('dock.file_manager', 'Files'), '#i-storage', 'dock.file_manager'],
  ['photos', t('photos.title', 'Photos'), '#i-camera', 'photos.title'],
  ['videos', t('vapp.title', 'Cinema'), '#i-video', 'vapp.title'],
  ['apps', t('dock.containers', 'Apps'), '#i-chip', 'dock.containers'],
  ['ask', t('kibw.title', 'Kib'), '#i-kib', 'kibw.title'],
  ['overview', t('setc.all_settings', 'All settings'), '#i-grid', 'setc.all_settings'],
  ['storage', t('mgmt.sidebar_storage', 'Storage'), '#i-disk', 'mgmt.sidebar_storage'],
  ['shares', t('mgmt.sidebar_shared_folders', 'Shared folders'), '#i-net', 'mgmt.sidebar_shared_folders'],
  ['backup', t('mgmt.sidebar_backup', 'Backup'), '#i-save', 'mgmt.sidebar_backup'],
  ['users', t('mgmt.sidebar_people', 'People'), '#i-users', 'mgmt.sidebar_people'],
  ['away', t('mgmt.sidebar_away', 'Away from home'), '#i-globe', 'mgmt.sidebar_away'],
  ['ai', t('phone.kib_settings', 'Kib Settings'), '#i-management', 'phone.kib_settings'],
  ['appearance', t('mgmt.sidebar_appearance', 'Appearance'), '#i-screen', 'mgmt.sidebar_appearance'],
  ['calendar', t('mgmt.sidebar_calendar', 'Calendar'), '#i-calendar', 'mgmt.sidebar_calendar'],
  ['power', t('mgmt.sidebar_ups', 'Power'), '#i-bolt', 'mgmt.sidebar_ups'],
  ['network', t('mgmt.sidebar_network', 'Network'), '#i-net', 'mgmt.sidebar_network'],
  ['hardware', t('mgmt.sidebar_hardware', 'Hardware'), '#i-fan', 'mgmt.sidebar_hardware'],
  ['vms', t('dock.vm_manager', 'Machines'), '#i-vm', 'dock.vm_manager'],
  ['performance', t('mgmt.sidebar_activity', 'Performance'), '#i-cpu', 'mgmt.sidebar_activity'],
  ['general', t('mgmt.sidebar_general', 'General'), '#i-sliders', 'mgmt.sidebar_general'],
];

const TABS = () => [
  ['home', t('phone.home', 'Home'), '/zi-sprite.svg#zi-house', 'phone.home'],
  ['files', t('mgmt.sidebar_files', 'Files'), '/zi-sprite.svg#zi-folder', 'mgmt.sidebar_files'],
  // Keep data-phone-tab="all" for E2E & start-phone compatibility; concise "Apps" label fits 5 tabs
  ['all', t('apv.title', 'Apps'), '#i-grid', 'apv.title'],
  ['kib', t('kibw.title', 'Kib'), '#i-kib', 'kibw.title'],
  // Settings' shortTitle: "System" in German fits cleanly in a fifth of a 360 px screen
  ['settings', t('phone.tab_settings', 'Settings'), '/zi-sprite.svg#zi-settings', 'phone.tab_settings'],
];

// What each non-launcher tab opens: Files, Kib (Ask Kib), and Settings (Overview directly)
const TAB_ROUTES = { files: 'files', kib: 'ask', settings: 'overview' };
let launcherView = 'home';

const CONTAINER_ID_RE = /^[0-9a-f]{12}$/i;
const KIB_BAR_MASCOT_HTML =
  '<svg id="phone-bar-mascot" class="phone-bar-mascot" width="28" height="28" viewBox="2 3 60 60" fill="none" aria-hidden="true">' +
  '<g transform="translate(2 2)" fill="var(--kib-nf-drop)">' +
  '<path d="M19 7H45A13 13 0 0 1 58 20V38.5A2.5 2.5 0 0 1 55.5 41H8.5A2.5 2.5 0 0 1 6 38.5V20A13 13 0 0 1 19 7Z"/>' +
  '<path d="M8.5 43.5H55.5A2.5 2.5 0 0 1 58 46V46A13 13 0 0 1 45 59H19A13 13 0 0 1 6 46V46A2.5 2.5 0 0 1 8.5 43.5Z"/>' +
  '</g>' +
  '<path d="M19 7H45A13 13 0 0 1 58 20V38.5A2.5 2.5 0 0 1 55.5 41H8.5A2.5 2.5 0 0 1 6 38.5V20A13 13 0 0 1 19 7Z" fill="var(--kib-nf-case)" stroke="var(--kib-nf-ink)" stroke-width="2.2" stroke-linejoin="round"/>' +
  '<path d="M18 9.2 H46" stroke="var(--kib-nf-case-hi)" stroke-width="2.2" stroke-linecap="round"/>' +
  '<path d="M8.5 43.5H55.5A2.5 2.5 0 0 1 58 46V46A13 13 0 0 1 45 59H19A13 13 0 0 1 6 46V46A2.5 2.5 0 0 1 8.5 43.5Z" fill="var(--kib-nf-case)" stroke="var(--kib-nf-ink)" stroke-width="2.2" stroke-linejoin="round"/>' +
  '<path d="M19 14H45A6.5 6.5 0 0 1 51.5 20.5V28A6.5 6.5 0 0 1 45 34.5H19A6.5 6.5 0 0 1 12.5 28V20.5A6.5 6.5 0 0 1 19 14Z" fill="var(--kib-nf-visor)"/>' +
  '<rect x="21.5" y="18.5" width="6.2" height="10.5" rx="3.1" fill="var(--kib-nf-eye)"/>' +
  '<rect x="36.3" y="18.5" width="6.2" height="10.5" rx="3.1" fill="var(--kib-nf-eye)"/>' +
  '<circle cx="48.8" cy="51.25" r="3.2" fill="var(--kib-nf-led)"/>' +
  '</svg>';

const BAR_CACHE_KEY = 'kiboto_phone_bar_v1'; // gitleaks:allow (a storage key name)
let _lastHost = '';
let _lastBarStatusText = '';
let _lastBarStatusTone = 'ok';

/** Filters absent or raw 12-char hex container IDs so the Home topbar shows a clean hostname. */
export function cleanHostLabel(raw) {
  const s = String(raw || '').trim();
  if (!s || CONTAINER_ID_RE.test(s)) return '';
  return s;
}

function hydrateBarCache() {
  try {
    const cached = JSON.parse(globalThis.sessionStorage?.getItem(BAR_CACHE_KEY) || 'null');
    if (!cached || typeof cached !== 'object') return;
    if (!_lastHost) _lastHost = cleanHostLabel(cached.host);
    if (!_lastBarStatusText && typeof cached.text === 'string') {
      _lastBarStatusText = cached.text;
      if (cached.tone === 'ok' || cached.tone === 'warn' || cached.tone === 'crit') {
        _lastBarStatusTone = cached.tone;
      }
    }
  } catch {
    /* sessionStorage unavailable */
  }
}

function persistBarCache() {
  try {
    globalThis.sessionStorage?.setItem(
      BAR_CACHE_KEY,
      JSON.stringify({ host: _lastHost, text: _lastBarStatusText, tone: _lastBarStatusTone })
    );
  } catch {
    /* sessionStorage unavailable or full */
  }
}

function clearBarCache() {
  try {
    globalThis.sessionStorage?.removeItem(BAR_CACHE_KEY);
  } catch {
    /* sessionStorage unavailable */
  }
}

function syncLauncherInert(launcher, view) {
  if (!launcher) return;
  for (const c of launcher.children) {
    const cl = c.classList;
    const on = view === 'all' ? cl.contains('phone-all') : !cl.contains('phone-all');
    c.toggleAttribute('inert', !on);
    if ('inert' in c) /** @type {HTMLElement} */ (c).inert = !on;
  }
}

/** Home (health, telemetry, pinned apps, tasks) or Apps (start-phone.js). */
function showView(view) {
  launcherView = view === 'all' ? 'all' : 'home';
  const launcher = document.getElementById('phone-launcher');
  if (!launcher) return;
  launcher.dataset.view = launcherView;
  syncLauncherInert(launcher, launcherView);
  launcher.scrollTop = 0;
  document.body.classList.remove('phone-bar-scrolled');
  syncBarTitle(launcherView);
}

function tabLabelFor(id) {
  const found = TABS().find(([k]) => k === id);
  return found ? found[1] : t('phone.home', 'Home');
}

function homeTitleText() {
  return _lastHost || tabLabelFor('home');
}

function syncBarStatus(tabId = launcherView) {
  const wrap = document.getElementById('phone-bar-status');
  if (!wrap) return;
  const isHome = tabId === 'home';
  // Keep fixed 1rem height in layout on Home (zero CLS when status text arrives); hide only on non-Home tabs
  wrap.hidden = !isHome;
  const hasText = Boolean(_lastBarStatusText);
  wrap.classList.toggle('is-empty', !hasText);
  wrap.dataset.tone = _lastBarStatusTone || 'ok';
  const txt = wrap.querySelector('.phone-bar-status-text');
  if (txt && txt.textContent !== _lastBarStatusText) txt.textContent = _lastBarStatusText;
}

function syncBarTitle(tabId = launcherView) {
  const el = document.getElementById('phone-bar-title');
  const mascot = document.getElementById('phone-bar-mascot');
  const isHome = tabId === 'home';
  if (el) {
    el.textContent = isHome ? homeTitleText() : tabLabelFor(tabId);
    el.classList.toggle('is-editorial', tabId === 'all');
  }
  if (mascot) {
    mascot.toggleAttribute('hidden', !isHome);
    mascot.style.display = isHome ? '' : 'none';
  }
  syncBarStatus(tabId);
}

function updateHost(raw) {
  const clean = cleanHostLabel(raw);
  if (!clean || clean === _lastHost) return;
  _lastHost = clean;
  persistBarCache();
  if (launcherView === 'home') syncBarTitle('home');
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
  el.innerHTML = html`<h2 class="phone-loading-title"></h2><div class="phone-loading-rows"><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span><span class="kb-skeleton kb-skeleton-row"></span></div>`;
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

const PHONE_PIN_STORE = 'kiboto_start_pinned_v1'; // gitleaks:allow (a storage key name)
/** @type {number[]} */
let _cpuSamples = [];

export function searchPillHtml() {
  return String(
    html`<button type="button" id="phone-home-search" class="phone-home-search" data-phone-search="1"><svg class="ic phone-home-search-ic" aria-hidden="true"><use href="#i-search"/></svg><span class="phone-home-search-text" data-i18n="phone.search_placeholder">${t('phone.search_placeholder', 'Search files, apps, settings…')}</span></button>`
  );
}

export function statusHtml() {
  return String(
    html`<section class="phone-status" aria-label="${t('phone.status', 'System status')}" data-i18n-aria-label="phone.status">
      <button type="button" class="phone-stat phone-stat-storage" data-phone-stat-route="storage">
        <span class="phone-stat-head">
          <span class="phone-stat-eyebrow"><svg class="ic phone-stat-ic" aria-hidden="true"><use href="#i-disk"/></svg><span class="phone-stat-label" data-i18n="mgmt.sidebar_storage">${t('mgmt.sidebar_storage', 'Storage')}</span></span>
          <span id="phone-stat-asleep" class="phone-stat-chip is-empty" data-live><svg class="ic phone-stat-chip-ic" aria-hidden="true"><use href="/zi-sprite.svg#zi-moon"/></svg><span class="phone-asleep-text"></span></span>
        </span>
        <span class="phone-stat-reading" data-live>
          <span class="phone-stat-val phone-stat-hero-val" data-phone-stat="storage" data-live>–</span>
          <span class="phone-stat-pct" data-phone-stat-pct="storage" data-live></span>
        </span>
        <span class="phone-bar-track" aria-hidden="true" data-live><span class="phone-bar-fill" data-phone-bar="storage"></span></span>
      </button>
      <div class="phone-bento-2">
        <button type="button" class="phone-stat phone-stat-cpu" data-phone-stat-route="monitor">
          <span class="phone-stat-head">
            <span class="phone-stat-label" data-i18n="phone.cpu">${t('phone.cpu', 'CPU')}</span>
            <span class="phone-stat-chip phone-stat-temp is-empty" data-phone-stat-temp="cpu" data-live></span>
          </span>
          <span class="phone-stat-val phone-stat-big" data-phone-stat="cpu" data-live>–</span>
          <svg class="phone-spark" viewBox="0 0 120 18" preserveAspectRatio="none" aria-hidden="true" data-phone-spark="cpu" data-live><path class="phone-spark-path" d=""></path></svg>
        </button>
        <button type="button" class="phone-stat phone-stat-ram" data-phone-stat-route="monitor">
          <span class="phone-stat-head">
            <span class="phone-stat-label" data-i18n="phone.ram">${t('phone.ram', 'Memory')}</span>
            <span class="phone-stat-sub" data-phone-stat-sub="ram" data-live></span>
          </span>
          <span class="phone-stat-val phone-stat-big" data-phone-stat="ram" data-live>–</span>
          <span class="phone-bar-track phone-bar-track-sm" aria-hidden="true" data-live><span class="phone-bar-fill" data-phone-bar="ram"></span></span>
        </button>
      </div>
      <button type="button" class="phone-stat phone-stat-net" data-phone-stat-route="monitor">
        <span class="phone-stat-net-left" data-live>
          <span class="phone-stat-label" data-i18n="phone.net_short">${t('phone.net_short', 'Net')}</span>
          <span class="phone-stat-val phone-stat-net-val" data-phone-stat="net" data-live>–</span>
        </span>
        <span class="phone-stat-uptime" data-phone-stat="uptime" data-live></span>
      </button>
    </section>`
  );
}

function pinnedGridHtml() {
  return getPhonePinnedApps(8).map((app) => {
    const keyAttr = app.i18nKey ? html` data-i18n="${app.i18nKey}"` : '';
    return html`<button type="button" class="phone-tile phone-pin-tile" data-phone-open="${app.route}" data-app-id="${app.id}"><span class="phone-pin-ic"><svg class="ic" aria-hidden="true"><use href="${app.icon}"/></svg></span><span class="phone-pin-label"${keyAttr}>${app.title}</span></button>`;
  });
}

export function pinnedSectionHtml() {
  return String(
    html`<section class="phone-pinned" aria-labelledby="phone-pinned-h"><div class="phone-section-head"><h2 id="phone-pinned-h" class="phone-section-h" data-i18n="stm.pinned">${t('stm.pinned', 'Pinned')}</h2><button type="button" class="phone-section-all" data-phone-all-apps="1"><span data-i18n="stm.all">${t('stm.all', 'All apps')}</span> <span aria-hidden="true">›</span></button></div><div class="phone-pinned-grid" id="phone-pinned-grid">${pinnedGridHtml()}</div></section>`
  );
}

/** @type {{ count: number, title: string, pct: number | null, sub: string }} */
let _lastJobsSummary = { count: 0, title: '', pct: null, sub: '' };

function tasksSummaryText(n, sub = '') {
  const countText =
    n > 0
      ? t('jobs.button_running', '{n, plural, one {# task running} other {# tasks running}}', { n })
      : t('jobs.tip', 'Copies, uploads and other tasks');
  if (sub && n > 1) return `${sub} · ${countText}`;
  return sub || countText;
}

export function tasksCardHtml() {
  const { count, title, pct, sub } = _lastJobsSummary;
  const hasPct = pct != null;
  return String(
    html`<section id="phone-tasks-card" class="phone-tasks-card" aria-labelledby="phone-tasks-h" data-live ${raw(count > 0 ? '' : 'hidden')}><button type="button" class="phone-tasks-btn" data-phone-open="jobs"><span class="phone-tasks-row"><span id="phone-tasks-h" class="phone-tasks-title" data-live>${title || t('jobs.title', 'Tasks')}</span><span id="phone-tasks-pct" class="phone-tasks-pct" data-live ${raw(hasPct ? '' : 'hidden')}>${hasPct ? `${pct}%` : ''}</span><span id="phone-tasks-badge" class="phone-tasks-badge" data-live ${raw(count > 0 && !hasPct ? '' : 'hidden')}>${count > 0 ? String(count) : ''}</span></span><span class="phone-bar-track phone-bar-track-sm" aria-hidden="true" data-live><span id="phone-tasks-bar" class="phone-bar-fill${count > 0 && !hasPct ? ' is-indeterminate' : ''}"></span></span><span class="phone-tasks-foot"><span id="phone-tasks-summary" class="phone-tasks-summary" data-live>${tasksSummaryText(count, sub)}</span><span class="phone-tasks-go"><span data-i18n="jobs.title">${t('jobs.title', 'Tasks')}</span> <span aria-hidden="true">›</span></span></span></button></section>`
  );
}

/** @param {number | { count?: number, title?: string, pct?: number | null, sub?: string }} input */
export function updatePhoneTasksCard(input) {
  if (input && typeof input === 'object') {
    const count = Math.max(0, Number(input.count) || 0);
    const pct =
      typeof input.pct === 'number' && Number.isFinite(input.pct)
        ? Math.max(0, Math.min(100, Math.round(input.pct)))
        : null;
    _lastJobsSummary = {
      count,
      title: count > 0 ? String(input.title || '').trim() : '',
      pct: count > 0 ? pct : null,
      sub: count > 0 ? String(input.sub || '').trim() : '',
    };
  } else {
    const count = Math.max(0, Number(input) || 0);
    if (count === 0) {
      _lastJobsSummary = { count: 0, title: '', pct: null, sub: '' };
    } else if (count !== _lastJobsSummary.count) {
      _lastJobsSummary = { count, title: '', pct: null, sub: '' };
    }
  }
  const { count, title, pct, sub } = _lastJobsSummary;
  const card = document.getElementById('phone-tasks-card');
  const titleEl = document.getElementById('phone-tasks-h');
  const pctEl = document.getElementById('phone-tasks-pct');
  const badge = document.getElementById('phone-tasks-badge');
  const bar = document.getElementById('phone-tasks-bar');
  const summary = document.getElementById('phone-tasks-summary');
  if (card) card.hidden = count === 0;
  if (titleEl) titleEl.textContent = title || t('jobs.title', 'Tasks');
  const hasPct = pct != null;
  if (pctEl) {
    pctEl.textContent = hasPct ? `${pct}%` : '';
    pctEl.hidden = !hasPct;
  }
  if (badge) {
    badge.textContent = count > 0 ? String(count) : '';
    badge.hidden = count === 0 || hasPct;
  }
  if (bar) {
    bar.classList.toggle('is-indeterminate', count > 0 && !hasPct);
    if (hasPct) bar.style.width = `${pct}%`;
    else bar.style.removeProperty('width');
  }
  if (summary) summary.textContent = tasksSummaryText(count, sub);
}

function readStoredPinIds(fallbackList) {
  const fallbackIds = fallbackList.map((a) => canonicalAppId(a.id)).filter(Boolean);
  const shownSet = new Set(fallbackIds);
  try {
    const parsed = JSON.parse(localStorage.getItem(PHONE_PIN_STORE) || 'null');
    if (Array.isArray(parsed) && parsed.length) {
      const seen = new Set();
      const normalized = [];
      for (const rawId of parsed) {
        if (typeof rawId !== 'string') continue;
        const id = canonicalAppId(rawId);
        if (!id || seen.has(id)) continue;
        seen.add(id);
        normalized.push(id);
      }
      if (normalized.length) {
        if (normalized.some((id) => shownSet.has(id))) return normalized;
        // Stored list only held desktop-only IDs (e.g. fm/kib/management): keep them and seed current Home pins
        return [...normalized, ...fallbackIds.filter((id) => !seen.has(id))];
      }
    }
  } catch {
    /* localStorage unavailable */
  }
  return fallbackIds;
}

function writeStoredPinIds(ids) {
  try {
    localStorage.setItem(PHONE_PIN_STORE, JSON.stringify(ids));
  } catch {
    return;
  }
  KibotoEventBus.emit('desktop-prefs:changed');
}

/** Reorders or unpins a Home pinned app in kiboto_start_pinned_v1. */
export function mutatePhonePin(appId, action) {
  const targetId = canonicalAppId(appId);
  const shown = getPhonePinnedApps(8);
  const idx = shown.findIndex((a) => canonicalAppId(a.id) === targetId);
  if (idx < 0) return false;
  const stored = readStoredPinIds(shown);
  if (action === 'unpin') {
    if (shown.length <= 1) return false;
    writeStoredPinIds(stored.filter((id) => canonicalAppId(id) !== targetId));
    return true;
  }
  const delta = action === 'earlier' ? -1 : action === 'later' ? 1 : 0;
  const targetIdx = idx + delta;
  if (!delta || targetIdx < 0 || targetIdx >= shown.length) return false;
  const neighborId = canonicalAppId(shown[targetIdx].id);
  const next = [...stored];
  const aPos = next.findIndex((id) => canonicalAppId(id) === targetId);
  const bPos = next.findIndex((id) => canonicalAppId(id) === neighborId);
  if (aPos < 0 || bPos < 0) return false;
  next[aPos] = neighborId;
  next[bPos] = targetId;
  writeStoredPinIds(next);
  return true;
}

/** Opens the unified bottom sheet to open, reorder, or unpin a Home pinned app. */
export function openPinnedCustomizeSheet(appId) {
  const targetId = canonicalAppId(appId);
  const shown = getPhonePinnedApps(8);
  const idx = shown.findIndex((a) => canonicalAppId(a.id) === targetId);
  if (idx < 0) return Promise.resolve(false);
  const app = shown[idx];
  /** @type {Array<any>} */
  const items = [
    {
      id: 'pin-open',
      iconHref: '/zi-sprite.svg#zi-arrow-right',
      label: t('dock.open_app', 'Open'),
      onClick: () => openRouteNow(app.route, app.title),
    },
  ];
  if (idx > 0) {
    items.push({
      id: 'pin-earlier',
      iconHref: '/zi-sprite.svg#zi-arrow-up',
      label: t('phone.pin_move_earlier', 'Move earlier'),
      onClick: () => mutatePhonePin(app.id, 'earlier'),
    });
  }
  if (idx < shown.length - 1) {
    items.push({
      id: 'pin-later',
      iconHref: '/zi-sprite.svg#zi-arrow-down',
      label: t('phone.pin_move_later', 'Move later'),
      onClick: () => mutatePhonePin(app.id, 'later'),
    });
  }
  if (shown.length > 1) {
    items.push({
      id: 'pin-unpin',
      iconHref: '/zi-sprite.svg#zi-pin',
      label: t('phone.pin_unpin_home', 'Unpin from Home'),
      destructive: true,
      onClick: () => mutatePhonePin(app.id, 'unpin'),
    });
  }
  return import('../mobile-sheet.js')
    .then((m) => {
      m.openMobileSheet({ title: app.title, items });
      return true;
    })
    .catch(() => false);
}

export function refreshPhonePinned(root = document) {
  const grid = root.querySelector('#phone-pinned-grid');
  if (!grid) return;
  grid.innerHTML = String(html`${pinnedGridHtml()}`);
  const user = currentUser();
  if (user) hideUnusable(grid, user);
}

export function launcherHtml() {
  const health = html`<section class="phone-health" aria-label="${t('overview.status_label', 'Status')}" data-i18n-aria-label="overview.status_label" data-live hidden></section>`;
  return `${searchPillHtml()}${health}${statusHtml()}${tasksCardHtml()}${pinnedSectionHtml()}`;
}

export function tabsHtml() {
  return String(
    html`${TABS().map(([id, name, icon, key]) => {
      const routeAttr = id === 'kib' ? raw(' data-route="ask"') : '';
      return html`<button type="button" class="phone-tab" data-phone-tab="${id}"${routeAttr}><span class="phone-tab-pill"><svg class="ic" aria-hidden="true"><use href="${icon}"/></svg></span><span class="phone-tab-label" data-i18n="${key}">${name}</span></button>`;
    })}`
  );
}

/* ---------- Unified Single-Row Top App Bar Header API ---------- */

/** @type {{ title?: string, backLabel?: string, onBack?: (() => any) | null, onTitleClick?: (() => void) | null, titleAriaLabel?: string, primaryAction?: { label: string, onClick: () => void, ariaLabel?: string } | null, actions?: Array<{ id?: string, iconHref?: string, iconHtml?: string, label?: string, ariaLabel?: string, onClick: () => void }>, pageId?: string } | null} */
let _headerOverride = null;
/** @type {Element | null} */
let _lastTopPage = null;

/** Extracts a concise page title automatically from any open window when no custom header is set. */
export function pageTitleFor(page) {
  if (!page) return '';
  if (page.id === 'management-window') {
    return page.querySelector('#management-header-title-text')?.textContent?.trim() || t('mgmt.title', 'Settings');
  }
  if (page.matches('.file-manager-window')) {
    if (page.classList.contains('fm-at-home-win')) {
      return page.querySelector('.fm-title-main')?.textContent?.trim() || t('mgmt.sidebar_files', 'Files');
    }
    // the window's title says "Files — Holidays"; the phone's bar says the folder alone, no dash
    const folder = page
      .querySelector('.fm-title-folder')
      ?.textContent?.replace(/^\s*— /, '')
      .trim();
    if (folder) return folder;
    return page.querySelector('.fm-title-main')?.textContent?.trim() || t('mgmt.sidebar_files', 'Files');
  }
  if (page.id === 'kib-window') {
    return page.querySelector('#kib-window-title')?.textContent?.trim() || t('kibw.title', 'Kib');
  }
  if (page.id === 'notif-center-panel') {
    return page.querySelector('.ncx-h')?.textContent?.trim() || t('phone.alerts', 'Alerts');
  }
  if (page.id === 'phone-alerts-page') {
    return page.querySelector('#phone-alerts-title')?.textContent?.trim() || t('phone.attention', 'Needs attention');
  }
  // a window whose title carries facts beside the name (a film's "Video • 149 KB…") shows the name alone
  const titleBox = page.querySelector('.os-window-title');
  const winTitle = (titleBox?.querySelector('.os-window-title-text') || titleBox)?.textContent?.trim();
  if (winTitle) return winTitle;
  const labelledBy = page.getAttribute('aria-labelledby');
  if (labelledBy) {
    const lbl = document.getElementById(labelledBy)?.textContent?.trim();
    if (lbl) return lbl;
  }
  const aria = page.getAttribute('aria-label')?.trim();
  if (aria) return aria;
  return page.querySelector('h1, h2')?.textContent?.trim() || '';
}

function activeHeaderOverride(page) {
  if (!_headerOverride) return null;
  if (_headerOverride.pageId && _headerOverride.pageId !== page?.id) return null;
  return _headerOverride;
}

/** True when the active view sits at the root of one of the 5 bottom tabs (no Back button). */
export function isRootTabPage(page) {
  if (!page) return true;
  const override = activeHeaderOverride(page);
  if (override?.onBack) return false;
  if (page.matches?.('.file-manager-window')) {
    if (page.classList.contains('fm-at-home-win')) return true;
    const folder = page
      .querySelector('.fm-title-folder')
      ?.textContent?.replace(/^\s*—\s*/, '')
      .trim();
    return !folder;
  }
  if (page.id === 'kib-window')
    return (
      !page.classList.contains('is-settings') &&
      !page.classList.contains('is-find') &&
      !page.classList.contains('is-paper')
    );
  if (page.id === 'management-window') {
    if (page.classList.contains('is-hub')) return true;
    const hubView = /** @type {HTMLElement | null} */ (page.querySelector('#management-hub-view'));
    if (hubView && !hubView.hidden && hubView.style.display !== 'none') return true;
    const hubEntry = /** @type {HTMLElement | null} */ (
      page.querySelector('.mgmt-sidebar-item[data-mgmt-target="management-hub-view"]')
    );
    if (hubEntry && !hubEntry.hidden) return false;
    return true;
  }
  return false;
}

function renderPhoneHeader(page = topPage()) {
  const titleEl = document.getElementById('phone-page-title');
  const backBtn = document.getElementById('phone-back');
  const actionBtn = document.getElementById('phone-header-action');
  const actionsWrap = document.getElementById('phone-header-actions');
  const hasPage = Boolean(page);
  const override = hasPage ? activeHeaderOverride(page) : null;
  const isRoot = !hasPage || isRootTabPage(page);
  if (document.body.classList.contains('phone-root-tab') !== isRoot) {
    document.body.classList.toggle('phone-root-tab', isRoot);
  }
  const showBack = hasPage && !isRoot;

  if (backBtn) {
    if (backBtn.hidden !== !showBack) backBtn.hidden = !showBack;
    const backSpan = backBtn.querySelector('.phone-back-label');
    const backText = (override && override.backLabel) || t('setup.back', 'Back');
    if (backSpan && backSpan.textContent !== backText) backSpan.textContent = backText;
  }

  if (titleEl) {
    if (titleEl.hidden !== !hasPage) titleEl.hidden = !hasPage;
    const rawTitle = hasPage ? (override && override.title) || pageTitleFor(page) : '';
    const nextTitle = rawTitle.replace(/\s*\u25be\s*$/u, '').trim();
    const tappable = Boolean(hasPage && override?.onTitleClick);
    const hasChev = Boolean(titleEl.querySelector('.phone-title-chev'));
    if (tappable) {
      if (!hasChev || titleEl.textContent !== nextTitle) {
        titleEl.innerHTML = String(
          html`<span class="phone-title-text">${nextTitle}</span><svg class="phone-title-chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`
        );
      }
    } else if (hasChev || titleEl.textContent !== nextTitle) {
      titleEl.textContent = nextTitle;
    }
    titleEl.classList.toggle('is-tappable', tappable);
    titleEl.classList.toggle('is-settings-page', page?.id === 'management-window');
    if (tappable) {
      titleEl.setAttribute('role', 'button');
      titleEl.setAttribute('tabindex', '0');
      titleEl.setAttribute('aria-haspopup', 'dialog');
      titleEl.setAttribute('aria-label', override?.titleAriaLabel || nextTitle);
    } else {
      titleEl.removeAttribute('role');
      titleEl.removeAttribute('tabindex');
      titleEl.removeAttribute('aria-haspopup');
      titleEl.removeAttribute('aria-label');
    }
  }

  if (actionBtn) {
    const act = hasPage ? override?.primaryAction : null;
    if (act && act.label) {
      actionBtn.textContent = act.label;
      actionBtn.setAttribute('aria-label', act.ariaLabel || act.label);
      actionBtn.hidden = false;
    } else {
      actionBtn.hidden = true;
      actionBtn.textContent = '';
    }
  }

  const customActions = hasPage && Array.isArray(override?.actions) ? override.actions : [];
  const hasCustomActions = customActions.length > 0;
  document.body.classList.toggle('phone-has-custom-actions', hasCustomActions);
  if (actionsWrap) {
    actionsWrap.hidden = !hasCustomActions;
    if (!hasCustomActions) {
      if (actionsWrap.childElementCount) actionsWrap.replaceChildren();
    } else {
      actionsWrap.innerHTML = String(
        html`${customActions.map((a, idx) => {
          const icon = a.iconHref
            ? html`<svg class="ic" aria-hidden="true"><use href="${a.iconHref}"/></svg>`
            : a.iconHtml
              ? raw(a.iconHtml)
              : html`<span>${a.label || ''}</span>`;
          return html`<button type="button" class="phone-header-orb" data-phone-hdr-act="${idx}"${a.id ? html` data-phone-hdr-id="${a.id}"` : ''} aria-label="${a.ariaLabel || a.label || ''}" title="${a.ariaLabel || a.label || ''}">${icon}</button>`;
        })}`
      );
    }
  }
}

/**
 * Configures the unified mobile Top App Bar while a page is open.
 * @param {{ title?: string, backLabel?: string, onBack?: (() => any) | null, onTitleClick?: (() => void) | null, titleAriaLabel?: string, primaryAction?: { label: string, onClick: () => void, ariaLabel?: string } | null, action?: { label: string, onClick: () => void, ariaLabel?: string } | null, actions?: Array<{ id?: string, iconHref?: string, iconHtml?: string, label?: string, ariaLabel?: string, onClick: () => void }>, pageId?: string }} [opts]
 */
export function setPhoneHeader(opts = {}) {
  const act = opts.primaryAction || opts.action;
  const actions = Array.isArray(opts.actions) ? opts.actions.filter((a) => a && typeof a.onClick === 'function') : [];
  _headerOverride = {
    title: typeof opts.title === 'string' ? opts.title : '',
    backLabel: typeof opts.backLabel === 'string' ? opts.backLabel : '',
    onBack: typeof opts.onBack === 'function' ? opts.onBack : null,
    onTitleClick: typeof opts.onTitleClick === 'function' ? opts.onTitleClick : null,
    titleAriaLabel: typeof opts.titleAriaLabel === 'string' ? opts.titleAriaLabel : '',
    primaryAction: act && typeof act.onClick === 'function' ? act : null,
    actions,
    pageId: typeof opts.pageId === 'string' ? opts.pageId : '',
  };
  renderPhoneHeader();
}

/** Resets custom Top App Bar overrides back to automatic page-title extraction.
 *  When given a string pageId, only clears if that page owns the active override. */
export function clearPhoneHeader(page) {
  if (typeof page === 'string' && page) {
    if (_headerOverride?.pageId !== page) return;
    _headerOverride = null;
    renderPhoneHeader();
    return;
  }
  _headerOverride = null;
  renderPhoneHeader(page === undefined ? topPage() : page);
}

if (typeof globalThis !== 'undefined') {
  /** @type {any} */ (globalThis).kibotoPhoneShell = {
    setHeader: setPhoneHeader,
    clearHeader: clearPhoneHeader,
  };
}

let _lastAlertCounts = { total: 0, actionable: 0 };

/** @param {number | { total?: number, actionable?: number }} countOrObj */
export function updatePhoneAlertsBadge(countOrObj) {
  const total =
    countOrObj && typeof countOrObj === 'object'
      ? Math.max(0, Number(countOrObj.total) || 0)
      : Math.max(0, Number(countOrObj) || 0);
  const actionable =
    countOrObj && typeof countOrObj === 'object' ? Math.max(0, Number(countOrObj.actionable) || 0) : total;
  _lastAlertCounts = { total, actionable };
  const badge = document.getElementById('phone-alerts-badge');
  const btn = document.getElementById('phone-alerts-btn');
  if (badge) {
    if (actionable > 0) {
      badge.textContent = total > 9 ? '9+' : String(total); // the panel's own number, not a part of it
      badge.classList.remove('is-info-dot');
      badge.hidden = false;
    } else if (total > 0) {
      badge.textContent = '';
      badge.classList.add('is-info-dot');
      badge.hidden = false;
    } else {
      badge.textContent = '';
      badge.classList.remove('is-info-dot');
      badge.hidden = true;
    }
  }
  if (btn) {
    btn.classList.toggle('has-unread', actionable > 0 || total > 0);
    btn.classList.toggle('has-actionable', actionable > 0);
    btn.setAttribute(
      'aria-label',
      actionable > 0
        ? t(
            'phone.alerts_actionable',
            '{count, plural, one {Alerts, # needs attention} other {Alerts, # need attention}}',
            { count: total }
          )
        : total > 0
          ? t('phone.alerts_info', '{count, plural, one {Alerts, # unread update} other {Alerts, # unread updates}}', {
              count: total,
            })
          : t('phone.alerts', 'Alerts')
    );
  }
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
  if (page.id === 'kib-window') return 'kib';
  if (page.id === 'management-window') return 'settings';
  if (page.id === 'containers-manager-window') return 'all';
  if (page.id === 'notif-center-panel' || page.id === 'phone-alerts-page') {
    return ['home', 'files', 'all', 'kib', 'settings'].includes(openedFrom) ? openedFrom : 'home';
  }
  return ['settings', 'all', 'kib', 'files'].includes(openedFrom) ? openedFrom : 'home';
}

/** All currently open pages in z-index descending order (single pass over PAGE_SELECTOR). */
function openPages(root = document) {
  /** @type {Array<{ el: HTMLElement, z: number }>} */
  const list = [];
  root.querySelectorAll(PAGE_SELECTOR).forEach((el) => {
    const zi = openZIndex(el);
    if (zi !== null) list.push({ el: /** @type {HTMLElement} */ (el), z: zi });
  });
  list.sort((a, b) => b.z - a.z);
  return list.map((entry) => entry.el);
}

function closeAllPages(pages = openPages()) {
  for (const el of pages) {
    closePage(el);
    if (isOpen(el)) el.style.display = 'none';
  }
}

function closeHardwarePanel() {
  if (!document.body.classList.contains('hwd-is-open')) return;
  import('./hardware-drawer.js').then((m) => m.closeHardwareDrawer()).catch(() => {});
}

function openTab(id, label = '') {
  // A tab change closes every page. Keep the current tab and draft until
  // the user accepts leaving Settings, before changing any shell state.
  if (openPages().some((page) => page.id === 'management-window')) {
    guardDirtyNavigation(() => switchTab(id, label));
  } else switchTab(id, label);
}

function switchTab(id, label) {
  const gen = ++navGen;
  openedFrom = id;
  const isLauncherTab = id === 'home' || id === 'all';
  navTarget = isLauncherTab ? 'launcher' : 'page';
  awaitingPage = isLauncherTab ? 0 : Date.now() + PAGE_WAIT_MS;
  if (awaitingPage) scheduleAwaitFallback();
  const pages = openPages();
  const curTop = pages[0] || null;
  document.body.classList.remove('phone-selection-mode');
  if (id === 'files' && curTop?.matches('.file-manager-window')) {
    const fm = /** @type {any} */ (curTop)._fm;
    if (fm && typeof fm.goHome === 'function') {
      hideLoadingShell();
      closeHardwarePanel();
      if (!fm.atHome) fm.goHome();
      else {
        fm.selectedPaths?.clear?.();
        fm.updateSelectionToolbar?.();
        curTop.querySelector('.fm-home')?.scrollTo?.({ top: 0 });
      }
      clearPhoneHeader(curTop.id || 'file-manager-window');
      document.body.classList.remove('phone-bar-scrolled');
      schedule();
      return;
    }
  }
  const alreadyMatchesTab =
    (id === 'files' && Boolean(curTop?.matches('.file-manager-window'))) ||
    (id === 'kib' && curTop?.id === 'kib-window') ||
    (id === 'settings' && curTop?.id === 'management-window');
  const needsShell =
    (!isLauncherTab && !alreadyMatchesTab) || (id === 'all' && !document.querySelector('#phone-launcher > .phone-all'));
  if (needsShell) showLoadingShell(label);
  else hideLoadingShell();
  closeHardwarePanel();
  closeAllPages(pages);
  clearPhoneHeader(null);
  document.body.classList.remove('phone-bar-scrolled');
  if (id === 'home') showView('home');
  else if (id === 'all') showAllApps(gen);
  else {
    const routeKey = TAB_ROUTES[id];
    runRouteSafe(ROUTES[routeKey], gen);
  }
  if (!isLauncherTab && (topPage() || hardwarePanelOpen() || dialogOpen())) hideLoadingShell();
  schedule();
}

/** Opens the Notification Center as a full-screen page (or fallback Needs attention page). */
export function openCenterPage() {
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
  syncBarTitle('all');
  openPhoneApps(launcher)
    .then((ok) => {
      if (gen !== navGen || launcherView !== 'all') return;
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

/** What needs attention now, each with its Open button, and the history one tap away (UX-37). */
export async function openAlertsPage() {
  const { renderAlertsPage } = await import('./phone-shell-alerts.js');
  return renderAlertsPage(schedule);
}

/** A page with its own way back (File Explorer's folder history, Settings sub-pages) goes back there first. */
function stepBack(page) {
  return Boolean(page && typeof page.pageBack === 'function' && page.pageBack());
}

const DIALOGS =
  'dialog[open], #confirm-toast-modal, [role="dialog"][aria-modal="true"], [role="alertdialog"], .smart-modal-window[role="dialog"]';
let backEntry = false;
let ignorePop = false;
/** @type {(() => void) | null} */
let _unsubEdgeSwipe = null;
let _edgeSwipeGen = 0;

const openNativeDialogs = () =>
  /** @type {HTMLDialogElement[]} */ (
    [...document.querySelectorAll('dialog[open]')].filter(
      (el) =>
        !el.hasAttribute('data-closing') && !el.matches(PAGE_SELECTOR) && !el.querySelector(PAGE_SELECTOR) && isOpen(el)
    )
  );

function closeNativeDialog(dlg) {
  const ev = new Event('cancel', { cancelable: true });
  dlg.dispatchEvent(ev);
  if (ev.defaultPrevented) return;
  dlg.close?.();
  if (dlg.hasAttribute('open')) {
    dlg.removeAttribute('open');
    dlg.dispatchEvent(new Event('close'));
  }
}

function openBottomSheet() {
  const el = document.getElementById('mobile-bottom-sheet');
  return el &&
    !el.hasAttribute('data-closing') &&
    (el.classList.contains('open') || (el.style.display && el.style.display !== 'none'))
    ? el
    : null;
}

function closeBottomSheet(sheet) {
  const btn = /** @type {HTMLElement | null} */ (
    sheet.querySelector('#sheet-cancel-btn') || document.getElementById('mobile-sheet-backdrop')
  );
  if (btn) btn.click();
  else {
    sheet.classList.remove('open');
    sheet.style.display = 'none';
  }
}

function openDialogs() {
  return [...document.querySelectorAll(DIALOGS)].filter((el) => {
    if (
      el.id === 'mobile-bottom-sheet' ||
      el.tagName === 'DIALOG' ||
      el.matches(PAGE_SELECTOR) ||
      el.querySelector(PAGE_SELECTOR)
    )
      return false;
    return typeof el.checkVisibility === 'function'
      ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && isOpen(el)
      : isOpen(el);
  });
}

const dialogLayerCount = () => openNativeDialogs().length + (openBottomSheet() ? 1 : 0) + openDialogs().length;
const dialogOpen = () => dialogLayerCount() > 0;

const CLOSE_BUTTON = '.win-btn.close-btn, .close-btn, .modal-close-btn, .modal-close, [data-close], [data-sheet-x]';

function stackZ(el) {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    const z = parseInt(window.getComputedStyle(n).zIndex, 10);
    if (!Number.isNaN(z)) return z;
  }
  return 0;
}

function closeTopDialog() {
  const nd = openNativeDialogs();
  if (nd.length) return void closeNativeDialog(nd[nd.length - 1]);
  const sh = openBottomSheet();
  if (sh) return void closeBottomSheet(sh);
  const before = openDialogs();
  const top = before.reduce((a, d) => {
    if (a.contains(d)) return d;
    if (d.contains(a)) return a;
    return stackZ(d) >= stackZ(a) ? d : a;
  }, before[0]);
  (top || document).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  const after = openDialogs();
  if (!top || after.length !== before.length || after.some((d) => !before.includes(d))) return;
  /** @type {HTMLElement | null} */ (top.querySelector(CLOSE_BUTTON))?.click();
}

const DIALOG_WAIT_MS = 400;

function afterDialogCloses(beforeCount, done, waited = 0) {
  const nowCount = dialogLayerCount();
  if (nowCount > beforeCount) return;
  if (nowCount < beforeCount) done();
  else if (waited < DIALOG_WAIT_MS) setTimeout(() => afterDialogCloses(beforeCount, done, waited + 50), 50);
}

function tabTapped(id, tries = 5, label = '') {
  const beforeCount = dialogLayerCount();
  if (!beforeCount) return void openTab(id, label);
  if (tries <= 0) return;
  closeTopDialog();
  schedule();
  if (!dialogLayerCount()) openTab(id, label);
  else afterDialogCloses(beforeCount, () => tabTapped(id, tries - 1, label));
}

const hardwarePanelOpen = () =>
  document.body.classList.contains('hwd-is-open') ||
  Boolean(document.getElementById('hw-drawer')?.classList.contains('open'));

const hasDismissibleLayer = () =>
  Boolean(
    dialogOpen() ||
    hardwarePanelOpen() ||
    topPage() ||
    (document.body.classList.contains('phone-shell') && launcherView !== 'home')
  );

function followBackEntry(active) {
  if (active && !backEntry) {
    const { pathname, search, hash } = window.location;
    if (hash.startsWith('#/')) history.replaceState(history.state, '', pathname + search);
    history.pushState({ zettPhonePage: true }, '', pathname + search + hash);
    backEntry = true;
  } else if (!active && backEntry) {
    backEntry = false;
    if (history.state?.zettPhonePage) {
      ignorePop = true;
      history.back();
    }
  }
}

export function handleBackAction() {
  navGen += 1;
  navTarget = 'launcher';
  awaitingPage = 0;
  hideLoadingShell();
  const nd = openNativeDialogs();
  if (nd.length) return (closeNativeDialog(nd[nd.length - 1]), schedule(), true);
  const sh = openBottomSheet();
  if (sh) return (closeBottomSheet(sh), schedule(), true);
  if (hardwarePanelOpen()) {
    const hw = document.getElementById('hw-drawer');
    /** @type {HTMLElement | null} */ (hw?.querySelector('.hwd-close'))?.click();
    if (hardwarePanelOpen()) {
      closeHardwarePanel();
      document.body.classList.remove('hwd-is-open');
      hw?.classList.remove('open');
      document.getElementById('hw-drawer-backdrop')?.classList.remove('open');
    }
    return (schedule(), true);
  }
  const page = topPage();
  const dlgs = openDialogs();
  if (dlgs.length) {
    const allInsidePage = Boolean(page && typeof page.pageBack === 'function' && dlgs.every((d) => page.contains(d)));
    if (allInsidePage && stepBack(page)) return (schedule(), true);
    return (closeTopDialog(), schedule(), true);
  }
  if (page) {
    const override = activeHeaderOverride(page);
    if ((override?.onBack && override.onBack() !== false) || stepBack(page)) return (schedule(), true);
    closePage(page);
    if (topPage() === page) page.style.display = 'none';
    return (schedule(), true);
  }
  if (document.body.classList.contains('phone-shell') && launcherView !== 'home')
    return (showView('home'), schedule(), true);
  schedule();
  return false;
}

export function onPhoneBack() {
  if (ignorePop) {
    ignorePop = false;
    return;
  }
  if (!backTracking()) return;
  backEntry = false;
  handleBackAction();
  if (hasDismissibleLayer()) followBackEntry(true);
}

function startEdgeSwipeBack() {
  const gen = ++_edgeSwipeGen;
  import('../phone-gestures.js')
    .then((m) => {
      if (gen !== _edgeSwipeGen || !document.body.classList.contains('phone-shell')) return;
      _unsubEdgeSwipe?.();
      _unsubEdgeSwipe = m.installEdgeSwipeBack({
        canBack: hasDismissibleLayer,
        onBack: () => (triggerHaptic('light'), handleBackAction()),
      });
    })
    .catch(() => {});
}

const RELEVANT_SELECTOR = `${PAGE_SELECTOR}, dialog, ${DIALOGS}, #mobile-bottom-sheet, #hw-drawer, #phone-shell, #management-modal-overlay, .smart-modal-backdrop`;
const IGNORED_SUBTREE_SELECTOR = '.fm-viewport, .pa-main, #mon-panel-root, .kib-chat-messages';
let _lastHwdOpen = false;

function inIgnoredSubtree(node) {
  if (!node || node.nodeType !== 1) return false;
  return Boolean(/** @type {Element} */ (node).closest?.(IGNORED_SUBTREE_SELECTOR));
}

function nodeRelevant(node, checkSubtree = true) {
  if (!node || node.nodeType !== 1) return false;
  const el = /** @type {Element} */ (node);
  if (el === document.body) return false;
  if (inIgnoredSubtree(el)) return false;
  if (el.matches(RELEVANT_SELECTOR)) return true;
  if (!checkSubtree) return false;
  return el.childElementCount > 0 && Boolean(el.querySelector(RELEVANT_SELECTOR));
}

/** True only when a DOM mutation batch touches a page, dialog, shell, or hardware drawer. */
export function isRelevantDomChange(records) {
  for (const r of records || []) {
    if (r.type === 'attributes') {
      if (r.target === document.body) {
        if (r.attributeName === 'class' && hardwarePanelOpen() !== _lastHwdOpen) return true;
        continue;
      }
      if (nodeRelevant(r.target, false)) return true;
    } else if (r.type === 'childList') {
      if (inIgnoredSubtree(r.target)) continue;
      for (const n of r.addedNodes || []) if (nodeRelevant(n, true)) return true;
      for (const n of r.removedNodes || []) if (nodeRelevant(n, true)) return true;
    }
  }
  return false;
}

function onDomRecords(records) {
  if (isRelevantDomChange(records)) schedule();
}

export function syncPhoneShell() {
  sync();
}

function sync() {
  const page = topPage();
  const hwdOpen = hardwarePanelOpen();
  const dlgOpen = dialogOpen();
  _lastHwdOpen = hwdOpen;
  const isShell = document.body.classList.contains('phone-shell');
  const wasPageOpen = document.body.classList.contains('phone-page-open');
  const tabs = isShell ? document.querySelectorAll('#phone-tabs [data-phone-tab]') : null;

  followBackEntry(hasDismissibleLayer());
  if (!isShell) return;

  if (page !== _lastTopPage) {
    if (!page || (_headerOverride?.pageId && _headerOverride.pageId !== page.id)) {
      _headerOverride = null;
    } else if (_headerOverride && !_headerOverride.pageId && _lastTopPage) {
      _headerOverride = null;
    }
    _lastTopPage = page;
  }

  if (wasPageOpen !== Boolean(page)) document.body.classList.toggle('phone-page-open', Boolean(page));
  if (!page || !page.matches('.file-manager-window')) {
    document.body.classList.remove('phone-selection-mode');
  }
  const fsNodes = [...document.querySelectorAll('.kb-phone-fullscreen')];
  let hasLiveFs = false;
  for (const el of fsNodes) {
    const htmlEl = /** @type {HTMLElement} */ (el);
    const hiddenByClassOrAttr =
      Boolean(htmlEl.closest('[hidden], .window-minimized')) ||
      htmlEl.style.display === 'none' ||
      window.getComputedStyle(htmlEl).display === 'none';
    if (hiddenByClassOrAttr) {
      htmlEl.classList.remove('kb-phone-fullscreen');
    } else {
      hasLiveFs = true;
    }
  }
  if (document.body.classList.contains('kb-phone-fs-open') && !hasLiveFs) {
    document.body.classList.remove('kb-phone-fs-open');
  }
  const launcherEl = document.getElementById('phone-launcher');
  const shouldScrollBorder = !page && Boolean(launcherEl && launcherEl.scrollTop > 4);
  if (document.body.classList.contains('phone-bar-scrolled') !== shouldScrollBorder) {
    document.body.classList.toggle('phone-bar-scrolled', shouldScrollBorder);
  }
  renderPhoneHeader(page);

  if (page || hwdOpen || dlgOpen) {
    awaitingPage = 0;
    hideLoadingShell();
  }
  const opening = !page && Date.now() < awaitingPage;
  if (!page && !opening) {
    if (launcherView !== 'all') hideLoadingShell();
    openedFrom = launcherView;
    refreshHealth();
  }
  const current = opening ? openedFrom : tabForPage(page);
  syncBarTitle(current);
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
let pendingRaf = 0;
function schedule() {
  if (pending) return;
  pending = true;
  pendingRaf = (window.requestAnimationFrame || ((fn) => setTimeout(fn, 16)))(() => {
    pending = false;
    pendingRaf = 0;
    if (backTracking()) sync();
  });
}

function fmtRate(bytes) {
  const b = Number(bytes) || 0;
  if (b >= 1048576) return `${formatFixed(b / 1048576, 1)} MB/s`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB/s`;
  return `${Math.round(b)} B/s`;
}

function sparklinePath(samples) {
  if (samples.length < 4) return '';
  const eco =
    document.documentElement.dataset.performanceMode === 'eco' || document.body?.dataset?.performanceMode === 'eco';
  const reduced = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  if (eco || reduced) return '';
  const n = samples.length;
  return samples
    .map((v, i) => {
      const x = Math.round((i / (n - 1)) * 120 * 10) / 10;
      const y = Math.round((16 - (Math.max(0, Math.min(100, v)) / 100) * 14) * 10) / 10;
      return `${i === 0 ? 'M' : 'L'}${x} ${y}`;
    })
    .join(' ');
}

export function syncHardwareCardsVisibility(user = currentUser(), stats = state.latestStats, root = document) {
  const scopes = user?.scopes || [];
  const hasHwScope =
    !user || hasScope(scopes, 'system:view') || hasScope(scopes, 'hardware:read') || hasScope(scopes, 'logs:read');
  const statsOmitHw = Boolean(stats && stats.cpu == null && stats.mem == null && stats.net == null);
  const hideHw = !hasHwScope || statsOmitHw;
  const bento2 = /** @type {HTMLElement | null} */ (root.querySelector('#phone-shell .phone-bento-2'));
  const netCard = /** @type {HTMLElement | null} */ (root.querySelector('#phone-shell .phone-stat-net'));
  if (bento2) bento2.hidden = hideHw;
  if (netCard) netCard.hidden = hideHw;
}

export function updateStatus(stats, root = document) {
  if (!stats) return;
  updateHost(stats.system?.hostname ?? stats.hostname);
  syncHardwareCardsVisibility(currentUser(), stats, root);
  const set = (key, text) => {
    const el = root.querySelector(`[data-phone-stat="${key}"]`);
    if (el && text != null) el.textContent = text;
  };
  if (stats.cpu?.util != null) {
    const util = Math.max(0, Math.min(100, Number(stats.cpu.util)));
    set('cpu', `${Math.round(util)}%`);
    _cpuSamples.push(util);
    if (_cpuSamples.length > 12) _cpuSamples.shift();
    const sparkPath = root.querySelector('[data-phone-spark="cpu"] path');
    if (sparkPath) sparkPath.setAttribute('d', sparklinePath(_cpuSamples));
  }
  const tempEl = root.querySelector('[data-phone-stat-temp="cpu"]');
  if (tempEl) {
    const rawTemp = stats.cpu?.temp;
    if (rawTemp != null && Number(rawTemp) > 0) {
      const temp = Math.round(Number(rawTemp));
      tempEl.textContent = `${temp}°C`;
      tempEl.classList.remove('is-empty');
      tempEl.classList.toggle('is-warn', temp >= 75 && temp < 80);
      tempEl.classList.toggle('is-crit', temp >= 80);
    } else {
      tempEl.textContent = '';
      tempEl.classList.add('is-empty');
      tempEl.classList.remove('is-warn', 'is-crit');
    }
  }
  const memPct = stats.mem?.pct ?? stats.mem?.percent;
  if (memPct != null && Number.isFinite(Number(memPct))) {
    const p = Math.max(0, Math.min(100, Number(memPct)));
    set('ram', `${Math.round(p)}%`);
    const ramBar = /** @type {HTMLElement | null} */ (root.querySelector('[data-phone-bar="ram"]'));
    if (ramBar) {
      ramBar.style.width = `${p}%`;
      ramBar.classList.toggle('is-warn', p >= 85 && p < 95);
      ramBar.classList.toggle('is-crit', p >= 95);
    }
  }
  const ramSub = root.querySelector('[data-phone-stat-sub="ram"]');
  if (ramSub && stats.mem) {
    if (stats.mem.used_gb != null && stats.mem.total_gb != null) {
      ramSub.textContent = `${Math.round(Number(stats.mem.used_gb))}/${Math.round(Number(stats.mem.total_gb))} GB`;
    } else if (typeof stats.mem.used === 'number' && typeof stats.mem.total === 'number' && stats.mem.total > 0) {
      ramSub.textContent = `${Math.round(stats.mem.used / 1073741824)}/${Math.round(stats.mem.total / 1073741824)} GB`;
    }
  }
  if (stats.storage?.used) {
    set(
      'storage',
      t('phone.storage_of', '{used} of {total}', {
        used: formatSizeWords(stats.storage.used),
        total: formatSizeWords(stats.storage.total),
      })
    );
  }
  const stPctRaw = stats.storage?.pct;
  const stPct =
    stPctRaw != null && Number.isFinite(Number(stPctRaw)) ? Math.max(0, Math.min(100, Number(stPctRaw))) : null;
  const stPctEl = root.querySelector('[data-phone-stat-pct="storage"]');
  if (stPctEl && stats.storage) stPctEl.textContent = stPct != null ? `${Math.round(stPct)}%` : '';
  const stBar = /** @type {HTMLElement | null} */ (root.querySelector('[data-phone-bar="storage"]'));
  if (stBar && stats.storage) {
    stBar.style.width = stPct != null ? `${stPct}%` : '0%';
    stBar.classList.toggle('is-warn', stPct != null && stPct >= 85 && stPct < 95);
    stBar.classList.toggle('is-crit', stPct != null && stPct >= 95);
  }
  const asleepEl = root.querySelector('#phone-stat-asleep');
  if (asleepEl && Array.isArray(stats.disks)) {
    const asleep = stats.disks.filter((d) => d && !d.is_nvme && !d.usb && !d.virtual && d.standby).length;
    const asleepText = asleepEl.querySelector('.phone-asleep-text');
    if (asleep > 0) {
      if (asleepText)
        asleepText.textContent = t('phone.asleep_count', '{n, plural, one {# asleep} other {# asleep}}', { n: asleep });
      asleepEl.classList.remove('is-empty');
    } else {
      if (asleepText) asleepText.textContent = '';
      asleepEl.classList.add('is-empty');
    }
  }
  if (stats.net) {
    set(
      'net',
      `↓ ${fmtRate(stats.net.rx_rate ?? stats.net.rx_bytes_sec)} · ↑ ${fmtRate(stats.net.tx_rate ?? stats.net.tx_bytes_sec)}`
    );
  }
  const up = String(stats.system?.uptime_str || stats.uptime || '').trim();
  if (up) set('uptime', t('phone.up_short', 'Up {uptime}', { uptime: up }));
}

const HEALTH_EVERY_MS = 60000;
let healthAt = 0;

export async function refreshHealth(force = false, root = document) {
  const box = root.querySelector('#phone-shell .phone-health');
  if (!box || (!force && Date.now() - healthAt < HEALTH_EVERY_MS)) return null;
  healthAt = Date.now();
  try {
    const [ov, summary] = await Promise.all([overview(), api.get('/api/system/status-summary')]);
    updateHost(summary?.hostname ?? summary?.host_name);
    const sentence = ov.statusSentence(summary);
    _lastBarStatusText = sentence || '';
    const st = String(summary?.status || summary?.level || '').toLowerCase();
    const items = Array.isArray(summary?.items) ? summary.items : [];
    const itemCount = items.length;
    const hasCritical = items.some((i) => i?.level === 'critical');
    const uncheckedCount = Array.isArray(summary?.unchecked) ? summary.unchecked.length : 0;
    const isUnknown = st === 'unknown';
    _lastBarStatusTone =
      st === 'crit' || st === 'critical' || st === 'error' || hasCritical
        ? 'crit'
        : st === 'warn' || st === 'warning' || st === 'attention' || itemCount > 0 || uncheckedCount > 0 || isUnknown
          ? 'warn'
          : 'ok';
    persistBarCache();
    syncBarStatus();
    if (_lastBarStatusTone === 'ok') {
      box.innerHTML = '';
      box.hidden = true;
    } else {
      box.innerHTML = ov
        .statusHtml(summary)
        .replace(/id="ov-list"/g, 'id="phone-ov-list" class="ov-list"')
        .replace(/aria-controls="ov-list"/g, 'aria-controls="phone-ov-list"');
      box.hidden = false;
    }
    announceChange('phone-health', sentence);
    return summary;
  } catch {
    box.hidden = true;
    return null;
  } finally {
    keepHealthRoom(box);
  }
}

function keepHealthRoom(box) {
  box.style.removeProperty('min-height');
  KibotoEventBus.emit('boot:tall', { id: 'phone-health', px: box.hidden ? 0 : box.offsetHeight });
}

export function holdHealthRoom(root = document) {
  const box = /** @type {HTMLElement | null} */ (root.querySelector('#phone-shell .phone-health'));
  const px = Number(readHints().tall?.['phone-health']);
  if (!box || !(px > 0)) return;
  box.hidden = false;
  box.style.setProperty('min-height', `${px}px`);
}

let unwatch = null;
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
    unwatchCompact = watchDom({
      attributes: ['style', 'class', 'hidden', 'aria-hidden', 'open'],
      onRecords: onDomRecords,
    });
    schedule();
  } else {
    if (!document.body.classList.contains('phone-shell')) window.removeEventListener('popstate', onPhoneBack);
    unwatchCompact?.();
    unwatchCompact = null;
    backEntry = false;
  }
}

let barSize = null;
let barRaf = 0;
let lastTopH = '';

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

/** Restores topbar DOM slots moved/added while the phone shell was active. */
let _userPillHome = null;
let _navAbort = null;

function mountTopAppBar(shell) {
  const nav = document.querySelector('.suite-navbar');
  const backMarkup = html`<button type="button" id="phone-back" class="phone-back" hidden><span aria-hidden="true">‹</span> <span class="phone-back-label" data-i18n="setup.back">${t('setup.back', 'Back')}</span></button>`;
  const titleMarkup = html`<span id="phone-page-title" class="phone-page-title" hidden></span>`;

  if (!nav) {
    shell.insertAdjacentHTML('afterbegin', String(html`${backMarkup}${titleMarkup}`));
    return;
  }

  _navAbort?.abort();
  _navAbort = new AbortController();
  const sig = _navAbort.signal;

  hydrateBarCache();
  const brand = nav.querySelector('.suite-brand');
  if (brand && !brand.querySelector('#phone-bar-title')) {
    if (!brand.querySelector('#phone-bar-mascot')) {
      brand.insertAdjacentHTML('beforeend', KIB_BAR_MASCOT_HTML);
    }
    const textWrap = document.createElement('span');
    textWrap.id = 'phone-bar-brand-text';
    textWrap.className = 'phone-bar-brand-text';
    const barTitle = document.createElement('span');
    barTitle.id = 'phone-bar-title';
    barTitle.className = 'phone-bar-title';
    barTitle.dataset.i18n = 'phone.home';
    barTitle.textContent = homeTitleText();
    const barStatus = document.createElement('span');
    barStatus.id = 'phone-bar-status';
    barStatus.className = 'phone-bar-status';
    barStatus.setAttribute('data-live', '');
    barStatus.innerHTML =
      '<span class="phone-bar-dot" aria-hidden="true"></span><span class="phone-bar-status-text"></span>';
    textWrap.append(barTitle, barStatus);
    brand.appendChild(textWrap);
    syncBarStatus();
  }

  if (!document.getElementById('phone-back')) {
    nav.insertAdjacentHTML('afterbegin', String(html`${backMarkup}${titleMarkup}`));
  }

  const pills = nav.querySelector('.suite-telemetry-pills');
  if (pills) {
    if (!document.getElementById('phone-header-action')) {
      const actBtn = document.createElement('button');
      actBtn.type = 'button';
      actBtn.id = 'phone-header-action';
      actBtn.className = 'phone-header-action';
      actBtn.hidden = true;
      pills.appendChild(actBtn);
    }
    if (!document.getElementById('phone-header-actions')) {
      const actWrap = document.createElement('div');
      actWrap.id = 'phone-header-actions';
      actWrap.className = 'phone-header-actions';
      actWrap.hidden = true;
      pills.appendChild(actWrap);
    }
    if (!document.getElementById('phone-alerts-btn')) {
      const alertsBtn = document.createElement('button');
      alertsBtn.type = 'button';
      alertsBtn.id = 'phone-alerts-btn';
      alertsBtn.className = 'phone-alerts-btn';
      alertsBtn.setAttribute('aria-label', t('phone.alerts', 'Alerts'));
      alertsBtn.setAttribute('data-i18n-aria-label', 'phone.alerts');
      alertsBtn.innerHTML = html`<svg class="ic" aria-hidden="true"><use href="#i-bell"/></svg><span id="phone-alerts-badge" class="phone-alerts-badge" data-live hidden></span>`;
      pills.appendChild(alertsBtn);
    }
    const userPill = document.getElementById('topbar-user-pill');
    if (userPill && userPill.parentElement !== pills) {
      _userPillHome = { parent: userPill.parentElement, next: userPill.nextSibling };
      pills.appendChild(userPill);
    }
  }

  // Sync existing unread/actionable counts from dock badge if already rendered
  const dockBadge = document.getElementById('dock-notif-badge');
  if (dockBadge && dockBadge.dataset.actionable !== undefined) {
    updatePhoneAlertsBadge({
      total: parseInt(dockBadge.dataset.total || '0', 10) || 0,
      actionable: parseInt(dockBadge.dataset.actionable || '0', 10) || 0,
    });
  } else if (dockBadge && dockBadge.style.display !== 'none' && dockBadge.textContent) {
    updatePhoneAlertsBadge(parseInt(dockBadge.textContent, 10) || _lastAlertCounts.actionable);
  } else {
    updatePhoneAlertsBadge(_lastAlertCounts);
  }

  // Sync existing running jobs count from topbar badge if already rendered
  const jobsBadge = document.getElementById('topbar-jobs-count');
  if (jobsBadge && !jobsBadge.hidden && jobsBadge.textContent) {
    const n = parseInt(jobsBadge.textContent, 10) || 0;
    if (n > 0 && _lastJobsSummary.count === 0) updatePhoneTasksCard(n);
    else updatePhoneTasksCard(_lastJobsSummary);
  } else {
    updatePhoneTasksCard(_lastJobsSummary);
  }

  nav.addEventListener(
    'pointerdown',
    (e) => {
      if (/** @type {HTMLElement | null} */ (e.target)?.closest?.('#phone-alerts-btn')) {
        prefetchWindow('notif')?.catch?.(() => {});
      }
    },
    { passive: true, signal: sig }
  );

  nav.addEventListener(
    'click',
    (e) => {
      const target = /** @type {HTMLElement} */ (e.target);
      const hdrOrb = /** @type {HTMLElement | null} */ (target.closest('[data-phone-hdr-act]'));
      if (target.closest('#phone-back')) {
        triggerHaptic('light');
        handleBackAction();
      } else if (target.closest('#phone-page-title.is-tappable')) {
        triggerHaptic('light');
        activeHeaderOverride(topPage())?.onTitleClick?.();
      } else if (hdrOrb) {
        triggerHaptic('light');
        const idx = Number(hdrOrb.dataset.phoneHdrAct);
        activeHeaderOverride(topPage())?.actions?.[idx]?.onClick?.();
      } else if (target.closest('#phone-header-action')) {
        activeHeaderOverride(topPage())?.primaryAction?.onClick?.();
      } else if (target.closest('#phone-alerts-btn')) {
        triggerHaptic('light');
        closeHardwarePanel();
        openCenterPage();
        schedule();
      }
    },
    { signal: sig }
  );

  nav.addEventListener(
    'keydown',
    (e) => {
      if (
        (e.key === 'Enter' || e.key === ' ') &&
        /** @type {HTMLElement | null} */ (e.target)?.matches?.('#phone-page-title.is-tappable')
      ) {
        e.preventDefault();
        activeHeaderOverride(topPage())?.onTitleClick?.();
      }
    },
    { signal: sig }
  );
}

function unmountTopAppBar() {
  _navAbort?.abort();
  _navAbort = null;
  document.getElementById('phone-bar-mascot')?.remove();
  document.getElementById('phone-bar-brand-text')?.remove();
  document.getElementById('phone-bar-title')?.remove();
  document.getElementById('phone-bar-status')?.remove();
  document.getElementById('phone-alerts-btn')?.remove();
  document.getElementById('phone-header-action')?.remove();
  document.getElementById('phone-header-actions')?.remove();
  document.getElementById('phone-back')?.remove();
  document.getElementById('phone-page-title')?.remove();
  const userPill = document.getElementById('topbar-user-pill');
  if (userPill && _userPillHome?.parent) {
    const { parent, next } = _userPillHome;
    parent.insertBefore(userPill, next && next.parentNode === parent ? next : null);
    _userPillHome = null;
  }
}

function openRouteNow(route, label = '') {
  if (!ROUTES[route]) return;
  const gen = ++navGen;
  navTarget = 'page';
  openedFrom = launcherView;
  awaitingPage = Date.now() + PAGE_WAIT_MS;
  scheduleAwaitFallback();
  if (label) showLoadingShell(label);
  runRouteSafe(ROUTES[route], gen);
  if (topPage() || hardwarePanelOpen() || dialogOpen()) {
    awaitingPage = 0;
    hideLoadingShell();
  }
  schedule();
}

function resolveStatRoute(kind) {
  const user = currentUser();
  const order = kind === 'storage' ? ['drives', 'storage'] : ['performance', 'hardware'];
  for (const r of order) {
    if (ROUTES[r] && (!user || canOpen(r, user))) return r;
  }
  return '';
}

function openHealthDestination() {
  const user = currentUser();
  const route =
    !user || canOpen('drives', user)
      ? 'drives'
      : canOpen('hardware', user)
        ? 'hardware'
        : canOpen('storage', user)
          ? 'storage'
          : 'overview';
  openRouteNow(route);
}

let _busBound = false;
function bindPhoneEvents() {
  if (_busBound) return;
  _busBound = true;
  KibotoEventBus.on('notif:unread', (n) => updatePhoneAlertsBadge(n));
  KibotoEventBus.on('notif:counts', (c) => updatePhoneAlertsBadge(c));
  KibotoEventBus.on('jobs:count', (n) => updatePhoneTasksCard(n));
  KibotoEventBus.on('jobs:summary', (s) => updatePhoneTasksCard(s));
  KibotoEventBus.on('phone:header', (opts) => setPhoneHeader(opts || {}));
  KibotoEventBus.on('phone:header-clear', () => clearPhoneHeader());
  KibotoEventBus.on('desktop-prefs:changed', () => {
    if (document.body.classList.contains('phone-shell')) refreshPhonePinned();
  });
  KibotoEventBus.on('session:user', (u) => {
    if (!u) clearBarCache();
    if (document.body.classList.contains('phone-shell')) {
      refreshPhonePinned();
      syncHardwareCardsVisibility(u);
    }
  });
  if (typeof window !== 'undefined') {
    window.addEventListener('kiboto:lang-changed', () => {
      if (!document.body.classList.contains('phone-shell')) return;
      refreshPhonePinned();
      updatePhoneTasksCard(_lastJobsSummary);
      updatePhoneAlertsBadge(_lastAlertCounts);
      syncBarTitle();
      renderPhoneHeader();
    });
  }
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
    _headerOverride = null;
    _lastTopPage = null;
    if (pendingRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(pendingRaf);
    pending = false;
    pendingRaf = 0;
    const openSh = openBottomSheet();
    if (openSh) closeBottomSheet(openSh);
    hideLoadingShell();
    followTopBar(null);
    unmountTopAppBar();
    shell?.remove();
    _edgeSwipeGen += 1;
    _unsubEdgeSwipe?.();
    _unsubEdgeSwipe = null;
    unwatch?.();
    unwatch = null;
    _lastHost = '';
    _lastBarStatusText = '';
    _lastBarStatusTone = 'ok';
    _cpuSamples = [];
    document.querySelectorAll('.kb-phone-fullscreen').forEach((el) => el.classList.remove('kb-phone-fullscreen'));
    document.body.classList.remove(
      'phone-page-open',
      'phone-root-tab',
      'phone-bar-scrolled',
      'phone-own-tabs',
      'phone-selection-mode',
      'phone-has-custom-actions',
      'kb-phone-fs-open'
    );
    window.removeEventListener('popstate', onPhoneBack);
    backEntry = false;
    ignorePop = false;
    if (wasPhone) /** @type {any} */ (window).DockManager?.render?.();
    return;
  }
  if (shell) return;
  bindPhoneEvents();
  window.addEventListener('popstate', onPhoneBack);
  startEdgeSwipeBack();
  launcherView = 'home';
  shell = document.createElement('div');
  shell.id = 'phone-shell';
  shell.innerHTML = html`<div id="phone-launcher" class="phone-launcher" data-view="home">${raw(launcherHtml())}</div>
    <nav id="phone-tabs" class="phone-tabs" data-i18n-aria-label="phone.tabs" aria-label="${t('phone.tabs', 'Main sections')}">${raw(tabsHtml())}</nav>`;
  ensureLoadingShell(shell);
  document.body.appendChild(shell);
  mountTopAppBar(shell);
  const launcherEl = shell.querySelector('#phone-launcher');
  syncLauncherInert(launcherEl, 'home');
  launcherEl?.addEventListener(
    'scroll',
    () => {
      document.body.classList.toggle('phone-bar-scrolled', launcherEl.scrollTop > 4);
    },
    { passive: true }
  );
  holdHealthRoom();
  followTopBar(document.querySelector('.suite-navbar'));
  syncHardwareCardsVisibility(currentUser());
  import('./session.js')
    .then((m) => {
      const u = m.getCurrentUser();
      hideUnusable(shell, u);
      syncHardwareCardsVisibility(u);
    })
    .catch(() => {});
  const tabPrefetch = { files: 'file-manager-window', kib: 'kib-window', settings: 'management-window' };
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
      if (el?.closest?.('[data-phone-all-apps]')) {
        warmPhoneApps();
        return;
      }
      const statCard = /** @type {HTMLElement | null} */ (el?.closest?.('[data-phone-stat-route]'));
      if (statCard?.dataset.phoneStatRoute) {
        const r = resolveStatRoute(statCard.dataset.phoneStatRoute);
        if (r) prefetchRoute(r);
        return;
      }
      const tile = /** @type {HTMLElement | null} */ (el?.closest?.('[data-phone-open]'));
      if (tile?.dataset.phoneOpen) prefetchRoute(tile.dataset.phoneOpen);
    },
    { passive: true }
  );
  let pinTimer = 0;
  let pinClearTimer = 0;
  let pinSuppressed = false;
  let pinOpenedInGesture = false;
  let pinStart = /** @type {{ x: number, y: number } | null} */ (null);
  const clearPinPress = () => {
    clearTimeout(pinTimer);
    pinTimer = 0;
    pinStart = null;
  };
  const schedulePinReset = () => {
    clearTimeout(pinClearTimer);
    pinClearTimer = /** @type {any} */ (
      setTimeout(() => {
        pinSuppressed = false;
        pinOpenedInGesture = false;
        pinClearTimer = 0;
      }, 400)
    );
  };
  const onPinRelease = () => {
    clearPinPress();
    if (pinSuppressed || pinOpenedInGesture) schedulePinReset();
  };
  shell.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      const pin = /** @type {HTMLElement | null} */ (
        /** @type {Element | null} */ (e.target)?.closest?.('.phone-pin-tile[data-app-id]')
      );
      if (!pin?.dataset.appId) return;
      clearPinPress();
      clearTimeout(pinClearTimer);
      pinClearTimer = 0;
      pinSuppressed = false;
      pinOpenedInGesture = false;
      pinStart = { x: e.clientX || 0, y: e.clientY || 0 };
      const appId = pin.dataset.appId;
      pinTimer = /** @type {any} */ (
        setTimeout(() => {
          pinTimer = 0;
          pinSuppressed = true;
          pinOpenedInGesture = true;
          triggerHaptic('medium');
          openPinnedCustomizeSheet(appId);
        }, 500)
      );
    },
    { passive: true }
  );
  shell.addEventListener(
    'pointermove',
    (e) => {
      if (!pinTimer || !pinStart) return;
      if (Math.hypot((e.clientX || 0) - pinStart.x, (e.clientY || 0) - pinStart.y) > 10) clearPinPress();
    },
    { passive: true }
  );
  shell.addEventListener('pointerup', onPinRelease, { passive: true });
  shell.addEventListener('pointercancel', onPinRelease, { passive: true });
  launcherEl?.addEventListener('scroll', clearPinPress, { passive: true });
  shell.addEventListener('contextmenu', (e) => {
    const pin = /** @type {HTMLElement | null} */ (
      /** @type {Element | null} */ (e.target)?.closest?.('.phone-pin-tile[data-app-id]')
    );
    if (!pin?.dataset.appId) return;
    e.preventDefault();
    clearPinPress();
    if (pinOpenedInGesture) return;
    pinOpenedInGesture = true;
    schedulePinReset();
    triggerHaptic('medium');
    openPinnedCustomizeSheet(pin.dataset.appId);
  });
  shell.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (pinSuppressed && target.closest('.phone-pin-tile')) {
      pinSuppressed = false;
      e.preventDefault();
      return;
    }
    pinSuppressed = false;
    const tab = target.closest('[data-phone-tab]');
    const tile = target.closest('[data-phone-open]');
    const searchBtn = target.closest('[data-phone-search]');
    const statCard = /** @type {HTMLElement | null} */ (target.closest('[data-phone-stat-route]'));
    if (target.closest('#phone-back')) {
      triggerHaptic('light');
      handleBackAction();
    } else if (searchBtn) {
      triggerHaptic('light');
      if (typeof (/** @type {any} */ (globalThis).openSpotlight) === 'function') {
        /** @type {any} */ (globalThis).openSpotlight('');
      } else {
        openStart({ query: '', opener: searchBtn });
      }
    } else if (target.closest('[data-ov-protect]')) {
      triggerHaptic('light');
      import('./protect-nas.js').then((m) => m.openProtectGuide()).catch(() => {});
    } else if (target.closest('[data-ov-retry]')) {
      triggerHaptic('light');
      refreshHealth(true);
    } else if (target.closest('[data-ov-toggle]')) {
      const toggle = /** @type {HTMLElement} */ (target.closest('[data-ov-toggle]'));
      const open = toggle.getAttribute('aria-expanded') !== 'true';
      toggle.setAttribute('aria-expanded', String(open));
      const list = /** @type {HTMLElement | null} */ (
        toggle.closest('.phone-health')?.querySelector('#phone-ov-list, .ov-list, #ov-list')
      );
      if (list) list.hidden = !open;
      overview()
        .then((ov) => ov.setListShown?.(open))
        .catch(() => {});
    } else if (target.closest('[data-ov-open]')) {
      const route = target.closest('[data-ov-open]').dataset.ovOpen;
      if (ROUTES[route]) ROUTES[route]();
      schedule();
    } else if (target.closest('.phone-health') && !target.closest('button, a')) {
      triggerHaptic('light');
      openHealthDestination();
    } else if (statCard?.dataset.phoneStatRoute) {
      triggerHaptic('light');
      const r = resolveStatRoute(statCard.dataset.phoneStatRoute);
      if (r) openRouteNow(r);
    } else if (target.closest('[data-phone-all-apps]')) {
      triggerHaptic('light');
      tabTapped('all', 5, t('apv.title', 'Apps'));
    } else if (tab) {
      triggerHaptic('light');
      tabTapped(tab.dataset.phoneTab, 5, tab.textContent?.trim() || '');
    } else if (tile?.dataset.phoneOpen) openRouteNow(tile.dataset.phoneOpen, tile.textContent?.trim() || '');
  });
  unwatch = watchDom({ attributes: ['style', 'class', 'hidden', 'aria-hidden', 'open'], onRecords: onDomRecords });
  sync();
  if (state.latestStats) updateStatus(state.latestStats);
  refreshHealth(true);
}

export function initPhoneShell() {
  const mq = window.matchMedia?.(PHONE_QUERY);
  const cq = window.matchMedia?.(COMPACT_QUERY);
  const sq = window.matchMedia?.(SHORT_TOUCH_QUERY);
  const tq = window.matchMedia?.(TABLET_SHELL_QUERY);
  const apply = () => {
    syncShellDataset();
    const signedIn = !document.documentElement.classList.contains('auth-required');
    const phone = isPhone() && signedIn;
    enablePhoneShell(phone);
    setCompactBack(Boolean(cq?.matches) && !phone && signedIn);
  };
  apply();
  document.documentElement.classList.add('phone-checked');
  for (const q of [mq, cq, sq, tq]) q?.addEventListener?.('change', apply);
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

registerPhoneShell(initPhoneShell);
