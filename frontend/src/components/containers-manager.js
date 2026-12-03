/**
 * Kiboto - Dedicated Docker Containers & Services Window Manager
 * Provides a dedicated desktop window for Docker containers with live telemetry,
 * filtering, search, compose stacks, container controls, and app catalog access.
 */

import { api } from '../api.js';
import { state } from '../state.js';
import {
  catalogCardHtml,
  catalogChipsHtml,
  filterCatalog,
  installedContainer,
  appPageUrl,
  bindCatalogChips,
} from './catalog-view.js';
import { escapeHtml, reconcileKeyedTable } from '../utils.js';
import { emptyStateHtml } from './empty-state.js';
import { KibotoEventBus } from '../event-bus.js';
import { showToast, showConfirmToast, showBottomSheet } from '../toast.js';
import { withElevationPassword } from './elevation-password.js';
import { t } from '../i18n.js';
import { actionSaid, appsSummary, canStop, canResume } from './app-condition.js';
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
  askAppUpdate,
  confirmDatabaseUpgrade,
  askGoBack,
  isAppRow,
  mergeApps,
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
let _cwInCatalogView = false;
let _cwCatalogApps = [];
let _cwCatalogCategory = 'all';
let _cwCatalogSearch = '';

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
            <span data-i18n="dock.containers">${t('dock.containers', 'Containers')}</span>
          </div>
          <div class="os-window-controls">
            <button class="win-btn min-btn" id="containers-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
            <button class="win-btn max-btn" id="containers-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
            <button class="win-btn close-btn" id="containers-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
          </div>
        </div>

        <!-- Telemetry & Action Strip Header -->
        <div class="containers-telemetry-header">
          <div class="cwm-row">
            <!-- Quick Status Badges -->
            <div class="cwm-row-2">
              <div class="cw-docker-status-chip is-muted" id="cw-status-chip" role="status">
                <span id="cw-stat-daemon">${t('state.loading', 'Loading…')}</span>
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
              <button id="btn-cw-prune" class="btn-pill-toggle" title="${t('ui.clean_up_unused_container_images', 'Clean up unused container images, stopped containers, and volumes')}" data-i18n-title="ui.clean_up_unused_container_images">
                <span aria-hidden="true">🧹</span> <span>${t('cw.prune', 'Clean up')}</span>
              </button>
              <button id="btn-cw-catalog" class="btn-pill-toggle is-primary">
                <span aria-hidden="true">📦</span> <span>${t('apps.get_apps', 'Get apps')}</span>
              </button>
            </div>
            <label class="cw-details-switch" for="cw-details-toggle"><input type="checkbox" id="cw-details-toggle"> <span>${t('apps.show_details', 'Show Docker details')}</span></label>
          </div>

          <!-- Filter Pills and Search Bar -->
          <div class="cwm-row-4">
            <div class="cw-docker-filter-pills cwm-row-5">
              <button class="btn-pill-toggle cw-filter-btn active" data-filter="all"><span data-i18n="mgmt.docker_filter_all">${t('mgmt.docker_filter_all', 'All')}</span> <span id="cw-pill-all" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="running"><span data-i18n="mgmt.docker_filter_running">${t('mgmt.docker_filter_running', 'Running')}</span> <span id="cw-pill-running" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="stopped"><span data-i18n="mgmt.docker_filter_stopped">${t('mgmt.docker_filter_stopped', 'Stopped')}</span> <span id="cw-pill-stopped" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" id="btn-cw-filter-updates" data-filter="updates" style="display: none;"><span data-i18n="mgmt.docker_filter_updates">${t('mgmt.docker_filter_updates', 'Updates')}</span> <span id="cw-pill-updates" class="docker-count-badge badge-warning">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="compose"><span data-i18n="mgmt.docker_filter_compose">${t('mgmt.docker_filter_compose', 'Stacks')}</span> <span id="cw-pill-compose" class="docker-count-badge">0</span></button>
              <button class="btn-pill-toggle cw-filter-btn" data-filter="standalone"><span data-i18n="mgmt.docker_filter_standalone">${t('mgmt.docker_filter_standalone', 'Standalone')}</span> <span id="cw-pill-standalone" class="docker-count-badge">0</span></button>
            </div>
            <div class="cw-docker-search-wrap cwm-x-2">
              <input type="text" id="cw-docker-search-input" placeholder="${t('mgmt.docker_search_placeholder', 'Search containers, images, ports…')}" class="tz-text-input cwm-xs-box">
            </div>
          </div>
        </div>

        <!-- Table Body -->
        <div class="containers-content-body cwm-grow" data-scrollable="true">
          <div class="cw-docker-table-wrap cwm-box">
            <table class="copy-history-table docker-table responsive-cards">
              <thead>
                <tr>
                  <th class="cw-sortable-th" data-sort-col="name" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_name', 'Click to sort by Name')}" data-i18n-title="ui.click_to_sort_by_name">
                    <input type="checkbox" id="cw-docker-select-all" title="${t('ui.select_all_containers', 'Select all containers')}" data-i18n-title="ui.select_all_containers" style="margin: 0 6px 0 0; cursor: pointer; accent-color: var(--brand, #33cdb8); vertical-align: middle;">
                    <span data-i18n="mgmt.tbl_name">${t('mgmt.tbl_name', 'Name')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="stack" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_stack', 'Click to sort by stack / type')}" data-i18n-title="ui.click_to_sort_by_stack">
                    <span data-i18n="mgmt.tbl_stack">Stack / type</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="hardware" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_hardware', 'Click to sort by Hardware')}" data-i18n-title="ui.click_to_sort_by_hardware">
                    <span data-i18n="mgmt.tbl_hardware">${t('mgmt.tbl_hardware', 'Hardware')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="cpu" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_cpu', 'Click to sort by CPU / RAM')}" data-i18n-title="ui.click_to_sort_by_cpu">
                    <span data-i18n="mgmt.tbl_telemetry">${t('mgmt.tbl_telemetry', 'CPU / RAM')}</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="ports" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_ports', 'Click to sort by ports & web UI')}" data-i18n-title="ui.click_to_sort_by_ports">
                    <span data-i18n="mgmt.tbl_ports">Ports &amp; web UI</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-sortable-th" data-sort-col="status" role="columnheader" aria-sort="none" tabindex="0" title="${t('ui.click_to_sort_by_status', 'Click to sort by status & uptime')}" data-i18n-title="ui.click_to_sort_by_status">
                    <span data-i18n="mgmt.tbl_uptime">Status &amp; uptime</span><span class="docker-sort-indicator" aria-hidden="true"></span>
                  </th>
                  <th class="cw-th-open"><span class="sr-only">${t('apps.open', 'Open')}</span></th>
                  <th class="cwm-x-3" data-i18n="mgmt.tbl_actions">${t('mgmt.tbl_actions', 'Actions')}</th>
                </tr>
              </thead>
              <tbody id="cw-docker-containers-tbody">
                <tr><td class="cwm-muted-center" colspan="8">${t('cw.scanning', 'Looking for containers…')}</td></tr>
              </tbody>
            </table>
          </div>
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
              <button class="btn-bulk-action btn-bulk-cancel" data-bulk="cancel" title="${t('ui.deselect_all', 'Deselect all')}" data-i18n-title="ui.deselect_all">✕</button>
            </div>
          </div>
          ${appsFamilyHtml()}
          ${appsDockerNetsHtml()}
          <div class="cwm-x-4" id="cw-docker-catalog-wrap" style="display: none;">
            <!-- Get apps: search first and full width, the categories on one row (SET-25) -->
            <div class="cw-catalog-head">
              <input type="search" id="cw-catalog-search-input" placeholder="${t('apps.search', 'Search apps')}" aria-label="${t('apps.search', 'Search apps')}" data-i18n-aria-label="apps.search" class="tz-text-input cw-catalog-search">
              <div class="cw-catalog-filter-pills cw-catalog-one-row">
                <button class="btn-pill-toggle cw-cat-btn active" data-cat="all">${t('cw.cat_all', 'All')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="media">${t('cw.cat_media', 'Media')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="productivity">${t('cw.cat_productivity', 'Productivity')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="utilities">${t('cw.cat_utilities', 'Utilities')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="security">${t('cw.cat_security', 'Security')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="smart_home">${t('cw.cat_smart_home', 'Smart home')}</button>
                <button class="btn-pill-toggle cw-cat-btn" data-cat="downloaders">${t('cw.cat_downloaders', 'Downloaders')}</button>
              </div>
              <button type="button" class="btn-pill-toggle cw-own-app" id="btn-cw-own-app">${t('own.title', 'Add your own app')}</button>
            </div>
            <div id="cw-catalog-bundles-strip" class="kb-bundles-strip" hidden></div>
            <div class="cwm-x-5" id="cw-catalog-grid" style="display: grid;">
              <div class="cwm-muted-center-2">${t('cw.loading_catalog', 'Loading the app catalog…')}</div>
            </div>
          </div>
        </div>
        <!-- The horizontal scrollbar sits on the window's bottom edge, outside the scrolling
             area, as the vertical one sits on its right edge -->
        <div class="docker-table-sticky-scroll cw-window-hscroll" id="cw-docker-table-sticky-scroll" style="display:none;" aria-label="${t('ui.horizontal_scrollbar_bottom', 'Horizontal scrollbar (bottom)')}" data-i18n-aria-label="ui.horizontal_scrollbar_bottom" title="${t('ui.scroll_table_horizontally', 'Scroll table horizontally')}" data-i18n-title="ui.scroll_table_horizontally">
          <div class="docker-table-sticky-scroll-inner" id="cw-docker-table-sticky-scroll-inner"></div>
        </div>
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
        t('cw.update_all_msg', 'This pulls the latest images and updates every container that has an update.'),
        async () => {
          btnUpdateAll.disabled = true;
          showToast(t('toast.batch_container_update_initiated', 'Batch container update initiated…'), 'info');
          try {
            const done = await api.post('/api/docker/updates/apply-all');
            showToast(...updateAllSaid(done)); // what was updated and what was not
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
    '#containers-manager-window :is(.cw-action-btns-wrap, .cw-docker-filter-pills, .cw-catalog-one-row)'
  ))
    watchSideScroll(row);
  document.getElementById('cw-details-toggle')?.addEventListener('change', (e) => {
    const on = /** @type {HTMLInputElement} */ (e.target).checked;
    saveAppsDetails(on);
    applyAppsDetails(on);
  });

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

  const btnCatalog = document.getElementById('btn-cw-catalog');
  if (btnCatalog) {
    btnCatalog.onclick = () => {
      const tableWrap = containersWindow ? containersWindow.querySelector('.cw-docker-table-wrap') : null;
      const catalogWrap = document.getElementById('cw-docker-catalog-wrap');
      const searchWrap = containersWindow ? containersWindow.querySelector('.cw-docker-search-wrap') : null;
      const filterPills = containersWindow ? containersWindow.querySelector('.cw-docker-filter-pills') : null;

      _cwInCatalogView = !_cwInCatalogView;
      document.getElementById('apps-docker-nets')?.toggleAttribute('hidden', _cwInCatalogView); // installed apps only
      document.getElementById('apps-family')?.toggleAttribute('hidden', _cwInCatalogView);
      const hBar = document.getElementById('cw-docker-table-sticky-scroll');
      if (_cwInCatalogView) {
        if (tableWrap) tableWrap.style.display = 'none';
        if (hBar) hBar.style.display = 'none'; // the catalog doesn't scroll sideways
        if (catalogWrap) catalogWrap.style.display = 'flex';
        if (searchWrap) searchWrap.style.display = 'none';
        if (filterPills) filterPills.style.display = 'none';
        btnCatalog.innerHTML = `<span aria-hidden="true">🐳</span> <span>${t('apps.installed', 'Installed apps')}</span>`;
        if (_cwCatalogApps.length === 0) {
          loadCwCatalogData();
        } else {
          renderCwCatalogGrid();
        }
      } else {
        if (tableWrap) tableWrap.style.display = 'block';
        tableWrap?._syncScrollbarsController?.update(); // the bottom bar back, if the table is wide
        if (catalogWrap) catalogWrap.style.display = 'none';
        if (searchWrap) searchWrap.style.display = 'block';
        if (filterPills) filterPills.style.display = 'flex';
        btnCatalog.innerHTML = `<span aria-hidden="true">📦</span> <span>${t('apps.get_apps', 'Get apps')}</span>`;
      }
    };
  }

  // Catalog Category Filter Buttons
  const catBtns = containersWindow.querySelectorAll('.cw-cat-btn');
  catBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      catBtns.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      _cwCatalogCategory = btn.dataset.cat || 'all';
      renderCwCatalogGrid();
    });
  });

  // Catalog Search Input
  // Add your own app from a Compose file (Apps decision 3, with the safe apply of 4b)
  document.getElementById('btn-cw-own-app')?.addEventListener('click', () => {
    import('./add-own-app.js').then((m) => m.openAddOwnApp({ done: () => loadContainersData() })).catch(() => {});
  });
  const catSearchInput = document.getElementById('cw-catalog-search-input');
  if (catSearchInput) {
    catSearchInput.addEventListener('input', (e) => {
      _cwCatalogSearch = (/** @type {HTMLInputElement} */ (e.target).value || '').trim().toLowerCase();
      renderCwCatalogGrid();
    });
  }

  // Filter Buttons
  const filterBtns = containersWindow.querySelectorAll('.cw-filter-btn');
  filterBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      filterBtns.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      _cwFilter = btn.dataset.filter || 'all';
      // a selection belongs to the list it was made in: with another filter the ticked rows are
      // not on screen, and the bar still acted on them (SET-07)
      clearSelectedContainers();
      renderContainersWindowTable();
      updateCwBulkBar();
    });
  });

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
      const col = th.dataset.sortCol;
      if (!col) return;
      if (_cwSortCol === col) {
        _cwSortDir = _cwSortDir === 'asc' ? 'desc' : 'asc';
      } else {
        _cwSortCol = col;
        _cwSortDir = 'asc';
      }
      sortHeaders.forEach((h) => {
        h.setAttribute('aria-sort', h === th ? (_cwSortDir === 'asc' ? 'ascending' : 'descending') : 'none');
        const ind = h.querySelector('.docker-sort-indicator');
        if (ind) ind.textContent = h === th ? (_cwSortDir === 'asc' ? ' ▲' : ' ▼') : '';
      });
      renderContainersWindowTable();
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
    _cwContainersList = stats.docker;
    renderAppsSummary(); // the sentence above the list follows the same live data (it stayed as it was)
    renderContainersWindowTable(_cwContainersList);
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
}

