/** The Clipboard panel of a machine's screen (vmclip-1): the panel itself on a stand-in source, and the
 *  console's side, where noVNC carries the machine's clipboard channel. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const { FakeRfb } = vi.hoisted(() => {
  class FakeRfb extends EventTarget {
    static made = [];
    constructor() {
      super();
      this._rfbConnectionState = 'connecting';
      this.clipboardPasteFrom = vi.fn();
      FakeRfb.made.push(this);
    }
    focus() {}
    disconnect() {}
  }
  return { FakeRfb };
});

vi.mock('@novnc/novnc', () => ({ default: FakeRfb }));
vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showPromptToast: vi.fn(), showBottomSheet: vi.fn() }));
vi.mock('../utils.js', async (orig) => ({ .../** @type {any} */ (await orig()), copyText: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import {
  CLIP_MAX,
  clipPanelHtml,
  mayUseClipboard,
  mountClipPanel,
  saySend,
  stateWords,
  utf8Bytes,
} from '../components/vm/clip-panel.js';
import { openVmConsole, resetConsoleForTesting, vncClipSource, vncCopied } from '../components/vm/console.js';

/** A source the test changes as it goes. */
function fakeSource(over = {}) {
  const s = {
    st: 'ready',
    text: '',
    big: false,
    isFresh: false,
    spiceOn: false,
    state: () => s.st,
    latest: () => s.text,
    over: () => s.big,
    fresh: () => s.isFresh,
    send: vi.fn(() => 'sent'),
    copied: vi.fn(() => {
      s.isFresh = false;
    }),
    ...over,
  };
  return s;
}

function mounted(source, opts) {
  const root = document.createElement('div');
  root.innerHTML = String(clipPanelHtml('tclip'));
  document.body.appendChild(root);
  const ctl = mountClipPanel(root, () => source, opts);
  const q = (sel) => /** @type {any} */ (root.querySelector(sel));
  return {
    root,
    ctl,
    toggle: q('[data-clip="toggle"]'),
    panel: q('.vm-clip-panel'),
    warn: q('[data-clip-warn]'),
    shown: q('#tclip-in'),
    empty: q('[data-clip-empty]'),
    over: q('[data-clip-over]'),
    copy: q('[data-clip="copy"]'),
    box: q('#tclip-out'),
    send: q('[data-clip="send"]'),
    dot: q('[data-clip-dot]'),
  };
}

const type = (box, text) => {
  box.value = text;
  box.dispatchEvent(new Event('input'));
};

beforeEach(() => {
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:write'] };
});

