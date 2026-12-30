import '../styles/drive-health-lazy.css';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from './dock/app-state-registry.js';
/**
 * Drive Health: every drive with one verdict, the reason in words and what to do, its
 * self-tests and, for whoever wants them, all the readings. It replaces the S.M.A.R.T. window:
 * everything that opened that one (the dashboard, the drive bays, the storage list, Spotlight)
 * opens this. A sleeping drive is shown from its last reading and is only woken when someone
 * presses "Read now". The rules live in backend/drive_health.py.
 *
 * A drive's page opens with the verdict in one sentence, what to do, its 0-100 score and how its
 * risk, model, wear and warranty stand (drive-health-summary.js); then what changed
 * (drive-health-timeline.js), the self-tests (drive-health-tests.js), charts with dates and units
 * over 7, 30 or 90 days (drive-health-history.js) and every reading in words
 * (drive-health-readings.js). Each part the server does not send is left out.
 *
 * Also: the fleet at a glance, every drive side by side with a map of the bays, the self-test
 * schedule and the monthly digest, a report to save or print (drive-health-report.js,
 * drive-health-print.js). On a phone the list and a drive's page are two views: tapping a drive
 * opens its page, Back returns to the list.
 */
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { escapeHtml } from '../utils.js';
import { formatBytes, formatDate, formatDateTime, formatTime } from '../format.js';
import { loadTexts, t } from '../i18n.js';
import { openMobileSheet } from '../mobile-sheet.js';
import { addLateIcons } from '../icons/late-icons.js';

addLateIcons();

const ROLES = {
  data: ['dh.role_data', 'data'],
  cache: ['dh.role_cache', 'cache'],
  parity: ['dh.role_parity', 'parity'],
  os: ['dh.role_os', 'system'],
  boot: ['dh.role_boot', 'boot'],
  spare: ['dh.role_spare', 'spare'],
  log: ['dh.role_log', 'log'],
  metadata: ['dh.role_metadata', 'metadata'],
};

/** A drive's role (data, cache, parity, ...) in the reader's language; an unknown role as it is. */
export function roleWord(role) {
  const known = ROLES[role];
  return known ? t(known[0], known[1]) : role || '';
}

import {
  asleepWords,
  bayIndex,
  baysHtml,
  ICONS,
  look,
  nextRun,
  poolIndex,
  safeWords,
  checkedWords,
  driveName,
  freeBay,
  guideFrontHtml,
  homeHtml,
  householdClass,
  householdSentence,
  kindWord,
  lastChecked,
  may,
  pillHtml,
  RIGHTS,
  setRoleText,
  shownSerial,
  looksHtml,
  changesHtml,
} from './drive-health-home.js';
import { readBays } from './drive-health-bays.js';
import { ioSectionHtml, mountIo, mountWear, signRows, signsHtml, wearHtml } from './drive-health-signs.js';
import { reasonText } from './drive-health-summary.js';
export { shownSerial };
setRoleText(roleWord);
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from './dock.js';
import { showToast } from '../toast.js';
import { announceChange } from '../a11y.js';
import { compareTable } from './drive-health-compare.js';
import { valuesTable, takenOutBox } from './drive-health-values.js';
import {
  findingText,
  labelText,
  summaryText,
  reportCsv,
  openReportDialog,
  notesRows,
  notesForm,
  underWarranty,
  warrantyDate,
} from './drive-health-report.js';
import { leadFinding, poolTolerancePillHtml, summaryCardHtml } from './drive-health-summary.js';
import { mountTimeline, timelineSectionHtml } from './drive-health-timeline.js';
import { mergeTests, testRowsHtml, testsMoreHtml, scheduleText } from './drive-health-tests.js';
import { critical5StripHtml, latestValues, readingCards, readingCardsHtml } from './drive-health-readings.js';
import { counterName, historyBody, mountHistory, tempLimits } from './drive-health-history.js';
import { errorLogHtml } from './drive-health-errlog.js';
import { degrees, myDrivePrefs } from './drive-health-prefs.js';
import { DEFS } from './drive-health-art.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('drives');

export { labelText, summaryText, reportCsv, historyBody, scheduleText };

const DOCK_ID = 'drive-health';
const LIST_POLL_MS = 60000;
const TEST_POLL_MS = 5000;

let _win = null;
let _drives = [];
let _selected = null;
let _listTimer = null;
let _testTimer = null;
let _notes = {}; // serial -> {bought, warranty_until, note, temp_limit}
let _retired = []; // drives seen before that aren't in the box now
// the chosen drive as last read: {drive, detail, tests, history, identity, life, serial, attrs, timeline}
let _current = null;
let _view = 'home'; // what the right-hand pane shows: home, drive, compare, settings (its own module)
let _bayConfig = null; // the bay map (/api/chassis/config), read once each time the window opens
let _bays = new Map(); // dev -> {label}
let _pools = new Map(); // dev -> {name, copies, others} (/api/storage/pools), read each time the window opens
let _limits = null; // the usual warning and too-hot levels per kind, from the server
let _checked = null; // when the drives were last read (unix seconds)
let _intervals = null; // how often awake drives are read (seconds), for Settings
let _loadFailed = false;
let _drivesSeq = 0; // the last read of the list failed: the list says so, with Try again
let _events = null; // what changed lately across the drives (30 days), for the home page and the phone's list

const VERDICT_CLASS = { ok: 'is-ok', watch: 'is-watch', soon: 'is-soon', now: 'is-now', unknown: 'is-unknown' };
const verdictClass = (v) => VERDICT_CLASS[v] || 'is-unknown';

function when(ts) {
  return ts ? formatDateTime(ts * 1000, undefined, '') : '';
}

/** "11:25" today, else "Mon 7 Dec, 11:25". */
function shortWhen(ts, now = Date.now() / 1000) {
  const sameDay = new Date(ts * 1000).toDateString() === new Date(now * 1000).toDateString();
  return sameDay
    ? formatTime(ts)
    : `${formatDate(ts, { weekday: 'short', day: 'numeric', month: 'short' })}, ${formatTime(ts)}`;
}

/** The one sentence about every drive, its border the worst drive's verdict; under it the phone's
 *  drawn front of the NAS (DrivesFrontPhone). */
export function overallHtml(data, bays = _bays) {
  const drives = (data && data.drives) || [];
  const front = drives.length
    ? baysHtml(drives, _bayConfig, bays, {
        pools: _pools,
        limits: _limits,
        notes: _notes,
        phone: true,
        canSet: may(RIGHTS.admin),
      })
    : '';
  return `<div class="dh-overall ${drives.length ? householdClass(drives) : ''}"><p class="dh-overall-text">${escapeHtml(householdSentence(drives, bays))}</p></div>${front}`;
}

// What a finding's button does, by the kind of advice it gives (a test only for whoever may run one)
function findingButton(f) {
  if (
    ['unreadable_sectors', 'reallocated_growing', 'reallocated_stable', 'reallocated_many', 'no_recent_test'].includes(
      f.code
    )
  ) {
    if (!may(RIGHTS.test)) return '';
    return `<button type="button" class="btn-pill-toggle is-small" data-dh-test="long">${escapeHtml(t('dh.run_long', 'Run a long test'))}</button>`;
  }
  if (f.kind === 'cooling') {
    return `<button type="button" class="btn-pill-toggle is-small" data-dh-open="fans">${escapeHtml(t('dh.open_fans', 'Open fans'))}</button>`;
  }
  if (f.kind === 'cable') {
    return `<button type="button" class="btn-pill-toggle is-small" data-dh-open="bays">${escapeHtml(t('dh.open_bays', 'Show its bay'))}</button>`;
  }
  return '';
}

// The serial a drive goes by; a sleeping drive's reading hides it ("Hidden while in standby"), and a
// drive without one ("N/A") goes by its device name where a serial is asked for (its timeline)
export const serialOf = (drive, detail) =>
  [detail && detail.serial, drive && drive.serial]
    .map((s) => String(s || '').trim())
    .find((s) => s && !/standby/i.test(s) && shownSerial(s)) || '';

/** "I know about this" on a finding to watch or plan for, or what was acknowledged and its undo. */
function ackHtml(f, canAck) {
  const mayAck = canAck && may(RIGHTS.notes);
  if (f.acknowledged) {
    const undo = mayAck
      ? ` <button type="button" class="btn-pill-toggle is-small" data-dh-unack="${escapeHtml(f.code)}">${escapeHtml(t('dh.unack', 'Count it again'))}</button>`
      : '';
    return `<div class="dh-ack">${escapeHtml(t('dh.acked', 'You acknowledged this on {date}; it counts again if it changes.', { date: when(f.acknowledged.at) }))}${undo}</div>`;
  }
  if (!mayAck || !['watch', 'soon'].includes(f.severity)) return '';
  return ` <button type="button" class="btn-pill-toggle is-small" data-dh-ack="${escapeHtml(f.code)}" title="${escapeHtml(t('dh.ack_hint', 'Stop counting this until it changes: the drive reads Healthy and no alert is sent for it'))}" data-i18n-title="dh.ack_hint">${escapeHtml(t('dh.ack', 'I know about this'))}</button>`;
}

export function findingHtml(f, canAck = false) {
  return `<li class="dh-finding ${verdictClass(f.severity)}${f.acknowledged ? ' is-acked' : ''}">
    <div class="dh-finding-title">${escapeHtml(findingText(f, 'title'))}</div>
    <div class="dh-finding-detail">${escapeHtml(findingText(f, 'detail'))}</div>
    <div class="dh-finding-action"><strong>${escapeHtml(t('dh.what_to_do', 'What to do:'))}</strong> ${escapeHtml(findingText(f, 'action'))} ${findingButton(f)}${f.acknowledged ? '' : ackHtml(f, canAck)}</div>${f.acknowledged ? ackHtml(f, canAck) : ''}
  </li>`;
}

