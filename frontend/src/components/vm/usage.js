/**
 * A machine's Usage as its board (VMDetail): processor, memory held, disk and network, each with the
 * reading now and a graph over the chosen range (1 h, 24 h or 7 days). The ranges come from the
 * server (GET /api/vms/{id}/usage, kept on the system disk, not a pool); until it answers, processor
 * and memory draw the last ten minutes this window measured. Network is measured only on the home
 * network: the private network has no device of its own to count.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { formatFixed } from '../../format.js';
import { historyOf } from './live.js';
import { sparkPoints } from './details.js';
import { liveStats, networkOf } from './words.js';

export const RANGES = ['1h', '24h', '7d'];
export const USAGE_EVERY_MS = 60_000;

/** The range chosen and what the server answered for it (one machine's page at a time). */
export const usageView = {
  range: '1h',
  id: '',
  /** @type {any} */
  data: null,
  at: 0,
};

function rangeLabel(r) {
  return { '1h': t('vmcv.r_1h', '1 h'), '24h': t('vmcv.r_24h', '24 h'), '7d': t('actv.when_week', '7 days') }[r];
}

/** Numbers as a graph's 0–100: percentages as they are, rates against the highest in the range. */
function scaled(values, rate) {
  const v = (values || []).map((n) => (typeof n === 'number' ? n : null));
  if (!v.some((n) => n !== null)) return [];
  const filled = v.map((n) => n ?? 0);
  if (!rate) return filled;
  const top = Math.max(...filled);
  return filled.map((n) => (top > 0 ? (n / top) * 100 : 0));
}

/** "3.2 MB/s" for bytes a second. */
export function diskRate(bps) {
  if (typeof bps !== 'number') return '—';
  if (bps >= 1e6) return t('vmcv.mbs', '{n} MB/s', { n: formatFixed(bps / 1e6, 1) });
  return t('vmcv.kbs', '{n} kB/s', { n: formatFixed(bps / 1e3, 0) });
}

/** Megabits a second, as networks are counted ("1.4"). */
const mbit = (bps) => formatFixed((Number(bps) || 0) * 8e-6, 1);

function card(label, now, sub, values, cls) {
  const pts = sparkPoints(values, 120, 32);
  return html`<figure class="vmov-use ${cls}">
    <figcaption><span>${label}</span><strong>${now}</strong></figcaption>
    <span class="vmov-use-sub">${sub}</span>
    ${
      pts
        ? raw(
            `<svg viewBox="0 0 120 32" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(label)}"><polygon points="0,32 ${pts} 120,32" class="vmov-area"/><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`
          )
        : html`<p class="vmx-graph-empty">${t('vmx.graph_wait', 'The graph fills in while the machine runs and this window is open.')}</p>`
    }
  </figure>`;
}

/** The four cards and the range switch, for the machine's readings now and the range read last. */
export function usageHtml(vm) {
  const s = liveStats(vm);
  const st = s ? vm.stats || {} : {};
  const mine = usageView.id === vm.id && usageView.data?.range === usageView.range ? usageView.data : null;
  const live = historyOf(vm.id);
  const series = (k, fallback) => (mine && mine[k]?.some((n) => typeof n === 'number') ? mine[k] : fallback);
  const cpu = s ? `${s.cpu}%` : '—';
  const held = s ? t('vmcv.gb', '{gb} GB', { gb: formatFixed((Number(vm.ram_gb) || 0) * (s.ram / 100), 1) }) : '—';
  const nat = networkOf(vm).mode === 'nat';
  const down = typeof st.net_down_bps === 'number' ? st.net_down_bps : null;
  const up = typeof st.net_up_bps === 'number' ? st.net_up_bps : null;
  const net = down !== null && up !== null ? t('vmcv.mbits', '{n} Mb/s', { n: mbit(down + up) }) : '—';
  let netSub = t('vmcv.net_sub', 'down {down} · up {up}', { down: mbit(down), up: mbit(up) });
  if (nat) netSub = t('vmcv.net_private', 'Not measured on the private network');
  else if (down === null) netSub = t('vmcv.net_wait', 'Measured while it runs');
  const merged = (k) => {
    const a = series(k, []);
    if (k !== 'net') return a;
    const d = series('down', []);
    const u = series('up', []);
    return d.map((n, i) => (typeof n === 'number' || typeof u[i] === 'number' ? (n || 0) + (u[i] || 0) : null));
  };
  return html`<section class="vmov-usage" aria-labelledby="vmov-usage-h">
    <div class="vmov-h"><h3 id="vmov-usage-h">${t('vmcv.usage', 'Usage')}</h3><span class="vmx-muted">${t('vmcv.usage_kept', 'Kept on the system disk, not your pools')}</span>
      <div class="vmov-range" role="group" aria-label="${t('vmcv.range', 'Range')}" data-i18n-aria-label="vmcv.range">
        ${RANGES.map(
          (r) =>
            html`<button type="button" class="vmov-range-btn" data-range="${r}" aria-pressed="${r === usageView.range ? 'true' : 'false'}">${rangeLabel(r)}</button>`
        )}
      </div></div>
    <div class="vmov-uses">
      ${card(t('vmx.cpu', 'Processor'), cpu, t('vmcv.of_cpus', 'of {n} CPU', { n: Number(vm.vcpus) || 1 }), scaled(series('cpu', live.cpu), false), 'is-cpu')}
      ${card(t('vmcv.ram_held', 'Memory held'), held, t('vmcv.of_given', 'of {gb} GB given to it', { gb: vm.ram_gb ?? '—' }), scaled(series('ram', live.ram), false), 'is-ram')}
      ${card(t('vm.disk', 'Disk'), diskRate(st.disk_bps), t('vmcv.disk_sub', 'reading and writing'), scaled(merged('disk'), true), 'is-disk')}
      ${card(t('vme.s_network', 'Network'), nat ? '—' : net, netSub, nat ? [] : scaled(merged('net'), true), 'is-net')}
    </div>
  </section>`;
}

/**
 * Reads the chosen range for the machine (again once a minute at most, or when the range changes),
 * then calls `drawn` to redraw the cards. A refused or failed read keeps what was shown.
 * @param {any} vm
 * @param {() => void} drawn
 * @param {boolean} [force]
 */
export async function loadUsage(vm, drawn, force = false) {
  const range = usageView.range;
  const fresh = usageView.id === vm.id && usageView.data?.range === range && Date.now() - usageView.at < USAGE_EVERY_MS;
  if (fresh && !force) return false;
  if (usageView.id !== vm.id) usageView.data = null;
  usageView.id = vm.id;
  usageView.at = Date.now();
  const got = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/usage?range=${range}`).catch(() => null);
  if (!got || got.range !== usageView.range || usageView.id !== vm.id) return false;
  usageView.data = got;
  drawn();
  return true;
}

/** For tests: back to 1 h and nothing read. */
export function resetUsageForTesting() {
  Object.assign(usageView, { range: '1h', id: '', data: null, at: 0 });
}
