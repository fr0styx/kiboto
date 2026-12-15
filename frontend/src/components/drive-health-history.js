/**
 * Drive Health, History: charts with dates and units of a drive's temperature (with its warm and
 * too-hot limits), every error counter that ever moved, an SSD's wear and the data written, over
 * today, 30 or 90 days, or a year. All from the stored readings: no drive is woken for them.
 *
 * Temperature and counters come from /api/drives/history (by device), wear and data written from
 * the stored values (/api/drives/attributes, by serial). A year comes from the daily summary the
 * server keeps (each day's highest and lowest temperature, wear and data written), its error
 * counters from the last 90 days. A server that keeps fewer days answers with what it has, and
 * the chart says so.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatNumber } from '../format.js';
import { timeChart } from './drive-charts.js';
import { inUnit, myDrivePrefs, unitMark, unitText } from './drive-health-prefs.js';

export const RANGES = [1, 30, 90, 365]; // today, a month, every reading kept (90 days), a year (one a day)
const DAY = 86400;

export const COUNTER_NAMES = {
  reallocated_sectors: () => t('dh.r_realloc', 'Replaced sectors'),
  pending_sectors: () => t('dh.r_pending', 'Sectors waiting to be replaced'),
  offline_uncorrectable: () => t('dh.r_offline', 'Unreadable sectors'),
  crc_errors: () => t('dh.r_crc', 'Cable transfer errors'),
  command_timeouts: () => t('dh.r_timeouts', 'Command timeouts'),
  spin_retries: () => t('dh.r_spin', 'Spin-up retries'),
  nvme_media_errors: () => t('dh.r_media', 'Media errors'),
  reported_uncorrectable: () => t('dh.r_reported', 'Errors it could not correct'),
  nonmedium_errors: () => t('dh.r_nonmedium', 'Errors outside the disk surface'),
  nvme_err_entries: () => t('dh.r_errlog', 'Entries in the error log'),
};

export const counterName = (key) => (COUNTER_NAMES[key] || (() => key))();

/** Rated writes used (%) over time: NVMe's own figure, else 100 minus a SATA SSD's life left. */
export function wearSeries(attrs) {
  const a = attrs || {};
  if (a['nvme.percentage_used'] && a['nvme.percentage_used'].points.length) return a['nvme.percentage_used'].points;
  for (const id of ['231', '233', '177']) {
    const vals = a[id] && a[id].values;
    if (vals && vals.length) return vals.map(([ts, v]) => [ts, 100 - v]);
  }
  return [];
}

/** Data written over time, in TB: NVMe data units (512,000 bytes) or ATA 241 counted in LBAs. */
export function writtenSeries(attrs) {
  const a = attrs || {};
  const nvme = a['nvme.data_units_written'];
  if (nvme && nvme.points.length) return nvme.points.map(([ts, v]) => [ts, (v * 512000) / 1e12]);
  const lbas = a['241'];
  if (lbas && /lba/i.test(String(lbas.name || '')) && lbas.points.length)
    return lbas.points.map(([ts, v]) => [ts, (v * 512) / 1e12]);
  return [];
}

/** The warm and too-hot limits for the temperature chart: the server's, the owner's, else usual. */
export function tempLimits(health, notes, nvme) {
  const lim = (health && health.temp_limits) || null;
  let warm = lim && (lim.warm ?? lim[0]);
  let hot = lim && (lim.hot ?? lim[1]);
  if (warm == null && notes && notes.temp_limit) [warm, hot] = [notes.temp_limit, notes.temp_limit + 10];
  if (warm == null) {
    const f = ((health && health.findings) || []).find((x) => ['warm', 'too_hot'].includes(x.code) && x.params);
    if (f && f.code === 'warm' && f.params.limit != null) warm = Number(f.params.limit);
    if (f && f.code === 'too_hot' && f.params.limit != null) hot = Number(f.params.limit);
  }
  if (warm == null) warm = nvme ? 70 : 50;
  if (hot == null) hot = nvme ? 75 : 55;
  return [
    { value: warm, label: t('dhp.limit_warm', 'Warm'), className: 'is-warm' },
    { value: hot, label: t('dhp.limit_hot', 'Too hot'), className: 'is-hot' },
  ];
}

