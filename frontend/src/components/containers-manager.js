/**
 * Kiboto - Dedicated Docker Containers & Services Window Manager
 * Provides a dedicated desktop window for Docker containers with live telemetry,
 * filtering, search, compose stacks, container controls, and app catalog access.
 */

import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { html } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { foldAllItem, foldButtonHtml, isFolded, setFolded, withFolds } from './apps-stack-fold.js';
import { copiesFor, keptLineHtml, onKeptAct, splitKept } from './apps-kept.js';
import { state } from '../state.js';
import { rememberCatalog, wireItems } from './catalog-trust.js';
import {
  bindDiscover,
  bindTabs,
  currentTab,
  discoverHtml,
  goTab,
  openAppPage,
  openPageId,
  phoneBarHtml,
  refreshPage,
  renderCategories,
  renderResults,
  setNavCounts,
  setSearch,
  setStoreData,
  setStoreHandlers,
  showDiscover,
  showTab,
  sideHtml,
  stepBack,
} from './apps-store.js';
import { AppUpdateRun } from './apps-progress.js';
import { renderUpdates, updateLine, updatesHtml } from './apps-updates.js';
import { escapeHtml, reconcileKeyedTable } from '../utils.js';
import { emptyStateHtml } from './empty-state.js';
import { KibotoEventBus } from '../event-bus.js';
import { clearWindowRouteHash, mirrorRouteHash } from '../route-hash.js';
import { nextStop, hideStop } from './app-stop-banner.js';
import { showToast, showConfirmToast, showActionToast } from '../toast.js';
import { openAppMenu } from './app-menu.js';
import { sourceItems } from './app-source-items.js';
import { followJob } from './stack-apply.js';
import { withElevationPassword } from './elevation-password.js';
import { loadTexts, t } from '../i18n.js';
import {
  actionSaid,
  actionError,
  appsSummary,
  canStop,
  canResume,
  condInfo,
  conditionOf,
  conditionRank,
  conditionView,
  needsLook,
  statusLine,
} from './app-condition.js';
import { backupSaid } from './app-backup-said.js';
import {
  accessItems,
  askUpdate,
  dismissItems,
  openAppRestore,
  openNotes,
  notesSupported,
  followUpdateJob,
  recordLoad,
  rolledBackSaid,
  setNotesSupported,
  updateJobSaid,
  updateFacts,
  updateItems,
} from './app-more.js';
import {
  appKey,
  bindReorder,
  chooseFolder,
  folderOf,
  inActiveFolder,
  isPinned,
  keysOf,
  layoutCompare,
  layoutSupported,
  loadLayout,
  renderFolderBar,
  togglePin,
} from './apps-layout.js';
import { appsView, saveAppsView, renderCards, patchCards } from './apps-cards.js';
import { fitAppsColumns } from './apps-columns-fit.js';
import { appsDetailsOn, saveAppsDetails } from './apps-details-pref.js';
import { bindAppsSettings, renderAppsSettings, settingsHtml, showMine } from './apps-settings.js';
import { appSettingsBox, appSettingsOpen, closeAppSettings, openAppSettings } from './apps-app-settings.js';
import { panelParts } from './apps-panel.js';
import { onAskClick, readAsks, showAsks } from './apps-requests.js';
import { bindRoving, rovingRows } from './apps-roving.js';
import { checkSaid, updateAllSaid } from './app-updates-said.js';
import '../styles/containers-lazy.css'; // the window's own sheet loads with this code (NUX-15)
import '../styles/bundles-lazy.css';
import { makeDraggable, bringToFront, toggleWindowMaximize } from './dock.js';
const openContainerInspector = (...args) =>
  import('./container-modal.js').then((m) => m.openContainerInspector(...args));
const openContainerDeleteModal = (...args) =>
  import('./container-modal.js').then((m) => m.openContainerDeleteModal(...args));
const openStackModal = (...args) => import('./stack-modal.js').then((m) => m.openStackModal(...args));
const openStackPickerModal = (...args) => import('./stack-modal.js').then((m) => m.openStackPickerModal(...args));
import {
  appMenu,
  appNeedsPassword,
  appUpdateChoice,
  appUpdateInfo,
  confirmDatabaseUpgrade,
  askGoBack,
  friendlyName,
  isAppRow,
  mergeApps,
  offerStartFix,
  partIds,
  partUpdateInfo,
  runAppAction,
  updateWholeApp,
} from './app-rows.js';
import { watchSideScroll } from '../side-scroll.js';
import { imageRepo } from './catalog-view.js';
import { appsFamilyHtml, installAppsFamily, openFamily } from './apps-family.js';
import {
  createContainerRow as createSharedContainerRow,
  updateContainerRow as updateSharedContainerRow,
  getSelectedContainerIds,
  patchContainerRow,
  isContainerSelected,
  toggleContainerSelected,
  clearSelectedContainers,
  selectAllContainers,
  runBulkContainerAction,
  initSynchronizedTableScrollbars,
  appIconHtml,
  mainAction,
} from './docker-table.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('apps');

// An icon next to translated words: screen readers skip it (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;

let containersWindow = null;
let _cwContainersList = [];
let _cwDockerState = null; // {available, answering, as_of, stale}: whether the list can be trusted
let _cwUpdatesCache = null;
/** @type {AppUpdateRun|null} */
let _cwUpdateRun = null;
/** E3: the apps whose last update can be undone, fetched with the list so the menu opens at once */
let _cwWayBack = {};
let _cwKeepDays = 7; // how long a kept copy no way back remembers stays (App Center's Settings)
let _cwKeptByBase = new Map(); // the old versions updates kept, by the container they were kept for
let _cwFilter = 'all';
let _cwSearchQuery = '';
/** @type {ReturnType<typeof setTimeout> | null} */
let _cwSearchTimer = null;

function clearCwSearchTimer() {
  if (_cwSearchTimer !== null) {
    clearTimeout(_cwSearchTimer);
    _cwSearchTimer = null;
  }
}
let _cwSortCol = null;
let _cwSortDir = 'asc';
let _cwCatalogApps = [];
let _cwCatalogLoading = null;
let _cwPendingPage = ''; // an app's page asked for before the catalog was read
let _cwLoadSeq = 0;
let _cwCatalogSeq = 0;
let _cwListDrawn = false; // the list has been drawn once from the server (and the person's folders)

/** Whether the account may see every app (the App Center window); true while the account isn't known.
 *  Seeing the system (system:view, which a family member has) is not seeing the apps: the server
 *  refuses /api/docker/* to them (ADR 0010), so they get My apps. */
export function managesApps(user) {
  if (!user) return true;
  return (user.scopes || []).some((s) => s === '*' || s === '*:read' || s.startsWith('containers:'));
}

/** Whether the account may install, start, stop and change apps (containers:manage): a read-only
 *  account sees no button the server would refuse. */
export function canManageApps(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!user) return true;
  return (user.scopes || []).some((s) => ['*', 'containers:*', 'containers:manage', 'containers:admin'].includes(s));
}

/** Whether the account may change the household's settings (system:config): the links to them. */
function isAdmin(user = /** @type {any} */ (globalThis).kibotoUser) {
  return Boolean(user) && (user.scopes || []).some((s) => ['*', 'system:*', 'system:config'].includes(s));
}

/** The list as Installed uses it: an update's kept copies are not apps (apps-kept.js), they are
 *  remembered under the container each was kept for. A list split already is kept as it is. */
function setCwList(list) {
  if (list === _cwContainersList) return;
  const split = splitKept(Array.isArray(list) ? list : [], _cwWayBack, _cwKeepDays);
  _cwContainersList = split.rows;
  _cwKeptByBase = split.byBase;
}

