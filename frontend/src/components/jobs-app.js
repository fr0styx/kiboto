/**
 * Jobs (jobscv-a): the app for the work Kiboto does, opened from Start, the dock, #/jobs and the top
 * bar's ⇅ panel ("Open Jobs"). One page, as the board draws it: jobs that need you (a failure with
 * why and what to do), what runs now (progress, time left, who started it, Pause and Cancel), what
 * waits and for what (a sleeping drive is woken only after "Start now" asks), today's finished jobs,
 * and beside them "Coming up": the scheduled work of every app, with "Change ›" links for
 * administrators. On a phone the three parts are tabs: Now, Coming up, Finished.
 *
 * The server decides who sees what (/api/jobs, /api/jobs/coming-up) and checks every action again;
 * this window only draws. Loaded the first time it opens, never with the page.
 */
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { loadTexts, t } from '../i18n.js';
import { html } from '../html.js';
import { formatDate, formatDateTime, formatTime } from '../format.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { announceA11y } from '../a11y.js';
import { wireTablist } from './tab-a11y.js';
import { bringToFront, makeDraggable } from './dock.js';
import {
  clearJobHistory,
  dayStart,
  _resetJobsCentreForTesting,
  getCachedJobsData,
  jobDetail,
  jobPercent,
  jobTitle,
  kindLabel,
  loadTransfers,
  mergeJobs,
  needsYou,
  onlyMine,
  seesEveryone,
  transferAction,
  transfersNow,
} from './jobs-centre.js';
import { backupAdvice } from './backup-advice.js';
import { errorWords } from './transfer-center.js';
import '../styles/jobs-app-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('jobs');

export const WIN_ID = 'jobs-app-window';
export const DOCK_ID = 'jobs';
const ICON = '#i-chip';
const POLL_MS = 2000;
const COMING_MS = 60000;

// the board's line icons, and which a job's kind wears (with its tint)
const PATHS = {
  backup: 'M12 3a9 9 0 1 0 9 9 M21 3v6h-6 M12 7v5l3 2',
  copy: 'M9 9h11v11H9z M5 15H4V4h11v1',
  card: 'M6 3h9l4 4v14H6z M10 8v3 M13 8v3 M16 8v3',
  upload: 'M12 20V9 M7 14l5-5 5 5 M5 4h14',
  kib: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z',
  check: 'M3 6h18v5H3z M3 13h18v5H3z M7 8.5h.01 M7 15.5h.01',
  video: 'M3 6h13v12H3z M16 10l5-3v10l-5-3',
  move: 'M5 12h14 M13 6l6 6-6 6',
  app: 'M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z',
  done: 'M5 12l5 5 9-10',
  stop: 'M6 12h12',
  moon: 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z',
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  pause: 'M8 5v14 M16 5v14',
  play: 'M7 5l12 7-12 7z',
  x: 'M18 6L6 18 M6 6l12 12',
  full: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M12 10v4 M12 16.5h.01',
  code: 'M4 17l6-6-6-6 M12 19h8', // a prompt: your own script (as its rows in Settings)
};
/** kind -> [icon, tint] */
const LOOK = {
  transfer: ['copy', 'teal'],
  delete: ['move', 'teal'],
  trash: ['move', 'teal'],
  media_import: ['card', 'teal'],
  photo_import: ['card', 'teal'],
  upload: ['upload', 'blue'],
  cloud_sync: ['upload', 'blue'],
  vm_download: ['upload', 'blue'],
  model_download: ['upload', 'blue'],
  ai_index: ['kib', 'kib'],
  ai_reindex: ['kib', 'kib'],
  photo_vectors: ['kib', 'kib'],
  photo_captions: ['kib', 'kib'],
  captions: ['kib', 'kib'],
  face_model: ['kib', 'kib'],
  backup: ['backup', 'teal'],
  replication: ['backup', 'teal'],
  vm_backup: ['backup', 'teal'],
  restore: ['backup', 'teal'],
  rollback: ['backup', 'teal'],
  kept_copy: ['backup', 'teal'],
  thumbnails: ['video', 'teal'],
  photo_thumbs: ['video', 'teal'],
  faces: ['kib', 'kib'],
  video: ['video', 'teal'],
  mover: ['move', 'teal'],
  system_disk_move: ['move', 'teal'],
  smart_test: ['check', 'teal'],
  storage_check: ['check', 'teal'],
  zfs_add: ['check', 'teal'],
  storage_analysis: ['check', 'teal'],
  dup_files: ['check', 'teal'],
  script: ['code', 'teal'],
};
/** The app a job's kind lives in: its "Open …" button on a failure. */
const KIND_APP = {
  backup: 'backup',
  replication: 'backup',
  cloud_sync: 'backup',
  vm_backup: 'backup',
  restore: 'backup',
  rollback: 'backup',
  app_install: 'containers',
  app_update: 'containers',
  apps_update_all: 'containers',
  app_scan: 'containers',
  stack_apply: 'containers',
  docker_cleanup: 'containers',
  smart_test: 'drive-health',
  storage_check: 'storage',
  mover: 'storage',
  zfs_add: 'storage',
  ai_index: 'kib',
  ai_reindex: 'kib',
  model_download: 'kib',
  transfer: 'fm',
  upload: 'fm',
  delete: 'fm',
  photo_import: 'photos',
  photo_thumbs: 'photos',
  photo_vectors: 'photos',
  faces: 'photos',
  video: 'videos',
  captions: 'videos',
  vm_download: 'vm',
  vm_clone: 'vm',
  vm_copy_out: 'vm',
  script: 'tasks', // Settings › System › Scheduled tasks, with what the run printed
};
/** What to do when a job of this kind failed: [key, words] by the app it lives in. */
const ADVICE = {
  fm: ['jobsapp.todo_files', 'Check that there is room and that the folders are still there, then do it again.'],
  backup: [
    'jobsapp.todo_backup',
    'Open Backup to see what went wrong and run it again there. The copies made before are kept.',
  ],
  containers: ['jobsapp.todo_apps', 'Open Apps to read the app’s log, then try again.'],
  'drive-health': ['jobsapp.todo_drives', 'Open Drive health to see how the drive is.'],
  tasks: [
    'jobsapp.todo_tasks',
    'Open Scheduled tasks to read what the script printed, then change it or run it again.',
  ],
};
const TODO_ANY = ['jobsapp.todo_any', 'Try it again where you started it. History shows what happened.'];
/** Why a running job has no Pause, in one plain line, by its kind (the rest: TODO_NO_PAUSE). */
const NO_PAUSE = {
  app_update: ['jobsapp.np_apps', 'Can’t pause: an app is halfway through changing.'],
  apps_update_all: ['jobsapp.np_apps', 'Can’t pause: an app is halfway through changing.'],
  app_install: ['jobsapp.np_apps', 'Can’t pause: an app is halfway through changing.'],
  stack_apply: ['jobsapp.np_apps', 'Can’t pause: an app is halfway through changing.'],
  smart_test: ['jobsapp.np_drive', 'Can’t pause: the drive runs this test by itself.'],
  storage_check: ['jobsapp.np_pool', 'Can’t pause: this kind of pool can’t keep its place.'],
  ai_index: ['jobsapp.np_kib', 'Can’t pause: Cancel stops it, and it goes on from there next time.'],
  rollback: ['jobsapp.np_whole', 'Can’t pause: it has to finish to keep the files whole.'],
  restore: ['jobsapp.np_whole', 'Can’t pause: it has to finish to keep the files whole.'],
  model_download: ['jobsapp.np_download', 'Can’t pause: a download would start over.'],
  vm_download: ['jobsapp.np_download', 'Can’t pause: a download would start over.'],
};
const TODO_NO_PAUSE = ['jobsapp.np_any', 'Can’t pause: this job does not keep its place when stopped.'];
/** What to do about files a copy or move left out, by the plain reason's code (fs_transfer.plain_error). */
const FILE_TODO = {
  full: ['jobsapp.p_todo_full', 'Make room there, then copy the left-out files again.'],
  no_permission: ['jobsapp.p_todo_rights', 'Ask an administrator for the right to write there, then try again.'],
  gone: ['jobsapp.p_todo_gone', 'Some files or folders are not there any more. Copy the rest again.'],
};

