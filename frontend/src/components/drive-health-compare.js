/**
 * Drive Health: every drive side by side (board DrivesCompare). The drawn front of the NAS on top,
 * four stand-out cards (hottest, wearing fastest, oldest, warranty ended), then one sortable table,
 * worst score first: health, score, risk, 30-day trend, temperature against its warning limit,
 * wear, errors, age, size and warranty, the stand-out cells tinted. A filter keeps hard drives or
 * SSDs; a row, a name or a card opens that drive. Built from what the list already has and the
 * stored values (`extra.attrs`, by serial): nothing is read from the drives for it, and a sleeping
 * drive shows its last reading with its time. A column no drive has a value for (an older server
 * sends no score or risk) is left out. The trend (better, same or worse over 30 days) comes from
 * each drive's stored timeline (`extra.timelines`, by serial).
 */
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes, formatDate, formatNumber, formatTime } from '../format.js';
import { labelText, monthsLeft } from './drive-health-report.js';
import { degrees } from './drive-health-prefs.js';
import { driveName, kindWord, limitsOf, look } from './drive-health-home.js';
import { STATE, VERDICT_ICON, icon } from './drive-health-art.js';

const SEVERITY = { now: 0, soon: 1, watch: 2, unknown: 3, ok: 4 };
const YEAR_HOURS = 8766;
const ERROR_IDS = ['5', '187', '197', '198', 'nvme.media_errors']; // the counts that mean the disk itself

const raw0 = (attrs, id) => (attrs && attrs[id] && attrs[id].raw != null ? Number(attrs[id].raw) : null);

/** Rated writes used (%): NVMe's own figure, or 100 minus a SATA SSD's life-left value. */
export function wearOf(d, attrs) {
  if (d.wear_pct != null) return Number(d.wear_pct);
  const nvme = raw0(attrs, 'nvme.percentage_used');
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
  const counts = ERROR_IDS.map((id) => raw0(attrs, id)).filter((v) => v != null);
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
  if (trend === 'better') return { arrow: '↗', word: t('dhp.trend_better', 'Better') };
  if (trend === 'worse') return { arrow: '↘', word: t('dhp.trend_worse', 'Worse') };
  if (trend === 'same') return { arrow: '→', word: t('dhp.trend_same', 'Same') };
  return null;
}

const scoreOf = (d) => (d.score != null ? Number(d.score) : null);
const riskOf = (d) => (d.risk && d.risk.times != null ? Number(d.risk.times) : null);
const riskHigh = (d) => riskOf(d) != null && d.risk.band !== 'typical' && riskOf(d) > 1;
const warrantyEnd = (d, note) => (d.warranty && d.warranty.ends) || note(d).warranty_until || '';
const yearsOf = (d) =>
  t('dh.a_years', '{y, plural, one {# year} other {# years}}', {
    y: Math.round((d.power_on_hours / YEAR_HOURS) * 10) / 10,
  });

/** "May 2029" from "2029-05-31". */
function monthYear(until) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(until || ''));
  return m
    ? formatDate(new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])), { month: 'short', year: 'numeric' })
    : '';
}

/** Whether a warranty that ends on `until` (the end of that day) has ended by `from`. */
export function warrantyEnded(until, from = new Date()) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(until || ''));
  return Boolean(m) && new Date(Number(m?.[1]), Number(m?.[2]) - 1, Number(m?.[3]), 23, 59, 59) < from;
}

/** "until May 2029", "ended Mar 2026" or "unknown". */
export function warrantyShort(until, from = new Date()) {
  if (!monthYear(until)) return t('dh.cmp_unknown', 'unknown');
  return warrantyEnded(until, from)
    ? t('dh.cmp_w_ended', 'ended {date}', { date: monthYear(until) })
    : t('dh.cmp_w_until', 'until {date}', { date: monthYear(until) });
}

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
      text: (d) => driveName(d, extra.bays),
      value: (d) => String(driveName(d, extra.bays)).toLowerCase(),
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
      text: (d) => (d.power_on_hours ? yearsOf(d) : '–'),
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
      text: (d) => warrantyShort(warrantyEnd(d, note)),
      value: (d) => (warrantyEnd(d, note) ? (monthsLeft(warrantyEnd(d, note)) ?? Infinity) : Infinity),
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

