/**
 * A machine's own page inside the VM window (VM redesign, 9 Dec; mockup VMDetail): opened by clicking
 * its tile. A header as its board (Back, the system's letter, the name with its state line, Shut down,
 * Restart, "⋯" and the main button), the tabs with their counts, then five sections: Overview (its
 * live screen, the facts, the ways in, usage and the snapshot timeline: page-overview.js), Snapshots,
 * Backups, Devices and Settings. They replace the long More menu and the
 * dialogs it opened. Actions go through the window's own handler (vmState.act), so a button here
 * does what the same button on the tile does.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { getLanguage, t } from '../../i18n.js';
import { keepFull, vmState } from './state.js';
import { bindMenu, menuHtml } from './menu.js';
import { mainActions, moreItems, osHue, osLetter, roomProblem } from './card.js';
import { seedHistory } from './live.js';
import {
  bindTimeline,
  overviewBoardHtml,
  overviewExtra,
  previewRunning,
  startPreview,
  stopPreview,
  usageHtml,
} from './page-overview.js';
import { isRestarting } from './power.js';
import { bindGuestTools, loadTools, toolsPanelHtml } from './guest-tools.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { mountVmBackups } from './backups.js';
import { mountDevices, mountHardware, mountSnapshots } from './page-sections.js';
import { loadUsage, usageView } from './usage.js';
import { pendingHtml, runPending, savedNoteHtml } from './pending.js';
import { turnOnSpeed } from './win-speed.js';
import { isRunning, liveStats, stateBadge, uptimeWords } from './words.js';

export const SECTIONS = ['overview', 'hardware', 'snapshots', 'backups', 'devices', 'settings'];

/** The page that is open: the machine's id ('' when none), its section, and what the page read for
 *  the tabs' counts and the overview (snapshots, their schedule, the last backup). */
export const pageState = {
  id: '',
  section: 'overview',
  key: '',
  /** @type {{ snapshots?: number, backups?: number, devices?: number }} */
  counts: {},
  /** @type {any} */
  extra: null,
};

function sectionLabel(s) {
  return {
    overview: t('vmpg.s_overview', 'Overview'),
    hardware: t('vmpg.s_hardware', 'Hardware'),
    snapshots: t('vm.snapshots', 'Snapshots'),
    backups: t('vmx.m_backups', 'Backups'),
    devices: t('vmpci.devices_btn', 'Devices'),
    settings: t('vmx.m_edit', 'Settings'),
  }[s];
}

const find = (id) => vmState.list.find((v) => v.id === id);
const pageRoot = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-page'));

const MORE_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);
const BACK_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6"/></svg>'
);

/** The header's buttons, as the board: Shut down and Restart while it runs, "⋯" for the rest, and
 *  the main one (Open screen, Start, Resume) last. */
function isPhoneShellActive() {
  return (
    typeof document !== 'undefined' &&
    Boolean(
      document.body &&
      (document.body.classList.contains('phone-shell') || document.body.classList.contains('mobile-mode'))
    )
  );
}

function headActions(vm, manage) {
  const extra = !isPhoneShellActive() && manage && isRunning(vm) && !isRestarting(vm);
  const short = !!roomProblem(vm, vmState.telemetry?.memory_budget);
  const more = moreItems(vm, manage, short).filter((i) => !(extra && (i.cmd === 'restart' || i.cmd === 'stop')));
  return html`${
    extra
      ? html`<button type="button" class="btn-pill-toggle is-small vmx-act" data-act="stop">${t('vmm.shutdown', 'Shut down')}</button>
          <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="restart">${t('vmm.restart', 'Restart')}</button>`
      : ''
  }
    ${more.length ? menuHtml({ id: `vmpg-more-${vm.id}`, label: MORE_ICON, icon: true, items: more, aria: t('vmx.more_for', 'More for {name}', { name: vm.name }) }) : ''}
    ${mainActions(vm, manage, mayOpenConsole(), true, short)}`;
}

/** "used by Ana and Sam": the accounts that have its screen, text console or remote desktop open
 *  now (the server's `viewers`), or ''. */