export function openContainersManager(opts = {}) {
  if (!containersWindow) {
    containersWindow = document.getElementById('containers-manager-window');
  }
  if (!containersWindow) return;
  const wantCatalog = opts && opts.view === 'catalog';
  const wantInstalled = opts && (opts.view === 'installed' || opts.view === 'family');
  if ((wantCatalog && !_cwInCatalogView) || (wantInstalled && _cwInCatalogView)) {
    document.getElementById('btn-cw-catalog')?.click();
  }

  if (window.DockManager) {
    if (!window.DockManager.windows['containers']) {
      window.DockManager.register('containers', containersWindow, '#i-chip', t('dock.containers', 'Containers'));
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
  if (opts && opts.view === 'family') openFamily(containersWindow, opts.part); // from People's link rows (SET-19)
  if (opts && opts.view === 'catalog' && opts.search) presetCwCatalogSearch(opts.search); // the HTTPS guide (SET-25)
}

/** Opens the catalog with this search typed in (the HTTPS guide asks for "reverse proxy"). */
export function presetCwCatalogSearch(query) {
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('cw-catalog-search-input'));
  if (!input) return false;
  input.value = String(query || '');
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
}

/** The sentence above the list: what is true of the apps and of the list itself (SET-14). It was
 *  the fixed text "Docker Socket Active • Live Sync", whatever Docker did. */
export function renderAppsSummary(failed = '') {
  const chip = document.getElementById('cw-status-chip');
  const said = document.getElementById('cw-stat-daemon');
  if (!chip || !said) return;
  const list = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  const { look, text } = appsSummary(list, _cwDockerState, failed);
  chip.className = `cw-docker-status-chip is-${look}`;
  said.textContent = text;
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
    renderContainersWindowTable(_cwContainersList);
    renderAppsSummary();
  } catch (err) {
    renderAppsSummary(err.message || String(err));
    if (!isBackground || _cwContainersList.length === 0) {
      showToast(
        t('toast.failed_to_load_containers', 'Failed to load containers: {error}', { error: err.message }),
        'error'
      );
      const tbody = document.getElementById('cw-docker-containers-tbody');
      if (tbody && _cwContainersList.length === 0) {
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center; color:var(--crit, #ef4444); padding:24px;">${escapeHtml(t('toast.failed_to_load_containers', 'Failed to load containers: {error}', { error: err.message }))}</td></tr>`;
      }
    } else {
      console.warn('Silent cw background refresh error:', err);
    }
  }
}

export async function loadCwCatalogData() {
  const grid = document.getElementById('cw-catalog-grid');
  if (!grid) return;
  const bundlesEl = document.getElementById('cw-catalog-bundles-strip');
  if (bundlesEl) {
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
    renderCwCatalogGrid();
    import('./catalog-community.js') // the community catalog's switch, off by default (C11)
      .then((m) => m.renderCommunitySwitch(() => loadCwCatalogData()))
      .catch(() => {});
  } catch (err) {
    if (grid) {
      grid.innerHTML = `<div style="text-align: center; color: var(--err, var(--lt-t-ef4444ff, #ef4444)); padding: 24px; grid-column: 1 / -1;">${escapeHtml(t('toast.failed_to_load_catalog', 'Failed to load catalog: {error}', { error: err.message }))}</div>`;
    }
  }
}

export function renderCwCatalogGrid() {
  const grid = document.getElementById('cw-catalog-grid');
  if (!grid) return;
  const bundlesEl = document.getElementById('cw-catalog-bundles-strip');
  if (bundlesEl && bundlesEl.dataset.hasBundles === '1') {
    bundlesEl.hidden = Boolean(_cwCatalogSearch.trim() || _cwCatalogCategory !== 'all');
  }
  const pills = document.querySelector('.cw-catalog-filter-pills');
  if (pills) {
    if (_cwCatalogCategory !== 'all' && !_cwCatalogApps.some((a) => (a.category || 'other') === _cwCatalogCategory))
      _cwCatalogCategory = 'all';
    pills.innerHTML = catalogChipsHtml(_cwCatalogApps, _cwCatalogCategory, 'cw-cat-btn');
    bindCatalogChips(pills, '.cw-cat-btn', (cat) => {
      _cwCatalogCategory = cat;
      renderCwCatalogGrid();
    });
  }

  const filtered = filterCatalog(_cwCatalogApps, _cwCatalogCategory, _cwCatalogSearch);
  if (filtered.length === 0) {
    grid.innerHTML = emptyStateHtml({
      title: t('catalog.none_match', 'No apps match'),
      body: t('catalog.none_match_desc', 'Try another word, or show every category.'),
      action: { id: 'cw-catalog-clear-filters', label: t('catalog.show_all', 'Show all apps') },
    });
    grid.querySelector('#cw-catalog-clear-filters')?.addEventListener('click', () => {
      _cwCatalogSearch = '';
      _cwCatalogCategory = 'all';
      const input = /** @type {HTMLInputElement} */ (document.getElementById('cw-catalog-search-input'));
      if (input) input.value = '';
      renderCwCatalogGrid();
    });
    return;
  }
  grid.innerHTML = filtered
    .map((app) => {
      const box = installedContainer(app, _cwContainersList);
      return catalogCardHtml(app, { installed: Boolean(box), openUrl: appPageUrl(box) });
    })
    .join('');

  grid.querySelectorAll('.btn-deploy-app').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const m = await import('./management.js');
      if (typeof m.openAppDeployModal === 'function') {
        m.openAppDeployModal(btn.dataset.appid);
      }
    });
  });
  // E7: an app added from a link can leave the catalog again; an installed copy keeps running
  grid.querySelectorAll('.catalog-remove-link').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const id = /** @type {HTMLElement} */ (btn).dataset.appid || '';
      try {
        await api.delete(`/api/docker/catalog/sideload/${encodeURIComponent(id)}`);
        _cwCatalogApps = _cwCatalogApps.filter((a) => a.id !== id);
        renderCwCatalogGrid();
        showToast(t('catalog.removed_link', 'Taken out of the catalog. An installed copy keeps running.'), 'success');
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), 'error');
      }
    });
  });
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
    if (pillBtn) pillBtn.style.display = 'inline-flex';
    if (pillCount) pillCount.textContent = count;
    if (updateAllBtn) updateAllBtn.style.display = 'inline-flex';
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

  // Kiboto's own containers are not household apps: only with the Docker details (SET-25)
  const shownList = appsDetailsOn() ? _cwContainersList : _cwContainersList.filter((c) => !c.kiboto_own);
  const totalCount = shownList.length;
  const runningCount = _cwContainersList.filter((c) => c.state === 'running').length;
  const stoppedCount = _cwContainersList.filter((c) => c.state !== 'running').length;
  const composeCount = _cwContainersList.filter((c) => c.managed_by === 'compose' || Boolean(c.stack)).length;
  const standaloneCount = _cwContainersList.filter((c) => c.managed_by !== 'compose' && !c.stack).length;
  const updatesCount = _cwContainersList.filter((c) => {
    const info = _cwUpdatesCache?.containers?.[c.name] || _cwUpdatesCache?.containers?.[c.id];
    return Boolean(info?.has_update);
  }).length;

  const cAll = document.getElementById('cw-count-all');
  if (cAll) cAll.textContent = String(totalCount);
  const cRun = document.getElementById('cw-count-running');
  if (cRun) cRun.textContent = String(runningCount);
  const cStop = document.getElementById('cw-count-stopped');
  if (cStop) cStop.textContent = String(stoppedCount);
  const cUpd = document.getElementById('cw-count-updates');
  if (cUpd) cUpd.textContent = String(updatesCount);
  const pAll = document.getElementById('cw-pill-all');
  if (pAll) pAll.textContent = String(totalCount);
  const pRun = document.getElementById('cw-pill-running');
  if (pRun) pRun.textContent = String(runningCount);
  const pStop = document.getElementById('cw-pill-stopped');
  if (pStop) pStop.textContent = String(stoppedCount);
  const pComp = document.getElementById('cw-pill-compose');
  if (pComp) pComp.textContent = String(composeCount);
  const pStand = document.getElementById('cw-pill-standalone');
  if (pStand) pStand.textContent = String(standaloneCount);

  updateCwUpdatesUI(updatesCount);

  if (totalCount === 0) {
    // why the list is empty is said above it (no Docker, Docker not answering, or no apps yet)
    const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
    if (cwStickyScroll) cwStickyScroll.style.display = 'none';
    const dockerOk = !_cwDockerState || (_cwDockerState.available !== false && _cwDockerState.answering !== false);
    if (!dockerOk) {
      tbody.innerHTML = `<tr><td class="cwm-muted-center" colspan="8">${escapeHtml(appsSummary(_cwContainersList, _cwDockerState).text)}</td></tr>`;
      return;
    }
    tbody.innerHTML = `<tr><td colspan="8">${emptyStateHtml(/** @type {any} */ ({ title: t('apps.empty_title', 'No apps yet.'), body: t('apps.empty_body', 'Choose one to install.'), action: { id: 'cw-empty-get-apps', label: t('apps.get_apps', 'Get apps') } }))}</td></tr>`;
    tbody
      .querySelector('#cw-empty-get-apps')
      ?.addEventListener('click', () => document.getElementById('btn-cw-catalog')?.click());
    return;
  }

  // Filter list
  let filtered = shownList.filter((c) => {
    if (_cwFilter === 'running' && c.state !== 'running') return false;
    if (_cwFilter === 'stopped' && c.state === 'running') return false;
    if (_cwFilter === 'updates') {
      const updateInfo = _cwUpdatesCache?.containers?.[c.name] || _cwUpdatesCache?.containers?.[c.id];
      if (!updateInfo?.has_update) return false;
    }
    if (_cwFilter === 'compose' && c.managed_by !== 'compose' && !c.stack) return false;
    if (_cwFilter === 'standalone' && (c.managed_by === 'compose' || Boolean(c.stack))) return false;

    if (_cwSearchQuery) {
      const q = _cwSearchQuery;
      const matchName = (c.name || '').toLowerCase().includes(q);
      const matchImage = (c.image || '').toLowerCase().includes(q);
      const matchStack = (c.stack || '').toLowerCase().includes(q);
      const matchService = (c.service || '').toLowerCase().includes(q);
      const matchPort = (c.ports || []).some(
        (p) => String(p.public_port).includes(q) || String(p.private_port).includes(q)
      );
      if (!matchName && !matchImage && !matchStack && !matchService && !matchPort) {
        return false;
      }
    }
    return true;
  });

  // Sort list if sort column active
  if (_cwSortCol) {
    filtered.sort((a, b) => {
      let va = '';
      let vb = '';
      if (_cwSortCol === 'name') {
        va = (a.name || '').toLowerCase();
        vb = (b.name || '').toLowerCase();
      } else if (_cwSortCol === 'stack') {
        va = (a.stack || (a.managed_by === 'unraid' ? 'Unraid' : 'Standalone')).toLowerCase();
        vb = (b.stack || (b.managed_by === 'unraid' ? 'Unraid' : 'Standalone')).toLowerCase();
      } else if (_cwSortCol === 'hardware') {
        va = (a.hardware_badges || []).map((b) => b.label).join(' ');
        vb = (b.hardware_badges || []).map((b) => b.label).join(' ');
      } else if (_cwSortCol === 'cpu') {
        va = a.cpu_pct || 0;
        vb = b.cpu_pct || 0;
      } else if (_cwSortCol === 'ports') {
        va = a.primary_port || 0;
        vb = b.primary_port || 0;
      } else if (_cwSortCol === 'status') {
        va = (a.state || '').toLowerCase();
        vb = (b.state || '').toLowerCase();
      }
      if (va < vb) return _cwSortDir === 'asc' ? -1 : 1;
      if (va > vb) return _cwSortDir === 'asc' ? 1 : -1;
      if (_cwSortCol === 'name') {
        const sa = (a.stack || '').toLowerCase();
        const sb = (b.stack || '').toLowerCase();
        if (sa < sb) return -1;
        if (sa > sb) return 1;
      } else if (_cwSortCol === 'stack') {
        const na = (a.name || '').toLowerCase();
        const nb = (b.name || '').toLowerCase();
        if (na < nb) return -1;
        if (na > nb) return 1;
      }
      return 0;
    });
  }

  // a stack's containers sit together (SET-25); without the Docker details they are one app (Apps decision 2)
  if (!_cwSortCol) filtered.sort(byStackThenName);
  if (!appsDetailsOn()) filtered = mergeApps(filtered);

  if (filtered.length === 0) {
    _cwFilteredList = [];
    tbody.innerHTML = `<tr><td class="cwm-muted-center" colspan="8">${t('mgmt.docker_no_matching', 'No containers match your search or filter.')}</td></tr>`;
    const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
    if (cwStickyScroll) cwStickyScroll.style.display = 'none';
    return;
  }

  const currentHost =
    typeof window !== 'undefined' && window.location.hostname ? window.location.hostname : 'localhost';

  // Clear the "no containers" placeholder row, but never the virtual spacer rows:
  // wiping those collapses the table and throws the scroll position to the top.
  const firstRow = tbody.firstElementChild;
  if (firstRow && !firstRow.classList.contains('cw-virtual-spacer') && firstRow.querySelector('td[colspan]')) {
    tbody.innerHTML = '';
  }

  bindCwTableEvents(tbody);

  renderCwRows(tbody, filtered, currentHost);

  updateCwBulkBar();

  const cwWrap = document.querySelector('.cw-docker-table-wrap');
  const cwStickyScroll = document.getElementById('cw-docker-table-sticky-scroll');
  if (cwWrap) {
    // One horizontal scrollbar, kept at the bottom edge of the window
    initSynchronizedTableScrollbars(cwWrap, null, cwStickyScroll);
  }
}

