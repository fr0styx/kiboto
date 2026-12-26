/**
 * Kiboto - Virtual Machines (VM) Desktop Application & Manager
 * The window: the library (one sentence of free room, details for experts, one live tile per machine)
 * and a machine's own page (vm/page.js), which opens when its tile is clicked (VM redesign, 9 Dec).
 *
 * This module keeps the window and the grid; the card (vm/card.js), its menus (vm/menu.js), the
 * dialogs, the console, the ISO manager and snapshots live in ./vm/ (ARC-5) and are re-exported here
 * under the same names. While the window is open the list refreshes itself (vm/live.js).
 */

import { formatBytes } from '../format.js';
import { api } from '../api.js';
import { getSwrUserKey, isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { escapeHtml, reconcileKeyedTable } from '../utils.js';
import { html, raw } from '../html.js';
import { KibotoEventBus } from '../event-bus.js';
import { showToast, showConfirmToast } from '../toast.js';
import { loadTexts, t } from '../i18n.js';
import { kvmWords, cpuShareWords } from './vm/host-words.js';
import { makeDraggable, bringToFront, toggleWindowMaximize } from './dock.js';
import { pageBackByButton } from './page-back.js';
import { keepFull, mergeLight, vmState } from './vm/state.js';
import { openKvmDiagnosticsModal, openVmConnectModal } from './vm/connect-modal.js';
import { copyToClipboard, openVmConsole, openVmConsoleSeparateWindow } from './vm/console.js';
import { openVmCreateWizard } from './vm/create-wizard.js';
import { openQemuErrorModal, openVmEditModal } from './vm/edit-modal.js';
import { openDiscsPage } from './vm/iso-manager.js';
import { askPower, needsWatching, powerToast } from './vm/power.js';
import { closeMachinePage, hideOtherPages, openMachinePage, refreshPage, resumePreview } from './vm/page.js';
import { stopPreview } from './vm/page-overview.js';
import { heldMemory, setGiveBack } from './vm/give-back.js';
import { mayManageVms } from './vm/rights.js';
import { userMay } from './vm/rdp-offer.js';
import { backupFacts, cpuNote, loadStateHtml, noBackupWords, roomWords, whenShort } from './vm/library.js';
import { slowStartText } from './vm/slow-mode.js';
import { bindMenu, menuHtml } from './vm/menu.js';
import { cardHtml, cardStructKey, patchLive, roomProblem, sizeBars, sshCommand } from './vm/card.js';
import { isPhone, openPhoneSheet } from './vm/phone-sheet.js';
import { recordHistory, refreshShots, startLive, stopLive, watchThumbs } from './vm/live.js';
import { openRoomProblem, openWhyStopped } from './vm/why-stopped.js';
import { openAllBackups } from './vm/backups-all.js';
import { openVmDevicesPage } from './vm/devices-page.js';
import { openVmSettings } from './vm/settings-page.js';
import { openCloneDialog, openExportDialog } from './vm/clone-export.js';
import { openFreeSpaceDialog, openKeptCopyDialog } from './vm/free-space.js';
import { installConsoleExtras } from './vm/console-extras.js';
import { networkChoiceWords, refusalText, shownIp, startWarnings, summaryParts } from './vm/words.js';
import '../styles/vm-lazy.css';

// What the light machines (vm/lxc-cards.js, vm/lxc-form.js, their own words' part) use of the machines' modules:
// through here, the first module of the machines' words, so those modules' words stay in the machines' part.
export { askPower, bindMenu, menuHtml, networkChoiceWords, refusalText, vmState };
export { osHue, osLetter } from './vm/card.js';
export { openVmDialog } from './vm/dialog.js';
export { bindBridgeLink, bridgeNoteHtml } from './vm/edit-extra.js';
export { defaultNetwork } from './vm/words.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('vms');
// the VM windows' own sheet loads with this code (PERF-9)
export { kvmChecks, openKvmDiagnosticsModal, openVmConnectModal, vmStateLabel } from './vm/connect-modal.js';
export { applyTerminalStream, formatAnsiToHtml, parseAnsiToHtml } from './vm/console-ansi.js';
export {
  _activeRfb,
  _activeSerialWs,
  _consoleReconnectAttempts,
  _handleRfbKeyFallback,
  _reconnectTimer,
  _scheduleConsoleReconnect,
  _sendCtrlCToRfb,
  _sendKeyToRfb,
  _serialBuffers,
  cancelConsoleReconnect,
  clearConsoleReconnectTimer,
  copyToClipboard,
  focusActiveConsole,
  getActiveConsoleTarget,
  hideConsoleBanner,
  openVmConsole,
  openVmConsoleSeparateWindow,
  pasteTextToGuestConsole,
  serialKeyToData,
  setConsoleFocus,
  showConsoleBanner,
} from './vm/console.js';
export { openVmCreateWizard } from './vm/create-wizard.js';
export { openQemuErrorModal, openVmEditModal } from './vm/edit-modal.js';
export { openDiscsPage, openIsoManagerModal } from './vm/iso-manager.js';
export { openVmSnapshotsModal } from './vm/snapshots.js';

const TELEMETRY_EVERY = 3; // the host's numbers are read again every third list refresh (30 s)
let _ticks = 0;
let _dashSeq = 0;

export function initVmManager() {
  if (window._vmManagerInitialized) return;
  window._vmManagerInitialized = true;

  const vmIcon = document.getElementById('vm-desktop-icon');
  const openVm = (e, lightName = '') => {
    if (e && e.type === 'touchend') e.preventDefault();
    if (window.DockManager) {
      if (!window.DockManager.windows['vm']?.el) {
        const win = document.getElementById('vm-manager-window');
        if (win) {
          window.DockManager.register('vm', win, '#i-vm', t('dock.vm_manager', 'Machines'));
        }
      }
      window.DockManager.restore('vm');
    }
    KibotoEventBus.emit('window:open', { id: 'vm-manager-window' });
    applyPendingAppState('vm');
    if (lightName) {
      hideOtherPages();
      closeMachinePage();
    }
    loadVmDashboard(lightName);
    resumePreview();
  };

  if (vmIcon) {
    vmIcon.addEventListener('click', openVm);
    vmIcon.addEventListener('touchend', openVm);
    vmIcon.addEventListener('dblclick', openVm);
    vmIcon.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openVm();
      }
    });
  }

  window.openVmManager = openVm;

  if (!document.getElementById('vm-manager-window')) {
    document.body.insertAdjacentHTML('beforeend', windowHtml());
  }

  vmState.window = document.getElementById('vm-manager-window');
  vmState.reload = loadVmDashboard;
  vmState.refreshLight = refreshLight;
  vmState.act = runCardAction;
  vmState.openPage = openMachinePage;
  installConsoleExtras();

  const hide = (how) => (e) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    stopLive();
    stopPreview(); // a closed window's machine page stops asking for its screen (A11-PERF-3)
    if (vmState.window) {
      vmState.window.classList.add('window-minimized');
      vmState.window.classList.remove('open');
      vmState.window.style.setProperty('display', 'none', 'important');
    }
    if (window.DockManager) window.DockManager[how]('vm');
  };
  const minBtn = document.getElementById('vm-min');
  const closeBtn = document.getElementById('vm-close');
  if (minBtn) minBtn.onclick = hide('minimize');
  if (closeBtn) closeBtn.onclick = hide('closeWindow');

  const maxBtn = document.getElementById('vm-max');
  if (maxBtn) {
    maxBtn.onclick = () => toggleWindowMaximize(vmState.window, 'vm');
  }

  const on = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.onclick = fn;
  };
  on('btn-vm-create', newMachine);
  on('btn-vm-empty-create', newMachine);
  on('vm-new-tile', newMachine);
  on('btn-vm-backups', () => openAllBackups());
  on('btn-vm-discs', () => openDiscsPage());
  on('btn-vm-settings', () => openVmSettings());
  bindLoadState(document.getElementById('vm-load-state'));
  bindLibraryHead();

  if (vmState.window) {
    makeDraggable(vmState.window, vmState.window.querySelector('.os-window-header'), 'vm');
    vmState.window.addEventListener('mousedown', () => bringToFront(vmState.window));
    bindGrid(document.getElementById('vm-grid'));
    bindGrid(document.getElementById('vm-tpl-grid'));
    // the phone's own Back: a machine's page, Settings, Disc images and Backups go back to Machines
    pageBackByButton(vmState.window, '[data-page-back], [data-set-back], [data-di="back"], [data-ba="back"]');
  }
}

