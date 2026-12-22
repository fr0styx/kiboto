/**
 * "Screen with sound" (ADR 0031): a machine's screen and sound over SPICE in a window of its own.
 *
 * The browser's side is spice-html5 0.3.0 (LGPL-3.0-or-later), kept unmodified as separate files
 * in frontend/vendor, copied at build to /vendor/spice-html5-0.3.0/ (never bundled) and loaded only
 * when this window connects. Kiboto's gate (backend/services/spice_gate.py) carries every SPICE
 * channel over one WebSocket address with a one-minute ticket; the password comes in the ticket's
 * answer and never in an address. Sound plays from the first Connect press (the browser lets a page
 * play sound after a press). The machine's screen follows the window's size once its SPICE guest agent runs;
 * without it the screen keeps its own size, sharp and with the pointer true, and the window scrolls to
 * every edge of it (nothing is cut off). One such window at a time: the
 * library names its drawing surfaces for the whole page. Copy and paste of text goes through the same
 * guest agent (spice-clipboard.js, B5), for those who may use the machine; the toolbar's Clipboard panel
 * (clip-panel.js) shows the machine's text with Copy and takes text to Send.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { bringToFront, makeDraggable } from '../dock.js';
import { userMay } from './rdp-offer.js';
import { clipPanelHtml, mountClipPanel } from './clip-panel.js';
import { attachClipboard, mayUseClipboard, mayWriteNow, sayPaste, sayTooBigIn } from './spice-clipboard.js';
import { agentHintHtml, copyAgentLine, firstScreenHtml } from './spice-extras.js';
import '../../styles/vm-lazy.css';
// this window's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vmspice")
await loadTexts('vmspice');

export const LIBRARY = '/vendor/spice-html5-0.3.0/src/main.js';
const WIN_ID = 'vm-spice-window';
const DOCK_ID = 'vm-spice';
const SCREEN_ID = 'vm-spice-screen';
const RESIZE_MS = 400;

/** Whether this browser can show an element full screen (phones mostly cannot). */
export function canFullScreen() {
  return typeof document.documentElement?.requestFullscreen === 'function';
}
const AGENT_WAIT_MS = 10000;

let lib = null;
/** The machine shown ({ win, vm, info }) and the live connection ({ sc, observer, timers }). */
let view = null;
let live = null;
let opening = 0;
/** The toolbar's Clipboard panel of the window shown. */
let clipPanel = null;

/** spice-html5, loaded once on first use, from its own files (never part of Kiboto's bundle). */
export function loadSpice(load = (url) => import(/* @vite-ignore */ url)) {
  if (!lib) {
    lib = load(LIBRARY).catch((err) => {
      lib = null;
      throw err;
    });
  }
  return lib;
}

/** Whether this browser can play the machine's sound (spice-html5 plays it through MediaSource). */
export function playsSound(w = /** @type {any} */ (globalThis)) {
  return typeof w.MediaSource === 'function' || typeof w.ManagedMediaSource === 'function';
}

/** A size SPICE guests take: whole multiples of 8, at least 320 by 200. */
export function guestSize(width, height) {
  const even = (n, least) => Math.max(least, Math.floor(Number(n) / 8) * 8 || least);
  return [even(width, 320), even(height, 200)];
}

/** Plain words for why the screen could not open or closed (an Error from spice-html5). */
export function problemWords(err) {
  const text = String(err?.message || '');
  if (/Bad password|Permission denied/i.test(text)) {
    return t('vmspice.err_ticket', 'The connection took too long to start. Try again.');
  }
  if (/refused/i.test(text)) {
    return t(
      'vmspice.err_refused',
      'The screen could not be opened. It may be open somewhere else, or the machine stopped.'
    );
  }
  return t('vmspice.err_lost', 'The connection to the screen ended.');
}

