/**
 * Jobs centre (Batch 4), the top bar's ⇅ panel: the quick view of everything running and recently
 * finished, from /api/jobs, with progress and cancel. A top-bar button shows how many jobs are
 * running. Its "Open Jobs" link opens the Jobs app (jobs-app.js, jobscv-a), which adds what waits,
 * what comes up on a schedule and today's finished jobs; Start, the dock and #/jobs open the app.
 *
 * Copies, moves, uploads and deletes (transfer-center.js, loaded when the panel opens) are rows of
 * the same list, with the Transfers panel's pause, resume, undo and dismiss: Now (a job that failed
 * today first) and Finished, and for administrators, who see everyone's jobs, Mine and Everyone.
 */
import { api, auth } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { escapeHtml } from '../utils.js';
import { formatBytes, formatDateTime, formatNumber } from '../format.js';
import { t } from '../i18n.js';
import { bringToFront, makeDraggable } from './dock.js';
import { showToast } from '../toast.js';
import { announceChange } from '../a11y.js';
import { KibotoEventBus } from '../event-bus.js';

export const BADGE_POLL_MS = 15000;
export const IDLE_BADGE_POLL_MS = 60000;
const OPEN_POLL_MS = 2000;
const EVENT_COALESCE_MS = 100;
let _badgeTimer = null;
let _badgeIntervalMs = IDLE_BADGE_POLL_MS;
let _badgeInitialized = false;
let _jobsBooted = false;
let _signedOut = false;
let _hasActiveJobs = false;
let _openTimer = null;
let _reqSeq = 0;
let _appliedSeq = 0;
let _inFlight = null;
let _trailingQueued = false;
let _coalesceTimer = null;
let _win = null;
let _tab = 'now'; // Now or Finished
let _scope = 'everyone'; // Mine or Everyone, for those who see everyone's jobs
let _data = null; // the last /api/jobs answer
let _xfer = null; // transfer-center.js's transferCenter, once loaded
// Now: running, waiting, paused, and a transfer a restart stopped (it waits for Resume or Dismiss)
const NOW = new Set(['queued', 'running', 'paused', 'interrupted']);
const RUNNING = new Set(['queued', 'running', 'paused']);