/** Opens the window on its settings page (Settings → Virtual machines links here, vmui-b). */
export async function openVmManagerSettings() {
  if (!window._vmManagerInitialized) initVmManager();
  window.openVmManager?.();
  await openVmSettings();
}

function windowHtml() {
  const create = escapeHtml(t('vm.create_btn', 'Create a virtual machine'));
  return `
      <div id="vm-manager-window" class="os-window vm-manager-window" style="display: none; width: 960px; height: 640px; min-width: 640px; min-height: 420px;">
        <div class="os-window-header">
          <div class="os-window-title">
            <svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2" ry="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
            <span data-i18n="dock.vm_manager">${t('dock.vm_manager', 'Machines')}</span>
          </div>
          <div class="os-window-controls">
            <button class="win-btn min-btn" id="vm-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
            <button class="win-btn max-btn" id="vm-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
            <button class="win-btn close-btn" id="vm-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
          </div>
        </div>

        <div class="vm-content-body vmm-grow" data-scrollable="true">
          <div id="vm-telemetry-header" class="vm-telemetry-header vmx-head">
            <div class="vmx-top">
              <h2 class="vmx-title">${t('vmcv.title', 'Machines')}</h2>
              <span class="vmx-summary" id="vm-summary" role="status"></span>
              <span class="vmx-top-gap"></span>
              <label class="vmx-search" id="vm-search-box" hidden>
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg>
                <input type="search" id="vm-search" placeholder="${t('vmcv.search', 'Search machines')}" data-i18n-placeholder="vmcv.search" aria-label="${t('vmcv.search', 'Search machines')}" data-i18n-aria-label="vmcv.search" />
              </label>
              <span class="vmx-discs-btn"><button id="btn-vm-discs" class="btn-pill-toggle is-small">${t('vmcv.discs', 'Disc images')}</button></span>
              <button id="btn-vm-backups" class="btn-pill-toggle is-small">${t('vmx.m_backups', 'Backups')}</button>
              <span id="vm-tools-menu"></span>
              <button id="btn-vm-settings" class="btn-pill-toggle is-small vmset-gear" title="${t('vmset.title', 'Machines settings')}" data-i18n-title="vmset.title" aria-label="${t('vmset.title', 'Machines settings')}" data-i18n-aria-label="vmset.title"><svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg></button>
              <button id="btn-vm-create" class="btn-pill-toggle is-small is-primary vmx-new"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span>${t('vmcv.new', 'New machine')}</span></button>
            </div>

            <div class="vmx-mem kb-box" id="vm-mem-card">
              <div class="vmx-mem-title">
                <strong>${t('vmcv.memory', 'Memory')}</strong>
                <span class="vmx-muted" id="vm-total-line"></span>
                <span class="vmx-sr" id="vm-room"></span>
              </div>
              <div class="vmx-mem-main">
                <div class="vmx-segs" id="vm-memory-segments" role="img">
                  <span class="vmx-seg is-run" id="vm-seg-running"></span>
                  <span class="vmx-seg is-nas" id="vm-seg-reserve"></span>
                </div>
                <p class="vmx-mem-phone" id="vm-mem-line" aria-hidden="true"></p>
                <div class="vmx-mem-legend">
                  <span><i class="vmx-swatch is-run" aria-hidden="true"></i>${t('vmcv.used', 'Used by machines')} <b id="vm-mem-used">--</b></span>
                  <span><i class="vmx-swatch is-nas" aria-hidden="true"></i>${t('vmcv.kept', 'Kept for this Kiboto')} <b id="vm-reserve-ram">--</b></span>
                  <span id="vm-mem-back-row" hidden>${t('vmgb.bar_back', 'Given back by idle machines')} <b id="vm-mem-back">--</b></span>
                  <span><i class="vmx-swatch is-free" aria-hidden="true"></i>${t('vmx.seg_free', 'Free for machines')} <b id="vm-mem-free">--</b></span>
                </div>
                <span id="vm-mem-split" class="vmx-muted" hidden></span>
              </div>
              <div class="vmx-mem-side">
                <button type="button" class="vmx-kvm vmx-side-line" id="vm-kvm-badge"><i class="vmx-dot" aria-hidden="true"></i><span id="vm-kvm-words">${escapeHtml(t('vmm.loading_kvm', 'Checking virtualization support…'))}</span></button>
                <span class="vmx-side-line" id="vm-backup-line" data-tone="warn" hidden></span>
                <details class="vmx-expert" id="vm-expert">
                  <summary>${t('vmpg.expert', 'Details for experts')}</summary>
                  <div class="vmx-expert-body">
                    <div class="vmm-row-xs">
                      <span class="vmm-semi-muted">${t('vmx.mem_title', 'Memory available for VMs')}</span>
                      <span class="vmm-bold-accent" id="vm-headroom-text">--</span>
                    </div>
                    <div class="vmm-row-xs-muted"><span>${t('vmm.total_host', 'Total memory:')} <strong class="vmm-strong" id="vm-total-ram">--</strong></span></div>
                    <div class="vmm-row-xs">
                      <span class="vmm-semi-muted">${t('vmm.vcpu_alloc', 'vCPU threads in use')}</span>
                      <span id="vm-cpu-ratio-badge" class="vm-ratio-badge vmx-ratio" hidden></span>
                    </div>
                    <div class="vmm-row-3">
                      <span class="vmm-fs18-bold-strong" id="vm-cpu-allocated">0</span>
                      <span class="vmm-xs-muted">/ <span id="vm-cpu-threads">8</span> ${t('vmm.host_threads', 'host threads')}</span>
                    </div>
                    <div class="vmm-xs-muted-2" id="vm-cpu-note"></div>
                  </div>
                </details>
              </div>
            </div>
          </div>
          <div class="vmx-load-state" id="vm-load-state" aria-live="polite"></div>
          <div class="vmm-fs13-muted-center" id="vm-empty-state" hidden>
            <div class="vmm-semi-muted-2" data-i18n="vm.no_vms">${t('vm.no_vms', 'No virtual machines configured yet.')}</div>
            <button id="btn-vm-empty-create" class="btn-pill-toggle is-primary" data-i18n="vm.create_btn">${create}</button>
          </div>
          <div class="vmx-grid-wrap" id="vm-lib">
            <div class="vmx-grid" id="vm-grid"></div>
            <div class="vmx-grid" id="vm-ct-grid" hidden></div>
            <button type="button" class="vmx-new-tile" id="vm-new-tile" hidden>
              <span class="vmx-new-plus" aria-hidden="true"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg></span>
              <strong>${t('vmcv.new', 'New machine')}</strong>
              <span>${t('vmcv.new_from', 'From the catalog, a disc image or a disk')}</span>
            </button>
            <p class="vmx-empty" id="vm-no-match" hidden>${t('vmcv.no_match', 'No machine matches this search.')}</p>
            <h3 class="vmx-tpl-head" id="vm-tpl-head" hidden>${t('vmtpl.section', 'Templates')}</h3>
            <div class="vmx-grid" id="vm-tpl-grid"></div>
          </div>
          <div class="vmpg" id="vm-page" hidden></div>
          <div class="vmset" id="vm-settings" role="region" aria-labelledby="vmset-title" hidden></div>
          <div class="vmdi" id="vm-discs" role="region" aria-labelledby="vmdi-title" hidden></div>
          <div class="vmba" id="vm-backups" role="region" aria-labelledby="vmba-title" hidden></div>
        </div>
      </div>
    `;
}