/** The raw readings table (model, serial, the counters), kept under the cards. A sleeping drive's
 *  reading carries the hardware layer's English placeholders ("SATA HDD (Standby)", "Hidden while
 *  in standby", a STANDBY block): they are left out, and one sentence in the reader's language says why. */
function rawReadingsHtml(detail) {
  const asleep = Boolean(detail?.is_standby);
  const m = (detail && detail.metrics) || {};
  const rows = [
    [t('dh.r_model', 'Model'), asleep ? '' : shownSerial(detail?.model)],
    [t('dh.r_serial', 'Serial number'), asleep ? '' : shownSerial(detail?.serial)],
    [t('dh.r_hours', 'Hours powered on'), asleep ? '' : shownSerial(detail?.power_on_hours)],
    [t('dh.r_temp', 'Temperature'), detail?.temp != null ? degrees(detail.temp) : null],
    [t('dh.r_realloc', 'Replaced sectors'), m.realloc],
    [t('dh.r_pending', 'Sectors waiting to be replaced'), m.pending],
    [t('dh.r_offline', 'Unreadable sectors'), m.offline],
    [t('dh.r_crc', 'Cable transfer errors'), m.crc],
    [t('dh.r_wear', 'Rated writes used'), m.nvme_used != null ? `${m.nvme_used}%` : null],
    [t('dh.r_spare', 'Spare blocks left'), m.nvme_spare != null ? `${m.nvme_spare}%` : null],
    [t('dh.r_media', 'Media errors'), m.nvme_media_err || null],
    [t('dh.r_written', 'Data written'), m.tbw_tb != null ? `${m.tbw_tb} TB` : null],
  ].filter(([, v]) => v !== null && v !== undefined && v !== '');
  const table = rows
    .map(([k, v]) => `<tr><th scope="row">${escapeHtml(k)}</th><td>${escapeHtml(String(v))}</td></tr>`)
    .join('');
  const note = asleep
    ? `<p class="dh-hint">${escapeHtml(t('dhh.raw_asleep', 'The drive is asleep: its own numbers are read again the next time it is awake.'))}</p>`
    : '';
  const raw = !asleep && detail?.raw ? `<pre class="dh-raw" data-no-icons>${escapeHtml(detail.raw)}</pre>` : '';
  return `${note}<table class="dh-readings">${table}</table>${raw}`;
}

const isNvme = (drive, detail) =>
  Boolean(detail?.is_nvme) || drive?.transport === 'nvme' || String(drive?.dev || '').startsWith('nvme');

/** The reading cards for a drive, from its stored values when read, else its live metrics. */
function cardsFor(drive, detail, health, attrs) {
  const [warm, hot] = tempLimits(health, _notes[serialOf(drive, detail)], isNvme(drive, detail)).map((l) => l.value);
  return readingCards(latestValues(attrs || {}, (detail && detail.metrics) || {}, detail?.temp ?? null), {
    warm,
    hot,
  });
}

/** "Technical details", folded: how the drive compares (score, risk, its model), every reading in
 *  words, the raw table, every value, the error log, the activity now and an NVMe drive's wear. */
function technicalHtml(drive, detail, health, notes = null) {
  const nvme = isNvme(drive, detail);
  const vals = detail ? latestValues({}, detail.metrics || {}, detail.temp ?? null) : {};
  const cards = detail ? readingCardsHtml(cardsFor(drive, detail, health, null)) : '';
  const crit5 = detail ? critical5StripHtml(vals, nvme) : '';
  const pool = _pools.get(drive.dev) || null;
  const loading = `<p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p>`;
  // open by itself for whoever chose so (Settings → For me): it reads what opening it by hand reads
  const open = myDrivePrefs().technical ? ' open' : '';
  return `<details class="dh-section dh-more dh-fold" id="dh-readings-details"${open}>
      <summary><span class="dh-fold-title">${escapeHtml(t('dhh.technical', 'Technical details'))}</span> <span class="dh-fold-sub">${escapeHtml(t('dhh.technical_sub', 'Every reading with its raw value, the drive’s own test log'))}</span></summary>
      ${summaryCardHtml(health, notes, pool)}
      ${detail ? `<div id="dh-cards">${cards}</div>` : loading}
      ${detail ? `<div id="dh-crit5">${crit5}</div>` : ''}
      <details class="dh-raw-wrap"><summary>${escapeHtml(t('dhp.raw_table', 'The numbers'))}</summary>${detail ? rawReadingsHtml(detail) : ''}</details>
      <h4 class="dh-values-title">${escapeHtml(t('dh.v_title', 'Every value'))}</h4>
      <div id="dh-values">${loading}</div>
      ${errorLogHtml(health && health.nvme_error_log)}
      ${isNvme(drive, detail) ? `<section class="dh-wear" id="dh-wear">${wearHtml(detail && detail.nvme_endurance)}</section>` : ''}
      ${ioSectionHtml()}
    </details>`;
}

/** The test-running line, or ''. */
function progressHtml(active) {
  if (!active) return '';
  const kind = /long|extended/i.test(String(active.test_type || active.type || ''))
    ? t('dh.running_long', 'A long test is running')
    : t('dh.running_short', 'A short test is running');
  const left =
    active.percent_remaining != null
      ? ` · ${escapeHtml(t('dh.left', '{p}% left', { p: active.percent_remaining }))}`
      : '';
  return `<div class="dh-progress">${escapeHtml(kind)}${left}</div>`;
}

/** A sleeping drive: since when its readings are, and "Read now" for whoever may wake it. */
function sleepNoteHtml(health, asleep) {
  if (!asleep) return '';
  const text = health.reading_ts
    ? t('dhh.asleep_from', 'Asleep · readings from {time}', { time: shortWhen(health.reading_ts) })
    : t('dh.asleep_never', 'This drive is asleep and has not been read yet; it was not woken.');
  const wake = may(RIGHTS.wake)
    ? ` <button type="button" class="dh-link" data-dh-wake>${escapeHtml(t('dh.read_now', 'Read now (wakes it)'))}</button>`
    : '';
  return `<div class="dh-asleep-chip">${ICONS.moon}<span>${escapeHtml(text)}</span>${wake}</div>`;
}

/**
 * The page's actions in its head: light up the bay, the "More" menu (report, print, the new-drive
 * check) and "Replace this drive" (drive-burn-in.js, drive-replace-guide.js),
 * each shown only where it applies: "Replace this drive" for a drive whose verdict says so, "Check
 * this new drive" for a drive that is not in use yet (mountDriveCheck says so), and each only once
 * its window.openDriveCheck / openDriveReplace is there (syncHooks) and for whoever may use it.
 */
function actionsHtml(drive, bays = _bays) {
  const bay = bays.get(drive.dev)?.label;
  const light = may(RIGHTS.locate)
    ? `<button type="button" class="dh-hbtn dh-light" data-dh-find title="${escapeHtml(t('dhh.light_hint', 'Uses the bay light; a sleeping drive is woken only if you say so'))}" data-i18n-title="dhh.light_hint">${ICONS.light}${escapeHtml(bay ? t('dhh.light_bay', 'Light up {bay}', { bay }) : t('dhh.light', 'Light up this drive'))}</button>`
    : '';
  return `<div class="dh-hooks" id="dh-hooks">
    ${light}
    <details class="dh-menu">
      <summary class="dh-hbtn dh-ibtn" aria-label="${escapeHtml(t('dhh.more', 'More'))}" data-i18n-aria-label="dhh.more" title="${escapeHtml(t('dhh.more', 'More'))}" data-i18n-title="dhh.more">${ICONS.more}</summary>
      <div class="dh-menu-list">
        <button type="button" class="dh-menu-item" data-dh-report="drive">${escapeHtml(t('dh.export', 'Save a report'))}</button>
        <button type="button" class="dh-menu-item" data-dh-print>${escapeHtml(t('dhp.print', 'Print or save as PDF'))}</button>
        <button type="button" class="dh-menu-item" data-dh-hook="check" hidden>${escapeHtml(t('dhp.hook_check', 'Check a new drive'))}</button>
      </div>
    </details>
    <button type="button" class="dh-pbtn" data-dh-hook="replace" hidden>${escapeHtml(t('dhp.hook_replace', 'Replace this drive'))}</button>
  </div>`;
}

/** Shows the hook buttons whose flow is loaded and that apply: `when` says which apply. */
export function syncHooks(root, when = { check: false, replace: false }) {
  const win = /** @type {any} */ (window);
  const fns = { check: win.openDriveCheck, replace: win.openDriveReplace };
  const allowed = may(RIGHTS.admin);
  root?.querySelectorAll('[data-dh-hook]').forEach((b) => {
    const kind = /** @type {HTMLElement} */ (b).dataset.dhHook || '';
    /** @type {HTMLElement} */ (b).hidden = !(allowed && when[kind] && typeof fns[kind] === 'function');
  });
}

/** Whether the replace guide applies: the verdict says the drive should go. */
const needsReplacing = (health) => ['soon', 'now'].includes(health && health.verdict);

/** "Checks": a quick and a full self-test for whoever may run one, the confirmation a sleeping drive
 *  needs before it is woken, the drive's tests so far and when the next automatic one runs. */