const KIND = {
  transfer: ['jobs.kind_transfer', 'File transfer'],
  media_import: ['jobs.kind_media_import', 'Media import'],
  ai_reindex: ['jobs.kind_ai_reindex', 'AI index'],
  cloud_sync: ['jobs.kind_cloud_sync', 'Cloud sync'],
  backup: ['jobs.kind_backup', 'Backup'],
  ai_index: ['jobs.kind_ai_index', 'AI search'],
  thumbnails: ['jobs.kind_thumbnails', 'Thumbnails'],
  video: ['jobs.kind_video', 'Video'],
  docker_cleanup: ['jobs.kind_docker_cleanup', 'Docker'],
  model_download: ['jobs.kind_model_download', 'AI model'],
  app_install: ['jobs.kind_app_install', 'App'],
  vm_download: ['jobs.kind_vm_download', 'Virtual machine'],
  smart_test: ['jobs.kind_smart_test', 'Drive test'],
  storage_check: ['jobs.kind_storage_check', 'Storage check'],
  mover: ['jobs.kind_mover', 'Mover'],
  replication: ['jobs.kind_replication', 'Replication'],
  photo_captions: ['jobs.kind_photo_captions', 'Photo captions'],
  photo_vectors: ['jobs.kind_photo_vectors', 'Photo search'],
  photo_thumbs: ['jobs.kind_photo_thumbs', 'Photo thumbnails'],
  restore: ['jobs.kind_restore', 'Restore'],
  rollback: ['jobs.kind_rollback', 'Snapshot'],
  convert: ['jobs.kind_convert', 'Snapshot'],
  photo_import: ['jobs.kind_photo_import', 'Photo import'],
  // uploads and deletes run in this browser (transfer-center.js)
  upload: ['jobs.kind_upload', 'Upload'],
  delete: ['jobs.kind_delete', 'Delete'],
  trash: ['jobs.kind_delete', 'Delete'],
  app_update: ['jobs.kind_app_update', 'App update'],
  apps_update_all: ['jobs.kind_app_update', 'App update'],
  app_scan: ['jobs.kind_app_scan', 'App check'],
  stack_apply: ['jobs.kind_app_install', 'App'],
  storage_analysis: ['jobs.kind_storage_analysis', 'Space used'],
  dup_files: ['jobs.kind_dup_files', 'Duplicate files'],
  vm_clone: ['jobs.kind_vm', 'Virtual machine'],
  vm_move: ['jobs.kind_vm', 'Virtual machine'],
  vm_compact: ['jobs.kind_vm', 'Virtual machine'],
  vm_copy_out: ['jobs.kind_vm', 'Virtual machine'],
  vm_export: ['jobs.kind_vm', 'Virtual machine'],
  vm_import: ['jobs.kind_vm', 'Virtual machine'],
  vm_place: ['jobs.kind_vm', 'Virtual machine'],
  vm_backup: ['jobs.kind_vm_backup', 'Virtual machine backup'],
  vm_plan: ['jobs.kind_vm_backup', 'Virtual machine backup'],
  vm_plan_test: ['jobs.kind_vm_backup', 'Virtual machine backup'],
  vm_plan_restore: ['jobs.kind_restore', 'Restore'],
  system_disk_move: ['jobs.kind_system_disk_move', 'System disk'],
  zfs_add: ['jobs.kind_zfs_add', 'ZFS'],
  kept_copy: ['jobs.kind_kept_copy', 'Kept copy'],
  face_model: ['jobs.kind_model_download', 'AI model'],
  faces: ['jobs.kind_faces', 'People in photos'],
  captions: ['jobs.kind_captions', 'Captions'],
};
const STATUS = {
  queued: ['jobs.status_queued', 'Waiting'],
  running: ['jobs.status_running', 'Running'],
  paused: ['jobs.status_paused', 'Paused'],
  done: ['jobs.status_done', 'Done'],
  error: ['jobs.status_error', 'Failed'],
  cancelled: ['jobs.status_cancelled', 'Cancelled'],
  partial: ['jobsapp.partly', 'Partly done'],
  interrupted: ['transfers.interrupted', 'Stopped by a restart'],
};
const label = (map, key) => (map[key] ? t(map[key][0], map[key][1]) : key);

/** A job's kind in the reader's words ("Backup"), or the kind itself when it has no name. */
export const kindLabel = (/** @type {string} */ kind) => label(KIND, kind);

/** Local midnight before `now` (ms), in seconds as the server counts. */
export function dayStart(now = Date.now()) {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime() / 1000;
}

/** Jobs that need a look: a transfer a restart stopped, and a job that failed today. */
export function needsYou(merged, now = Date.now()) {
  const since = dayStart(now);
  return [
    ...merged.now.filter((j) => j.status === 'interrupted'),
    ...merged.finished.filter((j) => j.status === 'error' && (j.finished_at || 0) >= since),
  ];
}

/**
 * A detail's values as the reader reads them: each `x_bytes` becomes `x` in their number format
 * ("1,2 GB"), every other number too ("12.345", A11-UX-5) but `n`, which a plural counts, and the
 * storage note (a parity check is running) is kept apart, to follow the line.
 */
export function detailValues(params) {
  const out = { ...(params || {}) };
  for (const [k, v] of Object.entries(params || {})) {
    if (typeof v !== 'number') continue;
    if (k.endsWith('_bytes')) out[k.slice(0, -6)] = formatBytes(v);
    else if (k !== 'n') out[k] = formatNumber(v);
  }
  return out;
}

/** A job's error, or else its detail line, in the reader's language when the server sent a key. */
export function jobDetail(job) {
  if (job.error_id) return t(job.error_id, job.error || '', job.error_params || {});
  if (job.error) return job.error;
  if (!job.detail_id) return job.detail || '';
  const params = detailValues(job.detail_params);
  const line = t(job.detail_id, job.detail || '', params);
  return params.slow_id ? `${line} ${t(params.slow_id, params.slow || '')}`.trim() : line;
}