export function initContainersManager() {
  if (window._containersManagerInitialized) return;
  window._containersManagerInitialized = true;

  const cIcon = document.getElementById('containers-desktop-icon');
  const openContainers = (e) => {
    if (e && e.type === 'touchend') e.preventDefault();
    openContainersManager();
  };

  if (cIcon) {
    cIcon.addEventListener('click', openContainers);
    cIcon.addEventListener('touchend', openContainers);
    cIcon.addEventListener('dblclick', openContainers);
    cIcon.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openContainers();
      }
    });
  }

  window.openContainersManager = openContainersManager;
  window.openContainersWindow = openContainersManager;
  window.renderContainersWindowTable = renderContainersWindowTable;

  // Inject Window DOM if not already present
  if (!document.getElementById('containers-manager-window')) {
    const html = `
      <div id="containers-manager-window" class="os-window containers-manager-window" style="display: none; width: 1040px; height: 660px; min-width: 680px; min-height: 440px;">
        <div class="os-window-header">
          <div class="os-window-title">
            <svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2" fill="none"><rect x="2" y="2" width="20" height="8" rx="2" ry="2"/><rect x="2" y="14" width="20" height="8" rx="2" ry="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/></svg>
            <span data-i18n="apv.title">${t('apv.title', 'Apps')}</span>
          </div>
          <div class="os-window-controls">
            <button class="win-btn min-btn" id="containers-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
            <button class="win-btn max-btn" id="containers-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
            <button class="win-btn close-btn" id="containers-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
          </div>
        </div>

        <div class="aps-shell">
        ${sideHtml()}
        <div class="aps-stage">
        <div id="aps-installed" class="aps-panel aps-installed" role="region" aria-label="${t('aps.tab_installed', 'Installed')}" data-i18n-aria-label="aps.tab_installed">
        <div id="aps-asks" class="aps-asks" role="region" aria-label="${t('aask.title', 'Requests for apps')}" data-i18n-aria-label="aask.title" hidden></div>
        <!-- Telemetry & Action Strip Header -->
        <div class="containers-telemetry-header">
          <!-- an hgroup, not a div: the phone sheets' "header > div:first-child" column rules are for the
               old head, and the title shares its line with Update all -->
          <hgroup class="aps-inst-top">
            <h2 class="aps-inst-h" id="aps-inst-h">${t('aps.tab_installed', 'Installed')}</h2>
            <p class="aps-inst-counts" id="aps-inst-counts" aria-hidden="true"></p>
          </hgroup>
          <div class="cwm-row">
            <!-- What is true of the apps, said once: the counts, and what needs a look -->
            <div class="cwm-row-2">
              <div class="cw-docker-status-chip is-muted" id="cw-status-chip">
                <span id="cw-stat-daemon" role="status">${t('state.loading', 'Loading…')}</span>
                <button type="button" class="cw-needs-look-btn" id="cw-needs-look-btn" hidden>${t('apv.show_them', 'Show them')}</button>
              </div>
            </div>

            <!-- One main action (Check for updates, or Update all when there are updates); the rest in "⋯" -->
            <div class="cw-action-btns-wrap cwm-row-3">
              <button id="btn-cw-check-updates" class="btn-pill-toggle" title="${t('aps.check_title', 'Look for new versions of the apps now')}" data-i18n-title="aps.check_title">
                <span aria-hidden="true">✓</span> <span>${t('cw.check_updates', 'Check for updates')}</span>
              </button>
              <button id="btn-cw-update-all" class="btn-pill-toggle is-primary" hidden title="${t('aps.update_all_title', 'Update every app that has a new version')}" data-i18n-title="aps.update_all_title">
                <span aria-hidden="true">↑</span> <span>${t('cw.update_all', 'Update all')} (<span id="cw-updates-count-badge">0</span>)</span>
              </button>
              <button id="btn-cw-more" type="button" class="btn-pill-toggle cw-more-btn" aria-haspopup="menu" aria-expanded="false" aria-label="${t('aps.more_label', 'More: restore an app, settings and tools')}" data-i18n-aria-label="aps.more_label" title="${t('aps.more_label', 'More: restore an app, settings and tools')}" data-i18n-title="aps.more_label"><span aria-hidden="true">⋯</span></button>
            </div>
          </div>

          <!-- Filter Pills and Search Bar -->
          <div class="cwm-row-4">
            <div class="cw-docker-filter-pills cwm-row-5">
              <button class="btn-pill-toggle cw-filter-btn active" data-filter="all" aria-pressed="true"><span data-i18n="mgmt.docker_filter_all">${t('mgmt.docker_filter_all', 'All')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="running"><span data-i18n="mgmt.docker_filter_running">${t('mgmt.docker_filter_running', 'Running')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="stopped"><span data-i18n="mgmt.docker_filter_stopped">${t('mgmt.docker_filter_stopped', 'Stopped')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn cw-filter-look" data-filter="look" aria-pressed="false" hidden><span data-i18n="overview.word_look">${t('overview.word_look', 'Needs a look')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn" id="btn-cw-filter-updates" data-filter="updates" style="display: none;"><span data-i18n="mgmt.docker_filter_updates">${t('mgmt.docker_filter_updates', 'Updates')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="compose"><span data-i18n="mgmt.docker_filter_compose">${t('mgmt.docker_filter_compose', 'Stacks')}</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="standalone"><span data-i18n="mgmt.docker_filter_standalone">${t('mgmt.docker_filter_standalone', 'Standalone')}</span></button>
            </div>
            <div class="cw-docker-search-wrap cwm-x-2">
              ${iconSvg('search', 'aps-search-ic')}
              <input type="search" id="cw-docker-search-input" placeholder="${t('acv.search_mine', 'Search my apps')}" aria-label="${t('apv.search', 'Search apps, images, ports…')}" data-i18n-aria-label="apv.search" class="tz-text-input cwm-xs-box">
            </div>
            <div class="cw-view-toggle" role="group" aria-label="${t('apv.view', 'Show the apps as')}" data-i18n-aria-label="apv.view">
              <button type="button" class="btn-pill-toggle is-small cw-view-btn" data-view="table" aria-pressed="true">${t('apv.view_table', 'List')}</button>
              <button type="button" class="btn-pill-toggle is-small cw-view-btn" data-view="cards" aria-pressed="false">${t('apv.view_cards', 'Cards')}</button>
            </div>
          </div>
          <div id="aps-inst-banner" class="aps-inst-banner" hidden></div>
          <div id="cw-folder-bar" class="cw-folder-bar" role="toolbar" aria-label="${t('apv.folders', 'Folders')}" data-i18n-aria-label="apv.folders" hidden></div>
          <div id="cw-live" class="sr-only" aria-live="polite"></div>
        </div>

        <!-- Table Body -->
        <div class="containers-content-body cwm-grow" data-scrollable="true">
          <div class="cw-docker-table-wrap cwm-box">
            <table class="copy-history-table docker-table responsive-cards">
              <thead>
                <tr>
                  <th class="cw-sortable-th" data-sort-col="name" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_name', 'Click to sort by Name')}" data-i18n-title="ui.click_to_sort_by_name">
                    <input type="checkbox" id="cw-docker-select-all" class="cw-select-all" aria-label="${t('apv.select_shown', 'Select all apps shown')}" data-i18n-aria-label="apv.select_shown" title="${t('apv.select_shown', 'Select all apps shown')}" data-i18n-title="apv.select_shown">
                    <span data-i18n="mgmt.tbl_name">${t('mgmt.tbl_name', 'Name')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="cpu" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_cpu', 'Click to sort by CPU / RAM')}" data-i18n-title="ui.click_to_sort_by_cpu">
                    <span data-i18n="mgmt.tbl_telemetry">${t('mgmt.tbl_telemetry', 'CPU / RAM')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="ports" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_ports', 'Click to sort by ports & web UI')}" data-i18n-title="ui.click_to_sort_by_ports">
                    <span data-i18n="apv.tbl_ports">${t('apv.tbl_ports', 'Ports')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="status" role="columnheader" aria-sort="none" tabindex="0" title="${t('apv.sort_status', 'Sort by status: the apps that need a look first')}" data-i18n-title="apv.sort_status">
                    <span data-i18n="apv.tbl_status">${t('apv.tbl_status', 'Status')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-th-open"><span class="sr-only">${t('apps.open', 'Open')}</span></th>
                  <th class="cwm-x-3" data-i18n="mgmt.tbl_actions">${t('mgmt.tbl_actions', 'Actions')}</th>
                </tr>
              </thead>
              <tbody id="cw-docker-containers-tbody">
                <tr><td class="cwm-muted-center" colspan="6">${t('cw.scanning', 'Looking for containers…')}</td></tr>
              </tbody>
            </table>
          </div>
          <div id="cw-cards-grid" class="cw-cards-grid" hidden></div>
          <div id="cw-docker-bulk-bar" class="docker-floating-bulk-bar" style="display: none;">
            <div class="bulk-bar-info">
              <span id="cw-docker-bulk-count" class="bulk-bar-count">${t('aps.selected', '{count} selected', { count: 0 })}</span>
            </div>
            <div class="bulk-bar-actions">
              <button class="btn-bulk-action" data-bulk="start">${ico('▶')} ${t('aps.bulk_start', 'Start')}</button>
              <button class="btn-bulk-action" data-bulk="stop">${ico('⏹')} ${t('aps.bulk_stop', 'Stop')}</button>
              <button class="btn-bulk-action" data-bulk="restart">${ico('🔄')} ${t('aps.bulk_restart', 'Restart')}</button>
              <button class="btn-bulk-action cw-bulk-docker" data-bulk="pause">${ico('⏸')} ${t('cw.pause', 'Pause')}</button>
              <button class="btn-bulk-action cw-bulk-docker" data-bulk="unpause">${ico('▶')} ${t('cw.resume', 'Resume')}</button>
              <button class="btn-bulk-action btn-bulk-delete" data-bulk="delete">${ico('🗑️')} ${t('aps.bulk_remove', 'Remove')}</button>
              <button class="btn-bulk-action btn-bulk-cancel" data-bulk="cancel" title="${t('ui.deselect_all', 'Deselect all')}" data-i18n-title="ui.deselect_all" aria-label="${t('ui.deselect_all', 'Deselect all')}" data-i18n-aria-label="ui.deselect_all">✕</button>
            </div>
          </div>
          ${appsFamilyHtml()}
        </div>
        <!-- The horizontal scrollbar sits on the window's bottom edge, outside the scrolling
             area, as the vertical one sits on its right edge -->
        <div class="docker-table-sticky-scroll cw-window-hscroll" id="cw-docker-table-sticky-scroll" style="display:none;" aria-label="${t('ui.horizontal_scrollbar_bottom', 'Horizontal scrollbar (bottom)')}" data-i18n-aria-label="ui.horizontal_scrollbar_bottom" title="${t('ui.scroll_table_horizontally', 'Scroll table horizontally')}" data-i18n-title="ui.scroll_table_horizontally">
          <div class="docker-table-sticky-scroll-inner" id="cw-docker-table-sticky-scroll-inner"></div>
        </div>
        <div id="aps-appset" class="aps-appset" hidden></div>
        <div id="aps-inspect" class="aps-inspect" hidden></div>
        </div>
        <div id="aps-updates" class="aps-panel aps-updates" role="region" aria-label="${t('mgmt.docker_filter_updates', 'Updates')}" data-i18n-aria-label="mgmt.docker_filter_updates" hidden>${updatesHtml()}</div>
        <div id="aps-discover" class="aps-panel aps-discover" role="region" aria-label="${t('aps.tab_discover', 'Discover')}" data-i18n-aria-label="aps.tab_discover" hidden>${discoverHtml()}</div>
        <div id="aps-settings" class="aps-panel aps-settings" role="region" aria-label="${t('aps.tab_settings', 'Settings')}" data-i18n-aria-label="aps.tab_settings" hidden>${settingsHtml()}</div>
        </div>
        </div>
        ${phoneBarHtml()}
      </div>
    `;
    document.body.insertAdjacentHTML('beforeend', html);
  }

  containersWindow = document.getElementById('containers-manager-window');

  // Window Controls
  const minBtn = document.getElementById('containers-min');
  const maxBtn = document.getElementById('containers-max');
  const closeBtn = document.getElementById('containers-close');

  if (minBtn) {
    minBtn.onclick = (e) => {
      if (e) {
        e.preventDefault();
        e.stopPropagation();
      }
      stopCwAutoRefresh();
      if (containersWindow) {
        containersWindow.classList.add('window-minimized');
        containersWindow.classList.remove('open');
        containersWindow.style.setProperty('display', 'none', 'important');
      }
      if (window.DockManager) window.DockManager.minimize('containers');
      clearWindowRouteHash('containers');
    };
  }

  if (closeBtn) {
    closeBtn.onclick = (e) => {
      if (e) {
        e.preventDefault();
        e.stopPropagation();
      }
      closeContainersManager();
    };
  }

  if (maxBtn) {
    maxBtn.onclick = () => toggleWindowMaximize(containersWindow, 'containers');
  }

  // Quick Action Buttons

  const btnCheckUpdates = /** @type {HTMLButtonElement} */ (document.getElementById('btn-cw-check-updates'));
  if (btnCheckUpdates) btnCheckUpdates.onclick = () => checkUpdatesNow(btnCheckUpdates);
  const btnUpdateAll = /** @type {HTMLButtonElement} */ (document.getElementById('btn-cw-update-all'));
  if (btnUpdateAll) btnUpdateAll.onclick = () => confirmUpdateAll(btnUpdateAll);
  document.getElementById('aps-updates')?.addEventListener('click', onUpdatesClick);

  installAppsFamily(containersWindow);

  // "Show Docker details" (SET-25, Apps decision 1): the simple household view, or everything
  applyAppsDetails(appsDetailsOn());
  // on a phone the filters scroll sideways: they say so at the edge where more is hidden
  for (const row of document.querySelectorAll('#containers-manager-window .cw-docker-filter-pills'))
    watchSideScroll(row);
  const btnMore = document.getElementById('btn-cw-more');
  btnMore?.addEventListener('click', () => openCwMoreMenu(btnMore));

  // the tabs, Discover and the app page (appui-a): what their buttons do here
  bindTabs(containersWindow);
  bindDiscover(containersWindow);
  setStoreHandlers(STORE_HANDLERS);
  bindAppsSettings(containersWindow, SETTINGS_HOOKS);
  // the phone's Back: an app's Settings page first, then the tabs' own steps
  /** @type {any} */ (containersWindow).pageBack = () =>
    closeAppSettings() || closeCwAppPage() || stepBack(containersWindow);
  KibotoEventBus.on('apps:install', onAppInstall);
  // Approve or Decline a request for an app, at the top of Installed or on the app's page
  containersWindow.addEventListener('click', (e) => {
    if (e.target instanceof Element) onAskClick(e.target, { install: STORE_HANDLERS.install, done: refreshAsks });
  });

  // Filter Buttons
  containersWindow.querySelectorAll('.cw-filter-btn').forEach((btn) => {
    btn.addEventListener('click', () => setCwFilter(btn.dataset.filter || 'all'));
  });
  // the sentence "2 apps stopped unexpectedly" is a button to those apps (the "Needs a look" filter)
  document.getElementById('cw-needs-look-btn')?.addEventListener('click', () => setCwFilter('look'));
  containersWindow.querySelectorAll('.cw-view-btn').forEach((btn) => {
    btn.addEventListener('click', () => onViewChosen(btn.dataset.view || 'table'));
  });
  applyAppsView();

  // Search Input (debounced 100 ms; clearing applies immediately)
  const searchInput = document.getElementById('cw-docker-search-input');
  if (searchInput) {
    const applySearch = () => {
      clearSelectedContainers();
      renderContainersWindowTable();
      updateCwBulkBar();
    };
    searchInput.addEventListener('input', (e) => {
      _cwSearchQuery = (/** @type {HTMLInputElement} */ (e.target).value || '').trim().toLowerCase();
      clearCwSearchTimer();
      if (!_cwSearchQuery) {
        applySearch();
      } else {
        _cwSearchTimer = setTimeout(() => {
          _cwSearchTimer = null;
          applySearch();
        }, 100);
      }
    });
  }

  // Table Sorting
  const sortHeaders = containersWindow.querySelectorAll('.cw-sortable-th');
  sortHeaders.forEach((th) => {
    th.addEventListener('click', (e) => {
      if (
        /** @type {HTMLElement} */ (e.target).id === 'cw-docker-select-all' ||
        /** @type {HTMLElement} */ (e.target).closest('#cw-docker-select-all')
      )
        return;
      sortCwBy(th, sortHeaders);
    });
    // Enter and Space sort as a click does: the headers could be reached with Tab but not used
    th.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      if (/** @type {HTMLElement} */ (e.target).id === 'cw-docker-select-all') return;
      e.preventDefault();
      sortCwBy(th, sortHeaders);
    });
  });

  // Select All Containers Checkbox
  const selectAll = /** @type {HTMLInputElement} */ (document.getElementById('cw-docker-select-all'));
  if (selectAll) {
    selectAll.addEventListener('change', (e) => {
      e.stopPropagation();
      const tbody = document.getElementById('cw-docker-containers-tbody');
      if (!tbody) return;
      if (selectAll.checked) {
        // Only containers matching the current filter/search: a bulk delete must
        // never hit containers the user could not see.
        selectAllContainers(getCwFilteredContainerIds());
        selectAllContainers(_cwFilteredList.filter(isAppRow).map((r) => r.id)); // their boxes show ticked
      } else {
        clearSelectedContainers();
      }
      tbody.querySelectorAll('.docker-row-select').forEach((chk) => {
        const cid = chk.dataset.id;
        const isChecked = isContainerSelected(cid);
        chk.checked = isChecked;
        const tr = chk.closest('tr');
        if (tr) {
          if (isChecked) tr.classList.add('docker-row-selected');
          else tr.classList.remove('docker-row-selected');
        }
      });
      updateCwBulkBar();
    });
  }

  // Floating Bulk Action Bar Buttons
  const bulkBar = document.getElementById('cw-docker-bulk-bar');
  if (bulkBar) {
    bulkBar.addEventListener('click', (e) => {
      const btn = /** @type {HTMLElement} */ (e.target).closest('.btn-bulk-action');
      if (!btn) return;
      e.stopPropagation();
      const action = btn.dataset.bulk;
      if (action) {
        executeBulkContainerAction(action);
      }
    });
  }

  // Live Event Bus Subscriptions for instant reactive updates
  KibotoEventBus.on('docker:action', () => {
    loadContainersData(true);
  });
  KibotoEventBus.on('docker:containers:refresh', () => {
    loadContainersData(true);
  });
  KibotoEventBus.on('docker:containers-updated', () => {
    loadContainersData(true);
  });
  KibotoEventBus.on('stats:updated', (stats) => {
    if (!stats || !Array.isArray(stats.docker)) return;
    _cwLastSseAt = Date.now();
    if (!containersWindow) {
      containersWindow = document.getElementById('containers-manager-window');
    }
    if (!containersWindow) return;
    if (
      containersWindow.style.display === 'none' ||
      containersWindow.classList.contains('minimized') ||
      containersWindow.classList.contains('window-minimized')
    ) {
      _cwStatsDirty = true;
      return;
    }
    onCwStatsTick(stats.docker);
  });
  KibotoEventBus.on('window:state-changed', (d) => {
    if (d?.id !== 'containers' || d?.action !== 'restore') return;
    if (!containersWindow) {
      containersWindow = document.getElementById('containers-manager-window');
    }
    if (
      !containersWindow ||
      containersWindow.style.display === 'none' ||
      containersWindow.classList.contains('minimized') ||
      containersWindow.classList.contains('window-minimized')
    ) {
      return;
    }
    if (_cwStatsDirty && currentTab() === 'installed' && Array.isArray(state.latestStats?.docker)) {
      _cwStatsDirty = false;
      onCwStatsTick(state.latestStats.docker);
    }
  });

  // Enable drag and bringToFront
  if (containersWindow) {
    makeDraggable(containersWindow, containersWindow.querySelector('.os-window-header'), 'containers');
    containersWindow.addEventListener('mousedown', () => bringToFront(containersWindow));
  }
}

let _cwAutoRefreshTimer = null;
let _isCwAutoRefreshing = false;
let _cwAutoRefreshCount = 0;
let _cwLastSseAt = 0;
let _cwStatsDirty = false;

// Live container data arrives over SSE (stats:updated), so there is no REST poll.
// A slow watchdog refreshes update badges and falls back to HTTP only when the
// stream has gone quiet.
export const CW_WATCHDOG_MS = 15000;
export const CW_SSE_STALE_MS = 10000;
const CW_UPDATES_EVERY_TICKS = 4; // ~60 s

// An updated container is up to date at once: its badge and the Updates count drop now,
// then the server's list replaces this guess.
export function markCwContainerUpdated(name, id) {
  const map = _cwUpdatesCache?.containers;
  if (!map) return;
  let dropped = false;
  for (const key of [name, id]) {
    const entry = key && map[key];
    if (entry?.has_update) {
      entry.has_update = false;
      entry.status = 'up_to_date';
      dropped = true;
    }
  }
  if (dropped) {
    _cwUpdatesCache.updates_available_count = Math.max(0, (_cwUpdatesCache.updates_available_count || 1) - 1);
    updateCwUpdatesUI(_cwUpdatesCache.updates_available_count);
  }
}

export function _setCwUpdatesCacheForTesting(value) {
  _cwUpdatesCache = value;
}

export function refreshCwUpdatesStatus() {
  return api
    .get('/api/docker/updates/status')
    .then((res) => {
      _cwUpdatesCache = res;
      updateCwUpdatesUI(res?.updates_available_count || 0);
      // Updates on screen follows: an update that ended (here, from Jobs or by itself) leaves it
      if (containersWindow && currentTab() === 'updates') renderCwUpdates();
    })
    .catch(() => {});
}

/** An update came to an end, however it ended: the check's answer and the list are read again,
 *  so Updates drops what was updated without a Check now. */
async function cwAfterUpdate() {
  await Promise.all([refreshCwUpdatesStatus(), loadContainersData()]);
  renderContainersWindowTable(_cwContainersList);
}

export function startCwAutoRefresh() {
  if (_cwAutoRefreshTimer) return;
  refreshCwUpdatesStatus();
  _cwAutoRefreshTimer = setInterval(async () => {
    if (typeof document !== 'undefined' && document.hidden) return;
    if (!containersWindow) {
      containersWindow = document.getElementById('containers-manager-window');
    }
    if (!containersWindow) return;
    if (
      containersWindow.hidden ||
      containersWindow.hasAttribute('inert') ||
      containersWindow.style.display === 'none' ||
      containersWindow.classList.contains('minimized') ||
      containersWindow.classList.contains('window-minimized')
    ) {
      return;
    }

    if (_isCwAutoRefreshing) return;
    _isCwAutoRefreshing = true;
    try {
      _cwAutoRefreshCount++;
      if (_cwAutoRefreshCount % CW_UPDATES_EVERY_TICKS === 0) {
        refreshCwUpdatesStatus();
      }
      if (Date.now() - _cwLastSseAt > CW_SSE_STALE_MS) {
        await loadContainersData(true);
      }
    } catch (e) {
      console.warn('CW watchdog refresh error:', e);
    } finally {
      _isCwAutoRefreshing = false;
    }
  }, CW_WATCHDOG_MS);
}

export function stopCwAutoRefresh() {
  if (_cwAutoRefreshTimer) {
    clearInterval(_cwAutoRefreshTimer);
    _cwAutoRefreshTimer = null;
  }
}

export function _resetCwAutoRefreshForTesting() {
  stopCwAutoRefresh();
  _isCwAutoRefreshing = false;
  _cwAutoRefreshCount = 0;
  _cwLastSseAt = 0;
  _cwContainersList = [];
  _cwKeptByBase = new Map();
  _cwUpdatesCache = null;
  if (_cwUpdateRun) _cwUpdateRun.active = false;
  _cwUpdateRun = null;
  _cwCatalogApps = [];
  _cwPendingPage = '';
}

