/**
 * Built-in native Sync app (Wave 3).
 * Unified hub for Cloud Sync (rclone pairs & cloud remotes), Device Sync (Syncthing paired
 * devices & WebDAV access), and side-by-side Conflict Resolution — spindown-safe on overview.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { updateSyncTopbar } from '../sync-topbar.js';
import '../../styles/sync-lazy.css';

await loadTexts('sync');

export const WIN_ID = 'sync-window';
export const DOCK_ID = 'sync';
export const ICON = '#i-sync';

/** @typedef {'overview' | 'cloud' | 'devices' | 'conflicts'} SyncTab */
/** @type {readonly SyncTab[]} */
const TABS = ['overview', 'cloud', 'devices', 'conflicts'];

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('sy.title', 'Sync');

/** @type {any} */
let _overview = null;
/** @type {SyncTab} */
let _activeTab = 'overview';
let _loading = false;
let _errorMsg = '';
let _overviewSeq = 0;
/** @type {Set<string>} */
let _busyIds = new Set();

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

/** @param {string} tab */
function normalizeTab(tab) {
  return /** @type {SyncTab} */ (TABS.includes(/** @type {SyncTab} */ (tab)) ? tab : 'overview');
}

function fullWebdavUrl() {
  const path = String(_overview?.capabilities?.webdav_url || _overview?.devices?.webdav?.proxy_url || '/webdav/');
  if (/^https?:\/\//i.test(path)) return path;
  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : '';
  return `${origin}${path.startsWith('/') ? path : `/${path}`}`;
}

/** @param {string} status */
function pairStatusLabel(status) {
  if (status === 'syncing') return t('sy.status_syncing', 'Syncing');
  if (status === 'paused') return t('sy.status_paused', 'Paused');
  if (status === 'error') return t('sy.status_error', 'Attention needed');
  if (status === 'pending_preview') return t('sy.status_pending', 'Needs preview');
  return t('sy.status_idle', 'Up to date');
}

/** @param {string} status */
function pairStatusClass(status) {
  if (status === 'syncing') return 'sy-badge--active';
  if (status === 'paused') return 'sy-badge--muted';
  if (status === 'error') return 'sy-badge--crit';
  if (status === 'pending_preview') return 'sy-badge--warn';
  return 'sy-badge--ok';
}

/** @param {string} direction */
function directionLabel(direction) {
  if (direction === 'push') return t('sy.dir_push', 'Push to cloud');
  if (direction === 'pull') return t('sy.dir_pull', 'Pull to NAS');
  return t('sy.dir_two_way', 'Two-way');
}

/** @param {string} state */
function deviceStateLabel(state) {
  if (state === 'syncing') return t('sy.dev_syncing', 'Syncing');
  if (state === 'up_to_date') return t('sy.dev_up_to_date', 'Up to date');
  if (state === 'error') return t('sy.dev_error', 'Error');
  return t('sy.dev_offline', 'Offline');
}

/** @param {string} state */
function deviceStateClass(state) {
  if (state === 'syncing') return 'sy-badge--active';
  if (state === 'up_to_date') return 'sy-badge--ok';
  if (state === 'error') return 'sy-badge--crit';
  return 'sy-badge--muted';
}

/** @param {number | null | undefined} ts */
function fmtTimestamp(ts) {
  if (!ts) return t('sy.never', 'Never');
  return formatDateTime(Number(ts) * 1000);
}

/** @param {any} pair */
function renderCloudPairCard(pair) {
  const id = String(pair.id || '');
  const isBusy = _busyIds.has(`pair:${id}`);
  const canManage = Boolean(_overview?.capabilities?.can_manage_cloud);
  const runDisabled = isBusy || !canManage || !pair.can_run;
  const runTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : pair.paused
      ? t('sy.tip_resume_first', 'Resume this pair before running a sync.')
      : pair.state !== 'active'
        ? t('sy.tip_preview_first', 'Preview and approve this pair in Settings before running.')
        : pair.running
          ? t('sy.tip_already_running', 'This pair is already syncing.')
          : t('sy.sync_now', 'Sync now');
  const pauseDisabled = isBusy || !canManage;
  const pauseTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : pair.paused
      ? t('sy.resume_pair', 'Resume scheduled sync')
      : t('sy.pause_pair', 'Pause scheduled sync');
  const filters = Array.isArray(pair.ignore_filters) ? pair.ignore_filters : [];
  const schedule = t('sy.schedule_hours', '{n, plural, one {Every # hour} other {Every # hours}}', {
    n: Number(pair.every_hours || 6),
  });

  return html`<article class="sy-card sy-pair-card" data-pair-id="${id}">
    <div class="sy-pair-head">
      <div class="sy-pair-title-wrap">
        <h3 class="sy-card-title">${pair.name}</h3>
        <span class="sy-badge sy-badge--provider">${pair.provider}</span>
        <span class="sy-badge sy-badge--dir">${directionLabel(pair.direction)}</span>
        <span class="sy-badge ${pairStatusClass(pair.status)}">${pairStatusLabel(pair.status)}</span>
      </div>
      <div class="sy-pair-actions">
        <button
          type="button"
          class="sy-btn sy-btn--primary"
          data-sy-run="${id}"
          title="${runTip}"
          ${runDisabled ? raw('disabled') : raw('')}
        >
          ${t('sy.sync_now', 'Sync now')}
        </button>
        <button
          type="button"
          class="sy-btn"
          data-sy-pause="${id}"
          data-sy-paused="${pair.paused ? '1' : '0'}"
          title="${pauseTip}"
          ${pauseDisabled ? raw('disabled') : raw('')}
        >
          ${pair.paused ? t('sy.resume', 'Resume') : t('sy.pause', 'Pause')}
        </button>
      </div>
    </div>
    <p class="sy-path-line">
      <code class="sy-code">${pair.local_path}</code>
      <span class="sy-arrow" aria-hidden="true">⇄</span>
      <code class="sy-code">${pair.remote_path}</code>
    </p>
    <div class="sy-meta-row">
      <span>${schedule}</span>
      <span aria-hidden="true">·</span>
      <span>${t('sy.last_sync', 'Last sync: {when}', { when: fmtTimestamp(pair.last_sync) })}</span>
    </div>
    ${
      filters.length
        ? html`<div class="sy-filters" aria-label="${t('sy.ignore_filters', 'Selective sync ignore filters')}">
            <span class="sy-filter-label">${t('sy.ignoring', 'Ignoring:')}</span>
            ${filters.map((/** @type {string} */ f) => html`<code class="sy-filter-chip">${f}</code>`)}
          </div>`
        : ''
    }
    ${pair.last_result && pair.last_result !== 'ok' ? html`<p class="sy-inline-warn" role="status">${pair.last_result}</p>` : ''}
  </article>`;
}

function renderOverviewTab() {
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const computers = Array.isArray(_overview?.devices?.syncthing?.computers)
    ? _overview.devices.syncthing.computers
    : [];
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];
  const activeCount = Number(_overview?.active_count || 0);
  const canManageCloud = Boolean(_overview?.capabilities?.can_manage_cloud || _overview?.capabilities?.is_admin);

  return html`<div class="sy-section">
    <div class="sy-banner-row">
      <span class="sy-spindown-badge">
        <span class="sy-dot sy-dot--ok" aria-hidden="true"></span>
        ${t('sy.spindown_safe', 'Spindown-safe: reading cached metadata without waking drives')}
      </span>
      <button
        type="button"
        class="sy-btn"
        data-sy-act="refresh"
        title="${t('sy.refresh_tip', 'Refresh sync status')}"
        ${_loading ? raw('disabled') : raw('')}
      >
        ${t('sy.refresh', 'Refresh')}
      </button>
    </div>

    <div class="sy-stat-grid">
      <button type="button" class="sy-stat-card" data-sy-goto="cloud">
        <span class="sy-stat-label">${t('sy.stat_cloud', 'Cloud pairs')}</span>
        <strong class="sy-stat-val">${formatNumber(pairs.length)}</strong>
        <span class="sy-stat-sub">${t('sy.stat_cloud_sub', '{n, plural, one {# configured pair} other {# configured pairs}}', { n: pairs.length })}</span>
      </button>
      <button type="button" class="sy-stat-card" data-sy-goto="devices">
        <span class="sy-stat-label">${t('sy.stat_devices', 'Connected devices')}</span>
        <strong class="sy-stat-val">${formatNumber(computers.length)}</strong>
        <span class="sy-stat-sub">${t('sy.stat_devices_sub', '{n, plural, one {# paired device} other {# paired devices}}', { n: computers.length })}</span>
      </button>
      <button type="button" class="sy-stat-card ${conflicts.length ? 'is-alert' : ''}" data-sy-goto="conflicts">
        <span class="sy-stat-label">${t('sy.stat_conflicts', 'Pending conflicts')}</span>
        <strong class="sy-stat-val">${formatNumber(conflicts.length)}</strong>
        <span class="sy-stat-sub">${t('sy.stat_conflicts_sub', '{n, plural, one {# file needs a choice} other {# files need a choice}}', { n: conflicts.length })}</span>
      </button>
      <div class="sy-stat-card is-static">
        <span class="sy-stat-label">${t('sy.stat_active', 'Active transfers')}</span>
        <strong class="sy-stat-val">${formatNumber(activeCount)}</strong>
        <span class="sy-stat-sub">${activeCount > 0 ? t('sy.stat_active_on', 'Sync in progress') : t('sy.stat_active_idle', 'All quiet')}</span>
      </div>
    </div>

    ${
      conflicts.length
        ? html`<div class="sy-callout sy-callout--warn" role="status">
            <div>
              <strong>${t('sy.conflicts_banner_title', '{n, plural, one {# sync conflict needs attention} other {# sync conflicts need attention}}', { n: conflicts.length })}</strong>
              <p class="sy-muted">${t('sy.conflicts_banner_desc', 'Compare the NAS and remote copies side by side before choosing which version to keep.')}</p>
            </div>
            <button type="button" class="sy-btn sy-btn--primary" data-sy-goto="conflicts">${t('sy.review_conflicts', 'Review conflicts')}</button>
          </div>`
        : ''
    }

    <div class="sy-block-head">
      <h2 class="sy-section-title">${t('sy.quick_controls', 'Quick controls')}</h2>
      ${canManageCloud ? html`<button type="button" class="sy-btn" data-sy-act="add-remote">${t('sy.add_cloud', 'Add cloud remote')}</button>` : ''}
    </div>

    ${
      pairs.length
        ? html`<div class="sy-stack">${pairs.map((/** @type {any} */ p) => renderCloudPairCard(p))}</div>`
        : html`<div class="sy-empty">
            <p class="sy-empty-title">${t('sy.empty_pairs_title', 'No cloud sync pairs yet')}</p>
            <p class="sy-muted">${t('sy.empty_pairs_desc', 'Connect Google Drive, OneDrive, Dropbox, S3, Backblaze B2, or WebDAV to keep folders in sync.')}</p>
            ${canManageCloud ? html`<button type="button" class="sy-btn sy-btn--primary" data-sy-act="add-remote">${t('sy.add_cloud', 'Add cloud remote')}</button>` : ''}
          </div>`
    }
  </div>`;
}