/** A job's title in the reader's language when the server says how (NUX-3), else as sent. */
export function jobTitle(job) {
  return job && job.title_id ? t(job.title_id, job.title || '', job.title_params || {}) : (job && job.title) || '';
}

/** A job's progress as the source gives it, to one decimal (a parity check's 66.7 %, not 67 %). */
export function jobPercent(pct) {
  return t('jobs.percent', '{p}%', { p: formatNumber(pct, { maximumFractionDigits: 1 }) });
}

export function jobRowHtml(job, active) {
  const pct = typeof job.percent === 'number' ? Math.max(0, Math.min(100, job.percent)) : null;
  const bar = active
    ? `<div class="jobs-bar" role="progressbar" aria-label="${escapeHtml(jobTitle(job))}" aria-valuemin="0" aria-valuemax="100"${
        pct === null ? '' : ` aria-valuenow="${Math.round(pct)}"`
      }><span class="jobs-bar-fill${pct === null ? ' is-indeterminate' : ''}" style="width:${pct === null ? 40 : pct}%"></span></div>`
    : '';
  const when = active
    ? ''
    : `<span class="jobs-when">${escapeHtml(formatDateTime(job.finished_at ? job.finished_at * 1000 : null, undefined, ''))}</span>`;
  const cancel =
    active && job.can_cancel
      ? `<button type="button" class="jobs-cancel" data-job-cancel="${escapeHtml(job.id)}">${escapeHtml(t('jobs.cancel', 'Cancel'))}</button>`
      : '';
  // a transfer's own buttons (transfer-center.js actsOf): pause, resume, undo, dismiss, cancel
  const acts = (job.acts || [])
    .map(
      ([act, name]) =>
        `<button type="button" class="${act === 'cancel' ? 'jobs-cancel' : 'jobs-act'}" data-act="${escapeHtml(act)}" data-id="${escapeHtml(job.id)}">${escapeHtml(name)}</button>`
    )
    .join('');
  const detail = jobDetail(job);
  const file = job.file
    ? `<div class="jobs-detail jobs-file" title="${escapeHtml(job.file)}">${escapeHtml(job.file)}</div>`
    : '';
  return `<li class="jobs-row is-${escapeHtml(job.status)}">
    <div class="jobs-row-head">
      <span class="jobs-kind">${escapeHtml(label(KIND, job.kind))}</span>
      <span class="jobs-title">${escapeHtml(jobTitle(job))}</span>
      <span class="jobs-status">${escapeHtml(label(STATUS, job.status))}${pct !== null && active ? ` · ${escapeHtml(jobPercent(pct))}` : ''}</span>
      ${when}${cancel}${acts ? `<span class="jobs-acts">${acts}</span>` : ''}
    </div>
    ${bar}${file}
    ${detail ? `<div class="jobs-detail">${escapeHtml(detail)}</div>` : ''}
  </li>`;
}

/** The account signed in here (route-access.js keeps it), or null. */
function me() {
  return /** @type {any} */ (globalThis).kibotoUser || null;
}

/** Whether this account sees everyone's jobs: the server's rule (backend/api/jobs.py _everyone). */
export function seesEveryone(user = me()) {
  const scopes = user?.scopes || [];
  return scopes.includes('*') || scopes.includes('system:*') || scopes.includes('system:manage');
}

/**
 * The server's jobs and this browser's transfers (transfer-center.js asJob) as one list, Now and
 * Finished, each newest first. A transfer the transfers stream knows is one row, its own (with
 * pause, undo and the rest), not also the server's job of it (transfer:<id>).
 */
export function mergeJobs(data, transfers = []) {
  const known = new Set(transfers.map((j) => `transfer:${j.id}`));
  const all = [...((data && data.active) || []), ...((data && data.history) || [])]
    .filter((j) => !known.has(j.id))
    .concat(transfers);
  const now = all.filter((j) => NOW.has(j.status)).sort((a, b) => (b.started_at || 0) - (a.started_at || 0));
  const finished = all.filter((j) => !NOW.has(j.status)).sort((a, b) => (b.finished_at || 0) - (a.finished_at || 0));
  return { now, finished };
}