/** The tab an opening asks for (deep links, Settings' old routes): a view name or none. */
const VIEW_TABS = {
  catalog: 'discover',
  installed: 'installed',
  updates: 'updates',
  family: 'installed',
  settings: 'settings',
  app: 'discover',
};

/** Shows the tab or app page an opening asks for; with none, the tab shown last (Installed at first). */
function showView(opts) {
  const tab = VIEW_TABS[opts.view] || currentTab();
  if (opts.view === 'app' && opts.id && openPageId() === opts.id) return; // the page itself set the address
  if (opts.view === 'app' && opts.id) {
    if (!openAppPage(containersWindow, opts.id, { push: false })) {
      showDiscover(containersWindow); // the catalog is not here yet: its page opens once it is
      _cwPendingPage = opts.id;
    }
  } else if (opts.view === 'catalog') showDiscover(containersWindow);
  else showTab(containersWindow, tab);
  onTabShown(currentTab());
}

/** Whether the window is open on screen now (not closed or in the dock). */
function cwOnScreen() {
  return Boolean(
    containersWindow &&
    containersWindow.style.display !== 'none' &&
    !containersWindow.classList.contains('window-minimized') &&
    !containersWindow.classList.contains('minimized')
  );
}

function closeContainersManager() {
  clearCwSearchTimer();
  stopCwAutoRefresh();
  // an app's page goes with the window: its log stream and terminal close (unsaved edits too)
  if (containersWindow?.querySelector('#aps-inspect:not([hidden])')) pageModule().then((m) => m.closeAppPage(true));
  if (containersWindow) {
    containersWindow.classList.add('window-minimized');
    containersWindow.classList.remove('open');
    containersWindow.style.setProperty('display', 'none', 'important');
  }
  if (window.DockManager) window.DockManager.unregister('containers');
  clearWindowRouteHash('containers');
}

export function openContainersManager(opts = {}) {
  if (!managesApps(/** @type {any} */ (globalThis).kibotoUser)) {
    import('./my-apps.js').then((m) => m.openMyApps()).catch(() => {}); // only their own apps (ADR 0010)
    return;
  }
  if (!containersWindow) {
    containersWindow = document.getElementById('containers-manager-window');
  }
  if (!containersWindow) return;
  opts = opts || {};
  applyRoles();
  // a step inside the open window (a tab, an app's page, Back): only that view changes
  const light = cwOnScreen() && VIEW_TABS[opts.view] && opts.view !== 'family' && !opts.search;
  showView(opts);
  if (typeof window !== 'undefined' && window.location.hash.startsWith('#/apps'))
    mirrorRouteHash('containers', window.location.hash);
  if (light) {
    if (opts.update) updateByName(String(opts.update));
    return;
  }

  if (window.DockManager) {
    if (!window.DockManager.windows['containers']?.el) {
      window.DockManager.register('containers', containersWindow, '#i-chip', t('apv.title', 'Apps'));
    }
    if (window.DockManager.windows['containers']) {
      window.DockManager.windows['containers'].onClose = closeContainersManager;
    }
    window.DockManager.restore('containers');
  }

  containersWindow.classList.remove('window-minimized');
  containersWindow.style.removeProperty('display');
  containersWindow.style.display = 'flex';
  bringToFront(containersWindow);
  KibotoEventBus.emit('window:open', { id: 'containers-manager-window' });
  applyPendingAppState('containers');
  if (_cwContainersList.length === 0) {
    const swrList = readSwr('containers:list')?.data;
    if (Array.isArray(state.latestStats?.docker) && state.latestStats.docker.length > 0) {
      setCwList(state.latestStats.docker);
      renderContainersWindowTable(_cwContainersList);
      renderAppsSummary();
    } else if (swrList && Array.isArray(swrList.containers)) {
      if (swrList.status && typeof swrList.status === 'object') _cwDockerState = swrList.status;
      setCwList(swrList.containers);
      renderContainersWindowTable(_cwContainersList);
      renderAppsSummary();
    }
  }
  if ((opts.view === 'discover' || opts.view === 'catalog') && _cwCatalogApps.length === 0) {
    const swrCat = readSwr('containers:catalog')?.data;
    if (swrCat) {
      const catList = swrCat.templates || swrCat.apps || (Array.isArray(swrCat) ? swrCat : []);
      if (catList.length) {
        _cwCatalogApps = catList;
        rememberCatalog(_cwCatalogApps);
        renderCwCatalogGrid(true);
      }
    }
  }
  // "For the family" sits under the list: it shows once the list is drawn, not at the top of an
  // empty list to jump down when the apps come (a refresh with Apps open moved it)
  const family = /** @type {HTMLElement | null} */ (containersWindow.querySelector('#apps-family'));
  if (family && !_cwListDrawn) family.hidden = true;
  startCwAutoRefresh();
  const listed = loadContainersData();
  if (opts.update) Promise.resolve(listed).then(() => updateByName(String(opts.update)));
  if (!_cwCatalogApps.length) setTimeout(prefetchCwCatalog, 2000); // logos, wiring; not needed for the first paint
  // folders, pins and the person's order; notes come with the same server (hidden without them)
  const laidOut = loadLayout().then((ok) => {
    setNotesSupported(ok);
    if (ok) renderContainersWindowTable();
  });
  Promise.allSettled([listed, laidOut]).then(() => {
    _cwListDrawn = true;
    if (family) family.hidden = false;
  });
  if (canManageApps()) refreshAsks(); // requests for apps wait for whoever installs them
  if (opts.view === 'family') openFamily(containersWindow, opts.part); // from People's link rows (SET-19)
  if (opts.view === 'catalog' && opts.search) presetCwCatalogSearch(opts.search); // the HTTPS guide (SET-25)
}

/** Security's suggested fixes (later-security): an app's own update, as its row's Update (the same
 *  question first, the same safe update); nothing when the app is not listed. */
function updateByName(name) {
  const c = _cwContainersList.find((x) => x.name === name);
  if (c) cwContainerAct('update-single', c.id, c.name);
  else showToast(t('toast.update_failed', 'Update failed: {error}', { error: name }), 'error');
}

