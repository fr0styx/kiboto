/**
 * Remote desktop (RDP) for a machine on the home network (ADR 0017), in a window of its own.
 *
 * Kiboto's tunnel (backend/services/guac_tunnel.py) carries the session between this window and
 * guacd; the browser's side is Apache Guacamole's guacamole-common-js (frontend/vendor/, Apache-2.0),
 * loaded only once this window opens. The machine's account is asked each time; "Remember for this
 * machine" (off until ticked) has the NAS keep it sealed. Keyboard, mouse and touch go to the
 * machine while its screen has the focus; "Release keyboard" in the toolbar, or Ctrl+Alt+Shift
 * pressed together, gives the keyboard back to the page (a hint says both while the keys go to the
 * machine; phones keep their Keyboard button instead). Text the machine copies comes to this
 * computer's clipboard, "Send my clipboard" types nothing but hands text over, sound plays when the
 * machine sends it, and the machine's screen follows the window's size.
 */
import { api } from '../../api.js';
import { isTouch } from '../../device.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { bringToFront, makeDraggable } from '../dock.js';
import { mayTurnOnRdp, userMay } from './rdp-offer.js';
// its window's rules: a window restored after a reload opens from here, before the VM window's code
// (and its sheet) ever loaded (vmui-b)
import '../../styles/vm-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('vms');

const WIN_ID = 'vm-rdp-window';
const DOCK_ID = 'vm-rdp';
const CTRL_ALT_DEL = [0xffe3, 0xffe9, 0xffff]; // Control_L, Alt_L, Delete
const RESIZE_MS = 300;
const STATE_CONNECTED = 3; // Guacamole.Client.State
const STATE_DISCONNECTED = 5;
const KEY_ENTER = 0xff0d;
// Shift_L/R, Control_L/R, Alt_L/R: all three held together give the keyboard back to the page
const RELEASE_KEYS = { shift: [0xffe1, 0xffe2], ctrl: [0xffe3, 0xffe4], alt: [0xffe9, 0xffea] };
const KEY_BACKSPACE = 0xff08;

let lib = null;
/** The machine being shown: { win, vm, info }; the live session: { client, display, screen, ... }. */
let view = null;
let session = null;
let opening = 0; // the last openRemoteDesktop call; an older answer still on its way is dropped
/** @type {WeakMap<Element, any>} each window's one Guacamole keyboard */
const keyboards = new WeakMap();

/** Apache Guacamole's client, loaded once, on first use. */
export function loadGuacamole() {
  if (!lib) {
    lib = import('../../../vendor/guacamole-common-js/guacamole-common.js').then(
      (m) => m.default,
      (err) => {
        lib = null;
        throw err;
      }
    );
  }
  return lib;
}

// What a closed tunnel says (backend/api/vm_desktop.py and guac_tunnel.py close with these reasons)
/** @type {Array<[RegExp, string, string]>} */
const REASON_WORDS = [
  [
    /isn't running/,
    'vmrdp.err_guacd',
    "The remote desktop service isn't running on this Kiboto. An admin can turn Remote desktop off and on again to restart it.",
  ],
  [/ticket/i, 'vmrdp.err_ticket', 'The connection took too long to start. Try again.'],
  [/origin/i, 'vmrdp.err_origin', 'Open Kiboto at its usual address and try again.'],
  [/could not be opened/, 'vmrdp.err_open', "The remote desktop service didn't answer. Try again in a moment."],
];
// What guacd says (Guacamole status codes)
/** @type {Array<[number[], string, string]>} */
const CODE_WORDS = [
  [[0x0301, 0x0303], 'vmrdp.err_password', "The machine didn't accept that account name or password."],
  [
    [0x0207, 0x0208],
    'vmrdp.err_reach',
    "The machine didn't answer on its remote desktop port. Turn on Remote Desktop inside it (Windows Pro, or xrdp on Linux) and let it through its firewall.",
  ],
  [
    [0x0203],
    'vmrdp.err_refused',
    'The machine refused the connection. Check that it allows Remote Desktop connections.',
  ],
  [[0x0209], 'vmrdp.err_taken', 'Someone signed in to this machine elsewhere, so this session ended.'],
  [[0x0201], 'vmrdp.err_busy', 'The machine is busy. Try again in a moment.'],
  [[0x0202, 0x0308], 'vmrdp.err_lost', 'The connection stopped answering.'],
  [[0x0206, 0x020a, 0x020b], 'vmrdp.err_closed', 'The machine ended the session.'],
];