function testsSectionHtml(tests, detail, active, noTests = false) {
  const rows = mergeTests(tests && tests.history, detail && detail.self_test_log);
  // a virtual machine's disk runs no self-tests: no buttons that could only fail
  const hint = noTests
    ? t('dh.tests_none', "A virtual machine's disk has no self-tests of its own: there is nothing to run here.")
    : t('dhh.checks_sub', 'Files stay usable, a bit slower');
  const run =
    noTests || !may(RIGHTS.test)
      ? ''
      : `<button type="button" class="dh-hbtn" data-dh-test="short" title="${escapeHtml(t('dhh.checks_hint', 'A quick check takes about two minutes, a full one reads the whole drive and takes hours. Files stay usable, a bit slower.'))}" data-i18n-title="dhh.checks_hint"${active ? ' disabled' : ''}>${escapeHtml(t('dhh.quick_time', 'Quick check · 2 min'))}</button>
        <button type="button" class="dh-hbtn" data-dh-test="long"${active ? ' disabled' : ''}>${escapeHtml(t('dhh.full_time', 'Full check · hours'))}</button>`;
  return `<section class="dh-box dh-section" id="dh-checks" aria-labelledby="dh-checks-h">
      <div class="dh-box-head"><h4 id="dh-checks-h">${escapeHtml(t('dhh.checks', 'Checks'))}</h4><span class="dh-hint">${escapeHtml(hint)}</span>${run ? `<span class="dh-test-buttons">${run}</span>` : ''}</div>
      ${progressHtml(active)}
      ${run ? '<div class="dh-wake-confirm" id="dh-wake-confirm" role="alertdialog" aria-labelledby="dh-wake-t" hidden></div>' : ''}
      ${noTests ? '' : `<ul class="dh-tests" id="dh-tests">${testRowsHtml(rows)}</ul>${testsMoreHtml(rows)}`}
      ${noTests ? '' : `<p class="dh-schedule">${ICONS.moon}<span id="dh-schedule"></span>${may(RIGHTS.admin) ? ` <button type="button" class="dh-link" data-dh-nav="settings">${escapeHtml(t('dhh.st_change', 'Change in Settings'))}</button>` : ''}</p>`}
    </section>`;
}

/** The inline "This wakes the drive" before a check on a sleeping drive. */
export function wakeConfirmHtml(name, kind) {
  return `<p>${ICONS.moon}<strong id="dh-wake-t">${escapeHtml(t('dhh.wakes', 'This wakes the drive'))}</strong> ${escapeHtml(t('dhh.wakes_why', '{name} is asleep. It spins up (about 10 seconds) and stays awake until the check ends and its sleep timer runs out.', { name }))}</p>
    <div class="dh-test-buttons">
      <button type="button" class="btn-pill-toggle" data-dh-wake-no>${escapeHtml(t('dhh.not_now', 'Not now'))}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-dh-wake-go="${escapeHtml(kind)}">${escapeHtml(t('dhh.wake_check', 'Wake and check'))}</button>
    </div>`;
}

/** "in use 4 years" from the hours it has run, or '' under a year. */
function inUseWords(drive, detail) {
  const hours = Number(drive.power_on_hours ?? detail?.power_on_hours);
  if (!Number.isFinite(hours) || hours < 8766) return '';
  const y = Math.floor(hours / 8766);
  return t('dhh.in_use', 'in use {age}', { age: t('dh.a_years', '{y, plural, one {# year} other {# years}}', { y }) });
}

/** "in Tank, a mirror with Bay 1", or "in Media", or ''. */
function poolOfWords(drive) {
  const p = _pools.get(drive.dev);
  if (!p) return '';
  if (p.copies && p.others.length === 1) {
    const other = _drives.find((d) => d.dev === p.others[0]) || { dev: p.others[0] };
    return t('dhh.in_mirror', 'in {pool}, a mirror with {name}', { pool: p.name, name: driveName(other, _bays) });
  }
  return t('dhh.in_pool', 'in {pool}', { pool: p.name });
}

/** The head: Back to the drives, "Bay 2 · 8 TB hard drive", its model, age and pool, its actions. */
function headHtml(drive, detail) {
  const name = driveName(drive, _bays);
  const kind = kindWord(drive);
  const model = shownSerial(drive.model);
  const sub = [
    model !== name ? model : '',
    inUseWords(drive, detail),
    poolOfWords(drive) || roleWord(drive.role),
  ].filter(Boolean);
  return `<div class="dh-dhead">
      <button type="button" class="dh-back dh-hbtn dh-ibtn" data-dh-back aria-label="${escapeHtml(t('dhp.back', 'All drives'))}" data-i18n-aria-label="dhp.back" title="${escapeHtml(t('dhp.back', 'All drives'))}" data-i18n-title="dhp.back">${ICONS.back}<span class="dh-back-text">${escapeHtml(t('dhp.back', 'All drives'))}</span></button>
      <div class="dh-dhead-name">
        <h3 class="dh-title dh-ptitle" id="dh-detail-title" tabindex="-1">${escapeHtml([name, kind].filter(Boolean).join(' · '))}</h3>
        <div class="dh-sub">${escapeHtml(sub.join(' · '))}</div>
      </div>
      ${actionsHtml(drive)}
    </div>`;
}

/** The verdict card: the word, the reason and what to do, whether the files are safe, and when a
 *  sleeping drive was last read. */
function verdictHtml(drive, health, asleep) {
  const lead = leadFinding(health);
  const todo = lead
    ? findingText(lead, 'action')
    : health.verdict === 'unknown'
      ? t('dhp.todo_unknown', 'Wait for its first reading, or press "Read now".')
      : '';
  const safe = ['soon', 'now'].includes(health.verdict)
    ? safeWords({ ...drive, ...health }, { drives: _drives, bays: _bays, pools: _pools })
    : '';
  const v = look({ ...drive, ...health, asleep });
  const poolPill = poolTolerancePillHtml(_pools.get(drive.dev) || null);
  return `<section class="dh-verdict ${v.cls}" aria-label="${escapeHtml(t('dh.verdict', 'What we found'))}" data-i18n-aria-label="dh.verdict">
      ${pillHtml({ ...drive, ...health, asleep })}
      <div class="dh-verdict-text">
        <p class="dh-verdict-line"><strong class="dh-sentence">${escapeHtml(summaryText(health) || t('dhp.no_reading', 'No reading of this drive yet.'))}</strong>${todo ? ` <span class="dh-todo">${escapeHtml(todo)}</span>` : ''}</p>
        ${safe ? `<p class="dh-safe">${escapeHtml(safe)}</p>` : ''}
        ${poolPill ? `<div class="dh-hero-pool">${poolPill}</div>` : ''}
      </div>
      ${sleepNoteHtml(health, asleep)}
    </section>`;
}

function claimHtml(health, notes) {
  if (!['soon', 'now'].includes(health.verdict) || !underWarranty(notes)) return '';
  return `<div class="dh-note">${escapeHtml(t('dh.claim', 'It is still under warranty until {date}: the maker may replace it. Save a full report for the claim.', { date: warrantyDate(notes.warranty_until) }))} <button type="button" class="btn-pill-toggle is-small" data-dh-report="drive">${escapeHtml(t('dh.export', 'Save a report'))}</button> <button type="button" class="btn-pill-toggle is-small" data-dh-print>${escapeHtml(t('dhp.print', 'Print or save as PDF'))}</button></div>`;
}

/** "What we found": shown only when something was found (the summary says the rest). */
function findingsSectionHtml(health, serial) {
  const findings = (health.findings || []).filter((f) => f.severity !== 'ok' || f.kind === 'test');
  const info = (health.findings || []).filter((f) => f.severity === 'ok' && f.kind !== 'test');
  if (!findings.length && !info.length) return '';
  return `<section class="dh-section">
      <h4>${escapeHtml(t('dh.verdict', 'What we found'))}</h4>
      ${findings.length ? `<ul class="dh-findings">${findings.map((f) => findingHtml(f, Boolean(serial))).join('')}</ul>` : ''}
      ${info.length ? `<ul class="dh-findings is-info">${info.map((f) => findingHtml(f, Boolean(serial))).join('')}</ul>` : ''}
    </section>`;
}

/**
 * A drive's page: who it is with its actions; the verdict with the reason, what to do and whether
 * the files are safe; the signs that matter beside its temperature and its checks; the technical
 * details and "About this drive" folded; then what was found (with its acknowledge buttons) and
 * what changed.
 */
export function detailHtml(drive, detail, tests) {
  if (!drive) return `<p class="dh-empty">${escapeHtml(t('dh.pick', 'Choose a drive.'))}</p>`;
  const health = (detail && detail.drive_health) || drive;
  const asleep = detail ? detail.is_standby : drive.asleep;
  const active = (tests && tests.active_test) || drive.active_test;
  const serial = serialOf(drive, detail);
  const notes = _notes[serial] || null;
  const noTests = Boolean(health?.no_self_test || drive.no_self_test); // a virtual disk: nothing to run
  const loading = `<p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p>`;
  return `
    ${headHtml(drive, detail)}
    ${verdictHtml(drive, health, asleep)}
    <div class="dh-spare" id="dh-spare" hidden></div>
    ${claimHtml(health, notes)}
    <div class="dh-cols">
      <section class="dh-box dh-section" id="dh-signs">${loading}</section>
      <div class="dh-col">
        <section class="dh-box dh-section" id="dh-history" aria-labelledby="dh-history-h">
          <h4 id="dh-history-h">${escapeHtml(t('dh.r_temp', 'Temperature'))}</h4>
          <div class="dh-history-host">${loading}</div>
        </section>
        ${testsSectionHtml(tests, detail, active, noTests)}
      </div>
    </div>
    <div class="dh-folds">
      ${technicalHtml(drive, detail, health, notes)}
      <details class="dh-section dh-more dh-fold" id="dh-about-fold">
        <summary><span class="dh-fold-title">${escapeHtml(t('dh.about', 'About this drive'))}</span> <span class="dh-fold-sub">${escapeHtml(aboutSubWords(notes))}</span></summary>
        <div id="dh-about">${aboutSectionHtml((health && health.identity) || {}, null, serial)}</div>
      </details>
    </div>
    ${findingsSectionHtml(health, serial)}
    <section class="dh-section" id="dh-newcheck" hidden></section>
    ${timelineSectionHtml()}`;
}

