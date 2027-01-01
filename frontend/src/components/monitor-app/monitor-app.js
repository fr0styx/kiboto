/**
 * Built-in native System Monitor app.
 * Calm, appliance-grade live telemetry (CPU breakdown & per-core bars, Memory composition bar,
 * Network, Responsiveness/PSI, Thermals & sleeping drives, Cooling & Hardware accelerators/UPS,
 * System vitals), 1h-30d interactive History charts with scrubbing & CSV/JSON export, live-delta
 * Processes & Apps correlation, zero-wake Storage & ZFS ARC I/O, and Network Interfaces / TCP-UDP
 * Socket Health / active SMB & NFS Connections.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { invalidateSwrPrefix, isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatFixed, formatNumber, formatTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser, mayUse } from '../../route-access.js';
import { watchSideScrollIn } from '../../side-scroll.js';
import { state } from '../../state.js';
import { upsDescription, upsPresentation } from '../../ups-reading.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { uiButton } from '../../ui/primitives.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/monitor-lazy.css';
import { attachFilterChipBar, attachMobileCardTables, attachMobileOverflowBar } from '../../ui/mobile-primitives.js';
import { openMobileSheet } from '../../mobile-sheet.js';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons();

await loadTexts('monitor');

export const WIN_ID = 'monitor-window';
export const DOCK_ID = 'monitor';
export const ICON = '#i-monitor';

const VALID_TABS = new Set(['overview', 'history', 'processes', 'storage', 'connections']);
const VALID_RANGES = new Set(['1h', '6h', '24h', '7d', '30d']);
const VALID_APP_SORTS = new Set(['cpu', 'memory', 'network', 'name']);
const MAX_SPARK_POINTS = 30;
const PROC_POLL_MS = 5000;

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('mon.title', 'Monitor');

/** @type {'overview' | 'history' | 'processes' | 'storage' | 'connections'} */
let _tab = 'overview';
/** @type {'1h' | '6h' | '24h' | '7d' | '30d'} */
let _range = '24h';
/** @type {'memory' | 'cpu'} */
let _procSort = 'memory';
let _procFilter = '';
/** @type {'cpu' | 'memory' | 'network' | 'name'} */
let _appSort = 'cpu';
let _appsRunningOnly = false;
let _fanModeBusy = false;
let _paused = false;

/** @type {any} */
let _summary = null;
/** @type {any} */
let _liveStats = null;
/** @type {any} */
let _pendingStats = null;
/** @type {any[]} */
let _history = [];
/** @type {any} */
let _processes = null;
/** @type {any} */
let _network = null;
/** @type {any} */
let _smb = null;
/** @type {any} */
let _driveWakes = null;
let _loadingWakes = false;
let _wakeLogOpen = false;
let _wakeSeq = 0;
/** @type {any} */
let _nfs = null;

/** @type {number[]} */
let _cpuRing = [];
/** @type {number[]} */
let _memRing = [];
/** @type {number[]} */
let _netRing = [];

let _lastUpdated = 0;
let _expertsOpen = false;
let _socketsOpen = false;
let _coresOpen = false;
/** @type {Set<string>} */
let _openProcPids = new Set();

let _loadingSummary = false;
let _loadingHistory = false;
let _loadingProcs = false;
let _loadingIo = false;
let _loadingConns = false;
let _busy = false;
let _errorMsg = '';

let _summarySeq = 0;
let _histSeq = 0;
let _procSeq = 0;
let _ioSeq = 0;
let _connSeq = 0;

/** @type {(() => void) | null} */
let _unsubStats = null;
/** @type {(() => void) | null} */
let _unwatchTabs = null;
/** @type {(() => void) | null} */
let _unwatchScroll = null;
/** @type {ReturnType<typeof setInterval> | null} */
let _procTimer = null;
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {(() => void) | null} */
let _stopCardTables = null;
/** @type {(() => void) | null} */
let _onVisibilityChange = null;
/** @type {MutationObserver | null} */
let _winStateObserver = null;

/** @type {Map<string, { series: any[], unit: string, nullLabel: string, padL: number, plotW: number, maxLen: number }>} */
let _chartRegistry = new Map();
/** @type {Map<string, number>} */
let _chartScrubIdx = new Map();
/** @type {WeakMap<Element, DOMRect>} */
let _chartRects = new WeakMap();
/** @type {ReturnType<typeof setTimeout> | null} */
let _procSearchTimer = null;
let _scrubRaf = 0;
/** @type {Element | null} */
let _scrubWrap = null;
let _scrubClientX = 0;
/** @type {(() => void) | null} */
let _onChartResize = null;
/** Alert levels (later-monitor): what GET /api/monitor/alert-levels answered, for the chart lines and the view. */
let _levels = null;
let _levelsTried = false;
let _alertsOpen = false;
/** @type {any} components/monitor-app/alert-levels.js once imported (its own words and sheet) */
let _alertMod = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function num(v, fallback = 0) {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function clampPct(value, max) {
  if (!Number.isFinite(value) || max <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((value / max) * 1000) / 10));
}

/** A size in the one unit the Monitor shows everywhere (GB, MB), counted as the memory headline counts it. */
function fmtBytes(bytes) {
  const b = Math.max(0, num(bytes, 0));
  if (b >= 1024 ** 4) return `${formatFixed(b / 1024 ** 4, 1)} TB`;
  if (b >= 1024 ** 3) return `${formatFixed(b / 1024 ** 3, 1)} GB`;
  if (b >= 1024 ** 2) return `${formatFixed(b / 1024 ** 2, 0)} MB`;
  if (b >= 1024) return `${formatFixed(b / 1024, 0)} KB`;
  return `${Math.round(b)} B`;
}

function fmtRate(bytesPerSec) {
  const b = Math.max(0, num(bytesPerSec, 0));
  if (b >= 1024 ** 3) return `${formatFixed(b / 1024 ** 3, 2)} GB/s`;
  if (b >= 1024 ** 2) return `${formatFixed(b / 1024 ** 2, 1)} MB/s`;
  if (b >= 1024) return `${formatFixed(b / 1024, 1)} KB/s`;
  return `${Math.round(b)} B/s`;
}

function fmtLinkSpeed(mbps) {
  const m = num(mbps, 0);
  if (m >= 1000) return `${formatFixed(m / 1000, m % 1000 ? 1 : 0)}G`;
  if (m > 0) return `${Math.round(m)}M`;
  return '';
}

function fmtChartValue(v, unit, nullLabel = '—') {
  if (v === null || !Number.isFinite(v)) return nullLabel;
  if (unit === 'rate') return fmtRate(v);
  if (unit === ' RPM') return `${formatNumber(Math.round(v))} RPM`;
  return `${formatFixed(v, 1)}${unit}`;
}

function pushSample(stats) {
  if (!stats || typeof stats !== 'object') return;
  _lastUpdated = Date.now();
  const cpuVal = num(stats.cpu?.util ?? stats.cpu?.load, NaN);
  const memVal = num(stats.mem?.pct ?? stats.mem?.percent, NaN);
  const netVal = num(stats.net?.rx_rate, 0) + num(stats.net?.tx_rate, 0);
  if (Number.isFinite(cpuVal)) {
    _cpuRing.push(Math.max(0, Math.min(100, cpuVal)));
    if (_cpuRing.length > MAX_SPARK_POINTS) _cpuRing.shift();
  }
  if (Number.isFinite(memVal)) {
    _memRing.push(Math.max(0, Math.min(100, memVal)));
    if (_memRing.length > MAX_SPARK_POINTS) _memRing.shift();
  }
  _netRing.push(Math.max(0, netVal));
  if (_netRing.length > MAX_SPARK_POINTS) _netRing.shift();
}

function stopProcTimer() {
  if (_procTimer != null) {
    clearInterval(_procTimer);
    _procTimer = null;
  }
}

function isMonitorActive() {
  const win = document.getElementById(WIN_ID);
  if (
    !win ||
    win.classList.contains('window-minimized') ||
    win.hidden ||
    win.hasAttribute('inert') ||
    win.style.display === 'none'
  ) {
    return false;
  }
  return !(typeof document !== 'undefined' && document.hidden);
}

function syncProcTimer() {
  stopProcTimer();
  if (isOpen() && _tab === 'processes' && !_paused && isMonitorActive()) {
    _procTimer = setInterval(() => {
      if (!isOpen() || _tab !== 'processes' || _paused || _loadingProcs || !isMonitorActive()) return;
      void loadProcesses({ silent: true });
    }, PROC_POLL_MS);
  }
}

function statusPill(level, label) {
  return html`<span class="mon-status is-${level}">
    <span class="mon-dot" aria-hidden="true"></span>
    <span>${label}</span>
  </span>`;
}

function thresholdBarSvg(value, max, warnAt, tone) {
  const fillW = clampPct(value, max);
  const tickX = warnAt != null ? clampPct(warnAt, max) : null;
  return html`<svg
    class="mon-tbar is-${tone}"
    viewBox="0 0 100 10"
    preserveAspectRatio="none"
    aria-hidden="true"
    focusable="false"
  >
    <rect class="mon-tbar-track" width="100" height="10" rx="5"></rect>
    ${fillW > 0 ? html`<rect class="mon-tbar-fill" width="${fillW}" height="10" rx="5"></rect>` : ''}
    ${tickX != null ? html`<rect class="mon-tbar-tick" x="${tickX}" y="0" width="1.6" height="10"></rect>` : ''}
  </svg>`;
}

function sparklineGeometry(values, maxVal, compact = false) {
  const pts = values.length >= 2 ? values : values.length === 1 ? [values[0], values[0]] : [0, 0];
  const hi = Math.max(maxVal || 0, ...pts, 1);
  const w = compact ? 72 : 180;
  const h = compact ? 22 : 46;
  const pad = compact ? 2 : 4;
  const step = w / Math.max(1, pts.length - 1);
  const coords = pts.map((v, i) => {
    const x = Math.round(i * step * 10) / 10;
    const y = Math.round((h - pad - (Math.max(0, v) / hi) * (h - pad * 2)) * 10) / 10;
    return `${x},${y}`;
  });
  const line = coords.join(' ');
  const area = `0,${h} ${line} ${w},${h}`;
  return { w, h, line, area };
}

function sparklineSvg(values, maxVal, toneClass, label, compact = false) {
  const { w, h, line, area } = sparklineGeometry(values, maxVal, compact);
  return html`<svg
    class="mon-spark ${compact ? 'is-mini ' : ''}${toneClass}"
    viewBox="0 0 ${w} ${h}"
    preserveAspectRatio="none"
    role="img"
    aria-label="${label}"
  >
    ${compact ? '' : html`<line class="mon-spark-grid" x1="0" y1="${h / 2}" x2="${w}" y2="${h / 2}"></line>`}
    <polygon class="mon-spark-fill" points="${area}"></polygon>
    <polyline class="mon-spark-line" points="${line}"></polyline>
  </svg>`;
}

function patchSparklineInPlace(slotEl, values, maxVal, toneClass, label, compact = false) {
  if (!slotEl) return;
  const svg = slotEl.querySelector('svg.mon-spark');
  const poly = svg?.querySelector('polygon.mon-spark-fill');
  const lineEl = svg?.querySelector('polyline.mon-spark-line');
  if (!svg || !poly || !lineEl) {
    slotEl.innerHTML = String(sparklineSvg(values, maxVal, toneClass, label, compact));
    return;
  }
  const { line, area } = sparklineGeometry(values, maxVal, compact);
  const cls = `mon-spark ${compact ? 'is-mini ' : ''}${toneClass}`;
  if (svg.getAttribute('class') !== cls) svg.setAttribute('class', cls);
  if (svg.getAttribute('aria-label') !== label) svg.setAttribute('aria-label', label);
  if (poly.getAttribute('points') !== area) poly.setAttribute('points', area);
  if (lineEl.getAttribute('points') !== line) lineEl.setAttribute('points', line);
}

function patchThresholdBarInPlace(slotEl, value, max, warnAt, tone) {
  if (!slotEl) return;
  const fillW = clampPct(value, max);
  const tickX = warnAt != null ? clampPct(warnAt, max) : null;
  const svg = slotEl.querySelector('svg.mon-tbar');
  if (!svg) {
    slotEl.innerHTML = String(thresholdBarSvg(value, max, warnAt, tone));
    return;
  }
  const cls = `mon-tbar is-${tone}`;
  if (svg.getAttribute('class') !== cls) svg.setAttribute('class', cls);
  let fill = svg.querySelector('rect.mon-tbar-fill');
  const tick = svg.querySelector('rect.mon-tbar-tick');
  if (fillW > 0) {
    if (!fill) {
      fill = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      fill.setAttribute('class', 'mon-tbar-fill');
      fill.setAttribute('height', '10');
      fill.setAttribute('rx', '5');
      if (tick) svg.insertBefore(fill, tick);
      else svg.appendChild(fill);
    }
    const nextW = String(fillW);
    if (fill.getAttribute('width') !== nextW) fill.setAttribute('width', nextW);
  } else if (fill) {
    fill.remove();
  }
  if (tickX != null) {
    let tickEl = tick;
    if (!tickEl) {
      tickEl = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      tickEl.setAttribute('class', 'mon-tbar-tick');
      tickEl.setAttribute('y', '0');
      tickEl.setAttribute('width', '1.6');
      tickEl.setAttribute('height', '10');
      svg.appendChild(tickEl);
    }
    const nextX = String(tickX);
    if (tickEl.getAttribute('x') !== nextX) tickEl.setAttribute('x', nextX);
  } else if (tick) {
    tick.remove();
  }
}

function swatchClass(tone) {
  if (tone === 'mon-tone-ok') return 'mon-swatch-ok';
  if (tone === 'mon-tone-warn') return 'mon-swatch-warn';
  if (tone === 'mon-tone-crit') return 'mon-swatch-crit';
  return 'mon-swatch-brand';
}

function chartSvg(
  seriesList,
  { id = 'chart', unit = '%', fixedMax = null, ariaLabel = '', nullLabel = '—', marks = /** @type {any[]} */ ([]) }
) {
  const valid = seriesList.filter((s) => s.points.some((p) => p.y !== null && Number.isFinite(p.y)));
  if (!valid.length) {
    return html`<div class="mon-chart-empty">
      ${t('mon.no_history_samples', 'No samples recorded in this window yet.')}
    </div>`;
  }
  const allY = [];
  let maxLen = 0;
  let firstTs = null;
  let lastTs = null;
  for (const s of valid) {
    maxLen = Math.max(maxLen, s.points.length);
    for (const p of s.points) {
      if (p.x != null) {
        if (firstTs == null) firstTs = p.x;
        lastTs = p.x;
      }
      if (p.y !== null && Number.isFinite(p.y)) allY.push(p.y);
    }
  }
  const markValues = marks.map((m) => m.value).filter((v) => Number.isFinite(v));
  const hi = fixedMax != null ? fixedMax : Math.max(...allY, ...markValues, 1) * 1.1;
  const w = 560;
  const h = 176;
  const padL = 56;
  const padR = 12;
  const padT = 12;
  const padB = 26;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const denom = Math.max(1, maxLen - 1);
  const fmtAxis = (v) =>
    unit === 'rate' ? fmtRate(v) : unit === ' RPM' ? `${Math.round(v)}` : `${formatFixed(v, 0)}${unit}`;
  const fmtVal = (v) => fmtChartValue(v, unit, nullLabel);

  _chartRegistry.set(id, { series: seriesList, unit, nullLabel, padL, plotW, maxLen });

  const lines = valid.map((s, seriesIdx) => {
    const segments = [];
    let current = [];
    s.points.forEach((p, idx) => {
      if (p.y === null || !Number.isFinite(p.y)) {
        if (current.length) {
          segments.push(current);
          current = [];
        }
        return;
      }
      const x = Math.round((padL + (idx / denom) * plotW) * 10) / 10;
      const y = Math.round((padT + plotH - (Math.max(0, Math.min(hi, p.y)) / hi) * plotH) * 10) / 10;
      current.push({ x, y, pt: `${x},${y}` });
    });
    if (current.length) segments.push(current);
    const baseY = padT + plotH;
    return segments.map((seg) => {
      if (seg.length === 1) {
        return html`<circle class="mon-chart-dot ${s.tone}" cx="${seg[0].x}" cy="${seg[0].y}" r="3"></circle>`;
      }
      const pts = seg.map((pt) => pt.pt).join(' ');
      const areaPts = `${seg[0].x},${baseY} ${pts} ${seg[seg.length - 1].x},${baseY}`;
      return html`${seriesIdx === 0 ? html`<polygon class="mon-chart-area ${s.tone}" points="${areaPts}"></polygon>` : ''}
        <polyline class="mon-chart-line ${s.tone}" points="${pts}"></polyline>`;
    });
  });

  const markLines = levelLines(marks, { hi, padL, padT, plotH, right: w - padR });
  const label = marks.length ? `${ariaLabel}. ${marks.map((m) => m.label).join(', ')}` : ariaLabel;

  const minV = Math.min(...allY);
  const maxV = Math.max(...allY);
  const avgV = allY.reduce((a, b) => a + b, 0) / allY.length;
  const nowV = allY[allY.length - 1];
  const startLabel = firstTs != null ? formatTime(firstTs) : '';
  const endLabel = lastTs != null ? formatTime(lastTs) : '';

  return html`<div
    class="mon-chart-wrap"
    data-mon-chart="${id}"
    tabindex="0"
    role="group"
    aria-label="${label}"
  >
    <div class="mon-chart-legend">
      ${valid.map(
        (s) => html`<span class="mon-legend-item">
          <span class="mon-legend-swatch ${swatchClass(s.tone)}" aria-hidden="true"></span>
          <span>${s.name}</span>
        </span>`
      )}
      ${marks.map(
        (m) => html`<span class="mon-legend-item mon-legend-mark">
          <span class="mon-legend-dash ${m.level === 'crit' ? 'is-crit' : 'is-warn'}" aria-hidden="true"></span>
          <span>${m.label}</span>
        </span>`
      )}
    </div>
    <svg class="mon-chart-svg" viewBox="0 0 ${w} ${h}" aria-hidden="true" focusable="false">
      <line class="mon-chart-grid" x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH / 2}" x2="${w - padR}" y2="${padT + plotH / 2}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}"></line>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + 4}" text-anchor="end">${fmtAxis(hi)}</text>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + plotH / 2 + 4}" text-anchor="end">${fmtAxis(hi / 2)}</text>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + plotH + 4}" text-anchor="end">${fmtAxis(0)}</text>
      ${startLabel ? html`<text class="mon-chart-axis" x="${padL}" y="${h - 6}" text-anchor="start">${startLabel}</text>` : ''}
      ${endLabel ? html`<text class="mon-chart-axis" x="${w - padR}" y="${h - 6}" text-anchor="end">${endLabel}</text>` : ''}
      ${markLines}
      ${lines}
      <line class="mon-chart-cursor" x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" hidden></line>
    </svg>
    <div class="mon-chart-readout" data-mon-readout="${id}" aria-live="polite">
      <span class="mon-hint">${t('mon.scrub_hint', 'Hover or use Left/Right arrows to inspect samples')}</span>
    </div>
    <div class="mon-chart-stats">
      <span>${t('mon.stat_now', 'Now')}: <strong>${fmtVal(nowV)}</strong></span>
      <span>${t('mon.stat_min', 'Min')}: <strong>${fmtVal(minV)}</strong></span>
      <span>${t('mon.stat_avg', 'Avg')}: <strong>${fmtVal(avgV)}</strong></span>
      <span>${t('mon.stat_max', 'Max')}: <strong>${fmtVal(maxV)}</strong></span>
    </div>
  </div>`;
}

/**
 * The dashed level lines of the alert levels that are on (later-monitor), top one first, each with its words
 * at the right end; words that would sit on the ones above move under their line.
 */
function levelLines(marks, { hi, padL, padT, plotH, right }) {
  const at = (v) => Math.round((padT + plotH - (Math.max(0, Math.min(hi, v)) / hi) * plotH) * 10) / 10;
  let lastText = -Infinity;
  return marks
    .filter((m) => Number.isFinite(m.value))
    .map((m) => ({ ...m, y: at(m.value) }))
    .sort((a, b) => a.y - b.y)
    .map((m) => {
      let ty = Math.max(m.y - 4, padT + 8);
      if (ty < lastText + 12) ty = Math.max(m.y + 12, lastText + 12);
      lastText = ty;
      const tone = m.level === 'crit' ? 'is-crit' : 'is-warn';
      return html`<line class="mon-chart-mark ${tone}" x1="${padL}" y1="${m.y}" x2="${right}" y2="${m.y}"></line>
        <text class="mon-chart-mark-label ${tone}" x="${right - 4}" y="${ty}" text-anchor="end">${m.label}</text>`;
    });
}

/** The level lines a History chart draws: none until the alert levels are read. */
function chartMarks(id) {
  return _alertMod && _levels ? _alertMod.marksFor(_levels, id) : [];
}

