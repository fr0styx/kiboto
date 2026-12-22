/**
 * The Clipboard panel in a machine screen's toolbar (vmclip-1): Screen with sound (SPICE, through the
 * guest agent, spice-clipboard.js) and the console (VNC, through the machine's clipboard channel and
 * noVNC's cut text). The browser lets a page touch this computer's clipboard only on a press, so the
 * panel shows the text the machine copied last with a Copy button, and a box to paste text into and
 * Send to the machine.
 *
 * - Text only, at most CLIP_MAX bytes of UTF-8 either way; nothing goes through Kiboto's server
 *   besides the screen's own connection, and nothing of it is logged or kept: the text lives in the
 *   page while the screen is open.
 * - Only for those who may use the machine's screen: the windows mount it only for them.
 * - When the machine has no clipboard agent, the panel says so ("Install the guest tools...") and
 *   Copy and Send stay off, saying why. When the console's clipboard channel is off, it says that
 *   (and where else the clipboard works), not that the guest tools are missing.
 * - Its words are a part of their own ("vmcpan"), shared by both windows.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText, formatBytes } from '../../utils.js';
import { userMay } from './rdp-offer.js';
// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vmcpan")
await loadTexts('vmcpan');

/** The most text that goes either way at once, in bytes of UTF-8. */
export const CLIP_MAX = 256 * 1024;

/**
 * What the panel reads and does for one screen.
 * @typedef {object} ClipSource
 * @property {() => string} state 'ready', 'checking', 'no_agent', 'channel_off' (the console: the
 *   machine's clipboard channel is off) or 'console' (Screen with sound: the clipboard goes to the console)
 * @property {() => string} latest the text the machine copied last ('' for none)
 * @property {() => boolean} over the machine's last copy was more than CLIP_MAX
 * @property {() => boolean} fresh that text is not on this computer yet
 * @property {(text: string) => string} send 'sent', 'off', 'empty' or 'too_big'
 * @property {() => void} [copied] the text went onto this computer by Copy
 * @property {boolean} [spiceOn] the machine has Screen with sound (it shares the clipboard there)
 */

/** Whether this account may use a machine's clipboard: the same scopes that open its screen. */
export function mayUseClipboard(user = /** @type {any} */ (globalThis).kibotoUser) {
  return ['vms:write', 'vms:manage', 'vms:console', 'system:config'].some((s) => userMay(s, user));
}

/** UTF-8 bytes of a text. */
export function utf8Bytes(text) {
  return new TextEncoder().encode(String(text ?? '')).length;
}

/** The toolbar's Clipboard button and its panel (hidden until pressed). `id`: the panel's id. */
export function clipPanelHtml(id) {
  return html`<span class="vm-clip-wrap" data-clip-wrap>
    <button type="button" class="btn-console-act vm-clip-btn" data-clip="toggle" aria-haspopup="dialog"
      aria-expanded="false" aria-controls="${id}" title="${t('vmcpan.title', 'Copy and paste text with the machine')}">
      <span>${t('vmcpan.button', 'Clipboard')}</span><span class="vm-clip-dot" data-clip-dot aria-hidden="true" hidden></span>
    </button>
    <div class="vm-clip-panel" id="${id}" role="dialog" tabindex="-1" aria-label="${t('vmcpan.button', 'Clipboard')}" hidden>
      <p class="vmx-note is-warn vm-clip-warn" data-clip-warn role="status" hidden></p>
      <div class="vm-clip-sec">
        <div class="vm-clip-head">
          <span class="vmx-label" id="${id}-in-label">${t('vmcpan.from', 'Copied in the machine')}</span>
          <button type="button" class="btn-pill-toggle is-small" data-clip="copy">${t('vmcpan.copy', 'Copy')}</button>
        </div>
        <textarea class="vmx-input vmx-textarea vm-clip-text" id="${id}-in" rows="4" readonly spellcheck="false"
          aria-labelledby="${id}-in-label" hidden></textarea>
        <p class="vmx-hint" data-clip-empty>${t('vmcpan.empty', 'Text you copy in the machine shows here.')}</p>
        <p class="vmx-note is-warn" data-clip-over hidden>
          ${t('vmcpan.too_big_in', 'The machine copied more text than this window takes: up to {size} at a time.', {
            size: formatBytes(CLIP_MAX, 0),
          })}
        </p>
      </div>
      <div class="vm-clip-sec">
        <label class="vmx-label" for="${id}-out">${t('vmcpan.to', 'Send to the machine')}</label>
        <textarea class="vmx-input vmx-textarea vm-clip-text" id="${id}-out" rows="3" spellcheck="false"
          placeholder="${t('vmcpan.placeholder', 'Paste or type text here')}"></textarea>
        <div class="vm-clip-foot">
          <span class="vmx-hint">${t('vmcpan.limit', 'Text only, up to {size}. Paste it in the machine with Ctrl+V.', {
            size: formatBytes(CLIP_MAX, 0),
          })}</span>
          <button type="button" class="btn-pill-toggle is-small is-primary" data-clip="send">${t('vmcpan.send', 'Send')}</button>
        </div>
      </div>
    </div>
  </span>`;
}

