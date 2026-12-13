/**
 * A machine's Overview as its board (VMDetail): on the left its live screen (a fresh picture every five
 * seconds while the page shows it), the facts in two columns and the other ways in; on the right the
 * usage graphs (processor, memory held) from the server's last readings and the snapshots as a
 * timeline from "You are here", with Take a snapshot and Go back here. Nothing here is a dialog over
 * the page; Go back asks first, as the Snapshots section does.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { formatFixed } from '../../format.js';
import { vmState } from './state.js';
import { historyOf } from './live.js';
import { connectItems, hasScreen, osHue, osLetter } from './card.js';
import { agentInstallLines, sparkPoints } from './details.js';
import { snapshotList } from './power.js';
import { askRevert, snapKind } from './snapshot-words.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { whenShort } from './library.js';
import { agentOf, autostartOf, isRunning, lastError, liveStats, networkOf, shownIp, stateBadge } from './words.js';

export const PREVIEW_EVERY_MS = 5_000;
const CONSOLE_WAYS = new Set(['screen-window', 'serial']);
let _preview = 0;

/** The short words of a way in, as the board's pills say them. */
function wayLabel(item) {
  return (
    {
      'screen-window': t('vmcv.way_window', 'Own window'),
      serial: t('vmx.c_serial', 'Text console'),
      web: t('vmcv.way_web', 'Web page'),
      rdp: t('vmcv.way_rdp', 'Remote desktop'),
      ssh: t('vmcv.way_ssh', 'Copy SSH command'),
      all: t('vmcv.way_all', 'All ways…'),
    }[item.cmd] || item.label
  );
}

/** The ways in shown as pills: the screen is the main button and the address has its own Copy. */
export function waysIn(vm, console_ = mayOpenConsole()) {
  return connectItems(vm).filter(
    (i) => i.cmd !== 'screen' && i.cmd !== 'copy-ip' && (console_ || !CONSOLE_WAYS.has(i.cmd))
  );
}

function screenHtml(vm) {
  const live = isRunning(vm) && hasScreen(vm);
  const console_ = mayOpenConsole();
  return html`<div class="vmov-screen" data-live-screen="${live ? '1' : '0'}">
    <span class="vmx-screen-mark" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
    ${live ? html`<img class="vmov-shot" data-vm-preview="${vm.id}" alt="${t('vmx.thumb_alt', 'The screen of {name}', { name: vm.name })}" hidden />` : ''}
    ${
      live
        ? html`<span class="vmx-pill"><span class="vmx-dot is-live" aria-hidden="true"></span>${t('vmcv.live', 'Live · every 5 s')}</span>`
        : html`<span class="vmx-pill" data-tone="${stateBadge(vm).tone}"><span class="vmx-dot" aria-hidden="true"></span>${stateBadge(vm).text}</span>`
    }
    ${
      live && console_
        ? html`<button type="button" class="vmov-open" data-act="screen"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>${t('vmcv.open_screen', 'Open screen')}</button>`
        : ''
    }
  </div>`;
}

/** The facts in two columns: where to reach it, its system, guest tools, disk, last backup, start. */
export function factGridHtml(vm, lastBackup = '') {
  const ip = shownIp(vm);
  const agent = agentOf(vm);
  const auto = autostartOf(vm);
  const manage = mayManageVms();
  const nat = networkOf(vm).mode === 'nat';
  let tools = t('vmcv.tools_later', 'Shown while it runs');
  if (isRunning(vm) && agent?.connected) tools = t('vmcv.tools_on', 'Installed · copy-paste and resize work');
  else if (isRunning(vm)) tools = t('vmcv.tools_off', 'Not running inside');
  const facts = [
    {
      k: nat ? t('vmcv.addr_private', 'Address on the private network') : t('vmcv.addr', 'Address on your network'),
      v: ip || '—',
      mono: true,
      act: ip ? html`<button type="button" class="vmx-link" data-act="copy-ip">${t('vmcv.copy', 'Copy')}</button>` : '',
    },
    { k: t('vmcv.system', 'System'), v: vm.description || t('vmm.appliance', 'Virtual machine') },
    { k: t('vmx.agent_title', 'Guest tools'), v: tools },
    {
      k: t('vmcv.disk', 'Disk size'),
      v: vm.disk_size_gb != null ? t('vmcv.gb', '{gb} GB', { gb: vm.disk_size_gb }) : '—',
    },
    {
      k: t('vmcv.last_backup_k', 'Last backup'),
      v: lastBackup || t('vmcv.none_yet', 'None yet'),
      act:
        !lastBackup && manage
          ? html`<button type="button" class="vmx-link" data-act="backups">${t('vmcv.set_up', 'Set up')}</button>`
          : '',
    },
    {
      k: t('vmx.f_auto', 'Starts with the NAS'),
      v: auto.on ? t('vmcv.auto_on', 'Yes, number {order}', { order: auto.order }) : t('vmx.auto_no', 'No'),
      act: manage
        ? html`<button type="button" class="vmx-link" data-act="edit">${t('vmcv.change', 'Change')}</button>`
        : '',
    },
  ];
  return html`<dl class="vmov-facts">${facts.map(
    (f) => html`<div><dt>${f.k}</dt><dd><span class="${f.mono ? 'is-mono' : ''}">${f.v}</span>${f.act || ''}</dd></div>`
  )}</dl>`;
}