export function usedByWords(vm) {
  const names = (Array.isArray(vm?.viewers) ? vm.viewers : []).map(String).filter(Boolean);
  if (!names.length) return '';
  let list = names.join(', ');
  try {
    list = new Intl.ListFormat(getLanguage(), { type: 'conjunction' }).format(names);
  } catch {
    // a browser without ListFormat keeps the commas
  }
  return t('vmcv.used_by', 'used by {names}', { names: list });
}

/** The line under the name: the state with its dot, how long it runs and who uses it now. */
export function headLine(vm) {
  const badge = stateBadge(vm);
  const s = liveStats(vm);
  if (s && s.uptime != null)
    return [t('vmx.up', 'Running for {time}', { time: uptimeWords(s.uptime) }), usedByWords(vm)]
      .filter(Boolean)
      .join(' · ');
  return vm.description ? `${badge.text} · ${vm.description}` : badge.text;
}

/** The page's header (VMDetail board): Back, the system's letter, the name with its state line, and
 *  the buttons on the right. */
export function pageHeadHtml(vm, manage = mayManageVms()) {
  const badge = stateBadge(vm);
  return html`<header class="vmpg-head">
    <button type="button" class="vmpg-back" data-page-back aria-label="${t('vmcv.back', 'Back to Machines')}" title="${t('vmcv.back', 'Back to Machines')}" data-i18n-aria-label="vmcv.back" data-i18n-title="vmcv.back">${BACK_ICON}</button>
    <span class="vmx-os vmpg-os" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
    <div class="vmpg-title">
      <h2 class="vmpg-name">${vm.name}</h2>
      <p class="vmpg-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i><span class="vmx-state">${headLine(vm)}</span></p>
    </div>
    <div class="vmx-actions vmpg-acts">${headActions(vm, manage)}</div>
  </header>`;
}

/** The section tabs, with the number of snapshots, backups and devices once they are read. */
export function tabsHtml(on, counts = pageState.counts) {
  return html`<div class="vmpg-tabs" role="tablist" aria-label="${t('vmpg.sections', 'Sections')}" data-i18n-aria-label="vmpg.sections">
    ${SECTIONS.map(
      (s) => html`<button type="button" role="tab" class="vmpg-tab" id="vmpg-tab-${s}" data-section="${s}"
        aria-selected="${s === on ? 'true' : 'false'}" aria-controls="vmpg-body" ${s === on ? '' : raw('tabindex="-1"')}>${sectionLabel(s)}${
          typeof counts?.[s] === 'number' ? html`<span class="vmpg-count">${counts[s]}</span>` : ''
        }</button>`
    )}
  </div>`;
}

/** The Settings section: the machine's own settings in sections with a side nav, on the page itself
 *  (vmcv-c; the same form as the Settings window, edit-modal.js). Someone who may not change machines
 *  reads why instead. Cancel and a save draw the section again from the machine's record. */
async function mountSettings(body, vm, manage) {
  if (!manage) {
    body.innerHTML = html`<p class="vmx-muted">${t('vmpg.settings_look', 'Only someone who looks after the machines can change them.')}</p>`;
    return;
  }
  body.innerHTML = '<div class="vme-inline" id="vmpg-settings"></div>';
  const host = /** @type {HTMLElement} */ (body.querySelector('#vmpg-settings'));
  const { openVmEditModal } = await import('./edit-modal.js');
  await openVmEditModal(vm.id, vm, {
    host,
    onClose: () => {
      if (pageState.id === vm.id && pageState.section === 'settings') showSection('settings');
    },
  });
}

/** What makes the header and the overview change shape; the graphs and numbers refresh in place. */
const shapeKey = (vm) =>
  [
    vm.state,
    vm.name,
    vm.description,
    !!vm.restarting,
    !!vm.restart_late,
    vm.turn_off_offered,
    vm.held || '',
    mayManageVms(),
    roomProblem(vm, vmState.telemetry?.memory_budget),
    vm.compact_kept ? `kept:${!!vm.compact_kept.started}` : '', // the Disk fact's action follows it
    Number(vm.reclaim?.bytes) >= 1024 ** 3
      ? `${Math.round(vm.reclaim.bytes / 1024 ** 3)}${vm.reclaim.held ? 'h' : ''}`
      : '',
  ].join('|');