function renderCloudTab() {
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const remotes = Array.isArray(_overview?.configured_remotes) ? _overview.configured_remotes : [];
  const canManageCloud = Boolean(_overview?.capabilities?.can_manage_cloud || _overview?.capabilities?.is_admin);

  return html`<div class="sy-section">
    <div class="sy-block-head">
      <div>
        <h2 class="sy-section-title">${t('sy.cloud_heading', 'Cloud sync pairs')}</h2>
        <p class="sy-muted">${t('sy.cloud_desc', 'Two-way, push, and pull sync powered by rclone across Google Drive, OneDrive, Dropbox, S3/B2, and WebDAV.')}</p>
      </div>
      ${
        canManageCloud
          ? html`<div class="sy-head-btns">
              <button type="button" class="sy-btn sy-btn--primary" data-sy-act="add-remote">${t('sy.add_cloud', 'Add cloud remote')}</button>
              <button type="button" class="sy-btn" data-sy-act="open-cloud-settings">${t('sy.configure_pairs', 'Manage schedules')}</button>
            </div>`
          : ''
      }
    </div>

    ${
      pairs.length
        ? html`<div class="sy-stack">${pairs.map((/** @type {any} */ p) => renderCloudPairCard(p))}</div>`
        : html`<div class="sy-empty">
            <p class="sy-empty-title">${t('sy.empty_pairs_title', 'No cloud sync pairs yet')}</p>
            <p class="sy-muted">${t('sy.empty_pairs_desc', 'Connect Google Drive, OneDrive, Dropbox, S3, Backblaze B2, or WebDAV to keep folders in sync.')}</p>
          </div>`
    }

    <h3 class="sy-sub-heading">${t('sy.connected_remotes', 'Configured cloud accounts')}</h3>
    ${
      remotes.length
        ? html`<ul class="sy-remote-list">
            ${remotes.map(
              (/** @type {any} */ r) => html`<li class="sy-remote-row">
                <div>
                  <strong>${r.name}</strong>
                  <span class="sy-muted">${r.provider}${r.owner ? ` · ${r.owner}` : ''}</span>
                </div>
                <span class="sy-badge ${r.is_mounted ? 'sy-badge--ok' : 'sy-badge--muted'}">
                  ${r.is_mounted ? t('sy.remote_mounted', 'Mounted') : t('sy.remote_ready', 'Ready')}
                </span>
              </li>`
            )}
          </ul>`
        : html`<p class="sy-muted">${t('sy.no_remotes', 'No cloud accounts configured yet.')}</p>`
    }
  </div>`;
}

