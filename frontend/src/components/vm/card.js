/**
 * One virtual machine's tile in the library (VMLibrary board): its screen (the live picture while it
 * runs, else its system's letter) with the state over it, the name with a short "⋯" (menu.js), the
 * system and its size, a mark when something needs a look, one line (address and uptime, or its last
 * backup) and one full-width button (Start, Open screen, Resume, See why and fix). Everything else is
 * on the machine's own page, which opens when the tile is clicked. An account that may only look
 * sees no button the server would refuse.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate, formatTime } from '../../format.js';
import { menuHtml } from './menu.js';
import { shuttingDownActionsHtml, isShuttingDown, isOff, isRestarting, restartingActionsHtml } from './power.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { slowNoteHtml } from './slow-mode.js';
import {
  agentOf,
  bootWords,
  isPaused,
  isRunning,
  isWindows,
  lastError,
  liveStats,
  networkOf,
  networkWords,
  shownIp,
  stateBadge,
  stoppedByItself,
  tpmWarning,
  uptimeWords,
} from './words.js';

const COPY_ICON = raw(
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
);

/** True when the machine has a screen to show (not a text-only machine). */
export const hasScreen = (vm) =>
  (vm?.video_adapter || vm?.display_adapter || 'virtio-gpu') !== 'none' &&
  !(vm?.pci_passthrough || []).some((d) => d?.primary); // a graphics card as its screen (vm_gpu): no picture here

/** The SSH command shown and copied: the server's (ssh_command: user@ address when the machine was
 *  made with a cloud-init user), at the address the machine has now; `ssh <address>` without one. No
 *  user is assumed. "" while it has no address. */
export function sshCommand(vm) {
  const ip = shownIp(vm);
  if (!ip) return '';
  const user = /^ssh ([^\s@]+)@\S+$/.exec(String(vm?.ssh_command || ''))?.[1];
  return user ? `ssh ${user}@${ip}` : `ssh ${ip}`;
}

/**
 * What the Connect menu offers for a machine; empty when there is nothing to connect to (it is not
 * running). Each item is a command the card's handler runs.
 * @returns {import('./menu.js').MenuItem[]}
 */
export function connectItems(vm) {
  if (!isRunning(vm)) return [];
  const ip = shownIp(vm);
  const items = [];
  if (hasScreen(vm)) {
    items.push({ cmd: 'screen', label: t('vmx.c_screen', 'Open the screen') });
    items.push({ cmd: 'screen-window', label: t('vmx.c_screen_window', 'Open the screen in its own window') });
  }
  if (!isWindows(vm)) items.push({ cmd: 'serial', label: t('vmx.c_serial', 'Text console') });
  // on the private network nothing at home reaches its address: no web page, SSH or RDP to offer
  if (ip && networkOf(vm).mode !== 'nat') {
    items.push({ cmd: 'web', label: t('vmx.c_web', 'Open its web page'), hint: `http://${ip}` });
    if (isWindows(vm))
      items.push({ cmd: 'rdp', label: t('vmx.c_rdp', 'Copy the remote desktop address'), hint: `${ip}:3389` });
    else items.push({ cmd: 'ssh', label: t('vmx.c_ssh', 'Copy the SSH command'), hint: sshCommand(vm) });
    items.push({ cmd: 'copy-ip', label: t('vmx.c_ip', 'Copy the address'), hint: ip });
  }
  items.push({ cmd: 'all', label: t('vmx.c_all', 'All ways to connect…') });
  return items;
}

/**
 * The short "⋯" menu: the power actions that are not the main button, copies, and Delete. Snapshots,
 * backups, devices, settings and the details are sections of the machine's page. An account that
 * may only look gets the ways to connect and nothing it would be refused.
 * @returns {import('./menu.js').MenuItem[]}
 */