async function drawSection(root, vm) {
  const body = /** @type {HTMLElement} */ (root.querySelector('#vmpg-body'));
  const manage = mayManageVms();
  const s = pageState.section;
  body.dataset.shown = s;
  if (s !== 'overview') stopPreview();
  drawPending(root, vm);
  if (s === 'overview') {
    body.innerHTML = String(overviewBoardHtml(vm, pageState.extra || {}));
    bindTimeline(body, vm, () => readExtra(vm.id));
    bindGuestTools(body, () => redrawTools(root));
    loadTools(vm).then((fresh) => fresh && redrawTools(root));
    startPreview(body);
    loadUsage(vm, () => redrawUsage(root));
  } else if (s === 'hardware') await mountHardware(body, vm, manage, { openSettings: () => showSection('settings') });
  else if (s === 'settings') await mountSettings(body, vm, manage);
  else if (s === 'snapshots') await mountSnapshots(body, vm, manage);
  else if (s === 'backups') {
    if (manage) await mountVmBackups(body, vm);
    else
      body.innerHTML = html`<p class="vmx-muted">${t('vmpg.settings_look', 'Only someone who looks after the machines can change them.')}</p>`;
  } else await mountDevices(body, vm, manage);
}

/** The "Changes apply after a restart" banner above the section, drawn again only when it changes. */
function drawPending(root, vm) {
  const slot = /** @type {HTMLElement | null} */ (root.querySelector('[data-page-pending]'));
  if (!slot) return;
  const markup = String(pendingHtml(vm)) + String(savedNoteHtml(vm));
  if (slot.dataset.drawn === markup) return;
  slot.dataset.drawn = markup;
  slot.innerHTML = markup;
}

/** The guest tools panel again, after the server answered or the disc went in. */
function redrawTools(root) {
  const vm = find(pageState.id);
  const box = root.querySelector('#vmpg-body [data-tools-slot]');
  if (vm && box) box.innerHTML = String(toolsPanelHtml(vm));
}

/** The usage cards again, after the range changed or the server answered for it. */
function redrawUsage(root) {
  const vm = find(pageState.id);
  const use = root.querySelector('#vmpg-body .vmov-usage');
  if (vm && use) use.replaceWith(htmlNode(usageHtml(vm)));
}

function drawHead(root, vm) {
  const head = /** @type {HTMLElement} */ (root.querySelector('[data-page-head]'));
  head.innerHTML = String(pageHeadHtml(vm));
  head
    .querySelectorAll('.vmx-menu-wrap')
    .forEach((w) => bindMenu(/** @type {HTMLElement} */ (w), (cmd) => vmState.act?.(vm.id, cmd)));
}

/** The tabs' counts and the overview's snapshots, schedule and last backup, read for the open page. */
async function readExtra(vmId, full = null) {
  const vm = find(vmId);
  if (!vm) return;
  const extra = await overviewExtra(vm);
  if (pageState.id !== vmId) return;
  pageState.extra = extra;
  const counts = { ...pageState.counts, snapshots: extra.snaps.length };
  if (vmState.backups) counts.backups = vmState.backups.count.get(String(vmId)) || 0;
  if (full) counts.devices = (full.usb_passthrough?.length || 0) + (full.pci_passthrough?.length || 0);
  pageState.counts = counts;
  const root = pageRoot();
  if (!root) return;
  root.querySelector('.vmpg-tabs')?.replaceWith(htmlNode(tabsHtml(pageState.section)));
  if (pageState.section === 'overview') await drawSection(root, find(vmId) || vm);
}

/** Between two reads of the list the overview keeps its screen and timeline; only the usage and the
 *  line under the name are drawn again. */