// ---- Large inventories: render only rows near the viewport ----
// Below CW_VIRTUALIZE_MIN_ROWS the table renders every row as before. Above it,
// spacer rows stand in for off-screen rows so the DOM stays small and the
// scrollbar keeps its size. Selection lives in docker-table.js, not in the DOM,
// so it survives rows scrolling out.
export const CW_VIRTUALIZE_MIN_ROWS = 60;
const CW_VIRTUAL_OVERSCAN = 8;
const CW_DEFAULT_ROW_PX = 52;
let _cwFilteredList = [];
let _cwRowHeight = 0;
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

function cwVirtualRange(total, tbody) {
  const rowH = _cwRowHeight || CW_DEFAULT_ROW_PX;
  const scroller = cwScrollParent(tbody);
  const viewTop = scroller ? scroller.getBoundingClientRect().top : 0;
  const viewport = (scroller && scroller.clientHeight) || window.innerHeight || 800;
  const offset = Math.max(0, viewTop - tbody.getBoundingClientRect().top);
  const start = Math.max(0, Math.floor(offset / rowH) - CW_VIRTUAL_OVERSCAN);
  const end = Math.min(total, start + Math.ceil(viewport / rowH) + CW_VIRTUAL_OVERSCAN * 2);
  return { start, end, rowH };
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
  th.setAttribute('colspan', '8');
  th.setAttribute('scope', 'colgroup');
  tr.append(th);
  updateCwStackHead(tr, item);
  return tr;
}