/** Looks for new versions now (Installed's "Check for updates", Updates' "Check now"). */
async function checkUpdatesNow(btn) {
  if (_cwUpdateRun?.active) return;
  _cwUpdateRun = null;
  btn.disabled = true;
  const orig = btn.innerHTML;
  btn.innerHTML = '<span aria-hidden="true">⏳</span> <span>' + escapeHtml(t('cw.checking', 'Checking…')) + '</span>';
  try {
    const res = await api.post('/api/docker/updates/check');
    _cwUpdatesCache = res;
    const count = res.updates_available_count || 0;
    updateCwUpdatesUI(count);
    showToast(...checkSaid(res)); // "up to date" only when every check answered (SET-14)
    await loadContainersData();
  } catch (err) {
    showToast(t('toast.update_check_failed', 'Update check failed: {error}', { error: err.message }), 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = orig;
  }
}

/** Updates every app with a new version, after asking (Installed's and Updates' "Update all"). */
function confirmUpdateAll(btn) {
  if (_cwUpdateRun?.active) return;
  showConfirmToast(
    t('cw.update_all_title', 'Update all containers?'),
    t(
      'apv.update_all_msg',
      'Each app with a new version is backed up first, then updated one after the other. An app that does not come up again goes back to the version before by itself. It shows in Tasks.'
    ),
    async () => {
      if (btn.hasAttribute('data-upd-all')) return runInlineUpdate();
      btn.disabled = true;
      showToast(t('toast.batch_container_update_initiated', 'Batch container update initiated…'), 'info');
      try {
        const done = await api.post('/api/docker/updates/apply-all');
        await updateAllFollowed(done);
      } catch (err) {
        showToast(t('toast.batch_update_failed', 'Batch update failed: {error}', { error: err.message }), 'error');
      } finally {
        btn.disabled = false;
        await cwAfterUpdate();
      }
    },
    null,
    { okText: `↑ ${t('cw.update_all', 'Update all')}`, cancelText: t('common.cancel', 'Cancel'), isUpdate: true }
  );
}

/** The apps Updates lists: the counted apps with a new version. */
function cwUpdateRows() {
  return cwCountedList().filter((c) => Boolean(cwUpdateInfo(c)?.has_update));
}

/** Draws Updates (its own place, appcv-a). */
function renderCwUpdates() {
  renderUpdates(/** @type {HTMLElement} */ (document.getElementById('aps-updates')), cwUpdateRows(), {
    canManage: canManageApps(),
    checkedAt: Number(_cwUpdatesCache?.checked_at) || 0,
    info: cwUpdateInfo,
    run: _cwUpdateRun,
  });
}

/** One update request, even if the list refreshes or a replacement gets a new ID. */
async function runInlineUpdate(row = null) {
  if (!canManageApps() || _cwUpdateRun?.active) return;
  const rows = cwUpdateRows();
  if (!rows.length || (row && !rows.some((c) => c.id === row.id))) return;
  const run = new AppUpdateRun(row ? [row] : rows, renderCwUpdates);
  run.order = rows.map((c) => c.name);
  _cwUpdateRun = run;
  renderCwUpdates();
  /** @type {HTMLElement|null} */ (
    document.querySelector('#aps-upd-list [data-status="waiting"] .aps-upd-name')
  )?.focus({ preventScroll: true });
  try {
    if (!row) {
      const started = await api.post('/api/docker/updates/apply-all');
      if (!started?.job_id && !started?.job) {
        run.items.clear();
        await updateAllFollowed(started);
      } else await run.batch(started);
    } else if (isAppRow(row)) {
      const started = await updateWholeApp(row, encodeURIComponent(row.stack));
      if (!started || started.status === 'up_to_date') run.items.clear();
      else {
        run.id = started.job;
        await run.follow();
      }
    } else {
      await run.single(() =>
        withElevationPassword((extra) => {
          // The server forgets the tentative job when it asks for a password.
          run.id = '';
          return updateImageAsking(row.id, row.name, extra, () => {
            run.id = '';
          });
        })
      );
      if (run.items.get(row.name)?.status === 'updated') markCwContainerUpdated(row.name, row.id);
    }
  } catch (err) {
    run.fail(err);
  } finally {
    try {
      if (run === _cwUpdateRun) await cwAfterUpdate();
    } finally {
      run.active = false;
      if (run === _cwUpdateRun) renderCwUpdates();
    }
  }
}

/** Updates' buttons: Check now, Update all and each app's Update. */
function onUpdatesClick(e) {
  if (!canManageApps() || _cwUpdateRun?.active) return;
  const btn = e.target instanceof Element ? /** @type {HTMLButtonElement | null} */ (e.target.closest('button')) : null;
  if (!btn || btn.disabled || btn.hidden) return;
  if (btn.hasAttribute('data-upd-check')) return checkUpdatesNow(btn);
  if (btn.hasAttribute('data-upd-all')) return confirmUpdateAll(btn);
  const row = cwUpdateRows().find((c) => c.id === btn.dataset.updOne);
  if (!row) return;
  return askUpdate(row.name, updateFacts(row, _cwUpdatesCache), () => runInlineUpdate(row), isAppRow(row));
}

/** A tab came into view: Discover loads the catalog the first time, Settings reads its switches. */
function onTabShown(tab) {
  if (tab === 'discover') {
    if (!_cwCatalogApps.length) loadCwCatalogData();
    else storeSync();
  }
  if (tab === 'settings') renderCwSettings();
  if (tab === 'updates') renderCwUpdates();
  if (tab !== 'installed') {
    document.getElementById('cw-docker-table-sticky-scroll')?.style.setProperty('display', 'none');
    pauseCwAppPage(); // an app's page stops its live log and terminal while hidden
  } else {
    if (_cwStatsDirty && Array.isArray(state.latestStats?.docker)) {
      _cwStatsDirty = false;
      onCwStatsTick(state.latestStats.docker);
    }
    containersWindow?.querySelector('.cw-docker-table-wrap')?._syncScrollbarsController?.update();
  }
}

/** The person's role on the window: read-only accounts lose the buttons the server would refuse. */
function applyRoles() {
  const manage = canManageApps();
  containersWindow?.classList.toggle('cw-readonly', !manage);
  containersWindow?.classList.toggle('aps-admin', isAdmin());
  setStoreData({ canManage: manage });
}

/** What Discover's and the app page's buttons do. */
const STORE_HANDLERS = {
  install: (id) =>
    import('./management.js').then((m) => {
      if (typeof m.openAppDeployModal === 'function') m.openAppDeployModal(id);
    }),
  update: (box, btn) => cwContainerAct('update-single', box.id, box.name, btn),
  // an installed app that is stopped or has no web page: its row in Installed
  showInstalled: (box) => {
    goTab(containersWindow, 'installed');
    onTabShown('installed');
    const input = /** @type {HTMLInputElement | null} */ (document.getElementById('cw-docker-search-input'));
    if (input) {
      input.value = box.name || '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
  },
  remove: (id) => removeSideloaded(id),
  ownApp: () =>
    import('./add-own-app.js').then((m) => m.openAddOwnApp({ done: () => loadContainersData() })).catch(() => {}),
  tab: (tab) => onTabShown(tab),
};

/** The requests for apps waiting for an answer: the strip in Installed and the app pages. */
async function refreshAsks() {
  const asks = await readAsks();
  showAsks(document.getElementById('aps-asks'), asks);
  setStoreData({ asks });
  if (openPageId()) refreshPage(containersWindow);
  return asks;
}

/** An install moved on (app-installs.js): the cards and the open page say so; a finished one
 *  reloads the list, so its card says Open. */
function onAppInstall(job) {
  if (!containersWindow || !_cwCatalogApps.length) return;
  storeSync();
  if (job && job.done) loadContainersData(true);
}

/** E7: an app added from a link leaves the catalog again; an installed copy keeps running. */
async function removeSideloaded(id) {
  try {
    await api.delete(`/api/docker/catalog/sideload/${encodeURIComponent(id)}`);
    _cwCatalogApps = _cwCatalogApps.filter((a) => a.id !== id);
    if (openPageId() === id) showDiscover(containersWindow);
    renderCwCatalogGrid(true);
    showToast(t('catalog.removed_link', 'Taken out of the catalog. An installed copy keeps running.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

/** The catalog in the background, once: the wiring questions (each app's icon comes with the list, app_logos). */
async function prefetchCwCatalog() {
  if (_cwCatalogApps.length) return;
  try {
    const res = await api.get('/api/docker/catalog?view=summary', { ttlMs: 60_000 });
    const apps = res?.templates || res?.apps || (Array.isArray(res) ? res : []);
    if (!_cwCatalogApps.length) _cwCatalogApps = apps;
    rememberCatalog(_cwCatalogApps);
    renderContainersWindowTable();
  } catch {
    // no catalog: the wiring questions are not asked
  }
}

/** Opens the catalog with this search typed in (the HTTPS guide asks for "reverse proxy"). */
export function presetCwCatalogSearch(query) {
  const win = document.getElementById('containers-manager-window');
  if (!win || !document.getElementById('aps-search')) return false;
  setSearch(win, query);
  return true;
}

/** The sentence above the list: what is true of the apps and of the list itself (SET-14). It was
 *  the fixed text "Docker Socket Active • Live Sync", whatever Docker did. */
export function renderAppsSummary(failed = '') {
  const chip = document.getElementById('cw-status-chip');
  const said = document.getElementById('cw-stat-daemon');
  if (!chip || !said) return;
  const list = cwCountedList();
  const { look, text, count } = appsSummary(list, _cwDockerState, failed);
  // the counts are said here once (the filters carry none); a problem is said after them
  const listed = !failed && list.length > 0 && (!_cwDockerState || _cwDockerState.answering !== false);
  const shown = listed ? [countLine(cwCounts(list)), count ? text : ''].filter(Boolean).join(' · ') : text;
  // the counts sit beside the title in colour and a stop is the banner's (appcv-a): the sentence
  // stays for a screen reader, and shows only when the list itself has a problem
  const cls = `cw-docker-status-chip is-${look}${listed ? ' is-quiet' : ''}`;
  if (chip.className !== cls) chip.className = cls;
  renderInstalledHead(listed ? list : null);
  // a live region: the same words written again each tick were read out again each tick
  if (said.textContent !== shown) said.textContent = shown;
  if (said.title !== shown) said.title = shown; // whole, where the line shortens it
  const btn = document.getElementById('cw-needs-look-btn');
  if (btn) btn.hidden = !count || _cwFilter === 'look';
}

/** The coloured counts beside Installed's title, and the banner of an app that stopped by itself. */
function renderInstalledHead(list) {
  const counts = document.getElementById('aps-inst-counts');
  const c = list ? cwCounts(list) : null;
  if (counts) {
    const dot = (look, words) => html`<span class="aps-inst-count" data-look="${look}">${words}</span>`;
    const next = c
      ? String(
          html`${dot('ok', t('aps.count_running', '{n} running', { n: c.running }))}${dot('muted', t('aps.count_stopped', '{n} stopped', { n: c.stopped }))}${c.updates ? dot('warn', t('acv.count_updates', '{count, plural, one {# update} other {# updates}}', { count: c.updates })) : ''}`
        )
      : '';
    if (counts.innerHTML !== next) counts.innerHTML = next;
  }
  const banner = /** @type {HTMLElement | null} */ (document.getElementById('aps-inst-banner'));
  if (!banner) return;
  const ended = list && nextStop(list);
  banner.hidden = !ended;
  if (!ended) {
    if (banner.textContent) banner.textContent = '';
    return;
  }
  // The banner is also present in Cards and when a filter leaves the table empty.
  bindCwListEvents(banner);
  const view = conditionView(ended);
  const info = condInfo(ended);
  // the stop's reason in a few words, as the board says it: memory, else the condition's own sentence
  const why =
    info.oom || ['out_of_memory', 'oom'].includes(ended.reason) ? t('acv.oom', 'It ran out of memory.') : view.why;
  const id = String(ended.id || '');
  const shownName = cwLabelOf(ended);
  const hide = t('acv.hide_stop', 'Hide this warning for {name} until it stops again', { name: shownName });
  const start = canManageApps()
    ? html`<button type="button" class="aps-pill aps-pill-warn btn-container-act" data-id="${id}" data-name="${ended.name}" data-action="start">${t('acv.start_again', 'Start again')}</button>`
    : '';
  const next = String(
    html`${iconSvg('warn', 'aps-inst-banner-ic')}<p class="aps-inst-banner-t"><strong>${t('acv.stopped_itself', '{name} stopped by itself', { name: shownName })}</strong> ${why || ''}</p>
      <button type="button" class="aps-pill btn-docker-name-link" data-id="${id}" data-name="${ended.name}" aria-label="${t('acv.why_named', 'Why did {name} stop?', { name: shownName })}">${t('acv.why', 'Why?')}</button>${start}
      <button type="button" class="btn-pill-toggle is-ghost aps-hide-stop" title="${hide}" aria-label="${hide}">${iconSvg('close', 'aps-ic')}</button>`
  );
  if (banner.innerHTML !== next) banner.innerHTML = next;
  const button = /** @type {HTMLButtonElement} */ (banner.querySelector('.aps-hide-stop'));
  button.onclick = () => {
    const undo = hideStop(ended);
    renderAppsSummary();
    const nextButton = /** @type {HTMLButtonElement | null} */ (banner.querySelector('.aps-hide-stop'));
    (nextButton || document.getElementById('cw-docker-search-input'))?.focus();
    showActionToast(
      t('acv.hidden_stop', 'Warning hidden. You can still find {name} under Needs a look.', { name: cwLabelOf(ended) }),
      t('fm.undo', 'Undo'),
      () => {
        undo();
        renderAppsSummary();
      }
    );
  };
}

export async function loadContainersData(isBackground = false) {
  const seq = ++_cwLoadSeq;
  const prevSnap = { containers: _cwContainersList, status: _cwDockerState };
  try {
    // a failed or forbidden request was swallowed here and drawn as "no containers"
    const [list, docker, wayBack] = await Promise.all([
      api.get('/api/docker/containers'),
      api.get('/api/docker/status', { ttlMs: 5000 }).catch(() => null),
      api.get('/api/docker/apps/way-back').catch(() => null),
    ]);
    if (seq !== _cwLoadSeq) return;
    const normalized = Array.isArray(list) ? list : [];
    const nextStatus = docker && typeof docker === 'object' ? docker : null;
    writeSwr('containers:list', { containers: normalized, status: nextStatus });
    const same =
      _cwContainersList.length > 0 &&
      isSwrSame(prevSnap, { containers: normalized, status: nextStatus }) &&
      Boolean(document.getElementById('cw-docker-containers-tbody')?.childElementCount);
    _cwDockerState = nextStatus;
    if (wayBack && typeof wayBack === 'object') {
      _cwWayBack = wayBack.apps || {};
      if (Number(wayBack.keep_days) > 0) _cwKeepDays = Number(wayBack.keep_days);
    }
    setCwList(normalized);
    recordLoad(_cwContainersList);
    if (!same) {
      renderContainersWindowTable(_cwContainersList);
      renderAppsSummary();
    }
    refreshCwAppPage(); // an app's page says its state now
    if (currentTab() === 'discover' && _cwCatalogApps.length) storeSync(); // Install becomes Open
  } catch (err) {
    if (seq !== _cwLoadSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _cwDockerState = null;
      setCwList([]);
      renderContainersWindowTable([]);
    }
    renderAppsSummary(err.message || String(err));
    if (!isBackground || _cwContainersList.length === 0 || status === 401 || status === 403) {
      showToast(
        t('toast.failed_to_load_containers', 'Failed to load containers: {error}', { error: err.message }),
        'error'
      );
      const tbody = document.getElementById('cw-docker-containers-tbody');
      if (tbody && _cwContainersList.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--crit, #ef4444); padding:24px;">${escapeHtml(t('toast.failed_to_load_containers', 'Failed to load containers: {error}', { error: err.message }))}</td></tr>`;
      }
    } else {
      console.warn('Silent cw background refresh error:', err);
    }
  }
}

/** Discover's catalog: loaded once (and again after the community switch or an app added). */
export function loadCwCatalogData() {
  if (!_cwCatalogLoading) _cwCatalogLoading = fetchCwCatalog().finally(() => (_cwCatalogLoading = null));
  return _cwCatalogLoading;
}

async function fetchCwCatalog() {
  const results = document.getElementById('aps-results');
  if (!results) return;
  const bundlesEl = document.getElementById('cw-catalog-bundles-strip');
  if (bundlesEl && canManageApps()) {
    import('./catalog-bundles.js')
      .then((m) =>
        m.loadConsumerBundles(
          bundlesEl,
          async (appId) => {
            const mgmt = await import('./management.js');
            if (typeof mgmt.openAppDeployModal === 'function') mgmt.openAppDeployModal(appId);
          },
          async (ctx) => {
            const mgmt = await import('./management.js');
            await m.runBundleSetupQueue(ctx, mgmt.openAppDeployModal, showToast);
          }
        )
      )
      .catch(() => {});
  }
  const cseq = ++_cwCatalogSeq;
  try {
    const res = await api.get('/api/docker/catalog?view=summary', { ttlMs: 60_000 });
    if (cseq !== _cwCatalogSeq) return;
    writeSwr('containers:catalog', res);
    const nextCatalog = res.templates || res.apps || (Array.isArray(res) ? res : []);
    const same =
      _cwCatalogApps.length > 0 && isSwrSame(_cwCatalogApps, nextCatalog) && Boolean(results.childElementCount);
    _cwCatalogApps = nextCatalog;
    rememberCatalog(_cwCatalogApps); // the install dialog's trust labels and wiring questions
    if (!same) renderCwCatalogGrid(true);
  } catch (err) {
    if (cseq !== _cwCatalogSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _cwCatalogApps = [];
    } else if (_cwCatalogApps.length > 0 && results.childElementCount) {
      return;
    }
    results.replaceChildren(
      Object.assign(document.createElement('p'), {
        className: 'aps-error',
        textContent: t('toast.failed_to_load_catalog', 'Failed to load catalog: {error}', { error: err.message }),
      })
    );
  }
}

/** Gives Discover what it draws from: the catalog, what is installed, the updates, the role. */
function storeSync() {
  setStoreData({
    apps: _cwCatalogApps,
    containers: _cwContainersList,
    updates: _cwUpdatesCache,
    canManage: canManageApps(),
  });
  if (!containersWindow) return;
  // the categories too, when they are not drawn yet: the catalog may arrive on this path only (the
  // sidebar's column stayed empty)
  if (_cwCatalogApps.length && !containersWindow.querySelector('#aps-cats .aps-cat'))
    renderCategories(containersWindow);
  renderResults(containersWindow);
  refreshPage(containersWindow);
}

/** Draws Discover again: the list of apps, and the categories too when the catalog changed. */
export function renderCwCatalogGrid(catalogChanged = false) {
  const win = document.getElementById('containers-manager-window');
  if (!win) return;
  containersWindow = win;
  setStoreData({
    apps: _cwCatalogApps,
    containers: _cwContainersList,
    updates: _cwUpdatesCache,
    canManage: canManageApps(),
  });
  if (catalogChanged || !win.querySelector('#aps-cats .aps-cat')) renderCategories(win);
  renderResults(win);
  if (_cwPendingPage) {
    const id = _cwPendingPage;
    _cwPendingPage = '';
    openAppPage(win, id, { push: false });
  } else refreshPage(win);
}

function updateCwUpdatesUI(count) {
  const pillBtn = document.getElementById('btn-cw-filter-updates');
  const checkBtn = document.getElementById('btn-cw-check-updates');
  const updateAllBtn = document.getElementById('btn-cw-update-all');
  const updateAllBadge = document.getElementById('cw-updates-count-badge');
  // one main action: Update all while there are updates, else Check for updates (read-only: none)
  const manage = canManageApps();
  if (pillBtn) pillBtn.hidden = !(count > 0);
  if (updateAllBtn) updateAllBtn.hidden = !(count > 0 && manage);
  if (checkBtn) checkBtn.hidden = count > 0 || !manage;
  if (updateAllBadge && count > 0) updateAllBadge.textContent = String(count);
}

/** The apps as Installed counts them: every container with the Docker details, else one per app
 *  (a stack is one) and none of Kiboto's own. The status line and the filters use the same list. */
function cwCountedList() {
  const shown = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  return appsDetailsOn() ? shown : mergeApps(shown);
}

/** The status line's counts: running, stopped and (when some) the apps with a new version. */
export function countLine(counts) {
  const parts = [
    t('aps.count_running', '{n} running', { n: counts.running }),
    t('aps.count_stopped', '{n} stopped', { n: counts.stopped }),
  ];
  if (counts.updates) parts.push(t('aps.count_updates', '{n} can be updated', { n: counts.updates }));
  return parts.join(' · ');
}

export function renderContainersWindowTable(containersList = null) {
  clearCwSearchTimer();
  if (Array.isArray(containersList)) setCwList(containersList);
  const tbody = document.getElementById('cw-docker-containers-tbody');
  if (!tbody) return;
  _cwShapeSig = cwShapeSig(_cwContainersList);

  // Kiboto's own containers are not household apps: only with the Docker details (SET-25)
  const shownList = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  // without the Docker details the list counts apps (a stack is one), as it shows them
  const counted = cwCountedList();
  const totalCount = counted.length;
  const counts = cwCounts(counted);
  const lookPill = /** @type {HTMLElement | null} */ (
    document.querySelector('#containers-manager-window .cw-filter-look')
  );
  if (lookPill) lookPill.hidden = counts.look === 0 && _cwFilter !== 'look';
  updateCwUpdatesUI(counts.updates);
  setNavCounts(containersWindow, { installed: totalCount, updates: counts.updates });
  if (currentTab() === 'updates') renderCwUpdates();
  renderAppsSummary(); // the counts are said once, from the same list

  if (totalCount === 0) {
    // why the list is empty is said above it (no Docker, Docker not answering, or no apps yet)
    _cwFilteredList = [];
    renderCwFolders([]);
    const cards = document.getElementById('cw-cards-grid');
    if (cards) cards.textContent = '';
    const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
    if (cwStickyScroll) cwStickyScroll.style.display = 'none';
    const dockerOk = !_cwDockerState || (_cwDockerState.available !== false && _cwDockerState.answering !== false);
    if (!dockerOk) {
      tbody.innerHTML = `<tr><td class="cwm-muted-center" colspan="6">${escapeHtml(appsSummary(_cwContainersList, _cwDockerState).text)}</td></tr>`;
      return;
    }
    tbody.innerHTML = `<tr><td colspan="6">${emptyStateHtml(/** @type {any} */ ({ title: t('apps.empty_title', 'No apps yet.'), body: t('apps.empty_body', 'Choose one to install.'), action: { id: 'cw-empty-get-apps', label: t('apps.get_apps', 'Get apps') } }))}</td></tr>`;
    tbody.querySelector('#cw-empty-get-apps')?.addEventListener('click', () => {
      goTab(containersWindow, 'discover');
      onTabShown('discover');
    });
    return;
  }

  const filtered = cwShownRows(shownList);
  renderCwFolders(cwShownRows(shownList, true));

  if (filtered.length === 0) {
    _cwFilteredList = [];
    tbody.innerHTML = `<tr><td class="cwm-muted-center" colspan="6">${t('mgmt.docker_no_matching', 'No apps match your search or filter.')}</td></tr>`;
    const cards = document.getElementById('cw-cards-grid');
    if (cards && appsView() === 'cards') renderCards(cards, [], cwCardsCtx());
    const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
    if (cwStickyScroll) cwStickyScroll.style.display = 'none';
    return;
  }

  const currentHost =
    typeof window !== 'undefined' && window.location.hostname ? window.location.hostname : 'localhost';

  if (appsView() === 'cards') {
    _cwFilteredList = filtered;
    const grid = document.getElementById('cw-cards-grid');
    if (grid) {
      bindCwListEvents(grid);
      bindCwReorder(grid);
      renderCards(grid, cwItemsOf(filtered), cwCardsCtx()); // grouped by stack, like the list
      bindRoving(grid, '.cw-card');
      rovingRows(grid, '.cw-card'); // one Tab stop per app, the arrows inside (Apps 22)
    }
    updateCwBulkBar();
    return;
  }

  // Clear the "no containers" placeholder row, but never the virtual spacer rows:
  // wiping those collapses the table and throws the scroll position to the top.
  const firstRow = tbody.firstElementChild;
  if (firstRow && !firstRow.classList.contains('cw-virtual-spacer') && firstRow.querySelector('td[colspan]')) {
    tbody.innerHTML = '';
  }

  bindCwListEvents(tbody);
  // the side panels act as the rows do (appcv-a)
  for (const id of ['aps-appset', 'aps-inspect']) {
    const el = document.getElementById(id);
    if (el) bindCwListEvents(el);
  }
  bindCwReorder(tbody);

  renderCwRows(tbody, filtered, currentHost);
  fitAppsColumns(tbody.closest('table'));
  bindRoving(tbody, 'tr');
  rovingRows(tbody, 'tr'); // one Tab stop per app, the arrows inside (Apps 22)

  updateCwBulkBar();

  const cwWrap = document.querySelector('.cw-docker-table-wrap');
  const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
  if (cwWrap) {
    // One horizontal scrollbar, kept at the bottom edge of the window
    initSynchronizedTableScrollbars(cwWrap, null, cwStickyScroll);
  }
}

/** The numbers on the filter buttons. */
function cwCounts(list) {
  return {
    running: list.filter((c) => c.state === 'running').length,
    stopped: list.filter((c) => c.state !== 'running').length,
    compose: list.filter((c) => c.managed_by === 'compose' || Boolean(c.stack)).length,
    standalone: list.filter((c) => c.managed_by !== 'compose' && !c.stack).length,
    look: list.filter(needsLook).length,
    updates: list.filter((c) => Boolean(cwUpdateInfo(c)?.has_update)).length,
  };
}

/** Whether a container matches the chosen filter button. */
function cwMatchesFilter(c) {
  if (_cwFilter === 'running') return c.state === 'running';
  if (_cwFilter === 'stopped') return c.state !== 'running';
  if (_cwFilter === 'look') return needsLook(c);
  if (_cwFilter === 'updates') return Boolean(cwUpdateInfo(c)?.has_update);
  if (_cwFilter === 'compose') return c.managed_by === 'compose' || Boolean(c.stack);
  if (_cwFilter === 'standalone') return c.managed_by !== 'compose' && !c.stack;
  return true;
}

/** Whether a container matches the search: name, image, stack, service, port, or the reason in words. */
function cwMatchesSearch(c) {
  const q = _cwSearchQuery;
  if (!q) return true;
  const hay = [c.name, cwLabelOf(c), c.image, c.stack, c.service, conditionView(c).word, folderOf(appKey(c))]
    .map((x) => String(x || '').toLowerCase())
    .join(' ');
  if (hay.includes(q)) return true;
  return (c.ports || []).some((p) => String(p.public_port).includes(q) || String(p.private_port).includes(q));
}

/** A column's value for sorting; Status sorts by condition, the ones that need a look first. */
function cwSortValue(c, col) {
  if (col === 'name') return (c.name || '').toLowerCase();
  if (col === 'cpu') return c.cpu_pct || 0;
  if (col === 'ports') return c.primary_port || 0;
  if (col === 'status') return conditionRank(c);
  return '';
}

/**
 * The rows the list shows, filtered, sorted and (without the Docker details) one per app.
 * `folders`: every app of the filter and search, whatever folder is chosen (for the folder counts).
 */
function cwShownRows(shownList, folders = false) {
  let rows = shownList.filter((c) => cwMatchesFilter(c) && cwMatchesSearch(c));
  if (!folders) rows = rows.filter(inActiveFolder);
  if (_cwSortCol) {
    const col = _cwSortCol;
    const dir = _cwSortDir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const va = cwSortValue(a, col);
      const vb = cwSortValue(b, col);
      if (va < vb) return -dir;
      if (va > vb) return dir;
      return byStackThenName(a, b);
    });
  } else {
    // a stack's containers sit together (SET-25)
    rows.sort(byStackThenName);
  }
  // without the Docker details a stack is one app (Apps decision 2)
  if (!appsDetailsOn()) rows = mergeApps(rows);
  if (!_cwSortCol && !appsDetailsOn()) rows.sort(layoutCompare(byStackThenName));
  else if (!_cwSortCol) rows = withLayoutGroups(rows);
  // an old version kept for an app that is gone keeps its own name ("mealie.backup.…"): it is no app
  return rows.map((r) => withKeptLine(appsDetailsOn() || r.kept_orphan ? r : { ...r, label: cwLabelOf(r) }));
}

/** A row with the line of the old versions its updates kept (or, for a copy whose app is gone, the
 *  line saying so), drawn under its name in the list and on its card. */
function withKeptLine(row) {
  const copies = row.kept_orphan ? [row.kept_orphan] : copiesFor(row, _cwKeptByBase);
  return copies.length ? { ...row, kept_html: keptLineHtml(row, copies, canManageApps()) } : row;
}

/** The catalog app's name for an image ('' when the catalog has none, or is not read yet). */
let _cwNames = { from: /** @type {any[] | null} */ (null), byRepo: new Map() };
function catalogNameOf(image) {
  if (_cwNames.from !== _cwCatalogApps) {
    const byRepo = new Map();
    for (const app of _cwCatalogApps || []) {
      const repo = imageRepo(app && app.image);
      if (repo && app.name && !byRepo.has(repo)) byRepo.set(repo, String(app.name));
    }
    _cwNames = { from: _cwCatalogApps, byRepo };
  }
  return _cwNames.byRepo.get(imageRepo(image)) || '';
}

/** The name the household list shows (ui-apps-plain-app-names); with the Docker details, the
 *  container's own name, as Docker knows it. */
export function cwLabelOf(c) {
  return appsDetailsOn() ? String(c?.name || '') : friendlyName(c, catalogNameOf);
}

/** With the Docker details: stacks stay together, pinned and reordered stacks first; the apps on their
 *  own are one group ("Standalone") at the end, in the person's order. Each heading shows once. */
function withLayoutGroups(rows) {
  const groups = new Map();
  const alone = [];
  for (const c of rows) {
    if (!c.stack) {
      alone.push(c);
      continue;
    }
    if (!groups.has(c.stack)) groups.set(c.stack, []);
    groups.get(c.stack).push(c);
  }
  const heads = [...groups.values()].map((g) => g[0]).sort(layoutCompare(byStackThenName));
  return [...heads.flatMap((h) => groups.get(h.stack)), ...alone.sort(layoutCompare(byStackThenName))];
}

function cwCardsCtx() {
  return {
    host: (typeof window !== 'undefined' && window.location.hostname) || 'localhost',
    updateInfo: cwUpdateInfo,
    draggable: cwReorderOn(),
  };
}

/** Reordering is offered while the list has its own order (no column sort). */
const cwReorderOn = () => !_cwSortCol && layoutSupported();

let _cwReorderBound = new WeakSet();
function bindCwReorder(root) {
  if (_cwReorderBound.has(root)) return;
  _cwReorderBound.add(root);
  bindReorder(root, {
    shown: () => keysOf(_cwFilteredList),
    enabled: cwReorderOn,
    moved: (key, place) => {
      const live = document.getElementById('cw-live');
      if (live) live.textContent = t('apv.moved', '{name} moved to place {place}.', { name: key, place });
      renderContainersWindowTable();
      requestAnimationFrame(() => {
        const sel = `[data-drag-key="${CSS.escape(key)}"]`;
        const el = /** @type {HTMLElement | null} */ (
          root.querySelector(`${sel} .btn-docker-name-link`) || root.querySelector(sel)
        );
        el?.focus();
      });
    },
  });
}

function renderCwFolders(rows) {
  const bar = document.getElementById('cw-folder-bar');
  const chosen = () => {
    clearSelectedContainers();
    renderContainersWindowTable();
  };
  renderFolderBar(bar, rows, chosen);
  // the sidebar's list of folders (appcv-a); the bar above the list stays for a phone
  renderFolderBar(document.getElementById('aps-side-folders-list'), rows, chosen, { list: true });
  // the folders scroll sideways on a phone and say so at the edge; watched once shown (a hidden row
  // has no flex layout and would get the arrow laid over its corner instead)
  if (bar && !bar.hidden) watchSideScroll(bar);
}

/** What the live numbers must not change for the fast path: the apps, their states and conditions. */
function cwShapeSig(list) {
  const kept = [..._cwKeptByBase.values()].flat().map((k) => `${k.id}:${k.app}:${k.until}`);
  return list
    .map((c) => {
      const info = condInfo(c);
      return `${c.id}:${c.name}:${c.state}:${c.stack || ''}:${conditionOf(c)}:${info.kind}:${info.dismissed ? 1 : 0}:${c.webui_url || ''}`;
    })
    .concat(kept)
    .join('|');
}
let _cwShapeSig = '';

/**
 * A stats tick. The same apps in the same states: only the load and the state's words are patched in
 * the rows and cards on screen. Every tick re-filtered, re-sorted and redrew the whole list.
 */
export function onCwStatsTick(all) {
  setCwList(all);
  const list = _cwContainersList;
  recordLoad(list);
  renderAppsSummary(); // the sentence above the list follows the same live data (it stayed as it was)
  if (currentTab() !== 'installed') {
    _cwStatsDirty = true;
    return;
  }
  _cwStatsDirty = false;
  if (cwShapeSig(list) !== _cwShapeSig || !_cwFilteredList.length || (_cwSortCol === 'cpu' && cpuOrderMoved(list))) {
    renderContainersWindowTable(list);
    return;
  }
  const byId = new Map(list.map((c) => [c.id, c]));
  for (const row of _cwFilteredList) {
    if (!isAppRow(row)) continue;
    const parts = row.parts.map((p) => byId.get(p.id) || p);
    byId.set(row.id, { ...row, parts, cpu_pct: sumOf(parts, 'cpu_pct'), mem_used: sumOf(parts, 'mem_used') });
  }
  const tbody = document.getElementById('cw-docker-containers-tbody');
  if (tbody && appsView() !== 'cards') {
    for (const tr of /** @type {NodeListOf<HTMLElement>} */ (tbody.querySelectorAll('tr[data-id]'))) {
      const c = byId.get(tr.dataset.id || '');
      if (c) patchContainerRow(tr, c);
    }
  }
  if (appsView() === 'cards') patchCards(document.getElementById('cw-cards-grid'), byId);
}

/** Sorted by processor use: whether the new numbers put the rows in another order. Only then is the
 *  list drawn again (rows moved); otherwise the rows are patched where they are, as for the other
 *  sorts (A11-PERF-20: the whole list was redrawn every 2 s, losing focus, hover and open menus). */
function cpuOrderMoved(list) {
  const fresh = cwShownRows(appsDetailsOn() ? list : list.filter((c) => !c.kiboto_own));
  const key = (c) => c.id || c.name;
  return fresh.length !== _cwFilteredList.length || fresh.some((c, i) => key(c) !== key(_cwFilteredList[i]));
}

const sumOf = (parts, field) => parts.reduce((sum, p) => sum + (p.state === 'running' ? Number(p[field]) || 0 : 0), 0);

/** Chooses a filter button (and says so to screen readers with aria-pressed). */
export function setCwFilter(filter) {
  _cwFilter = filter || 'all';
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll('#containers-manager-window .cw-filter-btn')
  )) {
    const on = b.dataset.filter === _cwFilter;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', String(on));
  }
  // a selection belongs to the list it was made in: with another filter the ticked rows are
  // not on screen, and the bar still acted on them (SET-07)
  clearSelectedContainers();
  renderContainersWindowTable();
  renderAppsSummary();
  updateCwBulkBar();
}

/** Sorts by a column header (click, Enter or Space); a second press turns the order round, a third
 *  gives the list its own order back (stacks together, pinned first, the order you dragged). */
function sortCwBy(th, sortHeaders) {
  const col = th.dataset.sortCol;
  if (!col) return;
  if (_cwSortCol === col && _cwSortDir === 'desc') {
    _cwSortCol = null;
    _cwSortDir = 'asc';
  } else if (_cwSortCol === col) {
    _cwSortDir = 'desc';
  } else {
    _cwSortCol = col;
    _cwSortDir = 'asc';
  }
  sortHeaders.forEach((h) => {
    const on = h === th && _cwSortCol;
    h.setAttribute('aria-sort', on ? (_cwSortDir === 'asc' ? 'ascending' : 'descending') : 'none');
    const ind = h.querySelector('.docker-sort-indicator');
    if (ind) ind.textContent = on ? (_cwSortDir === 'asc' ? ' ▲' : ' ▼') : '';
  });
  renderContainersWindowTable();
}

/** The table or the cards, as the person chose (kept with their account). */
export function applyAppsView() {
  const view = appsView();
  const win = document.getElementById('containers-manager-window');
  win?.classList.toggle('cw-cards-on', view === 'cards');
  // the chosen half of the List / Cards control looks like a chosen filter (aria-pressed says it)
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('.cw-view-btn'))) {
    b.setAttribute('aria-pressed', String(b.dataset.view === view));
    b.classList.toggle('active', b.dataset.view === view);
  }
  const tableWrap = /** @type {HTMLElement | null} */ (win?.querySelector('.cw-docker-table-wrap'));
  const grid = document.getElementById('cw-cards-grid');
  if (tableWrap) tableWrap.style.display = view === 'cards' ? 'none' : 'block';
  if (grid) grid.hidden = view !== 'cards';
  if (view === 'cards') {
    const bar = document.getElementById('cw-docker-table-sticky-scroll');
    if (bar) bar.style.display = 'none';
  }
}

