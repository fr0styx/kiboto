/**
 * Charts for Drive Health, drawn as SVG elements. Colours come from the theme (currentColor and
 * CSS classes), so they work in light and dark.
 *
 * lineChart: a small line without axes (the "Every value" table's trend cells).
 * timeChart: a chart to read values from: dates along the bottom, the value with its unit up the
 * side, the warm and too-hot limits as dashed lines, a readout under the pointer or the arrow
 * keys, and every value as a table behind "Show values" (the text alternative).
 */
import { t } from '../i18n.js';
import { formatDate, formatDateTime, formatNumber } from '../format.js';

const NS = 'http://www.w3.org/2000/svg';
const DAY = 86400;

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

/** The points of a series scaled into a w x h box (time on x, value on y). */
export function scale(points, w, h, pad = 4) {
  if (!points || !points.length) return [];
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  let y0 = Math.min(...ys);
  let y1 = Math.max(...ys);
  if (y0 === y1) {
    y0 -= 1;
    y1 += 1;
  }
  const sx = x1 === x0 ? 0 : (w - 2 * pad) / (x1 - x0);
  const sy = (h - 2 * pad) / (y1 - y0);
  return points.map(([x, y]) => [x1 === x0 ? w / 2 : pad + (x - x0) * sx, h - pad - (y - y0) * sy]);
}

/** A line chart with an accessible name; `label` says what it shows in words. */
export function lineChart(points, { width = 320, height = 80, label = '', className = '' } = {}) {
  const svg = svgEl('svg', {
    viewBox: `0 0 ${width} ${height}`,
    width: '100%',
    height,
    role: 'img',
    class: `dh-chart ${className}`.trim(),
  });
  if (label) {
    const title = svgEl('title');
    title.textContent = label;
    svg.append(title);
  }
  const scaled = scale(points, width, height);
  if (scaled.length === 1) {
    svg.append(svgEl('circle', { cx: scaled[0][0], cy: scaled[0][1], r: 3, class: 'dh-chart-dot' }));
  } else if (scaled.length > 1) {
    const r = (v) => Math.round(v * 10) / 10;
    const d = scaled.map(([x, y], i) => `${i ? 'L' : 'M'}${r(x)} ${r(y)}`).join(' ');
    svg.append(svgEl('path', { d, class: 'dh-chart-line', fill: 'none' }));
  }
  return svg;
}

// --- the chart with axes ---------------------------------------------------------------------

/** Round tick values covering lo..hi: about `count` of them, at 1, 2 or 5 times a power of ten
 *  (and at least `minStep` apart: counters take whole numbers). */
export function niceTicks(lo, hi, count = 4, minStep = 0) {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
  if (hi < lo) [lo, hi] = [hi, lo];
  if (hi === lo) hi = lo + 1;
  const raw = (hi - lo) / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(minStep, [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) || 10 * mag);
  const out = [];
  for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step);
  if (out[out.length - 1] < hi) out.push(out[out.length - 1] + step);
  return out;
}

/** Midnight ticks across from..to (unix seconds), no more than `max` of them. */
export function dayTicks(from, to, max = 6) {
  const days = Math.max(1, Math.round((to - from) / DAY));
  const every = [1, 2, 7, 14, 30, 61].find((n) => days / n <= max) || 61;
  const start = new Date(from * 1000);
  start.setHours(0, 0, 0, 0);
  const out = [];
  for (let d = new Date(start); d.getTime() / 1000 <= to; d.setDate(d.getDate() + every)) {
    const ts = d.getTime() / 1000;
    if (ts >= from) out.push(ts);
  }
  return out;
}

/** The value range a chart shows: its points, the limit lines near them, and room above. */
function valueRange(points, limits, zeroBased, minStep = 0) {
  const ys = points.map((p) => p[1]);
  let lo = Math.min(...ys);
  let hi = Math.max(...ys);
  for (const l of limits) {
    // a limit far above the values would squash the line flat: shown only when it is near
    if (l.value <= hi * 1.6 + 5) hi = Math.max(hi, l.value);
  }
  if (zeroBased) lo = Math.min(0, lo);
  else lo = Math.floor(lo - Math.max(1, (hi - lo) * 0.1));
  if (hi === lo) hi = lo + 1;
  const ticks = niceTicks(lo, hi, 4, minStep);
  return { lo: ticks[0], hi: ticks[ticks.length - 1], ticks };
}