export function moreItems(vm, manage = mayManageVms(), short = false) {
  const items = [];
  if (isRunning(vm)) items.push({ cmd: 'all', label: t('vmx.c_all', 'All ways to connect…') });
  if (!manage) return items;
  if (vm?.template) {
    // a template never starts: new machines are made from it (templates.js)
    items.push({ cmd: 'from-template', label: t('vmtpl.new_from', 'New machine from this template…') });
    items.push({ cmd: 'export', label: t('vmx.m_export', 'Export') });
    items.push(deleteItem(vm));
    return items;
  }
  if (isRunning(vm) && !isRestarting(vm)) {
    items.push({ cmd: 'restart', label: t('vmm.restart', 'Restart') });
    items.push({ cmd: 'stop', label: t('vmm.shutdown', 'Shut down') });
    items.push({ cmd: 'pause', label: t('vm.pause', 'Pause') });
    items.push({ cmd: 'copy-out', label: t('vmcp.menu', 'Copy files out…') });
  }
  if (isPaused(vm)) items.push({ cmd: 'stop', label: t('vmm.shutdown', 'Shut down') });
  if (isRunning(vm) || isRestarting(vm))
    items.push({ cmd: 'force_restart', label: t('vmpg.force_restart', 'Force restart'), danger: true });
  if (isRunning(vm) || isPaused(vm))
    items.push({ cmd: 'force_off', label: t('vmm.force_stop', 'Turn off now'), danger: true });
  if (isOff(vm)) {
    // the main button is "See why and fix" (stopped by itself, or short of memory): Start stays here
    if (stoppedByItself(vm) || short) items.unshift({ cmd: 'start', label: t('vm.start', 'Start') });
    items.push({ cmd: 'clone', label: t('vmx.m_clone', 'Make a copy') });
    items.push({ cmd: 'make-template', label: t('vmtpl.make', 'Make this a template…') });
    items.push({ cmd: 'export', label: t('vmx.m_export', 'Export') });
    // files come out through the guest tools of a running machine: the item says so (vmcopy)
    items.push({
      cmd: 'copy-out',
      label: t('vmcp.menu', 'Copy files out…'),
      hint: t('vmcp.menu_off', 'Start it first.'),
      disabled: true,
    });
    items.push(deleteItem(vm));
  } else {
    items.push({
      cmd: 'delete-why',
      label: t('vm.delete', 'Delete'),
      hint: t('vmpg.delete_off', 'Shut it down first.'),
      disabled: true,
    });
  }
  return items;
}

/** Delete, not while it is moved, restored, backed up or copied, or (a template) while linked
 *  machines use it: the item stays and says why (the server refuses too).
 *  @returns {import('./menu.js').MenuItem} */
function deleteItem(vm) {
  return vm.held
    ? { cmd: 'delete', label: t('vm.delete', 'Delete'), hint: String(vm.held), danger: true, disabled: true }
    : { cmd: 'delete', label: t('vm.delete', 'Delete'), danger: true };
}

/** Fields that change the card's layout. When none change, only the live numbers are patched, so
 *  an open menu, the focus and the screen picture survive the 10-second refresh. */
export function cardStructKey(vm, index) {
  const net = networkWords(vm);
  const err = lastError(vm);
  const agent = agentOf(vm);
  return [
    index,
    vm.state,
    vm.name,
    vm.description,
    vm.os_family,
    bootWords(vm),
    vm.iso_path,
    shownIp(vm),
    vm.vcpus,
    vm.ram_gb,
    vm.disk_size_gb,
    net.text,
    net.warn,
    err ? err.text : '',
    agent ? `${agent.connected}` : '',
    tpmWarning(vm),
    vm.turn_off_offered,
    !!vm.restarting,
    !!vm.restart_late,
    vm.held || '',
    !!vm.template,
    mayManageVms(),
    vm.acceleration,
    !!liveStats(vm),
    hasScreen(vm),
  ].join('|');
}