/** The guest tools' install commands, folded, when they do not run inside. */
function toolsHowHtml(vm) {
  const agent = agentOf(vm);
  if (!isRunning(vm) || agent?.connected) return '';
  return html`<details class="vmov-how"><summary>${t('vmcv.tools_how', 'How to install the guest tools')}</summary>
    <p>${t('vmx.agent_missing', 'The guest tools are not running inside. Install them for clean shutdowns, consistent snapshots and a shared clipboard:')}</p>
    <ul class="vmx-cmds">${agentInstallLines(vm).map((line) => html`<li><code translate="no">${line}</code></li>`)}</ul></details>`;
}

/** One usage card: its name, the reading now, what it is out of, and the sparkline. */
function usageCard(label, now, sub, values, cls) {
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

/** Processor and memory held, from the server's last readings (seeded on open, so never empty). */
export function usageHtml(vm) {
  const h = historyOf(vm.id);
  const s = liveStats(vm);
  const cpu = s ? `${s.cpu}%` : '—';
  const held = s ? t('vmcv.gb', '{gb} GB', { gb: formatFixed((Number(vm.ram_gb) || 0) * (s.ram / 100), 1) }) : '—';
  return html`<section class="vmov-usage" aria-labelledby="vmov-usage-h">
    <div class="vmov-h"><h3 id="vmov-usage-h">${t('vmcv.usage', 'Usage')}</h3><span class="vmx-muted">${t('vmcv.usage_span', 'The last ten minutes')}</span></div>
    <div class="vmov-uses">
      ${usageCard(t('vmx.cpu', 'Processor'), cpu, t('vmcv.of_cpus', 'of {n} CPU', { n: Number(vm.vcpus) || 1 }), h.cpu, 'is-cpu')}
      ${usageCard(t('vmcv.ram_held', 'Memory held'), held, t('vmcv.of_given', 'of {gb} GB given to it', { gb: vm.ram_gb ?? '—' }), h.ram, 'is-ram')}
    </div>
  </section>`;
}

function cadenceWords(c) {
  if (c === 'hourly') return t('vmcv.cad_hourly', 'hourly');
  if (c === 'weekly') return t('vmcv.cad_weekly', 'weekly');
  return t('vmcv.cad_daily', 'daily');
}

/** The snapshots as a timeline: "You are here", then the newest few with Go back here. */
export function timelineHtml(vm, snaps, schedule, manage = mayManageVms()) {
  const auto =
    schedule && schedule.enabled
      ? t('vmcv.snap_auto', 'Automatic: {cadence}, keep {keep}', {
          cadence: cadenceWords(schedule.cadence),
          keep: schedule.keep ?? '—',
        })
      : t('vmcv.snap_manual', 'No automatic snapshots');
  const rows = (snaps || []).slice(0, 4);
  return html`<section class="vmov-snaps" aria-labelledby="vmov-snaps-h">
    <div class="vmov-h"><h3 id="vmov-snaps-h">${t('vm.snapshots', 'Snapshots')}</h3><span class="vmx-muted">${auto}</span>
      ${manage ? html`<button type="button" class="btn-pill-toggle is-small" data-go="snapshots" data-then="take">${t('vm.take_snapshot', 'Take a snapshot')}</button>` : ''}</div>
    <ol class="vmov-line">
      <li class="is-now"><span class="vmov-node" aria-hidden="true"></span><span class="vmov-snap-t"><strong>${t('vmcv.here', 'You are here')}</strong>
        <span class="vmx-muted">${isRunning(vm) ? t('vmcv.now_running', 'Now · running') : t('vmcv.now', 'Now')}</span></span></li>
      ${rows.map(
        (
          s
        ) => html`<li data-snap="${s.name}"><span class="vmov-node" aria-hidden="true"></span><span class="vmov-snap-t"><strong>${s.description || s.name}</strong>
          <span class="vmx-muted">${[s.date || whenShort(s.created_at), snapKind(s)].filter(Boolean).join(' · ')}</span></span>
          ${manage ? html`<button type="button" class="vmx-link" data-snap-back>${t('vmcv.go_back', 'Go back here…')}</button>` : ''}</li>`
      )}
    </ol>
    ${rows.length ? '' : html`<p class="vmx-muted">${t('vmcv.no_snaps', 'No snapshots yet.')}</p>`}
    <p class="vmx-hint vmov-note">${t('vmcv.snap_note', 'A snapshot lives on the same disk, so it is not a backup. Going back asks to save “now” first.')}</p>
  </section>`;
}

/** The Overview's markup. `extra` carries what the page read for it: the snapshots, the schedule and
 *  the last backup in words. */
export function overviewBoardHtml(vm, extra = {}) {
  const ways = waysIn(vm);
  const err = lastError(vm);
  return html`<div class="vmov">
    <div class="vmov-left">
      ${screenHtml(vm)}
      ${
        err
          ? html`<div class="vmx-crash" role="note"><span class="vmx-crash-text">${err.text}</span>
        <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="why">${t('vmx.why', 'Why it stopped')}</button></div>`
          : ''
      }
      ${factGridHtml(vm, extra.lastBackup || '')}
      ${toolsHowHtml(vm)}
      ${
        ways.length
          ? html`<div class="vmov-ways"><span class="vmx-muted">${t('vmpg.ways_in', 'Other ways in')}</span>
          ${ways.map((w) => html`<button type="button" class="btn-pill-toggle is-small" data-act="${w.cmd}" title="${w.hint || w.label}">${wayLabel(w)}</button>`)}</div>`
          : ''
      }
    </div>
    <div class="vmov-right">
      ${usageHtml(vm)}
      ${timelineHtml(vm, extra.snaps || [], extra.schedule || null)}
    </div>
  </div>`;
}

/** Reads what the Overview shows beyond the record: the snapshots and their schedule. */
export async function overviewExtra(vm) {
  const id = encodeURIComponent(vm.id);
  const [snaps, schedule] = await Promise.all([
    api
      .get(`/api/vms/${id}/snapshots`)
      .then(snapshotList)
      .catch(() => []),
    api.get(`/api/vms/${id}/snapshot-schedule`).catch(() => null),
  ]);
  const at = vmState.backups?.last.get(String(vm.id));
  return { snaps, schedule, lastBackup: at ? whenShort(at) : '' };
}

/** Wires Go back here on the timeline (asks first, as the Snapshots section does). */
export function bindTimeline(root, vm, after) {
  root.querySelectorAll('[data-snap-back]').forEach((btn) =>
    btn.addEventListener('click', () => {
      const name = /** @type {HTMLElement | null} */ (btn.closest('[data-snap]'))?.dataset.snap || '';
      if (name) askRevert(vm, { name }, after);
    })
  );
}

/** Stops the live screen of the open page. */
export function stopPreview() {
  if (_preview) clearInterval(_preview);
  _preview = 0;
}

/** A fresh picture of the machine's screen now and every five seconds while the page shows it. */
export function startPreview(root) {
  stopPreview();
  const img = /** @type {HTMLImageElement | null} */ (root.querySelector('img[data-vm-preview]'));
  if (!img) return;
  const id = img.dataset.vmPreview || '';
  img.addEventListener('load', () => (img.hidden = false));
  img.addEventListener('error', () => (img.hidden = true));
  const shoot = () => {
    if (!img.isConnected) return stopPreview();
    img.src = signedUrl(`/api/vms/${encodeURIComponent(id)}/screenshot?t=${Date.now()}`);
  };
  shoot();
  _preview = /** @type {any} */ (setInterval(shoot, PREVIEW_EVERY_MS));
}

/** True while the live screen refreshes (for tests). */
export const previewRunning = () => !!_preview;
