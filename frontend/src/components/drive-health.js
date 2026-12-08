import '../styles/drive-health-lazy.css';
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
import { escapeHtml } from '../utils.js';
import { formatBytes, formatDateTime } from '../format.js';
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';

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

const NO_SERIAL = /^(unknown|n\/a\b)/i;
/** A serial number, model or reading worth showing: the hardware layer writes "Unknown" (or
 * "Unknown (Standby)") when it could not read one, and "N/A" for a drive that has none (a virtio
 * disk, a USB stick). */
export const shownSerial = (serial) => (serial && !NO_SERIAL.test(String(serial)) ? serial : '');
import { bringToFront, makeDraggable } from './dock.js';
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
} from './drive-health-report.js';
import { summaryCardHtml } from './drive-health-summary.js';
import { mountTimeline, timelineSectionHtml } from './drive-health-timeline.js';
import { mergeTests, testRowsHtml, testsMoreHtml, scheduleText } from './drive-health-tests.js';
import { latestValues, readingCards, readingCardsHtml } from './drive-health-readings.js';
import { counterName, historyBody, mountHistory, tempLimits } from './drive-health-history.js';
import { errorLogHtml } from './drive-health-errlog.js';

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

const VERDICT_CLASS = { ok: 'is-ok', watch: 'is-watch', soon: 'is-soon', now: 'is-now', unknown: 'is-unknown' };
const verdictClass = (v) => VERDICT_CLASS[v] || 'is-unknown';

function when(ts) {
  return ts ? formatDateTime(ts * 1000, undefined, '') : '';
}

export function driveCardHtml(d, selected) {
  const name = shownSerial(d.model) || d.dev; // a model the hardware could not read says "Unknown": show the device
  const bits = [d.dev, roleWord(d.role), d.temp != null ? `${Math.round(d.temp)} °C` : ''].filter(Boolean).join(' · ');
  const asleep = d.asleep ? `<span class="dh-asleep">${escapeHtml(t('dh.asleep', 'Asleep'))}</span>` : '';
  const testing = d.active_test ? `<span class="dh-asleep">${escapeHtml(t('dh.testing', 'Testing'))}</span>` : '';
  const score =
    d.score != null
      ? `<span class="dh-card-score" title="${escapeHtml(t('dhp.score_title', 'Health score out of 100'))}" data-i18n-title="dhp.score_title">${escapeHtml(String(Math.round(d.score)))}</span>`
      : '';
  return `<li><button type="button" class="dh-card ${verdictClass(d.verdict)}${selected ? ' is-selected' : ''}" data-dh-dev="${escapeHtml(d.dev)}"${selected ? ' aria-current="true"' : ''}>
    <span class="dh-dot" aria-hidden="true"></span>
    <span class="dh-card-main">
      <span class="dh-card-name">${escapeHtml(name)}</span>
      <span class="dh-card-meta">${escapeHtml(bits)}${asleep}${testing}</span>
      <span class="dh-card-summary">${escapeHtml(summaryText(d))}</span>
    </span>
    <span class="dh-card-side"><span class="dh-pill">${escapeHtml(labelText(d))}</span>${score}</span>
  </button></li>`;
}

export function overallHtml(data) {
  const c = (data && data.counts) || {};
  const bad = (c.now || 0) + (c.soon || 0);
  const watch = c.watch || 0;
  const total = ((data && data.drives) || []).length;
  if (!total) return `<p class="dh-overall">${escapeHtml(t('dh.no_drives', 'No drives found.'))}</p>`;
  if (bad) {
    return `<p class="dh-overall is-soon">${escapeHtml(t('dh.overall_bad', '{n, plural, one {# drive needs action} other {# drives need action}}', { n: bad }))}</p>`;
  }
  if (watch) {
    return `<p class="dh-overall is-watch">${escapeHtml(t('dh.overall_watch', 'All drives work; {n, plural, one {# is worth watching} other {# are worth watching}}.', { n: watch }))}</p>`;
  }
  return `<p class="dh-overall is-ok">${escapeHtml(t('dh.overall_ok', 'All {n} drives are healthy.', { n: total }))}</p>`;
}