let _win = /** @type {HTMLElement | null} */ (null);
let _data = /** @type {any} */ (null);
let _coming = /** @type {{items: any[], can_change: boolean} | null} */ (null);
let _comingAt = 0;
let _refreshSeq = 0;
let _scope = 'everyone';
let _asking = ''; // the waiting job whose "Start now" asks first (or the failed backup whose "Wake and retry" asks)
let _timer = /** @type {any} */ (null);
let _offTransfers = /** @type {any} */ (null);

const svg = (/** @type {string} */ name, cls = 'jobsapp-svg') =>
  html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[name] || PATHS.app}"/></svg>`;
// the apps' names as Start shows them (app-registry.js titles; importing the registry here would
// split it out of the dock's chunk)
const APP_NAMES = {
  fm: ['dock.file_manager', 'Files'],
  photos: ['photos.title', 'Photos'],
  videos: ['vapp.title', 'Cinema'],
  containers: ['dock.containers', 'Apps'],
  vm: ['dock.vm_manager', 'Machines'],
  kib: ['kibw.title', 'Kib'],
  'drive-health': ['dh.title', 'Drive Health'],
  storage: ['mgmt.sidebar_storage', 'Storage'],
  backup: ['mgmt.sidebar_backup', 'Backup'],
  calendar: ['mgmt.sidebar_calendar', 'Calendar'],
  tasks: ['jobsapp.tasks_page', 'Scheduled tasks'], // a page of Settings: openPlace
};
const appName = (/** @type {string} */ id) => (APP_NAMES[id] ? t(APP_NAMES[id][0], APP_NAMES[id][1]) : '');
// kinds of job only this window shows, named here (jobs-centre.js names the others, in the first load)
const KIND_WORDS = { script: ['jobsapp.k_script', 'Your own script'] };
/** A failed job's way to its app; a script's leads to what it printed (its sheet in Settings). */
const openWords = (/** @type {any} */ job, /** @type {string} */ app) =>
  job.kind === 'script'
    ? t('jobsapp.script_out', 'See what it printed')
    : t('setb.open_app', 'Open {app}', { app: appName(app) });
/** A script's id, for a job or a Coming up row of one: its runs open on the Scheduled tasks page. */
const scriptOf = (/** @type {any} */ x) => (x?.kind === 'script' ? String(x?.title_params?.id || '') : '');
// a place of Settings that a job's "Open" or "Change ›" leads to, rather than an app
const PLACES = { tasks: 'settings/system/tasks' };
const look = (/** @type {any} */ job) => LOOK[job.kind] || ['app', 'teal'];
const actsOf = (/** @type {any} */ job) => /** @type {[string, string][]} */ (job.acts || []);
/** Whether the person has one of these scopes (the server checks again). */
const may = (/** @type {string[]} */ need) => {
  const user = /** @type {any} */ (globalThis).kibotoUser;
  const scopes = user?.scopes || user?.user?.scopes || [];
  return scopes.includes('*') || need.some((s) => scopes.includes(s));
};
const BACKUP_SCOPES = ['backup:write', 'backup:manage', 'system:config'];

/**
 * The jobs as the page shows them: needing a look, running (and paused by someone), waiting (with
 * why), finished today, and every finished job; Mine keeps the person's own.
 */
export function sortJobs(data, transfers = [], { scope = 'everyone', now = Date.now() } = {}) {
  const merged = mergeJobs(
    data,
    transfers.map((j) => partlyFromServer(j, data))
  );
  const mine = scope === 'mine' && seesEveryone();
  const keep = (/** @type {any[]} */ list) => (mine ? onlyMine(list) : list);
  const since = dayStart(now);
  const waits = (/** @type {any} */ j) => j.status === 'queued' || (j.status === 'paused' && Boolean(j.wait));
  // the board's order: the oldest problem first, the job that has run longest first (no start time: last)
  const byStart = (/** @type {any} */ a, /** @type {any} */ b) =>
    (a.started_at || Infinity) - (b.started_at || Infinity);
  const byEnd = (/** @type {any} */ a, /** @type {any} */ b) => (a.finished_at || 0) - (b.finished_at || 0);
  const partly = merged.finished.filter((j) => j.status === 'partial' && (j.finished_at || 0) >= since);
  return {
    needs: keep([...needsYou(merged, now), ...partly]).sort(byEnd),
    running: keep(merged.now.filter((j) => ['running', 'paused'].includes(j.status) && !waits(j))).sort(byStart),
    waiting: keep(merged.now.filter(waits)),
    today: keep(
      merged.finished.filter((j) => !['error', 'partial'].includes(j.status) && (j.finished_at || 0) >= since)
    ),
    finished: keep(merged.finished).slice(0, 50),
  };
}

/**
 * A transfer of this browser's list that left items out: the server's job of it (transfer:<id>)
 * knows which and where each was going, so the row takes its Partly done from there.
 */
function partlyFromServer(job, data) {
  const all = [...((data && data.active) || []), ...((data && data.history) || [])];
  const server = all.find((j) => j.id === `transfer:${job.id}` && j.status === 'partial');
  if (!server) return job;
  const { status, title, title_id, title_params, skipped, skipped_n, retry, retry_with } = server;
  return { ...job, status, title, title_id, title_params, skipped, skipped_n, retry, retry_with, acts: [] };
}

/** "about 4 min left" from how far it is and how long it has run, or '' too early to say. */
export function timeLeft(job, now = Date.now()) {
  const pct = typeof job.percent === 'number' ? job.percent : null;
  const ran = job.started_at ? now / 1000 - job.started_at : 0;
  if (pct === null || pct < 1 || pct >= 100 || ran < 20) return '';
  const left = (ran * (100 - pct)) / pct;
  return left > 90 * 60
    ? t('jobsapp.h_left', 'about {n} h left', { n: Math.round(left / 3600) })
    : t('jobsapp.min_left', 'about {n} min left', { n: Math.max(1, Math.round(left / 60)) });
}

/** Who started a job, in the board's words. */
function whoStarted(job) {
  if (job.kind === 'media_import') return t('jobsapp.by_button', 'started by the copy button on the front');
  return job.owner ? String(job.owner) : '';
}

