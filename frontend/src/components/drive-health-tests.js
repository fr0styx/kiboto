/**
 * Drive Health, self-tests: the runs Kiboto started and the drive's own self-test log in one list
 * (a run in both is shown once, matched by the drive's powered-on hours), with how long each took
 * and the temperatures when Kiboto stored them; and the schedule in words, with its day.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { currentLocale, formatDate, formatDateTime, formatNumber } from '../format.js';
import { unitText } from './drive-health-prefs.js';

const SHOWN = 6;
const isLong = (s) => /long|extended/i.test(String(s || ''));

/** Did a run pass: the stored flag, else smartctl's words ("Completed without error"). */
export function passedOf(h) {
  if (h.passed != null) return Boolean(h.passed);
  const status = String(h.status || '');
  return /pass|without error/i.test(status) || (/complet/i.test(status) && !/fail|error/i.test(status));
}

/** Was a run stopped before it finished (aborted by hand, by a restart or by the drive): it says
 *  nothing about the drive, so it is neither passed nor failed. */
export function abortedOf(h) {
  return Boolean(h.aborted) || /abort|interrupt/i.test(String(h.status || ''));
}

/**
 * Kiboto's runs and the drive's own log as one list, newest first. A log entry within two
 * powered-on hours of one of Kiboto's runs of the same kind is that run: Kiboto's has more to say.
 */
export function mergeTests(runs, log) {
  const ours = (runs || []).map((r) => ({
    source: 'kiboto',
    long: isLong(r.test_type),
    passed: passedOf(r),
    aborted: abortedOf(r),
    status: r.status || '',
    ts: r.ts || null,
    hours: Number(r.power_on_hours) || null,
    duration: Number(r.duration_sec) || null,
    tempStart: r.temp_start ?? null,
    tempEnd: r.temp_end ?? null,
    lba: r.lba_first_error,
    report: String(r.report_markdown || ''),
  }));
  const theirs = (log || [])
    .map((e) => ({
      source: 'drive',
      long: isLong(e.type),
      passed: passedOf(e),
      aborted: abortedOf(e),
      status: e.status || '',
      ts: null,
      hours: Number(e.lifetime_hours) || null,
      lba: e.lba_first_error,
    }))
    .filter((e) => !/in progress/i.test(e.status))
    .filter((e) => !ours.some((o) => o.hours && e.hours && o.long === e.long && Math.abs(o.hours - e.hours) <= 2));
  // by powered-on hours when every run has them; else Kiboto's dated runs first
  if (ours.every((o) => o.hours)) return [...ours, ...theirs].sort((a, b) => (b.hours || 0) - (a.hours || 0));
  return [...ours.sort((a, b) => (b.ts || 0) - (a.ts || 0)), ...theirs.sort((a, b) => (b.hours || 0) - (a.hours || 0))];
}

/** "2 min", "3 h 10 min". */
export function durationText(secs) {
  const m = Math.max(1, Math.round(secs / 60));
  if (m < 60) return t('dhp.dur_min', '{m} min', { m });
  return t('dhp.dur_hours', '{h} h {m} min', { h: Math.floor(m / 60), m: m % 60 });
}

function testRow(r) {
  const kind = r.long ? t('dh.test_long', 'Long test') : t('dh.test_short', 'Short test');
  const result = r.passed
    ? t('dh.test_passed', 'Passed')
    : r.aborted
      ? t('dh.test_stopped', 'Stopped before it finished')
      : r.status || t('dh.test_failed', 'Failed');
  const when = r.ts
    ? formatDateTime(r.ts, undefined, '')
    : r.hours
      ? t('dhp.test_at_hours', 'at {h} hours on', { h: formatNumber(r.hours) })
      : '';
  const extra = [
    r.duration ? t('dhp.test_took', 'took {d}', { d: durationText(r.duration) }) : '',
    r.tempStart != null && r.tempEnd != null
      ? unitText(t('dhp.test_temps', '{a}→{b} °C', { a: Math.round(r.tempStart), b: Math.round(r.tempEnd) }))
      : '',
    !r.passed && !r.aborted && r.lba && r.lba !== '-'
      ? t('dhp.test_lba', 'first error at block {lba}', { lba: r.lba })
      : '',
    r.source === 'drive' ? t('dhp.test_from_drive', "from the drive's own log") : '',
  ].filter(Boolean);
  const tone = r.passed ? 'is-ok' : r.aborted ? 'is-stopped' : 'is-now';
  const cells = `<span>${escapeHtml(kind)}</span><span>${escapeHtml(result)}</span><span class="dh-when">${escapeHtml(when)}</span>${
    extra.length ? `<span class="dh-test-extra">${escapeHtml(extra.join(' · '))}</span>` : ''
  }`;
  if (!r.report) return `<li class="dh-test ${tone}">${cells}</li>`;
  // a run Kiboto stored its report for opens it in place (the report used to reach only Activity)
  return `<li class="dh-test ${tone} has-report"><details class="dh-test-report"><summary>${cells}<span class="dh-test-open">${escapeHtml(
    t('dhp.test_report', 'Test report')
  )}</span></summary><div class="dh-report">${reportHtml(r.report)}</div></details></li>`;
}