/** "Update all" runs as one job, app after app (each backed up first, put back when it does not hold
 *  up); its line per app is read from the update job. An old server answers at once instead. */
async function updateAllFollowed(done) {
  const id = done?.job_id || done?.job;
  if (done?.status === 'up_to_date') return showToast(t('apv.update_all_none', 'Every app is up to date.'), 'info');
  if (done?.status === 'already_updating')
    return showToast(t('apv.update_all_busy', 'Your apps are being updated already; it shows in Tasks.'), 'info');
  if (!id) {
    showToast(...updateAllSaid(done)); // what was updated and what was not
    return;
  }
  showToast(t('apv.update_all_running', 'Updating your apps; it shows in Tasks.'), 'info');
  let ended = 0; // each app that ends leaves Updates at once, not only after the last one
  const report = await followUpdateJob(id, {
    progress: (r) => {
      const now = (Array.isArray(r?.apps) ? r.apps : []).filter((a) => !['waiting', 'running'].includes(a.status));
      if (now.length > ended && !r.finished) refreshCwUpdatesStatus();
      ended = Math.max(ended, now.length);
    },
  });
  if (!report) {
    const end = await followJob(id); // a server without the update report: the job's own end
    if (end.status === 'done') showToast(t('apv.update_all_done', 'All updates are installed.'), 'success');
    else showToast(end.error || t('apv.update_all_failed', 'Not every app was updated; Tasks says which.'), 'error');
    return;
  }
  const [summary, tone, lines] = updateJobSaid(report);
  const said = html`<p class="cw-upd-line">${summary}</p><ul class="cw-upd-lines">${lines.map((l) => html`<li>${l}</li>`)}</ul>`;
  showConfirmToast(t('apv.update_all_title', 'Update all: done'), String(said), () => {}, null, {
    okText: t('common.done', 'Done'),
    cancelText: t('common.close', 'Close'),
    allowHtml: true,
  });
  showToast(summary, tone);
}

// ---- Large inventories: render only rows near the viewport ----
// Below CW_VIRTUALIZE_MIN_ROWS the table renders every row as before. Above it,
// spacer rows stand in for off-screen rows so the DOM stays small and the
// scrollbar keeps its size. Selection lives in docker-table.js, not in the DOM,
// so it survives rows scrolling out. The stack headings are items of the list too,
// so a long list keeps them (they vanished at 60 rows).
export const CW_VIRTUALIZE_MIN_ROWS = 60;
const CW_VIRTUAL_OVERSCAN = 8;
const CW_DEFAULT_ROW_PX = 52;
const CW_DEFAULT_HEAD_PX = 34;
let _cwFilteredList = [];
let _cwItems = [];
let _cwRowHeight = 0;
let _cwHeadHeight = 0;
let _cwLastWindow = '';
let _cwVirtualScrollTarget = null;
let _cwVirtualRafPending = false;

function cwScrollParent(el) {
  for (let p = el ? el.parentElement : null; p && p !== document.body; p = p.parentElement) {
    // overflow-x:auto (the table wrap) also computes overflow-y:auto, so only
    // accept an ancestor whose content actually overflows vertically.
    const oy = getComputedStyle(p).overflowY;
    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 1) return p;
  }
  return null;
}