/** Mine: the jobs this person started (uploads and deletes in this browser too); system jobs and
 *  other people's stay under Everyone. */
export function onlyMine(list, user = me()) {
  const name = String(user?.username || '').toLowerCase();
  return list.filter((j) => j.mine || (name && String(j.owner || '').toLowerCase() === name));
}

/** Draws both lists from the last answer and the transfers (`data` null: the last answer again). */
export function renderJobs(data, root = document) {
  if (data) _data = data;
  const merged = mergeJobs(_data, _xfer ? _xfer.asJobs() : []);
  const running = merged.now.filter((j) => RUNNING.has(j.status)).length;
  const everyone = seesEveryone();
  const mine = everyone && _scope === 'mine';
  const failed = needsYou(merged).filter((j) => j.status === 'error'); // a failure today leads Now
  const active = [...failed, ...merged.now].filter((j) => !mine || onlyMine([j]).length);
  const history = (mine ? onlyMine(merged.finished) : merged.finished).slice(0, 30);
  const find = (/** @type {string} */ id) =>
    root.getElementById ? root.getElementById(id) : root.querySelector(`#${id}`);
  const run = find('jobs-active-list');
  const rec = find('jobs-history-list');
  const scope = find('jobs-scope');
  if (scope) scope.hidden = !everyone;
  const nowN = find('jobs-now-n');
  if (nowN) nowN.textContent = active.length ? String(active.length) : '';
  if (run) {
    run.innerHTML = active.length
      ? active.map((j) => jobRowHtml(j, j.status !== 'error')).join('')
      : `<li class="jobs-empty">${escapeHtml(t('jobs.none_running', 'Nothing is running. Copies, imports, backups and AI indexing show up here.'))}</li>`;
  }
  const clear = /** @type {HTMLButtonElement | null} */ (
    root.getElementById ? root.getElementById('jobs-history-clear') : root.querySelector('#jobs-history-clear')
  );
  if (clear) clear.hidden = !history.length;
  if (rec) {
    rec.innerHTML = history.length
      ? history.map((j) => jobRowHtml(j, false)).join('')
      : `<li class="jobs-empty">${escapeHtml(t('jobs.none_recent', 'No finished tasks yet.'))}</li>`;
  }
  // Reuse the existing task refresh for the dock. Only the signal leaves this panel.
  KibotoEventBus.emit(
    'jobs:storage-check',
    merged.now.some((j) => j.kind === 'storage_check' && j.status === 'running')
  );
  const serverActive = ((_data && _data.active) || []).some((j) => !j.status || RUNNING.has(j.status));
  _hasActiveJobs = running > 0 || serverActive;
  if (_badgeInitialized) _scheduleBadgePoll();
  setJobsBadge(running);
  const runningList = merged.now.filter((j) => RUNNING.has(j.status));
  const primary = runningList.find((j) => j.status === 'running') || runningList[0] || null;
  const rawPct = primary ? (primary.percent ?? primary.pct ?? primary.progress) : null;
  const pct =
    typeof rawPct === 'number' && Number.isFinite(rawPct) ? Math.max(0, Math.min(100, Math.round(rawPct))) : null;
  const sub = primary ? jobDetail(primary) || primary.file || '' : '';
  KibotoEventBus.emit('jobs:summary', {
    count: running,
    title: primary ? jobTitle(primary) || label(KIND, primary.kind) : '',
    pct,
    sub,
  });
  // UX-28: say when the number of running jobs changes, not each progress update
  announceChange(
    'jobs-running',
    running
      ? t('a11y.jobs_running', '{n, plural, one {# task running} other {# tasks running}}', { n: running })
      : t('a11y.jobs_none', 'No tasks running.')
  );
}

