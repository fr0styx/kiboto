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
import { t } from '../i18n.js';
import { html } from '../html.js';
import { formatDate, formatDateTime, formatTime } from '../format.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { wireTablist } from './tab-a11y.js';
import { bringToFront, makeDraggable } from './dock.js';
import {
  clearJobHistory,
  dayStart,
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
import '../styles/jobs-app-lazy.css';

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
  x: 'M18 6L6 18 M6 6l12 12',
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
  video: ['video', 'teal'],
  mover: ['move', 'teal'],
  system_disk_move: ['move', 'teal'],
  smart_test: ['check', 'teal'],
  storage_check: ['check', 'teal'],
  storage_analysis: ['check', 'teal'],
  dup_files: ['check', 'teal'],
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
  ai_index: 'kib',
  ai_reindex: 'kib',
  model_download: 'kib',
  transfer: 'fm',
  upload: 'fm',
  delete: 'fm',
  photo_import: 'photos',
  photo_thumbs: 'photos',
  photo_vectors: 'photos',
  video: 'videos',
  captions: 'videos',
  vm_download: 'vm',
  vm_clone: 'vm',
};
/** What to do when a job of this kind failed: [key, words] by the app it lives in. */
const ADVICE = {
  fm: ['jobsapp.todo_files', 'Check that there is room and that the folders are still there, then do it again.'],
  backup: [
    'jobsapp.todo_backup',
    'Open Backup to see what went wrong and run it again there. The copies made before are kept.',
  ],
  containers: ['jobsapp.todo_apps', 'Open App Center to read the app’s log, then try again.'],
  'drive-health': ['jobsapp.todo_drives', 'Open Drive health to see how the drive is.'],
};
const TODO_ANY = ['jobsapp.todo_any', 'Try it again where you started it. Activity shows what happened.'];

let _win = /** @type {HTMLElement | null} */ (null);
let _data = /** @type {any} */ (null);
let _coming = /** @type {{items: any[], can_change: boolean} | null} */ (null);
let _comingAt = 0;
let _scope = 'everyone';
let _asking = ''; // the waiting job whose "Start now" asks first
let _timer = /** @type {any} */ (null);
let _offTransfers = /** @type {any} */ (null);

const svg = (/** @type {string} */ name, cls = 'jobsapp-svg') =>
  html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[name] || PATHS.app}"/></svg>`;
// the apps' names as Start shows them (app-registry.js titles; importing the registry here would
// split it out of the dock's chunk)
const APP_NAMES = {
  fm: ['dock.file_manager', 'Files'],
  photos: ['photos.title', 'Photos'],
  videos: ['vapp.title', 'Videos'],
  containers: ['dock.containers', 'App Center'],
  vm: ['dock.vm_manager', 'Virtual Machines'],
  kib: ['kibw.title', 'Kib'],
  'drive-health': ['dh.title', 'Drive Health'],
  storage: ['mgmt.sidebar_storage', 'Storage'],
  backup: ['mgmt.sidebar_backup', 'Backup'],
};
const appName = (/** @type {string} */ id) => (APP_NAMES[id] ? t(APP_NAMES[id][0], APP_NAMES[id][1]) : '');
const look = (/** @type {any} */ job) => LOOK[job.kind] || ['app', 'teal'];
const actsOf = (/** @type {any} */ job) => /** @type {[string, string][]} */ (job.acts || []);

/**
 * The jobs as the page shows them: needing a look, running (and paused by someone), waiting (with
 * why), finished today, and every finished job; Mine keeps the person's own.
 */