function windowHtml() {
  const close = t('diagnostics.close_btn', 'Close');
  return html`<div class="os-window-header">
      <div class="os-window-title">
        <span id="vm-spice-title"></span>
        <span class="console-status-pill vm-rdp-pill" id="vm-spice-pill" hidden></span>
      </div>
      <div class="os-window-controls">
        <button type="button" class="win-btn close-btn" data-spice="close" title="${close}" aria-label="${close}"></button>
      </div>
    </div>
    <div class="vm-console-toolbar vm-rdp-toolbar" hidden>
      ${clipPanelHtml('vm-spice-clip')}
      <button type="button" class="btn-console-act" data-spice="cad"><span translate="no">Ctrl+Alt+Del</span></button>
      <button type="button" class="btn-console-act" data-spice="full" ${canFullScreen() ? '' : 'hidden'}>${t('vmspice.full', 'Full screen')}</button>
      <button type="button" class="btn-console-act" data-spice="end">${t('vmspice.disconnect', 'Disconnect')}</button>
    </div>
    <div class="vm-spice-agent" data-spice-hint role="status" hidden></div>
    <div class="vm-rdp-body vm-spice-body">
      <div class="vm-rdp-panel" data-spice-panel></div>
      <div class="vm-rdp-screen vm-spice-screen" id="${SCREEN_ID}" hidden aria-label="${t('vmspice.screen', "The machine's screen")}"></div>
    </div>`;
}

function offHtml(info) {
  if (!info.spice_module) {
    return html`<p>${t('vmspice.no_module', "This Kiboto is missing QEMU's SPICE part, so the desktop app can't be used yet.")}</p>`;
  }
  const manager = userMay('vms:manage');
  return html`<p>${t('vmspice.off', 'Screen with sound is off for this machine.')}</p>
    <p class="vmx-hint">
      ${
        manager
          ? t(
              'vmspice.off_manage',
              "Turning it on gives the machine a sound card. It is used from the machine's next start."
            )
          : t('vmspice.off_ask', 'Ask someone who looks after this machine to turn it on.')
      }
    </p>
    ${
      manager
        ? html`<div class="vm-rdp-actions">
          <button type="button" class="btn-pill-toggle is-primary" data-spice="on">
            ${t('vmspice.turn_on', 'Turn on for this machine (from its next start)')}
          </button>
        </div>`
        : ''
    }`;
}

function readyHtml(info) {
  return html`<p class="vmx-hint">
      ${t(
        'vmspice.intro',
        "Shows the machine's screen with its sound, from the moment it starts. One person at a time: opening it here closes it anywhere else."
      )}
    </p>
    ${playsSound() ? '' : html`<p class="vmx-hint">${t('vmspice.no_sound', 'Sound needs a computer browser.')}</p>`}
    <p class="vmx-hint">${t('vmspice.usb_hint', 'USB devices from your computer: use the desktop app.')}</p>
    ${firstScreenHtml(info)}
    <div class="vm-rdp-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-spice="connect">${t('vmspice.connect', 'Connect')}</button>
    </div>`;
}

function problemHtml(words) {
  return html`<div class="vm-rdp-problem" role="alert"><p>${words}</p></div>
    <div class="vm-rdp-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-spice="again">
        ${t('vmspice.again', 'Connect again')}
      </button>
    </div>`;
}

function setPill(win, kind) {
  const pill = win.querySelector('#vm-spice-pill');
  pill.hidden = !kind;
  if (!kind) return;
  const live = kind === 'live';
  const words = live ? t('vmspice.st_live', 'Connected') : t('vmspice.st_connecting', 'Connecting…');
  pill.textContent = `● ${words}`;
  pill.dataset.tone = live ? 'ok' : 'warn';
}

function showScreen(win, on) {
  win.querySelector(`#${SCREEN_ID}`).hidden = !on;
  win.querySelector('[data-spice-panel]').hidden = on;
  win.querySelector('.vm-rdp-toolbar').hidden = !on;
}

/** Ends the live connection, if any. */
export function endConnection() {
  const c = live;
  live = null;
  if (!c) return;
  c.observer?.disconnect();
  clearTimeout(c.resizeTimer);
  clearTimeout(c.agentTimer);
  c.clip?.stop();
  try {
    c.sc.stop();
  } catch (err) {
    console.debug('[spice] already closed', err);
  }
  const screen = document.getElementById(SCREEN_ID);
  if (screen) screen.textContent = '';
  clipPanel?.refresh();
}

/** What the Clipboard panel reads for the live connection (null: no clipboard, the panel is hidden).
 *  A machine with its clipboard channel on gives its agent to the console, not to SPICE. */