/** Why a job waits. */
export function waitWhy(job) {
  const why = {
    drive_asleep: ['jobsapp.w_asleep', 'Waits for its drives: they are asleep and Kiboto won’t wake them.'],
    standby: ['jobsapp.w_asleep', 'Waits for its drives: they are asleep and Kiboto won’t wake them.'],
    busy: ['jobsapp.w_busy', 'Waits until this Kiboto is idle.'],
    'outside-schedule': ['jobsapp.w_hours', 'Waits for the hours it may run in.'],
    error: ['jobsapp.w_retry', 'The last try failed; it tries again shortly.'],
  }[job.wait || ''];
  return why ? t(why[0], why[1]) : t('jobsapp.w_queue', 'Starts when the jobs before it are done.');
}

/** A failed backup's own job id ("backup:<id>:<when>"), which Try again runs again. */
const backupOf = (/** @type {any} */ job) =>
  job.kind === 'backup' && /^backup:[^:]+:\d+$/.test(job.id || '') ? job.id.split(':')[1] : '';

/** The left-out items of a partly done job, a line each, and how many more the list leaves out. */
function skippedList(job) {
  const rows = /** @type {any[]} */ (job.skipped || []);
  if (!rows.length) return '';
  const more = Math.max(0, Number(job.skipped_n || 0) - rows.length);
  const name = (/** @type {any} */ r) =>
    String(
      r.name ||
        String(r.path || '')
          .split('/')
          .pop() ||
        r.path
    );
  // a copy's or move's reason in the person's language from its code; a backup's or app's as the server says it
  const why = (/** @type {any} */ r) => (r.code ? errorWords(r.code, r.error) : r.error || '');
  return html`<details class="jobsapp-skipped"><summary>${t('jobsapp.p_which', 'Left out: {n}', { n: job.skipped_n || rows.length })}</summary>
    <ul>${rows.map((r) => html`<li><span class="jobsapp-skipped-name" title="${r.path}">${name(r)}</span> <span class="jobsapp-sub">${why(r)}</span></li>`)}</ul>
    ${more ? html`<p class="jobsapp-sub">${t('jobsapp.p_more', 'and {n} more', { n: more })}</p>` : ''}
  </details>`;
}