function renderDevicesTab() {
  const st = _overview?.devices?.syncthing || {};
  const dav = _overview?.devices?.webdav || {};
  const computers = Array.isArray(st.computers) ? st.computers : [];
  const folders = Array.isArray(st.folders) ? st.folders : [];
  const webdavUrl = fullWebdavUrl();

  const stStatus = !st.installed
    ? t('sy.st_not_installed', 'Syncthing not installed')
    : !st.running
      ? t('sy.st_stopped', 'Syncthing stopped')
      : !st.connected
        ? t('sy.st_disconnected', 'Not connected to Kiboto')
        : t('sy.st_connected', 'Connected');
  const stBadge = st.installed && st.running && st.connected ? 'sy-badge--ok' : 'sy-badge--muted';

  return html`<div class="sy-section">
    <div class="sy-card">
      <div class="sy-block-head">
        <div>
          <h2 class="sy-section-title">${t('sy.syncthing_title', 'Laptop & desktop sync (Syncthing)')}</h2>
          <p class="sy-muted">${t('sy.syncthing_desc', 'Keep folders continuously synchronized with macOS, Windows, and Linux computers.')}</p>
        </div>
        <div class="sy-head-btns">
          <span class="sy-badge ${stBadge}">${stStatus}</span>
          <button type="button" class="sy-btn" data-sy-act="open-device-settings">${t('sy.manage_devices', 'Configure Syncthing')}</button>
        </div>
      </div>

      ${st.problem ? html`<p class="sy-inline-warn" role="status">${st.problem}</p>` : ''}

      ${
        st.device_id
          ? html`<div class="sy-copy-row">
              <span class="sy-copy-label">${t('sy.nas_device_id', 'This NAS device ID')}</span>
              <code class="sy-code sy-code--wide">${st.device_id}</code>
              <button type="button" class="sy-btn" data-sy-copy="${st.device_id}">${t('sy.copy', 'Copy')}</button>
            </div>`
          : ''
      }

      <h3 class="sy-sub-heading">${t('sy.paired_devices', 'Paired devices')}</h3>
      ${
        computers.length
          ? html`<ul class="sy-remote-list">
              ${computers.map(
                (/** @type {any} */ c) => html`<li class="sy-remote-row">
                  <div>
                    <strong>${c.name}</strong>
                    <span class="sy-muted">
                      ${Array.isArray(c.folders) && c.folders.length ? c.folders.join(', ') : t('sy.no_shared_folders', 'No folders assigned')}
                      ${c.owner ? ` · ${c.owner}` : ''}
                    </span>
                  </div>
                  <span class="sy-badge ${deviceStateClass(c.state)}">${deviceStateLabel(c.state)}</span>
                </li>`
              )}
            </ul>`
          : html`<p class="sy-muted">${t('sy.no_devices', 'No laptops or phones paired yet. Open Syncthing settings to pair a computer.')}</p>`
      }

      ${
        folders.length
          ? html`<h3 class="sy-sub-heading">${t('sy.synced_folders', 'Synced folders')}</h3>
              <ul class="sy-remote-list">
                ${folders.map(
                  (/** @type {any} */ f) => html`<li class="sy-remote-row">
                    <div>
                      <strong>${f.label}</strong>
                      <code class="sy-code">${f.path}</code>
                    </div>
                    <span class="sy-badge ${deviceStateClass(f.state)}">${deviceStateLabel(f.state)}</span>
                  </li>`
                )}
              </ul>`
          : ''
      }
    </div>

    <div class="sy-card">
      <div class="sy-block-head">
        <div>
          <h2 class="sy-section-title">${t('sy.webdav_title', 'Phones & native file apps (WebDAV)')}</h2>
          <p class="sy-muted">${t('sy.webdav_desc', 'Mount your NAS folders directly in macOS Finder, Windows Explorer, iOS Files, or Android WebDAV apps.')}</p>
        </div>
        <span class="sy-badge ${dav.enabled || dav.running ? 'sy-badge--ok' : 'sy-badge--muted'}">
          ${dav.running ? t('sy.webdav_running', 'Running') : dav.enabled ? t('sy.webdav_enabled', 'Enabled') : t('sy.webdav_off', 'Disabled')}
        </span>
      </div>

      <div class="sy-copy-row">
        <span class="sy-copy-label">${t('sy.webdav_url_label', 'WebDAV URL')}</span>
        <code class="sy-code sy-code--wide">${webdavUrl}</code>
        <button type="button" class="sy-btn sy-btn--primary" data-sy-copy="${webdavUrl}">${t('sy.copy_url', 'Copy URL')}</button>
      </div>

      <div class="sy-guide-grid">
        <div class="sy-guide-item">
          <h3>${t('sy.os_macos', 'macOS Finder')}</h3>
          <p class="sy-muted">${t('sy.guide_macos', 'Press Cmd+K (Connect to Server), paste the WebDAV URL, and sign in with your Kiboto account.')}</p>
        </div>
        <div class="sy-guide-item">
          <h3>${t('sy.os_windows', 'Windows Explorer')}</h3>
          <p class="sy-muted">${t('sy.guide_windows', 'Open Map Network Drive, paste the WebDAV URL, and choose Connect using different credentials.')}</p>
        </div>
        <div class="sy-guide-item">
          <h3>${t('sy.os_ios', 'iOS & iPadOS Files')}</h3>
          <p class="sy-muted">${t('sy.guide_ios', 'Tap the menu button in Files, choose Connect to Server, and enter the WebDAV URL.')}</p>
        </div>
        <div class="sy-guide-item">
          <h3>${t('sy.os_android', 'Android')}</h3>
          <p class="sy-muted">${t('sy.guide_android', 'Add a WebDAV storage location in your file manager or DAVx5/FolderSync using this URL.')}</p>
        </div>
      </div>
    </div>
  </div>`;
}