/** Shows the placeholders, the error with Try again, or nothing (the tiles are drawn). */
function showLoadState(state, error = '') {
  const box = document.getElementById('vm-load-state');
  if (!box) return;
  box.innerHTML = loadStateHtml(state, error);
  const grid = document.getElementById('vm-lib');
  if (grid && state !== 'ready') grid.hidden = true;
  // a page in front (a machine's, Settings, Disc images, Backups) keeps the library hidden
  else if (
    grid &&
    !document.querySelector('#vm-page[data-vm-page], .vmset:not([hidden]), .vmdi:not([hidden]), .vmba:not([hidden])')
  )
    grid.hidden = false;
}

function bindLoadState(box) {
  if (!box || box.dataset.bound) return;
  box.dataset.bound = '1';
  box.addEventListener('click', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('[data-vm-retry]')) loadVmDashboard();
  });
}

/** Reads the host's numbers, the list and the networks, and redraws. Starts the live refresh. The
 *  first read shows placeholder tiles; a failed one says so in the window, with Try again (11). */
export async function loadVmDashboard(lightName = '') {
  const seq = ++_dashSeq;
  const hadLoadedBefore = Boolean(vmState.loaded);
  let seededFromSwr = false;
  const userKey = getSwrUserKey();
  if (!vmState.loaded && userKey) {
    const cached = readSwr('vm:dashboard')?.data;
    if (cached && (cached.telemetry || Array.isArray(cached.vms))) {
      seededFromSwr = true;
      vmState.telemetry = cached.telemetry || null;
      vmState.list = Array.isArray(cached.vms) ? cached.vms : [];
      vmState.bridges = Array.isArray(cached.telemetry?.bridges) ? cached.telemetry.bridges : [];
      vmState.loaded = true;
      gateHeader();
      showLoadState('ready');
      renderTelemetry(vmState.telemetry);
      renderVmGrid(vmState.list);
    }
  }
  if (!vmState.loaded) showLoadState('loading');
  gateHeader();
  try {
    const [tel, list] = await Promise.all([api.get('/api/vms/telemetry'), api.get('/api/vms')]);
    if (seq !== _dashSeq) return;
    const normalized = Array.isArray(list) ? list : [];
    if (userKey) writeSwr('vm:dashboard', { telemetry: tel, vms: normalized });
    const same =
      seededFromSwr &&
      isSwrSame({ telemetry: vmState.telemetry, vms: vmState.list }, { telemetry: tel, vms: normalized });
    vmState.telemetry = tel;
    vmState.list = normalized;
    vmState.bridges = Array.isArray(tel?.bridges) ? tel.bridges : []; // none known: the private network alone
    vmState.loaded = true;
    showLoadState('ready');
    if (!same) {
      renderTelemetry(tel);
      renderVmGrid(vmState.list);
    }
    loadNetworks();
    loadBackupFacts();
    loadLight(lightName);
    if (vmState.window && vmState.window.style.display !== 'none') startLive(vmState.window, refreshLight);
  } catch (err) {
    if (seq !== _dashSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (seededFromSwr && status !== 401 && status !== 403) {
      return;
    }
    if (seededFromSwr) vmState.loaded = false;
    if (hadLoadedBefore) {
      showToast(t('toast.failed_to_load_vm_data', 'Failed to load VM data: {error}', { error: err.message }), 'error');
    } else {
      showLoadState('error', refusalText(err));
      const empty = document.getElementById('vm-empty-state');
      if (empty) empty.hidden = true;
    }
  }
}

/** "New machine": which kind first when light machines are on here (an administrator's choice),
 *  else the virtual machine's flow at once, as before. */
function newMachine() {
  if (vmState.lxc?.here && vmState.lxc.on && lightAdmin())
    return void import('./vm/lxc-cards.js').then((m) => m.openNewMachine(() => openVmCreateWizard()));
  openVmCreateWizard();
}

/** An administrator, once the account is known (never asked before: the route would refuse). */
const lightAdmin = () => userMay('system:config');

/** Light machines (LXC): read for administrators (the route needs system:config).
 *  Their code loads only when there is one to show or the choice to offer. */
async function loadLight(lightName) {
  const box = document.getElementById('vm-ct-grid');
  const answer = lightAdmin()
    ? await Promise.resolve()
        .then(() => api.get('/api/containers'))
        .catch(() => null)
    : null;
  const ok = !!answer && typeof answer === 'object';
  vmState.lxc = ok ? { here: !!answer.here, on: !!answer.on } : null;
  if (ok && answer.here && (answer.on || answer.containers?.length)) {
    (await import('./vm/lxc-cards.js')).drawContainers(answer);
    if (lightName && box) {
      // A Start shortcut reveals the requested card. It never presses its power button.
      const card = [...box.querySelectorAll('[data-ct]')].find((el) => el.getAttribute('data-ct') === lightName);
      if (card instanceof HTMLElement) {
        const search = /** @type {HTMLInputElement | null} */ (document.getElementById('vm-search'));
        if (search) search.value = '';
        applySearch();
        card.tabIndex = -1;
        card.focus({ preventScroll: true });
        card.scrollIntoView?.({ block: 'nearest' });
      }
    }
    return;
  }
  syncLightMachines([]);
  if (box) {
    box.hidden = true;
    box.replaceChildren();
  }
}

/** Create a machine only for those who may (17); the others never see a button that is refused. */
function gateHeader() {
  const manage = mayManageVms();
  for (const id of ['btn-vm-create', 'btn-vm-empty-create']) {
    const el = document.getElementById(id);
    if (el) el.hidden = !manage;
  }
  const tools = document.getElementById('vm-tools-menu');
  if (tools && tools.dataset.built !== String(manage)) {
    tools.dataset.built = String(manage);
    tools.innerHTML = String(
      menuHtml({
        id: 'vm-tools',
        label: TOOLS_ICON,
        icon: true,
        items: toolItems(manage),
        aria: t('vmcv.tools', 'More tools'),
      })
    );
    const wrap = /** @type {HTMLElement | null} */ (tools.querySelector('.vmx-menu-wrap'));
    if (wrap) bindMenu(wrap, runTool);
  }
}

const TOOLS_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);