/** Partly done: Why, What to do, and Retry skipped for those who may run it again. */
function partlyParts(job) {
  const n = Number(job.skipped_n || (job.skipped || []).length);
  const codes = new Set((job.skipped || []).map((/** @type {any} */ r) => r.code || ''));
  const one = codes.size === 1 ? [...codes][0] : '';
  let todo = TODO_ANY;
  let label = '';
  let allowed = false;
  if (job.retry === 'files') {
    todo = FILE_TODO[one] || ['jobsapp.p_todo_files', 'See why in the list below, then copy the left-out files again.'];
    label =
      job.retry_with?.action === 'move'
        ? t('jobsapp.p_move_again', 'Move the {n} again', { n })
        : t('jobsapp.p_copy_again', 'Copy the {n} again', { n });
    allowed = true; // Files checks the rights again, as for any copy
  } else if (job.retry === 'backup') {
    const advice = backupAdvice(job.reason || '');
    todo = advice
      ? ['', advice.todo]
      : ['jobsapp.p_todo_backup', 'The rest of the backup is done. Copy the left-out files again.'];
    label = t('jobsapp.p_backup_again', 'Back up the {n} again', { n });
    allowed = may(BACKUP_SCOPES);
  } else if (job.retry === 'apps') {
    todo = ['jobsapp.p_todo_apps', 'Open Apps to read why, then update those apps again.'];
    label = t('jobsapp.p_apps_again', 'Update the {n} again', { n });
    allowed = may(['containers:manage']);
  }
  const rows = /** @type {any[]} */ (job.skipped || []);
  const why =
    job.retry === 'files' && one && rows[0]?.error
      ? errorWords(one, rows[0].error)
      : job.retry === 'backup'
        ? t('jobsapp.p_backup_why', 'Files left out: {n}. The rest is in the backup.', { n })
        : jobDetail(job);
  const first = allowed
    ? html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-retry="${job.id}">${label}</button>`
    : '';
  return { why, todo: todo[0] ? t(todo[0], todo[1]) : todo[1], first, list: skippedList(job) };
}

/** A failed job's What to do and first answer: a backup's by its reason, else by the app it lives in. */
function failedParts(job, app) {
  const acts = actsOf(job);
  const resume = acts.find(([a]) => a === 'resume');
  const [todoKey, todoWords] = ADVICE[app] || TODO_ANY;
  if (resume)
    return {
      todo: t(todoKey, todoWords),
      first: html`<button type="button" class="jobsapp-btn is-primary" data-act="resume" data-id="${job.id}">${resume[1]}</button>`,
    };
  const mayRun = backupOf(job) && seesEveryone();
  const advice = job.kind === 'backup' ? backupAdvice(job.reason || '') : null;
  if (!advice)
    return {
      todo: t(todoKey, todoWords),
      first: mayRun
        ? html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-again="${job.id}">${t('common.try_again', 'Try again')}</button>`
        : '',
    };
  const btn =
    advice.act === 'open'
      ? html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-open="backup">${advice.label}</button>`
      : !mayRun
        ? ''
        : advice.act === 'wake'
          ? html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-ask="${job.id}">${advice.label}</button>`
          : html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-again="${job.id}">${advice.label}</button>`;
  return { todo: advice.todo, first: btn };
}

function needCard(job) {
  const app = KIND_APP[job.kind] || '';
  const when = job.finished_at ? formatTime(job.finished_at * 1000) : '';
  const partial = job.status === 'partial';
  const tag =
    job.status === 'interrupted'
      ? t('transfers.interrupted', 'Stopped by a restart')
      : partial
        ? t('jobsapp.partly', 'Partly done')
        : t('jobsapp.didnt_finish', 'Didn’t finish');
  const parts = partial ? partlyParts(job) : { why: jobDetail(job), list: '', ...failedParts(job, app) };
  const why = parts.why || t('jobsapp.why_none', 'The job gave no reason.');
  const open =
    app && appName(app)
      ? html`<button type="button" class="jobsapp-btn${parts.first ? '' : ' is-primary'}" data-jobsapp-open="${app}" data-jobsapp-script="${scriptOf(job)}">${openWords(job, app)}</button>`
      : '';
  const dismiss = actsOf(job).find(([a]) => a === 'dismiss');
  // taking the card away is the small × in its corner, so the card keeps the board's two answers
  const gone = dismiss ? dismiss[1] : t('jobsapp.dismiss', 'Got it');
  const away = dismiss
    ? html`<button type="button" class="jobsapp-x" data-act="dismiss" data-id="${job.id}" title="${gone}" aria-label="${gone}: ${jobTitle(job)}">${svg('x')}</button>`
    : html`<button type="button" class="jobsapp-x" data-jobsapp-dismiss="${job.id}" title="${gone}" aria-label="${gone}: ${jobTitle(job)}">${svg('x')}</button>`;
  const asking = _asking === job.id ? wakeAsk(job.id, 'data-jobsapp-again') : '';
  const tone = job.status === 'interrupted' || partial ? 'warn' : 'crit';
  return html`<article class="jobsapp-need is-${tone}" data-job="${job.id}">
    <span class="jobsapp-dot">${svg(partial && job.retry === 'files' ? 'full' : look(job)[0])}</span>
    <div class="jobsapp-need-text">
      <span class="jobsapp-tag">${[tag, when].filter(Boolean).join(' · ')}</span>
      <h3 class="jobsapp-need-title">${jobTitle(job)}</h3>
      <p><b>${t('jobsapp.why', 'Why:')}</b> ${why}</p>
      <p><b>${t('dh.what_to_do', 'What to do:')}</b> ${parts.todo}</p>
      ${parts.list}
    </div>
    <div class="jobsapp-need-acts">${parts.first}${open}</div>${away}${asking}
  </article>`;
}

/** "This wakes its sleeping drives" with Not now and Wake and start; `attr` names what starts it. */
function wakeAsk(id, attr) {
  return html`<div class="jobsapp-ask" role="group" aria-label="${t('jobsapp.start_now', 'Start now (wakes it)')}" data-i18n-aria-label="jobsapp.start_now">
        <p>${t('jobsapp.wake_ask', 'This wakes its sleeping drives now. They stay awake until the job is done and their sleep timer runs out.')}</p>
        <button type="button" class="jobsapp-btn" data-jobsapp-noask>${t('dhh.not_now', 'Not now')}</button>
        <button type="button" class="jobsapp-btn is-primary" ${attr}="${id}">${t('jobsapp.wake_start', 'Wake and start')}</button>
      </div>`;
}

/** A running job: its sentence, progress, what it is at, Pause and Cancel. */
function runRow(job) {
  const [icon, tint] = look(job);
  const pct = typeof job.percent === 'number' ? Math.max(0, Math.min(100, job.percent)) : null;
  const held = job.status === 'paused' ? t('jobs.status_paused', 'Paused') : '';
  const sub = [held, jobDetail(job), held ? '' : timeLeft(job), whoStarted(job)].filter(Boolean).join(' · ');
  const name = jobTitle(job);
  const acts = actsOf(job);
  const btn = (
    /** @type {string} */ attr,
    /** @type {string} */ cls,
    /** @type {string} */ icon,
    /** @type {string} */ words
  ) =>
    html`<button type="button" class="jobsapp-btn is-${cls}" ${attr}="${job.id}" aria-label="${words}: ${name}"><span class="jobsapp-btn-ic">${svg(icon)}</span><span class="jobsapp-btn-tx">${words}</span></button>`;
  const paused = job.status === 'paused';
  const pause = job.can_pause
    ? paused
      ? btn('data-jobsapp-resume', 'resume', 'play', t('transfers.resume', 'Resume'))
      : btn('data-jobsapp-pause', 'pause', 'pause', t('transfers.pause', 'Pause'))
    : '';
  const buttons = acts.length
    ? acts.map(
        ([act, words]) =>
          html`<button type="button" class="jobsapp-btn is-${act}" data-act="${act}" data-id="${job.id}" aria-label="${words}: ${name}"><span class="jobsapp-btn-ic">${svg(act === 'cancel' ? 'x' : act === 'resume' ? 'play' : 'pause')}</span><span class="jobsapp-btn-tx">${words}</span></button>`
      )
    : [pause, job.can_cancel ? btn('data-jobsapp-cancel', 'cancel', 'x', t('jobs.cancel', 'Cancel')) : ''];
  // a job that can't be paused says why, in one plain line (never paused by stopping it)
  const [npKey, npWords] = NO_PAUSE[job.kind] || TODO_NO_PAUSE;
  const noPause =
    !acts.length && !job.can_pause && job.status === 'running'
      ? html`<span class="jobsapp-sub jobsapp-nopause">${t(npKey, npWords)}</span>`
      : '';
  return html`<li class="jobsapp-run is-${tint}" data-job="${job.id}">
    <span class="jobsapp-dot">${svg(icon)}</span>
    <div class="jobsapp-run-main">
      <div class="jobsapp-run-head"><span class="jobsapp-run-title">${name}</span><span class="jobsapp-pct">${pct === null ? (job.status === 'paused' ? t('jobs.status_paused', 'Paused') : '') : jobPercent(pct)}</span></div>
      <div class="jobsapp-bar" role="progressbar" aria-label="${name}" aria-valuemin="0" aria-valuemax="100" ${pct === null ? '' : html`aria-valuenow="${Math.round(pct)}"`}><span class="jobsapp-fill${pct === null ? ' is-unknown' : ''}" data-pct="${pct === null ? 40 : pct}"></span></div>
      <span class="jobsapp-sub">${sub}</span>${noPause}
    </div>
    <div class="jobsapp-acts">${buttons}</div>
  </li>`;
}

function waitRow(job) {
  const name = jobTitle(job);
  const asking = _asking === job.id;
  const start =
    job.can_start_now && seesEveryone() && !asking
      ? html`<button type="button" class="jobsapp-btn" data-jobsapp-ask="${job.id}">${t('jobsapp.start_now', 'Start now (wakes it)')}</button>`
      : '';
  const cancelAct = actsOf(job).find(([a]) => a === 'cancel');
  const cancel = cancelAct
    ? html`<button type="button" class="jobsapp-btn" data-act="cancel" data-id="${job.id}" aria-label="${cancelAct[1]}: ${name}">${cancelAct[1]}</button>`
    : job.can_cancel
      ? html`<button type="button" class="jobsapp-btn" data-jobsapp-cancel="${job.id}" aria-label="${t('jobs.cancel', 'Cancel')}: ${name}">${t('jobs.cancel', 'Cancel')}</button>`
      : '';
  const ask = asking ? wakeAsk(job.id, 'data-jobsapp-start') : '';
  return html`<li class="jobsapp-wait" data-job="${job.id}">
    <span class="jobsapp-dot is-muted">${svg(look(job)[0])}</span>
    <div class="jobsapp-wait-text"><span class="jobsapp-wait-title">${name}</span><span class="jobsapp-sub">${waitWhy(job)}</span></div>
    <div class="jobsapp-acts">${start}${cancel}</div>${ask}
  </li>`;
}

function doneRow(job, withDate = false) {
  const ok = job.status === 'done';
  const kind = KIND_WORDS[job.kind] ? t(KIND_WORDS[job.kind][0], KIND_WORDS[job.kind][1]) : kindLabel(job.kind);
  const sub = [job.status === 'error' ? jobDetail(job) : '', kind, job.owner || ''].filter(Boolean);
  const at = job.finished_at ? job.finished_at * 1000 : null;
  return html`<li class="jobsapp-done is-${job.status}">
    ${svg(ok ? 'done' : job.status === 'error' ? 'x' : 'stop', 'jobsapp-svg jobsapp-done-ic')}
    <span class="jobsapp-done-title">${jobTitle(job)}</span>
    <span class="jobsapp-sub">${sub.join(' · ')}</span>
    <span class="jobsapp-time">${withDate ? formatDateTime(at, undefined, '') : formatTime(at, undefined, '')}</span>
  </li>`;
}

/** "Tonight", "Sun", "1 Jan", "Hourly" or "Idle": the day part of a scheduled job's next time. */
export function dayWord(item, now = Date.now()) {
  if (item.every === 'idle' || item.at === null || item.at === undefined) return t('ui.idle', 'Idle');
  if (item.every === 'hourly') return t('vsched.hourly', 'Hourly');
  const at = new Date(item.at * 1000);
  const days = Math.round((dayStart(item.at * 1000) - dayStart(now)) / 86400);
  if (days <= 0) return at.getHours() >= 18 ? t('jobsapp.tonight', 'Tonight') : t('act.today', 'Today');
  // the small hours after today are still tonight's work ("Tonight 02:00" on the board)
  if (days === 1) return at.getHours() < 6 ? t('jobsapp.tonight', 'Tonight') : t('jobsapp.tomorrow', 'Tomorrow');
  if (days < 7) return formatDate(at, { weekday: 'short' }, '');
  return formatDate(at, { day: 'numeric', month: 'short' }, '');
}

/** The time part: "02:00", ":15" for an hourly one, a dash when it waits for an idle NAS. */
export function timeWord(item) {
  if (item.at === null || item.at === undefined) return '—';
  const at = new Date(item.at * 1000);
  return item.every === 'hourly' ? `:${String(at.getMinutes()).padStart(2, '0')}` : formatTime(at);
}

const EVERY = {
  hourly: ['snap.every_hourly', 'Every hour'],
  '6h': ['jobsapp.e_6h', 'Every 6 hours'],
  daily: ['snap.every_daily', 'Every day'],
  weekly: ['mw.weekly', 'Weekly'],
  monthly: ['jobsapp.e_monthly', 'Monthly'],
};

/**
 * Groups scheduled Coming-up items by their hour window (YYYY-MM-DDTHH in local clock) and
 * returns a Map from item index to overlap metadata when 2+ jobs share the same hour window.
 */
export function findScheduleOverlaps(items) {
  /** @type {Map<string, number[]>} */
  const buckets = new Map();
  (items || []).forEach((item, idx) => {
    if (!item || item.at === null || item.at === undefined || item.every === 'idle') return;
    const d = new Date(Number(item.at) * 1000);
    if (Number.isNaN(d.getTime())) return;
    const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}T${d.getHours()}`;
    const list = buckets.get(key) || [];
    list.push(idx);
    buckets.set(key, list);
  });
  /** @type {Map<number, { count: number, hourKey: string }>} */
  const overlaps = new Map();
  for (const [hourKey, idxs] of buckets.entries()) {
    if (idxs.length >= 2) {
      for (const idx of idxs) overlaps.set(idx, { count: idxs.length, hourKey });
    }
  }
  return overlaps;
}