/** "Bought: 2022-10-01 · Warranty: …" from the purchase notes, or what the fold holds. */
function aboutSubWords(notes) {
  if (!notes) return t('dhh.about_sub', 'Its make-up, purchase and warranty');
  return notesRows(notes)
    .map(([k, v]) => `${k}: ${v}`)
    .join(' · ');
}

// --- the status line read out to screen readers: the verdict and the test, only on a change ---

/** What the status region says for the chosen drive: its verdict and whether a test runs. */
export function statusText(drive, health, active) {
  if (!drive) return '';
  const name = shownSerial(drive.model) || drive.dev;
  const test = active
    ? /long|extended/i.test(String(active.test_type || active.type || ''))
      ? t('dh.running_long', 'A long test is running')
      : t('dh.running_short', 'A short test is running')
    : '';
  return [`${name}: ${labelText(health || drive)}`, test].filter(Boolean).join('. ');
}

let _said = { dev: '', text: '' };

/** Says `text` in the status region when the same drive's verdict or test changed (choosing
 *  another drive is not news: its page says it). */
function setStatus(dev, text) {
  const el = _win?.querySelector('#dh-status');
  if (el && _said.dev === dev && _said.text !== text) el.textContent = text;
  _said = { dev, text };
}

// --- the list, a drive's page, the phone views ---

function renderList() {
  if (!_win) return;
  const list = _win.querySelector('#dh-list');
  const overall = _win.querySelector('#dh-overall');
  if (overall) {
    overall.innerHTML = overallHtml({ drives: _drives });
    announceChange('drive-health', overall.textContent.trim()); // UX-28: only when it changes
  }
  // the phone's home under the drawn front: Needs a look, the other drives, what changed lately
  if (list)
    list.innerHTML = _loadFailed
      ? failedHtml(t('dh.load_failed', 'Could not read the drives.'), 'list')
      : String(looksHtml(_drives, _bayConfig, _bays, { pools: _pools, limits: _limits, notes: _notes })) +
        (_events && _drives.length ? String(changesHtml(_events, _bays, reasonText, 'dhl-changes-h')) : '');
  renderFresh();
  markNav();
}

/** "Checked 10 min ago" in the title bar (in the phone's bar under it), and how many sleep. */
function renderFresh() {
  const words = checkedWords(_checked);
  const phone = _win?.querySelector('#dh-phone-checked');
  if (phone) phone.textContent = [words, asleepWords(_drives)].filter(Boolean).join(' · ');
  const fresh = _win?.querySelector('#dh-fresh');
  if (fresh)
    fresh.innerHTML = [
      words ? `<span class="dh-fresh-checked">${escapeHtml(words)}</span>` : '',
      escapeHtml(asleepWords(_drives)),
    ]
      .filter(Boolean)
      .join(' · ');
}

/** Marks the side's Overview, Compare and Settings buttons by the view shown. */
function markNav() {
  _win?.querySelectorAll('[data-dh-nav]').forEach((b) => {
    if (/** @type {HTMLElement} */ (b).dataset.dhNav === _view) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  });
}

/** The error in place of a list or a page, with Try again. */
const failedHtml = (text, retry, tag = 'p') =>
  `<${tag} class="dh-empty dh-failed">${escapeHtml(text)} <button type="button" class="btn-pill-toggle is-small" data-dh-retry="${retry}">${escapeHtml(t('dhh.retry', 'Try again'))}</button></${tag}>`;

function applyDrivesSnapshot(data, notes, retired) {
  if (notes && notes.notes) _notes = notes.notes;
  if (retired && retired.drives) _retired = retired.drives;
  _loadFailed = false;
  _drives = (data && data.drives) || [];
  _limits = (data && data.limits) || _limits;
  _intervals = (data && data.intervals) || _intervals;
  _checked = lastChecked(data, _drives);
  if (_selected && !_drives.some((d) => d.dev === _selected)) _selected = null;
}

export async function loadDrives(refresh = false, opts = {}) {
  const seq = ++_drivesSeq;
  const keepCachedOnError = Boolean(opts?.keepCachedOnError);
  const prevSnap = _drives.length ? { drives: _drives, notes: _notes, retired: _retired, checked: _checked } : null;
  try {
    const [data, notes, retired] = await Promise.all([
      api.get(`/api/drives/health${refresh ? '?refresh=1' : ''}`),
      api.get('/api/drives/notes').catch(() => null),
      api.get('/api/drives/retired').catch(() => null),
    ]);
    if (seq !== _drivesSeq) return data;
    writeSwr('drives:health', { health: data, notes, retired });
    applyDrivesSnapshot(data, notes, retired);
    const nextSnap = { drives: _drives, notes: _notes, retired: _retired, checked: _checked };
    if (!prevSnap || !isSwrSame(prevSnap, nextSnap) || !_win?.querySelector('#dh-list [data-dh-dev]')) {
      renderRetired();
      renderList();
      if (_view === 'home') renderHome();
    }
    // Shown at once from the last readings; the fresh read already running updates the list.
    if (data && data.stale && !refresh) loadDrives(true);
    return data;
  } catch (e) {
    if (seq !== _drivesSeq) return null;
    const status = Number(/** @type {any} */ (e)?.status || 0);
    if (keepCachedOnError && _drives.length && status !== 401 && status !== 403) {
      return null;
    }
    if (status === 401 || status === 403) {
      _drives = [];
      _notes = {};
      _retired = [];
      _selected = null;
      _current = null;
      renderRetired();
    }
    _loadFailed = true;
    renderList();
    if (_view === 'home') renderHome();
    return null;
  }
}

/** The home page in the right-hand pane: the bays, the temperatures, what changed, the checks. */
function renderHome() {
  const pane = _win?.querySelector('#dh-detail');
  if (!pane || _view !== 'home') return;
  const hadFocus = pane.contains(document.activeElement);
  pane.dataset.view = 'home';
  if (_loadFailed) return void (pane.innerHTML = failedHtml(t('dh.load_failed', 'Could not read the drives.'), 'list'));
  pane.innerHTML = String(
    homeHtml({
      drives: _drives,
      config: _bayConfig,
      bays: _bays,
      pools: _pools,
      limits: _limits,
      notes: _notes,
      events: _events,
      eventText: reasonText,
      schedule: _schedule,
      damaged: _damaged,
      checked: _checked,
      canSettings: may(RIGHTS.admin) || may(RIGHTS.alerts),
      phone: onPhone(),
    })
  );
  renderRetired();
  if (hadFocus) /** @type {HTMLElement | null} */ (pane.querySelector('#dh-detail-title'))?.focus();
}

/** Opens the home page: drawn at once from what is known, then with what changed and the schedule. */
export async function showHome() {
  _view = 'home';
  clearInterval(_testTimer);
  renderList();
  renderHome();
  showDetailView(true);
  const drives = _drives;
  const [timelines, schedule, damaged] = await Promise.all([
    timelinesBySerial(drives),
    _schedule ? _schedule : api.get('/api/storage/smart/schedule', { ttlMs: 15000 }).catch(() => null),
    api.get('/api/storage/damaged-files/list', { ttlMs: 60000 }).catch(() => null), // what the pools' checks found (mkt-b)
  ]);
  _schedule = schedule || _schedule;
  _damaged = damaged;
  _events = drives.flatMap((d) => (timelines[d.serial] || []).map((e) => ({ ...e, name: driveName(d, _bays) })));
  renderHome();
  renderList();
}

const onPhone = () => typeof document !== 'undefined' && document.body.classList.contains('phone-shell');

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function isWindowVisible() {
  return Boolean(_win && !_win.hidden && !_win.classList.contains('window-minimized') && _win.style.display !== 'none');
}

function openPhoneMoreSheet() {
  const inDetail = Boolean(_win?.classList.contains('dh-show-detail') && _view === 'drive' && _selected);
  const items = [
    {
      label: t('dhh.refresh', 'Check awake drives'),
      iconHref: '/zi-sprite.svg#zi-refresh-cw',
      onClick: () => {
        void checkAwake();
      },
    },
  ];
  if (inDetail) {
    items.push(
      {
        label: t('dh.export', 'Save a report'),
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => openReport('drive'),
      },
      {
        label: t('dhp.print', 'Print or save as PDF'),
        iconHref: '/zi-sprite.svg#zi-printer',
        onClick: () => printCurrent(),
      }
    );
  } else {
    items.push(
      {
        label: t('dh.compare_open', 'Compare all drives'),
        iconHref: '/zi-sprite.svg#zi-files',
        onClick: () => showCompare(),
      },
      {
        label: t('dh.export', 'Save a report'),
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => openReport('all'),
      }
    );
  }
  if (may(RIGHTS.admin) || may(RIGHTS.alerts)) {
    items.push({
      label: t('dhh.settings', 'Settings'),
      iconHref: '/zi-sprite.svg#zi-sliders-horizontal',
      onClick: () => showSettings(),
    });
  }
  openMobileSheet({ title: t('dh.drives', 'Drives'), items });
}

