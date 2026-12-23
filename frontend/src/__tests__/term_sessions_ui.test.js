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
    expect(sess.reasonText('machine_restarted')).toBe('This Kiboto restarted.');
    expect(sess.reasonText(undefined)).toBe('The session ended.');
    for (const odd of ['__proto__', 'constructor', 'toString', 'hasOwnProperty']) {
      expect(sess.reasonText(odd)).toBe('The session ended.'); // never a built-in of the reasons table
    }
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
    // a switch (role=switch, aria-checked) named by its row's label, not an "On/Off" button
    const sw = document.querySelector('[data-tm-act="toggle-keep"]');
    expect(sw?.getAttribute('role')).toBe('switch');
    expect(sw?.getAttribute('aria-checked')).toBe('false');
    expect(document.getElementById(sw?.getAttribute('aria-labelledby') || '')?.textContent).toBe(
      'Keep sessions running after I close the tab'
    );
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
      'This Kiboto · In the background, ends in 7 h',
      'photos · Open on screens: 2',
      'This Kiboto · Busy: rsync',
      'This Kiboto · In the background',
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
    expect(win.querySelector('[data-tm-act="toggle-keep"]')?.getAttribute('aria-checked')).toBe('false');
    apiPut.mockRejectedValueOnce(new MockApiError(409, 'Password needed', 'elevation_needs_password'));
    askElevationPassword.mockResolvedValueOnce({ ...TARGETS, keep_sessions: true });
    apiGet.mockImplementation(async (url) => (url === '/api/terminal/sessions' ? { sessions: [ROW] } : { ...TARGETS }));
    click(win.querySelector('[data-tm-act="toggle-keep"]'));
    await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(1));
    expect(askElevationPassword.mock.calls[0][2].title).toBe('Keep sessions running?');
    await vi.waitFor(() =>
      expect(win.querySelector('[data-tm-act="toggle-keep"]')?.getAttribute('aria-checked')).toBe('true')
    );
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

