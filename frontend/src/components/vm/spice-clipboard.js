/**
 * Copy and paste of text in "Screen with sound" (ADR 0031 B5): Kiboto's own add-on to spice-html5
 * 0.3.0, whose files stay unmodified. The library passes the SPICE guest agent's messages on the main
 * channel to `process_channel_message` and sends with `send_agent_message`; this module wraps those two
 * on the one connection it is given (never the library's prototypes) and speaks the agent's clipboard
 * messages (spice-protocol vd_agent.h: GRAB, REQUEST, CLIPBOARD, RELEASE, MAX_CLIPBOARD), text only.
 *
 * - The machine's side needs the SPICE guest agent (spice-vdagent, or the Windows guest tools); an agent
 *   without "clipboard by demand" gets nothing new.
 * - From the browser: only on a press (the Paste button reads the clipboard, Ctrl+V or Cmd+V on the
 *   screen takes the browser's paste event), at most CLIP_MAX bytes of UTF-8.
 * - From the machine: what it copies is fetched (at most CLIP_MAX) and written to this computer's
 *   clipboard only while this window has the focus and the browser grants writing; otherwise the
 *   window offers it with a Copy button. Nothing is ever read or written in the background.
 * - Only for those who may use the machine's screen (the ticket's scopes): anyone else's session never
 *   announces the clipboard to the agent, so the agent sends nothing.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText, formatBytes } from '../../utils.js';
import { userMay } from './rdp-offer.js';
// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vmclip")
await loadTexts('vmclip');

/** The most text that goes either way at once, in bytes of UTF-8. */
export const CLIP_MAX = 256 * 1024;
/** How long Ctrl+V waits for the browser's paste event before the key goes to the machine as it is. */
export const PASTE_WAIT_MS = 400;
/** How long the machine gets to take the text before the paste key follows it. */
export const SETTLE_MS = 150;

// SPICE main channel (spice-protocol enums.h) and the agent's message header (vd_agent.h)
const AGENT_DISCONNECTED = 108;
const AGENT_DATA = 109;
const HEADER = 20; // protocol, type, opaque (64 bit), size
const VD = { CLIPBOARD: 4, ANNOUNCE: 6, GRAB: 7, REQUEST: 8, RELEASE: 9, MAX_CLIPBOARD: 14 };
const CLIP_TYPES = [VD.CLIPBOARD, VD.GRAB, VD.REQUEST, VD.RELEASE];
const CAP = { BY_DEMAND: 5, GUEST_CRLF: 9, MAX_CLIPBOARD: 10 };
// the library's own three (mouse state, monitors config, reply) and clipboard by demand
export const OUR_CAPS = (1 << 0) | (1 << 1) | (1 << 2) | (1 << CAP.BY_DEMAND);
const UTF8_TEXT = 1;
// the inputs channel's key messages and PC AT scan codes, as the library sends them
const KEY_DOWN = 101;
const KEY_UP = 102;
const CTRL = 0x1d;
const V = 0x2f;
const LEFT_WIN = 0x5be0;

/** Whether this account may use a machine's clipboard: the same scopes that open its screen. */
export function mayUseClipboard(user = /** @type {any} */ (globalThis).kibotoUser) {
  return ['vms:write', 'vms:manage', 'vms:console', 'system:config'].some((s) => userMay(s, user));
}

function words(...ns) {
  const out = new Uint8Array(4 * ns.length);
  const dv = new DataView(out.buffer);
  ns.forEach((n, i) => dv.setUint32(4 * i, n >>> 0, true));
  return out;
}

