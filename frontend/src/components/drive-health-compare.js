/**
 * Drive Health: every drive side by side in one sortable table (health, score, risk, temperature,
 * wear, errors, age, size, warranty), to see at a glance which one is hottest, oldest, most worn
 * or out of warranty. A row opens that drive. Built from what the list already has and the stored
 * values (`extra.attrs`, by serial): nothing is read from the drives for it. A column no drive has
 * a value for (an older server sends no score or risk) is left out. The trend (better, same or
 * worse over 30 days) comes from each drive's stored timeline (`extra.timelines`, by serial).
 */
import { t } from '../i18n.js';
import { formatBytes, formatNumber } from '../format.js';
import { labelText, monthsLeft, warrantyText } from './drive-health-report.js';
import { degrees } from './drive-health-prefs.js';

const SEVERITY = { now: 0, soon: 1, watch: 2, unknown: 3, ok: 4 };
const YEAR_HOURS = 8766;
const ERROR_IDS = ['5', '187', '197', '198', 'nvme.media_errors']; // the counts that mean the disk itself

const raw = (attrs, id) => (attrs && attrs[id] && attrs[id].raw != null ? Number(attrs[id].raw) : null);

/** Rated writes used (%): NVMe's own figure, or 100 minus a SATA SSD's life-left value. */
export function wearOf(d, attrs) {
  if (d.wear_pct != null) return Number(d.wear_pct);
  const nvme = raw(attrs, 'nvme.percentage_used');
  if (nvme != null) return nvme;
  for (const id of ['231', '233', '177']) {
    const v = attrs && attrs[id] && attrs[id].value;
    if (v != null && v <= 100) return 100 - Number(v);
  }
  return null;
}

/** The sum of the counters that mean trouble with the disk itself (not the cable). */
export function errorsOf(d, attrs) {
  if (d.error_count != null) return Number(d.error_count);
  const counts = ERROR_IDS.map((id) => raw(attrs, id)).filter((v) => v != null);
  return counts.length ? counts.reduce((a, b) => a + b, 0) : null;
}

const STEP = { ok: 0, watch: 1, soon: 2, now: 3 };
const stepOf = (key) => STEP[String(key || '').split('_')[0]];
const TREND_ORDER = { worse: 0, same: 1, better: 2 };

/**
 * 'better', 'same' or 'worse' over the timeline's window: the verdict now against the one the
 * window began with (the first verdict change's "was"), and worse whenever a first error appeared.
 * null when there is no timeline for the drive.
 */
export function trendOf(d, events) {
  if (!Array.isArray(events)) return null;
  if (events.some((e) => e && e.kind === 'first_error')) return 'worse';
  const verdicts = events.filter((e) => e && e.kind === 'verdict').sort((a, b) => a.ts - b.ts);
  const last = verdicts[verdicts.length - 1];
  const end = stepOf(d.label_key) ?? stepOf(d.verdict) ?? stepOf(last?.params?.label_key);
  const first = verdicts[0]?.params || {};
  const start = stepOf(first.was) ?? stepOf(first.label_key) ?? end;
  if (start == null || end == null || end === start) return 'same';
  return end > start ? 'worse' : 'better';
}

/** The trend in words, and the arrow shown before them. */
export function trendWords(trend) {
  if (trend === 'better') return { arrow: '↑', word: t('dhp.trend_better', 'Better') };
  if (trend === 'worse') return { arrow: '↓', word: t('dhp.trend_worse', 'Worse') };
  if (trend === 'same') return { arrow: '→', word: t('dhp.trend_same', 'Same') };
  return null;
}

const scoreOf = (d) => (d.score != null ? Number(d.score) : null);
const riskOf = (d) => (d.risk && d.risk.times != null ? Number(d.risk.times) : null);
const warrantyEnd = (d, note) => (d.warranty && d.warranty.ends) || note(d).warranty_until || '';