const isSsd = (d) => ['ssd', 'nvme'].includes(d.kind) || String(d.dev || '').startsWith('nvme');

/** 'hdd', 'ssd' or '' (not known): what the filter keeps. */
export const kindOf = (d) => (isSsd(d) ? 'ssd' : d.kind === 'hdd' ? 'hdd' : '');

/** "02:10" today, else "7 Dec, 02:10": when a sleeping drive was last read. */
export function lastWhen(ts, now = Date.now() / 1000) {
  const same = new Date(ts * 1000).toDateString() === new Date(now * 1000).toDateString();
  return same ? formatTime(ts) : `${formatDate(ts, { day: 'numeric', month: 'short' })}, ${formatTime(ts)}`;
}

/**
 * The drives that stand out: {hot, wear, old, ended}, each {d, line, tone} or null. Hottest is the
 * warmest awake drive (red past its warning limit), wearing fastest the SSD with the most of its
 * rated writes used, oldest the one powered on longest, and warranty ended the one that ended first.
 */
export function standOuts(drives, notes, extra = {}) {
  const note = (d) => (d.serial && notes && notes[d.serial]) || {};
  const attrs = (d) => (extra.attrs && d.serial && extra.attrs[d.serial]) || null;
  const top = (list, by) => list.reduce((a, b) => (a == null || by(b) > by(a) ? b : a), null);
  const hot = top(
    (drives || []).filter((d) => d.temp != null && !d.asleep),
    (d) => d.temp
  );
  const worn = top(
    (drives || []).filter((d) => wearOf(d, attrs(d)) != null),
    (d) => wearOf(d, attrs(d))
  );
  const old = top(
    (drives || []).filter((d) => d.power_on_hours),
    (d) => d.power_on_hours
  );
  const ended = top(
    (drives || []).filter((d) => warrantyEnded(warrantyEnd(d, note))),
    (d) => -(monthsLeft(warrantyEnd(d, note)) ?? 0)
  );
  const warn = hot ? limitsOf(hot, extra.limits, notes)[0] : 0;
  return {
    hot: hot && {
      d: hot,
      tone: hot.temp >= warn ? 'is-crit' : '',
      line:
        hot.temp >= warn
          ? t('dh.cmp_over', '{temp}, over its {limit} limit', { temp: degrees(hot.temp), limit: degrees(warn) })
          : degrees(hot.temp),
    },
    wear: worn && {
      d: worn,
      tone: riskHigh(worn) ? 'is-warn' : '',
      line: [
        worn.power_on_hours
          ? t('dh.cmp_used_in', '{pct} % used in {age}', { pct: wearOf(worn, attrs(worn)), age: yearsOf(worn) })
          : t('dh.cmp_used', '{pct} % used', { pct: wearOf(worn, attrs(worn)) }),
        riskHigh(worn)
          ? t('dhp.c_risk_times', '{x}× usual', { x: formatNumber(riskOf(worn), { maximumFractionDigits: 1 }) })
          : '',
      ]
        .filter(Boolean)
        .join(': '),
    },
    old: old && { d: old, tone: '', line: t('dh.cmp_on_for', 'On for {age}', { age: yearsOf(old) }) },
    ended: ended && {
      d: ended,
      tone: 'is-warn',
      line: t('dh.cmp_since', 'Since {date}', { date: monthYear(warrantyEnd(ended, note)) }),
    },
  };
}

const CARD_ICONS = {
  hot: '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0z"/>',
  wear: '<path d="M12 3a9 9 0 1 0 9 9h-9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>',
  old: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  ended: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/>',
};