/** The library's "⋯": the PCI devices and a fresh read (Disc images and Backups have buttons of
 *  their own beside it, VMDiscs board; a phone has no room for Disc images' and finds it here). */
export function toolItems(manage = mayManageVms(), phone = isPhone()) {
  return [
    ...(phone ? [{ cmd: 'isos', label: t('vmcv.discs', 'Disc images') }] : []),
    ...(manage ? [{ cmd: 'devices', label: t('vmpci.devices_btn', 'Devices') }] : []),
    { cmd: 'refresh', label: t('vm.refresh', 'Refresh') },
  ];
}

function runTool(cmd) {
  if (cmd === 'isos') openDiscsPage();
  else if (cmd === 'devices') openVmDevicesPage();
  else if (cmd === 'refresh') loadVmDashboard();
}

/** The search box filters the tiles by name and system, and says when none matches. */
export function applySearch() {
  const box = /** @type {HTMLInputElement | null} */ (document.getElementById('vm-search'));
  const grid = document.getElementById('vm-grid');
  if (!grid) return;
  const q = String(box?.value || '')
    .trim()
    .toLowerCase();
  let shown = 0;
  document.querySelectorAll('#vm-grid [data-vm-id], #vm-ct-grid [data-ct]').forEach((card) => {
    const hit = !q || String(/** @type {HTMLElement} */ (card).dataset.search || '').includes(q);
    /** @type {HTMLElement} */ (card).hidden = !hit;
    if (hit) shown += 1;
  });
  const none = document.getElementById('vm-no-match');
  if (none) none.hidden = !q || shown > 0;
}

function bindLibraryHead() {
  const box = document.getElementById('vm-search');
  if (box && !box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('input', applySearch);
  }
}

/** The light list every ten seconds (no store rewrite on the server); the host's numbers less often. */
export async function refreshLight() {
  _ticks += 1;
  const reads = [api.get('/api/vms?light=1')];
  if (_ticks % TELEMETRY_EVERY === 0 || needsWatching(vmState.list)) reads.push(api.get('/api/vms/telemetry'));
  const [list, tel] = await Promise.all(reads);
  if (Array.isArray(list)) {
    // laid over the full records, never in their place (VM R1): Settings opens from these
    const merged = mergeLight(vmState.list, list);
    vmState.list = merged.list;
    const full = await Promise.all(merged.fresh.map((id) => api.get(`/api/vms/${id}`).catch(() => null)));
    full.forEach(keepFull);
  }
  if (tel) {
    vmState.telemetry = tel;
    renderTelemetry(tel);
  }
  renderVmGrid(vmState.list);
  // light machines on the same beat, once some are shown (their addresses come after a start)
  if (document.querySelector('#vm-ct-grid [data-ct]')) import('./vm/lxc-cards.js').then((m) => m.refreshContainers());
}