/** The columns: header text, the cell text, the value to sort by, and whether to show it. */
export function columns(notes, extra = {}) {
  const note = (d) => (d.serial && notes && notes[d.serial]) || {};
  const attrs = (d) => (extra.attrs && d.serial && extra.attrs[d.serial]) || null;
  const trend = (d) => trendOf(d, (extra.timelines && d.serial && extra.timelines[d.serial]) || null);
  const dash = '–';
  return [
    {
      key: 'name',
      head: t('dh.c_drive', 'Drive'),
      text: (d) => `${d.model || d.dev} (${d.dev})`,
      value: (d) => String(d.model || d.dev).toLowerCase(),
    },
    {
      key: 'health',
      head: t('dh.c_health', 'Health'),
      text: (d) => labelText(d),
      value: (d) => SEVERITY[d.verdict] ?? 3,
    },
    {
      key: 'score',
      head: t('dhp.c_score', 'Score'),
      text: (d) => (scoreOf(d) != null ? String(Math.round(scoreOf(d))) : dash),
      value: (d) => scoreOf(d) ?? Infinity,
      optional: (d) => scoreOf(d) != null,
    },
    {
      key: 'risk',
      head: t('dhp.c_risk', 'Risk'),
      text: (d) =>
        riskOf(d) == null
          ? dash
          : d.risk.band === 'typical'
            ? t('dhp.c_risk_usual', 'usual')
            : t('dhp.c_risk_times', '{x}× usual', { x: formatNumber(riskOf(d), { maximumFractionDigits: 1 }) }),
      value: (d) => (riskOf(d) != null ? -riskOf(d) : Infinity),
      optional: (d) => riskOf(d) != null,
    },
    {
      key: 'trend',
      head: t('dhp.c_trend', '30-day trend'),
      text: (d) => trendWords(trend(d))?.word || dash,
      value: (d) => TREND_ORDER[trend(d) || ''] ?? Infinity,
      optional: (d) => trend(d) != null,
    },
    {
      key: 'temp',
      head: t('dh.c_temp', 'Temperature'),
      text: (d) => (d.temp != null ? degrees(d.temp) : '–'),
      value: (d) => (d.temp != null ? -d.temp : Infinity),
    },
    {
      key: 'wear',
      head: t('dhp.c_wear', 'Wear'),
      text: (d) => (wearOf(d, attrs(d)) != null ? `${formatNumber(wearOf(d, attrs(d)))}%` : dash),
      value: (d) => (wearOf(d, attrs(d)) != null ? -wearOf(d, attrs(d)) : Infinity),
      optional: (d) => wearOf(d, attrs(d)) != null,
    },
    {
      key: 'errors',
      head: t('dhp.c_errors', 'Errors'),
      text: (d) => (errorsOf(d, attrs(d)) != null ? formatNumber(errorsOf(d, attrs(d))) : dash),
      value: (d) => (errorsOf(d, attrs(d)) != null ? -errorsOf(d, attrs(d)) : Infinity),
      optional: (d) => errorsOf(d, attrs(d)) != null,
    },
    {
      key: 'age',
      head: t('dh.c_age', 'Powered on'),
      text: (d) =>
        d.power_on_hours
          ? t('dh.a_years', '{y, plural, one {# year} other {# years}}', {
              y: Math.round((d.power_on_hours / YEAR_HOURS) * 10) / 10,
            })
          : '–',
      value: (d) => (d.power_on_hours ? -d.power_on_hours : Infinity),
    },
    {
      key: 'size',
      head: t('dh.c_size', 'Size'),
      text: (d) => (d.capacity_bytes ? formatBytes(d.capacity_bytes, { si: true }) : '–'),
      value: (d) => -(Number(d.capacity_bytes) || 0),
    },
    {
      key: 'warranty',
      head: t('dh.n_warranty', 'Warranty'),
      text: (d) => (warrantyEnd(d, note) ? warrantyText(warrantyEnd(d, note)) : dash),
      value: (d) => (warrantyEnd(d, note) ? monthsLeft(warrantyEnd(d, note)) : Infinity),
    },
  ];
}

/** The columns worth showing for these drives: an optional one only when some drive has a value. */
export const shownColumns = (drives, notes, extra = {}) =>
  columns(notes, extra).filter((c) => !c.optional || (drives || []).some(c.optional));