export function sortJobs(data, transfers = [], { scope = 'everyone', now = Date.now() } = {}) {
  const merged = mergeJobs(data, transfers);
  const mine = scope === 'mine' && seesEveryone();
  const keep = (/** @type {any[]} */ list) => (mine ? onlyMine(list) : list);
  const since = dayStart(now);
  const waits = (/** @type {any} */ j) => j.status === 'queued' || (j.status === 'paused' && Boolean(j.wait));
  // the board's order: the oldest problem first, the job that has run longest first (no start time: last)
  const byStart = (/** @type {any} */ a, /** @type {any} */ b) =>
    (a.started_at || Infinity) - (b.started_at || Infinity);
  const byEnd = (/** @type {any} */ a, /** @type {any} */ b) => (a.finished_at || 0) - (b.finished_at || 0);
  return {
    needs: keep(needsYou(merged, now)).sort(byEnd),
    running: keep(merged.now.filter((j) => ['running', 'paused'].includes(j.status) && !waits(j))).sort(byStart),
    waiting: keep(merged.now.filter(waits)),
    today: keep(merged.finished.filter((j) => j.status !== 'error' && (j.finished_at || 0) >= since)),
    finished: keep(merged.finished).slice(0, 50),
  };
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
    busy: ['jobsapp.w_busy', 'Waits until the NAS is idle.'],
    'outside-schedule': ['jobsapp.w_hours', 'Waits for the hours it may run in.'],
    error: ['jobsapp.w_retry', 'The last try failed; it tries again shortly.'],
  }[job.wait || ''];
  return why ? t(why[0], why[1]) : t('jobsapp.w_queue', 'Starts when the jobs before it are done.');
}

/** A failed backup's own job id ("backup:<id>:<when>"), which Try again runs again. */
const backupOf = (/** @type {any} */ job) =>
  job.kind === 'backup' && /^backup:[^:]+:\d+$/.test(job.id || '') ? job.id.split(':')[1] : '';

function needCard(job) {
  const app = KIND_APP[job.kind] || '';
  const [todoKey, todoWords] = ADVICE[app] || TODO_ANY;
  const when = job.finished_at ? formatTime(job.finished_at * 1000) : '';
  const tag =
    job.status === 'interrupted'
      ? t('transfers.interrupted', 'Stopped by a restart')
      : t('jobsapp.didnt_finish', 'Didn’t finish');
  const why = jobDetail(job) || t('jobsapp.why_none', 'The job gave no reason.');
  const acts = actsOf(job);
  const resume = acts.find(([a]) => a === 'resume');
  const tryAgain = backupOf(job) && seesEveryone();
  const first = resume
    ? html`<button type="button" class="jobsapp-btn is-primary" data-act="resume" data-id="${job.id}">${resume[1]}</button>`
    : tryAgain
      ? html`<button type="button" class="jobsapp-btn is-primary" data-jobsapp-again="${job.id}">${t('common.try_again', 'Try again')}</button>`
      : '';
  const open =
    app && appName(app)
      ? html`<button type="button" class="jobsapp-btn${first ? '' : ' is-primary'}" data-jobsapp-open="${app}">${t('setb.open_app', 'Open {app}', { app: appName(app) })}</button>`
      : '';
  const dismiss = acts.find(([a]) => a === 'dismiss');
  // taking the card away is the small × in its corner, so the card keeps the board's two answers
  const gone = dismiss ? dismiss[1] : t('jobsapp.dismiss', 'Got it');
  const away = dismiss
    ? html`<button type="button" class="jobsapp-x" data-act="dismiss" data-id="${job.id}" title="${gone}" aria-label="${gone}: ${jobTitle(job)}">${svg('x')}</button>`
    : html`<button type="button" class="jobsapp-x" data-jobsapp-dismiss="${job.id}" title="${gone}" aria-label="${gone}: ${jobTitle(job)}">${svg('x')}</button>`;
  return html`<article class="jobsapp-need is-${job.status === 'interrupted' ? 'warn' : 'crit'}" data-job="${job.id}">
    <span class="jobsapp-dot">${svg(look(job)[0])}</span>
    <div class="jobsapp-need-text">
      <span class="jobsapp-tag">${[tag, when].filter(Boolean).join(' · ')}</span>
      <h3 class="jobsapp-need-title">${jobTitle(job)}</h3>
      <p><b>${t('jobsapp.why', 'Why:')}</b> ${why}</p>
      <p><b>${t('dh.what_to_do', 'What to do:')}</b> ${t(todoKey, todoWords)}</p>
    </div>
    <div class="jobsapp-need-acts">${first}${open}</div>${away}
  </article>`;
}