/** The warning for a source's state, or '' when the clipboard works. */
export function stateWords(state, spiceOn = false) {
  if (state === 'checking') return t('vmcpan.checking', "Waiting for the machine's guest tools…");
  if (state === 'no_agent') {
    const head = t('vmcpan.no_agent', 'Install the guest tools to share the clipboard.');
    return `${head} ${t('vmcpan.no_agent_how', "The machine's Overview shows how.")}`;
  }
  if (state === 'channel_off') {
    // the console can't tell whether the guest tools run: it says only what it knows, the channel is off
    const head = t(
      'vmcpan.chan_off',
      "This machine's clipboard channel is off, so the console can't share the clipboard."
    );
    const how = spiceOn
      ? t('vmcpan.use_spice', 'Screen with sound, under More, shares it through the guest tools.')
      : t('vmcpan.channel_off', "Turn the channel on in the machine's settings (used from its next start).");
    return `${head} ${how}`;
  }
  if (state === 'console') {
    return t('vmcpan.in_console', "This machine's clipboard goes to its console (its clipboard channel is on).");
  }
  return '';
}

/** Why Send can't be pressed, or ''. */
function whyNoSend(state, text) {
  if (state !== 'ready')
    return stateWords(state) || t('vmcpan.no_agent', 'Install the guest tools to share the clipboard.');
  if (!text) return t('vmcpan.need_text', 'Paste or type text first.');
  return '';
}

/** Says what became of a Send. */
export function saySend(said) {
  if (said === 'sent') {
    showToast(t('vmcpan.sent', "The text is on the machine's clipboard. Paste it there with Ctrl+V."), 'success');
  } else if (said === 'too_big') {
    showToast(
      t('vmcpan.too_big', 'That is too much text for the machine: up to {size} at a time.', {
        size: formatBytes(CLIP_MAX, 0),
      }),
      'warn'
    );
  } else if (said === 'empty') {
    showToast(t('vmcpan.need_text', 'Paste or type text first.'), 'info');
  } else {
    showToast(t('vmcpan.no_agent', 'Install the guest tools to share the clipboard.'), 'warn');
  }
}

/**
 * Wires the panel in `root` (the window holding clipPanelHtml) to whatever `source()` answers now
 * (null: the panel and its button are hidden). `onOpen()` runs each time it opens (the console reads
 * the machine's clipboard channel then). Returns { refresh, open, close, isOpen }.
 * @param {HTMLElement} root
 * @param {() => ClipSource | null} source
 * @param {{ onOpen?: () => void }} [opts]
 */