function cardsHtml(outs, bays) {
  const heads = {
    hot: t('dh.cmp_hottest', 'Hottest'),
    wear: t('dh.cmp_wearing', 'Wearing fastest'),
    old: t('dh.cmp_oldest', 'Oldest'),
    ended: t('dh.cmp_ended', 'Warranty ended'),
  };
  const items = Object.entries(outs).filter(([, o]) => o);
  if (!items.length) return '';
  return html`<ul class="dh-cmp-cards">
    ${items.map(([k, o]) => {
      const name = driveName(o.d, bays);
      return html`<li><button type="button" class="dh-cmp-card" data-cmp-dev="${o.d.dev}" aria-label="${heads[k]}: ${name}. ${o.line}">
        <span class="dh-cmp-ic" aria-hidden="true">${raw(`<svg viewBox="0 0 24 24" focusable="false">${CARD_ICONS[k]}</svg>`)}</span>
        <span class="dh-cmp-ctext"><span class="dh-cmp-chead">${heads[k]}</span><strong>${name}</strong><span class="dh-cmp-cline ${o.tone}">${o.line}</span></span>
      </button></li>`;
    })}
  </ul>`;
}

/** A bar 0–100 (score, wear, temperature), an SVG so no inline style is needed; `tick` marks a limit. */
const bar = (pct, tick = null) =>
  html`<svg class="dh-tbar dh-cmp-bar" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false">
    <rect class="dh-tbar-track" width="100" height="10" rx="5"></rect>
    <rect class="dh-tbar-fill" width="${Math.max(0, Math.min(100, Math.round(pct)))}" height="10" rx="5"></rect>
    ${tick != null ? html`<rect class="dh-tbar-tick" x="${tick}" y="0" width="1.5" height="10"></rect>` : ''}
  </svg>`;

const TONE = { ok: 'is-ok', watch: 'is-watch', soon: 'is-now', now: 'is-now' };

/** One cell's inside, and its class (`is-out` tints a stand-out). */
function cell(c, d, ctx) {
  const v = c.text(d);
  const dash = v === '–';
  if (c.key === 'health') {
    const lk = look({ ...d, asleep: false });
    const st = STATE[lk.cls] || 'st-cant';
    const pill = ['st-watch', 'st-soon'].includes(st) ? ' is-pill' : '';
    return {
      body: html`<span class="dh-cmp-v ${st}${pill}">${icon(VERDICT_ICON[st])}<span>${lk.word}</span></span>
        ${d.asleep && d.reading_ts ? html`<span class="dh-cmp-sub">${icon('sleep')}${t('dh.cmp_asleep_last', 'asleep, last {time}', { time: lastWhen(d.reading_ts, ctx.now) })}</span>` : ''}`,
    };
  }
  if (c.key === 'score' && !dash)
    return { body: html`<span class="dh-cmp-num">${v}</span>${bar(scoreOf(d) ?? 0)}`, cls: TONE[d.verdict] || '' };
  if (c.key === 'risk') return { body: v, cls: riskHigh(d) ? 'is-out is-strong' : '' };
  if (c.key === 'trend') {
    const tr = trendOf(d, (ctx.timelines && d.serial && ctx.timelines[d.serial]) || null);
    const words = trendWords(tr);
    if (!words) return { body: v };
    return {
      body: html`<span class="dh-trend is-${tr}"><span aria-hidden="true">${words.arrow} </span><span class="sr-only">${t('dhp.trend_said', 'Compared with 30 days ago:')}</span> ${words.word}</span>`,
      title: t('dhp.trend_title', 'Compared with 30 days ago: {word}', { word: words.word }),
    };
  }
  if (c.key === 'temp') {
    if (d.temp == null) return { body: t('dh.cmp_no_reading', 'no reading'), cls: 'is-soft' };
    const [warn] = limitsOf(d, ctx.limits, ctx.notes);
    const top = warn / 0.8; // the warning limit sits at four fifths of the bar
    const over = !d.asleep && d.temp >= warn;
    const tone = d.asleep ? 'is-asleep' : over ? 'is-now' : 'is-ok';
    const words =
      d.asleep && d.reading_ts
        ? html` ${icon('sleep')}${t('dh.cmp_at', 'at {time}', { time: lastWhen(d.reading_ts, ctx.now) })}`
        : '';
    return {
      body: html`<span class="dh-cmp-num">${v}${words}</span>${bar((d.temp / top) * 100, 80)}`,
      cls: `${tone}${over ? ' is-out is-hot' : ''}`,
    };
  }
  if (c.key === 'wear') {
    const w = wearOf(d, (ctx.attrs && d.serial && ctx.attrs[d.serial]) || null);
    if (w == null) return { body: kindOf(d) === 'hdd' ? t('dhh.hdd', 'Hard drive') : v, cls: 'is-soft' };
    return {
      body: html`<span class="dh-cmp-num">${t('dh.cmp_used', '{pct} % used', { pct: formatNumber(w) })}</span>${bar(w)}`,
      cls: `${w >= 80 ? 'is-now' : ctx.outs.wear?.d === d ? 'is-watch' : 'is-ok'}${ctx.outs.wear?.d === d ? ' is-out is-strong' : ''}`,
    };
  }
  if (c.key === 'age') return { body: v, cls: ctx.outs.old?.d === d ? 'is-out' : '' };
  if (c.key === 'warranty') {
    const end = warrantyEnd(d, ctx.note);
    return { body: v, cls: warrantyEnded(end) ? 'is-out is-strong' : monthYear(end) ? '' : 'is-soft' };
  }
  return { body: v, cls: dash ? 'is-soft' : '' };
}

