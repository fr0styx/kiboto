/**
 * Kiboto - Dedicated Docker Containers & Services Window Manager
 * Provides a dedicated desktop window for Docker containers with live telemetry,
 * filtering, search, compose stacks, container controls, and app catalog access.
 */

import { api } from '../api.js';
import { html } from '../html.js';
import { state } from '../state.js';
import { imageRepo, logoSrc } from './catalog-view.js';
import { rememberCatalog, wireItems } from './catalog-trust.js';
import {
  bindDiscover,
  bindTabs,
  currentTab,
  discoverHtml,
  goTab,
  openAppPage,
  openPageId,
  refreshPage,
  renderCategories,
  renderResults,
  setSearch,
  setStoreData,
  setStoreHandlers,
  showDiscover,
  showTab,
  stepBack,
  tabsHtml,
} from './apps-store.js';
import { escapeHtml, reconcileKeyedTable } from '../utils.js';
import { emptyStateHtml } from './empty-state.js';
import { KibotoEventBus } from '../event-bus.js';
import { showToast, showConfirmToast } from '../toast.js';
import { openAppMenu } from './app-menu.js';
import { sourceItems } from './app-source-items.js';
import { followJob } from './stack-apply.js';
import { withElevationPassword } from './elevation-password.js';
import { t } from '../i18n.js';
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
import { checkSaid, updateAllSaid } from './app-updates-said.js';
import '../styles/containers-lazy.css'; // the window's own sheet loads with this code (NUX-15)
import '../styles/bundles-lazy.css';
import { makeDraggable, bringToFront } from './dock.js';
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
  isAppRow,
  mergeApps,
  offerStartFix,
  partIds,
  runAppAction,
} from './app-rows.js';
import { openNetworkMap } from './container-network-map.js';
import { watchSideScroll } from '../side-scroll.js';
import { appsDockerNetsHtml, installAppsDockerNets } from './apps-docker-nets.js';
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
} from './docker-table.js';

// An icon next to translated words: screen readers skip it (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;

