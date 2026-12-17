/**
 * Built-in native Sync app — Kiboto canvas design language (Jobs.webp + ActivityHousehold.webp).
 * Unified hub for Cloud Sync (rclone pairs & cloud remotes), Device Sync (Syncthing paired
 * devices & WebDAV access), and side-by-side Conflict Resolution — spindown-safe on overview.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDateTime, formatNumber, formatPercent } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { uiField } from '../../ui/primitives.js';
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

/** @type {Record<string, string>} */
const PATHS = {
  'two-way': 'M7 16l-4-4 4-4 M3 12h18 M17 8l4 4-4 4',
  push: 'M12 20V9 M7 14l5-5 5 5 M5 4h14',
  pull: 'M12 4v11 M7 10l5 5 5-5 M5 20h14',
  alert: 'M12 9v4 M12 17h.01 M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z',
  moon: 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z',
  close: 'M18 6L6 18 M6 6l12 12',
};

/** @type {ReadonlyArray<{ id: string, label: () => string, types: string[], prefix: string }>} */
const PROVIDERS = [
  { id: 'drive', label: () => 'Google Drive', types: ['drive'], prefix: 'gdrive:' },
  { id: 'onedrive', label: () => 'OneDrive', types: ['onedrive'], prefix: 'onedrive:' },
  { id: 'dropbox', label: () => 'Dropbox', types: ['dropbox'], prefix: 'dropbox:' },
  { id: 's3', label: () => t('sy.sheet_provider_s3', 'S3 / B2'), types: ['s3', 'b2'], prefix: 's3:' },
  { id: 'webdav', label: () => 'WebDAV', types: ['webdav'], prefix: 'webdav:' },
];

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
/** @type {(() => void) | null} */
let _stopSideScroll = null;

/**
 * @typedef {{
 *   mode: 'add' | 'edit',
 *   id: string,
 *   provider: string,
 *   name: string,
 *   local: string,
 *   remote: string,
 *   every_hours: number,
 *   saving: boolean,
 *   error: string,
 * }} PairSheetState
 */
/** @type {PairSheetState | null} */
let _sheet = null;
/** @type {HTMLElement | null} */
let _sheetOpener = null;
let _sheetOpenerSel = '';
/** @type {((e: KeyboardEvent) => void) | null} */
let _sheetEscHandler = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

/** @param {string} name @param {string} [cls] */
function svgIcon(name, cls = 'sy-svg') {
  const d = PATHS[name] || PATHS['two-way'];
  return html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
}

/** @param {string} tab */
function normalizeTab(tab) {
  return /** @type {SyncTab} */ (TABS.includes(/** @type {SyncTab} */ (tab)) ? tab : 'overview');
}

function canManageCloud() {
  return Boolean(_overview?.capabilities?.can_manage_cloud || _overview?.capabilities?.is_admin);
}