/** The table's rows: the drive (a button that opens it), then a cell per shown column. */
function rowsHtml(list, cols, ctx) {
  return list.map((d) => {
    const sub = [kindWord(d), ctx.pools && ctx.pools.get(d.dev)?.name].filter(Boolean).join(' · ');
    const name = driveName(d, ctx.bays);
    return html`<tr class="dh-cmp-row" data-cmp-dev="${d.dev}">
      <th scope="row"><button type="button" class="dh-cmp-name" data-cmp-dev="${d.dev}"><strong>${name}</strong>${sub ? html`<span class="dh-cmp-sub">${sub}</span>` : ''}</button></th>
      ${cols.slice(1).map((c) => {
        const x = cell(c, d, ctx);
        return html`<td data-label="${c.head}" class="dh-cmp-${c.key} ${x.cls || ''}" ${x.title ? html`title="${x.title}"` : ''}>${x.body}</td>`;
      })}
    </tr>`;
  });
}

/** What the table says about its order: worst score first, else only how to use it. */
const hintFor = (key, reverse) =>
  [
    key === 'score' && !reverse ? t('dh.cmp_worst_first', 'Worst score first.') : '',
    t('dh.compare_hint', 'Sort by a column; choose a drive to open it.'),
  ]
    .filter(Boolean)
    .join(' ');

/** The whole view as HTML. `s`: {key, reverse, kind}. */
function viewHtml(drives, notes, s, extra) {
  const all = drives || [];
  const kinds = new Set(all.map(kindOf));
  const list = s.kind === 'all' ? all : all.filter((d) => kindOf(d) === s.kind);
  const note = (d) => (d.serial && notes && notes[d.serial]) || {};
  const outs = standOuts(list, notes, extra);
  const ctx = { ...extra, notes, note, outs, now: extra.now };
  const cols = shownColumns(list, notes, extra);
  const seg = (k, word) =>
    html`<button type="button" class="dh-seg-b" data-cmp-kind="${k}" aria-pressed="${s.kind === k ? 'true' : 'false'}">${word}</button>`;
  const title = t('dh.compare', 'All drives side by side');
  return html`<div class="dh-dhead dh-cmp-head">
      <button type="button" class="dh-back dh-hbtn dh-ibtn" data-dh-back aria-label="${t('dhp.back', 'All drives')}" data-i18n-aria-label="dhp.back" title="${t('dhp.back', 'All drives')}" data-i18n-title="dhp.back">${raw('<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>')}</button>
      <div class="dh-dhead-name">
        <h3 class="dh-title dh-ptitle" id="dh-detail-title" tabindex="-1">${title}</h3>
        <p class="dh-sub">${t('dh.cmp_sub', 'From the readings Drive health already keeps: nothing is read from the drives, and no drive is woken.')}</p>
      </div>
      ${
        kinds.has('hdd') && kinds.has('ssd')
          ? html`<span class="dh-set-parts dh-cmp-kinds" role="group" aria-label="${t('dh.cmp_show', 'Show')}" data-i18n-aria-label="dh.cmp_show">
              ${seg('all', t('dh.cmp_all', 'All {n}', { n: all.length }))}${seg('hdd', t('dh.cmp_hdds', 'Hard drives'))}${seg('ssd', t('dh.cmp_ssds', 'SSDs'))}
            </span>`
          : ''
      }
    </div>
    ${extra.front ? raw(String(extra.front)) : ''}
    ${cardsHtml(outs, extra.bays)}
    <div class="dh-cmp-count"><h4>${t('hwo.n_drives', '{n, plural, one {# drive} other {# drives}}', { n: list.length })}</h4><span class="dh-hint">${hintFor(s.key, s.reverse)}</span></div>
    <div class="dh-compare-scroll" tabindex="0" role="region" aria-label="${title}">
      <table class="dh-readings dh-compare-table" data-cards>
        <thead><tr>${cols.map(
          (c) =>
            html`<th scope="col" ${c.key === s.key ? raw(`aria-sort="${s.reverse ? 'descending' : 'ascending'}"`) : ''}><button type="button" class="dh-sort" data-cmp-sort="${c.key}">${c.head}${c.key === s.key ? html`<span aria-hidden="true">${s.reverse ? ' ↑' : ' ↓'}</span>` : ''}</button></th>`
        )}</tr></thead>
        <tbody>${rowsHtml(sortDrives(list, notes, s.key, s.reverse, extra), cols, ctx)}</tbody>
      </table>
    </div>
    <p class="dh-legend dh-cmp-legend">
      ${cols.some((c) => c.key === 'score') ? html`<span><strong>${t('dhp.c_score', 'Score')}</strong> ${t('dh.cmp_l_score', '100 = like new; it drops with warning signs.')}</span>` : ''}
      ${cols.some((c) => c.key === 'risk') ? html`<span><strong>${t('dhp.c_risk', 'Risk')}</strong> ${t('dh.cmp_l_risk', 'compared with drives of the same model and age.')}</span>` : ''}
      <span><i class="dh-cmp-tick" aria-hidden="true"></i>${t('dh.cmp_l_tick', 'its warning limit')}</span>
      <span><i class="dh-cmp-tint" aria-hidden="true"></i>${t('dh.cmp_l_out', 'stands out')}</span>
    </p>`;
}