async function alertModule() {
  if (!_alertMod) _alertMod = await import('./alert-levels.js');
  return _alertMod;
}

/** Reads the alert levels once per opening (the History lines, the view); a refusal leaves no lines. */
async function loadAlertLevels() {
  _levelsTried = true;
  try {
    const mod = await alertModule();
    const next = await mod.loadLevels();
    if (isOpen()) _levels = next;
  } catch {
    // the module could not be fetched: the charts draw no lines and the view says so
  }
}

async function openAlertLevels() {
  if (_alertsOpen) return closeAlertLevels();
  await loadAlertLevels();
  const host = document.getElementById('mon-alerts-root');
  const panel = document.getElementById('mon-panel-root');
  if (!isOpen() || !host || !panel) return;
  if (!_levels || !_alertMod) {
    showToast(t('mon.alerts_failed', 'Could not read the alert levels.'), 'error');
    return;
  }
  _alertsOpen = true;
  panel.hidden = true;
  host.hidden = false;
  _alertMod.mountView(host, _levels, {
    onSaved: (next) => {
      _levels = next;
    },
    onClose: () => closeAlertLevels(true),
  });
  renderTopActions();
  host.querySelector('input')?.focus({ preventScroll: true });
}

function closeAlertLevels(refocus = false) {
  if (!_alertsOpen) return;
  _alertsOpen = false;
  const host = document.getElementById('mon-alerts-root');
  const panel = document.getElementById('mon-panel-root');
  if (host) {
    host.hidden = true;
    host.onclick = null;
    host.innerHTML = '';
  }
  if (panel) panel.hidden = false;
  renderTopActions();
  renderPanel();
  if (refocus) document.querySelector('[data-mon-action="alert-levels"]')?.focus?.();
}

function updateChartScrub(wrap, idx) {
  const id = wrap?.getAttribute('data-mon-chart');
  if (!id) return;
  const meta = _chartRegistry.get(id);
  if (!meta || meta.maxLen < 1) return;
  const cursor = wrap.querySelector('.mon-chart-cursor');
  const readout = wrap.querySelector(`[data-mon-readout="${cssEscape(id)}"]`);
  if (idx == null) {
    _chartScrubIdx.delete(id);
    if (cursor) cursor.setAttribute('hidden', '');
    if (readout) {
      readout.innerHTML = html`<span class="mon-hint">
        ${t('mon.scrub_hint', 'Hover or use Left/Right arrows to inspect samples')}
      </span>`;
    }
    return;
  }
  const clamped = Math.max(0, Math.min(meta.maxLen - 1, idx));
  _chartScrubIdx.set(id, clamped);
  const denom = Math.max(1, meta.maxLen - 1);
  const x = Math.round((meta.padL + (clamped / denom) * meta.plotW) * 10) / 10;
  if (cursor) {
    cursor.setAttribute('x1', String(x));
    cursor.setAttribute('x2', String(x));
    cursor.removeAttribute('hidden');
  }
  if (readout) {
    let ts = null;
    const parts = [];
    for (const s of meta.series) {
      const pt = s.points[clamped];
      if (pt && ts == null && pt.x != null) ts = pt.x;
      const val = pt ? fmtChartValue(pt.y, meta.unit, meta.nullLabel) : meta.nullLabel;
      parts.push(html`<span class="mon-readout-item">
        <span class="mon-legend-swatch ${swatchClass(s.tone)}" aria-hidden="true"></span>
        <span>${s.name}:</span>
        <strong>${val}</strong>
      </span>`);
    }
    const timeStr = ts != null ? formatTime(ts) : '';
    readout.innerHTML = html`${timeStr ? html`<span class="mon-readout-time mon-mono">${timeStr}</span>` : ''}${parts}`;
  }
}

function getStats() {
  return _liveStats || _summary?.stats || state.latestStats || {};
}

function getCaps() {
  return (
    _summary?.capabilities || {
      is_admin: false,
      can_view_apps: false,
      can_view_connections: false,
      can_disconnect_smb: false,
    }
  );
}

function driveWarnLimits(disk) {
  const isNvme =
    Boolean(disk?.is_nvme) ||
    /^nvme/i.test(String(disk?.dev || '')) ||
    /^nvme/i.test(String(disk?.name || '')) ||
    String(disk?.type || '').toLowerCase() === 'nvme';
  return isNvme ? [65, 75] : [45, 52];
}