function joined(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

/** A message body the library's send_agent_message takes ({ buffer_size, to_buffer }). */
export function agentBody(bytes) {
  return {
    buffer_size: () => bytes.length,
    to_buffer: (/** @type {ArrayBuffer} */ a, at = 0) => new Uint8Array(a, at, bytes.length).set(bytes),
  };
}

/** A message the library's send_msg takes: type (16 bit), size (32 bit), body. */
function miniMessage(type, bytes) {
  return {
    type,
    buffer_size: () => 6 + bytes.length,
    to_buffer: (/** @type {ArrayBuffer} */ a, at = 0) => {
      const dv = new DataView(a);
      dv.setUint16(at, type, true);
      dv.setUint32(at + 2, bytes.length, true);
      new Uint8Array(a, at + 6, bytes.length).set(bytes);
    },
  };
}

/** The key presses that paste in the machine: V while Ctrl is held there, or for a Mac's Cmd+V the
 *  Windows key let go and Ctrl+V (the machine is a PC). */
export function pasteKeys(how) {
  if (how === 'mac') {
    return [
      [KEY_UP, LEFT_WIN | 0x8000],
      [KEY_DOWN, CTRL],
      [KEY_DOWN, V],
      [KEY_UP, V | 0x80],
      [KEY_UP, CTRL | 0x80],
    ];
  }
  return [
    [KEY_DOWN, V],
    [KEY_UP, V | 0x80],
  ];
}

function onMac() {
  const nav = /** @type {any} */ (globalThis.navigator) || {};
  return /Mac|iPhone|iPad/i.test(String(nav.userAgentData?.platform || nav.platform || ''));
}

/** Which paste a key press is: 'ctrl' (Ctrl+V, Ctrl+Shift+V), 'mac' (Cmd+V on a Mac), or null. */
export function pasteKind(e, mac = onMac()) {
  const v = e.code === 'KeyV' || String(e.key || '').toLowerCase() === 'v';
  if (!v || e.altKey) return null;
  if (e.ctrlKey && !e.metaKey) return 'ctrl';
  if (mac && e.metaKey && !e.ctrlKey) return 'mac';
  return null;
}

/** The 32-bit word at index i of a message body. */
function wordAt(bytes, i) {
  return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).getUint32(4 * i, true);
}

function decode(bytes) {
  return new TextDecoder('utf-8').decode(bytes).replace(/\0+$/, '');
}

/**
 * Puts the clipboard on one spice-html5 connection (`sc`, a SpiceMainConn just made). `changed(what)`
 * hears 'ready' / 'off' (the agent takes or lost the clipboard), 'waiting' (the machine copied text that
 * is not on this computer yet), 'copied' (written to this computer), 'too_big' (the machine copied
 * more than CLIP_MAX). `canWrite()` says whether this computer's clipboard may be written now.
 */