let containersWindow = null;
let _cwContainersList = [];
let _cwDockerState = null; // {available, answering, as_of, stale}: whether the list can be trusted
let _cwUpdatesCache = null;
/** E3: the apps whose last update can be undone, fetched with the list so the menu opens at once */
let _cwWayBack = {};
let _cwFilter = 'all';
let _cwSearchQuery = '';
let _cwSortCol = null;
let _cwSortDir = 'asc';
let _cwIsMax = false;
let _cwPreMaxBounds = null;
let _cwCatalogApps = [];
let _cwCatalogLoading = null;
let _cwPendingPage = ''; // an app's page asked for before the catalog was read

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
            <span data-i18n="apv.title">${t('apv.title', 'App Center')}</span>
          </div>
          <div class="os-window-controls">
            <button class="win-btn min-btn" id="containers-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
            <button class="win-btn max-btn" id="containers-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
            <button class="win-btn close-btn" id="containers-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
          </div>
        </div>

        ${tabsHtml()}
        <div id="aps-installed" class="aps-panel aps-installed" role="tabpanel" aria-labelledby="aps-tab-installed">
        <!-- Telemetry & Action Strip Header -->
        <div class="containers-telemetry-header">
          <div class="cwm-row">
            <!-- Quick Status Badges -->
            <div class="cwm-row-2">
              <div class="cw-docker-status-chip is-muted" id="cw-status-chip">
                <span id="cw-stat-daemon" role="status">${t('state.loading', 'Loading…')}</span>
                <button type="button" class="cw-needs-look-btn" id="cw-needs-look-btn" hidden>${t('apv.show_them', 'Show them')}</button>
              </div>
              <div class="cwm-row-xs-muted">
                <span>${t('cw.total', 'Total:')} <strong class="cwm-strong" id="cw-count-all">0</strong></span>
                <span>•</span>
                <span class="cwm-ok">${t('cw.running', 'Running:')} <strong id="cw-count-running">0</strong></span>
                <span>•</span>
                <span class="cwm-muted">${t('cw.stopped', 'Stopped:')} <strong id="cw-count-stopped">0</strong></span>
                <span id="cw-count-updates-wrap" style="display: none;">• <span class="cwm-warn">${t('cw.updates', 'Updates:')} <strong id="cw-count-updates">0</strong></span></span>
              </div>
            </div>

            <!-- Quick Action Buttons -->
            <div class="cw-action-btns-wrap cwm-row-3">
              <button id="btn-cw-check-updates" class="btn-pill-toggle" title="${t('ui.check_remote_registries_for_container', 'Check remote registries for container image updates')}" data-i18n-title="ui.check_remote_registries_for_container">
                <span style="color: var(--ok2, #33cdb8);">✓</span> <span>${t('cw.check_updates', 'Check for updates')}</span>
              </button>
              <button id="btn-cw-update-all" class="btn-pill-toggle" style="display: none; color: var(--kb-text-warn); border-color: rgba(251,191,36,0.4); background: rgba(251,191,36,0.12);" title="${t('ui.update_all_containers_with_available', 'Update all containers with available image updates')}" data-i18n-title="ui.update_all_containers_with_available">
                <span aria-hidden="true">↑</span> <span>${t('cw.update_all', 'Update all')} (<span id="cw-updates-count-badge">0</span>)</span>
              </button>
              <button id="btn-cw-stacks" class="btn-pill-toggle" title="${t('ui.manage_docker_compose_stacks', 'Manage Docker Compose stacks')}" data-i18n-title="ui.manage_docker_compose_stacks" style="color: var(--lt-ink-brand, var(--accent-cyan-hi, #4fd8c4));">
                <span aria-hidden="true">📁</span> <span>${t('cw.stacks', 'Compose stacks')}</span>
              </button>
              <button id="btn-cw-netmap" class="btn-pill-toggle" title="${t('cw.netmap_title', 'Container network map')}" data-i18n-title="cw.netmap_title">
                <span aria-hidden="true">🕸️</span> <span data-i18n="cw.netmap_btn">Network map</span>
              </button>
              <button id="btn-cw-restore" class="btn-pill-toggle" title="${t('apv.restore_title', 'Bring an app back from one of its backups')}" data-i18n-title="apv.restore_title">
                <span aria-hidden="true">↩</span> <span>${t('apv.restore', 'Restore an app')}</span>
              </button>
              <button id="btn-cw-prune" class="btn-pill-toggle" title="${t('ui.clean_up_unused_container_images', 'Clean up unused container images, stopped containers, and volumes')}" data-i18n-title="ui.clean_up_unused_container_images">
                <span aria-hidden="true">🧹</span> <span>${t('cw.prune', 'Clean up')}</span>
              </button>
            </div>
            <label class="cw-details-switch" for="cw-details-toggle"><input type="checkbox" id="cw-details-toggle"> <span>${t('apps.show_details', 'Show Docker details')}</span></label>
          </div>

          <!-- Filter Pills and Search Bar -->
          <div class="cwm-row-4">
            <div class="cw-docker-filter-pills cwm-row-5">
              <button class="btn-pill-toggle cw-filter-btn active" data-filter="all" aria-pressed="true"><span data-i18n="mgmt.docker_filter_all">${t('mgmt.docker_filter_all', 'All')}</span> <span id="cw-pill-all" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn cw-filter-look" data-filter="look" aria-pressed="false" hidden><span data-i18n="overview.word_look">${t('overview.word_look', 'Needs a look')}</span> <span id="cw-pill-look" class="docker-count-badge badge-warning">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="running"><span data-i18n="mgmt.docker_filter_running">${t('mgmt.docker_filter_running', 'Running')}</span> <span id="cw-pill-running" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="stopped"><span data-i18n="mgmt.docker_filter_stopped">${t('mgmt.docker_filter_stopped', 'Stopped')}</span> <span id="cw-pill-stopped" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" id="btn-cw-filter-updates" data-filter="updates" style="display: none;"><span data-i18n="mgmt.docker_filter_updates">${t('mgmt.docker_filter_updates', 'Updates')}</span> <span id="cw-pill-updates" class="docker-count-badge badge-warning">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="compose"><span data-i18n="mgmt.docker_filter_compose">${t('mgmt.docker_filter_compose', 'Stacks')}</span> <span id="cw-pill-compose" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="standalone"><span data-i18n="mgmt.docker_filter_standalone">${t('mgmt.docker_filter_standalone', 'Standalone')}</span> <span id="cw-pill-standalone" class="docker-count-badge">0</span></button>
            </div>
            <div class="cw-docker-search-wrap cwm-x-2">
              <input type="search" id="cw-docker-search-input" placeholder="${t('apv.search', 'Search apps, images, ports…')}" aria-label="${t('apv.search', 'Search apps, images, ports…')}" data-i18n-aria-label="apv.search" class="tz-text-input cwm-xs-box">
            </div>
            <div class="cw-view-toggle" role="group" aria-label="${t('apv.view', 'Show the apps as')}" data-i18n-aria-label="apv.view">
              <button type="button" class="btn-pill-toggle is-small cw-view-btn" data-view="table" aria-pressed="true">${t('apv.view_table', 'List')}</button>
              <button type="button" class="btn-pill-toggle is-small cw-view-btn" data-view="cards" aria-pressed="false">${t('apv.view_cards', 'Cards')}</button>
            </div>
          </div>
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
              <span id="cw-docker-bulk-count" class="bulk-bar-count">0</span>
              <span>${t('cw.selected', 'selected')}</span>
            </div>
            <div class="bulk-bar-actions">
              <button class="btn-bulk-action" data-bulk="start" title="${t('ui.start_selected_containers', 'Start selected containers')}" data-i18n-title="ui.start_selected_containers">${ico('▶')} ${t('vm.start', 'Start')}</button>
              <button class="btn-bulk-action" data-bulk="stop" title="${t('ui.stop_selected_containers', 'Stop selected containers')}" data-i18n-title="ui.stop_selected_containers">${ico('⏹')} ${t('stk.stop', 'Stop')}</button>
              <button class="btn-bulk-action" data-bulk="restart" title="${t('ui.restart_selected_containers', 'Restart selected containers')}" data-i18n-title="ui.restart_selected_containers">${ico('🔄')} ${t('vmm.restart', 'Restart')}</button>
              <button class="btn-bulk-action" data-bulk="pause" title="${t('ui.pause_selected_containers', 'Pause selected containers')}" data-i18n-title="ui.pause_selected_containers">${ico('⏸')} ${t('cw.pause', 'Pause')}</button>
              <button class="btn-bulk-action" data-bulk="unpause" title="${t('ui.resume_selected_containers', 'Resume selected containers')}" data-i18n-title="ui.resume_selected_containers">${ico('▶')} ${t('cw.resume', 'Resume')}</button>
              <button class="btn-bulk-action btn-bulk-delete" data-bulk="delete" title="${t('ui.delete_selected_containers', 'Delete selected containers')}" data-i18n-title="ui.delete_selected_containers">${ico('🗑️')} ${t('vm.delete', 'Delete')}</button>
              <button class="btn-bulk-action btn-bulk-cancel" data-bulk="cancel" title="${t('ui.deselect_all', 'Deselect all')}" data-i18n-title="ui.deselect_all" aria-label="${t('ui.deselect_all', 'Deselect all')}" data-i18n-aria-label="ui.deselect_all">✕</button>
            </div>
          </div>
          ${appsFamilyHtml()}
          ${appsDockerNetsHtml()}
        </div>
        <!-- The horizontal scrollbar sits on the window's bottom edge, outside the scrolling
             area, as the vertical one sits on its right edge -->
        <div class="docker-table-sticky-scroll cw-window-hscroll" id="cw-docker-table-sticky-scroll" style="display:none;" aria-label="${t('ui.horizontal_scrollbar_bottom', 'Horizontal scrollbar (bottom)')}" data-i18n-aria-label="ui.horizontal_scrollbar_bottom" title="${t('ui.scroll_table_horizontally', 'Scroll table horizontally')}" data-i18n-title="ui.scroll_table_horizontally">
          <div class="docker-table-sticky-scroll-inner" id="cw-docker-table-sticky-scroll-inner"></div>
        </div>
        </div>
        <div id="aps-discover" class="aps-panel aps-discover" role="tabpanel" aria-labelledby="aps-tab-discover" hidden>${discoverHtml()}</div>
        <div id="aps-settings" class="aps-panel aps-settings" role="tabpanel" aria-labelledby="aps-tab-settings" hidden>${settingsHtml()}</div>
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
    };
  }

  if (closeBtn) {
    closeBtn.onclick = (e) => {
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
      if (window.DockManager) window.DockManager.closeWindow('containers');
    };
  }

  if (maxBtn) {
    maxBtn.onclick = () => {
      if (!_cwIsMax) {
        _cwPreMaxBounds = {
          left: containersWindow.style.left,
          top: containersWindow.style.top,
          width: containersWindow.style.width,
          height: containersWindow.style.height,
        };
        containersWindow.style.left = '0px';
        containersWindow.style.top = '36px';
        containersWindow.style.width = '100vw';
        containersWindow.style.height = 'calc(100vh - 36px - 72px)';
        _cwIsMax = true;
      } else {
        if (_cwPreMaxBounds) {
          containersWindow.style.left = _cwPreMaxBounds.left;
          containersWindow.style.top = _cwPreMaxBounds.top;
          containersWindow.style.width = _cwPreMaxBounds.width;
          containersWindow.style.height = _cwPreMaxBounds.height;
        }
        _cwIsMax = false;
      }
    };
  }

  // Quick Action Buttons

  const btnCheckUpdates = /** @type {HTMLButtonElement} */ (document.getElementById('btn-cw-check-updates'));
  if (btnCheckUpdates) {
    btnCheckUpdates.onclick = async () => {
      btnCheckUpdates.disabled = true;
      const orig = btnCheckUpdates.innerHTML;
      btnCheckUpdates.innerHTML =
        '<span aria-hidden="true">⏳</span> <span>' + escapeHtml(t('cw.checking', 'Checking…')) + '</span>';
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
        btnCheckUpdates.disabled = false;
        btnCheckUpdates.innerHTML = orig;
      }
    };
  }

  const btnUpdateAll = /** @type {HTMLButtonElement} */ (document.getElementById('btn-cw-update-all'));
  if (btnUpdateAll) {
    btnUpdateAll.onclick = () => {
      showConfirmToast(
        t('cw.update_all_title', 'Update all containers?'),
        t(
          'apv.update_all_msg',
          'Each app with a new version is backed up first, then updated one after the other. An app that does not come up again goes back to the version before by itself. It shows in Jobs.'
        ),
        async () => {
          btnUpdateAll.disabled = true;
          showToast(t('toast.batch_container_update_initiated', 'Batch container update initiated…'), 'info');
          try {
            const done = await api.post('/api/docker/updates/apply-all');
            await updateAllFollowed(done);
            await Promise.all([refreshCwUpdatesStatus(), loadContainersData()]);
            renderContainersWindowTable(_cwContainersList);
          } catch (err) {
            showToast(t('toast.batch_update_failed', 'Batch update failed: {error}', { error: err.message }), 'error');
          } finally {
            btnUpdateAll.disabled = false;
          }
        },
        null,
        { okText: `↑ ${t('cw.update_all', 'Update all')}`, cancelText: t('common.cancel', 'Cancel'), isUpdate: true }
      );
    };
  }

  const btnNetmap = document.getElementById('btn-cw-netmap');
  if (btnNetmap) btnNetmap.onclick = () => openNetworkMap();
  installAppsDockerNets(containersWindow);
  installAppsFamily(containersWindow);

  // "Show Docker details" (SET-25, Apps decision 1): the simple household view, or everything
  applyAppsDetails(appsDetailsOn());
  // on a phone these rows scroll sideways: they say so at the edge where more is hidden
  for (const row of document.querySelectorAll(
    '#containers-manager-window :is(.cw-action-btns-wrap, .cw-docker-filter-pills)'
  ))
    watchSideScroll(row);
  document.getElementById('cw-details-toggle')?.addEventListener('change', onDetailsSwitch);

  const btnStacks = document.getElementById('btn-cw-stacks');
  if (btnStacks) {
    btnStacks.onclick = async () => {
      try {
        const res = await api.get('/api/docker/stacks');
        const stacks = Array.isArray(res) ? res : res?.stacks || [];
        if (!stacks.length) {
          showToast(t('toast.no_active_compose_stacks_found', 'No active Compose stacks found.'), 'info');
        }
        await openStackPickerModal(stacks);
      } catch (e) {
        showToast(
          t('toast.failed_to_load_compose_stacks', 'Failed to load Compose stacks: {message}', { message: e.message }),
          'error'
        );
        await openStackPickerModal([]);
      }
    };
  }

  const btnPrune = document.getElementById('btn-cw-prune');
  if (btnPrune) {
    btnPrune.onclick = () => {
      import('./management.js').then((m) => {
        if (typeof m.openDockerPruneModal === 'function') m.openDockerPruneModal();
      });
    };
  }

  // the tabs, Discover and the app page (appui-a): what their buttons do here
  bindTabs(containersWindow);
  bindDiscover(containersWindow);
  setStoreHandlers(STORE_HANDLERS);
  bindAppsSettings(containersWindow);
  /** @type {any} */ (containersWindow).pageBack = () => stepBack(containersWindow); // the phone's Back
  KibotoEventBus.on('apps:install', onAppInstall);

  // Filter Buttons
  containersWindow.querySelectorAll('.cw-filter-btn').forEach((btn) => {
    btn.addEventListener('click', () => setCwFilter(btn.dataset.filter || 'all'));
  });
  // the sentence "2 apps stopped unexpectedly" is a button to those apps (the "Needs a look" filter)
  document.getElementById('cw-needs-look-btn')?.addEventListener('click', () => setCwFilter('look'));
  document.getElementById('btn-cw-restore')?.addEventListener('click', () => openAppRestore());
  containersWindow.querySelectorAll('.cw-view-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      saveAppsView(btn.dataset.view || 'table');
      applyAppsView();
      renderContainersWindowTable();
    });
  });
  applyAppsView();

  // Search Input
  const searchInput = document.getElementById('cw-docker-search-input');
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      _cwSearchQuery = (/** @type {HTMLInputElement} */ (e.target).value || '').trim().toLowerCase();
      clearSelectedContainers();
      renderContainersWindowTable();
      updateCwBulkBar();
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
      return;
    }
    onCwStatsTick(stats.docker);
  });

  // Enable drag and bringToFront
  if (containersWindow) {
    makeDraggable(containersWindow, containersWindow.querySelector('.os-window-header'));
    containersWindow.addEventListener('mousedown', () => bringToFront(containersWindow));
  }
}