const LAYOUT = { left: 44, right: 12, top: 10, bottom: 24 };

/** Where a time and a value land in the drawing box. */
function mapper(box, from, to, lo, hi) {
  const w = box.width - LAYOUT.left - LAYOUT.right;
  const h = box.height - LAYOUT.top - LAYOUT.bottom;
  return {
    x: (ts) => LAYOUT.left + ((ts - from) / Math.max(1, to - from)) * w,
    y: (v) => LAYOUT.top + h - ((v - lo) / Math.max(1e-9, hi - lo)) * h,
    w,
    h,
  };
}

const r1 = (v) => Math.round(v * 10) / 10;

function linePath(points, map, step) {
  let d = '';
  points.forEach(([ts, v], i) => {
    const x = r1(map.x(ts));
    const y = r1(map.y(v));
    if (!i) d += `M${x} ${y}`;
    else if (step) d += ` H${x} V${y}`;
    else d += ` L${x} ${y}`;
  });
  return d;
}

/** The points cut into runs wherever two readings are more than `gap` seconds apart (0: one run). */
export function splitRuns(points, gap = 0) {
  const runs = [];
  for (const p of points) {
    const run = runs[runs.length - 1];
    if (run && (!gap || p[0] - run[run.length - 1][0] <= gap)) run.push(p);
    else runs.push([p]);
  }
  return runs;
}

/** A shaded band, "not read", for each stretch without readings (a sleeping drive, the machine off),
 *  also from the last reading to now. */
function gapBands(svg, runs, map, now, gap) {
  const spans = [];
  for (let i = 1; i < runs.length; i++) spans.push([runs[i - 1][runs[i - 1].length - 1][0], runs[i][0][0]]);
  const last = runs[runs.length - 1];
  if (gap && last && now - last[last.length - 1][0] > gap) spans.push([last[last.length - 1][0], now]);
  for (const [a, b] of spans) {
    const x1 = r1(map.x(a));
    const x2 = r1(map.x(b));
    if (x2 - x1 < 2) continue;
    const g = svgEl('g', { class: 'dh-tc-gap', 'aria-hidden': 'true' });
    g.append(svgEl('rect', { x: x1, y: LAYOUT.top, width: r1(x2 - x1), height: map.h }));
    if (x2 - x1 > 56) {
      const label = svgEl('text', {
        x: r1((x1 + x2) / 2),
        y: LAYOUT.top + map.h - 6, // at the foot: the limit lines' labels sit at the top
        'text-anchor': 'middle',
        class: 'dh-tc-tick',
      });
      label.textContent = t('dhh.not_read', 'not read');
      g.append(label);
    }
    svg.append(g);
  }
}

function axes(svg, map, ticks, xticks, fmt) {
  const grid = svgEl('g', { class: 'dh-tc-grid', 'aria-hidden': 'true' });
  for (const v of ticks) {
    const y = r1(map.y(v));
    grid.append(svgEl('line', { x1: LAYOUT.left, x2: LAYOUT.left + map.w, y1: y, y2: y }));
    const label = svgEl('text', { x: LAYOUT.left - 6, y: y + 4, 'text-anchor': 'end', class: 'dh-tc-tick' });
    label.textContent = `${fmt(v)}`;
    grid.append(label);
  }
  for (const ts of xticks) {
    const x = r1(map.x(ts));
    grid.append(svgEl('line', { x1: x, x2: x, y1: LAYOUT.top + map.h, y2: LAYOUT.top + map.h + 4 }));
    // a date at either end is kept inside the drawing
    const anchor = x > LAYOUT.left + map.w - 24 ? 'end' : x < LAYOUT.left + 24 ? 'start' : 'middle';
    const label = svgEl('text', { x, y: LAYOUT.top + map.h + 17, 'text-anchor': anchor, class: 'dh-tc-tick' });
    label.textContent = formatDate(ts, { month: 'short', day: 'numeric' }, '');
    grid.append(label);
  }
  svg.append(grid);
}

