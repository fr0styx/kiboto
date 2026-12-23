import { describe, it, expect, vi, beforeEach } from 'vitest';

const instances = [];
let failOpen = false;

vi.mock('@xterm/xterm', () => {
  class FakeTerminal {
    constructor(opts) {
      this.opts = opts;
      this.options = { ...opts };
      this.writes = [];
      this.cols = 100;
      this.rows = 30;
      this._data = [];
      this._resize = [];
      this._sel = [];
      this._bell = [];
      this._selectionText = '';
      this._lines = [];
      this.scrolledTo = null;
      this.selectedRange = null;
      this.clearedSel = 0;
      this.buffer = {
        active: {
          get length() {
            return self._lines.length;
          },
          getLine: (i) => {
            if (i < 0 || i >= this._lines.length) return undefined;
            const entry = this._lines[i];
            if (typeof entry === 'string') return { isWrapped: false, translateToString: () => entry };
            return {
              isWrapped: Boolean(entry.isWrapped),
              translateToString: (trimRight) => (trimRight ? entry.text.trimEnd() : entry.text),
            };
          },
        },
      };
      const self = this;
      this.disposed = false;
      instances.push(this);
    }
    loadAddon(a) {
      this.addon = a;
    }
    open(el) {
      if (failOpen) throw new Error('matchMedia missing');
      this.el = el;
    }
    write(d) {
      this.writes.push(d);
    }
    onData(cb) {
      this._data.push(cb);
    }
    onBinary() {}
    onResize(cb) {
      this._resize.push(cb);
    }
    onSelectionChange(cb) {
      this._sel.push(cb);
    }
    onBell(cb) {
      this._bell.push(cb);
    }
    attachCustomKeyEventHandler(fn) {
      this._customKeyHandler = fn;
    }
    getSelection() {
      return this._selectionText;
    }
    scrollToLine(line) {
      this.scrolledTo = line;
    }
    select(col, line, len) {
      this.selectedRange = { col, line, len };
      this._selectionText = 'programmatic';
      this._sel.forEach((cb) => cb());
    }
    clearSelection() {
      this.clearedSel += 1;
      this.selectedRange = null;
      this._selectionText = '';
      this._sel.forEach((cb) => cb());
    }
    paste(text) {
      this.pasted = (this.pasted || []).concat([text]);
    }
    emitSelection(text) {
      this._selectionText = text;
      this._sel.forEach((cb) => cb());
    }
    emitBell() {
      this._bell.forEach((cb) => cb());
    }
    reset() {
      this.writes = [];
    }
    focus() {
      this.focused = true;
    }
    dispose() {
      this.disposed = true;
    }
    emitData(d) {
      this._data.forEach((cb) => cb(d));
    }
    emitResize(cols, rows) {
      this.cols = cols;
      this.rows = rows;
      this._resize.forEach((cb) => cb({ cols, rows }));
    }
  }
  return { Terminal: FakeTerminal };
});
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit() {}
  },
}));
vi.mock('@xterm/xterm/css/xterm.css', () => ({}));

import { createTerminalView, stripAnsi } from '../components/terminal-view.js';

const host = () => {
  const el = document.createElement('div');
  document.body.appendChild(el);
  return el;
};

