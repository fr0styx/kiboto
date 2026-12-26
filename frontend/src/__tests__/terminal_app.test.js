/**
 * Unit + accessibility tests for the revamped built-in Terminal app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const showToast = vi.fn();
const showActionToast = vi.fn();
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
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
}));
vi.mock('../toast.js', () => ({ showToast, showActionToast, showDangerConfirm: vi.fn() }));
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
  stripAnsi: (text) =>
    String(text || '')
      .replace(/\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '')
      .replace(/\r\n/g, '\n')
      .replace(/\r/g, ''),
  createTerminalView: vi.fn((host, opts) => {
    const view = {
      host,
      opts,
      term: {
        options: { fontSize: opts.fontSize || 13, cursorStyle: opts.cursorStyle || 'block', theme: opts.theme || {} },
      },
      lines: [],
      _selection: '',
      _matches: [],
      write: vi.fn((d) => view.lines.push(d)),
      writeln: vi.fn((d) => view.lines.push(d)),
      clear: vi.fn(),
      focus: vi.fn(),
      refit: vi.fn(),
      size: vi.fn(() => ({ cols: 100, rows: 30 })),
      text: vi.fn(() => 'output text'),
      selection: vi.fn(() => view._selection),
      setTheme: vi.fn((th) => {
        view.term.options.theme = th;
      }),
      setCursorStyle: vi.fn((cs) => {
        view.term.options.cursorStyle = cs;
      }),
      findMatches: vi.fn((q, { caseSensitive = false } = {}) => {
        if (!q) return [];
        const hay = String(view.text());
        const needle = caseSensitive ? q : q.toLowerCase();
        const out = [];
        hay.split('\n').forEach((line, li) => {
          const h = caseSensitive ? line : line.toLowerCase();
          let pos = 0;
          while (pos <= h.length - needle.length) {
            const idx = h.indexOf(needle, pos);
            if (idx === -1) break;
            out.push({ line: li, col: idx, length: needle.length });
            pos = idx + Math.max(1, needle.length);
          }
        });
        view._matches = out;
        return out;
      }),
      paste: vi.fn(() => false),
      highlightMatch: vi.fn(),
      clearSearch: vi.fn(),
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
    document.body.className = '';
    createdViews.length = 0;
    wsInstances.length = 0;
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    localStorage.clear();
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
    document.body.className = '';
  });

  it('renders 2-column canvas, opens container and elevated host tabs, groups quick checks, and passes axe-core', async () => {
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
        { id: 'network', label: 'Network addresses', cmd: 'ip -br a', scope: 'host' },
      ],
    });

    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win).toBeTruthy();
    // Title must use term.title ("Terminal"), never colliding with Time Machine's tm.title
    expect(win.querySelector('#tm-win-title')?.textContent).toBe('Terminal');
    // Left sidebar shows host status "Ready" and calm audit note
    expect(win.querySelector('.tm-host-status-text')?.textContent).toBe('Ready');
    expect(win.querySelector('.tm-side-foot')?.textContent).toContain('Sessions are recorded in History.');

    // Toggle New session launcher options in sidebar
    const launcherBtn = win.querySelector('[data-tm-act="toggle-launcher"]');
    expect(launcherBtn?.getAttribute('aria-pressed')).toBe('false');
    launcherBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-tm-act="toggle-launcher"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(win.querySelector('#tm-shell-select')).toBeTruthy();

    apiPost
      .mockResolvedValueOnce({ permit: 'c-permit-1' }) // container permit
      .mockResolvedValueOnce({ ticket: 'ws-tkt-1' }); // ws ticket

    win.querySelector('[data-tm-open-cid="abc123456789"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    expect(wsInstances[0].url).toContain('/api/docker/containers/abc123456789/terminal/ws');
    wsInstances[0].emitOpen();

    // Active container pill & status bar dimensions
    expect(win.querySelector('[data-tm-open-cid="abc123456789"]')?.classList.contains('is-active')).toBe(true);
    expect(win.querySelector('.tm-status-dims')?.textContent).toBe('100 × 30');
    expect(win.querySelector('.tm-status-audit')?.textContent).toContain('Recorded in History');
    expect(win.querySelector('[data-tm-tab]')?.getAttribute('aria-selected')).toBe('true');

    // Verify axe-core reports 0 accessibility violations with active tab & toolbar
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    // Quick checks drawer hides host-only checks (zpool, network, docker) on container tabs
    win.querySelector('[data-tm-act="toggle-quick"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-tm-cmd="zpool status"]')).toBeNull();
    expect(win.querySelector('[data-qc-group="system"] .tm-quick-desc')?.textContent).toBeTruthy();
    win.querySelector('[data-tm-cmd="uptime"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sentBytes = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sentBytes[0])).toBe('uptime\r');

    // Open host shell -> triggers elevation password dialog
    apiPost
      .mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'))
      .mockResolvedValueOnce({ ticket: 'ws-tkt-2' });
    askElevationPassword.mockResolvedValueOnce({ permit: 'h-permit-1' });

    win.querySelector('[data-tm-act="open-host"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(2));
    expect(askElevationPassword).toHaveBeenCalledTimes(1);
    expect(wsInstances[1].url).toContain('/api/terminal/host/ws?permit=h-permit-1&ticket=ws-tkt-2');
    wsInstances[1].emitOpen();

    // Host tab sees grouped System, Storage (zpool), Network, and Docker quick checks
    expect(win.querySelector('.tm-host-card')?.classList.contains('is-active')).toBe(true);
    expect(win.querySelector('[data-qc-group="storage"] [data-tm-cmd="zpool status"]')).toBeTruthy();
    expect(win.querySelector('[data-qc-group="network"] [data-tm-cmd="ip -br a"]')).toBeTruthy();
    expect(win.querySelector('[data-qc-group="docker"] [data-tm-cmd^="docker ps"]')).toBeTruthy();

    // axe-core with Quick checks drawer open -> 0 violations
    const a11yDrawer = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yDrawer.violations).toEqual([]);

    // Keyboard navigation switches tabs cleanly and Delete closes focused tab
    const tabs = win.querySelectorAll('[data-tm-tab]');
    expect(tabs.length).toBe(2);
    tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(win.querySelectorAll('[data-tm-tab]')[0].getAttribute('aria-selected')).toBe('true');
    expect(win.querySelectorAll('[data-tm-tab]')[0].getAttribute('aria-current')).toBe('page');
    win
      .querySelectorAll('[data-tm-tab]')[0]
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }));
    expect(win.querySelectorAll('[data-tm-tab]').length).toBe(1);

    // Closing Terminal disposes all views and closes sockets
    closeTerminalApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(createdViews.every((v) => v.dispose.mock.calls.length === 1)).toBe(true);
    expect(wsInstances.every((ws) => ws.readyState === FakeWebSocket.CLOSED)).toBe(true);
  });

  it('shows calm Companion gate, recovers from elevation rejection, preserves custom idle timeout, and updates live dimensions', async () => {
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
    expect(win.querySelector('.tm-host-status-text')?.textContent).toBe('Turned off in settings');
    expect(win.querySelector('.tm-empty-title')?.textContent).toBe('Host shell is turned off');

    // Empty gate state passes axe-core
    const a11yGate = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yGate.violations).toEqual([]);

    // Open Settings -> custom 600s idle timeout renders its own selected option
    win.querySelector('[data-tm-act="toggle-settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const idleSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-idle-select'));
    expect(idleSel.value).toBe('600');
    // settings are rows of a name and its switch or list (TerminalSettings board), not "Host shell: Turned off" buttons
    const hostSwitch = win.querySelector('[data-tm-act="toggle-host-setting"]');
    expect(hostSwitch?.getAttribute('role')).toBe('switch');
    expect(hostSwitch?.getAttribute('aria-checked')).toBe('false');
    expect(win.querySelectorAll('.tm-set-grid .tm-switch[role="switch"]').length).toBeGreaterThanOrEqual(4);
    expect(win.querySelector('label[for="tm-idle-select"] > span')?.textContent).toBe('Auto-close idle host sessions');
    expect(win.querySelector('.tm-settings-card')?.textContent).not.toMatch(/: (On|Off)\b/);
    const a11ySettings = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11ySettings.violations).toEqual([]);

    // Enable host shell via elevation password -> succeeds
    apiPut.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockResolvedValueOnce({ host_shell_enabled: true, idle_timeout_seconds: 600 });
    win.querySelector('[data-tm-act="toggle-host-setting"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(1));
    expect(showToast).toHaveBeenCalled();

    // Elevation rejection when opening host shell must NOT leave tab stuck in 'connecting'
    apiPost.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockRejectedValueOnce(new Error('Backend unavailable'));
    win.querySelector('[data-tm-act="open-host"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.tm-banner-msg')?.textContent).toContain('Backend unavailable'));
    expect(win.querySelector('.tm-host-status-text')?.textContent).toBe('Password needed');
    const unlockBtn = win.querySelector('[data-tm-act="reconnect"]');
    expect(unlockBtn?.textContent).toBe('Unlock host shell');

    // Reconnect opens a new socket; live resize updates status bar dimensions
    apiPost.mockResolvedValueOnce({ permit: 'h-permit-2' }).mockResolvedValueOnce({ ticket: 'ws-tkt-3' });
    unlockBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    const ws1 = wsInstances[0];
    ws1.emitOpen();
    expect(win.querySelector('.tm-status-pill')?.textContent?.trim()).toBe('Connected');
    createdViews[0].opts.onResize(120, 40);
    expect(win.querySelector('.tm-status-dims')?.textContent).toBe('120 × 40');
  });

  it('supports phone target picker view with Back navigation and 0 axe-core violations', async () => {
    document.body.classList.add('phone-shell');
    apiGet.mockResolvedValue({
      edition: 'os',
      host_shell_available: true,
      host_shell_enabled: true,
      idle_timeout_seconds: 900,
      max_tabs: 8,
      containers: [{ id: 'c2', name: 'redis', image: 'redis:7', status: 'Up 2h', state: 'running' }],
      quick_checks: [{ id: 'uptime', label: 'Uptime & load', cmd: 'uptime', scope: 'both' }],
    });

    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win.dataset.phoneView).toBe('main');

    // Navigate to target picker on phone
    win.querySelector('[data-tm-act="show-targets"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.dataset.phoneView).toBe('targets');

    // Selecting a container opens session and returns to main view
    apiPost.mockResolvedValueOnce({ permit: 'c-permit-2' }).mockResolvedValueOnce({ ticket: 'ws-tkt-4' });
    win.querySelector('[data-tm-open-cid="c2"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    expect(win.dataset.phoneView).toBe('main');
    wsInstances[0].emitOpen();

    // Navigating back to targets shows "Back to session" button
    win.querySelector('[data-tm-act="show-targets"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.dataset.phoneView).toBe('targets');
    const backBtn = win.querySelector('[data-tm-act="show-main"]');
    expect(backBtn).toBeTruthy();
    backBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.dataset.phoneView).toBe('main');

    const a11yPhone = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yPhone.violations).toEqual([]);
  });

  it('supports Ctrl+Shift+F scrollback search bar with case toggle, cycling, and Esc focus restore', async () => {
    apiGet.mockResolvedValue({
      edition: 'os',
      host_shell_available: true,
      host_shell_enabled: true,
      idle_timeout_seconds: 900,
      max_tabs: 8,
      containers: [{ id: 'c1', name: 'web', image: 'nginx', status: 'Up', state: 'running' }],
      quick_checks: [],
    });
    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const findBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-tm-act="toggle-search"]'));
    expect(findBtn.disabled).toBe(true);
    expect(findBtn.getAttribute('title')).toBeTruthy();

    apiPost.mockResolvedValueOnce({ permit: 'p1' }).mockResolvedValueOnce({ ticket: 't1' });
    win.querySelector('[data-tm-open-cid="c1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    wsInstances[0].emitOpen();
    createdViews[0].text.mockReturnValue('Error one\nerror two\nAll good');

    // Ctrl+Shift+F opens inline search bar
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, bubbles: true }));
    const bar = /** @type {HTMLElement} */ (win.querySelector('#tm-search-bar'));
    expect(bar.hidden).toBe(false);

    const input = /** @type {HTMLInputElement} */ (win.querySelector('#tm-search-input'));
    input.value = 'Error';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('#tm-search-count')?.textContent).toBe('1 / 2'));
    expect(createdViews[0].highlightMatch).toHaveBeenLastCalledWith({ line: 0, col: 0, length: 5 });

    // Enter advances to match 2; Shift+Enter goes back to match 1
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(win.querySelector('#tm-search-count')?.textContent).toBe('2 / 2');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true }));
    expect(win.querySelector('#tm-search-count')?.textContent).toBe('1 / 2');

    // Toggle case sensitivity -> only 1 match
    win.querySelector('#tm-search-case')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#tm-search-case')?.getAttribute('aria-pressed')).toBe('true');
    expect(win.querySelector('#tm-search-count')?.textContent).toBe('1 / 1');

    // Esc closes search bar, clears search, and restores terminal focus
    createdViews[0].focus.mockClear();
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(bar.hidden).toBe(true);
    expect(createdViews[0].clearSearch).toHaveBeenCalled();
    expect(createdViews[0].focus).toHaveBeenCalled();
  });

  it('supports saved command snippets (Insert vs Run, CRUD, scope filter) and multi-line paste guard', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url === '/api/terminal/snippets') {
        return {
          snippets: [
            { id: 's1', title: 'Check disk', cmd: 'df -h', scope: 'both' },
            { id: 's2', title: 'Multi deploy', cmd: 'echo one\necho two', scope: 'host' },
          ],
          max_snippets: 50,
        };
      }
      return {
        edition: 'os',
        host_shell_available: true,
        host_shell_enabled: true,
        idle_timeout_seconds: 900,
        max_tabs: 8,
        containers: [{ id: 'c1', name: 'app', image: 'alpine', status: 'Up', state: 'running' }],
        quick_checks: [],
      };
    });

    await openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    apiPost.mockResolvedValueOnce({ permit: 'p1' }).mockResolvedValueOnce({ ticket: 't1' });
    win.querySelector('[data-tm-open-cid="c1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(wsInstances.length).toBe(1));
    wsInstances[0].emitOpen();

    // Open drawer and switch to My snippets
    win.querySelector('[data-tm-act="toggle-quick"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    win.querySelector('[data-tm-drawer-tab="snippets"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-tm-snippet-id="s1"]')).toBeTruthy());

    // Insert sends raw cmd WITHOUT \r
    win.querySelector('[data-tm-snippet-insert="s1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sent1 = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sent1.at(-1))).toBe('df -h');

    // Single-line Run sends cmd + \r
    win.querySelector('[data-tm-snippet-run="s1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sent2 = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sent2.at(-1))).toBe('df -h\r');

    // Multi-line Run triggers inline Paste Guard (alertdialog)
    win.querySelector('[data-tm-snippet-run="s2"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const guard = win.querySelector('#tm-paste-guard');
    expect(guard?.getAttribute('role')).toBe('alertdialog');
    expect(guard?.textContent).toContain('2 lines');
    // Paste as single line sends space-joined WITHOUT \r
    win.querySelector('[data-tm-act="paste-single"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#tm-paste-guard')).toBeNull();
    const sent3 = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sent3.at(-1))).toBe('echo one echo two');

    // Stage capture paste intercepts multi-line clipboard paste; Paste as-is sends lines; Esc cancels
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    const pasteEv = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(pasteEv, 'clipboardData', { value: { getData: () => 'lineA\nlineB' } });
    stage.dispatchEvent(pasteEv);
    expect(pasteEv.defaultPrevented).toBe(true);
    expect(win.querySelector('#tm-paste-guard')).toBeTruthy();
    win.querySelector('[data-tm-act="paste-as-is"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sent4 = wsInstances[0].sent.filter((x) => x instanceof Uint8Array);
    expect(new TextDecoder().decode(sent4.at(-1))).toBe('lineA\rlineB');

    // Create, edit, scope-filter, and delete snippet
    apiPost.mockResolvedValueOnce({ id: 's3', title: 'List files', cmd: 'ls -la', scope: 'container' });
    win.querySelector('[data-tm-act="snippet-new"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    /** @type {HTMLInputElement} */ (win.querySelector('#tm-snip-title')).value = 'List files';
    /** @type {HTMLTextAreaElement} */ (win.querySelector('#tm-snip-cmd')).value = 'ls -la';
    /** @type {HTMLSelectElement} */ (win.querySelector('#tm-snip-scope')).value = 'container';
    win.querySelector('#tm-snippet-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-tm-snippet-id="s3"]')).toBeTruthy());

    // Scope filter hides non-matching items
    const filterSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-snippet-scope-filter'));
    filterSel.value = 'container';
    filterSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('[data-tm-snippet-id="s1"]')).toBeNull();
    expect(win.querySelector('[data-tm-snippet-id="s3"]')).toBeTruthy();

    // Edit & Delete
    apiPut.mockResolvedValueOnce({ id: 's3', title: 'List all', cmd: 'ls -lah', scope: 'container' });
    win.querySelector('[data-tm-snippet-edit="s3"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    /** @type {HTMLInputElement} */ (win.querySelector('#tm-snip-title')).value = 'List all';
    /** @type {HTMLTextAreaElement} */ (win.querySelector('#tm-snip-cmd')).value = 'ls -lah';
    win.querySelector('#tm-snippet-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-tm-snippet-id="s3"]')?.textContent).toContain('List all'));

    apiDelete.mockResolvedValueOnce({ deleted: true, id: 's3' });
    win.querySelector('[data-tm-snippet-del="s3"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-tm-snippet-id="s3"]')).toBeNull());

    const a11ySnip = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11ySnip.violations).toEqual([]);
  });

  it('supports .log transcript export, smart selection copy, copy-on-select, container shell/user, prefs, touch keys, tab activity/bell, and inline rename', async () => {
    vi.useFakeTimers();
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const createUrlMock = vi.fn(() => 'blob:mock-log');
    const revokeUrlMock = vi.fn();
    URL.createObjectURL = createUrlMock;
    URL.revokeObjectURL = revokeUrlMock;

    try {
      apiGet.mockResolvedValue({
        edition: 'os',
        host_shell_available: true,
        host_shell_enabled: true,
        idle_timeout_seconds: 900,
        max_tabs: 8,
        containers: [
          { id: 'c1', name: 'redis', image: 'redis:7', status: 'Up', state: 'running' },
          { id: 'c2', name: 'nginx', image: 'nginx', status: 'Up', state: 'running' },
        ],
        quick_checks: [],
      });

      await openTerminalApp();
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

      // Launcher has all 4 allowlisted shells + optional user input
      win.querySelector('[data-tm-act="toggle-launcher"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      const shellSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-shell-select'));
      expect(Array.from(shellSel.options).map((o) => o.value)).toEqual([
        '/bin/sh',
        '/bin/bash',
        '/bin/ash',
        '/bin/zsh',
      ]);
      shellSel.value = '/bin/zsh';
      shellSel.dispatchEvent(new Event('change', { bubbles: true }));
      const userInp = /** @type {HTMLInputElement} */ (win.querySelector('#tm-user-input'));
      userInp.value = '1000:1000';
      userInp.dispatchEvent(new Event('input', { bubbles: true }));

      apiPost.mockResolvedValueOnce({ permit: 'p1' }).mockResolvedValueOnce({ ticket: 't1' });
      win.querySelector('[data-tm-open-cid="c1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(wsInstances.length).toBe(1));
      expect(wsInstances[0].url).toContain('shell=%2Fbin%2Fzsh');
      expect(wsInstances[0].url).toContain('user=1000%3A1000');
      wsInstances[0].emitOpen();
      expect(win.querySelector('.tm-status-target')?.textContent).toContain('1000:1000');

      // Export log creates Blob URL and defers revokeObjectURL for Safari safety
      createdViews[0].text.mockReturnValue('\x1b[32mok\x1b[0m line');
      win.querySelector('[data-tm-act="export-log"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(createUrlMock).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1000);
      expect(revokeUrlMock).toHaveBeenCalledWith('blob:mock-log');

      // Smart Copy prefers non-empty selection over full buffer
      createdViews[0]._selection = 'selected chunk';
      win.querySelector('[data-tm-act="copy"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(copyText).toHaveBeenLastCalledWith('selected chunk'));
      expect(showToast).toHaveBeenLastCalledWith('Selection copied', 'success');

      createdViews[0]._selection = '';
      win.querySelector('[data-tm-act="copy"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(copyText).toHaveBeenLastCalledWith('\x1b[32mok\x1b[0m line'));
      expect(showToast).toHaveBeenLastCalledWith('Terminal output copied', 'success');

      // Settings: enable copyOnSelect, switch cursorStyle, themeMode (match-app), touchBar (on)
      win.querySelector('[data-tm-act="toggle-settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      win
        .querySelector('[data-tm-act="toggle-copy-select"]')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      const cursorSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-cursor-select'));
      cursorSel.value = 'bar';
      cursorSel.dispatchEvent(new Event('change', { bubbles: true }));
      const themeSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-theme-select'));
      themeSel.value = 'match-app';
      themeSel.dispatchEvent(new Event('change', { bubbles: true }));
      const touchSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-touchbar-select'));
      touchSel.value = 'on';
      touchSel.dispatchEvent(new Event('change', { bubbles: true }));

      expect(createdViews[0].setCursorStyle).toHaveBeenCalledWith('bar');
      expect(createdViews[0].setTheme).toHaveBeenCalled();
      expect(win.dataset.touchBar).toBe('on');
      const savedPrefs = JSON.parse(localStorage.getItem('kb_terminal_prefs_v1') || '{}');
      expect(savedPrefs.cursorStyle).toBe('bar');
      expect(savedPrefs.themeMode).toBe('match-app');
      expect(savedPrefs.copyOnSelect).toBe(true);
      expect(savedPrefs.touchBar).toBe('on');

      // Debounced copy-on-select fires after delay
      createdViews[0]._selection = 'auto copied';
      createdViews[0].opts.onSelectionChange('auto copied');
      vi.advanceTimersByTime(200);
      await vi.waitFor(() => expect(copyText).toHaveBeenLastCalledWith('auto copied'));

      // Touch key bar sends Esc and sticky Ctrl transforms next letter 'c' into \x03
      win.querySelector('[data-tm-key="esc"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(new TextDecoder().decode(wsInstances[0].sent.filter((x) => x instanceof Uint8Array).at(-1))).toBe('\x1b');
      win
        .querySelector('[data-tm-act="toggle-sticky-ctrl"]')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(win.querySelector('[data-tm-act="toggle-sticky-ctrl"]')?.getAttribute('aria-pressed')).toBe('true');
      createdViews[0].opts.onData('c');
      expect(new TextDecoder().decode(wsInstances[0].sent.filter((x) => x instanceof Uint8Array).at(-1))).toBe('\x03');
      expect(win.querySelector('[data-tm-act="toggle-sticky-ctrl"]')?.getAttribute('aria-pressed')).toBe('false');

      // Background tab activity & bell indicators clear on switch
      apiPost.mockResolvedValueOnce({ permit: 'p2' }).mockResolvedValueOnce({ ticket: 't2' });
      win.querySelector('[data-tm-open-cid="c2"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(wsInstances.length).toBe(2));
      wsInstances[1].emitOpen();

      // Send output with BEL to inactive tab 0
      wsInstances[0].onmessage?.({ data: new TextEncoder().encode('ping\x07').buffer });
      const bgTab = win.querySelectorAll('[data-tm-tab]')[0];
      expect(bgTab.classList.contains('has-bell')).toBe(true);
      expect(bgTab.querySelector('.tm-tab-bell')).toBeTruthy();

      // Switch back to tab 0 -> clears bell & activity
      bgTab.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(win.querySelectorAll('[data-tm-tab]')[0].classList.contains('has-bell')).toBe(false);

      // Double-click tab to rename inline; Enter commits
      win.querySelectorAll('[data-tm-tab]')[0].dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      const renameInput = /** @type {HTMLInputElement} */ (win.querySelector('#tm-tab-rename-input'));
      expect(renameInput).toBeTruthy();
      renameInput.value = 'Primary Redis';
      renameInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      expect(win.querySelectorAll('[data-tm-tab]')[0].querySelector('.tm-tab-name')?.textContent).toBe('Primary Redis');
      expect(win.querySelector('.tm-status-target')?.textContent).toContain('Primary Redis');
    } finally {
      vi.useRealTimers();
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('fixes review regressions: OSC bell filtering, multi-line Insert guard, bracketed paste, search Esc/tab-switch, copyOnSelect cancel, rename preservation, and Light match-app palette', async () => {
    vi.useFakeTimers();
    try {
      document.body.classList.add('theme-light');
      document.documentElement.style.setProperty('--role-n0', '#ffffff');
      document.documentElement.style.setProperty('--kb-text-strong', '#121920');
      document.documentElement.style.setProperty('--kb-text-soft', '#3e4850');
      document.documentElement.style.setProperty('--kb-text-muted', '#57616a');
      document.documentElement.style.setProperty('--kb-text-crit', '#c81e1e');
      document.documentElement.style.setProperty('--kb-text-ok', '#0f766e');
      document.documentElement.style.setProperty('--kb-text-warn', '#b45309');
      document.documentElement.style.setProperty('--kb-text-accent', '#05547e');
      document.documentElement.style.setProperty('--kb-text-ai', '#6d28d9');
      document.documentElement.style.setProperty('--role-primary-selected', '#ddf1ff');
      document.documentElement.style.setProperty('--role-primary-strong', '#05547e');

      apiGet.mockImplementation(async (url) => {
        if (url === '/api/terminal/snippets') {
          return {
            snippets: [{ id: 'sm', title: 'Two lines', cmd: 'echo A\necho B', scope: 'both' }],
            max_snippets: 50,
          };
        }
        return {
          edition: 'os',
          host_shell_available: true,
          host_shell_enabled: true,
          idle_timeout_seconds: 900,
          max_tabs: 8,
          containers: [
            { id: 'c1', name: 'one', image: 'alpine', status: 'Up', state: 'running' },
            { id: 'c2', name: 'two', image: 'alpine', status: 'Up', state: 'running' },
          ],
          quick_checks: [],
        };
      });

      await openTerminalApp();
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

      apiPost.mockResolvedValueOnce({ permit: 'p1' }).mockResolvedValueOnce({ ticket: 't1' });
      win.querySelector('[data-tm-open-cid="c1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(wsInstances.length).toBe(1));
      wsInstances[0].emitOpen();
      createdViews[0].text.mockReturnValue('alpha line');

      // Switch to Light Mode match-app theme -> full ANSI palette populated (no white-on-white)
      win.querySelector('[data-tm-act="toggle-settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      const themeSel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-theme-select'));
      themeSel.value = 'match-app';
      themeSel.dispatchEvent(new Event('change', { bubbles: true }));
      const appliedTheme = createdViews[0].setTheme.mock.calls.at(-1)[0];
      expect(appliedTheme.background).toBe('#ffffff');
      expect(appliedTheme.foreground).toBe('#121920');
      expect(appliedTheme.white).toBe('#3e4850');
      expect(appliedTheme.brightWhite).toBe('#121920');
      expect(appliedTheme.selectionBackground).toBe('#ddf1ff');

      // copyOnSelect cancels pending debounce if selection is cleared before timer fires
      win
        .querySelector('[data-tm-act="toggle-copy-select"]')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      createdViews[0]._selection = 'transient';
      createdViews[0].opts.onSelectionChange('transient');
      createdViews[0]._selection = '';
      createdViews[0].opts.onSelectionChange('');
      vi.advanceTimersByTime(250);
      expect(copyText).not.toHaveBeenCalled();

      // Multi-line Snippet Insert triggers Paste Guard and uses view.paste() on Paste as-is
      createdViews[0].paste.mockReturnValue(true);
      win.querySelector('[data-tm-act="toggle-quick"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      win.querySelector('[data-tm-drawer-tab="snippets"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('[data-tm-snippet-insert="sm"]')).toBeTruthy());
      win.querySelector('[data-tm-snippet-insert="sm"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(win.querySelector('#tm-paste-guard')).toBeTruthy();
      win.querySelector('[data-tm-act="paste-as-is"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(createdViews[0].paste).toHaveBeenCalledWith('echo A\necho B');

      // Esc from #tm-search-case (inside #tm-search-bar) closes search bar
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, bubbles: true }));
      expect(/** @type {HTMLElement} */ (win.querySelector('#tm-search-bar')).hidden).toBe(false);
      win
        .querySelector('#tm-search-case')
        ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(/** @type {HTMLElement} */ (win.querySelector('#tm-search-bar')).hidden).toBe(true);

      // Open tab 2; OSC title sequence on tab 0 does NOT set has-bell (only has-activity)
      apiPost.mockResolvedValueOnce({ permit: 'p2' }).mockResolvedValueOnce({ ticket: 't2' });
      win.querySelector('[data-tm-open-cid="c2"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(wsInstances.length).toBe(2));
      wsInstances[1].emitOpen();
      wsInstances[0].onmessage?.({ data: new TextEncoder().encode('\x1b]0;user@host:~\x07$ ').buffer });
      expect(win.querySelectorAll('[data-tm-tab]')[0].classList.contains('has-activity')).toBe(true);
      expect(win.querySelectorAll('[data-tm-tab]')[0].classList.contains('has-bell')).toBe(false);

      // Background output while inline renaming active tab preserves the live input value
      win.querySelectorAll('[data-tm-tab]')[1].dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      const rInput = /** @type {HTMLInputElement} */ (win.querySelector('#tm-tab-rename-input'));
      rInput.value = 'Draft Name';
      wsInstances[0].onmessage?.({ data: new TextEncoder().encode('real bell\x07').buffer });
      expect(/** @type {HTMLInputElement} */ (win.querySelector('#tm-tab-rename-input')).value).toBe('Draft Name');
      expect(win.querySelectorAll('[data-tm-tab]')[0].classList.contains('has-bell')).toBe(true);
      rInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));

      // Switching tabs clears previous search highlight and resets sticky Ctrl
      win
        .querySelector('[data-tm-act="toggle-sticky-ctrl"]')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(win.querySelector('[data-tm-act="toggle-sticky-ctrl"]')?.getAttribute('aria-pressed')).toBe('true');
      createdViews[1].clearSearch.mockClear();
      win.querySelectorAll('[data-tm-tab]')[0].dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(createdViews[1].clearSearch).toHaveBeenCalled();
      expect(win.querySelector('[data-tm-act="toggle-sticky-ctrl"]')?.getAttribute('aria-pressed')).toBe('false');
    } finally {
      vi.useRealTimers();
      for (const prop of [
        '--role-n0',
        '--kb-text-strong',
        '--kb-text-soft',
        '--kb-text-muted',
        '--kb-text-crit',
        '--kb-text-ok',
        '--kb-text-warn',
        '--kb-text-accent',
        '--kb-text-ai',
        '--role-primary-selected',
        '--role-primary-strong',
      ]) {
        document.documentElement.style.removeProperty(prop);
      }
    }
  });

  it('tears down on dock onClose and auth:logout, supports Ctrl+K jump palette, sidebar filter, cwd, touch keys, and focus frame', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    apiGet.mockResolvedValue({
      edition: 'os',
      host_shell_available: true,
      host_shell_enabled: true,
      idle_timeout_seconds: 900,
      max_tabs: 8,
      containers: [
        { id: 'c-nginx', name: 'nginx-proxy', image: 'nginx:alpine', status: 'Up', state: 'running' },
        { id: 'c-pg', name: 'postgres-db', image: 'postgres:16', status: 'Up', state: 'running' },
      ],
      quick_checks: [],
    });
    apiPost.mockResolvedValueOnce({ permit: 'p-cwd' }).mockResolvedValueOnce({ ticket: 't-cwd' });

    const prevDock = window.DockManager;
    window.DockManager = {
      windows: {},
      register: vi.fn((id, el) => {
        window.DockManager.windows[id] = { el };
      }),
      restore: vi.fn(),
      unregister: vi.fn((id) => {
        delete window.DockManager.windows[id];
      }),
      minimize: vi.fn(),
    };
    try {
      await openTerminalApp({ cwd: '/shares/configs' });
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
      await vi.waitFor(() => expect(wsInstances.length).toBe(1));
      expect(wsInstances[0].url).toContain('cwd=%2Fshares%2Fconfigs');
      wsInstances[0].emitOpen();

      // Touch keys include Ctrl+R, Enter, Paste and prevent blur on pointerdown
      expect(win.querySelector('[data-tm-key="ctrl-r"]')).toBeTruthy();
      expect(win.querySelector('[data-tm-key="enter"]')).toBeTruthy();
      expect(win.querySelector('[data-tm-act="touch-paste"]')).toBeTruthy();
      const pd = new Event('pointerdown', { bubbles: true, cancelable: true });
      win.querySelector('[data-tm-key="enter"]')?.dispatchEvent(pd);
      expect(pd.defaultPrevented).toBe(true);

      // Sidebar filter narrows containers without replacing #tm-side-filter or breaking focus
      const filterInp = /** @type {HTMLInputElement} */ (win.querySelector('#tm-side-filter'));
      expect(filterInp).toBeTruthy();
      filterInp.focus();
      filterInp.value = 'postgres';
      filterInp.dispatchEvent(new Event('input', { bubbles: true }));
      expect(win.querySelector('#tm-side-filter')).toBe(filterInp);
      expect(document.activeElement).toBe(filterInp);
      expect(win.querySelectorAll('[data-tm-open-cid]').length).toBe(1);
      expect(win.querySelector('[data-tm-open-cid="c-pg"]')).toBeTruthy();

      // Ctrl+K opens Fuzzy Jump Palette and Enter launches selected container
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));
      const palInp = /** @type {HTMLInputElement | null} */ (win.querySelector('#tm-palette-input'));
      expect(palInp).toBeTruthy();
      palInp.value = 'ngxp';
      palInp.dispatchEvent(new Event('input', { bubbles: true }));
      expect(win.querySelectorAll('[data-tm-palette-idx]').length).toBeGreaterThan(0);
      apiPost.mockResolvedValueOnce({ permit: 'p-ng' }).mockResolvedValueOnce({ ticket: 't-ng' });
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(wsInstances.length).toBe(2));
      expect(wsInstances[1].url).toContain('/api/docker/containers/c-nginx/terminal/ws');
      expect(win.querySelector('#tm-palette-input')).toBeNull();

      // Switching tabs sends {"type":"focus"} to the newly focused open socket
      wsInstances[1].emitOpen();
      win.querySelectorAll('[data-tm-tab]')[0]?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(wsInstances[0].sent.some((m) => m === JSON.stringify({ type: 'focus' }))).toBe(true);

      // DockManager.windows.terminal.onClose is registered and closes Terminal cleanly
      expect(typeof window.DockManager.windows.terminal.onClose).toBe('function');
      window.DockManager.windows.terminal.onClose();
      expect(document.getElementById(WIN_ID)).toBeNull();

      // auth:logout tears down open Terminal window immediately
      apiPost.mockResolvedValueOnce({ permit: 'p-l2' }).mockResolvedValueOnce({ ticket: 't-l2' });
      await openTerminalApp({ host: true });
      expect(document.getElementById(WIN_ID)).not.toBeNull();
      KibotoEventBus.emit('auth:logout');
      expect(document.getElementById(WIN_ID)).toBeNull();
    } finally {
      window.DockManager = prevDock;
    }
  });
});