export function attachClipboard(sc, { changed = (_what) => {}, canWrite = async () => false } = {}) {
  const own = sc.process_channel_message;
  const st = {
    ready: false,
    crlf: false,
    /** bytes on offer to the machine (it asks for them when something there pastes) */
    ours: /** @type {Uint8Array|null} */ (null),
    /** the machine's text not yet on this computer */
    waiting: '',
    asked: false,
    /** an agent message still coming in pieces: { type, left, parts, over } */
    part: /** @type {any} */ (null),
    pending: /** @type {any} */ (null),
    swallowUp: false,
    timers: new Set(),
    stopped: false,
  };

  const send = (type, bytes) => sc.send_agent_message(type, agentBody(bytes));

  sc.announce_agent_capabilities = (request) => send(VD.ANNOUNCE, words(request ? 1 : 0, OUR_CAPS));

  function reset() {
    const was = st.ready;
    Object.assign(st, { ready: false, ours: null, waiting: '', asked: false, part: null });
    if (was) changed('off');
  }

  function agentCaps(bytes) {
    if (bytes.length < 8) return;
    const caps = wordAt(bytes, 1);
    const has = (n) => (caps & (1 << n)) !== 0;
    st.crlf = has(CAP.GUEST_CRLF);
    const was = st.ready;
    st.ready = has(CAP.BY_DEMAND);
    if (st.ready && has(CAP.MAX_CLIPBOARD)) send(VD.MAX_CLIPBOARD, words(CLIP_MAX));
    if (st.ready !== was) changed(st.ready ? 'ready' : 'off');
  }

  async function arrived(text) {
    st.waiting = text;
    let wrote = false;
    try {
      if (await canWrite()) {
        await navigator.clipboard.writeText(text);
        wrote = true;
      }
    } catch (err) {
      console.debug('[spice] clipboard not written', err);
    }
    if (st.stopped || st.waiting !== text) return;
    if (wrote) st.waiting = '';
    changed(wrote ? 'copied' : 'waiting');
  }

  function handle(type, data, over) {
    if (!st.ready) return;
    if (type === VD.GRAB) {
      const types = data ? Array.from({ length: data.length >> 2 }, (_, i) => wordAt(data, i)) : [];
      st.ours = null; // the machine's own clipboard now
      st.asked = types.includes(UTF8_TEXT);
      if (st.asked) send(VD.REQUEST, words(UTF8_TEXT));
    } else if (type === VD.REQUEST) {
      const want = data && data.length >= 4 ? wordAt(data, 0) : 0;
      const give = want === UTF8_TEXT && st.ours ? st.ours : new Uint8Array(0);
      send(VD.CLIPBOARD, joined(words(want), give));
    } else if (type === VD.CLIPBOARD) {
      if (!st.asked) return;
      st.asked = false;
      if (over) return changed('too_big');
      if (!data || data.length < 4 || wordAt(data, 0) !== UTF8_TEXT) return;
      const text = decode(data.subarray(4));
      arrived(st.crlf ? text.replace(/\r\n/g, '\n') : text);
    } else if (type === VD.RELEASE) {
      if (st.waiting) {
        st.waiting = '';
        changed('copied');
      }
    }
  }

  function piece(bytes) {
    const p = st.part;
    const take = bytes.subarray(0, p.left);
    p.left -= take.length;
    if (!p.over && p.parts) p.parts.push(take);
    if (p.left > 0) return;
    st.part = null;
    if (p.parts) handle(p.type, p.over ? null : joined(...p.parts), p.over);
  }

  /** Every main channel message passes here first; true when it was the clipboard's. */
  function message(msg) {
    if (msg?.type === AGENT_DISCONNECTED) reset();
    if (msg?.type !== AGENT_DATA || !(msg.data instanceof ArrayBuffer)) return false;
    const bytes = new Uint8Array(msg.data);
    if (st.part) {
      piece(bytes);
      return true;
    }
    if (bytes.length < HEADER) return false;
    const dv = new DataView(msg.data);
    const type = dv.getUint32(4, true);
    const size = dv.getUint32(16, true);
    const body = bytes.subarray(HEADER);
    if (type === VD.ANNOUNCE) agentCaps(body);
    if (!CLIP_TYPES.includes(type)) {
      // the library's own (capabilities, file transfer); the rest of a long one is not a message
      if (size > body.length) st.part = { type, left: size - body.length, parts: null, over: false };
      return false;
    }
    const over = size > CLIP_MAX + 4;
    st.part = { type, left: size, parts: [], over };
    piece(body);
    return true;
  }

  sc.process_channel_message = (msg) => message(msg) || (own ? own.call(sc, msg) : false);

  /** Offers text to the machine ('sent'), or says why not ('off', 'empty', 'too_big'). */
  function offer(text) {
    if (!st.ready || st.stopped) return 'off';
    let s = String(text ?? '');
    if (!s) return 'empty';
    if (st.crlf) s = s.replace(/\r?\n/g, '\r\n');
    const bytes = new TextEncoder().encode(s);
    if (bytes.length > CLIP_MAX) return 'too_big';
    st.ours = bytes;
    send(VD.GRAB, words(UTF8_TEXT));
    return 'sent';
  }

  function typePaste(how) {
    const inputs = sc.inputs;
    if (st.stopped || !inputs || inputs.state !== 'ready') return;
    for (const [kind, code] of pasteKeys(how)) inputs.send_msg(miniMessage(kind, words(code)));
  }

  function later(fn, ms) {
    const id = setTimeout(() => {
      st.timers.delete(id);
      fn();
    }, ms);
    st.timers.add(id);
    return id;
  }

  /** The browser's paste ended (text) or never came (null): the machine gets the text, then the key. */
  function finish(text) {
    const p = st.pending;
    if (!p) return 'none';
    st.pending = null;
    clearTimeout(p.timer);
    st.timers.delete(p.timer);
    if (text === null) {
      typePaste(p.how); // no paste event: the machine pastes what it has, as before
      return 'keys';
    }
    const said = offer(text);
    if (said === 'too_big') return said;
    if (said === 'sent') later(() => typePaste(p.how), SETTLE_MS);
    else typePaste(p.how);
    return said;
  }

  return {
    offer,
    finish,
    get ready() {
      return st.ready && !st.stopped;
    },
    get waiting() {
      return st.waiting;
    },
    /** The text waiting for Copy was copied by hand. */
    taken() {
      st.waiting = '';
    },
    /** Capture-phase keydown on the screen: Ctrl+V or Cmd+V waits for the browser's paste event. */
    keydown(e) {
      const how = st.ready && !st.stopped ? pasteKind(e) : null;
      if (!how) return false;
      e.stopPropagation(); // not to the library yet, and no preventDefault: the browser's paste event follows
      if (e.repeat || st.pending) {
        e.preventDefault();
        return true;
      }
      st.swallowUp = true;
      st.pending = { how, timer: later(() => finish(null), PASTE_WAIT_MS) };
      return true;
    },
    keyup(e) {
      const v = e.code === 'KeyV' || String(e.key || '').toLowerCase() === 'v';
      if (!st.swallowUp || !v) return false;
      st.swallowUp = false;
      e.stopPropagation();
      e.preventDefault();
      return true;
    },
    /** The browser's paste event on the screen, after Ctrl+V: its text, if one was waited for. */
    paste(e) {
      if (!st.pending) return null;
      e.preventDefault();
      return finish(e.clipboardData?.getData('text/plain') ?? '');
    },
    stop() {
      st.stopped = true;
      for (const id of st.timers) clearTimeout(id);
      st.timers.clear();
      Object.assign(st, { ours: null, waiting: '', pending: null, part: null });
    },
  };
}