let _cwAutoRefreshTimer = null;
let _isCwAutoRefreshing = false;
let _cwAutoRefreshCount = 0;
let _cwLastSseAt = 0;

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
    })
    .catch(() => {});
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
  _cwUpdatesCache = null;
  _cwCatalogApps = [];
  _cwPendingPage = '';
}

/** The tab an opening asks for (deep links, Settings' old routes): a view name or none. */
const VIEW_TABS = {
  catalog: 'discover',
  installed: 'installed',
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
  if (light) return;

  if (window.DockManager) {
    if (!window.DockManager.windows['containers']) {
      window.DockManager.register('containers', containersWindow, '#i-chip', t('apv.title', 'App Center'));
    }
    window.DockManager.restore('containers');
  }

  containersWindow.classList.remove('window-minimized');
  containersWindow.style.removeProperty('display');
  containersWindow.style.display = 'flex';
  bringToFront(containersWindow);
  KibotoEventBus.emit('window:open', { id: 'containers-manager-window' });
  if (
    _cwContainersList.length === 0 &&
    Array.isArray(state.latestStats?.docker) &&
    state.latestStats.docker.length > 0
  ) {
    _cwContainersList = state.latestStats.docker;
    renderContainersWindowTable(_cwContainersList);
    renderAppsSummary();
  }
  startCwAutoRefresh();
  loadContainersData();
  if (!_cwCatalogApps.length) setTimeout(prefetchCwCatalog, 2000); // logos, wiring; not needed for the first paint
  // folders, pins and the person's order; notes come with the same server (hidden without them)
  loadLayout().then((ok) => {
    setNotesSupported(ok);
    if (ok) renderContainersWindowTable();
  });
  if (opts.view === 'family') openFamily(containersWindow, opts.part); // from People's link rows (SET-19)
  if (opts.view === 'catalog' && opts.search) presetCwCatalogSearch(opts.search); // the HTTPS guide (SET-25)
}