function renderConflictsTab() {
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];
  const canResolve = Boolean(_overview?.capabilities?.can_resolve_conflicts);

  if (!conflicts.length) {
    return html`<div class="sy-section">
      <div class="sy-empty">
        <p class="sy-empty-title">${t('sy.no_conflicts_title', 'No sync conflicts')}</p>
        <p class="sy-muted">${t('sy.no_conflicts_desc', 'When a file is edited on both your NAS and a cloud or paired device at the same time, it will appear here for side-by-side resolution.')}</p>
      </div>
    </div>`;
  }

  return html`<div class="sy-section">
    <div class="sy-block-head">
      <div>
        <h2 class="sy-section-title">${t('sy.conflicts_heading', 'Pending sync conflicts')}</h2>
        <p class="sy-muted">${t('sy.conflicts_desc', 'Review each version’s size and last-modified timestamp, then choose whether to keep the NAS file, the device/cloud copy, or both.')}</p>
      </div>
    </div>

    <div class="sy-stack">
      ${conflicts.map((/** @type {any} */ c) => {
        const cid = String(c.id || '');
        const busy = _busyIds.has(`conflict:${cid}`);
        const disabled = busy || !canResolve;
        const tip = !canResolve
          ? t('sy.tip_no_resolve', 'You do not have permission to resolve conflicts.')
          : busy
            ? t('sy.tip_resolving', 'Resolving conflict…')
            : '';
        const nas = c.nas_version || {};
        const other = c.other_version || {};
        return html`<article class="sy-card sy-conflict-card" data-conflict-id="${cid}">
          <div class="sy-conflict-head">
            <div>
              <h3 class="sy-card-title">${c.filename}</h3>
              <p class="sy-muted">${c.pair_name} · <code class="sy-code">${c.path}</code></p>
            </div>
            <span class="sy-badge sy-badge--warn">${c.source_label}</span>
          </div>

          <div class="sy-compare-grid">
            <div class="sy-version-box">
              <div class="sy-version-head">
                <strong>${t('sy.nas_version', 'NAS version')}</strong>
                <span class="sy-badge sy-badge--muted">${nas.label || 'NAS'}</span>
              </div>
              <dl class="sy-dl">
                <dt>${t('sy.col_size', 'Size')}</dt>
                <dd>${formatBytes(Number(nas.size || 0))}</dd>
                <dt>${t('sy.col_modified', 'Modified')}</dt>
                <dd>${fmtTimestamp(nas.mtime)}</dd>
                <dt>${t('sy.col_path', 'Path')}</dt>
                <dd><code class="sy-code">${nas.path || c.path}</code></dd>
              </dl>
            </div>

            <div class="sy-version-box">
              <div class="sy-version-head">
                <strong>${t('sy.other_version', 'Device / Cloud version')}</strong>
                <span class="sy-badge sy-badge--provider">${other.label || c.source_label}</span>
              </div>
              <dl class="sy-dl">
                <dt>${t('sy.col_size', 'Size')}</dt>
                <dd>${formatBytes(Number(other.size || 0))}</dd>
                <dt>${t('sy.col_modified', 'Modified')}</dt>
                <dd>${fmtTimestamp(other.mtime)}</dd>
                <dt>${t('sy.col_path', 'Path')}</dt>
                <dd><code class="sy-code">${other.path || c.path}</code></dd>
              </dl>
            </div>
          </div>

          <div class="sy-conflict-actions">
            <button
              type="button"
              class="sy-btn sy-btn--primary"
              data-sy-resolve="${cid}"
              data-sy-mode="keep_nas"
              title="${tip || t('sy.keep_nas_tip', 'Keep the NAS version and discard the remote conflict copy')}"
              ${disabled ? raw('disabled') : raw('')}
            >
              ${t('sy.keep_nas', 'Keep NAS')}
            </button>
            <button
              type="button"
              class="sy-btn"
              data-sy-resolve="${cid}"
              data-sy-mode="keep_device"
              title="${tip || t('sy.keep_device_tip', 'Replace the NAS file with the device or cloud copy')}"
              ${disabled ? raw('disabled') : raw('')}
            >
              ${t('sy.keep_device', 'Keep Device')}
            </button>
            <button
              type="button"
              class="sy-btn"
              data-sy-resolve="${cid}"
              data-sy-mode="keep_both"
              title="${tip || t('sy.keep_both_tip', 'Keep both files side by side with a timestamped copy name')}"
              ${disabled ? raw('disabled') : raw('')}
            >
              ${t('sy.keep_both', 'Keep Both')}
            </button>
          </div>
        </article>`;
      })}
    </div>
  </div>`;
}

