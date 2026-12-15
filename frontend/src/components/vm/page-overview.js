/**
 * A machine's Overview as its board (VMDetail): on the left its live screen (a fresh picture every five
 * seconds while the page shows it), the facts in two columns and the other ways in; on the right the
 * usage graphs (processor, memory held, disk, network over 1 h / 24 h / 7 days: usage.js) and the snapshots as a
 * timeline from "You are here", with Take a snapshot and Go back here. Nothing here is a dialog over
 * the page; Go back asks first, as the Snapshots section does.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { formatNumber } from '../../format.js';
import { vmState } from './state.js';
import { connectItems, hasScreen, osHue, osLetter } from './card.js';
import { agentInstallLines } from './details.js';
import { usageHtml } from './usage.js';
import { snapshotList } from './power.js';
import { askRevert, snapKind } from './snapshot-words.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { whenShort } from './library.js';
import { agentOf, autostartOf, isRunning, lastError, networkOf, shownIp, stateBadge } from './words.js';

export { usageHtml };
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

/** The disk in words: "41 of 128 GB used" while the server read what it takes (only while the
 *  machine runs: vm_view.disk_used), else its size. */
export function diskWords(vm) {
  if (vm?.disk_size_gb == null) return '—';
  const used = Number(vm.disk_used_bytes);
  if (!vm.disk_used_bytes || !Number.isFinite(used)) return t('vmcv.gb', '{gb} GB', { gb: vm.disk_size_gb });
  const gb = used / 1024 ** 3;
  return t('vmcv.disk_used', '{used} of {size} GB used', {
    used: formatNumber(gb, { maximumFractionDigits: gb >= 10 ? 0 : 1 }),
    size: vm.disk_size_gb,
  });
}

/** Whole gigabytes for the Disk fact's actions ("Free 6 GB"). */
export const wholeGb = (bytes) => formatNumber(Math.max(1, Math.round(Number(bytes) / 1024 ** 3)));

/** The Disk fact's action: "Free 6 GB" when the server found that much its disk would give back (read
 *  when it last stopped: vm_compact), or the copy kept from the last time while it is there. */
