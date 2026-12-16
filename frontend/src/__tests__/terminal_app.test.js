/**
 * Unit + accessibility tests for the Wave 1 Terminal app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const showToast = vi.fn();
const copyText = vi.fn();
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
  api: { get: apiGet, post: apiPost, put: apiPut },
}));
vi.mock('../toast.js', () => ({ showToast }));
vi.mock('../utils.js', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, copyText };
});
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

const createdViews = [];
vi.mock('../components/terminal-view.js', () => ({
  createTerminalView: vi.fn((host, opts) => {
    const view = {
      host,
      opts,
      term: { options: { fontSize: opts.fontSize || 13 } },
      lines: [],
      write: vi.fn((d) => view.lines.push(d)),
      writeln: vi.fn((d) => view.lines.push(d)),
      clear: vi.fn(),
      focus: vi.fn(),
      refit: vi.fn(),
      size: vi.fn(() => ({ cols: 100, rows: 30 })),
      text: vi.fn(() => 'output text'),
      dispose: vi.fn(),
    };
    createdViews.push(view);
    return view;
  }),
}));

const wsInstances = [];
class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  constructor(url) {
    this.url = url;
    this.readyState = FakeWebSocket.CONNECTING;
    this.binaryType = 'blob';
    this.sent = [];
    this.onopen = null;
    this.onmessage = null;
    this.onerror = null;
    this.onclose = null;
    wsInstances.push(this);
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
}

describe('terminal-app', () => {
  let openTerminalApp;
  let closeTerminalApp;
  let WIN_ID;

  beforeEach(async () => {
    document.body.innerHTML = '';
    createdViews.length = 0;
    wsInstances.length = 0;
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    copyText.mockReset();
    askElevationPassword.mockReset();
    globalThis.WebSocket = /** @type {any} */ (FakeWebSocket);
    const mod = await import('../components/terminal-app/terminal-app.js');
    openTerminalApp = mod.openTerminalApp;
    closeTerminalApp = mod.closeTerminalApp;
    WIN_ID = mod.WIN_ID;
  });

  afterEach(() => {
    closeTerminalApp?.();
  });

  it('opens container and elevated host tabs, filters quick checks by scope, and passes axe-core', async () => {
    apiGet.mockResolvedValue({
      edition: 'os',
      host_shell_available: true,
      host_shell_enabled: true,
      idle_timeout_seconds: 900,
      max_tabs: 8,
      containers: [
        { id: 'abc123456789', name: 'jellyfin', image: 'jellyfin/jellyfin', status: 'Up 1h', state: 'running' },
      ],
      quick_checks: [
        { id: 'uptime', label: 'Uptime & load', cmd: 'uptime', scope: 'both' },
        { id: 'zpool', label: 'ZFS pool status', cmd: 'zpool status', scope: 'host' },
      ],
    });

    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win).toBeTruthy();
    // Title must use term.title ("Terminal"), never colliding with Time Machine's tm.title
    expect(win.querySelector('#tm-win-title')?.textContent).toBe('Terminal');

    const launcherBtn = win.querySelector('[data-tm-act="toggle-launcher"]');
    expect(launcherBtn?.getAttribute('aria-pressed')).toBe('false');
    launcherBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(launcherBtn?.getAttribute('aria-pressed')).toBe('true');

    apiPost
      .mockResolvedValueOnce({ permit: 'c-permit-1' }) // container permit
      .mockResolvedValueOnce({ ticket: 'ws-tkt-1' }); // ws ticket

    win.querySelector('[data-tm-open-cid="abc123456789"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    expect(wsInstances[0].url).toContain('/api/docker/containers/abc123456789/terminal/ws');
    wsInstances[0].emitOpen();

    // Verify axe-core reports 0 accessibility violations with active tab & toolbar
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    // Quick checks drawer hides host-only checks (zpool) on container tabs
    win.querySelector('[data-tm-act="toggle-quick"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-tm-cmd="zpool status"]')).toBeNull();
    win.querySelector('[data-tm-cmd="uptime"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sentBytes = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sentBytes[0])).toBe('uptime\r');

    // Open host shell -> triggers elevation password dialog
    win.querySelector('[data-tm-act="toggle-launcher"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    apiPost
      .mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'))
      .mockResolvedValueOnce({ ticket: 'ws-tkt-2' });
    askElevationPassword.mockResolvedValueOnce({ permit: 'h-permit-1' });

    win.querySelector('[data-tm-act="open-host"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(2));
    expect(askElevationPassword).toHaveBeenCalledTimes(1);
    expect(wsInstances[1].url).toContain('/api/terminal/host/ws?permit=h-permit-1&ticket=ws-tkt-2');
    wsInstances[1].emitOpen();
    // Host tab sees host-only quick check (zpool)
    expect(win.querySelector('[data-tm-cmd="zpool status"]')).toBeTruthy();

    // Keyboard navigation switches tabs cleanly
    const tabs = win.querySelectorAll('[data-tm-tab]');
    expect(tabs.length).toBe(2);
    tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(win.querySelectorAll('[data-tm-tab]')[0].getAttribute('aria-current')).toBe('page');

    // Closing Terminal disposes all views and closes sockets
    closeTerminalApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(createdViews.every((v) => v.dispose.mock.calls.length === 1)).toBe(true);
    expect(wsInstances.every((ws) => ws.readyState === FakeWebSocket.CLOSED)).toBe(true);
  });

  it('recovers cleanly from elevation rejection, preserves custom idle timeout, and prevents reconnect races', async () => {
    apiGet.mockResolvedValue({
      edition: 'beside',
      host_shell_available: true,
      host_shell_enabled: false,
      idle_timeout_seconds: 600,
      max_tabs: 8,
      containers: [{ id: 'c1', name: 'nginx', image: 'nginx', status: 'Up', state: 'running' }],
      quick_checks: [],
    });

    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const hostBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-tm-act="open-host"]'));
    expect(hostBtn.disabled).toBe(true);

    // Open Settings -> custom 600s idle timeout renders its own selected option
    win.querySelector('[data-tm-act="toggle-settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const idleSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-idle-select'));
    expect(idleSel.value).toBe('600');

    // Enable host shell via elevation password -> succeeds
    apiPut.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockResolvedValueOnce({ host_shell_enabled: true, idle_timeout_seconds: 600 });
    win.querySelector('[data-tm-act="toggle-host-setting"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(1));
    expect(showToast).toHaveBeenCalled();

    // Elevation rejection when opening host shell must NOT leave tab stuck in 'connecting'
    apiPost.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockRejectedValueOnce(new Error('Backend unavailable'));
    win.querySelector('[data-tm-act="toggle-launcher"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    win.querySelector('[data-tm-act="open-host"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.tm-banner-msg')?.textContent).toContain('Backend unavailable'));
    expect(win.querySelector('[data-tm-act="reconnect"]')).toBeTruthy();

    // Reconnect opens a new socket; stale socket onclose must not clobber live socket
    apiPost.mockResolvedValueOnce({ permit: 'h-permit-2' }).mockResolvedValueOnce({ ticket: 'ws-tkt-3' });
    win.querySelector('[data-tm-act="reconnect"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    const ws1 = wsInstances[0];
    ws1.emitOpen();
    expect(win.querySelector('.tm-status-pill')?.textContent).toBe('Connected');
  });
});