function renderTabs() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const bar = win.querySelector('#sy-tablist');
  if (!bar) return;
  const conflictCount = Number(_overview?.conflict_count || 0);
  const cloudCount = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs.length : 0;
  const devCount = Array.isArray(_overview?.devices?.syncthing?.computers)
    ? _overview.devices.syncthing.computers.length
    : 0;

  /** @type {Array<{id: SyncTab, label: string, count?: number, alert?: boolean}>} */
  const items = [
    { id: 'overview', label: t('sy.tab_overview', 'Overview') },
    { id: 'cloud', label: t('sy.tab_cloud', 'Cloud Sync'), count: cloudCount },
    { id: 'devices', label: t('sy.tab_devices', 'Devices'), count: devCount },
    { id: 'conflicts', label: t('sy.tab_conflicts', 'Conflicts'), count: conflictCount, alert: conflictCount > 0 },
  ];

  bar.innerHTML = html`${items.map((item) => {
    const selected = _activeTab === item.id;
    return html`<button
      type="button"
      role="tab"
      id="sy-tab-${item.id}"
      class="sy-tab ${selected ? 'is-active' : ''}"
      aria-selected="${selected ? 'true' : 'false'}"
      aria-controls="sy-panel-${item.id}"
      tabindex="${selected ? '0' : '-1'}"
      data-sy-tab="${item.id}"
    >
      <span>${item.label}</span>
      ${
        typeof item.count === 'number' && item.count > 0
          ? html`<span class="sy-tab-count ${item.alert ? 'is-alert' : ''}">${formatNumber(item.count)}</span>`
          : ''
      }
    </button>`;
  })}`;
}