/** A running job: its sentence, progress, what it is at, Pause and Cancel. */
function runRow(job) {
  const [icon, tint] = look(job);
  const pct = typeof job.percent === 'number' ? Math.max(0, Math.min(100, job.percent)) : null;
  const sub = [jobDetail(job), timeLeft(job), whoStarted(job)].filter(Boolean).join(' · ');
  const name = jobTitle(job);
  const acts = actsOf(job);
  const buttons = acts.length
    ? acts.map(
        ([act, words]) =>
          html`<button type="button" class="jobsapp-btn is-${act}" data-act="${act}" data-id="${job.id}" aria-label="${words}: ${name}"><span class="jobsapp-btn-ic">${svg(act === 'cancel' ? 'x' : 'pause')}</span><span class="jobsapp-btn-tx">${words}</span></button>`
      )
    : job.can_cancel
      ? html`<button type="button" class="jobsapp-btn is-cancel" data-jobsapp-cancel="${job.id}" aria-label="${t('jobs.cancel', 'Cancel')}: ${name}"><span class="jobsapp-btn-ic">${svg('x')}</span><span class="jobsapp-btn-tx">${t('jobs.cancel', 'Cancel')}</span></button>`
      : '';
  return html`<li class="jobsapp-run is-${tint}" data-job="${job.id}">
    <span class="jobsapp-dot">${svg(icon)}</span>
    <div class="jobsapp-run-main">
      <div class="jobsapp-run-head"><span class="jobsapp-run-title">${name}</span><span class="jobsapp-pct">${pct === null ? (job.status === 'paused' ? t('jobs.status_paused', 'Paused') : '') : jobPercent(pct)}</span></div>
      <div class="jobsapp-bar" role="progressbar" aria-label="${name}" aria-valuemin="0" aria-valuemax="100" ${pct === null ? '' : html`aria-valuenow="${Math.round(pct)}"`}><span class="jobsapp-fill${pct === null ? ' is-unknown' : ''}" data-pct="${pct === null ? 40 : pct}"></span></div>
      <span class="jobsapp-sub">${sub}</span>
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
  const ask = asking
    ? html`<div class="jobsapp-ask" role="group" aria-label="${t('jobsapp.start_now', 'Start now (wakes it)')}" data-i18n-aria-label="jobsapp.start_now">
        <p>${t('jobsapp.wake_ask', 'This wakes its sleeping drives now. They stay awake until the job is done and their sleep timer runs out.')}</p>
        <button type="button" class="jobsapp-btn" data-jobsapp-noask>${t('dhh.not_now', 'Not now')}</button>
        <button type="button" class="jobsapp-btn is-primary" data-jobsapp-start="${job.id}">${t('jobsapp.wake_start', 'Wake and start')}</button>
      </div>`
    : '';
  return html`<li class="jobsapp-wait" data-job="${job.id}">
    <span class="jobsapp-dot is-muted">${svg(look(job)[0])}</span>
    <div class="jobsapp-wait-text"><span class="jobsapp-wait-title">${name}</span><span class="jobsapp-sub">${waitWhy(job)}</span></div>
    <div class="jobsapp-acts">${start}${cancel}</div>${ask}
  </li>`;
}

function doneRow(job, withDate = false) {
  const ok = job.status === 'done';
  const sub = [job.status === 'error' ? jobDetail(job) : '', kindLabel(job.kind), job.owner || ''].filter(Boolean);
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
  daily: ['snap.every_daily', 'Every day'],
  weekly: ['mw.weekly', 'Weekly'],
  monthly: ['jobsapp.e_monthly', 'Monthly'],
};

function comingRow(item, canChange) {
  const title = item.title_id ? t(item.title_id, item.title, item.title_params || {}) : item.title;
  const every = EVERY[item.every] ? t(EVERY[item.every][0], EVERY[item.every][1]) : '';
  const note = item.note_id ? t(item.note_id, item.note, item.note_params || {}) : item.note;
  const app = appName(item.app);
  return html`<li class="jobsapp-cu">
    <span class="jobsapp-cu-when"><span class="jobsapp-cu-day">${dayWord(item)}</span><span class="jobsapp-time">${timeWord(item)}</span></span>
    <span class="jobsapp-cu-text"><span class="jobsapp-cu-title">${title}</span><span class="jobsapp-sub">${[every, note].filter(Boolean).join(' · ')}</span></span>
    ${canChange && app ? html`<button type="button" class="jobsapp-link" data-jobsapp-open="${item.app}" aria-label="${t('jobsapp.change', 'Change {name}', { name: title })}">${app} ›</button>` : ''}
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
      <div class="jobsapp-card-head"><h2>${t('jobsapp.today_done', 'Finished today')}</h2><button type="button" class="jobsapp-link" data-jobsapp-view="finished">${t('jobsapp.all_done', 'All finished jobs ›')}</button></div>
      <ul class="jobsapp-list">${today.length ? today.map((j) => doneRow(j)) : html`<li class="jobsapp-empty">${t('jobsapp.none_today', 'Nothing finished yet today.')}</li>`}</ul>
    </section>`;
}

function finishedHtml(sorted) {
  return html`<div class="jobsapp-card-head jobsapp-fin-head"><button type="button" class="jobsapp-link is-back" data-jobsapp-view="now">${t('jobsapp.back', '‹ Jobs')}</button><h2>${t('jobs.finished', 'Finished')}</h2></div>
    <ul class="jobsapp-list jobsapp-fin">${sorted.finished.length ? sorted.finished.map((j) => doneRow(j, true)) : html`<li class="jobsapp-empty">${t('jobs.none_recent', 'No finished jobs yet.')}</li>`}</ul>`;
}

function comingHtml() {
  const items = (_coming && _coming.items) || [];
  const canChange = Boolean(_coming && _coming.can_change);
  return html`<section class="jobsapp-card jobsapp-coming" aria-label="${t('jobsapp.coming', 'Coming up')}" data-i18n-aria-label="jobsapp.coming">
      <div class="jobsapp-card-head"><h2>${t('jobsapp.coming', 'Coming up')}</h2><span class="jobsapp-note">${t('jobsapp.coming_line', 'jobs that run on a schedule')}</span></div>
      <ul class="jobsapp-list">${items.length ? items.map((i) => comingRow(i, canChange)) : html`<li class="jobsapp-empty">${_coming ? t('jobsapp.coming_none', 'Nothing is scheduled.') : t('common.loading', 'Loading…')}</li>`}</ul>
    </section>
    <section class="jobsapp-card jobsapp-know" aria-label="${t('jobsapp.know', 'Good to know')}" data-i18n-aria-label="jobsapp.know">${svg('moon')}<p>${t('jobsapp.know_text', 'Jobs that need a sleeping drive wait for it. Kiboto asks before waking one. Kiboto never restarts the machine on its own.')}</p></section>`;
}

/** The phone's foot line: the next scheduled job. */
function nextHtml() {
  const next = ((_coming && _coming.items) || []).find((i) => i.at);
  if (!next) return '';
  const title = next.title_id ? t(next.title_id, next.title, next.title_params || {}) : next.title;
  return html`<span>${t('jobsapp.next', 'Next: {title} · {day} {time}', { title, day: dayWord(next), time: timeWord(next) })}</span> <button type="button" class="jobsapp-link" data-jobsapp-view="coming">${t('jobsapp.coming_go', 'Coming up ›')}</button>`;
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
  /** @type {HTMLElement} */ (win.querySelector('[data-pane="now"]')).innerHTML = nowHtml(sorted);
  // the bars' widths, set here rather than in the markup (no inline styles, css-budget)
  win.querySelectorAll('.jobsapp-fill[data-pct]').forEach((el) => {
    /** @type {HTMLElement} */ (el).style.width = `${/** @type {HTMLElement} */ (el).dataset.pct}%`;
  });
  /** @type {HTMLElement} */ (win.querySelector('[data-pane="finished"]')).innerHTML = finishedHtml(sorted);
  /** @type {HTMLElement} */ (win.querySelector('[data-pane="coming"]')).innerHTML = comingHtml();
  /** @type {HTMLElement} */ (win.querySelector('.jobsapp-foot')).innerHTML = nextHtml();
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
}

async function refresh() {
  try {
    _data = await api.get('/api/jobs');
  } catch (e) {
    /* keeps the last list */
  }
  if (Date.now() - _comingAt > COMING_MS) {
    _comingAt = Date.now();
    try {
      _coming = await api.get('/api/jobs/coming-up');
    } catch (e) {
      _coming = _coming || { items: [], can_change: false };
    }
  }
  renderJobsApp();
}

/** Runs one of the page's own actions; true when it was one. */
async function act(target) {
  const el = /** @type {HTMLElement | null} */ (
    target.closest(
      '[data-jobsapp-open], [data-jobsapp-view], [data-jobsapp-cancel], [data-jobsapp-dismiss], [data-jobsapp-again], [data-jobsapp-ask], [data-jobsapp-noask], [data-jobsapp-start], [data-jobsapp], [data-scope]'
    )
  );
  if (!el) return false;
  const d = el.dataset;
  if (d.jobsappOpen) KibotoEventBus.emit('app:open', { id: d.jobsappOpen });
  else if (d.jobsappView) showJobsView(d.jobsappView);
  else if (d.scope) {
    _scope = d.scope;
    renderJobsApp();
  } else if (d.jobsapp === 'clear') {
    await clearJobHistory();
    await refresh();
  } else if (d.jobsapp === 'more') {
    // a phone's ··· shows Mine / Everyone's and Clear finished under the title line
    const open = el.getAttribute('aria-expanded') !== 'true';
    el.setAttribute('aria-expanded', String(open));
    _win?.classList.toggle('is-more', open);
  } else if (d.jobsappAsk !== undefined || d.jobsappNoask !== undefined) {
    _asking = d.jobsappAsk || '';
    renderJobsApp();
  } else await serverAct(d);
  return true;
}

/** The actions the server does: cancel, take a failure off the list, try a backup again, start now. */
async function serverAct(d) {
  const id = d.jobsappCancel || d.jobsappDismiss || d.jobsappAgain || d.jobsappStart || '';
  const q = encodeURIComponent(id);
  try {
    if (d.jobsappCancel) {
      await api.post(`/api/jobs/${q}/cancel`, {});
      showToast(t('jobs.cancelling', 'Cancelling…'), 'info');
    } else if (d.jobsappDismiss) await api.post(`/api/jobs/${q}/dismiss`, {});
    else if (d.jobsappAgain) {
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
  return html`<div id="${WIN_ID}" class="os-window jobs-app-window" role="dialog" aria-labelledby="jobsapp-title" data-view="now">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic jobsapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="jobsapp-title">${t('jobs.title', 'Jobs')}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'window.close', 'Close')}</div>
    </div>
    <div class="jobsapp-top">
      <h1 class="jobsapp-h1">${t('jobs.title', 'Jobs')}</h1>
      <span class="jobsapp-pill" data-jobsapp-pill hidden></span>
      <span class="jobsapp-line">${t('jobsapp.line', 'Copies, uploads and other work Kiboto does for you')}</span>
      <button type="button" class="jobsapp-more" data-jobsapp="more" aria-expanded="false" aria-label="${t('fm.m_more', 'More')}" data-i18n-aria-label="fm.m_more">${svg('more')}</button>
      <div class="jobsapp-tools">
        <div class="jobsapp-scope" role="radiogroup" data-jobsapp-scope aria-label="${t('jobs.whose', 'Whose jobs')}" data-i18n-aria-label="jobs.whose" hidden>${radio('mine', 'jobs.mine', 'Mine')}${radio('everyone', 'jobsapp.everyones', 'Everyone’s')}</div>
        <button type="button" class="jobsapp-btn" data-jobsapp="clear">${t('transfers.clear', 'Clear finished')}</button>
      </div>
    </div>
    <nav class="jobsapp-tabs" role="tablist" aria-label="${t('jobs.title', 'Jobs')}" data-i18n-aria-label="jobs.title">${tab('now', 'jobs.now', 'Now')}${tab('coming', 'jobsapp.coming', 'Coming up')}${tab('finished', 'jobs.finished', 'Finished')}</nav>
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
  makeDraggable(win, win.querySelector('.os-window-header'));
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
    if (!d.windows?.[DOCK_ID]) d.register(DOCK_ID, win, ICON, t('jobs.title', 'Jobs'));
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => hide(win, 'close');
    d.restore?.(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  showJobsView(opts.view || win.dataset.view || 'now', win);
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
}
