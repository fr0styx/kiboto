/** Remote desktop (4 Dec): "Release keyboard" in the toolbar and Ctrl+Alt+Shift together give the
 *  keyboard back to the page; a hint says both while the keys go to the machine; phones keep their
 *  Keyboard button. Apache Guacamole's client is mocked. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const fake = vi.hoisted(() => {
  const made = { clients: [], keyboards: [] };
  class Display {
    constructor() {
      this.el = document.createElement('div');
      this.scale = vi.fn();
      this.showCursor = vi.fn();
    }
    getElement() {
      return this.el;
    }
    getWidth() {
      return 800;
    }
    getHeight() {
      return 600;
    }
  }
  class Client {
    constructor() {
      this.display = new Display();
      this.connect = vi.fn();
      this.disconnect = vi.fn();
      this.sendKeyEvent = vi.fn();
      this.sendMouseState = vi.fn();
      this.sendSize = vi.fn();
      made.clients.push(this);
    }
    getDisplay() {
      return this.display;
    }
  }
  class Mouse {
    constructor() {
      this.setCursor = vi.fn(() => true);
    }
    onEach() {}
  }
  Mouse.Touchscreen = class extends Mouse {};
  class Keyboard {
    constructor(el) {
      this.el = el;
      this.reset = vi.fn();
      made.keyboards.push(this);
    }
  }
  const G = {
    WebSocketTunnel: class {},
    Client,
    Mouse,
    Keyboard,
    AudioContextFactory: { getAudioContext: () => ({ resume: () => Promise.resolve() }) },
  };
  return { G, made, touch: { on: false } };
});

vi.mock('../../vendor/guacamole-common-js/guacamole-common.js', () => ({ default: fake.G }));
vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../device.js', async (importOriginal) => ({
  ...(await importOriginal()),
  isTouch: () => fake.touch.on,
}));

import { api } from '../api.js';
import {
  closeRemoteDesktop,
  openRemoteDesktop,
  releaseCombo,
  releaseKeyboard,
} from '../components/vm/remote-desktop.js';

const READY = { service: true, bridged: true, audio: false, remembered: false, user: '' };
const win = () => /** @type {HTMLElement} */ (document.getElementById('vm-rdp-window'));
const q = (sel) => /** @type {HTMLElement} */ (win().querySelector(sel));

