import { kbZoomPlugin } from './chart-zoom.js'; // replaces chartjs-plugin-zoom and hammerjs (ARC-15)
/**
 * Kiboto Historical Metrics Chart
 * Multi-device time-series telemetry for CPU, RAM, individual Disks, and Fans.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatFixed } from '../format.js';
import { showState } from './state-block.js';
import {
  REFRESH_MS,
  axisRange,
  chartColors,
  driveNames,
  driveSeries,
  fanSeries,
  pointLabel,
  readingNote,
  readingPills,
} from './metrics-view.js';

let _metricsChart = null;
let _metricsChartGroup = null;
let _metricsChartCanvas = null;
let _metricsRange = '24h';
// 'system' | 'disks' | 'network' | 'fans'; it opens on the person's last choice (kept with their
// account, savedGroup) or on the processor and memory. "All" drew °C and % on one axis and is gone: every
// line it had is in Processor and memory or in Drives.
let _metricsGroup = 'system';
let _cachedData = null;
let _ChartLib = null;
let _renderRequestId = 0;
let _refreshTimer = null;
let _zoomed = false;

const DISK_COLORS = [
  '#33cdb8', // teal
  '#46c776', // green
  '#f5a623', // amber
  '#a78bfa', // purple
  '#f87171', // red
  '#38bdf8', // sky
  '#fbbf24', // yellow
  '#ec4899', // pink
];

const FAN_COLORS = [
  '#33cdb8', // Fan 1 (Rear)
  '#46c776', // Fan 2 (Disks)
  '#f5a623', // Fan 3 (CPU)
];

async function getChart() {
  if (!_ChartLib) {
    const chartMod = await import('chart.js');
    const { Chart, LineController, LineElement, PointElement, LinearScale, CategoryScale, Legend, Tooltip, Filler } =
      chartMod;
    Chart.register(
      LineController,
      LineElement,
      PointElement,
      LinearScale,
      CategoryScale,
      Legend,
      Tooltip,
      Filler,
      kbZoomPlugin
    );
    _ChartLib = Chart;
  }
  return _ChartLib;
}

function formatRate(bytesSec) {
  if (bytesSec == null || isNaN(bytesSec) || bytesSec <= 0) return '0 B/s';
  const units = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
  let val = Number(bytesSec);
  let unitIdx = 0;
  while (val >= 1024 && unitIdx < units.length - 1) {
    val /= 1024;
    unitIdx++;
  }
  return `${formatFixed(val, unitIdx === 0 ? 0 : 1)} ${units[unitIdx]}`;
}

const GROUPS = ['system', 'disks', 'network', 'fans'];

function signedIn() {
  return /** @type {any} */ (globalThis).kibotoUser || null;
}

/** The group the person chose last, kept with their account so it opens there on any device
 *  (8 Dec); null when they have not chosen one. */
export function savedGroup(u = signedIn()) {
  const prefs = (u && (u.preferences || u.user?.preferences)) || {};
  return GROUPS.includes(prefs.perf_group) ? prefs.perf_group : null;
}

/** Keeps the chosen group with the account (and in the copy this page holds). */
function keepGroup(group) {
  const u = signedIn();
  if (!u || savedGroup(u) === group) return;
  const holder = u.preferences ? u : u.user && u.user.preferences ? u.user : u;
  holder.preferences = { ...(holder.preferences || {}), perf_group: group };
  api.put('/api/auth/me/preferences', { perf_group: group }).catch(() => {});
}

function updateSummaryStrip(data) {
  const strip = document.getElementById('metrics-device-summary-strip');
  if (!strip) return;
  if (!data || data.length === 0) {
    strip.replaceChildren();
    return;
  }
  const pill = (name, value, look = '') => {
    const el = document.createElement('div');
    el.className = 'device-metric-pill';
    const label = document.createElement('span');
    label.className = 'dmp-name';
    label.textContent = `${name}:`;
    const val = document.createElement('span');
    val.className = look ? `dmp-val is-${look}` : 'dmp-val';
    val.textContent = value;
    el.append(label, val);
    return el;
  };
  // the row is the last stored sample, not a live reading: it says which, and when
  const note = document.createElement('div');
  note.className = 'metrics-reading-note';
  note.textContent = readingNote(data, _metricsRange);
  // only the readings of the group the chart shows
  const pills = readingPills(data, _metricsGroup, formatRate).map(([name, value, look]) => pill(name, value, look));
  strip.replaceChildren(note, ...pills);
}