function patchOverview(root, vm) {
  const use = root.querySelector('#vmpg-body .vmov-usage');
  if (!use) return drawSection(root, vm);
  use.replaceWith(htmlNode(usageHtml(vm)));
  loadUsage(vm, () => redrawUsage(root)); // the range again once a minute
  const line = root.querySelector('.vmpg-line .vmx-state');
  if (line) line.textContent = headLine(vm);
}

/** The usage range switch: draws the cards with the range chosen, then reads it. */
function pickRange(root, range) {
  const vm = find(pageState.id);
  if (!vm || range === usageView.range) return;
  usageView.range = range;
  redrawUsage(root);
  loadUsage(vm, () => redrawUsage(root), true);
}

function bindPage(root) {
  if (root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('[data-page-back]')) return closeMachinePage();
    const range = /** @type {HTMLElement | null} */ (el.closest('[data-range]'));
    if (range && pageState.id) return void pickRange(root, range.dataset.range || '1h');
    const pend = /** @type {HTMLElement | null} */ (el.closest('[data-pending]'));
    if (pend && pageState.id) {
      pend.setAttribute('disabled', '');
      return void runPending(pageState.id, pend.dataset.pending || '');
    }
    const speed = /** @type {HTMLElement | null} */ (el.closest('[data-win-speed]'));
    if (speed && pageState.id) return void turnOnSpeed(pageState.id, speed);
    const tab = /** @type {HTMLElement | null} */ (el.closest('[role="tab"][data-section]'));
    if (tab) return void showSection(tab.dataset.section || 'overview');
    const go = /** @type {HTMLElement | null} */ (el.closest('[data-go]'));
    if (go)
      return void showSection(go.dataset.go || 'overview').then(() => {
        if (go.dataset.then === 'take')
          /** @type {HTMLElement | null} */ (root.querySelector('[data-snap-take]'))?.click();
      });
    const btn = /** @type {HTMLElement | null} */ (el.closest('button[data-act]'));
    if (btn && pageState.id) vmState.act?.(pageState.id, btn.dataset.act || '');
  });
  root.addEventListener('keydown', (e) => {
    const tab = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[role="tab"]'));
    if (!tab || (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft')) return;
    e.preventDefault();
    const i = SECTIONS.indexOf(tab.dataset.section || '');
    const next = SECTIONS[(i + (e.key === 'ArrowRight' ? 1 : SECTIONS.length - 1)) % SECTIONS.length];
    showSection(next).then(() => /** @type {HTMLElement | null} */ (root.querySelector(`#vmpg-tab-${next}`))?.focus());
  });
}

/** Shows one section of the open page. */
export async function showSection(section) {
  const root = pageRoot();
  const vm = find(pageState.id);
  if (!root || !vm) return;
  pageState.section = SECTIONS.includes(section) ? section : 'overview';
  root.querySelector('.vmpg-tabs')?.replaceWith(htmlNode(tabsHtml(pageState.section)));
  cueTabs(root);
  await drawSection(root, vm);
}

/** On a phone the tabs are a row that scrolls sideways: the arrow says where more are (side-scroll.js,
 *  a chunk of its own), and the chosen tab is scrolled into view. */
export function cueTabs(root) {
  const row = /** @type {HTMLElement | null} */ (root.querySelector('.vmpg-tabs'));
  if (!row) return Promise.resolve();
  return import('../../ui/mobile-primitives.js')
    .then((m) => {
      m.attachFilterChipBar(row);
    })
    .catch(() => {});
}

function htmlNode(markup) {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(markup).trim();
  return /** @type {HTMLElement} */ (tpl.content.firstElementChild);
}

/** Hides the library (header, tiles, states) behind a page, or shows what a page hid. */
export function setLibraryHidden(hidden) {
  for (const id of ['vm-telemetry-header', 'vm-lib', 'vm-empty-state', 'vm-load-state']) {
    const el = document.getElementById(id);
    if (!el) continue;
    if (hidden) {
      if (!el.hidden) el.dataset.pageHid = '1';
      el.hidden = true;
    } else if (el.dataset.pageHid) {
      delete el.dataset.pageHid;
      el.hidden = false;
    }
  }
}

/** The window's own full pages (Settings, Disc images, Backups of all machines): one at a time. */
export const WINDOW_PAGES = ['vm-settings', 'vm-discs', 'vm-backups'];

/** Hides and empties every window page but `keep` (the library stays as it is). */
export function hideOtherPages(keep = '') {
  for (const id of WINDOW_PAGES) {
    const el = document.getElementById(id);
    if (id === keep || !el || el.hidden) continue;
    el.hidden = true;
    el.innerHTML = '';
  }
}

/**
 * Opens a machine's page in the window, on one section. Its full record is read at once (the list may
 * hold only the light refresh's fields) with the server's last readings for the graphs.
 * @param {string} vmId
 * @param {string} [section]
 */
export async function openMachinePage(vmId, section = 'overview') {
  const root = pageRoot();
  const vm = find(vmId);
  if (!root || !vm) return;
  pageState.id = vmId;
  pageState.section = SECTIONS.includes(section) ? section : 'overview';
  pageState.key = shapeKey(vm);
  pageState.counts = {};
  pageState.extra = null;
  hideOtherPages(); // one page at a time
  root.dataset.vmPage = vmId;
  root.innerHTML = html`<div data-page-head></div>${tabsHtml(pageState.section)}
    <div data-page-pending></div>
    <div class="vmpg-body" id="vmpg-body" role="tabpanel"></div>`;
  root.hidden = false;
  setLibraryHidden(true);
  bindPage(root);
  cueTabs(root);
  drawHead(root, vm);
  const drawn = drawSection(root, vm);
  const full = await api.get(`/api/vms/${encodeURIComponent(vmId)}`).catch(() => null);
  if (full?.id === vmId && pageState.id === vmId) {
    keepFull(full);
    seedHistory(vmId, full.stats_history);
    await readExtra(vmId, full);
  }
  await drawn;
  const vmWin = document.getElementById('vm-manager-window');
  if (
    document.body?.classList.contains('phone-shell') &&
    pageState.id === vmId &&
    !root.hidden &&
    vmWin &&
    !vmWin.hidden &&
    !vmWin.classList.contains('window-minimized') &&
    vmWin.style.display !== 'none'
  ) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'vm-manager-window',
      title: vm.name || t('vmcv.title', 'Machines'),
      backLabel: t('vmcv.title', 'Machines'),
      onBack: () => closeMachinePage(),
    });
  }
  /** @type {HTMLElement | null} */ (root.querySelector('[data-page-back]'))?.focus();
}