/** The newest backup of each machine and which have none (the tiles' line and the Memory card's
 *  "no backup" line); read once per full load, never on the 10-second refresh. */
async function loadBackupFacts() {
  // a reply that is not a promise or a failed read leaves the backup lines out, never the tiles
  const read = (url) =>
    Promise.resolve()
      .then(() => api.get(url))
      .catch(() => null);
  const [backups, plans] = await Promise.all([read('/api/vms/backups'), read('/api/vms/backup-plans')]);
  if (!backups && !plans) return;
  vmState.backups = backupFacts(backups, plans);
  renderVmGrid(vmState.list);
}

/** "2 machines have no backup · Set up": Set up opens the first such machine's Backups. */
function renderBackupLine(vms) {
  const el = document.getElementById('vm-backup-line');
  if (!el) return;
  const words = mayManageVms() ? noBackupWords(vms, vmState.backups) : '';
  el.hidden = !words;
  if (!words) return;
  const first = vms.find((v) => !vmState.backups?.covered.has(String(v.id)));
  el.innerHTML = String(
    html`<i class="vmx-dot" aria-hidden="true"></i><span>${words} · <button type="button" class="vmx-link" data-setup="${first?.id || ''}">${t('vmcv.set_up', 'Set up')}</button></span>`
  );
  const btn = /** @type {HTMLElement | null} */ (el.querySelector('[data-setup]'));
  if (btn) btn.onclick = () => openMachinePage(btn.dataset.setup || '', 'backups');
}

async function loadNetworks() {
  try {
    const nets = await api.get('/api/vms/networks');
    if (Array.isArray(nets)) vmState.networks = nets;
  } catch {
    // an older server has no list of networks: the forms fall back to the bridges above
  }
}

/** The virtualization line's words (its dot keeps the tone). */
function kvmText(badge, text) {
  const words = badge.querySelector('#vm-kvm-words');
  if (words) words.textContent = text;
  else badge.textContent = text;
}

function renderTelemetry(tel) {
  if (!tel) return;
  const kvmBadge = document.getElementById('vm-kvm-badge');
  if (kvmBadge && tel.kvm && tel.kvm.qemu_available === false) {
    // the core image has no QEMU (OPS-11): say so instead of failing on start
    kvmText(kvmBadge, t('vm.core_image', 'No VM support in the core image'));
    kvmBadge.title = t(
      'vm.core_image_hint',
      'Switch to the full image (tag latest instead of latest-core) to run virtual machines.'
    );
    kvmBadge.onclick = null;
    kvmBadge.dataset.tone = 'warn';
  } else if (kvmBadge && tel.kvm) {
    kvmText(kvmBadge, kvmWords(tel.kvm));
    kvmBadge.title = t('ui.view_kvm_diagnostics_fix', 'View KVM diagnostics & fix');
    kvmBadge.onclick = () => openKvmDiagnosticsModal(tel.kvm);
    kvmBadge.dataset.tone = tel.kvm.state === 'active' ? 'ok' : tel.kvm.state === 'restricted' ? 'warn' : 'crit';
  }
  renderMemory(tel.memory_budget);
  renderCpu(tel.cpu_capacity);
  const room = document.getElementById('vm-room');
  if (room) room.textContent = mayManageVms() ? roomWords(tel.memory_budget) : ''; // room for a new machine: only for who may make one
}

/** The Memory card: a bar of what running machines use and what the NAS keeps, with the free room
 *  for machines in GB under it (VMLibrary board); the exact limits stay in "Details for experts". */