/** The drives in the order of `key` (worst, hottest, oldest, biggest or soonest first), then by name. */
export function sortDrives(drives, notes, key = 'health', reverse = false, extra = {}) {
  const cols = columns(notes, extra);
  const col = cols.find((c) => c.key === key) || cols[1];
  const byName = cols[0].value;
  const out = [...(drives || [])].sort((a, b) => {
    const x = col.value(a);
    const y = col.value(b);
    if (x < y) return -1;
    if (x > y) return 1;
    return byName(a) < byName(b) ? -1 : byName(a) > byName(b) ? 1 : 0;
  });
  return reverse ? out.reverse() : out;
}

/**
 * The table, as an element. `onPick(dev)` opens a drive; a header button sorts by its column
 * (again: the other way round).
 */
export function compareTable(drives, notes, onPick, key = 'health', reverse = false, extra = {}) {
  const box = document.createElement('div');
  box.className = 'dh-compare';
  const title = document.createElement('h3');
  title.className = 'dh-title';
  title.textContent = t('dh.compare', 'All drives side by side');
  const table = document.createElement('table');
  table.className = 'dh-readings dh-compare-table';
  table.dataset.cards = ''; // a phone shows each drive as a card, each value under its heading (61-touch.css)
  const head = document.createElement('tr');
  const cols = shownColumns(drives, notes, extra);
  const trend = (d) => trendOf(d, (extra.timelines && d.serial && extra.timelines[d.serial]) || null);
  for (const c of cols) {
    const th = document.createElement('th');
    th.scope = 'col';
    if (c.key === key) th.setAttribute('aria-sort', reverse ? 'descending' : 'ascending');
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'dh-sort';
    b.textContent = c.head;
    b.addEventListener('click', () =>
      box.replaceWith(compareTable(drives, notes, onPick, c.key, c.key === key ? !reverse : false, extra))
    );
    th.append(b);
    head.append(th);
  }
  const thead = document.createElement('thead');
  thead.append(head);
  const body = document.createElement('tbody');
  for (const d of sortDrives(drives, notes, key, reverse, extra)) {
    const tr = document.createElement('tr');
    tr.className = `dh-compare-row is-${d.verdict || 'unknown'}`;
    cols.forEach((c, i) => {
      const cell = document.createElement(i === 0 ? 'th' : 'td');
      if (i) cell.dataset.label = c.head;
      if (i === 0) {
        cell.scope = 'row';
        const open = document.createElement('button');
        open.type = 'button';
        open.className = 'dh-sort';
        open.textContent = c.text(d);
        open.addEventListener('click', () => onPick(d.dev));
        cell.append(open);
      } else if (c.key === 'trend' && trendWords(trend(d))) {
        const words = /** @type {{arrow: string, word: string}} */ (trendWords(trend(d)));
        const arrow = document.createElement('span');
        arrow.setAttribute('aria-hidden', 'true');
        arrow.className = `dh-trend is-${trend(d)}`;
        arrow.textContent = `${words.arrow} `;
        const said = document.createElement('span');
        said.className = 'sr-only';
        said.textContent = t('dhp.trend_said', 'Compared with 30 days ago:');
        cell.title = t('dhp.trend_title', 'Compared with 30 days ago: {word}', { word: words.word });
        cell.append(arrow, said, ` ${words.word}`);
      } else if (c.key === 'health') {
        const pill = document.createElement('span');
        pill.className = `dh-pill is-${d.verdict || 'unknown'}`;
        pill.textContent = c.text(d);
        cell.append(pill);
      } else {
        cell.textContent = c.text(d);
      }
      tr.append(cell);
    });
    body.append(tr);
  }
  table.append(thead, body);
  const hint = document.createElement('p');
  hint.className = 'dh-hint';
  hint.textContent = t('dh.compare_hint', 'Sort by a column; choose a drive to open it.');
  const scroll = document.createElement('div');
  scroll.className = 'dh-compare-scroll';
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', t('dh.compare', 'All drives side by side'));
  scroll.append(table);
  box.append(title, hint);
  if (extra.bays) box.append(extra.bays);
  box.append(scroll);
  return box;
}