/** The window is shown again: the open machine's Overview picks up its live screen where it left off. */
export function resumePreview() {
  const body = /** @type {HTMLElement | null} */ (pageRoot()?.querySelector('#vmpg-body') || null);
  if (pageState.id && pageState.section === 'overview' && body && !previewRunning()) startPreview(body);
}

/** Back to the library. */
export function closeMachinePage() {
  const root = pageRoot();
  pageState.id = '';
  stopPreview();
  if (root) {
    root.hidden = true;
    root.innerHTML = '';
    delete root.dataset.vmPage;
  }
  setLibraryHidden(false);
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('vm-manager-window');
  }
}

/** After each refresh of the list: the open page follows its machine (closed when it is gone). The
 *  header redraws when the state changes; the overview redraws for new readings; a section with its
 *  own list (snapshots, backups, devices) is drawn again only when the machine went on or off. */
export function refreshPage() {
  const root = pageRoot();
  if (!pageState.id || !root || root.hidden) return;
  const vm = find(pageState.id);
  if (!vm) return closeMachinePage();
  const key = shapeKey(vm);
  const changed = key !== pageState.key;
  const menuOpen = !!root.querySelector('.vmx-menu-btn[aria-expanded="true"]');
  if (changed && !menuOpen) {
    pageState.key = key;
    drawHead(root, vm);
  }
  drawPending(root, vm);
  if (pageState.section === 'overview' && !changed) patchOverview(root, vm);
  else if (pageState.section === 'overview' || (changed && pageState.section !== 'settings')) drawSection(root, vm);
}