function _refreshOnJobEvent() {
  if (!_badgeInitialized || _signedOut || document.hidden) return;
  if (_inFlight || _coalesceTimer) {
    _trailingQueued = true;
    return;
  }
  refreshJobs({ trailing: true });
  _coalesceTimer = setTimeout(() => {
    _coalesceTimer = null;
    if (_trailingQueued && !_inFlight) {
      _trailingQueued = false;
      if ((_badgeInitialized || isShown()) && !_signedOut && !document.hidden) {
        refreshJobs({ trailing: true });
      }
    }
  }, EVENT_COALESCE_MS);
}

function _stopForSignOut() {
  clearInterval(_badgeTimer);
  clearInterval(_openTimer);
  clearTimeout(_coalesceTimer);
  _badgeTimer = null;
  _openTimer = null;
  _coalesceTimer = null;
  _trailingQueued = false;
  _inFlight = null;
  _reqSeq += 1;
  _appliedSeq = _reqSeq;
  _badgeInitialized = false;
  _signedOut = true;
  _badgeIntervalMs = IDLE_BADGE_POLL_MS;
  _hasActiveJobs = false;
  _data = null;
  setJobsBadge(0);
  KibotoEventBus.emit('jobs:summary', { count: 0, title: '', pct: null, sub: '' });
}

function _resumeAfterSignIn(user = null) {
  const authed = Boolean(user) || (typeof auth?.hasToken === 'function' && auth.hasToken());
  if (!authed) return;
  _signedOut = false;
  if (_jobsBooted && !_badgeInitialized) {
    _badgeInitialized = true;
    _scheduleBadgePoll();
    _refreshOnJobEvent();
  }
}

// the transfers change between two answers from the server: the count and the lists follow at once
// (fires up to 60x/s during uploads/copies, so render locally without polling /api/jobs)
KibotoEventBus.on('transfers:changed', (center) => {
  if (center) _xfer = center;
  renderJobs(null);
});
// File Explorer's Transfers button and menu entry (transfer-center.js toggle) open and close the panel
KibotoEventBus.on('jobs:open', (/** @type {{tab?: string, scope?: string}} */ opts) => openJobsCentre(opts || {}));
KibotoEventBus.on('jobs:close', () => closeJobsCentre());
// an operation taking longer than a moment: the button calls for a look instead of a window popping up
KibotoEventBus.on('jobs:pulse', () => {
  _refreshOnJobEvent();
  const btn = document.getElementById('topbar-jobs-btn');
  if (!btn) return;
  btn.classList.remove('is-pulse');
  void btn.offsetWidth; // starts the pulse again when it is still running
  btn.classList.add('is-pulse');
  setTimeout(() => btn.classList.remove('is-pulse'), 1600);
});
KibotoEventBus.on('auth:logout', _stopForSignOut);
KibotoEventBus.on('auth:required', _stopForSignOut);
KibotoEventBus.on('auth:login', () => _resumeAfterSignIn());
KibotoEventBus.on('session:user', (user) => _resumeAfterSignIn(user));
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && _badgeInitialized && !_signedOut) {
      _refreshOnJobEvent();
    }
  });
}

/** Shows Now or Finished, and Mine or Everyone, as chosen. */
function showChoice() {
  if (!_win) return;
  for (const tab of /** @type {NodeListOf<HTMLElement>} */ (_win.querySelectorAll('[data-jobs-tab]'))) {
    const on = tab.dataset.jobsTab === _tab;
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
    const panel = _win.querySelector(`#${tab.getAttribute('aria-controls')}`);
    if (panel) /** @type {HTMLElement} */ (panel).hidden = !on;
  }
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (_win.querySelectorAll('[data-jobs-scope]')))
    b.setAttribute('aria-pressed', String(b.dataset.jobsScope === _scope));
  renderJobs(null);
}

/** This browser's transfers as job rows (empty until they are loaded). */
export const transfersNow = () => (_xfer ? _xfer.asJobs() : []);

/** A transfer's own button (pause, resume, undo, dismiss, cancel) pressed in the panel or the app. */
export const transferAction = (/** @type {Event} */ e) => _xfer?.onAction(e);