// ---- the window's side: the toolbar's Copy and Paste, and what they say ----

/** The toolbar's clipboard parts, before Ctrl+Alt+Del: a note and Copy for the machine's text, Paste. */
export function clipToolbarHtml() {
  return html`<span class="vm-rdp-hint" data-spice-clip-note role="status" hidden>
      ${t('vmclip.waiting', 'The machine copied text.')}
    </span>
    <button type="button" class="btn-console-act" data-spice="copy" hidden>${t('vmclip.copy', 'Copy to this computer')}</button>
    <button type="button" class="btn-console-act" data-spice="paste" hidden>${t('vmclip.paste', 'Paste text')}</button>`;
}

/** Whether this browser lets a press read its clipboard (HTTPS or this computer's own address). */
export function canReadClipboard(nav = /** @type {any} */ (globalThis.navigator)) {
  return typeof nav?.clipboard?.readText === 'function';
}

/** Shows the toolbar's clipboard parts for the connection's clipboard (none: all hidden). */
export function showClipboard(win, clip) {
  const waiting = !!(clip?.ready && clip.waiting);
  const note = /** @type {HTMLElement|null} */ (win.querySelector('[data-spice-clip-note]'));
  const copy = /** @type {HTMLElement|null} */ (win.querySelector('[data-spice="copy"]'));
  const paste = /** @type {HTMLElement|null} */ (win.querySelector('[data-spice="paste"]'));
  if (note) note.hidden = !waiting;
  if (copy) copy.hidden = !waiting;
  if (paste) paste.hidden = !(clip?.ready && canReadClipboard());
}

/** Whether the machine's text may go onto this computer's clipboard without a press: only while this
 *  window has the focus and the browser grants writing (Chrome does; Safari and Firefox ask for a press). */
export async function mayWriteNow(win, nav = /** @type {any} */ (globalThis.navigator)) {
  if (!globalThis.isSecureContext || typeof nav?.clipboard?.writeText !== 'function') return false;
  if (!document.hasFocus() || document.hidden || !win.contains(document.activeElement)) return false;
  try {
    const p = await nav.permissions?.query?.({ name: /** @type {any} */ ('clipboard-write') });
    return p?.state === 'granted';
  } catch {
    return false; // a browser that does not know this permission asks for a press
  }
}

/** Says what became of a paste ('sent', 'empty', 'too_big'); after Ctrl+V only a refusal (the key
 *  itself shows the rest). */
export function sayPaste(said, pressed = false) {
  if (said === 'too_big') {
    showToast(
      t('vmclip.too_big', 'That is too much text for the machine: up to {size} at a time.', {
        size: formatBytes(CLIP_MAX, 0),
      }),
      'warn'
    );
  } else if (said === 'empty' && pressed) {
    showToast(t('vmclip.empty', 'The clipboard on this computer has no text.'), 'info');
  } else if (said === 'sent' && pressed) {
    showToast(t('vmclip.sent', "The text is on the machine's clipboard. Paste it there with Ctrl+V."), 'success');
  }
}

/** Says the machine copied more text than goes over (CLIP_MAX). */
export function sayTooBigIn() {
  showToast(
    t('vmclip.too_big_in', 'The machine copied more text than this window takes: up to {size} at a time.', {
      size: formatBytes(CLIP_MAX, 0),
    }),
    'warn'
  );
}

/** Paste: reads this computer's clipboard (the browser may ask first) and offers it to the machine. */
export async function pasteFromComputer(clip, nav = /** @type {any} */ (globalThis.navigator)) {
  let text;
  try {
    text = await nav.clipboard.readText();
  } catch (err) {
    console.debug('[spice] clipboard not read', err);
    showToast(
      t(
        'vmclip.read_failed',
        "The browser did not let Kiboto read the clipboard. Press Ctrl+V on the machine's screen instead."
      ),
      'warn'
    );
    return 'refused';
  }
  const said = clip.offer(text);
  sayPaste(said, true);
  return said;
}

/** Copy: puts the machine's waiting text on this computer's clipboard (a press, so also on plain HTTP). */
export async function copyToComputer(clip) {
  const text = clip?.waiting;
  if (!text) return false;
  try {
    await copyText(text);
  } catch {
    showToast(t('vmclip.copy_failed', 'The text could not be copied to this computer.'), 'error');
    return false;
  }
  clip.taken();
  showToast(t('vmclip.copied', 'Copied to this computer.'), 'success');
  return true;
}