describe('terminal-view', () => {
  beforeEach(() => {
    instances.length = 0;
    failOpen = false;
    document.body.innerHTML = '';
  });

  it('shows text immediately, then replays it into xterm once loaded', async () => {
    const el = host();
    const view = createTerminalView(el);
    view.write('hello \x1b[32mworld\x1b[0m\r\n');
    expect(el.textContent).toContain('hello world');
    expect(await view.ready).toBe(true);
    const term = instances[0];
    expect(term.el).toBeTruthy();
    expect(term.writes).toEqual(['hello \x1b[32mworld\x1b[0m\r\n']);
    expect(el.querySelector('.zt-terminal-fallback')).toBeNull();
  });

  it('passes bytes straight to xterm and forwards input and resizes', async () => {
    const onData = vi.fn();
    const onResize = vi.fn();
    const view = createTerminalView(host(), { onData, onResize });
    await view.ready;
    const bytes = new TextEncoder().encode('é');
    view.write(bytes.buffer);
    expect(instances[0].writes.at(-1)).toBeInstanceOf(Uint8Array);
    expect(Array.from(instances[0].writes.at(-1))).toEqual(Array.from(bytes));
    instances[0].emitData('ls\r');
    instances[0].emitResize(120, 40);
    expect(onData).toHaveBeenCalledWith('ls\r');
    expect(onResize).toHaveBeenCalledWith(120, 40);
    expect(view.size()).toEqual({ cols: 120, rows: 40 });
  });

  it('keeps key events inside the terminal (Esc/Tab must not reach dialogs)', () => {
    const el = host();
    const outer = vi.fn();
    document.body.addEventListener('keydown', outer);
    createTerminalView(el);
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(outer).not.toHaveBeenCalled();
  });

  it('falls back to plain text when xterm cannot start, decoding split UTF-8', async () => {
    failOpen = true;
    const el = host();
    const view = createTerminalView(el);
    expect(await view.ready).toBe(false);
    const bytes = new TextEncoder().encode('ok ✓');
    view.write(bytes.slice(0, 4));
    view.write(bytes.slice(4));
    expect(el.textContent).toBe('ok ✓');
    expect(instances[0].disposed).toBe(true);
  });

  it('strips ANSI and control codes for the plain-text view', () => {
    expect(stripAnsi('\x1b[1;31mred\x1b[0m\r\nnext\x07\x1b]0;title\x07')).toBe('red\nnext');
  });

  it('supports scrollback search, highlight/clear, selection callbacks, bell, cursorStyle, and runtime themes', async () => {
    const onSelectionChange = vi.fn();
    const onBell = vi.fn();
    const view = createTerminalView(host(), {
      cursorStyle: 'bar',
      onSelectionChange,
      onBell,
    });
    await view.ready;
    const term = instances[0];
    expect(term.opts.cursorStyle).toBe('bar');

    term._lines = ['Alpha beta alpha', 'Gamma DELTA', 'alpha end'];
    expect(view.findMatches('')).toEqual([]);
    const ci = view.findMatches('alpha');
    expect(ci).toEqual([
      { line: 0, col: 0, length: 5 },
      { line: 0, col: 11, length: 5 },
      { line: 2, col: 0, length: 5 },
    ]);
    const cs = view.findMatches('Alpha', { caseSensitive: true });
    expect(cs).toEqual([{ line: 0, col: 0, length: 5 }]);

    view.highlightMatch(ci[1]);
    expect(term.scrolledTo).toBe(0);
    expect(term.selectedRange).toEqual({ col: 11, line: 0, len: 5 });
    view.clearSearch();
    expect(term.clearedSel).toBe(1);

    term.emitSelection('picked text');
    expect(view.selection()).toBe('picked text');
    expect(onSelectionChange).toHaveBeenCalledWith('picked text');

    term.emitBell();
    expect(onBell).toHaveBeenCalledTimes(1);

    view.setCursorStyle('underline');
    expect(term.options.cursorStyle).toBe('underline');
    view.setCursorStyle('bogus');
    expect(term.options.cursorStyle).toBe('block');

    view.setTheme({ background: 'var(--role-n0)' });
    expect(term.options.theme.background).toBe('var(--role-n0)');
  });

  it('searches fallback pre content when xterm is unavailable', async () => {
    failOpen = true;
    const view = createTerminalView(host());
    expect(await view.ready).toBe(false);
    view.write('first Foo\nsecond foo');
    expect(view.findMatches('foo')).toEqual([
      { line: 0, col: 6, length: 3 },
      { line: 1, col: 7, length: 3 },
    ]);
    expect(view.findMatches('Foo', { caseSensitive: true })).toEqual([{ line: 0, col: 6, length: 3 }]);
    view.highlightMatch({ line: 1, col: 7, length: 3 });
    view.highlightMatch(null);
    view.setTheme({ foreground: 'rgb(18, 25, 32)', background: 'rgb(255, 255, 255)' });
    expect(view.pre.style.color).toBe('rgb(18, 25, 32)');
    expect(view.pre.style.backgroundColor).toBe('rgb(255, 255, 255)');
  });

  it('suppresses onSelectionChange during search highlight, matches wrapped rows, and supports paste()', async () => {
    const onSelectionChange = vi.fn();
    const view = createTerminalView(host(), { onSelectionChange });
    await view.ready;
    const term = instances[0];
    term._lines = [
      { text: 'hello wor', isWrapped: false },
      { text: 'ld again', isWrapped: true },
    ];
    const matches = view.findMatches('world');
    expect(matches).toEqual([{ line: 0, col: 6, length: 5 }]);

    // Programmatic highlightMatch / clearSearch must NOT trigger onSelectionChange
    view.highlightMatch(matches[0]);
    view.clearSearch();
    expect(onSelectionChange).not.toHaveBeenCalled();

    // paste() delegates to xterm.paste() for bracketed paste preservation
    expect(view.paste('a\nb')).toBe(true);
    expect(term.pasted).toEqual(['a\nb']);
  });
});