/** Loads the transfers and connects them to the server's live list, whatever opened the panel. */
export function loadTransfers() {
  return import('./transfer-center.js')
    .then((m) => {
      _xfer = m.transferCenter;
      _xfer.connect();
      renderJobs(null);
    })
    .catch((err) => console.warn('[Kiboto] the transfers could not load', err));
}

let _jobsShown = 0;
// the button's name follows the language, also when it arrives after the first count
window.addEventListener('kiboto:lang-changed', () => setJobsBadge(_jobsShown));

export function setJobsBadge(n) {
  _jobsShown = n;
  KibotoEventBus.emit('jobs:count', n);
  const badge = document.getElementById('topbar-jobs-count');
  const btn = document.getElementById('topbar-jobs-btn');
  if (badge) {
    badge.textContent = String(n);
    badge.hidden = n === 0;
  }
  if (btn) {
    btn.classList.toggle('has-jobs', n > 0);
    btn.setAttribute(
      'aria-label',
      n > 0
        ? t('jobs.button_running', '{n, plural, one {# task running} other {# tasks running}}', { n })
        : t('jobs.title', 'Tasks')
    );
  }
}

/** Removes the finished jobs from Recent; running ones stay. */
export async function clearJobHistory() {
  try {
    await api.post('/api/jobs/history/clear', {});
  } catch (e) {
    showToast(t('jobs.clear_failed', 'The list could not be cleared.'), 'error');
  }
  if (_xfer) await _xfer.clearFinished(); // finished transfers too
  return refreshJobs({ trailing: true });
}

export function getCachedJobsData() {
  return _data || readSwr('jobs:list')?.data || null;
}

/**
 * Fetches `/api/jobs` with single-flight coalescing and a monotonic sequence guard so
 * out-of-order or pre-logout responses never overwrite newer state.
 * @param {{trailing?: boolean, force?: boolean}} [opts]
 */
export function refreshJobs(opts = {}) {
  if (_inFlight && !opts.force) {
    if (opts.trailing) _trailingQueued = true;
    return _inFlight;
  }
  const seq = ++_reqSeq;
  const run = (async () => {
    try {
      const data = await api.get('/api/jobs');
      if (seq < _appliedSeq || seq !== _reqSeq) return null;
      _appliedSeq = seq;
      writeSwr('jobs:list', data);
      if (_data === null || !isSwrSame(_data, data) || (_win && !_win.querySelector('#jobs-active-list li'))) {
        renderJobs(data);
      }
      return data;
    } catch (e) {
      return null;
    } finally {
      if (_inFlight === run) {
        _inFlight = null;
      }
      if (_trailingQueued && !_coalesceTimer && !_inFlight) {
        _trailingQueued = false;
        if ((_badgeInitialized || isShown()) && !_signedOut && !document.hidden) {
          refreshJobs({ trailing: true });
        }
      }
    }
  })();
  _inFlight = run;
  return run;
}

