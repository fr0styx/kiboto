/**
 * One virtual machine's tile in the library (VM rebuild, 3 Dec; VM redesign, 9 Dec): one state badge,
 * where it starts from and which network it is on in words, its address once and only while it runs,
 * live load bars, a screen picture, why it stopped, one main button (Start, Open console, Resume) and
 * a short "⋯" menu (menu.js). Everything else is on the machine's own page, which opens when the
 * tile is clicked. An account that may only look sees no button the server would refuse.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatFixed } from '../../format.js';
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

const ICON = {
  windows: raw(
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M0 3.449L9.75 2.1v9.451H0m10.949-9.602L24 0v11.4H10.949M0 12.6h9.75v9.451L0 20.699M10.949 12.6H24V24l-12.949-1.801"/></svg>'
  ),
  linux: raw(
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2a5 5 0 0 0-5 5v3.1c-1.3.8-2 2-2 3.9 0 2.2 1.3 4 3 4.8V20a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2v-1.2c1.7-.8 3-2.6 3-4.8 0-1.9-.7-3.1-2-3.9V7a5 5 0 0 0-5-5zm-2 6a1 1 0 1 1 0-2 1 1 0 0 1 0 2zm4 0a1 1 0 1 1 0-2 1 1 0 0 1 0 2z"/></svg>'
  ),
  other: raw(
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>'
  ),
};
const COPY_ICON = raw(
  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
);

/** True when the machine has a screen to show (not a text-only machine). */
export const hasScreen = (vm) => (vm?.video_adapter || vm?.display_adapter || 'virtio-gpu') !== 'none';