// A machine without NLA (most xrdp setups) refuses the sign-in check Remember asks for, under
// guacd's "unauthorized" code: not a wrong password
const NO_NLA = /Security negotiation failed|wrong security type/i;

/** Plain words for why a session could not start or ended ({code, message} from the client). */
export function problemWords(status) {
  const code = Number(status?.code);
  const message = String(status?.message || '');
  if (NO_NLA.test(message)) {
    return t(
      'vmrdp.err_no_nla',
      "This machine doesn't offer the sign-in check (NLA) that Remember for this machine needs. Untick Remember to connect, and type the password each time."
    );
  }
  if (Number.isNaN(code)) {
    const hit = REASON_WORDS.find(([re]) => re.test(message));
    if (hit) return t(hit[1], hit[2]);
  }
  const known = CODE_WORDS.find(([codes]) => codes.includes(code));
  if (known) return t(known[1], known[2]);
  return t('vmrdp.err_other', 'The remote desktop stopped.');
}

/** Whether this browser can show an element in full screen (an iPhone's Safari cannot). */
export function canFullScreen() {
  return typeof document.documentElement?.requestFullscreen === 'function';
}

function windowHtml() {
  const close = t('diagnostics.close_btn', 'Close');
  return html`<div class="os-window-header">
      <div class="os-window-title">
        <span id="vm-rdp-title"></span>
        <span class="console-status-pill vm-rdp-pill" id="vm-rdp-pill" hidden></span>
      </div>
      <div class="os-window-controls">
        <button type="button" class="win-btn close-btn" data-rdp="close" title="${close}" aria-label="${close}"></button>
      </div>
    </div>
    <div class="vm-console-toolbar vm-rdp-toolbar" hidden>
      <span class="vm-rdp-hint" data-rdp-hint role="status" hidden>
        ${t('vmrdp.captured_hint', 'Keys go to the machine. To give the keyboard back, press Ctrl+Alt+Shift together or choose Release keyboard.')}
      </span>
      <button type="button" class="btn-console-act" data-rdp="release" ${isTouch() ? 'hidden' : ''}>
        ${t('vmrdp.release', 'Release keyboard')}
      </button>
      <button type="button" class="btn-console-act" data-rdp="cad"><span translate="no">Ctrl+Alt+Del</span></button>
      <button type="button" class="btn-console-act" data-rdp="keys" ${isTouch() ? '' : 'hidden'}>
        ${t('vm.soft_kbd', 'Keyboard')}
      </button>
      <button type="button" class="btn-console-act" data-rdp="clip">${t('vmrdp.send_clip', 'Send my clipboard')}</button>
      <button type="button" class="btn-console-act" data-rdp="full" ${canFullScreen() ? '' : 'hidden'}>${t('vcon.fullscreen', 'Full screen')}</button>
      <button type="button" class="btn-console-act" data-rdp="end">${t('vmrdp.disconnect', 'Disconnect')}</button>
    </div>
    <div class="vm-rdp-body">
      <div class="vm-rdp-panel" data-rdp-panel></div>
      <div class="vm-rdp-screen" tabindex="0" hidden aria-label="${t('vmrdp.screen', "The machine's screen")}"></div>
      <input type="text" class="vm-rdp-keys" data-rdp-keys tabindex="-1" autocomplete="off" autocapitalize="off"
        autocorrect="off" spellcheck="false" aria-label="${t('vmrdp.keys', 'Type into the machine')}" data-i18n-aria-label="vmrdp.keys" />
    </div>`;
}