export function diskAct(vm, manage = mayManageVms()) {
  if (!manage) return '';
  const kept = vm?.compact_kept;
  if (kept)
    return html`<button type="button" class="vmx-link" data-act="free-kept">${t('vmfree.kept_link', 'Kept copy: {gb} GB', { gb: wholeGb(kept.bytes) })}</button>`;
  const n = Number(vm?.reclaim?.bytes);
  if (!Number.isFinite(n) || n < 1024 ** 3) return '';
  // snapshots hold the space (a backup plan keeps them): it comes back only when they expire, so the
  // action makes the disk smaller without promising the space now (A11-REL-15)
  const said = vm.reclaim.held
    ? t('vmfree.link_held', 'Make its disk smaller')
    : t('vmfree.link', 'Free {gb} GB', { gb: wholeGb(n) });
  return html`<button type="button" class="vmx-link" data-act="free-space">${said}</button>`;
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
    { k: t('vmcv.disk_fact', 'Disk'), v: diskWords(vm), act: diskAct(vm, manage) },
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
        ? html`<button type="button" class="vmx-link" data-go="settings">${t('vmcv.change', 'Change')}</button>`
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

function cadenceWords(c) {
  if (c === 'hourly') return t('vmcv.cad_hourly', 'hourly');
  if (c === 'weekly') return t('vmcv.cad_weekly', 'weekly');
  return t('vmcv.cad_daily', 'daily');
}

const LOCK = raw(
  '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>'
);

/** True for a snapshot someone took by hand: the schedule's clean-up removes only its own
 *  ("auto-" names, backend/services/vm_snapshots.py AUTO_PREFIX), so this one is kept. */
export const keptSnap = (s) => !!s?.name && !String(s.name).startsWith('auto-');

/** The "Kept" mark of a snapshot the automatic clean-up skips. */
function keptHtml(s) {
  if (!keptSnap(s)) return '';
  const why = t('vmcv.kept_why', 'Kept: automatic clean-up skips it');
  return html`<span class="vmov-kept" title="${why}"><span class="vmx-sr">${why}</span>${LOCK}<span aria-hidden="true">${t('vmcv.kept_snap', 'Kept')}</span></span>`;
}

/** The snapshots as a timeline: "You are here", then the newest few with Go back here; the ones
 *  taken by hand carry "Kept" (the automatic clean-up skips them). */
export function timelineHtml(vm, snaps, schedule, manage = mayManageVms()) {
  const auto =
    schedule && schedule.enabled
      ? t('vmcv.snap_auto', 'Automatic: {cadence}, keep {keep}', {
          cadence: cadenceWords(schedule.cadence),
          keep: schedule.keep ?? '—',
        })
      : t('vmcv.snap_manual', 'No automatic snapshots');
  const rows = (snaps || []).slice(0, 4);
  // a small tile in the machine's colour beside each point (the board's thumbnails; no picture is read)
  const thumb = html`<span class="vmov-thumb" data-hue="${osHue(vm)}" aria-hidden="true"></span>`;
  return html`<section class="vmov-snaps" aria-labelledby="vmov-snaps-h">
    <div class="vmov-h"><h3 id="vmov-snaps-h">${t('vm.snapshots', 'Snapshots')}</h3><span class="vmx-muted">${auto}</span>
      ${manage ? html`<button type="button" class="btn-pill-toggle is-small" data-go="snapshots" data-then="take">${t('vm.take_snapshot', 'Take a snapshot')}</button>` : ''}</div>
    <ol class="vmov-line">
      <li class="is-now"><span class="vmov-node" aria-hidden="true"></span>${thumb}<span class="vmov-snap-t"><strong>${t('vmcv.here', 'You are here')}</strong>
        <span class="vmx-muted">${isRunning(vm) ? t('vmcv.now_running', 'Now · running') : t('vmcv.now', 'Now')}</span></span></li>
      ${rows.map(
        (
          s
        ) => html`<li data-snap="${s.name}"><span class="vmov-node" aria-hidden="true"></span>${thumb}<span class="vmov-snap-t"><strong>${s.description || s.name}</strong>
          <span class="vmx-muted">${[s.date || whenShort(s.created_at), snapKind(s)].filter(Boolean).join(' · ')}</span></span>
          ${keptHtml(s)}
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

/** Whether nobody can see the picture now: a hidden tab, or the VM window closed or minimised (A11-PERF-3). */
export const previewUnseen = (/** @type {HTMLElement} */ img) =>
  Boolean(document.hidden || img.closest('.window-minimized'));

/** A fresh picture of the machine's screen now and every five seconds while the page shows it; none
 *  is asked for while nobody can see it, so the machine is not made to take one for nothing. */
export function startPreview(root) {
  stopPreview();
  const img = /** @type {HTMLImageElement | null} */ (root.querySelector('img[data-vm-preview]'));
  if (!img) return;
  const id = img.dataset.vmPreview || '';
  if (!img.dataset.wired) {
    img.dataset.wired = '1'; // a page shown again starts the picture again, without a second pair of listeners
    img.addEventListener('load', () => (img.hidden = false));
    img.addEventListener('error', () => (img.hidden = true));
  }
  const shoot = () => {
    if (!img.isConnected) return stopPreview();
    if (previewUnseen(img)) return;
    img.src = signedUrl(`/api/vms/${encodeURIComponent(id)}/screenshot?t=${Date.now()}`);
  };
  shoot();
  _preview = /** @type {any} */ (setInterval(shoot, PREVIEW_EVERY_MS));
}

/** True while the live screen refreshes (for tests). */
export const previewRunning = () => !!_preview;