const note = (text) => {
  const p = document.createElement('p');
  p.className = 'dh-hint';
  p.textContent = text;
  return p;
};

function counterCharts(box, h, days, width) {
  const names = Object.keys(h.counters || {});
  for (const key of names) {
    const c = h.counters[key];
    const name = counterName(key);
    const rose = c.last > c.first;
    const title = rose
      ? t('dh.h_rose', '{name}: rose from {a} to {b}', { name, a: c.first, b: c.last })
      : t('dh.h_steady', '{name}: steady at {b}', { name, b: c.last });
    box.append(
      timeChart(c.points, {
        title,
        days,
        width,
        step: true,
        zeroBased: true,
        height: 120,
        className: rose ? 'is-rising' : '',
      })
    );
  }
  if (!names.length) {
    const p = note(t('dh.h_clean', 'No error counter has moved in this time.'));
    p.className = 'dh-hint';
    box.append(p);
  }
}

function lifeCharts(box, attrs, days, width, h = null) {
  // a year: the daily summary's wear and data written (the stored values go back 90 days)
  const daily = Boolean(h && h.daily);
  const wear = daily ? h.wear || [] : wearSeries(attrs);
  if (wear.length) {
    const title = t('dhp.h_wear', 'Rated writes used: {a}% to {b}%', {
      a: formatNumber(wear[0][1]),
      b: formatNumber(wear[wear.length - 1][1]),
    });
    box.append(timeChart(wear, { title, unit: '%', days, width, zeroBased: true, height: 120 }));
  }
  const written = daily ? h.written || [] : writtenSeries(attrs);
  if (written.length) {
    const added = written[written.length - 1][1] - written[0][1];
    const title = t('dhp.h_written', 'Data written: {total} TB in all, {added} TB in this time', {
      total: formatNumber(written[written.length - 1][1], { maximumFractionDigits: 1 }),
      added: formatNumber(added, { maximumFractionDigits: 1 }),
    });
    box.append(timeChart(written, { title, unit: 'TB', days, width, digits: 1, height: 120 }));
  }
}

/**
 * The History body for one time range: temperature, the counters that moved, wear and data
 * written. `opts`: days, limits (temperature lines), attrs (stored values), kept (days the
 * server keeps, when fewer than asked).
 */
export function historyBody(h, opts = {}) {
  const { days = 30, limits = [], attrs = null, kept = null, width = 600 } = opts;
  const box = document.createElement('div');
  box.className = 'dh-history-charts';
  if (!h || !h.samples) {
    box.append(note(t('dh.history_none', 'No readings stored yet; they build up over the next days.')));
    lifeCharts(box, attrs, days, width);
    return box;
  }
  if (kept && kept < days)
    box.append(note(t('dhp.h_kept', 'Readings are kept for {n, plural, one {# day} other {# days}}.', { n: kept })));
  if (h.daily)
    box.append(
      note(
        t(
          'dhh.h_daily',
          'A year shows each day’s highest and lowest temperature. The error counts cover the last 90 days.'
        )
      )
    );
  if (h.temp) {
    const title = unitText(
      t('dh.h_temp', 'Temperature: {min}–{max} °C, average {avg} °C', {
        min: Math.round(h.temp.min),
        max: Math.round(h.temp.max),
        avg: formatNumber(h.temp.avg, { maximumFractionDigits: 1 }), // "38,4" in German (A11-UX-23)
      })
    );
    // in the person's unit (°C or °F): the readings and the limit lines alike
    const conv = (list) => (list || []).map(([ts, v]) => [ts, v == null ? v : inUnit(v)]);
    const lines = limits.map((l) => ({ ...l, value: inUnit(l.value) }));
    // a stretch of two hours without a reading shows as "not read": a sleeping drive is not read
    // (a year: a day without a row); a year draws each day's lowest reading under its highest
    box.append(
      timeChart(conv(h.temp.points), {
        title,
        unit: unitMark(),
        days,
        limits: lines,
        width,
        className: 'is-temp',
        gap: h.daily ? 2 * DAY : 7200,
        low: h.daily ? conv(h.temp.low) : null,
      })
    );
  }
  counterCharts(box, h, days, width);
  lifeCharts(box, attrs, days, width, h);
  return box;
}

