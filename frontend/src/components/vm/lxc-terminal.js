/** A fresh, short-lived terminal for one running light machine. Never persist or replay its input. */
import { KibotoEventBus } from '../../event-bus.js';
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { askElevationPassword, needsPassword } from '../elevation-password.js';
import { createTerminalView } from '../terminal-view.js';
import { openVmDialog } from './dialog.js';

await loadTexts('lxc');

const ID = 'vm-light-terminal';
let opening = false;
const failed = () =>
  t('lxcm.term_error', 'Could not open the terminal. Check that the machine is running and try again.');

async function getPermit(base, name) {
  const request = (creds) => api.post(`${base}/permit`, creds);
  try {
    return await request({});
  } catch (err) {
    if (!needsPassword(err)) throw err;
    return askElevationPassword(err.body || err, request, {
      title: t('lxcm.term_title', 'Terminal · {name}', { name }),
      body: t('lxcm.term_auth', 'Enter your administrator password to open a root shell inside {name}.', { name }),
      allow: t('lxcm.terminal', 'Open terminal'),
    });
  }
}

export async function openLightTerminal(name) {
  if (opening || document.getElementById(ID)) return;
  opening = true;
  try {
    const base = `/api/terminal/light/${encodeURIComponent(name)}`;
    const permission = await getPermit(base, name);
    if (!permission?.permit) return;
    const { ticket } = await api.post('/api/auth/ticket');
    if (!ticket) throw new Error(failed());
    const params = new URLSearchParams({ ticket, permit: permission.permit });
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    await showTerminal(name, `${protocol}//${location.host}${base}/ws?${params}`);
  } catch {
    showToast(failed(), 'error');
  } finally {
    opening = false;
  }
}

async function showTerminal(name, url) {
  /** @type {WebSocket | null} */
  let socket = null;
  let closed = false;
  const { modal, close } = openVmDialog({
    id: ID,
    title: t('lxcm.term_title', 'Terminal · {name}', { name }),
    wide: true,
    body: html`<div class="vmlx-terminal"></div>
      <p class="vmlx-terminal-note" role="status">${t('lxcm.connecting', 'Connecting…')}</p>`,
    onClose() {
      closed = true;
      KibotoEventBus.off('auth:logout', close);
      KibotoEventBus.off('auth:session-locked', close);
      socket?.close();
      view.dispose();
    },
  });
  KibotoEventBus.on('auth:logout', close);
  KibotoEventBus.on('auth:session-locked', close);
  const status = /** @type {HTMLElement} */ (modal.querySelector('[role="status"]'));
  const resize = (cols, rows) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'resize', cols, rows }));
  };
  const view = createTerminalView(modal.querySelector('.vmlx-terminal'), {
    fontSize: 14,
    onData(data) {
      if (socket?.readyState === WebSocket.OPEN) socket.send(new TextEncoder().encode(data));
    },
    onResize: resize,
  });
  try {
    const ready = await view.ready;
    if (closed) return;
    if (!ready) throw new Error(failed());
    const ws = new WebSocket(url);
    socket = ws;
    ws.binaryType = 'arraybuffer';
    let live = false;
    ws.onopen = () => {
      if (closed) return;
      const { cols, rows } = view.size();
      resize(cols, rows);
      view.focus();
    };
    ws.onmessage = (event) => {
      if (closed) return;
      if (!live) {
        live = true;
        status.textContent = t('lxcm.term_hint', 'Closing this terminal leaves the machine running.');
      }
      view.write(event.data);
    };
    ws.onclose = (event) => {
      if (closed) return;
      status.textContent = live && event.code === 1000 ? t('lxcm.term_closed', 'Terminal closed.') : failed();
    };
  } catch (err) {
    close();
    throw err;
  }
}