// What a finding's button does, by the kind of advice it gives
function findingButton(f) {
  if (
    ['unreadable_sectors', 'reallocated_growing', 'reallocated_stable', 'reallocated_many', 'no_recent_test'].includes(
      f.code
    )
  ) {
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
  if (f.acknowledged) {
    return `<div class="dh-ack">${escapeHtml(t('dh.acked', 'You acknowledged this on {date}; it counts again if it changes.', { date: when(f.acknowledged.at) }))} <button type="button" class="btn-pill-toggle is-small" data-dh-unack="${escapeHtml(f.code)}">${escapeHtml(t('dh.unack', 'Count it again'))}</button></div>`;
  }
  if (!canAck || !['watch', 'soon'].includes(f.severity)) return '';
  return ` <button type="button" class="btn-pill-toggle is-small" data-dh-ack="${escapeHtml(f.code)}" title="${escapeHtml(t('dh.ack_hint', 'Stop counting this until it changes: the drive reads Healthy and no alert is sent for it'))}" data-i18n-title="dh.ack_hint">${escapeHtml(t('dh.ack', 'I know about this'))}</button>`;
}

export function findingHtml(f, canAck = false) {
  return `<li class="dh-finding ${verdictClass(f.severity)}${f.acknowledged ? ' is-acked' : ''}">
    <div class="dh-finding-title">${escapeHtml(findingText(f, 'title'))}</div>
    <div class="dh-finding-detail">${escapeHtml(findingText(f, 'detail'))}</div>
    <div class="dh-finding-action"><strong>${escapeHtml(t('dh.what_to_do', 'What to do:'))}</strong> ${escapeHtml(findingText(f, 'action'))} ${findingButton(f)}${f.acknowledged ? '' : ackHtml(f, canAck)}</div>${f.acknowledged ? ackHtml(f, canAck) : ''}
  </li>`;
}

/** The raw readings table (model, serial, the counters), kept under the cards. */
function rawReadingsHtml(detail) {
  const m = (detail && detail.metrics) || {};
  const rows = [
    [t('dh.r_model', 'Model'), shownSerial(detail?.model)],
    [t('dh.r_serial', 'Serial number'), shownSerial(detail?.serial)],
    [t('dh.r_hours', 'Hours powered on'), shownSerial(detail?.power_on_hours)],
    [t('dh.r_temp', 'Temperature'), detail?.temp != null ? `${detail.temp} °C` : null],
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
  return `<table class="dh-readings">${table}</table>${detail?.raw ? `<pre class="dh-raw" data-no-icons>${escapeHtml(detail.raw)}</pre>` : ''}`;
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

function readingsHtml(drive, detail, health) {
  const cards = readingCardsHtml(cardsFor(drive, detail, health, null));
  return `<div id="dh-cards">${cards}</div>
    <details class="dh-raw-wrap"><summary>${escapeHtml(t('dhp.raw_table', 'The numbers'))}</summary>${rawReadingsHtml(detail)}</details>`;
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

function sleepNoteHtml(health, asleep) {
  if (!asleep) return '';
  const text = health.reading_ts
    ? t('dh.asleep_note', 'This drive is asleep. What you see is from its last reading ({when}); it was not woken.', {
        when: when(health.reading_ts),
      })
    : t('dh.asleep_never', 'This drive is asleep and has not been read yet; it was not woken.');
  return `<div class="dh-note">${escapeHtml(text)} <button type="button" class="btn-pill-toggle is-small" data-dh-wake>${escapeHtml(t('dh.read_now', 'Read now (wakes it)'))}</button></div>`;
}

/**
 * The slot for the new-drive check and the replace flow (drive-check.js, drive-replace.js): each
 * button shows once its window.openDriveCheck / window.openDriveReplace is there (syncHooks).
 */
const hooksHtml = () =>
  `<div class="dh-hooks" id="dh-hooks">
    <button type="button" class="btn-pill-toggle is-small" data-dh-hook="check" hidden>${escapeHtml(t('dhp.hook_check', 'Check a new drive'))}</button>
    <button type="button" class="btn-pill-toggle is-small" data-dh-hook="replace" hidden>${escapeHtml(t('dhp.hook_replace', 'Replace this drive'))}</button>
  </div>`;

/** Shows the hook buttons whose flow is loaded. */
export function syncHooks(root) {
  const win = /** @type {any} */ (window);
  const fns = { check: win.openDriveCheck, replace: win.openDriveReplace };
  root?.querySelectorAll('[data-dh-hook]').forEach((b) => {
    /** @type {HTMLElement} */ (b).hidden =
      typeof fns[/** @type {HTMLElement} */ (b).dataset.dhHook || ''] !== 'function';
  });
}

function testsSectionHtml(tests, detail, active, noTests = false) {
  const rows = mergeTests(tests && tests.history, detail && detail.self_test_log);
  // a virtual machine's disk runs no self-tests: no buttons that could only fail
  const hint = noTests
    ? t('dh.tests_none', "A virtual machine's disk has no self-tests of its own: there is nothing to run here.")
    : t(
        'dh.tests_hint',
        'A short test takes about two minutes; a long one reads the whole drive and can take hours. The drive stays usable meanwhile.'
      );
  const run = noTests
    ? ''
    : `<button type="button" class="btn-pill-toggle" data-dh-test="short"${active ? ' disabled' : ''}>${escapeHtml(t('dh.run_short', 'Run a short test'))}</button>
        <button type="button" class="btn-pill-toggle" data-dh-test="long"${active ? ' disabled' : ''}>${escapeHtml(t('dh.run_long', 'Run a long test'))}</button>`;
  return `<section class="dh-section">
      <h4>${escapeHtml(t('dh.self_tests', 'Self-tests'))}</h4>
      <p class="dh-hint">${escapeHtml(hint)}</p>
      ${progressHtml(active)}
      <div class="dh-test-buttons">
        ${run}
        <button type="button" class="btn-pill-toggle" data-dh-find>${escapeHtml(t('dh.find', 'Find this drive'))}</button>
      </div>
      ${noTests ? '' : `<ul class="dh-tests" id="dh-tests">${testRowsHtml(rows)}</ul>${testsMoreHtml(rows)}`}
    </section>`;
}

function headHtml(drive, health) {
  return `<button type="button" class="dh-back" data-dh-back>${escapeHtml(t('dhp.back', 'All drives'))}</button>
    <div class="dh-head">
      <div>
        <h3 class="dh-title" id="dh-detail-title" tabindex="-1">${escapeHtml(shownSerial(drive.model) || drive.dev)}</h3>
        <div class="dh-sub">${escapeHtml([drive.dev, roleWord(drive.role), shownSerial(drive.serial)].filter(Boolean).join(' · '))}</div>
      </div>
      <span class="dh-pill ${verdictClass(health.verdict)}">${escapeHtml(labelText(health))}</span>
    </div>`;
}

function claimHtml(health, notes) {
  if (!['soon', 'now'].includes(health.verdict) || !underWarranty(notes)) return '';
  return `<div class="dh-note">${escapeHtml(t('dh.claim', 'It is still under warranty until {date}: the maker may replace it. Save a full report for the claim.', { date: notes.warranty_until }))} <button type="button" class="btn-pill-toggle is-small" data-dh-report="drive">${escapeHtml(t('dh.export', 'Save a report'))}</button> <button type="button" class="btn-pill-toggle is-small" data-dh-print>${escapeHtml(t('dhp.print', 'Print or save as PDF'))}</button></div>`;
}

function findingsSectionHtml(health, serial) {
  const findings = (health.findings || []).filter((f) => f.severity !== 'ok' || f.kind === 'test');
  const info = (health.findings || []).filter((f) => f.severity === 'ok' && f.kind !== 'test');
  return `<section class="dh-section">
      <h4>${escapeHtml(t('dh.verdict', 'What we found'))}</h4>
      ${
        findings.length
          ? `<ul class="dh-findings">${findings.map((f) => findingHtml(f, Boolean(serial))).join('')}</ul>`
          : `<p class="dh-allgood">${escapeHtml(t('dh.all_good', 'No sign of trouble. Nothing to do.'))}</p>`
      }
      ${info.length ? `<ul class="dh-findings is-info">${info.map((f) => findingHtml(f, Boolean(serial))).join('')}</ul>` : ''}
    </section>`;
}

export function detailHtml(drive, detail, tests) {
  if (!drive) return `<p class="dh-empty">${escapeHtml(t('dh.pick', 'Choose a drive.'))}</p>`;
  const health = (detail && detail.drive_health) || drive;
  const asleep = detail ? detail.is_standby : drive.asleep;
  const active = (tests && tests.active_test) || drive.active_test;
  const serial = serialOf(drive, detail);
  const notes = _notes[serial] || null;
  const noTests = Boolean(health?.no_self_test || drive.no_self_test); // a virtual disk: nothing to run
  return `
    ${headHtml(drive, health)}
    ${summaryCardHtml(health, notes)}
    ${hooksHtml()}
    <div class="dh-spare" id="dh-spare" hidden></div>
    ${sleepNoteHtml(health, asleep)}${claimHtml(health, notes)}
    ${findingsSectionHtml(health, serial)}
    ${timelineSectionHtml()}
    ${testsSectionHtml(tests, detail, active, noTests)}
    <section class="dh-section" id="dh-newcheck" hidden></section>
    ${noTests ? '' : '<div class="dh-schedule" id="dh-schedule"></div>\n    <div id="dh-schedule-edit"></div>'}
    <div id="dh-digest" hidden></div>
    <div id="dh-strict" hidden></div>
    <div id="dh-spare-auto" hidden></div>
    <section class="dh-section" id="dh-about">${aboutSectionHtml((health && health.identity) || {}, null, serial)}</section>
    <details class="dh-section dh-more" id="dh-history">
      <summary>${escapeHtml(t('dhp.history', 'History'))}</summary>
      <div class="dh-history-host"><p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p></div>
    </details>
    ${errorLogHtml(health && health.nvme_error_log)}
    <details class="dh-section dh-more" id="dh-readings-details">
      <summary>${escapeHtml(t('dh.all_readings', 'All readings'))}</summary>
      ${detail ? readingsHtml(drive, detail, health) : `<p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p>`}
      <h4 class="dh-values-title">${escapeHtml(t('dh.v_title', 'Every value'))}</h4>
      <div id="dh-values"><p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p></div>
    </details>
    <div class="dh-test-buttons dh-report-row">
      <button type="button" class="btn-pill-toggle is-small" data-dh-print>${escapeHtml(t('dhp.print', 'Print or save as PDF'))}</button>
      <button type="button" class="btn-pill-toggle is-small" data-dh-report="drive">${escapeHtml(t('dh.export', 'Save a report'))}</button>
    </div>`;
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
    overall.innerHTML = overallHtml({ drives: _drives, counts: _counts() });
    announceChange('drive-health', overall.textContent.trim()); // UX-28: only when it changes
  }
  if (list) list.innerHTML = _drives.map((d) => driveCardHtml(d, d.dev === _selected)).join('');
  const fleet = _win.querySelector('#dh-fleet');
  if (fleet) fleet.innerHTML = fleetHtml(_drives);
}

function _counts() {
  const c = {};
  for (const d of _drives) c[d.verdict] = (c[d.verdict] || 0) + 1;
  return c;
}

export async function loadDrives(refresh = false) {
  try {
    const [data, notes, retired] = await Promise.all([
      api.get(`/api/drives/health${refresh ? '?refresh=1' : ''}`),
      api.get('/api/drives/notes').catch(() => null),
      api.get('/api/drives/retired').catch(() => null),
    ]);
    if (notes && notes.notes) _notes = notes.notes;
    if (retired && retired.drives) _retired = retired.drives;
    renderRetired();
    _drives = (data && data.drives) || [];
    if (!_selected || !_drives.some((d) => d.dev === _selected)) _selected = _drives[0]?.dev || null;
    renderList();
    // Shown at once from the last readings; the fresh read already running updates the list.
    if (data && data.stale && !refresh) loadDrives(true);
    return data;
  } catch (e) {
    const list = _win?.querySelector('#dh-list');
    if (list) list.innerHTML = emptyHtml(t('dh.load_failed', 'Could not read the drives.'), 'li');
    return null;
  }
}

const onPhone = () => typeof document !== 'undefined' && document.body.classList.contains('phone-shell');

/** On a phone: the drive's page (true) or the list (false); a desktop shows both side by side. */
export function showDetailView(on) {
  if (!_win) return;
  _win.classList.toggle('dh-show-detail', Boolean(on));
  if (!onPhone()) return;
  if (on) /** @type {HTMLElement | null} */ (_win.querySelector('#dh-detail-title, #dh-detail .dh-title'))?.focus();
  else
    /** @type {HTMLElement[]} */ (Array.from(_win.querySelectorAll('[data-dh-dev]')))
      .find((b) => b.dataset.dhDev === _selected)
      ?.focus();
}

async function loadDetail(dev, wake = false) {
  const pane = _win?.querySelector('#dh-detail');
  const drive = _drives.find((d) => d.dev === dev);
  if (!pane) return;
  pane.innerHTML = detailHtml(drive, null, null);
  try {
    const [detail, tests] = await Promise.all([
      api.get(`/api/disk_detail?dev=${encodeURIComponent(dev)}${wake ? '&wake=true' : ''}`),
      api.get(`/api/disk/smart_tests?dev=${encodeURIComponent(dev)}&limit=50`).catch(() => null),
    ]);
    if (_selected !== dev) return; // another drive was chosen meanwhile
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
    import('./drive-check.js')
      .then((m) => m.mountDriveCheck(pane.querySelector('#dh-newcheck'), dev))
      .catch(() => {})
      .finally(() => syncHooks(pane));
    syncHooks(pane);
    // "Copy to the spare now" for a failing drive with an empty one in the machine (ADR 0018)
    import('./drive-health-spare.js')
      .then((m) => m.mountSpare(pane.querySelector('#dh-spare'), dev, health))
      .catch(() => {});
    clearInterval(_testTimer);
    if (tests && tests.active_test) _testTimer = setInterval(() => refreshTests(dev), TEST_POLL_MS);
  } catch (e) {
    // Waking a sleeping drive is confirmed first; "Cancel" leaves it asleep and shows its last reading.
    if (wake && e?.error === 'cancelled') return loadDetail(dev);
    pane.innerHTML = detailHtml(drive, null, null) + emptyHtml(t('dh.detail_failed', 'Could not read this drive.'));
  }
}

async function refreshTests(dev) {
  try {
    const tests = await api.get(`/api/disk/smart_tests?dev=${encodeURIComponent(dev)}&limit=50`);
    if (!tests || !tests.active_test) {
      clearInterval(_testTimer);
      await loadDrives(true);
      if (_selected === dev) loadDetail(dev);
    }
  } catch (e) {
    clearInterval(_testTimer);
  }
}

export function selectDrive(dev) {
  _selected = dev;
  renderList();
  const done = loadDetail(dev);
  showDetailView(true);
  return done;
}

async function runTest(kind) {
  const dev = _selected;
  if (!dev) return;
  try {
    await api.post('/api/disk/smart_test', { dev, test_type: kind });
    showToast(
      kind === 'long'
        ? t('dh.long_started', 'Long test started on {dev}. You can close this window; it keeps running.', { dev })
        : t('dh.short_started', 'Short test started on {dev}.', { dev }),
      'success'
    );
    loadDetail(dev);
  } catch (e) {
    if (e?.error === 'cancelled') return; // the person chose not to wake the sleeping drive
    showToast(t('dh.test_failed_start', 'Could not start the test: {error}', { error: e?.message || '' }), 'error');
  }
}

const emptyHtml = (text, tag = 'p') => `<${tag} class="dh-empty">${escapeHtml(text)}</${tag}>`;

function windowHtml() {
  return `
    <div class="os-window-header">
      <div class="os-window-title" id="drive-health-title">${escapeHtml(t('dh.title', 'Drive Health'))}</div>
      <div class="os-window-controls">
        <button class="win-btn refresh-btn" id="drive-health-export" title="${escapeHtml(t('dh.export', 'Save a report'))}" data-i18n-title="dh.export" aria-label="${escapeHtml(t('dh.export', 'Save a report'))}" data-i18n-aria-label="dh.export">⤓</button>
        <button class="win-btn refresh-btn" id="drive-health-refresh" title="${escapeHtml(t('dh.refresh', 'Check again'))}" data-i18n-title="dh.refresh" aria-label="${escapeHtml(t('dh.refresh', 'Check again'))}" data-i18n-aria-label="dh.refresh">↻</button>
        <button class="win-btn min-btn" id="drive-health-min" title="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-title="window.minimize" aria-label="${escapeHtml(t('window.minimize', 'Minimize'))}" data-i18n-aria-label="window.minimize"></button>
        <button class="win-btn close-btn" id="drive-health-close" title="${escapeHtml(t('window.close', 'Close'))}" data-i18n-title="window.close" aria-label="${escapeHtml(t('window.close', 'Close'))}" data-i18n-aria-label="window.close"></button>
      </div>
    </div>
    <p id="dh-status" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></p>
    <div class="dh-body">
      <aside class="dh-side">
        <div id="dh-overall"></div>
        <div id="dh-fleet" class="dh-fleet"></div>
        <button type="button" class="btn-pill-toggle is-small dh-compare-open" data-dh-compare>${escapeHtml(t('dh.compare_open', 'Compare all drives'))}</button>
        <ul id="dh-list" class="dh-list" aria-label="${escapeHtml(t('dh.drives', 'Drives'))}" data-i18n-aria-label="dh.drives"></ul>
        <div id="dh-retired"></div>
      </aside>
      <section id="dh-detail" class="dh-detail" aria-labelledby="drive-health-title"></section>
    </div>`;
}

/** The click on a drive card, a hook, the tests' "Show all" and the other buttons of the page. */
function onWindowClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const win = /** @type {any} */ (window);
  const card = /** @type {HTMLElement | null} */ (target.closest('[data-dh-dev]'));
  if (card) return void selectDrive(card.dataset.dhDev);
  const test = /** @type {HTMLElement | null} */ (target.closest('[data-dh-test]'));
  if (test) return void runTest(test.dataset.dhTest);
  const hook = /** @type {HTMLElement | null} */ (target.closest('[data-dh-hook]'));
  if (hook) return void (hook.dataset.dhHook === 'check' ? win.openDriveCheck : win.openDriveReplace)?.(_selected);
  if (target.closest('[data-dh-back]')) return void showDetailView(false);
  if (target.closest('[data-dh-tests-all]')) return void showAllTests();
  if (target.closest('[data-dh-find]')) return void findDrive(_selected);
  if (target.closest('[data-dh-wake]')) return void loadDetail(_selected, true);
  if (target.closest('[data-dh-print]')) return void printCurrent();
  if (target.closest('[data-dh-report]')) return void openReport('drive');
  if (target.closest('[data-dh-notes]')) return void editNotes();
  if (target.closest('[data-dh-compare]')) return void showCompare();
  const ack = /** @type {HTMLElement | null} */ (target.closest('[data-dh-ack], [data-dh-unack]'));
  if (ack) return void ackFinding(ack.dataset.dhAck || ack.dataset.dhUnack || '', Boolean(ack.dataset.dhAck));
  const open = /** @type {HTMLElement | null} */ (target.closest('[data-dh-open]'));
  if (open?.dataset.dhOpen === 'fans') win.openDrawer?.('tab-fans');
  if (open?.dataset.dhOpen === 'bays') win.openManagementSection?.('mgmt-sec-storage');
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
  on('#drive-health-min', () => window.DockManager?.minimize?.(DOCK_ID));
  on('#drive-health-export', () => openReport('all'));
  on('#drive-health-refresh', async () => {
    await loadDrives(true);
    if (_selected) loadDetail(_selected);
  });
  el.addEventListener('click', onWindowClick);
  try {
    makeDraggable(el, el.querySelector('.os-window-header'));
  } catch (e) {
    /* the window manager is not there in tests */
  }
  return el;
}

/** Opens Drive Health, on `dev` when given (otherwise the drive that needs attention most). */
export async function openDriveHealth(dev = null) {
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
  if (dev) {
    _selected = String(dev).replace(/^\/dev\//, '');
    await Promise.all([loadDrives(), loadDetail(_selected)]);
  } else {
    await loadDrives();
    if (_selected) await loadDetail(_selected);
  }
  clearInterval(_listTimer);
  _listTimer = setInterval(() => {
    if (shouldPoll(_win, document)) loadDrives();
  }, LIST_POLL_MS);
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

export function initDriveHealth() {
  if (typeof window === 'undefined') return;
  // everything that opened the old S.M.A.R.T. window (the event, with a drive or null) opens this
  KibotoEventBus.addEventListener('modal:smart:open', (e) => {
    const d = /** @type {CustomEvent} */ (e).detail;
    openDriveHealth(d && typeof d === 'object' ? d.dev : d);
  });
}

// --- the fleet, a drive's make-up and outlook, its history, the schedule, the report ---

const years = (hours) => (hours ? Math.round((hours / 8766) * 10) / 10 : null);
// hours on, when a number (a disk without SMART reads "N/A (Flash Media)"): 0 otherwise
const hoursOn = (d) => (Number.isFinite(Number(d.power_on_hours)) ? Number(d.power_on_hours) : 0);

/** One line about all drives: space, the hottest one now, the oldest one, how many sleep. */
export function fleetHtml(drives) {
  if (!drives || !drives.length) return '';
  const bits = [];
  const space = drives.reduce((a, d) => a + (Number(d.capacity_bytes) || 0), 0);
  if (space) bits.push(t('dh.fleet_space', '{size} in all', { size: formatBytes(space) }));
  const warm = drives.filter((d) => d.temp != null).sort((a, b) => b.temp - a.temp)[0];
  if (warm)
    bits.push(t('dh.fleet_hottest', 'warmest {name} at {temp} °C', { name: warm.dev, temp: Math.round(warm.temp) }));
  // only with a number: "oldest vda, years on" was said of disks that report no hours
  const old = drives.filter((d) => hoursOn(d) > 0).sort((a, b) => hoursOn(b) - hoursOn(a))[0];
  const oldYears = old ? years(hoursOn(old)) : null;
  if (old && oldYears)
    bits.push(
      t('dh.fleet_oldest', 'oldest {name}, {y, plural, one {# year} other {# years}} on', {
        name: old.dev,
        y: oldYears,
      })
    );
  const asleep = drives.filter((d) => d.asleep).length;
  if (asleep) bits.push(t('dh.fleet_asleep', '{n, plural, one {# asleep} other {# asleep}}', { n: asleep }));
  return bits.length ? `<p class="dh-fleet-line">${escapeHtml(bits.join(' · '))}</p>` : '';
}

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
    [t('dh.a_size', 'Size'), id && id.capacity_bytes ? formatBytes(id.capacity_bytes) : ''],
    [t('dh.a_link', 'Connection'), id && id.link],
    [t('dh.a_form', 'Form factor'), id && id.form_factor],
    [t('dh.a_firmware', 'Firmware'), id && id.firmware],
    [t('dh.a_cycles', 'Times switched on'), id && id.power_cycles != null ? String(id.power_cycles) : ''],
    [t('dh.a_written', 'Written over its life'), id && id.written_bytes ? formatBytes(id.written_bytes) : ''],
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
  const edit = serial
    ? `<button type="button" class="btn-pill-toggle is-small dh-notes-edit" data-dh-notes>${escapeHtml(notes ? t('dh.n_edit', 'Edit purchase and warranty') : t('dh.n_add', 'Add purchase and warranty'))}</button>`
    : '';
  return `<h4>${escapeHtml(t('dh.about', 'About this drive'))}</h4>${aboutHtml(id, life, notes)}${edit}`;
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

/** Every drive side by side in the right-hand pane, with a map of the bays; a row opens that drive. */
export async function showCompare() {
  const pane = _win?.querySelector('#dh-detail');
  if (!pane) return;
  const drives = _drives;
  const pick = (dev) => selectDrive(dev);
  pane.replaceChildren(compareTable(drives, _notes, pick));
  showDetailView(true);
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'dh-back';
  back.dataset.dhBack = '';
  back.textContent = t('dhp.back', 'All drives');
  const [attrs, timelines, bays] = await Promise.all([
    attrsBySerial(drives),
    timelinesBySerial(drives),
    import('./drive-health-bays.js').then(async (m) => m.bayMap(await m.readBays(), drives, pick)),
  ]);
  if (!pane.querySelector('.dh-compare')) return; // a drive was opened meanwhile
  pane.replaceChildren(back, compareTable(drives, _notes, pick, 'health', false, { attrs, timelines, bays }));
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

async function loadSchedule(pane) {
  // the address was /api/smart/schedule, which no route answers: the line always said "off"
  if (!_schedule) _schedule = await api.get('/api/storage/smart/schedule', { ttlMs: 15000 }).catch(() => null);
  const sched = pane.querySelector('#dh-schedule');
  if (sched)
    sched.textContent = _schedule
      ? scheduleText(_schedule)
      : t('dh.sched_unknown', 'The schedule of the automatic tests could not be read.');
  const editHost = pane.querySelector('#dh-schedule-edit'); // none on a disk without self-tests
  if (_schedule && editHost) {
    const { mountScheduleEditor } = await import('./drive-health-schedule.js');
    mountScheduleEditor(editHost, _schedule, (saved) => {
      _schedule = saved;
      const line = pane.querySelector('#dh-schedule');
      if (line) line.textContent = scheduleText(saved);
    });
  }
  import('./drive-health-digest.js').then((m) => m.mountDigest(pane.querySelector('#dh-digest'))).catch(() => {});
  // how strict the verdicts are: after a change every drive is judged again
  import('./drive-health-strict.js')
    .then((m) => m.mountStrictness(pane.querySelector('#dh-strict'), () => rejudge()))
    .catch(() => {});
  import('./drive-health-spare.js')
    .then((m) => m.mountAutoSetting(pane.querySelector('#dh-spare-auto')))
    .catch(() => {});
}

/** After the strictness changed: the list and the chosen drive's page with the new verdicts. */
export async function rejudge() {
  const dev = _selected;
  await loadDrives(true);
  if (dev && _selected === dev) loadDetail(dev);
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
  const isCurrent = () => _selected === dev && pane.isConnected;
  // by serial (it follows the drive to another bay), else by device name
  mountTimeline(pane.querySelector('#dh-timeline'), _current?.serial || dev, isCurrent).then((events) => {
    if (_current && isCurrent()) _current.timeline = events;
  });
  try {
    await loadSchedule(pane);
    // The history is read right away: "About this drive" (age, wear, years left) and the warranty
    // report need it. Only drawing the charts waits until that section is opened.
    const historyRead = api.get(`/api/drives/history?dev=${encodeURIComponent(dev)}&days=30`);
    historyRead
      .then((data) => {
        if (_selected !== dev) return;
        const about = pane.querySelector('#dh-about');
        if (_current && _current.drive?.dev === dev)
          Object.assign(_current, { history: data.history, life: data.life, identity: id });
        if (about) about.innerHTML = aboutSectionHtml(id, data.life, _current?.serial || '');
      })
      .catch(() => {});
    const drive = _current?.drive || { dev };
    const health = _current?.detail?.drive_health || drive;
    onFirstOpen(pane.querySelector('#dh-history'), () =>
      mountHistory(pane.querySelector('#dh-history .dh-history-host'), {
        dev,
        serial: _current?.serial || '',
        limits: tempLimits(health, _notes[_current?.serial || ''], isNvme(drive, _current?.detail)),
        first: historyRead,
        isCurrent,
      })
    );
    onFirstOpen(pane.querySelector('#dh-readings-details'), () => loadValues(dev));
  } catch (e) {
    const body = pane.querySelector('#dh-history .dh-history-host');
    if (body) body.textContent = t('dh.history_failed', 'Could not load the history.');
  }
}

/** "Every value" of the chosen drive and its reading cards, from the stored readings. */
async function loadValues(dev) {
  const host = _win?.querySelector('#dh-values');
  const serial = _current?.serial;
  if (!host) return;
  if (!serial) return void host.replaceChildren(valuesTable({}));
  try {
    const data = await api.get(`/api/drives/attributes?serial=${encodeURIComponent(serial)}&days=30`);
    if (_selected !== dev) return;
    const attrs = (data && data.attributes) || {};
    host.replaceChildren(valuesTable(attrs));
    if (_current) _current.attrs = attrs;
    const cards = _win?.querySelector('#dh-cards');
    if (cards && _current) {
      const health = _current.detail?.drive_health || _current.drive;
      cards.innerHTML = readingCardsHtml(cardsFor(_current.drive, _current.detail, health, attrs));
    }
  } catch (e) {
    host.textContent = t('dh.history_failed', 'Could not load the history.');
  }
}

/** The "Taken out" list under the drives. */
function renderRetired() {
  const host = _win?.querySelector('#dh-retired');
  if (host) host.replaceChildren(takenOutBox(_retired, _notes, forgetRetired));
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
    _said = { dev: '', text: '' };
    clearInterval(_listTimer);
    clearInterval(_testTimer);
  },
};