/** The letter on a machine's tile: the first letter of its system (description) or of its name. */
export function osLetter(vm) {
  const text = String(vm?.description || vm?.name || '?').trim();
  return (text.match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase();
}

/** A steady colour for a machine's letter, from its system's name (0-4, a token each in the sheet). */
export function osHue(vm) {
  const text = String(vm?.description || vm?.name || '').toLowerCase();
  let n = 0;
  for (const ch of text) n = (n * 31 + ch.charCodeAt(0)) % 997;
  return n % 5;
}

/** "2 CPU · 4 GB": the machine's size, short (CPU as a unit, like GB). */
export function sizeShort(vm) {
  return t('vmcv.size', '{cpus} CPU · {gb} GB', { cpus: Number(vm.vcpus) || 1, gb: vm.ram_gb ?? '—' });
}

/**
 * Memory the machine needs to start that the NAS cannot give now ("Needs 10 GB · 8 GB free"), or ''.
 * Only for a machine that is off, and only when the server sent the free room.
 * @param {any} vm
 * @param {any} [mem] the host's memory figures (telemetry memory_budget)
 */
export function roomProblem(vm, mem) {
  const free = typeof mem?.safe_headroom_gb === 'number' ? mem.safe_headroom_gb : null;
  const want = Number(vm?.ram_gb);
  if (free === null || !want || !isOff(vm) || vm?.override_active || vm?.template || want <= free) return '';
  return t('vmcv.needs_room', 'Needs {want} GB · {free} GB free', { want, free });
}

/** The one line under the name: the address and how long it runs, or what a paused or stopped
 *  machine keeps (its last backup), in words. */
export function tileLine(vm, lastBackup = '') {
  const s = liveStats(vm);
  if (isRunning(vm)) {
    const parts = [shownIp(vm)];
    if (networkOf(vm).mode === 'nat') parts.push(t('vmcv.private', 'private network'));
    else if (s && s.uptime != null) parts.push(t('vmcv.up', 'up {time}', { time: uptimeWords(s.uptime) }));
    return parts.filter(Boolean).join(' · ');
  }
  if (isPaused(vm)) return t('vmcv.paused_line', 'Kept in memory · {gb} GB held', { gb: vm.ram_gb ?? '—' });
  if (lastBackup) return t('vmcv.last_backup', 'Last backup {when}', { when: lastBackup });
  return '';
}

/** The row's line on a phone (VMPhone board): the state and, while it runs, how long. */
export function phoneLine(vm) {
  const s = liveStats(vm);
  const parts = [stateBadge(vm).text];
  if (isRunning(vm) && s && s.uptime != null) parts.push(t('vmcv.up', 'up {time}', { time: uptimeWords(s.uptime) }));
  return parts.join(' · ');
}

function notesHtml(vm, kvmFix) {
  const net = networkWords(vm);
  const tpm = tpmWarning(vm);
  return html`${
    net.warn && (isRunning(vm) || isPaused(vm)) ? html`<p class="vmx-note is-warn" role="note">${net.warn}</p>` : ''
  }${tpm ? html`<p class="vmx-note is-warn" role="note">${tpm}</p>` : ''}${raw(slowNoteHtml(vm, kvmFix))}`;
}

function discHtml(vm) {
  if (!vm.iso_path || !mayManageVms()) return '';
  const name = String(vm.iso_path).split('/').pop();
  return html`<div class="vmx-disc" role="note">
    <span>${t('vmx.disc_in', 'Installer disc in: {name}', { name })}</span>
    <span class="vmx-disc-hint">${t('vmx.disc_hint', 'When the install has finished:')}</span>
    <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="eject">
      ${t('vmx.eject', 'Eject the installer disc and start from the disk')}
    </button>
  </div>`;
}

/** A machine that stopped by itself: the reason, short, as a mark under its name. */
function crashHtml(vm) {
  const err = lastError(vm);
  if (!err || !stoppedByItself(vm)) return '';
  return html`<p class="vmx-problem is-crit" role="note"><span class="vmx-crash-text">${err.text}</span></p>`;
}

// A firmware prompt or a stalled shutdown can need the console even after the power request.
function consoleButton(vm, soft) {
  if (hasScreen(vm))
    return html`<button type="button" class="btn-pill-toggle is-small vmx-act vmx-main ${soft}" data-act="screen">${t('vmcv.open_screen', 'Open screen')}</button>`;
  return isWindows(vm)
    ? ''
    : html`<button type="button" class="btn-pill-toggle is-small vmx-act vmx-main ${soft}" data-act="serial">${t('vmx.c_serial', 'Text console')}</button>`;
}

/** The one main button for the machine's state (nothing an account may not do). A machine that
 *  stopped by itself, or that is off and needs more memory than is free (`short`, roomProblem),
 *  offers "See why and fix" first; Start is then in "⋯". On the machine's page the button is the
 *  header's main one, so it is drawn filled (`strong`). */
export function mainActions(vm, manage = mayManageVms(), console_ = mayOpenConsole(), strong = false, short = false) {
  const soft = strong ? 'is-primary' : 'is-soft';
  if (vm?.template)
    return manage
      ? html`<button type="button" class="btn-pill-toggle is-small vmx-act vmx-main ${soft}" data-act="from-template">${t('vmtpl.new_short', 'New machine from it')}</button>`
      : '';
  if (isShuttingDown(vm)) {
    const view = console_ ? consoleButton(vm, soft) : '';
    return manage ? html`${view}${raw(shuttingDownActionsHtml(vm))}` : view;
  }
  if (isRestarting(vm)) return manage || !vm.restart_late ? raw(restartingActionsHtml(vm)) : '';
  if (isRunning(vm)) return console_ ? consoleButton(vm, soft) : '';
  if (!manage) return '';
  if (isPaused(vm)) {
    return html`<button type="button" class="btn-pill-toggle is-small vmx-act vmx-main ${soft}" data-act="resume">${t('vm.resume', 'Resume')}</button>`;
  }
  if (stoppedByItself(vm) || short)
    return html`<button type="button" class="btn-pill-toggle is-small vmx-act vmx-main is-outline" data-act="${stoppedByItself(vm) ? 'why' : 'room'}">${t('vmcv.see_why', 'See why and fix')}</button>`;
  return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act vmx-main btn-vm-start" data-act="start">${t('vm.start', 'Start')}</button>`;
}

const WARN_ICON = raw(
  '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/></svg>'
);

const MORE_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);