/** The SSH command shown and copied: the same text, no assumed user. */
export const sshCommand = (ip) => (ip ? `ssh ${ip}` : '');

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
  if (ip) {
    items.push({ cmd: 'web', label: t('vmx.c_web', 'Open its web page'), hint: `http://${ip}` });
    if (isWindows(vm))
      items.push({ cmd: 'rdp', label: t('vmx.c_rdp', 'Copy the remote desktop address'), hint: `${ip}:3389` });
    else items.push({ cmd: 'ssh', label: t('vmx.c_ssh', 'Copy the SSH command'), hint: sshCommand(ip) });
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
export function moreItems(vm, manage = mayManageVms()) {
  const items = [];
  if (isRunning(vm)) items.push({ cmd: 'all', label: t('vmx.c_all', 'All ways to connect…') });
  if (!manage) return items;
  if (isRunning(vm) && !isRestarting(vm)) {
    items.push({ cmd: 'restart', label: t('vmm.restart', 'Restart') });
    items.push({ cmd: 'stop', label: t('vmm.shutdown', 'Shut down') });
    items.push({ cmd: 'pause', label: t('vm.pause', 'Pause') });
  }
  if (isPaused(vm)) items.push({ cmd: 'stop', label: t('vmm.shutdown', 'Shut down') });
  if (isRunning(vm) || isRestarting(vm))
    items.push({ cmd: 'force_restart', label: t('vmpg.force_restart', 'Force restart'), danger: true });
  if (isRunning(vm) || isPaused(vm))
    items.push({ cmd: 'force_off', label: t('vmm.force_stop', 'Turn off now'), danger: true });
  if (isOff(vm)) {
    items.push({ cmd: 'clone', label: t('vmx.m_clone', 'Make a copy') });
    items.push({ cmd: 'export', label: t('vmx.m_export', 'Export') });
    // not while it is moved, restored, backed up or copied: the item stays and says why (the server refuses too)
    items.push(
      vm.held
        ? { cmd: 'delete', label: t('vm.delete', 'Delete'), hint: String(vm.held), danger: true, disabled: true }
        : { cmd: 'delete', label: t('vm.delete', 'Delete'), danger: true }
    );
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
    mayManageVms(),
    vm.acceleration,
    !!liveStats(vm),
    hasScreen(vm),
  ].join('|');
}

function osKind(vm) {
  if (vm.os_family === 'windows') return 'windows';
  if (vm.os_family === 'linux') return 'linux';
  return 'other';
}

function liveHtml(vm) {
  const s = liveStats(vm);
  if (!s) return '';
  const ramGb = formatFixed((Number(vm.ram_gb) || 0) * (s.ram / 100), 1);
  return html`<div class="vmx-live" aria-live="off">
    <div class="vmx-meter">
      <span class="vmx-meter-label">${t('vmx.cpu', 'Processor')}</span>
      <span class="vmx-bar"><span class="vmx-bar-fill" data-live="cpu-bar" data-pct="${s.cpu}"></span></span>
      <span class="vmx-meter-val" data-live="cpu">${s.cpu}%</span>
    </div>
    <div class="vmx-meter">
      <span class="vmx-meter-label">${t('vmpg.ram_held', 'Memory in use')}</span>
      <span class="vmx-bar"><span class="vmx-bar-fill is-ram" data-live="ram-bar" data-pct="${s.ram}"></span></span>
      <span class="vmx-meter-val" data-live="ram" title="${t('vmpg.ram_held_hint', 'Memory the machine holds on the NAS, of what it was given')}" data-i18n-title="vmpg.ram_held_hint">${t('vmx.ram_of', '{used} of {total} GB', { used: ramGb, total: vm.ram_gb })}</span>
    </div>
    ${
      s.uptime != null
        ? html`<div class="vmx-uptime" data-live="up">${t('vmx.up', 'Running for {time}', { time: uptimeWords(s.uptime) })}</div>`
        : ''
    }
  </div>`;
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

function crashHtml(vm) {
  const err = lastError(vm);
  if (!err || !stoppedByItself(vm)) return '';
  return html`<div class="vmx-crash" role="note">
    <span class="vmx-crash-text">${err.text}</span>
    <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="why">${t('vmx.why', 'Why it stopped')}</button>
  </div>`;
}

/** The one main button for the machine's state (nothing an account may not do). */
export function mainActions(vm, manage = mayManageVms(), console_ = mayOpenConsole()) {
  if (isShuttingDown(vm)) return manage ? raw(shuttingDownActionsHtml(vm)) : '';
  if (isRestarting(vm)) return manage || !vm.restart_late ? raw(restartingActionsHtml(vm)) : '';
  if (isRunning(vm)) {
    if (!console_) return '';
    if (hasScreen(vm))
      return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act" data-act="screen">${t('vmm.open_console', 'Open console')}</button>`;
    return isWindows(vm)
      ? ''
      : html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act" data-act="serial">${t('vmx.c_serial', 'Text console')}</button>`;
  }
  if (!manage) return '';
  if (isPaused(vm)) {
    return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act" data-act="resume">${t('vm.resume', 'Resume')}</button>`;
  }
  return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act btn-vm-start" data-act="start">${t('vm.start', 'Start')}</button>`;
}

/**
 * The card's markup.
 * @param {any} vm
 * @param {{ kvmFix?: string }} [ctx]
 */
export function cardHtml(vm, ctx = {}) {
  const badge = stateBadge(vm);
  const ip = shownIp(vm);
  const net = networkWords(vm);
  const agent = agentOf(vm);
  const more = moreItems(vm);
  const id = String(vm.id);
  const kind = osKind(vm);
  const disk = vm.disk_size_gb != null ? t('vmx.disk_gb', '{gb} GB disk', { gb: vm.disk_size_gb }) : '';
  const size = [
    t('vmx.vcpus', '{n, plural, one {# processor} other {# processors}}', { n: Number(vm.vcpus) || 1 }),
    t('vmx.ram_gb', '{gb} GB memory', { gb: vm.ram_gb }),
    disk,
  ]
    .filter(Boolean)
    .join(' · ');
  return html`<article class="vmx-card glassmorphic-card kb-box" data-vm-id="${id}" data-tone="${badge.tone}">
    <header class="vmx-card-head">
      <span class="vmx-os" data-os="${kind}" aria-hidden="true">${ICON[kind]}</span>
      <div class="vmx-card-title">
        <h3 class="vmx-name"><button type="button" class="vmx-open vmx-act" data-act="page" aria-label="${t('vmpg.open_page', 'Open the page of {name}', { name: vm.name })}">${vm.name}</button></h3>
        <p class="vmx-desc">${vm.description || t('vmm.appliance', 'Virtual machine')}</p>
      </div>
      <span class="kb-tag kb-tag--${badge.tone} vmx-state">${badge.text}</span>
    </header>
    ${
      isRunning(vm) && hasScreen(vm)
        ? html`<img class="vmx-thumb" data-vm-thumb="${id}" alt="${t('vmx.thumb_alt', 'The screen of {name}', { name: vm.name })}" hidden />`
        : ''
    }
    <ul class="vmx-facts">
      <li>${bootWords(vm)}</li>
      <li data-net="${net.warn ? 'fell-back' : networkOf(vm).mode}">${net.text}</li>
      ${
        ip
          ? html`<li class="vmx-addr">
            <span>${t('vmm.address', 'Address {ip}', { ip })}</span>
            <button type="button" class="btn-pill-toggle is-ghost is-small vmx-act vmx-icon-btn" data-act="copy-ip" aria-label="${t('vm.copy_ip', 'Copy IP address')}" data-i18n-aria-label="vm.copy_ip" title="${t('vm.copy_ip', 'Copy IP address')}" data-i18n-title="vm.copy_ip">${COPY_ICON}</button>
          </li>`
          : ''
      }
      ${
        agent && isRunning(vm)
          ? html`<li class="vmx-agent" data-on="${agent.connected ? '1' : '0'}">${
              agent.connected ? t('vmx.agent_on', 'Guest tools installed') : t('vmx.agent_off', 'No guest tools')
            }</li>`
          : ''
      }
    </ul>
    ${notesHtml(vm, ctx.kvmFix || '')} ${liveHtml(vm)}
    <p class="vmx-size">${size}</p>
    ${discHtml(vm)} ${crashHtml(vm)}
    <div class="vmx-actions vm-card-actions">
      ${mainActions(vm)}
      ${
        more.length
          ? menuHtml({
              id: `vmx-more-${id}`,
              label: '⋯',
              items: more,
              aria: t('vmx.more_for', 'More for {name}', { name: vm.name }),
            })
          : ''
      }
    </div>
  </article>`;
}

/** Sets each bar's width from its data-pct (no inline style attributes in the markup). */
export function sizeBars(root) {
  root.querySelectorAll('.vmx-bar-fill[data-pct]').forEach((el) => {
    /** @type {HTMLElement} */ (el).style.width = `${Number(/** @type {HTMLElement} */ (el).dataset.pct) || 0}%`;
  });
}

/** Patches the live numbers of a card in place. */
export function patchLive(card, vm) {
  const s = liveStats(vm);
  if (!s) return;
  const set = (key, text) => {
    const el = card.querySelector(`[data-live="${key}"]`);
    if (el && el.textContent !== text) el.textContent = text;
  };
  const bar = (key, pct) => {
    const el = /** @type {HTMLElement | null} */ (card.querySelector(`[data-live="${key}"]`));
    if (el) {
      el.dataset.pct = String(pct);
      el.style.width = `${pct}%`;
    }
  };
  set('cpu', `${s.cpu}%`);
  bar('cpu-bar', s.cpu);
  set(
    'ram',
    t('vmx.ram_of', '{used} of {total} GB', {
      used: formatFixed((Number(vm.ram_gb) || 0) * (s.ram / 100), 1),
      total: vm.ram_gb,
    })
  );
  bar('ram-bar', s.ram);
  if (s.uptime != null) set('up', t('vmx.up', 'Running for {time}', { time: uptimeWords(s.uptime) }));
}
