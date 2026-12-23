import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { apiGet, apiPost, apiPut, showToast } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPut: vi.fn(),
  showToast: vi.fn(),
}));

vi.mock('../api.js', () => {
  class ApiError extends Error {
    constructor(status, message, error = '') {
      super(message);
      this.status = status;
      this.error = error;
    }
  }
  return { ApiError, api: { get: apiGet, post: apiPost, put: apiPut } };
});
vi.mock('../toast.js', () => ({ showToast }));
const currentUserMock = vi.hoisted(() => vi.fn(() => ({ id: 'u1', username: 'sam' })));
vi.mock('../route-access.js', () => ({ currentUser: () => currentUserMock() }));
vi.mock('../i18n.js', () => ({
  getLanguage: () => 'en',
  loadTexts: vi.fn(() => Promise.resolve()),
  t: (_key, fallback, params = {}) =>
    String(fallback || _key).replace(/\{(\w+)(?:,\s*plural,[^}]+\}[^}]*)?\}/g, (_m, k) =>
      params[k] !== undefined ? String(params[k]) : ''
    ),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 60, signedUrl: (u) => u }));

import { apply, compose, diffOp, lengths, moveIndex, push, transform } from '../components/editor-app/editor-ot.js';
import * as live from '../components/editor-app/editor-live.js';
import { KibotoEventBus } from '../event-bus.js';
import { WIN_ID, _resetEditorForTesting, openEditorApp } from '../components/editor-app/editor-app.js';

/** A small seeded random, so a failing case can be found again. */
function seeded(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

function randomOp(text, rnd) {
  const op = [];
  let pos = 0;
  while (pos < text.length) {
    const n = 1 + Math.floor(rnd() * Math.min(4, text.length - pos));
    const pick = rnd();
    if (pick < 0.2) push(op, -n);
    else push(op, n);
    if (pick > 0.8) push(op, ['a', 'xy', '😀', '\n'][Math.floor(rnd() * 4)]);
    pos += n;
  }
  if (rnd() < 0.5) push(op, 'z');
  return op;
}

const TEXTS = ['', 'hello world', 'line one\nline two\n', 'a😀b😀c', 'αβγ\r\nδ'];

describe('editor-ot', () => {
  it('merges two changes the same way on both sides and composes like applying in turn', () => {
    const rnd = seeded(7);
    for (let i = 0; i < 400; i += 1) {
      const text = TEXTS[i % TEXTS.length];
      const a = randomOp(text, rnd);
      const b = randomOp(text, rnd);
      const [a2, b2] = transform(a, b);
      expect(apply(apply(text, a), b2)).toBe(apply(apply(text, b), a2));
      const c = randomOp(apply(text, a), rnd);
      expect(apply(text, compose(a, c))).toBe(apply(apply(text, a), c));
      expect(lengths(a)[0]).toBe(text.length);
    }
  });

  it('puts the first change first when both type at the same place', () => {
    const [a2, b2] = transform([1, 'A', 1], [1, 'B', 1]);
    expect(apply(apply('xy', [1, 'A', 1]), b2)).toBe('xABy');
    expect(apply(apply('xy', [1, 'B', 1]), a2)).toBe('xABy');
  });

  it('turns two texts into one change without splitting a character in two', () => {
    for (const [a, b] of [
      ['', ''],
      ['abc', 'abc'],
      ['abc', 'abXc'],
      ['hello', ''],
      ['', 'new'],
      ['a😀b', 'a😃b'],
      ['x\r\ny', 'x\ny'],
    ]) {
      const op = diffOp(a, b);
      expect(apply(a, op)).toBe(b);
      for (const step of op) if (typeof step === 'string') expect(step).not.toMatch(/^[\uDC00-\uDFFF]/);
    }
  });

  it('moves a cursor past changes before it and past text typed at it, as the server does', () => {
    expect(moveIndex([2, 'abc', 3], 4)).toBe(7);
    expect(moveIndex([2, 'abc', 3], 2)).toBe(5);
    expect(moveIndex([2, 'abc', 3], 1)).toBe(1);
    expect(moveIndex([1, -3, 1], 3)).toBe(1);
    expect(moveIndex([5], 9)).toBe(9);
  });

  it('refuses a change that does not fit the text', () => {
    expect(() => apply('abc', [5])).toThrow();
    expect(() => apply('abc', [1])).toThrow();
  });
});

/** A WebSocket stand-in: records what was sent; the test plays the room. */
class FakeSocket {
  /** @type {FakeSocket[]} */
  static all = [];
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    /** @type {any[]} */
    this.sent = [];
    this.onopen = null;
    this.onmessage = null;
    this.onclose = null;
    FakeSocket.all.push(this);
  }
  send(data) {
    this.sent.push(JSON.parse(data));
  }
  close(code = 1000) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  tell(msg) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  drop(code) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  last(kind) {
    return [...this.sent].reverse().find((m) => m.t === kind);
  }
}