/** The words over a paused or stopped machine's screen (VMLibrary board): "Paused at 14:20", or
 *  "Last on Sat 5 Dec" from when it last stopped; '' when the server did not say. */
export function screenNote(vm) {
  if (isPaused(vm) && Number(vm.paused_at))
    return t('vmcv.paused_at', 'Paused at {time}', { time: formatTime(Number(vm.paused_at) * 1000, undefined, '') });
  if (isOff(vm) && !isShuttingDown(vm) && Number(vm.last_on_at))
    return t('vmcv.last_on', 'Last on {date}', {
      date: formatDate(Number(vm.last_on_at) * 1000, { weekday: 'short', day: 'numeric', month: 'short' }, ''),
    });
  return '';
}

/** The tile's screen: the live picture while it runs (and shows a screen), else a calm placeholder
 *  with the system's letter and, when it is paused or off, since when; the state as a pill over it. */
function screenHtml(vm, badge) {
  const id = String(vm.id);
  const live = isRunning(vm) && hasScreen(vm);
  const note = screenNote(vm);
  return html`<div class="vmx-screen" data-live-screen="${live ? '1' : '0'}" data-dim="${isRunning(vm) ? '0' : '1'}">
    <span class="vmx-screen-mark" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
    ${live ? html`<img class="vmx-thumb" data-vm-thumb="${id}" alt="${t('vmx.thumb_alt', 'The screen of {name}', { name: vm.name })}" decoding="async" hidden />` : ''}
    ${note ? html`<span class="vmx-screen-note">${note}</span>` : ''}
    <span class="vmx-pill" data-tone="${badge.tone}"><span class="vmx-dot" aria-hidden="true"></span><span class="vmx-state">${badge.text}</span></span>
  </div>`;
}