function limitLines(svg, map, limits, lo, hi, fmt) {
  for (const l of limits) {
    if (l.value < lo || l.value > hi) continue;
    const y = r1(map.y(l.value));
    const g = svgEl('g', { class: `dh-tc-limit ${l.className || ''}`.trim(), 'aria-hidden': 'true' });
    g.append(svgEl('line', { x1: LAYOUT.left, x2: LAYOUT.left + map.w, y1: y, y2: y }));
    const text = svgEl('text', {
      x: LAYOUT.left + map.w - 2,
      y: y - 4,
      'text-anchor': 'end',
      class: 'dh-tc-limit-label',
    });
    text.textContent = `${l.label} ${fmt(l.value)}`;
    g.append(text);
    svg.append(g);
  }
}

/** "3 Dec, 14:00: 38 °C" for the readout and the table. */
const pointText = (ts, v, fmt) =>
  t('dhp.chart_point', '{when}: {value}', {
    when: formatDateTime(ts, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }, ''),
    value: `${fmt(v)}`,
  });

/** The hover and arrow-key readout: a guide line and dot on the chart, the value in words below. */
function attachReadout(svg, points, map, fmt, readout) {
  const guide = svgEl('line', { class: 'dh-tc-guide', y1: LAYOUT.top, y2: LAYOUT.top + map.h, visibility: 'hidden' });
  const dot = svgEl('circle', { class: 'dh-tc-dot', r: 4, visibility: 'hidden' });
  svg.append(guide, dot);
  let at = -1;
  const show = (i) => {
    at = Math.max(0, Math.min(points.length - 1, i));
    const [ts, v] = points[at];
    const x = r1(map.x(ts));
    for (const [k, val] of [
      ['x1', x],
      ['x2', x],
      ['visibility', 'visible'],
    ])
      guide.setAttribute(k, String(val));
    dot.setAttribute('cx', String(x));
    dot.setAttribute('cy', String(r1(map.y(v))));
    dot.setAttribute('visibility', 'visible');
    readout.textContent = pointText(ts, v, fmt);
  };
  const nearest = (x) => {
    let best = 0;
    points.forEach(([ts], i) => {
      if (Math.abs(map.x(ts) - x) < Math.abs(map.x(points[best][0]) - x)) best = i;
    });
    return best;
  };
  let moveRaf = 0;
  let pendingX = 0;
  /** @type {DOMRect | null} */
  let cachedBox = null;
  const applyHover = () => {
    moveRaf = 0;
    if (!svg.isConnected) return;
    const box = cachedBox && cachedBox.width ? cachedBox : svg.getBoundingClientRect();
    if (!box.width) return;
    const vb = svg.viewBox.baseVal;
    const idx = nearest(((pendingX - box.left) / box.width) * (vb ? vb.width : box.width));
    if (idx !== at) show(idx);
  };
  svg.addEventListener('pointerenter', () => {
    cachedBox = svg.getBoundingClientRect();
  });
  svg.addEventListener('pointerdown', (e) => {
    cachedBox = svg.getBoundingClientRect();
    pendingX = e.clientX;
    applyHover();
  });
  svg.addEventListener('pointerleave', () => {
    cachedBox = null;
    if (moveRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(moveRaf);
      moveRaf = 0;
    }
  });
  svg.addEventListener('pointermove', (e) => {
    pendingX = e.clientX;
    if (moveRaf) return;
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applyHover);
    else applyHover();
  });
  svg.addEventListener('keydown', (e) => {
    const moves = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: points.length - 1 };
    if (!(e.key in moves)) return;
    e.preventDefault();
    show(at < 0 && e.key.startsWith('Arrow') ? points.length - 1 : moves[e.key]);
  });
  svg.addEventListener('focus', () => at < 0 && show(points.length - 1));
  return show;
}