const inline = (s) =>
  escapeHtml(s)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');

/**
 * A stored test report (Markdown that Kiboto wrote, holding the drive's own model and serial) as
 * HTML: headings, bullet lists, bold and code only. Every piece of text is escaped first, so
 * nothing the drive reports can become markup.
 */
export function reportHtml(md) {
  const out = [];
  let list = [];
  const flush = () => {
    if (list.length) out.push(`<ul>${list.join('')}</ul>`);
    list = [];
  };
  for (const raw of String(md || '').split(/\r?\n/)) {
    const line = raw.trimEnd();
    const item = /^\s*[-*]\s+(.*)$/.exec(line);
    if (item) {
      list.push(`<li>${inline(item[1])}</li>`);
      continue;
    }
    flush();
    const head = /^#{1,6}\s+(.*)$/.exec(line);
    if (head) out.push(`<h5>${inline(head[1])}</h5>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  flush();
  return out.join('');
}

/** The list items: the newest runs, or all of them. */
export function testRowsHtml(rows, showAll = false) {
  if (!rows || !rows.length)
    return `<li class="dh-empty">${escapeHtml(t('dh.no_tests', 'No self-test has been run from Kiboto yet.'))}</li>`;
  return (showAll ? rows : rows.slice(0, SHOWN)).map(testRow).join('');
}

/** "Show all (14)" under the list when there are more than fit. */
export const testsMoreHtml = (rows) =>
  rows && rows.length > SHOWN
    ? `<button type="button" class="btn-pill-toggle is-small" data-dh-tests-all>${escapeHtml(t('dhp.tests_all', 'Show all ({n})', { n: rows.length }))}</button>`
    : '';

// --- the schedule in words -------------------------------------------------------------------

function ordinalKind(day) {
  try {
    return new Intl.PluralRules(currentLocale(), { type: 'ordinal' }).select(day);
  } catch (e) {
    return 'other'; // an engine without ordinal rules: the plain form
  }
}

/** "1st", "1.", "1er", "1日": a day of the month as the reader's language writes it. */
export function dayOfMonth(day) {
  const kind = ordinalKind(day);
  const forms = {
    one: t('dhp.ord_one', '{n}st', { n: day }),
    two: t('dhp.ord_two', '{n}nd', { n: day }),
    few: t('dhp.ord_few', '{n}rd', { n: day }),
  };
  return forms[kind] || t('dhp.ord_other', '{n}th', { n: day });
}

/** Monday..Sunday for the scheduler's 0..6 (0 = Monday). */
export const weekdayName = (wd) => formatDate(new Date(2024, 0, 1 + (Number(wd) % 7)), { weekday: 'long' }, '');

const hourText = (h) => `${String(h ?? 2).padStart(2, '0')}:00`;

function partText(cfg, kind) {
  const field = kind === 'long' ? 'extended' : 'short';
  const every = cfg[`${field}_test_interval`];
  if (!every || every === 'disabled') return null;
  const time = hourText(cfg[`${field}_test_hour`] ?? (kind === 'long' ? 3 : 2));
  const name = kind === 'long' ? t('dh.test_long', 'Long test') : t('dh.test_short', 'Short test');
  const day = cfg[`${field}_test_day`] ?? (kind === 'long' ? 15 : 1);
  if (every === 'daily') return t('dhp.sched_daily', '{name} every day at {time}', { name, time });
  if (every === 'weekly')
    return t('dhp.sched_weekly', '{name} every {weekday} at {time}', { name, time, weekday: weekdayName(day) });
  if (every === 'monthly')
    return t('dhp.sched_monthly', '{name} on the {day} of each month at {time}', { name, time, day: dayOfMonth(day) });
  return `${name} ${every}, ${time}`;
}

/** "Automatic tests: Short test on the 1st of each month at 02:00; Long test on the 15th …". */
export function scheduleText(cfg) {
  if (!cfg) return '';
  if (cfg.enabled === false) return t('dh.sched_off', 'Automatic self-tests are off.');
  const parts = [partText(cfg, 'short'), partText(cfg, 'long')].filter(Boolean);
  return parts.length
    ? t('dhp.sched', 'Automatic tests: {list}. Sleeping drives are skipped.', { list: parts.join('; ') })
    : t('dh.sched_off', 'Automatic self-tests are off.');
}
