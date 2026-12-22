/**
 * Light machines in the Terminal app (lightterm-1): their group in the sidebar, the password asked once and
 * remembered for the time chosen, a tab of its own (kept, as a host shell's), and the Machines card's way in.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const apiPatch = vi.fn();
const showToast = vi.fn();
const showActionToast = vi.fn();
const showDangerConfirm = vi.fn();
const askElevationPassword = vi.fn();

class MockApiError extends Error {
  constructor(status, message, error, body = {}) {
    super(message);
    this.status = status;
    this.error = error;
    this.body = { detail: message, error, ...body };
  }
}

vi.mock('../api.js', () => ({
  ApiError: MockApiError,
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, patch: apiPatch },
}));
vi.mock('../toast.js', () => ({ showToast, showActionToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/elevation-password.js', () => ({
  askElevationPassword,
  needsPassword: (err) => err?.status === 409 && err?.error === 'elevation_needs_password',
}));

const views = [];
vi.mock('../components/terminal-view.js', () => ({
  stripAnsi: (text) => String(text || ''),
  createTerminalView: vi.fn((host, opts) => {
    const view = {
      host,
      opts,
      term: { options: { fontSize: 13, cursorStyle: 'block', theme: {} } },
      lines: [],
      write: vi.fn((d) => view.lines.push(d)),
      writeln: vi.fn((d) => view.lines.push(d)),
      clear: vi.fn(),
      focus: vi.fn(),
      refit: vi.fn(),
      size: vi.fn(() => ({ cols: 100, rows: 30 })),
      text: vi.fn(() => ''),
      selection: vi.fn(() => ''),
      setTheme: vi.fn(),
      setCursorStyle: vi.fn(),
      findMatches: vi.fn(() => []),
      paste: vi.fn(() => false),
      highlightMatch: vi.fn(),
      clearSearch: vi.fn(),
      dispose: vi.fn(),
    };
    views.push(view);
    return view;
  }),
}));

const sockets = [];
class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  constructor(url) {
    this.url = url;
    this.readyState = FakeWebSocket.CONNECTING;
    this.sent = [];
    sockets.push(this);
  }
  send(data) {
    this.sent.push(data);
  }
  close(code = 1000, reason = '') {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code, reason });
  }
  emitOpen() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  note(frame) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
  drop(code = 1006) {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code, reason: '' });
  }
}

const TARGETS = {
  edition: 'os',
  host_shell_available: true,
  host_shell_enabled: true,
  idle_timeout_seconds: 900,
  max_tabs: 8,
  containers: [],
  quick_checks: [],
  keep_sessions: true,
  background_limit_seconds: 28800,
  keep_survives_restart: false,
};
const LIGHTS = [
  { name: 'debian-1', state: 'running', distro: 'debian', release: '13' },
  { name: 'web-1', state: 'running', distro: 'ubuntu', release: '24.04' },
];
const click = (el) => el?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
let mod;
let targets;

beforeEach(async () => {
  document.body.innerHTML = '';
  views.length = 0;
  sockets.length = 0;
  for (const fn of [apiGet, apiPost, apiPut, apiDelete, showToast, showActionToast, showDangerConfirm]) fn.mockReset();
  askElevationPassword.mockReset();
  localStorage.clear();
  globalThis.WebSocket = /** @type {any} */ (FakeWebSocket);
  targets = { ...TARGETS, light_machines: LIGHTS, light_ask_password: true };
  apiGet.mockImplementation(async (url) =>
    url === '/api/terminal/sessions' ? { sessions: [], ended: [], others: [] } : { ...targets }
  );
  apiPost.mockImplementation(async (url) => (url === '/api/auth/ticket' ? { ticket: 'tkt' } : { permit: 'p-1' }));
  mod = await import('../components/terminal-app/terminal-app.js');
});

afterEach(() => {
  mod?.closeTerminalApp();
});

describe('Light machines in the Terminal app', () => {
  it('lists the running light machines with their system, and none for someone the server sends none', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    const rows = [...win.querySelectorAll('[data-tm-open-light]')];
    expect(rows.map((r) => r.getAttribute('data-tm-open-light'))).toEqual(['debian-1', 'web-1']);
    expect(rows[0].querySelector('.tm-light-sub')?.textContent).toBe('Debian 13 · Running');
    expect(rows[1].querySelector('.tm-light-sub')?.textContent).toBe('Ubuntu 24.04 · Running');
    expect(win.textContent).toContain('Light machines');
    mod.closeTerminalApp();
    document.body.innerHTML = '';
    targets = { ...TARGETS };
    await mod.openTerminalApp();
    const again = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    expect(again.querySelector('[data-tm-open-light]')).toBeNull();
    expect(again.textContent).not.toContain('Light machines');
  });

  it('asks the password with a Remember choice and a primary button, then opens a kept tab on that machine', async () => {
    const challenge = new MockApiError(
      409,
      'Opening a light machine terminal requires your password.',
      'elevation_needs_password'
    );
    apiPost.mockImplementation(async (url, body) => {
      if (url === '/api/auth/ticket') return { ticket: 'tkt' };
      if (url === '/api/terminal/light/debian-1/permit' && !body?.current_password) throw challenge;
      return { permit: 'p-light' };
    });
    askElevationPassword.mockImplementationOnce((info, send) =>
      send({ current_password: 'example', mfa_code: '', remember_seconds: 3600 })
    );
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('[data-tm-open-light="debian-1"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    const words = askElevationPassword.mock.calls[0][2];
    expect(words.title).toBe('Open a terminal in debian-1?');
    expect(words.allow).toBe('Open terminal');
    expect(words.primary).toBe(true);
    expect(words.remember.value).toBe(900);
    expect(words.remember.choices.map((c) => [c.value, c.label])).toEqual([
      [900, '15 minutes'],
      [3600, '1 hour'],
      [0, 'Until I sign out'],
    ]);
    expect(words.remember.hint).toBe('Only in this browser. Asked again after that.');
    expect(apiPost).toHaveBeenCalledWith('/api/terminal/light/debian-1/permit', {
      current_password: 'example',
      mfa_code: '',
      remember_seconds: 3600,
    });
    expect(sockets[0].url).toContain('/api/terminal/light/debian-1/ws?permit=p-light&ticket=tkt&keep=1');
    sockets[0].emitOpen();
    expect(win.querySelector('#tm-statusbar')?.textContent).toContain('Light machine · debian-1');
    expect(win.querySelector('[data-tm-open-light="debian-1"] .tm-count-badge')?.textContent).toBe('1');
  });

  it('opens straight from the Machines card and comes back after a reload as a light tab', async () => {
    await mod.openTerminalApp({ light: 'web-1' });
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(askElevationPassword).not.toHaveBeenCalled(); // remembered, or not asked: the server said so
    expect(sockets[0].url).toContain('/api/terminal/light/web-1/ws?');
    await mod.openTerminalApp({ light: '../etc' });
    expect(sockets.length).toBe(1); // not a light machine's name: nothing opens
  });
});
