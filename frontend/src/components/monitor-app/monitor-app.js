/**
 * Built-in native System Monitor app.
 * Calm, appliance-grade live telemetry (CPU, Memory, Network, Responsiveness/PSI, Thermals &
 * sleeping drives, System vitals), 1h-30d History charts, Processes & Apps, zero-wake Storage &
 * ZFS ARC I/O, and active SMB/NFS Connections (admin disconnect on Kiboto OS).
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatFixed, formatNumber, formatTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll, watchSideScrollIn } from '../../side-scroll.js';
import { state } from '../../state.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { uiButton } from '../../ui/primitives.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/monitor-lazy.css';

await loadTexts('monitor');

export const WIN_ID = 'monitor-window';
export const DOCK_ID = 'monitor';
export const ICON = '#i-monitor';

const VALID_TABS = new Set(['overview', 'history', 'processes', 'storage', 'connections']);
const VALID_RANGES = new Set(['1h', '24h', '7d', '30d']);
const MAX_SPARK_POINTS = 30;

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('mon.title', 'Monitor');

/** @type {'overview' | 'history' | 'processes' | 'storage' | 'connections'} */
let _tab = 'overview';
/** @type {'1h' | '24h' | '7d' | '30d'} */
let _range = '24h';
/** @type {'memory' | 'cpu'} */
let _procSort = 'memory';
let _procFilter = '';

/** @type {any} */
let _summary = null;
/** @type {any} */
let _liveStats = null;
/** @type {any[]} */
let _history = [];
/** @type {any} */
let _processes = null;
/** @type {any} */
let _smb = null;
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

function fmtBytes(bytes) {
  const b = Math.max(0, num(bytes, 0));
  if (b >= 1024 ** 4) return `${formatFixed(b / 1024 ** 4, 2)} TiB`;
  if (b >= 1024 ** 3) return `${formatFixed(b / 1024 ** 3, 2)} GiB`;
  if (b >= 1024 ** 2) return `${formatFixed(b / 1024 ** 2, 1)} MiB`;
  if (b >= 1024) return `${formatFixed(b / 1024, 0)} KiB`;
  return `${Math.round(b)} B`;
}

