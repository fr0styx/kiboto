/**
 * A machine's own page inside the VM window (VM redesign, 9 Dec; mockup VMDetail): opened by clicking
 * its tile. A header with the state and the main buttons, then five sections: Overview (live graphs
 * that start from the server's last readings, so they are not empty on open; the facts; the ways in;
 * the guest tools), Snapshots, Backups, Devices and Settings. They replace the long More menu and the
 * dialogs it opened. Actions go through the window's own handler (vmState.act), so a button here
 * does what the same button on the tile does.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { keepFull, vmState } from './state.js';
import { bindMenu, menuHtml } from './menu.js';
import { connectItems, mainActions, moreItems } from './card.js';
import { agentPanelHtml, factsHtml, graphHtml } from './details.js';
import { historyOf, seedHistory } from './live.js';
import { isRestarting } from './power.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { mountVmBackups } from './backups.js';
import { mountDevices, mountSnapshots } from './page-sections.js';
import { isRunning, lastError, liveStats, stateBadge, uptimeWords, bootWords } from './words.js';

export const SECTIONS = ['overview', 'snapshots', 'backups', 'devices', 'settings'];
const CONSOLE_WAYS = new Set(['screen-window', 'serial']);

/** The page that is open: the machine's id ('' when none) and its section. */
export const pageState = { id: '', section: 'overview', key: '' };

function sectionLabel(s) {
  return {
    overview: t('vmpg.s_overview', 'Overview'),
    snapshots: t('vm.snapshots', 'Snapshots'),
    backups: t('vmx.m_backups', 'Backups'),
    devices: t('vmpci.devices_btn', 'Devices'),
    settings: t('vmx.m_edit', 'Settings'),
  }[s];
}

const find = (id) => vmState.list.find((v) => v.id === id);
const pageRoot = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-page'));

/** The header's buttons: the main one, Restart and Shut down while it runs, and "⋯" for the rest. */
function headActions(vm, manage) {
  const extra = manage && isRunning(vm) && !isRestarting(vm);
  const more = moreItems(vm, manage).filter((i) => !(extra && (i.cmd === 'restart' || i.cmd === 'stop')));
  return html`${mainActions(vm)}
    ${
      extra
        ? html`<button type="button" class="btn-pill-toggle is-small vmx-act" data-act="restart">${t('vmm.restart', 'Restart')}</button>
          <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="stop">${t('vmm.shutdown', 'Shut down')}</button>`
        : ''
    }
    ${more.length ? menuHtml({ id: `vmpg-more-${vm.id}`, label: '⋯', items: more, aria: t('vmx.more_for', 'More for {name}', { name: vm.name }) }) : ''}`;
}

/** The page's header: Back, the name, the state in words and the buttons. */
export function pageHeadHtml(vm, manage = mayManageVms()) {
  const badge = stateBadge(vm);
  const s = liveStats(vm);
  const sub =
    s && s.uptime != null ? t('vmx.up', 'Running for {time}', { time: uptimeWords(s.uptime) }) : bootWords(vm);
  return html`<header class="vmpg-head">
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-page-back>${t('vmpg.back', '← All machines')}</button>
    <div class="vmpg-title">
      <h2 class="vmpg-name">${vm.name}</h2>
      <p class="vmx-desc">${vm.description ? `${vm.description} · ${sub}` : sub}</p>
    </div>
    <span class="kb-tag kb-tag--${badge.tone} vmx-state">${badge.text}</span>
    <div class="vmx-actions vmpg-acts">${headActions(vm, manage)}</div>
  </header>`;
}

/** The section tabs. */
export function tabsHtml(on) {
  return html`<div class="vmpg-tabs" role="tablist" aria-label="${t('vmpg.sections', 'Sections')}" data-i18n-aria-label="vmpg.sections">
    ${SECTIONS.map(
      (s) => html`<button type="button" role="tab" class="vmpg-tab" id="vmpg-tab-${s}" data-section="${s}"
        aria-selected="${s === on ? 'true' : 'false'}" aria-controls="vmpg-body" ${s === on ? '' : raw('tabindex="-1"')}>${sectionLabel(s)}</button>`
    )}
  </div>`;
}

