/**
 * How fast a cloud sync goes (later-sync): a small graph and Now / Average / Peak on a running pair, the Average
 * of each finished run in History, a run's graph in its details and a pair's last 24 hours. Hand-drawn SVG, as in
 * Monitor: no chart library. The numbers come from Sync Hub (`speed`: samples of [seconds, bytes per second]).
 */
import { formatBytes, formatNumber, formatTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('syspeed');

const DAY_S = 86400;
const MIN_SHARE = 0.015;

/** "12.4 MB/s" @param {number} bps */
export function rateText(bps) {
  return t('syspeed.rate', '{size}/s', { size: formatBytes(Math.max(0, Number(bps) || 0)) });
}

/** A run's samples as [seconds, bytes per second], only the well-formed ones. @param {any} speed */
function samplesOf(speed) {
  const raw0 = Array.isArray(speed?.samples) ? speed.samples : [];
  return raw0
    .filter((p) => Array.isArray(p) && Number.isFinite(Number(p[0])) && Number.isFinite(Number(p[1])))
    .map((p) => [Math.max(0, Number(p[0])), Math.max(0, Number(p[1]))]);
}

/** Whether a run has a speed to show. @param {any} speed */
export function hasSpeed(speed) {
  return samplesOf(speed).length > 0;
}

/** "3 min 58 sec" @param {number} secs */
export function tookText(secs) {
  const total = Math.max(0, Math.round(Number(secs) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h) return t('syspeed.took_h', '{h} h {m} min', { h: formatNumber(h), m: formatNumber(m) });
  if (m) return t('syspeed.took_m', '{m} min {s} sec', { m: formatNumber(m), s: formatNumber(s) });
  return t('syspeed.took_s', '{s} sec', { s: formatNumber(s) });
}

/** Points of a line through `values` placed at `xs` (0..1) in a w×h box, the top at `hi`. */
function linePoints(xs, values, w, h, hi, pad) {
  return values.map((v, i) => {
    const x = Math.round(xs[i] * w * 10) / 10;
    const y = Math.round((h - pad - (Math.min(v, hi) / hi) * (h - pad * 2)) * 10) / 10;
    return `${x},${y}`;
  });
}

/** One line and the area under it. @param {string[]} pts @param {number} h */
function lineShapes(pts, h) {
  if (pts.length === 1) {
    const [x, y] = pts[0].split(',');
    return html`<circle class="syspeed-dot" cx="${x}" cy="${y}" r="2.5"></circle>`;
  }
  const first = pts[0].split(',')[0];
  const last = pts[pts.length - 1].split(',')[0];
  return html`<polygon class="syspeed-fill" points="${`${first},${h} ${pts.join(' ')} ${last},${h}`}"></polygon>
    <polyline class="syspeed-line" points="${pts.join(' ')}"></polyline>`;
}

/** The small graph of a run so far (from its start: 0 bytes per second). @param {any} speed @param {string} label */
function sparkSvg(speed, label) {
  const pts = samplesOf(speed);
  const w = 150;
  const h = 28;
  const all = [[0, 0], ...pts];
  const end = all[all.length - 1][0] || 1;
  const hi = Math.max(1, ...all.map((p) => p[1]));
  const coords = linePoints(
    all.map((p) => p[0] / end),
    all.map((p) => p[1]),
    w,
    h,
    hi,
    2
  );
  return html`<svg class="syspeed-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${label}">
    ${lineShapes(coords, h)}
  </svg>`;
}

/** "Now 12.4 MB/s · Average 9.8 MB/s · Peak 18.1 MB/s" as stat pieces. @param {[string, number][]} stats */
function statsHtml(stats) {
  return html`${stats.map(
    ([word, value], i) =>
      html`${i ? html` <span class="syspeed-sep" aria-hidden="true">·</span> ` : ''}<span class="syspeed-stat">${word} <b>${value}</b></span>`
  )}`;
}

/**
 * A running pair's speed, under its progress bar: the graph so far and Now / Average / Peak.
 * @param {any} speed the pair's `speed` from the overview (null before rclone's first stats)
 */
export function liveHtml(speed) {
  if (!hasSpeed(speed)) {
    return html`<p class="syspeed-live syspeed-wait">${t('syspeed.wait', 'Speed shows after the first few seconds.')}</p>`;
  }
  return html`<div class="syspeed-live">
    ${sparkSvg(speed, t('syspeed.spark_label', 'Speed of this run so far'))}
    <span class="syspeed-stats">
      ${statsHtml([
        [t('syspeed.now', 'Now'), rateText(speed.now)],
        [t('syspeed.average', 'Average'), rateText(speed.average)],
        [t('syspeed.peak', 'Peak'), rateText(speed.peak)],
      ])}
    </span>
  </div>`;
}

/** The History table's Average column heading. */
export function averageHead() {
  return t('syspeed.average', 'Average');
}

/** A run's Average in the History table ("—" for runs without a speed: previews and older runs). @param {any} run */
export function averageCell(run) {
  return hasSpeed(run?.speed)
    ? rateText(run.speed.average)
    : html`<span class="syspeed-none" title="${t('syspeed.no_speed', 'No speed was measured for this run.')}">—</span>`;
}

/**
 * A plot with its labels: the speed axis (top, middle, 0) on the left and `left` / `right` under it.
 * @param {{xs: number[], values: number[]}[]} lines each with x from 0 to 1
 * @param {{label: string, left: string, right: string, hi: number, tall?: boolean}} o
 */
function plotHtml(lines, o) {
  const w = 600;
  const h = o.tall ? 150 : 96;
  const hi = Math.max(1, o.hi * 1.1);
  return html`<div class="syspeed-plot${o.tall ? ' is-tall' : ''}" role="img" aria-label="${o.label}">
    <span class="syspeed-axis syspeed-y-top" aria-hidden="true">${rateText(hi)}</span>
    <span class="syspeed-axis syspeed-y-mid" aria-hidden="true">${rateText(hi / 2)}</span>
    <span class="syspeed-axis syspeed-y-0" aria-hidden="true">0</span>
    <svg class="syspeed-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
      <line class="syspeed-grid" x1="0" y1="1" x2="${w}" y2="1"></line>
      <line class="syspeed-grid" x1="0" y1="${h / 2}" x2="${w}" y2="${h / 2}"></line>
      <line class="syspeed-grid" x1="0" y1="${h - 1}" x2="${w}" y2="${h - 1}"></line>
      ${lines.map((ln) => lineShapes(linePoints(ln.xs, ln.values, w, h, hi, 1), h))}
    </svg>
    <span class="syspeed-axis syspeed-x-left" aria-hidden="true">${o.left}</span>
    <span class="syspeed-axis syspeed-x-right" aria-hidden="true">${o.right}</span>
  </div>`;
}

/**
 * A finished run's speed, in its details in History: Average / Peak / Took and its graph from start to end.
 * @param {any} run a History entry with `speed`
 */
export function runDetailHtml(run) {
  const speed = run?.speed;
  if (!hasSpeed(speed)) return raw('');
  const pts = [[0, 0], ...samplesOf(speed)];
  const end = pts[pts.length - 1][0] || 1;
  const startS = Number(speed.started_at || run.started_at || 0);
  const label = t('syspeed.run_title', 'Speed during this run');
  return html`<div class="syspeed-run">
    <div class="syspeed-head">
      <b class="syspeed-title">${label}</b>
      <span class="syspeed-stats">
        ${statsHtml([
          [t('syspeed.average', 'Average'), rateText(speed.average)],
          [t('syspeed.peak', 'Peak'), rateText(speed.peak)],
          [t('syspeed.took', 'Took'), tookText(run.duration_s || speed.seconds)],
        ])}
      </span>
    </div>
    ${plotHtml([{ xs: pts.map((p) => p[0] / end), values: pts.map((p) => p[1]) }], {
      label,
      left: startS ? formatTime(new Date(startS * 1000)) : '0',
      right: startS ? formatTime(new Date((startS + end) * 1000)) : tookText(end),
      hi: Math.max(...pts.map((p) => p[1])),
    })}
    <span class="syspeed-note">${t('syspeed.every', 'Samples every {s} seconds while it ran.', { s: formatNumber(Number(speed.every) || 5) })}</span>
  </div>`;
}

/**
 * A pair's last 24 hours in its History: each run's speed where it happened, with the number of runs, what they
 * moved and the fastest moment.
 * @param {any[]} runs the pair's History entries
 * @param {{nowS: number, since: string}} o now (seconds) and the words for 24 hours ago ("Yesterday 23:40")
 */
export function dayHtml(runs, { nowS, since }) {
  const from = nowS - DAY_S;
  const recent = (Array.isArray(runs) ? runs : []).filter(
    (r) => r && r.kind !== 'preview' && Number(r.finished_at || r.started_at || 0) >= from
  );
  const measured = recent.filter((r) => hasSpeed(r.speed));
  const label = t('syspeed.day_title', 'Speed in the last 24 hours');
  const lines = measured.map((r) => {
    const start = Number(r.speed.started_at || r.started_at || 0);
    const samples = samplesOf(r.speed);
    const end = samples[samples.length - 1][0] || 1;
    // a run of a few minutes would be a hairline on a day: each is drawn at least MIN_SHARE of it wide, back to 0
    const stretch = Math.max(end, DAY_S * MIN_SHARE) / end;
    const pts = [[0, 0], ...samples, [end, 0]];
    return {
      xs: pts.map((p) => Math.min(1, Math.max(0, (start - from + p[0] * stretch) / DAY_S))),
      values: pts.map((p) => p[1]),
    };
  });
  const peak = Math.max(0, ...measured.map((r) => Number(r.speed.peak) || 0));
  const moved = recent.reduce((sum, r) => sum + (Number(r.bytes_transferred) || 0), 0);
  return html`<div class="syspeed-day">
    <div class="syspeed-head">
      <b class="syspeed-title">${label}</b>
      <span class="syspeed-stats">
        ${statsHtml([
          [t('syspeed.runs', 'Runs'), formatNumber(recent.length)],
          [t('syspeed.moved', 'Moved'), formatBytes(moved)],
          [t('syspeed.peak', 'Peak'), rateText(peak)],
        ])}
      </span>
    </div>
    ${
      lines.length
        ? plotHtml(lines, { label, left: since, right: t('syspeed.now', 'Now'), hi: peak, tall: true })
        : html`<p class="syspeed-note">${t('syspeed.day_none', 'No run in the last 24 hours measured its speed.')}</p>`
    }
  </div>`;
}

/** Whether any pair is running now: the Sync window then asks again every few seconds. @param {any} overview */
export function anyRunning(overview) {
  const pairs = Array.isArray(overview?.cloud_pairs) ? overview.cloud_pairs : [];
  return pairs.some((p) => p && (p.running || p.status === 'syncing'));
}

export const POLL_MS = 5000;