function syncPhoneHeader() {
  if (!onPhone() || !isWindowVisible()) return;
  const shell = /** @type {any} */ (window).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  const inDetail = _win.classList.contains('dh-show-detail');
  let titleText = t('dh.drives', 'Drives');
  if (inDetail) {
    if (_view === 'drive' && _selected) {
      const drive = _drives.find((d) => d.dev === _selected) || { dev: _selected };
      titleText = driveName(drive, _bays) || titleText;
    } else if (_view === 'settings') {
      titleText = t('dhh.settings', 'Settings');
    } else if (_view === 'compare') {
      titleText = t('dh.compare_open', 'Compare all drives');
    }
  }
  shell.setHeader({
    pageId: 'drive-health-window',
    title: titleText,
    backLabel: inDetail ? t('dh.drives', 'Drives') : '',
    onBack: inDetail ? () => showDetailView(false) : null,
    actions: [
      {
        id: 'dh-refresh',
        iconHref: '/zi-sprite.svg#zi-refresh-cw',
        ariaLabel: t('dhh.refresh_hint', 'Reads the drives that are awake; a sleeping drive is left asleep'),
        onClick: () => {
          void checkAwake();
        },
      },
      {
        id: 'dh-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('dhh.more', 'More'),
        onClick: () => openPhoneMoreSheet(),
      },
    ],
  });
}

/** On a phone: the drive's page (true) or the list (false); a desktop shows both side by side. */
export function showDetailView(on) {
  if (!_win) return;
  _win.classList.toggle('dh-show-detail', Boolean(on));
  if (!onPhone()) return;
  syncPhoneHeader();
  if (on) /** @type {HTMLElement | null} */ (_win.querySelector('#dh-detail-title, #dh-detail .dh-title'))?.focus();
  else
    /** @type {HTMLElement[]} */ (Array.from(_win.querySelectorAll('[data-dh-dev]')))
      .find((b) => b.dataset.dhDev === _selected)
      ?.focus();
}

async function loadDetail(dev, wake = false, waitBays = null) {
  const pane = _win?.querySelector('#dh-detail');
  let drive = _drives.find((d) => d.dev === dev);
  if (!pane) return;
  pane.dataset.view = 'drive';
  pane.innerHTML = detailHtml(drive, null, null);
  try {
    const detailP = api.get(`/api/disk_detail?dev=${encodeURIComponent(dev)}${wake ? '&wake=true' : ''}`);
    const testsP = api.get(`/api/disk/smart_tests?dev=${encodeURIComponent(dev)}&limit=50`).catch(() => null);
    const [detail, tests] = await Promise.all([
      detailP,
      testsP,
      waitBays ? Promise.resolve(waitBays).catch(() => null) : Promise.resolve(),
    ]);
    if (_selected !== dev || _view !== 'drive') return; // another drive or view was chosen meanwhile
    drive = _drives.find((d) => d.dev === dev) || drive;
    _current = {
      drive: drive || { dev },
      detail,
      tests,
      history: null,
      life: null,
      identity: {},
      serial: serialOf(drive, detail),
      attrs: null,
      timeline: null,
    };
    const hadFocus = pane.contains(document.activeElement); // the phone moved focus to the title
    pane.innerHTML = detailHtml(drive || { dev }, detail, tests);
    if (hadFocus) /** @type {HTMLElement | null} */ (pane.querySelector('#dh-detail-title'))?.focus();
    const health = (detail && detail.drive_health) || drive || {};
    setStatus(dev, statusText(drive || { dev }, health, (tests && tests.active_test) || null));
    loadExtras(dev, (detail && detail.drive_health && detail.drive_health.identity) || {});
    // the check for a drive that is not in use yet (shown only for such a drive, or one with a result)
    const replace = needsReplacing(health);
    syncHooks(pane, { check: false, replace });
    import('./drive-check.js')
      .then((m) => m.mountDriveCheck(pane.querySelector('#dh-newcheck'), dev, { canRun: may(RIGHTS.test) }))
      .then((shown) => syncHooks(pane, { check: Boolean(shown), replace }))
      .catch(() => {});
    // "Copy to the spare now" for a failing drive with an empty one in the machine (ADR 0018)
    import('./drive-health-spare.js')
      .then((m) => m.mountSpare(pane.querySelector('#dh-spare'), dev, health))
      .catch(() => {});
    clearInterval(_testTimer);
    if (tests && tests.active_test) _testTimer = setInterval(() => refreshTests(dev), TEST_POLL_MS);
  } catch (e) {
    // Waking a sleeping drive is confirmed first; "Cancel" leaves it asleep and shows its last reading.
    if (wake && e?.error === 'cancelled') return loadDetail(dev);
    if (_selected !== dev || _view !== 'drive') return;
    pane.innerHTML =
      detailHtml(drive, null, null) + failedHtml(t('dh.detail_failed', 'Could not read this drive.'), 'detail');
  }
}

async function refreshTests(dev) {
  try {
    const tests = await api.get(`/api/disk/smart_tests?dev=${encodeURIComponent(dev)}&limit=50`);
    if (!tests || !tests.active_test) {
      clearInterval(_testTimer);
      await loadDrives(true);
      if (_selected === dev && _view === 'drive') loadDetail(dev);
    }
  } catch (e) {
    clearInterval(_testTimer);
  }
}

export function selectDrive(dev) {
  _selected = dev;
  _view = 'drive';
  renderList();
  const done = loadDetail(dev);
  showDetailView(true);
  return done;
}

/** Starts a quick or full check. A sleeping drive first shows "This wakes the drive" in place;
 *  "Wake and check" sends the server's confirmation with the request (no second question). */
async function runTest(kind, confirmed = false) {
  const dev = _selected;
  if (!dev) return;
  const drive = _drives.find((d) => d.dev === dev) || { dev };
  const asleep = _current?.drive?.dev === dev && _current.detail ? Boolean(_current.detail.is_standby) : drive.asleep;
  const box = /** @type {HTMLElement | null} */ (_win?.querySelector('#dh-wake-confirm'));
  if (asleep && !confirmed && box) {
    box.innerHTML = wakeConfirmHtml(driveName(drive, _bays), kind);
    box.hidden = false;
    /** @type {HTMLElement | null} */ (box.querySelector('[data-dh-wake-no]'))?.focus();
    return;
  }
  if (box) box.hidden = true;
  const name = driveName(drive, _bays);
  try {
    const body = { dev, test_type: kind };
    await (confirmed
      ? api.post('/api/disk/smart_test', body, { confirmed: true })
      : api.post('/api/disk/smart_test', body));
    showToast(
      kind === 'long'
        ? t('dh.long_started', 'Long test started on {dev}. You can close this window; it keeps running.', {
            dev: name,
          })
        : t('dh.short_started', 'Short test started on {dev}.', { dev: name }),
      'success'
    );
    loadDetail(dev);
  } catch (e) {
    if (e?.error === 'cancelled') return; // the person chose not to wake the sleeping drive
    showToast(t('dh.test_failed_start', 'Could not start the test: {error}', { error: e?.message || '' }), 'error');
  }
}

const REFRESH_ICON = String(ICONS.refresh);
const DISK_ICON =
  '<svg class="dh-title-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 15h4M16 15h1"/></svg>';

function windowHtml() {
  const label = (key, text) => escapeHtml(t(key, text));
  return `
    <div class="os-window-header">
      <div class="os-window-title" id="drive-health-title">${DISK_ICON}<span data-i18n="dh.title">${label('dh.title', 'Drive Health')}</span></div>
      <div class="os-window-controls">
        <button class="win-btn min-btn" id="drive-health-min" title="${label('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${label('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
        <button class="win-btn max-btn" id="drive-health-max" title="${label('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${label('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
        <button class="win-btn close-btn" id="drive-health-close" title="${label('window.close', 'Close')}" data-i18n-title="window.close" aria-label="${label('window.close', 'Close')}" data-i18n-aria-label="window.close"></button>
      </div>
    </div>
    <div class="dh-phonebar">
      <div class="dh-phonebar-text">
        <span class="dh-ptitle" role="heading" aria-level="2" data-i18n="dh.drives">${label('dh.drives', 'Drives')}</span>
        <span class="dh-checked" id="dh-phone-checked" aria-live="off"></span>
      </div>
      <button type="button" class="dh-hbtn dh-refresh" data-dh-act="refresh" title="${label('dhh.refresh_hint', 'Reads the drives that are awake; a sleeping drive is left asleep')}" data-i18n-title="dhh.refresh_hint">${REFRESH_ICON}<span class="dh-hbtn-text" data-i18n="dhh.refresh">${label('dhh.refresh', 'Check awake drives')}</span></button>
      ${may(RIGHTS.admin) || may(RIGHTS.alerts) ? `<button type="button" class="dh-hbtn" data-dh-nav="settings">${ICONS.sliders}<span class="dh-hbtn-text" data-i18n="dhh.settings">${label('dhh.settings', 'Settings')}</span></button>` : ''}
    </div>
    <p id="dh-status" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></p>
    ${DEFS}
    <div class="dh-body">
      <aside class="dh-side">
        <div id="dh-overall"></div>
        <p id="dh-fresh" class="dh-fresh"></p>
        <div id="dh-list" class="dh-list"></div>
        <nav class="dh-nav" aria-label="${label('dhh.more', 'More')}">
          <button type="button" class="dh-nav-btn" data-dh-nav="home">${label('dhh.overview', 'Overview')}</button>
          <button type="button" class="dh-nav-btn" data-dh-nav="compare" data-dh-compare>${label('dh.compare_open', 'Compare all drives')}</button>
          <button type="button" class="dh-nav-btn" data-dh-act="export">${label('dh.export', 'Save a report')}</button>
        </nav>
        <div id="dh-retired"></div>
      </aside>
      <section id="dh-detail" class="dh-detail" aria-labelledby="dh-detail-title"></section>
    </div>`;
}

