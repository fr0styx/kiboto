/**
 * Built-in native Sync app — Kiboto canvas design language (Jobs.webp + ActivityHousehold.webp).
 * Unified hub for Cloud Sync (rclone pairs & cloud remotes), Device Sync (Syncthing paired
 * devices & WebDAV access), side-by-side Conflict Resolution, Dry-Run Previews, Run History,
 * Bandwidth & Quiet-Hours limits, and Remote Connection Testing — spindown-safe on overview.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDateTime, formatNumber, formatPercent, formatTime, toDate } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { canOpen, currentUser } from '../../route-access.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { uiField } from '../../ui/primitives.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { updateSyncTopbar } from '../sync-topbar.js';
import '../../styles/sync-lazy.css';
import { attachFilterChipBar, attachMobileCardTables } from '../../ui/mobile-primitives.js';
import * as syspeed from './sync-speed.js';

await loadTexts('sync');
addLateIcons();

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
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  chevron: 'M6 9l6 6 6-6',
};

/** @type {ReadonlyArray<{ id: string, label: () => string, types: string[], prefix: string }>} */
const PROVIDERS = [
  { id: 'drive', label: () => 'Google Drive', types: ['drive'], prefix: 'gdrive:' },
  { id: 'onedrive', label: () => 'OneDrive', types: ['onedrive'], prefix: 'onedrive:' },
  { id: 'dropbox', label: () => 'Dropbox', types: ['dropbox'], prefix: 'dropbox:' },
  { id: 's3', label: () => t('sy.sheet_provider_s3', 'S3 / B2'), types: ['s3', 'b2'], prefix: 's3:' },
  { id: 'webdav', label: () => 'WebDAV', types: ['webdav'], prefix: 'webdav:' },
];

/** @type {ReadonlyArray<{ id: 'two-way' | 'push' | 'pull', label: () => string, desc: () => string }>} */
const DIRECTIONS = [
  {
    id: 'two-way',
    label: () => t('sy.dir_both_ways', 'Both ways'),
    desc: () =>
      t(
        'sy.sheet_direction_note',
        'Two-way sync: changes sync in both directions, and conflicting edits are never silently overwritten.'
      ),
  },
  {
    id: 'push',
    label: () => t('sy.dir_to_cloud', 'Copy to the cloud'),
    desc: () =>
      t(
        'sy.sheet_dir_push_note',
        'Copy to the cloud: mirrors the folder on this Kiboto up to the cloud. Changes here overwrite the cloud folder.'
      ),
  },
  {
    id: 'pull',
    label: () => t('sy.dir_to_kiboto', 'Copy to Kiboto'),
    desc: () =>
      t(
        'sy.sheet_dir_pull_note',
        'Copy to Kiboto: mirrors the cloud folder down to this Kiboto. Changes in the cloud overwrite the folder here.'
      ),
  },
];

/** @type {ReadonlyArray<{ id: string, label: () => string, patterns: readonly string[] }>} */
const IGNORE_PRESETS = [
  {
    id: 'macos',
    label: () => t('sy.preset_macos', 'macOS'),
    patterns: ['.DS_Store', '._*', '.Spotlight-V100'],
  },
  {
    id: 'windows',
    label: () => t('sy.preset_windows', 'Windows'),
    patterns: ['Thumbs.db', 'desktop.ini'],
  },
  {
    id: 'os',
    label: () => t('sy.preset_os_junk', 'OS junk'),
    patterns: ['.DS_Store', 'Thumbs.db', 'desktop.ini', '._*'],
  },
  {
    id: 'dev',
    label: () => t('sy.preset_dev', 'Dev build dirs'),
    patterns: ['node_modules/**', '.git/**', '__pycache__/**', 'dist/**'],
  },
  {
    id: 'temp',
    label: () => t('sy.preset_temp', 'Temp files'),
    patterns: ['*.tmp', '~*', '*.part', '*.crdownload', '~$*'],
  },
];

/** @type {readonly number[]} */
const BW_PRESETS = [0, 2, 5, 10, 25];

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
/** @type {Set<string>} */
let _expandedPreviews = new Set();
/** @type {Set<string>} */
let _expandedRuns = new Set();
/** @type {any[]} */
let _historyRuns = [];
let _historyLoaded = false;
let _historyLoading = false;
let _historySeq = 0;
let _historyPairFilter = '';
/** @type {any} */
let _phoneBackup = null;
let _phoneBackupLoaded = false;
let _phoneBackupError = '';
/** @type {any} */
let _friendsFolders = null;
let _friendsLoaded = false;
let _friendsForbidden = false;
let _friendsError = '';
let _extrasLoading = false;
let _extrasSeq = 0;
// while a pair runs: the overview again every few seconds, for its speed (later-sync)
let _speedTimer = 0;
let _deviceSheetSeq = 0;
let _testRemoteSeq = 0;
/** @type {(() => void) | null} */
let _stopSideScroll = null;
/** @type {(() => void) | null} */
let _stopCardTables = null;

/**
 * @typedef {{
 *   kind: 'pair',
 *   mode: 'add' | 'edit',
 *   id: string,
 *   provider: string,
 *   name: string,
 *   local: string,
 *   remote: string,
 *   direction: 'two-way' | 'push' | 'pull',
 *   conflict_policy: 'keep_both' | 'newer' | 'keep_nas' | 'keep_remote',
 *   every_hours: number,
 *   max_delete: number,
 *   ignoreText: string,
 *   testingRemote: boolean,
 *   testedRemote: string,
 *   testResult: any,
 *   saving: boolean,
 *   error: string,
 * }} PairSheetState
 * @typedef {{
 *   kind: 'bandwidth',
 *   limit_mb_s: string,
 *   quiet_enabled: boolean,
 *   quiet_start: string,
 *   quiet_end: string,
 *   saving: boolean,
 *   error: string,
 * }} BandwidthSheetState
 * @typedef {{
 *   kind: 'device',
 *   device_id: string,
 *   name: string,
 *   selectedFolders: Set<string>,
 *   availableFolders: Array<{ path: string, label: string, state?: string }>,
 *   nasDeviceId: string,
 *   loadingFolders: boolean,
 *   saving: boolean,
 *   error: string,
 * }} DeviceSheetState
 * @typedef {PairSheetState | BandwidthSheetState | DeviceSheetState} SheetState
 */
/** @type {SheetState | null} */
let _sheet = null;
/** @type {HTMLElement | null} */
let _sheetOpener = null;
let _sheetOpenerSel = '';
/** @type {((e: KeyboardEvent) => void) | null} */
let _sheetEscHandler = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function sheetTitleText() {
  if (!_sheet) return appTitle();
  if (_sheet.kind === 'bandwidth') return t('sy.bw_title', 'Speed limit & quiet hours');
  if (_sheet.kind === 'device') return t('sy.pair_device_title', 'Pair a computer or device');
  return _sheet.id ? t('sy.edit_pair', 'Edit') : t('sy.add_cloud_sync', '+ Add cloud sync');
}

function openSyncMoreSheet() {
  const canManage = canManageCloud();
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const allPaused = pairs.length > 0 && pairs.every((p) => p.paused);
  const bw = _overview?.bandwidth || null;
  const items = [];
  if (canManage) {
    items.push({
      id: 'sync-bw',
      label: bandwidthButtonLabel(bw),
      iconHref: '#i-sliders',
      onClick: () => openBandwidthSheet(null),
    });
    if (pairs.length > 0) {
      items.push({
        id: 'sync-pause-all',
        label: allPaused ? t('sy.resume_all', 'Resume all') : t('sy.pause_all', 'Pause all'),
        iconHref: '#i-clock',
        onClick: () => void triggerPauseAllToggle(),
      });
    }
  }
  items.push({
    id: 'sync-refresh',
    label: t('sy.refresh', 'Refresh'),
    iconHref: '#i-refresh',
    onClick: () => void loadOverview(),
  });
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: appTitle(), items });
  });
}

function openPairActionSheet(pair) {
  if (!pair) return;
  const id = String(pair.id || '');
  const canManage = canManageCloud();
  const isRunning = Boolean(pair.running) || pair.status === 'syncing';
  const items = [];
  if (canManage && pair.can_run && !isRunning) {
    items.push({
      id: 'pair-run',
      label: t('sy.sync_now', 'Sync now'),
      iconHref: '#i-sync',
      onClick: () => void triggerRun(id),
    });
  }
  if (canManage) {
    items.push({
      id: 'pair-pause',
      label: pair.paused ? t('sy.resume', 'Resume') : t('sy.pause', 'Pause'),
      iconHref: '#i-clock',
      onClick: () => void togglePause(id, !pair.paused),
    });
    if (!isRunning) {
      items.push({
        id: 'pair-preview',
        label: t('sy.preview', 'Preview'),
        iconHref: '#i-search',
        onClick: () => void triggerPreview(id),
      });
    }
  }
  items.push({
    id: 'pair-history',
    label: t('sy.history_btn', 'History'),
    iconHref: '#i-activity',
    onClick: () => {
      _historyPairFilter = id;
      setTab('cloud');
      void loadHistory(id);
    },
  });
  if (canManage) {
    items.push({
      id: 'pair-edit',
      label: t('sy.edit_pair', 'Edit'),
      iconHref: '#i-sliders',
      onClick: () => openPairSheet(pair, null),
    });
    items.push({
      id: 'pair-forget',
      label: t('sy.forget_pair', 'Remove'),
      iconHref: '#i-trash',
      destructive: true,
      onClick: () => confirmForgetPair(pair),
    });
  }
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({
      title: String(pair.name || appTitle()),
      subtitle: `${directionLabel(pair.direction)} · ${pairStatusLabel(pair.status)}`,
      items,
    });
  });
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  if (_sheet) {
    ps.setHeader({
      pageId: WIN_ID,
      title: sheetTitleText(),
      onBack: () => closeSheet(),
      actions: [],
    });
    return;
  }
  const canManage = canManageCloud();
  ps.setHeader({
    pageId: WIN_ID,
    title: appTitle(),
    onBack: null,
    primaryAction: canManage
      ? {
          label: t('sy.add_cloud_sync', '+ Add cloud sync'),
          onClick: () => openPairSheet(null, null),
        }
      : null,
    actions: [
      {
        id: 'sync-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('sy.more', 'More'),
        onClick: () => openSyncMoreSheet(),
      },
    ],
  });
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