function fullWebdavUrl() {
  const path = String(_overview?.capabilities?.webdav_url || _overview?.devices?.webdav?.proxy_url || '/webdav/');
  if (/^https?:\/\//i.test(path)) return path;
  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : '';
  return `${origin}${path.startsWith('/') ? path : `/${path}`}`;
}

/** @param {string} name */
function slugify(name) {
  return (
    String(name || '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 40) || 'sync'
  );
}

/** @param {string} status */
function pairStatusLabel(status) {
  if (status === 'syncing') return t('sy.status_syncing', 'Syncing');
  if (status === 'paused') return t('sy.status_paused', 'Paused');
  if (status === 'waiting_drive') return t('sy.status_waiting_drive', 'Waiting for drive');
  if (status === 'error') return t('sy.status_error', 'Attention needed');
  if (status === 'pending_preview') return t('sy.status_pending', 'Needs preview');
  return t('sy.status_idle', 'Up to date');
}

/** @param {any} pair */
function pairRowTone(pair) {
  const st = String(pair.status || '');
  if (pair.running || st === 'syncing') return pair.direction === 'push' ? 'is-push' : '';
  if (st === 'error') return 'is-crit';
  if (st === 'pending_preview' || st === 'waiting_drive') return 'is-warn';
  if (pair.paused || st === 'paused') return 'is-muted';
  return 'is-ok';
}

/** @param {string} status */
function statusTone(status) {
  if (status === 'syncing') return '';
  if (status === 'error') return 'is-crit';
  if (status === 'pending_preview' || status === 'waiting_drive') return 'is-warn';
  if (status === 'paused') return 'is-muted';
  return 'is-ok';
}

/** @param {string} direction */
function directionLabel(direction) {
  if (direction === 'push') return t('sy.dir_push', 'Push to cloud');
  if (direction === 'pull') return t('sy.dir_pull', 'Pull to NAS');
  return t('sy.dir_two_way', 'Two-way');
}

/** @param {string} direction */
function directionIcon(direction) {
  if (direction === 'push') return 'push';
  if (direction === 'pull') return 'pull';
  return 'two-way';
}

/** @param {string} state */
function deviceStateLabel(state) {
  if (state === 'syncing') return t('sy.dev_syncing', 'Syncing');
  if (state === 'up_to_date') return t('sy.dev_up_to_date', 'Up to date');
  if (state === 'error') return t('sy.dev_error', 'Error');
  return t('sy.dev_offline', 'Offline');
}

/** @param {string} state */
function deviceTone(state) {
  if (state === 'syncing') return '';
  if (state === 'up_to_date') return 'is-ok';
  if (state === 'error') return 'is-crit';
  return 'is-muted';
}

/** @param {number | null | undefined} ts */
function fmtTimestamp(ts) {
  if (!ts) return t('sy.never', 'Never');
  return formatDateTime(Number(ts) * 1000);
}

/** @param {any} pair */
function pairPercent(pair) {
  const rawPct = pair.progress ?? pair.percent;
  if (typeof rawPct === 'number' && Number.isFinite(rawPct)) {
    return Math.max(0, Math.min(100, Math.round(rawPct)));
  }
  return null;
}

/** @param {any} c @param {boolean} withCompare */
function renderConflictCard(c, withCompare) {
  const cid = String(c.id || '');
  const canResolve = Boolean(_overview?.capabilities?.can_resolve_conflicts);
  const busy = _busyIds.has(`conflict:${cid}`);
  const disabled = busy || !canResolve;
  const tip = !canResolve
    ? t('sy.tip_no_resolve', 'You do not have permission to resolve conflicts.')
    : busy
      ? t('sy.tip_resolving', 'Resolving conflict…')
      : '';
  const nas = c.nas_version || {};
  const other = c.other_version || {};
  const sourceLabel = String(c.source_label || t('sy.other_version', 'Device / Cloud version'));

  return html`<article class="sy-need is-warn" data-conflict-id="${cid}">
    <div class="sy-need-top">
      <span class="sy-dot-ic">${svgIcon('alert')}</span>
      <div class="sy-need-text">
        <span class="sy-need-tag">${t('sy.conflict_tag', 'Conflict · {source}', { source: sourceLabel })}</span>
        <h3 class="sy-need-title">${c.filename}</h3>
        <p class="sy-need-sub">${c.pair_name} · <code class="sy-code">${c.path}</code></p>
        <p><b>${t('sy.why_label', 'Why:')}</b> ${t('sy.conflict_why', 'This file was edited on both your NAS and {source} since the last sync.', { source: sourceLabel })}</p>
        <p><b>${t('sy.todo_label', 'What to do:')}</b> ${t('sy.conflict_todo', 'Choose which copy to keep, or keep both side by side. Kiboto never silently overwrites your files.')}</p>
      </div>
      ${
        withCompare
          ? ''
          : html`<div class="sy-need-acts">
              <button
                type="button"
                class="sy-btn is-primary"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_both"
                title="${tip || t('sy.keep_both_tip', 'Keep both files side by side with a timestamped copy name')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                ${t('sy.keep_both', 'Keep Both')}
              </button>
              <button
                type="button"
                class="sy-btn"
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
              <button type="button" class="sy-link" data-sy-goto="conflicts">
                ${t('sy.compare_copies', 'Compare copies')} ›
              </button>
            </div>`
      }
    </div>

    ${
      withCompare
        ? html`<div class="sy-compare-grid">
              <div class="sy-version-box">
                <div class="sy-version-head">
                  <strong>${t('sy.nas_version', 'NAS version')}</strong>
                  <span class="sy-dir-tag">${nas.label || 'NAS'}</span>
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
                  <span class="sy-dir-tag">${other.label || sourceLabel}</span>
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

            <div class="sy-need-acts-row">
              <button
                type="button"
                class="sy-btn is-primary"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_both"
                title="${tip || t('sy.keep_both_tip', 'Keep both files side by side with a timestamped copy name')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                ${t('sy.keep_both', 'Keep Both')}
              </button>
              <button
                type="button"
                class="sy-btn"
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
            </div>`
        : ''
    }
  </article>`;
}

/** @param {any} pair @param {boolean} showFilters */
function renderPairRow(pair, showFilters) {
  const id = String(pair.id || '');
  const isBusy = _busyIds.has(`pair:${id}`);
  const canManage = canManageCloud();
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

  const isRunning = Boolean(pair.running) || pair.status === 'syncing';
  const pct = pairPercent(pair);
  const tone = pairRowTone(pair);
  const sTone = statusTone(pair.status);
  const filters = Array.isArray(pair.ignore_filters) ? pair.ignore_filters : [];
  const schedule = t('sy.schedule_hours', '{n, plural, one {Every # hour} other {Every # hours}}', {
    n: Number(pair.every_hours || 6),
  });
  const lastWhen = t('sy.last_sync', 'Last sync: {when}', { when: fmtTimestamp(pair.last_sync) });

  return html`<li class="sy-pair-row ${tone}" data-pair-id="${id}">
    <span class="sy-dot-ic ${pair.paused ? 'is-muted' : ''}">${svgIcon(directionIcon(pair.direction))}</span>
    <div class="sy-pair-main">
      <div class="sy-pair-head">
        <span class="sy-pair-name">${pair.name}</span>
        <span class="sy-provider-tag">${pair.provider}</span>
        <span class="sy-dir-tag">${directionLabel(pair.direction)}</span>
        ${isRunning ? html`<span class="sy-pct">${pct !== null ? formatPercent(pct) : t('sy.status_syncing', 'Syncing')}</span>` : ''}
      </div>
      <p class="sy-path-line">
        <code class="sy-code">${pair.local_path}</code>
        <span class="sy-arrow" aria-hidden="true">⇄</span>
        <code class="sy-code">${pair.remote_path}</code>
      </p>
      ${
        isRunning
          ? pct !== null
            ? html`<progress class="sy-progress" max="100" value="${pct}" aria-label="${pair.name}"></progress>`
            : html`<div class="sy-progress-indet" role="progressbar" aria-label="${pair.name}"><span></span></div>`
          : ''
      }
      <div class="sy-status-line ${sTone}">
        <span class="sy-status-dot" aria-hidden="true"></span>
        <span class="sy-status-words">${pairStatusLabel(pair.status)}</span>
        <span aria-hidden="true">·</span>
        <span>${lastWhen}</span>
        <span aria-hidden="true">·</span>
        <span>${schedule}</span>
      </div>
      ${
        showFilters && filters.length
          ? html`<div class="sy-filters" aria-label="${t('sy.ignore_filters', 'Selective sync ignore filters')}">
              <span class="sy-filter-label">${t('sy.ignoring', 'Ignoring:')}</span>
              ${filters.map((/** @type {string} */ f) => html`<code class="sy-filter-chip">${f}</code>`)}
            </div>`
          : ''
      }
      ${pair.last_result && pair.last_result !== 'ok' ? html`<p class="sy-inline-warn" role="status">${pair.last_result}</p>` : ''}
    </div>
    <div class="sy-pair-acts">
      <button
        type="button"
        class="sy-btn"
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
      ${
        canManage
          ? html`<button type="button" class="sy-btn is-ghost" data-sy-edit-pair="${id}">
              ${t('sy.edit_pair', 'Edit')}
            </button>`
          : ''
      }
    </div>
  </li>`;
}

/** @param {boolean} showFilters */
function renderPairsCard(showFilters) {
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const runningCount = pairs.filter((/** @type {any} */ p) => p.running || p.status === 'syncing').length;
  const note = runningCount
    ? t('sy.running_summary', '{n, plural, one {# running} other {# running}}', { n: runningCount })
    : pairs.length
      ? t('sy.all_up_to_date', 'All up to date')
      : '';

  if (!pairs.length) {
    return html`<section class="sy-empty">
      <h2 class="sy-empty-title">${t('sy.empty_pairs_title', 'No cloud sync pairs yet')}</h2>
      <p class="sy-muted">${t('sy.empty_pairs_desc', 'Connect Google Drive, OneDrive, Dropbox, S3, Backblaze B2, or WebDAV to keep folders in sync.')}</p>
      ${
        canManageCloud()
          ? html`<button type="button" class="sy-btn" data-sy-act="open-pair-sheet">
              ${t('sy.add_cloud_sync', '+ Add cloud sync')}
            </button>`
          : ''
      }
    </section>`;
  }

  return html`<section class="sy-card">
    <div class="sy-card-head">
      <div class="sy-card-head-left">
        <h2>${showFilters ? t('sy.cloud_heading', 'Cloud sync pairs') : t('sy.pairs_heading', 'Sync pairs')}</h2>
        <span class="sy-count">${formatNumber(pairs.length)}</span>
      </div>
      ${note ? html`<span class="sy-card-note">${note}</span>` : ''}
    </div>
    <ul class="sy-list">
      ${pairs.map((/** @type {any} */ p) => renderPairRow(p, showFilters))}
    </ul>
  </section>`;
}

function renderSpindownNote() {
  return html`<aside class="sy-know">
    ${svgIcon('moon')}
    <p>${t('sy.spindown_note', 'Spindown-safe: Sync jobs that need a sleeping drive wait for it. Kiboto never wakes sleeping disks in the background.')}</p>
  </aside>`;
}

/** @param {'devices' | 'cloud'} mode */
function renderRail(mode) {
  if (mode === 'cloud') {
    const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
    const remotes = Array.isArray(_overview?.configured_remotes) ? _overview.configured_remotes : [];
    return html`<aside class="sy-rail">
      <section class="sy-rail-card">
        <div class="sy-rail-head">
          <h2>${t('sy.rail_cloud_title', 'Cloud sync summary')}</h2>
          <button type="button" class="sy-link" data-sy-goto="cloud">
            ${t('sy.rail_open_cloud', 'Cloud')} ›
          </button>
        </div>
        <p class="sy-muted">
          ${t('sy.stat_cloud_sub', '{n, plural, one {# configured pair} other {# configured pairs}}', { n: pairs.length })}
        </p>
        ${
          remotes.length
            ? html`<ul class="sy-list">
                ${remotes.map(
                  (/** @type {any} */ r) => html`<li class="sy-row">
                    <div class="sy-row-main">
                      <span class="sy-row-title">${r.name}</span>
                      <span class="sy-row-sub">${r.provider}${r.owner ? ` · ${r.owner}` : ''}</span>
                    </div>
                    <span class="sy-status-line ${r.is_mounted ? 'is-ok' : 'is-muted'}">
                      <span class="sy-status-dot" aria-hidden="true"></span>
                      <span>${r.is_mounted ? t('sy.remote_mounted', 'Mounted') : t('sy.remote_ready', 'Ready')}</span>
                    </span>
                  </li>`
                )}
              </ul>`
            : html`<p class="sy-muted">${t('sy.no_remotes', 'No cloud accounts configured yet.')}</p>`
        }
      </section>
      ${renderSpindownNote()}
    </aside>`;
  }

  const computers = Array.isArray(_overview?.devices?.syncthing?.computers)
    ? _overview.devices.syncthing.computers
    : [];
  const webdavUrl = fullWebdavUrl();

  return html`<aside class="sy-rail">
    <section class="sy-rail-card">
      <div class="sy-rail-head">
        <h2>${t('sy.rail_devices_title', 'Connected devices & quick setup')}</h2>
        <button type="button" class="sy-link" data-sy-goto="devices">
          ${t('sy.rail_manage_devices', 'Devices')} ›
        </button>
      </div>
      ${
        computers.length
          ? html`<ul class="sy-list">
              ${computers.map(
                (/** @type {any} */ c) => html`<li class="sy-row">
                  <div class="sy-row-main">
                    <span class="sy-row-title">${c.name}</span>
                    <span class="sy-row-sub">
                      ${Array.isArray(c.folders) && c.folders.length ? c.folders.join(', ') : t('sy.no_shared_folders', 'No folders assigned')}
                    </span>
                  </div>
                  <span class="sy-status-line ${deviceTone(c.state)}">
                    <span class="sy-status-dot" aria-hidden="true"></span>
                    <span class="sy-status-words">${deviceStateLabel(c.state)}</span>
                  </span>
                </li>`
              )}
            </ul>`
          : html`<p class="sy-muted">${t('sy.no_devices', 'No laptops or phones paired yet. Open Syncthing settings to pair a computer.')}</p>
              <button type="button" class="sy-link" data-sy-goto="devices">
                ${t('sy.rail_pair_device', 'Set up a device')} ›
              </button>`
      }

      <div class="sy-rail-webdav">
        <span class="sy-muted">${t('sy.rail_webdav_hint', 'Mount folders from Finder, Explorer, or mobile Files:')}</span>
        <div class="sy-rail-copy">
          <code class="sy-code" title="${webdavUrl}">${webdavUrl}</code>
          <button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">
            ${t('sy.copy_url', 'Copy URL')}
          </button>
        </div>
      </div>
    </section>
    ${renderSpindownNote()}
  </aside>`;
}

function renderOverviewTab() {
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];
  const shownConflicts = conflicts.slice(0, 2);

  return html`<div class="sy-canvas">
    <div class="sy-main">
      ${
        conflicts.length
          ? html`<section class="sy-needs-group">
              <div class="sy-needs-head">
                <h2>${t('sy.needs_attention', 'Needs attention')}</h2>
                ${
                  conflicts.length > 2
                    ? html`<button type="button" class="sy-link" data-sy-goto="conflicts">
                        ${t('sy.review_all_conflicts', '{n, plural, one {Review # conflict} other {Review all # conflicts}}', { n: conflicts.length })} ›
                      </button>`
                    : ''
                }
              </div>
              ${shownConflicts.map((/** @type {any} */ c) => renderConflictCard(c, false))}
            </section>`
          : ''
      }
      ${renderPairsCard(false)}
    </div>
    ${renderRail('devices')}
  </div>`;
}

function renderCloudTab() {
  const remotes = Array.isArray(_overview?.configured_remotes) ? _overview.configured_remotes : [];
  const canManage = canManageCloud();

  return html`<div class="sy-canvas">
    <div class="sy-main">
      ${renderPairsCard(true)}
      <section class="sy-card">
        <div class="sy-card-head">
          <div class="sy-card-head-left">
            <h2>${t('sy.connected_remotes', 'Configured cloud accounts')}</h2>
            <span class="sy-count">${formatNumber(remotes.length)}</span>
          </div>
          ${
            canManage
              ? html`<div class="sy-card-head-acts">
                  <button type="button" class="sy-btn" data-sy-act="add-remote">
                    ${t('sy.add_cloud', 'Add cloud remote')}
                  </button>
                  <button type="button" class="sy-btn is-ghost" data-sy-act="open-cloud-settings">
                    ${t('sy.configure_pairs', 'Manage schedules')}
                  </button>
                </div>`
              : ''
          }
        </div>
        ${
          remotes.length
            ? html`<ul class="sy-list">
                ${remotes.map(
                  (/** @type {any} */ r) => html`<li class="sy-row">
                    <div class="sy-row-main">
                      <span class="sy-row-title">${r.name}</span>
                      <span class="sy-row-sub">${r.provider}${r.owner ? ` · ${r.owner}` : ''}</span>
                    </div>
                    <span class="sy-status-line ${r.is_mounted ? 'is-ok' : 'is-muted'}">
                      <span class="sy-status-dot" aria-hidden="true"></span>
                      <span class="sy-status-words">${r.is_mounted ? t('sy.remote_mounted', 'Mounted') : t('sy.remote_ready', 'Ready')}</span>
                    </span>
                  </li>`
                )}
              </ul>`
            : html`<p class="sy-muted">${t('sy.no_remotes', 'No cloud accounts configured yet.')}</p>`
        }
      </section>
    </div>
    ${renderRail('devices')}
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
  const stTone = st.installed && st.running && st.connected ? 'is-ok' : 'is-muted';

  return html`<div class="sy-canvas">
    <div class="sy-main">
      <section class="sy-card sy-card--padded">
        <div class="sy-card-head">
          <div>
            <h2>${t('sy.syncthing_title', 'Laptop & desktop sync (Syncthing)')}</h2>
            <p class="sy-muted">${t('sy.syncthing_desc', 'Keep folders continuously synchronized with macOS, Windows, and Linux computers.')}</p>
          </div>
          <div class="sy-card-head-acts">
            <span class="sy-status-line ${stTone}">
              <span class="sy-status-dot" aria-hidden="true"></span>
              <span class="sy-status-words">${stStatus}</span>
            </span>
            <button type="button" class="sy-btn" data-sy-act="open-device-settings">
              ${t('sy.manage_devices', 'Configure Syncthing')}
            </button>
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
            ? html`<ul class="sy-list">
                ${computers.map(
                  (/** @type {any} */ c) => html`<li class="sy-row">
                    <div class="sy-row-main">
                      <span class="sy-row-title">${c.name}</span>
                      <span class="sy-row-sub">
                        ${Array.isArray(c.folders) && c.folders.length ? c.folders.join(', ') : t('sy.no_shared_folders', 'No folders assigned')}
                        ${c.owner ? ` · ${c.owner}` : ''}
                      </span>
                    </div>
                    <span class="sy-status-line ${deviceTone(c.state)}">
                      <span class="sy-status-dot" aria-hidden="true"></span>
                      <span class="sy-status-words">${deviceStateLabel(c.state)}</span>
                    </span>
                  </li>`
                )}
              </ul>`
            : html`<p class="sy-muted">${t('sy.no_devices', 'No laptops or phones paired yet. Open Syncthing settings to pair a computer.')}</p>`
        }

        ${
          folders.length
            ? html`<h3 class="sy-sub-heading">${t('sy.synced_folders', 'Synced folders')}</h3>
                <ul class="sy-list">
                  ${folders.map(
                    (/** @type {any} */ f) => html`<li class="sy-row">
                      <div class="sy-row-main">
                        <span class="sy-row-title">${f.label}</span>
                        <span class="sy-row-sub"><code class="sy-code">${f.path}</code></span>
                      </div>
                      <span class="sy-status-line ${deviceTone(f.state)}">
                        <span class="sy-status-dot" aria-hidden="true"></span>
                        <span class="sy-status-words">${deviceStateLabel(f.state)}</span>
                      </span>
                    </li>`
                  )}
                </ul>`
            : ''
        }
      </section>

      <section class="sy-card sy-card--padded">
        <div class="sy-card-head">
          <div>
            <h2>${t('sy.webdav_title', 'Phones & native file apps (WebDAV)')}</h2>
            <p class="sy-muted">${t('sy.webdav_desc', 'Mount your NAS folders directly in macOS Finder, Windows Explorer, iOS Files, or Android WebDAV apps.')}</p>
          </div>
          <span class="sy-status-line ${dav.enabled || dav.running ? 'is-ok' : 'is-muted'}">
            <span class="sy-status-dot" aria-hidden="true"></span>
            <span class="sy-status-words">
              ${dav.running ? t('sy.webdav_running', 'Running') : dav.enabled ? t('sy.webdav_enabled', 'Enabled') : t('sy.webdav_off', 'Disabled')}
            </span>
          </span>
        </div>

        <div class="sy-copy-row">
          <span class="sy-copy-label">${t('sy.webdav_url_label', 'WebDAV URL')}</span>
          <code class="sy-code sy-code--wide">${webdavUrl}</code>
          <button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">${t('sy.copy_url', 'Copy URL')}</button>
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
      </section>
    </div>
    ${renderRail('cloud')}
  </div>`;
}

function renderConflictsTab() {
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];

  return html`<div class="sy-canvas">
    <div class="sy-main">
      ${
        !conflicts.length
          ? html`<section class="sy-empty">
              <h2 class="sy-empty-title">${t('sy.no_conflicts_title', 'No sync conflicts')}</h2>
              <p class="sy-muted">${t('sy.no_conflicts_desc', 'When a file is edited on both your NAS and a cloud or paired device at the same time, it will appear here for side-by-side resolution.')}</p>
            </section>`
          : html`<section class="sy-needs-group">
              <div class="sy-needs-head">
                <h2>${t('sy.conflicts_heading', 'Pending sync conflicts')}</h2>
                <span class="sy-count">${formatNumber(conflicts.length)}</span>
              </div>
              <p class="sy-muted">${t('sy.conflicts_desc', 'Review each version’s size and last-modified timestamp, then choose whether to keep the NAS file, the device/cloud copy, or both.')}</p>
              ${conflicts.map((/** @type {any} */ c) => renderConflictCard(c, true))}
            </section>`
      }
    </div>
    ${renderRail('devices')}
  </div>`;
}

function renderHeaderActions() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const slot = win.querySelector('#sy-top-actions');
  if (!slot) return;

  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const hasRunnable = pairs.some((/** @type {any} */ p) => Boolean(p.can_run));
  const canManage = canManageCloud();
  const webdavUrl = fullWebdavUrl();
  const syncAllBusy = _busyIds.has('sync-all');

  let primaryBtn = '';
  if (_activeTab === 'overview' && canManage) {
    primaryBtn = hasRunnable
      ? String(
          html`<button
            type="button"
            class="sy-btn is-primary"
            data-sy-act="sync-all"
            title="${syncAllBusy ? t('sy.status_syncing', 'Syncing') : t('sy.sync_all', 'Sync all')}"
            ${syncAllBusy ? raw('disabled') : raw('')}
          >
            ${t('sy.sync_all', 'Sync all')}
          </button>`
        )
      : String(
          html`<button type="button" class="sy-btn is-primary" data-sy-act="open-pair-sheet">
            ${t('sy.add_cloud_sync', '+ Add cloud sync')}
          </button>`
        );
  } else if (_activeTab === 'cloud' && canManage) {
    primaryBtn = String(
      html`<button type="button" class="sy-btn is-primary" data-sy-act="open-pair-sheet">
        ${t('sy.add_cloud_sync', '+ Add cloud sync')}
      </button>`
    );
  } else if (_activeTab === 'devices') {
    primaryBtn = String(
      html`<button type="button" class="sy-btn is-primary" data-sy-copy="${webdavUrl}">
        ${t('sy.copy_url', 'Copy URL')}
      </button>`
    );
  }

  slot.innerHTML = html`
    <button
      type="button"
      class="sy-btn"
      data-sy-act="refresh"
      title="${t('sy.refresh_tip', 'Refresh sync status')}"
      ${_loading ? raw('disabled') : raw('')}
    >
      ${t('sy.refresh', 'Refresh')}
    </button>
    ${raw(primaryBtn)}
  `;
}

function renderTabs() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const bar = /** @type {HTMLElement | null} */ (win.querySelector('#sy-tablist'));
  if (!bar) return;

  const conflictCount = Number(_overview?.conflict_count || 0);
  const cloudCount = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs.length : 0;
  const devCount = Array.isArray(_overview?.devices?.syncthing?.computers)
    ? _overview.devices.syncthing.computers.length
    : 0;

  /** @type {Array<{id: SyncTab, label: string, count?: number, alert?: boolean}>} */
  const items = [
    { id: 'overview', label: t('sy.tab_overview', 'Overview') },
    { id: 'cloud', label: t('sy.tab_cloud_short', 'Cloud'), count: cloudCount },
    { id: 'devices', label: t('sy.tab_devices', 'Devices'), count: devCount },
    { id: 'conflicts', label: t('sy.tab_conflicts', 'Conflicts'), count: conflictCount, alert: conflictCount > 0 },
  ];

  bar.innerHTML = html`${items.map((item) => {
    const selected = _activeTab === item.id;
    return html`<button
      type="button"
      role="tab"
      id="sy-tab-${item.id}"
      class="sy-tab"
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

  if (!_stopSideScroll) {
    _stopSideScroll = watchSideScroll(bar);
  }
}

function renderSheet() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const host = /** @type {HTMLElement | null} */ (win.querySelector('#sy-sheet-host'));
  if (!host) return;

  if (!_sheet) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }

  const s = _sheet;
  const remotes = Array.isArray(_overview?.configured_remotes) ? _overview.configured_remotes : [];
  const title =
    s.mode === 'edit' ? t('sy.sheet_edit_title', 'Edit cloud sync') : t('sy.sheet_add_title', 'Add cloud sync');

  const nameField = uiField({
    id: 'sy-f-name',
    label: t('sy.sheet_name', 'Pair name'),
    control: html`<input
      id="sy-f-name"
      class="sy-input"
      type="text"
      name="name"
      maxlength="80"
      required
      value="${s.name}"
      placeholder="${t('sy.sheet_name_ph', 'Documents')}"
    />`,
  });

  const localField = uiField({
    id: 'sy-f-local',
    label: t('sy.sheet_local', 'Folder on this NAS'),
    control: html`<input
      id="sy-f-local"
      class="sy-input"
      type="text"
      name="local"
      required
      value="${s.local}"
      placeholder="${t('sy.sheet_local_ph', '/mnt/user/documents')}"
    />`,
  });

  const remoteField = uiField({
    id: 'sy-f-remote',
    label: t('sy.sheet_remote', 'Cloud folder'),
    hint: t('sy.sheet_remote_hint', 'Format: remote:folder (from your configured cloud accounts).'),
    control: html`<input
      id="sy-f-remote"
      class="sy-input"
      type="text"
      name="remote"
      list="sy-remote-datalist"
      required
      value="${s.remote}"
      placeholder="${t('sy.sheet_remote_ph', 'gdrive:Docs')}"
    />`,
  });

  const curHours = Math.max(1, Math.min(168, Number(s.every_hours || 6)));
  /** @type {Array<[number, string]>} */
  const scheduleOpts = [
    [1, t('sy.sheet_every_1h', 'Every hour')],
    [4, t('sy.sheet_every_4h', 'Every 4 hours')],
    [6, t('sy.sheet_every_6h', 'Every 6 hours')],
    [12, t('sy.sheet_every_12h', 'Every 12 hours')],
    [24, t('sy.sheet_every_24h', 'Every day')],
  ];
  if (!scheduleOpts.some(([hrs]) => hrs === curHours)) {
    scheduleOpts.push([
      curHours,
      t('sy.schedule_hours', '{n, plural, one {Every # hour} other {Every # hours}}', { n: curHours }),
    ]);
    scheduleOpts.sort((a, b) => a[0] - b[0]);
  }

  const scheduleField = uiField({
    id: 'sy-f-every',
    label: t('sy.sheet_schedule', 'Schedule'),
    control: html`<select id="sy-f-every" class="sy-select" name="every_hours">
      ${scheduleOpts.map(
        ([hrs, label]) => html`<option value="${hrs}" ${curHours === hrs ? raw('selected') : raw('')}>${label}</option>`
      )}
    </select>`,
  });

  host.hidden = false;
  host.innerHTML = html`<div
    class="sy-sheet"
    role="dialog"
    aria-modal="true"
    aria-labelledby="sy-sheet-title"
  >
    <div class="sy-sheet-head">
      <div>
        <h2 id="sy-sheet-title" class="sy-sheet-title">${title}</h2>
        <p class="sy-muted">${t('sy.sheet_sub', 'Keep a folder on this NAS in sync with a cloud drive. New pairs preview changes first.')}</p>
      </div>
      <button
        type="button"
        class="sy-icon-btn"
        data-sy-act="close-sheet"
        aria-label="${t('sy.sheet_close', 'Close panel')}"
      >
        ${svgIcon('close')}
      </button>
    </div>

    <form id="sy-pair-form" class="sy-sheet-form">
      <div class="sy-sheet-body">
        ${s.error ? html`<p class="sy-inline-warn" role="alert">${s.error}</p>` : ''}

        <div class="sy-sheet-group">
          <span class="sy-sheet-label">${t('sy.sheet_provider', 'Cloud provider')}</span>
          <div class="sy-chips" role="group" aria-label="${t('sy.sheet_provider', 'Cloud provider')}">
            ${PROVIDERS.map(
              (p) => html`<button
                type="button"
                class="sy-chip"
                data-sy-provider="${p.id}"
                aria-pressed="${s.provider === p.id ? 'true' : 'false'}"
              >
                ${p.label()}
              </button>`
            )}
          </div>
        </div>

        ${raw(nameField)}

        <div class="sy-local-row">
          ${raw(localField)}
          <button type="button" class="sy-btn" data-sy-act="browse-local">
            ${t('sy.sheet_browse', 'Browse…')}
          </button>
        </div>

        ${raw(remoteField)}
        <datalist id="sy-remote-datalist">
          ${remotes.map((/** @type {any} */ r) => html`<option value="${`${r.name}:`}"></option>`)}
        </datalist>

        <div class="sy-sheet-info">
          ${svgIcon('two-way')}
          <p>${t('sy.sheet_direction_note', 'Two-way sync: changes sync in both directions, and conflicting edits are never silently overwritten.')}</p>
        </div>

        ${raw(scheduleField)}

        <p class="sy-muted">${t('sy.sheet_preview_note', 'Kiboto previews the first run before copying or deleting any files.')}</p>
        <button type="button" class="sy-link" data-sy-act="add-remote">
          ${t('sy.sheet_need_remote', 'Connect a new cloud account')} ›
        </button>
      </div>

      <div class="sy-sheet-foot">
        <button
          type="button"
          class="sy-btn"
          data-sy-act="close-sheet"
          title="${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.sheet_cancel', 'Cancel')}"
          ${s.saving ? raw('disabled') : raw('')}
        >
          ${t('sy.sheet_cancel', 'Cancel')}
        </button>
        <button
          type="submit"
          class="sy-btn is-primary"
          title="${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.sheet_save', 'Save pair')}"
          ${s.saving ? raw('disabled') : raw('')}
        >
          ${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.sheet_save', 'Save pair')}
        </button>
      </div>
    </form>
  </div>`;
}

function renderPanels() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const body = win.querySelector('#sy-body');
  if (!body) return;

  const errorBanner = _errorMsg
    ? html`<div class="sy-callout" role="alert">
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
  renderHeaderActions();
  renderTabs();
  renderPanels();
  renderSheet();
}

/** @param {SyncTab} tab @param {boolean} [focusTab] */
function setTab(tab, focusTab = false) {
  _activeTab = normalizeTab(tab);
  renderHeaderActions();
  renderTabs();
  renderPanels();
  if (focusTab) {
    const btn = document.getElementById(`sy-tab-${_activeTab}`);
    btn?.focus();
  }
}

/** @param {string} providerId */
function remotePrefixFor(providerId) {
  const entry = PROVIDERS.find((p) => p.id === providerId) || PROVIDERS[0];
  const remotes = Array.isArray(_overview?.configured_remotes) ? _overview.configured_remotes : [];
  const matched = remotes.find((/** @type {any} */ r) => entry.types.includes(String(r.type || '').toLowerCase()));
  return matched?.name ? `${matched.name}:` : entry.prefix;
}

function detachSheetEsc() {
  if (_sheetEscHandler) {
    document.removeEventListener('keydown', _sheetEscHandler);
    _sheetEscHandler = null;
  }
}

function attachSheetEsc() {
  if (_sheetEscHandler) return;
  _sheetEscHandler = (e) => {
    if (e.key === 'Escape' && _sheet) {
      e.preventDefault();
      closePairSheet(true);
    }
  };
  document.addEventListener('keydown', _sheetEscHandler);
}

/** @param {string} fallbackSel */
function restoreSheetFocus(fallbackSel) {
  const win = document.getElementById(WIN_ID);
  if (_sheetOpener && _sheetOpener.isConnected) {
    _sheetOpener.focus();
  } else if (win) {
    const fallback = /** @type {HTMLElement | null} */ (
      (fallbackSel ? win.querySelector(fallbackSel) : null) ||
      win.querySelector('#sy-top-actions .sy-btn.is-primary') ||
      win.querySelector(`#sy-tab-${_activeTab}`)
    );
    fallback?.focus();
  }
  _sheetOpener = null;
  _sheetOpenerSel = '';
}

/** @param {any} [pair] @param {HTMLElement | null} [opener] */
function openPairSheet(pair = null, opener = null) {
  if (!canManageCloud()) return;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  _sheetOpener = opener || active;
  if (pair) {
    const rtype = String(pair.remote_type || '').toLowerCase();
    const matchedProv = PROVIDERS.find((p) => p.types.includes(rtype))?.id || 'drive';
    const pid = String(pair.id || '');
    _sheetOpenerSel = pid ? `[data-sy-edit-pair="${pid}"]` : '';
    _sheet = {
      mode: 'edit',
      id: pid,
      provider: matchedProv,
      name: String(pair.name || ''),
      local: String(pair.local_path || ''),
      remote: String(pair.remote_path || ''),
      every_hours: Number(pair.every_hours || 6),
      saving: false,
      error: '',
    };
  } else {
    _sheetOpenerSel = '[data-sy-act="open-pair-sheet"]';
    _sheet = {
      mode: 'add',
      id: '',
      provider: 'drive',
      name: '',
      local: '',
      remote: remotePrefixFor('drive'),
      every_hours: 6,
      saving: false,
      error: '',
    };
  }
  attachSheetEsc();
  renderSheet();
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-name'));
  input?.focus();
}

/** @param {boolean} [shouldRestoreFocus] */
function closePairSheet(shouldRestoreFocus = true) {
  if (!_sheet) return;
  const fallbackSel = _sheetOpenerSel;
  _sheet = null;
  detachSheetEsc();
  renderSheet();
  if (shouldRestoreFocus) {
    restoreSheetFocus(fallbackSel);
  }
}

function syncSheetFieldsFromDom() {
  if (!_sheet) return;
  const form = /** @type {HTMLFormElement | null} */ (document.getElementById('sy-pair-form'));
  if (!form) return;
  const fd = new FormData(form);
  _sheet.name = String(fd.get('name') || '');
  _sheet.local = String(fd.get('local') || '');
  _sheet.remote = String(fd.get('remote') || '');
  _sheet.every_hours = Number(fd.get('every_hours') || _sheet.every_hours || 6);
}

async function submitPairSheet() {
  if (!_sheet || _sheet.saving) return;
  syncSheetFieldsFromDom();
  const name = _sheet.name.trim();
  const local = _sheet.local.trim();
  const remote = _sheet.remote.trim();
  const everyHours = Math.max(1, Math.min(168, Number(_sheet.every_hours || 6)));
  if (!name || !local || !remote) {
    _sheet.error = t('sy.sheet_req_fields', 'Enter a name, NAS folder, and cloud folder.');
    renderSheet();
    return;
  }

  _sheet.saving = true;
  _sheet.error = '';
  renderSheet();

  try {
    await api.put('/api/sync/pairs', {
      id: _sheet.mode === 'edit' && _sheet.id ? _sheet.id : slugify(name),
      new: _sheet.mode === 'add',
      name,
      local,
      remote,
      every_hours: everyHours,
    });
    if (!isOpen()) return;
    const fallbackSel = _sheetOpenerSel;
    closePairSheet(false);
    showToast(t('sy.sheet_saved', 'Sync pair saved'), 'success');
    await loadOverview();
    if (isOpen()) restoreSheetFocus(fallbackSel);
  } catch (err) {
    if (!isOpen() || !_sheet) return;
    _sheet.saving = false;
    _sheet.error = (err && /** @type {any} */ (err).message) || t('sy.sheet_save_failed', 'Could not save sync pair.');
    renderSheet();
  }
}

async function loadOverview() {
  const seq = ++_overviewSeq;
  _loading = true;
  if (!_overview) renderPanels();
  renderHeaderActions();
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

async function triggerSyncAll() {
  if (_busyIds.has('sync-all') || !canManageCloud()) return;
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const runnable = pairs.filter((/** @type {any} */ p) => Boolean(p.can_run));
  if (!runnable.length) {
    showToast(t('sy.sync_all_none', 'No active sync pairs are ready to run right now.'), 'info');
    return;
  }
  _busyIds.add('sync-all');
  renderHeaderActions();
  let started = 0;
  try {
    for (const p of runnable) {
      await api.post(`/api/sync-hub/pairs/${encodeURIComponent(String(p.id))}/run`, {});
      started += 1;
    }
    if (!isOpen()) return;
    showToast(
      t('sy.sync_all_started', '{n, plural, one {Started # sync pair} other {Started # sync pairs}}', { n: started }),
      'success'
    );
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.run_failed', 'Could not start sync.');
    renderPanels();
  } finally {
    _busyIds.delete('sync-all');
    if (isOpen()) renderHeaderActions();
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
  _sheet = null;
  _sheetOpener = null;
  _sheetOpenerSel = '';
  detachSheetEsc();
  _stopSideScroll?.();
  _stopSideScroll = null;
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

  win.addEventListener('submit', (e) => {
    const form = e.target instanceof HTMLFormElement ? e.target : null;
    if (form && form.id === 'sy-pair-form') {
      e.preventDefault();
      void submitPairSheet();
    }
  });

  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target instanceof HTMLElement ? e.target : null);
    if (!target) return;

    if (target.id === 'sy-sheet-host' && _sheet) {
      closePairSheet();
      return;
    }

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

    const provEl = target.closest('[data-sy-provider]');
    if (provEl && _sheet) {
      syncSheetFieldsFromDom();
      const pid = provEl.getAttribute('data-sy-provider') || 'drive';
      const oldPrefix = remotePrefixFor(_sheet.provider);
      _sheet.provider = pid;
      const trimmed = _sheet.remote.trim();
      if (!trimmed || trimmed === oldPrefix || PROVIDERS.some((p) => p.prefix === trimmed)) {
        _sheet.remote = remotePrefixFor(pid);
      }
      renderSheet();
      const nextChip = /** @type {HTMLElement | null} */ (win.querySelector(`[data-sy-provider="${pid}"]`));
      nextChip?.focus();
      return;
    }

    const editEl = /** @type {HTMLElement | null} */ (target.closest('[data-sy-edit-pair]'));
    if (editEl) {
      const pid = editEl.getAttribute('data-sy-edit-pair') || '';
      const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
      const found = pairs.find((/** @type {any} */ p) => String(p.id) === pid);
      if (found) openPairSheet(found, editEl);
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

    const actEl = /** @type {HTMLElement | null} */ (target.closest('[data-sy-act]'));
    const act = actEl?.getAttribute('data-sy-act');
    if (act === 'refresh') {
      void loadOverview();
    } else if (act === 'sync-all') {
      void triggerSyncAll();
    } else if (act === 'open-pair-sheet') {
      openPairSheet(null, actEl);
    } else if (act === 'close-sheet') {
      closePairSheet();
    } else if (act === 'browse-local' && _sheet) {
      const input = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-local'));
      /** @type {any} */ (window).openFolderBrowser?.(input?.value || '/mnt/user/', (/** @type {string} */ path) => {
        if (input) input.value = path;
        if (_sheet) _sheet.local = path;
      });
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderPanels();
    } else if (act === 'add-remote') {
      if (canManageCloud()) {
        KibotoEventBus.emit?.('app:open', { id: 'cloud-remote' });
      }
    } else if (act === 'open-cloud-settings') {
      if (canManageCloud()) {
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
        <header class="sy-top">
          <div class="sy-top-row">
            <div class="sy-title-block">
              <h1 class="sy-h1" data-i18n="sy.title">${appTitle()}</h1>
              <p class="sy-subtitle" data-i18n="sy.subtitle">${t('sy.subtitle', 'Keep your folders up to date across phones, laptops, and cloud drives.')}</p>
            </div>
            <div id="sy-top-actions" class="sy-top-actions"></div>
          </div>
          <div id="sy-tablist" class="sy-tabs" role="tablist" aria-label="${t('sy.tabs_nav', 'Sync sections')}"></div>
        </header>
        <div id="sy-body" class="sy-body"></div>
        <div id="sy-sheet-host" class="sy-sheet-backdrop" hidden></div>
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