describe('Sessions list: rename, ended, other administrators, phones (term-2)', () => {
  let mod;
  const ENDED = [
    { id: 'e1', name: 'backup', kind: 'host', app: '', reason: 'background_limit', ended_at: 1766300000, by: '' },
    { id: 'e2', name: 'logs', kind: 'container', app: 'photos', reason: 'ended_by_admin', ended_at: 0, by: 'Den' },
  ];
  const OTHERS = [{ id: 'o1', owner: 'Den', kind: 'host', started_at: 1766300000, viewers: 1 }];

  beforeEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    views.length = 0;
    sockets.length = 0;
    for (const fn of [apiGet, apiPost, apiPut, apiDelete, showToast, showActionToast, showDangerConfirm])
      fn.mockReset();
    apiPatch.mockReset();
    askElevationPassword.mockReset();
    localStorage.clear();
    globalThis.WebSocket = /** @type {any} */ (FakeWebSocket);
    apiGet.mockImplementation(async (url) =>
      url === '/api/terminal/sessions'
        ? {
            sessions: [ROW, { ...ROW, id: 'appsession01', name: 'photos', kind: 'container', app: 'photos' }],
            ended: ENDED,
            others: OTHERS,
          }
        : { ...TARGETS }
    );
    apiPost.mockImplementation(async (url) => (url === '/api/auth/ticket' ? { ticket: 'tkt' } : { permit: 'p-1' }));
    mod = await import('../components/terminal-app/terminal-app.js');
  });

  afterEach(() => {
    mod?.closeTerminalApp();
    document.body.className = '';
  });

  it('shows ended sessions with why, others folded with End only, and renames a session', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    // the empty screen offers the sessions in the background first
    await vi.waitFor(() => expect(win.querySelectorAll('.tsess-empty .tsess-row').length).toBe(2));
    expect(win.querySelector('.tsess-empty [data-tm-act="sess-open"]')?.getAttribute('aria-label')).toBe('Open Host 1');

    click(win.querySelector('[data-tm-act="toggle-sessions"]'));
    await vi.waitFor(() => expect(win.querySelector('#tm-sessions-slot .tsess-list.is-ended')).toBeTruthy());
    const slot = /** @type {HTMLElement} */ (win.querySelector('#tm-sessions-slot'));
    const endedMetas = [...slot.querySelectorAll('.is-ended .tsess-meta')].map((el) => el.textContent || '');
    expect(endedMetas[0]).toContain('This Kiboto · Ended after its time in the background.');
    expect(endedMetas[1]).toBe('photos · Ended by Den.');
    const details = /** @type {HTMLDetailsElement} */ (slot.querySelector('[data-tsess-others]'));
    expect(details.open).toBe(false);
    expect(details.querySelector('summary')?.textContent).toBe('Other administrators: 1');
    expect(details.querySelector('[data-tm-act="sess-open"]')).toBeNull();
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    // ending another administrator's session asks first
    click(slot.querySelector('[data-tm-act="sess-end-other"]'));
    expect(showDangerConfirm.mock.calls[0][1]).toBe('It belongs to Den. Whatever runs in it stops now.');
    apiDelete.mockResolvedValueOnce({ ended: true, id: 'o1' });
    await showDangerConfirm.mock.calls[0][2]();
    expect(apiDelete).toHaveBeenCalledWith('/api/terminal/sessions/o1');
    await vi.waitFor(() => expect(win.querySelector('[data-tsess-others]')?.hasAttribute('open')).toBe(true));

    // rename: the form, Escape cancels, Save sends the name
    click(win.querySelector('[data-tm-act="sess-rename"]'));
    let input = /** @type {HTMLInputElement} */ (win.querySelector('#tsess-rename-input'));
    expect(document.activeElement).toBe(input);
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#tsess-rename-input')).toBeNull();
    expect(win.querySelector('.tsess-row')).toBeTruthy(); // Escape closed the form, not the list
    click(win.querySelector('[data-tm-act="sess-rename"]'));
    click(win.querySelector('[data-tm-act="sess-rename-cancel"]'));
    expect(win.querySelector('#tsess-rename-input')).toBeNull();
    click(win.querySelector('[data-tm-act="sess-rename"]'));
    input = /** @type {HTMLInputElement} */ (win.querySelector('#tsess-rename-input'));
    input.value = '  nightly  ';
    apiPatch.mockResolvedValueOnce({ ...ROW, name: 'nightly' });
    input.form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPatch).toHaveBeenCalledWith('/api/terminal/sessions/abcdefghijkl', { name: 'nightly' })
    );
    await vi.waitFor(() => expect(win.querySelector('#tsess-rename-input')).toBeNull());
    // a refused name says why and keeps the form
    click(win.querySelector('[data-tm-act="sess-rename"]'));
    apiPatch.mockRejectedValueOnce(new Error('Use another name.'));
    /** @type {HTMLFormElement} */ (win.querySelector('.tsess-rename')).dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    );
    await vi.waitFor(() => expect(showToast).toHaveBeenLastCalledWith('Use another name.', 'error'));
    expect(win.querySelector('#tsess-rename-input')).toBeTruthy();
    // Escape again closes the list
    win
      .querySelector('#tsess-rename-input')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    win.querySelector('.tsess-row')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#tm-sessions-slot')?.innerHTML).toBe('');
  });

  it('on a phone the list is a sheet that the backdrop closes', async () => {
    document.body.classList.add('mobile-mode');
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('[data-tm-act="toggle-sessions"]'));
    await vi.waitFor(() => expect(win.querySelector('.tsess-sheet .tsess-row')).toBeTruthy());
    expect(win.querySelector('.tsess-sheet-wrap .tsess-grip')).toBeTruthy();
    expect(document.activeElement).toBe(win.querySelector('.tsess-sheet'));
    click(win.querySelector('.tsess-backdrop'));
    expect(win.querySelector('.tsess-sheet')).toBeNull();
  });

  it('a kept tab: other screens, size follow, End session, rename from its tab, and a reload by session id', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    click(win.querySelector('.tsess-empty [data-tm-act="sess-open"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    const ws = sockets[0];
    ws.emitOpen();
    ws.note({ type: 'session', id: 'abcdefghijkl', name: 'Host 1', kind: 'host' });
    ws.note({ type: 'viewers', n: 2 });
    expect(win.querySelector('.tsess-screens')?.textContent).toBe('Also open on other screens: 1');
    const view = views[0];
    ws.note({ type: 'size', cols: 200, rows: 50 });
    expect(view.term.options.fontSize).toBe(8);
    ws.note({ type: 'size', cols: 120, rows: 50 });
    expect(view.term.options.fontSize).toBe(10);
    ws.note({ type: 'size', cols: 80, rows: 24 });
    expect(view.term.options.fontSize).toBe(13);
    ws.note({ type: 'size', cols: 120, rows: 50 });
    view.opts.onData('l');
    expect(view.term.options.fontSize).toBe(13);
    ws.note({ type: 'size', cols: 120, rows: 50 });
    click(win.querySelector('[data-tm-act="font-up"]'));
    expect(view.term.options.fontSize).toBe(14);

    // the session id goes into the window's saved state, and a reload attaches to it (asking for a permit)
    const reg = await import('../components/dock/app-state-registry.js');
    const snap = reg.collectAppState(mod.DOCK_ID);
    expect(snap?.tabs[0].sid).toBe('abcdefghijkl');
    expect(JSON.stringify(snap)).not.toContain('tok');

    // renaming its tab renames the session
    apiPatch.mockResolvedValueOnce({ ...ROW, name: 'deploy' });
    win.querySelector('[data-tm-tab]')?.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    const tabInput = /** @type {HTMLInputElement} */ (win.querySelector('#tm-tab-rename-input'));
    tabInput.value = 'deploy';
    tabInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPatch).toHaveBeenCalledWith('/api/terminal/sessions/abcdefghijkl', { name: 'deploy' })
    );
    await vi.waitFor(() => expect(win.querySelector('.tm-tab-name')?.textContent).toBe('deploy'));

    // End session from the toolbar
    apiDelete.mockResolvedValueOnce({ ended: true, id: 'abcdefghijkl' });
    click(win.querySelector('[data-tm-act="sess-end-tab"]'));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/terminal/sessions/abcdefghijkl'));
  });

  it('a reload reopens the same sessions by id, refusing ids that are not one', async () => {
    const reg = await import('../components/dock/app-state-registry.js');
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    reg.applyAppState(mod.DOCK_ID, {
      v: 1,
      tabs: [
        { kind: 'host', sid: 'abcdefghijkl', label: 'Host 1', name: 'Host 1', cid: '' },
        { kind: 'container', sid: '../bad', cid: '', name: 'x' },
      ],
      activeIdx: 0,
    });
    await vi.waitFor(() => expect(win.querySelectorAll('[data-tm-tab]').length).toBe(1));
    expect(sockets.length).toBe(0);
    click(win.querySelector('[data-tm-act="reconnect"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(sockets[0].url).toContain('/api/terminal/sessions/abcdefghijkl/ws?permit=p-1');
  });

  it('turning the host shell off with host sessions running asks first; a gone session starts anew', async () => {
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    await vi.waitFor(() => expect(win.querySelector('.tsess-empty')).toBeTruthy());
    click(win.querySelector('[data-tm-act="toggle-settings"]'));
    click(win.querySelector('[data-tm-act="toggle-host-setting"]'));
    expect(showDangerConfirm.mock.calls[0][0]).toBe('Turn the host shell off?');
    expect(showDangerConfirm.mock.calls[0][1]).toBe('Host sessions that keep running end now: 2');
    apiPut.mockResolvedValueOnce({ ...TARGETS, host_shell_enabled: false });
    await showDangerConfirm.mock.calls[0][2]();
    expect(apiPut).toHaveBeenLastCalledWith('/api/terminal/settings', { host_shell_enabled: false });

    // a session that ended elsewhere: the attach is refused, Reconnect then starts a new one
    click(win.querySelector('.tsess-empty [data-tm-act="sess-open"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    sockets[0].emitOpen();
    sockets[0].close(1008, 'No such session');
    click(win.querySelector('[data-tm-act="reconnect"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(2));
    expect(sockets[1].url).toContain('/api/terminal/host/ws?');
  });

  it('pure helpers: fit, screens, clock', async () => {
    const sess = await import('../components/terminal-app/term-sessions.js');
    expect(sess.fitFontSize(13, 100, 100)).toBe(13);
    expect(sess.fitFontSize(13, 100, 130)).toBe(10);
    expect(sess.fitFontSize(13, 100, 1000)).toBe(8);
    expect(sess.fitFontSize(0, 0, 10)).toBe(13);
    expect(sess.screensText(1)).toBe('');
    expect(sess.screensText(3)).toBe('Also open on other screens: 2');
    expect(sess.clockText(0)).toBe('');
    expect(sess.clockText(1766300000)).toMatch(/\d/);
    expect(sess.wireSessionsSheet(null, () => {})()).toBeUndefined();
    expect(String(sess.emptySessionsHtml([]))).toBe('');
  });

  it('maps ended_away reason, skips dead restored sid before prompting, and restores container shell/user + activeIdx by place', async () => {
    const sess = await import('../components/terminal-app/term-sessions.js');
    expect(sess.reasonText('ended_away')).toBe('The session ended while Kiboto was away.');

    const reg = await import('../components/dock/app-state-registry.js');
    await mod.openTerminalApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(mod.WIN_ID));
    // Place 0 is invalid (skipped), place 1 is valid container with dead sid, place 2 is valid host; activeIdx=2 must select place 2!
    reg.applyAppState(mod.DOCK_ID, {
      v: 1,
      tabs: [
        { kind: 'container', sid: '../bad', cid: '', name: 'skip-me' },
        {
          kind: 'container',
          sid: 'deadsession99',
          cid: 'c-app',
          label: 'App',
          name: 'App',
          shell: '/bin/zsh',
          user: '1000:1000',
        },
        { kind: 'host', sid: 'deadhost88888', label: 'Host A', name: 'Host A', cid: '' },
      ],
      activeIdx: 2,
    });
    await vi.waitFor(() => expect(win.querySelectorAll('[data-tm-tab]').length).toBe(2));
    // Active tab should be place 2 ("Host A") because activeIdx maps through byPlace
    const activeTabBtn = win.querySelector('[data-tm-tab].is-active');
    expect(activeTabBtn?.textContent).toContain('Host A');

    // Reconnecting the restored container tab whose sid is gone in /api/terminal/sessions starts fresh with preserved shell & user in ONE elevation
    const tabBtns = win.querySelectorAll('[data-tm-tab]');
    click(tabBtns[0]);
    click(win.querySelector('[data-tm-act="reconnect"]'));
    await vi.waitFor(() => expect(sockets.length).toBe(1));
    expect(sockets[0].url).toContain('/api/docker/containers/c-app/terminal/ws');
    expect(sockets[0].url).toContain('shell=%2Fbin%2Fzsh');
    expect(sockets[0].url).toContain('user=1000%3A1000');
  });
});