function comingRow(item, canChange, overlap = null) {
  const title = item.title_id ? t(item.title_id, item.title, item.title_params || {}) : item.title;
  const every = EVERY[item.every] ? t(EVERY[item.every][0], EVERY[item.every][1]) : '';
  const note = item.note_id ? t(item.note_id, item.note, item.note_params || {}) : item.note;
  const app = appName(item.app);
  const overlapBadge = overlap
    ? html`<span class="jobsapp-overlap" data-jobsapp-overlap="${overlap.count}" title="${t('jobsapp.overlap_tip', '{count, plural, one {# scheduled task runs} other {# scheduled tasks run}} in the same hour — consider staggering to reduce disk and CPU contention', { count: overlap.count })}">${t('jobsapp.overlap_badge', 'Overlaps ({count} in hour)', { count: overlap.count })}</span>`
    : '';
  return html`<li class="jobsapp-cu${overlap ? ' is-overlap' : ''}">
    <span class="jobsapp-cu-when"><span class="jobsapp-cu-day">${dayWord(item)}</span><span class="jobsapp-time">${timeWord(item)}</span></span>
    <span class="jobsapp-cu-text"><span class="jobsapp-cu-title">${title} ${overlapBadge}</span><span class="jobsapp-sub">${[every, note].filter(Boolean).join(' · ')}</span></span>
    ${canChange && app ? html`<button type="button" class="jobsapp-link" data-jobsapp-open="${item.app}" data-jobsapp-script="${scriptOf(item)}" aria-label="${t('jobsapp.change', 'Change {name}', { name: title })}">${app} ›</button>` : ''}
  </li>`;
}

function section(name, heading, count, body, extra = '') {
  return html`<section class="jobsapp-card jobsapp-${name}" aria-label="${heading}">
    <div class="jobsapp-card-head"><h2>${heading}</h2>${count ? html`<span class="jobsapp-count">${count}</span>` : ''}${extra}</div>
    <ul class="jobsapp-list">${body}</ul>
  </section>`;
}

/** The Now page: needs you, running, waiting, finished today. */
export function nowHtml(sorted) {
  const { needs, running, waiting, today } = sorted;
  const empty = !needs.length && !running.length && !waiting.length;
  return html`${needs.length ? html`<section class="jobsapp-needs" aria-label="${t('jobsapp.needs', 'Needs you')}" data-i18n-aria-label="jobsapp.needs">${needs.map(needCard)}</section>` : ''}
    ${empty ? html`<p class="jobsapp-empty">${t('jobsapp.calm', 'Nothing is running or waiting. Copies, uploads, backups and checks show up here while they work.')}</p>` : ''}
    ${running.length ? section('running', t('jobsapp.running', 'Running now'), running.length, running.map(runRow), html`<span class="jobsapp-note">${t('jobsapp.slow_note', 'Big jobs slow down by themselves while someone is watching a video.')}</span>`) : ''}
    ${waiting.length ? section('waiting', t('jobs.status_queued', 'Waiting'), waiting.length, waiting.map(waitRow)) : ''}
    <section class="jobsapp-today" aria-label="${t('jobsapp.today_done', 'Finished today')}" data-i18n-aria-label="jobsapp.today_done">
      <div class="jobsapp-card-head"><h2>${t('jobsapp.today_done', 'Finished today')}</h2><button type="button" class="jobsapp-link" data-jobsapp-view="finished">${t('jobsapp.all_done', 'All finished tasks ›')}</button></div>
      <ul class="jobsapp-list">${today.length ? today.map((j) => doneRow(j)) : html`<li class="jobsapp-empty">${t('jobsapp.none_today', 'Nothing finished yet today.')}</li>`}</ul>
    </section>`;
}

function finishedHtml(sorted) {
  return html`<div class="jobsapp-card-head jobsapp-fin-head"><button type="button" class="jobsapp-link is-back" data-jobsapp-view="now">${t('jobsapp.back', '‹ Tasks')}</button><h2>${t('jobs.finished', 'Finished')}</h2></div>
    <ul class="jobsapp-list jobsapp-fin">${sorted.finished.length ? sorted.finished.map((j) => doneRow(j, true)) : html`<li class="jobsapp-empty">${t('jobs.none_recent', 'No finished tasks yet.')}</li>`}</ul>`;
}

function comingHtml() {
  const items = (_coming && _coming.items) || [];
  const canChange = Boolean(_coming && _coming.can_change);
  const overlaps = findScheduleOverlaps(items);
  return html`<section class="jobsapp-card jobsapp-coming" aria-label="${t('jobsapp.coming', 'Coming up')}" data-i18n-aria-label="jobsapp.coming">
      <div class="jobsapp-card-head"><h2>${t('jobsapp.coming', 'Coming up')}</h2><span class="jobsapp-note">${t('jobsapp.coming_line', 'tasks that run on a schedule')}</span></div>
      <ul class="jobsapp-list">${items.length ? items.map((i, idx) => comingRow(i, canChange, overlaps.get(idx) || null)) : html`<li class="jobsapp-empty">${_coming ? t('jobsapp.coming_none', 'Nothing is scheduled.') : t('common.loading', 'Loading…')}</li>`}</ul>
    </section>
    <section class="jobsapp-card jobsapp-know" aria-label="${t('jobsapp.know', 'Good to know')}" data-i18n-aria-label="jobsapp.know">${svg('moon')}<p>${t('jobsapp.know_text', 'Tasks that need a sleeping drive wait for it. Kiboto asks before waking one. Kiboto restarts the machine by itself only when you planned it in Updates.')}</p></section>`;
}