export function renderMemory(mem) {
  if (!mem) return;
  const total = Number(mem.total_host_ram_gb) || 0;
  const pct = (gb) => (total ? Math.max(0, Math.min(100, Math.round(((Number(gb) || 0) / total) * 100))) : 0);
  const width = (id, p) => {
    const el = document.getElementById(id);
    if (el) el.style.width = `${p}%`;
  };
  const held = heldMemory(mem); // machines that give memory back count what they really hold
  const active = vmState.lightMachines.filter((c) => ['running', 'frozen'].includes(c.state));
  const complete = active.every((c) => Number.isFinite(c.stats?.memory_bytes));
  const bytes = active.reduce((sum, c) => sum + (Number(c.stats?.memory_bytes) || 0), 0);
  const combined = held.held + bytes / 2 ** 30;
  const run =
    active.length && combined > 0 && total ? Math.max(0.1, Math.min(100, (100 * combined) / total)) : pct(held.held);
  width('vm-seg-running', run);
  const segment = document.getElementById('vm-seg-running');
  if (segment) segment.dataset.active = String(run > 0);
  width('vm-seg-reserve', Math.min(pct(mem.host_reserve_gb), 100 - run));
  const text = (id, s) => {
    const el = document.getElementById(id);
    if (el) el.textContent = s;
  };
  const num = (v) => (typeof v === 'number' ? v : null);
  const gb = (v) => (num(v) === null ? '—' : t('vmcv.gb', '{gb} GB', { gb: v }));
  const safe = num(mem.safe_max_vm_ram_gb);
  // MemAvailable already reflects LXC. Only cap the static ceiling, never charge the guest twice.
  const room = num(mem.safe_headroom_gb);
  const free =
    room !== null && safe !== null && bytes
      ? Math.min(
          room,
          Math.max(0, Math.round((safe - (Number(mem.allocated_vm_ram_gb) || 0) - bytes / 2 ** 30) * 100) / 100)
        )
      : room;
  const used = num(mem.allocated_vm_ram_gb) ?? 0;
  const totalUsed = !complete
    ? '—'
    : bytes
      ? formatBytes(combined * 2 ** 30, { decimals: combined < 1 ? 1 : 2 })
      : gb(held.held);
  text('vm-mem-used', totalUsed);
  const split = document.getElementById('vm-mem-split');
  if (split) {
    // "Full machines hold 4 GB · Light machines use 612 MB", leaving out a part that is zero
    const vmPart = held.held > 0;
    const lightPart = !complete || bytes > 0;
    const vm = gb(held.held);
    const light = complete ? formatBytes(bytes) : '—';
    split.hidden = !active.length || (!vmPart && !lightPart);
    split.textContent = !active.length
      ? ''
      : vmPart && lightPart
        ? t('vmcv.split_both', 'Full machines hold {vm} · Light machines use {light}', { vm, light })
        : vmPart
          ? t('vmcv.split_vm', 'Full machines hold {vm}', { vm })
          : t('vmcv.split_light', 'Light machines use {light}', { light });
  }
  text('vm-mem-back', gb(held.back));
  const backRow = document.getElementById('vm-mem-back-row');
  if (backRow) backRow.hidden = !held.back;
  text('vm-reserve-ram', gb(mem.host_reserve_gb));
  text('vm-mem-free', gb(free));
  text('vm-total-line', total ? t('vmcv.in_nas', '{gb} GB in this Kiboto', { gb: total }) : '');
  // on a phone the card is this one line under the bar (VMPhone board); the legend says it elsewhere
  text(
    'vm-mem-line',
    free === null
      ? ''
      : t('vmcv.mem_phone', '{free} free for machines · {nas} kept for this Kiboto', {
          free: gb(free),
          nas: gb(mem.host_reserve_gb),
        })
  );
  const bar = document.getElementById('vm-memory-segments');
  if (bar)
    bar.setAttribute(
      'aria-label',
      t('vmcv.mem_aria', 'Used by machines {used}, kept for this Kiboto {nas}, free for machines {free}', {
        used: totalUsed,
        nas: gb(mem.host_reserve_gb),
        free: gb(free),
      })
    );
  // a number the server did not send is a dash, never "undefined GB" (VMs report 34)
  let words = '—';
  if (free !== null && safe !== null)
    words = t('vmx.mem_free', '{free} of {safe} GB free · {used} GB in use', { free, safe, used });
  else if (free !== null) words = t('vmm.headroom', '{free} GB free for VMs ({used} GB in use)', { free, used });
  text('vm-headroom-text', words);
  text('vm-total-ram', `${mem.total_host_ram_gb} GB`);
}

function renderCpu(cpu) {
  if (!cpu) return;
  const set = (id, v) => {
    const el = document.getElementById(id);
    if (el) el.textContent = String(v);
  };
  set('vm-cpu-allocated', cpu.allocated_vcpus);
  set('vm-cpu-threads', cpu.host_threads);
  const badge = document.getElementById('vm-cpu-ratio-badge');
  if (!badge) return;
  badge.textContent = cpuShareWords(cpu);
  badge.hidden = !badge.textContent; // an empty pill was drawn without a value
  const note = cpuNote(cpu.status);
  badge.dataset.tone = note.tone;
  set('vm-cpu-note', note.text);
}

/** True when the server sent measured load and memory figures for a machine. */
export function hasMeasuredLoad(vm) {
  if (vm == null) return false;
  if (vm.stats && typeof vm.stats.cpu_pct === 'number' && typeof vm.stats.ram_pct === 'number') return true;
  return typeof vm.cpu_usage_pct === 'number' && typeof vm.ram_usage_pct === 'number';
}

/** What a tile shows beyond its own record: the host's free memory and its newest backup. */
function tileCtx(vm) {
  const at = vmState.backups?.last.get(String(vm.id));
  return {
    kvmFix: vmState.telemetry?.kvm?.remediation || '',
    mem: vmState.telemetry?.memory_budget,
    lastBackup: at ? whenShort(at) : '',
  };
}

function cardNode(vm) {
  const tpl = document.createElement('template');
  const ctx = tileCtx(vm);
  tpl.innerHTML = String(cardHtml(vm, ctx)).trim();
  const card = /** @type {HTMLElement} */ (tpl.content.firstElementChild);
  card.dataset.lastBackup = ctx.lastBackup;
  return card;
}

/** The tile's layout key: its record's and what its context adds (a memory problem, a backup). */
function tileKey(vm, index) {
  const ctx = tileCtx(vm);
  return `${cardStructKey(vm, index)}|${roomProblem(vm, ctx.mem)}|${ctx.lastBackup}`;
}

/** Light machines arrive separately, sometimes after an empty VM list or a power action. */
export function syncLightMachines(list) {
  vmState.lightMachines = list;
  const counter = document.getElementById('vm-summary');
  if (counter) counter.dataset.lights = String(list.length > 0);
  const vms = vmState.list || [];
  renderSummary(vms.filter((v) => !v.template));
  renderMemory(vmState.telemetry?.memory_budget);
  libraryEmpty(!vms.length && !list.length);
  applySearch();
}

function libraryEmpty(empty) {
  const emptyState = document.getElementById('vm-empty-state');
  if (emptyState) emptyState.hidden = !empty;
  const tile = document.getElementById('vm-new-tile');
  if (tile) tile.hidden = empty || !mayManageVms();
  const search = document.getElementById('vm-search-box');
  if (search) search.hidden = empty;
}

/** The head's counts, each with a coloured dot. */
function renderSummary(vms) {
  const summary = document.getElementById('vm-summary');
  if (!summary) return;
  const mem = vmState.telemetry?.memory_budget;
  const lights = vmState.lightMachines
    .filter((c) => ['running', 'stopped', 'frozen'].includes(c.state))
    .map((c) => ({
      state: c.state === 'frozen' ? 'paused' : c.state,
      light: true,
      failed: c.desktop?.state === 'failed',
    }));
  const all = [...(vms || []), ...lights];
  // a light machine whose desktop could not be added or removed needs a look, as the card says
  const parts = all.length ? summaryParts(all, (v) => (v.light ? !!v.failed : !!roomProblem(v, mem))) : [];
  summary.innerHTML = String(
    html`${parts.map((p) => html`<span class="vmx-count" data-tone="${p.tone}"><i class="vmx-dot" aria-hidden="true"></i>${p.text}</span>`)}`
  );
}

