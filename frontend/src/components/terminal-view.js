/**
 * Shared terminal view for the container shell and the VM serial console.
 *
 * Renders with xterm.js (loaded on first use, so the library stays out of the
 * initial bundle). Until xterm is ready, and in environments where it cannot
 * start, output shows as plain text with ANSI codes stripped; once xterm loads
 * it replays everything written so far.
 *
 * write() accepts strings, ArrayBuffers or Uint8Arrays. Bytes go to xterm
 * as-is, so multi-byte UTF-8 characters split across WebSocket frames still
 * render correctly.
 */

const MAX_REPLAY_BYTES = 512 * 1024;
const CURSOR_STYLES = new Set(['block', 'bar', 'underline']);

const THEME = {
  background: '#030712',
  foreground: '#e2e8f0',
  cursor: '#34d399',
  cursorAccent: '#030712',
  selectionBackground: 'rgba(56,189,248,0.35)',
  black: '#1e293b',
  red: '#f87171',
  green: '#34d399',
  yellow: '#fbbf24',
  blue: '#60a5fa',
  magenta: '#c084fc',
  cyan: '#22d3ee',
  white: '#e2e8f0',
  brightBlack: '#64748b',
  brightRed: '#fca5a5',
  brightGreen: '#6ee7b7',
  brightYellow: '#fde68a',
  brightBlue: '#93c5fd',
  brightMagenta: '#d8b4fe',
  brightCyan: '#67e8f9',
  brightWhite: '#f8fafc',
};

let _xtermModules = null;

export function loadXterm() {
  if (!_xtermModules) {
    _xtermModules = Promise.all([
      import('@xterm/xterm'),
      import('@xterm/addon-fit'),
      import('@xterm/xterm/css/xterm.css').catch(() => null),
    ]).then(([xterm, fit]) => ({ Terminal: xterm.Terminal, FitAddon: fit.FitAddon }));
    _xtermModules.catch(() => {
      _xtermModules = null;
    });
  }
  return _xtermModules;
}

const ANSI_RE = /\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>78DEHMc]/g;
const CTRL_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;

export function stripAnsi(text) {
  return String(text).replace(ANSI_RE, '').replace(/\r\n/g, '\n').replace(/\r/g, '').replace(CTRL_RE, '');
}

function toBytes(data) {
  if (data instanceof Uint8Array) return data;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  return null;
}

function normalizeCursorStyle(style) {
  return CURSOR_STYLES.has(style) ? style : 'block';
}

export class TerminalView {
  constructor(
    host,
    {
      onData = null,
      onResize = null,
      onSelectionChange = null,
      onBell = null,
      onCopy = null,
      onPaste = null,
      fontSize = 12,
      cursorStyle = 'block',
      theme = {},
    } = {}
  ) {
    this.host = host;
    this.onData = onData;
    this.onResize = onResize;
    this.onSelectionChange = onSelectionChange;
    this.onBell = onBell;
    this.onCopy = onCopy;
    this.onPaste = onPaste;
    this._cursorStyle = normalizeCursorStyle(cursorStyle);
    this._themeOverride = theme && typeof theme === 'object' ? { ...theme } : {};
    this._programmaticSelect = false;
    this.term = null;
    this.fit = null;
    this._chunks = [];
    this._chunkBytes = 0;
    this._decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder('utf-8') : null;
    this._disposed = false;
    this._resizeObserver = null;
    this._refitPending = false;

    host.innerHTML = '';
    host.classList.add('zt-terminal');
    // Keys typed into the terminal belong to the shell: Esc must not close the
    // dialog and Tab must not be eaten by its focus trap.
    this._stopKeys = (e) => e.stopPropagation();
    host.addEventListener('keydown', this._stopKeys);

    this.pre = document.createElement('pre');
    this.pre.className = 'zt-terminal-fallback';
    this.pre.style.cssText =
      'margin:0; height:100%; overflow:auto; white-space:pre-wrap; word-break:break-word; font:var(--kb-fs-xs)/1.45 var(--font-mono, monospace); color:#e2e8f0;';
    this._syncFallbackTheme();
    host.appendChild(this.pre);

    this.ready = loadXterm()
      .then((mods) => this._attachXterm(mods, fontSize, this._themeOverride))
      .catch(() => false);
  }

  _syncFallbackTheme() {
    if (!this.pre) return;
    if (this._themeOverride.foreground) {
      this.pre.style.color = this._themeOverride.foreground;
    } else {
      this.pre.style.color = THEME.foreground;
    }
    if (this._themeOverride.background) {
      this.pre.style.backgroundColor = this._themeOverride.background;
    } else {
      this.pre.style.removeProperty('background-color');
    }
  }