/** The phone's foot line: the next scheduled job. */
function nextHtml() {
  const next = ((_coming && _coming.items) || []).find((i) => i.at);
  if (!next) return '';
  const title = next.title_id ? t(next.title_id, next.title, next.title_params || {}) : next.title;
  return html`<span>${t('jobsapp.next', 'Next: {title} · {day} {time}', { title, day: dayWord(next), time: timeWord(next) })}</span> <button type="button" class="jobsapp-link" data-jobsapp-view="coming">${t('jobsapp.coming_go', 'Coming up ›')}</button>`;
}

const _drawn = new WeakMap(); // each part's last markup

/** The data-* words that name a control (data-act="cancel" data-id="…"), its key across redraws. */
function keyOf(/** @type {Element} */ el) {
  return Array.from(el.attributes)
    .filter((a) => a.name.startsWith('data-') && !a.name.startsWith('data-i18n'))
    .map((a) => `${a.name}=${a.value}`)
    .join(' ');
}

/** Makes `cur`'s children like `next`'s, keeping every element whose tag stays the same; an element's
 *  style is the page's own (the bars' widths). */
function patchChildren(/** @type {Element} */ cur, /** @type {Element} */ next) {
  const was = Array.from(cur.childNodes);
  const now = Array.from(next.childNodes);
  const same =
    was.length === now.length &&
    was.every((n, i) => n.nodeType === now[i].nodeType && (n.nodeType !== 1 || n.nodeName === now[i].nodeName));
  if (!same) {
    cur.replaceChildren(...now);
    return;
  }
  was.forEach((n, i) => {
    if (n.nodeType === 1) {
      const [a, b] = [/** @type {Element} */ (n), /** @type {Element} */ (now[i])];
      for (const x of Array.from(a.attributes))
        if (x.name !== 'style' && !b.hasAttribute(x.name)) a.removeAttribute(x.name);
      for (const x of Array.from(b.attributes)) if (a.getAttribute(x.name) !== x.value) a.setAttribute(x.name, x.value);
      patchChildren(a, b);
    } else if (n.nodeValue !== now[i].nodeValue) n.nodeValue = now[i].nodeValue;
  });
}

/**
 * Puts a part's markup in place without throwing away what stayed (A11-UX-3): the same markup
 * changes nothing; otherwise the rows are patched where they are, so a focused Pause or Cancel and
 * a screen reader's place survive the 2 s refresh. A control drawn anew gets the focus back by its
 * data-* key.
 */
export function drawPart(/** @type {HTMLElement} */ box, /** @type {string} */ markup) {
  if (_drawn.get(box) === markup) return;
  _drawn.set(box, markup);
  const focused = document.activeElement;
  const key = focused && focused !== box && box.contains(focused) ? keyOf(focused) : '';
  const next = document.createElement(box.tagName);
  next.innerHTML = markup;
  patchChildren(box, next);
  if (!key || box.contains(document.activeElement)) return;
  const again = Array.from(box.querySelectorAll('button, a[href], [tabindex]')).find((el) => keyOf(el) === key);
  /** @type {HTMLElement | undefined} */ (again)?.focus();
}

let _going = /** @type {Map<string, string> | null} */ (null); // the jobs at work at the last draw, by id

/** Says once, in the page's polite live region, each job that finished or failed since the last draw. */
export function sayEnded(/** @type {any} */ sorted) {
  const going = new Map([...sorted.running, ...sorted.waiting].map((j) => [String(j.id), jobTitle(j)]));
  const before = _going;
  _going = going;
  if (!before) return ''; // the first draw: nothing has ended while the window watched
  const said = new Set();
  const words = [];
  for (const j of [...sorted.needs, ...sorted.finished]) {
    const id = String(j.id);
    if (!before.has(id) || going.has(id) || said.has(id)) continue;
    said.add(id);
    // a job someone cancelled is not news; one that stopped short is said as failed
    if (j.status === 'done') words.push(t('aiq.done', 'Done: {v}', { v: jobTitle(j) }));
    else if (['error', 'partial', 'interrupted'].includes(j.status))
      words.push(t('toast.failed', 'Failed: {error}', { error: jobTitle(j) }));
  }
  const line = words.join('. ');
  if (line) announceA11y(line);
  return line;
}

/** Draws the window from the last answers. */
export function renderJobsApp(win = _win) {
  if (!win) return;
  const sorted = sortJobs(_data, transfersNow(), { scope: _scope });
  const everyone = seesEveryone();
  /** @type {HTMLElement} */ (win.querySelector('[data-jobsapp-scope]')).hidden = !everyone;
  win.querySelectorAll('[data-jobsapp-scope] [role="radio"]').forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.scope === _scope;
    b.setAttribute('aria-checked', String(on));
    /** @type {HTMLElement} */ (b).tabIndex = on ? 0 : -1;
  });
  const busy = sorted.running.filter((j) => j.status === 'running').length;
  const pill = /** @type {HTMLElement} */ (win.querySelector('[data-jobsapp-pill]'));
  pill.textContent = busy ? t('jobsapp.n_running', '{n} running', { n: busy }) : '';
  pill.hidden = !busy;
  const part = (/** @type {string} */ sel) => /** @type {HTMLElement} */ (win.querySelector(sel));
  drawPart(part('[data-pane="now"]'), nowHtml(sorted));
  // the bars' widths, set here rather than in the markup (no inline styles, css-budget)
  win.querySelectorAll('.jobsapp-fill[data-pct]').forEach((el) => {
    /** @type {HTMLElement} */ (el).style.width = `${/** @type {HTMLElement} */ (el).dataset.pct}%`;
  });
  drawPart(part('[data-pane="finished"]'), finishedHtml(sorted));
  drawPart(part('[data-pane="coming"]'), comingHtml());
  drawPart(part('.jobsapp-foot'), nextHtml());
  sayEnded(sorted);
}

function syncPhoneJobsHeader(win) {
  if (!win || !document.body?.classList.contains('phone-shell')) return;
  const shell = /** @type {any} */ (globalThis).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  const v = win.dataset.view || 'now';
  const title =
    v === 'finished'
      ? t('jobs.finished', 'Finished')
      : v === 'coming'
        ? t('jobsapp.coming', 'Coming up')
        : t('jobs.title', 'Tasks');
  shell.setHeader({
    pageId: WIN_ID,
    title,
    backLabel: v === 'now' ? '' : t('jobs.title', 'Tasks'),
    onBack:
      v === 'now'
        ? null
        : () => {
            showJobsView('now', win);
            return true;
          },
  });
}