/** Every value of the chart as a table, behind "Show values" (the chart's text alternative). */
function valuesTable(points, title, fmt) {
  const box = document.createElement('details');
  box.className = 'dh-tc-values';
  const summary = document.createElement('summary');
  summary.textContent = t('dhp.chart_show_values', 'Show values');
  const table = document.createElement('table');
  table.className = 'dh-readings';
  const cap = document.createElement('caption');
  cap.className = 'sr-only';
  cap.textContent = title;
  const head = document.createElement('tr');
  for (const text of [t('dhp.chart_when', 'When'), t('dhp.chart_value', 'Value')]) {
    const th = document.createElement('th');
    th.scope = 'col';
    th.textContent = text;
    head.append(th);
  }
  const body = document.createElement('tbody');
  for (const [ts, v] of [...points].reverse()) {
    const tr = document.createElement('tr');
    const when = document.createElement('th');
    when.scope = 'row';
    when.textContent = formatDateTime(ts, undefined, '');
    const val = document.createElement('td');
    val.textContent = `${fmt(v)}`;
    tr.append(when, val);
    body.append(tr);
  }
  const thead = document.createElement('thead');
  thead.append(head);
  table.append(cap, thead, body);
  const scroll = document.createElement('div');
  scroll.className = 'dh-tc-scroll';
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', title);
  scroll.append(table);
  box.append(summary, scroll);
  return box;
}

/**
 * A chart to read values from, as a <figure>. `points` are [unix seconds, value]; `days` is the
 * time shown, ending `now`. Options: title (says what it shows), unit ("°C", "TB", "%"), limits
 * ([{value, label, className}] dashed lines), step (counters: a staircase), zeroBased, digits,
 * className, width and height (the drawing's own units; it scales to the page), and `low`: a
 * second, fainter line under the first (a year's daily lowest temperature under its highest).
 */
export function timeChart(points, opts = {}) {
  const {
    title = '',
    unit = '',
    limits = [],
    days = 30,
    now = Date.now() / 1000,
    step = false,
    zeroBased = false,
    digits = 0,
    className = '',
    width = 600,
    height = 180,
    gap = 0,
    low = null,
  } = opts;
  const fig = document.createElement('figure');
  fig.className = `dh-tchart ${className}`.trim();
  // the value with its unit: "38 °C", "4.2 TB", "82%"
  const suffix = unit === '%' ? '%' : unit ? ` ${unit}` : '';
  const fmt = (v) => `${formatNumber(v, { maximumFractionDigits: digits })}${suffix}`;
  const from = now - days * DAY;
  const pts = (points || []).filter(([ts]) => ts >= from - 1 && ts <= now + DAY).sort((a, b) => a[0] - b[0]);
  const cap = document.createElement('figcaption');
  cap.className = 'dh-chart-label';
  cap.textContent = title;
  fig.append(cap);
  if (!pts.length) {
    const p = document.createElement('p');
    p.className = 'dh-hint';
    p.textContent = t('dhp.chart_empty', 'No readings in this time.');
    fig.append(p);
    return fig;
  }
  const box = { width, height };
  const lows = (low || []).filter(([ts]) => ts >= from - 1 && ts <= now + DAY).sort((a, b) => a[0] - b[0]);
  const range = valueRange([...pts, ...lows], limits, zeroBased, step ? 1 : 0);
  const map = mapper(box, from, now, range.lo, range.hi);
  const svg = svgEl('svg', {
    viewBox: `0 0 ${width} ${height}`,
    width: '100%',
    role: 'img',
    tabindex: 0,
    class: 'dh-tc',
    'aria-label': `${title}. ${t('dhp.chart_keys', 'Use the arrow keys to read each value.')}`,
  });
  axes(svg, map, range.ticks, dayTicks(from, now, width < 420 ? 4 : 7), fmt);
  limitLines(svg, map, limits, range.lo, range.hi, fmt);
  const runs = splitRuns(pts, gap);
  if (gap) gapBands(svg, runs, map, now, gap);
  for (const run of splitRuns(lows, gap))
    if (run.length > 1)
      svg.append(svgEl('path', { d: linePath(run, map, step), class: 'dh-chart-line is-low', fill: 'none' }));
  for (const run of runs) {
    if (run.length === 1)
      svg.append(svgEl('circle', { cx: r1(map.x(run[0][0])), cy: r1(map.y(run[0][1])), r: 3, class: 'dh-chart-dot' }));
    else svg.append(svgEl('path', { d: linePath(run, map, step), class: 'dh-chart-line', fill: 'none' }));
  }
  const readout = document.createElement('p');
  readout.className = 'dh-tc-readout';
  const last = pts[pts.length - 1];
  readout.textContent = pointText(last[0], last[1], fmt);
  attachReadout(svg, pts, map, fmt, readout);
  fig.append(svg, readout, valuesTable(pts, title, fmt));
  return fig;
}