async function connected() {
  vi.mocked(api.get).mockResolvedValue(READY);
  vi.mocked(api.post).mockResolvedValue({ ticket: 'zdt_x', ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_x' });
  await openRemoteDesktop({ id: 'vm1', name: 'Win11' });
  const form = /** @type {HTMLFormElement} */ (q('[data-rdp-panel] form'));
  /** @type {HTMLInputElement} */ (form.querySelector('[name="username"]')).value = 'alice';
  /** @type {HTMLInputElement} */ (form.querySelector('[name="password"]')).value = 'Dummy-Other-77';
  form.requestSubmit();
  await vi.waitFor(() => expect(fake.made.clients.length).toBe(1));
  const client = fake.made.clients[0];
  client.onstatechange(3);
  return client;
}

beforeEach(() => {
  document.body.innerHTML = '';
  fake.made.clients.length = 0;
  fake.made.keyboards.length = 0;
  fake.touch.on = false;
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
});
afterEach(() => {
  closeRemoteDesktop();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('giving the keyboard back from the remote desktop', () => {
  it('Ctrl, Alt and Shift of either side, all held, are the release keys', () => {
    expect(releaseCombo(new Set([0xffe3, 0xffe9, 0xffe1]))).toBe(true);
    expect(releaseCombo(new Set([0xffe4, 0xffea, 0xffe2]))).toBe(true);
    expect(releaseCombo(new Set([0xffe3, 0xffe9]))).toBe(false);
    expect(releaseCombo(new Set([0xffe3, 0xffe9, 0xffff]))).toBe(false);
  });

  it('a hint says both ways while the screen has the keys; the button gives them back', async () => {
    await connected();
    const screen = q('.vm-rdp-screen');
    const hint = q('[data-rdp-hint]');
    const release = q('[data-rdp="release"]');
    expect(release.hidden).toBe(false);
    expect(release.textContent).toContain('Release keyboard');
    expect(document.activeElement).toBe(screen);
    expect(hint.hidden).toBe(false);
    expect(hint.textContent).toContain('Ctrl+Alt+Shift');
    expect(hint.textContent).toContain('Release keyboard');
    release.click();
    expect(fake.made.keyboards[0].reset).toHaveBeenCalled();
    expect(document.activeElement).toBe(release);
    expect(hint.hidden).toBe(true);
    screen.focus();
    expect(hint.hidden).toBe(false);
    screen.blur();
    expect(hint.hidden).toBe(true);
  });

  it('Ctrl+Alt+Shift pressed together gives the keyboard back, and the keys come up in the machine', async () => {
    const client = await connected();
    const kb = fake.made.keyboards[0];
    const screen = q('.vm-rdp-screen');
    expect(kb.onkeydown(0xffe3)).toBe(false);
    kb.onkeydown(0xffe9);
    expect(document.activeElement).toBe(screen); // two of the three: still the machine's
    kb.onkeyup(0xffe9);
    kb.onkeydown(0xffe1);
    expect(document.activeElement).toBe(screen); // Alt was let go
    kb.onkeydown(0xffea);
    expect(kb.reset).toHaveBeenCalled();
    expect(document.activeElement).toBe(q('[data-rdp="release"]'));
    expect(client.sendKeyEvent).toHaveBeenCalledWith(1, 0xffea);
    expect(client.sendKeyEvent).toHaveBeenCalledWith(0, 0xffe9);
  });

  it('a key held when the screen loses the focus comes up in the machine (Alt+Tab, Cmd+Tab)', async () => {
    const client = await connected();
    const kb = fake.made.keyboards[0];
    kb.reset.mockImplementation(() => kb.onkeyup(0xffe9)); // Guacamole lets every pressed key up
    kb.onkeydown(0xffe9);
    q('.vm-rdp-screen').blur();
    expect(kb.reset).toHaveBeenCalledTimes(1);
    expect(client.sendKeyEvent).toHaveBeenLastCalledWith(0, 0xffe9);
    expect(q('[data-rdp-hint]').hidden).toBe(true);
  });

  it('switching to another app lets go of the keys even when the screen keeps the focus', async () => {
    await connected();
    const kb = fake.made.keyboards[0];
    expect(document.activeElement).toBe(q('.vm-rdp-screen'));
    window.dispatchEvent(new Event('blur'));
    expect(kb.reset).toHaveBeenCalledTimes(1);
    closeRemoteDesktop(); // lets go once more as the session ends
    const after = kb.reset.mock.calls.length;
    window.dispatchEvent(new Event('blur')); // no session: nothing to let go
    expect(kb.reset).toHaveBeenCalledTimes(after);
  });

  it('opened from the full-screen console window, the remote desktop sits on top of it', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const css = fs.readFileSync(path.resolve(__dirname, '../vm-console-direct.css'), 'utf8');
    const rule = css.match(/body\.vm-console-direct #vm-rdp-window \{([^}]*)\}/);
    const consoleZ = Number(css.match(/#vm-console-window\.vm-console-standalone \{[^}]*z-index: (\d+) !important/)[1]);
    expect(rule).not.toBeNull();
    const z = Number(rule[1].match(/z-index: (\d+) !important/)[1]);
    expect(z).toBeGreaterThanOrEqual(consoleZ); // same layer, later on the page
    expect(z).toBeLessThan(10000); // below toasts
    document.body.classList.add('vm-console-direct');
    try {
      const host = document.createElement('div');
      host.id = 'vm-console-window';
      document.body.appendChild(host);
      await connected();
      expect(host.compareDocumentPosition(win()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    } finally {
      document.body.classList.remove('vm-console-direct');
    }
  });

  it('on a phone the Keyboard button stays and there is no Release button', async () => {
    fake.touch.on = true;
    await connected();
    expect(q('[data-rdp="keys"]').hidden).toBe(false);
    expect(q('[data-rdp="release"]').hidden).toBe(true);
    const screen = q('.vm-rdp-screen');
    expect(document.activeElement).toBe(screen); // focused on connect
    expect(q('[data-rdp-hint]').hidden).toBe(true); // it names keys and a button a phone hasn't got
    screen.blur();
    screen.focus();
    expect(q('[data-rdp-hint]').hidden).toBe(true);
    releaseKeyboard(win());
    expect(document.activeElement).not.toBe(screen);
    expect(q('[data-rdp-hint]').hidden).toBe(true);
  });

  it("keys typed into the machine never reach Kiboto's own shortcuts (OS10-UI-3)", async () => {
    await connected();
    const heard = vi.fn();
    window.addEventListener('keydown', heard);
    document.addEventListener('keyup', heard);
    try {
      for (const el of [q('.vm-rdp-screen'), q('[data-rdp-keys]')]) {
        el.dispatchEvent(new KeyboardEvent('keydown', { key: 't', bubbles: true, cancelable: true }));
        el.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'l', ctrlKey: true, altKey: true, bubbles: true, cancelable: true })
        );
        el.dispatchEvent(new KeyboardEvent('keyup', { key: 't', bubbles: true }));
      }
      expect(heard).not.toHaveBeenCalled();
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 't', bubbles: true }));
      expect(heard).toHaveBeenCalledTimes(1); // the rest of the page still has its shortcuts
    } finally {
      window.removeEventListener('keydown', heard);
      document.removeEventListener('keyup', heard);
    }
  });
});