afterEach(() => {
  vi.clearAllMocks();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('the panel', () => {
  it('is hidden without a source, and opens and closes from its button', () => {
    const none = document.createElement('div');
    none.innerHTML = String(clipPanelHtml('none'));
    mountClipPanel(none, () => null);
    expect(/** @type {HTMLElement} */ (none.querySelector('[data-clip-wrap]')).hidden).toBe(true);
    const onOpen = vi.fn();
    const p = mounted(fakeSource(), { onOpen });
    expect(p.panel.hidden).toBe(true);
    p.toggle.click();
    expect([p.panel.hidden, p.toggle.getAttribute('aria-expanded'), p.ctl.isOpen]).toEqual([false, 'true', true]);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(p.panel);
    p.toggle.click();
    expect([p.panel.hidden, p.toggle.getAttribute('aria-expanded')]).toEqual([true, 'false']);
    p.ctl.open();
    p.ctl.open(); // already open: nothing more
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it('stays inside its window: with too little room under the button it scrolls itself', () => {
    const p = mounted(fakeSource());
    const box = (top, bottom) => () => /** @type {DOMRect} */ ({ top, bottom });
    p.root.getBoundingClientRect = box(0, 342);
    p.panel.getBoundingClientRect = box(150, 600);
    Object.defineProperty(p.panel, 'scrollHeight', { value: 450, configurable: true });
    p.toggle.click();
    expect(p.panel.style.maxHeight).toBe('184px'); // 342 - 150 - 8: the room the window has under it
    p.root.getBoundingClientRect = box(0, 900); // a bigger window: it takes the height it needs
    p.ctl.refresh();
    expect(p.panel.style.maxHeight).toBe('');
  });

  it('closes with Escape (back to its button, the window keeps it) and on a press outside', () => {
    const p = mounted(fakeSource());
    const windowKeys = vi.fn();
    p.root.addEventListener('keydown', windowKeys);
    p.toggle.click();
    p.box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(p.panel.hidden).toBe(true);
    expect(windowKeys).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(p.toggle);
    p.toggle.click();
    p.panel.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(p.panel.hidden).toBe(false); // inside: stays
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(p.panel.hidden).toBe(true);
    p.ctl.close(); // closed already: nothing
  });

  it("shows the machine's last text with Copy, and the dot while it is not on this computer", async () => {
    const src = fakeSource();
    const p = mounted(src);
    expect([p.shown.hidden, p.empty.hidden, p.copy.disabled]).toEqual([true, false, true]);
    expect(p.copy.title).toMatch(/Nothing copied/);
    Object.assign(src, { text: 'apples\nbread', isFresh: true });
    p.ctl.refresh();
    expect([p.shown.hidden, p.shown.value, p.empty.hidden, p.copy.disabled]).toEqual([
      false,
      'apples\nbread',
      true,
      false,
    ]);
    expect(p.copy.hasAttribute('title')).toBe(false);
    expect(p.dot.hidden).toBe(false);
    expect(p.toggle.getAttribute('aria-label')).toMatch(/the machine copied text/);
    vi.mocked(copyText).mockResolvedValue(undefined);
    p.copy.click();
    await vi.waitFor(() => expect(src.copied).toHaveBeenCalled());
    expect(copyText).toHaveBeenCalledWith('apples\nbread');
    expect(showToast).toHaveBeenLastCalledWith('Copied to this computer.', 'success');
    expect(p.dot.hidden).toBe(true);
    expect(p.toggle.getAttribute('aria-label')).toBe('Clipboard');
    vi.mocked(copyText).mockRejectedValue(new Error('Copy failed'));
    p.copy.click();
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/could not be copied/), 'error')
    );
    expect(src.copied).toHaveBeenCalledTimes(1);
  });

  it('says when the machine copied more than it takes', () => {
    const src = fakeSource({ big: true });
    const p = mounted(src);
    expect(p.over.hidden).toBe(false);
    expect(p.over.textContent).toMatch(/256/);
    expect(p.over.classList.contains('is-warn')).toBe(true);
  });

  it('Sends what is pasted in the box, with Ctrl+Enter too, and refuses more than it takes', () => {
    const src = fakeSource();
    const p = mounted(src);
    expect(p.send.disabled).toBe(true);
    expect(p.send.title).toMatch(/Paste or type text first/);
    type(p.box, 'grüße\nfrom here');
    expect(p.send.disabled).toBe(false);
    p.send.click();
    expect(src.send).toHaveBeenCalledWith('grüße\nfrom here');
    expect(p.box.value).toBe('');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/Ctrl\+V/), 'success');
    type(p.box, 'again');
    p.box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true }));
    expect(src.send).toHaveBeenLastCalledWith('again');
    type(p.box, 'é'.repeat(CLIP_MAX / 2 + 1)); // two bytes each
    p.send.click();
    expect(src.send).toHaveBeenCalledTimes(2);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/too much text/), 'warn');
    expect(p.box.value).not.toBe(''); // kept, to shorten
  });

  it('says clearly when the machine has no clipboard agent, with Send off', () => {
    const src = fakeSource({ st: 'no_agent' });
    const p = mounted(src);
    expect(p.warn.hidden).toBe(false);
    expect(p.warn.textContent).toMatch(/^Install the guest tools to share the clipboard\. .*Overview/);
    expect(p.warn.classList.contains('is-warn')).toBe(true);
    type(p.box, 'x');
    expect(p.send.disabled).toBe(true);
    expect(p.send.title).toMatch(/Install the guest tools/);
    src.st = 'checking';
    p.ctl.refresh();
    expect(p.warn.textContent).toMatch(/Waiting/);
    expect(p.warn.classList.contains('is-warn')).toBe(false);
    src.st = 'ready';
    p.ctl.refresh();
    expect(p.warn.hidden).toBe(true);
    expect(p.send.disabled).toBe(false);
  });

  it('names what each state needs', () => {
    expect(stateWords('ready')).toBe('');
    // the channel off is not "no guest tools": the console can't tell, so it says only what it knows
    expect(stateWords('channel_off')).toMatch(/^This machine's clipboard channel is off.*Turn the channel on/);
    expect(stateWords('channel_off', true)).toMatch(/clipboard channel is off.*Screen with sound/);
    expect(stateWords('channel_off', true)).not.toMatch(/Install/);
    expect(stateWords('console')).toMatch(/goes to its console/);
    saySend('empty');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/Paste or type/), 'info');
    saySend('off');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/Install the guest tools/), 'warn');
  });

  it('counts UTF-8 bytes, and is only for those who may use the screen', () => {
    expect(utf8Bytes('aé€')).toBe(6);
    expect(utf8Bytes(null)).toBe(0);
    expect(mayUseClipboard({ scopes: ['vms:read'] })).toBe(false);
    for (const s of ['vms:write', 'vms:manage', 'vms:console', 'system:config'])
      expect(mayUseClipboard({ scopes: [s] })).toBe(true);
  });
});