describe('container terminal over WebSocket', () => {
  let sockets;

  beforeEach(() => {
    instances.length = 0;
    failOpen = false;
    sockets = [];
    class FakeWs {
      constructor(url) {
        this.url = url;
        this.readyState = 1;
        this.sent = [];
        sockets.push(this);
      }
      send(d) {
        this.sent.push(d);
      }
      close() {
        this.readyState = 3;
      }
    }
    FakeWs.OPEN = 1;
    vi.stubGlobal('WebSocket', FakeWs);
  });

  /** The server's answers to the permit request, in order. */
  function answers(...bodies) {
    const sent = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, init) => {
        sent.push({ url: String(url), body: init?.body ? JSON.parse(init.body) : null });
        const [status, body] = bodies.shift() || [200, { permit: 'p1' }];
        return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
      })
    );
    return sent;
  }

  it('uses binary frames, sends its size, and pipes keystrokes as bytes', async () => {
    const sent = answers([200, { permit: 'p1' }], [200, { ticket: 'zst_one' }]);
    const mod = await import('../components/container-modal.js');
    mod.initContainerModal();
    await mod.connectContainerTerminalWs('abc123');
    expect(sent[0].url).toBe('/api/docker/containers/abc123/terminal/permit');
    // a single-use ticket, asked for with the page key after the permit, opens it: the cookie alone opens none (ADR 0025)
    expect(sent[1].url).toBe('/api/auth/ticket');
    const ws = sockets[0];
    expect(ws.url).toContain('/api/docker/containers/abc123/terminal/ws?permit=p1&ticket=zst_one');
    expect(ws.binaryType).toBe('arraybuffer');

    await new Promise((r) => setTimeout(r, 0));
    const term = instances.at(-1);
    ws.onopen();
    expect(JSON.parse(ws.sent[0])).toEqual({ type: 'resize', cols: term.cols, rows: term.rows });

    ws.onmessage({ data: new TextEncoder().encode('root@abc:/# ').buffer });
    expect(new TextDecoder().decode(term.writes.at(-1))).toBe('root@abc:/# ');

    term.emitData('\x1b');
    expect(ws.sent.at(-1)).toBeInstanceOf(Uint8Array);
    expect(new TextDecoder().decode(ws.sent.at(-1))).toBe('\x1b');
  });

  it("asks for an administrator's password before a terminal into an app with host powers", async () => {
    const asked = {
      error: 'elevation_needs_password',
      detail: 'A terminal into web is a root shell on this machine (privileged).',
      app: 'web',
      reasons: ['privileged'],
      code_needed: false,
      admin_name_needed: true,
    };
    const sent = answers([409, asked], [200, { permit: 'p2' }]);
    const mod = await import('../components/container-modal.js');
    mod.initContainerModal();
    const opening = mod.connectContainerTerminalWs('web');
    await vi.waitFor(() => expect(document.getElementById('elevation-admin-name')).not.toBeNull());
    expect(document.querySelector('.fw-why').textContent).toContain('root shell');
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-admin-name')).value = 'sam';
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'pw';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    await opening;
    expect(sent[1].body).toEqual({ current_password: 'pw', mfa_code: '', admin_name: 'sam' });
    expect(sockets.at(-1).url).toContain('permit=p2');
  });

  it('says why the server refused the terminal (close code 1008 and its reason)', async () => {
    answers([200, { permit: 'p3' }]);
    vi.resetModules(); // a fresh terminal view, so its writes are this test's
    document.body.innerHTML = '';
    const mod = await import('../components/container-modal.js');
    mod.initContainerModal();
    await mod.connectContainerTerminalWs('web3');
    await new Promise((r) => setTimeout(r, 0));
    const term = instances.at(-1);
    sockets.at(-1).onclose({ code: 1008, reason: "An administrator's password is needed for this app's terminal" });
    const said = term.writes.map((w) => (typeof w === 'string' ? w : new TextDecoder().decode(w))).join('');
    expect(said).toContain("an administrator's password is needed for this app's terminal");
    expect(mod.termClosedWords({ code: 1008, reason: 'Unauthorized' })).toBe('[terminal refused: Unauthorized]');
    expect(mod.termClosedWords({ code: 1008 })).toBe('[terminal refused: ?]');
    expect(mod.termClosedWords({ code: 1000, reason: '' })).toBe('[terminal session closed]');
    expect(mod.termClosedWords(undefined)).toBe('[terminal session closed]');
  });

  it('a terminal that closed while locked opens again after the unlock, if still on screen (OS10-UI-17f)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        const u = String(url);
        const body = u.includes('/permit') ? { permit: 'p9' } : u.includes('/ticket') ? { ticket: 'zst_9' } : {};
        return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
      })
    );
    const { KibotoEventBus } = await import('../event-bus.js');
    const mod = await import('../components/container-modal.js');
    expect(mod.reopenTerminalAfterUnlock()).toBe(false); // nothing open
    mod.openContainerInspector('app9', 'app9', 'terminal');
    await vi.waitFor(() => expect(sockets.some((w) => w.url.includes('/containers/app9/'))).toBe(true));
    const first = sockets.filter((w) => w.url.includes('/containers/app9/')).at(-1);
    expect(mod.reopenTerminalAfterUnlock()).toBe(false); // still open: nothing to do
    first.onclose({ code: 1000 }); // the lock ended it
    KibotoEventBus.emit('auth:unlocked');
    await vi.waitFor(() => expect(sockets.filter((w) => w.url.includes('/containers/app9/')).length).toBe(2));
    mod.closeContainerInspector();
    expect(mod.reopenTerminalAfterUnlock()).toBe(false);
  });

  it('opens no terminal when the password dialog is cancelled', async () => {
    answers([409, { error: 'elevation_needs_password', app: 'web', reasons: ['privileged'] }]);
    const mod = await import('../components/container-modal.js');
    mod.initContainerModal();
    const before = sockets.length;
    const opening = mod.connectContainerTerminalWs('web2');
    await vi.waitFor(() => expect(document.getElementById('elevation-password')).not.toBeNull());
    /** @type {HTMLButtonElement} */ (
      [...document.querySelectorAll('#elevation-password-overlay button')].find((b) => b.id !== 'elevation-allow')
    ).click();
    await opening;
    expect(sockets.length).toBe(before);
  });
});

