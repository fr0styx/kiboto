/**
 * Built-in native System Monitor app (Wave 1).
 * Real-time CPU/RAM/GPU/Network/PSI telemetry, 1h-30d History charts, Processes & Apps,
 * zero-wake Storage & ZFS ARC I/O, and active SMB/NFS Connections (admin disconnect on Kiboto OS).
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatFixed, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { state } from '../../state.js';
import { showDangerConfirm, showToast } from '../../toast.js';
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

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function num(v, fallback = 0) {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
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

function sparklineSvg(values, maxVal, toneClass, label) {
  const pts = values.length >= 2 ? values : values.length === 1 ? [values[0], values[0]] : [0, 0];
  const hi = Math.max(maxVal || 0, ...pts, 1);
  const w = 160;
  const h = 36;
  const step = w / Math.max(1, pts.length - 1);
  const coords = pts.map((v, i) => {
    const x = Math.round(i * step * 10) / 10;
    const y = Math.round((h - 3 - (Math.max(0, v) / hi) * (h - 6)) * 10) / 10;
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
    <polygon class="mon-spark-fill" points="${area}"></polygon>
    <polyline class="mon-spark-line" points="${coords.join(' ')}"></polyline>
  </svg>`;
}

function chartSvg(seriesList, { unit = '%', fixedMax = null, ariaLabel = '' }) {
  const valid = seriesList.filter((s) => s.points.some((p) => p.y !== null && Number.isFinite(p.y)));
  if (!valid.length) {
    return html`<div class="mon-chart-empty">${t('mon.no_history_samples', 'No samples recorded in this window yet.')}</div>`;
  }
  const allY = [];
  let maxLen = 0;
  for (const s of valid) {
    maxLen = Math.max(maxLen, s.points.length);
    for (const p of s.points) {
      if (p.y !== null && Number.isFinite(p.y)) allY.push(p.y);
    }
  }
  const hi = fixedMax != null ? fixedMax : Math.max(...allY, 1) * 1.1;
  const w = 520;
  const h = 140;
  const padL = 8;
  const padR = 8;
  const padT = 10;
  const padB = 14;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const denom = Math.max(1, maxLen - 1);

  const lines = valid.map((s) => {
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
      current.push(`${x},${y}`);
    });
    if (current.length) segments.push(current);
    return segments.map((seg) =>
      seg.length === 1
        ? html`<circle class="mon-chart-dot ${s.tone}" cx="${seg[0].split(',')[0]}" cy="${seg[0].split(',')[1]}" r="2.5"></circle>`
        : html`<polyline class="mon-chart-line ${s.tone}" points="${seg.join(' ')}"></polyline>`
    );
  });

  const minV = Math.min(...allY);
  const maxV = Math.max(...allY);
  const avgV = allY.reduce((a, b) => a + b, 0) / allY.length;
  const fmtVal = (v) => (unit === 'rate' ? fmtRate(v) : `${formatFixed(v, 1)}${unit}`);

  return html`<div class="mon-chart-wrap">
    <svg class="mon-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="${ariaLabel}">
      <line class="mon-chart-grid" x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH / 2}" x2="${w - padR}" y2="${padT + plotH / 2}"></line>
      <line class="mon-chart-grid" x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}"></line>
      ${lines}
    </svg>
    <div class="mon-chart-stats">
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

function renderOverview() {
  const s = getStats();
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

  const kpiCards = html`<div class="mon-kpi-grid">
    <section class="mon-card">
      <div class="mon-card-head">
        <span class="mon-card-label">${t('mon.kpi_cpu', 'CPU')}</span>
        ${cpuTemp != null ? html`<span class="mon-pill">${Math.round(num(cpuTemp))}°C</span>` : ''}
      </div>
      <div class="mon-card-value">${formatFixed(cpuPct, 1)}%</div>
      ${sparklineSvg(_cpuRing, 100, 'mon-tone-brand', t('mon.spark_cpu', 'Live CPU utilization'))}
      <div class="mon-card-sub">${s.cpu?.model || s.name || t('mon.host_cpu', 'Processor load')}</div>
    </section>

    <section class="mon-card">
      <div class="mon-card-head">
        <span class="mon-card-label">${t('mon.kpi_memory', 'Memory')}</span>
        <span class="mon-pill">${formatFixed(memPct, 0)}%</span>
      </div>
      <div class="mon-card-value">${memDetail}</div>
      ${sparklineSvg(_memRing, 100, 'mon-tone-ok', t('mon.spark_mem', 'Live memory usage'))}
      <div class="mon-card-sub">
        ${
          memInfo.cached_bytes
            ? t('mon.mem_cached_line', 'Cache {cache} · Swap {swap}', {
                cache: fmtBytes(memInfo.cached_bytes),
                swap: fmtBytes(memInfo.swap_used_bytes || 0),
              })
            : t('mon.host_ram', 'System memory')
        }
      </div>
    </section>

    <section class="mon-card">
      <div class="mon-card-head">
        <span class="mon-card-label">${t('mon.kpi_network', 'Network')}</span>
        ${linkText ? html`<span class="mon-pill">${linkText}</span>` : ''}
      </div>
      <div class="mon-card-value mon-net-val">
        <span>↓ ${rxLabel}</span>
        <span>↑ ${txLabel}</span>
      </div>
      ${sparklineSvg(_netRing, null, 'mon-tone-warn', t('mon.spark_net', 'Live network throughput'))}
      <div class="mon-card-sub">${!s.net?.iface || s.net.iface === 'combined' ? t('mon.all_ports', 'All ports') : s.net.iface}</div>
    </section>

    <section class="mon-card">
      <div class="mon-card-head">
        <span class="mon-card-label">${t('mon.kpi_storage', 'Storage')}</span>
        <span class="mon-pill">${formatFixed(storagePct, 0)}%</span>
      </div>
      <div class="mon-card-value">${storageDetail}</div>
      <progress
        class="mon-progress"
        max="100"
        value="${Math.min(100, Math.max(0, storagePct))}"
        aria-label="${t('mon.pool_capacity', 'Storage capacity')}"
      ></progress>
      <div class="mon-card-sub">
        ${s.uptime ? t('mon.uptime_label', 'Uptime {uptime}', { uptime: s.uptime }) : t('mon.pool_capacity', 'Storage capacity')}
      </div>
    </section>
  </div>`;

  const psiSection = pressure?.psi_supported
    ? html`<section class="mon-panel">
        <div class="mon-panel-head">
          <h3>${t('mon.psi_heading', 'Kernel Pressure (PSI)')}</h3>
          <span class="mon-muted">${t('mon.psi_sub', '10s / 60s / 5m stall averages')}</span>
        </div>
        <div class="mon-psi-grid">
          ${['cpu', 'memory', 'io'].map((kind) => {
            const some = psi[kind]?.some || {};
            const full = psi[kind]?.full || {};
            const labelMap = {
              cpu: t('mon.psi_cpu', 'CPU stall'),
              memory: t('mon.psi_mem', 'Memory stall'),
              io: t('mon.psi_io', 'I/O stall'),
            };
            const v10 = num(some.avg10, 0);
            const tone = v10 >= 25 ? 'mon-badge-crit' : v10 >= 5 ? 'mon-badge-warn' : 'mon-badge-ok';
            return html`<div class="mon-psi-item">
              <div class="mon-psi-top">
                <span>${labelMap[kind]}</span>
                <span class="mon-badge ${tone}">${formatFixed(v10, 1)}%</span>
              </div>
              <div class="mon-psi-nums">
                some: ${formatFixed(num(some.avg10, 0), 1)}% / ${formatFixed(num(some.avg60, 0), 1)}% / ${formatFixed(num(some.avg300, 0), 1)}%
                ${full.avg10 != null ? ` · full: ${formatFixed(num(full.avg10, 0), 1)}%` : ''}
              </div>
            </div>`;
          })}
        </div>
      </section>`
    : '';

  const driveSection = html`<section class="mon-panel">
    <div class="mon-panel-head">
      <h3>${t('mon.drives_heading', 'Drive Thermals & Sleep')}</h3>
      <span class="mon-muted">
        ${t('mon.drives_active_count', '{active, plural, one {# active} other {# active}} / {total}', {
          active: activeCount,
          total: disks.length,
        })}
      </span>
    </div>
    ${
      disks.length
        ? html`<div class="mon-drive-chips">
          ${disks.map((d) => {
            const asleep = Boolean(d.standby);
            const temp = d.temp != null && !asleep ? `${Math.round(num(d.temp))}°C` : t('mon.sleep_badge', 'SLEEP');
            const tone = asleep
              ? 'mon-chip-sleep'
              : num(d.temp, 0) >= 52
                ? 'mon-chip-crit'
                : num(d.temp, 0) >= 45
                  ? 'mon-chip-warn'
                  : 'mon-chip-ok';
            return html`<div class="mon-drive-chip ${tone}">
              <span class="mon-drive-name">${d.name}</span>
              <span class="mon-drive-temp">${temp}</span>
            </div>`;
          })}
        </div>`
        : html`<p class="mon-muted">${t('mon.no_drives', 'No drive telemetry reported yet.')}</p>`
    }
  </section>`;

  return html`<div class="mon-stack">${kpiCards}${psiSection}${driveSection}</div>`;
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
      <span class="mon-muted">
        ${
          _loadingHistory
            ? t('mon.loading', 'Loading…')
            : t('mon.sample_count', '{n, plural, one {# sample} other {# samples}}', { n: _history.length })
        }
      </span>
    </div>

    <div class="mon-charts-grid">
      <section class="mon-panel">
        <div class="mon-panel-head"><h3>${t('mon.chart_cpu_mem', 'CPU & Memory (%)')}</h3></div>
        ${chartSvg(
          [
            { name: 'CPU', tone: 'mon-tone-brand', points: cpuPts },
            { name: 'Memory', tone: 'mon-tone-ok', points: memPts },
          ],
          { unit: '%', fixedMax: 100, ariaLabel: t('mon.chart_cpu_mem', 'CPU & Memory (%)') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h3>${t('mon.chart_network', 'Network Throughput')}</h3></div>
        ${chartSvg(
          [
            { name: 'RX', tone: 'mon-tone-brand', points: rxPts },
            { name: 'TX', tone: 'mon-tone-warn', points: txPts },
          ],
          { unit: 'rate', ariaLabel: t('mon.chart_network', 'Network Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h3>${t('mon.chart_disk_io', 'Disk Throughput')}</h3></div>
        ${chartSvg(
          [
            { name: 'Read', tone: 'mon-tone-ok', points: drPts },
            { name: 'Write', tone: 'mon-tone-crit', points: dwPts },
          ],
          { unit: 'rate', ariaLabel: t('mon.chart_disk_io', 'Disk Throughput') }
        )}
      </section>

      <section class="mon-panel">
        <div class="mon-panel-head"><h3>${t('mon.chart_drive_temps', 'Drive Temperatures (°C)')}</h3></div>
        ${chartSvg(driveSeries, { unit: '°C', ariaLabel: t('mon.chart_drive_temps', 'Drive Temperatures (°C)') })}
      </section>
    </div>
  </div>`;
}

function renderProcesses() {
  const caps = getCaps();
  const stats = getStats();
  const list = Array.isArray(_processes?.processes) ? _processes.processes : [];
  const q = _procFilter.trim().toLowerCase();
  const filtered = q
    ? list.filter((p) => `${p.name || ''} ${p.command || ''} ${p.pid || ''}`.toLowerCase().includes(q))
    : list;
  const containers = caps.can_view_apps && Array.isArray(stats.docker) ? stats.docker : [];

  return html`<div class="mon-stack">
    <div class="mon-toolbar">
      <input
        type="search"
        class="mon-search"
        id="mon-proc-search"
        value="${_procFilter}"
        placeholder="${t('mon.proc_filter_ph', 'Filter processes by name or PID…')}"
        aria-label="${t('mon.proc_filter_ph', 'Filter processes by name or PID…')}"
      />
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
      <button
        type="button"
        class="mon-btn"
        data-mon-action="refresh-procs"
        ${_loadingProcs ? raw('disabled') : raw('')}
        title="${t('mon.refresh_procs', 'Refresh process list')}"
      >
        ${t('mon.refresh', 'Refresh')}
      </button>
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h3>${t('mon.procs_heading', 'Host Processes')}</h3>
        <span class="mon-muted">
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
          ? html`<div class="mon-table-wrap">
            <table class="mon-table">
              <thead>
                <tr>
                  <th>${t('mon.col_pid', 'PID')}</th>
                  <th>${t('mon.col_name', 'Process')}</th>
                  <th>${t('mon.col_state', 'State')}</th>
                  <th class="mon-num">${t('mon.col_rss', 'Memory')}</th>
                  <th class="mon-num">${t('mon.col_cpu_s', 'CPU (s)')}</th>
                  <th class="mon-num">${t('mon.col_threads', 'Threads')}</th>
                </tr>
              </thead>
              <tbody>
                ${filtered.map(
                  (p) => html`<tr>
                    <td class="mon-mono">${p.pid}</td>
                    <td>
                      <div class="mon-proc-name">${p.name}</div>
                      ${p.command && p.command !== p.name ? html`<div class="mon-proc-cmd">${p.command}</div>` : ''}
                    </td>
                    <td><span class="mon-pill">${p.state || '—'}</span></td>
                    <td class="mon-num mon-mono">${fmtBytes(num(p.rss_bytes, 0))}</td>
                    <td class="mon-num mon-mono">${formatFixed(num(p.cpu_seconds, 0), 1)}</td>
                    <td class="mon-num mon-mono">${num(p.threads, 1)}</td>
                  </tr>`
                )}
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
            <h3>${t('mon.apps_heading', 'Running Apps')}</h3>
            <div class="mon-inline-actions">
              <button type="button" class="mon-btn mon-btn-ghost" data-mon-open="containers">
                ${t('mon.open_apps', 'Open Apps')}
              </button>
              ${
                caps.is_admin
                  ? html`<button type="button" class="mon-btn mon-btn-ghost" data-mon-open="terminal">
                    ${t('mon.open_terminal', 'Open Terminal')}
                  </button>`
                  : ''
              }
            </div>
          </div>
          ${
            containers.length
              ? html`<div class="mon-table-wrap">
                <table class="mon-table">
                  <thead>
                    <tr>
                      <th>${t('mon.col_app', 'App')}</th>
                      <th>${t('mon.col_status', 'Status')}</th>
                      <th>${t('mon.col_image', 'Image')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${containers.map(
                      (c) => html`<tr>
                        <td class="mon-proc-name">${c.name || c.id || '—'}</td>
                        <td>
                          <span class="mon-badge ${
                            String(c.state || c.status || '')
                              .toLowerCase()
                              .includes('run') ||
                            String(c.status || '')
                              .toLowerCase()
                              .startsWith('up')
                              ? 'mon-badge-ok'
                              : 'mon-badge-warn'
                          }">
                            ${c.state || c.status || '—'}
                          </span>
                        </td>
                        <td class="mon-mono mon-muted">${c.image || '—'}</td>
                      </tr>`
                    )}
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

  return html`<div class="mon-stack">
    <div class="mon-banner">
      <span>${t('mon.zero_wake_note', 'Sleeping drives stay asleep — all I/O and cache metrics come strictly from kernel memory.')}</span>
      <button
        type="button"
        class="mon-btn"
        data-mon-action="refresh-io"
        ${_loadingIo ? raw('disabled') : raw('')}
        title="${t('mon.sample_io_title', 'Take a fresh 250 ms diskstats sample')}"
      >
        ${_loadingIo ? t('mon.sampling', 'Sampling…') : t('mon.sample_now', 'Sample I/O')}
      </button>
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h3>${t('mon.disk_io_heading', 'Live Drive I/O')}</h3>
        <span class="mon-muted mon-mono">
          ${t('mon.io_totals', 'Read {r} MB/s · Write {w} MB/s', {
            r: formatFixed(num(io.total_read_mb_s, 0), 2),
            w: formatFixed(num(io.total_write_mb_s, 0), 2),
          })}
        </span>
      </div>
      ${
        disks.length
          ? html`<div class="mon-table-wrap">
            <table class="mon-table">
              <thead>
                <tr>
                  <th>${t('mon.col_drive', 'Drive')}</th>
                  <th class="mon-num">${t('mon.col_read', 'Read MB/s')}</th>
                  <th class="mon-num">${t('mon.col_write', 'Write MB/s')}</th>
                  <th class="mon-num">${t('mon.col_iops', 'IOPS')}</th>
                  <th class="mon-num">${t('mon.col_queue', 'Queue')}</th>
                  <th class="mon-num">${t('mon.col_busy', 'Busy %')}</th>
                </tr>
              </thead>
              <tbody>
                ${disks.map(
                  (d) => html`<tr>
                    <td class="mon-mono mon-proc-name">${d.name}</td>
                    <td class="mon-num mon-mono">${formatFixed(num(d.read_mb_s, 0), 2)}</td>
                    <td class="mon-num mon-mono">${formatFixed(num(d.write_mb_s, 0), 2)}</td>
                    <td class="mon-num mon-mono">${formatFixed(num(d.read_iops, 0) + num(d.write_iops, 0), 1)}</td>
                    <td class="mon-num mon-mono">${num(d.in_flight, 0)}</td>
                    <td class="mon-num mon-mono">${formatFixed(num(d.busy_percent, 0), 1)}%</td>
                  </tr>`
                )}
              </tbody>
            </table>
          </div>`
          : html`<p class="mon-muted">${t('mon.no_disk_io', 'No block device counters reported yet.')}</p>`
      }
    </section>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h3>${t('mon.zfs_arc_heading', 'ZFS ARC Cache')}</h3>
        ${
          arc.available
            ? html`<span class="mon-badge mon-badge-ok">${formatFixed(num(arc.hit_rate_pct, 0), 1)}% ${t('mon.hit_rate', 'hit rate')}</span>`
            : html`<span class="mon-pill">${t('mon.not_active', 'Not active')}</span>`
        }
      </div>
      ${
        arc.available
          ? html`<div class="mon-kpi-grid mon-kpi-compact">
            <div class="mon-mini-stat">
              <span class="mon-muted">${t('mon.arc_size', 'Current size')}</span>
              <strong>${fmtBytes(arc.size_bytes)}</strong>
            </div>
            <div class="mon-mini-stat">
              <span class="mon-muted">${t('mon.arc_max', 'Cap')}</span>
              <strong>${fmtBytes(arc.max_bytes)}</strong>
            </div>
            <div class="mon-mini-stat">
              <span class="mon-muted">${t('mon.arc_hits', 'Hits / Misses')}</span>
              <strong class="mon-mono">${formatNumber(num(arc.hits, 0))} / ${formatNumber(num(arc.misses, 0))}</strong>
            </div>
            ${
              arc.l2_present
                ? html`<div class="mon-mini-stat">
                  <span class="mon-muted">L2ARC</span>
                  <strong>${fmtBytes(arc.l2_size_bytes)} (${formatFixed(num(arc.l2_hit_rate_pct, 0), 1)}%)</strong>
                </div>`
                : ''
            }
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
        <h3>${t('mon.conns_restricted_title', 'Active Client Connections')}</h3>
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
      <span class="mon-muted">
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
      <button
        type="button"
        class="mon-btn"
        data-mon-action="refresh-conns"
        ${_loadingConns ? raw('disabled') : raw('')}
        title="${t('mon.refresh_conns', 'Refresh active client sessions')}"
      >
        ${t('mon.refresh', 'Refresh')}
      </button>
    </div>

    <section class="mon-panel">
      <div class="mon-panel-head">
        <h3>${t('mon.smb_heading', 'SMB File Sharing Sessions')}</h3>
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
            ? html`<div class="mon-table-wrap">
              <table class="mon-table">
                <thead>
                  <tr>
                    <th>${t('mon.col_user', 'User')}</th>
                    <th>${t('mon.col_client', 'Client')}</th>
                    <th>${t('mon.col_protocol', 'Protocol')}</th>
                    <th>${t('mon.col_shares', 'Shares')}</th>
                    ${caps.can_disconnect_smb ? html`<th>${t('mon.col_action', 'Action')}</th>` : ''}
                  </tr>
                </thead>
                <tbody>
                  ${smbSessions.map(
                    (sess) => html`<tr>
                      <td class="mon-proc-name">${sess.username || sess.user || '—'}</td>
                      <td class="mon-mono">${sess.client_ip || sess.remote_machine || sess.hostname || sess.ip || '—'}</td>
                      <td class="mon-mono">${sess.protocol_version || sess.protocol || 'SMB'}</td>
                      <td>${Array.isArray(sess.shares) ? sess.shares.join(', ') : sess.share || '—'}</td>
                      ${
                        caps.can_disconnect_smb
                          ? html`<td>
                            <button
                              type="button"
                              class="mon-btn mon-btn-danger"
                              data-mon-disconnect="${sess.pid}"
                              ${_busy ? raw('disabled') : raw('')}
                              title="${t('mon.disconnect_title', 'Disconnect this SMB client session')}"
                            >
                              ${t('mon.disconnect', 'Disconnect')}
                            </button>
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
        <h3>${t('mon.nfs_heading', 'NFS Clients & Mounts')}</h3>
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
            ? html`<div class="mon-table-wrap">
              <table class="mon-table">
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
                      <td class="mon-mono">${c.address || c.client || c.id || '—'}</td>
                      <td>${c.protocol || t('mon.nfsv4', 'NFSv4')}</td>
                      <td class="mon-mono">${c.status || c.name || 'active'}</td>
                    </tr>`
                  )}
                  ${nfsV3.map(
                    (m) => html`<tr>
                      <td class="mon-mono">${m.host || m.client || '—'}</td>
                      <td>${t('mon.nfsv3', 'NFSv3')}</td>
                      <td class="mon-mono">${m.path || m.export || '—'}</td>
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
      aria-selected="${_tab === id ? 'true' : 'false'}"
      tabindex="${_tab === id ? '0' : '-1'}"
    >
      ${label}
    </button>`
  )}`;
}

function renderPanel() {
  const panel = document.getElementById('mon-panel-root');
  if (!panel) return;
  const prevScroll = panel.scrollTop;
  panel.setAttribute('aria-labelledby', `mon-tab-${_tab}`);

  let content;
  if (_errorMsg) {
    content = html`<div class="mon-error" role="alert">
      <span>${_errorMsg}</span>
      <button type="button" class="mon-btn" data-mon-action="retry">${t('mon.retry', 'Retry')}</button>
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
}

function renderBody() {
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
        <div id="mon-tabs-bar" class="mon-tabs" role="tablist" aria-label="${t('mon.tabs_label', 'Monitor sections')}"></div>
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

  bindEvents(win);
  return win;
}

export function closeMonitorApp() {
  if (_unsubStats) {
    _unsubStats();
    _unsubStats = null;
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