export function mountClipPanel(root, source, { onOpen = () => {} } = {}) {
  const wrap = /** @type {HTMLElement} */ (root.querySelector('[data-clip-wrap]'));
  const btn = /** @type {HTMLButtonElement} */ (wrap.querySelector('[data-clip="toggle"]'));
  const panel = /** @type {HTMLElement} */ (wrap.querySelector('.vm-clip-panel'));
  const part = (sel) => /** @type {any} */ (panel.querySelector(sel));
  const warn = part('[data-clip-warn]');
  const shown = part('.vm-clip-text[readonly]');
  const empty = part('[data-clip-empty]');
  const over = part('[data-clip-over]');
  const copy = /** @type {HTMLButtonElement} */ (part('[data-clip="copy"]'));
  const box = /** @type {HTMLTextAreaElement} */ (part('.vm-clip-text:not([readonly])'));
  const send = /** @type {HTMLButtonElement} */ (part('[data-clip="send"]'));

  function setWhy(el, why) {
    el.disabled = !!why;
    if (why) el.title = why;
    else el.removeAttribute('title');
  }

  function refresh() {
    const src = source();
    wrap.hidden = !src;
    if (!src) return close();
    const state = src.state();
    const text = state === 'console' ? '' : src.latest();
    const fresh = !!text && src.fresh();
    /** @type {HTMLElement} */ (wrap.querySelector('[data-clip-dot]')).hidden = !fresh;
    btn.setAttribute(
      'aria-label',
      fresh ? t('vmcpan.fresh', 'Clipboard: the machine copied text') : t('vmcpan.button', 'Clipboard')
    );
    const words = stateWords(state, !!src.spiceOn);
    warn.textContent = words;
    warn.hidden = !words;
    warn.classList.toggle('is-warn', state !== 'checking');
    if (shown.value !== text) shown.value = text;
    shown.hidden = !text;
    empty.hidden = !!text;
    over.hidden = !src.over();
    setWhy(copy, text ? '' : t('vmcpan.nothing', 'Nothing copied in the machine yet.'));
    setWhy(send, whyNoSend(state, box.value));
    if (!panel.hidden) fitRoom();
  }

  /** Keeps the open panel inside its window: with less room under the button than it needs, it
   *  scrolls itself. Cut off by the window, its box took the focus by scrolling the whole window, and
   *  the next press (Full screen) landed beside its button. */
  function fitRoom() {
    panel.style.removeProperty('max-height');
    const room = Math.floor(root.getBoundingClientRect().bottom - panel.getBoundingClientRect().top - 8);
    if (room > 0 && panel.scrollHeight > room) panel.style.maxHeight = `${room}px`;
  }

  function outside(e) {
    if (!wrap.contains(/** @type {Node} */ (e.target))) close();
  }

  function open() {
    if (!panel.hidden) return;
    panel.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', outside, true);
    refresh();
    onOpen();
    panel.focus({ preventScroll: true });
  }

  function close(back = false) {
    if (panel.hidden) return;
    panel.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside, true);
    if (back) btn.focus({ preventScroll: true });
  }

  async function doCopy() {
    const src = source();
    const text = src?.latest();
    if (!text) return false;
    try {
      await copyText(text);
    } catch {
      showToast(t('vmcpan.copy_failed', 'The text could not be copied to this computer.'), 'error');
      return false;
    }
    src.copied?.();
    showToast(t('vmcpan.copied', 'Copied to this computer.'), 'success');
    refresh();
    return true;
  }

  function doSend() {
    const src = source();
    if (!src) return 'off';
    const said = utf8Bytes(box.value) > CLIP_MAX ? 'too_big' : src.send(box.value);
    saySend(said);
    if (said === 'sent') box.value = '';
    refresh();
    return said;
  }

  btn.addEventListener('click', () => (panel.hidden ? open() : close()));
  copy.addEventListener('click', doCopy);
  send.addEventListener('click', doSend);
  box.addEventListener('input', () => setWhy(send, whyNoSend(source()?.state() || '', box.value)));
  panel.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation(); // the panel's, not the window's (it would close the screen)
      close(true);
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target === box && !send.disabled) {
      e.preventDefault();
      doSend();
    }
  });
  refresh();
  return {
    refresh,
    open,
    close,
    get isOpen() {
      return !panel.hidden;
    },
  };
}
