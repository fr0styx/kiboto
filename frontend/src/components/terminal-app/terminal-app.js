/**
 * Built-in multi-tab admin Terminal app (Wave 1, canvas revamp).
 * Supports host PTY shells (Kiboto OS + opt-in Companion, gated by admin password elevation)
 * and Docker container shells (both editions), with grouped read-only quick diagnostic checks.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { watchSideScroll } from '../../side-scroll.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { askElevationPassword, needsPassword } from '../elevation-password.js';
import { createTerminalView } from '../terminal-view.js';
import '../../styles/terminal-lazy.css';

await loadTexts('terminal');
addLateIcons();

export const WIN_ID = 'terminal-window';
export const DOCK_ID = 'terminal';
export const ICON = '#i-terminal';

const MIN_FONT = 10;
const MAX_FONT = 20;
const IDLE_PRESETS = [300, 900, 1800, 3600];

const QUICK_CHECK_LABEL_KEYS = {
  uptime: () => t('term.qc_uptime', 'Uptime & load'),
  disk: () => t('term.qc_disk', 'Disk space'),
  memory: () => t('term.qc_memory', 'Memory usage'),
  network: () => t('term.qc_network', 'Network addresses'),
  top_cpu: () => t('term.qc_top_cpu', 'Top CPU processes'),
  zpool: () => t('term.qc_zpool', 'ZFS pool status'),
  uname: () => t('term.qc_uname', 'Kernel & OS'),
  docker_ps: () => t('term.qc_docker_ps', 'Running containers'),
};

const QUICK_CHECK_DESC_KEYS = {
  uptime: () => t('term.qc_desc_uptime', 'Shows how long the machine has been running and current load.'),
  disk: () => t('term.qc_desc_disk', 'Shows free and used space on each mounted volume.'),
  memory: () => t('term.qc_desc_memory', 'Shows available and used memory and swap.'),
  network: () => t('term.qc_desc_network', 'Lists active network interfaces and IP addresses.'),
  top_cpu: () => t('term.qc_desc_top_cpu', 'Lists processes using the most CPU time right now.'),
  zpool: () => t('term.qc_desc_zpool', 'Checks health and status of ZFS storage pools.'),
  uname: () => t('term.qc_desc_uname', 'Shows Linux kernel and operating system version.'),
  docker_ps: () => t('term.qc_desc_docker_ps', 'Lists running containers and how long each has been up.'),
};

const QUICK_CHECK_GROUP_MAP = {
  uptime: 'system',
  uname: 'system',
  top_cpu: 'system',
  memory: 'system',
  disk: 'storage',
  zpool: 'storage',
  network: 'network',
  docker_ps: 'docker',
};

const QUICK_GROUPS = [
  { id: 'system', label: () => t('term.qc_group_system', 'System') },
  { id: 'storage', label: () => t('term.qc_group_storage', 'Storage') },
  { id: 'network', label: () => t('term.qc_group_network', 'Network') },
  { id: 'docker', label: () => t('term.qc_group_docker', 'Docker') },
];

/**
 * @typedef {{
 *   id: string,
 *   kind: 'host' | 'container',
 *   label: string,
 *   containerId: string,
 *   shell: string,
 *   status: 'connecting' | 'open' | 'closed',
 *   hasConnectedBefore: boolean,
 *   needsAuth: boolean,
 *   cols: number,
 *   rows: number,
 *   connectSeq: number,
 *   ws: WebSocket | null,
 *   view: any,
 *   paneEl: HTMLElement | null,
 * }} TermTab
 */

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('term.title', 'Terminal');

/** @type {TermTab[]} */
let _tabs = [];
let _activeId = '';
let _nextSeq = 1;
let _fontSize = 13;
let _shellChoice = '/bin/sh';
let _launcherOpen = false;
let _settingsOpen = false;
let _quickOpen = false;
let _phoneView = 'main';
let _hostNeedsAuth = false;
let _errorMsg = '';
/** @type {any} */
let _targets = null;
let _lastPanelKey = '';
let _lastEmptyKey = '';
let _lastSidebarKey = '';
/** @type {(() => void) | null} */
let _stopTabScroll = null;

function activeTab() {
  return _tabs.find((x) => x.id === _activeId) || _tabs[0] || null;
}

function detachSocket(tab) {
  const ws = tab.ws;
  if (!ws) return;
  tab.ws = null;
  try {
    ws.onopen = null;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
      ws.close(1000);
    }
  } catch {
    // ignore socket teardown errors
  }
}