/**
 * The view, as an element. `onPick(dev)` opens a drive (a row, its name or a stand-out card); a
 * header button sorts by its column (again: the other way round); the filter keeps one kind.
 * `extra`: {attrs, timelines, bays (dev -> slot), pools (dev -> pool), limits, front (the drawn
 * front's HTML), now}. Sorted worst score first while some drive has a score, else worst verdict.
 */
export function compareTable(drives, notes, onPick, key = 'score', reverse = false, extra = {}) {
  const box = document.createElement('div');
  box.className = 'dh-compare';
  const scored = (drives || []).some((d) => scoreOf(d) != null);
  const s = { key: key === 'score' && !scored ? 'health' : key, reverse, kind: 'all' };
  // a table wider than the pane fades at the side that has more, so it reads as one that scrolls
  const cue = (el) => el.classList.toggle('is-more', el.scrollLeft + el.clientWidth < el.scrollWidth - 1);
  const draw = (focus = '') => {
    box.innerHTML = String(viewHtml(drives, notes, s, extra));
    const scroll = /** @type {HTMLElement} */ (box.querySelector('.dh-compare-scroll'));
    scroll.addEventListener('scroll', () => cue(scroll), { passive: true });
    requestAnimationFrame(() => cue(scroll));
    if (focus) /** @type {HTMLElement | null} */ (box.querySelector(focus))?.focus();
  };
  box.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const sort = /** @type {HTMLElement | null} */ (target.closest('[data-cmp-sort]'));
    if (sort) {
      const k = sort.dataset.cmpSort || 'health';
      s.reverse = k === s.key ? !s.reverse : false;
      s.key = k;
      return draw(`[data-cmp-sort="${k}"]`);
    }
    const kind = /** @type {HTMLElement | null} */ (target.closest('[data-cmp-kind]'));
    if (kind) {
      s.kind = kind.dataset.cmpKind || 'all';
      return draw(`[data-cmp-kind="${s.kind}"]`);
    }
    const pick = /** @type {HTMLElement | null} */ (target.closest('[data-cmp-dev]'));
    if (pick && !target.closest('[data-dh-dev]')) onPick(pick.dataset.cmpDev);
    return undefined;
  });
  draw();
  return box;
}