/** Overview: the graphs, the facts, the ways in and the guest tools. */
export function overviewHtml(vm) {
  const h = historyOf(vm.id);
  // the screen is the main button; an account without the console right gets only the copy actions
  const console_ = mayOpenConsole();
  const ways = connectItems(vm).filter((i) => i.cmd !== 'screen' && (console_ || !CONSOLE_WAYS.has(i.cmd)));
  const err = lastError(vm);
  return html`<div class="vmx-graphs">
      ${graphHtml(t('vmx.cpu', 'Processor'), h.cpu, 'is-cpu')}
      ${graphHtml(t('vmpg.ram_graph', 'Memory in use by the machine'), h.ram, 'is-ram')}
    </div>
    <p class="vmx-hint">${t('vmpg.ram_explain', 'Memory in use is what the machine holds on the NAS, out of the {gb} GB it was given.', { gb: vm.ram_gb ?? '—' })}</p>
    ${
      err
        ? html`<div class="vmx-crash" role="note"><span class="vmx-crash-text">${err.text}</span>
      <button type="button" class="btn-pill-toggle is-small vmx-act" data-act="why">${t('vmx.why', 'Why it stopped')}</button></div>`
        : ''
    }
    ${factsHtml(vm)}
    ${
      ways.length
        ? html`<section class="vmx-panel"><h4>${t('vmpg.ways_in', 'Other ways in')}</h4>
          <div class="vmpg-ways">${ways.map((w) => html`<button type="button" class="btn-pill-toggle is-small" data-act="${w.cmd}" title="${w.hint || ''}">${w.label}</button>`)}</div></section>`
        : ''
    }
    ${agentPanelHtml(vm)}`;
}

function settingsHtml(vm, manage) {
  return html`<section class="vmx-panel">
    <h4>${t('vmx.m_edit', 'Settings')}</h4>
    <p>${t('vmpg.settings_what', 'Name, processors, memory, disks, network, start order, shared folders and the security chip.')}</p>
    ${
      manage
        ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-act="edit">${t('vmpg.settings_open', 'Change the settings of {name}', { name: vm.name })}</button>`
        : html`<p class="vmx-muted">${t('vmpg.settings_look', 'Only someone who looks after the machines can change them.')}</p>`
    }
  </section>`;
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
  ].join('|');

async function drawSection(root, vm) {
  const body = /** @type {HTMLElement} */ (root.querySelector('#vmpg-body'));
  const manage = mayManageVms();
  const s = pageState.section;
  body.dataset.shown = s;
  if (s === 'overview') body.innerHTML = String(overviewHtml(vm));
  else if (s === 'settings') body.innerHTML = String(settingsHtml(vm, manage));
  else if (s === 'snapshots') await mountSnapshots(body, vm, manage);
  else if (s === 'backups') {
    if (manage) await mountVmBackups(body, vm);
    else
      body.innerHTML = html`<p class="vmx-muted">${t('vmpg.settings_look', 'Only someone who looks after the machines can change them.')}</p>`;
  } else await mountDevices(body, vm, manage);
}

function drawHead(root, vm) {
  const head = /** @type {HTMLElement} */ (root.querySelector('[data-page-head]'));
  head.innerHTML = String(pageHeadHtml(vm));
  head
    .querySelectorAll('.vmx-menu-wrap')
    .forEach((w) => bindMenu(/** @type {HTMLElement} */ (w), (cmd) => vmState.act?.(vm.id, cmd)));
}

function bindPage(root) {
  if (root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('[data-page-back]')) return closeMachinePage();
    const tab = /** @type {HTMLElement | null} */ (el.closest('[role="tab"][data-section]'));
    if (tab) return void showSection(tab.dataset.section || 'overview');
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
  /** @type {HTMLElement | null} */ (row.querySelector('[aria-selected="true"]'))?.scrollIntoView?.({
    block: 'nearest',
    inline: 'nearest',
  });
  return import('../../side-scroll.js').then((m) => m.watchSideScroll(row)).catch(() => {});
}

function htmlNode(markup) {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(markup).trim();
  return /** @type {HTMLElement} */ (tpl.content.firstElementChild);
}

/** Hides the library (header, tiles, states) behind a page, or shows what a page hid. */
export function setLibraryHidden(hidden) {
  for (const id of ['vm-telemetry-header', 'vm-grid', 'vm-empty-state', 'vm-load-state']) {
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
  const settings = document.getElementById('vm-settings'); // one page at a time
  if (settings && !settings.hidden) {
    settings.hidden = true;
    settings.innerHTML = '';
  }
  root.dataset.vmPage = vmId;
  root.innerHTML = html`<div data-page-head></div>${tabsHtml(pageState.section)}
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
    if (pageState.section === 'overview') await drawSection(root, find(vmId) || vm);
  }
  await drawn;
  /** @type {HTMLElement | null} */ (root.querySelector('[data-page-back]'))?.focus();
}

/** Back to the library. */
export function closeMachinePage() {
  const root = pageRoot();
  pageState.id = '';
  if (root) {
    root.hidden = true;
    root.innerHTML = '';
    delete root.dataset.vmPage;
  }
  setLibraryHidden(false);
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
  if (pageState.section === 'overview' || (changed && pageState.section !== 'settings')) drawSection(root, vm);
}