function createCwSpacerRow(item) {
  const tr = document.createElement('tr');
  tr.className = 'cw-virtual-spacer';
  tr.setAttribute('aria-hidden', 'true');
  tr.innerHTML = '<td class="cwm-box-2" colspan="8"></td>';
  updateCwSpacerRow(tr, item);
  return tr;
}

function updateCwSpacerRow(tr, item) {
  const td = tr.firstElementChild;
  if (td) td.style.height = `${item.height}px`;
  tr.style.display = item.height > 0 ? '' : 'none';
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
    if (!tbody || _cwFilteredList.length < CW_VIRTUALIZE_MIN_ROWS) return;
    const { start, end } = cwVirtualRange(_cwFilteredList.length, tbody);
    if (`${start}:${end}:${_cwFilteredList.length}` === _cwLastWindow) return;
    const currentHost = window.location.hostname || 'localhost';
    renderCwRows(tbody, _cwFilteredList, currentHost);
  });
}

function renderCwRows(tbody, filtered, currentHost) {
  _cwFilteredList = filtered;
  let items = filtered;
  if (filtered.length >= CW_VIRTUALIZE_MIN_ROWS) {
    ensureCwVirtualScroll(tbody);
    const { start, end, rowH } = cwVirtualRange(filtered.length, tbody);
    _cwLastWindow = `${start}:${end}:${filtered.length}`;
    items = [
      { __spacer: 'top', height: start * rowH },
      ...filtered.slice(start, end),
      { __spacer: 'bottom', height: (filtered.length - end) * rowH },
    ];
  } else {
    _cwLastWindow = '';
    // with the Docker details, each stack is named in a header row above its containers
    if (!_cwSortCol && appsDetailsOn()) items = withStackHeads(filtered);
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

  // Spacer maths uses the real row-to-row distance: it includes the gap between
  // the card rows on phones (flex layout), which a row's own height does not.
  const rows = tbody.querySelectorAll('tr:not(.cw-virtual-spacer):not(.cw-stack-head)');
  if (rows.length > 1) {
    const first = rows[0].getBoundingClientRect().top;
    const last = rows[rows.length - 1].getBoundingClientRect().top;
    const stride = (last - first) / (rows.length - 1);
    if (stride > 0) _cwRowHeight = stride;
  } else if (rows.length === 1 && rows[0].offsetHeight > 0) {
    _cwRowHeight = rows[0].offsetHeight;
  }
  // The real scroller may only overflow once spacers exist; re-attach if so.
  if (filtered.length >= CW_VIRTUALIZE_MIN_ROWS) ensureCwVirtualScroll(tbody);
}

export function getCwFilteredContainerIds() {
  return partIds(_cwFilteredList);
}

/** What the update check says for a row; an app row has an update when any part has one. */
function cwUpdateInfo(c) {
  if (isAppRow(c)) return appUpdateInfo(c, _cwUpdatesCache);
  return _cwUpdatesCache?.containers?.[c.name] || _cwUpdatesCache?.containers?.[c.id];
}

/** The menu and buttons of an app row act on the whole app (Apps decision 2). */
function onAppRowAct(app, act) {
  const reload = () => loadContainersData();
  const hasUpdate = Boolean(cwUpdateInfo(app)?.has_update);
  if (act === 'stack' || act === 'edit') return openStackModal(app.stack);
  if (act === 'update-single') return askAppUpdate(app, reload);
  if (act === 'delete') return runAppAction(app, 'remove', { reload });
  if (['start', 'stop', 'restart', 'unpause', 'backup'].includes(act)) return runAppAction(app, act, { reload });
  // Kiboto OS: an app that needs an admin's password never updates by itself
  const needsPassword = appNeedsPassword(app, _cwUpdatesCache);
  const run = (action) => {
    if (action === 'update') return askAppUpdate(app, reload);
    if (action === 'go-back') return askGoBack(app, reload);
    return runAppAction(app, action, { reload, needsPassword });
  };
  const openPart = (part) => openContainerInspector(part.id, part.name, 'overview');
  // E3: whether the last update can be undone; E2: what the app does with new versions
  const extra = {
    wayBack: Boolean(_cwWayBack[app.stack]),
    choice: appUpdateChoice(app, _cwUpdatesCache),
    needsPassword,
  };
  return showBottomSheet(
    /** @type {any} */ ({ title: app.name, items: appMenu(app, hasUpdate, run, openPart, extra) })
  );
}

function createCwContainerRow(c, currentHost) {
  const tr = createSharedContainerRow(c, currentHost, cwUpdateInfo(c));
  tr.classList.toggle('cw-app-row', isAppRow(c));
  return tr;
}

function updateCwContainerRow(tr, c, currentHost) {
  return updateSharedContainerRow(tr, c, currentHost, cwUpdateInfo(c));
}

function bindCwTableEvents(tbody) {
  if (tbody._cwTableEventsBound) return;
  tbody._cwTableEventsBound = true;

  tbody.addEventListener('change', (e) => {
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

  tbody.addEventListener('click', async (e) => {
    const stackPill = e.target.closest('.clickable-stack-pill, .open-stack-btn');
    if (stackPill) {
      e.stopPropagation();
      const stackName = stackPill.dataset.stack;
      if (stackName) {
        openStackModal(stackName);
        return;
      }
    }

    const actBtn = e.target.closest('.btn-container-act');
    if (actBtn) {
      e.stopPropagation();
      const cid = actBtn.dataset.id;
      const cname = actBtn.dataset.name;
      const act = actBtn.dataset.action;
      const appRow = String(cid || '').startsWith('app:') ? _cwFilteredList.find((x) => x.id === cid) : null;
      if (appRow) {
        onAppRowAct(appRow, act);
        return;
      }

      if (act === 'stack') {
        const stackName = actBtn.dataset.stack;
        if (stackName) openStackModal(stackName);
        return;
      }

      if (!cid || !act) return;

      if (act === 'more-sheet') {
        const c = _cwContainersList.find((item) => item.id === cid || item.name === cname);
        if (!c) return;
        const updateInfo = _cwUpdatesCache?.containers?.[c.name] || _cwUpdatesCache?.containers?.[c.id];
        const hasUpdate = Boolean(updateInfo?.has_update);

        if (!appsDetailsOn()) {
          showBottomSheet(/** @type {any} */ ({ title: cname, items: householdMenu(c, actBtn, hasUpdate) }));
          return;
        }
        /** @type {Array<{ onClick?: () => unknown } & Record<string, unknown>>} */
        const items = [
          ...runItems(c, actBtn), // a phone's card shows one button; the rest is here
          {
            icon: '🔍',
            label: t('docker.inspect', 'Details'),
            onClick: () => openContainerInspector(cid, cname, 'overview'),
          },
          {
            icon: '📋',
            label: t('docker.logs', 'Show the log'),
            onClick: () => openContainerInspector(cid, cname, 'logs'),
          },
          {
            icon: '📟',
            label: t('docker.terminal', 'Terminal'),
            onClick: () => openContainerInspector(cid, cname, 'terminal'),
          },
          {
            icon: '✏️',
            label: t('docker.edit', 'Edit configuration'),
            onClick: () => openContainerInspector(cid, cname, 'edit'),
          },
        ];

        if (c.stack) {
          items.push({
            icon: '📁',
            label: t('cw.manage_stack', 'Manage stack: {name}', { name: c.stack }),
            onClick: () => openStackModal(c.stack),
          });
        }

        if (hasUpdate) {
          items.push({
            icon: '⬆️',
            label: t('cw.update_latest', 'Update to the latest image'),
            onClick: () => {
              actBtn.parentElement.querySelector('[data-action="update-single"]')?.click();
            },
          });
        }

        items.push({
          icon: '💾',
          label: t('cw.backup', 'Back up app data and settings'),
          onClick: () => {
            actBtn.parentElement.querySelector('[data-action="backup"]')?.click();
          },
        });

        items.push({
          icon: '🗑️',
          label: t('cw.delete', 'Delete “{name}”', { name: cname }),
          destructive: true,
          onClick: () => openContainerDeleteModal(cid, cname, c.image),
        });

        showBottomSheet({
          title: cname,
          subtitle: `${t('cw.state', 'State: {state}', { state: (c.state || '').toUpperCase() })} • ${c.image || t('cw.container', 'Docker container')}`,
          items,
        });
        return;
      }

      if (act === 'inspect') {
        openContainerInspector(cid, cname);
        return;
      }

      if (act === 'edit') {
        openContainerInspector(cid, cname, 'edit');
        return;
      }

      if (act === 'update-single') {
        showConfirmToast(
          t('cw.update_one_title', 'Update “{name}”?', { name: cname }),
          `${escapeHtml(t('cw.update_one_msg', 'This pulls the latest image and updates {name} to its newest release.', { name: cname })).replace(escapeHtml(cname), () => `<strong>${escapeHtml(cname)}</strong>`)}<br><br><span style="font-size:var(--kb-fs-xs); color:var(--muted);">${escapeHtml(t('cw.update_keeps', 'Volumes, folders and environment settings stay as they are.'))}</span>`,
          async () => {
            actBtn.disabled = true;
            const originalContent = actBtn.innerHTML;
            actBtn.innerHTML = '⏳';
            showToast(
              t('toast.updating_to_latest_image', 'Updating "{cname}" to latest image…', { cname: cname }),
              'info'
            );
            try {
              // Kiboto OS: a container with full control of the machine asks for an admin's password
              await withElevationPassword((extra) => updateImageAsking(cid, cname, extra));
              showToast(
                t(
                  'toast.container_updated_and_restarted_successfully',
                  'Container "{cname}" updated and restarted successfully!',
                  { cname: cname }
                ),
                'success'
              );
              markCwContainerUpdated(cname, cid);
              await Promise.all([refreshCwUpdatesStatus(), loadContainersData()]);
              renderContainersWindowTable(_cwContainersList);
            } catch (err) {
              // a password dialog closed with Cancel: nothing changed, nothing to say
              if (/** @type {any} */ (err)?.body?.error !== 'cancelled') {
                showToast(t('toast.update_failed', 'Update failed: {error}', { error: err.message }), 'error');
              }
              actBtn.disabled = false;
              actBtn.innerHTML = originalContent;
            }
          },
          null,
          {
            okText: `⬆️ ${t('cw.update_now', 'Update now')}`,
            cancelText: t('common.cancel', 'Cancel'),
            isUpdate: true,
            allowHtml: true,
          }
        );
        return;
      }

      if (act === 'backup') {
        actBtn.disabled = true;
        const originalContent = actBtn.innerHTML;
        actBtn.innerHTML = '⏳';
        showToast(t('toast.creating_backup_for_2', 'Creating backup for {cname}…', { cname: cname }), 'info');
        try {
          const res = await api.post(`/api/docker/containers/${encodeURIComponent(cid)}/backup`);
          // the server names the file `filename` and its size `size_human`: every message said "archive.tar.gz" (SET-14)
          const archiveName = res?.backup?.filename || res?.backup?.archive_file || 'archive.tar.gz';
          const sizeStr = res?.backup?.size_human || res?.backup?.archive_size_formatted || '';
          showToast(
            t('toast.app_backed_up', 'App "{name}" backed up ({archive}).', {
              name: cname,
              archive: sizeStr ? `${archiveName}, ${sizeStr}` : archiveName,
            }),
            'success'
          );
        } catch (err) {
          showToast(t('toast.backup_failed', 'Backup failed: {error}', { error: err.message }), 'error');
        } finally {
          actBtn.disabled = false;
          actBtn.innerHTML = originalContent;
        }
        return;
      }

      if (act === 'delete') {
        openContainerDeleteModal(cid, cname, actBtn.dataset.image || '', () => {
          loadContainersData();
        });
        return;
      }

      actBtn.disabled = true;
      actBtn.style.opacity = '0.5';
      showToast(actionSaid(act, 'doing', cname), 'info');

      try {
        await api.post(`/api/docker/containers/${encodeURIComponent(cid)}/action`, { action: act });
        showToast(actionSaid(act, 'done', cname), 'success');
        await loadContainersData();
      } catch (err) {
        showToast(actionSaid(act, 'failed', cname, err.message), 'error');
        actBtn.disabled = false;
        actBtn.style.opacity = '1';
      }
      return;
    }

    const nameLink = e.target.closest('.btn-docker-name-link');
    if (nameLink) {
      e.stopPropagation();
      const cid = nameLink.dataset.id;
      const cname = nameLink.dataset.name;
      const appRow = String(cid || '').startsWith('app:') ? _cwFilteredList.find((x) => x.id === cid) : null;
      if (appRow) onAppRowAct(appRow, 'more-sheet');
      else if (cid) openContainerInspector(cid, cname);
    }
  });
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
    const totalVisible = _cwContainersList.length;
    if (count === 0) {
      selectAll.checked = false;
      selectAll.indeterminate = false;
    } else if (count >= totalVisible && totalVisible > 0) {
      selectAll.checked = true;
      selectAll.indeterminate = false;
    } else {
      selectAll.checked = false;
      selectAll.indeterminate = true;
    }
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
  const box = /** @type {HTMLInputElement | null} */ (root.getElementById('cw-details-toggle'));
  if (box) box.checked = Boolean(on);
}

/** What starts and stops an app, as menu items. They press the row's own buttons, so a menu
 *  does what the row does; on a phone the row shows one of them and leaves the rest to its menu.
 *  @returns {Array<{ icon: string, label: string, onClick: () => unknown, destructive?: boolean }>} */
export function runItems(c, actBtn) {
  const press = (action) => () => actBtn.parentElement?.querySelector(`[data-action="${action}"]`)?.click();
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

export function householdMenu(c, actBtn, hasUpdate) {
  const press = (action) => () => actBtn.parentElement?.querySelector(`[data-action="${action}"]`)?.click();
  const items = runItems(c, actBtn);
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
    onClick: () => openContainerDeleteModal(c.id, c.name, c.image),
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
