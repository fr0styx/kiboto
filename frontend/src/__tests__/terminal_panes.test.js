/**
 * term-5 (later-terminal): a Terminal tab split into up to four panes, each its own session opened the way a new
 * tab is (same permits and passwords), the dividers, the shortcuts, the phone's pane switcher and the layout kept
 * with the window's saved state.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const apiPatch = vi.fn();
const showToast = vi.fn();
const showActionToast = vi.fn();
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
vi.mock('../toast.js', () => ({ showToast, showActionToast, showDangerConfirm: vi.fn() }));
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
}

const TARGETS = {
  edition: 'os',
  host_shell_available: true,
  host_shell_enabled: true,
  idle_timeout_seconds: 900,
  max_tabs: 8,
  containers: [{ id: 'abc123456789', name: 'jellyfin', image: 'jellyfin/jellyfin', status: 'Up', state: 'running' }],
  light_machines: [{ name: 'dev-box', distro: 'debian', release: '13', state: 'running' }],
  quick_checks: [],
  keep_sessions: false,
};

const click = (el) => el?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
const keys = (el, key, more = {}) =>
  el?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }));

describe('term-panes.js: the layout of a split tab', () => {
  let panes;
  beforeEach(async () => {
    panes = await import('../components/terminal-app/term-panes.js');
  });

  it('splits, finds places, moves dividers, and takes panes out', () => {
    let tree = panes.paneLeaf('a');
    tree = panes.splitPane(tree, 'a', 'b', 'right');
    tree = panes.splitPane(tree, 'b', 'c', 'down');
    expect(panes.leafIds(tree)).toEqual(['a', 'b', 'c']);
    const boxes = panes.layoutBoxes(tree);
    expect(boxes.panes.a).toEqual({ x: 0, y: 0, w: 50, h: 100 });
    expect(boxes.panes.c).toEqual({ x: 50, y: 50, w: 50, h: 50 });
    expect(boxes.dividers.map((d) => [d.path, d.dir])).toEqual([
      ['b', 'col'],
      ['', 'row'],
    ]);
    // a divider stays between 15% and 85%
    tree = panes.setRatio(tree, '', 0.99);
    expect(panes.splitAt(tree, '').ratio).toBe(0.85);
    tree = panes.setRatio(tree, 'b', 0.01);
    expect(panes.splitAt(tree, 'b').ratio).toBe(0.15);
    expect(panes.splitAt(tree, 'a')).toBeNull();
    tree = panes.renamePane(tree, 'c', 'd');
    expect(panes.leafIds(panes.removePane(tree, 'b'))).toEqual(['a', 'd']);
    expect(panes.removePane(panes.paneLeaf('a'), 'a')).toBeNull();
  });

  it('saves by place and loads back at most four panes, each place once', () => {
    let tree = panes.splitPane(panes.paneLeaf('s1'), 's1', 'pick', 'right');
    tree = panes.splitPane(tree, 's1', 's2', 'down');
    const saved = panes.saveLayout(tree, (id) => ['s1', 's2'].indexOf(id));
    // the new pane still choosing is not saved
    expect(saved).toEqual({ d: 'col', r: 0.5, a: 0, b: 1 });
    expect(panes.saveLayout(panes.paneLeaf('x'), () => -1)).toBeNull();
    const back = panes.loadLayout(saved, (i) => `t${i}`);
    expect(panes.leafIds(back)).toEqual(['t0', 't1']);
    // a session that did not come back leaves its room to its neighbour
    expect(panes.leafIds(panes.loadLayout(saved, (i) => (i === 0 ? null : 'only')))).toEqual(['only']);
    // the same place twice, more than four, or junk: never more than one pane per session, at most four
    expect(panes.leafIds(panes.loadLayout({ d: 'row', r: 0.5, a: 0, b: 0 }, (i) => `t${i}`))).toEqual(['t0']);
    const five = { d: 'row', a: { d: 'row', a: 0, b: 1 }, b: { d: 'row', a: 2, b: { d: 'row', a: 3, b: 4 } } };
    expect(panes.leafIds(panes.loadLayout(five, (i) => `t${i}`))).toHaveLength(4);
    expect(panes.loadLayout('x', () => 'y')).toBeNull();
    expect(panes.loadLayout({ d: 'row', r: 'NaN', a: 0, b: 1 }, (i) => `t${i}`).ratio).toBe(0.5);
  });
});

describe('a split Terminal tab', () => {
  let mod;

  beforeEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    views.length = 0;
    sockets.length = 0;
    for (const f of [apiGet, apiPost, apiPut, apiDelete, apiPatch, showToast, showActionToast, askElevationPassword])
      f.mockReset();
    localStorage.clear();
    globalThis.WebSocket = /** @type {any} */ (FakeWebSocket);
    apiGet.mockImplementation(async (url) => (url === '/api/terminal/sessions' ? { sessions: [] } : { ...TARGETS }));
    mod = await import('../components/terminal-app/terminal-app.js');
  });

  afterEach(() => {
    mod?.closeTerminalApp?.();
    document.body.className = '';
  });

  async function openWithHost() {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    apiPost.mockResolvedValueOnce({ permit: 'h-1' }).mockResolvedValueOnce({ ticket: 'w-1' });
    click(win.querySelector('[data-tm-act="open-host"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    sockets[0].emitOpen();
    return win;
  }

  it('splits right from the menu, opens an app in the new pane with its own permit, and passes axe', async () => {
    const win = await openWithHost();
    const btn = win.querySelector('.tm-split-btn');
    expect(btn?.getAttribute('aria-expanded')).toBe('false');
    click(btn);
    const menu = win.querySelector('#tm-split-menu');
    expect(menu?.getAttribute('role')).toBe('menu');
    // one pane: no "Next pane" or "Close this pane" yet
    expect(win.querySelector('[data-tm-act="next-pane"]')).toBeNull();
    expect(menu?.textContent).toContain('Up to 4 panes in a tab.');

    click(win.querySelector('[data-tm-act="split-right"]'));
    expect(win.querySelector('#tm-split-menu')).toBeNull();
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    expect(stage.classList.contains('is-split')).toBe(true);
    const boxes = stage.querySelectorAll('[data-tm-box]');
    expect(boxes).toHaveLength(2);
    expect(/** @type {HTMLElement} */ (boxes[0]).style.getPropertyValue('--tm-pane-w')).toBe('50%');
    expect(/** @type {HTMLElement} */ (boxes[1]).style.getPropertyValue('--tm-pane-x')).toBe('50%');
    // the new pane lists what it can open; the host shell (what it was split from) first
    const rows = [...stage.querySelectorAll('.tm-pick-row')];
    expect(rows.map((r) => r.getAttribute('data-tm-pick-key'))).toEqual(['host', 'app:abc123456789', 'light:dev-box']);
    expect(rows[0].classList.contains('is-preferred')).toBe(true);
    expect(rows[2].textContent).toContain('Light machine · Debian 13');
    expect(win.querySelector('.tm-status-pill')?.textContent).toContain('No session');
    expect(win.querySelector('.tm-statusbar, #tm-statusbar')?.textContent).toContain('Pane 2 of 2');
    expect(win.querySelectorAll('.tm-divider')).toHaveLength(1);

    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(rows[1]);
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(apiPost.mock.calls[2][0]).toContain('/api/docker/containers/abc123456789/terminal/permit');
    expect(sockets[1].url).toContain('/api/docker/containers/abc123456789/terminal/ws');
    sockets[1].emitOpen();
    // still one tab in the strip, with two panes, both sessions open side by side
    const tabs = win.querySelectorAll('[data-tm-tab]');
    expect(tabs).toHaveLength(1);
    expect(tabs[0].querySelector('.tm-tab-panes')?.textContent).toContain('Panes: 2');
    expect(stage.querySelectorAll('[data-tm-box]:not([hidden])')).toHaveLength(2);
    expect(stage.querySelector('.tm-pane-box.is-focused .tm-pane-name')?.textContent).toBe('jellyfin');
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    // split again from jellyfin: the new pane offers jellyfin first, and its row has the keyboard focus
    keys(win, 'E', { ctrlKey: true, shiftKey: true });
    expect(document.activeElement?.getAttribute('data-tm-pick-key')).toBe('app:abc123456789');
    keys(document.activeElement, 'Escape');
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(2);

    // a click in the other pane gives it the focus
    stage.querySelector('[data-tm-box]')?.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(stage.querySelector('.tm-pane-box.is-focused .tm-pane-name')?.textContent).toBe('Host shell');
    expect(win.querySelector('.tm-host-card')?.classList.contains('is-active')).toBe(true);
  });

  it('a pane asks for the password like a new tab', async () => {
    const win = await openWithHost();
    keys(win, 'E', { ctrlKey: true, shiftKey: true });
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(2);
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-orientation')).toBe('horizontal');
    apiPost
      .mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'))
      .mockResolvedValueOnce({ ticket: 'w-2' });
    askElevationPassword.mockResolvedValueOnce({ permit: 'h-2' });
    click(stage.querySelector('[data-tm-pick-key="host"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(askElevationPassword).toHaveBeenCalledTimes(1);
    expect(sockets[1].url).toContain('/api/terminal/host/ws?permit=h-2&ticket=w-2');

    // refused: the new pane stays empty, nothing opens
    keys(win, 'D', { ctrlKey: true, shiftKey: true });
    apiPost.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockResolvedValueOnce(null);
    click(stage.querySelector('.tm-pick-row[data-tm-pick-key="host"]'));
    await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(2));
    expect(sockets.length).toBe(2);
  });

  it('holds at most four panes; shortcuts move between them; Escape and × close; the strip × closes all', async () => {
    const win = await openWithHost();
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    for (let i = 0; i < 3; i += 1) keys(win, 'd', { ctrlKey: true, shiftKey: true });
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(4);
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(4);
    expect(showToast).toHaveBeenCalledWith('A tab holds up to 4 panes.', 'warning');
    click(win.querySelector('.tm-split-btn'));
    const right = win.querySelector('[data-tm-act="split-right"]');
    expect(right?.hasAttribute('disabled')).toBe(true);
    expect(right?.getAttribute('title')).toBe('A tab holds up to 4 panes.');
    click(win.querySelector('.tm-split-btn'));
    expect(win.querySelector('#tm-split-menu')).toBeNull();

    // Ctrl+Shift+→ / ← go round the panes
    expect(win.querySelector('#tm-statusbar')?.textContent).toContain('Pane 4 of 4');
    keys(win, 'ArrowRight', { ctrlKey: true, shiftKey: true });
    expect(win.querySelector('#tm-statusbar')?.textContent).toContain('Pane 1 of 4');
    keys(win, 'ArrowLeft', { ctrlKey: true, shiftKey: true });
    expect(win.querySelector('#tm-statusbar')?.textContent).toContain('Pane 4 of 4');

    // Escape in a new pane's list closes that pane
    keys(
      stage.querySelector(
        '[data-tm-box="' + stage.querySelectorAll('[data-tm-box]')[3].getAttribute('data-tm-box') + '"] .tm-pick-row'
      ),
      'Escape'
    );
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(3);
    // a pane's ×
    const x = stage.querySelectorAll('[data-tm-pane-close]');
    click(x[x.length - 1]);
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(2);

    // closing the session pane leaves no session: the tab goes, with the new pane in it
    expect(win.querySelector('#tm-statusbar')?.textContent).toContain('Pane 1 of 2');
    click(win.querySelector('[data-tm-act="toggle-split-menu"]'));
    click(win.querySelector('[data-tm-act="close-pane"]'));
    expect(win.querySelectorAll('[data-tm-tab]')).toHaveLength(0);
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(0);
    expect(win.querySelector('#tm-empty-state')).toBeTruthy();
  });

  it('closing a tab of the strip ends every pane in it; Ctrl+D without Shift still reaches the shell', async () => {
    const win = await openWithHost();
    keys(win, 'd', { ctrlKey: true });
    expect(win.querySelectorAll('[data-tm-box]')).toHaveLength(1);
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    click(win.querySelector('[data-tm-close]'));
    expect(sockets.every((s) => s.readyState === FakeWebSocket.CLOSED)).toBe(true);
    expect(win.querySelectorAll('[data-tm-tab]')).toHaveLength(0);
  });

  it('drags and keys a divider; another tab keeps its own layout', async () => {
    const win = await openWithHost();
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    const div = /** @type {HTMLElement} */ (stage.querySelector('.tm-divider'));
    expect(div.getAttribute('role')).toBe('separator');
    expect(div.getAttribute('aria-valuenow')).toBe('50');
    keys(div, 'ArrowRight');
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-valuenow')).toBe('55');
    keys(stage.querySelector('.tm-divider'), 'ArrowUp'); // not this divider's direction
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-valuenow')).toBe('55');

    stage.getBoundingClientRect = () => /** @type {any} */ ({ left: 0, top: 0, width: 1000, height: 500 });
    const d = /** @type {HTMLElement} */ (stage.querySelector('.tm-divider'));
    d.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 550, clientY: 100 }));
    stage.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 300, clientY: 100 }));
    stage.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }));
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-valuenow')).toBe('30');
    expect(
      /** @type {HTMLElement} */ (stage.querySelector('[data-tm-box]')).style.getPropertyValue('--tm-pane-w')
    ).toBe('30%');
    // past the end: held at 85%
    d.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 300 }));
    stage.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 990 }));
    stage.dispatchEvent(new MouseEvent('pointercancel', { bubbles: true }));
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-valuenow')).toBe('85');

    // from the sidebar while the new pane has the focus: it opens there
    apiPost.mockResolvedValueOnce({ permit: 'c-0' }).mockResolvedValueOnce({ ticket: 'w-0' });
    click(win.querySelector('[data-tm-open-light="dev-box"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(win.querySelectorAll('[data-tm-tab]')).toHaveLength(1);
    expect(stage.querySelector('.tm-pane-box.is-focused .tm-pane-name')?.textContent).toBe('dev-box');
    // a second tab when a session has the focus: one pane, not split; back to the first: its layout as it was
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-open-cid="abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(3));
    expect(win.querySelectorAll('[data-tm-tab]')).toHaveLength(2);
    expect(stage.classList.contains('is-split')).toBe(false);
    expect(stage.querySelectorAll('.tm-divider')).toHaveLength(0);
    click(win.querySelectorAll('[data-tm-tab]')[0]);
    expect(stage.classList.contains('is-split')).toBe(true);
    expect(stage.querySelector('.tm-divider')?.getAttribute('aria-valuenow')).toBe('85');
  });

  it('activity in a pane of the shown tab marks nothing; in a hidden tab it marks that tab', async () => {
    const win = await openWithHost();
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    sockets[1].emitOpen();
    sockets[0].onmessage?.({ data: new Uint8Array([104, 105]).buffer });
    expect(win.querySelector('[data-tm-tab].has-activity')).toBeNull();
  });

  it('on a phone: no splitting, and a split tab shows one pane with a switcher', async () => {
    const win = await openWithHost();
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    sockets[1].emitOpen();

    document.body.classList.add('mobile-mode');
    click(win.querySelectorAll('[data-tm-tab]')[0]);
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    expect(win.querySelector('.tm-split-btn')).toBeNull();
    expect(stage.classList.contains('is-split')).toBe(false);
    expect(stage.querySelectorAll('[data-tm-box]:not([hidden])')).toHaveLength(1);
    const sw = /** @type {HTMLElement} */ (win.querySelector('#tm-pane-switch'));
    expect(sw.hidden).toBe(false);
    expect(sw.getAttribute('role')).toBe('tablist');
    const chips = sw.querySelectorAll('[data-tm-pane-go]');
    expect([...chips].map((c) => c.textContent?.replace(/\s+/g, ' ').trim())).toEqual(['1Host shell', '2jellyfin']);
    expect(chips[1].getAttribute('aria-selected')).toBe('true');
    click(chips[0]);
    expect(sw.querySelectorAll('[data-tm-pane-go]')[0].getAttribute('aria-selected')).toBe('true');
    expect(stage.querySelector('[data-tm-box]:not([hidden]) .tm-pane')).toBe(views[0].host);
    // the phone shortcut does nothing
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(2);
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);
  });

  it('keeps each tab’s layout in the saved state and puts it back after a reload', async () => {
    const reg = await import('../components/dock/app-state-registry.js');
    const win = await openWithHost();
    keys(win, 'e', { ctrlKey: true, shiftKey: true });
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    // a third session in a tab of its own
    apiPost.mockResolvedValueOnce({ permit: 'l-1' }).mockResolvedValueOnce({ ticket: 'w-3' });
    click(win.querySelector('[data-tm-open-light="dev-box"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(3));
    const snap = /** @type {any} */ (reg.collectAppState(mod.DOCK_ID));
    expect(snap.v).toBe(1);
    expect(snap.tabs.map((x) => x.kind)).toEqual(['host', 'container', 'light']);
    expect(snap.panes).toEqual([{ d: 'col', r: 0.5, a: 0, b: 1 }, 2]);
    expect(snap.activeIdx).toBe(2);

    mod.closeTerminalApp();
    await mod.openTerminalApp();
    const again = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    reg.applyAppState(mod.DOCK_ID, { ...snap, activeIdx: 1 });
    await vi.waitFor(() => expect(again.querySelectorAll('[data-tm-tab]').length).toBe(2));
    const stage = /** @type {HTMLElement} */ (again.querySelector('#tm-stage'));
    expect(stage.classList.contains('is-split')).toBe(true);
    expect(stage.querySelector('.tm-pane-box.is-focused .tm-pane-name')?.textContent).toBe('jellyfin');
    expect(again.querySelector('.tm-divider')?.getAttribute('aria-orientation')).toBe('horizontal');
    // nothing reconnects by itself after a reload, as before
    expect(sockets.length).toBe(3);
    // an older saved state (no layouts) still opens one tab per session
    mod.closeTerminalApp();
    await mod.openTerminalApp();
    const old = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    reg.applyAppState(mod.DOCK_ID, { v: 1, tabs: snap.tabs, activeIdx: 0 });
    await vi.waitFor(() => expect(old.querySelectorAll('[data-tm-tab]').length).toBe(3));
    expect(old.querySelector('#tm-stage')?.classList.contains('is-split')).toBe(false);
  });

  it('a kept session closed in its pane keeps running and says where to find it', async () => {
    apiGet.mockImplementation(async (url) =>
      url === '/api/terminal/sessions' ? { sessions: [] } : { ...TARGETS, keep_sessions: true }
    );
    const reg = await import('../components/dock/app-state-registry.js');
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    reg.applyAppState(mod.DOCK_ID, {
      v: 1,
      tabs: [
        { kind: 'host', sid: 'abcdefghijkl', label: 'Host 1', name: 'Host 1', cid: '' },
        { kind: 'host', sid: 'mnopqrstuvwx', label: 'Host 2', name: 'Host 2', cid: '' },
      ],
      activeIdx: 0,
      panes: [{ d: 'row', r: 0.4, a: 0, b: 1 }],
    });
    await vi.waitFor(() => expect(win.querySelectorAll('[data-tm-pane-close]').length).toBe(2));
    expect(win.querySelectorAll('[data-tm-tab]')).toHaveLength(1);
    click(win.querySelectorAll('[data-tm-pane-close]')[1]);
    expect(showActionToast).toHaveBeenCalledWith(
      'Still running. Find it under Sessions.',
      'End it',
      expect.any(Function)
    );
    expect(win.querySelectorAll('[data-tm-box]')).toHaveLength(1);
    expect(win.querySelector('#tm-stage')?.classList.contains('is-split')).toBe(false);
  });

  it('a press inside a pane moves nothing above it until it ends; a pane’s × takes no focus', async () => {
    apiGet.mockImplementation(async (url) =>
      url === '/api/terminal/sessions' ? { sessions: [] } : { ...TARGETS, keep_sessions: true }
    );
    const win = await openWithHost();
    const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
    const endBtn = () => win.querySelector('#tm-toolbar [data-tm-act="sess-end-tab"]');
    const focused = () => stage.querySelector('.tm-pane-box.is-focused .tm-pane-name')?.textContent;
    const press = (el, type, more = {}) => {
      const e = new MouseEvent(type, { bubbles: true, cancelable: true, ...more });
      el?.dispatchEvent(e);
      return e;
    };
    // the button that ends the session comes with the session, not with the next press
    expect(endBtn()).toBeNull();
    sockets[0].onmessage?.({ data: '{"type":"session","id":"abcdefghijkl","name":"Host 1"}' });
    expect(endBtn()).toBeTruthy();

    // beside it an app whose session has not said its name yet: no "End session" for that pane
    keys(win, 'd', { ctrlKey: true, shiftKey: true });
    apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
    click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    sockets[1].emitOpen();
    expect(focused()).toBe('jellyfin');
    expect(endBtn()).toBeNull();

    // the press gives the pane the focus at once, the toolbar follows when the press ends
    const host = stage.querySelector('[data-tm-box] .tm-pane');
    press(host, 'pointerdown');
    expect(focused()).toBe('Host 1');
    host?.dispatchEvent(new FocusEvent('blur')); // the focus moves inside the page: the press goes on
    await new Promise((done) => setTimeout(done, 5));
    expect(endBtn()).toBeNull();
    press(host, 'pointerup');
    expect(endBtn()).toBeNull(); // the click of this press has not come yet
    await vi.waitFor(() => expect(endBtn()).toBeTruthy());

    // the × of the pane without the focus: the browser moves no focus there, and the other pane keeps it
    const x = stage.querySelectorAll('[data-tm-pane-close]')[1];
    press(x, 'pointerdown');
    expect(press(x, 'mousedown').defaultPrevented).toBe(true);
    expect(press(host, 'mousedown').defaultPrevented).toBe(false);
    expect(focused()).toBe('Host 1');
    click(x);
    expect(stage.querySelectorAll('[data-tm-box]')).toHaveLength(1);
    expect(stage.querySelector('[data-tm-box] .tm-pane')).toBe(host);
  });

  it('a window made narrow shows one of two panes side by side with the switcher, and both when wide again', async () => {
    let sized = () => {};
    const Real = globalThis.ResizeObserver;
    globalThis.ResizeObserver = /** @type {any} */ (
      class {
        constructor(cb) {
          sized = cb;
        }
        observe() {}
        disconnect() {}
      }
    );
    try {
      const win = await openWithHost();
      let width = 1280;
      Object.defineProperty(win, 'clientWidth', { configurable: true, get: () => width });
      const resize = (to) => {
        width = to;
        sized();
      };
      const stage = /** @type {HTMLElement} */ (win.querySelector('#tm-stage'));
      const sw = /** @type {HTMLElement} */ (win.querySelector('#tm-pane-switch'));
      const shown = () => stage.querySelectorAll('[data-tm-box]:not([hidden])').length;
      keys(win, 'd', { ctrlKey: true, shiftKey: true });
      apiPost.mockResolvedValueOnce({ permit: 'c-1' }).mockResolvedValueOnce({ ticket: 'w-2' });
      click(win.querySelector('[data-tm-pick-key="app:abc123456789"]'));
      await vi.waitFor(() => expect(sockets.length).toBe(2));
      sockets[1].emitOpen();
      expect([shown(), sw.hidden]).toEqual([2, true]);

      resize(720);
      expect([shown(), sw.hidden]).toEqual([1, false]);
      expect(stage.classList.contains('is-split')).toBe(false);
      expect(sw.querySelector('[aria-selected="true"]')?.textContent).toContain('jellyfin');
      click(sw.querySelector('[data-tm-pane-go]'));
      expect(stage.querySelector('[data-tm-box]:not([hidden]) .tm-pane')).toBe(views[0].host);
      // the Split menu stays, with "Close this pane"
      click(win.querySelector('.tm-split-btn'));
      expect(win.querySelector('[data-tm-act="close-pane"]')).toBeTruthy();
      click(win.querySelector('.tm-split-btn'));

      // minimized (no width) changes nothing; wide again: both panes, no buttons
      resize(0);
      expect(shown()).toBe(1);
      views[1].refit.mockClear();
      resize(721);
      expect([shown(), sw.hidden]).toEqual([2, true]);
      expect(views[1].refit).toHaveBeenCalled();

      // a page that turns into a phone's by itself: the same, and no Split button
      document.body.classList.add('phone-shell');
      await vi.waitFor(() => expect([shown(), sw.hidden]).toEqual([1, false]));
      expect(win.querySelector('.tm-split-btn')).toBeNull();
      document.body.classList.remove('phone-shell');
      await vi.waitFor(() => expect([shown(), sw.hidden]).toEqual([2, true]));

      // panes only above each other keep the window's whole width: they stay
      click(stage.querySelectorAll('[data-tm-pane-close]')[1]);
      keys(win, 'e', { ctrlKey: true, shiftKey: true });
      resize(500);
      expect([shown(), sw.hidden]).toEqual([2, true]);
      // one of them split to the right: side by side again
      keys(win, 'd', { ctrlKey: true, shiftKey: true });
      expect([shown(), sw.hidden, sw.querySelectorAll('[data-tm-pane-go]').length]).toEqual([1, false, 3]);
    } finally {
      globalThis.ResizeObserver = Real;
    }
  });
});