export function clipSource() {
  const c = live;
  const clip = c?.clip;
  if (!clip) return null;
  return {
    state: () => {
      if (view?.info?.clipboard?.channel) return 'console';
      if (clip.ready) return 'ready';
      return c.agentLate ? 'no_agent' : 'checking';
    },
    latest: () => clip.latest,
    over: () => clip.over,
    fresh: () => !!clip.waiting,
    send: (text) => clip.offer(text),
    copied: () => clip.taken(),
  };
}

function showPanel(win, body) {
  endConnection();
  showScreen(win, false);
  win.querySelector('[data-spice-hint]').hidden = true;
  setPill(win, null);
  win.querySelector('[data-spice-panel]').innerHTML = body;
}

/** Shows words for a problem in the window, with Connect again. */
export function showProblem(win, words) {
  showPanel(win, problemHtml(words));
}

function stillShown(win, mine) {
  return view === mine && document.getElementById(WIN_ID) === win;
}

/** The part of the window the screen is shown in: it scrolls when the machine's screen is bigger
 *  (the library sets the screen's own height to the machine's, so the screen itself is no measure). */
function shownArea(screen) {
  return /** @type {HTMLElement} */ (screen.closest('.vm-spice-body') || screen);
}

/** Asks the machine (through its guest agent) for a screen the size of the window. */
export function fitToWindow(c) {
  const screen = document.getElementById(SCREEN_ID);
  if (!c?.agent || !screen) return;
  const area = shownArea(screen);
  const [w, h] = guestSize(area.clientWidth, area.clientHeight);
  c.sc.resize_window(0, w, h, 32, 0, 0);
}

function watchSize(c, screen) {
  if (typeof ResizeObserver !== 'function') return;
  c.observer = new ResizeObserver(() => {
    clearTimeout(c.resizeTimer);
    c.resizeTimer = setTimeout(() => fitToWindow(c), RESIZE_MS);
  });
  c.observer.observe(shownArea(screen));
}

/** When no SPICE guest agent answers within 10 seconds: how to put it in (the line for the machine's
 *  system, or the Windows disc), from the ticket's answer (ADR 0031 B3). */
function agentHint(win, c) {
  c.agentTimer = setTimeout(() => {
    if (live !== c) return;
    c.agentLate = true;
    clipPanel?.refresh();
    if (c.agent) return;
    const hint = win.querySelector('[data-spice-hint]');
    const how = agentHintHtml(c.agentHow);
    hint.innerHTML = how
      ? String(how)
      : html`<p class="vmx-hint">
          ${t('vmspice.no_agent', 'Install the SPICE guest tools in this machine to fit its screen to the window.')}
        </p>`;
    hint.hidden = false;
  }, AGENT_WAIT_MS);
}

/** Opens the SPICE connection with a ticket's answer ({ ws_path, password }). */
export function startConnection(win, S, res) {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const screen = win.querySelector(`#${SCREEN_ID}`);
  screen.textContent = '';
  /** @type {any} */
  const c = { agent: false, agentHow: res.agent };
  live = c;
  c.sc = new S.SpiceMainConn({
    uri: `${scheme}//${location.host}${res.ws_path}`,
    password: res.password,
    screen_id: SCREEN_ID, // never message_id: the library then writes no text of the machine's into the page
    onsuccess: () => {
      if (live !== c) return;
      setPill(win, 'live');
      showScreen(win, true);
    },
    onagent: () => {
      if (live !== c) return;
      c.agent = true;
      win.querySelector('[data-spice-hint]').hidden = true;
      fitToWindow(c);
    },
    onerror: (err) => {
      if (live === c) showProblem(win, problemWords(err));
    },
  });
  // copy and paste of text (B5): only for those who may use the machine, through its guest agent
  if (mayUseClipboard()) {
    c.clip = attachClipboard(c.sc, {
      changed: (what) => {
        if (live !== c) return;
        if (what === 'too_big') sayTooBigIn();
        clipPanel?.refresh();
      },
      canWrite: () => mayWriteNow(win),
    });
  }
  clipPanel?.refresh();
  watchSize(c, screen);
  agentHint(win, c);
  return c;
}

async function connect(win, btn) {
  const mine = view;
  btn.disabled = true;
  setPill(win, 'connecting');
  let res;
  let S;
  try {
    [res, S] = await Promise.all([
      api.post(`/api/vms/${encodeURIComponent(mine.vm.id)}/spice/ticket`, {}),
      loadSpice(),
    ]);
  } catch (err) {
    if (stillShown(win, mine)) showProblem(win, err?.message || problemWords(err));
    return;
  }
  if (!stillShown(win, mine)) return;
  try {
    startConnection(win, S, res);
  } catch (err) {
    showProblem(win, problemWords(err));
  }
}