function renderPanels() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const body = win.querySelector('#sy-body');
  if (!body) return;

  const errorBanner = _errorMsg
    ? html`<div class="sy-callout sy-callout--crit" role="alert">
        <span>${_errorMsg}</span>
        <button type="button" class="sy-btn" data-sy-act="dismiss-error">${t('sy.dismiss', 'Dismiss')}</button>
      </div>`
    : '';

  if (!_overview && _loading) {
    body.innerHTML = html`<div class="sy-loading" role="status">${t('sy.loading', 'Loading sync status…')}</div>`;
    return;
  }

  const contentFor = (/** @type {SyncTab} */ tab) => {
    if (tab !== _activeTab) return '';
    if (tab === 'overview') return renderOverviewTab();
    if (tab === 'cloud') return renderCloudTab();
    if (tab === 'devices') return renderDevicesTab();
    return renderConflictsTab();
  };

  body.innerHTML = html`${errorBanner}${TABS.map(
    (tab) => html`<div
      id="sy-panel-${tab}"
      class="sy-panel"
      role="tabpanel"
      aria-labelledby="sy-tab-${tab}"
      ${tab === _activeTab ? raw('') : raw('hidden')}
    >
      ${contentFor(tab)}
    </div>`
  )}`;
}

function renderAll() {
  renderTabs();
  renderPanels();
}