function evaluateVerdict(s, pressure) {
  const cpuPct = num(s.cpu?.util ?? s.cpu?.load, 0);
  const cpuTemp = s.cpu?.temp != null ? num(s.cpu.temp, NaN) : NaN;
  const memPct = num(s.mem?.pct ?? s.mem?.percent, 0);
  const disks = Array.isArray(s.disks) ? s.disks : [];
  const psi = pressure?.psi || {};
  const ioPsi = num(psi.io?.some?.avg10, 0);
  const cpuPsi = num(psi.cpu?.some?.avg10, 0);
  const memPsi = num(psi.memory?.some?.avg10, 0);

  let hotDrive = null;
  let hotDriveCrit = false;
  for (const d of disks) {
    if (d.standby || d.temp == null) continue;
    const temp = num(d.temp, NaN);
    if (!Number.isFinite(temp)) continue;
    const [warn, crit] = driveWarnLimits(d);
    if (temp >= crit && (!hotDrive || temp > hotDrive.temp)) {
      hotDrive = { name: d.name, temp };
      hotDriveCrit = true;
    } else if (!hotDriveCrit && temp >= warn && (!hotDrive || temp > hotDrive.temp)) {
      hotDrive = { name: d.name, temp };
    }
  }

  if (Number.isFinite(cpuTemp) && cpuTemp >= 80) {
    return {
      level: 'crit',
      tag: t('mon.verdict_crit_tag', 'Needs attention'),
      text: t('mon.verdict_cpu_hot', 'Processor is running warm at {temp}°C — check what is keeping it busy.', {
        temp: Math.round(cpuTemp),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (hotDrive && hotDriveCrit) {
    return {
      level: 'crit',
      tag: t('mon.verdict_crit_tag', 'Needs attention'),
      text: t('mon.verdict_drive_hot', 'Keep an eye on drive heat: {drive} is at {temp}°C.', {
        drive: hotDrive.name,
        temp: Math.round(hotDrive.temp),
      }),
      ctaLabel: canOpen('drives', currentUser())
        ? t('mon.cta_drives', 'Open Drive Health')
        : t('mon.cta_storage', 'Open Storage & I/O'),
      ...(canOpen('drives', currentUser()) ? { ctaOpen: 'drive-health' } : { ctaTab: 'storage' }),
    };
  }
  if (memPct >= 90) {
    return {
      level: 'crit',
      tag: t('mon.verdict_crit_tag', 'Needs attention'),
      text: t('mon.verdict_mem_high', 'Memory is filling up: {pct}% is in use right now.', {
        pct: formatFixed(memPct, 0),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (cpuPct >= 85) {
    return {
      level: 'crit',
      tag: t('mon.verdict_crit_tag', 'Needs attention'),
      text: t('mon.verdict_cpu_busy', 'Working hard right now: CPU usage is at {pct}%.', {
        pct: formatFixed(cpuPct, 0),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (hotDrive) {
    return {
      level: 'warn',
      tag: t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_drive_hot', 'Keep an eye on drive heat: {drive} is at {temp}°C.', {
        drive: hotDrive.name,
        temp: Math.round(hotDrive.temp),
      }),
      ctaLabel: canOpen('drives', currentUser())
        ? t('mon.cta_drives', 'Open Drive Health')
        : t('mon.cta_storage', 'Open Storage & I/O'),
      ...(canOpen('drives', currentUser()) ? { ctaOpen: 'drive-health' } : { ctaTab: 'storage' }),
    };
  }
  if (Number.isFinite(cpuTemp) && cpuTemp >= 70) {
    return {
      level: 'warn',
      tag: t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_cpu_hot', 'Processor is running warm at {temp}°C — check what is keeping it busy.', {
        temp: Math.round(cpuTemp),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (memPct >= 78) {
    return {
      level: 'warn',
      tag: t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_mem_high', 'Memory is filling up: {pct}% is in use right now.', {
        pct: formatFixed(memPct, 0),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (cpuPct >= 65) {
    return {
      level: 'warn',
      tag: t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_cpu_busy', 'Working hard right now: CPU usage is at {pct}%.', {
        pct: formatFixed(cpuPct, 0),
      }),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  if (ioPsi >= 10) {
    return {
      level: ioPsi >= 25 ? 'crit' : 'warn',
      tag: ioPsi >= 25 ? t('mon.verdict_crit_tag', 'Needs attention') : t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_psi_io', 'Storage is busy right now: tasks are waiting on disk I/O.'),
      ctaLabel: t('mon.cta_storage', 'Open Storage & I/O'),
      ctaTab: 'storage',
    };
  }
  if (cpuPsi >= 10 || memPsi >= 10) {
    return {
      level: cpuPsi >= 25 || memPsi >= 25 ? 'crit' : 'warn',
      tag:
        cpuPsi >= 25 || memPsi >= 25
          ? t('mon.verdict_crit_tag', 'Needs attention')
          : t('mon.verdict_warn_tag', 'Keep an eye on it'),
      text: t('mon.verdict_psi_busy', 'System responsiveness is under pressure right now.'),
      ctaLabel: t('mon.cta_processes', 'Inspect processes'),
      ctaTab: 'processes',
    };
  }
  return {
    level: 'ok',
    tag: t('mon.verdict_ok_tag', 'Healthy'),
    text: t('mon.verdict_ok', 'Running smoothly: CPU is quiet, memory has plenty of room, and temperatures are cool.'),
    ctaLabel: t('mon.cta_history', 'View history'),
    ctaTab: 'history',
  };
}

function verdictIconSvg(level) {
  if (level === 'crit') {
    return html`<svg class="mon-svg-ic" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9"></circle>
      <line x1="12" y1="8" x2="12" y2="12"></line>
      <line x1="12" y1="16" x2="12.01" y2="16"></line>
    </svg>`;
  }
  if (level === 'warn') {
    return html`<svg class="mon-svg-ic" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 3 2.8 19a1.5 1.5 0 0 0 1.3 2.25h15.8a1.5 1.5 0 0 0 1.3-2.25L12 3z"></path>
      <line x1="12" y1="9" x2="12" y2="13"></line>
      <line x1="12" y1="17" x2="12.01" y2="17"></line>
    </svg>`;
  }
  return html`<svg class="mon-svg-ic" viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="12" cy="12" r="9"></circle>
    <polyline points="8.5 12.5 11 15 16 9.5"></polyline>
  </svg>`;
}

function formatMetaLine() {
  const s = getStats();
  const disks = Array.isArray(s.disks) ? s.disks : [];
  const asleepCount = disks.filter((d) => Boolean(d.standby)).length;
  const fresh = _paused
    ? t('mon.paused_badge', 'Paused')
    : !_lastUpdated || Date.now() - _lastUpdated < 15000
      ? t('mon.updated_just_now', 'Updated just now')
      : t('mon.updated_at', 'Updated {time}', { time: formatTime(_lastUpdated) });
  if (!disks.length) return fresh;
  const sleepPart =
    asleepCount > 0
      ? t(
          'mon.meta_drives_asleep',
          '{n, plural, one {# drive asleep, left asleep} other {# drives asleep, left asleep}}',
          {
            n: asleepCount,
          }
        )
      : t('mon.meta_drives_awake', 'All drives awake');
  return `${fresh} · ${sleepPart}`;
}

function renderMetaLine() {
  const el = document.getElementById('mon-meta-line');
  if (el) el.textContent = formatMetaLine();
}

function renderTopActions() {
  const host = document.getElementById('mon-top-actions');
  if (!host) return;
  const active = document.activeElement;
  const activeAction =
    active instanceof HTMLElement && host.contains(active) ? active.getAttribute('data-mon-action') : null;
  const exportDisabled = _tab === 'history' && _history.length === 0;
  const exportTitle =
    _tab === 'history'
      ? exportDisabled
        ? t('mon.export_empty_title', 'No history samples to export yet')
        : t('mon.export_csv_title', 'Download history window as CSV')
      : t('mon.export_json_title', 'Download current telemetry snapshot as JSON');

  host.innerHTML = html`
    ${
      getCaps().is_admin
        ? raw(
            uiButton({
              label: t('mon.alert_levels', 'Alert levels'),
              extra: {
                'data-mon-action': 'alert-levels',
                'data-mobile-overflow': '1',
                'aria-pressed': _alertsOpen ? 'true' : 'false',
                title: t('mon.alert_levels_title', 'Your own warning and critical levels for alerts'),
              },
            })
          )
        : ''
    }
    ${raw(
      uiButton({
        label: _paused ? t('mon.resume', 'Resume') : t('mon.pause', 'Pause'),
        extra: {
          'data-mon-action': 'toggle-pause',
          'data-mobile-overflow': '1',
          'aria-pressed': _paused ? 'true' : 'false',
          title: _paused
            ? t('mon.resume_title', 'Resume live telemetry updates')
            : t('mon.pause_title', 'Pause live telemetry updates'),
        },
      })
    )}
    ${raw(
      uiButton({
        label: t('mon.export', 'Export'),
        extra: {
          'data-mon-action': 'export-snapshot',
          'data-mobile-overflow': '1',
          disabled: exportDisabled,
          title: exportTitle,
        },
      })
    )}
    ${raw(
      uiButton({
        label: t('mon.refresh', 'Refresh'),
        extra: {
          'data-mon-action': 'refresh-all',
          title: t('mon.refresh', 'Refresh'),
        },
      })
    )}
  `;
  _overflowBar?.sync();
  if (activeAction) {
    const nextFocus = host.querySelector(`[data-mon-action="${cssEscape(activeAction)}"]`);
    if (nextFocus instanceof HTMLButtonElement && !nextFocus.disabled) {
      nextFocus.focus({ preventScroll: true });
    }
  }
  syncPhoneHeader();
}

function csvEscape(val) {
  if (val == null) return '';
  if (typeof val === 'number') return Number.isFinite(val) ? String(val) : '';
  let str = String(val);
  if (/^[=+\-@\t\r]/.test(str)) str = `'${str}`;
  if (/[",\r\n]/.test(str)) return `"${str.replace(/"/g, '""')}"`;
  return str;
}

function triggerDownload(filename, content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => {
    if (typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(url);
  }, 1000);
}

function exportSnapshot() {
  if (_tab === 'history') {
    if (!_history.length) return;
    const driveNames = new Set();
    let maxFans = 0;
    for (const p of _history) {
      for (const d of p.disks || []) {
        if (d?.name) driveNames.add(d.name);
      }
      if (Array.isArray(p.fans)) maxFans = Math.max(maxFans, p.fans.length);
    }
    const driveCols = [...driveNames];
    const headers = [
      'timestamp_iso',
      'ts',
      'cpu_util_pct',
      'cpu_temp_c',
      'mem_pct',
      'net_rx_bps',
      'net_tx_bps',
      'disk_read_bps',
      'disk_write_bps',
      ...driveCols.map((d) => `drive_temp_${d}_c`),
      ...Array.from({ length: maxFans }, (_, i) => `fan_${i + 1}_rpm`),
    ];
    const rows = [headers.map(csvEscape).join(',')];
    for (const p of _history) {
      const tsNum = p.ts != null ? num(p.ts, NaN) : NaN;
      let iso = '';
      if (Number.isFinite(tsNum) && tsNum > 0) {
        const dt = new Date(tsNum * 1000);
        if (!Number.isNaN(dt.getTime())) iso = dt.toISOString();
      }
      const dMap = new Map((p.disks || []).map((d) => [d.name, d]));
      const vals = [
        iso,
        p.ts ?? '',
        p.cpu_util ?? '',
        p.cpu_temp ?? '',
        p.mem_pct ?? '',
        p.net_rx ?? '',
        p.net_tx ?? '',
        p.disk_read ?? '',
        p.disk_write ?? '',
        ...driveCols.map((name) => {
          const d = dMap.get(name);
          return d && !d.standby && d.temp != null ? d.temp : '';
        }),
        ...Array.from({ length: maxFans }, (_, i) => (Array.isArray(p.fans) && p.fans[i] != null ? p.fans[i] : '')),
      ];
      rows.push(vals.map(csvEscape).join(','));
    }
    triggerDownload(`kiboto-monitor-history-${_range}.csv`, `${rows.join('\r\n')}\r\n`, 'text/csv;charset=utf-8');
    showToast(t('mon.export_csv_done', 'History CSV downloaded.'), 'success');
    return;
  }

  const caps = getCaps();
  const rawStats = { ...getStats() };
  if (!caps.can_view_apps) {
    delete rawStats.docker;
  }
  if (!caps.can_view_connections) {
    delete rawStats.smb;
    delete rawStats.nfs;
  }
  /** @type {Record<string, any>} */
  const payload = {
    exported_at: new Date().toISOString(),
    tab: _tab,
    edition: _summary?.edition || 'companion',
    is_observer_mode: Boolean(_summary?.is_observer_mode),
    stats: rawStats,
    cpu_breakdown: _summary?.cpu_breakdown || null,
    pressure: _summary?.pressure || null,
    disks_io: _summary?.disks_io || null,
    zfs_arc: _summary?.zfs_arc || null,
  };
  if (_processes) {
    payload.processes = caps.can_view_apps
      ? _processes
      : {
          ..._processes,
          processes: Array.isArray(_processes.processes)
            ? _processes.processes.map(({ container_id: _cid, ...rest }) => rest)
            : [],
        };
  }
  if (_network) payload.network = _network;
  if (caps.can_view_connections && (_smb || _nfs)) {
    payload.connections = { smb: _smb, nfs: _nfs };
  }
  triggerDownload(
    `kiboto-monitor-${_tab}.json`,
    `${JSON.stringify(payload, null, 2)}\n`,
    'application/json;charset=utf-8'
  );
  showToast(t('mon.export_json_done', 'Telemetry snapshot downloaded.'), 'success');
}

function renderMemoryComposition(s, memInfo, arc) {
  const totalBytes = num(memInfo.total_bytes, 0) || num(s.mem?.total_gb, 0) * 1024 ** 3;
  const hasPct = s.mem?.pct != null || s.mem?.percent != null;
  if (totalBytes <= 0 && !hasPct) {
    return html`<div class="mon-mem-comp">
      <span class="mon-hint">
        ${t('mon.mem_calm_hint', 'Kiboto keeps spare memory as a cache of recent files and gives it back the moment an app needs it.')}
      </span>
    </div>`;
  }
  const arcBytesRaw = arc?.available ? Math.max(0, num(arc.size_bytes, 0)) : 0;
  const cacheBufRaw = Math.max(0, num(memInfo.cached_bytes, 0) + num(memInfo.buffers_bytes, 0));
  const usedRaw =
    s.mem?.used_gb != null && totalBytes > 0
      ? Math.max(0, num(s.mem.used_gb, 0) * 1024 ** 3)
      : Math.max(0, num(memInfo.used_bytes, 0) - arcBytesRaw);

  let activePct;
  let arcPct = 0;
  let cachePct = 0;
  let freePct;
  let activeBytes = usedRaw;
  let arcBytes = arcBytesRaw;
  let cacheBytes = cacheBufRaw;
  let freeBytes = 0;

  if (totalBytes > 0) {
    activeBytes = Math.min(totalBytes, usedRaw);
    arcBytes = Math.min(arcBytesRaw, Math.max(0, totalBytes - activeBytes));
    cacheBytes = Math.min(cacheBufRaw, Math.max(0, totalBytes - activeBytes - arcBytes));
    freeBytes = Math.max(0, totalBytes - activeBytes - arcBytes - cacheBytes);
    activePct = clampPct(activeBytes, totalBytes);
    arcPct = clampPct(arcBytes, totalBytes);
    cachePct = clampPct(cacheBytes, totalBytes);
    freePct = Math.max(0, Math.round((100 - activePct - arcPct - cachePct) * 10) / 10);
  } else {
    activePct = Math.max(0, Math.min(100, num(s.mem?.pct ?? s.mem?.percent, 0)));
    freePct = Math.max(0, Math.round((100 - activePct) * 10) / 10);
  }

  const xArc = activePct;
  const xCache = Math.min(100, activePct + arcPct);
  const swapTotal = num(memInfo.swap_total_bytes, 0);
  const swapUsed = num(memInfo.swap_used_bytes, 0);
  const swapPct = swapTotal > 0 ? clampPct(swapUsed, swapTotal) : 0;
  const swapTone = swapPct >= 80 ? 'crit' : swapPct >= 50 ? 'warn' : 'ok';

  return html`<div class="mon-mem-comp">
    <svg
      class="mon-stackbar"
      viewBox="0 0 100 10"
      preserveAspectRatio="none"
      role="img"
      aria-label="${t('mon.mem_bar_label', 'Memory composition')}"
    >
      <rect class="mon-stack-free" x="0" y="0" width="100" height="10" rx="5"></rect>
      ${activePct > 0 ? html`<rect class="mon-stack-active" x="0" y="0" width="${activePct}" height="10"></rect>` : ''}
      ${arcPct > 0 ? html`<rect class="mon-stack-arc" x="${xArc}" y="0" width="${arcPct}" height="10"></rect>` : ''}
      ${cachePct > 0 ? html`<rect class="mon-stack-cache" x="${xCache}" y="0" width="${cachePct}" height="10"></rect>` : ''}
    </svg>
    <div class="mon-mem-legend">
      <span class="mon-legend-item">
        <span class="mon-legend-swatch mon-swatch-ok" aria-hidden="true"></span>
        <span>${t('mon.mem_seg_active', 'Active apps')}</span>
        <strong class="mon-mono">${totalBytes > 0 ? fmtBytes(activeBytes) : `${formatFixed(activePct, 0)}%`}</strong>
      </span>
      ${
        arc?.available && arcBytes > 0
          ? html`<span class="mon-legend-item">
              <span class="mon-legend-swatch mon-swatch-brand" aria-hidden="true"></span>
              <span>${t('mon.mem_seg_arc', 'Read cache (ZFS)')}</span>
              <strong class="mon-mono">${fmtBytes(arcBytes)}</strong>
            </span>`
          : ''
      }
      ${
        cacheBytes > 0
          ? html`<span class="mon-legend-item">
              <span class="mon-legend-swatch mon-swatch-warn" aria-hidden="true"></span>
              <span>${t('mon.mem_seg_cache', 'Cache & buffers')}</span>
              <strong class="mon-mono">${fmtBytes(cacheBytes)}</strong>
            </span>`
          : ''
      }
      <span class="mon-legend-item">
        <span class="mon-legend-swatch mon-swatch-free" aria-hidden="true"></span>
        <span>${t('mon.mem_seg_free', 'Free')}</span>
        <strong class="mon-mono">${totalBytes > 0 ? fmtBytes(freeBytes) : `${formatFixed(freePct, 0)}%`}</strong>
      </span>
    </div>
    <span class="mon-hint">
      ${t('mon.mem_calm_hint', 'Kiboto keeps spare memory as a cache of recent files and gives it back the moment an app needs it.')}
    </span>
    ${
      swapTotal > 0
        ? html`<div class="mon-swap-row">
            <span class="mon-hint">${t('mon.mem_swap', 'Swap')}</span>
            ${thresholdBarSvg(swapUsed, swapTotal, swapTotal * 0.75, swapTone)}
            <span class="mon-mono mon-hint">${fmtBytes(swapUsed)} / ${fmtBytes(swapTotal)}</span>
          </div>`
        : ''
    }
  </div>`;
}

/** Calm 1-sentence "Right Now" narrative synthesized from existing SSE stats (zero extra wakes). */
export function buildRightNowNarrative(s = getStats(), pressure = _summary?.pressure) {
  const cpuPct = Math.round(num(s?.cpu?.util ?? s?.cpu?.load, 0));
  const memPct = Math.round(num(s?.mem?.pct ?? s?.mem?.percent, 0));
  const verdict = evaluateVerdict(s || {}, pressure);
  const lead =
    verdict.level === 'crit'
      ? t('mon.narr_hot', 'Needs attention')
      : verdict.level === 'warn' || cpuPct >= 85 || memPct >= 90
        ? t('mon.narr_busy', 'Busy')
        : t('mon.narr_calm', 'Calm');

  const disks = Array.isArray(s?.disks) ? s.disks : [];
  const asleepCount = disks.filter((d) => d && d.standby).length;
  let diskPart = '';
  if (disks.length > 0) {
    if (asleepCount === disks.length) {
      diskPart = t('mon.narr_all_asleep', '{total, plural, one {# drive asleep} other {All # drives asleep}}', {
        total: disks.length,
      });
    } else if (asleepCount > 0) {
      diskPart = t(
        'mon.narr_some_asleep',
        '{asleep} of {total, plural, one {# drive asleep} other {# drives asleep}}',
        {
          asleep: formatNumber(asleepCount),
          total: disks.length,
        }
      );
    } else {
      diskPart = t('mon.narr_drives_awake', '{total, plural, one {# drive awake} other {# drives awake}}', {
        total: disks.length,
      });
    }
  }

  return [
    lead,
    diskPart,
    t('mon.narr_cpu', 'CPU {pct}%', { pct: formatNumber(cpuPct) }),
    t('mon.narr_mem', 'Memory {pct}%', { pct: formatNumber(memPct) }),
  ]
    .filter(Boolean)
    .join(' · ');
}

export function renderCoolingHardwareCard(s) {
  const gpu = s.gpu && s.gpu.present ? s.gpu : null;
  const npu = s.npu && s.npu.present ? s.npu : null;
  const fans = Array.isArray(s.fans) ? s.fans.filter((f) => f != null && Number.isFinite(num(f, NaN))) : [];
  const fc = s.fan_control && typeof s.fan_control === 'object' ? s.fan_control : null;
  const hasFans = fans.length > 0 || Boolean(fc && fc.driver_mode && fc.driver_mode !== 'none');
  // found but not readable (no USB access): Settings says so; here it would read "Online"
  const ups = s.ups?.available && !s.ups.permission_error && !s.ups.unreadable ? s.ups : null;

  const reading = upsPresentation(ups);
  const readable = reading.source === 'battery' || reading.source === 'mains';

  if (!gpu && !npu && !hasFans && !ups) return '';

  const zeroRpm =
    Boolean(fc?.zone1_zero_rpm || fc?.zone2_zero_rpm) ||
    (fans.length > 0 && fans.every((f) => Math.round(num(f, 0)) === 0));

  return html`<section class="mon-panel mon-hw-panel">
    <div class="mon-panel-head">
      <h2>${t('mon.hw_heading', 'Cooling & Hardware')}</h2>
    </div>
    <div class="mon-hw-list">
      ${
        gpu
          ? html`<div class="mon-hw-row">
              <div class="mon-hw-main">
                <span class="mon-hw-label">${t('mon.hw_gpu', 'GPU')}</span>
                <span class="mon-hw-name">${gpu.model || gpu.short_name || gpu.vendor || 'GPU'}</span>
              </div>
              <div class="mon-hw-badges">
                ${gpu.inference_active ? statusPill('ok', t('mon.ai_active', 'AI active')) : ''}
                ${
                  gpu.util_pct != null && Number.isFinite(num(gpu.util_pct, NaN))
                    ? html`<span class="mon-pill mon-mono">${formatFixed(num(gpu.util_pct, 0), 0)}%</span>`
                    : ''
                }
                ${
                  num(gpu.cur_freq_mhz, 0) > 0
                    ? html`<span class="mon-pill mon-mono">${Math.round(num(gpu.cur_freq_mhz, 0))} MHz</span>`
                    : ''
                }
              </div>
            </div>`
          : ''
      }
      ${
        npu
          ? html`<div class="mon-hw-row">
              <div class="mon-hw-main">
                <span class="mon-hw-label">${t('mon.hw_npu', 'NPU')}</span>
                <span class="mon-hw-name">${npu.model || npu.vendor || 'NPU'}</span>
              </div>
              <div class="mon-hw-badges">
                ${npu.inference_active ? statusPill('ok', t('mon.ai_active', 'AI active')) : ''}
                ${
                  npu.util_pct != null && Number.isFinite(num(npu.util_pct, NaN))
                    ? html`<span class="mon-pill mon-mono">${formatFixed(num(npu.util_pct, 0), 0)}%</span>`
                    : html`<span class="mon-pill">${t('mon.hw_ready', 'Ready')}</span>`
                }
                ${
                  num(npu.cur_freq_mhz, 0) > 0
                    ? html`<span class="mon-pill mon-mono">${Math.round(num(npu.cur_freq_mhz, 0))} MHz</span>`
                    : ''
                }
              </div>
            </div>`
          : ''
      }
      ${
        hasFans
          ? html`<div class="mon-hw-row">
              <div class="mon-hw-main">
                <span class="mon-hw-label">${t('mon.hw_fans', 'Fans')}</span>
                <span class="mon-hw-name mon-mono">
                  ${
                    fans.length
                      ? fans.map((rpm, i) => `F${i + 1}: ${formatNumber(Math.round(num(rpm, 0)))} RPM`).join(' · ')
                      : fc?.profile || '—'
                  }
                </span>
              </div>
              <div class="mon-hw-badges">
                ${zeroRpm ? statusPill('asleep', t('mon.zero_rpm', 'Zero RPM')) : ''}
                ${
                  mayUse(['hardware:fans'], currentUser()) && fc?.driver_mode !== 'bios' && fc?.driver_mode !== 'host'
                    ? html`<div class="mon-fan-modes" role="group" aria-label="${t('mon.fan_mode_group', 'Fan mode')}">
                        ${[
                          ['quiet', t('mon.fan_quiet', 'Quiet')],
                          ['balanced', t('mon.fan_balanced', 'Balanced')],
                          ['performance', t('mon.fan_performance', 'Performance')],
                        ].map(([mode, label]) => {
                          const active = String(fc?.profile || '').toLowerCase() === mode;
                          const tip = _fanModeBusy
                            ? t('mon.fan_mode_saving', 'Saving fan mode…')
                            : t('mon.fan_mode_tip', 'Switch fans to {mode}', { mode: label });
                          return html`<button
                            type="button"
                            class="mon-fan-mode-btn${active ? ' is-active' : ''}"
                            data-mon-fan-mode="${mode}"
                            aria-pressed="${active ? 'true' : 'false'}"
                            title="${tip}"
                            ${_fanModeBusy ? raw('disabled') : raw('')}
                          >
                            ${label}
                          </button>`;
                        })}
                      </div>`
                    : fc?.profile
                      ? html`<span class="mon-pill">${fc.profile}</span>`
                      : ''
                }
                ${
                  canOpen('hardware', currentUser())
                    ? html`<button type="button" class="mon-link" data-mon-open="fans">
                        ${t('mon.open_fans', 'Fan control')} →
                      </button>`
                    : ''
                }
              </div>
            </div>`
          : ''
      }
      ${
        ups
          ? html`<div class="mon-hw-row">
              <div class="mon-hw-main">
                <span class="mon-hw-label">${t('mon.hw_ups', 'UPS')}</span>
                <span class="mon-hw-name">${ups.model || 'UPS'}</span>
              </div>
              <div class="mon-hw-badges">
                ${statusPill(
                  reading.tone,
                  reading.state === 'mains'
                    ? t('mon.ups_online', 'Online')
                    : reading.source === 'battery' && reading.state !== 'battery'
                      ? upsDescription(reading)
                      : reading.label
                )}
                ${
                  readable && ups.power_watts != null && Number.isFinite(num(ups.power_watts, NaN))
                    ? html`<span class="mon-pill mon-mono">${ups.power_watts_estimated ? '≈' : ''}${formatFixed(num(ups.power_watts, 0), 0)} W</span>`
                    : ''
                }
                ${
                  reading.charge !== null
                    ? html`<span class="mon-pill mon-mono">
                        ${t('mon.ups_battery', 'Battery')} ${formatFixed(reading.charge, 0)}%
                      </span>`
                    : ''
                }
                ${
                  readable && ups.time_left_min != null && Number.isFinite(num(ups.time_left_min, NaN))
                    ? html`<span class="mon-hint mon-mono">
                        ${t('upx.backup_time', 'About {min} min on battery', { min: Math.round(num(ups.time_left_min, 0)) })}
                      </span>`
                    : ''
                }
              </div>
            </div>`
          : ''
      }
    </div>
  </section>`;
}

function renderOverview() {
  const s = getStats();
  const caps = getCaps();
  const cpuPct = num(s.cpu?.util ?? s.cpu?.load, 0);
  const cpuTemp = s.cpu?.temp;
  const cpuBd = _summary?.cpu_breakdown;
  const memPct = num(s.mem?.pct ?? s.mem?.percent, 0);
  const memDetail =
    s.mem?.used_gb != null && s.mem?.total_gb != null
      ? `${formatFixed(s.mem.used_gb, 1)} / ${formatFixed(s.mem.total_gb, 1)} GB`
      : s.mem?.used && s.mem?.total
        ? `${s.mem.used} / ${s.mem.total}`
        : `${formatFixed(memPct, 0)}%`;
  const rxRate = num(s.net?.rx_rate, 0);
  const txRate = num(s.net?.tx_rate, 0);
  const rxLabel = s.net?.rx || fmtRate(rxRate);
  const txLabel = s.net?.tx || fmtRate(txRate);
  const linkText = fmtLinkSpeed(s.net?.link_speed_mbps);
  const pressure = _summary?.pressure;
  const psi = pressure?.psi || {};
  const memInfo = pressure?.memory || {};
  const arc = _summary?.zfs_arc;

  const verdict = evaluateVerdict(s, pressure);
  const verdictOpen = 'ctaOpen' in verdict ? verdict.ctaOpen : '';
  const verdictTab = 'ctaTab' in verdict ? verdict.ctaTab : 'history';
  const ctaExtra = verdictOpen ? { 'data-mon-open': verdictOpen } : { 'data-mon-tab': verdictTab || 'history' };

  const verdictBanner = html`<section class="mon-verdict is-${verdict.level}" aria-live="polite">
    <div class="mon-verdict-icon" aria-hidden="true">${verdictIconSvg(verdict.level)}</div>
    <div class="mon-verdict-copy">
      ${statusPill(verdict.level, verdict.tag)}
      <p class="mon-verdict-text">${verdict.text}</p>
    </div>
    <div class="mon-verdict-cta">
      ${raw(uiButton({ label: verdict.ctaLabel, variant: 'primary', extra: ctaExtra }))}
    </div>
  </section>`;

  const cpuTone = cpuPct >= 85 ? 'crit' : cpuPct >= 65 ? 'warn' : 'brand';
  const iowaitHigh = cpuBd?.available && num(cpuBd.iowait_pct, 0) >= 10;
  const perCores = cpuBd?.available && Array.isArray(cpuBd.per_core) ? cpuBd.per_core : [];

  const liveStrips = html`<div class="mon-strips">
    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_cpu', 'CPU')}</span>
            <span data-mon-live="cpu-temp">${cpuTemp != null ? html`<span class="mon-pill mon-mono">${Math.round(num(cpuTemp))}°C</span>` : ''}</span>
          </div>
          <div class="mon-strip-val" data-mon-live="cpu-val">${formatFixed(cpuPct, 1)}%</div>
          <div class="mon-strip-sub">${s.cpu?.model || s.name || t('mon.host_cpu', 'Processor load')}</div>
        </div>
        <div class="mon-spark-box" data-mon-live="cpu-spark">
          ${sparklineSvg(_cpuRing, 100, `mon-tone-${cpuTone}`, t('mon.spark_cpu', 'Live CPU utilization'))}
        </div>
      </div>
      <div class="mon-meter-row">
        <span data-mon-live="cpu-bar">${thresholdBarSvg(cpuPct, 100, 65, cpuTone)}</span>
        <span class="mon-hint">${t('mon.cpu_meter_label', 'CPU load')} · ${t('mon.tick_hint', 'tick = warning limit')}</span>
      </div>
      <div data-mon-live="cpu-bd">${
        cpuBd?.available
          ? html`<div class="mon-cpu-bd mon-mono">
              <span>${t('mon.cpu_bd_user', 'User')} ${formatFixed(num(cpuBd.user_pct, 0), 1)}%</span>
              <span aria-hidden="true">·</span>
              <span>${t('mon.cpu_bd_system', 'System')} ${formatFixed(num(cpuBd.system_pct, 0), 1)}%</span>
              <span aria-hidden="true">·</span>
              <span class="${iowaitHigh ? 'mon-bd-warn' : ''}">
                ${t('mon.cpu_bd_iowait', 'I/O wait')} ${formatFixed(num(cpuBd.iowait_pct, 0), 1)}%
              </span>
            </div>`
          : ''
      }</div>
      ${
        perCores.length
          ? html`<details class="mon-cores-details"${_coresOpen ? raw(' open') : raw('')}>
              <summary>
                ${t('mon.cores_summary', '{n, plural, one {Per-core load (# core)} other {Per-core load (# cores)}}', {
                  n: perCores.length,
                })}
              </summary>
              <div class="mon-cores-grid" data-mon-live="cpu-cores">
                ${perCores.map((c) => {
                  const u = num(c.util_pct, 0);
                  const tone = u >= 85 ? 'crit' : u >= 65 ? 'warn' : 'brand';
                  return html`<div class="mon-core-cell">
                    <span class="mon-core-id mon-mono">C${c.core}</span>
                    ${thresholdBarSvg(u, 100, null, tone)}
                    <span class="mon-core-pct mon-mono">${Math.round(u)}%</span>
                  </div>`;
                })}
              </div>
            </details>`
          : ''
      }
    </section>

    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_memory', 'Memory')}</span>
            <span class="mon-pill mon-mono" data-mon-live="mem-pct">${formatFixed(memPct, 0)}%</span>
          </div>
          <div class="mon-strip-val" data-mon-live="mem-val">${memDetail}</div>
          <div class="mon-strip-sub">
            ${
              memInfo.cached_bytes
                ? t('mon.mem_cached_line', 'Cache {cache} · Swap {swap}', {
                    cache: fmtBytes(memInfo.cached_bytes),
                    swap: fmtBytes(memInfo.swap_used_bytes || 0),
                  })
                : t('mon.mem_active', 'System memory in use')
            }
          </div>
        </div>
        <div class="mon-spark-box" data-mon-live="mem-spark">
          ${sparklineSvg(_memRing, 100, 'mon-tone-ok', t('mon.spark_mem', 'Live memory utilization'))}
        </div>
      </div>
      <div data-mon-live="mem-comp">${renderMemoryComposition(s, memInfo, arc)}</div>
    </section>

    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_network', 'Network')}</span>
            <span data-mon-live="net-link">${linkText ? html`<span class="mon-pill mon-mono">${linkText}</span>` : ''}</span>
          </div>
          <div class="mon-strip-val mon-net-val" data-mon-live="net-val">
            <span class="mon-net-pair">
              <span class="mon-net-dir">${t('mon.net_rx_short', 'Down')}</span>
              <span>↓ ${rxLabel}</span>
            </span>
            <span class="mon-net-pair">
              <span class="mon-net-dir">${t('mon.net_tx_short', 'Up')}</span>
              <span>↑ ${txLabel}</span>
            </span>
          </div>
          <div class="mon-strip-sub">
            ${!s.net?.iface || s.net.iface === 'combined' ? t('mon.all_ports', 'All ports') : s.net.iface}
          </div>
        </div>
        <div class="mon-spark-box" data-mon-live="net-spark">
          ${sparklineSvg(_netRing, null, 'mon-tone-warn', t('mon.spark_net', 'Live network throughput'))}
        </div>
      </div>
    </section>
  </div>`;

  const psiKinds = ['cpu', 'memory', 'io'];
  const maxPsi = Math.max(...psiKinds.map((k) => num(psi[k]?.some?.avg10, 0)), 0);
  const overallPsiTone = maxPsi >= 25 ? 'crit' : maxPsi >= 5 ? 'warn' : 'ok';
  const overallPsiWord =
    overallPsiTone === 'crit'
      ? t('mon.psi_status_crit', 'Stalling')
      : overallPsiTone === 'warn'
        ? t('mon.psi_status_warn', 'Busy')
        : t('mon.psi_status_ok', 'Smooth');

  const psiSection = pressure?.psi_supported
    ? html`<section class="mon-panel">
        <div class="mon-panel-head">
          <h2>${t('mon.psi_heading', 'System responsiveness')}</h2>
          ${statusPill(overallPsiTone, overallPsiWord)}
        </div>
        <ul class="mon-psi-list">
          ${psiKinds.map((kind) => {
            const some = psi[kind]?.some || {};
            const labelMap = {
              cpu: t('mon.psi_cpu', 'CPU stall'),
              memory: t('mon.psi_mem', 'Memory stall'),
              io: t('mon.psi_io', 'I/O stall'),
            };
            const v10 = num(some.avg10, 0);
            const tone = v10 >= 25 ? 'crit' : v10 >= 5 ? 'warn' : 'ok';
            const word =
              tone === 'crit'
                ? t('mon.psi_plain_crit', 'Heavy wait')
                : tone === 'warn'
                  ? t('mon.psi_plain_warn', 'Light wait')
                  : t('mon.psi_plain_ok', 'No waiting');
            return html`<li class="mon-psi-row">
              <span class="mon-psi-name">${labelMap[kind]}</span>
              ${thresholdBarSvg(Math.min(100, v10), 100, 10, tone)}
              ${statusPill(tone, word)}
            </li>`;
          })}
        </ul>
        <details class="mon-experts"${_expertsOpen ? raw(' open') : raw('')}>
          <summary>${t('mon.for_experts', 'For experts')}</summary>
          <div class="mon-experts-body">
            <span class="mon-hint">${t('mon.psi_sub', '10s / 60s / 5m stall averages')}</span>
            ${psiKinds.map((kind) => {
              const some = psi[kind]?.some || {};
              const full = psi[kind]?.full || {};
              const labelMap = {
                cpu: t('mon.psi_cpu', 'CPU stall'),
                memory: t('mon.psi_mem', 'Memory stall'),
                io: t('mon.psi_io', 'I/O stall'),
              };
              const fullStr =
                full.avg10 != null ? ` · ${t('mon.psi_full', 'full')}: ${formatFixed(num(full.avg10, 0), 1)}%` : '';
              return html`<div class="mon-psi-raw">
                <span>${labelMap[kind]}</span>
                <span>
                  ${t('mon.psi_some', 'some')}: ${formatFixed(num(some.avg10, 0), 1)}% /
                  ${formatFixed(num(some.avg60, 0), 1)}% / ${formatFixed(num(some.avg300, 0), 1)}%${fullStr}
                </span>
              </div>`;
            })}
          </div>
        </details>
      </section>`
    : '';

  const narrative = buildRightNowNarrative(s, pressure);

  return html`<div class="mon-stack" data-mon-panel-tab="overview">
    <p class="mon-narrative" data-mon-live="narrative" aria-live="polite">${narrative}</p>
    <div id="mon-ov-verdict-host">${verdictBanner}</div>
    <div class="mon-ov-grid">
      <div class="mon-ov-main">${liveStrips}${psiSection}</div>
      <aside class="mon-ov-rail" id="mon-ov-rail-host">${renderOverviewRightRail(s, caps)}</aside>
    </div>
  </div>`;
}

function renderOverviewRightRail(s, caps) {
  const cpuTemp = s.cpu?.temp;
  const storagePct = num(s.storage?.pct, 0);
  const storageDetail =
    s.storage?.used && s.storage?.total ? `${s.storage.used} / ${s.storage.total}` : `${formatFixed(storagePct, 0)}%`;
  const storageTone = storagePct >= 92 ? 'crit' : storagePct >= 85 ? 'warn' : 'brand';
  const disks = Array.isArray(s.disks) ? s.disks : [];
  const activeCount = disks.filter((d) => !d.standby).length;
  const arc = _summary?.zfs_arc;
  const containers = caps.can_view_apps && Array.isArray(s.docker) ? s.docker : [];
  const runningApps = containers.filter((c) => {
    const st = String(c.state || c.status || '').toLowerCase();
    return st.includes('run') || st.startsWith('up');
  }).length;
  const loadAvg = Array.isArray(s.cpu?.load_avg) ? s.cpu.load_avg : null;

  const sortedDisks = [...disks].sort(
    (a, b) => Number(Boolean(a.standby)) - Number(Boolean(b.standby)) || num(b.temp, -1) - num(a.temp, -1)
  );

  const thermalRows = [];
  if (cpuTemp != null) {
    const ct = Math.round(num(cpuTemp));
    const cTone = ct >= 80 ? 'crit' : ct >= 70 ? 'warn' : 'ok';
    thermalRows.push(html`<li class="mon-temp-row is-${cTone}">
      <span class="mon-temp-name">${t('mon.kpi_cpu', 'CPU')}</span>
      ${thresholdBarSvg(ct, 95, 70, cTone)}
      <span class="mon-temp-val">${ct}°C</span>
    </li>`);
  }
  const canOpenDrives = canOpen('drives', currentUser());
  for (const d of sortedDisks) {
    const asleep = Boolean(d.standby);
    const [warn, crit] = driveWarnLimits(d);
    const maxScale = Math.max(70, crit + 10);
    const driveTarget = String(d.dev || d.name || '');
    const nameCell =
      canOpenDrives && driveTarget
        ? html`<button
            type="button"
            class="mon-temp-name mon-row-link"
            data-mon-drive="${driveTarget}"
            title="${t('mon.open_drive_tip', 'Open Drive Health for {name}', { name: d.name || driveTarget })}"
          >
            ${d.name}
          </button>`
        : html`<span class="mon-temp-name">${d.name}</span>`;
    if (asleep) {
      const rawLast = d.last_temp ?? d.temp;
      const lastTempNum = rawLast != null ? num(rawLast, NaN) : NaN;
      const lastTemp = Number.isFinite(lastTempNum) ? Math.round(lastTempNum) : null;
      const lastTime = d.last_temp_ts ? formatTime(d.last_temp_ts) : '';
      const lastLine =
        lastTemp != null
          ? lastTime
            ? t('mon.asleep_last', 'Last reading: {temp}°C · {time}', { temp: lastTemp, time: lastTime })
            : t('mon.asleep_last_notime', 'Last reading: {temp}°C', { temp: lastTemp })
          : '';
      thermalRows.push(html`<li class="mon-temp-row is-asleep">
        ${nameCell}
        ${thresholdBarSvg(lastTemp != null ? lastTemp : 0, maxScale, warn, 'asleep')}
        ${statusPill('asleep', t('mon.sleep_badge', 'Asleep'))}
        ${lastLine ? html`<span class="mon-temp-sub">${lastLine}</span>` : ''}
      </li>`);
    } else {
      const hasTemp = d.temp != null && Number.isFinite(num(d.temp, NaN));
      const tv = hasTemp ? Math.round(num(d.temp)) : 0;
      const tone = !hasTemp ? 'asleep' : tv >= crit ? 'crit' : tv >= warn ? 'warn' : 'ok';
      thermalRows.push(html`<li class="mon-temp-row is-${tone}">
        ${nameCell}
        ${thresholdBarSvg(hasTemp ? tv : 0, maxScale, warn, tone)}
        <span class="mon-temp-val">${hasTemp ? `${tv}°C` : '—'}</span>
      </li>`);
    }
  }

  const thermalsCard = html`<section class="mon-panel">
    <div class="mon-panel-head">
      <h2>${t('mon.drives_heading', 'Thermals & sleeping drives')}</h2>
      <span class="mon-hint">
        ${
          disks.length
            ? t('mon.drives_active_count', '{active, plural, one {# active} other {# active}} / {total}', {
                active: activeCount,
                total: disks.length,
              })
            : t('mon.tick_hint', 'tick = warning limit')
        }
      </span>
    </div>
    ${
      thermalRows.length
        ? html`<ul class="mon-temps-list">${thermalRows}</ul>`
        : html`<p class="mon-muted">${t('mon.no_drives', 'No drive telemetry reported yet.')}</p>`
    }
    <div class="mon-rail-foot">
      <span class="mon-hint">${t('mon.thermals_note', 'Sleeping drives show their last reading without being woken.')}</span>
      ${
        canOpenDrives
          ? html`<button type="button" class="mon-link" data-mon-open="drive-health">
              ${t('mon.open_drive_health', 'Open Drive Health')} →
            </button>`
          : ''
      }
    </div>
  </section>`;

  const coolingHwCard = renderCoolingHardwareCard(s);

  const editionLabel =
    _summary?.edition === 'os' ? t('mon.edition_os', 'Kiboto OS') : t('mon.edition_companion', 'Companion');

  const vitalsCard = html`<section class="mon-panel">
    <div class="mon-panel-head">
      <h2>${t('mon.vitals_heading', 'System vitals')}</h2>
      <span class="mon-pill">${editionLabel}</span>
    </div>
    <div class="mon-vital-cap">
      <div class="mon-vital-top">
        <span class="mon-vital-cap-label">${t('mon.kpi_storage', 'Storage')}</span>
        <span class="mon-vital-cap-val mon-mono">${storageDetail} (${formatFixed(storagePct, 0)}%)</span>
      </div>
      ${thresholdBarSvg(storagePct, 100, 85, storageTone)}
    </div>
    <dl class="mon-vitals-list">
      ${
        s.uptime
          ? html`<div class="mon-vital-row">
              <dt>${t('mon.vital_uptime', 'Uptime')}</dt>
              <dd class="mon-mono">${s.uptime}</dd>
            </div>`
          : html`<div class="mon-vital-row">
              <dt>${t('mon.pool_capacity', 'Storage capacity')}</dt>
              <dd class="mon-mono">${formatFixed(storagePct, 0)}%</dd>
            </div>`
      }
      ${
        loadAvg && loadAvg.length >= 3
          ? html`<div class="mon-vital-row">
              <dt>${t('mon.vital_load', 'Load average')}</dt>
              <dd class="mon-mono">
                ${formatFixed(num(loadAvg[0], 0), 2)} · ${formatFixed(num(loadAvg[1], 0), 2)} ·
                ${formatFixed(num(loadAvg[2], 0), 2)}
              </dd>
            </div>`
          : ''
      }
      ${
        arc?.available
          ? html`<div class="mon-vital-row">
              <dt>${t('mon.vital_arc', 'Read cache found')}</dt>
              <dd class="mon-mono">${formatFixed(num(arc.hit_rate_pct, 0), 0)}%</dd>
            </div>`
          : ''
      }
      ${
        caps.can_view_apps
          ? html`<div class="mon-vital-row">
              <dt>${t('mon.vital_apps', 'Running apps')}</dt>
              <dd class="mon-mono">
                ${t('mon.vital_apps_count', '{n, plural, one {# running} other {# running}}', { n: runningApps })}
              </dd>
            </div>`
          : ''
      }
      ${
        s.name
          ? html`<div class="mon-vital-row">
              <dt>${t('mon.vital_host', 'System')}</dt>
              <dd class="mon-mono">${s.name}</dd>
            </div>`
          : ''
      }
    </dl>
    <div class="mon-vital-links">
      <button type="button" class="mon-link" data-mon-tab="storage">
        ${t('mon.cta_storage', 'Open Storage & I/O')} →
      </button>
    </div>
  </section>`;

  return html`${thermalsCard}${coolingHwCard}${vitalsCard}`;
}

function patchOverviewLive(panel) {
  const host = panel.querySelector('[data-mon-panel-tab="overview"]');
  if (!host) {
    renderPanel();
    return;
  }
  const s = getStats();
  const cpuPct = num(s.cpu?.util ?? s.cpu?.load, 0);
  const cpuTemp = s.cpu?.temp;
  const cpuBd = s.cpu?.breakdown || _summary?.cpu_breakdown || null;
  const memPct = num(s.mem?.pct ?? s.mem?.percent, 0);
  const memDetail = s.mem?.used && s.mem?.total ? `${s.mem.used} / ${s.mem.total}` : `${formatFixed(memPct, 0)}%`;
  const rxLabel = s.net?.rx || fmtRate(s.net?.rx_rate);
  const txLabel = s.net?.tx || fmtRate(s.net?.tx_rate);
  const linkText = fmtLinkSpeed(s.net?.link_speed_mbps);
  const pressure = _summary?.pressure;
  const memInfo = pressure?.memory || {};
  const arc = _summary?.zfs_arc;
  const cpuTone = cpuPct >= 85 ? 'crit' : cpuPct >= 65 ? 'warn' : 'brand';
  const iowaitHigh = cpuBd?.available && num(cpuBd.iowait_pct, 0) >= 10;
  const perCores = cpuBd?.available && Array.isArray(cpuBd.per_core) ? cpuBd.per_core : [];

  const setText = (slot, text) => {
    const el = host.querySelector(`[data-mon-live="${slot}"]`);
    if (el && el.textContent !== text) el.textContent = text;
  };
  const setHtml = (slot, markup) => {
    const el = host.querySelector(`[data-mon-live="${slot}"]`);
    const next = String(markup);
    if (el && el.innerHTML !== next) el.innerHTML = next;
  };

  setText('cpu-val', `${formatFixed(cpuPct, 1)}%`);
  setHtml(
    'cpu-temp',
    cpuTemp != null ? html`<span class="mon-pill mon-mono">${Math.round(num(cpuTemp))}°C</span>` : ''
  );
  patchSparklineInPlace(
    host.querySelector('[data-mon-live="cpu-spark"]'),
    _cpuRing,
    100,
    `mon-tone-${cpuTone}`,
    t('mon.spark_cpu', 'Live CPU utilization')
  );
  patchThresholdBarInPlace(host.querySelector('[data-mon-live="cpu-bar"]'), cpuPct, 100, 65, cpuTone);
  setHtml(
    'cpu-bd',
    cpuBd?.available
      ? html`<div class="mon-cpu-bd mon-mono">
          <span>${t('mon.cpu_bd_user', 'User')} ${formatFixed(num(cpuBd.user_pct, 0), 1)}%</span>
          <span aria-hidden="true">·</span>
          <span>${t('mon.cpu_bd_system', 'System')} ${formatFixed(num(cpuBd.system_pct, 0), 1)}%</span>
          <span aria-hidden="true">·</span>
          <span class="${iowaitHigh ? 'mon-bd-warn' : ''}">
            ${t('mon.cpu_bd_iowait', 'I/O wait')} ${formatFixed(num(cpuBd.iowait_pct, 0), 1)}%
          </span>
        </div>`
      : ''
  );
  if (perCores.length) {
    const coresHost = host.querySelector('[data-mon-live="cpu-cores"]');
    const cells = coresHost ? coresHost.querySelectorAll('.mon-core-cell') : [];
    if (coresHost && cells.length === perCores.length) {
      for (let i = 0; i < perCores.length; i++) {
        const c = perCores[i];
        const u = num(c.util_pct, 0);
        const tone = u >= 85 ? 'crit' : u >= 65 ? 'warn' : 'brand';
        patchThresholdBarInPlace(cells[i], u, 100, null, tone);
        const pctEl = cells[i].querySelector('.mon-core-pct');
        const nextPct = `${Math.round(u)}%`;
        if (pctEl && pctEl.textContent !== nextPct) pctEl.textContent = nextPct;
      }
    } else {
      setHtml(
        'cpu-cores',
        perCores.map((c) => {
          const u = num(c.util_pct, 0);
          const tone = u >= 85 ? 'crit' : u >= 65 ? 'warn' : 'brand';
          return html`<div class="mon-core-cell">
            <span class="mon-core-id mon-mono">C${c.core}</span>
            ${thresholdBarSvg(u, 100, null, tone)}
            <span class="mon-core-pct mon-mono">${Math.round(u)}%</span>
          </div>`;
        })
      );
    }
  }
  setText('mem-pct', `${formatFixed(memPct, 0)}%`);
  setText('mem-val', memDetail);
  patchSparklineInPlace(
    host.querySelector('[data-mon-live="mem-spark"]'),
    _memRing,
    100,
    'mon-tone-ok',
    t('mon.spark_mem', 'Live memory utilization')
  );
  setHtml('mem-comp', renderMemoryComposition(s, memInfo, arc));
  setHtml('net-link', linkText ? html`<span class="mon-pill mon-mono">${linkText}</span>` : '');
  setHtml(
    'net-val',
    html`<span class="mon-net-pair">
        <span class="mon-net-dir">${t('mon.net_rx_short', 'Down')}</span>
        <span>↓ ${rxLabel}</span>
      </span>
      <span class="mon-net-pair">
        <span class="mon-net-dir">${t('mon.net_tx_short', 'Up')}</span>
        <span>↑ ${txLabel}</span>
      </span>`
  );
  patchSparklineInPlace(
    host.querySelector('[data-mon-live="net-spark"]'),
    _netRing,
    null,
    'mon-tone-warn',
    t('mon.spark_net', 'Live network throughput')
  );

  setText('narrative', buildRightNowNarrative(s, pressure));

  // Patch verdict and right rail only when their rendered HTML actually changes (preserving PSI <details> and focus).
  const verdict = evaluateVerdict(s, pressure);
  const verdictOpen = 'ctaOpen' in verdict ? verdict.ctaOpen : '';
  const verdictTab = 'ctaTab' in verdict ? verdict.ctaTab : 'history';
  const ctaExtra = verdictOpen ? { 'data-mon-open': verdictOpen } : { 'data-mon-tab': verdictTab || 'history' };
  const verdictHtml = String(html`<section class="mon-verdict is-${verdict.level}" aria-live="polite">
    <div class="mon-verdict-icon" aria-hidden="true">${verdictIconSvg(verdict.level)}</div>
    <div class="mon-verdict-copy">
      ${statusPill(verdict.level, verdict.tag)}
      <p class="mon-verdict-text">${verdict.text}</p>
    </div>
    <div class="mon-verdict-cta">
      ${raw(uiButton({ label: verdict.ctaLabel, variant: 'primary', extra: ctaExtra }))}
    </div>
  </section>`);
  const verdictHost = host.querySelector('#mon-ov-verdict-host');
  if (verdictHost && verdictHost.innerHTML !== verdictHtml) {
    const snap = capturePanelFocus(verdictHost);
    verdictHost.innerHTML = verdictHtml;
    restorePanelFocus(verdictHost, snap);
  }

  const railHost = host.querySelector('#mon-ov-rail-host');
  if (railHost) {
    const nextRailHtml = String(renderOverviewRightRail(s, getCaps()));
    if (railHost.innerHTML !== nextRailHtml) {
      const snap = capturePanelFocus(railHost);
      railHost.innerHTML = nextRailHtml;
      restorePanelFocus(railHost, snap);
    }
  }
}

function renderHistory() {
  _chartRegistry.clear();
  const ranges = ['1h', '6h', '24h', '7d', '30d'];
  const cpuPts = _history.map((p) => ({ x: p.ts, y: num(p.cpu_util, 0) }));
  const memPts = _history.map((p) => ({ x: p.ts, y: num(p.mem_pct, 0) }));
  const cpuTempPts = _history.map((p) => ({
    x: p.ts,
    y: p.cpu_temp != null && num(p.cpu_temp, 0) > 0 ? num(p.cpu_temp, NaN) : null,
  }));
  const rxPts = _history.map((p) => ({ x: p.ts, y: num(p.net_rx, 0) }));
  const txPts = _history.map((p) => ({ x: p.ts, y: num(p.net_tx, 0) }));
  const drPts = _history.map((p) => ({ x: p.ts, y: num(p.disk_read, 0) }));
  const dwPts = _history.map((p) => ({ x: p.ts, y: num(p.disk_write, 0) }));

  const tones = ['mon-tone-brand', 'mon-tone-ok', 'mon-tone-warn', 'mon-tone-crit'];

  // Collect per-drive temperature series (sleeping samples remain null so charts never invent flat lines)
  const driveNames = new Set();
  let maxFans = 0;
  for (const p of _history) {
    for (const d of p.disks || []) {
      if (d?.name) driveNames.add(d.name);
    }
    if (Array.isArray(p.fans)) maxFans = Math.max(maxFans, p.fans.length);
  }
  const driveSeries = [...driveNames].slice(0, 8).map((name, idx) => ({
    name,
    tone: tones[idx % tones.length],
    points: _history.map((p) => {
      const hit = (p.disks || []).find((d) => d.name === name);
      return { x: p.ts, y: hit && !hit.standby && hit.temp != null ? num(hit.temp, NaN) : null };
    }),
  }));

  const fanSeries = Array.from({ length: Math.min(maxFans, 6) }, (_, idx) => ({
    name: t('mon.series_fan_n', 'Fan {n}', { n: idx + 1 }),
    tone: tones[idx % tones.length],
    points: _history.map((p) => ({
      x: p.ts,
      y: Array.isArray(p.fans) && p.fans[idx] != null ? num(p.fans[idx], NaN) : null,
    })),
  }));
  const hasFanHistory = fanSeries.some((s) => s.points.some((pt) => pt.y !== null && Number.isFinite(pt.y)));

  return html`<div class="mon-stack">
    <div class="mon-toolbar">
      <div class="mon-seg" role="group" aria-label="${t('mon.range_group', 'History range')}">
        ${ranges.map(
          (r) => html`<button
            type="button"
            class="mon-seg-btn ${_range === r ? 'active' : ''}"
            data-mon-range="${r}"
            aria-pressed="${_range === r ? 'true' : 'false'}"
          >
            ${r}
          </button>`
        )}
      </div>
      <span class="mon-muted mon-mono">
        ${
          _loadingHistory
            ? t('mon.loading', 'Loading…')
            : t('mon.sample_count', '{n, plural, one {# sample} other {# samples}}', { n: _history.length })
        }
      </span>
    </div>

    <div class="mon-charts-grid">
      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_cpu_mem', 'CPU & Memory (%)')}</h2></div>
        ${chartSvg(
          [
            { name: t('mon.series_cpu', 'CPU'), tone: 'mon-tone-brand', points: cpuPts },
            { name: t('mon.series_mem', 'Memory'), tone: 'mon-tone-ok', points: memPts },
          ],
          {
            id: 'cpu-mem',
            unit: '%',
            fixedMax: 100,
            ariaLabel: t('mon.chart_cpu_mem', 'CPU & Memory (%)'),
            marks: chartMarks('cpu-mem'),
          }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_cpu_temp', 'CPU Temperature (°C)')}</h2></div>
        ${chartSvg([{ name: t('mon.series_cpu_temp', 'CPU Temp'), tone: 'mon-tone-warn', points: cpuTempPts }], {
          id: 'cpu-temp',
          unit: '°C',
          ariaLabel: t('mon.chart_cpu_temp', 'CPU Temperature (°C)'),
          marks: chartMarks('cpu-temp'),
        })}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_network', 'Network Throughput')}</h2></div>
        ${chartSvg(
          [
            { name: t('mon.series_rx', 'Download'), tone: 'mon-tone-brand', points: rxPts },
            { name: t('mon.series_tx', 'Upload'), tone: 'mon-tone-warn', points: txPts },
          ],
          { id: 'network', unit: 'rate', ariaLabel: t('mon.chart_network', 'Network Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_disk_io', 'Disk Throughput')}</h2></div>
        ${chartSvg(
          [
            { name: t('mon.series_read', 'Read'), tone: 'mon-tone-ok', points: drPts },
            { name: t('mon.series_write', 'Write'), tone: 'mon-tone-crit', points: dwPts },
          ],
          { id: 'disk-io', unit: 'rate', ariaLabel: t('mon.chart_disk_io', 'Disk Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_drive_temps', 'Drive Temperatures (°C)')}</h2></div>
        ${chartSvg(driveSeries, {
          id: 'drive-temps',
          unit: '°C',
          ariaLabel: t('mon.chart_drive_temps', 'Drive Temperatures (°C)'),
          nullLabel: t('mon.sleep_badge', 'Asleep'),
          marks: chartMarks('drive-temps'),
        })}
      </section>

      ${
        hasFanHistory
          ? html`<section class="mon-panel">
              <div class="mon-panel-head"><h2>${t('mon.chart_fans', 'Fan Speeds (RPM)')}</h2></div>
              ${chartSvg(fanSeries, {
                id: 'fans',
                unit: ' RPM',
                ariaLabel: t('mon.chart_fans', 'Fan Speeds (RPM)'),
                marks: chartMarks('fans'),
              })}
            </section>`
          : ''
      }
    </div>
  </div>`;
}

function procStateBadge(rawState) {
  const low = String(rawState || '')
    .trim()
    .toLowerCase();
  if (low === 'running' || low === 'r') return statusPill('ok', t('mon.proc_state_r', 'Running'));
  if (low === 'disk_sleep' || low === 'd') return statusPill('warn', t('mon.proc_state_d', 'Disk wait'));
  if (low === 'zombie' || low === 'z') return statusPill('crit', t('mon.proc_state_z', 'Zombie'));
  if (low === 'stopped' || low === 't') return statusPill('warn', t('mon.proc_state_t', 'Stopped'));
  if (low === 'idle' || low === 'i') return statusPill('asleep', t('mon.proc_state_i', 'Idle'));
  if (low === 'sleeping' || low === 's') return statusPill('asleep', t('mon.proc_state_s', 'Sleeping'));
  return html`<span class="mon-pill">${rawState || '—'}</span>`;
}

function isContainerRunning(c) {
  const cond = String(c.condition || '').toLowerCase();
  if (cond === 'running' || cond === 'unhealthy' || cond === 'starting') return true;
  if (cond === 'stopped' || cond === 'crashed' || cond === 'dead') return false;
  const rawStatus = String(c.state || c.status || '').toLowerCase();
  return (
    rawStatus.includes('run') ||
    String(c.status || '')
      .toLowerCase()
      .startsWith('up')
  );
}

function containerStatusBadge(c) {
  const cond = String(c.condition || '').toLowerCase();
  if (cond === 'crashed' || cond === 'dead') {
    return statusPill('crit', t('mon.app_crashed', 'Crashed'));
  }
  if (cond === 'unhealthy') {
    return statusPill('warn', t('mon.app_unhealthy', 'Unhealthy'));
  }
  if (cond === 'restarting') {
    return statusPill('warn', t('mon.app_restarting', 'Restarting'));
  }
  const running = isContainerRunning(c);
  return statusPill(
    running ? 'ok' : 'asleep',
    running ? t('mon.app_running', 'Running') : t('mon.app_stopped', 'Stopped')
  );
}

function renderProcesses() {
  const caps = getCaps();
  const stats = getStats();
  const list = Array.isArray(_processes?.processes) ? _processes.processes : [];
  const q = _procFilter.trim().toLowerCase();
  const filtered = q
    ? list.filter((p) =>
        `${p.name || ''} ${p.command || ''} ${p.pid || ''} ${p.vm_name || ''} ${caps.can_view_apps ? p.container_id || '' : ''}`
          .toLowerCase()
          .includes(q)
      )
    : list;
  const maxRss = Math.max(...filtered.map((p) => num(p.rss_bytes, 0)), 1);

  const allContainers = caps.can_view_apps && Array.isArray(stats.docker) ? stats.docker : [];
  const containerByCid = new Map();
  for (const c of allContainers) {
    const shortId = String(c.id || '')
      .slice(0, 12)
      .toLowerCase();
    if (shortId) containerByCid.set(shortId, c);
    const fullId = String(c.full_id || '')
      .slice(0, 12)
      .toLowerCase();
    if (fullId) containerByCid.set(fullId, c);
  }

  let containers = allContainers;
  if (_appsRunningOnly) {
    containers = containers.filter((c) => isContainerRunning(c));
  }
  if (q) {
    containers = containers.filter((c) =>
      `${c.name || ''} ${c.image || ''} ${c.stack || ''} ${c.service || ''} ${c.id || ''}`.toLowerCase().includes(q)
    );
  }
  containers = [...containers].sort((a, b) => {
    if (_appSort === 'memory')
      return num(b.mem_used, 0) - num(a.mem_used, 0) || String(a.name || '').localeCompare(String(b.name || ''));
    if (_appSort === 'network') {
      const na = num(a.net_rx, 0) + num(a.net_tx, 0);
      const nb = num(b.net_rx, 0) + num(b.net_tx, 0);
      return nb - na || String(a.name || '').localeCompare(String(b.name || ''));
    }
    if (_appSort === 'name') return String(a.name || '').localeCompare(String(b.name || ''));
    return (
      num(b.cpu_pct, 0) - num(a.cpu_pct, 0) ||
      num(b.mem_used, 0) - num(a.mem_used, 0) ||
      String(a.name || '').localeCompare(String(b.name || ''))
    );
  });
  const maxAppMem = Math.max(...containers.map((c) => num(c.mem_used, 0)), 1);

  return html`<div class="mon-stack" data-mon-panel-tab="processes">
    <div class="mon-toolbar">
      <label class="mon-search-wrap">
        <svg class="ic mon-ic" viewBox="0 0 24 24" aria-hidden="true">${raw('<use href="#i-search"></use>')}</svg>
        <input
          type="search"
          class="mon-search"
          id="mon-proc-search"
          value="${_procFilter}"
          placeholder="${t('mon.proc_filter_ph', 'Filter processes by name or PID…')}"
          aria-label="${t('mon.proc_filter_ph', 'Filter processes by name or PID…')}"
        />
      </label>
      <div class="mon-toolbar-group">
        <div class="mon-seg" role="group" aria-label="${t('mon.proc_sort', 'Sort processes')}">
          <button
            type="button"
            class="mon-seg-btn ${_procSort === 'memory' ? 'active' : ''}"
            data-mon-sort="memory"
            aria-pressed="${_procSort === 'memory' ? 'true' : 'false'}"
          >
            ${t('mon.sort_memory', 'Memory')}
          </button>
          <button
            type="button"
            class="mon-seg-btn ${_procSort === 'cpu' ? 'active' : ''}"
            data-mon-sort="cpu"
            aria-pressed="${_procSort === 'cpu' ? 'true' : 'false'}"
          >
            ${t('mon.sort_cpu_pct', 'CPU %')}
          </button>
        </div>
      </div>
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.procs_heading', 'Host Processes')}</h2>
        <span class="mon-muted mon-mono" id="mon-procs-count">
          ${
            _processes
              ? t('mon.procs_total', '{n, plural, one {# process total} other {# processes total}}', {
                  n: num(_processes.total_processes, filtered.length),
                })
              : t('mon.loading', 'Loading…')
          }
        </span>
      </div>
      <div id="mon-procs-table-host">${
        filtered.length
          ? html`<div
              class="kb-datatable-wrap"
              role="region"
              tabindex="0"
              aria-label="${t('mon.table_procs_label', 'Host processes')}"
            >
              <table class="kb-datatable">
                <thead>
                  <tr>
                    <th>${t('mon.col_pid', 'PID')}</th>
                    <th>${t('mon.col_name', 'Process')}</th>
                    <th>${t('mon.col_state', 'State')}</th>
                    <th class="is-end">${t('mon.col_cpu_pct', 'CPU %')}</th>
                    <th class="is-end">${t('mon.col_rss', 'Memory')}</th>
                    <th class="is-end">${t('mon.col_threads', 'Threads')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${filtered.map((p) => {
                    const pidStr = String(p.pid);
                    const rss = num(p.rss_bytes, 0);
                    const hasCpuPct = p.cpu_percent != null && Number.isFinite(num(p.cpu_percent, NaN));
                    const cpuPctVal = hasCpuPct ? num(p.cpu_percent, 0) : 0;
                    const matchedApp =
                      caps.can_view_apps && p.container_id
                        ? containerByCid.get(String(p.container_id).toLowerCase())
                        : null;
                    const appLabel = caps.can_view_apps
                      ? matchedApp?.name || (p.container_id ? String(p.container_id).slice(0, 12) : '')
                      : '';
                    const appJumpName = caps.can_view_apps ? matchedApp?.name || '' : '';
                    const vmName = p.vm_name ? String(p.vm_name) : '';
                    const appChip = appLabel
                      ? appJumpName
                        ? html`<button
                            type="button"
                            class="mon-pill mon-app-chip is-clickable"
                            data-mon-open-app="${appJumpName}"
                            title="${t('mon.open_app_tip', 'Open {name} in App Center', { name: appJumpName })}"
                          >
                            ${appLabel}
                          </button>`
                        : html`<span class="mon-pill mon-app-chip">${appLabel}</span>`
                      : '';
                    const vmChip = vmName
                      ? html`<span class="mon-pill mon-vm-chip">${t('mon.vm_chip', 'VM · {name}', { name: vmName })}</span>`
                      : '';
                    const isExpanded = _openProcPids.has(pidStr);
                    return html`<tr>
                      <td class="is-mono">${p.pid}</td>
                      <td>
                        <div class="mon-proc-cell">
                        <details class="mon-proc-details" data-pid="${pidStr}"${isExpanded ? raw(' open') : raw('')}>
                          <summary class="mon-proc-summary">
                            <span class="mon-proc-name">${p.name}</span>
                          </summary>
                          <dl class="mon-proc-inspector">
                            <div>
                              <dt>${t('mon.proc_inspector_cmd', 'Command')}</dt>
                              <dd class="mon-mono mon-proc-cmd-full">${p.command || p.name || '—'}</dd>
                            </div>
                            <div>
                              <dt>${t('mon.proc_inspector_ppid', 'Parent PID')}</dt>
                              <dd class="mon-mono">${num(p.ppid, 0)}</dd>
                            </div>
                            <div>
                              <dt>${t('mon.col_threads', 'Threads')}</dt>
                              <dd class="mon-mono">${num(p.threads, 1)}</dd>
                            </div>
                            <div>
                              <dt>${t('mon.proc_inspector_swap', 'Swap')}</dt>
                              <dd class="mon-mono">${fmtBytes(p.vm_swap_bytes || 0)}</dd>
                            </div>
                            <div>
                              <dt>${t('mon.proc_inspector_cpu_time', 'CPU time')}</dt>
                              <dd class="mon-mono">${formatFixed(num(p.cpu_seconds, 0), 1)}s</dd>
                            </div>
                            ${
                              appLabel
                                ? html`<div>
                                    <dt>${t('mon.proc_inspector_app', 'App')}</dt>
                                    <dd>${appChip}</dd>
                                  </div>`
                                : ''
                            }
                            ${
                              vmName
                                ? html`<div>
                                    <dt>${t('mon.proc_inspector_vm', 'Virtual machine')}</dt>
                                    <dd>${vmChip}</dd>
                                  </div>`
                                : ''
                            }
                          </dl>
                        </details>
                        ${appChip || vmChip ? html`<span class="mon-proc-tags">${appChip}${vmChip}</span>` : ''}
                        </div>
                      </td>
                      <td>${procStateBadge(p.state)}</td>
                      <td class="is-end is-mono">
                        ${
                          hasCpuPct
                            ? `${formatFixed(cpuPctVal, 1)}%`
                            : html`<span
                                class="mon-muted"
                                title="${t('mon.proc_cpu_cold_title', 'Live CPU % appears on the next refresh sample')}"
                              >—</span>`
                        }
                      </td>
                      <td class="is-end is-mono">
                        <span class="mon-cell-bar">
                          ${thresholdBarSvg(rss, maxRss, null, 'brand')}
                          <span>${fmtBytes(rss)}</span>
                        </span>
                      </td>
                      <td class="is-end is-mono">${num(p.threads, 1)}</td>
                    </tr>`;
                  })}
                </tbody>
              </table>
            </div>`
          : html`<p class="mon-muted">${t('mon.no_procs', 'No matching processes found.')}</p>`
      }</div>
    </section>

    ${
      caps.can_view_apps
        ? html`<section class="mon-panel">
            <div class="mon-panel-head">
              <h2>${t('mon.apps_heading', 'Running Apps')}</h2>
              <div class="mon-inline-actions">
                <div class="mon-seg" role="group" aria-label="${t('mon.app_sort_label', 'Sort apps')}">
                  ${[
                    ['cpu', t('mon.app_sort_cpu', 'CPU %')],
                    ['memory', t('mon.app_sort_mem', 'Memory')],
                    ['network', t('mon.app_sort_net', 'Network')],
                    ['name', t('mon.app_sort_name', 'Name')],
                  ].map(
                    ([key, label]) => html`<button
                      type="button"
                      class="mon-seg-btn ${_appSort === key ? 'active' : ''}"
                      data-mon-app-sort="${key}"
                      aria-pressed="${_appSort === key ? 'true' : 'false'}"
                    >
                      ${label}
                    </button>`
                  )}
                </div>
                <button
                  type="button"
                  class="mon-chip-btn ${_appsRunningOnly ? 'active' : ''}"
                  data-mon-action="toggle-apps-running"
                  aria-pressed="${_appsRunningOnly ? 'true' : 'false'}"
                  title="${t('mon.apps_running_only_title', 'Show only running apps')}"
                >
                  ${t('mon.apps_running_only', 'Running only')}
                </button>
                ${raw(
                  uiButton({
                    label: t('mon.open_apps', 'Open Apps'),
                    variant: 'ghost',
                    extra: { 'data-mon-open': 'containers' },
                  })
                )}
                ${
                  caps.is_admin
                    ? raw(
                        uiButton({
                          label: t('mon.open_terminal', 'Open Terminal'),
                          variant: 'ghost',
                          extra: { 'data-mon-open': 'terminal' },
                        })
                      )
                    : ''
                }
              </div>
            </div>
            <div id="mon-apps-table-host">${
              containers.length
                ? html`<div
                    class="kb-datatable-wrap"
                    role="region"
                    tabindex="0"
                    aria-label="${t('mon.table_apps_label', 'Running apps')}"
                  >
                    <table class="kb-datatable">
                      <thead>
                        <tr>
                          <th>${t('mon.col_app', 'App')}</th>
                          <th>${t('mon.col_status', 'Status')}</th>
                          <th class="is-end">${t('mon.col_cpu', 'CPU %')}</th>
                          <th class="is-end">${t('mon.col_mem', 'Memory')}</th>
                          <th class="is-end">${t('mon.col_net_io', 'Net RX / TX')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${containers.map((c) => {
                          const cpuVal = num(c.cpu_pct, 0);
                          const cpuTone = cpuVal >= 85 ? 'crit' : cpuVal >= 50 ? 'warn' : 'brand';
                          const cpuHist = Array.isArray(c.cpu_hist)
                            ? c.cpu_hist
                            : Array.isArray(c.cpu_history)
                              ? c.cpu_history
                              : [];
                          const memUsed = num(c.mem_used, 0);
                          const memLimit = num(c.mem_limit, 0);
                          const memMax = memLimit > 0 ? memLimit : maxAppMem;
                          const memTone = memLimit > 0 && memUsed / memLimit >= 0.85 ? 'warn' : 'ok';
                          const memText =
                            memLimit > 0 ? `${fmtBytes(memUsed)} / ${fmtBytes(memLimit)}` : fmtBytes(memUsed);
                          const rx = num(c.net_rx, 0);
                          const tx = num(c.net_tx, 0);
                          const running = isContainerRunning(c);
                          const metaSub = [c.stack, c.image].filter(Boolean).join(' · ');
                          const badges = Array.isArray(c.hardware_badges) ? c.hardware_badges.slice(0, 3) : [];
                          return html`<tr>
                            <td>
                              <div class="mon-app-cell">
                                ${
                                  c.name
                                    ? html`<button
                                        type="button"
                                        class="mon-row-link is-strong"
                                        data-mon-open-app="${c.name}"
                                        title="${t('mon.open_app_tip', 'Open {name} in App Center', { name: c.name })}"
                                      >
                                        ${c.name}
                                      </button>`
                                    : html`<span class="is-strong">${c.id || '—'}</span>`
                                }
                                ${badges.map((b) => html`<span class="mon-pill mon-hw-badge">${String(b)}</span>`)}
                              </div>
                              ${metaSub ? html`<div class="mon-proc-cmd">${metaSub}</div>` : ''}
                            </td>
                            <td>${containerStatusBadge(c)}</td>
                            <td class="is-end is-mono">
                              <span class="mon-cell-bar">
                                ${
                                  cpuHist.length >= 2
                                    ? sparklineSvg(
                                        cpuHist.map((v) => num(v, 0)),
                                        100,
                                        `mon-tone-${cpuTone}`,
                                        t('mon.app_spark_cpu', 'Recent CPU usage'),
                                        true
                                      )
                                    : thresholdBarSvg(Math.min(100, cpuVal), 100, 80, cpuTone)
                                }
                                <span>${formatFixed(cpuVal, 1)}%</span>
                              </span>
                            </td>
                            <td class="is-end is-mono">
                              <span class="mon-cell-bar">
                                ${thresholdBarSvg(memUsed, memMax, null, memTone)}
                                <span>${memText}</span>
                              </span>
                            </td>
                            <td class="is-end is-mono is-muted">
                              ${running || rx > 0 || tx > 0 ? `↓ ${fmtBytes(rx)} · ↑ ${fmtBytes(tx)}` : '—'}
                            </td>
                          </tr>`;
                        })}
                      </tbody>
                    </table>
                  </div>`
                : html`<p class="mon-muted">${t('mon.no_apps', 'No running containers reported.')}</p>`
            }</div>
          </section>`
        : ''
    }
  </div>`;
}

function syncOpenProcPids(root) {
  const existingProcs = root.querySelectorAll('details.mon-proc-details[data-pid]');
  for (const det of existingProcs) {
    if (det instanceof HTMLDetailsElement) {
      const pid = det.getAttribute('data-pid');
      if (pid) {
        if (det.open) _openProcPids.add(pid);
        else _openProcPids.delete(pid);
      }
    }
  }
}

function patchTbodyOrHost(curHost, nextHost) {
  if (!curHost || !nextHost) return;
  const curTbody = curHost.querySelector('tbody');
  const nextTbody = nextHost.querySelector('tbody');
  if (curTbody && nextTbody) {
    if (curTbody.innerHTML !== nextTbody.innerHTML) {
      const snap = capturePanelFocus(curTbody);
      curTbody.innerHTML = nextTbody.innerHTML;
      restorePanelFocus(curTbody, snap);
    }
  } else if (curHost.innerHTML !== nextHost.innerHTML) {
    const snap = capturePanelFocus(curHost);
    curHost.innerHTML = nextHost.innerHTML;
    restorePanelFocus(curHost, snap);
  }
}

function patchProcessesPanel({ includeProcs = true, includeApps = true } = {}) {
  const panel = document.getElementById('mon-panel-root');
  if (!panel) return;
  const tabRoot = panel.querySelector('[data-mon-panel-tab="processes"]');
  if (!tabRoot) {
    renderPanel();
    return;
  }
  syncOpenProcPids(tabRoot);
  const temp = document.createElement('div');
  temp.innerHTML = String(renderProcesses());

  if (includeProcs) {
    const curCount = tabRoot.querySelector('#mon-procs-count');
    const nextCount = temp.querySelector('#mon-procs-count');
    if (curCount && nextCount && curCount.textContent !== nextCount.textContent) {
      curCount.textContent = nextCount.textContent;
    }
    patchTbodyOrHost(tabRoot.querySelector('#mon-procs-table-host'), temp.querySelector('#mon-procs-table-host'));
  }
  if (includeApps) {
    const curApps = tabRoot.querySelector('#mon-apps-table-host');
    const nextApps = temp.querySelector('#mon-apps-table-host');
    if (curApps && nextApps) {
      patchTbodyOrHost(curApps, nextApps);
    } else if (!curApps && nextApps) {
      renderPanel();
    }
  }
}

function renderStorage() {
  const io = _summary?.disks_io || { disks: [], total_read_mb_s: 0, total_write_mb_s: 0 };
  const arc = _summary?.zfs_arc || { available: false };
  const disks = Array.isArray(io.disks) ? io.disks : [];
  const arcHit = num(arc.hit_rate_pct, 0);
  const arcTone = arcHit >= 85 ? 'ok' : arcHit >= 60 ? 'warn' : 'crit';

  return html`<div class="mon-stack">
    <div class="mon-info-banner">
      <span>
        ${t(
          'mon.zero_wake_note',
          'Sleeping drives stay asleep: these numbers come from what the system already knows, never from waking a drive.'
        )}
      </span>
      ${raw(
        uiButton({
          label: _loadingIo ? t('mon.sampling', 'Measuring…') : t('mon.sample_now', 'Measure now'),
          variant: 'primary',
          extra: {
            'data-mon-action': 'refresh-io',
            disabled: _loadingIo,
            title: t('mon.sample_io_title', 'Measure how busy the drives are now, without waking a sleeping one'),
          },
        })
      )}
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.disk_io_heading', 'Live drive activity')}</h2>
        <span class="mon-muted mon-mono">
          ${t('mon.io_totals', 'Read {r} MB/s · Write {w} MB/s', {
            r: formatFixed(num(io.total_read_mb_s, 0), 2),
            w: formatFixed(num(io.total_write_mb_s, 0), 2),
          })}
        </span>
      </div>
      ${
        disks.length
          ? html`<div
              class="kb-datatable-wrap"
              role="region"
              tabindex="0"
              aria-label="${t('mon.table_io_label', 'Live drive activity')}"
            >
              <table class="kb-datatable">
                <thead>
                  <tr>
                    <th>${t('mon.col_drive', 'Drive')}</th>
                    <th class="is-end">${t('mon.col_read', 'Read MB/s')}</th>
                    <th class="is-end">${t('mon.col_write', 'Write MB/s')}</th>
                    <th class="is-end">${t('mon.col_iops', 'Operations/s')}</th>
                    <th class="is-end">${t('mon.col_queue', 'Waiting')}</th>
                    <th class="is-end">${t('mon.col_busy', 'Busy')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${disks.map((d) => {
                    const busy = num(d.busy_percent, 0);
                    const bTone = busy >= 85 ? 'crit' : busy >= 65 ? 'warn' : 'ok';
                    const driveTarget = String(d.dev || d.name || '');
                    const canDrives = canOpen('drives', currentUser());
                    return html`<tr>
                      <td class="is-mono is-strong">
                        ${
                          canDrives && driveTarget
                            ? html`<button
                                type="button"
                                class="mon-row-link is-mono is-strong"
                                data-mon-drive="${driveTarget}"
                                title="${t('mon.open_drive_tip', 'Open Drive Health for {name}', { name: d.name || driveTarget })}"
                              >
                                ${d.name}
                              </button>`
                            : d.name
                        }
                      </td>
                      <td class="is-end is-mono">${formatFixed(num(d.read_mb_s, 0), 2)}</td>
                      <td class="is-end is-mono">${formatFixed(num(d.write_mb_s, 0), 2)}</td>
                      <td class="is-end is-mono">${formatFixed(num(d.read_iops, 0) + num(d.write_iops, 0), 1)}</td>
                      <td class="is-end is-mono">${num(d.in_flight, 0)}</td>
                      <td class="is-end is-mono">
                        <span class="mon-cell-bar">
                          ${thresholdBarSvg(busy, 100, 75, bTone)}
                          <span>${formatFixed(busy, 1)}%</span>
                        </span>
                      </td>
                    </tr>`;
                  })}
                </tbody>
              </table>
            </div>`
          : html`<p class="mon-muted">${t('mon.no_disk_io', 'No block device counters reported yet.')}</p>`
      }
    </section>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.zfs_arc_heading', 'Read cache')}</h2>
        ${
          arc.available
            ? statusPill(arcTone, t('mon.nfs_active', 'Active'))
            : html`<span class="mon-pill">${t('mon.not_active', 'Not active')}</span>`
        }
      </div>
      ${
        arc.available
          ? html`<div class="mon-cache-facts">
                <span>${t('mon.arc_found', 'Found in the cache:')} <strong class="mon-mono">${formatFixed(arcHit, 0)}%</strong></span>
                <span>${t('mon.arc_size', 'Size:')} <strong class="mon-mono">${fmtBytes(arc.size_bytes)}</strong></span>
                <span>${t('mon.arc_max', 'Cap:')} <strong class="mon-mono">${fmtBytes(arc.max_bytes)}</strong></span>
              </div>
              <details class="mon-experts">
                <summary>${t('mon.for_experts', 'For experts')}</summary>
                <div class="mon-experts-body">
                ${thresholdBarSvg(arcHit, 100, null, arcTone)}
                <div class="mon-arc-grid">
                  <div class="mon-mini-stat">
                    <span class="mon-hint">${t('mon.arc_hits', 'Hits / Misses')}</span>
                    <strong>${formatNumber(num(arc.hits, 0))} / ${formatNumber(num(arc.misses, 0))}</strong>
                  </div>
                  ${
                    arc.l2_present
                      ? html`<div class="mon-mini-stat">
                          <span class="mon-hint">L2ARC</span>
                          <strong>${fmtBytes(arc.l2_size_bytes)} (${formatFixed(num(arc.l2_hit_rate_pct, 0), 1)}%)</strong>
                        </div>`
                      : ''
                  }
                </div>
                </div>
              </details>`
          : html`<p class="mon-muted">${t('mon.zfs_arc_unavailable', 'This Kiboto keeps no ZFS read cache in memory.')}</p>`
      }
    </section>

    ${renderDriveWakeLogCard()}
  </div>`;
}

function renderDriveWakeLogCard() {
  const data = _driveWakes;
  const events = Array.isArray(data?.events) ? data.events : [];
  const last24h = num(data?.summary?.last_24h, 0);
  const canDrives = canOpen('drives', currentUser());
  const badgeTone = last24h >= 10 ? 'warn' : last24h > 0 ? 'accent' : 'ok';
  const countText =
    _loadingWakes && !data
      ? t('mon.loading', 'Loading…')
      : t('mon.wake_day_count', '{n, plural, one {# wakeup in 24h} other {# wakeups in 24h}}', { n: last24h });

  return html`<details class="mon-panel mon-wake-panel" id="mon-drive-wakes"${_wakeLogOpen ? raw(' open') : raw('')}>
    <summary class="mon-wake-summary">
      <div class="mon-wake-summary-left">
        <h2 class="mon-wake-title">${t('mon.wake_log_heading', 'Why did my drives wake?')}</h2>
        <span class="mon-hint">${t('mon.wake_log_note', 'Passively recorded whenever a sleeping drive spins up — never wakes drives.')}</span>
      </div>
      <span class="mon-pill is-${badgeTone} mon-mono">${countText}</span>
    </summary>
    <div class="mon-wake-body">
      ${
        events.length
          ? html`<div
              class="kb-datatable-wrap"
              role="region"
              tabindex="0"
              aria-label="${t('mon.wake_log_table_label', 'Recorded drive wakeups')}"
            >
              <table class="kb-datatable kb-datatable--compact">
                <thead>
                  <tr>
                    <th>${t('mon.wake_col_time', 'Time')}</th>
                    <th>${t('mon.col_drive', 'Drive')}</th>
                    <th>${t('mon.wake_col_cause', 'Likely cause')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${events.map((ev) => {
                    const devName = String(ev.dev || ev.name || '');
                    const meta = [ev.bay, ev.model].filter(Boolean).join(' · ');
                    const causeKind = String(ev.cause_kind || 'unknown');
                    const causeText =
                      causeKind === 'unknown'
                        ? t('mon.wake_cause_unknown', 'Unknown / OS flush')
                        : causeKind === 'smb'
                          ? t('mon.wake_cause_smb', 'SMB file sharing')
                          : causeKind === 'ai_sync'
                            ? t('mon.wake_cause_ai', 'AI file indexing')
                            : String(ev.cause || t('mon.wake_cause_unknown', 'Unknown / OS flush'));
                    const whenMs = num(ev.ts, 0) * 1000;
                    const whenText = whenMs > 0 ? formatTime(whenMs) : '—';
                    return html`<tr>
                      <td class="is-mono is-muted">${whenText}</td>
                      <td>
                        ${
                          canDrives && devName
                            ? html`<button
                                type="button"
                                class="mon-row-link is-mono is-strong"
                                data-mon-drive="${devName}"
                                title="${t('mon.open_drive_tip', 'Open Drive Health for {name}', { name: ev.name || devName })}"
                              >
                                ${ev.name || devName}
                              </button>`
                            : html`<span class="is-mono is-strong">${ev.name || devName || '—'}</span>`
                        }
                        ${meta ? html`<span class="mon-wake-meta">${meta}</span>` : ''}
                      </td>
                      <td>
                        <span class="mon-pill is-${causeKind === 'unknown' ? 'muted' : 'accent'}">${causeText}</span>
                      </td>
                    </tr>`;
                  })}
                </tbody>
              </table>
            </div>`
          : html`<p class="mon-muted">${t('mon.wake_log_empty', 'No drive wakeups recorded yet — sleeping drives have stayed asleep.')}</p>`
      }
    </div>
  </details>`;
}

function collectInterfacesList() {
  const s = getStats();
  const byName = new Map();
  const netList = Array.isArray(_network?.interfaces) ? _network.interfaces : [];
  for (const item of netList) {
    if (item && item.name) byName.set(item.name, { ...item });
  }
  const liveMap = s.net?.interfaces && typeof s.net.interfaces === 'object' ? s.net.interfaces : {};
  for (const [name, info] of Object.entries(liveMap)) {
    if (info && typeof info === 'object') {
      byName.set(name, { ...(byName.get(name) || {}), ...info, name });
    }
  }
  return [...byName.values()].sort((a, b) => String(a.name).localeCompare(String(b.name)));
}

/** A port's link speed as people read it: "2.5 Gbit/s", "100 Mbit/s" ('' when unknown). */
function linkSpeedWords(mbps) {
  const m = num(mbps, 0);
  if (m >= 1000) return t('mon.link_gbit', '{n} Gbit/s', { n: formatFixed(m / 1000, m % 1000 ? 1 : 0) });
  if (m > 0) return t('mon.link_mbit', '{n} Mbit/s', { n: formatNumber(Math.round(m)) });
  return '';
}

/** The time an SMB session began ("since 08:40"), or '' when the server did not say. */
function sinceWords(when) {
  const ms = Date.parse(String(when || ''));
  return Number.isFinite(ms) ? t('mon.since_time', 'since {time}', { time: formatTime(ms) }) : '';
}

function renderNetworkPanels() {
  const ifaces = collectInterfacesList();
  return html`
    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.net_ifaces_heading', 'Network connections')}</h2>
      </div>
      ${
        ifaces.length
          ? html`<div
              class="kb-datatable-wrap"
              role="region"
              tabindex="0"
              aria-label="${t('mon.table_ifaces_label', 'Network connections')}"
            >
              <table class="kb-datatable">
                <thead>
                  <tr>
                    <th>${t('mon.col_iface', 'Network port')}</th>
                    <th>${t('mon.col_link', 'Link')}</th>
                    <th class="is-end">${t('mon.col_rx_rate', 'Download')}</th>
                    <th class="is-end">${t('mon.col_tx_rate', 'Upload')}</th>
                    <th class="is-end">${t('mon.col_total_io', 'Since start')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${ifaces.map((ifc) => {
                    const oper = String(ifc.operstate || '').toLowerCase();
                    // a virtual or tunnel port often says "unknown": with traffic on it, it is up, not unplugged
                    const isUp =
                      oper === 'up' ||
                      ((!oper || oper === 'unknown') && (num(ifc.rx_bytes, 0) > 0 || num(ifc.tx_bytes, 0) > 0));
                    const speed = linkSpeedWords(ifc.link_speed_mbps);
                    const kindLabel = ifc.is_bond
                      ? t('mon.iface_bond', 'Bond')
                      : ifc.is_bridge
                        ? t('mon.iface_bridge', 'Bridge')
                        : ifc.is_physical
                          ? t('mon.iface_physical', 'Cable')
                          : '';
                    const quiet = !isUp && !num(ifc.rx_bytes, 0) && !num(ifc.tx_bytes, 0);
                    return html`<tr>
                      <td>
                        <div class="mon-app-cell">
                          <span class="is-mono is-strong">${ifc.name}</span>
                          ${kindLabel ? html`<span class="mon-pill">${kindLabel}</span>` : ''}
                        </div>
                      </td>
                      <td>
                        ${statusPill(
                          isUp ? 'ok' : 'asleep',
                          isUp
                            ? speed
                              ? t('mon.link_up_speed', 'Up · {speed}', { speed })
                              : t('mon.link_up', 'Up')
                            : t('mon.link_down', 'Not plugged in')
                        )}
                      </td>
                      <td class="is-end is-mono">${quiet ? '—' : ifc.rx || fmtRate(ifc.rx_rate)}</td>
                      <td class="is-end is-mono">${quiet ? '—' : ifc.tx || fmtRate(ifc.tx_rate)}</td>
                      <td class="is-end is-mono">
                        ${quiet ? '—' : `↓ ${fmtBytes(ifc.rx_bytes || 0)} · ↑ ${fmtBytes(ifc.tx_bytes || 0)}`}
                      </td>
                    </tr>`;
                  })}
                </tbody>
              </table>
            </div>`
          : html`<p class="mon-muted">${t('mon.no_ifaces', 'No active network interfaces reported yet.')}</p>`
      }
    </section>
  `;
}

/** The kernel's socket counts, folded away under "For experts" (MonitorConnections board). */
function renderSocketsFold() {
  const sockets = _network?.sockets || null;
  const states = sockets?.states || {};
  const closeWait = num(states.close_wait, 0);
  const timeWait = num(states.time_wait, 0);
  const sockAttention = sockets?.status === 'attention' || closeWait >= 100 || timeWait >= 2000;
  return html`<section class="mon-panel mon-fold-card">
    <details class="mon-sock-fold"${_socketsOpen ? raw(' open') : raw('')}>
      <summary>
        <span class="mon-sock-title">${t('mon.sockets_heading', 'For experts: network sockets')}</span>
        ${
          sockets?.available
            ? html`${statusPill(
                sockAttention ? 'warn' : 'ok',
                sockAttention ? t('mon.sockets_attention', 'High wait') : t('mon.sockets_healthy', 'Healthy')
              )}
                <span class="mon-muted mon-mono">${t('mon.sock_open', '{n} open', { n: formatNumber(num(sockets.sockets_used, 0)) })}</span>`
            : ''
        }
      </summary>
      ${
        sockets?.available
          ? html`<div class="mon-sock-body">
              <div class="mon-arc-grid">
                <div class="mon-mini-stat">
                  <span class="mon-hint">${t('mon.sock_established', 'Established')}</span>
                  <strong>${formatNumber(num(states.established, 0))}</strong>
                </div>
                <div class="mon-mini-stat">
                  <span class="mon-hint">${t('mon.sock_listen', 'Listening')}</span>
                  <strong>${formatNumber(num(states.listen, 0))}</strong>
                </div>
                <div class="mon-mini-stat ${timeWait >= 2000 ? 'is-warn' : ''}">
                  <span class="mon-hint">${t('mon.sock_time_wait', 'TIME_WAIT')}</span>
                  <strong>${formatNumber(timeWait)}</strong>
                </div>
                <div class="mon-mini-stat ${closeWait >= 100 ? 'is-warn' : ''}">
                  <span class="mon-hint">${t('mon.sock_close_wait', 'CLOSE_WAIT')}</span>
                  <strong>${formatNumber(closeWait)}</strong>
                </div>
                <div class="mon-mini-stat">
                  <span class="mon-hint">${t('mon.sock_udp', 'UDP')}</span>
                  <strong>${formatNumber(num(sockets.udp_total, 0))}</strong>
                </div>
              </div>
              ${sockets.hint ? html`<p class="mon-hint mon-sock-hint">${sockets.hint}</p>` : ''}
            </div>`
          : html`<p class="mon-muted">${t('mon.no_sockets', 'Kernel socket statistics are unavailable on this host.')}</p>`
      }
    </details>
  </section>`;
}

function renderConnections() {
  const caps = getCaps();
  const smbSessions = Array.isArray(_smb?.sessions) ? _smb.sessions : [];
  const nfsClients = Array.isArray(_nfs?.clients) ? _nfs.clients : [];
  const nfsV3 = Array.isArray(_nfs?.v3_mounts) ? _nfs.v3_mounts : [];
  const count = (n) => (n ? html`<span class="mon-count">${formatNumber(n)}</span>` : '');
  const loading = _loadingConns && !_smb && !_nfs;

  const sharePanels = caps.can_view_connections
    ? html`
        <section class="mon-panel">
          <div class="mon-panel-head">
            <h2>${t('mon.smb_heading', 'Shared folders open on computers (SMB)')}</h2>
            ${
              _smb && !_smb.supported
                ? html`<span class="mon-pill">${t('mon.host_managed', 'Managed by host OS')}</span>`
                : count(smbSessions.length)
            }
          </div>
          ${
            loading
              ? html`<p class="mon-muted">${t('mon.loading', 'Loading…')}</p>`
              : _smb && !_smb.supported
                ? html`<p class="mon-muted">
                    ${t('mon.smb_observer_note', 'In Companion mode, SMB sessions are managed by the host NAS OS.')}
                  </p>`
                : smbSessions.length
                  ? html`<ul class="mon-conn-list" aria-label="${t('mon.table_smb_label', 'SMB sessions')}">
                      ${smbSessions.map((sess) => {
                        const who = sess.username || sess.user || '—';
                        const shares = Array.isArray(sess.shares) ? sess.shares.join(', ') : sess.share || '';
                        const where = sess.client_ip || sess.remote_machine || sess.hostname || sess.ip || '—';
                        const since = sinceWords(sess.connected_at);
                        return html`<li class="mon-conn-row">
                          <span class="mon-conn-main">
                            <strong class="mon-conn-name">${shares ? `${who} · ${shares}` : who}</strong>
                            <span class="mon-muted mon-mono">${[where, since || sess.protocol_version || sess.protocol || ''].filter(Boolean).join(' · ')}</span>
                          </span>
                          ${
                            caps.can_disconnect_smb
                              ? raw(
                                  uiButton({
                                    label: t('mon.disconnect', 'Disconnect'),
                                    small: true,
                                    extra: {
                                      'data-mon-disconnect': sess.pid,
                                      disabled: _busy,
                                      title: t('mon.disconnect_title', 'Disconnect this SMB client session'),
                                    },
                                  })
                                )
                              : ''
                          }
                        </li>`;
                      })}
                    </ul>`
                  : html`<p class="mon-muted">${t('mon.no_smb', 'No active SMB clients right now.')}</p>`
          }
        </section>

        <section class="mon-panel">
          <div class="mon-panel-head">
            <h2>${t('mon.nfs_heading', 'NFS clients')}</h2>
            ${
              _nfs && !_nfs.supported
                ? html`<span class="mon-pill">${t('mon.host_managed', 'Managed by host OS')}</span>`
                : count(nfsClients.length + nfsV3.length)
            }
          </div>
          ${
            loading
              ? html`<p class="mon-muted">${t('mon.loading', 'Loading…')}</p>`
              : _nfs && !_nfs.supported
                ? html`<p class="mon-muted">
                    ${t('mon.nfs_observer_note', 'NFS exports and mounts are managed by the host OS.')}
                  </p>`
                : nfsClients.length || nfsV3.length
                  ? html`<ul class="mon-conn-list" aria-label="${t('mon.table_nfs_label', 'NFS clients')}">
                      ${nfsClients.map(
                        (c) => html`<li class="mon-conn-row">
                          <span class="mon-muted mon-mono">${[c.address || c.client || c.id || '—', c.protocol || t('mon.nfsv4', 'NFSv4'), c.status || c.name || ''].filter(Boolean).join(' · ')}</span>
                        </li>`
                      )}
                      ${nfsV3.map(
                        (m) => html`<li class="mon-conn-row">
                          <span class="mon-muted mon-mono">${[m.host || m.client || '—', t('mon.nfsv3', 'NFSv3'), m.path || m.export || ''].filter(Boolean).join(' · ')}</span>
                        </li>`
                      )}
                    </ul>`
                  : html`<p class="mon-muted">${t('mon.no_nfs', 'No active NFS clients right now.')}</p>`
          }
        </section>
      `
    : html`<section class="mon-panel">
        <div class="mon-panel-head">
          <h2>${t('mon.conns_restricted_title', 'Computers using shared folders')}</h2>
        </div>
        <p class="mon-muted">
          ${t(
            'mon.conns_restricted_body',
            'Active SMB and NFS client sessions are visible to administrators and storage managers.'
          )}
        </p>
      </section>`;

  return html`<div class="mon-stack" data-mon-panel-tab="connections">
    <div id="mon-conn-net-host">${renderNetworkPanels()}</div>
    ${sharePanels}
    ${renderSocketsFold()}
  </div>`;
}

function patchConnectionsLive(panel) {
  const tabRoot = panel.querySelector('[data-mon-panel-tab="connections"]');
  const netHost = tabRoot?.querySelector('#mon-conn-net-host');
  if (!netHost) {
    renderPanel();
    return;
  }
  const nextHtml = String(renderNetworkPanels());
  if (netHost.innerHTML !== nextHtml) {
    const snap = capturePanelFocus(netHost);
    netHost.innerHTML = nextHtml;
    restorePanelFocus(netHost, snap);
  }
}

function patchLivePanel() {
  const panel = document.getElementById('mon-panel-root');
  if (!panel || _errorMsg) return;
  if (_tab === 'overview') patchOverviewLive(panel);
  else if (_tab === 'processes') patchProcessesPanel({ includeProcs: false, includeApps: true });
  else if (_tab === 'connections') patchConnectionsLive(panel);
}

function renderTabs() {
  const bar = document.getElementById('mon-tabs-bar');
  if (!bar) return;
  const tabs = [
    ['overview', t('mon.tab_overview', 'Overview')],
    ['history', t('mon.tab_history', 'History')],
    ['processes', t('mon.tab_processes', 'Processes & Apps')],
    ['storage', t('mon.tab_storage', 'Storage & I/O')],
    ['connections', t('mon.tab_connections', 'Connections')],
  ];
  bar.innerHTML = html`${tabs.map(
    ([id, label]) => html`<button
      type="button"
      class="mon-tab ${_tab === id ? 'active' : ''}"
      role="tab"
      id="mon-tab-${id}"
      data-mon-tab="${id}"
      aria-controls="mon-panel-root"
      aria-selected="${_tab === id ? 'true' : 'false'}"
      tabindex="${_tab === id ? '0' : '-1'}"
    >
      ${label}
    </button>`
  )}`;
}

function cssEscape(value) {
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') return CSS.escape(value);
  return String(value).replace(/["\\]/g, '\\$&');
}

function capturePanelFocus(panel) {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !panel.contains(active)) return null;
  if (active.id) {
    const sel = active instanceof HTMLInputElement ? [active.selectionStart, active.selectionEnd] : null;
    return { selector: `#${cssEscape(active.id)}`, sel };
  }
  if (active.matches('details.mon-experts > summary')) {
    return { selector: 'details.mon-experts > summary', sel: null };
  }
  if (active.matches('details.mon-cores-details > summary')) {
    return { selector: 'details.mon-cores-details > summary', sel: null };
  }
  if (active.matches('details.mon-proc-details > summary')) {
    const pid = active.parentElement?.getAttribute('data-pid');
    if (pid) return { selector: `details.mon-proc-details[data-pid="${cssEscape(pid)}"] > summary`, sel: null };
  }
  for (const attr of [
    'data-mon-action',
    'data-mon-open',
    'data-mon-tab',
    'data-mon-range',
    'data-mon-sort',
    'data-mon-app-sort',
    'data-mon-disconnect',
    'data-mon-chart',
  ]) {
    const val = active.getAttribute(attr);
    if (val != null) return { selector: `[${attr}="${cssEscape(val)}"]`, sel: null };
  }
  if (active.matches('.kb-datatable-wrap')) {
    const label = active.getAttribute('aria-label');
    if (label) return { selector: `.kb-datatable-wrap[aria-label="${cssEscape(label)}"]`, sel: null };
  }
  return null;
}

function restorePanelFocus(panel, snap) {
  if (!snap) return;
  const target = panel.querySelector(snap.selector);
  if (!(target instanceof HTMLElement)) return;
  target.focus({ preventScroll: true });
  if (snap.sel && target instanceof HTMLInputElement) {
    const [start, end] = snap.sel;
    if (start != null && end != null) target.setSelectionRange(start, end);
  }
}

function renderPanel() {
  const panel = document.getElementById('mon-panel-root');
  if (!panel) return;
  const prevScroll = panel.scrollTop;
  const existingDetails = panel.querySelector('details.mon-experts');
  if (existingDetails instanceof HTMLDetailsElement) {
    _expertsOpen = existingDetails.open;
  }
  const existingSockets = panel.querySelector('details.mon-sock-fold');
  if (existingSockets instanceof HTMLDetailsElement) {
    _socketsOpen = existingSockets.open;
  }
  const existingCores = panel.querySelector('details.mon-cores-details');
  if (existingCores instanceof HTMLDetailsElement) {
    _coresOpen = existingCores.open;
  }
  const existingProcs = panel.querySelectorAll('details.mon-proc-details[data-pid]');
  if (existingProcs.length) {
    for (const det of existingProcs) {
      if (det instanceof HTMLDetailsElement) {
        const pid = det.getAttribute('data-pid');
        if (pid) {
          if (det.open) _openProcPids.add(pid);
          else _openProcPids.delete(pid);
        }
      }
    }
  }
  const focusSnap = capturePanelFocus(panel);
  panel.setAttribute('aria-labelledby', `mon-tab-${_tab}`);

  let content;
  if (_errorMsg) {
    content = html`<div class="mon-error" role="alert">
      <span>${_errorMsg}</span>
      ${raw(uiButton({ label: t('mon.retry', 'Retry'), extra: { 'data-mon-action': 'retry' } }))}
    </div>`;
  } else if (_loadingSummary && !_summary && !_liveStats) {
    content = html`<div class="mon-chart-empty">${t('mon.loading', 'Loading…')}</div>`;
  } else if (_tab === 'overview') {
    content = renderOverview();
  } else if (_tab === 'history') {
    content = renderHistory();
  } else if (_tab === 'processes') {
    content = renderProcesses();
  } else if (_tab === 'storage') {
    content = renderStorage();
  } else {
    content = renderConnections();
  }

  _chartRects = new WeakMap();
  panel.innerHTML = content;
  panel.scrollTop = prevScroll;
  restorePanelFocus(panel, focusSnap);
}

function renderBody() {
  renderMetaLine();
  renderTopActions();
  renderTabs();
  renderPanel();
}

async function loadSummary({ sampleIo = false, keepCachedOnError = false } = {}) {
  const seq = ++_summarySeq;
  const prevSummary = _summary;
  const hadSummary = Boolean(_summary);
  _loadingSummary = !hadSummary;
  _errorMsg = '';
  let changed = true;
  try {
    const res = await api.get(`/api/monitor/summary?sample_io=${sampleIo ? 'true' : 'false'}`);
    if (!isOpen() || seq !== _summarySeq) return;
    writeSwr('monitor:summary', res);
    changed = !hadSummary || !isSwrSame(prevSummary, res);
    _summary = res;
    if (res?.stats) {
      _liveStats = res.stats;
      pushSample(res.stats);
    }
  } catch (err) {
    if (!isOpen() || seq !== _summarySeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 403) invalidateSwrPrefix('monitor:');
    if (status === 401 || status === 403) {
      _summary = null;
      _liveStats = null;
    } else if (keepCachedOnError && hadSummary) {
      changed = false;
      return;
    }
    _errorMsg = err?.message || t('mon.err_load', 'Could not load Monitor telemetry.');
  } finally {
    if (seq === _summarySeq) {
      const wasLoading = _loadingSummary;
      _loadingSummary = false;
      if (isOpen()) {
        if (changed || wasLoading) renderBody();
        else renderMetaLine();
      }
    }
  }
}

async function loadHistory(range = _range) {
  const seq = ++_histSeq;
  const prevHistory = _history;
  const hadHistory = prevHistory.length > 0;
  _loadingHistory = !hadHistory;
  if (!hadHistory && isOpen()) renderBody();
  if (!_levelsTried) {
    // the level lines come when the alert levels are read, without holding the charts back
    void loadAlertLevels().then(() => {
      if (
        isOpen() &&
        _tab === 'history' &&
        chartMarks('cpu-mem').length +
          chartMarks('cpu-temp').length +
          chartMarks('drive-temps').length +
          chartMarks('fans').length
      )
        renderPanel();
    });
  }
  let changed = true;
  try {
    const data = await api.get(`/api/history?range=${encodeURIComponent(range)}`);
    if (!isOpen() || seq !== _histSeq) return;
    const nextHistory = Array.isArray(data) ? data : [];
    writeSwr(`monitor:tab:history:${range}`, nextHistory);
    changed = !hadHistory || !isSwrSame(prevHistory, nextHistory);
    _history = nextHistory;
  } catch (err) {
    if (!isOpen() || seq !== _histSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 403) invalidateSwrPrefix('monitor:');
    if (status === 401 || status === 403) {
      _history = [];
      _errorMsg = err?.message || t('mon.err_history', 'Could not load history.');
      changed = true;
    } else {
      changed = false;
      if (!hadHistory) showToast(err?.message || t('mon.err_history', 'Could not load history.'), 'error');
    }
  } finally {
    if (seq === _histSeq) {
      const wasLoading = _loadingHistory;
      _loadingHistory = false;
      if (isOpen() && (changed || wasLoading)) renderBody();
    }
  }
}

async function loadProcesses({ silent = false } = {}) {
  const seq = ++_procSeq;
  const prevProcs = _processes;
  const hadProcs = Boolean(prevProcs);
  _loadingProcs = !hadProcs;
  if (!silent && !hadProcs && isOpen()) renderBody();
  let changed = true;
  try {
    const data = await api.get(`/api/system/machine/processes?sort_by=${encodeURIComponent(_procSort)}&limit=40`);
    if (!isOpen() || seq !== _procSeq) return;
    writeSwr('monitor:tab:processes', data);
    changed = !hadProcs || !isSwrSame(prevProcs, data);
    _processes = data;
  } catch (err) {
    if (!isOpen() || seq !== _procSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 403) invalidateSwrPrefix('monitor:');
    if (status === 401 || status === 403) {
      _processes = null;
      _errorMsg = err?.message || t('mon.err_procs', 'Could not load processes.');
      changed = true;
    } else {
      changed = false;
      if (!silent && !hadProcs) showToast(err?.message || t('mon.err_procs', 'Could not load processes.'), 'error');
    }
  } finally {
    if (seq === _procSeq) {
      const wasLoading = _loadingProcs;
      _loadingProcs = false;
      if (isOpen() && _tab === 'processes' && (changed || wasLoading)) {
        if (silent) patchProcessesPanel({ includeProcs: true, includeApps: false });
        else renderPanel();
      }
    }
  }
}

async function loadDriveWakes() {
  const seq = ++_wakeSeq;
  _loadingWakes = true;
  try {
    const data = await api.get('/api/monitor/drive-wakes?limit=50');
    if (!isOpen() || seq !== _wakeSeq) return;
    _driveWakes = data || null;
  } catch {
    if (!isOpen() || seq !== _wakeSeq) return;
  } finally {
    if (seq === _wakeSeq) {
      _loadingWakes = false;
      if (isOpen() && _tab === 'storage') renderBody();
    }
  }
}

async function loadStorageIo() {
  void loadDriveWakes();
  const seq = ++_ioSeq;
  _loadingIo = true;
  if (isOpen()) renderBody();
  try {
    const data = await api.get('/api/monitor/storage-io');
    if (!isOpen() || seq !== _ioSeq) return;
    _summary = {
      ...(_summary || {}),
      disks_io: data?.disks_io || _summary?.disks_io,
      zfs_arc: data?.zfs_arc || _summary?.zfs_arc,
    };
  } catch (err) {
    if (!isOpen() || seq !== _ioSeq) return;
    showToast(err?.message || t('mon.err_io', 'Could not sample disk I/O.'), 'error');
  } finally {
    if (seq === _ioSeq) {
      _loadingIo = false;
      if (isOpen()) renderBody();
    }
  }
}

async function loadConnections() {
  const seq = ++_connSeq;
  const prevSnap = { network: _network, smb: _smb, nfs: _nfs };
  const hadConns = Boolean(_network || _smb || _nfs);
  _loadingConns = !hadConns;
  if (!hadConns && isOpen()) renderBody();
  let changed = true;
  try {
    const canShare = getCaps().can_view_connections;
    const reqs = [api.get('/api/monitor/network')];
    if (canShare) {
      reqs.push(api.get('/api/samba/sessions'), api.get('/api/storage/nfs/sessions'));
    }
    const results = await Promise.allSettled(reqs);
    if (!isOpen() || seq !== _connSeq) return;
    const authFail = results.find((r) => r.status === 'rejected' && [401, 403].includes(Number(r.reason?.status || 0)));
    if (authFail && authFail.status === 'rejected') {
      if (Number(authFail.reason?.status || 0) === 403) invalidateSwrPrefix('monitor:');
      _network = null;
      _smb = null;
      _nfs = null;
      _errorMsg = authFail.reason?.message || t('mon.err_load', 'Could not load Monitor telemetry.');
      changed = true;
      return;
    }
    const netRes = results[0];
    if (netRes?.status === 'fulfilled' && netRes.value && typeof netRes.value === 'object') {
      _network = netRes.value;
    }
    if (canShare) {
      const smbRes = results[1];
      const nfsRes = results[2];
      _smb = smbRes?.status === 'fulfilled' ? smbRes.value : { supported: false, sessions: [] };
      _nfs = nfsRes?.status === 'fulfilled' ? nfsRes.value : { supported: false, clients: [], v3_mounts: [] };
    }
    const nextSnap = { network: _network, smb: _smb, nfs: _nfs };
    writeSwr('monitor:tab:connections', nextSnap);
    changed = !hadConns || !isSwrSame(prevSnap, nextSnap);
  } finally {
    if (seq === _connSeq) {
      const wasLoading = _loadingConns;
      _loadingConns = false;
      if (isOpen() && (changed || wasLoading)) renderBody();
    }
  }
}

async function refreshActiveTab() {
  if (_tab === 'connections') {
    if (!_summary) {
      await loadSummary({ sampleIo: false });
      await loadConnections();
      return;
    }
    const prevCanShare = Boolean(getCaps().can_view_connections);
    await Promise.all([loadSummary({ sampleIo: false }), loadConnections()]);
    if (!prevCanShare && getCaps().can_view_connections && isOpen() && _tab === 'connections') {
      await loadConnections();
    }
    return;
  }
  const tasks = [loadSummary({ sampleIo: _tab === 'storage' })];
  if (_tab === 'history') tasks.push(loadHistory(_range));
  else if (_tab === 'processes') tasks.push(loadProcesses());
  await Promise.all(tasks);
}

async function switchTab(nextTab) {
  if (!VALID_TABS.has(nextTab)) return;
  _tab = /** @type {any} */ (nextTab);
  closeAlertLevels();
  syncProcTimer();
  renderBody();
  if (_tab === 'history') await loadHistory(_range);
  else if (_tab === 'processes') await loadProcesses();
  else if (_tab === 'storage') await loadStorageIo();
  else if (_tab === 'connections') await loadConnections();
}

async function switchMonitorFanMode(mode) {
  _fanModeBusy = true;
  if (_tab === 'overview') renderPanel();
  try {
    const saved = await api.post('/api/fans', { profile: mode });
    const nextProf = String(saved?.profile || mode).toLowerCase();
    if (state.latestStats && typeof state.latestStats === 'object') {
      state.latestStats.fan_control = { ...(state.latestStats.fan_control || {}), profile: nextProf };
    }
    const modeLabels = {
      quiet: t('mon.fan_quiet', 'Quiet'),
      balanced: t('mon.fan_balanced', 'Balanced'),
      performance: t('mon.fan_performance', 'Performance'),
    };
    showToast(t('mon.fan_mode_saved', 'Fan mode set to {mode}', { mode: modeLabels[nextProf] || nextProf }), 'success');
  } catch (err) {
    showToast(
      t('mon.fan_mode_failed', 'Could not change fan mode: {error}', {
        error: err?.detail || err?.message || String(err),
      }),
      'error'
    );
  } finally {
    _fanModeBusy = false;
    if (isOpen() && _tab === 'overview') renderPanel();
  }
}

function togglePause() {
  _paused = !_paused;
  syncProcTimer();
  if (!_paused && _pendingStats) {
    _liveStats = { ...(_liveStats || {}), ..._pendingStats };
    _pendingStats = null;
    pushSample(_liveStats);
  }
  renderBody();
}

function disconnectSmb(pid) {
  if (_busy) return;
  showDangerConfirm(
    t('mon.disconnect_confirm_title', 'Disconnect SMB session?'),
    t(
      'mon.disconnect_confirm_body',
      'This immediately closes the client connection (PID {pid}). Any active file transfers on that client will stop.',
      { pid }
    ),
    () => {
      void performDisconnectSmb(pid);
    },
    undefined,
    { confirmText: t('mon.disconnect', 'Disconnect') }
  );
}

async function performDisconnectSmb(pid) {
  if (_busy || !isOpen()) return;
  _busy = true;
  renderBody();
  try {
    await api.post(`/api/samba/sessions/${encodeURIComponent(String(pid))}/disconnect`, {});
    showToast(t('mon.disconnected_toast', 'SMB session disconnected.'), 'success');
    await loadConnections();
  } catch (err) {
    showToast(err?.message || t('mon.disconnect_failed', 'Could not disconnect SMB session.'), 'error');
  } finally {
    _busy = false;
    if (isOpen()) renderBody();
  }
}

function bindEvents(win) {
  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const tabBtn = target.closest('[data-mon-tab]');
    if (tabBtn) {
      const next = tabBtn.getAttribute('data-mon-tab') || 'overview';
      void switchTab(next);
      return;
    }
    const rangeBtn = target.closest('[data-mon-range]');
    if (rangeBtn) {
      const r = rangeBtn.getAttribute('data-mon-range') || '24h';
      if (VALID_RANGES.has(r)) {
        _range = /** @type {any} */ (r);
        void loadHistory(_range);
      }
      return;
    }
    const sortBtn = target.closest('[data-mon-sort]');
    if (sortBtn) {
      const s = sortBtn.getAttribute('data-mon-sort');
      if (s === 'memory' || s === 'cpu') {
        _procSort = s;
        void loadProcesses();
      }
      return;
    }
    const appSortBtn = target.closest('[data-mon-app-sort]');
    if (appSortBtn) {
      const s = appSortBtn.getAttribute('data-mon-app-sort') || 'cpu';
      if (VALID_APP_SORTS.has(s)) {
        _appSort = /** @type {any} */ (s);
        renderPanel();
      }
      return;
    }
    const appJumpBtn = target.closest('[data-mon-open-app]');
    if (appJumpBtn) {
      e.stopPropagation();
      e.preventDefault();
      const appName = appJumpBtn.getAttribute('data-mon-open-app') || '';
      if (appName) {
        const w = /** @type {any} */ (window);
        if (typeof w.openContainersManager === 'function') {
          w.openContainersManager({ view: 'installed', search: appName });
        } else {
          KibotoEventBus.emit('app:open', { id: 'containers', search: appName });
        }
      }
      return;
    }
    const driveBtn = target.closest('[data-mon-drive]');
    if (driveBtn) {
      const dev = driveBtn.getAttribute('data-mon-drive') || '';
      if (dev && canOpen('drives', currentUser())) {
        KibotoEventBus.emit('modal:smart:open', dev);
      }
      return;
    }
    const fanModeBtn = target.closest('[data-mon-fan-mode]');
    if (fanModeBtn) {
      const mode = fanModeBtn.getAttribute('data-mon-fan-mode') || '';
      if (mode && !_fanModeBusy) void switchMonitorFanMode(mode);
      return;
    }
    const openBtn = target.closest('[data-mon-open]');
    if (openBtn) {
      const appId = openBtn.getAttribute('data-mon-open');
      if (appId === 'fans') {
        const w = /** @type {any} */ (window);
        if (typeof w.openDrawer === 'function') w.openDrawer('tab-fans');
        else if (typeof w.openManagementSection === 'function') w.openManagementSection('mgmt-pane-hardware-fans');
        else KibotoEventBus.emit('app:open', { id: 'fans' });
      } else if (appId) {
        KibotoEventBus.emit('app:open', { id: appId });
      }
      return;
    }
    const discBtn = target.closest('[data-mon-disconnect]');
    if (discBtn) {
      const pid = discBtn.getAttribute('data-mon-disconnect');
      if (pid) disconnectSmb(pid);
      return;
    }
    const actBtn = target.closest('[data-mon-action]');
    if (actBtn) {
      const action = actBtn.getAttribute('data-mon-action');
      if (action === 'retry') void loadSummary({ sampleIo: _tab === 'storage' });
      else if (action === 'refresh-all') void refreshActiveTab();
      else if (action === 'refresh-io') void loadStorageIo();
      else if (action === 'toggle-pause') togglePause();
      else if (action === 'export-snapshot') exportSnapshot();
      else if (action === 'alert-levels') void openAlertLevels();
      else if (action === 'toggle-apps-running') {
        _appsRunningOnly = !_appsRunningOnly;
        renderPanel();
      }
    }
  });

  win.addEventListener('input', (e) => {
    const target = /** @type {HTMLInputElement} */ (e.target);
    if (target.id === 'mon-proc-search') {
      _procFilter = target.value;
      if (_procSearchTimer !== null) clearTimeout(_procSearchTimer);
      _procSearchTimer = setTimeout(() => {
        _procSearchTimer = null;
        if (isOpen() && _tab === 'processes') {
          patchProcessesPanel({ includeProcs: true, includeApps: true });
        }
      }, 130);
    }
  });

  win.addEventListener(
    'toggle',
    (e) => {
      const target = e.target;
      if (!(target instanceof HTMLDetailsElement)) return;
      if (target.classList.contains('mon-experts')) {
        _expertsOpen = target.open;
      } else if (target.classList.contains('mon-sock-fold')) {
        _socketsOpen = target.open;
      } else if (target.classList.contains('mon-cores-details')) {
        _coresOpen = target.open;
      } else if (target.classList.contains('mon-proc-details')) {
        const pid = target.getAttribute('data-pid');
        if (pid) {
          if (target.open) _openProcPids.add(pid);
          else _openProcPids.delete(pid);
        }
      }
    },
    true
  );

  const flushChartScrub = () => {
    _scrubRaf = 0;
    const wrap = _scrubWrap;
    if (!wrap || !wrap.isConnected) return;
    const id = wrap.getAttribute('data-mon-chart');
    const meta = id ? _chartRegistry.get(id) : null;
    const rect = _chartRects.get(wrap);
    if (!meta || !rect || !rect.width) return;
    const svgX = ((_scrubClientX - rect.left) / rect.width) * 560;
    const ratio = Math.max(0, Math.min(1, (svgX - meta.padL) / Math.max(1, meta.plotW)));
    const idx = Math.round(ratio * Math.max(0, meta.maxLen - 1));
    updateChartScrub(wrap, idx);
  };

  win.addEventListener(
    'pointerenter',
    (e) => {
      const target = e.target;
      if (target instanceof HTMLElement && target.matches('.mon-chart-wrap[data-mon-chart]')) {
        const svg = target.querySelector('.mon-chart-svg');
        if (svg) _chartRects.set(target, svg.getBoundingClientRect());
      }
    },
    true
  );

  win.addEventListener('pointerdown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target instanceof Element ? e.target : null);
    const wrap = target?.closest('.mon-chart-wrap[data-mon-chart]');
    if (!wrap) return;
    const svg = wrap.querySelector('.mon-chart-svg');
    if (svg) _chartRects.set(wrap, svg.getBoundingClientRect());
    _scrubWrap = wrap;
    _scrubClientX = e.clientX;
    if (!_scrubRaf) {
      _scrubRaf = requestAnimationFrame(flushChartScrub);
    }
  });

  win.addEventListener('pointermove', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target instanceof Element ? e.target : null);
    const wrap = target?.closest('.mon-chart-wrap[data-mon-chart]');
    if (!wrap) return;
    if (!_chartRects.has(wrap)) {
      const svg = wrap.querySelector('.mon-chart-svg');
      if (svg) _chartRects.set(wrap, svg.getBoundingClientRect());
    }
    _scrubWrap = wrap;
    _scrubClientX = e.clientX;
    if (!_scrubRaf) {
      _scrubRaf = requestAnimationFrame(flushChartScrub);
    }
  });

  win.addEventListener(
    'pointerleave',
    (e) => {
      const target = e.target;
      if (target instanceof HTMLElement && target.matches('.mon-chart-wrap[data-mon-chart]')) {
        if (_scrubWrap === target) {
          if (_scrubRaf) {
            cancelAnimationFrame(_scrubRaf);
            _scrubRaf = 0;
          }
          _scrubWrap = null;
        }
        _chartRects.delete(target);
        updateChartScrub(target, null);
      }
    },
    true
  );

  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.matches('.mon-chart-wrap[data-mon-chart]')) {
      const id = target.getAttribute('data-mon-chart');
      const meta = id ? _chartRegistry.get(id) : null;
      if (!meta || !id) return;
      const cur = _chartScrubIdx.has(id) ? /** @type {number} */ (_chartScrubIdx.get(id)) : meta.maxLen - 1;
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        updateChartScrub(target, Math.max(0, cur - 1));
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        updateChartScrub(target, Math.min(meta.maxLen - 1, cur + 1));
      } else if (e.key === 'Home') {
        e.preventDefault();
        updateChartScrub(target, 0);
      } else if (e.key === 'End') {
        e.preventDefault();
        updateChartScrub(target, meta.maxLen - 1);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        updateChartScrub(target, null);
      }
      return;
    }
    if (!target.matches('[data-mon-tab]')) return;
    const order = ['overview', 'history', 'processes', 'storage', 'connections'];
    const idx = order.indexOf(target.getAttribute('data-mon-tab') || 'overview');
    if (idx < 0) return;
    let nextIdx;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % order.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + order.length) % order.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = order.length - 1;
    else return;
    e.preventDefault();
    const nextTab = order[nextIdx];
    void switchTab(nextTab);
    document.getElementById(`mon-tab-${nextTab}`)?.focus();
  });
}

function buildWindow() {
  const existing = document.getElementById(WIN_ID);
  if (existing) return existing;

  const win = document.createElement('div');
  win.id = WIN_ID;
  win.className = 'os-window monitor-window';
  win.setAttribute('role', 'dialog');
  win.setAttribute('aria-labelledby', 'mon-win-title');
  win.setAttribute('data-phone-head', '1');
  win.innerHTML = html`
    <div class="os-window-header" id="monitor-window-header">
      <div class="os-window-title">
        <svg class="ic mon-ic" viewBox="0 0 24 24" aria-hidden="true">${raw(`<use href="${ICON}"></use>`)}</svg>
        <span id="mon-win-title" data-i18n="mon.title">${appTitle()}</span>
      </div>
      <div class="os-window-controls">
        <button
          type="button"
          class="win-btn min-btn"
          id="mon-win-min"
          aria-label="${t('window.minimize', 'Minimize')}"
          title="${t('window.minimize', 'Minimize')}"
        ></button>
        <button
          type="button"
          class="win-btn max-btn"
          id="mon-win-max"
          aria-label="${t('ui.maximize', 'Maximize')}"
          title="${t('ui.maximize', 'Maximize')}"
        ></button>
        <button
          type="button"
          class="win-btn close-btn"
          id="mon-win-close"
          aria-label="${t('diagnostics.close_btn', 'Close')}"
          title="${t('diagnostics.close_btn', 'Close')}"
        ></button>
      </div>
    </div>
    <div id="monitor-app-body" class="mon-body">
      <div class="mon-shell">
        <header class="mon-top">
          <div class="mon-top-row">
            <div class="mon-top-title">
              <h1 class="mon-h1" data-i18n="mon.title">${appTitle()}</h1>
              <span id="mon-meta-line" class="mon-meta-line"></span>
            </div>
            <div id="mon-top-actions" class="mon-top-actions"></div>
          </div>
          <div
            id="mon-tabs-bar"
            class="mon-tabs"
            role="tablist"
            data-side-scroll="1"
            aria-label="${t('mon.tabs_label', 'Monitor sections')}"
          ></div>
        </header>
        <div id="mon-alerts-root" class="mon-content" hidden></div>
        <div id="mon-panel-root" class="mon-content" role="tabpanel" aria-labelledby="mon-tab-overview"></div>
      </div>
    </div>
  `;
  document.body.appendChild(win);

  const header = win.querySelector('#monitor-window-header');
  if (header) makeDraggable(win, /** @type {HTMLElement} */ (header), DOCK_ID);
  win.querySelector('#mon-win-close')?.addEventListener('click', () => closeMonitorApp());
  win.querySelector('#mon-win-min')?.addEventListener('click', () => {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
    const d = dm();
    if (d?.minimize) d.minimize(DOCK_ID);
    else win.classList.add('window-minimized');
  });
  win.querySelector('#mon-win-max')?.addEventListener('click', () => {
    if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
    else applyWindowSnap(win, 'maximize', DOCK_ID);
  });

  const tabsBar = /** @type {HTMLElement | null} */ (win.querySelector('#mon-tabs-bar'));
  if (tabsBar) {
    const chipBar = attachFilterChipBar(tabsBar);
    _unwatchTabs = () => chipBar.destroy();
  }
  const topActions = /** @type {HTMLElement | null} */ (win.querySelector('#mon-top-actions'));
  if (topActions) _overflowBar = attachMobileOverflowBar(topActions);
  const panelRoot = /** @type {HTMLElement | null} */ (win.querySelector('#mon-panel-root'));
  if (panelRoot) _stopCardTables = attachMobileCardTables(panelRoot, 'table.kb-datatable');
  const flushPendingIfActive = () => {
    if (!isOpen() || _paused || !isMonitorActive() || !_pendingStats) return;
    _liveStats = { ...(_liveStats || {}), ..._pendingStats };
    _pendingStats = null;
    pushSample(_liveStats);
    renderMetaLine();
    patchLivePanel();
  };
  if (typeof window !== 'undefined' && !_onChartResize) {
    _onChartResize = () => {
      _chartRects = new WeakMap();
    };
    window.addEventListener('resize', _onChartResize);
  }
  if (typeof document !== 'undefined' && !_onVisibilityChange) {
    _onVisibilityChange = () => {
      if (!isOpen()) return;
      syncProcTimer();
      flushPendingIfActive();
      if (isMonitorActive() && _tab === 'processes' && !_paused && !_loadingProcs) {
        void loadProcesses({ silent: true });
      }
    };
    document.addEventListener('visibilitychange', _onVisibilityChange);
  }
  if (typeof MutationObserver !== 'undefined' && !_winStateObserver) {
    let wasActive = isMonitorActive();
    _winStateObserver = new MutationObserver(() => {
      if (!isOpen()) return;
      const nowActive = isMonitorActive();
      if (nowActive === wasActive) return;
      wasActive = nowActive;
      syncProcTimer();
      if (nowActive) {
        flushPendingIfActive();
        if (_tab === 'processes' && !_paused && !_loadingProcs) {
          void loadProcesses({ silent: true });
        }
      }
    });
    _winStateObserver.observe(win, {
      attributes: true,
      attributeFilter: ['class', 'style', 'hidden', 'inert'],
    });
  }
  _unwatchScroll = watchSideScrollIn(win);

  /** @type {any} */ (win).pageBack = () => {
    if (_alertsOpen) {
      closeAlertLevels(false);
      return true;
    }
    return false;
  };
  bindEvents(win);
  return win;
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function openMonitorMoreSheet() {
  const items = [
    {
      label: _paused ? t('mon.resume', 'Resume') : t('mon.pause', 'Pause'),
      iconHref: _paused ? '/zi-sprite.svg#zi-play' : '/zi-sprite.svg#zi-pause',
      onClick: () => {
        const btn = /** @type {HTMLElement | null} */ (
          document.querySelector('#mon-top-actions [data-mon-action="toggle-pause"]')
        );
        btn?.click();
      },
    },
    {
      label: t('mon.export', 'Export'),
      iconHref: '/zi-sprite.svg#zi-download',
      onClick: () => {
        const btn = /** @type {HTMLElement | null} */ (
          document.querySelector('#mon-top-actions [data-mon-action="export-snapshot"]')
        );
        btn?.click();
      },
    },
    {
      label: t('mon.refresh', 'Refresh'),
      iconHref: '/zi-sprite.svg#zi-refresh-cw',
      onClick: () => {
        const btn = /** @type {HTMLElement | null} */ (
          document.querySelector('#mon-top-actions [data-mon-action="refresh-all"]')
        );
        btn?.click();
      },
    },
  ];
  if (getCaps().is_admin) {
    items.unshift({
      label: t('mon.alert_levels', 'Alert levels'),
      iconHref: '/zi-sprite.svg#zi-sliders-horizontal',
      onClick: () => {
        void openAlertLevels();
      },
    });
  }
  openMobileSheet({ title: appTitle(), items });
}

function syncPhoneHeader() {
  if (!document.body?.classList.contains('phone-shell')) return;
  const win = document.getElementById(WIN_ID);
  if (!win || win.hidden || !win.classList.contains('open') || win.classList.contains('window-minimized')) return;
  const shell = /** @type {any} */ (window).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  shell.setHeader({
    pageId: WIN_ID,
    title: appTitle(),
    backLabel: _alertsOpen ? appTitle() : '',
    onBack: _alertsOpen ? () => closeAlertLevels(false) : null,
    actions: [
      {
        id: 'mon-refresh',
        iconHref: '/zi-sprite.svg#zi-refresh-cw',
        ariaLabel: t('mon.refresh', 'Refresh'),
        onClick: () => {
          const btn = /** @type {HTMLElement | null} */ (
            document.querySelector('#mon-top-actions [data-mon-action="refresh-all"]')
          );
          btn?.click();
        },
      },
      {
        id: 'mon-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('dhh.more', 'More'),
        onClick: () => openMonitorMoreSheet(),
      },
    ],
  });
}

export function closeMonitorApp() {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  stopProcTimer();
  if (_procSearchTimer !== null) {
    clearTimeout(_procSearchTimer);
    _procSearchTimer = null;
  }
  if (_scrubRaf) {
    cancelAnimationFrame(_scrubRaf);
    _scrubRaf = 0;
  }
  _scrubWrap = null;
  _chartRects = new WeakMap();
  if (_onChartResize && typeof window !== 'undefined') {
    window.removeEventListener('resize', _onChartResize);
    _onChartResize = null;
  }
  if (_unsubStats) {
    _unsubStats();
    _unsubStats = null;
  }
  if (_unwatchTabs) {
    _unwatchTabs();
    _unwatchTabs = null;
  }
  if (_unwatchScroll) {
    _unwatchScroll();
    _unwatchScroll = null;
  }
  if (_overflowBar) {
    _overflowBar.destroy();
    _overflowBar = null;
  }
  if (_stopCardTables) {
    _stopCardTables();
    _stopCardTables = null;
  }
  if (_onVisibilityChange && typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', _onVisibilityChange);
    _onVisibilityChange = null;
  }
  if (_winStateObserver) {
    _winStateObserver.disconnect();
    _winStateObserver = null;
  }
  _summary = null;
  _liveStats = null;
  _pendingStats = null;
  _history = [];
  _processes = null;
  _network = null;
  _smb = null;
  _nfs = null;
  _cpuRing = [];
  _memRing = [];
  _netRing = [];
  _lastUpdated = 0;
  _expertsOpen = false;
  _socketsOpen = false;
  _coresOpen = false;
  _openProcPids = new Set();
  _paused = false;
  _appSort = 'cpu';
  _appsRunningOnly = false;
  _procFilter = '';
  _procSort = 'memory';
  _chartRegistry.clear();
  _chartScrubIdx.clear();
  _errorMsg = '';
  _levels = null;
  _levelsTried = false;
  _alertsOpen = false;
  _wakeSeq += 1;
  _driveWakes = null;
  _loadingWakes = false;
  _wakeLogOpen = false;
  const win = document.getElementById(WIN_ID);
  if (win) win.remove();
  dm()?.unregister?.(DOCK_ID);
}

/**
 * Opens (or focuses) the System Monitor window.
 * @param {{ tab?: string, wakeLog?: boolean } | null} [opts]
 */
export async function openMonitorApp(opts = null) {
  const user = currentUser();
  if (user && !canOpen('monitor', user)) return;

  const requestedTab = opts && typeof opts === 'object' && typeof opts.tab === 'string' ? opts.tab : '';
  if (VALID_TABS.has(requestedTab)) {
    _tab = /** @type {any} */ (requestedTab);
    closeAlertLevels();
  }
  if (opts && typeof opts === 'object' && opts.wakeLog) {
    _tab = 'storage';
    _wakeLogOpen = true;
    closeAlertLevels();
    void loadDriveWakes();
  }

  const alreadyOpen = isOpen();
  const win = buildWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');

  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) {
      d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    }
    if (d.windows?.[DOCK_ID]) {
      d.windows[DOCK_ID].onClose = closeMonitorApp;
    }
    d.restore?.(DOCK_ID);
  }
  bringToFront(win);

  if (!_unsubStats) {
    const onStats = (stats) => {
      if (!isOpen() || !stats || typeof stats !== 'object') return;
      if (_paused || !isMonitorActive()) {
        _pendingStats = { ...(_pendingStats || {}), ...stats };
        return;
      }
      _liveStats = { ...(_liveStats || {}), ...stats };
      pushSample(_liveStats);
      renderMetaLine();
      if (_tab === 'overview' || _tab === 'processes' || _tab === 'connections') patchLivePanel();
    };
    const off = KibotoEventBus.on('stats:updated', onStats);
    _unsubStats = typeof off === 'function' ? off : () => KibotoEventBus.off('stats:updated', onStats);
  }

  if (!_paused && _pendingStats) {
    _liveStats = { ...(_liveStats || {}), ..._pendingStats };
    _pendingStats = null;
    pushSample(_liveStats);
  } else if (state.latestStats && !_liveStats) {
    _liveStats = state.latestStats;
    pushSample(state.latestStats);
  }

  if (!requestedTab) applyPendingAppState(DOCK_ID);
  if (!_summary) {
    const cachedSummary = readSwr('monitor:summary')?.data;
    if (cachedSummary && typeof cachedSummary === 'object') {
      _summary = cachedSummary;
      if (cachedSummary.stats && !_liveStats) {
        _liveStats = cachedSummary.stats;
        pushSample(cachedSummary.stats);
      }
    }
  }
  if (_tab === 'history' && !_history.length) {
    const cachedHist = readSwr(`monitor:tab:history:${_range}`)?.data;
    if (Array.isArray(cachedHist)) _history = cachedHist;
  } else if (_tab === 'processes' && !_processes) {
    const cachedProcs = readSwr('monitor:tab:processes')?.data;
    if (cachedProcs) _processes = cachedProcs;
  } else if (_tab === 'connections' && !_network) {
    const cachedConns = readSwr('monitor:tab:connections')?.data;
    if (cachedConns && typeof cachedConns === 'object') {
      _network = cachedConns.network ?? _network;
      _smb = cachedConns.smb ?? _smb;
      _nfs = cachedConns.nfs ?? _nfs;
    }
  }
  syncProcTimer();
  renderBody();

  const hadCachedSummary = Boolean(_summary);
  const loadedSummary = !alreadyOpen || !hadCachedSummary;
  if (_tab === 'connections') {
    if (hadCachedSummary) {
      const prevCanShare = Boolean(getCaps().can_view_connections);
      const tasks = [];
      if (loadedSummary) {
        tasks.push(loadSummary({ sampleIo: false, keepCachedOnError: true }));
      }
      tasks.push(loadConnections());
      await Promise.all(tasks);
      if (!prevCanShare && getCaps().can_view_connections && isOpen() && _tab === 'connections') {
        await loadConnections();
      }
    } else {
      if (loadedSummary) {
        await loadSummary({ sampleIo: false, keepCachedOnError: false });
      }
      if (isOpen() && _tab === 'connections') {
        await loadConnections();
      }
    }
    return;
  }
  const tasks = [];
  if (loadedSummary) {
    tasks.push(loadSummary({ sampleIo: _tab === 'storage', keepCachedOnError: hadCachedSummary }));
  }
  if (_tab === 'history') tasks.push(loadHistory(_range));
  else if (_tab === 'processes') tasks.push(loadProcesses());
  else if (_tab === 'storage' && !loadedSummary) tasks.push(loadStorageIo());
  await Promise.all(tasks);
}
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    tab: _tab,
    range: _range,
    procSort: _procSort,
    procFilter: String(_procFilter || '').slice(0, 120),
    appSort: _appSort,
    appsRunningOnly: Boolean(_appsRunningOnly),
    paused: Boolean(_paused),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.range === 'string' && VALID_RANGES.has(snap.range)) _range = /** @type {any} */ (snap.range);
    if (snap.procSort === 'memory' || snap.procSort === 'cpu') _procSort = snap.procSort;
    if (typeof snap.procFilter === 'string') _procFilter = snap.procFilter.slice(0, 120);
    if (typeof snap.appSort === 'string' && VALID_APP_SORTS.has(snap.appSort))
      _appSort = /** @type {any} */ (snap.appSort);
    _appsRunningOnly = Boolean(snap.appsRunningOnly);
    _paused = Boolean(snap.paused);
    if (typeof snap.tab === 'string' && VALID_TABS.has(snap.tab)) {
      if (document.getElementById(WIN_ID)?.classList?.contains('open')) {
        switchTab(/** @type {any} */ (snap.tab));
      } else {
        _tab = /** @type {any} */ (snap.tab);
      }
    }
  },
});

KibotoEventBus.on?.('auth:logout', () => {
  _wakeSeq += 1;
  _driveWakes = null;
  _loadingWakes = false;
  _wakeLogOpen = false;
});