function offHtml() {
  const admin = mayTurnOnRdp();
  return html`<p>${t('vmrdp.off', 'Remote desktop is off on this Kiboto.')}</p>
    <p class="vmx-hint">
      ${
        admin
          ? t(
              'vmrdp.off_admin',
              "Turning it on starts Apache Guacamole's remote desktop service (guacd) in a container of its own that only Kiboto can reach. The first start downloads it."
            )
          : t('vmrdp.off_ask', 'Ask an admin to turn it on.')
      }
    </p>
    ${
      admin
        ? html`<div class="vm-rdp-actions">
          <button type="button" class="btn-pill-toggle is-primary" data-rdp="on">
            ${t('vmrdp.turn_on', 'Turn on Remote desktop')}
          </button>
        </div>`
        : ''
    }`;
}

function natHtml(info) {
  // set to a bridge already, but it fell back to the private network: "set it to Bridge" can't help
  const hint = info?.fell_back
    ? t(
        'vmrdp.nat_fell_back',
        "This machine is set to {bridge}, but that bridge isn't available to Kiboto here, so the machine started on the private network. The console works either way.",
        { bridge: info.chosen || '' }
      )
    : t(
        'vmrdp.nat_hint',
        "In the machine's settings, set its network to Bridge, then restart it. The console works either way."
      );
  return html`<p>${t('srv.vmdesk_nat', 'Remote desktop needs the machine on the home network.')}</p>
    <p class="vmx-hint">${hint}</p>`;
}

/** Whether this account may forget a machine's remembered password (vms:manage, as the server asks). */
export function mayForget(user = /** @type {any} */ (globalThis).kibotoUser) {
  return userMay('vms:manage', user);
}

/** Whether this person may open the session with the machine's remembered account. */
export function usesRemembered(info) {
  return Boolean(info?.remembered) && info.remembered_usable !== false;
}

function loginHtml(info) {
  return html`<form class="vm-rdp-login" data-rdp-form autocomplete="off">
    <p class="vmx-hint">
      ${t(
        'vmrdp.intro',
        "Signs in to the machine's own Remote Desktop with one of its accounts. Remote Desktop must be on inside the machine: Windows Pro and later, or Linux with xrdp."
      )}
    </p>
    <label class="vm-rdp-field"
      ><span>${t('vmrdp.user', 'Account name on the machine')}</span>
      <input type="text" name="username" autocomplete="off" autocapitalize="off" spellcheck="false" value="${info.user || ''}"
    /></label>
    <label class="vm-rdp-field"
      ><span>${t('vmrdp.password', 'Password')}</span> <input type="password" name="password" autocomplete="off"
    /></label>
    ${
      usesRemembered(info)
        ? html`<p class="vmx-hint vm-rdp-remembered">
          ${t('vmrdp.remembered', 'A password is remembered for {user}. Leave the password empty to use it.', {
            user: info.user || '—',
          })}
          ${
            mayForget()
              ? html`<button type="button" class="btn-pill-toggle is-small is-ghost" data-rdp="forget">
                ${t('vmrdp.forget', 'Forget it')}
              </button>`
              : ''
          }
        </p>`
        : ''
    }
    ${
      // only those who may use the kept account may keep one (vms:manage, as the server asks)
      info.remembered_usable === false
        ? ''
        : html`<label class="vmx-check"
              ><input type="checkbox" name="remember" /><span
                >${t('vmrdp.remember', 'Remember for this machine')}</span
              ></label
            >
            <p class="vmx-hint">
              ${t(
                'vmrdp.remember_hint',
                'Kept sealed on this Kiboto and used only to open this remote desktop. Otherwise the password is asked each time.'
              )}
              ${t(
                'vmrdp.remember_nla',
                'To remember a password, Kiboto signs in with Network Level Authentication (NLA), so the machine checks it before anything is kept. A machine without NLA (most xrdp setups) needs its password each time.'
              )}
            </p>`
    }
    <p class="vm-rdp-problem" data-rdp-form-problem role="alert" hidden></p>
    <div class="vm-rdp-actions">
      <button type="submit" class="btn-pill-toggle is-primary">${t('vmrdp.connect', 'Connect')}</button>
    </div>
  </form>`;
}