function canManageDevices() {
  return Boolean(_overview?.capabilities?.can_manage_devices || _overview?.capabilities?.is_admin);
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

/** @param {string} text */
function parseIgnoreLines(text) {
  const seen = new Set();
  /** @type {string[]} */
  const out = [];
  for (const line of String(text || '').split(/\r?\n/)) {
    const p = line.trim();
    if (p && !seen.has(p)) {
      seen.add(p);
      out.push(p);
    }
  }
  return out;
}

/** @param {string} val */
function normalizeHhMm(val) {
  const trimmed = String(val || '')
    .trim()
    .replace(/^(\d{2}:\d{2}):\d{2}$/, '$1');
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(trimmed) ? trimmed : '';
}

function isConfirmModalOpen() {
  const modal = document.getElementById('confirm-toast-modal');
  if (!modal || modal.hidden) return false;
  return modal.style.display !== 'none' && modal.style.opacity !== '0';
}

/** Why a pair stopped, in the reader's language where Kiboto knows the reason (its folder moved). */
function lastResultText(/** @type {any} */ pair) {
  if (pair.last_result_code === 'folder_moved')
    return t(
      'sy.folder_moved',
      'The folder on this Kiboto was moved, replaced or made a link, so this sync stopped. Put the folder back or choose it again, then preview it again.'
    );
  return pair.last_result;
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
  if (direction === 'push') return t('sy.dir_to_cloud', 'Copy to the cloud');
  if (direction === 'pull') return t('sy.dir_to_kiboto', 'Copy to Kiboto');
  return t('sy.dir_both_ways', 'Both ways');
}

/**
 * A folder on Kiboto in folder words: "/mnt/pool/Sam/Documents" -> "Sam › Documents".
 * The full path stays in the element's title.
 * @param {string} path
 */
export function friendlyLocal(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  if (parts[0] === 'mnt' && parts.length > 2) parts.splice(0, 2);
  return parts.join(' › ') || String(path || '');
}

/**
 * A cloud folder by its service's name: "b2:family-photos" -> "Backblaze B2 › family-photos".
 * @param {string} remote
 * @param {string} provider
 */
export function friendlyRemote(remote, provider) {
  const text = String(remote || '');
  const cut = text.indexOf(':');
  const where = cut >= 0 ? text.slice(cut + 1) : text;
  const name = String(provider || '').trim() || (cut >= 0 ? text.slice(0, cut) : '');
  return [name, ...where.split('/').filter(Boolean)].filter(Boolean).join(' › ');
}

/**
 * When something happened, short: "Today 23:06", "Yesterday 23:16", else date and time.
 * @param {number | null | undefined} ts seconds
 */
export function shortWhen(ts) {
  if (!ts) return t('sy.never', 'Never');
  const when = toDate(Number(ts) * 1000);
  if (!when) return t('sy.never', 'Never');
  const day = (/** @type {Date} */ d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  const now = new Date();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const time = formatTime(when);
  if (day(when) === day(now)) return t('sy.today_at', 'Today {time}', { time });
  if (day(when) === day(yesterday)) return t('sy.yesterday_at', 'Yesterday {time}', { time });
  return formatDateTime(when);
}

/**
 * What a run moved, in words: "3 up · 1 down · 2 removed".
 * @param {any} r
 */
export function changeWords(r) {
  const up = Number(r?.to_remote || 0);
  const down = Number(r?.to_local || 0);
  const del = Number(r?.delete_remote || 0) + Number(r?.delete_local || 0);
  const conf = Number(r?.conflicts || 0);
  const parts = [];
  if (up) parts.push(t('sy.changes_up', '{n} up', { n: formatNumber(up) }));
  if (down) parts.push(t('sy.changes_down', '{n} down', { n: formatNumber(down) }));
  if (del) parts.push(t('sy.changes_removed', '{n} removed', { n: formatNumber(del) }));
  if (conf) parts.push(t('sy.changes_conflicts', '{n} to check', { n: formatNumber(conf) }));
  return parts.join(' · ') || t('sy.changes_none', 'No changes');
}

/** @param {string} direction */
function directionArrow(direction) {
  if (direction === 'push') return '→';
  if (direction === 'pull') return '←';
  return '⇄';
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
  if (state === 'not_shared') return t('sy.dev_not_shared', 'Not shared');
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

/**
 * A computer's folders by their names (a folder id is swapped for its label when Kiboto knows it).
 * @param {any} c
 */
function computerFolders(c) {
  const known = Array.isArray(_overview?.devices?.syncthing?.folders) ? _overview.devices.syncthing.folders : [];
  const list = Array.isArray(c?.folders) ? c.folders : [];
  return list
    .map((/** @type {string} */ name) => known.find((/** @type {any} */ f) => f.id === name)?.label || name)
    .join(', ');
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

/** @param {any} bw */
function bandwidthButtonLabel(bw) {
  const limit = Number(bw?.limit_mb_s || 0);
  if (!limit || limit <= 0) return t('sy.speed_limit', 'Speed limit');
  const mb = formatNumber(limit);
  if (bw?.quiet_enabled && bw?.quiet_start && bw?.quiet_end) {
    return t('sy.speed_limit_quiet', 'Limit: {mb} MB/s ({start}–{end})', {
      mb,
      start: String(bw.quiet_start),
      end: String(bw.quiet_end),
    });
  }
  return t('sy.speed_limit_active', 'Limit: {mb} MB/s', { mb });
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
  const keepOther =
    c.source === 'device'
      ? t('sy.keep_device_copy', 'Keep the computer’s copy')
      : t('sy.keep_source_copy', 'Keep {source}’s copy', { source: sourceLabel });
  const keepOtherShort =
    c.source === 'device'
      ? t('sy.keep_device_short', 'Keep the computer’s')
      : t('sy.keep_source_short', 'Keep {source}’s', { source: sourceLabel });
  const folderWords = friendlyLocal(String(c.path || '').replace(/\/[^/]*$/, ''));

  return html`<article class="sy-need is-warn" data-conflict-id="${cid}">
    <div class="sy-need-top">
      <span class="sy-dot-ic">${svgIcon('alert')}</span>
      <div class="sy-need-text">
        <span class="sy-need-tag">${t('sy.conflict_tag', 'Conflict · {source}', { source: sourceLabel })}</span>
        <h3 class="sy-need-title">${c.filename}</h3>
        <p class="sy-need-sub" title="${c.path}">${c.pair_name} · ${folderWords}</p>
        <p class="sy-wide-only"><b>${t('sy.why_label', 'Why:')}</b> ${t('sy.conflict_why_plain', 'It was changed on Kiboto and on {source} since the last sync.', { source: sourceLabel })}</p>
        <p class="sy-wide-only"><b>${t('sy.todo_label', 'What to do:')}</b> ${t('sy.conflict_todo_plain', 'Pick the copy to keep, or keep both side by side. Kiboto never overwrites one silently.')}</p>
        <p class="sy-phone-only">${t('sy.conflict_short', 'Changed on Kiboto and on {source} since the last sync. Pick a copy, or keep both.', { source: sourceLabel })}</p>
      </div>
      ${
        withCompare
          ? ''
          : html`<div class="sy-need-acts">
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_both"
                title="${tip || t('sy.keep_both_tip', 'Keep both files side by side with a timestamped copy name')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                ${t('sy.keep_both', 'Keep both')}
              </button>
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_nas"
                title="${tip || t('sy.keep_kiboto_tip', 'Keep the copy on Kiboto and remove the other copy')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                <span class="sy-wide-only">${t('sy.keep_kiboto_copy', 'Keep Kiboto’s copy')}</span>
                <span class="sy-phone-only">${t('sy.keep_kiboto_short', 'Keep Kiboto’s')}</span>
              </button>
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_device"
                title="${tip || t('sy.keep_other_tip', 'Replace the copy on Kiboto with the other copy')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                <span class="sy-wide-only">${keepOther}</span>
                <span class="sy-phone-only">${keepOtherShort}</span>
              </button>
              <button type="button" class="sy-link sy-compare-link" data-sy-goto="conflicts">
                <span class="sy-wide-only">${t('sy.compare_copies', 'Compare copies')} ›</span>
                <span class="sy-phone-only">${t('sy.compare', 'Compare')}</span>
              </button>
            </div>`
      }
    </div>

    ${
      withCompare
        ? html`<div class="sy-compare-grid">
              <div class="sy-version-box">
                <div class="sy-version-head">
                  <strong>${t('sy.kiboto_copy', 'Kiboto’s copy')}</strong>
                </div>
                <dl class="sy-dl">
                  <dt>${t('sy.col_size', 'Size')}</dt>
                  <dd>${formatBytes(Number(nas.size || 0))}</dd>
                  <dt>${t('sy.col_modified', 'Modified')}</dt>
                  <dd>${fmtTimestamp(nas.mtime)}</dd>
                  <dt>${t('sy.col_path', 'Path')}</dt>
                  <dd title="${nas.path || c.path}">${friendlyLocal(nas.path || c.path)}</dd>
                </dl>
              </div>

              <div class="sy-version-box">
                <div class="sy-version-head">
                  <strong>${t('sy.source_copy', '{source}’s copy', { source: c.source_label ? sourceLabel : other.label || sourceLabel })}</strong>
                </div>
                <dl class="sy-dl">
                  <dt>${t('sy.col_size', 'Size')}</dt>
                  <dd>${formatBytes(Number(other.size || 0))}</dd>
                  <dt>${t('sy.col_modified', 'Modified')}</dt>
                  <dd>${fmtTimestamp(other.mtime)}</dd>
                  <dt>${t('sy.col_path', 'Path')}</dt>
                  ${
                    String(other.path || c.path || '').startsWith('/')
                      ? html`<dd title="${other.path || c.path}">${friendlyLocal(other.path || c.path)}</dd>`
                      : html`<dd><code class="sy-code">${other.path || c.path}</code></dd>`
                  }
                </dl>
              </div>
            </div>

            <div class="sy-need-acts-row">
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_both"
                title="${tip || t('sy.keep_both_tip', 'Keep both files side by side with a timestamped copy name')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                ${t('sy.keep_both', 'Keep both')}
              </button>
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_nas"
                title="${tip || t('sy.keep_kiboto_tip', 'Keep the copy on Kiboto and remove the other copy')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                <span class="sy-wide-only">${t('sy.keep_kiboto_copy', 'Keep Kiboto’s copy')}</span>
                <span class="sy-phone-only">${t('sy.keep_kiboto_short', 'Keep Kiboto’s')}</span>
              </button>
              <button
                type="button"
                class="sy-btn"
                data-sy-resolve="${cid}"
                data-sy-mode="keep_device"
                title="${tip || t('sy.keep_other_tip', 'Replace the copy on Kiboto with the other copy')}"
                ${disabled ? raw('disabled') : raw('')}
              >
                <span class="sy-wide-only">${keepOther}</span>
                <span class="sy-phone-only">${keepOtherShort}</span>
              </button>
            </div>`
        : ''
    }
  </article>`;
}

/** @param {Record<string, string[]>} files */
function renderSampleFiles(files) {
  const buckets = [
    ['to_remote', `↑ ${t('sy.preview_upload', 'Upload')}`],
    ['to_local', `↓ ${t('sy.preview_download', 'Download')}`],
    ['delete_remote', `✕ ${t('sy.preview_delete_remote', 'Delete on cloud')}`],
    ['delete_local', `✕ ${t('sy.preview_delete_local', 'Delete on Kiboto')}`],
    ['conflicts', `⚠ ${t('sy.preview_conflicts', 'Conflicts')}`],
  ];
  const populated = buckets
    .map(([key, label]) => ({
      key,
      label,
      items: Array.isArray(files?.[key]) ? files[key] : [],
    }))
    .filter((b) => b.items.length > 0);

  if (!populated.length) return '';
  return html`<div class="sy-sample-groups">
    ${populated.map((b) => {
      const shown = b.items.slice(0, 6);
      const extra = b.items.length - shown.length;
      return html`<div class="sy-sample-group">
        <span class="sy-sample-label">${b.label}</span>
        <div class="sy-sample-list">
          ${shown.map((f) => html`<code class="sy-code">${f}</code>`)}
          ${
            extra > 0
              ? html`<span class="sy-muted">${t('sy.preview_more_files', '{n, plural, one {+# more file} other {+# more files}}', { n: extra })}</span>`
              : ''
          }
        </div>
      </div>`;
    })}
  </div>`;
}

/** @param {any} pair */
function renderPreviewPanel(pair) {
  const p = pair.preview;
  if (!p || typeof p !== 'object') return '';
  const up = Number(p.to_remote || 0);
  const down = Number(p.to_local || 0);
  const del = Number(p.delete_remote || 0) + Number(p.delete_local || 0);
  const conf = Number(p.conflicts || 0);
  const total = up + down + del + conf;
  const files = p.files && typeof p.files === 'object' ? p.files : {};

  return html`<div class="sy-preview-box" data-sy-preview-box="${String(pair.id || '')}">
    <div class="sy-preview-head">
      <strong class="sy-preview-title">${t('sy.preview_heading', 'Dry-run preview')}</strong>
      ${p.first_run ? html`<span class="sy-dir-tag">${t('sy.preview_first_run', 'First sync (copies only, nothing deleted)')}</span>` : ''}
      ${p.at ? html`<span class="sy-muted">${fmtTimestamp(p.at)}</span>` : ''}
    </div>
    ${
      p.too_many_deletes
        ? html`<p class="sy-inline-warn" role="alert">
            ${t(
              'sy.preview_too_many_del',
              'Safety stop: more than {pct}% of files would be deleted. Review carefully before approving.',
              { pct: formatNumber(Number(pair.max_delete || 25)) }
            )}
          </p>`
        : ''
    }
    ${!p.ok && p.error ? html`<p class="sy-inline-warn" role="alert">${p.error}</p>` : ''}
    <div class="sy-preview-stats">
      <span class="sy-preview-stat">↑ ${t('sy.preview_upload', 'Upload')}: <b>${formatNumber(up)}</b></span>
      <span class="sy-preview-stat">↓ ${t('sy.preview_download', 'Download')}: <b>${formatNumber(down)}</b></span>
      <span class="sy-preview-stat ${del > 0 ? 'is-warn' : ''}">✕ ${t('sy.preview_delete', 'Delete')}: <b>${formatNumber(del)}</b></span>
      <span class="sy-preview-stat ${conf > 0 ? 'is-crit' : ''}">⚠ ${t('sy.preview_conflicts', 'Conflicts')}: <b>${formatNumber(conf)}</b></span>
    </div>
    ${total === 0 && p.ok ? html`<p class="sy-muted">${t('sy.preview_no_changes', 'Both sides are already in sync.')}</p>` : renderSampleFiles(files)}
  </div>`;
}

/** @param {any} pair @param {boolean} showFilters */
function renderPairRow(pair, showFilters) {
  const id = String(pair.id || '');
  const isBusy = _busyIds.has(`pair:${id}`);
  const isPreviewing = _busyIds.has(`preview:${id}`);
  const isApproving = _busyIds.has(`approve:${id}`);
  const anyBusy = isBusy || isPreviewing || isApproving;
  const canManage = canManageCloud();
  const isRunning = Boolean(pair.running) || pair.status === 'syncing';

  const runDisabled = anyBusy || !canManage || !pair.can_run;
  const runTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : pair.paused
      ? t('sy.tip_resume_first', 'Resume this pair before running a sync.')
      : pair.state !== 'active'
        ? t('sy.tip_preview_first', 'Preview and approve this pair before running.')
        : isRunning
          ? t('sy.tip_already_running', 'This pair is already syncing.')
          : t('sy.sync_now', 'Sync now');
  const pauseDisabled = anyBusy || !canManage;
  const pauseTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : pair.paused
      ? t('sy.resume_pair', 'Resume scheduled sync')
      : t('sy.pause_pair', 'Pause scheduled sync');
  const previewDisabled = anyBusy || !canManage || isRunning;
  const previewTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : isRunning
      ? t('sy.tip_already_running', 'This pair is already syncing.')
      : t('sy.preview_tip', 'Run a dry-run preview without changing any files');

  const canApprove = canManage && pair.state === 'previewed' && Boolean(pair.preview?.ok);
  const hasPreview = Boolean(pair.preview && typeof pair.preview === 'object');
  const previewOpen = hasPreview && _expandedPreviews.has(id);

  const pct = pairPercent(pair);
  const tone = pairRowTone(pair);
  const sTone = statusTone(pair.status);
  const filters = Array.isArray(pair.ignore_filters) ? pair.ignore_filters : [];
  const visibleFilters = filters.slice(0, 4);
  const hiddenFilters = filters.slice(4);
  const schedule = t('sy.schedule_hours', '{n, plural, one {Every # hour} other {Every # hours}}', {
    n: Number(pair.every_hours || 6),
  });
  const lastWhen = t('sy.last_sync_short', 'Last sync {when}', { when: shortWhen(pair.last_sync) });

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
        <span class="sy-path-word" title="${pair.local_path}">${friendlyLocal(pair.local_path)}</span>
        <span class="sy-arrow" aria-hidden="true">${directionArrow(pair.direction)}</span>
        <span class="sy-path-word" title="${pair.remote_path}">${friendlyRemote(pair.remote_path, pair.provider)}</span>
      </p>
      ${
        isRunning
          ? pct !== null
            ? html`<progress class="sy-progress" max="100" value="${pct}" aria-label="${pair.name}"></progress>`
            : html`<div class="sy-progress-indet" role="progressbar" aria-label="${pair.name}"><span></span></div>`
          : ''
      }
      ${isRunning ? html`<div class="syspeed-slot" data-sy-speed="${id}">${syspeed.liveHtml(pair.speed)}</div>` : ''}
      <div class="sy-status-line ${sTone}">
        <span class="sy-status-dot" aria-hidden="true"></span>
        <span class="sy-status-words">${pairStatusLabel(pair.status)}</span>
        <span aria-hidden="true">·</span>
        <span>${lastWhen}</span>
        <span aria-hidden="true">·</span>
        <span>${schedule}</span>
        ${
          hasPreview
            ? html`<button
                type="button"
                class="sy-link sy-preview-toggle"
                data-sy-toggle-preview="${id}"
                aria-expanded="${previewOpen ? 'true' : 'false'}"
              >
                ${previewOpen ? t('sy.preview_hide', 'Hide preview') : t('sy.preview_show', 'Show preview')}
              </button>`
            : ''
        }
      </div>
      ${
        showFilters && filters.length
          ? html`<div class="sy-filters" aria-label="${t('sy.ignore_filters', 'Selective sync ignore filters')}">
              <span class="sy-filter-label">${t('sy.skips', 'Skips:')}</span>
              ${visibleFilters.map((/** @type {string} */ f) => html`<code class="sy-filter-chip">${f}</code>`)}
              ${
                hiddenFilters.length
                  ? html`<span class="sy-filter-more" title="${hiddenFilters.join(', ')}">
                      ${t('sy.filters_more', '{n, plural, one {+# more} other {+# more}}', { n: hiddenFilters.length })}
                    </span>`
                  : ''
              }
            </div>`
          : ''
      }
      ${pair.last_result && pair.last_result !== 'ok' ? html`<p class="sy-inline-warn" role="status">${lastResultText(pair)}</p>` : ''}
      ${previewOpen ? renderPreviewPanel(pair) : ''}
    </div>
    <div class="sy-pair-acts">
      ${
        canApprove
          ? html`<button
              type="button"
              class="sy-btn is-primary"
              data-sy-approve="${id}"
              title="${t('sy.approve_tip', 'Enable this sync pair after reviewing the preview')}"
              ${anyBusy ? raw('disabled') : raw('')}
            >
              ${t('sy.approve_enable', 'Approve & enable')}
            </button>`
          : ''
      }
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
      <details class="sy-more-menu">
        <summary
          class="sy-btn sy-more-btn"
          title="${t('sy.more_for', 'More for {name}', { name: pair.name })}"
          aria-label="${t('sy.more_for', 'More for {name}', { name: pair.name })}"
        >
          ${svgIcon('more')}
        </summary>
        <div class="sy-more-pop">
          ${
            canManage
              ? html`<button
                  type="button"
                  class="sy-menu-item"
                  data-sy-preview="${id}"
                  title="${previewTip}"
                  ${previewDisabled ? raw('disabled') : raw('')}
                >
                  ${isPreviewing ? t('sy.previewing', 'Previewing…') : t('sy.preview', 'Preview')}
                </button>`
              : ''
          }
          <button type="button" class="sy-menu-item" data-sy-history="${id}">
            ${t('sy.history_btn', 'History')}
          </button>
          ${
            canManage
              ? html`<button type="button" class="sy-menu-item" data-sy-edit-pair="${id}">
                  ${t('sy.edit_pair', 'Edit')}
                </button>`
              : ''
          }
        </div>
      </details>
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

/** @param {string} st */
function historyStatusLabel(st) {
  if (st === 'ok') return t('sy.history_st_ok', 'Succeeded');
  if (st === 'blocked') return t('sy.history_st_blocked', 'Waiting');
  if (st === 'too_many_deletes') return t('sy.history_st_del', 'Safety stop');
  return t('sy.history_st_error', 'Failed');
}

/** @param {string} st */
function historyStatusTone(st) {
  if (st === 'ok') return 'is-ok';
  if (st === 'blocked' || st === 'too_many_deletes') return 'is-warn';
  return 'is-crit';
}

function renderHistoryCard() {
  const runs = Array.isArray(_historyRuns) ? _historyRuns : [];
  const pairs = Array.isArray(_overview?.cloud_pairs) ? _overview.cloud_pairs : [];
  const filterPair = _historyPairFilter
    ? pairs.find((/** @type {any} */ p) => String(p.id) === _historyPairFilter)
    : null;

  return html`<section id="sy-history-section" class="sy-card">
    <div class="sy-card-head">
      <div class="sy-card-head-left">
        <h2>${t('sy.history_heading', 'Recent runs')}</h2>
        <span class="sy-count">${formatNumber(runs.length)}</span>
        ${filterPair ? html`<span class="sy-dir-tag">${filterPair.name}</span>` : ''}
      </div>
      ${
        _historyPairFilter
          ? html`<button type="button" class="sy-link" data-sy-act="clear-history-filter">
              ${t('sy.history_show_all', 'Show all pairs')}
            </button>`
          : ''
      }
    </div>
    ${
      filterPair && runs.length
        ? syspeed.dayHtml(runs, { nowS: Date.now() / 1000, since: shortWhen(Date.now() / 1000 - 86400) })
        : ''
    }
    ${
      _historyLoading && !runs.length
        ? html`<p class="sy-muted sy-card-pad">${t('sy.history_loading', 'Loading run history…')}</p>`
        : !runs.length
          ? html`<p class="sy-muted sy-card-pad">${t('sy.history_empty', 'No sync runs or previews recorded yet.')}</p>`
          : html`<div class="kb-datatable-wrap sy-history-wrap">
              <table class="kb-datatable kb-datatable--compact">
                <thead>
                  <tr>
                    <th>${t('sy.history_col_pair', 'Pair')}</th>
                    <th>${t('sy.history_col_result', 'Result')}</th>
                    <th>${t('sy.history_col_changes', 'Changes')}</th>
                    <th class="is-end">${syspeed.averageHead()}</th>
                    <th class="is-end">${t('sy.history_col_moved', 'Moved')}</th>
                    <th class="is-end">${t('sy.history_col_when', 'When')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${runs.map((/** @type {any} */ r) => {
                    const rid = String(r.id || '');
                    const hasFiles = r.files && typeof r.files === 'object' && Object.keys(r.files).length > 0;
                    const hasDetail = Boolean(r.error || hasFiles || syspeed.hasSpeed(r.speed));
                    const isExpanded = hasDetail && _expandedRuns.has(rid);
                    return html`<tr>
                        <td class="is-strong">
                          ${r.pair_name || r.pair_id}
                          ${r.kind === 'preview' ? html` <span class="sy-dir-tag">${t('sy.history_kind_preview', 'Preview')}</span>` : ''}
                        </td>
                        <td>
                          <span class="sy-status-line ${historyStatusTone(r.status)}">
                            <span class="sy-status-dot" aria-hidden="true"></span>
                            <span class="sy-status-words">${historyStatusLabel(r.status)}</span>
                          </span>
                          ${
                            hasDetail
                              ? html`<button
                                  type="button"
                                  class="sy-link sy-run-detail"
                                  data-sy-run-detail="${rid}"
                                  aria-expanded="${isExpanded ? 'true' : 'false'}"
                                >
                                  ${isExpanded ? t('sy.history_details_hide', 'Hide') : t('sy.history_details_show', 'Details')}
                                </button>`
                              : ''
                          }
                        </td>
                        <td class="is-mono">${changeWords(r)}</td>
                        <td class="is-mono is-end">${syspeed.averageCell(r)}</td>
                        <td class="is-mono is-end">${formatBytes(Number(r.bytes_transferred || 0))}</td>
                        <td class="is-dim is-end">${shortWhen(r.finished_at || r.started_at)}</td>
                      </tr>
                      ${
                        isExpanded
                          ? html`<tr class="sy-hist-detail-row">
                              <td colspan="6">
                                <div class="sy-hist-detail">
                                  ${r.error ? html`<p class="sy-inline-warn">${r.error}</p>` : ''}
                                  ${syspeed.runDetailHtml(r)}
                                  ${hasFiles ? renderSampleFiles(r.files) : ''}
                                </div>
                              </td>
                            </tr>`
                          : ''
                      }`;
                  })}
                </tbody>
              </table>
            </div>`
    }
  </section>`;
}

function renderSpindownNote() {
  return html`<aside class="sy-know">
    ${svgIcon('moon')}
    <p>${t('sy.sleep_note', 'A sync that needs a sleeping drive waits for it. Kiboto never wakes a drive just to sync.')}</p>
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
          ${t('sy.stat_pairs_sub', '{n, plural, one {# sync pair} other {# sync pairs}}', { n: pairs.length })}
        </p>
        ${
          remotes.length
            ? html`<ul class="sy-list">
                ${remotes.map(
                  (/** @type {any} */ r) => html`<li class="sy-row">
                    <div class="sy-row-main" title="${r.name}">
                      <span class="sy-row-title">${r.provider || r.name}</span>
                      <span class="sy-row-sub">${r.owner || r.name}</span>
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
        <h2>${t('sy.rail_computers_title', 'Computers that sync')}</h2>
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
                      ${computerFolders(c) || t('sy.no_folders_yet', 'No folders yet')}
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
        <span class="sy-muted">${t('sy.open_folders_hint', 'Open your folders in Finder, File Explorer or a phone’s Files app with this address:')}</span>
        <div class="sy-rail-copy">
          <code class="sy-code" title="${webdavUrl}">${webdavUrl}</code>
          <button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">
            ${t('sy.copy', 'Copy')}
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
  const webdavUrl = fullWebdavUrl();

  return html`<div class="sy-canvas">
    <div class="sy-main">
      <details class="sy-phone-webdav">
        <summary class="sy-phone-webdav-sum">
          <span>${t('sy.open_folders_phone', 'Open folders in a phone’s Files app')}</span>
          ${svgIcon('chevron')}
        </summary>
        <div class="sy-phone-webdav-body">
          <span class="sy-muted">${t('sy.open_folders_hint', 'Open your folders in Finder, File Explorer or a phone’s Files app with this address:')}</span>
          <div class="sy-rail-copy">
            <code class="sy-code" title="${webdavUrl}">${webdavUrl}</code>
            <button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">
              ${t('sy.copy', 'Copy')}
            </button>
          </div>
        </div>
      </details>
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
      ${renderHistoryCard()}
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
                    <div class="sy-row-main" title="${r.name}">
                      <span class="sy-row-title">${r.provider || r.name}</span>
                      <span class="sy-row-sub">${r.owner || r.name}</span>
                    </div>
                    <span class="sy-status-line ${r.is_mounted ? 'is-ok' : 'is-muted'}">
                      <span class="sy-status-dot" aria-hidden="true"></span>
                      <span class="sy-status-words">${r.is_mounted ? t('sy.remote_mounted', 'Mounted') : t('sy.remote_ready', 'Ready')}</span>
                    </span>
                  </li>`
                )}
              </ul>`
            : html`<p class="sy-muted sy-card-pad">${t('sy.no_remotes', 'No cloud accounts configured yet.')}</p>`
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
  const canPair = Boolean(st.running && st.connected && canManageDevices());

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
            <h2>${t('sy.computers_title', 'Laptop & desktop sync')}</h2>
            <p class="sy-muted">${t('sy.computers_desc', 'Keeps folders the same on Kiboto and on Mac, Windows and Linux computers. Uses Syncthing on each computer.')}</p>
          </div>
          <div class="sy-card-head-acts">
            <span class="sy-status-line ${stTone}">
              <span class="sy-status-dot" aria-hidden="true"></span>
              <span class="sy-status-words">${stStatus}</span>
            </span>
            ${
              canPair
                ? html`<button type="button" class="sy-btn is-primary" data-sy-act="open-pair-device-sheet">
                    ${t('sy.pair_computer_btn', 'Pair a computer')}
                  </button>`
                : ''
            }
            ${
              canOpen('shares', currentUser()) || canOpen('account', currentUser())
                ? html`<button type="button" class="sy-btn" data-sy-act="open-device-settings">
                    ${t('sy.manage_devices', 'Configure Syncthing')}
                  </button>`
                : ''
            }
          </div>
        </div>

        ${st.problem ? html`<p class="sy-inline-warn" role="status">${st.problem}</p>` : ''}

        ${
          st.device_id
            ? html`<div class="sy-copy-row">
                <span class="sy-copy-label">${t('sy.kiboto_id', 'This Kiboto’s ID')}</span>
                <code class="sy-code sy-code--wide">${st.device_id}</code>
                <button type="button" class="sy-btn" data-sy-copy="${st.device_id}">${t('sy.copy', 'Copy')}</button>
              </div>`
            : ''
        }

        <h3 class="sy-sub-heading">${t('sy.paired_computers', 'Paired computers')}</h3>
        ${
          computers.length
            ? html`<ul class="sy-list">
                ${computers.map((/** @type {any} */ c) => {
                  const did = String(c.id || '');
                  const unpairBusy = _busyIds.has(`device:${did}`);
                  return html`<li class="sy-row">
                    <div class="sy-row-main">
                      <span class="sy-row-title">${c.name}</span>
                      <span class="sy-row-sub">
                        ${[c.owner, computerFolders(c) || t('sy.no_shared_folders', 'No folders assigned')].filter(Boolean).join(' · ')}
                      </span>
                    </div>
                    <div class="sy-row-end">
                      <span class="sy-status-line ${deviceTone(c.state)}">
                        <span class="sy-status-dot" aria-hidden="true"></span>
                        <span class="sy-status-words">${deviceStateLabel(c.state)}</span>
                      </span>
                      ${
                        canPair
                          ? html`<button
                              type="button"
                              class="sy-btn is-ghost is-danger"
                              data-sy-unpair-device="${did}"
                              data-sy-device-name="${c.name}"
                              title="${t('sy.unpair_device', 'Unpair')}"
                              ${unpairBusy ? raw('disabled') : raw('')}
                            >
                              ${t('sy.unpair_device', 'Unpair')}
                            </button>`
                          : ''
                      }
                    </div>
                  </li>`;
                })}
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
                        <span class="sy-row-sub" title="${f.path}">${friendlyLocal(f.path)}</span>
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
            <p class="sy-muted">${t('sy.webdav_desc_plain', 'Open your Kiboto folders in Finder on a Mac, File Explorer on Windows, or the Files app on a phone.')}</p>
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
          <button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">${t('sy.copy', 'Copy')}</button>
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

      ${renderPhoneBackupSection()}
      ${renderFriendsSyncSection()}
    </div>
    ${renderRail('cloud')}
  </div>`;
}

function renderPhoneBackupSection() {
  const pb = _phoneBackup;
  const url = String(pb?.url || pb?.detected || '').trim();
  const done = Boolean(pb?.phone_done);
  const statusLabel = !_phoneBackupLoaded
    ? t('sy.loading', 'Loading…')
    : _phoneBackupError
      ? t('sy.pb_unavailable', 'Unavailable')
      : !url
        ? t('sy.pb_not_set', 'Not configured')
        : done
          ? t('sy.pb_active', 'Backing up')
          : t('sy.pb_ready', 'Ready to connect');
  const tone = _phoneBackupError ? 'is-muted' : url && done ? 'is-ok' : url ? 'is-info' : 'is-muted';

  return html`<section class="sy-card sy-card--padded" id="sy-phone-backup-card">
    <div class="sy-card-head">
      <div>
        <h2>${t('sy.pb_title', 'Phone photo backup')}</h2>
        <p class="sy-muted">${t('sy.pb_desc', 'Automatically backs up photos and videos from your phone to Kiboto via Immich.')}</p>
      </div>
      <div class="sy-card-head-acts">
        <span class="sy-status-line ${tone}">
          <span class="sy-status-dot" aria-hidden="true"></span>
          <span class="sy-status-words">${statusLabel}</span>
        </span>
        <button type="button" class="sy-btn" data-sy-act="open-phone-backup-settings">
          ${t('sy.pb_setup_btn', 'Open phone backup')}
        </button>
      </div>
    </div>
    ${
      _phoneBackupError
        ? html`<p class="sy-muted">${_phoneBackupError}</p>`
        : url
          ? html`<div class="sy-copy-row">
                <span class="sy-copy-label">${t('sy.pb_server_url', 'Immich URL')}</span>
                <code class="sy-code sy-code--wide">${url}</code>
                <button type="button" class="sy-btn" data-sy-copy="${url}">${t('sy.copy', 'Copy')}</button>
              </div>
              <p class="sy-muted sy-pb-hint">
                ${
                  pb?.sso
                    ? t(
                        'sy.pb_sso_hint',
                        'Sign-in with Kiboto is enabled — tap “Sign in with Kiboto” in the Immich app.'
                      )
                    : t(
                        'sy.pb_manual_hint',
                        'Open the Immich mobile app, enter this server URL, and turn on automatic backup.'
                      )
                }
              </p>`
          : html`<p class="sy-muted">${t('sy.pb_empty', 'Install Immich from the app catalog or set its address in Backups to back up phones here.')}</p>`
    }
  </section>`;
}

function renderFriendsSyncSection() {
  if (_friendsLoaded && _friendsForbidden) return '';
  const ff = _friendsFolders;
  const incoming = Array.isArray(ff?.incoming) ? ff.incoming : [];
  const syncPairs = Array.isArray(ff?.syncs) ? ff.syncs : [];
  const sharedOut = Array.isArray(ff?.shares) ? ff.shares : [];
  const isOn = Boolean(ff?.on);
  const statusLabel = !_friendsLoaded
    ? t('sy.loading', 'Loading…')
    : _friendsError
      ? t('sy.pb_unavailable', 'Unavailable')
      : !isOn
        ? t('sy.friends_off', 'Off')
        : t('sy.friends_pair_count', '{n, plural, one {# synced folder} other {# synced folders}}', {
            n: syncPairs.length,
          });
  const tone = !_friendsError && isOn && syncPairs.length > 0 ? 'is-ok' : 'is-muted';

  return html`<section class="sy-card sy-card--padded" id="sy-friends-sync-card">
    <div class="sy-card-head">
      <div>
        <h2>${t('sy.friends_title', 'Friends Sync pairs')}</h2>
        <p class="sy-muted">${t('sy.friends_desc', 'Folders kept in step with paired friends’ Kibotos over your private tunnel.')}</p>
      </div>
      <div class="sy-card-head-acts">
        <span class="sy-status-line ${tone}">
          <span class="sy-status-dot" aria-hidden="true"></span>
          <span class="sy-status-words">${statusLabel}</span>
        </span>
        <button type="button" class="sy-btn" data-sy-act="open-friends-settings">
          ${t('sy.friends_manage_btn', 'Manage Friends Sync')}
        </button>
      </div>
    </div>
    ${
      !_friendsLoaded
        ? html`<p class="sy-muted">${t('sy.loading', 'Loading…')}</p>`
        : _friendsError
          ? html`<p class="sy-muted">${_friendsError}</p>`
          : !isOn
            ? html`<p class="sy-muted">${t('sy.friends_disabled_hint', 'Friends’ Kiboto is turned off. Enable it in Away from home to sync shared folders with friends.')}</p>`
            : syncPairs.length
              ? html`<ul class="sy-friends-list">
                  ${syncPairs.map((/** @type {any} */ s) => {
                    const fid = String(s?.share || '');
                    const inc = incoming.find((/** @type {any} */ f) => String(f?.id || '') === fid);
                    const running = _busyIds.has(`fedsync:${fid}`) || Boolean(s?.running);
                    const dirLabel =
                      s?.direction === 'pull'
                        ? t('sy.friends_dir_pull', 'One-way copy here')
                        : t('sy.friends_dir_two', 'Two-way sync');
                    const target = s?.sub ? `${s.target} › ${s.sub}` : String(s?.target || '');
                    const disabled = !fid || running || Boolean(s?.stopped);
                    const tip = s?.stopped
                      ? t('sy.friends_stopped_tip', 'Stopped — review in Friends settings')
                      : running
                        ? t('sy.tip_running', 'Sync is running…')
                        : t('sy.friends_run_tip', 'Run this Friends Sync pair now');
                    const title = String(s?.name || inc?.name || inc?.folder || fid);
                    const boxName = String(s?.box || inc?.box || '');
                    return html`<li class="sy-friends-row" data-friend-sync-id="${fid}">
                      <div class="sy-friends-meta">
                        <strong>${title}</strong>
                        <span class="sy-muted">${boxName ? `${boxName} · ` : ''}${dirLabel}${target ? ` · ${target}` : ''}</span>
                      </div>
                      <button
                        type="button"
                        class="sy-btn"
                        data-sy-friend-run="${fid}"
                        title="${tip}"
                        ${disabled ? raw('disabled') : raw('')}
                      >
                        ${running ? t('sy.running', 'Syncing…') : t('sy.run_now', 'Sync now')}
                      </button>
                    </li>`;
                  })}
                </ul>`
              : html`<p class="sy-muted">
                  ${
                    sharedOut.length
                      ? t(
                          'sy.friends_no_incoming_sync',
                          'Sharing {n, plural, one {# folder} other {# folders}} out; no incoming folder sync pairs set up yet.',
                          { n: sharedOut.length }
                        )
                      : t(
                          'sy.friends_none',
                          'No Friends Sync pairs yet. Share or accept a folder in Friends’ Kiboto to keep it in step here.'
                        )
                  }
                </p>`
    }
  </section>`;
}

/** Picks the resolution keeping the most recently modified copy (`keep_nas` on tie). */
export function newerResolutionFor(c) {
  const nasMtime = Number(c?.nas_version?.mtime || 0);
  const otherMtime = Number(c?.other_version?.mtime || 0);
  return otherMtime > nasMtime ? 'keep_device' : 'keep_nas';
}

function renderConflictsTab() {
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];
  const canResolve = Boolean(_overview?.capabilities?.can_resolve_conflicts);
  const bulkBusy = _busyIds.has('conflicts-bulk-newer');
  const bulkDisabled = bulkBusy || !canResolve || !conflicts.length;
  const bulkTip = !canResolve
    ? t('sy.tip_no_resolve', 'You do not have permission to resolve conflicts.')
    : bulkBusy
      ? t('sy.tip_resolving', 'Resolving conflict…')
      : t(
          'sy.keep_newer_all_tip',
          'Resolve every pending conflict by keeping whichever copy was modified more recently.'
        );

  return html`<div class="sy-canvas">
    <div class="sy-main">
      ${
        !conflicts.length
          ? html`<section class="sy-empty">
              <h2 class="sy-empty-title">${t('sy.no_conflicts_title', 'No sync conflicts')}</h2>
              <p class="sy-muted">${t('sy.no_conflicts_plain', 'When a file is changed on Kiboto and somewhere else before they sync, it shows here so you can pick a copy.')}</p>
            </section>`
          : html`<section class="sy-needs-group">
              <div class="sy-needs-head sy-needs-head--actions">
                <div class="sy-needs-head-left">
                  <h2>${t('sy.conflicts_heading', 'Pending sync conflicts')}</h2>
                  <span class="sy-count">${formatNumber(conflicts.length)}</span>
                </div>
                <button
                  type="button"
                  class="sy-btn is-primary"
                  data-sy-act="resolve-all-newer"
                  title="${bulkTip}"
                  ${bulkDisabled ? raw('disabled') : raw('')}
                >
                  ${bulkBusy ? t('sy.tip_resolving', 'Resolving conflict…') : t('sy.keep_newer_all', 'Keep newer for all')}
                </button>
              </div>
              <p class="sy-muted">${t('sy.conflicts_plain', 'Look at each copy’s size and when it was changed, then keep one of them or both.')}</p>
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
  const pauseAllBusy = _busyIds.has('pause-all');
  const retryBusy = _busyIds.has('retry-failed');
  const allPaused = Boolean(_overview?.all_paused);
  const failedCount = Number(_overview?.failed_count || 0);
  const bw = _overview?.bandwidth || {};
  const hasBwLimit = Number(bw?.limit_mb_s || 0) > 0;

  const pauseAllDisabled = pauseAllBusy || !canManage || !pairs.length;
  const pauseAllTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : !pairs.length
      ? t('sy.pause_all_empty', 'Add a cloud sync pair first.')
      : allPaused
        ? t('sy.resume_all_tip', 'Resume all cloud sync pairs')
        : t('sy.pause_all_tip', 'Pause all cloud sync pairs');

  const bwDisabled = !canManage;
  const bwTip = !canManage
    ? t('sy.tip_no_perm', 'You do not have permission to change sync pairs.')
    : t('sy.speed_limit_tip', 'Configure cloud sync bandwidth speed limit and quiet hours');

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
      html`<button type="button" class="sy-btn" data-sy-copy="${webdavUrl}">
        ${t('sy.copy_address', 'Copy address')}
      </button>`
    );
  }

  slot.innerHTML = html`
    ${
      canManage && failedCount > 0
        ? html`<button
            type="button"
            class="sy-btn is-warn"
            data-sy-act="retry-failed"
            title="${t('sy.retry_failed_tip', 'Retry all active sync pairs whose last run failed')}"
            ${retryBusy ? raw('disabled') : raw('')}
          >
            ${t('sy.retry_failed', '{n, plural, one {Retry failed (#)} other {Retry failed (#)}}', { n: failedCount })}
          </button>`
        : ''
    }
    <button
      type="button"
      class="sy-btn sy-wide-only ${hasBwLimit ? 'is-accent' : ''}"
      data-sy-act="open-bw-sheet"
      title="${bwTip}"
      ${bwDisabled ? raw('disabled') : raw('')}
    >
      ${bandwidthButtonLabel(bw)}
    </button>
    <button
      type="button"
      class="sy-btn"
      data-sy-act="toggle-pause-all"
      title="${pauseAllTip}"
      ${pauseAllDisabled ? raw('disabled') : raw('')}
    >
      ${allPaused ? t('sy.resume_all', 'Resume all') : t('sy.pause_all', 'Pause all')}
    </button>
    <button
      type="button"
      class="sy-btn sy-wide-only"
      data-sy-act="refresh"
      title="${t('sy.refresh_tip', 'Refresh sync status')}"
      ${_loading ? raw('disabled') : raw('')}
    >
      ${t('sy.refresh', 'Refresh')}
    </button>
    ${raw(primaryBtn)}
    <details class="sy-more-menu sy-phone-only">
      <summary class="sy-btn sy-more-btn" title="${t('sy.more', 'More')}" aria-label="${t('sy.more', 'More')}">
        ${svgIcon('more')}
      </summary>
      <div class="sy-more-pop">
        <button type="button" class="sy-menu-item" data-sy-act="open-bw-sheet" title="${bwTip}" ${bwDisabled ? raw('disabled') : raw('')}>
          ${bandwidthButtonLabel(bw)}
        </button>
        <button type="button" class="sy-menu-item" data-sy-act="refresh" title="${t('sy.refresh_tip', 'Refresh sync status')}" ${_loading ? raw('disabled') : raw('')}>
          ${t('sy.refresh', 'Refresh')}
        </button>
      </div>
    </details>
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
    const chipBar = attachFilterChipBar(bar);
    _stopSideScroll = () => chipBar.destroy();
  }
}

/** @param {PairSheetState} s */
function renderPairSheetContent(s) {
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
    label: t('sy.sheet_local', 'Folder on this Kiboto'),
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

  const maxDelField = uiField({
    id: 'sy-f-maxdel',
    label: t('sy.sheet_max_delete', 'Max delete safety cap (%)'),
    hint: t(
      'sy.sheet_max_delete_hint',
      'Stops two-way sync if more than this percentage of files would be deleted (1–100).'
    ),
    control: html`<input
      id="sy-f-maxdel"
      class="sy-input"
      type="number"
      name="max_delete"
      min="1"
      max="100"
      value="${String(Math.max(1, Math.min(100, Number(s.max_delete || 25))))}"
    />`,
  });

  const policyOpts = [
    ['keep_both', t('sy.policy_keep_both', 'Keep both copies (.path1 / .path2)')],
    ['newer', t('sy.policy_newer', 'Keep newer file')],
    ['keep_nas', t('sy.policy_keep_nas', 'Always keep Kiboto’s copy')],
    ['keep_remote', t('sy.policy_keep_remote', 'Always keep cloud version')],
  ];
  const conflictField = uiField({
    id: 'sy-f-conflict',
    label: t('sy.sheet_conflict_policy', 'Conflict policy'),
    control: html`<select id="sy-f-conflict" class="sy-select" name="conflict_policy">
      ${policyOpts.map(
        ([val, label]) =>
          html`<option value="${val}" ${s.conflict_policy === val ? raw('selected') : raw('')}>${label}</option>`
      )}
    </select>`,
  });

  const ignoresField = uiField({
    id: 'sy-f-ignores',
    label: t('sy.sheet_ignores', 'Exclude patterns'),
    hint: t('sy.sheet_ignores_hint', 'One glob pattern per line (e.g. *.tmp, node_modules/**). Up to 50 rules.'),
    control: html`<textarea
      id="sy-f-ignores"
      class="sy-textarea"
      name="ignore_filters"
      rows="4"
      placeholder="${t('sy.sheet_ignores_ph', '*.tmp\n.DS_Store\nnode_modules/**')}"
    >${s.ignoreText}</textarea>`,
  });

  const curDirMeta = DIRECTIONS.find((d) => d.id === s.direction) || DIRECTIONS[0];
  const curPatterns = new Set(parseIgnoreLines(s.ignoreText));
  const testRes = s.testResult;
  const testDisabled = s.testingRemote || s.saving;

  return html`<div class="sy-sheet" role="dialog" aria-modal="true" aria-labelledby="sy-sheet-title">
    <div class="sy-sheet-head">
      <div>
        <h2 id="sy-sheet-title" class="sy-sheet-title">${title}</h2>
        <p class="sy-muted">${t('sy.sheet_sub', 'Keep a folder on this Kiboto in sync with a cloud drive. New pairs preview changes first.')}</p>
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

        <div class="sy-local-row">
          ${raw(remoteField)}
          <button
            type="button"
            class="sy-btn"
            data-sy-act="test-remote"
            title="${s.testingRemote ? t('sy.testing_remote', 'Testing…') : t('sy.test_remote_tip', 'Check that this cloud remote is reachable before saving')}"
            ${testDisabled ? raw('disabled') : raw('')}
          >
            ${s.testingRemote ? t('sy.testing_remote', 'Testing…') : t('sy.test_remote', 'Test connection')}
          </button>
        </div>
        <datalist id="sy-remote-datalist">
          ${remotes.map((/** @type {any} */ r) => html`<option value="${`${r.name}:`}"></option>`)}
        </datalist>

        ${
          testRes
            ? html`<div class="sy-test-result ${testRes.ok ? (testRes.will_create ? 'is-warn' : 'is-ok') : 'is-crit'}" role="status">
                <p class="sy-test-msg">
                  ${
                    testRes.ok
                      ? testRes.will_create
                        ? t(
                            'sy.test_ok_create',
                            'Connected — folder does not exist yet and will be created on first sync.'
                          )
                        : t('sy.test_ok_exists', 'Connected — remote folder found.')
                      : testRes.error
                  }
                </p>
                ${
                  Array.isArray(testRes.sample_dirs) && testRes.sample_dirs.length
                    ? html`<div class="sy-sample-dirs">
                        <span class="sy-muted">${t('sy.test_sample_dirs', 'Existing folders on this remote:')}</span>
                        <div class="sy-chips">
                          ${testRes.sample_dirs.map(
                            (/** @type {string} */ d) => html`<button
                              type="button"
                              class="sy-chip"
                              data-sy-pick-dir="${d}"
                            >
                              ${d}
                            </button>`
                          )}
                        </div>
                      </div>`
                    : ''
                }
              </div>`
            : ''
        }

        <div class="sy-sheet-group">
          <span class="sy-sheet-label">${t('sy.sheet_direction', 'Sync direction')}</span>
          <div class="sy-chips" role="group" aria-label="${t('sy.sheet_direction', 'Sync direction')}">
            ${DIRECTIONS.map(
              (d) => html`<button
                type="button"
                class="sy-chip"
                data-sy-direction="${d.id}"
                aria-pressed="${s.direction === d.id ? 'true' : 'false'}"
              >
                ${d.label()}
              </button>`
            )}
          </div>
        </div>

        <div class="sy-sheet-info">
          ${svgIcon(directionIcon(s.direction))}
          <p>${curDirMeta.desc()}</p>
        </div>

        ${s.direction === 'two-way' ? raw(conflictField) : ''}

        <div class="sy-sheet-two-col">
          ${raw(scheduleField)}
          ${raw(maxDelField)}
        </div>

        <div class="sy-sheet-group">
          <div class="sy-chips" role="group" aria-label="${t('sy.sheet_ignores', 'Exclude patterns')}">
            ${IGNORE_PRESETS.map((preset) => {
              const active = preset.patterns.every((pat) => curPatterns.has(pat));
              return html`<button
                type="button"
                class="sy-chip"
                data-sy-ignore-preset="${preset.id}"
                aria-pressed="${active ? 'true' : 'false'}"
              >
                ${preset.label()}
              </button>`;
            })}
          </div>
          ${raw(ignoresField)}
        </div>

        <p class="sy-muted">${t('sy.sheet_preview_note', 'Kiboto previews the first run before copying or deleting any files.')}</p>
        <button type="button" class="sy-link" data-sy-act="add-remote">
          ${t('sy.sheet_need_remote', 'Connect a new cloud account')} ›
        </button>
      </div>

      <div class="sy-sheet-foot">
        ${
          s.mode === 'edit' && s.id
            ? html`<button
                type="button"
                class="sy-btn is-danger sy-foot-left"
                data-sy-act="forget-pair"
                title="${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.forget_pair', 'Forget')}"
                ${s.saving ? raw('disabled') : raw('')}
              >
                <svg class="ic sy-ic" aria-hidden="true"><use href="#i-trash"/></svg>
                <span>${t('sy.forget_pair', 'Forget')}</span>
              </button>`
            : ''
        }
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

/** @param {BandwidthSheetState} s */
function renderBandwidthSheetContent(s) {
  const curVal = Number(s.limit_mb_s || 0);
  const limitField = uiField({
    id: 'sy-bw-limit',
    label: t('sy.bw_limit_label', 'Maximum speed (MB/s)'),
    hint: t('sy.bw_limit_hint', 'Enter 0 for unlimited, or 0.1–1000 MB/s.'),
    control: html`<input
      id="sy-bw-limit"
      class="sy-input"
      type="number"
      name="limit_mb_s"
      min="0"
      max="1000"
      step="0.1"
      value="${s.limit_mb_s}"
    />`,
  });

  const startField = uiField({
    id: 'sy-bw-start',
    label: t('sy.bw_quiet_start', 'Limit starts at'),
    control: html`<input
      id="sy-bw-start"
      class="sy-input"
      type="time"
      name="quiet_start"
      value="${s.quiet_start}"
      ${!s.quiet_enabled ? raw('disabled') : raw('')}
    />`,
  });

  const endField = uiField({
    id: 'sy-bw-end',
    label: t('sy.bw_quiet_end', 'Unlimited again at'),
    control: html`<input
      id="sy-bw-end"
      class="sy-input"
      type="time"
      name="quiet_end"
      value="${s.quiet_end}"
      ${!s.quiet_enabled ? raw('disabled') : raw('')}
    />`,
  });

  return html`<div class="sy-sheet" role="dialog" aria-modal="true" aria-labelledby="sy-sheet-title">
    <div class="sy-sheet-head">
      <div>
        <h2 id="sy-sheet-title" class="sy-sheet-title">${t('sy.bw_title', 'Speed limit & quiet hours')}</h2>
        <p class="sy-muted">${t('sy.bw_sub', 'Cap rclone transfer speed for all cloud sync runs, optionally only during scheduled hours.')}</p>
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

    <form id="sy-bw-form" class="sy-sheet-form">
      <div class="sy-sheet-body">
        ${s.error ? html`<p class="sy-inline-warn" role="alert">${s.error}</p>` : ''}

        <div class="sy-chips" role="group" aria-label="${t('sy.bw_limit_label', 'Maximum speed (MB/s)')}">
          ${BW_PRESETS.map(
            (v) => html`<button
              type="button"
              class="sy-chip"
              data-sy-bw-preset="${String(v)}"
              aria-pressed="${curVal === v ? 'true' : 'false'}"
            >
              ${v === 0 ? t('sy.bw_unlimited', 'Unlimited') : `${formatNumber(v)} MB/s`}
            </button>`
          )}
        </div>

        ${raw(limitField)}

        <label class="sy-check-row" for="sy-bw-quiet">
          <input
            id="sy-bw-quiet"
            type="checkbox"
            name="quiet_enabled"
            ${s.quiet_enabled ? raw('checked') : raw('')}
          />
          <span>${t('sy.bw_quiet_toggle', 'Apply speed limit only during scheduled hours')}</span>
        </label>

        <div class="sy-sheet-two-col">
          ${raw(startField)}
          ${raw(endField)}
        </div>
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
          title="${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.bw_save', 'Save speed limit')}"
          ${s.saving ? raw('disabled') : raw('')}
        >
          ${s.saving ? t('sy.sheet_saving', 'Saving…') : t('sy.bw_save', 'Save speed limit')}
        </button>
      </div>
    </form>
  </div>`;
}

/** @param {DeviceSheetState} s */
function renderDeviceSheetContent(s) {
  const idField = uiField({
    id: 'sy-dev-id',
    label: t('sy.pair_device_id', 'Device ID'),
    hint: t('sy.pair_device_id_hint', 'Paste the 56-character Syncthing device ID shown on the other computer.'),
    control: html`<input
      id="sy-dev-id"
      class="sy-input"
      type="text"
      name="device_id"
      minlength="52"
      maxlength="80"
      required
      value="${s.device_id}"
      placeholder="${t('sy.pair_device_id_ph', 'AAAAAAA-BBBBBBB-CCCCCCC-DDDDDDD-EEEEEEE-FFFFFFF-GGGGGGG-HHHHHHH')}"
    />`,
  });

  const nameField = uiField({
    id: 'sy-dev-name',
    label: t('sy.pair_device_name', 'Device name'),
    control: html`<input
      id="sy-dev-name"
      class="sy-input"
      type="text"
      name="name"
      maxlength="64"
      value="${s.name}"
      placeholder="${t('sy.pair_device_name_ph', 'Work Laptop')}"
    />`,
  });

  const submitDisabled = s.saving || s.loadingFolders || !s.availableFolders.length;
  const submitTip = s.saving
    ? t('sy.pair_device_saving', 'Pairing…')
    : s.loadingFolders
      ? t('sy.loading', 'Loading sync status…')
      : !s.availableFolders.length
        ? t('sy.pair_device_no_folders', 'No folders on this Kiboto can be written by Syncthing yet.')
        : t('sy.pair_device_submit', 'Pair device');

  return html`<div class="sy-sheet" role="dialog" aria-modal="true" aria-labelledby="sy-sheet-title">
    <div class="sy-sheet-head">
      <div>
        <h2 id="sy-sheet-title" class="sy-sheet-title">${t('sy.pair_device_title', 'Pair a computer or device')}</h2>
        <p class="sy-muted">${t('sy.pair_device_sub', 'Add a device running Syncthing and choose which folders on this Kiboto to share with it.')}</p>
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

    <form id="sy-device-form" class="sy-sheet-form">
      <div class="sy-sheet-body">
        ${s.error ? html`<p class="sy-inline-warn" role="alert">${s.error}</p>` : ''}

        ${
          s.nasDeviceId
            ? html`<div class="sy-copy-row">
                <span class="sy-copy-label">${t('sy.kiboto_id', 'This Kiboto’s ID')}</span>
                <code class="sy-code sy-code--wide">${s.nasDeviceId}</code>
                <button type="button" class="sy-btn" data-sy-copy="${s.nasDeviceId}">${t('sy.copy', 'Copy')}</button>
              </div>`
            : ''
        }

        ${raw(idField)}
        ${raw(nameField)}

        <div class="sy-sheet-group">
          <span class="sy-sheet-label">${t('sy.pair_device_folders', 'Folders to share')}</span>
          ${
            s.loadingFolders
              ? html`<p class="sy-muted">${t('sy.loading', 'Loading sync status…')}</p>`
              : s.availableFolders.length
                ? html`<div class="sy-folder-checks">
                    ${s.availableFolders.map(
                      (f, idx) => html`<label class="sy-check-row" for="sy-dev-f-${idx}">
                        <input
                          id="sy-dev-f-${idx}"
                          type="checkbox"
                          name="folders"
                          value="${f.path}"
                          ${s.selectedFolders.has(f.path) ? raw('checked') : raw('')}
                        />
                        <span>
                          <strong>${f.label || f.path}</strong>
                          <code class="sy-code">${f.path}</code>
                        </span>
                      </label>`
                    )}
                  </div>`
                : html`<p class="sy-muted">${t('sy.pair_device_no_folders', 'No folders on this Kiboto can be written by Syncthing yet.')}</p>`
          }
        </div>
      </div>

      <div class="sy-sheet-foot">
        <button
          type="button"
          class="sy-btn"
          data-sy-act="close-sheet"
          title="${s.saving ? t('sy.pair_device_saving', 'Pairing…') : t('sy.sheet_cancel', 'Cancel')}"
          ${s.saving ? raw('disabled') : raw('')}
        >
          ${t('sy.sheet_cancel', 'Cancel')}
        </button>
        <button
          type="submit"
          class="sy-btn is-primary"
          title="${submitTip}"
          ${submitDisabled ? raw('disabled') : raw('')}
        >
          ${s.saving ? t('sy.pair_device_saving', 'Pairing…') : t('sy.pair_device_submit', 'Pair device')}
        </button>
      </div>
    </form>
  </div>`;
}

function renderSheet() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const host = /** @type {HTMLElement | null} */ (win.querySelector('#sy-sheet-host'));
  if (!host) return;

  if (!_sheet) {
    host.hidden = true;
    host.innerHTML = '';
    syncPhoneHeader();
    return;
  }

  host.hidden = false;
  if (_sheet.kind === 'pair') {
    host.innerHTML = renderPairSheetContent(_sheet);
  } else if (_sheet.kind === 'bandwidth') {
    host.innerHTML = renderBandwidthSheetContent(_sheet);
  } else {
    host.innerHTML = renderDeviceSheetContent(_sheet);
  }
  syncPhoneHeader();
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

function syncOpenSheetFromDom() {
  if (!_sheet) return;
  if (_sheet.kind === 'pair') syncPairFieldsFromDom();
  else if (_sheet.kind === 'bandwidth') syncBandwidthFieldsFromDom();
  else syncDeviceFieldsFromDom();
}

/** @param {{ skipSheet?: boolean }} [opts] */
function renderAll(opts = {}) {
  renderHeaderActions();
  renderTabs();
  renderPanels();
  if (!opts.skipSheet) {
    syncOpenSheetFromDom();
    renderSheet();
  }
  syncPhoneHeader();
}

/** @param {SyncTab} tab @param {boolean} [focusTab] */
function setTab(tab, focusTab = false) {
  _activeTab = normalizeTab(tab);
  renderHeaderActions();
  renderTabs();
  renderPanels();
  if (_activeTab === 'cloud' && !_historyLoaded && !_historyLoading) {
    void loadHistory(_historyPairFilter);
  }
  if (_activeTab === 'devices' && !_extrasLoading && (!_phoneBackupLoaded || !_friendsLoaded)) {
    void loadDevicesExtras();
  }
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
    if (e.key === 'Escape' && _sheet && !isConfirmModalOpen()) {
      e.preventDefault();
      closeSheet(true);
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
/** @param {any} [pair] @param {HTMLElement | null} [opener] @param {{ local?: string, name?: string } | null} [prefill] */
function openPairSheet(pair = null, opener = null, prefill = null) {
  if (!canManageCloud()) return;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  _sheetOpener = opener || active;
  if (pair) {
    const rtype = String(pair.remote_type || '').toLowerCase();
    const matchedProv = PROVIDERS.find((p) => p.types.includes(rtype))?.id || 'drive';
    const pid = String(pair.id || '');
    const dir = pair.direction === 'push' || pair.direction === 'pull' ? pair.direction : 'two-way';
    const policy =
      pair.conflict_policy === 'newer' || pair.conflict_policy === 'keep_nas' || pair.conflict_policy === 'keep_remote'
        ? pair.conflict_policy
        : 'keep_both';
    _sheetOpenerSel = pid ? `[data-sy-edit-pair="${pid}"]` : '';
    _sheet = {
      kind: 'pair',
      mode: 'edit',
      id: pid,
      provider: matchedProv,
      name: String(pair.name || ''),
      local: String(pair.local_path || ''),
      remote: String(pair.remote_path || ''),
      direction: dir,
      conflict_policy: policy,
      every_hours: Number(pair.every_hours || 6),
      max_delete: Number(pair.max_delete || 25),
      ignoreText: Array.isArray(pair.ignore_filters) ? pair.ignore_filters.join('\n') : '',
      testingRemote: false,
      testedRemote: '',
      testResult: null,
      saving: false,
      error: '',
    };
  } else {
    const preLocal = String(prefill?.local || '').trim();
    const preName =
      String(prefill?.name || '').trim() || (preLocal ? preLocal.split('/').filter(Boolean).pop() || '' : '');
    _sheetOpenerSel = '[data-sy-act="open-pair-sheet"]';
    _sheet = {
      kind: 'pair',
      mode: 'add',
      id: '',
      provider: 'drive',
      name: preName,
      local: preLocal,
      remote: remotePrefixFor('drive'),
      direction: 'two-way',
      conflict_policy: 'keep_both',
      every_hours: 6,
      max_delete: 25,
      ignoreText: '',
      testingRemote: false,
      testedRemote: '',
      testResult: null,
      saving: false,
      error: '',
    };
  }
  attachSheetEsc();
  renderSheet();
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-name'));
  input?.focus();
}

/** @param {HTMLElement | null} [opener] */
function openBandwidthSheet(opener = null) {
  if (!canManageCloud()) return;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  _sheetOpener = opener || active;
  _sheetOpenerSel = '[data-sy-act="open-bw-sheet"]';
  const bw = _overview?.bandwidth || {};
  _sheet = {
    kind: 'bandwidth',
    limit_mb_s: String(Number(bw.limit_mb_s || 0)),
    quiet_enabled: Boolean(bw.quiet_enabled),
    quiet_start: String(bw.quiet_start || '08:00'),
    quiet_end: String(bw.quiet_end || '22:00'),
    saving: false,
    error: '',
  };
  attachSheetEsc();
  renderSheet();
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-bw-limit'));
  input?.focus();
}

/** @param {HTMLElement | null} [opener] */
async function openDeviceSheet(opener = null) {
  if (!canManageDevices()) return;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  _sheetOpener = opener || active;
  _sheetOpenerSel = '[data-sy-act="open-pair-device-sheet"]';
  const st = _overview?.devices?.syncthing || {};
  _sheet = {
    kind: 'device',
    device_id: '',
    name: '',
    selectedFolders: new Set(),
    availableFolders: [],
    nasDeviceId: String(st.device_id || ''),
    loadingFolders: true,
    saving: false,
    error: '',
  };
  const seq = ++_deviceSheetSeq;
  attachSheetEsc();
  renderSheet();
  try {
    const res = await api.get('/api/desktop-sync');
    if (seq !== _deviceSheetSeq || !isOpen() || !_sheet || _sheet.kind !== 'device') return;
    syncDeviceFieldsFromDom();
    const activeId = document.activeElement instanceof HTMLElement ? document.activeElement.id : '';
    const folders = Array.isArray(res?.folders) ? res.folders : [];
    _sheet.availableFolders = folders;
    if (res?.device_id) _sheet.nasDeviceId = String(res.device_id);
    if (folders.length && !_sheet.selectedFolders.size) {
      _sheet.selectedFolders.add(String(folders[0].path || ''));
    }
    _sheet.loadingFolders = false;
    renderSheet();
    const focusTarget = /** @type {HTMLElement | null} */ (
      (activeId && activeId.startsWith('sy-dev-') ? document.getElementById(activeId) : null) ||
      document.getElementById('sy-dev-id')
    );
    focusTarget?.focus();
  } catch (err) {
    if (seq !== _deviceSheetSeq || !isOpen() || !_sheet || _sheet.kind !== 'device') return;
    syncDeviceFieldsFromDom();
    _sheet.loadingFolders = false;
    _sheet.error = (err && /** @type {any} */ (err).message) || t('sy.load_failed', 'Could not load sync status.');
    renderSheet();
  }
}

/** @param {boolean} [shouldRestoreFocus] */
function closeSheet(shouldRestoreFocus = true) {
  if (!_sheet) return;
  const fallbackSel = _sheetOpenerSel;
  _deviceSheetSeq += 1;
  _testRemoteSeq += 1;
  _sheet = null;
  detachSheetEsc();
  renderSheet();
  if (shouldRestoreFocus) {
    restoreSheetFocus(fallbackSel);
  }
}

function syncPairFieldsFromDom() {
  if (!_sheet || _sheet.kind !== 'pair') return;
  const form = /** @type {HTMLFormElement | null} */ (document.getElementById('sy-pair-form'));
  if (!form) return;
  const fd = new FormData(form);
  _sheet.name = String(fd.get('name') || '');
  _sheet.local = String(fd.get('local') || '');
  _sheet.remote = String(fd.get('remote') || '');
  _sheet.every_hours = Number(fd.get('every_hours') || _sheet.every_hours || 6);
  _sheet.max_delete = Number(fd.get('max_delete') || _sheet.max_delete || 25);
  const cp = fd.get('conflict_policy');
  if (cp === 'keep_both' || cp === 'newer' || cp === 'keep_nas' || cp === 'keep_remote') {
    _sheet.conflict_policy = cp;
  }
  const ig = fd.get('ignore_filters');
  if (typeof ig === 'string') _sheet.ignoreText = ig;
}

function syncBandwidthFieldsFromDom() {
  if (!_sheet || _sheet.kind !== 'bandwidth') return;
  const form = /** @type {HTMLFormElement | null} */ (document.getElementById('sy-bw-form'));
  if (!form) return;
  const limitEl = /** @type {HTMLInputElement | null} */ (form.querySelector('#sy-bw-limit'));
  const quietEl = /** @type {HTMLInputElement | null} */ (form.querySelector('#sy-bw-quiet'));
  const startEl = /** @type {HTMLInputElement | null} */ (form.querySelector('#sy-bw-start'));
  const endEl = /** @type {HTMLInputElement | null} */ (form.querySelector('#sy-bw-end'));
  if (limitEl) _sheet.limit_mb_s = limitEl.value;
  if (quietEl) _sheet.quiet_enabled = quietEl.checked;
  if (startEl && startEl.value) _sheet.quiet_start = startEl.value;
  if (endEl && endEl.value) _sheet.quiet_end = endEl.value;
}

function syncDeviceFieldsFromDom() {
  if (!_sheet || _sheet.kind !== 'device') return;
  const form = /** @type {HTMLFormElement | null} */ (document.getElementById('sy-device-form'));
  if (!form) return;
  const fd = new FormData(form);
  _sheet.device_id = String(fd.get('device_id') || '');
  _sheet.name = String(fd.get('name') || '');
  _sheet.selectedFolders = new Set(fd.getAll('folders').map((v) => String(v)));
}

async function submitPairSheet() {
  if (!_sheet || _sheet.kind !== 'pair' || _sheet.saving) return;
  syncPairFieldsFromDom();
  const name = _sheet.name.trim();
  const local = _sheet.local.trim();
  const remote = _sheet.remote.trim();
  const everyHours = Math.max(1, Math.min(168, Number(_sheet.every_hours || 6)));
  const maxDelete = Math.max(1, Math.min(100, Number(_sheet.max_delete || 25)));
  const ignoreFilters = parseIgnoreLines(_sheet.ignoreText);
  if (!name || !local || !remote) {
    _sheet.error = t('sy.sheet_req_fields', 'Enter a name, a folder on this Kiboto and a cloud folder.');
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
      direction: _sheet.direction,
      conflict_policy: _sheet.conflict_policy,
      every_hours: everyHours,
      max_delete: maxDelete,
      ignore_filters: ignoreFilters,
    });
    if (!isOpen()) return;
    const fallbackSel = _sheetOpenerSel;
    closeSheet(false);
    showToast(t('sy.sheet_saved', 'Sync pair saved'), 'success');
    await loadOverview();
    if (isOpen() && !_sheet) restoreSheetFocus(fallbackSel);
  } catch (err) {
    if (!isOpen() || !_sheet || _sheet.kind !== 'pair') return;
    _sheet.saving = false;
    _sheet.error = (err && /** @type {any} */ (err).message) || t('sy.sheet_save_failed', 'Could not save sync pair.');
    renderSheet();
  }
}

async function submitBandwidthSheet() {
  if (!_sheet || _sheet.kind !== 'bandwidth' || _sheet.saving) return;
  syncBandwidthFieldsFromDom();
  const limit = Number(_sheet.limit_mb_s || 0);
  if (!Number.isFinite(limit) || (limit !== 0 && (limit < 0.1 || limit > 1000))) {
    _sheet.error = t('sy.bw_limit_hint', 'Enter 0 for unlimited, or 0.1–1000 MB/s.');
    renderSheet();
    return;
  }
  const quietStart = normalizeHhMm(_sheet.quiet_start);
  const quietEnd = normalizeHhMm(_sheet.quiet_end);
  if (!quietStart || !quietEnd) {
    _sheet.error = t('sy.bw_quiet_invalid', 'Enter valid 24-hour times (HH:MM) for quiet hours.');
    renderSheet();
    return;
  }
  if (_sheet.quiet_enabled && limit > 0 && quietStart === quietEnd) {
    _sheet.error = t('sy.bw_quiet_same', 'Quiet hours start and end times must be different.');
    renderSheet();
    return;
  }
  _sheet.quiet_start = quietStart;
  _sheet.quiet_end = quietEnd;
  _sheet.saving = true;
  _sheet.error = '';
  renderSheet();
  try {
    await api.put('/api/sync-hub/settings/bandwidth', {
      limit_mb_s: limit,
      quiet_enabled: _sheet.quiet_enabled,
      quiet_start: quietStart,
      quiet_end: quietEnd,
    });
    if (!isOpen()) return;
    const fallbackSel = _sheetOpenerSel;
    closeSheet(false);
    showToast(t('sy.bw_saved', 'Speed limit updated'), 'success');
    await loadOverview();
    if (isOpen() && !_sheet) restoreSheetFocus(fallbackSel);
  } catch (err) {
    if (!isOpen() || !_sheet || _sheet.kind !== 'bandwidth') return;
    _sheet.saving = false;
    _sheet.error = (err && /** @type {any} */ (err).message) || t('sy.bw_failed', 'Could not save speed limit.');
    renderSheet();
  }
}

async function submitDeviceSheet() {
  if (!_sheet || _sheet.kind !== 'device' || _sheet.saving) return;
  syncDeviceFieldsFromDom();
  const deviceId = _sheet.device_id.trim();
  const name = _sheet.name.trim();
  const folders = Array.from(_sheet.selectedFolders).filter(Boolean);
  if (deviceId.length < 52 || !folders.length) {
    _sheet.error = t('sy.pair_device_req', 'Enter a valid Syncthing device ID and pick at least one folder.');
    renderSheet();
    return;
  }
  _sheet.saving = true;
  _sheet.error = '';
  renderSheet();
  try {
    await api.post('/api/desktop-sync/computers', { device_id: deviceId, name, folders });
    if (!isOpen()) return;
    const fallbackSel = _sheetOpenerSel;
    closeSheet(false);
    showToast(t('sy.pair_device_done', 'Device paired'), 'success');
    await loadOverview();
    if (isOpen() && !_sheet) restoreSheetFocus(fallbackSel);
  } catch (err) {
    if (!isOpen() || !_sheet || _sheet.kind !== 'device') return;
    _sheet.saving = false;
    _sheet.error = (err && /** @type {any} */ (err).message) || t('sy.pair_device_failed', 'Could not pair device.');
    renderSheet();
  }
}

async function triggerTestRemote() {
  if (!_sheet || _sheet.kind !== 'pair' || _sheet.testingRemote) return;
  syncPairFieldsFromDom();
  const remote = _sheet.remote.trim();
  if (!remote || !remote.includes(':')) {
    _sheet.error = t('sy.test_remote_enter', 'Enter a cloud folder first (remote:path).');
    renderSheet();
    return;
  }
  const seq = ++_testRemoteSeq;
  const reqId = _sheet.id;
  const reqMode = _sheet.mode;
  _sheet.testingRemote = true;
  _sheet.error = '';
  _sheet.testedRemote = '';
  _sheet.testResult = null;
  renderSheet();
  try {
    const res = await api.post('/api/sync-hub/pairs/test-remote', { remote });
    if (
      seq !== _testRemoteSeq ||
      !isOpen() ||
      !_sheet ||
      _sheet.kind !== 'pair' ||
      _sheet.id !== reqId ||
      _sheet.mode !== reqMode
    ) {
      return;
    }
    syncPairFieldsFromDom();
    _sheet.testingRemote = false;
    if (_sheet.remote.trim() === remote) {
      _sheet.testedRemote = remote;
      _sheet.testResult = res;
    }
    renderSheet();
  } catch (err) {
    if (
      seq !== _testRemoteSeq ||
      !isOpen() ||
      !_sheet ||
      _sheet.kind !== 'pair' ||
      _sheet.id !== reqId ||
      _sheet.mode !== reqMode
    ) {
      return;
    }
    syncPairFieldsFromDom();
    _sheet.testingRemote = false;
    if (_sheet.remote.trim() === remote) {
      _sheet.testedRemote = remote;
      _sheet.testResult = {
        ok: false,
        error: (err && /** @type {any} */ (err).message) || t('sy.load_failed', 'Could not load sync status.'),
        sample_dirs: [],
      };
    }
    renderSheet();
  }
}

/** @param {any} [targetPair] */
function confirmForgetPair(targetPair = null) {
  const pid = targetPair?.id
    ? String(targetPair.id)
    : _sheet && _sheet.kind === 'pair' && _sheet.mode === 'edit' && _sheet.id
      ? String(_sheet.id)
      : '';
  if (!pid) return;
  const name = targetPair?.name || (_sheet && _sheet.kind === 'pair' ? _sheet.name : '') || pid;
  showDangerConfirm(
    t('sy.forget_title', 'Forget sync pair?'),
    t('sy.forget_msg', 'Remove “{name}” from Sync? Your files on both this Kiboto and the cloud will not be deleted.', {
      name,
    }),
    () => {
      void executeForgetPair(pid);
    },
    () => {},
    { confirmText: t('sy.forget_pair', 'Forget'), allowHtml: false }
  );
}

/** @param {string} pairId */
async function executeForgetPair(pairId) {
  if (_sheet && _sheet.kind === 'pair') {
    _sheet.saving = true;
    _sheet.error = '';
    renderSheet();
  }
  try {
    await api.delete(`/api/sync-hub/pairs/${encodeURIComponent(pairId)}`);
    if (!isOpen()) return;
    _expandedPreviews.delete(pairId);
    if (_historyPairFilter === pairId) _historyPairFilter = '';
    closeSheet(false);
    showToast(t('sy.forget_done', 'Sync pair forgotten'), 'success');
    await loadOverview();
    if (isOpen() && !_sheet) restoreSheetFocus('[data-sy-act="open-pair-sheet"]');
  } catch (err) {
    if (!isOpen()) return;
    const msg = (err && /** @type {any} */ (err).message) || t('sy.forget_failed', 'Could not forget sync pair.');
    if (_sheet && _sheet.kind === 'pair') {
      _sheet.saving = false;
      _sheet.error = msg;
      renderSheet();
    } else {
      _errorMsg = msg;
      renderPanels();
    }
  }
}

/** @param {string} pairId */
async function loadHistory(pairId = '') {
  const seq = ++_historySeq;
  const prevRuns = _historyRuns;
  const wasLoaded = _historyLoaded;
  _historyLoading = !wasLoaded;
  if (!wasLoaded && _activeTab === 'cloud') renderPanels();
  let changed = true;
  try {
    const qs = pairId ? `?pair_id=${encodeURIComponent(pairId)}&limit=30` : '?limit=30';
    const res = await api.get(`/api/sync-hub/history${qs}`);
    if (seq !== _historySeq || !isOpen()) return;
    const nextRuns = Array.isArray(res?.runs) ? res.runs : [];
    if (!pairId) writeSwr('sync:history', nextRuns);
    changed = !wasLoaded || !isSwrSame(prevRuns, nextRuns);
    _historyRuns = nextRuns;
    _historyLoaded = true;
  } catch (err) {
    if (seq !== _historySeq || !isOpen()) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _overview = null;
      _historyRuns = [];
      _historyLoaded = false;
    } else if (wasLoaded) {
      changed = false;
      return;
    }
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.load_failed', 'Could not load sync status.');
  } finally {
    if (seq === _historySeq) {
      const wasLoading = _historyLoading;
      _historyLoading = false;
      if (isOpen() && _activeTab === 'cloud' && (changed || wasLoading)) renderPanels();
    }
  }
}

async function loadDevicesExtras() {
  if (_extrasLoading) return;
  const seq = ++_extrasSeq;
  _extrasLoading = true;
  try {
    const [pbRes, ffRes] = await Promise.allSettled([api.get('/api/immich'), api.get('/api/federation/folders')]);
    if (seq !== _extrasSeq || !isOpen()) return;
    if (pbRes.status === 'fulfilled' && pbRes.value && typeof pbRes.value === 'object') {
      _phoneBackup = pbRes.value;
      _phoneBackupError = '';
    } else {
      _phoneBackup = null;
      const err = pbRes.status === 'rejected' ? /** @type {any} */ (pbRes.reason) : null;
      const status = Number(err?.status || 0);
      _phoneBackupError =
        status === 401 || status === 403 ? '' : err?.message || t('sy.load_failed', 'Could not load sync status.');
    }
    _phoneBackupLoaded = true;

    if (ffRes.status === 'fulfilled' && ffRes.value && typeof ffRes.value === 'object') {
      _friendsFolders = ffRes.value;
      _friendsForbidden = false;
      _friendsError = '';
    } else {
      _friendsFolders = null;
      const err = ffRes.status === 'rejected' ? /** @type {any} */ (ffRes.reason) : null;
      const status = Number(err?.status || 0);
      _friendsForbidden = status === 401 || status === 403;
      _friendsError = _friendsForbidden ? '' : err?.message || t('sy.load_failed', 'Could not load sync status.');
    }
    _friendsLoaded = true;
  } finally {
    if (seq === _extrasSeq) {
      _extrasLoading = false;
      if (isOpen() && _activeTab === 'devices') renderPanels();
    }
  }
}

async function triggerFriendSyncRun(folderId) {
  const key = `fedsync:${folderId}`;
  if (!folderId || _busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.post(`/api/federation/folders/in/${encodeURIComponent(folderId)}/sync/run`, {});
    if (!isOpen()) return;
    showToast(t('sy.friends_run_started', 'Friends sync started.'), 'success');
    await loadDevicesExtras();
  } catch (err) {
    if (!isOpen()) return;
    showToast((err && /** @type {any} */ (err).message) || t('sy.run_failed', 'Could not start sync.'), 'error');
  } finally {
    _busyIds.delete(key);
    if (isOpen() && _activeTab === 'devices') renderPanels();
  }
}

async function loadOverview({ skipHistory = false, keepCachedOnError = false } = {}) {
  const seq = ++_overviewSeq;
  const prevOverview = _overview;
  const hadOverview = Boolean(prevOverview);
  const hadError = Boolean(_errorMsg);
  _loading = !hadOverview;
  if (!hadOverview) renderPanels();
  renderHeaderActions();
  let changed = true;
  try {
    const res = await api.get('/api/sync-hub/overview');
    if (seq !== _overviewSeq || !isOpen()) return;
    writeSwr('sync:overview', res);
    changed = !hadOverview || hadError || !isSwrSame(prevOverview, res);
    _overview = res;
    _errorMsg = '';
    updateSyncTopbar(res);
    KibotoEventBus.emit?.('sync:status', res);
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _overview = null;
      _historyRuns = [];
      _historyLoaded = false;
    } else if (keepCachedOnError && hadOverview) {
      changed = false;
      return;
    }
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.load_failed', 'Could not load sync status.');
  } finally {
    if (seq === _overviewSeq) {
      const wasLoading = _loading;
      _loading = false;
      if (isOpen()) {
        if (changed || wasLoading) renderAll();
        if (_activeTab === 'cloud' && !skipHistory) {
          void loadHistory(_historyPairFilter);
        }
        scheduleSpeedPoll();
      }
    }
  }
}

/** The pairs running now, by id. @param {any} overview */
function runningIds(overview) {
  const pairs = Array.isArray(overview?.cloud_pairs) ? overview.cloud_pairs : [];
  return pairs
    .filter((/** @type {any} */ p) => p && (p.running || p.status === 'syncing'))
    .map((/** @type {any} */ p) => String(p.id))
    .sort()
    .join(',');
}

/** While a pair runs and the window shows: the overview again in a few seconds, for its speed. */
function scheduleSpeedPoll() {
  if (_speedTimer || !isOpen() || document.hidden || !syspeed.anyRunning(_overview)) return;
  _speedTimer = window.setTimeout(() => void pollSpeed(), syspeed.POLL_MS);
}

/** A running pair's speed brought up to date in place; when a run starts or ends, the whole window and History. */
async function pollSpeed() {
  _speedTimer = 0;
  if (!isOpen() || document.hidden) return;
  const seq = _overviewSeq;
  const before = runningIds(_overview);
  let res;
  try {
    res = await api.get('/api/sync-hub/overview');
  } catch {
    scheduleSpeedPoll();
    return;
  }
  if (seq !== _overviewSeq || !isOpen()) return;
  _overview = res;
  updateSyncTopbar(res);
  if (runningIds(res) !== before) {
    renderAll({ skipSheet: Boolean(_sheet) });
    if (_activeTab === 'cloud') void loadHistory(_historyPairFilter);
  } else {
    for (const pair of Array.isArray(res?.cloud_pairs) ? res.cloud_pairs : []) {
      const slot = document.querySelector(`#${WIN_ID} [data-sy-speed="${CSS.escape(String(pair.id))}"]`);
      if (slot) slot.innerHTML = String(syspeed.liveHtml(pair.speed));
    }
  }
  scheduleSpeedPoll();
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) scheduleSpeedPoll();
});

/** @param {string} pairId */
async function triggerPreview(pairId) {
  const key = `preview:${pairId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.post(`/api/sync-hub/pairs/${encodeURIComponent(pairId)}/preview`, {});
    if (!isOpen()) return;
    _expandedPreviews.add(pairId);
    showToast(t('sy.preview_done', 'Preview ready'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.preview_failed', 'Could not run preview.');
    renderPanels();
  } finally {
    _busyIds.delete(key);
    if (isOpen()) renderPanels();
  }
}

/** @param {string} pairId */
async function triggerApprove(pairId) {
  const key = `approve:${pairId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.post(`/api/sync-hub/pairs/${encodeURIComponent(pairId)}/approve`, {});
    if (!isOpen()) return;
    showToast(t('sy.approved_toast', 'Sync pair approved and enabled'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.approve_failed', 'Could not approve sync pair.');
    renderPanels();
  } finally {
    _busyIds.delete(key);
    if (isOpen()) renderPanels();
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
  /** @type {string[]} */
  const errors = [];
  try {
    for (const p of runnable) {
      try {
        await api.post(`/api/sync-hub/pairs/${encodeURIComponent(String(p.id))}/run`, {});
        started += 1;
      } catch (err) {
        errors.push((err && /** @type {any} */ (err).message) || t('sy.run_failed', 'Could not start sync.'));
      }
    }
    if (!isOpen()) return;
    if (started > 0) {
      showToast(
        t('sy.sync_all_started', '{n, plural, one {Started # sync pair} other {Started # sync pairs}}', { n: started }),
        errors.length ? 'warning' : 'success'
      );
    }
    if (errors.length) {
      _errorMsg = errors[0];
    }
    await loadOverview();
  } finally {
    _busyIds.delete('sync-all');
    if (isOpen()) renderHeaderActions();
  }
}

async function triggerPauseAllToggle() {
  if (_busyIds.has('pause-all') || !canManageCloud()) return;
  const nextPaused = !_overview?.all_paused;
  _busyIds.add('pause-all');
  renderHeaderActions();
  try {
    await api.put('/api/sync-hub/pairs/pause-all', { paused: nextPaused });
    if (!isOpen()) return;
    showToast(
      nextPaused
        ? t('sy.paused_all_toast', 'All cloud sync pairs paused')
        : t('sy.resumed_all_toast', 'All cloud sync pairs resumed'),
      'success'
    );
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.pause_failed', 'Could not update sync pair.');
    renderPanels();
  } finally {
    _busyIds.delete('pause-all');
    if (isOpen()) renderHeaderActions();
  }
}

async function triggerRetryFailed() {
  if (_busyIds.has('retry-failed') || !canManageCloud()) return;
  _busyIds.add('retry-failed');
  renderHeaderActions();
  try {
    const res = await api.post('/api/sync-hub/pairs/retry-failed', {});
    if (!isOpen()) return;
    const count = Number(res?.started || 0);
    if (count > 0) {
      showToast(
        t('sy.retry_started', '{n, plural, one {Retrying # failed sync pair} other {Retrying # failed sync pairs}}', {
          n: count,
        }),
        'success'
      );
    } else {
      showToast(t('sy.retry_none', 'No active failed pairs can be retried right now.'), 'info');
    }
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.run_failed', 'Could not start sync.');
    renderPanels();
  } finally {
    _busyIds.delete('retry-failed');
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

/** @param {string} deviceId @param {string} deviceName */
function confirmUnpairDevice(deviceId, deviceName) {
  showDangerConfirm(
    t('sy.unpair_title', 'Unpair device?'),
    t('sy.unpair_msg', 'Remove “{name}” from Syncthing? Files already on both devices will stay untouched.', {
      name: deviceName || deviceId,
    }),
    () => {
      void executeUnpairDevice(deviceId);
    },
    () => {},
    { confirmText: t('sy.unpair_device', 'Unpair'), allowHtml: false }
  );
}

/** @param {string} deviceId */
async function executeUnpairDevice(deviceId) {
  const key = `device:${deviceId}`;
  if (_busyIds.has(key)) return;
  _busyIds.add(key);
  renderPanels();
  try {
    await api.delete(`/api/desktop-sync/computers/${encodeURIComponent(deviceId)}`);
    if (!isOpen()) return;
    showToast(t('sy.unpair_done', 'Device unpaired'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && /** @type {any} */ (err).message) || t('sy.unpair_failed', 'Could not unpair device.');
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
      ? t('sy.confirm_kiboto_title', 'Keep Kiboto’s copy?')
      : t('sy.confirm_other_title', 'Keep the other copy?');
  const msg =
    resolution === 'keep_nas'
      ? t('sy.confirm_kiboto_msg', 'The copy on Kiboto stays and the other copy is removed.')
      : t('sy.confirm_other_msg', 'The copy on Kiboto is replaced with the other copy.');
  const confirmText =
    resolution === 'keep_nas'
      ? t('sy.keep_kiboto_copy', 'Keep Kiboto’s copy')
      : t('sy.keep_other_copy', 'Keep the other copy');
  showDangerConfirm(
    title,
    msg,
    () => {
      void executeResolve(conflictId, resolution);
    },
    () => {},
    { confirmText, allowHtml: false }
  );
}

/** @param {HTMLElement} win @param {'min' | 'close'} how */
function hideWindow(win, how) {
  clearPhoneHeader();
  win.classList.add('window-minimized');
  win.classList.remove('open');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

async function executeResolveAllNewer() {
  const conflicts = Array.isArray(_overview?.conflicts) ? [..._overview.conflicts] : [];
  if (!conflicts.length || _busyIds.has('conflicts-bulk-newer')) return;
  _busyIds.add('conflicts-bulk-newer');
  renderPanels();
  let ok = 0;
  let failed = 0;
  try {
    for (const c of conflicts) {
      const cid = String(c?.id || '');
      if (!cid) continue;
      try {
        await api.post('/api/sync-hub/conflicts/resolve', {
          conflict_id: cid,
          resolution: newerResolutionFor(c),
        });
        ok += 1;
      } catch {
        failed += 1;
      }
    }
    if (!isOpen()) return;
    if (failed === 0) {
      showToast(
        t(
          'sy.keep_newer_done',
          'Resolved {n, plural, one {# conflict} other {# conflicts}} by keeping the newer copy.',
          {
            n: ok,
          }
        ),
        'success'
      );
    } else {
      showToast(
        t(
          'sy.keep_newer_partial',
          'Resolved {ok} of {total, plural, one {# conflict} other {# conflicts}} ({failed} failed).',
          {
            ok,
            total: ok + failed,
            failed,
          }
        ),
        'warn'
      );
    }
    await loadOverview();
  } finally {
    _busyIds.delete('conflicts-bulk-newer');
    if (isOpen()) renderPanels();
  }
}

function confirmResolveAllNewer() {
  const conflicts = Array.isArray(_overview?.conflicts) ? _overview.conflicts : [];
  if (!conflicts.length) return;
  showDangerConfirm(
    t('sy.keep_newer_confirm_title', 'Keep newer copy for all conflicts?'),
    t(
      'sy.keep_newer_confirm_msg',
      'This resolves {n, plural, one {# pending conflict} other {# pending conflicts}} by keeping whichever copy was modified more recently.',
      { n: conflicts.length }
    ),
    () => {
      void executeResolveAllNewer();
    },
    null,
    { confirmText: t('sy.keep_newer_all', 'Keep newer for all'), allowHtml: false }
  );
}

export function closeSyncApp() {
  clearPhoneHeader();
  const win = document.getElementById(WIN_ID);
  _overviewSeq += 1;
  _extrasSeq += 1;
  _phoneBackup = null;
  _phoneBackupLoaded = false;
  _phoneBackupError = '';
  _friendsFolders = null;
  _friendsLoaded = false;
  _friendsForbidden = false;
  _friendsError = '';
  _extrasLoading = false;
  _historySeq += 1;
  _deviceSheetSeq += 1;
  _testRemoteSeq += 1;
  _overview = null;
  _activeTab = 'overview';
  _loading = false;
  _errorMsg = '';
  _busyIds = new Set();
  _expandedPreviews = new Set();
  _expandedRuns = new Set();
  _historyRuns = [];
  _historyLoaded = false;
  _historyLoading = false;
  _historyPairFilter = '';
  window.clearTimeout(_speedTimer);
  _speedTimer = 0;
  _sheet = null;
  _sheetOpener = null;
  _sheetOpenerSel = '';
  detachSheetEsc();
  _stopSideScroll?.();
  _stopSideScroll = null;
  _stopCardTables?.();
  _stopCardTables = null;
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

/** @param {HTMLElement} win */
function wireEvents(win) {
  win.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      const open = /** @type {HTMLDetailsElement | null} */ (win.querySelector('.sy-more-menu[open]'));
      if (open) {
        e.preventDefault();
        e.stopPropagation();
        open.open = false;
        /** @type {HTMLElement | null} */ (open.querySelector('summary'))?.focus();
        return;
      }
    }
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

  win.addEventListener('input', (e) => {
    const target = e.target instanceof HTMLElement ? e.target : null;
    if (!target || !_sheet) return;
    if (target.id === 'sy-f-ignores' && _sheet.kind === 'pair') {
      _sheet.ignoreText = /** @type {HTMLTextAreaElement} */ (target).value;
      const cur = new Set(parseIgnoreLines(_sheet.ignoreText));
      win.querySelectorAll('#sy-sheet-host [data-sy-ignore-preset]').forEach((btn) => {
        const pid = btn.getAttribute('data-sy-ignore-preset') || '';
        const preset = IGNORE_PRESETS.find((pr) => pr.id === pid);
        if (preset) {
          btn.setAttribute('aria-pressed', preset.patterns.every((pat) => cur.has(pat)) ? 'true' : 'false');
        }
      });
    } else if (target.id === 'sy-f-remote' && _sheet.kind === 'pair') {
      _sheet.remote = /** @type {HTMLInputElement} */ (target).value;
      if (_sheet.testResult || _sheet.testedRemote) {
        _sheet.testResult = null;
        _sheet.testedRemote = '';
        win.querySelector('#sy-sheet-host .sy-test-result')?.remove();
      }
    } else if (target.id === 'sy-bw-limit' && _sheet.kind === 'bandwidth') {
      _sheet.limit_mb_s = /** @type {HTMLInputElement} */ (target).value;
      const curVal = Number(_sheet.limit_mb_s || 0);
      win.querySelectorAll('#sy-sheet-host [data-sy-bw-preset]').forEach((btn) => {
        const pVal = Number(btn.getAttribute('data-sy-bw-preset') || 0);
        btn.setAttribute('aria-pressed', Number.isFinite(curVal) && curVal === pVal ? 'true' : 'false');
      });
    }
  });

  win.addEventListener('change', (e) => {
    const target = e.target instanceof HTMLElement ? e.target : null;
    if (!target) return;
    if (target.id === 'sy-bw-quiet' && _sheet && _sheet.kind === 'bandwidth') {
      syncBandwidthFieldsFromDom();
      renderSheet();
      document.getElementById('sy-bw-quiet')?.focus();
    }
  });

  win.addEventListener('submit', (e) => {
    const form = e.target instanceof HTMLFormElement ? e.target : null;
    if (!form) return;
    if (form.id === 'sy-pair-form') {
      e.preventDefault();
      void submitPairSheet();
    } else if (form.id === 'sy-bw-form') {
      e.preventDefault();
      void submitBandwidthSheet();
    } else if (form.id === 'sy-device-form') {
      e.preventDefault();
      void submitDeviceSheet();
    }
  });

  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target instanceof HTMLElement ? e.target : null);
    if (!target) return;
    const ownMenu = target.closest('.sy-more-menu > summary')?.parentElement || null;
    win.querySelectorAll('.sy-more-menu[open]').forEach((menu) => {
      if (menu !== ownMenu) /** @type {HTMLDetailsElement} */ (menu).open = false;
    });
    if (ownMenu && isPhoneShell()) {
      e.preventDefault();
      /** @type {HTMLDetailsElement} */ (ownMenu).open = false;
      const row = ownMenu.closest('[data-pair-id]');
      const pid = row?.getAttribute('data-pair-id') || '';
      const pair = pid ? (_overview?.cloud_pairs || []).find((p) => String(p.id) === pid) : null;
      if (pair) openPairActionSheet(pair);
      else openSyncMoreSheet();
      return;
    }

    if (target.id === 'sy-sheet-host' && _sheet) {
      closeSheet();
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
    if (provEl && _sheet && _sheet.kind === 'pair') {
      syncPairFieldsFromDom();
      const pid = provEl.getAttribute('data-sy-provider') || 'drive';
      const oldPrefix = remotePrefixFor(_sheet.provider);
      _sheet.provider = pid;
      const trimmed = _sheet.remote.trim();
      if (!trimmed || trimmed === oldPrefix || PROVIDERS.some((p) => p.prefix === trimmed)) {
        _sheet.remote = remotePrefixFor(pid);
      }
      _sheet.testResult = null;
      _sheet.testedRemote = '';
      renderSheet();
      const nextChip = /** @type {HTMLElement | null} */ (win.querySelector(`[data-sy-provider="${pid}"]`));
      nextChip?.focus();
      return;
    }

    const dirEl = target.closest('[data-sy-direction]');
    if (dirEl && _sheet && _sheet.kind === 'pair') {
      syncPairFieldsFromDom();
      const d = dirEl.getAttribute('data-sy-direction');
      if (d === 'two-way' || d === 'push' || d === 'pull') {
        _sheet.direction = d;
        renderSheet();
        const nextChip = /** @type {HTMLElement | null} */ (win.querySelector(`[data-sy-direction="${d}"]`));
        nextChip?.focus();
      }
      return;
    }

    const presetEl = target.closest('[data-sy-ignore-preset]');
    if (presetEl && _sheet && _sheet.kind === 'pair') {
      syncPairFieldsFromDom();
      const pid = presetEl.getAttribute('data-sy-ignore-preset') || '';
      const preset = IGNORE_PRESETS.find((p) => p.id === pid);
      if (preset) {
        const cur = parseIgnoreLines(_sheet.ignoreText);
        const curSet = new Set(cur);
        const allPresent = preset.patterns.every((pat) => curSet.has(pat));
        const next = allPresent
          ? cur.filter((pat) => !preset.patterns.includes(pat))
          : [...cur, ...preset.patterns.filter((pat) => !curSet.has(pat))];
        _sheet.ignoreText = next.join('\n');
        renderSheet();
        const nextChip = /** @type {HTMLElement | null} */ (win.querySelector(`[data-sy-ignore-preset="${pid}"]`));
        nextChip?.focus();
      }
      return;
    }

    const pickDirEl = target.closest('[data-sy-pick-dir]');
    if (pickDirEl && _sheet && _sheet.kind === 'pair') {
      syncPairFieldsFromDom();
      const dirName = pickDirEl.getAttribute('data-sy-pick-dir') || '';
      if (dirName) {
        const baseSpec = (_sheet.testedRemote || _sheet.remote).trim();
        const colonIdx = baseSpec.indexOf(':');
        const remoteName = colonIdx >= 0 ? baseSpec.slice(0, colonIdx) : baseSpec;
        const baseSub = colonIdx >= 0 ? baseSpec.slice(colonIdx + 1).replace(/^\/+|\/+$/g, '') : '';
        const fromRoot = Boolean(_sheet.testResult?.will_create) || !baseSub;
        _sheet.remote = fromRoot ? `${remoteName}:${dirName}` : `${remoteName}:${baseSub}/${dirName}`;
        renderSheet();
        const remoteInput = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-remote'));
        remoteInput?.focus();
      }
      return;
    }

    const bwPresetEl = target.closest('[data-sy-bw-preset]');
    if (bwPresetEl && _sheet && _sheet.kind === 'bandwidth') {
      syncBandwidthFieldsFromDom();
      const val = bwPresetEl.getAttribute('data-sy-bw-preset') || '0';
      _sheet.limit_mb_s = val;
      renderSheet();
      const nextChip = /** @type {HTMLElement | null} */ (win.querySelector(`[data-sy-bw-preset="${val}"]`));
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

    const previewEl = target.closest('[data-sy-preview]');
    if (previewEl) {
      const pid = previewEl.getAttribute('data-sy-preview') || '';
      if (pid) void triggerPreview(pid);
      return;
    }

    const togglePrevEl = target.closest('[data-sy-toggle-preview]');
    if (togglePrevEl) {
      const pid = togglePrevEl.getAttribute('data-sy-toggle-preview') || '';
      if (pid) {
        if (_expandedPreviews.has(pid)) _expandedPreviews.delete(pid);
        else _expandedPreviews.add(pid);
        renderPanels();
      }
      return;
    }

    const approveEl = target.closest('[data-sy-approve]');
    if (approveEl) {
      const pid = approveEl.getAttribute('data-sy-approve') || '';
      if (pid) void triggerApprove(pid);
      return;
    }

    const histEl = target.closest('[data-sy-history]');
    if (histEl) {
      const pid = histEl.getAttribute('data-sy-history') || '';
      if (pid) {
        _historyPairFilter = pid;
        _historyLoaded = true;
        setTab('cloud');
        void loadHistory(pid).then(() => {
          document.getElementById('sy-history-section')?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
        });
      }
      return;
    }

    const runDetailEl = target.closest('[data-sy-run-detail]');
    if (runDetailEl) {
      const rid = runDetailEl.getAttribute('data-sy-run-detail') || '';
      if (rid) {
        if (_expandedRuns.has(rid)) _expandedRuns.delete(rid);
        else _expandedRuns.add(rid);
        renderPanels();
      }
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

    const unpairEl = target.closest('[data-sy-unpair-device]');
    if (unpairEl) {
      const did = unpairEl.getAttribute('data-sy-unpair-device') || '';
      const dname = unpairEl.getAttribute('data-sy-device-name') || did;
      if (did) confirmUnpairDevice(did, dname);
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
    const friendRunEl = /** @type {HTMLElement | null} */ (target.closest('[data-sy-friend-run]'));
    if (friendRunEl) {
      const fid = friendRunEl.getAttribute('data-sy-friend-run') || '';
      if (fid) void triggerFriendSyncRun(fid);
      return;
    }

    if (act === 'refresh') {
      void loadOverview();
      if (_activeTab === 'devices') void loadDevicesExtras();
    } else if (act === 'resolve-all-newer') {
      confirmResolveAllNewer();
    } else if (act === 'open-phone-backup-settings') {
      /** @type {any} */ (window).openManagementSection?.('mgmt-pane-backups');
    } else if (act === 'open-friends-settings') {
      /** @type {any} */ (window).openManagementSection?.('mgmt-pane-network-wireguard');
    } else if (act === 'sync-all') {
      void triggerSyncAll();
    } else if (act === 'toggle-pause-all') {
      void triggerPauseAllToggle();
    } else if (act === 'retry-failed') {
      void triggerRetryFailed();
    } else if (act === 'open-pair-sheet') {
      openPairSheet(null, actEl);
    } else if (act === 'open-bw-sheet') {
      openBandwidthSheet(actEl);
    } else if (act === 'open-pair-device-sheet') {
      void openDeviceSheet(actEl);
    } else if (act === 'close-sheet') {
      closeSheet();
    } else if (act === 'test-remote') {
      void triggerTestRemote();
    } else if (act === 'forget-pair') {
      confirmForgetPair();
    } else if (act === 'clear-history-filter') {
      _historyPairFilter = '';
      void loadHistory('');
    } else if (act === 'browse-local' && _sheet && _sheet.kind === 'pair') {
      const input = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-local'));
      /** @type {any} */ (window).openFolderBrowser?.(input?.value || '/mnt/user/', (/** @type {string} */ path) => {
        if (input) input.value = path;
        if (_sheet && _sheet.kind === 'pair') _sheet.local = path;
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
      const u = currentUser();
      if (canOpen('shares', u)) {
        /** @type {any} */ (window).openManagementSection?.('mgmt-pane-storage-shares');
      } else if (canOpen('account', u)) {
        /** @type {any} */ (window).openManagementSection?.('mgmt-pane-account');
      }
    } else if (isPhoneShell() && !target.closest('button, a, input, select, summary, details')) {
      const row = target.closest('.sy-pair-row[data-pair-id]');
      const pid = row?.getAttribute('data-pair-id') || '';
      const pair = pid ? (_overview?.cloud_pairs || []).find((p) => String(p.id) === pid) : null;
      if (pair) openPairActionSheet(pair);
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
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const tablist = /** @type {HTMLElement | null} */ (win.querySelector('#sy-tablist'));
  if (tablist) {
    const chipBar = attachFilterChipBar(tablist);
    _stopSideScroll = () => chipBar.destroy();
  }
  const bodyEl = /** @type {HTMLElement | null} */ (win.querySelector('#sy-body'));
  if (bodyEl) _stopCardTables = attachMobileCardTables(bodyEl, 'table.kb-datatable');
  /** @type {any} */ (win).pageBack = () => {
    if (_sheet) {
      closeSheet();
      return true;
    }
    return false;
  };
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
  syncPhoneHeader();
  return win;
}

/**
 * Open the unified Sync Hub window.
 * @param {{ tab?: string, view?: string, addLocal?: string, syncAll?: boolean } | string | null} [opts]
 */
export async function openSyncApp(opts = null) {
  if (!canOpen('sync', currentUser())) {
    showToast(t('sy.no_access', 'Sync is only available to adults and administrators.'), 'error');
    return;
  }
  const addLocal = opts && typeof opts === 'object' ? String(opts.addLocal || '').trim() : '';
  const syncAll = Boolean(opts && typeof opts === 'object' && opts.syncAll);
  const reqTab = typeof opts === 'string' ? opts : opts?.tab || opts?.view || (addLocal ? 'cloud' : '');
  if (reqTab) _activeTab = normalizeTab(reqTab);
  showWindow();
  applyPendingAppState(DOCK_ID);
  let hasCachedOverview = false;
  if (!_overview) {
    const cachedOverview = readSwr('sync:overview')?.data;
    if (cachedOverview && typeof cachedOverview === 'object') {
      _overview = cachedOverview;
      hasCachedOverview = true;
    }
  }
  if (_activeTab === 'cloud' && !_historyLoaded) {
    const cachedHist = readSwr('sync:history')?.data;
    if (Array.isArray(cachedHist)) {
      _historyRuns = cachedHist;
      _historyLoaded = true;
    }
  }
  renderAll();
  if (_activeTab === 'cloud') {
    await Promise.all([
      loadOverview({ skipHistory: true, keepCachedOnError: hasCachedOverview }),
      loadHistory(_historyPairFilter),
    ]);
  } else {
    await loadOverview({ keepCachedOnError: hasCachedOverview });
  }
  if (!isOpen()) return;
  if (addLocal && canManageCloud()) {
    openPairSheet(null, null, { local: addLocal });
  } else if (syncAll && canManageCloud()) {
    void triggerSyncAll();
  }
}

export default { openSyncApp, closeSyncApp };
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    tab: _activeTab,
    historyPairFilter: String(_historyPairFilter || '').slice(0, 120),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.tab === 'string' && snap.tab) _activeTab = /** @type {any} */ (snap.tab);
    if (typeof snap.historyPairFilter === 'string') _historyPairFilter = snap.historyPairFilter.slice(0, 120);
    if (document.getElementById(WIN_ID)?.classList?.contains('open')) renderAll();
  },
});