const cwItemHeight = (item) =>
  item && item.__stack !== undefined ? _cwHeadHeight || CW_DEFAULT_HEAD_PX : _cwRowHeight || CW_DEFAULT_ROW_PX;

/** The items near the viewport: [start, end) and the heights the spacers stand in for. */
function cwVirtualRange(items, tbody) {
  const scroller = cwScrollParent(tbody);
  const viewTop = scroller ? scroller.getBoundingClientRect().top : 0;
  const viewport = (scroller && scroller.clientHeight) || window.innerHeight || 800;
  const offset = Math.max(0, viewTop - tbody.getBoundingClientRect().top);
  const rowH = _cwRowHeight || CW_DEFAULT_ROW_PX;
  const from = Math.max(0, offset - CW_VIRTUAL_OVERSCAN * rowH);
  const to = offset + viewport + CW_VIRTUAL_OVERSCAN * rowH;
  let y = 0;
  let start = 0;
  while (start < items.length && y + cwItemHeight(items[start]) <= from) {
    y += cwItemHeight(items[start]);
    start += 1;
  }
  const top = y;
  let end = start;
  while (end < items.length && y < to) {
    y += cwItemHeight(items[end]);
    end += 1;
  }
  let bottom = 0;
  for (let i = end; i < items.length; i += 1) bottom += cwItemHeight(items[i]);
  return { start, end, top, bottom };
}

/** The list with a heading item before each stack's apps (the list comes sorted by stack, then name),
 *  a folded stack's apps left out (apps-stack-fold.js); unchanged when no app is in a stack. Apps
 *  without a stack come last, under "Standalone". */
export const withStackHeads = (list) => withFolds(list);

/** A stack's heading row: its box (selects the whole stack, folded or not) and the fold button. */
function updateCwStackHead(tr, item) {
  const th = tr.firstElementChild;
  if (!th) return;
  const sig = `${item.__stack}|${item.open}|${item.count}|${item.running}|${item.look}`;
  if (th.dataset.sig !== sig) {
    th.dataset.sig = sig;
    const focused = th.contains(document.activeElement) && document.activeElement?.classList.contains('cw-fold');
    const name = item.__stack || t('mgmt.docker_filter_standalone', 'Standalone');
    th.innerHTML = html`<div class="cw-stack-line">
      <input type="checkbox" class="cw-stack-select" data-stack="${item.__stack}" aria-label="${t('apps.select_stack', 'Select everything in {stack}', { stack: name })}" />${foldButtonHtml(item)}
    </div>`;
    if (focused) /** @type {HTMLElement | null} */ (th.querySelector('.cw-fold'))?.focus();
  }
  const box = /** @type {HTMLInputElement | null} */ (th.querySelector('.cw-stack-select'));
  if (box) syncCwStackBox(box);
}

/** Folds or unfolds a stack from its heading (list or cards), its button keeping the focus. */
function toggleCwFold(btn) {
  const stack = btn.dataset.stack || '';
  // the list's rows stay drawn while the cards show: the focus goes back to the one clicked
  const root = btn.closest('#cw-cards-grid, #cw-docker-containers-tbody');
  setFolded(stack, !isFolded(stack));
  renderContainersWindowTable();
  const again = [...(root?.querySelectorAll('.cw-fold') || [])].find((b) => b.dataset.stack === stack);
  /** @type {HTMLElement | undefined} */ (again)?.focus();
}

/** The ids of the shown containers in one stack ('' = the apps in no stack). */
function cwStackIds(stack) {
  return _cwFilteredList.filter((c) => c && !c.__stack && (c.stack || '') === stack && c.id).map((c) => c.id);
}

/** A stack's box: ticked when all its shown containers are selected, a dash when some are. */
function syncCwStackBox(box) {
  const ids = cwStackIds(box.dataset.stack || '');
  const picked = ids.filter((id) => isContainerSelected(id)).length;
  box.checked = ids.length > 0 && picked === ids.length;
  box.indeterminate = picked > 0 && picked < ids.length;
  box.disabled = ids.length === 0;
}

/** Selects or clears every shown container of a stack, rows included. */
export function selectCwStack(stack, on) {
  const ids = cwStackIds(stack);
  for (const id of ids) toggleContainerSelected(id, on);
  const tbody = document.getElementById('cw-docker-containers-tbody');
  if (tbody) {
    const want = new Set(ids);
    for (const cb of /** @type {NodeListOf<HTMLInputElement>} */ (tbody.querySelectorAll('.docker-row-select'))) {
      if (!want.has(cb.dataset.id || '')) continue;
      cb.checked = on;
      cb.closest('tr')?.classList.toggle('docker-row-selected', on);
    }
  }
  updateCwBulkBar();
}

function createCwStackHead(item) {
  const tr = document.createElement('tr');
  tr.className = 'cw-stack-head';
  const th = document.createElement('th');
  th.className = 'cw-stack-head-cell';
  th.setAttribute('colspan', '6');
  th.setAttribute('scope', 'colgroup');
  tr.append(th);
  updateCwStackHead(tr, item);
  return tr;
}

function createCwSpacerRow(item) {
  const tr = document.createElement('tr');
  tr.className = 'cw-virtual-spacer';
  tr.setAttribute('aria-hidden', 'true');
  tr.innerHTML = '<td class="cwm-box-2" colspan="6"></td>';
  updateCwSpacerRow(tr, item);
  return tr;
}

function updateCwSpacerRow(tr, item) {
  const td = tr.firstElementChild;
  if (td) td.style.height = `${item.height}px`;
  // a spacer that stands for nothing is hidden above any sheet's rule (the phone's cards show every row)
  if (item.height > 0) tr.style.removeProperty('display');
  else tr.style.setProperty('display', 'none', 'important');
}

function ensureCwVirtualScroll(tbody) {
  const target = cwScrollParent(tbody) || window;
  if (_cwVirtualScrollTarget === target) return;
  if (_cwVirtualScrollTarget) _cwVirtualScrollTarget.removeEventListener('scroll', onCwVirtualScroll);
  _cwVirtualScrollTarget = target;
  target.addEventListener('scroll', onCwVirtualScroll, { passive: true });
}

function onCwVirtualScroll() {
  if (_cwVirtualRafPending) return;
  _cwVirtualRafPending = true;
  requestAnimationFrame(() => {
    _cwVirtualRafPending = false;
    const tbody = document.getElementById('cw-docker-containers-tbody');
    if (!tbody || _cwItems.length < CW_VIRTUALIZE_MIN_ROWS || appsView() === 'cards') return;
    const { start, end } = cwVirtualRange(_cwItems, tbody);
    if (`${start}:${end}:${_cwItems.length}` === _cwLastWindow) return;
    const currentHost = window.location.hostname || 'localhost';
    renderCwRows(tbody, _cwFilteredList, currentHost);
  });
}

/** The list with its stack headings (with the Docker details and no column sort). */
function cwItemsOf(filtered) {
  return !_cwSortCol && appsDetailsOn() ? withStackHeads(filtered) : filtered;
}

function renderCwRows(tbody, filtered, currentHost) {
  _cwFilteredList = filtered;
  // with the Docker details, each stack is named in a header row above its containers, also in a long list
  _cwItems = cwItemsOf(filtered);
  let items = _cwItems;
  if (_cwItems.length >= CW_VIRTUALIZE_MIN_ROWS) {
    ensureCwVirtualScroll(tbody);
    const { start, end, top, bottom } = cwVirtualRange(_cwItems, tbody);
    _cwLastWindow = `${start}:${end}:${_cwItems.length}`;
    items = [{ __spacer: 'top', height: top }, ..._cwItems.slice(start, end), { __spacer: 'bottom', height: bottom }];
  } else {
    _cwLastWindow = '';
  }
  tbody.classList.toggle(
    'cw-has-heads',
    items.some((c) => c.__stack !== undefined)
  );

  reconcileKeyedTable(
    tbody,
    items,
    (c) =>
      c.__spacer ? `__cw-spacer-${c.__spacer}` : c.__stack !== undefined ? `__cw-stack-${c.__stack}` : c.id || c.name,
    (c) =>
      c.__spacer
        ? createCwSpacerRow(c)
        : c.__stack !== undefined
          ? createCwStackHead(c)
          : createCwContainerRow(c, currentHost),
    (tr, c) =>
      c.__spacer
        ? updateCwSpacerRow(tr, c)
        : c.__stack !== undefined
          ? updateCwStackHead(tr, c)
          : updateCwContainerRow(tr, c, currentHost)
  );
  measureCwRows(tbody);
  // The real scroller may only overflow once spacers exist; re-attach if so.
  if (_cwItems.length >= CW_VIRTUALIZE_MIN_ROWS) ensureCwVirtualScroll(tbody);
}

/** The real distance from one row to the next, and from a heading to its first row: it includes
 *  the gap between the card rows on phones, which a row's own height does not. */
function measureCwRows(tbody) {
  const isRow = (el) => el && el.matches('tr:not(.cw-virtual-spacer):not(.cw-stack-head)');
  let rowDone = false;
  let headDone = false;
  for (const tr of /** @type {HTMLElement[]} */ ([...tbody.children])) {
    const next = /** @type {HTMLElement | null} */ (tr.nextElementSibling);
    if (!next || !isRow(next)) continue;
    const step = next.getBoundingClientRect().top - tr.getBoundingClientRect().top;
    if (step <= 0) continue;
    if (!rowDone && isRow(tr)) {
      _cwRowHeight = step;
      rowDone = true;
    } else if (!headDone && tr.classList.contains('cw-stack-head')) {
      _cwHeadHeight = step;
      headDone = true;
    }
    if (rowDone && headDone) break;
  }
  if (!rowDone) {
    const one = /** @type {HTMLElement | null} */ (
      tbody.querySelector('tr:not(.cw-virtual-spacer):not(.cw-stack-head)')
    );
    if (one && one.offsetHeight > 0) _cwRowHeight = one.offsetHeight;
  }
}

export function getCwFilteredContainerIds() {
  return partIds(_cwFilteredList);
}

/** What the update check says for a row; an app row has an update when any part has one. */
function cwUpdateInfo(c) {
  if (isAppRow(c)) return appUpdateInfo(c, _cwUpdatesCache);
  return partUpdateInfo(c, _cwUpdatesCache);
}

const reloadCw = () => loadContainersData();
const redrawCw = () => renderContainersWindowTable();

/** What every row's menu offers after its own items: dismiss an unexpected stop, restore from a
 *  backup and the wiring questions. The app's own settings are on its Settings page (cwAppItems). */
function cwTailItems(row) {
  const key = appKey(row);
  /** @type {Array<{ icon: string, label: string, onClick: () => unknown, destructive?: boolean }>} */
  const items = [...dismissItems(row, reloadCw)];
  // every backup of it, as a copy or in its place: administrators and app managers (mkt-a)
  if (canManageApps())
    items.push({
      icon: '↩',
      label: t('apv.restore_from', 'Restore from a backup'),
      onClick: () => openAppRestore(key),
    });
  items.push(...wireItems(row, _cwContainersList)); // "Connect Radarr to Prowlarr?"
  return items;
}

/** An app's own Settings page, below its panel rows (who can open it is a row there): Git, start
 *  order, pin, folder, notes, its parts' details and, with the Docker details, its configuration
 *  (each only where this server has it). */
export function cwAppItems(row) {
  const key = appKey(row);
  const manage = canManageApps();
  /** @type {Array<{ icon: string, label: string, onClick: () => unknown }>} */
  const items = [];
  if (manage) items.push(...sourceItems(row)); // follow a Git repository, start order (ADR 0011, 0012)
  if (layoutSupported()) {
    items.push({
      icon: '📌',
      label: isPinned(key) ? t('apv.unpin', 'Unpin') : t('apv.pin', 'Pin to the top'),
      onClick: () => togglePin(key).then(() => refreshAppSettings(row)),
    });
    const folder = folderOf(key);
    items.push({
      icon: '📁',
      label: folder ? t('apv.folder_is', 'Folder: {name}', { name: folder }) : t('apv.folder_put', 'Put in a folder'),
      onClick: () => chooseFolder(key, row.name, () => refreshAppSettings(row)),
    });
  }
  if (notesSupported())
    items.push({ icon: '📝', label: t('apv.notes', 'Notes'), onClick: () => openNotes(key, redrawCw) });
  const parts = isAppRow(row) ? row.parts || [] : [row];
  for (const p of parts)
    items.push({
      icon: '🔍',
      label:
        parts.length > 1
          ? t('approw.part', 'Part: {name}', { name: p.service || p.name })
          : t('aps.details_log', 'Details and log'),
      onClick: () => openCwAppPage(row, 'ports', { part: p.id, sub: 'overview' }),
    });
  if (manage && appsDetailsOn())
    items.push({
      icon: '✏️',
      label: t('docker.edit', 'Edit configuration'),
      onClick: () =>
        isAppRow(row) || row.stack ? openCwAppPage(row, 'compose') : openCwAppPage(row, 'ports', { sub: 'edit' }),
    });
  return items;
}

/** The side panel's top (appcv-a, the Installed board): Open, the row's main action and Stop, and
 *  the update waiting, with the same buttons and rules as the row. */
export function appPanelTopHtml(row, { canManage, host, update }) {
  const id = String(row.id || '');
  const url = row.state === 'running' && row.webui_url ? String(row.webui_url).replace('[HOST]', host) : '';
  const open = /^https?:\/\//i.test(url)
    ? html`<a class="aps-pill aps-act-install is-big" href="${url}" target="_blank" rel="noopener noreferrer" aria-label="${t('apps.open_name', 'Open {name}', { name: row.name })}">${t('apps.open', 'Open')}</a>`
    : '';
  const btn = (act, key, english) =>
    html`<button type="button" class="aps-pill is-big btn-container-act" data-id="${id}" data-name="${row.name}" data-action="${act}">${t(key, english)}</button>`;
  const main = mainAction(row);
  const acts = canManage
    ? html`${btn(main.act, main.key, main.english)}${main.act !== 'stop' && canStop(row) ? btn('stop', 'appmenu.stop', 'Stop') : ''}`
    : '';
  const upd =
    canManage && update && update.has_update
      ? html`<div class="aps-panel-upd"><span class="aps-panel-upd-t"><strong>${t('acv.update_ready', 'Update ready')}</strong><span>${updateLine(update)}</span></span>${btn('update-single', 'dkt.update_badge', 'Update')}</div>`
      : '';
  return String(html`<div class="aps-panel-acts">${open}${acts}</div>${upd}`);
}

let _cwChosenKey = ''; // the app whose panel is open: its row is marked

/** Marks the row of the app whose panel is open. */
function markChosenRow(tr, c) {
  const on = Boolean(_cwChosenKey) && appKey(c) === _cwChosenKey;
  if (tr.classList.contains('is-chosen') !== on) tr.classList.toggle('is-chosen', on);
}

/** Opens an app's Settings in Installed (its name does, for every app): beside the list on a wide
 *  window, in its place on a narrow one; or, with `box`, as the Overview tab of the app's page. */