function openJobsOverflowSheet(moreBtn) {
  const clearExpanded = () => moreBtn?.setAttribute('aria-expanded', 'false');
  /** @type {Array<any>} */
  const items = [];
  if (seesEveryone()) {
    items.push(
      {
        id: 'jobs-scope-mine',
        iconHref: _scope === 'mine' ? '/zi-sprite.svg#zi-check' : '/zi-sprite.svg#zi-sliders-horizontal',
        label: t('jobs.mine', 'Mine'),
        onClick: () => {
          clearExpanded();
          _scope = 'mine';
          renderJobsApp();
        },
      },
      {
        id: 'jobs-scope-everyone',
        iconHref: _scope === 'everyone' ? '/zi-sprite.svg#zi-check' : '/zi-sprite.svg#zi-sliders-horizontal',
        label: t('jobsapp.everyones', 'Everyone’s'),
        onClick: () => {
          clearExpanded();
          _scope = 'everyone';
          renderJobsApp();
        },
      }
    );
  }
  items.push({
    id: 'jobs-clear-finished',
    iconHref: '/zi-sprite.svg#zi-trash-2',
    label: t('transfers.clear', 'Clear finished'),
    destructive: true,
    onClick: () => {
      clearExpanded();
      Promise.resolve(clearJobHistory())
        .then(() => refresh())
        .catch(() => {});
    },
  });
  return import('../mobile-sheet.js')
    .then((m) => {
      m.openMobileSheet({
        title: t('jobs.title', 'Tasks'),
        items,
        onCancel: clearExpanded,
        onReplace: clearExpanded,
      });
    })
    .catch(() => clearExpanded());
}

/** Shows Now, Coming up (a phone's tab) or Finished. */
export function showJobsView(view, win = _win) {
  if (!win) return;
  const v = ['now', 'coming', 'finished'].includes(view) ? view : 'now';
  win.dataset.view = v;
  win.querySelectorAll('[data-jobsapp-tab]').forEach((tab) => {
    const on = /** @type {HTMLElement} */ (tab).dataset.jobsappTab === v;
    tab.setAttribute('aria-selected', String(on));
    /** @type {HTMLElement} */ (tab).tabIndex = on ? 0 : -1;
  });
  syncPhoneJobsHeader(win);
}

async function refresh() {
  const seq = ++_refreshSeq;
  const needComing = Date.now() - _comingAt > COMING_MS;
  if (needComing) _comingAt = Date.now();
  const prevData = _data;
  const prevComing = _coming;
  const [jobsRes, comingRes] = await Promise.allSettled([
    api.get('/api/jobs'),
    needComing ? api.get('/api/jobs/coming-up') : Promise.resolve(_coming),
  ]);
  if (seq !== _refreshSeq) return;
  if (jobsRes.status === 'fulfilled') {
    _data = jobsRes.value;
    writeSwr('jobs:list', _data);
  } else {
    const status = Number(/** @type {any} */ (jobsRes.reason)?.status || 0);
    if (status === 401 || status === 403) {
      _data = null;
      _coming = null;
      renderJobsApp();
      return;
    }
  }
  if (needComing) {
    if (comingRes.status === 'fulfilled') {
      _coming = comingRes.value;
      writeSwr('jobs:coming-up', _coming);
    } else {
      _coming = _coming || { items: [], can_change: false };
    }
  }
  if (!isSwrSame(prevData, _data) || !isSwrSame(prevComing, _coming)) {
    renderJobsApp();
  }
}

/** Runs one of the page's own actions; true when it was one. */
async function act(target) {
  const el = /** @type {HTMLElement | null} */ (
    target.closest(
      '[data-jobsapp-open], [data-jobsapp-view], [data-jobsapp-cancel], [data-jobsapp-dismiss], [data-jobsapp-again], [data-jobsapp-ask], [data-jobsapp-noask], [data-jobsapp-start], [data-jobsapp-pause], [data-jobsapp-resume], [data-jobsapp-retry], [data-jobsapp], [data-scope]'
    )
  );
  if (!el) return false;
  const d = el.dataset;
  if (d.jobsappOpen && PLACES[d.jobsappOpen]) openPlace(d.jobsappOpen, d.jobsappScript || '');
  else if (d.jobsappOpen) KibotoEventBus.emit('app:open', { id: d.jobsappOpen });
  else if (d.jobsappView) showJobsView(d.jobsappView);
  else if (d.scope) {
    _scope = d.scope;
    renderJobsApp();
  } else if (d.jobsapp === 'clear') {
    await clearJobHistory();
    await refresh();
  } else if (d.jobsapp === 'more') {
    if (document.body?.classList.contains('phone-shell')) {
      el.setAttribute('aria-expanded', 'true');
      openJobsOverflowSheet(el);
    } else {
      // a narrow window's ··· shows Mine / Everyone's and Clear finished under the title line
      const open = el.getAttribute('aria-expanded') !== 'true';
      el.setAttribute('aria-expanded', String(open));
      _win?.classList.toggle('is-more', open);
    }
  } else if (d.jobsappAsk !== undefined || d.jobsappNoask !== undefined) {
    _asking = d.jobsappAsk || '';
    renderJobsApp();
  } else await serverAct(d);
  return true;
}

/** Opens a page of Settings; for a script, with its last runs open there (scripts-card.js SHOW_RUNS). */
function openPlace(/** @type {string} */ place, /** @type {string} */ script) {
  if (script)
    try {
      sessionStorage.setItem('kb-scripts-show', script);
    } catch {
      /* no storage: the page opens without the runs */
    }
  /** @type {any} */ (window).openManagementSection?.(PLACES[place]);
}

/** Items sent again in one transfer: a long list goes a part at a time. */
export const RETRY_CHUNK = 500;

/** Every item a copy or move left out: the card lists the first 100, the server keeps them all (A11-REL-2). */
async function allSkipped(/** @type {any} */ job) {
  const rows = job.skipped || [];
  if (!(Number(job.skipped_n) > rows.length)) return rows;
  const tid = String(job.id).replace(/^transfer:/, '');
  const got = await api.get(`/api/fs/transfers/${encodeURIComponent(tid)}/skipped`);
  return got?.items?.length ? got.items : rows;
}

/**
 * Retry skipped: a copy or move sends every left-out item again through Files (its own checks),
 * one transfer per folder they were going to and RETRY_CHUNK at a time; a backup or app update
 * starts a job for only those. The card stays until every part was sent.
 */
async function retrySkipped(id) {
  const all = [...((_data && _data.active) || []), ...((_data && _data.history) || [])];
  const job = all.find((j) => j.id === id || j.id === `transfer:${id}`);
  if (job?.retry === 'files') {
    const groups = new Map();
    for (const r of await allSkipped(job)) {
      if (!groups.has(r.to)) groups.set(r.to, []);
      groups.get(r.to).push(r);
    }
    for (const [to, rows] of groups)
      for (let i = 0; i < rows.length; i += RETRY_CHUNK) {
        const part = rows.slice(i, i + RETRY_CHUNK);
        await api.post('/api/fs/transfer/async', {
          sources: part.map((/** @type {any} */ r) => r.path),
          destination_dir: to,
          action: job.retry_with?.action === 'move' ? 'move' : 'copy',
          collision_policy: job.retry_with?.policy || 'merge',
          target_names: part.map((/** @type {any} */ r) => r.name),
        });
      }
  } else await api.post(`/api/jobs/${encodeURIComponent(id)}/retry-skipped`, {});
  await api.post(`/api/jobs/${encodeURIComponent(job?.id || id)}/dismiss`, {}).catch(() => {});
  showToast(t('jobsapp.again_started', 'Started again. You get a note when it is done.'), 'success');
}

/** The actions the server does: cancel, take a failure off the list, try a backup again, start now,
 *  pause and resume, retry what a job left out. */