/** The click on a drive card, a hook, the tests' "Show all" and the other buttons of the page. */
function onWindowClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const win = /** @type {any} */ (window);
  if (target.closest('.dh-menu-list button')) target.closest('details')?.removeAttribute('open');
  const card = /** @type {HTMLElement | null} */ (target.closest('[data-dh-dev]'));
  if (card) return void selectDrive(card.dataset.dhDev);
  const test = /** @type {HTMLElement | null} */ (target.closest('[data-dh-test]'));
  if (test) return void runTest(test.dataset.dhTest);
  const go = /** @type {HTMLElement | null} */ (target.closest('[data-dh-wake-go]'));
  if (go) return void runTest(go.dataset.dhWakeGo, true);
  if (target.closest('[data-dh-wake-no]')) return void hideWakeConfirm();
  if (target.closest('[data-dh-io]')) return void mountIo(_win?.querySelector('#dh-io'), _selected);
  const hook = /** @type {HTMLElement | null} */ (target.closest('[data-dh-hook]'));
  if (hook?.dataset.dhHook === 'replace') return void openGuide(_selected);
  if (hook) return void openCheck(_selected);
  if (target.closest('[data-dh-back]')) return void (onPhone() ? showDetailView(false) : showHome());
  const act = /** @type {HTMLElement | null} */ (target.closest('[data-dh-act]'))?.dataset.dhAct;
  if (act === 'refresh') return void checkAwake();
  if (act === 'export') return void openReport('all');
  if (target.closest('[data-dh-nav="home"]')) return void showHome();
  if (target.closest('[data-dh-nav="settings"]')) return void showSettings();
  const retry = /** @type {HTMLElement | null} */ (target.closest('[data-dh-retry]'));
  if (retry) return void (retry.dataset.dhRetry === 'detail' && _selected ? loadDetail(_selected) : loadDrives(true));
  if (target.closest('[data-dh-tests-all]')) return void showAllTests();
  const find = /** @type {HTMLElement | null} */ (target.closest('[data-dh-find]'));
  if (find) return void findDrive(_selected);
  if (target.closest('[data-dh-wake]')) return void loadDetail(_selected, true);
  if (target.closest('[data-dh-print]')) return void printCurrent();
  if (target.closest('[data-dh-report]')) return void openReport('drive');
  if (target.closest('[data-dh-notes]')) return void editNotes();
  if (target.closest('[data-dh-compare]')) return void showCompare();
  if (target.closest('[data-dh-damaged]')) return void import('./damaged-files.js').then((m) => m.openDamagedFiles());
  const ack = /** @type {HTMLElement | null} */ (target.closest('[data-dh-ack], [data-dh-unack]'));
  if (ack) return void ackFinding(ack.dataset.dhAck || ack.dataset.dhUnack || '', Boolean(ack.dataset.dhAck));
  const open = /** @type {HTMLElement | null} */ (target.closest('[data-dh-open]'));
  if (open?.dataset.dhOpen === 'fans') win.openDrawer?.('tab-fans');
  if (open?.dataset.dhOpen === 'bays') win.openManagementSection?.('mgmt-sec-storage');
  if (open?.dataset.dhOpen === 'wake-log') {
    void import('./monitor-app/monitor-app.js').then((m) => m.openMonitorApp({ tab: 'storage', wakeLog: true }));
  }
}

/** The replacement guide in this window, with the front of this Kiboto (the guide marks this drive and
 *  the pool's others) and the first free bay. */
function openGuide(dev) {
  return /** @type {any} */ (window).openDriveReplace?.(dev, {
    bays: (marks) => String(guideFrontHtml(_drives, _bayConfig, _bays, marks)),
    free: freeBay(_bayConfig),
  });
}

/** The full new-drive check in this window, with the drive's bay name, its kind and its readings. */
function openCheck(dev) {
  const byDevice = (x) => _drives.find((y) => y.dev === x);
  const d = byDevice(dev);
  return /** @type {any} */ (window).openDriveCheck?.(dev, {
    name: d ? driveName(d, _bays) : '',
    kind: d ? kindWord(d) : '',
    reading: () => byDevice(dev),
    limits: _limits,
    degrees,
  });
}

/** The window's green button: fill the desktop, or back to the size it had. */
function toggleMaximize() {
  if (!_win) return;
  try {
    if (_win.dataset.snapped === 'maximize') restoreWindowSnap(_win, DOCK_ID);
    else applyWindowSnap(_win, 'maximize', DOCK_ID);
  } catch (e) {
    /* the window manager is not there in tests */
  }
}

function ensureWindow() {
  if (_win) return _win;
  const el = document.createElement('div');
  el.id = 'drive-health-window';
  el.className = 'os-window drive-health-window';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-labelledby', 'drive-health-title');
  el.hidden = true;
  el.innerHTML = windowHtml();
  document.body.appendChild(el);
  _win = el;
  // The phone's own Back: from a drive's page back to the list first, then it closes the window
  /** @type {any} */ (el).pageBack = () => {
    if (!el.classList.contains('dh-show-detail')) return false;
    showDetailView(false);
    return true;
  };
  const on = (sel, fn) =>
    el.querySelector(sel)?.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      fn();
    });
  on('#drive-health-close', closeDriveHealth);
  on('#drive-health-min', () => {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('drive-health-window');
    window.DockManager?.minimize?.(DOCK_ID);
  });
  on('#drive-health-max', toggleMaximize);
  el.addEventListener('click', onWindowClick);
  try {
    makeDraggable(el, el.querySelector('.os-window-header'), DOCK_ID);
  } catch (e) {
    /* the window manager is not there in tests */
  }
  return el;
}