function wireCard(card) {
  sizeBars(card);
  card
    .querySelectorAll('.vmx-menu-wrap')
    .forEach((wrap) =>
      bindMenu(/** @type {HTMLElement} */ (wrap), (cmd) => runCardAction(card.dataset.vmId || '', cmd))
    );
}

/** Draws the cards; a card is rebuilt only when its layout changes, else its numbers are patched.
 *  A card whose menu is open keeps its markup until the menu closes. */
export function renderVmGrid(vms) {
  // an open screen's Power menu follows the list (console-extras.js)
  window.dispatchEvent(new CustomEvent('vm-list-updated'));
  const grid = document.getElementById('vm-grid');
  // templates never start: their own section, out of the counts (vm_templates)
  const machines = (vms || []).filter((v) => !v.template);
  renderSummary(machines);
  renderBackupLine(machines);
  if (!grid) return;
  recordHistory(vms);
  refreshPage();
  const empty = !vms?.length && !vmState.lightMachines.length;
  libraryEmpty(empty);
  const templates = (vms || []).filter((v) => v.template);
  const head = document.getElementById('vm-tpl-head');
  if (head) head.hidden = !templates.length;
  const tplGrid = document.getElementById('vm-tpl-grid');
  if (tplGrid) drawCards(tplGrid, templates);
  if (empty) {
    grid.innerHTML = '';
    return;
  }
  drawCards(grid, machines);
  applySearch();
  watchThumbs(grid);
  if (grid.querySelector('img[data-vm-thumb]:not([data-wired])')) refreshShots(grid);
}

/** Keyed reconciliation (AGENTS.md §1.3): keep each card node between refreshes. */
function drawCards(grid, vms) {
  reconcileKeyedTable(
    grid,
    vms,
    (vm) => vm.id,
    (vm) => {
      const card = cardNode(vm);
      card.dataset.structKey = tileKey(vm, vms.indexOf(vm));
      wireCard(card);
      return card;
    },
    (card, vm) => {
      const key = tileKey(vm, vms.indexOf(vm));
      const menuOpen = !!card.querySelector('.vmx-menu-btn[aria-expanded="true"]');
      if (card.dataset.structKey === key || menuOpen) {
        patchLive(card, vm);
        return;
      }
      const fresh = cardNode(vm);
      card.innerHTML = fresh.innerHTML;
      for (const { name, value } of Array.from(fresh.attributes)) card.setAttribute(name, value);
      card.dataset.structKey = key;
      wireCard(card);
    }
  );
}

// One delegated handler for the buttons on the cards (the menus call runCardAction themselves)
function bindGrid(grid) {
  if (!grid || grid.dataset.bound) return;
  grid.dataset.bound = '1';
  grid.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const btn = /** @type {HTMLElement | null} */ (el.closest('button[data-act]'));
    const card = /** @type {HTMLElement | null} */ (el.closest('[data-vm-id]'));
    if (!card) return;
    const id = card.dataset.vmId || '';
    if (btn && !(btn.dataset.act === 'page' && isPhone())) {
      e.stopPropagation();
      runCardAction(id, btn.dataset.act || '');
    } else if (btn || !el.closest('button, a, input, select, .vmx-menu-wrap')) {
      // a click on the tile opens its page; on a phone it raises the machine's sheet (VMPhone)
      if (isPhone()) openPhoneSheet(id, openMachinePage);
      else openMachinePage(id);
    }
  });
}

async function copyText(text, said) {
  const ok = await copyToClipboard(text);
  showToast(
    ok ? said : t('vmx.copy_failed', 'This browser did not allow copying. Select the text and copy it.'),
    ok ? 'info' : 'warning'
  );
}

const POWER = new Set(['start', 'stop', 'restart', 'force_restart', 'pause', 'resume', 'force_off']);

/**
 * Runs what a card button or menu item asks for.
 * @param {string} vmId
 * @param {string} act
 */
export function runCardAction(vmId, act) {
  const vm = vmState.list.find((v) => v.id === vmId);
  if (!vm) return;
  const name = vm.name || t('vmm.appliance', 'Virtual machine');
  const ip = shownIp(vm);
  if (POWER.has(act)) return powerAction(vm, act);
  const acts = {
    screen: () => openVmConsole(vmId, name, 'gui'),
    'screen-window': () => openVmConsoleSeparateWindow(vmId, name, 'gui'),
    serial: () => openVmConsole(vmId, name, 'cli'),
    web: () => ip && window.open(`http://${ip}`, '_blank', 'noopener'),
    rdp: () =>
      copyText(`${ip}:3389`, t('toast.copied_rdp_address_2', "Copied RDP Address '{uri}'", { uri: `${ip}:3389` })),
    ssh: () =>
      copyText(sshCommand(vm), t('toast.copied_to_clipboard', "Copied '{cmd}' to clipboard", { cmd: sshCommand(vm) })),
    'copy-ip': () => copyText(ip, t('toast.copied_to_clipboard_4', 'Copied {ip} to clipboard', { ip })),
    all: () => openVmConnectModal(vmId),
    page: () => openMachinePage(vmId),
    details: () => openMachinePage(vmId, 'overview'),
    edit: () => openVmEditModal(vmId),
    usb: () => openMachinePage(vmId, 'devices'),
    snapshots: () => openMachinePage(vmId, 'snapshots'),
    backups: () => openMachinePage(vmId, 'backups'),
    why: () => openWhyStoppedFor(vmId),
    room: () => openRoomProblem(vmId, { onEdit: () => openMachinePage(vmId, 'settings') }),
    clone: () => openCloneDialog(vm),
    export: () => openExportDialog(vm),
    'copy-out': () => import('./vm/copy-out.js').then((m) => m.openCopyOutDialog(vm)),
    'make-template': () => import('./vm/templates.js').then((m) => m.openMakeTemplateDialog(vm)),
    'from-template': () => import('./vm/templates.js').then((m) => m.openFromTemplateDialog(vm)),
    'free-space': () => openFreeSpaceDialog(vm),
    'free-kept': () => openKeptCopyDialog(vm),
    'give-back': () => setGiveBack(vm, true),
    'give-back-no': () => setGiveBack(vm, false),
    eject: () => ejectDisc(vm),
    delete: () => deleteVm(vm),
  };
  acts[act]?.();
}

