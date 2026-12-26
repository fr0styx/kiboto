/**
 * A machine's details (VM rebuild): live graphs of its processor and memory over the last ten
 * minutes, the guest tools panel (installed or how to install them), and how it starts and
 * connects, in words.
 */
import { html, raw } from '../../html.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { api } from '../../api.js';
import { keepFull, vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { historyOf, LIST_EVERY_MS } from './live.js';
import {
  agentOf,
  autostartOf,
  bootOf,
  bootPlace,
  isRunning,
  isWindows,
  liveStats,
  networkWords,
  shownIp,
  stateBadge,
  uptimeWords,
} from './words.js';

/** The points of a sparkline over 0..100 in a 120 x 32 box. */
export function sparkPoints(values, w = 120, h = 32) {
  const v = (values || []).filter((n) => typeof n === 'number');
  if (v.length < 2) return '';
  const step = w / (v.length - 1);
  return v
    .map(
      (n, i) =>
        `${Math.round(i * step * 10) / 10},${Math.round((h - (Math.max(0, Math.min(100, n)) / 100) * h) * 10) / 10}`
    )
    .join(' ');
}

export function graphHtml(label, values, cls) {
  const pts = sparkPoints(values);
  const now = values.length ? `${Math.round(values[values.length - 1])}%` : '—';
  return html`<figure class="vmx-graph ${cls}">
    <figcaption><span>${label}</span><strong>${now}</strong></figcaption>
    ${
      pts
        ? raw(
            `<svg viewBox="0 0 120 32" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(label)}"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`
          )
        : html`<p class="vmx-graph-empty">${t('vmx.graph_wait', 'The graph fills in while the machine runs and this window is open.')}</p>`
    }
  </figure>`;
}

/** The commands that install the guest tools, per system. */
export function agentInstallLines(vm) {
  if (isWindows(vm)) {
    return [t('vmx.agent_win', 'Open the driver disc inside Windows and run virtio-win-guest-tools.exe.')];
  }
  return [
    `Debian / Ubuntu: sudo apt install qemu-guest-agent`,
    `Fedora: sudo dnf install qemu-guest-agent`,
    `Alpine: apk add qemu-guest-agent`,
  ];
}

/** The guest tools panel. */
export function agentPanelHtml(vm) {
  const agent = agentOf(vm);
  if (!isRunning(vm)) {
    return html`<section class="vmx-panel"><h4>${t('vmx.agent_title', 'Guest tools')}</h4>
      <p>${t('vmx.agent_stopped', 'Start the machine to see whether its guest tools run.')}</p></section>`;
  }
  if (agent?.connected) {
    return html`<section class="vmx-panel is-ok"><h4>${t('vmx.agent_title', 'Guest tools')}</h4>
      <p><span class="kb-tag kb-tag--ok">${t('vmx.agent_on', 'Guest tools installed')}</span>
        ${agent.version ? html`<span class="vmx-muted">${t('vmx.agent_version', 'version {v}', { v: agent.version })}</span>` : ''}</p>
      <p>${t('vmx.agent_can', 'Kiboto can shut it down cleanly, pause its disk writes for consistent snapshots and backups, and share the clipboard with the console.')}</p></section>`;
  }
  return html`<section class="vmx-panel is-warn"><h4>${t('vmx.agent_title', 'Guest tools')}</h4>
    <p>${t('vmx.agent_missing', 'The guest tools are not running inside. Install them for clean shutdowns, consistent snapshots and a shared clipboard:')}</p>
    <ul class="vmx-cmds">${agentInstallLines(vm).map((line) => html`<li><code translate="no">${line}</code></li>`)}</ul></section>`;
}

export function factsHtml(vm) {
  const badge = stateBadge(vm);
  const net = networkWords(vm);
  const boot = bootOf(vm);
  const auto = autostartOf(vm);
  const ip = shownIp(vm);
  const s = liveStats(vm);
  const rows = [
    [t('vmx.f_state', 'State'), badge.text],
    [t('vmx.f_start', 'Starts from'), bootPlace(vm)],
    [t('vmx.f_network', 'Network'), net.warn ? `${net.text}. ${net.warn}` : net.text],
    ip ? [t('vmx.f_address', 'Address'), ip] : null,
    s && s.uptime != null ? [t('vmx.f_up', 'Running for'), uptimeWords(s.uptime)] : null,
    boot.secureBoot === null
      ? null
      : [t('vmx.f_secure', 'Secure Boot'), boot.secureBoot ? t('vsched.on', 'On') : t('vsched.off', 'Off')],
    [
      t('vmx.f_auto', 'Starts with this Kiboto'),
      auto.on
        ? t('vmx.auto_yes', 'Yes, number {order}, then waits {delay} s', { order: auto.order, delay: auto.delay })
        : t('vmx.auto_no', 'No'),
    ],
  ].filter(Boolean);
  return html`<dl class="vmx-facts-list">${rows.map((r) => html`<div><dt>${r[0]}</dt><dd>${r[1]}</dd></div>`)}</dl>`;
}

/** Opens the details dialog for a machine, from its full record read just now (the list may hold
 *  only the light refresh's fields); the list's record when that read fails (nothing is saved here). */
export async function openVmDetails(vmId) {
  const got = await api.get(`/api/vms/${vmId}`).catch(() => null);
  if (got?.id === vmId) keepFull(got);
  const find = () => vmState.list.find((v) => v.id === vmId) || { id: vmId, name: vmId };
  const render = () => {
    const vm = find();
    const h = historyOf(vmId);
    return html`<div class="vmx-graphs">${graphHtml(t('vmx.cpu', 'Processor'), h.cpu, 'is-cpu')}${graphHtml(t('vm.memory', 'Memory'), h.ram, 'is-ram')}</div>
      ${factsHtml(vm)} ${agentPanelHtml(vm)}`;
  };
  const vm = find();
  const initial = render();
  let lastHtml = String(initial);
  let timer = null;
  const { modal } = openVmDialog({
    id: 'modal-vm-details',
    title: t('vmx.details_title', '{name}: details', { name: vm.name }),
    body: html`<div class="vmx-details">${initial}</div>`,
    wide: true,
    onClose: () => clearInterval(timer),
  });
  timer = setInterval(() => {
    if (!document.body.contains(modal)) return clearInterval(timer);
    if (document.hidden || document.body?.classList?.contains('kb-window-interacting')) return;
    const box = modal.querySelector('.vmx-details');
    if (!box) return;
    const next = String(render());
    if (next !== lastHtml) {
      lastHtml = next;
      box.innerHTML = next;
    }
  }, LIST_EVERY_MS);
  modal.addEventListener('click', async (e) => {
    const code = /** @type {HTMLElement} */ (e.target).closest('code');
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code.textContent.replace(/^[^:]*:\s*/, ''));
      showToast(t('vmx.copied', 'Copied.'), 'info');
    } catch {
      // selecting the text by hand still works
    }
  });
  return modal;
}