/** Opens Drive Health, on `dev` when given (otherwise the drive that needs attention most). */
export async function openDriveHealth(dev = null, view = '') {
  const win = ensureWindow();
  win.hidden = false;
  win.classList.remove('window-minimized');
  win.style.display = 'flex';
  try {
    window.DockManager?.register?.(DOCK_ID, win, '#i-disk', t('dh.title', 'Drive Health'));
    if (window.DockManager?.windows?.[DOCK_ID]) window.DockManager.windows[DOCK_ID].onClose = closeDriveHealth;
    bringToFront(win);
  } catch (e) {
    /* tests */
  }
  // a phone opens on the list, unless a drive was asked for (from the Storage page or a bay)
  win.classList.toggle('dh-show-detail', Boolean(dev));
  // Seed immediately from SWR cache without ever passing ?refresh=1 (sleeping drives stay asleep)
  const cachedBays = readSwr('drives:bays')?.data;
  if (cachedBays && (cachedBays.config || cachedBays.pools)) {
    _bayConfig = cachedBays.config || null;
    _bays = bayIndex(_bayConfig);
    _pools = poolIndex(cachedBays.pools || null);
  }
  const cachedHealth = readSwr('drives:health')?.data;
  const hasCachedHealth = Boolean(cachedHealth?.health?.drives);
  if (hasCachedHealth) {
    applyDrivesSnapshot(cachedHealth.health, cachedHealth.notes, cachedHealth.retired);
    renderRetired();
    renderList();
  }
  // the bay map and the pools (which drive holds a copy of which): records only, no drive is woken
  const bays = Promise.all([readBays(), api.get('/api/storage/pools', { ttlMs: 30000 }).catch(() => null)]).then(
    ([config, pools]) => {
      _bayConfig = config;
      _bays = bayIndex(config);
      _pools = poolIndex(pools);
      writeSwr('drives:bays', { config, pools });
    }
  );
  if (dev) {
    _selected = String(dev).replace(/^\/dev\//, '');
    _view = 'drive';
    // Fire bays+drives and drive detail in parallel to eliminate sequential open waterfall
    const baysAndDrives = Promise.all([bays, loadDrives(false, { keepCachedOnError: hasCachedHealth })]).then(() =>
      renderList()
    );
    await Promise.all([baysAndDrives, loadDetail(_selected, false, baysAndDrives)]);
  } else if (view === 'settings' && (may(RIGHTS.admin) || may(RIGHTS.alerts))) {
    _view = 'settings'; // from Settings > Notifications: the drive settings that moved here
    await Promise.all([bays, loadDrives(false, { keepCachedOnError: hasCachedHealth })]);
    await showSettings();
  } else if (peekPendingAppState(DOCK_ID)) {
    await bays;
    await applyPendingAppState(DOCK_ID);
  } else {
    _view = 'home';
    if (hasCachedHealth) renderHome();
    await Promise.all([bays, loadDrives(false, { keepCachedOnError: hasCachedHealth })]);
    await showHome();
    win.classList.remove('dh-show-detail'); // a phone shows the list first
  }
  syncPhoneHeader();
  clearInterval(_listTimer);
  _listTimer = setInterval(() => {
    if (shouldPoll(_win, document)) loadDrives();
  }, LIST_POLL_MS);
}

/** Closes "This wakes the drive" without waking it, focus back on the check buttons. */
function hideWakeConfirm() {
  const box = /** @type {HTMLElement | null} */ (_win?.querySelector('#dh-wake-confirm'));
  if (box) box.hidden = true;
  /** @type {HTMLElement | null} */ (_win?.querySelector('#dh-checks [data-dh-test]'))?.focus();
}

/** "Check awake drives": reads every awake drive again (refresh=1 probes first, never wakes one),
 *  says so on the button while it runs, then shows the new readings. */
export async function checkAwake() {
  // the title bar's button, and the phone's in the bar under it
  const btns = /** @type {HTMLButtonElement[]} */ (Array.from(_win?.querySelectorAll('.dh-refresh') || []));
  const say = (busy) =>
    btns.forEach((btn) => {
      btn.disabled = busy;
      if (busy) btn.setAttribute('aria-busy', 'true');
      else btn.removeAttribute('aria-busy');
      const text = btn.querySelector('.dh-hbtn-text');
      if (text) text.textContent = busy ? t('dhh.checking', 'Checking…') : t('dhh.refresh', 'Check awake drives');
    });
  say(true);
  try {
    await loadDrives(true);
    if (_view === 'drive' && _selected) await loadDetail(_selected);
  } finally {
    say(false);
  }
}

/** "Find this drive" from Drive Health: the same light and the same words as on the Storage page. */
export async function findDrive(dev) {
  if (!dev) return;
  const { triggerLocateDisk } = await import('./chassis-visualizer.js');
  await triggerLocateDisk(dev);
}

/** The list is read again only while someone can see it: not in a closed window, and not in a
 *  browser tab that is in the background. The answer comes from stored readings (SET-09). */
export function shouldPoll(win, doc) {
  return !!win && !win.hidden && win.style.display !== 'none' && !doc.hidden;
}

export function closeDriveHealth() {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('drive-health-window');
  if (_win) {
    _win.hidden = true;
    _win.style.setProperty('display', 'none', 'important');
  }
  clearInterval(_listTimer);
  clearInterval(_testTimer);
  try {
    window.DockManager?.unregister?.(DOCK_ID);
  } catch (e) {
    /* optional */
  }
}

// --- a drive's make-up and outlook, its history, the schedule, the report ---

/** What kind of drive it is, in words. */
export function kindText(id) {
  if (id.protocol === 'nvme') return t('dh.kind_nvme', 'NVMe SSD');
  if (id.protocol === 'scsi' && id.rotation_rpm > 0)
    return t('dh.kind_sas', 'SAS hard drive, {rpm} rpm', { rpm: id.rotation_rpm });
  if (id.rotation_rpm === 0) return t('dh.kind_ssd', 'SATA SSD');
  if (id.rotation_rpm > 0) return t('dh.kind_hdd', 'Hard drive, {rpm} rpm', { rpm: id.rotation_rpm });
  return '';
}

/** "About this drive": make-up from the live reading, age and wear from the stored history. */
export function aboutHtml(id, life, notes = null) {
  const rows = [
    [t('dh.a_kind', 'Type'), kindText(id || {})],
    [t('dh.a_size', 'Size'), id && id.capacity_bytes ? formatBytes(id.capacity_bytes, { si: true }) : ''],
    [t('dh.a_link', 'Connection'), id && id.link],
    [t('dh.a_form', 'Form factor'), id && id.form_factor],
    [t('dh.a_firmware', 'Firmware'), id && id.firmware],
    [t('dh.a_cycles', 'Times switched on'), id && id.power_cycles != null ? String(id.power_cycles) : ''],
    [
      t('dh.a_written', 'Written over its life'),
      id && id.written_bytes ? formatBytes(id.written_bytes, { si: true }) : '',
    ],
    [
      t('dh.a_age', 'Powered on'),
      life && life.age_years != null
        ? t('dh.a_years', '{y, plural, one {# year} other {# years}}', { y: life.age_years })
        : '',
    ],
  ].filter(([, v]) => v);
  rows.push(...notesRows(notes));
  const lines = [];
  if (life && life.wear_pct != null) {
    lines.push(
      life.years_left != null
        ? t(
            'dh.wear_rate',
            '{p}% of its rated writes used; at the pace of the last weeks, about {y, plural, one {# year} other {# years}} left.',
            { p: life.wear_pct, y: life.years_left }
          )
        : t('dh.wear_flat', '{p}% of its rated writes used; too little change yet to say how long it lasts.', {
            p: life.wear_pct,
          })
    );
  }
  if (life && life.age_years >= 5 && id && id.rotation_rpm > 0) {
    lines.push(
      t(
        'dh.old_hdd',
        'Older than the five years most hard drives are built for. It may run for years, but keep its backup current.'
      )
    );
  }
  if (!rows.length && !lines.length)
    return `<p class="dh-hint">${escapeHtml(t('dh.about_later', 'Shown after the drive has been read while awake.'))}</p>`;
  const table = rows
    .map(([k, v]) => `<tr><th scope="row">${escapeHtml(k)}</th><td>${escapeHtml(String(v))}</td></tr>`)
    .join('');
  return `<table class="dh-readings">${table}</table>${lines.map((n) => `<p class="dh-life">${escapeHtml(n)}</p>`).join('')}`;
}

export function aboutSectionHtml(id, life, serial = '') {
  const notes = serial ? _notes[serial] || null : null;
  const edit =
    serial && may(RIGHTS.notes)
      ? `<button type="button" class="btn-pill-toggle is-small dh-notes-edit" data-dh-notes>${escapeHtml(notes ? t('dh.n_edit', 'Edit purchase and warranty') : t('dh.n_add', 'Add purchase and warranty'))}</button>`
      : '';
  return `${aboutHtml(id, life, notes)}${edit}`;
}

/** The report dialog, with what is on screen now. */
function openReport(preset) {
  if (!_win) return;
  openReportDialog(
    _win,
    () => ({
      drives: _drives,
      notes: _notes,
      current: _current && _current.drive?.dev === _selected ? { ..._current, counterName } : null,
      print: printCurrent,
    }),
    preset
  );
}

/** The chosen drive's report as a page to print or keep as a PDF. */
async function printCurrent() {
  if (!_current || _current.drive?.dev !== _selected) return;
  const { printReport } = await import('./drive-health-print.js');
  // every reading in words needs the stored values: read them when "All readings" was not opened
  if (!_current.attrs && _current.serial) {
    const data = await api
      .get(`/api/drives/attributes?serial=${encodeURIComponent(_current.serial)}&days=30`)
      .catch(() => null);
    if (_current) _current.attrs = (data && data.attributes) || null;
  }
  if (!_current) return;
  const { drive, detail } = _current;
  const health = (detail && detail.drive_health) || drive;
  printReport({
    ..._current,
    notes: _notes[_current.serial] || null,
    cards: cardsFor(drive, detail, health, _current.attrs),
    counterName,
  });
}

/** Acknowledges a finding of the chosen drive (on) or takes that back, then shows the new verdict. */
export async function ackFinding(code, on) {
  const serial = _current?.serial;
  const health = _current?.detail?.drive_health || _current?.drive || {};
  const f = (health.findings || []).find((x) => x.code === code);
  if (!serial || !f) return;
  try {
    if (on)
      await api.post('/api/drives/acks', {
        serial,
        code,
        params: f.params || {},
        severity: f.severity,
        title: f.title || '',
      });
    else await api.post('/api/drives/acks/forget', { serial, code });
    await loadDrives();
    if (_selected) await loadDetail(_selected);
  } catch (e) {
    showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
  }
}

/** Every drive's stored timeline (30 days), by serial, for the compare table's trend: read from
 *  what Kiboto keeps, never from the drives. */
async function timelinesBySerial(drives) {
  const out = {};
  await Promise.all(
    drives
      .filter((d) => d.serial)
      .map((d) =>
        api
          .get(`/api/drives/${encodeURIComponent(d.serial)}/timeline?days=30`)
          .then((r) => {
            if (r && Array.isArray(r.events)) out[d.serial] = r.events;
          })
          .catch(() => {})
      )
  );
  return out;
}

/** Every drive's stored values (latest day), by serial, for the compare table's wear and errors. */
async function attrsBySerial(drives) {
  const out = {};
  await Promise.all(
    drives
      .filter((d) => d.serial)
      .map((d) =>
        api
          .get(`/api/drives/attributes?serial=${encodeURIComponent(d.serial)}&days=1`)
          .then((r) => {
            if (r && r.attributes) out[d.serial] = r.attributes;
          })
          .catch(() => {})
      )
  );
  return out;
}

/** Every drive side by side in the right-hand pane (board DrivesCompare): the drawn front of the NAS on top,
 *  then the stand-outs and the table, from stored readings only; a row, a card or a sled opens that drive. */
export async function showCompare() {
  const pane = _win?.querySelector('#dh-detail');
  if (!pane) return;
  _view = 'compare';
  pane.dataset.view = 'compare';
  clearInterval(_testTimer);
  renderList();
  const drives = _drives;
  const pick = (dev) => selectDrive(dev);
  const ctx = () => ({
    bays: _bays,
    pools: _pools,
    limits: _limits,
    front: baysHtml(drives, _bayConfig, _bays, {
      phone: onPhone(),
      pools: _pools,
      limits: _limits,
      notes: _notes,
      canSet: may(RIGHTS.admin),
    }),
  });
  pane.replaceChildren(compareTable(drives, _notes, pick, 'score', false, ctx()));
  showDetailView(true);
  const [attrs, timelines] = await Promise.all([attrsBySerial(drives), timelinesBySerial(drives)]);
  if (_view !== 'compare' || !pane.querySelector('.dh-compare')) return; // a drive was opened meanwhile
  const hadFocus = pane.contains(document.activeElement);
  pane.replaceChildren(compareTable(drives, _notes, pick, 'score', false, { ...ctx(), attrs, timelines }));
  if (hadFocus) /** @type {HTMLElement | null} */ (pane.querySelector('#dh-detail-title'))?.focus();
}

/** The purchase and warranty form in place of "About this drive". */
function editNotes() {
  const about = _win?.querySelector('#dh-about');
  const serial = _current?.serial;
  if (!about || !serial) return;
  notesForm(about, serial, _notes[serial] || null, (saved) => {
    if (saved) _notes[serial] = saved;
    else delete _notes[serial];
    about.innerHTML = aboutSectionHtml(_current?.identity || {}, _current?.life || null, serial);
    if (_selected) loadDetail(_selected); // the warranty note under the verdict
  });
}

/** Every self-test of the chosen drive instead of the newest ones. */
function showAllTests() {
  const list = _win?.querySelector('#dh-tests');
  if (!list || !_current) return;
  const rows = mergeTests(_current.tests && _current.tests.history, _current.detail && _current.detail.self_test_log);
  list.innerHTML = testRowsHtml(rows, true);
  _win?.querySelector('[data-dh-tests-all]')?.remove();
}

let _schedule = null;
let _damaged = null; // GET /api/storage/damaged-files/list: the files the pools' last checks found damaged

async function loadSchedule(pane) {
  // the address was /api/smart/schedule, which no route answers: the line always said "off"
  if (!_schedule) _schedule = await api.get('/api/storage/smart/schedule', { ttlMs: 15000 }).catch(() => null);
  const sched = pane.querySelector('#dh-schedule');
  if (sched)
    sched.textContent = _schedule
      ? nextCheckWords(_schedule, driveName(_current?.drive || { dev: _selected }, _bays))
      : t('dh.sched_unknown', 'The schedule of the automatic tests could not be read.');
}

/** "Next full check: 15 Dec, 03:00. Skipped if Bay 2 is asleep then.", else the schedule in words. */
export function nextCheckWords(sched, name, now = Date.now() / 1000) {
  const full = nextRun(sched.extended_test_when, now);
  const quick = nextRun(sched.short_test_when, now);
  const at = (ts) => `${formatDate(ts, { weekday: 'short', day: 'numeric', month: 'short' })}, ${formatTime(ts)}`;
  if (quick && (!full || quick < full))
    return t('dhh.next_quick', 'Next quick check: {when}. Skipped if {name} is asleep then.', {
      when: at(quick),
      name,
    });
  if (full)
    return t('dhh.next_full', 'Next full check: {when}. Skipped if {name} is asleep then.', { when: at(full), name });
  return scheduleText(sched);
}

/** Drive Health's own Settings in the right-hand pane (drive-health-settings.js): for the household. */
export async function showSettings() {
  const pane = _win?.querySelector('#dh-detail');
  if (!pane) return;
  _view = 'settings';
  pane.dataset.view = 'settings';
  clearInterval(_testTimer);
  renderList();
  showDetailView(true);
  const wait = document.createElement('p');
  wait.className = 'dh-hint';
  wait.textContent = t('dh.loading', 'Loading…');
  pane.replaceChildren(wait);
  if (!_schedule) _schedule = await api.get('/api/storage/smart/schedule', { ttlMs: 15000 }).catch(() => null);
  const m = await import('./drive-health-settings.js');
  if (_view !== 'settings') return; // another view was chosen meanwhile
  await m.mountSettings(pane, {
    intervals: _intervals,
    limits: _limits,
    schedule: _schedule,
    canAdmin: may(RIGHTS.admin),
    canConfig: may(RIGHTS.alerts),
    rejudge,
    onLimits: () => loadDrives(true),
    onSchedule: (saved) => (_schedule = saved || _schedule),
    onUnit: () => renderList(), // the list's temperatures in the new unit
  });
  /** @type {HTMLElement | null} */ (pane.querySelector('#dh-detail-title'))?.focus();
}

/** After the strictness changed: the list and the chosen drive's page with the new verdicts. */
export async function rejudge() {
  const dev = _selected;
  await loadDrives(true);
  if (dev && _selected === dev && _view === 'drive') loadDetail(dev);
}

/** Runs `fn` the first time the <details> `el` is opened (at once when it is open already). */
function onFirstOpen(el, fn) {
  if (!el) return;
  if (el.open) return void fn();
  el.addEventListener('toggle', () => {
    if (el.open && !el.dataset.loaded) {
      el.dataset.loaded = '1';
      fn();
    }
  });
}

async function loadExtras(dev, id) {
  const pane = _win?.querySelector('#dh-detail');
  if (!pane) return;
  const isCurrent = () => _selected === dev && _view === 'drive' && pane.isConnected;
  // by serial (it follows the drive to another bay), else by device name
  mountTimeline(pane.querySelector('#dh-timeline'), _current?.serial || dev, isCurrent).then((events) => {
    if (_current && isCurrent()) _current.timeline = events;
  });
  // the stored values, read once: the signs that matter, the history's wear and "Every value"
  const serial = _current?.serial || '';
  const attrsRead = serial
    ? api
        .get(`/api/drives/attributes?serial=${encodeURIComponent(serial)}&days=30`)
        .then((d) => (d && d.attributes) || null)
        .catch(() => null)
    : Promise.resolve(null);
  attrsRead.then((attrs) => {
    if (!isCurrent()) return;
    if (_current && attrs) _current.attrs = attrs;
    renderSigns(attrs);
  });
  try {
    await loadSchedule(pane);
    // The history is read right away: "About this drive" (age, wear, years left), the warranty
    // report and the temperature chart need it.
    const historyRead = api.get(`/api/drives/history?dev=${encodeURIComponent(dev)}&days=30`);
    historyRead
      .then((data) => {
        if (!isCurrent()) return;
        const about = pane.querySelector('#dh-about');
        if (_current && _current.drive?.dev === dev)
          Object.assign(_current, { history: data.history, life: data.life, identity: id });
        if (about) about.innerHTML = aboutSectionHtml(id, data.life, _current?.serial || '');
      })
      .catch(() => {});
    const drive = _current?.drive || { dev };
    const health = _current?.detail?.drive_health || drive;
    mountHistory(pane.querySelector('#dh-history .dh-history-host'), {
      dev,
      serial,
      limits: tempLimits(health, _notes[serial], isNvme(drive, _current?.detail)),
      first: historyRead,
      firstAttrs: attrsRead,
      isCurrent,
    });
    onFirstOpen(pane.querySelector('#dh-readings-details'), () => {
      loadValues(dev, attrsRead);
      mountIo(pane.querySelector('#dh-io'), dev);
      const wear = pane.querySelector('#dh-wear');
      if (wear) mountWear(wear, dev, serial, _current?.detail?.nvme_endurance || null);
    });
  } catch (e) {
    const body = pane.querySelector('#dh-history .dh-history-host');
    if (body) body.textContent = t('dh.history_failed', 'Could not load the history.');
  }
}

/** "The signs that matter" from the stored values (or, before any, the last reading's metrics). */
function renderSigns(attrs) {
  const host = _win?.querySelector('#dh-signs');
  if (!host || !_current) return;
  const { drive, detail } = _current;
  const values = latestValues(attrs || {}, (detail && detail.metrics) || {}, null);
  host.innerHTML = String(signsHtml(signRows(values, attrs, isNvme(drive, detail))));
}

/** "Every value" of the chosen drive and its reading cards, from the stored values (read once). */
async function loadValues(dev, attrsRead = null) {
  const host = _win?.querySelector('#dh-values');
  const serial = _current?.serial;
  if (!host) return;
  if (!serial) return void host.replaceChildren(valuesTable({}));
  try {
    const attrs =
      (attrsRead && (await attrsRead)) ||
      ((await api.get(`/api/drives/attributes?serial=${encodeURIComponent(serial)}&days=30`)) || {}).attributes ||
      {};
    if (_selected !== dev) return;
    host.replaceChildren(valuesTable(attrs));
    if (_current) _current.attrs = attrs;
    const cards = _win?.querySelector('#dh-cards');
    if (cards && _current) {
      const health = _current.detail?.drive_health || _current.drive;
      cards.innerHTML = readingCardsHtml(cardsFor(_current.drive, _current.detail, health, attrs));
    }
    const crit5El = _win?.querySelector('#dh-crit5');
    if (crit5El && _current) {
      const vals = latestValues(
        attrs,
        (_current.detail && _current.detail.metrics) || {},
        _current.detail?.temp ?? null
      );
      crit5El.innerHTML = critical5StripHtml(vals, isNvme(_current.drive, _current.detail));
    }
  } catch (e) {
    host.textContent = t('dh.history_failed', 'Could not load the history.');
  }
}

/** The "Taken out" list under the drives. */
function renderRetired() {
  _win
    ?.querySelectorAll('#dh-retired, #dh-home-retired')
    .forEach((host) => host.replaceChildren(takenOutBox(_retired, _notes, forgetRetired)));
}

/** Drops the record of a drive that was taken out. */
export async function forgetRetired(serial) {
  try {
    await api.post('/api/drives/retired/forget', { serial });
    _retired = _retired.filter((d) => d.serial !== serial);
    renderRetired();
  } catch (e) {
    showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
  }
}

export const _test = {
  /** @param {any} cur */
  setCurrent(cur) {
    _current = cur;
  },
  reset() {
    _win?.remove();
    _win = null;
    _drives = [];
    _selected = null;
    _schedule = null;
    _notes = {};
    _retired = [];
    _current = null;
    _view = 'home';
    _bayConfig = null;
    _bays = new Map();
    _pools = new Map();
    _limits = null;
    _checked = null;
    _intervals = null;
    _loadFailed = false;
    _events = null;
    _said = { dev: '', text: '' };
    clearInterval(_listTimer);
    clearInterval(_testTimer);
  },
};
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    view: String(_view || 'home'),
    dev: _selected ? String(_selected) : '',
  }),
  restoreState: async (snap) => {
    if (!snap || typeof snap !== 'object') return;
    const view = typeof snap.view === 'string' ? snap.view : 'home';
    const dev = typeof snap.dev === 'string' ? snap.dev : '';
    if (!_win) return;
    if (view === 'drive' && dev) {
      _selected = dev.replace(/^\/dev\//, '');
      _view = 'drive';
      await loadDrives(false);
      await loadDetail(_selected, false);
    } else if (view === 'settings') {
      _view = 'settings';
      await loadDrives(false);
      await showSettings();
    } else {
      _view = 'home';
      await loadDrives(false);
      await showHome();
    }
  },
});
