/**
 * What the VM rebuild adds to the console: the clipboard both ways through the guest tools (when
 * they run), "Type this text" in the machine's keyboard layout, fit-to-window or actual size, and a
 * row of special keys on phones, where there is no Esc, Tab or arrow key.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { clipboardOn, refusalText } from './words.js';
import { bindMenu, menuHtml } from './menu.js';
import { mayManageVms } from './rights.js';
import * as con from './console.js';
import { LAYOUTS } from './layouts.js';

export { LAYOUTS };

/** The layout a machine was made with (Settings › Show advanced, for new machines), or ''. */
export function machineLayout(vm) {
  const id = String(vm?.keyboard_layout || '');
  return LAYOUTS.some(([l]) => l === id) ? id : '';
}

/** The layout to suggest: the page's language. */
export function suggestedLayout(lang = document.documentElement.lang || navigator.language || 'en') {
  const l = String(lang).toLowerCase();
  if (l.startsWith('en-gb')) return 'en-gb';
  const two = l.slice(0, 2);
  return LAYOUTS.some(([id]) => id === two) ? two : 'en-us';
}

/** The special keys on the phone row: its key cap (the same in every language), X11 keysym and code. */
export const SPECIAL_KEYS = [
  { id: 'esc', cap: 'Esc', sym: 0xff1b, code: 'Escape', serial: '\x1b' },
  { id: 'tab', cap: 'Tab', sym: 0xff09, code: 'Tab', serial: '\t' },
  { id: 'left', cap: '←', sym: 0xff51, code: 'ArrowLeft', serial: '\x1b[D' },
  { id: 'up', cap: '↑', sym: 0xff52, code: 'ArrowUp', serial: '\x1b[A' },
  { id: 'down', cap: '↓', sym: 0xff54, code: 'ArrowDown', serial: '\x1b[B' },
  { id: 'right', cap: '→', sym: 0xff53, code: 'ArrowRight', serial: '\x1b[C' },
  { id: 'ctrlc', cap: 'Ctrl+C', serial: '\x03' },
  { id: 'cad', cap: 'Ctrl+Alt+Del' },
];

function sendSpecial(win, id) {
  const key = SPECIAL_KEYS.find((k) => k.id === id);
  if (!key) return;
  const mode = win._activeMode || 'gui';
  if (mode === 'cli') {
    if (key.serial && con._activeSerialWs && con._activeSerialWs.readyState === 1) con._activeSerialWs.send(key.serial);
    return;
  }
  if (id === 'ctrlc') return con._sendCtrlCToRfb();
  if (id === 'cad') return win.querySelector('#btn-vnc-cad')?.click();
  con._sendKeyToRfb(key.sym, key.code);
}

/** The console's extra commands: typing, the clipboard (only with the machine's clipboard channel),
 *  scaling. */
export function extraItems(clipboard, fit = true) {
  const items = [{ cmd: 'type', label: t('vmx.type_title', 'Type this text') }];
  if (clipboard) {
    items.push({ cmd: 'clip-get', label: t('vmx.clip_get', 'Copy from the VM') });
    items.push({ cmd: 'clip-send', label: t('vmx.clip_send', 'Send my clipboard') });
  }
  items.push(
    fit
      ? { cmd: 'scale-actual', label: t('vmx.scale_actual', 'Actual size') }
      : { cmd: 'scale-fit', label: t('vmx.scale_fit', 'Fit to window') }
  );
  return items;
}

/** The extras as plain buttons in the toolbar's "⋯" panel (vmui-b: no menu inside a menu). */
function extrasHtml(clipboard, fit) {
  return html`<div class="vmx-con-extras" role="group">
    ${extraItems(clipboard, fit).map(
      (it) => html`<button type="button" class="btn-console-act" data-cmd="${it.cmd}">${it.label}</button>`
    )}
  </div>`;
}