/** "Today", "30 days", "1 year": a range's name on its button. */
export const rangeWord = (d) =>
  d === 1
    ? t('dhh.today', 'Today')
    : d === 365
      ? t('dhh.year', '1 year')
      : t('dhp.range_days', '{n, plural, one {# day} other {# days}}', { n: d });

/** The Today / 30 / 90-day / 1-year switch. */
export const rangeSwitchHtml = (days) =>
  `<div class="dh-range" role="group" aria-label="${escapeHtml(t('dhp.range', 'Time shown'))}" data-i18n-aria-label="dhp.range">${RANGES.map(
    (d) =>
      `<button type="button" class="btn-pill-toggle is-small${d === days ? ' active' : ''}" data-dh-range="${d}" aria-pressed="${d === days}">${escapeHtml(rangeWord(d))}</button>`
  ).join('')}</div>`;

/**
 * Draws the History section into `host` and redraws it on the range switch. `ctx`: dev, serial,
 * limits, first (the 30-day answer already read, a promise), firstAttrs (the 30-day stored values
 * already read, a promise), isCurrent().
 */
export function mountHistory(host, ctx) {
  if (!host) return;
  const cache = new Map();
  if (ctx.first) cache.set(30, ctx.first);
  const read = (days) => {
    if (!cache.has(days))
      cache.set(days, api.get(`/api/drives/history?dev=${encodeURIComponent(ctx.dev)}&days=${days}`));
    return cache.get(days);
  };
  const attrsCache = new Map();
  if (ctx.firstAttrs) attrsCache.set(30, ctx.firstAttrs); // the page read them already
  const readAttrs = (days) => {
    if (!ctx.serial) return Promise.resolve(null);
    if (!attrsCache.has(days))
      attrsCache.set(
        days,
        api
          .get(`/api/drives/attributes?serial=${encodeURIComponent(ctx.serial)}&days=${days}`)
          .then((d) => (d && d.attributes) || null)
          .catch(() => null)
      );
    return attrsCache.get(days);
  };
  const draw = async (days) => {
    host.innerHTML = rangeSwitchHtml(days);
    const body = document.createElement('div');
    body.className = 'dh-history-body';
    const hint = document.createElement('p');
    hint.className = 'dh-hint';
    hint.textContent = t('dh.loading', 'Loading…');
    body.append(hint);
    host.append(body);
    try {
      const [data, attrs] = await Promise.all([read(days), readAttrs(days)]);
      if (!ctx.isCurrent() || !body) return;
      const kept = data && data.days != null && data.days < days ? data.days : null;
      // drawn at the section's own width: one unit of the drawing is one pixel, so text keeps its size
      const width = Math.max(300, Math.min(960, body.clientWidth || 600));
      body.replaceChildren(historyBody(data && data.history, { days, limits: ctx.limits, attrs, kept, width }));
    } catch (e) {
      if (body) body.textContent = t('dh.history_failed', 'Could not load the history.');
    }
  };
  host.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('[data-dh-range]');
    if (!btn) return;
    const days = Number(btn.getAttribute('data-dh-range'));
    draw(days).then(() => /** @type {HTMLElement | null} */ (host.querySelector(`[data-dh-range="${days}"]`))?.focus());
  });
  // the person's own starting range (Drive Health → Settings → For me), else Today
  const start = RANGES.includes(Number(myDrivePrefs().range)) ? Number(myDrivePrefs().range) : 1;
  return draw(ctx.days || start);
}