function problemHtml(words, detail) {
  return html`<div class="vm-rdp-problem" role="alert">
      <p>${words}</p>
      ${detail ? html`<p class="vmx-hint">${t('vmrdp.detail', 'Details: {text}', { text: detail })}</p>` : ''}
    </div>
    <div class="vm-rdp-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-rdp="again">
        ${t('vmrdp.again', 'Connect again')}
      </button>
    </div>`;
}

const PILL = {
  connecting: ['vcon.st_connecting', 'Connecting…', 'warn'],
  live: ['vcon.st_live', 'Live', 'ok'],
  ended: ['vcon.st_disconnected', 'Disconnected', 'crit'],
};

function setPill(win, kind) {
  const pill = win.querySelector('#vm-rdp-pill');
  pill.hidden = !kind;
  if (!kind) return;
  const [key, words, tone] = PILL[kind];
  pill.textContent = `● ${t(key, words)}`;
  pill.dataset.tone = tone;
}

function showScreen(win, on) {
  win.querySelector('.vm-rdp-screen').hidden = !on;
  win.querySelector('[data-rdp-panel]').hidden = on;
  if (!on) win.querySelector('.vm-rdp-toolbar').hidden = true;
}

/** Ends the live session, if any, and lets go of the keyboard. */
export function endSession() {
  const s = session;
  session = null;
  if (!s) return;
  s.observer?.disconnect();
  clearTimeout(s.timer);
  try {
    s.keyboard?.reset();
    s.client.disconnect();
  } catch (err) {
    console.debug('[rdp] already closed', err);
  }
}

function showPanel(win, info) {
  endSession();
  view.info = info;
  showScreen(win, false);
  setPill(win, null);
  const panel = win.querySelector('[data-rdp-panel]');
  // a machine on the private network can't use it at all: said first, so nobody turns on (and
  // downloads) the service for a machine that still couldn't connect
  if (!info.bridged) {
    panel.innerHTML = natHtml(info);
  } else if (!info.service) {
    panel.innerHTML = offHtml();
  } else {
    panel.innerHTML = loginHtml(info);
    const form = panel.querySelector('[data-rdp-form]');
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      connect(win, form);
    });
    loadGuacamole().catch(() => {}); // fetched while the person types; a failure is said on Connect
    const first = form.querySelector(info.user ? 'input[name="password"]' : 'input[name="username"]');
    first?.focus();
  }
}

/** Shows why the session stopped, with "Connect again". */
export function showProblem(win, words, detail = '') {
  endSession();
  showScreen(win, false);
  setPill(win, 'ended');
  win.querySelector('[data-rdp-panel]').innerHTML = problemHtml(words, detail);
}

function formProblem(form, words) {
  const p = form.querySelector('[data-rdp-form-problem]');
  p.textContent = words;
  p.hidden = false;
}

function readForm(form) {
  const field = (name) => /** @type {HTMLInputElement} */ (form.querySelector(`[name="${name}"]`));
  return {
    username: field('username').value.trim(),
    password: field('password').value,
    remember: Boolean(field('remember')?.checked),
  };
}

function timeZone() {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    return /^[A-Za-z0-9_+/-]{1,64}$/.test(zone) ? zone : '';
  } catch (err) {
    return '';
  }
}

function screenSize(screen) {
  const box = screen.getBoundingClientRect();
  const clamp = (n, fallback) => Math.min(8192, Math.max(200, Math.round(n) || fallback));
  return { width: clamp(box.width, 1280), height: clamp(box.height, 800) };
}

/** Whether the window still shows the machine a connect or reload began for. */
function stillShown(win, mine) {
  return view === mine && win.isConnected;
}