/** The power commands the console offers for a machine in this state (none without the right). */
export function powerItems(vm, manage = mayManageVms()) {
  if (!manage || !vm) return [];
  const state = String(vm.state || 'stopped');
  if (state === 'running')
    return [
      { cmd: 'stop', label: t('vmm.shutdown', 'Shut down') },
      { cmd: 'restart', label: t('vmm.restart', 'Restart') },
      { cmd: 'pause', label: t('vm.pause', 'Pause') },
      { cmd: 'force_off', label: t('vmm.force_stop', 'Turn off now'), danger: true },
    ];
  if (state === 'paused')
    return [
      { cmd: 'resume', label: t('vm.resume', 'Resume') },
      { cmd: 'force_off', label: t('vmm.force_stop', 'Turn off now'), danger: true },
    ];
  if (state === 'shutting_down')
    return vm.turn_off_offered ? [{ cmd: 'force_off', label: t('vmm.force_stop', 'Turn off now'), danger: true }] : [];
  return [{ cmd: 'start', label: t('vm.start', 'Start') }];
}

/** The Power menu beside Full screen: shut down, restart, pause or turn off without leaving the screen. */
export function mountPower(win, vmId) {
  win.querySelector('.vmx-con-power')?.remove();
  const vm = vmState.list.find((v) => v.id === vmId);
  // The manager stops polling when minimized. Ask the server once at the end of
  // the wait if the console is still open. Only the server can offer Turn off now.
  clearTimeout(win._vmGraceTimer);
  if (vm?.state === 'shutting_down' && !vm.turn_off_offered && mayManageVms()) {
    const delay = Math.max(5, 121 - (Number(vm.shutdown_waited_seconds) || 0));
    win._vmGraceTimer = setTimeout(() => {
      if (!win.isConnected || win.style.display === 'none' || win._userClosing || win._vmId !== vmId) return;
      if (vmState.list.find((v) => v.id === vmId) !== vm) return;
      vmState.refreshLight?.().catch(() => {}); // keep the power control hidden on a failed read
    }, delay * 1000);
  }
  const items = powerItems(vm);
  if (!items.length) return;
  win
    .querySelector('#btn-vnc-fullscreen')
    ?.insertAdjacentHTML(
      'beforebegin',
      String(
        html`<span class="vmx-con-power">${menuHtml({ id: 'vmx-con-power', label: t('vcon.power', 'Power'), items })}</span>`
      )
    );
  const wrap = /** @type {HTMLElement | null} */ (win.querySelector('.vmx-con-power .vmx-menu-wrap'));
  if (wrap) bindMenu(wrap, (cmd) => vmState.act?.(win._vmId || vmId, cmd));
}

function keybarHtml() {
  return html`<div class="vmx-keybar" role="toolbar" aria-label="${t('vmx.keys', 'Special keys')}" data-i18n-aria-label="vmx.keys">
    ${SPECIAL_KEYS.map((k) => html`<button type="button" class="btn-console-act vmx-key" data-key="${k.id}" translate="no">${k.cap}</button>`)}
    <button type="button" class="btn-console-act vmx-key" data-key="type">${t('vmx.type_title', 'Type this text')}</button>
  </div>`;
}

/** Sets fit-to-window (true) or actual size (false) on the screen being shown. */
export function setScale(win, fit) {
  const rfb = con._activeRfb;
  if (rfb) {
    rfb.scaleViewport = fit;
    rfb.clipViewport = false;
  }
  win.querySelector('#vm-vnc-container')?.classList.toggle('vmx-actual', !fit);
  win.dataset.vmxFit = fit ? '1' : '0';
}

/** The server cannot read a machine's clipboard on demand: it answers 409 with how to get the text
 *  instead (copy in the machine, paste from the console), which is said as a hint, not a failure. */
const CLIP_HOW = 'srv.vmx_clip_get_console';
const CLIP_HOW_EN =
  'The machine’s clipboard comes to the console when it changes: copy in the machine, then paste from the console.';