async function serverAct(d) {
  const id =
    d.jobsappCancel || d.jobsappDismiss || d.jobsappAgain || d.jobsappStart || d.jobsappPause || d.jobsappResume || '';
  const q = encodeURIComponent(id);
  try {
    if (d.jobsappRetry) await retrySkipped(d.jobsappRetry);
    else if (d.jobsappPause || d.jobsappResume)
      await api.post(`/api/jobs/${q}/${d.jobsappPause ? 'pause' : 'resume'}`, {});
    else if (d.jobsappCancel) {
      await api.post(`/api/jobs/${q}/cancel`, {});
      showToast(t('jobs.cancelling', 'Cancelling…'), 'info');
    } else if (d.jobsappDismiss) await api.post(`/api/jobs/${q}/dismiss`, {});
    else if (d.jobsappAgain) {
      _asking = '';
      await api.post(`/api/backup/schedule/${encodeURIComponent(id.split(':')[1])}/run`, {});
      await api.post(`/api/jobs/${q}/dismiss`, {}).catch(() => {});
      showToast(t('jobsapp.again_started', 'Started again. You get a note when it is done.'), 'success');
    } else if (d.jobsappStart) {
      _asking = '';
      await api.post(`/api/jobs/${q}/start-now`, {});
      showToast(t('jobsapp.started', 'Started. Its drives are waking up.'), 'success');
    }
  } catch (err) {
    showToast(t('appbulk.failed', 'That did not work: {error}', { error: err?.message || '' }), 'error');
  }
  await refresh();
}

function hide(win, how) {
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  }
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  clearInterval(_timer);
  _timer = null;
  const d = /** @type {any} */ (window).DockManager;
  if (how === 'close') {
    d?.unregister?.(DOCK_ID);
    _offTransfers?.();
    _offTransfers = null;
    win.remove();
    _win = null;
  } else d?.minimize?.(DOCK_ID);
}

function shell() {
  const ctl = (
    /** @type {string} */ a,
    /** @type {string} */ cls,
    /** @type {string} */ key,
    /** @type {string} */ words
  ) =>
    html`<button type="button" class="win-btn ${cls}" data-jobsw="${a}" title="${t(key, words)}" aria-label="${t(key, words)}"></button>`;
  const radio = (/** @type {string} */ v, /** @type {string} */ key, /** @type {string} */ words) =>
    html`<button type="button" role="radio" class="jobsapp-seg" data-scope="${v}" aria-checked="false">${t(key, words)}</button>`;
  const tab = (/** @type {string} */ v, /** @type {string} */ key, /** @type {string} */ words) =>
    html`<button type="button" role="tab" class="jobsapp-tab" data-jobsapp-view="${v}" data-jobsapp-tab="${v}" data-tab-target="jobsapp-pane-${v}" aria-selected="false">${t(key, words)}</button>`;
  return html`<div id="${WIN_ID}" class="os-window jobs-app-window" role="dialog" aria-labelledby="jobsapp-title" data-view="now" data-phone-head="1">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic jobsapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="jobsapp-title">${t('jobs.title', 'Tasks')}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'window.close', 'Close')}</div>
    </div>
    <div class="jobsapp-top">
      <h1 class="jobsapp-h1">${t('jobs.title', 'Tasks')}</h1>
      <span class="jobsapp-pill" data-jobsapp-pill hidden></span>
      <span class="jobsapp-line">${t('jobsapp.line', 'Copies, uploads and other work Kiboto does for you')}</span>
      <button type="button" class="jobsapp-more" data-jobsapp="more" aria-expanded="false" aria-label="${t('fm.m_more', 'More')}" data-i18n-aria-label="fm.m_more">${svg('more')}</button>
      <div class="jobsapp-tools">
        <div class="jobsapp-scope" role="radiogroup" data-jobsapp-scope aria-label="${t('jobs.whose', 'Whose tasks')}" data-i18n-aria-label="jobs.whose" hidden>${radio('mine', 'jobs.mine', 'Mine')}${radio('everyone', 'jobsapp.everyones', 'Everyone’s')}</div>
        <button type="button" class="jobsapp-btn" data-jobsapp="clear">${t('transfers.clear', 'Clear finished')}</button>
      </div>
    </div>
    <nav class="jobsapp-tabs" role="tablist" aria-label="${t('jobs.title', 'Tasks')}" data-i18n-aria-label="jobs.title">${tab('now', 'jobs.now', 'Now')}${tab('coming', 'jobsapp.coming', 'Coming up')}${tab('finished', 'jobs.finished', 'Finished')}</nav>
    <div class="jobsapp-body">
      <div class="jobsapp-pane jobsapp-main" id="jobsapp-pane-now" data-pane="now"></div>
      <div class="jobsapp-pane jobsapp-main" id="jobsapp-pane-finished" data-pane="finished"></div>
      <aside class="jobsapp-pane jobsapp-side" id="jobsapp-pane-coming" data-pane="coming"></aside>
    </div>
    <div class="jobsapp-foot"></div>
  </div>`;
}

function ensureWindow() {
  if (_win && document.body.contains(_win)) return _win;
  document.body.insertAdjacentHTML('beforeend', shell());
  const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  _win = win;
  win.querySelector('[data-jobsw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-jobsw="close"]')?.addEventListener('click', () => hide(win, 'close'));
  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('button[data-act]')) {
      transferAction(e); // a transfer's own pause, resume, undo, dismiss or cancel
      return;
    }
    act(target);
  });
  // the phone's own Back: from Coming up or Finished to Now first, then it closes the window
  /** @type {any} */ (win).pageBack = () => {
    if (win.dataset.view === 'now') return false;
    showJobsView('now', win);
    return true;
  };
  // arrow keys, Home and End between the phone's tabs (each a click, so the view follows)
  wireTablist(/** @type {HTMLElement | null} */ (win.querySelector('.jobsapp-tabs')));
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(win));
  _offTransfers = KibotoEventBus.on('transfers:changed', () => renderJobsApp());
  return win;
}

/**
 * Opens Jobs (or brings it forward), on Now.
 * @param {{ view?: string }} [opts]
 */
export function openJobsApp(opts = {}) {
  const win = ensureWindow();
  const d = /** @type {any} */ (window).DockManager;
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register(DOCK_ID, win, ICON, t('jobs.title', 'Tasks'));
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => hide(win, 'close');
    d.restore?.(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  showJobsView(opts.view || win.dataset.view || 'now', win);
  if (!_data) _data = readSwr('jobs:list')?.data || getCachedJobsData() || null;
  if (!_coming) _coming = readSwr('jobs:coming-up')?.data || null;
  if (!opts.view) applyPendingAppState(DOCK_ID);
  renderJobsApp(win);
  _comingAt = 0;
  loadTransfers();
  refresh();
  clearInterval(_timer);
  _timer = setInterval(() => {
    if (!document.hidden && _win && !_win.classList.contains('window-minimized')) refresh();
  }, POLL_MS);
  return win;
}

export function _resetJobsAppForTesting() {
  _resetJobsCentreForTesting();
  _refreshSeq = 0;
  clearInterval(_timer);
  _timer = null;
  _offTransfers?.();
  _offTransfers = null;
  _win = null;
  _data = null;
  _coming = null;
  _comingAt = 0;
  _scope = 'everyone';
  _asking = '';
  _going = null;
}
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    view: String(_win?.dataset?.view || 'now'),
    scope: String(_scope || 'everyone'),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (snap.scope === 'everyone' || snap.scope === 'mine') _scope = snap.scope;
    if (_win) {
      if (typeof snap.view === 'string' && snap.view) showJobsView(snap.view, _win);
      renderJobsApp(_win);
    }
  },
});