function ensureWindow() {
  if (_win) return _win;
  _win = document.getElementById('jobs-centre-window');
  if (!_win) {
    const el = document.createElement('div');
    el.id = 'jobs-centre-window';
    el.className = 'os-window jobs-centre-window';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-labelledby', 'jobs-centre-title');
    el.hidden = true;
    el.innerHTML = `
      <div class="os-window-header">
        <div class="os-window-title" id="jobs-centre-title">${escapeHtml(t('jobs.title', 'Tasks'))}</div>
        <div class="os-window-controls">
          <button class="win-btn close-btn" id="jobs-centre-close" title="${escapeHtml(t('window.close', 'Close'))}" data-i18n-title="window.close" aria-label="${escapeHtml(t('window.close', 'Close'))}" data-i18n-aria-label="window.close"></button>
        </div>
      </div>
      <div class="jobs-body">
        <div class="jobs-switches">
          <div class="jobs-seg" role="tablist" aria-label="${escapeHtml(t('jobs.title', 'Tasks'))}" data-i18n-aria-label="jobs.title">
            <button type="button" class="jobs-seg-btn" role="tab" id="jobs-tab-now" aria-controls="jobs-now" data-jobs-tab="now">${escapeHtml(t('jobs.now', 'Now'))} <span class="jobs-seg-n" id="jobs-now-n"></span></button>
            <button type="button" class="jobs-seg-btn" role="tab" id="jobs-tab-finished" aria-controls="jobs-finished" data-jobs-tab="finished">${escapeHtml(t('jobs.finished', 'Finished'))}</button>
          </div>
          <div class="jobs-seg" role="group" id="jobs-scope" aria-label="${escapeHtml(t('jobs.whose', 'Whose tasks'))}" data-i18n-aria-label="jobs.whose" hidden>
            <button type="button" class="jobs-seg-btn" data-jobs-scope="mine">${escapeHtml(t('jobs.mine', 'Mine'))}</button>
            <button type="button" class="jobs-seg-btn" data-jobs-scope="everyone">${escapeHtml(t('jobs.everyone', 'Everyone'))}</button>
          </div>
          <button type="button" class="jobs-open-app" id="jobs-open-app">${escapeHtml(t('jobs.open_app', 'Open Tasks ›'))}</button>
        </div>
        <div role="tabpanel" id="jobs-now" aria-labelledby="jobs-tab-now">
          <ul id="jobs-active-list" class="jobs-list"></ul>
        </div>
        <div role="tabpanel" id="jobs-finished" aria-labelledby="jobs-tab-finished" hidden>
          <div class="jobs-heading-row">
            <button type="button" class="jobs-clear" id="jobs-history-clear" hidden>${escapeHtml(t('jobs.clear', 'Clear'))}</button>
          </div>
          <ul id="jobs-history-list" class="jobs-list"></ul>
        </div>
      </div>`;
    document.body.appendChild(el);
    _win = el;
  }
  const on = (sel, fn) =>
    _win.querySelector(sel)?.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation(); // not a drag of the title bar
      fn();
    });
  on('#jobs-centre-close', closeJobsCentre);
  on('#jobs-open-app', () => openJobsCentre({ app: true }));
  on('#jobs-history-clear', clearJobHistory);
  _win.addEventListener('keydown', (/** @type {KeyboardEvent} */ e) => {
    // the arrow keys move between Now and Finished (a tab list)
    const tab = /** @type {HTMLElement} */ (e.target).closest?.('[data-jobs-tab]');
    if (!tab || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault();
    _tab = _tab === 'now' ? 'finished' : 'now';
    if (e.key === 'Home') _tab = 'now';
    if (e.key === 'End') _tab = 'finished';
    showChoice();
    /** @type {HTMLElement | null} */ (_win.querySelector(`[data-jobs-tab="${_tab}"]`))?.focus();
  });
  _win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const choice = target.closest('[data-jobs-tab], [data-jobs-scope]');
    if (choice) {
      const el = /** @type {HTMLElement} */ (choice);
      if (el.dataset.jobsTab) _tab = el.dataset.jobsTab;
      if (el.dataset.jobsScope) _scope = el.dataset.jobsScope;
      showChoice();
      return;
    }
    if (target.closest('[data-act]')) {
      _xfer?.onAction(e); // a transfer's pause, resume, undo, dismiss or cancel
      return;
    }
    const btn = target.closest('[data-job-cancel]');
    if (!btn) return;
    btn.disabled = true;
    try {
      await api.post(`/api/jobs/${encodeURIComponent(btn.dataset.jobCancel)}/cancel`, {});
      showToast(t('jobs.cancelling', 'Cancelling…'), 'info');
    } catch (err) {
      showToast(t('jobs.cancel_failed', 'That task can no longer be cancelled.'), 'error');
    }
    refreshJobs({ trailing: true });
  });
  try {
    makeDraggable(_win, _win.querySelector('.os-window-header'));
  } catch (e) {
    /* window manager not ready (tests) */
  }
  return _win;
}