/**
 * The tile's markup (VMLibrary board): the screen with the state over it, the system's letter, the
 * name and "⋯", the system and its size, a problem mark, one line, and one full-width button.
 * @param {any} vm
 * @param {{ kvmFix?: string, mem?: any, lastBackup?: string }} [ctx]
 */
export function cardHtml(vm, ctx = {}) {
  const badge = stateBadge(vm);
  const problem = roomProblem(vm, ctx.mem);
  const more = moreItems(vm, mayManageVms(), !!problem);
  const id = String(vm.id);
  const line = tileLine(vm, ctx.lastBackup || '');
  const ip = shownIp(vm);
  return html`<article class="vmx-card glassmorphic-card kb-box" data-vm-id="${id}" data-tone="${badge.tone}" data-problem="${problem ? '1' : '0'}" data-search="${`${vm.name} ${vm.description || ''}`.toLowerCase()}">
    ${screenHtml(vm, badge)}
    <div class="vmx-card-body">
      <header class="vmx-card-head">
        <span class="vmx-os" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
        <h3 class="vmx-name"><button type="button" class="vmx-open vmx-act" data-act="page" aria-label="${t('vmpg.open_page', 'Open the page of {name}', { name: vm.name })}">${vm.name}</button></h3>
        ${
          more.length
            ? menuHtml({
                id: `vmx-more-${id}`,
                label: MORE_ICON,
                icon: true,
                items: more,
                aria: t('vmx.more_for', 'More for {name}', { name: vm.name }),
              })
            : ''
        }
      </header>
      <p class="vmx-ph-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i><span data-live="phone">${phoneLine(vm)}</span>${
        problem ? html`<span> · ${problem}</span>` : ''
      }</p>
      <p class="vmx-sub"><span class="vmx-desc">${vm.description || t('vmm.appliance', 'Virtual machine')}</span><span class="vmx-size">${sizeShort(vm)}</span></p>
      ${problem ? html`<p class="vmx-problem is-warn" role="note">${WARN_ICON}${problem}</p>` : ''}
      ${crashHtml(vm)}
      ${
        line
          ? html`<p class="vmx-line" data-live="line">${
              ip
                ? html`<span class="vmx-addr">${ip}<button type="button" class="btn-pill-toggle is-ghost is-small vmx-act vmx-icon-btn" data-act="copy-ip" aria-label="${t('vm.copy_ip', 'Copy IP address')}" data-i18n-aria-label="vm.copy_ip" title="${t('vm.copy_ip', 'Copy IP address')}" data-i18n-title="vm.copy_ip">${COPY_ICON}</button></span><span data-live="up">${line.slice(ip.length)}</span>`
                : line
            }</p>`
          : ''
      }
      ${notesHtml(vm, ctx.kvmFix || '')}
      ${discHtml(vm)}
      <div class="vmx-actions vm-card-actions">${mainActions(vm, mayManageVms(), mayOpenConsole(), false, !!problem)}</div>
    </div>
  </article>`;
}

/** Sets each bar's width from its data-pct (no inline style attributes in the markup). */
export function sizeBars(root) {
  root.querySelectorAll('.vmx-bar-fill[data-pct]').forEach((el) => {
    /** @type {HTMLElement} */ (el).style.width = `${Number(/** @type {HTMLElement} */ (el).dataset.pct) || 0}%`;
  });
}

/** Patches the live line of a tile in place (its uptime) without redrawing it. */
export function patchLive(card, vm) {
  const phone = card.querySelector('[data-live="phone"]');
  if (phone && phone.textContent !== phoneLine(vm)) phone.textContent = phoneLine(vm);
  const el = card.querySelector('[data-live="up"]');
  if (!el) return;
  const ip = shownIp(vm);
  const line = tileLine(vm, /** @type {HTMLElement} */ (card).dataset.lastBackup || '');
  const text = ip && line.startsWith(ip) ? line.slice(ip.length) : line;
  if (el.textContent !== text) el.textContent = text;
}