function openCwAppSettings(row, box = null) {
  if (!containersWindow || !row) return false;
  const view = conditionView(row);
  if (!box) {
    _cwChosenKey = appKey(row);
    for (const tr of containersWindow.querySelectorAll('#cw-docker-containers-tbody tr[data-drag-key]'))
      tr.classList.toggle('is-chosen', /** @type {HTMLElement} */ (tr).dataset.dragKey === _cwChosenKey);
  }
  const key = appKey(row);
  const access = accessItems(key)[0];
  // Logs, Terminal and Compose are tabs of the app's page now (appcv-e), not floating windows
  const toPage = (tab, part = '') =>
    box ? pageModule().then((m) => m.showPageTab(tab, part ? { part } : {})) : openCwAppPage(row, tab, { part });
  const parts = panelParts(row, {
    key,
    isApp: isAppRow(row),
    canManage: canManageApps(),
    experts: true,
    host: window.location.hostname,
    openAccess: access ? access.onClick : null,
    openFiles: (path) => /** @type {any} */ (window).openFileManager?.(path),
    openRestore: openAppRestore,
    openInspector: (id, _name, tab) => toPage(tab, id),
    openStack: () => toPage('compose'),
    remove: () =>
      isAppRow(row) ? onAppRowAct(row, 'delete') : openContainerDeleteModal(row.id, row.name, row.image, reloadCw),
    refresh: () => loadContainersData().then(() => refreshAppSettings(cwRowByKey(key) || row)),
  });
  return openAppSettings(containersWindow, row, {
    ...parts,
    box,
    state: view.word,
    why: view.why || statusLine(row),
    look: view.look,
    logo: appIconHtml(row),
    // as the page's Overview its Open, Restart and Stop are the page's own (only an update waiting shows)
    top: appPanelTopHtml(row, {
      canManage: canManageApps(),
      host: window.location.hostname,
      update: cwUpdateInfo(row),
    }),
    canManage: canManageApps(),
    items: cwAppItems(row),
    onBack: () => {
      _cwChosenKey = '';
      renderContainersWindowTable();
    },
  });
}

const pageModule = () => import('./app-page.js');

/** What an app's page needs from the list: its buttons, its state, its Overview and its menu. */
function cwPageCtx(row) {
  const view = conditionView(row);
  const m = pageModule();
  return {
    canManage: canManageApps(),
    logo: appIconHtml(row),
    top: appPanelTopHtml(row, { canManage: canManageApps(), host: window.location.hostname, update: null }),
    look: view.look,
    word: view.word,
    why: view.why || '',
    needsPassword: appNeedsPassword(isAppRow(row) ? row : { parts: [row] }, _cwUpdatesCache),
    overview: (box) => openCwAppSettings(row, box),
    more: (anchor) => (isAppRow(row) ? onAppRowAct(row, 'more-sheet', anchor) : openCwRowMenu(row, anchor)),
    onClose: () => renderContainersWindowTable(),
    compose: {
      openPart: (id) => m.then((p) => p.showPageTab('ports', { part: id, sub: 'overview' })),
      openPorts: () => m.then((p) => p.showPageTab('ports', { sub: 'edit' })),
      openGit: (name) => import('./app-git.js').then((g) => g.openAppGit(name)),
      done: () => loadContainersData(),
    },
  };
}

/**
 * Opens an app's own page in Installed (appcv-e): Overview, Logs, Terminal, Compose and Ports and
 * folders as tabs. The side panel gives way to it.
 * @param {any} row an app row or one container
 * @param {string} [tab]
 * @param {{ part?: string, sub?: string }} [opts]
 */
async function openCwAppPage(row, tab = 'overview', opts = {}) {
  if (!containersWindow || !row) return false;
  if (currentTab() !== 'installed') {
    goTab(containersWindow, 'installed');
    onTabShown('installed');
  }
  if (appSettingsOpen()) closeAppSettings();
  const m = await pageModule();
  return m.openAppPage(containersWindow, row, cwPageCtx(row), tab, opts);
}

/** Back from an app's page to Installed; false when no page is open. */
function closeCwAppPage() {
  const box = containersWindow?.querySelector('#aps-inspect');
  if (!box || box.hidden) return false;
  pageModule().then((m) => m.closeAppPage());
  return true;
}

/** Another App Center tab: an open app's page goes back to its Overview (nothing live keeps running). */
function pauseCwAppPage() {
  if (!containersWindow?.querySelector('#aps-inspect:not([hidden])')) return;
  pageModule().then((m) => {
    if (['logs', 'terminal'].includes(m.appPageTab())) m.showPageTab('overview');
  });
}

/** The open page's state and buttons, after the list was read again. */
function refreshCwAppPage() {
  const box = containersWindow?.querySelector('#aps-inspect');
  if (!box || box.hidden) return;
  pageModule().then((m) => {
    const open = m.appPageRow();
    const row = open && cwRowByKey(appKey(open));
    if (row) m.refreshAppPage(row, cwPageCtx(row));
  });
}

/** The page drawn again after a change on it (a pin, a folder). */
function refreshAppSettings(row) {
  redrawCw();
  if (appSettingsOpen()) openCwAppSettings(row);
  else if (appSettingsBox()) openCwAppSettings(row, appSettingsBox()); // the Overview tab of its page
}

/** The menu's subtitle: the state in words, and why. */
function cwMenuSubtitle(c) {
  const view = conditionView(c);
  return [view.word, view.why].filter(Boolean).join(' · ');
}

/** The menu and buttons of an app row act on the whole app (Apps decision 2). */
function onAppRowAct(app, act, anchor = null) {
  if (!canManageApps()) return act === 'more-sheet' ? openReadOnlyMenu(app, anchor) : undefined;
  const reload = reloadCw;
  const hasUpdate = Boolean(cwUpdateInfo(app)?.has_update);
  const update = () =>
    !_cwUpdateRun?.active &&
    askUpdate(app.name, updateFacts(app, _cwUpdatesCache), () => runAppAction(app, 'update', { reload }), true);
  if (act === 'stack' || act === 'edit') return openCwAppPage(app, 'compose');
  if (act === 'update-single') return update();
  if (act === 'notes') return openNotes(app.stack, redrawCw);
  if (act === 'delete') return runAppAction(app, 'remove', { reload });
  if (['start', 'stop', 'restart', 'unpause', 'backup'].includes(act)) return runAppAction(app, act, { reload });
  // Kiboto OS: an app that needs an admin's password never updates by itself
  const needsPassword = appNeedsPassword(app, _cwUpdatesCache);
  const run = (action) => {
    if (action === 'update') return update();
    if (action === 'go-back' || action === 'go-back-data') return askGoBack(app, reload, action === 'go-back-data');
    return runAppAction(app, action, { reload, needsPassword });
  };
  const openPart = (part) => openCwAppPage(app, 'ports', { part: part.id, sub: 'overview' });
  // E3: whether the last update can be undone; E2: what the app does with new versions
  const extra = {
    wayBack: Boolean(_cwWayBack[app.stack]),
    choice: appUpdateChoice(app, _cwUpdatesCache),
    needsPassword,
    tail: cwTailItems(app),
    settings: () => openCwAppSettings(app),
  };
  return openAppMenu(anchor, {
    title: app.name,
    subtitle: cwMenuSubtitle(app),
    items: appMenu(app, hasUpdate, run, openPart, extra),
  });
}

function createCwContainerRow(c, currentHost) {
  const tr = createSharedContainerRow(c, currentHost, cwUpdateInfo(c));
  tr.classList.toggle('cw-app-row', isAppRow(c));
  tr.dataset.dragKey = appKey(c);
  markChosenRow(tr, c);
  tr.draggable = cwReorderOn() && !appsDetailsOn();
  return tr;
}

function updateCwContainerRow(tr, c, currentHost) {
  tr.dataset.dragKey = appKey(c);
  markChosenRow(tr, c);
  tr.draggable = cwReorderOn() && !appsDetailsOn();
  return updateSharedContainerRow(tr, c, currentHost, cwUpdateInfo(c));
}

/** The menu for someone who may look at apps but not change them: what they can open. */
function openReadOnlyMenu(c, anchor) {
  const parts = isAppRow(c) ? c.parts || [] : [c];
  const items = parts.flatMap((p) => [
    {
      icon: '🔍',
      label: parts.length > 1 ? `${t('docker.inspect', 'Details')}: ${p.name}` : t('docker.inspect', 'Details'),
      onClick: () => openCwAppPage(c, 'ports', { part: p.id, sub: 'overview' }),
    },
    {
      icon: '📋',
      label: parts.length > 1 ? `${t('docker.logs', 'Show the log')}: ${p.name}` : t('docker.logs', 'Show the log'),
      onClick: () => openCwAppPage(c, 'logs'),
    },
  ]);
  items.push(...accessItems(appKey(c))); // who can open it: a Settings right (system:config), not an app one
  return openAppMenu(anchor, { title: c.name, subtitle: cwMenuSubtitle(c), items });
}

/** Puts each item of a menu in a group (a separator stands between groups). */
const grouped = (group, list) => list.map((item) => ({ ...item, group }));

/** The "···" menu of one container: what the row's single button leaves out, short and grouped.
 *  Its own settings (who can open it, Git, pin, folder, notes, new versions) are on its Settings page. */
function openCwRowMenu(c, actBtn) {
  if (!canManageApps()) return openReadOnlyMenu(c, actBtn);
  const updateInfo = cwUpdateInfo(c);
  const hasUpdate = Boolean(updateInfo?.has_update);
  const act = (action) => cwContainerAct(action, c.id, c.name, null);
  // the way back (the first item, "New versions", is the Settings page's "Update automatically")
  const back = updateItems(c, _cwUpdatesCache, _cwWayBack, reloadCw).slice(1);
  const settings = {
    icon: '⚙',
    label: t('aps.app_settings', 'Settings and details'),
    key: 'settings',
    onClick: () => openCwAppSettings(c),
  };
  const tail = [...grouped('more', [...cwTailItems(c), settings])];
  if (!appsDetailsOn()) {
    const items = householdMenu(c, actBtn, hasUpdate, act);
    items.splice(items.length - 1, 0, ...grouped('versions', back), ...tail); // Remove stays last
    openAppMenu(actBtn, { title: c.name, subtitle: cwMenuSubtitle(c), items });
    return;
  }
  const items = [
    ...grouped('run', runItems(c, actBtn, act)), // the row shows one button; the rest is here
    ...grouped('look', [
      {
        icon: '📋',
        label: t('docker.logs', 'Show the log'),
        onClick: () => openCwAppPage(c, 'logs'),
      },
      {
        icon: '📟',
        label: t('docker.terminal', 'Terminal'),
        onClick: () => openCwAppPage(c, 'terminal'),
      },
    ]),
  ];
  const versions = [];
  if (hasUpdate)
    versions.push({
      icon: '⬆️',
      label: t('cw.update_latest', 'Update to the latest image'),
      onClick: () => act('update-single'),
    });
  versions.push(
    { icon: '💾', label: t('cw.backup', 'Back up app data and settings'), onClick: () => act('backup') },
    ...back
  );
  items.push(...grouped('versions', versions), ...tail);
  items.push({
    icon: '🗑️',
    label: t('cw.delete', 'Delete “{name}”', { name: c.name }),
    destructive: true,
    group: 'danger',
    onClick: () => openContainerDeleteModal(c.id, c.name, c.image, reloadCw),
  });
  openAppMenu(actBtn, {
    title: c.name,
    subtitle: `${cwMenuSubtitle(c)} • ${c.image || t('cw.container', 'Docker container')}`,
    items,
  });
}

/** Marks a button busy while an action runs (a menu item has no button of its own). */
function cwBusy(btn, on, before = '') {
  if (!btn) return '';
  const was = btn.innerHTML;
  btn.disabled = on;
  if (on) btn.innerHTML = '⏳';
  else if (before) btn.innerHTML = before;
  return was;
}

/** One container: its newest image, after the update question (from and to, a major version, what changed). */
function cwUpdateOne(cid, cname, actBtn) {
  if (_cwUpdateRun?.active) return;
  const c = _cwContainersList.find((x) => x.id === cid || x.name === cname);
  askUpdate(cname, updateFacts(c || { id: cid, name: cname }, _cwUpdatesCache), async () => {
    const before = cwBusy(actBtn, true);
    showToast(t('toast.updating_to_latest_image', 'Updating "{cname}" to latest image…', { cname: cname }), 'info');
    try {
      // Kiboto OS: a container with full control of the machine asks for an admin's password
      await withElevationPassword((extra) => updateImageAsking(cid, cname, extra));
      showToast(
        t(
          'toast.container_updated_and_restarted_successfully',
          'Container "{cname}" updated and restarted successfully!',
          {
            cname: cname,
          }
        ),
        'success'
      );
      markCwContainerUpdated(cname, cid);
      await cwAfterUpdate();
    } catch (err) {
      // a password dialog closed with Cancel: nothing changed, nothing to say
      if (/** @type {any} */ (err)?.error === 'update_rolled_back') {
        // the new version did not hold up: the old one runs again, with its folders as they were
        showToast(rolledBackSaid(err, cname), 'warn');
        await cwAfterUpdate();
      } else if (/** @type {any} */ (err)?.body?.error !== 'cancelled') {
        showToast(t('toast.update_failed', 'Update failed: {error}', { error: err.message }), 'error');
        await cwAfterUpdate(); // it may have ended on the server all the same (a long copy)
      }
      cwBusy(actBtn, false, before);
    }
  });
}

async function cwBackupOne(cid, cname, actBtn) {
  const before = cwBusy(actBtn, true);
  showToast(t('toast.creating_backup_for_2', 'Creating backup for {cname}…', { cname: cname }), 'info');
  try {
    const res = await api.post(`/api/docker/containers/${encodeURIComponent(cid)}/backup`);
    showToast(...backupSaid(res, cname)); // folders it left out are named (they were hidden behind "backed up")
  } catch (err) {
    showToast(t('toast.backup_failed', 'Backup failed: {error}', { error: err.message }), 'error');
  } finally {
    cwBusy(actBtn, false, before);
  }
}

/** One action on one container, from its row's button, a card or its menu. */
export async function cwContainerAct(act, cid, cname, actBtn) {
  if (!cid || !act) return;
  const c = _cwContainersList.find((item) => item.id === cid || item.name === cname);
  if (act === 'more-sheet') return c && openCwRowMenu(c, actBtn);
  if (act === 'notes') return openNotes(c ? appKey(c) : cname, redrawCw);
  if (act === 'inspect') return c ? openCwAppPage(c, 'ports', { sub: 'overview' }) : openContainerInspector(cid, cname);
  if (act === 'edit')
    return c ? openCwAppPage(c, 'ports', { sub: 'edit' }) : openContainerInspector(cid, cname, 'edit');
  if (act === 'update-single') return cwUpdateOne(cid, cname, actBtn);
  if (act === 'backup') return cwBackupOne(cid, cname, actBtn);
  if (act === 'delete') return openContainerDeleteModal(cid, cname, c?.image || '', reloadCw);
  if (actBtn) {
    actBtn.disabled = true;
    actBtn.classList.add('is-busy');
  }
  showToast(actionSaid(act, 'doing', cname), 'info');
  try {
    await api.post(`/api/docker/containers/${encodeURIComponent(cid)}/action`, { action: act });
    showToast(actionSaid(act, 'done', cname), 'success');
    await loadContainersData();
  } catch (err) {
    // a refused start says its cause with the fix one tap away, as the app rows and details window do
    const said = actionSaid(act, 'failed', cname, actionError(err));
    const body = { .../** @type {any} */ (err)?.body, part: { id: cid, name: cname } };
    if (!offerStartFix(said, body, loadContainersData)) showToast(said, 'error');
    if (actBtn) {
      actBtn.disabled = false;
      actBtn.classList.remove('is-busy');
    }
  }
}

/** A row of the list by its id: shown now, else counted (the banner and the side panel name apps a
 *  filter may hide), else one container. */
function cwRowById(cid) {
  if (!cid) return null;
  return (
    _cwFilteredList.find((x) => x.id === cid) ||
    cwCountedList().find((x) => x.id === cid) ||
    _cwContainersList.find((x) => x.id === cid) ||
    null
  );
}

/** The row of an app by its key, as the list has it now (after a reload its rows are new). */
function cwRowByKey(key) {
  return [..._cwFilteredList, ...cwCountedList()].find((x) => appKey(x) === key) || null;
}