export async function clipGet(vmId) {
  let res;
  try {
    res = await api.get(`/api/vms/${encodeURIComponent(vmId)}/agent/clipboard`);
  } catch (err) {
    const body = /** @type {any} */ (err)?.body || {};
    if (body.text_key === CLIP_HOW || body.error === 'vm_clipboard_read') return showToast(refusalText(err), 'info');
    return showToast(
      t('vmx.clip_failed', 'The clipboard was not shared: {error}', { error: refusalText(err) }),
      'error'
    );
  }
  if (typeof res?.text !== 'string') return showToast(t(CLIP_HOW, CLIP_HOW_EN), 'info'); // nothing read: never an empty copy
  try {
    await navigator.clipboard.writeText(res.text);
    showToast(t('vmx.clip_got', 'The machine’s clipboard is now on yours.'), 'success');
  } catch (err) {
    showToast(t('vmx.clip_failed', 'The clipboard was not shared: {error}', { error: err.message }), 'error');
  }
}

async function clipSend(vmId) {
  let text;
  try {
    text = await navigator.clipboard.readText();
  } catch {
    return openTypeDialog(vmId, true); // the browser did not allow reading: paste it by hand
  }
  await sendClipboard(vmId, text);
}

async function sendClipboard(vmId, text) {
  try {
    await api.post(`/api/vms/${encodeURIComponent(vmId)}/agent/clipboard`, { text });
    showToast(t('vmx.clip_sent', 'Your clipboard is now on the machine. Paste it there.'), 'success');
  } catch (err) {
    // the server's reason in words (the channel is off, the text is too long...)
    showToast(t('vmx.clip_failed', 'The clipboard was not shared: {error}', { error: refusalText(err) }), 'error');
  }
}

