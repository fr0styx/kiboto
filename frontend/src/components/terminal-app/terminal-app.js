/**
 * Built-in multi-tab admin Terminal app (Wave 1).
 * Supports host PTY shells (Kiboto OS + opt-in Companion, gated by admin password elevation)
 * and Docker container shells (both editions), with read-only quick diagnostic checks.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { askElevationPassword, needsPassword } from '../elevation-password.js';
import { createTerminalView } from '../terminal-view.js';
import '../../styles/terminal-lazy.css';

await loadTexts('terminal');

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
};

/**
 * @typedef {{
 *   id: string,
 *   kind: 'host' | 'container',
 *   label: string,
 *   containerId: string,
 *   shell: string,
 *   status: 'connecting' | 'open' | 'closed',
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
let _errorMsg = '';
/** @type {any} */
let _targets = null;
let _lastPanelKey = '';
let _lastEmptyKey = '';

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
  _errorMsg = '';
  _lastPanelKey = '';
  _lastEmptyKey = '';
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
    html`<div id="${WIN_ID}" class="os-window terminal-window" role="dialog" aria-labelledby="tm-win-title" data-phone-head="1">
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
        <div class="tm-tabbar">
          <nav class="tm-tabs" id="tm-tabs" aria-label="${t('term.open_tabs', 'Open terminal sessions')}"></nav>
          <div class="tm-tab-actions">
            <button type="button" class="tm-btn is-primary" data-tm-act="toggle-launcher" aria-pressed="false">+ ${t('term.new_tab', 'New tab')}</button>
          </div>
        </div>
        <div class="tm-toolbar" id="tm-toolbar"></div>
        <div id="tm-banner-slot"></div>
        <div id="tm-panel-slot"></div>
        <div class="tm-main">
          <div class="tm-stage" id="tm-stage"></div>
          <aside class="tm-drawer" id="tm-drawer" hidden aria-label="${t('term.quick_checks', 'Quick checks')}"></aside>
        </div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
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
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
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
      return ans?.permit || '';
    } catch (elevErr) {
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
  renderChrome();
  tab.view?.writeln(`\x1b[90m${t('term.connecting_line', 'Connecting to {name}…', { name: tab.label })}\x1b[0m`);

  const permit =
    tab.kind === 'host' ? await requestHostPermit() : await requestContainerPermit(tab.containerId, tab.label);
  if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;
  if (!permit) {
    tab.status = 'closed';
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
  _tabs.push(tab);
  _activeId = id;
  _launcherOpen = false;
  syncStageVisibility();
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
  syncStageVisibility();
  renderChrome();
}

function syncStageVisibility() {
  const stage = document.getElementById('tm-stage');
  if (!stage) return;
  const empty = stage.querySelector('#tm-empty-state');
  if (!_tabs.length) {
    const hostOn = Boolean(_targets?.host_shell_enabled);
    const emptyKey = `empty:${hostOn ? 1 : 0}`;
    if (!empty || _lastEmptyKey !== emptyKey) {
      empty?.remove();
      _lastEmptyKey = emptyKey;
      const wrap = document.createElement('div');
      wrap.id = 'tm-empty-state';
      wrap.className = 'tm-empty';
      wrap.innerHTML = html`
        <h3 class="tm-empty-title">${t('term.empty_title', 'No active terminal tabs')}</h3>
        <p class="tm-empty-sub">${t('term.empty_sub', 'Open a container shell or an administrator host shell. Every host session is recorded in History.')}</p>
        <div class="tm-empty-actions">
          <button type="button" class="tm-btn is-primary" data-tm-act="open-host" title="${hostOn ? t('term.host_shell', 'Host shell') : t('term.host_off_tip', 'Enable host shell in Terminal settings')}" ${hostOn ? raw('') : raw('disabled')}>${t('term.open_host', 'Open host shell')}</button>
          <button type="button" class="tm-btn" data-tm-act="toggle-launcher">${t('term.choose_container', 'Choose a container…')}</button>
          ${!hostOn ? html`<button type="button" class="tm-btn" data-tm-act="toggle-settings">${t('term.settings', 'Settings')}</button>` : raw('')}
        </div>
      `;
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
      const dotCls = tab.status === 'open' ? ' is-open' : tab.status === 'connecting' ? ' is-warn' : ' is-closed';
      return html`<div class="tm-tab-wrap${selected ? ' is-active' : ''}" role="group">
        <button type="button" class="tm-tab" aria-current="${selected ? 'page' : 'false'}" data-tm-tab="${tab.id}" title="${tab.label}">
          <span class="tm-tab-dot${dotCls}" aria-hidden="true"></span>
          <span class="tm-tab-name">${tab.label}</span>
        </button>
        <button type="button" class="tm-tab-close" data-tm-close="${tab.id}" aria-label="${t('term.close_tab', 'Close {name}', { name: tab.label })}">×</button>
      </div>`;
    })
    .join('');
}

function renderToolbar() {
  const el = document.getElementById('tm-toolbar');
  if (!el) return;
  const tab = activeTab();
  const statusText = !tab
    ? t('term.idle', 'No session')
    : tab.status === 'open'
      ? t('term.connected', 'Connected')
      : tab.status === 'connecting'
        ? t('term.connecting', 'Connecting…')
        : t('term.disconnected', 'Disconnected');
  const statusCls = tab?.status === 'open' ? ' is-open' : tab?.status === 'closed' ? ' is-closed' : '';
  const hasTab = Boolean(tab);
  el.innerHTML = html`
    <span class="tm-status-pill${statusCls}">${statusText}</span>
    ${tab?.status === 'closed' ? html`<button type="button" class="tm-btn is-primary" data-tm-act="reconnect">${t('term.reconnect', 'Reconnect')}</button>` : raw('')}
    <button type="button" class="tm-btn" data-tm-act="clear" title="${hasTab ? t('term.clear', 'Clear') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.clear', 'Clear')}</button>
    <button type="button" class="tm-btn" data-tm-act="copy" title="${hasTab ? t('term.copy_output', 'Copy output') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.copy_output', 'Copy output')}</button>
    <button type="button" class="tm-btn" data-tm-act="font-down" title="${t('term.font_smaller', 'Smaller text')}" ${_fontSize <= MIN_FONT ? raw('disabled') : raw('')}>${t('term.font_down', 'A-')}</button>
    <button type="button" class="tm-btn" data-tm-act="font-up" title="${t('term.font_larger', 'Larger text')}" ${_fontSize >= MAX_FONT ? raw('disabled') : raw('')}>${t('term.font_up', 'A+')}</button>
    <span class="tm-toolbar-spacer"></span>
    <button type="button" class="tm-btn" data-tm-act="toggle-quick" aria-pressed="${_quickOpen ? 'true' : 'false'}">${t('term.quick_checks', 'Quick checks')}</button>
    <button type="button" class="tm-btn" data-tm-act="toggle-settings" aria-pressed="${_settingsOpen ? 'true' : 'false'}">${t('term.settings', 'Settings')}</button>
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
    <button type="button" class="tm-btn" data-tm-act="dismiss-error">${t('term.dismiss', 'Dismiss')}</button>
  </div>`;
}

function panelStateKey() {
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const idle = Number(_targets?.idle_timeout_seconds || 900);
  const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  const cKey = containers.map((c) => `${c.id}:${c.name}:${c.image || ''}`).join(',');
  return `${_launcherOpen ? 1 : 0}|${_settingsOpen ? 1 : 0}|${hostOn ? 1 : 0}|${idle}|${_shellChoice}|${cKey}`;
}

function renderPanel() {
  const slot = document.getElementById('tm-panel-slot');
  if (!slot) return;
  const key = panelStateKey();
  if (key === _lastPanelKey) return;
  _lastPanelKey = key;
  const parts = [];
  if (_launcherOpen) {
    const hostOn = Boolean(_targets?.host_shell_enabled);
    const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
    const containerBtns = containers.length
      ? containers
          .map(
            (c) =>
              html`<button type="button" class="tm-btn" data-tm-open-cid="${c.id}" data-tm-open-name="${c.name}" title="${c.image || c.name}">${c.name}</button>`
          )
          .join('')
      : html`<span class="tm-panel-sub">${t('term.no_containers', 'No running containers found.')}</span>`;
    parts.push(html`<div class="tm-panel">
      <div class="tm-panel-row">
        <strong class="tm-panel-title">${t('term.start_session', 'Start a new shell')}</strong>
        <label for="tm-shell-select" class="tm-panel-sub">${t('term.container_shell', 'Container shell:')}</label>
        <select id="tm-shell-select" class="tm-select">
          <option value="/bin/sh" ${_shellChoice === '/bin/sh' ? raw('selected') : raw('')}>/bin/sh</option>
          <option value="/bin/bash" ${_shellChoice === '/bin/bash' ? raw('selected') : raw('')}>/bin/bash</option>
        </select>
        <button type="button" class="tm-btn" data-tm-act="refresh-targets">${t('term.refresh', 'Refresh')}</button>
      </div>
      <div class="tm-target-grid">
        <button type="button" class="tm-btn is-primary" data-tm-act="open-host" title="${hostOn ? t('term.host_shell', 'Host shell') : t('term.host_off_tip', 'Enable host shell in Terminal settings')}" ${hostOn ? raw('') : raw('disabled')}>${t('term.host_shell', 'Host shell')}</button>
        ${raw(containerBtns)}
      </div>
    </div>`);
  }
  if (_settingsOpen) {
    const hostOn = Boolean(_targets?.host_shell_enabled);
    const idle = Number(_targets?.idle_timeout_seconds || 900);
    const opt = (secs, label) =>
      html`<option value="${secs}" ${idle === secs ? raw('selected') : raw('')}>${label}</option>`;
    const customOpt = IDLE_PRESETS.includes(idle)
      ? raw('')
      : opt(idle, t('term.idle_custom', '{min} minutes', { min: Math.max(1, Math.round(idle / 60)) }));
    parts.push(html`<div class="tm-panel">
      <strong class="tm-panel-title">${t('term.settings_title', 'Terminal settings')}</strong>
      <div class="tm-panel-row">
        <button type="button" class="tm-btn${hostOn ? ' is-primary' : ''}" data-tm-act="toggle-host-setting" aria-pressed="${hostOn ? 'true' : 'false'}">
          ${hostOn ? t('term.host_enabled', 'Host shell: Enabled') : t('term.host_disabled', 'Host shell: Turned off')}
        </button>
        <label for="tm-idle-select" class="tm-panel-sub">${t('term.idle_timeout', 'Auto-close idle host sessions:')}</label>
        <select id="tm-idle-select" class="tm-select">
          ${customOpt}
          ${opt(300, t('term.idle_5m', '5 minutes'))}
          ${opt(900, t('term.idle_15m', '15 minutes'))}
          ${opt(1800, t('term.idle_30m', '30 minutes'))}
          ${opt(3600, t('term.idle_60m', '60 minutes'))}
        </select>
      </div>
      <p class="tm-panel-sub">${t('term.settings_note', 'Host shells always ask for your administrator password and are logged in History.')}</p>
    </div>`);
  }
  slot.innerHTML = parts.join('');
}

function quickCheckLabel(item) {
  const fn = QUICK_CHECK_LABEL_KEYS[item.id];
  return fn ? fn() : item.label;
}

function renderQuickDrawer() {
  const drawer = document.getElementById('tm-drawer');
  if (!drawer) return;
  drawer.hidden = !_quickOpen;
  if (!_quickOpen) return;
  const tab = activeTab();
  const ready = Boolean(tab && tab.status === 'open');
  const isContainer = tab?.kind === 'container';
  const allChecks = Array.isArray(_targets?.quick_checks) ? _targets.quick_checks : [];
  const checks = isContainer ? allChecks.filter((c) => c.scope !== 'host') : allChecks;
  drawer.innerHTML = html`
    <strong class="tm-panel-title">${t('term.quick_checks', 'Quick checks')}</strong>
    <p class="tm-panel-sub">${t('term.quick_sub', 'Read-only diagnostic commands sent to the active tab.')}</p>
    ${raw(
      checks
        .map(
          (c) =>
            html`<button type="button" class="tm-quick-chip" data-tm-cmd="${c.cmd}" title="${ready ? c.cmd : t('term.connect_first', 'Connect a terminal tab first')}" ${ready ? raw('') : raw('disabled')}>
              <span class="tm-quick-label">${quickCheckLabel(c)}</span>
              <span class="tm-quick-cmd">${c.cmd}</span>
            </button>`
        )
        .join('')
    )}
  `;
}

function renderChrome() {
  const launcherBtn = document.querySelector(`#${WIN_ID} [data-tm-act="toggle-launcher"]`);
  if (launcherBtn) launcherBtn.setAttribute('aria-pressed', _launcherOpen ? 'true' : 'false');
  renderTabs();
  renderToolbar();
  renderBanner();
  renderPanel();
  renderQuickDrawer();
  syncStageVisibility();
}

async function saveTerminalSettings(patch) {
  try {
    const updated = await api.put('/api/terminal/settings', patch);
    _targets = { ...(_targets || {}), ...updated };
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
      syncStageVisibility();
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

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'tm-shell-select') {
      _shellChoice = el.value === '/bin/bash' ? '/bin/bash' : '/bin/sh';
    } else if (el.id === 'tm-idle-select') {
      await saveTerminalSettings({ idle_timeout_seconds: Number(el.value) || 900 });
    }
  });

  win.addEventListener('keydown', (e) => {
    const tabEl = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-tab]');
    if (!tabEl) return;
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
    syncStageVisibility();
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