/** @param {SyncTab} tab */
function setTab(tab, focusTab = false) {
  _activeTab = normalizeTab(tab);
  renderAll();
  if (focusTab) {
    const btn = document.getElementById(`sy-tab-${_activeTab}`);
    btn?.focus();
  }
}

async function loadOverview() {
  const seq = ++_overviewSeq;
  _loading = true;
  if (!_overview) renderPanels();
  try {
    const res = await api.get('/api/sync-hub/overview');
    if (seq !== _overviewSeq || !isOpen()) return;
    _overview = res;
    _errorMsg = '';
    updateSyncTopbar(res);
    KibotoEventBus.emit?.('sync:status', res);
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.load_failed', 'Could not load sync status.');
  } finally {
    if (seq === _overviewSeq) {
      _loading = false;
      if (isOpen()) renderAll();
    }
  }
}

/** @param {string} pairId */
async function triggerRun(pairId) {
  const key = `pair:${pairId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.post(`/api/sync-hub/pairs/${encodeURIComponent(pairId)}/run`, {});
    if (!isOpen()) return;
    showToast(t('sy.run_started', 'Sync started'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.run_failed', 'Could not start sync.');
    renderPanels();
  } finally {
    _busyIds.delete(key);
    if (isOpen()) renderPanels();
  }
}

/**
 * @param {string} pairId
 * @param {boolean} paused
 */
async function togglePause(pairId, paused) {
  const key = `pair:${pairId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.put(`/api/sync-hub/pairs/${encodeURIComponent(pairId)}/pause`, { paused });
    if (!isOpen()) return;
    showToast(
      paused ? t('sy.paused_toast', 'Sync pair paused') : t('sy.resumed_toast', 'Sync pair resumed'),
      'success'
    );
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.pause_failed', 'Could not update sync pair.');
    renderPanels();
  } finally {
    _busyIds.delete(key);
    if (isOpen()) renderPanels();
  }
}

/**
 * @param {string} conflictId
 * @param {'keep_nas' | 'keep_device' | 'keep_both'} resolution
 */