const FILE = {
  path: '/shares/team/notes.txt',
  name: 'notes.txt',
  content: 'hello',
  size: 5,
  mtime_ns: 100,
  etag: 'etag-1',
  eol: 'lf',
  encoding: 'utf-8',
  writable: true,
  language: 'plaintext',
};

function hello(over = {}) {
  return {
    t: 'hello',
    room: 'room-1',
    rev: 3,
    saved_rev: 3,
    doc: 'hello',
    saved: null,
    etag: 'etag-1',
    eol: 'lf',
    encoding: 'utf-8',
    me: 'c1',
    people: [
      { cid: 'c1', name: 'sam', colour: 0, sel: [0, 0] },
      { cid: 'c2', name: 'Alex', colour: 1, sel: [5, 5] },
    ],
    disk: false,
    ...over,
  };
}

const win = () => /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
const textarea = () => /** @type {HTMLTextAreaElement} */ (win().querySelector('#ed-textarea'));
const click = (sel) =>
  win()
    .querySelector(sel)
    ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

function type(value, at = value.length) {
  const ta = textarea();
  ta.value = value;
  ta.setSelectionRange(at, at);
  ta.dispatchEvent(new Event('input'));
}

async function openLive() {
  apiGet.mockResolvedValue({ ...FILE });
  await openEditorApp({ path: FILE.path });
  click('[data-ed-act="toggle-together"]');
  await vi.waitFor(() => expect(FakeSocket.all.length).toBe(1));
  const ws = FakeSocket.all[0];
  ws.open();
  return ws;
}