/** "Type this text" (or, with `asClipboard`, paste text to send to the machine's clipboard). */
export function openTypeDialog(vmId, asClipboard = false) {
  const layout = machineLayout(vmState.list.find((v) => v.id === vmId)) || suggestedLayout();
  const { modal, close } = openVmDialog({
    id: 'modal-vm-type',
    title: asClipboard ? t('vmx.clip_send', 'Send my clipboard') : t('vmx.type_title', 'Type this text'),
    body: html`<label class="vmx-label" for="vmx-type-text">${
      asClipboard
        ? t('vmx.clip_paste', 'Paste the text here:')
        : t('vmx.type_label', 'The text is typed into the machine as if on its keyboard:')
    }</label>
      <textarea id="vmx-type-text" class="vmx-input vmx-textarea" rows="5" spellcheck="false"></textarea>
      ${
        asClipboard
          ? ''
          : html`<label class="vmx-label" for="vmx-type-layout">${t('vmx.type_layout', 'Keyboard layout set inside the machine')}</label>
            <select id="vmx-type-layout" class="tz-select vmx-select">
              ${LAYOUTS.map(([id, name]) => html`<option value="${id}" ${id === layout ? 'selected' : ''}>${name}</option>`)}
            </select>
            <p class="vmx-hint">${t('vmx.type_hint', 'Choose the layout the system inside uses, so @, Z and Y come out right.')}</p>
            <p class="vmx-hint vmx-type-progress" role="status" hidden></p>`
      }`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${asClipboard ? t('vmx.clip_send_go', 'Send') : t('vmx.type_go', 'Type it')}</button>`,
  });
  const url = `/api/vms/${encodeURIComponent(vmId)}/type`;
  const cancel = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="cancel"]'));
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  /** @type {ReturnType<typeof setInterval> | null} */
  let watch = null;
  // while it types, Cancel stops the typing: a long text takes about 20 ms a character
  cancel.addEventListener('click', () => (watch ? api.post(`${url}/stop`).catch(() => {}) : close()));
  go.addEventListener('click', async () => {
    const box = /** @type {HTMLTextAreaElement} */ (modal.querySelector('#vmx-type-text'));
    const text = box.value;
    if (!text) return;
    if (asClipboard) {
      close();
      return sendClipboard(vmId, text);
    }
    const lay = /** @type {HTMLSelectElement} */ (modal.querySelector('#vmx-type-layout')).value;
    const shown = /** @type {HTMLElement} */ (modal.querySelector('.vmx-type-progress'));
    go.disabled = box.disabled = true;
    cancel.textContent = t('vmx.type_stop', 'Stop typing');
    watch = setInterval(async () => {
      const p = modal.isConnected ? await api.get(url).catch(() => null) : null;
      if (watch && p?.typing) {
        shown.hidden = false;
        shown.textContent = t('vmx.type_progress', 'Typing: {sent} of {total} key presses', p);
      }
    }, 1000);
    try {
      const res = await api.post(url, { text, layout: lay });
      close();
      if (res?.stopped)
        showToast(
          t('vmx.type_stopped', 'Typing stopped after {sent} of {total} key presses.', {
            sent: res.keys_sent,
            total: res.total,
          }),
          'info'
        );
      else showToast(t('vmx.typed', 'Typed into the machine.'), 'success');
    } catch (err) {
      showToast(t('vmx.type_failed', 'The text was not typed: {error}', { error: err.message || err.detail }), 'error');
    } finally {
      if (watch) clearInterval(watch);
      watch = null;
      go.disabled = box.disabled = false;
      shown.hidden = true;
      cancel.textContent = t('common.cancel', 'Cancel');
    }
  });
  return modal;
}

/**
 * Adds the extras to the console window once, and shows the clipboard buttons when the machine's
 * guest tools run. Called each time the console opens for a machine.
 * @param {any} win the console window
 * @param {string} vmId
 */
export function mountConsoleExtras(win, vmId) {
  if (!win) return;
  const vm = vmState.list.find((v) => v.id === vmId);
  const clip = clipboardOn(vm);
  if (vm && win.dataset.vmxScaleFor !== vmId) {
    // a machine's screen opens as it was made to: fit to the window, or at actual size
    win.dataset.vmxScaleFor = vmId;
    setScale(win, vm.screen_scale !== 'actual');
  }
  const fit = win.dataset.vmxFit !== '0';
  win.querySelector('.vmx-con-extras')?.remove();
  const panel = win.querySelector('#vmcon-more-panel');
  if (panel) panel.insertAdjacentHTML('afterbegin', String(extrasHtml(clip, fit)));
  else win.querySelector('#btn-vnc-popout')?.insertAdjacentHTML('beforebegin', String(extrasHtml(clip, fit)));
  win.querySelector('.vmx-con-extras')?.addEventListener('click', (e) => {
    const cmd = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-cmd]'))?.dataset
      .cmd;
    const id = win._vmId || vmId;
    if (cmd === 'type') openTypeDialog(id);
    else if (cmd === 'clip-get') clipGet(id);
    else if (cmd === 'clip-send') clipSend(id);
    else if (cmd === 'scale-actual' || cmd === 'scale-fit') {
      setScale(win, cmd === 'scale-fit');
      mountConsoleExtras(win, id);
    }
  });
  mountPower(win, vmId);
  if (!win.dataset.vmxPowerWatch) {
    // the menu follows the machine's state while the screen is open
    win.dataset.vmxPowerWatch = '1';
    const follow = () => win.isConnected && mountPower(win, win._vmId || vmId);
    window.addEventListener('vm-updated', follow);
    window.addEventListener('vm-list-updated', follow);
  }
  if (!win.querySelector('.vmx-keybar')) {
    win.querySelector('.vm-console-toolbar')?.insertAdjacentHTML('afterend', String(keybarHtml()));
    win.querySelector('.vmx-keybar')?.addEventListener('click', (e) => {
      const key = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.vmx-key'));
      if (key?.dataset.key === 'type') openTypeDialog(win._vmId || vmId);
      else if (key?.dataset.key) sendSpecial(win, key.dataset.key);
    });
  }
}

/** Joins the console each time it opens (console.js sends "vm-console-open"). */
export function installConsoleExtras() {
  if (document.body.dataset.vmxConsole) return;
  document.body.dataset.vmxConsole = '1';
  document.addEventListener('vm-console-open', (e) => {
    const win = /** @type {any} */ (e.target);
    mountConsoleExtras(win, /** @type {CustomEvent} */ (e).detail?.vmId || win?._vmId || '');
  });
}