function hideWindow(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

function disposeTab(tab) {
  tab.connectSeq += 1;
  detachSocket(tab);
  tab.view?.dispose?.();
  tab.view = null;
  tab.paneEl?.remove();
  tab.paneEl = null;
}

export function closeTerminalApp() {
  const win = document.getElementById(WIN_ID);
  for (const tab of _tabs) disposeTab(tab);
  _tabs = [];
  _activeId = '';
  _launcherOpen = false;
  _settingsOpen = false;
  _quickOpen = false;
  _phoneView = 'main';
  _hostNeedsAuth = false;
  _errorMsg = '';
  _lastPanelKey = '';
  _lastEmptyKey = '';
  _lastSidebarKey = '';
  _stopTabScroll?.();
  _stopTabScroll = null;
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-tmw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window terminal-window terminal-app-window" role="dialog" aria-labelledby="tm-win-title" data-phone-head="1" data-phone-view="main">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic tm-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="tm-win-title" data-i18n="term.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="tm-shell" id="tm-shell">
        <aside class="tm-sidebar" id="tm-sidebar" aria-label="${t('term.targets_nav', 'Shell targets')}"></aside>
        <div class="tm-main-col" id="tm-main-col">
          <header class="tm-top-strip" id="tm-top-strip">
            <button type="button" class="tm-btn is-ghost tm-phone-back" data-tm-act="show-targets" aria-label="${t('term.back_targets', 'Targets')}">
              <span aria-hidden="true">‹</span>
              <span>${t('term.back_targets', 'Targets')}</span>
            </button>
            <div class="tm-tabs" id="tm-tabs" role="tablist" aria-label="${t('term.open_tabs', 'Open terminal sessions')}" data-side-scroll></div>
            <div class="tm-toolbar" id="tm-toolbar"></div>
          </header>
          <div id="tm-banner-slot"></div>
          <div id="tm-panel-slot"></div>
          <div class="tm-workspace">
            <div class="tm-viewport-wrap">
              <div class="tm-viewport" id="tm-viewport">
                <div class="tm-stage" id="tm-stage"></div>
                <div class="tm-statusbar" id="tm-statusbar"></div>
              </div>
            </div>
            <aside class="tm-drawer" id="tm-drawer" hidden aria-label="${t('term.quick_checks', 'Quick checks')}"></aside>
          </div>
        </div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  const tabsEl = /** @type {HTMLElement | null} */ (win.querySelector('#tm-tabs'));
  if (tabsEl) _stopTabScroll = watchSideScroll(tabsEl);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    d.restore?.(DOCK_ID);
  }
  restoreWindowSnap?.(win, DOCK_ID);
  bringToFront?.(win);
  return win;
}

function setPhoneView(view) {
  _phoneView = view === 'targets' ? 'targets' : 'main';
  const win = document.getElementById(WIN_ID);
  if (win) win.dataset.phoneView = _phoneView;
}

async function fetchTargets() {
  try {
    _targets = await api.get('/api/terminal/targets');
    _errorMsg = '';
  } catch (err) {
    _errorMsg = (err && err.message) || t('term.targets_failed', 'Could not load available shells.');
  }
  renderChrome();
}

async function fetchWsTicket() {
  try {
    const res = await api.post('/api/auth/ticket');
    return (res && res.ticket) || '';
  } catch {
    return '';
  }
}

async function requestHostPermit() {
  try {
    const res = await api.post('/api/terminal/host/permit', {});
    _hostNeedsAuth = false;
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
      _hostNeedsAuth = true;
      _errorMsg = (err && err.message) || t('term.permit_failed', 'Could not authorize host shell.');
      renderChrome();
      return '';
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(body, (creds) => api.post('/api/terminal/host/permit', creds), {
        title: t('term.elev_host_title', 'Open host shell?'),
        body: t('term.elev_host_body', 'Enter your administrator password to open a shell on this machine.'),
        allow: t('term.elev_host_allow', 'Open shell'),
      });
      _hostNeedsAuth = !ans?.permit;
      return ans?.permit || '';
    } catch (elevErr) {
      _hostNeedsAuth = true;
      _errorMsg = (elevErr && elevErr.message) || t('term.permit_failed', 'Could not authorize host shell.');
      renderChrome();
      return '';
    }
  }
}