describe('editing together in Editor', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    window.localStorage.clear(); // no unsaved copy of an earlier test's file
    window.sessionStorage.clear();
    FakeSocket.all = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    currentUserMock.mockReturnValue({ id: 'u1', username: 'sam' });
    apiPost.mockImplementation((url) => Promise.resolve(url === '/api/auth/ticket' ? { ticket: 'zst_one-use' } : {}));
    _resetEditorForTesting();
  });

  afterEach(() => {
    delete (/** @type {any} */ (window).DockManager);
    _resetEditorForTesting();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('is off by default: the switch shows off and no room is joined', async () => {
    apiGet.mockResolvedValue({ ...FILE });
    await openEditorApp({ path: FILE.path });
    const sw = win().querySelector('[data-ed-act="toggle-together"]');
    expect(sw?.getAttribute('role')).toBe('switch');
    expect(sw?.getAttribute('aria-checked')).toBe('false');
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeSocket.all.length).toBe(0);
    expect(apiPost).not.toHaveBeenCalledWith('/api/auth/ticket');
    expect(win().querySelector('#ed-live-card')).toBeNull();
  });

  it('turning it on joins with a one-use ticket and shows who is here; off leaves', async () => {
    apiGet.mockResolvedValue({ ...FILE });
    await openEditorApp({ path: FILE.path });
    click('[data-ed-act="toggle-together"]');
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(1));
    const ws = FakeSocket.all[0];
    expect(ws.url).toMatch(/\/api\/fs\/editor\/live\/ws\?ticket=zst_one-use$/);
    expect(window.localStorage.getItem('kiboto_editor_prefs_v1:sam')).toContain('"together":true');
    ws.open();
    expect(ws.sent[0]).toMatchObject({ t: 'join', path: FILE.path });
    expect(ws.sent[0].ck).toMatch(/^ck-[0-9a-f]{24}$/);
    ws.tell(hello());
    expect(win().querySelector('.ed-live-chip')?.getAttribute('aria-label')).toBe('Editing together with Alex');
    expect(win().querySelector('#ed-live-card')?.textContent).toContain('Alex');
    expect(win().querySelector('[data-ed-act="toggle-together"]')?.getAttribute('aria-checked')).toBe('true');

    click('[data-ed-act="toggle-together"]');
    expect(ws.readyState).toBe(3);
    expect(win().querySelector('.ed-live-chip')).toBeNull();
  });

  it('sends typing as changes, waits for each to be taken, and merges the others in', async () => {
    const ws = await openLive();
    ws.tell(hello());
    type('hello!');
    expect(ws.last('op')).toMatchObject({ rev: 3, op: [5, '!'], seq: 1 });
    type('hello!?');
    expect(ws.sent.filter((m) => m.t === 'op').length).toBe(1); // the second waits for the first

    // Alex typed at the start meanwhile
    ws.tell({ t: 'op', rev: 4, op: ['>', 5], cid: 'c2', sel: [1, 1] });
    expect(textarea().value).toBe('>hello!?');
    expect(textarea().selectionStart).toBe(8);

    ws.tell({ t: 'ack', rev: 5 });
    expect(ws.last('op')).toMatchObject({ rev: 5, op: [7, '?'], seq: 2 });
    ws.tell({ t: 'ack', rev: 6 });
    expect(win().querySelector('#ed-live-layer .ed-live-caret')?.textContent).toBe('Alex');
  });

  it('saves once through the room and takes the saved state for everyone', async () => {
    const ws = await openLive();
    ws.tell(hello());
    type('hello there');
    ws.tell({ t: 'ack', rev: 4 });
    expect(win().querySelector('.ed-state-pill.is-dirty')).toBeTruthy();
    click('[data-ed-act="save"]');
    await vi.waitFor(() => expect(ws.last('save')).toMatchObject({ force: false, eol: 'lf', encoding: 'utf-8' }));
    expect(apiPut).not.toHaveBeenCalled();
    ws.tell({ t: 'saved', rev: 4, etag: 'etag-2', eol: 'lf', encoding: 'utf-8', size: 11, mtime_ns: 200, by: 'c1' });
    await vi.waitFor(() => expect(win().querySelector('.ed-state-pill.is-saved')).toBeTruthy());
    expect(showToast).toHaveBeenCalledWith('Saved notes.txt', 'success');

    // someone else saving clears this tab's unsaved mark too
    ws.tell({ t: 'op', rev: 5, op: [11, '.'], cid: 'c2', sel: [12, 12] });
    expect(win().querySelector('.ed-state-pill.is-dirty')).toBeTruthy();
    ws.tell({ t: 'saved', rev: 5, etag: 'etag-3', eol: 'lf', encoding: 'utf-8', size: 12, mtime_ns: 300, by: 'c2' });
    expect(win().querySelector('.ed-state-pill.is-saved')).toBeTruthy();
    expect(showToast).toHaveBeenCalledTimes(1);
  });

  it('shows the file-changed notice from the room and reloads for everyone', async () => {
    const ws = await openLive();
    ws.tell(hello());
    ws.tell({ t: 'disk' });
    expect(win().querySelector('.ed-banner')).toBeTruthy();
    click('[data-ed-act="reload"]');
    await vi.waitFor(() => expect(ws.last('reload')).toBeTruthy());
    expect(apiGet).toHaveBeenCalledTimes(1);
    ws.tell({ ...hello({ doc: 'from disk', rev: 0, saved_rev: 0 }), t: 'reset' });
    expect(textarea().value).toBe('from disk');
    expect(win().querySelector('.ed-state-pill.is-saved')).toBeTruthy();
  });

  it('pauses when the line drops, comes back where it was and resends what was not taken', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const ws = await openLive();
    ws.tell(hello());
    type('hello world');
    ws.drop(1006);
    expect(win().querySelector('.ed-live-chip.is-paused')).toBeTruthy();
    expect(win().querySelector('.ed-banner')?.textContent).toContain('Reconnecting');
    await vi.advanceTimersByTimeAsync(1100);
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(2));
    const ws2 = FakeSocket.all[1];
    ws2.open();
    expect(ws2.sent[0]).toMatchObject({ t: 'join', room: 'room-1', rev: 3, saved_rev: 3, ck: ws.sent[0].ck });
    ws2.tell({ t: 'resumed', rev: 3, me: 'c9', people: hello().people, disk: false });
    expect(ws2.last('op')).toMatchObject({ rev: 3, op: [5, ' world'], seq: 1 });
    expect(win().querySelector('.ed-live-chip.is-paused')).toBeNull();
  });

  it('keeps unsaved text out of a room others are already changing', async () => {
    apiGet.mockResolvedValue({ ...FILE });
    await openEditorApp({ path: FILE.path });
    type('hello mine');
    click('[data-ed-act="toggle-together"]');
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(1));
    const ws = FakeSocket.all[0];
    ws.open();
    ws.tell(hello({ doc: 'hello theirs', saved: 'hello' }));
    expect(textarea().value).toBe('hello mine');
    expect(ws.readyState).toBe(3);
    expect(win().querySelector('#ed-live-card')?.textContent).toContain('Save or revert your changes');
  });

  it('brings unsaved text into a room it is alone in', async () => {
    apiGet.mockResolvedValue({ ...FILE });
    await openEditorApp({ path: FILE.path });
    type('hello mine');
    click('[data-ed-act="toggle-together"]');
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(1));
    const ws = FakeSocket.all[0];
    ws.open();
    ws.tell(hello({ people: [{ cid: 'c1', name: 'sam', colour: 0, sel: [0, 0] }] }));
    expect(textarea().value).toBe('hello mine');
    expect(ws.last('op')).toMatchObject({ op: [5, ' mine'] });
    expect(win().querySelector('#ed-live-card')?.textContent).toContain('No one else has this file open');
  });

  it('says when the room is full or the file may not be changed, and stays alone', async () => {
    const ws = await openLive();
    ws.drop(4429);
    expect(win().querySelector('#ed-live-card')?.textContent).toContain('Too many people');
    expect(win().querySelector('.ed-live-chip')).toBeNull();
    type('hello alone');
    click('[data-ed-act="save"]');
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
  });

  it('the status line says Not saved with the header pill’s dot while changes are not on disk, and Saved only after a save', async () => {
    const lead = () => /** @type {HTMLElement} */ (win().querySelector('#ed-statusbar .ed-status-lead'));
    apiGet.mockResolvedValue({ ...FILE });
    apiPut.mockResolvedValue({
      status: 'ok',
      path: FILE.path,
      name: FILE.name,
      size: 9,
      mtime_ns: 200,
      etag: 'etag-2',
      eol: 'lf',
    });
    await openEditorApp({ path: FILE.path });
    expect(lead().textContent).toBe('Loaded from disk');

    type('hello you');
    expect(lead().textContent).toBe('Not saved');
    expect(lead().querySelector('.ed-state-dot')).toBeTruthy();
    expect(lead().querySelector('svg')).toBeNull();
    expect(win().querySelector('.ed-state-pill.is-dirty')?.textContent).toBe('Not saved');

    click('[data-ed-act="save"]');
    await vi.waitFor(() => expect(lead().textContent).toBe('Saved'));
    expect(lead().querySelector('svg')).toBeTruthy();
    expect(lead().querySelector('.ed-state-dot')).toBeNull();

    // together: someone else's change is not on disk until a save, whoever saves
    click('[data-ed-act="toggle-together"]');
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(1));
    const ws = FakeSocket.all[0];
    ws.open();
    ws.tell(hello({ doc: 'hello you', rev: 0, saved_rev: 0 }));
    expect(lead().textContent).toBe('Saved');
    ws.tell({ t: 'op', rev: 1, op: [9, '!'], cid: 'c2', sel: [10, 10] });
    expect(lead().textContent).toBe('Not saved');
    expect(lead().querySelector('.ed-state-dot')).toBeTruthy();
    ws.tell({ t: 'saved', rev: 1, etag: 'etag-3', eol: 'lf', encoding: 'utf-8', size: 10, mtime_ns: 300, by: 'c2' });
    expect(lead().textContent).toBe('Saved');
  });

  it('draws the others’ selections and named cursors over the text, escaped', () => {
    const out = String(
      live.layerHtml('ab<c>\nxyz', [
        { cid: 'c2', name: '<Jo>', colour: 2, sel: [1, 4] },
        { cid: 'c3', name: 'Den', colour: 5, sel: [7, 7] },
      ])
    );
    expect(out).toContain('<span class="ed-live-sel" data-edl-c="2">b&lt;c</span>');
    expect(out).toContain('<span class="ed-live-flag">&lt;Jo&gt;</span>');
    expect(out).toContain('ed-live-caret is-top');
    expect(out).toContain('<span class="ed-live-caret" data-edl-c="5"><span class="ed-live-flag">Den</span></span>');
    expect(out).not.toContain('<Jo>');
  });

  it('registers dock onClose to force-close dirty tabs and tear down live sockets', async () => {
    const dm = {
      windows: {},
      register: vi.fn((id, el) => {
        dm.windows[id] = { el };
      }),
      restore: vi.fn(),
      unregister: vi.fn(),
    };
    /** @type {any} */ (window).DockManager = dm;
    const ws = await openLive();
    ws.tell(hello());
    type('dirty change');
    expect(typeof dm.windows.editor?.onClose).toBe('function');
    dm.windows.editor.onClose();
    expect(ws.readyState).toBe(3);
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(dm.unregister).toHaveBeenCalledWith('editor');
  });

  it('unconditionally stops live sockets and clears tabs on auth:logout and user-ID change', async () => {
    const ws1 = await openLive();
    ws1.tell(hello());
    expect(win().querySelectorAll('.ed-tab').length).toBe(1);

    // auth:logout clears tabs and stops socket
    KibotoEventBus.emit('auth:logout');
    expect(ws1.readyState).toBe(3);
    expect(win().querySelectorAll('.ed-tab').length).toBe(0);

    // Sign back in as u1, open live room again; give u2 together=true in storage too
    currentUserMock.mockReturnValue({ id: 'u1', username: 'sam' });
    window.localStorage.setItem('kiboto_editor_prefs_v1:alex', JSON.stringify({ together: true }));
    await openEditorApp({ path: FILE.path });
    if (win().querySelector('[data-ed-act="toggle-together"]')?.getAttribute('aria-checked') !== 'true') {
      click('[data-ed-act="toggle-together"]');
    }
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(2));
    const ws2 = FakeSocket.all[1];
    ws2.open();
    ws2.tell(hello());
    expect(win().querySelectorAll('.ed-tab').length).toBe(1);

    // Switching to another user ID (even with together=true!) still stops socket and clears tabs
    currentUserMock.mockReturnValue({ id: 'u2', username: 'alex' });
    KibotoEventBus.emit('session:user', { id: 'u2', username: 'alex' });
    expect(ws2.readyState).toBe(3);
    expect(win().querySelectorAll('.ed-tab').length).toBe(0);
  });

  it('appends trailing newline in layerHtml and rejoins/syncs on confirm-revert', async () => {
    const out = String(live.layerHtml('hello', [{ cid: 'c2', name: 'Jo', colour: 1, sel: [0, 5] }]));
    expect(out.endsWith('\n')).toBe(true);

    // Held session rejoins after confirm-revert
    const ws1 = await openLive();
    const ta = /** @type {HTMLTextAreaElement} */ (win().querySelector('#ed-textarea'));
    ta.value = 'local dirty edit';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ws1.tell(
      hello({
        doc: 'server edit',
        saved: 'milk\neggs\n',
        people: [
          { cid: 'c1', name: 'Sam', colour: 0, sel: [0, 0] },
          { cid: 'c2', name: 'Jo', colour: 1, sel: [0, 0] },
        ],
      })
    );
    click('[data-ed-act="request-revert"]');
    click('[data-ed-act="confirm-revert"]');
    await vi.waitFor(() => expect(FakeSocket.all.length).toBe(2));
  });
});