// The window manager shows windows with an inline display, so the hidden attribute alone
// does not hide this one: hiding sets display none too, showing removes it.
function isShown() {
  return Boolean(_win && !_win.hidden && _win.style.display !== 'none' && !_win.classList.contains('window-minimized'));
}

/**
 * Opens the panel; `tab` (now, finished) and `scope` (mine, everyone) pick what it shows first.
 * With `app` it opens the Jobs app instead (Start, the dock, #/jobs and the panel's own link),
 * loaded the first time; the panel closes, the app holds everything it shows.
 * @param {{tab?: string, scope?: string, app?: boolean}} [opts]
 */
export function openJobsCentre(opts = {}) {
  if (opts.app) {
    if (isShown()) closeJobsCentre();
    return import('./jobs-app.js')
      .then((m) => m.openJobsApp())
      .catch((err) => console.error('Could not open Jobs:', err));
  }
  if (opts.tab === 'now' || opts.tab === 'finished') _tab = opts.tab;
  if (opts.scope === 'mine' || opts.scope === 'everyone') _scope = opts.scope;
  const win = ensureWindow();
  win.hidden = false;
  win.classList.remove('window-minimized');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  try {
    bringToFront(win);
  } catch (e) {
    /* tests */
  }
  if (!_data) {
    const cached = readSwr('jobs:list')?.data;
    if (cached) _data = cached;
  }
  showChoice();
  refreshJobs();
  loadTransfers();
  KibotoEventBus.emit('jobs:shown', true);
  clearInterval(_openTimer);
  _openTimer = setInterval(() => {
    if (isShown() && !document.hidden) refreshJobs();
  }, OPEN_POLL_MS);
}

function _scheduleBadgePoll() {
  if (!_badgeInitialized) return;
  const wantMs = _hasActiveJobs ? BADGE_POLL_MS : IDLE_BADGE_POLL_MS;
  if (_badgeTimer && _badgeIntervalMs === wantMs) return;
  clearInterval(_badgeTimer);
  _badgeIntervalMs = wantMs;
  _badgeTimer = setInterval(() => {
    if (!document.hidden && !isShown()) refreshJobs();
  }, _badgeIntervalMs);
}

export function closeJobsCentre() {
  if (_win) {
    _win.hidden = true;
    _win.classList.remove('open', 'active-window');
    _win.style.setProperty('display', 'none', 'important');
  }
  clearInterval(_openTimer);
  _openTimer = null;
  _scheduleBadgePoll();
  KibotoEventBus.emit('jobs:shown', false);
}

export function initJobsCentre() {
  // the top bar's button is in index.html, so it is there from the first frame (instant refresh); the
  // name stays Jobs, the tip says what is in it (copies and uploads too, D5)
  const btn = document.getElementById('topbar-jobs-btn');
  if (btn && !btn.dataset.wired) {
    btn.dataset.wired = '1';
    btn.addEventListener('click', () => openJobsCentre());
  }
  window.openJobsCentre = openJobsCentre;
  clearInterval(_badgeTimer);
  clearTimeout(_coalesceTimer);
  _badgeTimer = null;
  _coalesceTimer = null;
  _trailingQueued = false;
  _jobsBooted = true;
  _signedOut = false;
  _badgeInitialized = true;
  _hasActiveJobs = false;
  if (!_data) {
    const cached = readSwr('jobs:list')?.data;
    if (cached) renderJobs(cached);
  }
  _scheduleBadgePoll();
  refreshJobs();
}

export function _resetJobsCentreForTesting() {
  clearInterval(_badgeTimer);
  clearInterval(_openTimer);
  clearTimeout(_coalesceTimer);
  _badgeTimer = null;
  _badgeIntervalMs = IDLE_BADGE_POLL_MS;
  _badgeInitialized = false;
  _jobsBooted = false;
  _signedOut = false;
  _hasActiveJobs = false;
  _openTimer = null;
  _coalesceTimer = null;
  _inFlight = null;
  _trailingQueued = false;
  _reqSeq = 0;
  _appliedSeq = 0;
  _win = null;
  _tab = 'now';
  _scope = 'everyone';
  _data = null;
  _xfer = null;
}