/** Clicks in the list (the table body or the cards): stack pills, the row's buttons, the app's name. */
function onCwListClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const stackPill = target.closest('.clickable-stack-pill, .open-stack-btn');
  if (stackPill) {
    e.stopPropagation();
    const stackName = /** @type {HTMLElement} */ (stackPill).dataset.stack;
    if (stackName) {
      openStackModal(stackName);
      return;
    }
  }
  const actBtn = /** @type {HTMLButtonElement | null} */ (target.closest('.btn-container-act'));
  if (actBtn) {
    e.stopPropagation();
    const cid = actBtn.dataset.id;
    const act = actBtn.dataset.action;
    const appRow = String(cid || '').startsWith('app:') ? cwRowById(cid) : null;
    if (appRow) {
      onAppRowAct(appRow, act, actBtn);
      return;
    }
    if (act === 'stack') {
      if (actBtn.dataset.stack) openStackModal(actBtn.dataset.stack);
      return;
    }
    cwContainerAct(act || '', cid || '', actBtn.dataset.name || '', actBtn);
    return;
  }
  const nameLink = /** @type {HTMLElement | null} */ (target.closest('.btn-docker-name-link'));
  if (nameLink) {
    e.stopPropagation();
    const cid = nameLink.dataset.id;
    const row = cwRowById(cid);
    if (row) openCwAppSettings(row);
    else if (cid) openContainerInspector(cid, nameLink.dataset.name);
  }
}

function bindCwListEvents(root) {
  if (root._cwTableEventsBound) return;
  root._cwTableEventsBound = true;

  root.addEventListener('change', (e) => {
    if (e.target.classList.contains('cw-stack-select')) {
      selectCwStack(e.target.dataset.stack || '', e.target.checked);
      return;
    }
    if (e.target.classList.contains('docker-row-select')) {
      const cid = e.target.dataset.id;
      toggleContainerSelected(cid, e.target.checked);
      // an app of several parts (the household view): ticking it picks every part for the bulk bar
      const app = String(cid || '').startsWith('app:') ? _cwFilteredList.find((x) => x.id === cid) : null;
      for (const p of app?.parts || []) toggleContainerSelected(p.id, e.target.checked);
      const tr = e.target.closest('tr');
      if (tr) {
        if (e.target.checked) tr.classList.add('docker-row-selected');
        else tr.classList.remove('docker-row-selected');
      }
      updateCwBulkBar();
    }
  });
  root.addEventListener('click', (e) => {
    const fold = e.target instanceof Element ? e.target.closest('.cw-fold') : null;
    if (fold) {
      toggleCwFold(fold);
      return;
    }
    const kept = e.target instanceof Element ? e.target.closest('.cw-kept-act') : null;
    if (kept) {
      e.stopPropagation();
      onKeptAct(/** @type {HTMLElement} */ (kept), { goBack: (app) => askGoBack(app, reloadCw), reload: reloadCw });
      return;
    }
    onCwListClick(e);
  });
}

export function updateCwBulkBar() {
  const bar = document.getElementById('cw-docker-bulk-bar');
  const countEl = document.getElementById('cw-docker-bulk-count');
  const selectAll = /** @type {HTMLInputElement} */ (document.getElementById('cw-docker-select-all'));
  const selectedIds = getSelectedContainerIds().filter((id) => !String(id).startsWith('app:'));
  // the household view counts apps as it shows them (an app of several parts is one)
  const count = appsDetailsOn()
    ? selectedIds.length
    : _cwFilteredList.filter(cwRowSelected).length || selectedIds.length;

  // "Choose apps" on a phone ends with the last box unticked (the bar's ✕ or by hand)
  if (containersWindow) {
    if (count > 0) containersWindow.dataset.choseAny = '1';
    else if (containersWindow.dataset.choseAny) {
      delete containersWindow.dataset.choseAny;
      containersWindow.classList.remove('cw-choosing');
    }
  }

  if (bar) {
    if (count > 0) {
      bar.style.display = 'flex';
      if (countEl) countEl.textContent = t('aps.selected', '{count} selected', { count });
    } else {
      bar.style.display = 'none';
    }
  }

  // each stack's box follows the rows under it
  for (const box of /** @type {NodeListOf<HTMLInputElement>} */ (
    document.querySelectorAll('#cw-docker-containers-tbody .cw-stack-select')
  )) {
    syncCwStackBox(box);
  }

  if (selectAll) {
    // ticked when every app shown is selected: it was compared with the whole list, so after a
    // filter or a search it never showed as ticked
    const shown = getCwFilteredContainerIds();
    const picked = shown.filter((id) => isContainerSelected(id)).length;
    selectAll.checked = shown.length > 0 && picked === shown.length;
    selectAll.indeterminate = picked > 0 && picked < shown.length;
  }
}

/** Whether a row of the list is picked: an app of several parts when every part is. */
function cwRowSelected(r) {
  return isAppRow(r)
    ? (r.parts || []).length > 0 && r.parts.every((p) => isContainerSelected(p.id))
    : isContainerSelected(r.id);
}

export async function executeBulkContainerAction(action) {
  // the bulk actions take containers: an app row's own mark only drew its box
  for (const id of getSelectedContainerIds()) if (String(id).startsWith('app:')) toggleContainerSelected(id, false);
  return runBulkContainerAction(action, {
    rerender: () => renderContainersWindowTable(),
    refresh: () => loadContainersData(),
    updateBar: updateCwBulkBar,
  });
}

/** The window in the simple view or with the Docker details (SET-25, Apps decision 1). */
export function applyAppsDetails(on, root = document) {
  const win = root.getElementById('containers-manager-window');
  if (win) win.classList.toggle('cw-simple', !on);
  const box = /** @type {HTMLInputElement | null} */ (root.getElementById('aps-set-details'));
  if (box) box.checked = Boolean(on);
}

/** "Show Docker details" switched on the Settings page (it left Installed's header). */
function onDetailsSwitch(on) {
  saveAppsDetails(on);
  applyAppsDetails(on);
  clearSelectedContainers();
  renderContainersWindowTable();
  renderAppsSummary();
}

/** List or Cards, chosen on the Settings page or Installed's toolbar: kept with the account. */
function onViewChosen(view) {
  saveAppsView(view);
  applyAppsView();
  renderContainersWindowTable();
  if (containersWindow) showMine(containersWindow, { details: appsDetailsOn(), view: appsView() });
}

async function openCwStacks() {
  try {
    const res = await api.get('/api/docker/stacks');
    const stacks = Array.isArray(res) ? res : res?.stacks || [];
    if (!stacks.length) showToast(t('toast.no_active_compose_stacks_found', 'No active Compose stacks found.'), 'info');
    await openStackPickerModal(stacks);
  } catch (e) {
    showToast(
      t('toast.failed_to_load_compose_stacks', 'Failed to load Compose stacks: {message}', { message: e.message }),
      'error'
    );
    await openStackPickerModal([]);
  }
}

const openCwPrune = () =>
  import('./management.js').then((m) => {
    if (typeof m.openDockerPruneModal === 'function') m.openDockerPruneModal();
  });

function goSettings() {
  goTab(containersWindow, 'settings');
  onTabShown('settings');
}

/** The groups shown with headings ('' = Standalone): none without the Docker details or under a column sort. */
function cwShownStacks() {
  return cwItemsOf(_cwFilteredList)
    .filter((c) => c.__stack !== undefined)
    .map((c) => c.__stack);
}

/** The "⋯" beside the main action: what the header held before, short and grouped (Apps 1, 10, 12).
 *  Clean up and Compose stacks only with the Docker details, never in the household view. */
export function cwMoreItems() {
  const manage = canManageApps();
  const details = appsDetailsOn();
  const items = [];
  // fold or unfold every stack shown (with the Docker details, where stacks have headings)
  const stacks = cwShownStacks();
  if (stacks.length) items.push(foldAllItem(stacks, () => renderContainersWindowTable()));
  // a phone's cards have no tick boxes until the person asks for them (ui-apps-installed-phone-checkboxes)
  if (manage && !details && phoneCards()) {
    const choosing = Boolean(containersWindow?.classList.contains('cw-choosing'));
    items.push({
      icon: '☑',
      label: choosing ? t('apv.choose_done', 'Done choosing') : t('apv.choose_apps', 'Choose apps'),
      group: 'apps',
      key: 'choose',
      onClick: () => setChoosing(!choosing),
    });
  }
  if (manage)
    items.push({
      icon: '↩',
      label: t('apv.restore', 'Restore an app'),
      group: 'apps',
      onClick: () => openAppRestore(),
    });
  if (manage && details) {
    items.push({ icon: '📁', label: t('cw.stacks', 'Compose stacks'), group: 'experts', onClick: openCwStacks });
    items.push({ icon: '🧹', label: t('cw.prune', 'Clean up'), group: 'experts', key: 'prune', onClick: openCwPrune });
  }
  items.push({
    icon: '⚙',
    label: t('aps.tab_settings', 'Settings'),
    group: 'settings',
    key: 'settings',
    onClick: goSettings,
  });
  return items;
}

/** Whether the list is drawn as a phone's cards (Installed's phone board). */
function phoneCards() {
  return typeof matchMedia === 'function' && matchMedia('(max-width: 600px)').matches;
}

/** Shows (or hides) the tick box on each card of a phone; hiding them clears what was ticked. */
export function setChoosing(on) {
  if (!containersWindow) return;
  containersWindow.classList.toggle('cw-choosing', on);
  delete containersWindow.dataset.choseAny;
  if (!on) {
    clearSelectedContainers();
    renderContainersWindowTable();
  }
  updateCwBulkBar();
}

function openCwMoreMenu(btn) {
  btn.setAttribute('aria-expanded', 'true');
  openAppMenu(btn, {
    title: t('apv.title', 'Apps'),
    items: cwMoreItems(),
    onCancel: () => btn.setAttribute('aria-expanded', 'false'),
  });
  // the menu gives focus back to the button when it closes, whatever closed it
  btn.addEventListener('focus', () => btn.setAttribute('aria-expanded', 'false'), { once: true });
}

/** The Settings page's hooks: what its switches and buttons do here. */
const SETTINGS_HOOKS = {
  onBack: () => {
    goTab(containersWindow, 'installed');
    onTabShown('installed');
  },
  onDetails: onDetailsSwitch,
  onView: onViewChosen,
  restore: () => openAppRestore(),
  prune: openCwPrune,
  stacks: openCwStacks,
  reloadCatalog: () => {
    _cwCatalogApps = [];
    return loadCwCatalogData();
  },
};

/** The Settings page as it is now. */
function renderCwSettings() {
  if (!containersWindow) return;
  applyAppsDetails(appsDetailsOn());
  renderAppsSettings(containersWindow, {
    details: appsDetailsOn(),
    view: appsView(),
    manage: canManageApps(),
    admin: isAdmin(),
    names: cwCountedList()
      .map((c) => String(c.stack || c.name || ''))
      .filter(Boolean)
      .sort((a, b) => a.localeCompare(b)),
    reloadCatalog: SETTINGS_HOOKS.reloadCatalog,
  });
}

/** What starts and stops an app, as menu items. Given `act`, an item runs that action; else it
 *  presses the row's own button of that name (a row drawn again in the meantime is not pressed).
 *  @returns {Array<{ icon: string, label: string, onClick: () => unknown, destructive?: boolean }>} */
export function runItems(c, actBtn, act = null) {
  const press = (action) => () =>
    act ? act(action) : actBtn?.parentElement?.querySelector(`[data-action="${action}"]`)?.click();
  const items = [];
  // "▶" is drawn as an icon; "⏵" was an empty box where the font has no such sign
  if (canResume(c)) items.push({ icon: '▶', label: t('appmenu.resume', 'Resume'), onClick: press('unpause') });
  if (canStop(c)) {
    items.push({ icon: '🔄', label: t('appmenu.restart', 'Restart'), onClick: press('restart') });
    items.push({ icon: '⏹', label: t('appmenu.stop', 'Stop'), onClick: press('stop') });
  } else {
    items.push({ icon: '▶', label: t('appmenu.start', 'Start'), onClick: press('start') });
  }
  return items;
}

/** The "..." menu of the simple view, in the report's order (SET-25, section 4). */
/**
 * One container to its newest image. A database moving to another major version asks first and
 * offers a backup (the app backup this window makes with 💾) before it goes ahead.
 * @param {string} cid
 * @param {string} cname
 * @param {Record<string, unknown>} extra an admin's password, when one was asked for
 */
export async function updateImageAsking(cid, cname, extra, resetJob = () => {}) {
  const url = `/api/docker/containers/${encodeURIComponent(cid)}/update-image`;
  try {
    return await api.post(url, extra);
  } catch (err) {
    if (/** @type {any} */ (err)?.error !== 'database_upgrade_waiting') throw err;
    const choice = await confirmDatabaseUpgrade(/** @type {any} */ (err).body, cname);
    if (!choice) {
      throw Object.assign(new Error(t('common.cancel', 'Cancel')), {
        error: 'cancelled',
        body: { error: 'cancelled' },
      });
    }
    if (choice === 'backup') {
      showToast(t('toast.creating_backup_for_2', 'Creating backup for {cname}…', { cname }), 'info');
      await api.post(`/api/docker/containers/${encodeURIComponent(cid)}/backup`);
    }
    resetJob();
    return api.post(url, { ...extra, confirm_database_upgrade: true });
  }
}

export function householdMenu(c, actBtn, hasUpdate, act = null) {
  const press = (action) => () =>
    act ? act(action) : actBtn?.parentElement?.querySelector(`[data-action="${action}"]`)?.click();
  const items = runItems(c, actBtn, act).map((item) => ({ ...item, group: 'run' }));
  if (hasUpdate)
    items.push({
      icon: '⬆️',
      label: t('appmenu.update', 'Update'),
      group: 'versions',
      onClick: press('update-single'),
    });
  items.push({ icon: '💾', label: t('appmenu.backup', 'Back up now'), group: 'versions', onClick: press('backup') });
  items.push({
    icon: '📋',
    label: t('appmenu.log', 'Show the log'),
    group: 'more',
    onClick: () => openCwAppPage(c, 'logs'),
  });
  items.push({
    icon: '🗑️',
    label: t('appmenu.remove', 'Remove'),
    destructive: true,
    group: 'danger',
    onClick: () => openContainerDeleteModal(c.id, c.name, c.image, () => loadContainersData()),
  });
  return items;
}

/** Stacks by name, their apps by name, then the apps on their own (the simple view's order, SET-25). */
export function byStackThenName(a, b) {
  const sa = (a.stack || '').toLowerCase();
  const sb = (b.stack || '').toLowerCase();
  if (sa !== sb) {
    if (!sa) return 1;
    if (!sb) return -1;
    return sa < sb ? -1 : 1;
  }
  const na = (a.name || '').toLowerCase();
  const nb = (b.name || '').toLowerCase();
  return na < nb ? -1 : na > nb ? 1 : 0;
}
setStateHooks('containers', {
  serializeState: () => ({
    v: 1,
    filter: String(_cwFilter || 'all'),
    q: String(_cwSearchQuery || '').slice(0, 120),
    sortCol: _cwSortCol ? String(_cwSortCol) : null,
    sortDir: _cwSortDir === 'desc' ? 'desc' : 'asc',
    chosen: String(_cwChosenKey || '').slice(0, 80),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.filter === 'string' && snap.filter) _cwFilter = snap.filter;
    if (typeof snap.q === 'string') {
      _cwSearchQuery = snap.q.slice(0, 120);
      const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('cw-search-input'));
      if (inp) inp.value = _cwSearchQuery;
    }
    if (typeof snap.sortCol === 'string' || snap.sortCol === null) _cwSortCol = snap.sortCol;
    if (snap.sortDir === 'asc' || snap.sortDir === 'desc') _cwSortDir = snap.sortDir;
    if (typeof snap.chosen === 'string') _cwChosenKey = snap.chosen.slice(0, 80);
  },
});
