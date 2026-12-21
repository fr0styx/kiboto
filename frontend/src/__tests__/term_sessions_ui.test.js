/**
 * Terminal sessions that keep running after their tab closes: the Sessions list, its settings and the words for
 * the server's notes (term-sessions.js), and how the Terminal window opens, closes and reopens kept sessions.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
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
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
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
const ROW = {
  id: 'abcdefghijkl',
  name: 'Host 1',
  kind: 'host',
  app: '',
  container_id: '',
  viewers: 0,
  busy: '',
  background_left_s: 25200,
};
const click = (el) => el?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

describe('term-sessions.js words and pieces', () => {
  let sess;
  beforeEach(async () => {
    apiGet.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showActionToast.mockReset();
    showDangerConfirm.mockReset();
    sess = await import('../components/terminal-app/term-sessions.js');
  });

  it('words why a session ended, how long, and the notes a terminal shows', () => {
    for (const reason of [
      'exited',
      'ended_by_owner',
      'ended_by_admin',
      'background_limit',
      'life_limit',
      'keeping_off',
      'host_shell_off',
      'owner_removed',
      'signed_out_everywhere',
      'app_stopped',
      'kiboto_restarted',
      'machine_restarted',
    ])
      expect(sess.reasonText(reason)).not.toBe(sess.reasonText('something new'));
    expect(sess.reasonText('machine_restarted')).toBe('The NAS restarted.');
    expect(sess.reasonText(undefined)).toBe('The session ended.');
    expect(sess.durationText(26400)).toBe('7 h 20 min');
    expect(sess.durationText(7200)).toBe('2 h');
    expect(sess.durationText(5)).toBe('1 min');
    expect(sess.durationText('x')).toBe('1 min');
    expect([3600, 28800, 86400, 259200, 7].map((s) => sess.bgLabel(s))).toEqual([
      '1 hour',
      '8 hours',
      '24 hours',
      '3 days',
      '8 hours',
    ]);
    expect(sess.frameLine({ type: 'idle', minutes: 15 })).toBe(
      'Closed after 15 minutes without typing. The session is still running.'
    );
    expect(sess.frameLine({ type: 'idle' })).toContain('after 1 minutes');
    expect(sess.frameLine({ type: 'ending', in_s: 600 })).toBe(
      'This session reaches its 7-day limit and ends in 10 min.'
    );
    expect(sess.frameLine({ type: 'ended', reason: 'app_stopped' })).toBe('The app stopped.');
    expect(sess.frameLine({ type: 'live' })).toBe('');
    expect(sess.frameLine(null)).toBe('');
  });

  it('tells notes from output', () => {
    expect(sess.parseFrame('{"type":"live"}')).toEqual({ type: 'live' });
    expect(sess.parseFrame('{"type":1}')).toBeNull();
    expect(sess.parseFrame('{broken')).toBeNull();
    expect(sess.parseFrame('plain output')).toBeNull();
    expect(sess.parseFrame(new ArrayBuffer(2))).toBeNull();
    expect(sess.parseFrame('null')).toBeNull();
  });

  it('draws the settings rows, the button and the list in each state', () => {
    document.body.innerHTML = sess.keepSettingsHtml(false, 0);
    expect(document.querySelector('[data-tm-act="toggle-keep"]')?.getAttribute('aria-pressed')).toBe('false');
    expect(document.querySelector('#tm-bg-select')).toBeNull();
    document.body.innerHTML = sess.keepSettingsHtml(true, 86400);
    expect(/** @type {HTMLSelectElement} */ (document.querySelector('#tm-bg-select')).value).toBe('86400');
    document.body.innerHTML = sess.keepSettingsHtml(true, 5);
    expect(/** @type {HTMLSelectElement} */ (document.querySelector('#tm-bg-select')).value).toBe('28800');

    document.body.innerHTML = sess.sessionsButtonHtml(0, false);
    expect(document.querySelector('.tm-count-badge')).toBeNull();
    document.body.innerHTML = sess.sessionsButtonHtml(2, true);
    expect(document.querySelector('.tm-count-badge')?.textContent).toBe('2');
    expect(document.querySelector('.sr-only')?.textContent).toBe('In the background: 2');

    expect(String(sess.sessionsPanelHtml({ error: 'Nope' }))).toContain('Nope');
    expect(String(sess.sessionsPanelHtml({ loading: true, sessions: [] }))).toContain('Loading sessions');
    expect(String(sess.sessionsPanelHtml({}))).toContain('No sessions are running.');
    document.body.innerHTML = sess.sessionsPanelHtml({
      sessions: [
        ROW,
        { ...ROW, id: 'b', name: 'photos', kind: 'container', app: 'photos', viewers: 2 },
        { ...ROW, id: 'c', busy: 'rsync', background_left_s: null },
        { ...ROW, id: 'd', background_left_s: null },
        { ...ROW, id: 'e', kind: 'container', app: '', name: 'x<y>' },
      ],
    });
    const metas = [...document.querySelectorAll('.tsess-meta')].map((el) => el.textContent);
    expect(metas).toEqual([
      'This NAS · In the background, ends in 7 h',
      'photos · Open on screens: 2',
      'This NAS · Busy: rsync',
      'This NAS · In the background',
      'x<y> · In the background, ends in 7 h',
    ]);
    expect(document.querySelectorAll('[data-tm-act="sess-open"]').length).toBe(5);
  });

  it('loads, ends and offers to end sessions', async () => {
    apiGet.mockResolvedValueOnce({ sessions: [ROW] });
    expect(await sess.fetchSessions()).toEqual({ sessions: [ROW] });
    apiGet.mockRejectedValueOnce(new Error('boom'));
    await expect(sess.fetchSessions()).rejects.toThrow('boom');
    apiGet.mockRejectedValueOnce({});
    await expect(sess.fetchSessions()).rejects.toThrow('Could not load the sessions.');
    apiDelete.mockResolvedValueOnce({ ended: true });
    expect(await sess.endSession('a/b')).toBe(true);
    expect(apiDelete).toHaveBeenCalledWith('/api/terminal/sessions/a%2Fb');
    expect(showToast).toHaveBeenLastCalledWith('Session ended', 'success');
    apiDelete.mockRejectedValueOnce(new Error('gone'));
    expect(await sess.endSession('x')).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith('gone', 'error');
    apiDelete.mockRejectedValueOnce(null);
    expect(await sess.endSession('x')).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith('Could not end the session.', 'error');
    const onEnd = vi.fn();
    sess.stillRunningToast(onEnd);
    expect(showActionToast).toHaveBeenCalledWith('Still running. Find it under Sessions.', 'End it', onEnd);
    const onConfirm = vi.fn();
    sess.confirmKeepingOff(3, onConfirm);
    expect(showDangerConfirm.mock.calls[0][0]).toBe('Stop keeping sessions?');
    expect(showDangerConfirm.mock.calls[0][1]).toBe('Running sessions end now: 3');
    expect(showDangerConfirm.mock.calls[0][2]).toBe(onConfirm);
    expect(sess.keepElevationTexts().allow).toBe('Turn on');
  });
});