async function connect(win, form) {
  const mine = view;
  const { vm, info } = mine;
  const fields = readForm(form);
  if (!fields.password && !usesRemembered(info)) {
    formProblem(form, t('vmrdp.need_password', "Type the password of the machine's account."));
    return;
  }
  const button = /** @type {HTMLButtonElement} */ (form.querySelector('[type="submit"]'));
  button.disabled = true;
  let G;
  try {
    G = await loadGuacamole();
  } catch (err) {
    if (!stillShown(win, mine)) return;
    button.disabled = false;
    formProblem(
      form,
      t('vmrdp.err_load', "This page couldn't load its remote desktop part. Reload the page and try again.")
    );
    return;
  }
  if (!stillShown(win, mine)) return;
  resumeAudio(G); // still inside the Connect press, so the browser lets sound play
  const screen = win.querySelector('.vm-rdp-screen');
  showScreen(win, true);
  setPill(win, 'connecting');
  const body = {
    ...fields,
    ...screenSize(screen),
    dpi: 96,
    timezone: timeZone(),
    audio: info.audio ? G.AudioPlayer.getSupportedTypes() : [],
  };
  let res;
  try {
    res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/desktop/ticket`, body);
  } catch (err) {
    if (stillShown(win, mine)) showProblem(win, err.message);
    return;
  }
  // closed, or another machine opened in this window, while the ticket was on its way: its ticket
  // is left unused (it runs out by itself), so no tunnel or sign-in opens behind nothing
  if (!stillShown(win, mine)) return;
  startSession(win, G, res);
}

function resumeAudio(G) {
  try {
    G.AudioContextFactory?.getAudioContext?.()
      ?.resume?.()
      ?.catch?.(() => {});
  } catch (err) {
    console.debug('[rdp] no sound here', err);
  }
}

/** Opens the session a ticket was made for ({ticket, ws_path}) through Kiboto's tunnel. */
export function startSession(win, G, res) {
  endSession();
  const screen = win.querySelector('.vm-rdp-screen');
  const [path, query = ''] = String(res.ws_path).split('?');
  const tunnel = new G.WebSocketTunnel(path);
  const client = new G.Client(tunnel);
  const display = client.getDisplay();
  screen.replaceChildren(display.getElement());
  const s = { client, display, screen, sent: '', timer: 0, observer: null, keyboard: null };
  session = s;
  const fail = (status) => {
    if (session === s) showProblem(win, problemWords(status), String(status?.message || ''));
  };
  tunnel.onerror = fail;
  client.onerror = fail;
  client.onstatechange = (state) => onState(win, s, state);
  client.onclipboard = (stream, mimetype) => receiveClipboard(G, stream, mimetype);
  display.onresize = () => fit(s);
  wireInput(G, win, s);
  watchSize(s);
  client.connect(query);
  return s;
}

function onState(win, s, state) {
  if (session !== s) return;
  if (state === STATE_CONNECTED) {
    setPill(win, 'live');
    win.querySelector('.vm-rdp-toolbar').hidden = false;
    s.screen.focus();
  } else if (state === STATE_DISCONNECTED) {
    showProblem(win, t('vmrdp.ended', 'The remote desktop session ended.'));
  }
}

function wireInput(G, win, s) {
  const el = s.display.getElement(); // new for each session, so its mouse goes with it
  const send = (e) => s.client.sendMouseState(e.state, true);
  const mouse = new G.Mouse(el);
  mouse.onEach(['mousedown', 'mouseup', 'mousemove'], send);
  const touch = new G.Mouse.Touchscreen(el);
  touch.onEach(['mousedown', 'mouseup', 'mousemove'], send);
  s.display.oncursor = (canvas, x, y) => s.display.showCursor(!mouse.setCursor(canvas, x, y));
  s.keyboard = windowKeyboard(G, win, s.screen);
}

/**
 * The window's one keyboard: Guacamole's Keyboard cannot be taken off an element again, so it is made
 * once per window and sends to whichever session is live. "Connect again" adds no second one.
 */
function windowKeyboard(G, win, screen) {
  if (keyboards.has(win)) return keyboards.get(win);
  const keyboard = new G.Keyboard(screen);
  const held = new Set();
  keyboard.onkeydown = (sym) => {
    session?.client.sendKeyEvent(1, sym);
    held.add(sym);
    if (releaseCombo(held)) {
      held.clear();
      releaseKeyboard(win);
    }
    return false;
  };
  keyboard.onkeyup = (sym) => {
    held.delete(sym);
    session?.client.sendKeyEvent(0, sym);
  };
  keepKeysInside(screen);
  screen.addEventListener('mousedown', () => {
    screen.focus();
    resumeAudio(G);
  });
  screen.addEventListener('focus', () => showCaptured(win, true));
  // a key held while the focus leaves (Alt+Tab, Cmd+Tab, a click elsewhere) never sends its keyup:
  // reset() lets every pressed key up, so the machine is told and nothing stays held
  screen.addEventListener('blur', () => {
    keyboard.reset();
    held.clear();
    showCaptured(win, false);
  });
  watchWindowBlur();
  keyboards.set(win, keyboard);
  return keyboard;
}

/**
 * Keys typed into the machine stay there: Guacamole only cancels their default, so they still bubbled up to
 * Kiboto's own shortcuts (Ctrl+Alt+L locked Kiboto from inside the machine, Ctrl+Alt+arrows moved windows,
 * a typed "t" opened Settings). They stop at the element, as the VNC screen's do.
 */
function keepKeysInside(el) {
  for (const type of ['keydown', 'keyup', 'keypress']) el.addEventListener(type, (e) => e.stopPropagation());
}

let windowBlurWatched = false;

/** Switching to another app may not blur the screen first: the page losing focus lets go too. */
function watchWindowBlur() {
  if (windowBlurWatched) return;
  windowBlurWatched = true;
  window.addEventListener('blur', () => session?.keyboard?.reset());
}

/** Whether Ctrl, Alt and Shift (either side) are all held: the way to give the keyboard back. */
export function releaseCombo(held) {
  return Object.values(RELEASE_KEYS).every((syms) => syms.some((k) => held.has(k)));
}

/** The hint while the keys go to the machine (not on a phone: it has no such keys or button). */
function showCaptured(win, on) {
  const hint = win.querySelector('[data-rdp-hint]');
  if (hint) hint.hidden = !on || isTouch();
}

/**
 * Gives the keyboard back to the page: every key the machine was told is down comes up again, and
 * the focus moves to "Release keyboard" (Tab goes on from there), or off the screen on a phone.
 */
export function releaseKeyboard(win) {
  keyboards.get(win)?.reset();
  const btn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-rdp="release"]'));
  if (btn && !btn.hidden) btn.focus();
  else /** @type {HTMLElement | null} */ (win.querySelector('.vm-rdp-screen'))?.blur();
  showCaptured(win, false);
}

/** The X11 keysym Guacamole sends for one typed character. */
export function keysymFor(ch) {
  const code = ch.codePointAt(0) || 0;
  if (ch === '\n' || ch === '\r') return KEY_ENTER;
  return code < 0x100 ? code : 0x01000000 | code;
}

/** Types text into the machine one key at a time (the phone keyboard has no keys of its own here). */
export function typeKeys(s, text) {
  for (const ch of String(text)) {
    const sym = keysymFor(ch);
    s.client.sendKeyEvent(1, sym);
    s.client.sendKeyEvent(0, sym);
  }
}

function press(s, sym) {
  s.client.sendKeyEvent(1, sym);
  s.client.sendKeyEvent(0, sym);
}

// what a phone keyboard's beforeinput asks for, as one key (Android sends Backspace this way)
const INPUT_KEYS = {
  deleteContentBackward: KEY_BACKSPACE,
  insertLineBreak: KEY_ENTER,
  insertParagraph: KEY_ENTER,
};

/**
 * The hidden field a phone's keyboard types into: each typed character, deletion and line goes to
 * the machine as it comes (beforeinput) and never lands in the field. A word the keyboard is still
 * composing (Gboard's suggestions, Chinese or Japanese input) goes once it is finished; the field
 * empties after each.
 */
function wirePhoneKeys(win) {
  const field = /** @type {HTMLInputElement} */ (win.querySelector('[data-rdp-keys]'));
  keepKeysInside(field);
  let composing = false;
  field.addEventListener('compositionstart', () => {
    composing = true;
  });
  field.addEventListener('compositionend', (e) => {
    composing = false;
    if (session && e.data) typeKeys(session, e.data);
    field.value = '';
  });
  field.addEventListener('beforeinput', (e) => {
    if (!session || composing || e.isComposing) return;
    const sym = INPUT_KEYS[e.inputType];
    if (e.inputType === 'insertText' && e.data) typeKeys(session, e.data);
    else if (sym) press(session, sym);
    else return; // anything else lands in the field; input sends it
    e.preventDefault();
  });
  field.addEventListener('input', (e) => {
    if (composing || /** @type {InputEvent} */ (e).isComposing) return;
    if (session && field.value) typeKeys(session, field.value);
    field.value = '';
  });
  field.addEventListener('keydown', (e) => {
    const sym = e.key === 'Backspace' ? KEY_BACKSPACE : e.key === 'Enter' ? KEY_ENTER : 0;
    if (!sym || !session || e.isComposing) return;
    e.preventDefault(); // no beforeinput follows: the key goes once
    press(session, sym);
  });
}

/** Scales the machine's screen to fill the window, keeping its shape. */
export function fit(s) {
  const w = s.display.getWidth();
  const h = s.display.getHeight();
  const box = s.screen.getBoundingClientRect();
  if (!w || !h || !box.width || !box.height) return;
  s.display.scale(Math.min(box.width / w, box.height / h));
}

/** The machine's screen follows the window: scaled at once, its size asked for once it settles. */
export function sizeChanged(s) {
  fit(s);
  clearTimeout(s.timer);
  s.timer = setTimeout(() => {
    const { width, height } = screenSize(s.screen);
    const key = `${width}x${height}`;
    if (key === s.sent) return;
    s.sent = key;
    s.client.sendSize(width, height);
  }, RESIZE_MS);
}

function watchSize(s) {
  s.sent = (({ width, height }) => `${width}x${height}`)(screenSize(s.screen));
  if (typeof ResizeObserver !== 'function') return;
  s.observer = new ResizeObserver(() => sizeChanged(s));
  s.observer.observe(s.screen);
}

function receiveClipboard(G, stream, mimetype) {
  if (!/^text\//.test(String(mimetype))) return;
  const reader = new G.StringReader(stream);
  let text = '';
  reader.ontext = (part) => {
    text += part;
  };
  reader.onend = () => {
    if (text && navigator.clipboard?.writeText) navigator.clipboard.writeText(text).catch(() => {});
  };
}

/** Hands this computer's clipboard text to the machine (paste it there). */
export async function sendClipboard(G, s) {
  let text;
  try {
    text = (await navigator.clipboard?.readText?.()) || '';
  } catch (err) {
    text = '';
  }
  if (!text) {
    showToast(t('vmrdp.clip_empty', "Your clipboard has no text, or this browser didn't let Kiboto read it."), 'info');
    return false;
  }
  const writer = new G.StringWriter(s.client.createClipboardStream('text/plain'));
  writer.sendText(text);
  writer.sendEnd();
  showToast(t('vmrdp.clip_sent', 'Sent. Paste it inside the machine.'), 'success');
  return true;
}

/** Ctrl+Alt+Del, which this computer would keep for itself. */
export function sendCtrlAltDel(s) {
  for (const k of CTRL_ALT_DEL) s.client.sendKeyEvent(1, k);
  for (const k of [...CTRL_ALT_DEL].reverse()) s.client.sendKeyEvent(0, k);
}

async function reload(win) {
  const mine = view;
  try {
    const info = await api.get(`/api/vms/${encodeURIComponent(mine.vm.id)}/desktop`);
    if (stillShown(win, mine)) showPanel(win, info);
  } catch (err) {
    if (stillShown(win, mine)) showToast(err.message, 'error');
  }
}

async function turnOn(win, btn) {
  btn.disabled = true;
  try {
    await api.put('/api/vm-desktop', { on: true });
    await reload(win);
  } catch (err) {
    btn.disabled = false;
    if (err.error !== 'cancelled') showToast(err.message, 'error');
  }
}

async function forget(win, btn) {
  const mine = view;
  btn.disabled = true;
  try {
    const info = await api.put(`/api/vms/${encodeURIComponent(mine.vm.id)}/desktop`, { forget_password: true });
    if (stillShown(win, mine)) showPanel(win, info);
  } catch (err) {
    btn.disabled = false;
    showToast(err.message, 'error');
  }
}

/** Closes the window and its session. */
export function closeRemoteDesktop() {
  opening += 1; // a window still being opened stays closed
  endSession();
  document.getElementById(WIN_ID)?.remove();
  view = null;
  try {
    /** @type {any} */ (window).DockManager?.unregister?.(DOCK_ID);
  } catch (err) {
    console.debug('[rdp] dock', err);
  }
}

async function onAction(win, e) {
  const btn = /** @type {HTMLButtonElement} */ (/** @type {HTMLElement} */ (e.target).closest('[data-rdp]'));
  if (!btn) return;
  const what = btn.dataset.rdp;
  if (what === 'close') return closeRemoteDesktop();
  if (what === 'on') return turnOn(win, btn);
  if (what === 'forget') return forget(win, btn);
  if (what === 'again') return reload(win);
  if (!session) return;
  if (what === 'keys') return /** @type {HTMLInputElement} */ (win.querySelector('[data-rdp-keys]')).focus();
  if (what === 'release') return releaseKeyboard(win);
  if (what === 'cad') sendCtrlAltDel(session);
  else if (what === 'clip') await sendClipboard(await loadGuacamole(), session);
  // the whole window goes full screen, so its toolbar and the phone keyboard's field come along
  else if (what === 'full') win.requestFullscreen?.()?.catch?.(() => {});
  else if (what === 'end') showProblem(win, t('vmrdp.ended', 'The remote desktop session ended.'));
  session?.screen.focus();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  win = document.createElement('div');
  win.id = WIN_ID;
  win.className = 'os-window vm-rdp-window';
  win.setAttribute('role', 'dialog');
  win.setAttribute('aria-labelledby', 'vm-rdp-title');
  win.innerHTML = windowHtml();
  document.body.appendChild(win);
  win.addEventListener('click', (e) => onAction(win, e));
  wirePhoneKeys(win);
  try {
    makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  } catch (err) {
    console.debug('[rdp] window manager not ready', err);
  }
  return win;
}

/** Opens "Remote desktop" for one machine ({id, name}); resolves to the window, or null. */
export async function openRemoteDesktop(vm) {
  const mine = ++opening;
  let info;
  try {
    info = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/desktop`);
  } catch (err) {
    if (mine === opening) showToast(err.message, 'error');
    return null;
  }
  if (mine !== opening) return null; // another machine was opened since
  const win = ensureWindow();
  view = { win, vm, info };
  win.dataset.vmId = vm.id; // a reload reopens it for this machine (dock/window-state.js)
  win.dataset.vmName = vm.name || '';
  const title = t('vmrdp.title', 'Remote desktop: {name}', { name: vm.name });
  win.querySelector('#vm-rdp-title').textContent = title;
  win.hidden = false;
  win.style.display = 'flex';
  const dm = /** @type {any} */ (window).DockManager;
  try {
    dm?.register(DOCK_ID, win, '#i-vm', title);
    if (dm?.windows?.[DOCK_ID]) dm.windows[DOCK_ID].onClose = closeRemoteDesktop;
    bringToFront(win);
  } catch (err) {
    console.debug('[rdp] window manager not ready', err);
  }
  showPanel(win, info);
  return win;
}