async function executeResolve(conflictId, resolution) {
  const key = `conflict:${conflictId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.post('/api/sync-hub/conflicts/resolve', { conflict_id: conflictId, resolution });
    if (!isOpen()) return;
    showToast(t('sy.conflict_resolved', 'Conflict resolved'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.resolve_failed', 'Could not resolve conflict.');
    renderPanels();
  } finally {
    _busyIds.delete(key);
    if (isOpen()) renderPanels();
  }
}

/**
 * @param {string} conflictId
 * @param {'keep_nas' | 'keep_device' | 'keep_both'} resolution
 */
function confirmAndResolve(conflictId, resolution) {
  if (resolution === 'keep_both') {
    void executeResolve(conflictId, resolution);
    return;
  }
  const title =
    resolution === 'keep_nas'
      ? t('sy.confirm_nas_title', 'Keep NAS version?')
      : t('sy.confirm_dev_title', 'Keep Device / Cloud version?');
  const msg =
    resolution === 'keep_nas'
      ? t('sy.confirm_nas_msg', 'The NAS copy will stay and the conflicting remote copy will be removed.')
      : t('sy.confirm_dev_msg', 'The NAS copy will be replaced with the device or cloud copy.');
  const confirmText = resolution === 'keep_nas' ? t('sy.keep_nas', 'Keep NAS') : t('sy.keep_device', 'Keep Device');
  showDangerConfirm(
    title,
    msg,
    () => {
      void executeResolve(conflictId, resolution);
    },
    () => {},
    { confirmText }
  );
}

/** @param {HTMLElement} win @param {'min' | 'close'} how */
function hideWindow(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeSyncApp() {
  const win = document.getElementById(WIN_ID);
  _overviewSeq += 1;
  _overview = null;
  _activeTab = 'overview';
  _loading = false;
  _errorMsg = '';
  _busyIds = new Set();
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

/** @param {HTMLElement} win */
function wireEvents(win) {
  win.addEventListener('keydown', (e) => {
    const tabBtn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target)?.closest?.('[role="tab"]'));
    if (!tabBtn) return;
    const idx = TABS.indexOf(/** @type {SyncTab} */ (tabBtn.getAttribute('data-sy-tab') || 'overview'));
    if (idx < 0) return;
    let next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = TABS.length - 1;
    if (next >= 0) {
      e.preventDefault();
      setTab(TABS[next], true);
    }
  });

  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target instanceof HTMLElement ? e.target : null);
    if (!target) return;

    const wctl = target.closest('[data-syw]')?.getAttribute('data-syw');
    if (wctl === 'close') {
      closeSyncApp();
      return;
    }
    if (wctl === 'min') {
      hideWindow(win, 'min');
      return;
    }
    if (wctl === 'max') {
      if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
      else applyWindowSnap?.(win, 'maximize', DOCK_ID);
      return;
    }

    const tabEl = target.closest('[data-sy-tab]');
    if (tabEl) {
      setTab(/** @type {SyncTab} */ (tabEl.getAttribute('data-sy-tab') || 'overview'));
      return;
    }

    const gotoEl = target.closest('[data-sy-goto]');
    if (gotoEl) {
      setTab(/** @type {SyncTab} */ (gotoEl.getAttribute('data-sy-goto') || 'overview'));
      return;
    }

    const runEl = target.closest('[data-sy-run]');
    if (runEl) {
      const pid = runEl.getAttribute('data-sy-run') || '';
      if (pid) void triggerRun(pid);
      return;
    }

    const pauseEl = target.closest('[data-sy-pause]');
    if (pauseEl) {
      const pid = pauseEl.getAttribute('data-sy-pause') || '';
      const currentlyPaused = pauseEl.getAttribute('data-sy-paused') === '1';
      if (pid) void togglePause(pid, !currentlyPaused);
      return;
    }

    const resolveEl = target.closest('[data-sy-resolve]');
    if (resolveEl) {
      const cid = resolveEl.getAttribute('data-sy-resolve') || '';
      const mode = /** @type {'keep_nas' | 'keep_device' | 'keep_both'} */ (
        resolveEl.getAttribute('data-sy-mode') || 'keep_both'
      );
      if (cid) confirmAndResolve(cid, mode);
      return;
    }

    const copyEl = target.closest('[data-sy-copy]');
    if (copyEl) {
      const text = copyEl.getAttribute('data-sy-copy') || '';
      if (text) {
        void Promise.resolve(copyText(text)).then(() => {
          showToast(t('sy.copied', 'Copied to clipboard'), 'success');
        });
      }
      return;
    }

    const act = target.closest('[data-sy-act]')?.getAttribute('data-sy-act');
    if (act === 'refresh') {
      void loadOverview();
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderPanels();
    } else if (act === 'add-remote') {
      if (_overview?.capabilities?.can_manage_cloud || _overview?.capabilities?.is_admin) {
        KibotoEventBus.emit?.('app:open', { id: 'cloud-remote' });
      }
    } else if (act === 'open-cloud-settings') {
      if (_overview?.capabilities?.can_manage_cloud || _overview?.capabilities?.is_admin) {
        /** @type {any} */ (window).openManagementSection?.('mgmt-pane-backups');
      }
    } else if (act === 'open-device-settings') {
      /** @type {any} */ (window).openManagementSection?.('mgmt-pane-storage-shares');
    }
  });
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (
    /** @type {string} */ act,
    /** @type {string} */ cls,
    /** @type {string} */ key,
    /** @type {string} */ words
  ) =>
    html`<button type="button" class="win-btn ${cls}" data-syw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window sync-window" role="dialog" aria-labelledby="sy-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic sy-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="sy-win-title" data-i18n="sy.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="sy-shell">
        <div id="sy-tablist" class="sy-tabs" role="tablist" aria-label="${t('sy.tabs_nav', 'Sync sections')}"></div>
        <div id="sy-body" class="sy-body"></div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  const d = dm();
  if (d) {
    d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeSyncApp;
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  return win;
}

/**
 * Open the unified Sync Hub window.
 * @param {{ tab?: string, view?: string } | string | null} [opts]
 */
export async function openSyncApp(opts = null) {
  if (!canOpen('sync', currentUser())) {
    showToast(t('sy.no_access', 'Sync is only available to adults and administrators.'), 'error');
    return;
  }
  const reqTab = typeof opts === 'string' ? opts : opts?.tab || opts?.view || '';
  if (reqTab) _activeTab = normalizeTab(reqTab);
  showWindow();
  renderAll();
  await loadOverview();
}

export default { openSyncApp, closeSyncApp };