function openWhyStoppedFor(vmId) {
  return openWhyStopped(vmId, {
    onEdit: () => openVmEditModal(vmId),
    onStart: () => runCardAction(vmId, 'start'),
    onChecks: () => openKvmDiagnosticsModal(),
  });
}

/** "Why it stopped" from the alert that a machine stopped by itself (its entry's Open in the bell, a
 *  tap on the phone's push: #/vms/why/<id>): the window on that machine's page with the dialog over
 *  it. A machine that is gone (deleted since) opens the window alone, without an error.
 *  @param {string} vmId */
export async function openVmWhyStopped(vmId) {
  if (!window._vmManagerInitialized) initVmManager();
  window.openVmManager?.();
  const known = () => !!vmId && vmState.list.some((v) => v.id === vmId);
  if (!known()) await loadVmDashboard();
  if (!known()) return false;
  await openMachinePage(vmId);
  await openWhyStoppedFor(vmId);
  return true;
}

/** Machines with a power action on its way: a second press (a double-click on Start) sends nothing. */
const powerBusy = new Set();

/** Disables or enables a machine's buttons (its tile and its open page, "Turn off now" too: 23)
 *  while its power action is on its way. */
function cardButtonsBusy(vmId, busy) {
  const places = [...document.querySelectorAll('[data-vm-id], [data-vm-page]')].filter((c) => {
    const d = /** @type {HTMLElement} */ (c).dataset;
    return d.vmId === vmId || d.vmPage === vmId;
  });
  places.forEach((p) =>
    p.querySelectorAll('.vmx-act').forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = busy))
  );
}

/** The request for a power action: Restart is the clean restart (its own endpoint, it answers at
 *  once and the list follows it); everything else, Force restart included, is an action. */
function powerRequest(vm, action) {
  if (action === 'restart') return api.post(`/api/vms/${vm.id}/clean-restart`, {});
  return api.post(`/api/vms/${vm.id}/action`, { action });
}

function powerAction(vm, action) {
  const name = vm.name;
  // Shut down, Turn off now and Restart are asked about first (SET-07)
  askPower(action, name, async () => {
    if (powerBusy.has(vm.id)) return;
    powerBusy.add(vm.id);
    cardButtonsBusy(vm.id, true);
    try {
      const res = await powerRequest(vm, action);
      const said = powerToast(action, res?.state, name);
      const slow =
        action === 'start' || action === 'force_restart'
          ? slowStartText(res, name, vmState.telemetry?.kvm?.remediation || '')
          : '';
      showToast(slow || said.text, slow ? 'warning' : said.tone);
      for (const warning of startWarnings(res)) showToast(warning, 'warning'); // Windows 11 without its TPM
      loadVmDashboard();
    } catch (err) {
      if (action === 'start' || action === 'force_restart') {
        openQemuErrorModal(name, refusalText(err), vm.id);
        loadVmDashboard();
      } else {
        showToast(t('toast.action_failed', 'Action failed: {errorDetail}', { errorDetail: refusalText(err) }), 'error');
      }
    } finally {
      powerBusy.delete(vm.id);
      cardButtonsBusy(vm.id, false);
    }
  });
}

async function ejectDisc(vm) {
  try {
    await api.post(`/api/vms/${vm.id}/eject`, {});
    showToast(
      t('vmx.ejected', 'The installer disc is out. {name} starts from its disk next time.', { name: vm.name }),
      'success'
    );
    loadVmDashboard();
  } catch (err) {
    showToast(
      t('vmx.eject_failed', 'The disc was not ejected: {error}', { error: err.message || err.detail }),
      'error'
    );
  }
}

function deleteVm(vm) {
  showConfirmToast(
    t('vm.delete', 'Delete'),
    // the disks and snapshots go with it unless "Keep its disks" is ticked (off: as before); VM
    // backups live in the backup list and stay (VMs report 25)
    t('vmdel.ask', 'Delete {name}? Its disks and snapshots are erased unless you keep them. Backups are kept.', {
      name: vm.name,
    }),
    async (/** @type {{ ticked?: boolean } | undefined} */ answer) => {
      const keep = !!answer?.ticked;
      try {
        await api.delete(`/api/vms/${vm.id}${keep ? '?purge_disks=false' : ''}`, { confirmed: true });
        showToast(t('toast.vm_deleted', "VM '{vmName}' deleted", { vmName: vm.name }), 'success');
        closeMachinePage();
        loadVmDashboard();
      } catch (err) {
        showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: err.message }), 'error');
      }
    },
    null,
    {
      okText: t('vm.delete_vm', 'Delete VM'),
      destructive: true,
      typeToConfirm: vm.name,
      tick: { label: t('vmdel.keep', 'Keep its disks'), note: (on) => (on ? keptDisksWords(vm) : ''), calm: true },
    }
  );
}

/** Where a deleted machine's kept disks stay: the folder of its system disk, snapshots inside them. */
export function keptDisksWords(vm) {
  const path = String(vm?.disk_path || '');
  const folder = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) || '/' : '';
  return folder
    ? t('vmdel.kept_in', 'Its disks stay in {folder}, with their snapshots.', { folder })
    : t('vmdel.kept', 'Its disks stay in its folder on the pool, with their snapshots.');
}
setStateHooks('vm', {
  serializeState: () => {
    const q = /** @type {HTMLInputElement | null} */ (document.getElementById('vm-search-input'))?.value || '';
    const sc = Math.round(document.querySelector('#vm-manager-window .vmx-body')?.scrollTop || 0);
    return { v: 1, q: q.slice(0, 120), sc };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('vm-search-input'));
    if (inp && typeof snap.q === 'string' && snap.q) {
      inp.value = snap.q.slice(0, 120);
      inp.dispatchEvent(new Event('input', { bubbles: true }));
    }
    const body = document.querySelector('#vm-manager-window .vmx-body');
    if (body && Number.isFinite(snap.sc) && snap.sc > 0) body.scrollTop = snap.sc;
  },
});