async function turnOn(win, btn) {
  const mine = view;
  btn.disabled = true;
  try {
    const info = await api.put(`/api/vms/${encodeURIComponent(mine.vm.id)}/desktop`, { spice: true });
    if (stillShown(win, mine)) showFor(win, info);
  } catch (err) {
    btn.disabled = false;
    showToast(err.message, 'error');
  }
}

function showFor(win, info) {
  view.info = info;
  showPanel(win, info.spice && info.spice_module ? readyHtml(info) : offHtml(info));
}

/** Closes the window and its connection. */
export function closeSpiceView() {
  opening += 1;
  endConnection();
  document.getElementById(WIN_ID)?.remove();
  view = null;
  clipPanel = null;
  try {
    /** @type {any} */ (window).DockManager?.unregister?.(DOCK_ID);
  } catch (err) {
    console.debug('[spice] dock', err);
  }
}

function onAction(win, e) {
  const copy = /** @type {HTMLButtonElement} */ (/** @type {HTMLElement} */ (e.target).closest('[data-spice-copy]'));
  if (copy) return copyAgentLine(copy, live?.agentHow);
  const btn = /** @type {HTMLButtonElement} */ (/** @type {HTMLElement} */ (e.target).closest('[data-spice]'));
  if (!btn) return;
  const what = btn.dataset.spice;
  if (what === 'close') return closeSpiceView();
  if (what === 'on') return turnOn(win, btn);
  if (what === 'connect') return connect(win, btn);
  if (what === 'again') return showFor(win, view.info);
  if (!live) return;
  if (what === 'cad') lib?.then((S) => S.sendCtrlAltDel(live.sc));
  else if (what === 'full') win.requestFullscreen?.()?.catch?.(() => {});
  else if (what === 'end') showFor(win, view.info);
}

/** Ctrl+V (Cmd+V on a Mac) on the screen hands the browser's paste to the machine first (B5). */
function watchPaste(screen) {
  // only keys the library would send on: those on its canvas
  const onCanvas = (e) => e.target instanceof HTMLCanvasElement;
  screen.addEventListener('keydown', (e) => onCanvas(e) && live?.clip?.keydown(e), true);
  screen.addEventListener('keyup', (e) => onCanvas(e) && live?.clip?.keyup(e), true);
  screen.addEventListener('paste', (e) => {
    const said = live?.clip?.paste(e);
    if (said) sayPaste(said);
  });
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  win = document.createElement('div');
  win.id = WIN_ID;
  win.className = 'os-window vm-rdp-window';
  win.setAttribute('role', 'dialog');
  win.setAttribute('aria-labelledby', 'vm-spice-title');
  win.innerHTML = windowHtml();
  document.body.appendChild(win);
  win.addEventListener('click', (e) => onAction(win, e));
  watchPaste(win.querySelector(`#${SCREEN_ID}`));
  clipPanel = mountClipPanel(win, clipSource);
  try {
    makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  } catch (err) {
    console.debug('[spice] window manager not ready', err);
  }
  return win;
}

/** Opens "Screen with sound" for one machine ({id, name}); resolves to the window, or null. */
export async function openSpiceView(vm) {
  const mine = ++opening;
  let info;
  try {
    info = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/desktop`);
  } catch (err) {
    if (mine === opening) showToast(err.message, 'error');
    return null;
  }
  if (mine !== opening) return null;
  endConnection(); // one at a time: another machine's screen closes
  const win = ensureWindow();
  view = { win, vm, info };
  const title = t('vmspice.title', 'Screen with sound: {name}', { name: vm.name });
  win.querySelector('#vm-spice-title').textContent = title;
  win.hidden = false;
  win.style.display = 'flex';
  const dm = /** @type {any} */ (window).DockManager;
  try {
    dm?.register(DOCK_ID, win, '#i-vm', title);
    if (dm?.windows?.[DOCK_ID]) dm.windows[DOCK_ID].onClose = closeSpiceView;
    bringToFront(win);
  } catch (err) {
    console.debug('[spice] window manager not ready', err);
  }
  showFor(win, info);
  return win;
}