/** A tab came into view: Discover loads the catalog the first time, Settings reads its switches. */
function onTabShown(tab) {
  if (tab === 'discover') {
    if (!_cwCatalogApps.length) loadCwCatalogData();
    else storeSync();
  }
  if (tab === 'settings') renderAppsSettings();
  if (tab !== 'installed')
    document.getElementById('cw-docker-table-sticky-scroll')?.style.setProperty('display', 'none');
  else containersWindow?.querySelector('.cw-docker-table-wrap')?._syncScrollbarsController?.update();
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

/** The catalog in the background, once: the apps' logos in the list and the wiring questions. */
async function prefetchCwCatalog() {
  if (_cwCatalogApps.length) return;
  try {
    const res = await api.get('/api/docker/catalog');
    const apps = res?.templates || res?.apps || (Array.isArray(res) ? res : []);
    if (!_cwCatalogApps.length) _cwCatalogApps = apps;
    rememberCatalog(_cwCatalogApps);
    _cwLogoByRepo = null;
    renderContainersWindowTable();
  } catch {
    // no catalog: letters stand in for the logos
  }
}

let _cwLogoByRepo = null;
/** Each app's logo from the catalog, where an installed image matches one. */
function withCatalogLogo(c) {
  if (!c || c.logo || !_cwCatalogApps.length) return c;
  if (!_cwLogoByRepo) {
    _cwLogoByRepo = new Map();
    for (const app of _cwCatalogApps) {
      const repo = imageRepo(app.image);
      if (repo && app.logo && !_cwLogoByRepo.has(repo)) _cwLogoByRepo.set(repo, logoSrc(app.logo));
    }
  }
  const logo = _cwLogoByRepo.get(imageRepo(c.image));
  return logo ? { ...c, logo } : c;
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
  const list = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  const { look, text, count } = appsSummary(list, _cwDockerState, failed);
  const cls = `cw-docker-status-chip is-${look}`;
  if (chip.className !== cls) chip.className = cls;
  // a live region: the same words written again each tick were read out again each tick
  if (said.textContent !== text) said.textContent = text;
  const btn = document.getElementById('cw-needs-look-btn');
  if (btn) btn.hidden = !count || _cwFilter === 'look';
}

export async function loadContainersData(isBackground = false) {
  try {
    // a failed or forbidden request was swallowed here and drawn as "no containers"
    const [list, docker, wayBack] = await Promise.all([
      api.get('/api/docker/containers'),
      api.get('/api/docker/status', { ttlMs: 5000 }).catch(() => null),
      api.get('/api/docker/apps/way-back').catch(() => null),
    ]);
    _cwContainersList = Array.isArray(list) ? list : [];
    _cwDockerState = docker && typeof docker === 'object' ? docker : null;
    if (wayBack && typeof wayBack === 'object') {
      _cwWayBack = wayBack.apps || {};
    }
    recordLoad(_cwContainersList);
    renderContainersWindowTable(_cwContainersList);
    renderAppsSummary();
    if (currentTab() === 'discover' && _cwCatalogApps.length) storeSync(); // Install becomes Open
  } catch (err) {
    renderAppsSummary(err.message || String(err));
    if (!isBackground || _cwContainersList.length === 0) {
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
  try {
    const res = await api.get('/api/docker/catalog');
    _cwCatalogApps = res.templates || res.apps || (Array.isArray(res) ? res : []);
    rememberCatalog(_cwCatalogApps); // the install dialog's trust labels and wiring questions
    _cwLogoByRepo = null;
    renderCwCatalogGrid(true);
  } catch (err) {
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
  const badgeWrap = document.getElementById('cw-count-updates-wrap');
  const countEl = document.getElementById('cw-count-updates');
  const pillBtn = document.getElementById('btn-cw-filter-updates');
  const pillCount = document.getElementById('cw-pill-updates');
  const updateAllBtn = document.getElementById('btn-cw-update-all');
  const updateAllBadge = document.getElementById('cw-updates-count-badge');

  if (count > 0) {
    if (badgeWrap) badgeWrap.style.display = 'inline';
    if (countEl) countEl.textContent = count;
    if (pillBtn) pillBtn.style.display = appsDetailsOn() ? 'inline-flex' : 'none'; // a Docker word: details only
    if (pillCount) pillCount.textContent = count;
    if (updateAllBtn) updateAllBtn.style.display = canManageApps() ? 'inline-flex' : 'none'; // read-only: no 403
    if (updateAllBadge) updateAllBadge.textContent = count;
  } else {
    if (badgeWrap) badgeWrap.style.display = 'none';
    if (pillBtn) pillBtn.style.display = 'none';
    if (updateAllBtn) updateAllBtn.style.display = 'none';
  }
}

export function renderContainersWindowTable(containersList = null) {
  if (Array.isArray(containersList)) {
    _cwContainersList = containersList;
  }
  const tbody = document.getElementById('cw-docker-containers-tbody');
  if (!tbody) return;
  _cwShapeSig = cwShapeSig(_cwContainersList);

  // Kiboto's own containers are not household apps: only with the Docker details (SET-25)
  const shownList = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  // without the Docker details the buttons count apps (a stack is one), as the list shows them
  const counted = appsDetailsOn() ? shownList : mergeApps(shownList);
  const totalCount = counted.length;
  const counts = cwCounts(counted);
  const setText = (id, value) => {
    const el = document.getElementById(id);
    if (el && el.textContent !== String(value)) el.textContent = String(value);
  };
  setText('cw-count-all', totalCount);
  setText('cw-count-running', counts.running);
  setText('cw-count-stopped', counts.stopped);
  setText('cw-count-updates', counts.updates);
  setText('cw-pill-all', totalCount);
  setText('cw-pill-running', counts.running);
  setText('cw-pill-stopped', counts.stopped);
  setText('cw-pill-compose', counts.compose);
  setText('cw-pill-standalone', counts.standalone);
  setText('cw-pill-look', counts.look);
  const lookPill = /** @type {HTMLElement | null} */ (
    document.querySelector('#containers-manager-window .cw-filter-look')
  );
  if (lookPill) lookPill.hidden = counts.look === 0 && _cwFilter !== 'look';
  updateCwUpdatesUI(counts.updates);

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
      renderCards(grid, filtered, cwCardsCtx());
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
  bindCwReorder(tbody);

  renderCwRows(tbody, filtered, currentHost);
  fitAppsColumns(tbody.closest('table'));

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
  const hay = [c.name, c.image, c.stack, c.service, conditionView(c).word, folderOf(appKey(c))]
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
  let rows = shownList.filter((c) => cwMatchesFilter(c) && cwMatchesSearch(c)).map(withCatalogLogo);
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
  return rows;
}

/** With the Docker details: stacks stay together, pinned and reordered stacks first; the apps on their
 *  own are one group ("Other apps") at the end, in the person's order. Each heading shows once. */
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
  renderFolderBar(bar, rows, () => {
    clearSelectedContainers();
    renderContainersWindowTable();
  });
  // the folders scroll sideways on a phone and say so at the edge; watched once shown (a hidden row
  // has no flex layout and would get the arrow laid over its corner instead)
  if (bar && !bar.hidden) watchSideScroll(bar);
}

/** What the live numbers must not change for the fast path: the apps, their states and conditions. */
function cwShapeSig(list) {
  return list
    .map((c) => {
      const info = condInfo(c);
      return `${c.id}:${c.name}:${c.state}:${c.stack || ''}:${conditionOf(c)}:${info.kind}:${info.dismissed ? 1 : 0}:${c.webui_url || ''}`;
    })
    .join('|');
}
let _cwShapeSig = '';

/**
 * A stats tick. The same apps in the same states: only the load and the state's words are patched in
 * the rows and cards on screen. Every tick re-filtered, re-sorted and redrew the whole list.
 */
export function onCwStatsTick(list) {
  _cwContainersList = list;
  recordLoad(list);
  renderAppsSummary(); // the sentence above the list follows the same live data (it stayed as it was)
  if (cwShapeSig(list) !== _cwShapeSig || _cwSortCol === 'cpu' || !_cwFilteredList.length) {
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

/** The table or the cards, as chosen in this browser. */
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
    return showToast(t('apv.update_all_busy', 'Your apps are being updated already; it shows in Jobs.'), 'info');
  if (!id) {
    showToast(...updateAllSaid(done)); // what was updated and what was not
    return;
  }
  showToast(t('apv.update_all_running', 'Updating your apps; it shows in Jobs.'), 'info');
  const report = await followUpdateJob(id);
  if (!report) {
    const end = await followJob(id); // a server without the update report: the job's own end
    if (end.status === 'done') showToast(t('apv.update_all_done', 'All updates are installed.'), 'success');
    else showToast(end.error || t('apv.update_all_failed', 'Not every app was updated; Jobs says which.'), 'error');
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

/** The list with a header item before each stack's apps (the list comes sorted by stack, then name);
 *  unchanged when no app is in a stack. Apps without a stack come last, under "Other apps". */
export function withStackHeads(list) {
  if (!list.some((c) => c && c.stack)) return list;
  const out = [];
  let last = null;
  for (const c of list) {
    const s = c.stack || '';
    if (s !== last) {
      out.push({ __stack: s });
      last = s;
    }
    out.push(c);
  }
  return out;
}

function updateCwStackHead(tr, item) {
  const th = tr.firstElementChild;
  if (!th) return;
  const name = item.__stack || t('apps.other_apps', 'Other apps');
  let box = /** @type {HTMLInputElement|null} */ (th.querySelector('.cw-stack-select'));
  if (!box) {
    th.textContent = '';
    const label = document.createElement('label');
    label.className = 'cw-stack-label';
    box = document.createElement('input');
    box.type = 'checkbox';
    box.className = 'cw-stack-select';
    const span = document.createElement('span');
    span.className = 'cw-stack-name';
    label.append(box, span);
    th.append(label);
  }
  box.dataset.stack = item.__stack || '';
  box.setAttribute('aria-label', t('apps.select_stack', 'Select everything in {stack}', { stack: name }));
  const span = th.querySelector('.cw-stack-name');
  if (span) span.textContent = name;
  syncCwStackBox(box);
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
  return _cwUpdatesCache?.containers?.[c.name] || _cwUpdatesCache?.containers?.[c.id];
}

const reloadCw = () => loadContainersData();
const redrawCw = () => renderContainersWindowTable();

/** What every row's menu offers after its own items: dismiss an unexpected stop, restore, access,
 *  pin, folder and notes (each only where this server has it). */
function cwTailItems(row) {
  const key = appKey(row);
  /** @type {Array<{ icon: string, label: string, onClick: () => unknown, destructive?: boolean }>} */
  const items = [...dismissItems(row, reloadCw)];
  items.push({ icon: '↩', label: t('apv.restore_from', 'Restore from a backup'), onClick: () => openAppRestore(key) });
  items.push(...accessItems(key));
  items.push(...sourceItems(row)); // follow a Git repository, start order (ADR 0011, 0012)
  items.push(...wireItems(row, _cwContainersList)); // "Connect Radarr to Prowlarr?"
  if (layoutSupported()) {
    items.push({
      icon: '📌',
      label: isPinned(key) ? t('apv.unpin', 'Unpin') : t('apv.pin', 'Pin to the top'),
      onClick: () => togglePin(key).then(redrawCw),
    });
    const folder = folderOf(key);
    items.push({
      icon: '📁',
      label: folder ? t('apv.folder_is', 'Folder: {name}', { name: folder }) : t('apv.folder_put', 'Put in a folder'),
      onClick: () => chooseFolder(key, row.name, redrawCw),
    });
  }
  if (notesSupported())
    items.push({ icon: '📝', label: t('apv.notes', 'Notes'), onClick: () => openNotes(key, redrawCw) });
  return items;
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
    askUpdate(app.name, updateFacts(app, _cwUpdatesCache), () => runAppAction(app, 'update', { reload }), true);
  if (act === 'stack' || act === 'edit') return openStackModal(app.stack);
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
  const openPart = (part) => openContainerInspector(part.id, part.name, 'overview');
  // E3: whether the last update can be undone; E2: what the app does with new versions
  const extra = {
    wayBack: Boolean(_cwWayBack[app.stack]),
    choice: appUpdateChoice(app, _cwUpdatesCache),
    needsPassword,
    tail: cwTailItems(app),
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
  tr.draggable = cwReorderOn() && !appsDetailsOn();
  return tr;
}

function updateCwContainerRow(tr, c, currentHost) {
  tr.dataset.dragKey = appKey(c);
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
      onClick: () => openContainerInspector(p.id, p.name, 'overview'),
    },
    {
      icon: '📋',
      label: parts.length > 1 ? `${t('docker.logs', 'Show the log')}: ${p.name}` : t('docker.logs', 'Show the log'),
      onClick: () => openContainerInspector(p.id, p.name, 'logs'),
    },
  ]);
  items.push(...accessItems(appKey(c))); // who can open it: a Settings right (system:config), not an app one
  return openAppMenu(anchor, { title: c.name, subtitle: cwMenuSubtitle(c), items });
}

/** The "···" menu of one container: what the row's single button leaves out. */
function openCwRowMenu(c, actBtn) {
  if (!canManageApps()) return openReadOnlyMenu(c, actBtn);
  const updateInfo = cwUpdateInfo(c);
  const hasUpdate = Boolean(updateInfo?.has_update);
  const act = (action) => cwContainerAct(action, c.id, c.name, null);
  const more = [...updateItems(c, _cwUpdatesCache, _cwWayBack, reloadCw), ...cwTailItems(c)];
  if (!appsDetailsOn()) {
    const items = householdMenu(c, actBtn, hasUpdate, act);
    items.splice(items.length - 1, 0, ...more); // Remove stays last
    openAppMenu(actBtn, { title: c.name, subtitle: cwMenuSubtitle(c), items });
    return;
  }
  /** @type {Array<{ onClick?: () => unknown } & Record<string, unknown>>} */
  const items = [
    ...runItems(c, actBtn, act), // the row shows one button; the rest is here
    {
      icon: '🔍',
      label: t('docker.inspect', 'Details'),
      onClick: () => openContainerInspector(c.id, c.name, 'overview'),
    },
    {
      icon: '📋',
      label: t('docker.logs', 'Show the log'),
      onClick: () => openContainerInspector(c.id, c.name, 'logs'),
    },
    {
      icon: '📟',
      label: t('docker.terminal', 'Terminal'),
      onClick: () => openContainerInspector(c.id, c.name, 'terminal'),
    },
    {
      icon: '✏️',
      label: t('docker.edit', 'Edit configuration'),
      onClick: () => openContainerInspector(c.id, c.name, 'edit'),
    },
  ];
  if (c.stack) {
    items.push({
      icon: '📁',
      label: t('cw.manage_stack', 'Manage stack: {name}', { name: c.stack }),
      onClick: () => openStackModal(c.stack),
    });
  }
  if (hasUpdate)
    items.push({
      icon: '⬆️',
      label: t('cw.update_latest', 'Update to the latest image'),
      onClick: () => act('update-single'),
    });
  items.push({ icon: '💾', label: t('cw.backup', 'Back up app data and settings'), onClick: () => act('backup') });
  items.push(...more);
  items.push({
    icon: '🗑️',
    label: t('cw.delete', 'Delete “{name}”', { name: c.name }),
    destructive: true,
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
      await Promise.all([refreshCwUpdatesStatus(), loadContainersData()]);
      renderContainersWindowTable(_cwContainersList);
    } catch (err) {
      // a password dialog closed with Cancel: nothing changed, nothing to say
      if (/** @type {any} */ (err)?.error === 'update_rolled_back') {
        // the new version did not hold up: the old one runs again, with its folders as they were
        showToast(rolledBackSaid(err, cname), 'warn');
        await loadContainersData();
      } else if (/** @type {any} */ (err)?.body?.error !== 'cancelled') {
        showToast(t('toast.update_failed', 'Update failed: {error}', { error: err.message }), 'error');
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
  if (act === 'inspect') return openContainerInspector(cid, cname);
  if (act === 'edit') return openContainerInspector(cid, cname, 'edit');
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
    const appRow = String(cid || '').startsWith('app:') ? _cwFilteredList.find((x) => x.id === cid) : null;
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
    const appRow = String(cid || '').startsWith('app:') ? _cwFilteredList.find((x) => x.id === cid) : null;
    if (appRow) onAppRowAct(appRow, 'more-sheet', nameLink);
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
      const tr = e.target.closest('tr');
      if (tr) {
        if (e.target.checked) tr.classList.add('docker-row-selected');
        else tr.classList.remove('docker-row-selected');
      }
      updateCwBulkBar();
    }
  });
  root.addEventListener('click', onCwListClick);
}

export function updateCwBulkBar() {
  const bar = document.getElementById('cw-docker-bulk-bar');
  const countEl = document.getElementById('cw-docker-bulk-count');
  const selectAll = /** @type {HTMLInputElement} */ (document.getElementById('cw-docker-select-all'));
  const selectedIds = getSelectedContainerIds();
  const count = selectedIds.length;

  if (bar) {
    if (count > 0) {
      bar.style.display = 'flex';
      if (countEl) countEl.textContent = String(count);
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

export async function executeBulkContainerAction(action) {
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
  for (const id of ['cw-details-toggle', 'aps-set-details']) {
    const box = /** @type {HTMLInputElement | null} */ (root.getElementById(id));
    if (box) box.checked = Boolean(on);
  }
}

/** "Show Docker details" switched, in Installed's header or on the Settings tab: one choice. */
function onDetailsSwitch(e) {
  const on = /** @type {HTMLInputElement} */ (e.target).checked;
  saveAppsDetails(on);
  applyAppsDetails(on);
  clearSelectedContainers();
  renderContainersWindowTable();
  renderAppsSummary();
}

/** The Settings tab until App Center's own settings come (appui-b): the switches that were spread
 *  over the window, and where the others are in Settings. */
function settingsHtml() {
  const goto = (pane, title, where) =>
    html`<li><button type="button" class="aps-set-link" data-aps-goto="${pane}"><span class="aps-set-link-title">${title}</span><span class="aps-set-note">${where}</span></button></li>`;
  return html`<div class="aps-settings-body" data-scrollable="true">
    <section class="aps-set-group" aria-labelledby="aps-set-me">
      <h3 class="aps-set-title" id="aps-set-me">${t('aps.set_me', 'For me')}</h3>
      <label class="aps-set-row" for="aps-set-details"><input type="checkbox" id="aps-set-details">
        <span><span class="aps-set-name">${t('apps.show_details', 'Show Docker details')}</span>
        <span class="aps-set-note">${t('aps.set_details_note', 'Installed shows every container with its image and ports, and the tools for experts.')}</span></span></label>
    </section>
    <section class="aps-set-group" aria-labelledby="aps-set-home" data-aps-manage>
      <h3 class="aps-set-title" id="aps-set-home">${t('aps.set_home', 'Household')}</h3>
      <div id="aps-community-mount"></div>
    </section>
    <section class="aps-set-group aps-set-admin" aria-labelledby="aps-set-else">
      <h3 class="aps-set-title" id="aps-set-else">${t('aps.set_elsewhere', 'Elsewhere in Settings')}</h3>
      <ul class="aps-set-links">
        ${goto('mgmt-pane-security', t('ascan.title', 'Known weaknesses in app images'), t('aps.set_in_security', 'Settings › Security'))}
        ${goto('mgmt-pane-notifications', t('mw.notify_app_needs_look', 'An app crashes, keeps restarting or Docker stops answering'), t('aps.set_in_alerts', 'Settings › Notifications'))}
        ${goto('mgmt-pane-network-wireguard', t('pa.title', 'Apps from anywhere'), t('aps.set_in_away', 'Settings › Away from home'))}
      </ul>
    </section>
  </div>`;
}

/** Wires the Settings tab once. */
function bindAppsSettings(win) {
  const panel = win && win.querySelector('#aps-settings');
  if (!panel) return;
  panel.querySelector('#aps-set-details')?.addEventListener('change', onDetailsSwitch);
  panel.addEventListener('click', (e) => {
    const btn = e.target instanceof Element ? e.target.closest('[data-aps-goto]') : null;
    if (btn) /** @type {any} */ (window).openManagementSection?.(/** @type {HTMLElement} */ (btn).dataset.apsGoto);
  });
}

/** The Settings tab's switches as they are now (the community catalog is read from the server). */
function renderAppsSettings() {
  applyAppsDetails(appsDetailsOn());
  const mount = document.getElementById('aps-community-mount');
  if (!mount || !canManageApps()) return;
  import('./catalog-community.js') // the community catalog's switch, off by default (C11)
    .then((m) =>
      m.renderCommunitySwitch(() => {
        _cwCatalogApps = [];
        return loadCwCatalogData();
      }, mount)
    )
    .catch(() => {});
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
export async function updateImageAsking(cid, cname, extra) {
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
    return api.post(url, { ...extra, confirm_database_upgrade: true });
  }
}

export function householdMenu(c, actBtn, hasUpdate, act = null) {
  const press = (action) => () =>
    act ? act(action) : actBtn?.parentElement?.querySelector(`[data-action="${action}"]`)?.click();
  const items = runItems(c, actBtn, act);
  if (hasUpdate) items.push({ icon: '⬆️', label: t('appmenu.update', 'Update'), onClick: press('update-single') });
  items.push({ icon: '💾', label: t('appmenu.backup', 'Back up now'), onClick: press('backup') });
  items.push({
    icon: '📋',
    label: t('appmenu.log', 'Show the log'),
    onClick: () => openContainerInspector(c.id, c.name, 'logs'),
  });
  items.push({
    icon: '🔍',
    label: t('appmenu.details', 'Details'),
    onClick: () => openContainerInspector(c.id, c.name, 'overview'),
  });
  items.push({
    icon: '🗑️',
    label: t('appmenu.remove', 'Remove'),
    destructive: true,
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