function fmtRate(bytesPerSec) {
  const b = Math.max(0, num(bytesPerSec, 0));
  if (b >= 1024 ** 3) return `${formatFixed(b / 1024 ** 3, 2)} GB/s`;
  if (b >= 1024 ** 2) return `${formatFixed(b / 1024 ** 2, 1)} MB/s`;
  if (b >= 1024) return `${formatFixed(b / 1024, 1)} KB/s`;
  return `${Math.round(b)} B/s`;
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

function sparklineSvg(values, maxVal, toneClass, label) {
  const pts = values.length >= 2 ? values : values.length === 1 ? [values[0], values[0]] : [0, 0];
  const hi = Math.max(maxVal || 0, ...pts, 1);
  const w = 180;
  const h = 46;
  const step = w / Math.max(1, pts.length - 1);
  const coords = pts.map((v, i) => {
    const x = Math.round(i * step * 10) / 10;
    const y = Math.round((h - 4 - (Math.max(0, v) / hi) * (h - 8)) * 10) / 10;
    return `${x},${y}`;
  });
  const area = `0,${h} ${coords.join(' ')} ${w},${h}`;
  return html`<svg
    class="mon-spark ${toneClass}"
    viewBox="0 0 ${w} ${h}"
    preserveAspectRatio="none"
    role="img"
    aria-label="${label}"
  >
    <line class="mon-spark-grid" x1="0" y1="${h / 2}" x2="${w}" y2="${h / 2}"></line>
    <polygon class="mon-spark-fill" points="${area}"></polygon>
    <polyline class="mon-spark-line" points="${coords.join(' ')}"></polyline>
  </svg>`;
}

function swatchClass(tone) {
  if (tone === 'mon-tone-ok') return 'mon-swatch-ok';
  if (tone === 'mon-tone-warn') return 'mon-swatch-warn';
  if (tone === 'mon-tone-crit') return 'mon-swatch-crit';
  return 'mon-swatch-brand';
}

function chartSvg(seriesList, { unit = '%', fixedMax = null, ariaLabel = '' }) {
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
  const hi = fixedMax != null ? fixedMax : Math.max(...allY, 1) * 1.1;
  const w = 560;
  const h = 176;
  const padL = 56;
  const padR = 12;
  const padT = 12;
  const padB = 26;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const denom = Math.max(1, maxLen - 1);
  const fmtAxis = (v) => (unit === 'rate' ? fmtRate(v) : `${formatFixed(v, 0)}${unit}`);
  const fmtVal = (v) => (unit === 'rate' ? fmtRate(v) : `${formatFixed(v, 1)}${unit}`);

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

  const minV = Math.min(...allY);
  const maxV = Math.max(...allY);
  const avgV = allY.reduce((a, b) => a + b, 0) / allY.length;
  const nowV = allY[allY.length - 1];
  const startLabel = firstTs != null ? formatTime(firstTs) : '';
  const endLabel = lastTs != null ? formatTime(lastTs) : '';

  return html`<div class="mon-chart-wrap">
    <div class="mon-chart-legend">
      ${valid.map(
        (s) => html`<span class="mon-legend-item">
          <span class="mon-legend-swatch ${swatchClass(s.tone)}" aria-hidden="true"></span>
          <span>${s.name}</span>
        </span>`
      )}
    </div>
    <svg class="mon-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="${ariaLabel}">
      <line class="mon-chart-grid" x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH / 2}" x2="${w - padR}" y2="${padT + plotH / 2}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}"></line>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + 4}" text-anchor="end">${fmtAxis(hi)}</text>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + plotH / 2 + 4}" text-anchor="end">${fmtAxis(hi / 2)}</text>
      <text class="mon-chart-axis" x="${padL - 6}" y="${padT + plotH + 4}" text-anchor="end">${fmtAxis(0)}</text>
      ${startLabel ? html`<text class="mon-chart-axis" x="${padL}" y="${h - 6}" text-anchor="start">${startLabel}</text>` : ''}
      ${endLabel ? html`<text class="mon-chart-axis" x="${w - padR}" y="${h - 6}" text-anchor="end">${endLabel}</text>` : ''}
      ${lines}
    </svg>
    <div class="mon-chart-stats">
      <span>${t('mon.stat_now', 'Now')}: <strong>${fmtVal(nowV)}</strong></span>
      <span>${t('mon.stat_min', 'Min')}: <strong>${fmtVal(minV)}</strong></span>
      <span>${t('mon.stat_avg', 'Avg')}: <strong>${fmtVal(avgV)}</strong></span>
      <span>${t('mon.stat_max', 'Max')}: <strong>${fmtVal(maxV)}</strong></span>
    </div>
  </div>`;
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
  const isNvme = /^nvme/i.test(String(disk?.name || '')) || String(disk?.type || '').toLowerCase() === 'nvme';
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
      ctaLabel: t('mon.cta_drives', 'Open Drive Health'),
      ctaOpen: 'drive-health',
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
      ctaLabel: t('mon.cta_drives', 'Open Drive Health'),
      ctaOpen: 'drive-health',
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
  const fresh =
    !_lastUpdated || Date.now() - _lastUpdated < 15000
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

function renderOverview() {
  const s = getStats();
  const caps = getCaps();
  const cpuPct = num(s.cpu?.util ?? s.cpu?.load, 0);
  const cpuTemp = s.cpu?.temp;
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
  const linkMbps = num(s.net?.link_speed_mbps, 0);
  const linkText =
    linkMbps >= 1000 ? `${formatFixed(linkMbps / 1000, linkMbps % 1000 ? 1 : 0)}G` : linkMbps > 0 ? `${linkMbps}M` : '';
  const storagePct = num(s.storage?.pct, 0);
  const storageDetail =
    s.storage?.used && s.storage?.total ? `${s.storage.used} / ${s.storage.total}` : `${formatFixed(storagePct, 0)}%`;
  const disks = Array.isArray(s.disks) ? s.disks : [];
  const activeCount = disks.filter((d) => !d.standby).length;
  const pressure = _summary?.pressure;
  const psi = pressure?.psi || {};
  const memInfo = pressure?.memory || {};
  const arc = _summary?.zfs_arc;
  const containers = caps.can_view_apps && Array.isArray(s.docker) ? s.docker : [];
  const runningApps = containers.filter((c) => {
    const st = String(c.state || c.status || '').toLowerCase();
    return st.includes('run') || st.startsWith('up');
  }).length;
  const loadAvg = Array.isArray(s.cpu?.load_avg) ? s.cpu.load_avg : null;

  const verdict = evaluateVerdict(s, pressure);
  const ctaExtra = verdict.ctaOpen
    ? { 'data-mon-open': verdict.ctaOpen }
    : { 'data-mon-tab': verdict.ctaTab || 'history' };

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
  const memTone = memPct >= 90 ? 'crit' : memPct >= 78 ? 'warn' : 'ok';
  const storageTone = storagePct >= 92 ? 'crit' : storagePct >= 85 ? 'warn' : 'brand';

  const liveStrips = html`<div class="mon-strips">
    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_cpu', 'CPU')}</span>
            ${cpuTemp != null ? html`<span class="mon-pill mon-mono">${Math.round(num(cpuTemp))}°C</span>` : ''}
          </div>
          <div class="mon-strip-val">${formatFixed(cpuPct, 1)}%</div>
          <div class="mon-strip-sub">${s.cpu?.model || s.name || t('mon.host_cpu', 'Processor load')}</div>
        </div>
        <div class="mon-spark-box">
          ${sparklineSvg(_cpuRing, 100, `mon-tone-${cpuTone}`, t('mon.spark_cpu', 'Live CPU utilization'))}
        </div>
      </div>
      <div class="mon-meter-row">
        ${thresholdBarSvg(cpuPct, 100, 70, cpuTone)}
        <span class="mon-hint">${t('mon.cpu_meter_label', 'CPU load')} · ${t('mon.tick_hint', 'tick = warning limit')}</span>
      </div>
    </section>

    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_memory', 'Memory')}</span>
            <span class="mon-pill mon-mono">${formatFixed(memPct, 0)}%</span>
          </div>
          <div class="mon-strip-val">${memDetail}</div>
          <div class="mon-strip-sub">
            ${
              memInfo.cached_bytes
                ? t('mon.mem_cached_line', 'Cache {cache} · Swap {swap}', {
                    cache: fmtBytes(memInfo.cached_bytes),
                    swap: fmtBytes(memInfo.swap_used_bytes || 0),
                  })
                : t('mon.host_ram', 'System memory')
            }
          </div>
        </div>
        <div class="mon-spark-box">
          ${sparklineSvg(_memRing, 100, `mon-tone-${memTone}`, t('mon.spark_mem', 'Live memory usage'))}
        </div>
      </div>
      <div class="mon-meter-row">
        ${thresholdBarSvg(memPct, 100, 80, memTone)}
        <span class="mon-hint">${t('mon.mem_meter_label', 'Memory used')} · ${t('mon.tick_hint', 'tick = warning limit')}</span>
      </div>
    </section>

    <section class="mon-strip-card">
      <div class="mon-strip-top">
        <div class="mon-strip-info">
          <div class="mon-strip-head">
            <span class="mon-strip-title">${t('mon.kpi_network', 'Network')}</span>
            ${linkText ? html`<span class="mon-pill mon-mono">${linkText}</span>` : ''}
          </div>
          <div class="mon-strip-val mon-net-val">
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
        <div class="mon-spark-box">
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
  for (const d of sortedDisks) {
    const asleep = Boolean(d.standby);
    const [warn, crit] = driveWarnLimits(d);
    const maxScale = Math.max(70, crit + 10);
    if (asleep) {
      const lastTemp = d.last_temp != null ? Math.round(num(d.last_temp)) : null;
      const lastTime = d.last_temp_ts ? formatTime(d.last_temp_ts) : '';
      const lastLine =
        lastTemp != null
          ? lastTime
            ? t('mon.asleep_last', 'Last reading: {temp}°C · {time}', { temp: lastTemp, time: lastTime })
            : t('mon.asleep_last_notime', 'Last reading: {temp}°C', { temp: lastTemp })
          : '';
      thermalRows.push(html`<li class="mon-temp-row is-asleep">
        <span class="mon-temp-name">${d.name}</span>
        ${thresholdBarSvg(lastTemp != null ? lastTemp : 0, maxScale, warn, 'asleep')}
        ${statusPill('asleep', t('mon.sleep_badge', 'Asleep'))}
        ${lastLine ? html`<span class="mon-temp-sub">${lastLine}</span>` : ''}
      </li>`);
    } else {
      const hasTemp = d.temp != null && Number.isFinite(num(d.temp, NaN));
      const tv = hasTemp ? Math.round(num(d.temp)) : 0;
      const tone = !hasTemp ? 'asleep' : tv >= crit ? 'crit' : tv >= warn ? 'warn' : 'ok';
      thermalRows.push(html`<li class="mon-temp-row is-${tone}">
        <span class="mon-temp-name">${d.name}</span>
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
      <button type="button" class="mon-link" data-mon-open="drive-health">
        ${t('mon.open_drive_health', 'Open Drive Health')} →
      </button>
    </div>
  </section>`;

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
              <dt>${t('mon.vital_arc', 'ZFS ARC hit rate')}</dt>
              <dd class="mon-mono">${formatFixed(num(arc.hit_rate_pct, 0), 1)}%</dd>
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

  return html`<div class="mon-stack">
    ${verdictBanner}
    <div class="mon-ov-grid">
      <div class="mon-ov-main">${liveStrips}${psiSection}</div>
      <aside class="mon-ov-rail">${thermalsCard}${vitalsCard}</aside>
    </div>
  </div>`;
}

function renderHistory() {
  const ranges = ['1h', '24h', '7d', '30d'];
  const cpuPts = _history.map((p) => ({ x: p.ts, y: num(p.cpu_util, 0) }));
  const memPts = _history.map((p) => ({ x: p.ts, y: num(p.mem_pct, 0) }));
  const rxPts = _history.map((p) => ({ x: p.ts, y: num(p.net_rx, 0) }));
  const txPts = _history.map((p) => ({ x: p.ts, y: num(p.net_tx, 0) }));
  const drPts = _history.map((p) => ({ x: p.ts, y: num(p.disk_read, 0) }));
  const dwPts = _history.map((p) => ({ x: p.ts, y: num(p.disk_write, 0) }));

  // Collect per-drive temperature series (sleeping samples remain null so charts never invent flat lines)
  const driveNames = new Set();
  for (const p of _history) {
    for (const d of p.disks || []) {
      if (d?.name) driveNames.add(d.name);
    }
  }
  const tones = ['mon-tone-brand', 'mon-tone-ok', 'mon-tone-warn', 'mon-tone-crit'];
  const driveSeries = [...driveNames].slice(0, 8).map((name, idx) => ({
    name,
    tone: tones[idx % tones.length],
    points: _history.map((p) => {
      const hit = (p.disks || []).find((d) => d.name === name);
      return { x: p.ts, y: hit && !hit.standby && hit.temp != null ? num(hit.temp, NaN) : null };
    }),
  }));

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
          { unit: '%', fixedMax: 100, ariaLabel: t('mon.chart_cpu_mem', 'CPU & Memory (%)') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_network', 'Network Throughput')}</h2></div>
        ${chartSvg(
          [
            { name: t('mon.series_rx', 'Download'), tone: 'mon-tone-brand', points: rxPts },
            { name: t('mon.series_tx', 'Upload'), tone: 'mon-tone-warn', points: txPts },
          ],
          { unit: 'rate', ariaLabel: t('mon.chart_network', 'Network Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_disk_io', 'Disk Throughput')}</h2></div>
        ${chartSvg(
          [
            { name: t('mon.series_read', 'Read'), tone: 'mon-tone-ok', points: drPts },
            { name: t('mon.series_write', 'Write'), tone: 'mon-tone-crit', points: dwPts },
          ],
          { unit: 'rate', ariaLabel: t('mon.chart_disk_io', 'Disk Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h2>${t('mon.chart_drive_temps', 'Drive Temperatures (°C)')}</h2></div>
        ${chartSvg(driveSeries, { unit: '°C', ariaLabel: t('mon.chart_drive_temps', 'Drive Temperatures (°C)') })}
      </section>
    </div>
  </div>`;
}

function procStateBadge(rawState) {
  const code = String(rawState || '')
    .trim()
    .toUpperCase()
    .slice(0, 1);
  if (code === 'R') return statusPill('ok', t('mon.proc_state_r', 'Running'));
  if (code === 'D') return statusPill('warn', t('mon.proc_state_d', 'Disk wait'));
  if (code === 'Z') return statusPill('crit', t('mon.proc_state_z', 'Zombie'));
  if (code === 'T') return statusPill('warn', t('mon.proc_state_t', 'Stopped'));
  if (code === 'I') return statusPill('asleep', t('mon.proc_state_i', 'Idle'));
  if (code === 'S') return statusPill('asleep', t('mon.proc_state_s', 'Sleeping'));
  return html`<span class="mon-pill">${rawState || '—'}</span>`;
}

function renderProcesses() {
  const caps = getCaps();
  const stats = getStats();
  const list = Array.isArray(_processes?.processes) ? _processes.processes : [];
  const q = _procFilter.trim().toLowerCase();
  const filtered = q
    ? list.filter((p) => `${p.name || ''} ${p.command || ''} ${p.pid || ''}`.toLowerCase().includes(q))
    : list;
  const maxRss = Math.max(...filtered.map((p) => num(p.rss_bytes, 0)), 1);
  const containers = caps.can_view_apps && Array.isArray(stats.docker) ? stats.docker : [];

  return html`<div class="mon-stack">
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
            ${t('mon.sort_cpu', 'CPU time')}
          </button>
        </div>
        ${raw(
          uiButton({
            label: t('mon.refresh', 'Refresh'),
            extra: {
              'data-mon-action': 'refresh-procs',
              disabled: _loadingProcs,
              title: t('mon.refresh_procs', 'Refresh process list'),
            },
          })
        )}
      </div>
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.procs_heading', 'Host Processes')}</h2>
        <span class="mon-muted mon-mono">
          ${
            _processes
              ? t('mon.procs_total', '{n, plural, one {# process total} other {# processes total}}', {
                  n: num(_processes.total_processes, filtered.length),
                })
              : t('mon.loading', 'Loading…')
          }
        </span>
      </div>
      ${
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
                    <th class="is-end">${t('mon.col_rss', 'Memory')}</th>
                    <th class="is-end">${t('mon.col_cpu_s', 'CPU (s)')}</th>
                    <th class="is-end">${t('mon.col_threads', 'Threads')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${filtered.map((p) => {
                    const rss = num(p.rss_bytes, 0);
                    return html`<tr>
                      <td class="is-mono">${p.pid}</td>
                      <td>
                        <div class="mon-proc-name">${p.name}</div>
                        ${p.command && p.command !== p.name ? html`<div class="mon-proc-cmd">${p.command}</div>` : ''}
                      </td>
                      <td>${procStateBadge(p.state)}</td>
                      <td class="is-end is-mono">
                        <span class="mon-cell-bar">
                          ${thresholdBarSvg(rss, maxRss, null, 'brand')}
                          <span>${fmtBytes(rss)}</span>
                        </span>
                      </td>
                      <td class="is-end is-mono">${formatFixed(num(p.cpu_seconds, 0), 1)}</td>
                      <td class="is-end is-mono">${num(p.threads, 1)}</td>
                    </tr>`;
                  })}
                </tbody>
              </table>
            </div>`
          : html`<p class="mon-muted">${t('mon.no_procs', 'No matching processes found.')}</p>`
      }
    </section>

    ${
      caps.can_view_apps
        ? html`<section class="mon-panel">
            <div class="mon-panel-head">
              <h2>${t('mon.apps_heading', 'Running Apps')}</h2>
              <div class="mon-inline-actions">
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
            ${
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
                          <th>${t('mon.col_image', 'Image')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${containers.map((c) => {
                          const rawStatus = String(c.state || c.status || '');
                          const running =
                            rawStatus.toLowerCase().includes('run') ||
                            String(c.status || '')
                              .toLowerCase()
                              .startsWith('up');
                          return html`<tr>
                            <td class="is-strong">${c.name || c.id || '—'}</td>
                            <td>
                              ${statusPill(
                                running ? 'ok' : 'warn',
                                running ? t('mon.app_running', 'Running') : t('mon.app_stopped', 'Stopped')
                              )}
                            </td>
                            <td class="is-mono is-muted">${c.image || '—'}</td>
                          </tr>`;
                        })}
                      </tbody>
                    </table>
                  </div>`
                : html`<p class="mon-muted">${t('mon.no_apps', 'No running containers reported.')}</p>`
            }
          </section>`
        : ''
    }
  </div>`;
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
          'Sleeping drives stay asleep — all I/O and cache metrics come strictly from kernel memory.'
        )}
      </span>
      ${raw(
        uiButton({
          label: _loadingIo ? t('mon.sampling', 'Sampling…') : t('mon.sample_now', 'Sample I/O'),
          variant: 'primary',
          extra: {
            'data-mon-action': 'refresh-io',
            disabled: _loadingIo,
            title: t('mon.sample_io_title', 'Take a fresh 250 ms diskstats sample'),
          },
        })
      )}
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.disk_io_heading', 'Live Drive I/O')}</h2>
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
              aria-label="${t('mon.table_io_label', 'Live drive I/O')}"
            >
              <table class="kb-datatable">
                <thead>
                  <tr>
                    <th>${t('mon.col_drive', 'Drive')}</th>
                    <th class="is-end">${t('mon.col_read', 'Read MB/s')}</th>
                    <th class="is-end">${t('mon.col_write', 'Write MB/s')}</th>
                    <th class="is-end">${t('mon.col_iops', 'IOPS')}</th>
                    <th class="is-end">${t('mon.col_queue', 'Queue')}</th>
                    <th class="is-end">${t('mon.col_busy', 'Busy %')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${disks.map((d) => {
                    const busy = num(d.busy_percent, 0);
                    const bTone = busy >= 85 ? 'crit' : busy >= 65 ? 'warn' : 'ok';
                    return html`<tr>
                      <td class="is-mono is-strong">${d.name}</td>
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
        <h2>${t('mon.zfs_arc_heading', 'ZFS ARC Cache')}</h2>
        ${
          arc.available
            ? statusPill(arcTone, `${formatFixed(arcHit, 1)}% ${t('mon.hit_rate', 'hit rate')}`)
            : html`<span class="mon-pill">${t('mon.not_active', 'Not active')}</span>`
        }
      </div>
      ${
        arc.available
          ? html`<div>
              ${thresholdBarSvg(arcHit, 100, null, arcTone)}
              <div class="mon-arc-grid">
                <div class="mon-mini-stat">
                  <span class="mon-hint">${t('mon.arc_size', 'Current size')}</span>
                  <strong>${fmtBytes(arc.size_bytes)}</strong>
                </div>
                <div class="mon-mini-stat">
                  <span class="mon-hint">${t('mon.arc_max', 'Cap')}</span>
                  <strong>${fmtBytes(arc.max_bytes)}</strong>
                </div>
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
            </div>`
          : html`<p class="mon-muted">${t('mon.zfs_arc_unavailable', 'OpenZFS ARC cache is not loaded on this host.')}</p>`
      }
    </section>
  </div>`;
}

function renderConnections() {
  const caps = getCaps();
  if (!caps.can_view_connections) {
    return html`<div class="mon-stack">
      <section class="mon-panel">
        <div class="mon-panel-head">
          <h2>${t('mon.conns_restricted_title', 'Active Client Connections')}</h2>
        </div>
        <p class="mon-muted">
          ${t(
            'mon.conns_restricted_body',
            'Active SMB and NFS client sessions are visible to administrators and storage managers.'
          )}
        </p>
      </section>
    </div>`;
  }

  const smbSessions = Array.isArray(_smb?.sessions) ? _smb.sessions : [];
  const nfsClients = Array.isArray(_nfs?.clients) ? _nfs.clients : [];
  const nfsV3 = Array.isArray(_nfs?.v3_mounts) ? _nfs.v3_mounts : [];

  return html`<div class="mon-stack">
    <div class="mon-toolbar">
      <span class="mon-muted mon-mono">
        ${
          _loadingConns
            ? t('mon.loading', 'Loading…')
            : t(
                'mon.conns_summary',
                '{smb, plural, one {# SMB session} other {# SMB sessions}} · {nfs, plural, one {# NFS client} other {# NFS clients}}',
                {
                  smb: smbSessions.length,
                  nfs: nfsClients.length + nfsV3.length,
                }
              )
        }
      </span>
      ${raw(
        uiButton({
          label: t('mon.refresh', 'Refresh'),
          extra: {
            'data-mon-action': 'refresh-conns',
            disabled: _loadingConns,
            title: t('mon.refresh_conns', 'Refresh active client sessions'),
          },
        })
      )}
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.smb_heading', 'SMB File Sharing Sessions')}</h2>
        ${
          _smb && !_smb.supported
            ? html`<span class="mon-pill">${t('mon.host_managed', 'Managed by host OS')}</span>`
            : ''
        }
      </div>
      ${
        _smb && !_smb.supported
          ? html`<p class="mon-muted">
              ${t('mon.smb_observer_note', 'In Companion mode, SMB sessions are managed by the host NAS OS.')}
            </p>`
          : smbSessions.length
            ? html`<div
                class="kb-datatable-wrap"
                role="region"
                tabindex="0"
                aria-label="${t('mon.table_smb_label', 'SMB sessions')}"
              >
                <table class="kb-datatable">
                  <thead>
                    <tr>
                      <th>${t('mon.col_user', 'User')}</th>
                      <th>${t('mon.col_client', 'Client')}</th>
                      <th>${t('mon.col_protocol', 'Protocol')}</th>
                      <th>${t('mon.col_shares', 'Shares')}</th>
                      ${caps.can_disconnect_smb ? html`<th class="is-end">${t('mon.col_action', 'Action')}</th>` : ''}
                    </tr>
                  </thead>
                  <tbody>
                    ${smbSessions.map(
                      (sess) => html`<tr>
                        <td class="is-strong">${sess.username || sess.user || '—'}</td>
                        <td class="is-mono">
                          ${sess.client_ip || sess.remote_machine || sess.hostname || sess.ip || '—'}
                        </td>
                        <td><span class="mon-pill mon-mono">${sess.protocol_version || sess.protocol || 'SMB'}</span></td>
                        <td>${Array.isArray(sess.shares) ? sess.shares.join(', ') : sess.share || '—'}</td>
                        ${
                          caps.can_disconnect_smb
                            ? html`<td class="is-end">
                                ${raw(
                                  uiButton({
                                    label: t('mon.disconnect', 'Disconnect'),
                                    variant: 'danger',
                                    small: true,
                                    extra: {
                                      'data-mon-disconnect': sess.pid,
                                      disabled: _busy,
                                      title: t('mon.disconnect_title', 'Disconnect this SMB client session'),
                                    },
                                  })
                                )}
                              </td>`
                            : ''
                        }
                      </tr>`
                    )}
                  </tbody>
                </table>
              </div>`
            : html`<p class="mon-muted">${t('mon.no_smb', 'No active SMB clients right now.')}</p>`
      }
    </section>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h2>${t('mon.nfs_heading', 'NFS Clients & Mounts')}</h2>
        ${
          _nfs && !_nfs.supported
            ? html`<span class="mon-pill">${t('mon.host_managed', 'Managed by host OS')}</span>`
            : ''
        }
      </div>
      ${
        _nfs && !_nfs.supported
          ? html`<p class="mon-muted">
              ${t('mon.nfs_observer_note', 'NFS exports and mounts are managed by the host OS.')}
            </p>`
          : nfsClients.length || nfsV3.length
            ? html`<div
                class="kb-datatable-wrap"
                role="region"
                tabindex="0"
                aria-label="${t('mon.table_nfs_label', 'NFS clients')}"
              >
                <table class="kb-datatable">
                  <thead>
                    <tr>
                      <th>${t('mon.col_client', 'Client')}</th>
                      <th>${t('mon.col_protocol', 'Version')}</th>
                      <th>${t('mon.col_path', 'Export / State')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${nfsClients.map(
                      (c) => html`<tr>
                        <td class="is-mono is-strong">${c.address || c.client || c.id || '—'}</td>
                        <td><span class="mon-pill mon-mono">${c.protocol || t('mon.nfsv4', 'NFSv4')}</span></td>
                        <td>
                          ${statusPill('ok', c.status || c.name || t('mon.nfs_active', 'Active'))}
                        </td>
                      </tr>`
                    )}
                    ${nfsV3.map(
                      (m) => html`<tr>
                        <td class="is-mono is-strong">${m.host || m.client || '—'}</td>
                        <td><span class="mon-pill mon-mono">${t('mon.nfsv3', 'NFSv3')}</span></td>
                        <td class="is-mono">${m.path || m.export || '—'}</td>
                      </tr>`
                    )}
                  </tbody>
                </table>
              </div>`
            : html`<p class="mon-muted">${t('mon.no_nfs', 'No active NFS clients right now.')}</p>`
      }
    </section>
  </div>`;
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
  for (const attr of [
    'data-mon-action',
    'data-mon-open',
    'data-mon-tab',
    'data-mon-range',
    'data-mon-sort',
    'data-mon-disconnect',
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

  panel.innerHTML = content;
  panel.scrollTop = prevScroll;
  restorePanelFocus(panel, focusSnap);
}

function renderBody() {
  renderMetaLine();
  renderTabs();
  renderPanel();
}

async function loadSummary({ sampleIo = false } = {}) {
  const seq = ++_summarySeq;
  _loadingSummary = true;
  _errorMsg = '';
  try {
    const res = await api.get(`/api/monitor/summary?sample_io=${sampleIo ? 'true' : 'false'}`);
    if (!isOpen() || seq !== _summarySeq) return;
    _summary = res;
    if (res?.stats) {
      _liveStats = res.stats;
      pushSample(res.stats);
    }
  } catch (err) {
    if (!isOpen() || seq !== _summarySeq) return;
    _errorMsg = err?.message || t('mon.err_load', 'Could not load Monitor telemetry.');
  } finally {
    if (seq === _summarySeq) {
      _loadingSummary = false;
      if (isOpen()) renderBody();
    }
  }
}

async function loadHistory(range = _range) {
  const seq = ++_histSeq;
  _loadingHistory = true;
  if (isOpen()) renderBody();
  try {
    const data = await api.get(`/api/history?range=${encodeURIComponent(range)}`);
    if (!isOpen() || seq !== _histSeq) return;
    _history = Array.isArray(data) ? data : [];
  } catch (err) {
    if (!isOpen() || seq !== _histSeq) return;
    showToast(err?.message || t('mon.err_history', 'Could not load history.'), 'error');
  } finally {
    if (seq === _histSeq) {
      _loadingHistory = false;
      if (isOpen()) renderBody();
    }
  }
}

async function loadProcesses() {
  const seq = ++_procSeq;
  _loadingProcs = true;
  if (isOpen()) renderBody();
  try {
    const data = await api.get(`/api/system/machine/processes?sort_by=${encodeURIComponent(_procSort)}&limit=40`);
    if (!isOpen() || seq !== _procSeq) return;
    _processes = data;
  } catch (err) {
    if (!isOpen() || seq !== _procSeq) return;
    showToast(err?.message || t('mon.err_procs', 'Could not load processes.'), 'error');
  } finally {
    if (seq === _procSeq) {
      _loadingProcs = false;
      if (isOpen()) renderBody();
    }
  }
}

async function loadStorageIo() {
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
  if (!getCaps().can_view_connections) {
    if (isOpen()) renderBody();
    return;
  }
  const seq = ++_connSeq;
  _loadingConns = true;
  if (isOpen()) renderBody();
  try {
    const [smbRes, nfsRes] = await Promise.allSettled([
      api.get('/api/samba/sessions'),
      api.get('/api/storage/nfs/sessions'),
    ]);
    if (!isOpen() || seq !== _connSeq) return;
    _smb = smbRes.status === 'fulfilled' ? smbRes.value : { supported: false, sessions: [] };
    _nfs = nfsRes.status === 'fulfilled' ? nfsRes.value : { supported: false, clients: [], v3_mounts: [] };
  } finally {
    if (seq === _connSeq) {
      _loadingConns = false;
      if (isOpen()) renderBody();
    }
  }
}

async function refreshActiveTab() {
  await loadSummary({ sampleIo: _tab === 'storage' });
  if (_tab === 'history') await loadHistory(_range);
  else if (_tab === 'processes') await loadProcesses();
  else if (_tab === 'connections') await loadConnections();
}

async function switchTab(nextTab) {
  if (!VALID_TABS.has(nextTab)) return;
  _tab = /** @type {any} */ (nextTab);
  renderBody();
  if (_tab === 'history') await loadHistory(_range);
  else if (_tab === 'processes') await loadProcesses();
  else if (_tab === 'storage') await loadStorageIo();
  else if (_tab === 'connections') await loadConnections();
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
    const openBtn = target.closest('[data-mon-open]');
    if (openBtn) {
      const appId = openBtn.getAttribute('data-mon-open');
      if (appId) KibotoEventBus.emit('app:open', { id: appId });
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
      else if (action === 'refresh-procs') void loadProcesses();
      else if (action === 'refresh-io') void loadStorageIo();
      else if (action === 'refresh-conns') void loadConnections();
    }
  });

  win.addEventListener('input', (e) => {
    const target = /** @type {HTMLInputElement} */ (e.target);
    if (target.id === 'mon-proc-search') {
      _procFilter = target.value;
      renderPanel();
      const restored = /** @type {HTMLInputElement | null} */ (document.getElementById('mon-proc-search'));
      if (restored) {
        restored.focus();
        restored.setSelectionRange(_procFilter.length, _procFilter.length);
      }
    }
  });

  win.addEventListener(
    'toggle',
    (e) => {
      const target = e.target;
      if (target instanceof HTMLDetailsElement && target.classList.contains('mon-experts')) {
        _expertsOpen = target.open;
      }
    },
    true
  );

  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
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
            <div class="mon-top-actions">
              ${raw(
                uiButton({
                  label: t('mon.refresh', 'Refresh'),
                  extra: { 'data-mon-action': 'refresh-all' },
                })
              )}
            </div>
          </div>
          <div
            id="mon-tabs-bar"
            class="mon-tabs"
            role="tablist"
            data-side-scroll="1"
            aria-label="${t('mon.tabs_label', 'Monitor sections')}"
          ></div>
        </header>
        <div id="mon-panel-root" class="mon-content" role="tabpanel" aria-labelledby="mon-tab-overview"></div>
      </div>
    </div>
  `;
  document.body.appendChild(win);

  const header = win.querySelector('#monitor-window-header');
  if (header) makeDraggable(win, /** @type {HTMLElement} */ (header));
  win.querySelector('#mon-win-close')?.addEventListener('click', () => closeMonitorApp());
  win.querySelector('#mon-win-min')?.addEventListener('click', () => {
    const d = dm();
    if (d?.minimize) d.minimize(DOCK_ID);
    else win.classList.add('window-minimized');
  });
  win.querySelector('#mon-win-max')?.addEventListener('click', () => {
    if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
    else applyWindowSnap(win, 'maximize', DOCK_ID);
  });

  const tabsBar = win.querySelector('#mon-tabs-bar');
  if (tabsBar) _unwatchTabs = watchSideScroll(tabsBar);
  _unwatchScroll = watchSideScrollIn(win);

  bindEvents(win);
  return win;
}

export function closeMonitorApp() {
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
  _summary = null;
  _liveStats = null;
  _history = [];
  _processes = null;
  _smb = null;
  _nfs = null;
  _cpuRing = [];
  _memRing = [];
  _netRing = [];
  _lastUpdated = 0;
  _expertsOpen = false;
  _errorMsg = '';
  const win = document.getElementById(WIN_ID);
  if (win) win.remove();
  dm()?.unregister?.(DOCK_ID);
}

/**
 * Opens (or focuses) the System Monitor window.
 * @param {{ tab?: string } | null} [opts]
 */
export async function openMonitorApp(opts = null) {
  const user = currentUser();
  if (user && !canOpen('monitor', user)) return;

  const requestedTab = opts && typeof opts === 'object' && typeof opts.tab === 'string' ? opts.tab : '';
  if (VALID_TABS.has(requestedTab)) {
    _tab = /** @type {any} */ (requestedTab);
  }

  const alreadyOpen = isOpen();
  const win = buildWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');

  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) {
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
      _liveStats = { ...(_liveStats || {}), ...stats };
      pushSample(_liveStats);
      renderMetaLine();
      if (_tab === 'overview') renderPanel();
    };
    const off = KibotoEventBus.on('stats:updated', onStats);
    _unsubStats = typeof off === 'function' ? off : () => KibotoEventBus.off('stats:updated', onStats);
  }

  if (state.latestStats && !_liveStats) {
    _liveStats = state.latestStats;
    pushSample(state.latestStats);
  }

  renderBody();

  const loadedSummary = !alreadyOpen || !_summary;
  if (loadedSummary) {
    await loadSummary({ sampleIo: _tab === 'storage' });
  }
  if (_tab === 'history') await loadHistory(_range);
  else if (_tab === 'processes') await loadProcesses();
  else if (_tab === 'storage' && !loadedSummary) await loadStorageIo();
  else if (_tab === 'connections') await loadConnections();
}