  _attachXterm({ Terminal, FitAddon }, fontSize, theme) {
    if (this._disposed) return false;
    let term = null;
    try {
      term = new Terminal({
        cursorBlink: true,
        cursorStyle: this._cursorStyle,
        scrollback: 5000,
        fontSize,
        fontFamily: '"JetBrains Mono", "Fira Code", Menlo, Consolas, "DejaVu Sans Mono", monospace',
        theme: { ...THEME, ...theme },
        allowProposedApi: false,
      });
      const fit = new FitAddon();
      term.loadAddon(fit);
      const mount = document.createElement('div');
      mount.className = 'zt-terminal-xterm';
      mount.style.cssText = 'width:100%; height:100%;';
      this.host.appendChild(mount);
      term.open(mount);
      this.term = term;
      this.fit = fit;
      this.mount = mount;
    } catch (e) {
      try {
        term?.dispose();
      } catch (_) {}
      this.host.querySelector('.zt-terminal-xterm')?.remove();
      return false; // keep the plain-text view
    }

    this.pre.remove();
    term.onData((d) => this.onData?.(d));
    term.onBinary((d) => this.onData?.(d));
    term.onResize(({ cols, rows }) => this.onResize?.(cols, rows));
    term.onSelectionChange?.(() => {
      if (!this._programmaticSelect) this.onSelectionChange?.(this.selection());
    });
    term.onBell?.(() => this.onBell?.());
    term.attachCustomKeyEventHandler?.((e) => {
      if (e.type !== 'keydown') return true;
      const k = String(e.key || '').toLowerCase();
      if (e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && k === 'c') {
        const sel = this.selection();
        if (sel) {
          if (this.onCopy) this.onCopy(sel);
          else navigator.clipboard?.writeText?.(sel).catch(() => {});
        }
        return false;
      }
      if (e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && k === 'v') {
        if (this.onPaste) {
          this.onPaste();
        } else {
          navigator.clipboard
            ?.readText?.()
            .then((txt) => {
              if (txt) this.paste(txt);
            })
            .catch(() => {});
        }
        return false;
      }
      if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && k === 'c') {
        const sel = this.selection();
        if (sel) {
          if (this.onCopy) this.onCopy(sel);
          else navigator.clipboard?.writeText?.(sel).catch(() => {});
          term.clearSelection?.();
          return false;
        }
      }
      return true;
    });
    for (const chunk of this._chunks) term.write(chunk);
    this._lastW = 0;
    this._lastH = 0;
    this._refitRaf = 0;
    this.refit();
    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver(() => {
        if (this._disposed) return;
        const w = this.host.offsetWidth;
        const h = this.host.offsetHeight;
        if (!w || !h || (w === this._lastW && h === this._lastH)) return;
        this._scheduleRefit();
      });
      this._resizeObserver.observe(this.host);
    }
    return true;
  }

  _scheduleRefit() {
    if (this._refitPending || this._disposed) return;
    this._refitPending = true;
    const run = () => {
      this._refitRaf = 0;
      this._refitPending = false;
      this.refit();
    };
    if (typeof requestAnimationFrame === 'function') this._refitRaf = requestAnimationFrame(run);
    else run();
  }

  refit() {
    if (!this.term || !this.fit || this._disposed) return;
    const w = this.host.offsetWidth;
    const h = this.host.offsetHeight;
    if (!w || !h) return; // hidden tab
    this._lastW = w;
    this._lastH = h;
    try {
      this.fit.fit();
    } catch (_) {}
  }

  _remember(chunk, size) {
    this._chunks.push(chunk);
    this._chunkBytes += size;
    while (this._chunkBytes > MAX_REPLAY_BYTES && this._chunks.length > 1) {
      const old = this._chunks.shift();
      this._chunkBytes -= old.length || old.byteLength || 0;
    }
  }

  write(data) {
    if (this._disposed || data == null) return;
    const bytes = toBytes(data);
    const chunk = bytes ? bytes.slice() : String(data);
    this._remember(chunk, bytes ? bytes.byteLength : chunk.length);
    if (this.term) {
      this.term.write(chunk);
      return;
    }
    const text = bytes ? (this._decoder ? this._decoder.decode(bytes, { stream: true }) : '') : chunk;
    this.pre.textContent += stripAnsi(text);
    this.pre.scrollTop = this.pre.scrollHeight;
  }

  writeln(text) {
    this.write(`${text}\r\n`);
  }

  paste(text) {
    if (this._disposed || text == null || text === '') return false;
    if (this.term && typeof this.term.paste === 'function') {
      this.term.paste(String(text));
      return true;
    }
    return false;
  }

  clear() {
    this._chunks = [];
    this._chunkBytes = 0;
    if (this.term) this.term.reset();
    this.pre.textContent = '';
  }

  focus() {
    if (this.term) this.term.focus();
  }

  size() {
    if (this.term) return { cols: this.term.cols, rows: this.term.rows };
    const cols = Math.max(40, Math.floor((this.host.clientWidth || 600) / 7.5));
    const rows = Math.max(10, Math.floor((this.host.clientHeight || 300) / 18));
    return { cols, rows };
  }

  selection() {
    if (this.term) return this.term.getSelection?.() || '';
    if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0 && this.pre && this.pre.contains(sel.anchorNode)) {
        return sel.toString() || '';
      }
    }
    return '';
  }

  setTheme(theme = {}) {
    this._themeOverride = theme && typeof theme === 'object' ? { ...theme } : {};
    this._syncFallbackTheme();
    if (this.term?.options) {
      this.term.options.theme = { ...THEME, ...this._themeOverride };
    }
  }

  setCursorStyle(style) {
    this._cursorStyle = normalizeCursorStyle(style);
    if (this.term?.options) {
      this.term.options.cursorStyle = this._cursorStyle;
    }
  }

  findMatches(query, { caseSensitive = false } = {}) {
    const q = String(query || '');
    if (!q) return [];
    const needle = caseSensitive ? q : q.toLowerCase();
    const matches = [];
    const scanSegments = (segments, joined) => {
      const hay = caseSensitive ? joined : joined.toLowerCase();
      let pos = 0;
      while (pos <= hay.length - needle.length) {
        const idx = hay.indexOf(needle, pos);
        if (idx === -1) break;
        let seg = segments[segments.length - 1];
        for (const s of segments) {
          if (idx >= s.start && idx < s.end) {
            seg = s;
            break;
          }
        }
        matches.push({ line: seg.line, col: idx - seg.start, length: needle.length });
        pos = idx + Math.max(1, needle.length);
      }
    };
    const buf = this.term?.buffer?.active;
    if (buf && typeof buf.getLine === 'function') {
      let row = 0;
      while (row < buf.length) {
        const segments = [];
        let joined = '';
        let cursor = row;
        while (cursor < buf.length) {
          const nextWrapped = cursor + 1 < buf.length && Boolean(buf.getLine(cursor + 1)?.isWrapped);
          const chunk = buf.getLine(cursor)?.translateToString(!nextWrapped) ?? '';
          const start = joined.length;
          joined += chunk;
          segments.push({ line: cursor, start, end: joined.length });
          cursor += 1;
          if (!nextWrapped) break;
        }
        if (segments.length) scanSegments(segments, joined);
        row = cursor;
      }
      return matches;
    }
    const lines = String(this.pre?.textContent || '').split('\n');
    for (let i = 0; i < lines.length; i++) {
      scanSegments([{ line: i, start: 0, end: lines[i].length }], lines[i]);
    }
    return matches;
  }

  highlightMatch(match) {
    if (!match || typeof match.line !== 'number') {
      this.clearSearch();
      return;
    }
    if (this.term) {
      this._programmaticSelect = true;
      try {
        this.term.scrollToLine?.(match.line);
        this.term.select?.(match.col, match.line, match.length);
      } finally {
        this._programmaticSelect = false;
      }
      return;
    }
    if (this.pre && this.pre.scrollHeight > 0) {
      const total = Math.max(1, String(this.pre.textContent || '').split('\n').length);
      this.pre.scrollTop = Math.floor((match.line / total) * this.pre.scrollHeight);
    }
  }

  clearSearch() {
    if (!this.term) return;
    this._programmaticSelect = true;
    try {
      this.term.clearSelection?.();
    } finally {
      this._programmaticSelect = false;
    }
  }

  text() {
    if (!this.term) return this.pre.textContent;
    const buf = this.term.buffer.active;
    const lines = [];
    for (let i = 0; i < buf.length; i++) lines.push(buf.getLine(i)?.translateToString(true) ?? '');
    return lines.join('\n').replace(/\n+$/, '');
  }

  dispose() {
    this._disposed = true;
    if (this._refitRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._refitRaf);
      this._refitRaf = 0;
    }
    this._refitPending = false;
    this._resizeObserver?.disconnect();
    this._resizeObserver = null;
    this.host.removeEventListener('keydown', this._stopKeys);
    try {
      this.term?.dispose();
    } catch (_) {}
    this.term = null;
  }
}

export function createTerminalView(host, options) {
  return new TerminalView(host, options);
}