describe('Terminal window with kept sessions', () => {
  let mod;

  beforeEach(async () => {
    document.body.innerHTML = '';
    views.length = 0;
    sockets.length = 0;
    for (const fn of [apiGet, apiPost, apiPut, apiDelete, showToast, showActionToast, showDangerConfirm])
      fn.mockReset();
    askElevationPassword.mockReset();
    localStorage.clear();
    globalThis.WebSocket = /** @type {any} */ (FakeWebSocket);
    apiGet.mockImplementation(async (url) =>
      url === '/api/terminal/sessions' ? { sessions: [ROW], ended: [], others: [] } : { ...TARGETS }
    );
    apiPost.mockImplementation(async (url) => (url === '/api/auth/ticket' ? { ticket: 'tkt' } : { permit: 'p-1' }));
    mod = await import('../components/terminal-app/terminal-app.js');
  });

  afterEach(() => {
    vi.useRealTimers();
    mod?.closeTerminalApp();
  });

  it('opens a new host shell as a kept session, takes its notes, and closing the tab keeps it running', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    expect(win.querySelector('[data-tm-act="toggle-sessions"] .tm-count-badge')?.textContent).toBe('1');
    click(win.querySelector('[data-tm-act="open-host"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(sockets[0].url).toContain('/api/terminal/host/ws?permit=p-1&ticket=tkt&keep=1');
    const ws = sockets[0];
    ws.emitOpen();
    ws.note({ type: 'session', id: 'newsession01', name: 'Host 2', kind: 'host' });
    ws.note({ type: 'replay', bytes: 0 });
    ws.note({ type: 'live' });
    ws.note({ type: 'resume', token: 'tok-1' });
    ws.note({ type: 'viewers', n: 1 });
    ws.note({ type: 'size', cols: 80, rows: 24 });
    ws.note({ type: 'ending', in_s: 600, reason: 'life_limit' });
    ws.onmessage({ data: 'plain text output' });
    const view = views[0];
    expect(view.clear).toHaveBeenCalledTimes(1);
    expect(view.write).toHaveBeenCalledWith('plain text output');
    expect(view.lines.some((l) => String(l).includes('7-day limit'))).toBe(true);
    expect(win.querySelector('.tm-tab-name')?.textContent).toBe('Host 2');

    click(win.querySelector('[data-tm-close]'));
    expect(showActionToast).toHaveBeenCalledTimes(1);
    expect(showActionToast.mock.calls[0][0]).toBe('Still running. Find it under Sessions.');
    apiDelete.mockResolvedValueOnce({ ended: true, id: 'newsession01' });
    await showActionToast.mock.calls[0][2]();
    expect(apiDelete).toHaveBeenCalledWith('/api/terminal/sessions/newsession01');
  });

  it('lists sessions, opens one in a tab that attaches to it, and ends one', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('[data-tm-act="toggle-sessions"]'));
    await vi.waitFor(() => expect(win.querySelector('.tsess-row')).toBeTruthy());
    expect(win.querySelector('.tsess-name')?.textContent).toBe('Host 1');
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    click(win.querySelector('[data-tm-act="sess-open"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(sockets[0].url).toContain('/api/terminal/sessions/abcdefghijkl/ws?permit=p-1&ticket=tkt');
    expect(sockets[0].url).not.toContain('keep=1');
    expect(win.querySelector('.tsess-row')).toBeNull(); // the list closed for the session
    sockets[0].emitOpen();
    sockets[0].note({ type: 'session', id: 'abcdefghijkl', name: 'Host 1', kind: 'host' });

    // opening it again from the list shows its tab, no second socket
    click(win.querySelector('[data-tm-act="toggle-sessions"]'));
    await vi.waitFor(() => expect(win.querySelector('.tsess-row')).toBeTruthy());
    click(win.querySelector('[data-tm-act="sess-open"]'));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalled());
    expect(sockets.length).toBe(1);

    apiDelete.mockResolvedValueOnce({ ended: true, id: 'abcdefghijkl' });
    click(win.querySelector('[data-tm-act="sess-end"]'));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/terminal/sessions/abcdefghijkl'));
    sockets[0].note({ type: 'ended', reason: 'ended_by_owner' });
    sockets[0].close(1000, 'Session ended');
    // its tab closes without "still running": it ended
    showActionToast.mockReset();
    click(win.querySelector('[data-tm-close]'));
    expect(showActionToast).not.toHaveBeenCalled();
  });

  it('a dropped connection reopens by itself with the resume token; a refused resume asks the password', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('[data-tm-act="open-host"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    sockets[0].emitOpen();
    sockets[0].note({ type: 'session', id: 'newsession01', name: 'Host 2', kind: 'host' });
    sockets[0].note({ type: 'resume', token: 'tok-1' });
    vi.useFakeTimers();
    sockets[0].drop(1006);
    expect(win.querySelector('.tm-status-pill')?.textContent).toContain('Reconnecting');
    await vi.advanceTimersByTimeAsync(1100);
    vi.useRealTimers();
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(sockets[1].url).toContain('/api/terminal/sessions/newsession01/ws?resume=tok-1&ticket=tkt');
    expect(apiPost.mock.calls.filter(([u]) => u === '/api/terminal/host/permit').length).toBe(1);
    // refused before the session answered: the same tab asks for the password once
    sockets[1].drop(1008);
    await vi.waitFor(() => expect(sockets.length).toBe(3));
    expect(sockets[2].url).toContain('/api/terminal/sessions/newsession01/ws?permit=p-1');
    // a screen closed for no typing does not reopen by itself
    sockets[2].emitOpen();
    sockets[2].note({ type: 'session', id: 'newsession01', name: 'Host 2', kind: 'host' });
    sockets[2].note({ type: 'resume', token: 'tok-2' });
    sockets[2].note({ type: 'idle', minutes: 15 });
    vi.useFakeTimers();
    sockets[2].drop(4000);
    await vi.runAllTimersAsync(); // no reconnect is waiting
    vi.useRealTimers();
    expect(sockets.length).toBe(3);
    expect(win.querySelector('[data-tm-act="reconnect"]')).toBeTruthy();
    // after an end, Reconnect starts a new session
    click(win.querySelector('[data-tm-act="reconnect"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(4));
    expect(sockets[3].url).toContain('resume=tok-2');
    sockets[3].emitOpen();
    sockets[3].note({ type: 'session', id: 'newsession01', name: 'Host 2', kind: 'host' });
    sockets[3].note({ type: 'ended', reason: 'exited' });
    sockets[3].close(1000);
    click(win.querySelector('[data-tm-act="reconnect"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(5));
    expect(sockets[4].url).toContain('/api/terminal/host/ws?permit=p-1&ticket=tkt&keep=1');
  });

  it('the settings turn keeping on with the password, choose the limit, and ask before ending sessions', async () => {
    apiGet.mockImplementation(async (url) =>
      url === '/api/terminal/sessions' ? { sessions: [] } : { ...TARGETS, keep_sessions: false }
    );
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    expect(win.querySelector('[data-tm-act="toggle-sessions"]')).toBeNull();
    click(win.querySelector('[data-tm-act="toggle-settings"]'));
    expect(win.querySelector('[data-tm-act="toggle-keep"]')?.textContent).toContain(': Off');
    apiPut.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockResolvedValueOnce({ ...TARGETS, keep_sessions: true });
    apiGet.mockImplementation(async (url) => (url === '/api/terminal/sessions' ? { sessions: [ROW] } : { ...TARGETS }));
    click(win.querySelector('[data-tm-act="toggle-keep"]'));
    await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(1));
    expect(askElevationPassword.mock.calls[0][2].title).toBe('Keep sessions running?');
    await vi.waitFor(() => expect(win.querySelector('[data-tm-act="toggle-keep"]')?.textContent).toContain(': On'));
    await vi.waitFor(() => expect(win.querySelector('[data-tm-act="toggle-sessions"] .tm-count-badge')).toBeTruthy());

    apiPut.mockResolvedValueOnce({ ...TARGETS, background_limit_seconds: 3600 });
    const sel = /** @type {HTMLSelectElement} */ (win.querySelector('#tm-bg-select'));
    sel.value = '3600';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/terminal/settings', { background_limit_seconds: 3600 })
    );

    // turning keeping off while a session runs asks first
    click(win.querySelector('[data-tm-act="toggle-keep"]'));
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    apiPut.mockResolvedValueOnce({ ...TARGETS, keep_sessions: false });
    await showDangerConfirm.mock.calls[0][2]();
    expect(apiPut).toHaveBeenLastCalledWith('/api/terminal/settings', { keep_sessions: false });
    await vi.waitFor(() => expect(win.querySelector('[data-tm-act="toggle-sessions"]')).toBeNull());
  });

  it('says when the list cannot be read', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url === '/api/terminal/sessions') throw new Error('list refused');
      return { ...TARGETS };
    });
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('[data-tm-act="toggle-sessions"]'));
    await vi.waitFor(() => expect(win.querySelector('#tm-sessions-slot')?.textContent).toContain('list refused'));
  });
});