async function requestContainerPermit(cid, name) {
  const url = `/api/docker/containers/${encodeURIComponent(cid)}/terminal/permit`;
  try {
    const res = await api.post(url, {});
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
      _errorMsg = (err && err.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(body, (creds) => api.post(url, creds), {
        title: t('term.elev_container_title', 'Open shell in {name}?', { name }),
        serverBody: true,
        allow: t('term.elev_host_allow', 'Open shell'),
      });
      return ans?.permit || '';
    } catch (elevErr) {
      _errorMsg = (elevErr && elevErr.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
  }
}

function sendTabResize(tab, cols, rows) {
  tab.cols = Number(cols) || tab.cols || 0;
  tab.rows = Number(rows) || tab.rows || 0;
  if (tab.id === _activeId) renderStatusBar();
  if (tab.ws && tab.ws.readyState === WebSocket.OPEN) {
    try {
      tab.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
    } catch {
      // ignore closed socket resize
    }
  }
}

function sendTabInput(tab, text) {
  if (!tab?.ws || tab.ws.readyState !== WebSocket.OPEN) return false;
  tab.ws.send(new TextEncoder().encode(text));
  return true;
}

async function connectTab(tab) {
  const seq = ++tab.connectSeq;
  detachSocket(tab);
  tab.status = 'connecting';
  tab.needsAuth = false;
  renderChrome();
  tab.view?.writeln(`\x1b[90m${t('term.connecting_line', 'Connecting to {name}…', { name: tab.label })}\x1b[0m`);

  const permit =
    tab.kind === 'host' ? await requestHostPermit() : await requestContainerPermit(tab.containerId, tab.label);
  if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;
  if (!permit) {
    tab.status = 'closed';
    tab.needsAuth = tab.kind === 'host';
    tab.view?.writeln(`\x1b[90m${t('term.not_opened', '[Session not opened]')}\x1b[0m`);
    renderChrome();
    return;
  }
  const ticket = await fetchWsTicket();
  if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;

  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = window.location.host || '127.0.0.1:8082';
  const qs = new URLSearchParams();
  qs.set('permit', permit);
  if (ticket) qs.set('ticket', ticket);
  let wsPath;
  if (tab.kind === 'host') {
    wsPath = `/api/terminal/host/ws?${qs.toString()}`;
  } else {
    qs.set('shell', tab.shell || '/bin/sh');
    wsPath = `/api/docker/containers/${encodeURIComponent(tab.containerId)}/terminal/ws?${qs.toString()}`;
  }

  try {
    const ws = new WebSocket(`${proto}//${host}${wsPath}`);
    ws.binaryType = 'arraybuffer';
    tab.ws = ws;
    ws.onopen = () => {
      if (tab.ws !== ws) return;
      tab.status = 'open';
      tab.hasConnectedBefore = true;
      tab.needsAuth = false;
      if (tab.kind === 'host') _hostNeedsAuth = false;
      const sz = tab.view?.size?.();
      if (sz) sendTabResize(tab, sz.cols, sz.rows);
      tab.view?.focus?.();
      renderChrome();
    };
    ws.onmessage = (ev) => {
      if (tab.ws !== ws) return;
      tab.view?.write?.(ev.data);
    };
    ws.onerror = () => {
      if (tab.ws !== ws) return;
      tab.view?.writeln(`\r\n\x1b[31m${t('term.conn_error', '[Connection error]')}\x1b[0m`);
    };
    ws.onclose = (ev) => {
      if (tab.ws !== ws) return;
      tab.status = 'closed';
      tab.ws = null;
      const reason = ev?.reason ? ` (${ev.reason})` : '';
      tab.view?.writeln(`\r\n\x1b[90m${t('term.disconnected_line', '[Session closed]')}${reason}\x1b[0m`);
      renderChrome();
    };
  } catch (err) {
    if (tab.connectSeq !== seq) return;
    tab.status = 'closed';
    tab.view?.writeln(`\r\n\x1b[31m${(err && err.message) || t('term.conn_error', '[Connection error]')}\x1b[0m`);
    renderChrome();
  }
}

export async function openSessionTab(spec) {
  const maxTabs = Number(_targets?.max_tabs || 8);
  if (_tabs.length >= maxTabs) {
    showToast(t('term.max_tabs', 'Close an open tab before starting another.'), 'warning');
    return null;
  }
  const stage = document.getElementById('tm-stage');
  if (!stage) return null;
  const id = `tm-tab-${_nextSeq++}`;
  const isHost = spec.kind === 'host';
  const label = isHost ? t('term.host_shell', 'Host shell') : spec.name || spec.containerId;
  const pane = document.createElement('div');
  pane.className = 'tm-pane';
  pane.dataset.tmPane = id;
  stage.appendChild(pane);

  /** @type {TermTab} */
  const tab = {
    id,
    kind: isHost ? 'host' : 'container',
    label,
    containerId: isHost ? '' : String(spec.containerId || ''),
    shell: isHost ? '' : spec.shell || _shellChoice,
    status: 'connecting',
    hasConnectedBefore: false,
    needsAuth: false,
    cols: 0,
    rows: 0,
    connectSeq: 0,
    ws: null,
    view: null,
    paneEl: pane,
  };
  tab.view = createTerminalView(pane, {
    fontSize: _fontSize,
    onData: (d) => sendTabInput(tab, d),
    onResize: (cols, rows) => sendTabResize(tab, cols, rows),
  });
  const initSz = tab.view?.size?.();
  if (initSz) {
    tab.cols = Number(initSz.cols) || 0;
    tab.rows = Number(initSz.rows) || 0;
  }
  _tabs.push(tab);
  _activeId = id;
  _launcherOpen = false;
  setPhoneView('main');
  renderChrome();
  await connectTab(tab);
  return tab;
}

function closeSessionTab(tabId) {
  const idx = _tabs.findIndex((x) => x.id === tabId);
  if (idx === -1) return;
  const [tab] = _tabs.splice(idx, 1);
  disposeTab(tab);
  if (_activeId === tabId) {
    const next = _tabs[Math.min(idx, _tabs.length - 1)];
    _activeId = next ? next.id : '';
  }
  renderChrome();
}

function sidebarStateKey() {
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  const active = activeTab();
  const activeKey = active ? `${active.kind}:${active.containerId}:${active.status}` : 'none';
  const counts = {};
  for (const tb of _tabs) {
    const k = tb.kind === 'host' ? 'host' : tb.containerId;
    counts[k] = (counts[k] || 0) + 1;
  }
  const cKey = containers.map((c) => `${c.id}:${c.name}:${c.state || ''}:${counts[c.id] || 0}`).join(',');
  return `${_launcherOpen ? 1 : 0}|${hostOn ? 1 : 0}|${_hostNeedsAuth ? 1 : 0}|${_shellChoice}|${_tabs.length}|${counts.host || 0}|${activeKey}|${cKey}`;
}

function renderSidebar() {
  const el = document.getElementById('tm-sidebar');
  if (!el) return;
  const key = sidebarStateKey();
  if (key === _lastSidebarKey) return;
  _lastSidebarKey = key;

  const hostOn = Boolean(_targets?.host_shell_enabled);
  const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  const active = activeTab();
  const hostActive = active?.kind === 'host';
  const hostTabs = _tabs.filter((x) => x.kind === 'host').length;

  let hostDotCls = 'is-ok';
  let hostStatusWord = t('term.status_ready', 'Ready');
  if (!hostOn) {
    hostDotCls = 'is-warn';
    hostStatusWord = t('term.status_off', 'Turned off in settings');
  } else if (_hostNeedsAuth || (active?.kind === 'host' && active.needsAuth)) {
    hostDotCls = 'is-warn';
    hostStatusWord = t('term.status_password', 'Password needed');
  }

  const launcherOpts = _launcherOpen
    ? html`<div class="tm-launcher-opts">
        <div class="tm-launcher-head">
          <span class="tm-launcher-title">${t('term.start_session', 'Start a new shell')}</span>
          <button type="button" class="tm-icon-btn" data-tm-act="refresh-targets" title="${t('term.refresh', 'Refresh')}" aria-label="${t('term.refresh', 'Refresh')}">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-refresh"/></svg>
          </button>
        </div>
        <div class="tm-launcher-row">
          <label for="tm-shell-select" class="tm-field-label">${t('term.container_shell', 'Container shell:')}</label>
          <select id="tm-shell-select" class="tm-select">
            <option value="/bin/sh" ${_shellChoice === '/bin/sh' ? raw('selected') : raw('')}>/bin/sh</option>
            <option value="/bin/bash" ${_shellChoice === '/bin/bash' ? raw('selected') : raw('')}>/bin/bash</option>
          </select>
        </div>
      </div>`
    : raw('');

  const containerRows = containers.length
    ? containers
        .map((c) => {
          const isSelected = active?.kind === 'container' && active.containerId === c.id;
          const count = _tabs.filter((x) => x.kind === 'container' && x.containerId === c.id).length;
          const running = !c.state || c.state === 'running';
          return html`<button type="button" class="tm-target-row${isSelected ? ' is-active' : ''}" data-tm-open-cid="${c.id}" data-tm-open-name="${c.name}" title="${c.image || c.name}">
            <span class="tm-status-dot ${running ? 'is-ok' : 'is-muted'}" aria-hidden="true"></span>
            <span class="tm-target-name">${c.name}</span>
            ${count > 0 ? html`<span class="tm-count-badge">${count}</span>` : raw('')}
          </button>`;
        })
        .join('')
    : html`<p class="tm-side-empty">${t('term.no_containers', 'No running containers found.')}</p>`;

  el.innerHTML = html`
    <div class="tm-side-top">
      ${_tabs.length > 0 ? html`<button type="button" class="tm-btn is-ghost tm-phone-close-targets" data-tm-act="show-main"><span aria-hidden="true">‹</span><span>${t('term.back_session', 'Back to session')}</span></button>` : raw('')}
      <button type="button" class="tm-btn is-primary is-block tm-new-btn" data-tm-act="toggle-launcher" aria-pressed="${_launcherOpen ? 'true' : 'false'}">
        <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-plus"/></svg>
        <span>${t('term.new_session', 'New session')}</span>
      </button>
      ${launcherOpts}
    </div>
    <div class="tm-side-scroll">
      <div class="tm-side-group">
        <div class="tm-side-heading-row">
          <span class="tm-side-heading">${t('term.this_machine', 'This machine')}</span>
        </div>
        <button type="button" class="tm-host-card${hostActive ? ' is-active' : ''}" data-tm-act="open-host" title="${hostOn ? t('term.open_host', 'Open host shell') : t('term.host_off_tip', 'Enable host shell in Terminal settings')}" ${hostOn ? raw('') : raw('disabled')}>
          <span class="tm-host-head">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="${ICON}"/></svg>
            <span class="tm-host-title">${t('term.host_shell', 'Host shell')}</span>
            ${hostTabs > 0 ? html`<span class="tm-count-badge">${hostTabs}</span>` : raw('')}
          </span>
          <span class="tm-host-status">
            <span class="tm-status-dot ${hostDotCls}" aria-hidden="true"></span>
            <span class="tm-host-status-text">${hostStatusWord}</span>
          </span>
        </button>
      </div>
      <div class="tm-side-group">
        <div class="tm-side-heading-row">
          <span class="tm-side-heading">${t('term.running_apps', 'Running apps')}</span>
          <span class="tm-side-count">${containers.length}</span>
          <button type="button" class="tm-icon-btn" data-tm-act="refresh-targets" title="${t('term.refresh', 'Refresh')}" aria-label="${t('term.refresh', 'Refresh')}">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-refresh"/></svg>
          </button>
        </div>
        <div class="tm-target-list">${raw(containerRows)}</div>
      </div>
    </div>
    <div class="tm-side-foot">
      <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-shield"/></svg>
      <span>${t('term.audit_note', 'Sessions are recorded in History.')}</span>
    </div>
  `;
}

function syncStageVisibility() {
  const stage = document.getElementById('tm-stage');
  if (!stage) return;
  const empty = stage.querySelector('#tm-empty-state');
  if (!_tabs.length) {
    const hostOn = Boolean(_targets?.host_shell_enabled);
    const hasContainers = Array.isArray(_targets?.containers) && _targets.containers.length > 0;
    const emptyKey = `empty:${hostOn ? 1 : 0}:${hasContainers ? 1 : 0}`;
    if (!empty || _lastEmptyKey !== emptyKey) {
      empty?.remove();
      _lastEmptyKey = emptyKey;
      const wrap = document.createElement('div');
      wrap.id = 'tm-empty-state';
      wrap.className = 'tm-empty';
      wrap.innerHTML = hostOn
        ? html`<div class="tm-empty-card">
            <span class="tm-empty-icon" aria-hidden="true">
              <svg class="ic tm-empty-svg"><use href="${ICON}"/></svg>
            </span>
            <h3 class="tm-empty-title">${t('term.empty_title', 'No active terminal tabs')}</h3>
            <p class="tm-empty-sub">${t('term.gate_ready_body', 'Pick a running app from the sidebar, or unlock a shell on this machine. Host sessions ask for your administrator password and are recorded in History.')}</p>
            <div class="tm-empty-actions">
              <button type="button" class="tm-btn is-primary" data-tm-act="open-host">${t('term.unlock_host', 'Unlock host shell')}</button>
              <button type="button" class="tm-btn is-ghost tm-phone-pick" data-tm-act="show-targets">${t('term.choose_container', 'Choose a container…')}</button>
            </div>
          </div>`
        : html`<div class="tm-empty-card">
            <span class="tm-empty-icon is-warn" aria-hidden="true">
              <svg class="ic tm-empty-svg"><use href="#i-shield"/></svg>
            </span>
            <h3 class="tm-empty-title">${t('term.gate_off_title', 'Host shell is turned off')}</h3>
            <p class="tm-empty-sub">${t('term.gate_off_body', 'Host shell access starts off in Companion mode. Turn it on with your administrator password, or pick a running app from the sidebar.')}</p>
            <div class="tm-empty-actions">
              <button type="button" class="tm-btn is-primary" data-tm-act="toggle-host-setting">${t('term.enable_host', 'Enable host shell')}</button>
              <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-settings">${t('term.settings', 'Settings')}</button>
              <button type="button" class="tm-btn is-ghost tm-phone-pick" data-tm-act="show-targets">${t('term.choose_container', 'Choose a container…')}</button>
            </div>
          </div>`;
      stage.appendChild(wrap);
    }
  } else if (empty) {
    empty.remove();
    _lastEmptyKey = '';
  }
  for (const tab of _tabs) {
    if (!tab.paneEl) continue;
    const isActive = tab.id === _activeId;
    tab.paneEl.hidden = !isActive;
    if (isActive) {
      tab.view?.refit?.();
      tab.view?.focus?.();
    }
  }
}

function renderTabs() {
  const el = document.getElementById('tm-tabs');
  if (!el) return;
  el.innerHTML = _tabs
    .map((tab) => {
      const selected = tab.id === _activeId;
      const dotCls = tab.status === 'open' ? ' is-ok' : tab.status === 'connecting' ? ' is-warn' : ' is-muted';
      return html`<button type="button" class="tm-tab${selected ? ' is-active' : ''}" role="tab" aria-selected="${selected ? 'true' : 'false'}" aria-current="${selected ? 'page' : 'false'}" tabindex="${selected ? '0' : '-1'}" data-tm-tab="${tab.id}" title="${tab.label}">
        <span class="tm-status-dot${dotCls}" aria-hidden="true"></span>
        <span class="tm-tab-name">${tab.label}</span>
        <span class="tm-tab-close" data-tm-close="${tab.id}" title="${t('term.close_tab', 'Close {name}', { name: tab.label })}" aria-hidden="true">×</span>
      </button>`;
    })
    .join('');
}

function renderToolbar() {
  const el = document.getElementById('tm-toolbar');
  if (!el) return;
  const tab = activeTab();
  let statusText = t('term.idle', 'No session');
  let statusCls = ' is-muted';
  if (tab) {
    if (tab.status === 'open') {
      statusText = t('term.connected', 'Connected');
      statusCls = ' is-open';
    } else if (tab.status === 'connecting') {
      statusText = tab.hasConnectedBefore
        ? t('term.status_reconnecting', 'Reconnecting')
        : t('term.connecting', 'Connecting…');
      statusCls = ' is-warn';
    } else {
      statusText = t('term.status_closed', 'Closed');
      statusCls = ' is-closed';
    }
  }
  const hasTab = Boolean(tab);
  const primaryAct =
    tab?.status === 'closed'
      ? html`<button type="button" class="tm-btn is-primary" data-tm-act="reconnect">${tab.kind === 'host' && tab.needsAuth ? t('term.unlock_host', 'Unlock host shell') : t('term.reconnect', 'Reconnect')}</button>`
      : raw('');

  el.innerHTML = html`
    <span class="tm-status-pill${statusCls}">
      <span class="tm-status-dot${tab?.status === 'open' ? ' is-ok' : tab?.status === 'connecting' ? ' is-warn' : ' is-muted'}" aria-hidden="true"></span>
      <span>${statusText}</span>
    </span>
    <div class="tm-tool-group">
      <button type="button" class="tm-btn is-ghost" data-tm-act="clear" title="${hasTab ? t('term.clear', 'Clear') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.clear', 'Clear')}</button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="copy" title="${hasTab ? t('term.copy_output', 'Copy output') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.copy', 'Copy')}</button>
      <div class="tm-font-group" role="group" aria-label="${t('term.font_size', 'Text size')}">
        <button type="button" class="tm-btn is-ghost tm-font-btn" data-tm-act="font-down" title="${t('term.font_smaller', 'Smaller text')}" ${_fontSize <= MIN_FONT ? raw('disabled') : raw('')}>${t('term.font_down', 'A-')}</button>
        <span class="tm-font-val" aria-hidden="true">${_fontSize}</span>
        <button type="button" class="tm-btn is-ghost tm-font-btn" data-tm-act="font-up" title="${t('term.font_larger', 'Larger text')}" ${_fontSize >= MAX_FONT ? raw('disabled') : raw('')}>${t('term.font_up', 'A+')}</button>
      </div>
      <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-quick" aria-pressed="${_quickOpen ? 'true' : 'false'}">${t('term.quick_checks', 'Quick checks')}</button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-settings" aria-pressed="${_settingsOpen ? 'true' : 'false'}">${t('term.settings', 'Settings')}</button>
    </div>
    ${primaryAct}
  `;
}

function renderStatusBar() {
  const el = document.getElementById('tm-statusbar');
  if (!el) return;
  const tab = activeTab();
  const idleMin = Math.max(1, Math.round(Number(_targets?.idle_timeout_seconds || 900) / 60));
  const targetLabel = !tab
    ? t('term.idle', 'No session')
    : tab.kind === 'host'
      ? t('term.host_shell', 'Host shell')
      : `${tab.label} · ${tab.shell || '/bin/sh'}`;
  const dims = tab && tab.cols > 0 && tab.rows > 0 ? `${tab.cols} × ${tab.rows}` : '';
  el.innerHTML = html`
    <div class="tm-status-left">
      <span class="tm-status-target">${targetLabel}</span>
      ${dims ? html`<span class="tm-status-sep" aria-hidden="true">·</span><span class="tm-status-dims">${dims}</span>` : raw('')}
    </div>
    <div class="tm-status-right">
      <span class="tm-status-idle">${t('term.idle_status', 'Idle timeout: {min}m', { min: idleMin })}</span>
      <span class="tm-status-sep" aria-hidden="true">·</span>
      <span class="tm-status-audit">
        <span class="tm-status-dot is-ok" aria-hidden="true"></span>
        <span>${t('term.audit_short', 'Recorded in History')}</span>
      </span>
    </div>
  `;
}

function renderBanner() {
  const slot = document.getElementById('tm-banner-slot');
  if (!slot) return;
  if (!_errorMsg) {
    slot.innerHTML = '';
    return;
  }
  slot.innerHTML = html`<div class="tm-banner" role="alert">
    <span class="tm-banner-msg">${_errorMsg}</span>
    <button type="button" class="tm-btn is-ghost" data-tm-act="dismiss-error">${t('term.dismiss', 'Dismiss')}</button>
  </div>`;
}

function panelStateKey() {
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const idle = Number(_targets?.idle_timeout_seconds || 900);
  return `${_settingsOpen ? 1 : 0}|${hostOn ? 1 : 0}|${idle}`;
}

function renderPanel() {
  const slot = document.getElementById('tm-panel-slot');
  if (!slot) return;
  const key = panelStateKey();
  if (key === _lastPanelKey) return;
  _lastPanelKey = key;
  if (!_settingsOpen) {
    slot.innerHTML = '';
    return;
  }
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const idle = Number(_targets?.idle_timeout_seconds || 900);
  const opt = (secs, label) =>
    html`<option value="${secs}" ${idle === secs ? raw('selected') : raw('')}>${label}</option>`;
  const customOpt = IDLE_PRESETS.includes(idle)
    ? raw('')
    : opt(idle, t('term.idle_custom', '{min} minutes', { min: Math.max(1, Math.round(idle / 60)) }));
  slot.innerHTML = html`<div class="tm-settings-wrap">
    <div class="tm-settings-card">
      <div class="tm-settings-head">
        <strong class="tm-panel-title">${t('term.settings_title', 'Terminal settings')}</strong>
        <button type="button" class="tm-icon-btn" data-tm-act="toggle-settings" title="${t('term.close_panel', 'Close')}" aria-label="${t('term.close_panel', 'Close')}">×</button>
      </div>
      <div class="tm-panel-row">
        <button type="button" class="tm-btn${hostOn ? ' is-primary' : ''}" data-tm-act="toggle-host-setting" aria-pressed="${hostOn ? 'true' : 'false'}">
          ${hostOn ? t('term.host_enabled', 'Host shell: Enabled') : t('term.host_disabled', 'Host shell: Turned off')}
        </button>
        <div class="tm-field-inline">
          <label for="tm-idle-select" class="tm-field-label">${t('term.idle_timeout', 'Auto-close idle host sessions:')}</label>
          <select id="tm-idle-select" class="tm-select">
            ${customOpt}
            ${opt(300, t('term.idle_5m', '5 minutes'))}
            ${opt(900, t('term.idle_15m', '15 minutes'))}
            ${opt(1800, t('term.idle_30m', '30 minutes'))}
            ${opt(3600, t('term.idle_60m', '60 minutes'))}
          </select>
        </div>
      </div>
      <p class="tm-panel-sub">${t('term.settings_note', 'Host shells always ask for your administrator password and are logged in History.')}</p>
    </div>
  </div>`;
}

function quickCheckLabel(item) {
  const fn = QUICK_CHECK_LABEL_KEYS[item.id];
  return fn ? fn() : item.label;
}

function quickCheckDesc(item) {
  const fn = QUICK_CHECK_DESC_KEYS[item.id];
  return fn ? fn() : item.description || '';
}

function quickCheckGroup(item) {
  if (item.group) return item.group;
  if (QUICK_CHECK_GROUP_MAP[item.id]) return QUICK_CHECK_GROUP_MAP[item.id];
  const cmd = String(item.cmd || '').toLowerCase();
  if (cmd.startsWith('docker')) return 'docker';
  if (cmd.startsWith('ip ') || cmd.startsWith('ss ') || cmd.startsWith('netstat')) return 'network';
  if (cmd.startsWith('df ') || cmd.startsWith('zpool') || cmd.startsWith('lsblk')) return 'storage';
  return 'system';
}

function renderQuickDrawer() {
  const drawer = document.getElementById('tm-drawer');
  if (!drawer) return;
  drawer.hidden = !_quickOpen;
  if (!_quickOpen) return;
  const tab = activeTab();
  const ready = Boolean(tab && tab.status === 'open');
  const isContainer = tab?.kind === 'container';
  const baseChecks = Array.isArray(_targets?.quick_checks) ? [..._targets.quick_checks] : [];
  if (
    !isContainer &&
    baseChecks.length > 0 &&
    !baseChecks.some((c) => quickCheckGroup(c) === 'docker') &&
    Array.isArray(_targets?.containers) &&
    _targets.containers.length > 0
  ) {
    baseChecks.push({
      id: 'docker_ps',
      label: t('term.qc_docker_ps', 'Running containers'),
      cmd: 'docker ps --format "table {{.Names}}\\t{{.Status}}"',
      scope: 'host',
      group: 'docker',
    });
  }
  const checks = isContainer ? baseChecks.filter((c) => c.scope !== 'host') : baseChecks;
  const groupedHtml = QUICK_GROUPS.map((grp) => {
    const items = checks.filter((c) => quickCheckGroup(c) === grp.id);
    if (!items.length) return '';
    return html`<section class="tm-qc-group" data-qc-group="${grp.id}">
      <h4 class="tm-qc-group-title">${grp.label()}</h4>
      <div class="tm-qc-list">
        ${raw(
          items
            .map((c) => {
              const desc = quickCheckDesc(c);
              return html`<button type="button" class="tm-quick-chip" data-tm-cmd="${c.cmd}" title="${ready ? c.cmd : t('term.connect_first', 'Connect a terminal tab first')}" ${ready ? raw('') : raw('disabled')}>
                <span class="tm-quick-label">${quickCheckLabel(c)}</span>
                ${desc ? html`<span class="tm-quick-desc">${desc}</span>` : raw('')}
                <span class="tm-quick-cmd">${c.cmd}</span>
              </button>`;
            })
            .join('')
        )}
      </div>
    </section>`;
  }).join('');

  drawer.innerHTML = html`
    <div class="tm-drawer-head">
      <div class="tm-drawer-titles">
        <strong class="tm-panel-title">${t('term.quick_checks', 'Quick checks')}</strong>
        <p class="tm-panel-sub">${t('term.quick_sub', 'Read-only diagnostic commands sent to the active tab.')}</p>
      </div>
      <button type="button" class="tm-icon-btn" data-tm-act="toggle-quick" title="${t('term.close_panel', 'Close')}" aria-label="${t('term.close_panel', 'Close')}">×</button>
    </div>
    <div class="tm-drawer-body">
      ${checks.length ? raw(groupedHtml) : html`<p class="tm-panel-sub">${t('term.no_checks', 'No quick checks available for this session.')}</p>`}
    </div>
  `;
}

function renderChrome() {
  renderSidebar();
  renderTabs();
  renderToolbar();
  renderStatusBar();
  renderBanner();
  renderPanel();
  renderQuickDrawer();
  syncStageVisibility();
}

async function saveTerminalSettings(patch) {
  try {
    const updated = await api.put('/api/terminal/settings', patch);
    _targets = { ...(_targets || {}), ...updated };
    if (updated?.host_shell_enabled) _hostNeedsAuth = false;
    showToast(t('term.settings_saved', 'Terminal settings saved'), 'success');
    renderChrome();
  } catch (err) {
    if (!needsPassword(err)) {
      _errorMsg = (err && err.message) || t('term.settings_failed', 'Could not update Terminal settings.');
      renderChrome();
      return;
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(
        body,
        (creds) => api.put('/api/terminal/settings', { ...patch, ...creds }),
        {
          title: t('term.elev_enable_title', 'Enable host shell?'),
          body: t(
            'term.elev_enable_body',
            'Enter your administrator password to allow host shell access on this machine.'
          ),
          allow: t('term.elev_enable_allow', 'Enable'),
        }
      );
      if (ans) {
        _targets = { ...(_targets || {}), ...ans };
        if (ans.host_shell_enabled) _hostNeedsAuth = false;
        showToast(t('term.settings_saved', 'Terminal settings saved'), 'success');
        renderChrome();
      }
    } catch (elevErr) {
      _errorMsg = (elevErr && elevErr.message) || t('term.settings_failed', 'Could not update Terminal settings.');
      renderChrome();
    }
  }
}

function updateFontSize(delta) {
  _fontSize = Math.max(MIN_FONT, Math.min(MAX_FONT, _fontSize + delta));
  for (const tab of _tabs) {
    if (tab.view?.term) {
      tab.view.term.options.fontSize = _fontSize;
      tab.view.refit?.();
    }
  }
  renderToolbar();
}

function wireEvents(win) {
  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    const winBtn = target.closest('[data-tmw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-tmw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') applyWindowSnap?.(win, DOCK_ID, win.classList.contains('maximized') ? 'restore' : 'max');
      else if (act === 'close') closeTerminalApp();
      return;
    }
    const closeBtn = target.closest('[data-tm-close]');
    if (closeBtn) {
      e.stopPropagation();
      closeSessionTab(closeBtn.getAttribute('data-tm-close') || '');
      return;
    }
    const tabEl = target.closest('[data-tm-tab]');
    if (tabEl) {
      _activeId = tabEl.getAttribute('data-tm-tab') || '';
      setPhoneView('main');
      renderChrome();
      return;
    }
    const cidBtn = target.closest('[data-tm-open-cid]');
    if (cidBtn) {
      await openSessionTab({
        kind: 'container',
        containerId: cidBtn.getAttribute('data-tm-open-cid') || '',
        name: cidBtn.getAttribute('data-tm-open-name') || '',
        shell: _shellChoice,
      });
      return;
    }
    const cmdBtn = target.closest('[data-tm-cmd]');
    if (cmdBtn) {
      const tab = activeTab();
      const cmd = cmdBtn.getAttribute('data-tm-cmd') || '';
      if (tab && cmd && sendTabInput(tab, `${cmd}\r`)) {
        tab.view?.focus?.();
      }
      return;
    }
    const actEl = target.closest('[data-tm-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-tm-act');
    const tab = activeTab();
    if (act === 'toggle-launcher') {
      _launcherOpen = !_launcherOpen;
      if (_launcherOpen) _settingsOpen = false;
      renderChrome();
    } else if (act === 'toggle-settings') {
      _settingsOpen = !_settingsOpen;
      if (_settingsOpen) _launcherOpen = false;
      renderChrome();
    } else if (act === 'toggle-quick') {
      _quickOpen = !_quickOpen;
      renderChrome();
      activeTab()?.view?.refit?.();
    } else if (act === 'show-targets') {
      setPhoneView('targets');
      renderSidebar();
    } else if (act === 'show-main') {
      setPhoneView('main');
      activeTab()?.view?.refit?.();
    } else if (act === 'refresh-targets') {
      await fetchTargets();
    } else if (act === 'open-host') {
      await openSessionTab({ kind: 'host' });
    } else if (act === 'reconnect' && tab) {
      await connectTab(tab);
    } else if (act === 'clear' && tab) {
      tab.view?.clear?.();
      tab.view?.focus?.();
    } else if (act === 'copy' && tab) {
      const txt = tab.view?.text?.() || '';
      await copyText(txt);
      showToast(t('term.copied', 'Terminal output copied'), 'success');
    } else if (act === 'font-down') {
      updateFontSize(-1);
    } else if (act === 'font-up') {
      updateFontSize(1);
    } else if (act === 'toggle-host-setting') {
      await saveTerminalSettings({ host_shell_enabled: !_targets?.host_shell_enabled });
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderBanner();
    }
  });

  win.addEventListener('auxclick', (e) => {
    if (e.button !== 1) return;
    const tabEl = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-tab]');
    if (!tabEl) return;
    e.preventDefault();
    closeSessionTab(tabEl.getAttribute('data-tm-tab') || '');
  });

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'tm-shell-select') {
      _shellChoice = el.value === '/bin/bash' ? '/bin/bash' : '/bin/sh';
      _lastSidebarKey = '';
    } else if (el.id === 'tm-idle-select') {
      await saveTerminalSettings({ idle_timeout_seconds: Number(el.value) || 900 });
    }
  });

  win.addEventListener('keydown', (e) => {
    const tabEl = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-tab]');
    if (!tabEl) return;
    if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      closeSessionTab(tabEl.getAttribute('data-tm-tab') || '');
      return;
    }
    const btns = Array.from(win.querySelectorAll('[data-tm-tab]'));
    const idx = btns.indexOf(tabEl);
    if (idx === -1) return;
    let next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % btns.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + btns.length) % btns.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = btns.length - 1;
    if (next === -1) return;
    e.preventDefault();
    const targetBtn = /** @type {HTMLElement} */ (btns[next]);
    _activeId = targetBtn.getAttribute('data-tm-tab') || '';
    renderChrome();
    win.querySelector(`[data-tm-tab="${_activeId}"]`)?.focus();
  });
}

export async function openTerminalApp(opts = {}) {
  showWindow();
  await fetchTargets();
  if (opts?.containerId) {
    await openSessionTab({
      kind: 'container',
      containerId: opts.containerId,
      name: opts.name || opts.containerId,
      shell: opts.shell || _shellChoice,
    });
  } else if (opts?.host) {
    await openSessionTab({ kind: 'host' });
  }
}

export default { openTerminalApp, closeTerminalApp, openSessionTab };