describe('VM serial key mapping', () => {
  it('maps keys forwarded by the console key guard', async () => {
    const { serialKeyToData } = await import('../components/vm-manager.js');
    expect(serialKeyToData({ key: 'Enter' })).toBe('\r');
    expect(serialKeyToData({ key: 'Backspace' })).toBe('\x7f');
    expect(serialKeyToData({ key: 'ArrowUp' })).toBe('\x1b[A');
    expect(serialKeyToData({ key: 'c', ctrlKey: true })).toBe('\x03');
    expect(serialKeyToData({ key: 'x' })).toBe('x');
    expect(serialKeyToData({ key: 'Shift' })).toBeNull();
  });
});

describe('TerminalView custom copy/paste keybindings', () => {
  it('handles Ctrl+Shift+C, Ctrl+Shift+V, and smart Ctrl+C (copy on selection, SIGINT otherwise)', async () => {
    const { createTerminalView } = await import('../components/terminal-view.js');
    const host = document.createElement('div');
    const onCopy = vi.fn();
    const onPaste = vi.fn();
    const view = createTerminalView(host, { onCopy, onPaste });
    await view.ready;
    const term = instances[instances.length - 1];
    expect(typeof term._customKeyHandler).toBe('function');

    // Ctrl+C with NO selection passes through to xterm (SIGINT)
    term._selectionText = '';
    expect(
      term._customKeyHandler({
        type: 'keydown',
        ctrlKey: true,
        shiftKey: false,
        altKey: false,
        metaKey: false,
        key: 'c',
      })
    ).toBe(true);
    expect(onCopy).not.toHaveBeenCalled();

    // Ctrl+C WITH selection copies and clears selection, blocking SIGINT
    term._selectionText = 'hello world';
    expect(
      term._customKeyHandler({
        type: 'keydown',
        ctrlKey: true,
        shiftKey: false,
        altKey: false,
        metaKey: false,
        key: 'c',
      })
    ).toBe(false);
    expect(onCopy).toHaveBeenCalledWith('hello world');
    expect(term.clearedSel).toBeGreaterThan(0);

    // Ctrl+Shift+C copies selection and blocks xterm
    onCopy.mockClear();
    term._selectionText = 'line 2';
    expect(
      term._customKeyHandler({
        type: 'keydown',
        ctrlKey: true,
        shiftKey: true,
        altKey: false,
        metaKey: false,
        key: 'C',
      })
    ).toBe(false);
    expect(onCopy).toHaveBeenCalledWith('line 2');

    // Ctrl+Shift+V invokes onPaste and blocks xterm
    expect(
      term._customKeyHandler({
        type: 'keydown',
        ctrlKey: true,
        shiftKey: true,
        altKey: false,
        metaKey: false,
        key: 'V',
      })
    ).toBe(false);
    expect(onPaste).toHaveBeenCalledTimes(1);

    view.dispose();
  });
});
