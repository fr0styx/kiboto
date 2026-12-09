/** vmfixh: the not-running answer is final (no five-try loop), the shortcuts menu closes on Escape,
 *  the processor count says "1 vCPU", and the ⋯ panel on a phone hangs under the whole toolbar. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const rfbs = [];
vi.mock('@novnc/novnc', () => {
  class FakeRFB extends EventTarget {
    constructor(target, channel) {
      super();
      this.channel = channel;
      rfbs.push(this);
    }
    disconnect() {}
    focus() {}
  }
  return { default: FakeRFB };
});
vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({})), post: vi.fn(async () => ({ ticket: 't' })), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

import * as con from '../components/vm/console.js';

const sockets = [];
class FakeSocket extends EventTarget {
  constructor(url, protocols) {
    super();
    this.url = url;
    this.protocols = protocols;
    this.readyState = 0;
    this.onclose = null;
    sockets.push(this);
  }
  close() {}
  send() {}
  shut(reason) {
    const e = Object.assign(new Event('close'), { code: 1011, reason });
    this.dispatchEvent(e);
    this.onclose?.(e);
  }
}

const win = () => /** @type {any} */ (document.getElementById('vm-console-window'));

beforeEach(() => {
  document.body.innerHTML = '';
  rfbs.length = 0;
  sockets.length = 0;
  vi.stubGlobal('WebSocket', FakeSocket);
  con.resetConsoleForTesting?.();
  con.openVmConsole('vm-x', 'Den', 'gui');
  win().style.display = 'flex';
});
afterEach(() => {
  con.cancelConsoleReconnect();
  vi.unstubAllGlobals();
});

describe('the not-running answer (trial H 1)', () => {
  it('the screen says it in its place and does not try again', async () => {
    await con._initRealVncClient(win().querySelector('#vm-vnc-container'), 'vm-x', 'Den');
    const rfb = rfbs.at(-1);
    expect(rfb.channel).toBe(sockets.at(-1)); // our own socket, so its close reason can be read
    sockets.at(-1).shut(con.NOT_RUNNING_REASON);
    rfb.dispatchEvent(Object.assign(new Event('disconnect'), { detail: { clean: false } }));
    expect(con._reconnectTimer).toBeNull();
    const canvas = win().querySelector('#vm-console-canvas');
    expect(canvas.style.display).toBe('block');
    expect(canvas.getAttribute('aria-label')).toContain('The machine is not running. Start it first.');
    expect(win().querySelector('#vm-console-banner').textContent).not.toContain('Reconnecting');
  });

  it('another close still reconnects', async () => {
    await con._initRealVncClient(win().querySelector('#vm-vnc-container'), 'vm-x', 'Den');
    sockets.at(-1).shut('Cannot connect to VM display socket');
    rfbs.at(-1).dispatchEvent(Object.assign(new Event('disconnect'), { detail: { clean: false } }));
    expect(con._reconnectTimer).not.toBeNull();
  });

  it('the text console says it and does not try again', async () => {
    await con._initRealSerialTerminal(win().querySelector('#vm-cli-container'), 'vm-x', 'Den');
    sockets.at(-1).shut(con.NOT_RUNNING_REASON);
    expect(con._reconnectTimer).toBeNull();
    expect(win().querySelector('#vm-console-banner').textContent).toContain(
      'The machine is not running. Start it first.'
    );
  });
});

describe('the keyboard shortcuts menu (trial H 4)', () => {
  it('closes on Escape, gives the focus back to its button and sends nothing', () => {
    const btn = /** @type {HTMLElement} */ (win().querySelector('#btn-vnc-keys'));
    const menu = /** @type {HTMLElement} */ (win().querySelector('#menu-vnc-keys'));
    btn.click();
    expect(menu.style.display).toBe('block');
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    const first = /** @type {HTMLElement} */ (menu.querySelector('button'));
    expect(document.activeElement).toBe(first);
    const send = vi.spyOn(con, '_sendKeyToRfb');
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    first.dispatchEvent(esc);
    expect(menu.style.display).toBe('none');
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(btn);
    expect(esc.defaultPrevented).toBe(true);
    expect(send).not.toHaveBeenCalled();
  });
});

describe('styles (trial H 2 and 3)', () => {
  const css = readFileSync(resolve(__dirname, '../styles/40-vm-console.css'), 'utf8');
  const rule = (sel) => css.slice(css.indexOf(`${sel} {`), css.indexOf('}', css.indexOf(`${sel} {`)));

  it('the buttons and the running badge take their colours from the theme', () => {
    expect(rule('.btn-console-act')).toContain('color: var(--kb-text-strong)');
    expect(rule('.btn-console-act.vmcon-go')).toContain('color: var(--kb-confirm-on)');
    expect(rule('.btn-console-act.vmcon-go')).toContain('background: var(--kb-confirm-ok)');
    expect(rule('.qemu-process-badge.active')).toContain('color: var(--kb-text-ok)');
    for (const sel of [
      '.btn-console-act',
      '.vnc-key-item',
      '.boot-order-label',
      '.firmware-label',
      '.qemu-process-badge.active',
    ])
      expect(rule(sel)).not.toMatch(/#cbd5e1|#34d399/);
  });

  it('the console primary buttons use their own class, not the shared .is-primary (lazy sheet order)', () => {
    expect(css).not.toContain('.btn-console-act.is-primary');
    for (const file of ['edit-modal.js', 'connect-modal.js']) {
      const src = readFileSync(resolve(__dirname, '../components/vm', file), 'utf8');
      expect(src).toMatch(/class="btn-console-act[^"]*vmcon-go"/);
      expect(src).not.toMatch(/class="btn-console-act[^"]*is-primary"/);
    }
  });

  it('on a phone the ⋯ panel spans the toolbar instead of hanging off its right edge', () => {
    const phone = css.slice(
      css.indexOf('@media (max-width: 768px), (pointer: coarse) {', css.indexOf('.vmcon-more {'))
    );
    expect(phone).toContain('.vmcon-more-wrap { position: static; }');
    expect(phone).toContain('.vmcon-more { left: 8px; right: 8px;');
    expect(phone).toContain('.vm-console-toolbar { position: relative; }');
  });
});