/** The place for "loading", "nothing yet" and "could not load": the chart showed a blank area
 *  for all three, and an error went to the browser console only (SET-13). */
function say(canvas, kind, opts) {
  const frame = canvas.parentElement;
  if (!frame) return;
  let box = /** @type {HTMLElement | null} */ (frame.querySelector('.metrics-chart-state'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'metrics-chart-state';
    frame.append(box);
  }
  box.hidden = !kind;
  canvas.hidden = Boolean(kind);
  if (kind) showState(box, kind, opts);
  else box.replaceChildren();
}

/** While the chart is on screen it is read again as new samples are stored; it was read once,
 *  when the page opened. Nothing is read once the page is closed. */
function keepFresh() {
  if (_refreshTimer) return;
  _refreshTimer = setInterval(() => {
    const canvas = document.getElementById('metricsChart');
    if (!canvas || !canvas.isConnected || canvas.offsetParent === null) {
      stopMetricsRefresh();
      return;
    }
    if (!document.hidden && !_zoomed && !document.body?.classList?.contains('kb-window-interacting')) {
      fetchAndRenderMetrics(false, { inPlace: true });
    }
  }, REFRESH_MS);
}

/** Stops reading the chart again (the page went away). */
/** The readings with a gap point where the NAS was off (Activity finding 11): the line breaks
 *  there, and the axis says "NAS off", instead of joining the hours before and after. A gap is a
 *  jump of more than three usual steps between two readings. */
export function withGaps(data) {
  if (!Array.isArray(data) || data.length < 3) return data || [];
  const steps = data
    .slice(1)
    .map((d, i) => d.ts - data[i].ts)
    .filter((s) => s > 0)
    .sort((a, b) => a - b);
  const usual = steps[Math.floor(steps.length / 2)] || 300;
  const limit = Math.max(usual * 3, 60);
  const out = [];
  data.forEach((d, i) => {
    if (i > 0 && d.ts - data[i - 1].ts > limit) out.push({ ts: data[i - 1].ts + usual, gap: true });
    out.push(d);
  });
  return out;
}

/** The chart in words for screen readers (Activity finding 25): each line's lowest, highest and average. */
export function chartSummary(datasets, rangeText) {
  const round = (x) => Math.round(x * 10) / 10;
  const series = (datasets || [])
    .map((ds) => {
      const vals = (ds.data || [])
        .filter((v) => v != null)
        .map(Number)
        .filter(Number.isFinite);
      if (!vals.length) return '';
      const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
      return t('mch.sr_series', '{label}: from {min} to {max}, on average {avg}', {
        label: ds.label,
        min: round(Math.min(...vals)),
        max: round(Math.max(...vals)),
        avg: round(avg),
      });
    })
    .filter(Boolean);
  if (!series.length) return t('mch.sr_none', 'Chart, {range}: no readings.', { range: rangeText });
  return t('mch.sr_chart', 'Chart, {range}. {series}.', { range: rangeText, series: series.join('; ') });
}

export function stopMetricsRefresh() {
  if (_refreshTimer) clearInterval(_refreshTimer);
  _refreshTimer = null;
}

export async function fetchAndRenderMetrics(skipFetch = false, { inPlace = false } = {}) {
  const reqId = ++_renderRequestId;
  const canvas = /** @type {HTMLCanvasElement | null} */ (document.getElementById('metricsChart'));
  if (!canvas) return;
  const preserveChart = Boolean(
    inPlace &&
    _metricsChart &&
    _metricsChartGroup === _metricsGroup &&
    _metricsChartCanvas === canvas &&
    typeof _metricsChart.update === 'function'
  );
  if (_metricsChart && !preserveChart) {
    _metricsChart.destroy();
    _metricsChart = null;
    _metricsChartGroup = null;
    _metricsChartCanvas = null;
  }

  try {
    if (!skipFetch || !_cachedData) {
      if (!_cachedData) say(canvas, 'loading');
      _cachedData = await api.get(`/api/history?range=${_metricsRange}`);
    }
  } catch (e) {
    if (reqId !== _renderRequestId) return;
    if (_metricsChart) {
      _metricsChart.destroy();
      _metricsChart = null;
      _metricsChartGroup = null;
      _metricsChartCanvas = null;
    }
    _cachedData = null;
    updateSummaryStrip(null);
    say(canvas, 'failed', {
      text: t('mch.failed', 'The history could not be loaded.'),
      detail: e instanceof Error ? e.message : '',
      retry: () => fetchAndRenderMetrics(false),
    });
    return;
  }

  try {
    if (reqId !== _renderRequestId) return;
    if (inPlace && _zoomed) return;
    const data = withGaps(_cachedData);
    updateSummaryStrip(_cachedData);
    if (!data || data.length === 0) {
      if (_metricsChart) {
        _metricsChart.destroy();
        _metricsChart = null;
        _metricsChartGroup = null;
        _metricsChartCanvas = null;
      }
      say(canvas, 'empty', {
        text: t('mch.empty', 'No history yet. The first reading is stored five minutes after Kiboto starts.'),
      });
      keepFresh();
      return;
    }
    say(canvas, null);
    keepFresh();

    const Chart = await getChart();
    if (!Chart || reqId !== _renderRequestId) return;

    const colors = chartColors(); // from the theme: fixed light greys could not be read in light mode
    const labels = data.map((d) => (d.gap ? t('mch.off', 'Kiboto off') : pointLabel(d.ts, _metricsRange)));

    const datasets = [];
    const scales = {
      x: { grid: { color: colors.grid }, ticks: { maxTicksLimit: 8 } },
      y: {
        grid: { color: colors.grid },
        beginAtZero: true,
        title: {
          display: true,
          text: t('mch.use_axis', 'Use (%)'),
          font: { size: 11 },
          color: colors.muted,
        },
      },
    };

    if (_metricsGroup === 'disks') {
      const temps = driveNames(data).map((name) => driveSeries(data, name));
      driveNames(data).forEach((diskName, idx) => {
        datasets.push({
          label: `${diskName} (°C)`,
          data: temps[idx],
          borderColor: DISK_COLORS[idx % DISK_COLORS.length],
          backgroundColor: 'transparent',
          borderWidth: 2,
          tension: 0.3,
          spanGaps: false, // a drive that slept has a gap, not a line through it
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      });

      scales.y.title.text = t('mch.temp_axis', 'Temperature (°C)');
      scales.y.beginAtZero = false;
      Object.assign(scales.y, axisRange(temps, { floor: 20, step: 5 }));
    } else if (_metricsGroup === 'fans') {
      // as many fans as this machine reports, by number: the names assumed three fans in fixed places
      const fans = fanSeries(data);
      fans.forEach((fan, f) => {
        datasets.push({
          label: `${fan.label} (RPM)`,
          data: fan.data,
          borderColor: FAN_COLORS[f % FAN_COLORS.length],
          backgroundColor: 'transparent',
          borderWidth: 2,
          tension: 0.3,
          spanGaps: false,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      });

      scales.y.title.text = t('mch.speed_axis', 'Speed (RPM)');
      Object.assign(
        scales.y,
        axisRange(
          fans.map((fan) => fan.data),
          { floor: 0, step: 500 }
        )
      );
    } else if (_metricsGroup === 'network') {
      const maxNet = Math.max(...data.map((d) => Math.max(d.net_rx || 0, d.net_tx || 0)), 0);
      const useMB = maxNet >= 1024 * 1024;
      const factor = useMB ? 1024 * 1024 : 1024;
      const unitStr = useMB ? 'MB/s' : 'KB/s';

      datasets.push({
        label: t('mch.rx', 'Download Rx ({unit})', { unit: unitStr }),
        data: data.map((d) => (d.gap ? null : Number(((d.net_rx || 0) / factor).toFixed(2)))),
        borderColor: '#4fd8c4',
        backgroundColor: 'rgba(79, 216, 196, 0.15)',
        borderWidth: 2,
        tension: 0.3,
        fill: true,
        pointRadius: 0,
        pointHoverRadius: 4,
      });

      datasets.push({
        label: t('mch.tx', 'Upload Tx ({unit})', { unit: unitStr }),
        data: data.map((d) => (d.gap ? null : Number(((d.net_tx || 0) / factor).toFixed(2)))),
        borderColor: '#a78bfa',
        backgroundColor: 'rgba(167, 139, 250, 0.15)',
        borderWidth: 2,
        tension: 0.3,
        fill: true,
        pointRadius: 0,
        pointHoverRadius: 4,
      });

      const maxDisk = Math.max(...data.map((d) => Math.max(d.disk_read || 0, d.disk_write || 0)), 0);
      if (maxDisk > 0) {
        datasets.push({
          label: t('mch.read', 'Disk Read ({unit})', { unit: unitStr }),
          data: data.map((d) => (d.gap ? null : Number(((d.disk_read || 0) / factor).toFixed(2)))),
          borderColor: '#33cdb8',
          borderDash: [3, 3],
          borderWidth: 1.5,
          tension: 0.3,
          fill: false,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
        datasets.push({
          label: t('mch.write', 'Disk Write ({unit})', { unit: unitStr }),
          data: data.map((d) => (d.gap ? null : Number(((d.disk_write || 0) / factor).toFixed(2)))),
          borderColor: '#f5a623',
          borderDash: [3, 3],
          borderWidth: 1.5,
          tension: 0.3,
          fill: false,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      }

      scales.y.title.text = t('mch.rate_axis', 'Throughput ({unit})', { unit: unitStr });
      scales.y.beginAtZero = true;
    } else {
      // Processor and memory: % on the left, the processor's °C on the right
      datasets.push({
        label: t('mch.cpu_temp', 'CPU temp (°C)'),
        data: data.map((d) => d.cpu_temp),
        yAxisID: 'temp', // degrees have their own axis, on the right: not on the % one
        borderColor: '#f87171',
        backgroundColor: 'rgba(248, 113, 113, 0.12)',
        borderWidth: 2,
        tension: 0.3,
        fill: true,
        pointRadius: 0,
        pointHoverRadius: 4,
      });
      datasets.push({
        label: t('mch.cpu_util', 'CPU util (%)'),
        data: data.map((d) => d.cpu_util),
        borderColor: '#4fd8c4',
        backgroundColor: 'rgba(79, 216, 196, 0.08)',
        borderWidth: 2,
        tension: 0.3,
        fill: false,
        pointRadius: 0,
        pointHoverRadius: 4,
      });
      datasets.push({
        label: t('mch.memory', 'Memory (%)'),
        data: data.map((d) => d.mem_pct),
        borderColor: '#a78bfa',
        backgroundColor: 'rgba(167, 139, 250, 0.08)',
        borderWidth: 2,
        tension: 0.3,
        fill: false,
        pointRadius: 0,
        pointHoverRadius: 4,
      });
      scales.y.max = 100;
      scales.temp = {
        position: 'right',
        grid: { drawOnChartArea: false },
        title: { display: true, text: t('mch.temp_axis', 'Temperature (°C)'), font: { size: 11 }, color: colors.muted },
        ...axisRange([data.map((d) => d.cpu_temp)], { floor: 20, step: 5 }),
      };
    }

    if (reqId !== _renderRequestId) return;
    const canUpdateInPlace = Boolean(
      inPlace &&
      _metricsChart &&
      _metricsChartGroup === _metricsGroup &&
      _metricsChartCanvas === canvas &&
      typeof _metricsChart.update === 'function'
    );
    if (canUpdateInPlace) {
      _metricsChart.data.labels = labels;
      _metricsChart.data.datasets = datasets;
      if (_metricsChart.options) {
        _metricsChart.options.scales = scales;
      }
      _metricsChart.update('none');
    } else {
      if (_metricsChart) {
        _metricsChart.destroy();
        _metricsChart = null;
        _metricsChartGroup = null;
        _metricsChartCanvas = null;
      }
      const existingChart = Chart.getChart ? Chart.getChart(canvas) : null;
      if (existingChart) {
        existingChart.destroy();
      }

      const ctx = canvas.getContext('2d');
      Chart.defaults.color = colors.muted;
      Chart.defaults.font.family = 'Inter, sans-serif';

      _metricsChart = new Chart(ctx, {
        type: 'line',
        data: {
          labels,
          datasets,
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          resizeDelay: 120,
          animation: { duration: 300 },
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: {
              position: 'top',
              labels: { boxWidth: 10, usePointStyle: true, font: { size: 11 }, color: colors.text },
            },
            tooltip: {
              backgroundColor: colors.panel,
              titleColor: colors.text,
              bodyColor: colors.text,
              borderColor: colors.grid,
              borderWidth: 1,
              padding: 10,
              cornerRadius: 8,
            },
            kbZoom: {
              wheelSpeed: 0.08,
              onChange: (_chart, zoomed) => {
                _zoomed = Boolean(zoomed); // a zoomed chart is not read again under the reader
                const resetBtn = document.getElementById('metrics-reset-zoom-btn');
                if (resetBtn) resetBtn.hidden = !zoomed;
              },
            },
          },
          scales,
        },
      });
      _metricsChartGroup = _metricsGroup;
      _metricsChartCanvas = canvas;
    }

    // the chart in words for screen readers (Activity finding 25)
    const rangeSel = /** @type {HTMLSelectElement | null} */ (document.getElementById('metrics-range-select'));
    canvas.setAttribute('role', 'img');
    canvas.setAttribute(
      'aria-label',
      chartSummary(datasets, rangeSel?.selectedOptions?.[0]?.textContent?.trim() || _metricsRange)
    );

    _zoomed = false;
    const resetBtn = document.getElementById('metrics-reset-zoom-btn');
    if (resetBtn) resetBtn.hidden = true;
  } catch (e) {
    console.error('Failed to draw the history chart:', e);
    say(canvas, 'failed', {
      text: t('mch.failed', 'The history could not be loaded.'),
      detail: e instanceof Error ? e.message : '',
      retry: () => fetchAndRenderMetrics(false),
    });
  }
}

let _wired = false;

/** Opens the history page: wires its controls once, then draws the chart. */
export function showMetricsPage() {
  if (!_wired) {
    _wired = true;
    initMetricsChart();
  }
  return fetchAndRenderMetrics();
}

export function initMetricsChart() {
  const rs = document.getElementById('metrics-range-select');
  if (rs) {
    rs.addEventListener('change', (e) => {
      _metricsRange = /** @type {HTMLInputElement} */ (e.target).value;
      fetchAndRenderMetrics(false);
    });
  }

  // Reset Zoom Button
  const resetBtn = document.getElementById('metrics-reset-zoom-btn');
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      if (_metricsChart && typeof _metricsChart.resetZoom === 'function') {
        _metricsChart.resetZoom();
        _zoomed = false;
        resetBtn.hidden = true;
      }
    });
  }

  // Device category filter buttons; it opens on the person's last choice, kept with their account
  _metricsGroup = savedGroup() || _metricsGroup;
  document.querySelectorAll('.metrics-device-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.metricGroup === _metricsGroup);
    btn.setAttribute('aria-pressed', String(btn.dataset.metricGroup === _metricsGroup));
    btn.addEventListener('click', () => {
      document.querySelectorAll('.metrics-device-btn').forEach((b) => {
        b.classList.toggle('active', b === btn);
        b.setAttribute('aria-pressed', String(b === btn)); // the chosen group was shown by colour only
      });
      _metricsGroup = btn.dataset.metricGroup || 'system';
      keepGroup(_metricsGroup);
      fetchAndRenderMetrics(true); // Re-use cached history data for instant tab switching
    });
  });

  // Re-render chart on language switch to update localized labels
  window.addEventListener('kiboto:lang-changed', () => {
    if (_cachedData) fetchAndRenderMetrics(true); // the row of values and the states too, not only a drawn chart
  });

  // and on a switch between light and dark: the chart's colours are read from the theme when it is
  // drawn, so the legend and the grid kept the other theme's colours (white legend on a light page)
  let light = document.body.classList.contains('theme-light');
  new MutationObserver(() => {
    const now = document.body.classList.contains('theme-light');
    if (now === light) return;
    light = now;
    if (_cachedData) fetchAndRenderMetrics(true);
  }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
}