describe("the console's clipboard (noVNC)", () => {
  const win = () => /** @type {any} */ (document.getElementById('vm-console-window'));
  const q = (sel) => /** @type {any} */ (win().querySelector(sel));

  beforeEach(() => {
    resetConsoleForTesting();
    FakeRfb.made.length = 0;
    globalThis.WebSocket = /** @type {any} */ (
      class {
        addEventListener() {}
      }
    );
    vi.mocked(api.post).mockResolvedValue({ ticket: 't' });
  });

  afterEach(() => {
    resetConsoleForTesting();
    document.getElementById('vm-console-window')?.remove();
  });

  async function opened(desktop = { spice: false, clipboard: { channel: true, agent: true } }) {
    vi.mocked(api.get).mockImplementation(async (url) => (String(url).endsWith('/desktop') ? desktop : {}));
    const before = FakeRfb.made.length;
    openVmConsole('vm1', 'Den', 'gui');
    await vi.waitFor(() => expect(FakeRfb.made.length).toBeGreaterThan(before));
    const rfb = FakeRfb.made.at(-1);
    rfb._rfbConnectionState = 'connected';
    rfb.dispatchEvent(new Event('connect'));
    return rfb;
  }

  it('keeps what the machine copies, and Sends through the screen connection', async () => {
    const rfb = await opened();
    expect(q('[data-clip-wrap]').hidden).toBe(false);
    q('[data-clip="toggle"]').click();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/vms/vm1/desktop'));
    await vi.waitFor(() => expect(q('[data-clip-warn]').hidden).toBe(true));
    rfb.dispatchEvent(new CustomEvent('clipboard', { detail: { text: 'coffee beans 500 g' } }));
    expect(q('#vm-console-clip-in').value).toBe('coffee beans 500 g');
    expect(q('[data-clip-dot]').hidden).toBe(false);
    const box = q('#vm-console-clip-out');
    type(box, 'Grüße');
    q('[data-clip="send"]').click();
    expect(rfb.clipboardPasteFrom).toHaveBeenCalledWith('Grüße');
    vi.mocked(copyText).mockResolvedValue(undefined);
    q('[data-clip="copy"]').click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith('coffee beans 500 g'));
    await vi.waitFor(() => expect(q('[data-clip-dot]').hidden).toBe(true));
  });

  it('says when the clipboard channel is off or no agent has it, and keeps too much text out', async () => {
    const rfb = await opened({ spice: true, clipboard: { channel: false, agent: null } });
    q('[data-clip="toggle"]').click();
    await vi.waitFor(() =>
      expect(q('[data-clip-warn]').textContent).toMatch(/clipboard channel is off.*Screen with sound/)
    );
    expect(q('[data-clip-warn]').textContent).not.toMatch(/Install the guest tools/);
    expect(q('[data-clip="send"]').title).toMatch(/clipboard channel is off/);
    expect(vncClipSource()?.send('x')).toBe('off');
    expect(rfb.clipboardPasteFrom).not.toHaveBeenCalled();
    resetConsoleForTesting();
    document.getElementById('vm-console-window')?.remove();
    await opened({ spice: false, clipboard: { channel: true, agent: false } });
    q('[data-clip="toggle"]').click();
    await vi.waitFor(() => expect(q('[data-clip-warn]').textContent).toMatch(/Overview shows how/));
    vncCopied('x'.repeat(CLIP_MAX + 1));
    expect(q('[data-clip-over]').hidden).toBe(false);
    expect(q('#vm-console-clip-in').hidden).toBe(true);
    vncCopied('small'); // text came: an agent has the channel after all
    expect(q('[data-clip-warn]').hidden).toBe(true);
    expect(q('[data-clip-over]').hidden).toBe(true);
  });

  it('tries when the desktop settings cannot be read, and starts empty for another machine', async () => {
    const rfb = await opened();
    vi.mocked(api.get).mockRejectedValue(new Error('offline'));
    q('[data-clip="toggle"]').click();
    await vi.waitFor(() => expect(vncClipSource()?.state()).toBe('ready'));
    expect(vncClipSource()?.send('')).toBe('empty');
    rfb.dispatchEvent(new CustomEvent('clipboard', { detail: { text: 'from Den' } }));
    openVmConsole('vm2', 'Sam', 'gui');
    expect(vncClipSource()?.latest()).toBe('');
  });

  it('is not there in the text console or for those who may only look', async () => {
    await opened();
    win()._activeMode = 'cli';
    expect(vncClipSource()).toBeNull();
    win()._activeMode = 'gui';
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
    expect(vncClipSource()).toBeNull();
  });
});
